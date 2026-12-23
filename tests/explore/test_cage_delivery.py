"""Verify PL11010's delivered chest independently of the rescue and the route ledger."""
import math
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from tasks.chest.indicator import ChestIndicator
from tasks.explore.minigames import cage_delivery as site, escort, runner
from tasks.explore.minigames.data import minigame_spec
from tasks.map.resource.resource import bearing
from tasks.map.route.walk import load_walk

FRONT = (-185.58, 358.06)
NORTH = (-184.28, 359.81)
WEST = (-187.06, 356.34)


def _client(monkeypatch):
    ui = Mock()
    spec = minigame_spec(11010)
    ui.nav_walk.side_effect = load_walk
    ui.nav_gate_at.return_value = None
    ui.nav_flight_clear_of_gates.return_value = True
    ui.nav_fly_has_stamina = False
    ui._fly_plane_confirmed_set.return_value = {site.PLANE}
    ui._has_nav_context.return_value = True
    ui.collectible_flight_enabled.return_value = ui.nav_fly_allowed.return_value = True
    ui._nav_target_has_roof.return_value = False
    ui.minimap.plane = site.PLANE
    ui.minimap.position = FRONT
    ui.chest_count = 0
    ui.nav_height_here.side_effect = lambda p: site._floor(ui.nav_walk(site.PLANE).mesh, p)
    ui.nav_riding = ui.nav_flying = ui.joystick.is_down = False
    ui.is_in_main.return_value = ui.is_hp_bar.return_value = True
    ui.hp_ratio.return_value = 1.
    ui.field_kibo_plates.return_value = []
    ui.field_special_kibo.return_value = None
    ui.nav_interrupted.return_value = ''
    for fn in ('is_mounted', 'is_flying', 'is_fly_up_visible', 'is_field_locked_on', 'is_auto_fighting',
               'is_field_combat', 'is_combo', 'is_world_dead', '_mg_is_challenge_hud'):
        getattr(ui, fn).return_value = False
    ui.step = Mock()
    monkeypatch.setattr(site, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(site, 'walk_pulse', ui.step)
    monkeypatch.setattr(site, '_saddle_colour', lambda _: 'white')
    monkeypatch.setattr(site, '_close_plate', lambda _: False)
    monkeypatch.setattr(site, 'linked_lid', lambda *args: False)
    monkeypatch.setattr(site, 'enemy_bars', lambda _: [])
    monkeypatch.setattr(site, 'boss_hp_ratio', lambda _: None)
    monkeypatch.setattr(site, 'boss_active_layer_ratio', lambda _: None)
    monkeypatch.setattr(escort, '_rescue_hud', lambda _: False)
    return ui, spec


@pytest.mark.parametrize('bad', [
    None, 'no_progress', 'partial', 'bool', 'other', 'stale', 'gate', 'cave', 'wild', 'stamina', 'plane',
    'no_flight', 'jp', 'wall', 'no_mesh', 'unknown_patrol',
])
def test_only_plan_a_separate_return_on_the_checked_west_bank(monkeypatch, bad):
    ui, spec = _client(monkeypatch)
    target = spec.to_route_target()
    progress = {'no_progress': None, 'partial': (1, 0), 'bool': (True, True)}.get(bad, (1, 1))
    if bad == 'other':
        target = minigame_spec(11004).to_route_target()
    if bad == 'stale':
        target = replace(target, position=WEST)
    if bad == 'gate':
        ui.nav_gate_at.side_effect = lambda plane, p: p == site.PAD
    if bad == 'wall':
        ui.nav_flight_clear_of_gates.return_value = False
    if bad == 'cave':
        ui._nav_target_has_roof.return_value = True
    if bad == 'wild':
        monkeypatch.setattr(site, '_hazards', lambda: [(site.PAD[0]-15., site.PAD[1])])
    if bad == 'unknown_patrol':
        monkeypatch.setattr(site, 'select_targets', lambda *a, **k: [])
    if bad == 'stamina':
        ui.nav_fly_has_stamina = True
    if bad == 'plane':
        ui._fly_plane_confirmed_set.return_value = set()
    if bad == 'no_flight':
        ui.nav_fly_allowed.return_value = False
    if bad == 'jp':
        monkeypatch.setattr(site, 'game_lang', lambda: 'jp')
    if bad == 'no_mesh':
        ui.nav_walk.side_effect = None
        ui.nav_walk.return_value = None
    result = site.delivery_target(ui, target, progress)
    if bad:
        assert result is None
    else:
        assert result.position == site.PAD and result.key == target.key
        assert result.height == pytest.approx(177.30, abs=.02)
        assert math.dist(target.position, result.position) > 125.
        walk = ui.nav_walk(site.PLANE)
        for p in (NORTH, WEST, (-183.65, 354.35)):
            assert site._lane(ui, walk, site._hazards(), p, site.CHEST[:2])
    ui.device.click.assert_not_called()
    ui.step.assert_not_called()


def _visit(ui, monkeypatch, bad=None, initial=None):
    row = SimpleNamespace(ocr_text='开启宝箱', center=(809, 364), score=.99,
                          matched_keyword=site.WorldInteraction_23, button='verified chest')
    icon = ChestIndicator((640., 438.), 2)
    views = list(initial or []) + [(FRONT, None, icon, row)] * 2
    ui.minimap.position = views[0][0]
    ui.stage = 'arrival'

    def show(point, camera, marker, action, i):
        image = np.full((720, 1280, 3), 59, np.uint8)
        image[222:362, 424:587] = (i*22) % 255
        ui.device.image = image
        ui.minimap.position = point
        heading = camera if camera is not None else bearing(point, site.CHEST)-site.GotoController.CONE_OFFSET
        ui.fix = SimpleNamespace(local=True, plane=site.PLANE, position=point, similarity=.92, inlier=.76,
                                 camera=heading)
        ui.minimap.update.return_value = ui.fix
        ui.icons = [marker] if marker else []
        ui.rows = [action] if action else []

    def frames(**kw):
        if ui.device.click.called:
            for i, stage in enumerate(('reward', 'clear', 'clear'), 5):
                ui.stage = stage
                p = WEST if bad == 'moved' else FRONT
                show(p, None, icon if bad == 'still_marked' else None, row if bad == 'still_visible' else None,
                     6 if bad == 'frozen_after' else i)
                if bad == 'lost_after':
                    ui.fix.local = False
                if bad == 'threat_after':
                    ui.field_kibo_plates.return_value = [1]
                yield
            return
        for i, view in enumerate(views, 1):
            show(*view, 1 if bad == 'frozen' else i)
            if i == 2:
                if bad == 'one':
                    break
                if bad == 'global':
                    ui.fix.local = False
                if bad == 'weak':
                    ui.fix.inlier = .3
                if bad == 'gate':
                    ui.nav_gate_at.return_value = True
                if bad == 'height':
                    ui.nav_height_here.side_effect = lambda _: 139.
                if bad == 'icon':
                    ui.icons = []
                if bad == 'duplicate':
                    ui.icons.append(icon)
                if bad == 'wrong_direction':
                    ui.icons = [ChestIndicator((1050, 440), 2)]
                if bad == 'side':
                    ui.icons = [ChestIndicator(icon.point, 2, 'left')]
                if bad == 'wrong_distance':
                    ui.icons = [ChestIndicator(icon.point, 6)]
                if bad == 'other_row':
                    row.ocr_text = '木质宝箱'
                if bad == 'different_keyword':
                    row.matched_keyword = object()
                if bad == 'score':
                    row.score = .85
                if bad == 'two_rows':
                    ui.rows.append(row)
                if bad == 'wild':
                    ui.field_kibo_plates.return_value = [1]
                if bad == 'special':
                    ui.field_special_kibo.return_value = 'rare'
                if bad == 'locked':
                    ui.is_field_locked_on.return_value = True
                if bad == 'threat':
                    monkeypatch.setattr(site, 'enemy_bars', lambda _: [1])
                if bad == 'seal':
                    monkeypatch.setattr(site, 'linked_lid', lambda *_: True)
                if bad == 'hp':
                    ui.hp_ratio.return_value = .95
            yield

    def appear(button):
        if button == site.POPUP_CONFIRM:
            return bad == 'popup' or (bad == 'dialog_after' and ui.stage == 'reward')
        if button == site.GET_REWARD:
            return bad == 'old_reward' or (bad == 'banner' and ui.stage == 'reward')
        return button == site.MG_RACE_CRYSTAL and ui.stage == 'reward' and bad != 'no_drop'

    ui.appear.side_effect = appear
    ui.loop.side_effect = frames
    ui.interact_rows.side_effect = lambda _: ui.rows
    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', lambda _: ui.rows)
    monkeypatch.setattr(site, 'chest_indicators', lambda _: ui.icons)
    monkeypatch.setattr(site.OCR_RACE_CRYSTALS, 'ocr_single_line', lambda _: '10' if bad == 'wrong_drop' else '15')


@pytest.mark.parametrize('bad', [
    None, 'one', 'frozen', 'global', 'weak', 'gate', 'height', 'icon', 'duplicate', 'side', 'wrong_distance',
    'wrong_direction',
    'other_row', 'different_keyword', 'score', 'two_rows', 'wild', 'special', 'locked', 'threat', 'seal',
    'hp', 'popup', 'old_reward', 'no_drop', 'wrong_drop', 'banner', 'still_marked', 'still_visible', 'moved',
    'lost_after', 'frozen_after', 'dialog_after', 'threat_after',
])
def test_exact_chest_tapped_only_once_and_only_an_actual_reward_counts(monkeypatch, bad):
    ui, spec = _client(monkeypatch)
    _visit(ui, monkeypatch, bad)
    expected = bad in (None, 'banner')
    assert site.claim_delivery(ui, spec, (1, 1)) is expected
    assert ui.chest_count == int(expected)
    after = ('no_drop', 'wrong_drop', 'still_marked', 'still_visible', 'moved', 'lost_after', 'frozen_after',
             'dialog_after', 'threat_after')
    if expected or bad in after:
        ui.device.click.assert_called_once_with('verified chest')
    else:
        ui.device.click.assert_not_called()
    ui.step.assert_not_called()
    ui.field_fight.assert_not_called()
    ui._mg_move_to.assert_not_called()
    ui.interact_until_gone.assert_not_called()


@pytest.mark.parametrize('bad', [None, 'old', 'turn_only', 'drift', 'side'])
def test_return_from_the_southwest_first_turn_then_verify_new_fixes(monkeypatch, bad):
    ui, spec = _client(monkeypatch)
    near = (WEST, 283., ChestIndicator((943, 523), 4), None)
    aligned = (WEST, None, ChestIndicator((641, 501), 4), None)
    middle = ((-186.13, 357.36), None, ChestIndicator((640, 490), 2), None)
    views = [near, near, aligned, aligned, middle, middle]
    if bad == 'old':
        views = [near]*4
    if bad == 'turn_only':
        views = [near, near]
    if bad == 'drift':
        views[3] = ((-185.8, 356.5), None, aligned[2], None)
    if bad == 'side':
        views[4] = ((-186., 356.36), None, middle[2], None)
    _visit(ui, monkeypatch, initial=views)
    assert site.claim_delivery(ui, spec, (1, 1)) is (bad is None)
    ui.joystick.camera_turn.assert_called_once_with(91.)
    if bad is None:
        assert ui.step.call_count == 2
        assert all(0 < call.args[2] <= 620 for call in ui.step.call_args_list)
    elif bad == 'side':
        assert ui.step.call_count == 1
        ui.device.click.assert_not_called()
    else:
        ui.step.assert_not_called()
        ui.device.click.assert_not_called()


def test_surveyed_bank_followed_by_nine_independently_observed_steps(monkeypatch):
    ui, spec = _client(monkeypatch)
    dest = site.delivery_target(ui, spec.to_route_target(), (1, 1))
    path = []
    for i in range(9):
        x, y = tuple(a + (b-a)*i/9 for a, b in zip(dest.position, FRONT))
        distance = math.dist((x, y), site.CHEST[:2])
        icon = ChestIndicator((640, 464), round(distance))
        path.extend([((x, y), None, icon, None)]*2)
    _visit(ui, monkeypatch, initial=path)
    assert site.claim_delivery(ui, spec, (1, 1))
    assert ui.step.call_count == 9
    ui.joystick.camera_turn.assert_not_called()
    ui.device.click.assert_called_once_with('verified chest')
