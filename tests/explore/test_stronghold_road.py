"""Replay the two observed PL11017 departures on the real road mesh."""
import math
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tasks.explore.minigames import stronghold
from tasks.explore.minigames import stronghold_road as road
from tasks.explore.minigames.data import minigame_spec
from tasks.map.resource.resource import bearing
from tasks.map.route.walk import load_walk
from tasks.map.world.world import FAILED, SKIP
from tests.explore.test_stronghold import _scene

WEST = (-735.17, 5.3)
EAST = (-733.2, 7.2)
SOUTHEAST_ARRIVAL = (-733.04, 6.16)
SOUTHEAST_SETTLED = (-733.14, 6.53)


@pytest.fixture
def scene(monkeypatch):
    ui, spec, fix, _ = _scene(monkeypatch, 11017)
    fix.position, fix.camera = WEST, 205.
    ui._has_nav_context.return_value = True
    ui.nav_walk.side_effect = load_walk
    ui.nav_gate_at.return_value = False
    ui.nav_flight_clear_of_gates.return_value = True
    ui.nav_height_here.side_effect = lambda pos: stronghold._dry_height(load_walk(100000).mesh, pos)
    ui.is_mounted.return_value = ui.is_flying.return_value = ui.is_auto_fighting.return_value = False
    ui.camera_set.return_value = True
    monkeypatch.setattr(road, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(road, '_close_plate', lambda _: False)
    monkeypatch.setattr(stronghold, 'progress', Mock(return_value=(2, 0)))
    monkeypatch.setattr(stronghold, '_claim', Mock())

    def frames(**kw):
        assert not kw['skip_first']
        for i in range(2):
            ui.device.image[120:280, 240:420] = i * 75
            yield

    def step(device, heading, duration):
        assert device is ui.device and 0 < duration <= 900
        angle = math.radians(heading + fix.camera + road.GotoController.CONE_OFFSET)
        distance = duration * road.MotionModel.WALK_SPEED / 1000
        x, z = fix.position
        fix.position = x + math.sin(angle) * distance, z + math.cos(angle) * distance

    ui.loop.side_effect = frames
    monkeypatch.setattr(road, 'walk_pulse', Mock(side_effect=step))
    yield ui, spec, fix
    ui._mg_move_to.assert_not_called()
    ui.field_fight.assert_not_called()
    ui.device.click.assert_not_called()
    stronghold._claim.assert_not_called()


@pytest.mark.parametrize('pos,state', [
    (WEST, (2, 0)), (EAST, (3, 0)), (SOUTHEAST_ARRIVAL, (3, 0)), (SOUTHEAST_SETTLED, (3, 0)),
])
def test_11017_stops_on_road_without_crossing_first_spawn(scene, pos, state):
    ui, spec, fix = scene
    fix.position = pos
    stronghold.progress.return_value = state
    guards = [spec.object_world_pos(g) for g in spec.objects_by_tag('monster')]
    assert road.observe_road_guard(ui, spec, pos, state, time.monotonic() + 120.) == 'watch'
    assert 8 < road.walk_pulse.call_count < 24
    assert ui.nav_height_track.call_count == road.walk_pulse.call_count + 1
    path = [call.args[0] for call in ui.nav_height_track.call_args_list]
    if pos in (SOUTHEAST_ARRIVAL, SOUTHEAST_SETTLED):
        assert not road._leg(ui, spec, load_walk(spec.plane), pos, (-730., 9.), guards, [])
        assert path[1][0] > pos[0] + 1. and abs(path[1][1] - pos[1]) < .2
        assert math.dist(path[2], guards[0][:2]) > 2.
    assert min(math.dist(guards[0][:2], p) for p in path) >= min(2., math.dist(guards[0][:2], pos))
    assert all(math.dist(g[:2], p) >= 8. for p in path for g in guards[1:])
    assert 9. <= math.dist(fix.position, guards[1][:2]) <= 10.6
    assert math.dist(fix.position, road.ROAD[-1]) <= .85
    ui.camera_set.assert_called_once_with(bearing(fix.position, guards[1]), threshold=15, trials=2)


@pytest.mark.parametrize('bad', ['wrong_side', 'drift', 'earlier_count', 'gate', 'wild', 'hazard'])
def test_southeast_turn_requires_a_confirmed_departure_and_a_clear_road(scene, monkeypatch, bad):
    ui, spec, fix = scene
    here = SOUTHEAST_SETTLED
    if bad == 'wrong_side':
        here = (-733.5, 6.4)
    fix.position = (-733.32, 6.53) if bad == 'drift' else here
    state = (2, 0) if bad == 'earlier_count' else (3, 0)
    stronghold.progress.return_value = state
    if bad == 'gate':
        ui.nav_flight_clear_of_gates.side_effect = lambda _, a, b: b != (-730.5, 6.5)
    if bad == 'wild':
        ui.field_kibo_plates.side_effect = [[], [object()]]
    if bad == 'hazard':
        hazard = SimpleNamespace(kind='enemy_fixed', position=(-725., 4.))
        monkeypatch.setattr(road, 'select_targets', lambda *a, **k: [hazard])
    assert road.observe_road_guard(ui, spec, here, state, time.monotonic() + 120.) == (
        SKIP if bad == 'wild' else FAILED)
    road.walk_pulse.assert_not_called()
    ui.camera_set.assert_not_called()


@pytest.mark.parametrize('bad', [
    'other', 'jp', 'early', 'treasure', 'wrong_side', 'west_wall', 'no_context', 'low', 'no_mesh', 'ambiguous',
    'gate', 'water', 'jump', 'hazard', 'deadline', 'regressed', 'lost_hud', 'frozen', 'stale', 'mounted',
    'flying', 'popup', 'boss', 'wild', 'special', 'close', 'single_clear', 'advanced', 'combat',
])
def test_11017_no_road_walk_on_bad_first_pair(scene, monkeypatch, bad):
    ui, spec, fix = scene
    state, deadline = (2, 0), time.monotonic() + 120.
    if bad == 'other':
        spec = minigame_spec(11018)
    if bad == 'jp':
        monkeypatch.setattr(road, 'game_lang', lambda: 'jp')
    if bad in ('early', 'treasure'):
        state = (1, 0) if bad == 'early' else (3, 1)
    if bad in ('wrong_side', 'west_wall'):
        fix.position = (-733.5, 6.) if bad == 'wrong_side' else (-753.41, 7.45)
    if bad == 'no_context':
        ui._has_nav_context.return_value = False
    if bad == 'low':
        ui.nav_height_here.side_effect = lambda _: 94.
    if bad == 'no_mesh':
        ui.nav_walk.side_effect = lambda _: None
    if bad == 'ambiguous':
        monkeypatch.setattr(stronghold, '_dry_height', lambda mesh, p: None if p[1] > 16. else 116.5)
    if bad == 'gate':
        ui.nav_flight_clear_of_gates.side_effect = lambda _, a, b: b != road.ROAD[-1]
    if bad == 'water':
        monkeypatch.setattr(load_walk(100000), 'line', lambda *a: SimpleNamespace(water=True))
    if bad == 'jump':
        from tasks.map.route.navmesh import LinkPoint

        def jump(a, b, **kw):
            return SimpleNamespace(status='mesh', points=[LinkPoint(*a, 'jump', .5), b])

        monkeypatch.setattr(load_walk(100000).mesh, 'route', jump)
    if bad == 'hazard':
        hazard = SimpleNamespace(kind='kibo', position=road.ROAD[-1])
        monkeypatch.setattr(road, 'select_targets', lambda *a, **k: [hazard])
    if bad == 'deadline':
        deadline = time.monotonic() + 2.
    if bad in ('lost_hud', 'regressed', 'advanced', 'single_clear'):
        stronghold.progress.side_effect = {
            'lost_hud': [(2, 0), None], 'regressed': [(2, 0), (1, 0)],
            'advanced': [(3, 0), (3, 0)], 'single_clear': [(2, 0), (4, 0)],
        }[bad]
    if bad == 'frozen':
        ui.loop.side_effect = lambda **kw: range(4)
    if bad == 'stale':
        fix.local = False
    if bad == 'mounted':
        ui.is_mounted.return_value = True
    if bad == 'flying':
        ui.is_flying.return_value = True
    if bad == 'popup':
        ui.appear.side_effect = lambda *a: True
    if bad == 'boss':
        monkeypatch.setattr(road, 'boss_hp_ratio', lambda image: .9)
    if bad == 'wild':
        ui.field_kibo_plates.side_effect = [[], [object()]]
    if bad == 'special':
        ui.field_special_kibo.side_effect = [None, 'special']
    if bad == 'close':
        monkeypatch.setattr(road, '_close_plate', lambda image: bool(image[120, 240, 0]))
    if bad == 'combat':
        ui.is_combo.return_value = True
    expected = {'wild': SKIP, 'special': SKIP, 'close': SKIP, 'advanced': 'watch', 'combat': 'watch'}
    assert road.observe_road_guard(ui, spec, fix.position, state, deadline) == expected.get(bad, FAILED)
    road.walk_pulse.assert_not_called()
    ui.camera_set.assert_not_called()


@pytest.mark.parametrize('event', ['stuck', 'displaced', 'lost', 'special', 'encounter', 'count'])
def test_11017_interrupt_after_first_step(scene, event):
    ui, spec, fix = scene
    step = road.walk_pulse.side_effect

    def interrupted(*args):
        if event != 'stuck':
            step(*args)
        if event == 'displaced':
            fix.position = (-736., 10.)
        if event == 'lost':
            fix.position = None
        if event == 'special':
            ui.field_special_kibo.return_value = 'special'
        if event == 'encounter':
            ui.is_field_combat.return_value = True
        if event == 'count':
            stronghold.progress.return_value = (4, 0)

    road.walk_pulse.side_effect = interrupted
    expected = {'special': SKIP, 'encounter': 'watch', 'count': 'watch'}
    assert road.observe_road_guard(ui, spec, WEST, (2, 0), time.monotonic() + 120.) == expected.get(event, FAILED)
    road.walk_pulse.assert_called_once()
    ui.camera_set.assert_not_called()


@pytest.mark.parametrize('position,cleared', [(WEST, 2), (EAST, 3)])
@pytest.mark.parametrize('after', ['skip', 'blocked', 'lost', 'same', 'plate', 'partial', 'single', 'full'])
def test_11017_main_loop_checks_road_once_and_requires_two_full_readings(
        monkeypatch, position, cleared, after):
    from tasks.explore.minigames import camps

    ui, spec, fix, _ = _scene(monkeypatch, 11017)
    fix.position, fix.camera = position, 205.
    ui.is_mounted.return_value = ui.is_flying.return_value = False
    clock = SimpleNamespace(now=0.)
    monkeypatch.setattr(stronghold, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(stronghold, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(stronghold, '_reenter', Mock())
    monkeypatch.setattr(stronghold, '_claim', Mock(return_value=FAILED))
    watch = Mock(return_value={'skip': SKIP, 'blocked': FAILED}.get(after, 'watch'))
    monkeypatch.setattr(road, 'observe_road_guard', watch)
    monkeypatch.setattr(camps, '_close_plate', lambda _: watch.called and after == 'plate')
    # First visit the nest spawn and turn, then observe the road. A
    # successful observation cannot by itself claim or start another walk.
    def frames(**kw):
        for clock.now in (0., 1., 3., 4., 7., 9., 10., 11., 16., 17., 18., 19.):
            yield

    def state(*args):
        if watch.called:
            if after == 'lost':
                return None
            if after == 'full' or (after == 'single' and clock.now == 10.):
                return 4, 0
            if after == 'partial':
                return 3, 0
        return cleared, 0

    ui.loop.side_effect = frames
    monkeypatch.setattr(stronghold, 'progress', state)
    assert stronghold.clear_stronghold(ui, spec) == (SKIP if after in ('skip', 'plate') else FAILED)
    watch.assert_called_once_with(ui, spec, position, (cleared, 0), stronghold.VISIT_SECONDS[11017])
    first = spec.object_world_pos(spec.objects_by_tag('monster')[0])
    assert ui._mg_move_to.call_args_list[0].args[1] == first
    if after in ('blocked', 'same', 'partial', 'single'):
        # 12-20 04:50:54 and 09:52:12: a refused road check, or a watched road still short of 4/4, falls through to
        # the ordinary next spawn (a mesh walk, never down the wall)
        assert ui._mg_move_to.call_count >= 2
        assert all(not c.kwargs.get('allow_fly') for c in ui._mg_move_to.call_args_list)
    else:
        ui._mg_move_to.assert_called_once()
    assert stronghold._claim.call_count == int(after == 'full')
    stronghold._reenter.assert_not_called()
    ui.field_fight.assert_not_called()
    ui.device.click.assert_not_called()
