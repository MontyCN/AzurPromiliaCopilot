"""Reproduce the back-facing quiet openings at three upper 5364 guard stations."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from tasks.explore.minigames import stronghold, stronghold_facing as facing
from tasks.explore.minigames.data import minigame_spec
from tasks.map.resource.resource import bearing
from tasks.map.route.navmesh import LinkPoint
from tasks.map.route.walk import load_walk
from tasks.map.world.world import FAILED, SKIP

STATIONS = {
    20093: ((885.78, 1117.26), (82.9, 85.), -93.6),
    20094: ((676.8, 1319.6), (135.6, 126.6), -126.),
    20320: ((329.35, -108.26), (307.1, 306.7), 88.7),
}


def _session(monkeypatch, pid):
    p, headings, _ = STATIONS[pid]
    spec = minigame_spec(pid)
    ui = Mock()
    ui.nav_walk.side_effect = load_walk
    ui.nav_gate_at.return_value = None
    ui.is_in_main.return_value = ui._has_nav_context.return_value = ui.nav_flight_clear_of_gates.return_value = True
    ui.is_hp_bar.return_value = True
    ui.hp_ratio.return_value = 1.
    ui.field_special_kibo.return_value = None
    ui.field_kibo_plates.return_value = []
    ui.joystick.is_down = False
    for name in ('is_mounted', 'is_flying', 'is_combo', 'is_field_combat', 'is_auto_fighting', 'is_field_locked_on',
                 'is_world_dead', 'is_fly_up_visible', 'nav_interrupted', 'appear'):
        getattr(ui, name).return_value = False
    ui.nav_height_here.side_effect = lambda point: facing._floor(load_walk(101000).mesh, point)
    fix = SimpleNamespace(plane=101000, position=p, local=True, camera=headings[0], inlier=.66, similarity=.96)
    ui.minimap.update.return_value = fix
    ui.current = fix
    ui.now = 1.
    monkeypatch.setattr(facing, 'time', SimpleNamespace(monotonic=lambda: ui.now))
    monkeypatch.setattr(facing, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(facing, 'boss_hp_ratio', lambda _: None)
    monkeypatch.setattr(facing, 'boss_active_layer_ratio', lambda _: None)
    monkeypatch.setattr(facing, '_saddle_colour', lambda _: 'white')
    monkeypatch.setattr(facing, '_close_plate', lambda _: False)
    monkeypatch.setattr(facing, 'enemy_bars', lambda _: [])
    return ui, spec


def _frame(ui, colour, yaw):
    ui.device.image = np.full((720, 1280, 3), 70, np.uint8)
    ui.device.image[120:368, 269:732] = colour
    ui.current.camera = yaw
    ui.now += .57


@pytest.mark.parametrize('pid', STATIONS)
def test_standing_observation_never_replaces_guard_or_combat_checks(monkeypatch, pid):
    ui, spec = _session(monkeypatch, pid)
    review = facing.FirstView.for_site(spec)
    position, headings, expected = STATIONS[pid]
    for i, yaw in enumerate(headings):
        _frame(ui, 30+i*50, yaw)
        assert review.observe(ui, (0, 0), 100.) == (None if i == 0 else 'wait')
    ui.joystick.camera_turn.assert_called_once_with(pytest.approx(expected, abs=1.5))
    _frame(ui, 80, headings[1])
    assert review.observe(ui, (0, 0), 100.) == 'wait'
    for colour in (133, 198):
        _frame(ui, colour, bearing(position, review.guard))
        assert review.observe(ui, (0, 0), 100.) == 'wait'
    assert review.finished
    assert review.observe(ui, (0, 0), 100.) is None
    ui._mg_move_to.assert_not_called()
    ui.field_fight.assert_not_called()
    ui.joystick_hold.assert_not_called()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('bad', [
    'other', 'stale', 'jp', 'unclear', 'wrong_state', 'claimed', 'global', 'off_floor', 'height', 'shift',
    'weak', 'angle', 'opposite', 'no_heading', 'frozen', 'noise', 'gate', 'wall', 'link', 'blocked',
    'mounted', 'locked', 'hp', 'boss', 'bar', 'combo', 'fight', 'held', 'no_hp', 'near', 'wild', 'plate',
    'pop', 'late', 'slow', 'changed_frame',
])
def test_no_turn_without_two_quiet_safe_views(monkeypatch, bad):
    ui, spec = _session(monkeypatch, 20320)
    if bad == 'other':
        spec = minigame_spec(11021)
    if bad == 'stale':
        spec = replace(spec, region=1)
    if bad == 'jp':
        monkeypatch.setattr(facing, 'game_lang', lambda: 'jp')
    review = facing.FirstView.for_site(spec)
    if bad in ('other', 'stale', 'jp'):
        assert review is None
        return
    _frame(ui, 40, 307.)
    assert review.observe(ui, (0, 0), 100.) is None
    _frame(ui, 40 if bad == 'frozen' else 44 if bad == 'noise' else 120, 307.)
    fix = ui.current
    if bad == 'global':
        fix.local = False
    if bad == 'off_floor':
        fix.position = (340.54, -108.82)
    if bad == 'height':
        ui.nav_height_here.side_effect = lambda _: 247.
    if bad == 'shift':
        fix.position = (329.82, -108.26)
    if bad == 'weak':
        fix.inlier = .46
    if bad == 'angle':
        fix.camera = 54.
    if bad == 'opposite':
        fix.camera = 127.
    if bad == 'no_heading':
        fix.camera = None
    if bad == 'gate':
        ui.nav_gate_at.return_value = True
    if bad == 'wall':
        ui.nav_flight_clear_of_gates.return_value = False
    if bad == 'link':
        monkeypatch.setattr(load_walk(101000).mesh, 'route', lambda a, b, **kw: SimpleNamespace(
            status='mesh', points=[LinkPoint(*b, 'drop')]))
    if bad == 'blocked':
        monkeypatch.setattr(load_walk(101000), 'line', lambda *args: SimpleNamespace(
            water=False, steep=False, is_blocked=True))
    if bad == 'mounted':
        ui.is_mounted.return_value = True
    if bad == 'locked':
        ui.is_field_locked_on.return_value = True
    if bad == 'hp':
        ui.hp_ratio.return_value = .95
    if bad == 'boss':
        monkeypatch.setattr(facing, 'boss_hp_ratio', lambda _: .95)
    if bad == 'bar':
        monkeypatch.setattr(facing, 'enemy_bars', lambda _: [1])
    if bad == 'combo':
        ui.is_combo.return_value = True
    if bad == 'fight':
        ui.is_field_combat.return_value = True
    if bad == 'held':
        ui.joystick.is_down = True
    if bad == 'no_hp':
        ui.is_hp_bar.return_value = False
    if bad == 'near':
        monkeypatch.setattr(facing, 'select_targets', lambda *a, **k: [SimpleNamespace(position=(333., -104.))])
    if bad == 'wild':
        ui.field_special_kibo.return_value = 'rare'
    if bad == 'plate':
        ui.field_kibo_plates.return_value = [1]
    if bad == 'pop':
        ui.appear.return_value = True
    if bad == 'late':
        ui.now += 3.
    if bad == 'slow':
        ui.nav_gate_at.side_effect = lambda *a: setattr(ui, 'now', ui.now+.07)
    if bad == 'changed_frame':
        ui.nav_gate_at.side_effect = lambda *a: setattr(ui.device, 'image', ui.device.image.copy())
    state = {'unclear': None, 'wrong_state': (1, 0), 'claimed': (2, 1)}.get(bad, (0, 0))
    review.observe(ui, state, 100.)
    ui.joystick.camera_turn.assert_not_called()
    ui._mg_move_to.assert_not_called()
    ui.field_fight.assert_not_called()


@pytest.mark.parametrize('bad', ['hp', 'drift', 'clock', 'boss', 'lost', 'wild', 'plate', 'held'])
def test_post_turn_drift_or_interruption_stops_the_review(monkeypatch, bad):
    ui, spec = _session(monkeypatch, 20093)
    review = facing.FirstView.for_site(spec)
    for colour in (30, 80):
        _frame(ui, colour, 83.)
        review.observe(ui, (0, 0), 100.)
    ui.joystick.camera_turn.assert_called_once()
    _frame(ui, 145, bearing(ui.current.position, review.guard))
    if bad == 'hp':
        ui.hp_ratio.return_value = .96
    if bad == 'drift':
        ui.current.position = (885.23, 1117.26)
    if bad == 'clock':
        ui.now += 4.
    if bad == 'boss':
        monkeypatch.setattr(facing, 'boss_hp_ratio', lambda _: .80)
    if bad == 'wild':
        ui.field_special_kibo.return_value = 'special'
    if bad == 'plate':
        ui.field_kibo_plates.return_value = [1]
    if bad == 'held':
        ui.joystick.is_down = True
    result = review.observe(ui, None if bad == 'lost' else (0, 0), 100.)
    assert result == (SKIP if bad in ('wild', 'plate') else FAILED)
    ui._mg_move_to.assert_not_called()
    ui.field_fight.assert_not_called()


@pytest.mark.parametrize('bad', [
    None, 'one', 'pre_only', 'post_only', 'late', 'frozen_after', 'lost_objective', 'protected', 'nearby',
])
def test_real_dispatch_discards_prior_state_and_rechecks_after_camera(monkeypatch, bad):
    ui, spec = _session(monkeypatch, 20320)
    point = STATIONS[20320][0]
    guard = spec.object_world_pos(spec.objects_by_tag('monster')[1])
    new_yaw = bearing(point, guard)
    views = [25, 55, 119, 152, 187, 225]
    if bad == 'one':
        views = views[:1]
    if bad == 'pre_only':
        views = views[:2]
    if bad == 'post_only':
        views = views[:4]
    if bad == 'nearby':
        monkeypatch.setattr(facing, 'select_targets', lambda *args, **kw: [SimpleNamespace(position=point)])

    def frames(**kw):
        for i, level in enumerate(views):
            ui.index = i
            _frame(ui, 55 if bad == 'frozen_after' and i > 1 else level, 307. if i < 2 else new_yaw)
            if i == 2:
                if bad == 'late':
                    ui.now += 6.
                if bad == 'protected':
                    ui.field_kibo_plates.return_value = [1]
            yield

    def movement(*args, **kwargs):
        assert ui.index == 5
        return False

    ui.loop.side_effect = frames
    ui._mg_move_to.side_effect = movement
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    monkeypatch.setattr(stronghold, 'time', SimpleNamespace(monotonic=lambda: ui.now))
    monkeypatch.setattr(stronghold, 'enemy_bars', lambda _: [])
    monkeypatch.setattr(stronghold, '_objectives', lambda *args: (
        None if bad == 'lost_objective' and ui.index == 2 else (0, 0)))
    assert stronghold.clear_stronghold(ui, spec) == (SKIP if bad == 'protected' else FAILED)
    if bad is None:
        # 12-20 04:48: at the bird nests a failed walk to the guard is followed by a flight there
        assert [c.kwargs['allow_fly'] for c in ui._mg_move_to.call_args_list] == [False, True]
        assert all(c.args[:2] == (spec.plane, guard) for c in ui._mg_move_to.call_args_list)
    else:
        ui._mg_move_to.assert_not_called()
    assert ui.joystick.camera_turn.call_count == int(bad not in ('one', 'nearby'))
    ui.field_fight.assert_not_called()
    ui.device.click.assert_not_called()
