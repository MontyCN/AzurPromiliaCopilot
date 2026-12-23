"""Reproduce the 01:35:54 dropped heading after the first PL12054 drive."""
import math
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from assets.explore.mole.asset import MG_MOLE_UNLOCKED
from module.base.button import get_button
from tasks.explore.minigames import dulu, dulu_grass as grass, escort
from tasks.explore.minigames.data import minigame_spec
from tasks.map.route.walk import load_walk

BEFORE = (-6.604, -518.993)
EXPECTED = (-3.043, -510.723)
SPOTS = [(367, 231), (707, 248), (1032, 282)]


@pytest.fixture
def field(monkeypatch, clock):
    ui = Mock()
    spec = minigame_spec(12054)
    ui.props = [spec.object_world_pos(o)[:2] for o in spec.objects_by_spawner(6040750, 6021850)]
    ui.minimap.plane, ui.minimap.position = 100000, grass.STOP
    ui._has_nav_context.return_value = ui.nav_flight_clear_of_gates.return_value = True
    ui.is_in_main.return_value = ui.is_hp_bar.return_value = True
    ui.hp_ratio.return_value = 1.
    ui.field_special_kibo.return_value = None
    ui.field_kibo_plates.return_value = []
    ui.joystick.is_down = False
    ui.nav_walk.side_effect = load_walk
    ui.nav_height_here.return_value = 120.94
    ui.map_camera = None
    ui.mode = None
    for fn in (ui.nav_gate_at, ui.appear, ui.is_mounted, ui.is_flying, ui.is_field_combat, ui.is_auto_fighting,
               ui.is_combo, ui.budget.reached):
        fn.return_value = False
    ui.is_field_locked_on.side_effect = lambda: ui.i <= 1 or ui.mode == 'locked'
    ui.match_white.side_effect = lambda asset, **kwargs: (
        asset == dulu.MG_SUBMAP_CHALLENGE_CHECK and kwargs == {'threshold': 225, 'similarity': .89})
    ui.fix = SimpleNamespace(plane=100000, position=grass.STOP, local=True, camera=22., similarity=.95, inlier=.83)
    ui.minimap.update.return_value = ui.fix
    ui.centres = SPOTS.copy()
    ui.before = [dulu.ChestIndicator(SPOTS[0], 32), dulu.ChestIndicator(SPOTS[1], 9)]
    ui.after = [dulu.ChestIndicator((640, 248), 9)]

    def frames(**kw):
        for ui.i in range(4):
            if ui.i == 1 and ui.mode == 'single' or ui.i == 3 and ui.mode == 'one_after':
                break
            ui.fix.camera = 32. if ui.joystick.camera_turn.called else 22.
            if ui.mode == 'reversed' and ui.i == 0:
                ui.fix.camera = 191.3
            if ui.mode == 'wrong_turn' and ui.i >= 2:
                ui.fix.camera = 17.
            if ui.i == 3 and ui.mode == 'drift':
                ui.fix.position = (-3.5, -513.54)
            if ui.i == 3 and ui.mode == 'late_plate':
                ui.field_kibo_plates.return_value = [object()]
            if ui.i == 3 and ui.mode == 'late_combat':
                ui.is_field_combat.return_value = True
            if ui.i == 3 and ui.mode == 'late_counter':
                escort._herd_count.return_value = 1
            clock.tick(2.2 if ui.mode == 'gap' else .58)
            ui.device.image = np.zeros((720, 1280, 3), np.uint8)
            if ui.mode != 'no_reticle':
                ui.device.image[501:561, 801:861] = get_button(MG_MOLE_UNLOCKED).templates[0].image
            if ui.mode != 'frozen':
                ui.device.image[190:282, 286:420] = ui.i*60
            yield

    def markers(*a, **k):
        if ui.mode == 'slow':
            clock.tick(1.1)
        return ui.after if ui.joystick.camera_turn.called else ui.before

    ui.loop.side_effect = frames
    monkeypatch.setattr(grass, 'time', SimpleNamespace(monotonic=clock.perf_counter))
    monkeypatch.setattr(grass, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(grass, 'enemy_bars', lambda _: [])
    monkeypatch.setattr(grass, '_saddle_colour', lambda _: 'white')
    monkeypatch.setattr(grass, '_close_plate', lambda _: False)
    monkeypatch.setattr(grass, 'arrow_side', lambda _, point: 'right' if point == SPOTS[2] else '')
    monkeypatch.setattr(escort.OCR_HERD_SCORE, 'ocr_single_line', Mock(return_value=(0, 3, 3)))
    monkeypatch.setattr(escort, '_herd_count', Mock(return_value=0))
    monkeypatch.setattr(dulu, 'marker_centres', lambda _: ui.centres)
    monkeypatch.setattr(dulu, '_markers', markers)
    monkeypatch.setattr(dulu, 'escort_hud', lambda _: ui.joystick.camera_turn.called and ui.mode != 'no_hud')
    yield ui
    ui.device.click.assert_not_called()
    ui.field_fight.assert_not_called()
    ui._mg_move_to.assert_not_called()
    ui.interact_until_gone.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()


@pytest.mark.parametrize('bad', [
    None, 'jp', 'other', 'last', 'shift', 'distance', 'far', 'reference', 'edge', 'extra', 'no_reticle',
    'reversed', 'weak', 'floor', 'gate', 'lost', 'low_hp', 'popup', 'mounted', 'auto', 'battle', 'wild',
    'special', 'enemy', 'saddle', 'header', 'count', 'single', 'gap', 'frozen', 'slow', 'expired',
    'wrong_turn', 'one_after', 'locked', 'no_hud', 'late_plate', 'late_combat', 'late_counter', 'drift',
    'new_range', 'off_axis', 'double', 'obstacle',
])
def test_013555_two_new_pairs_and_a_checked_rear_are_required(field, monkeypatch, bad):
    ui = field
    ui.mode = bad
    if bad == 'jp':
        monkeypatch.setattr(grass, 'game_lang', lambda: 'jp')
    if bad == 'shift':
        ui.minimap.position = (-3.3, -513.55)
    if bad == 'distance':
        ui.before[1] = dulu.ChestIndicator(SPOTS[1], 6)
    if bad == 'far':
        ui.before[0] = dulu.ChestIndicator(SPOTS[0], 31)
    if bad == 'reference':
        ui.before.pop(0)
    if bad == 'edge':
        monkeypatch.setattr(grass, 'arrow_side', lambda *a: '')
    if bad == 'extra':
        ui.centres.append((586, 260))
    if bad == 'weak':
        ui.fix.similarity = .84
    if bad == 'floor':
        ui.nav_height_here.return_value = 114.
    if bad == 'gate':
        ui.nav_gate_at.return_value = True
    if bad == 'lost':
        ui.fix.local = False
    if bad == 'low_hp':
        ui.hp_ratio.return_value = .7
    if bad == 'popup':
        ui.appear.return_value = True
    if bad == 'mounted':
        ui.is_mounted.return_value = True
    if bad == 'auto':
        ui.is_auto_fighting.return_value = True
    if bad == 'battle':
        ui.is_field_combat.return_value = True
    if bad == 'wild':
        ui.field_kibo_plates.return_value = [object()]
    if bad == 'special':
        ui.field_special_kibo.return_value = 'rare'
    if bad == 'enemy':
        monkeypatch.setattr(grass, 'enemy_bars', lambda _: [1])
    if bad == 'saddle':
        monkeypatch.setattr(grass, '_saddle_colour', lambda _: None)
    if bad == 'header':
        ui.match_white.side_effect = lambda *a, **kw: False
    if bad == 'count':
        escort.OCR_HERD_SCORE.ocr_single_line.return_value = (1, 2, 3)
    if bad == 'expired':
        ui.budget.reached.return_value = True
    if bad == 'new_range':
        ui.after[0] = dulu.ChestIndicator((640, 248), 12)
    if bad == 'off_axis':
        ui.after[0] = dulu.ChestIndicator((713, 248), 9)
    if bad == 'double':
        ui.after *= 2
    if bad == 'obstacle':
        ui.nav_flight_clear_of_gates.return_value = False
    result = grass.recover_first(ui, grass.SECOND if bad == 'other' else grass.FIRST, grass.PEN,
                                 ui.props, EXPECTED, grass.STOP if bad == 'last' else BEFORE, ui.budget)
    if not bad:
        assert result == pytest.approx((.225, -505.593), abs=.02)
        assert ui.map_camera == pytest.approx((32. + grass.GotoController.CONE_OFFSET) % 360.)
        rear = dulu._lineup(grass.STOP, result, grass.PEN)
        assert 1.5 <= math.dist(grass.STOP, rear) <= 4.5
        assert dulu._flank_clearance(grass.STOP, rear, [result]) >= 6.75
        assert escort._herd_count.call_count == escort.OCR_HERD_SCORE.ocr_single_line.call_count == 2
    else:
        assert result is None and ui.map_camera is None
    if bad in (None, 'wrong_turn', 'one_after', 'locked', 'no_hud', 'late_plate', 'late_combat',
               'late_counter', 'drift', 'new_range', 'off_axis', 'double', 'obstacle'):
        ui.joystick.camera_turn.assert_called_once_with(pytest.approx(7.77, abs=.14))
    else:
        ui.joystick.camera_turn.assert_not_called()


@pytest.mark.parametrize('bad', [None, 'locked', 'no_hud', 'late_plate', 'reference'])
def test_013557_first_drive_returns_to_the_normal_counter_loop_only_after_rechecking(field, monkeypatch, bad):
    ui = field
    ui.mode = bad
    ui.minimap.position = BEFORE
    monkeypatch.setattr(dulu, 'game_lang', lambda: 'cn')
    monkeypatch.setattr('tasks.explore.minigames.dulu_overlap.review_overlap', lambda *args: None)
    monkeypatch.setattr(dulu, '_reacquire', Mock(side_effect=[EXPECTED, None, None]))
    steps = []

    def move(ui, here, dest):
        steps.append((here, dest))
        ui.minimap.position = grass.STOP if len(steps) == 1 else dest

    monkeypatch.setattr(dulu, '_step', move)
    delivered = Mock(return_value=False)
    assert not dulu.drive_dulu(ui, grass.FIRST, grass.PEN, props=ui.props, delivered=delivered,
                               budget=ui.budget, reference=grass.THIRD if bad == 'reference' else None)
    assert len(steps) == (2 if bad is None else 1)
    assert delivered.call_count == len(steps) + 1
    if not bad:
        assert steps[1][0] == grass.STOP
        assert 1.5 <= math.dist(*steps[1]) <= 4.5
    if bad == 'reference':
        ui.joystick.camera_turn.assert_not_called()


@pytest.fixture(autouse=True)
def _lock_is_a_lock(monkeypatch):
    """These cases model a real lock. herd_locked's enemy check is covered in test_dulu_markers."""
    from tasks.explore.minigames import dulu as herd, dulu_west

    monkeypatch.setattr(herd, 'herd_locked', lambda ui: ui.is_field_locked_on())
    monkeypatch.setattr(dulu_west, 'herd_locked', lambda ui: ui.is_field_locked_on())
