from types import SimpleNamespace

import pytest

from tasks.explore.minigames.data import minigame_spec, minigame_specs, solve_t08_tile_walk
from tasks.explore.minigames.runner import WorldMinigames
from tasks.explore.minigames.tiles import TileWalk, tile_portals
from tasks.map.world.world import DONE, FAILED


@pytest.mark.parametrize('result, expected', [
    (['arrive'], True), (['arrive', 'arrive'], True), (['arrive', 'timeout'], False),
    (['stuck'], False), (['lost'], False), ([], False), (None, False),
])
def test_walk_and_sprint_stop_on_failed_navigation(result, expected):
    mg = WorldMinigames.__new__(WorldMinigames)
    mg.device = SimpleNamespace(image=None)
    mg.minimap = SimpleNamespace(position=(1, 0))
    mg._mg_target_above_ground = lambda *_: 0.
    mg.NAV_FLY = True
    mg.nav_flying = False
    visits = []

    def walk(wp):
        assert not mg.NAV_FLY
        visits.append(wp)
        return result

    mg._nudge_goto = mg.goto_no_chest_detour = walk
    for speed in ('walk', 'run'):
        assert mg._mg_move_to(100000, (5, 0, 0), speed=speed, allow_fly=False) is expected
    assert mg._mg_sprint_batch(100000, [((5, 0, 0), 1.), ((9, 0, 0), 1.)]) is expected
    assert all(wp.precise for wp in [*visits[:2], *visits[2]])
    assert mg.NAV_FLY


def test_wrong_floor_cannot_be_repaired_by_walking_to_same_horizontal_position():
    mg = WorldMinigames.__new__(WorldMinigames)
    mg.device = SimpleNamespace(image=None)
    mg.minimap = SimpleNamespace(position=(1., 0.))
    mg.nav_height = 20.
    mg._mg_target_above_ground = lambda *_: 45.
    mg.collectible_flight_enabled = lambda _: True
    mg._goto_fly = lambda wp, end: ['unreachable']
    mg.goto_no_chest_detour = lambda wp: pytest.fail('walk on wrong floor')
    assert not mg._mg_move_to(100000, (1., 0., 65.), threshold=0.6)


def _tile_walk(monkeypatch, fixes, pl=10172):
    samples = iter(fixes)
    ui = SimpleNamespace(
        device=SimpleNamespace(image=None),
        loop=lambda **kw: range(len(fixes)),
        minimap=SimpleNamespace(update=lambda *a, **k: next(samples)),
        is_in_main=lambda: True,
    )
    walk = TileWalk(ui, minigame_spec(pl))
    pulses = []
    walk._pulse = lambda heading, duration: pulses.append((heading, duration))
    monkeypatch.setattr('tasks.explore.minigames.tiles.Timer.reached', lambda self: True)
    return walk, pulses


def _fix(x, z, camera=93., similarity=0.95):
    return SimpleNamespace(position=(x, z), camera=camera, similarity=similarity, inlier=0.71)


def test_t08_remeasures_before_advancing_or_correcting(monkeypatch):
    fixes = [_fix(0, 0)] * 2 + [_fix(1.5, 0, similarity=0.3)] * 2 + [_fix(0.7, 0)] * 2 + [_fix(1.5, 0)] * 2
    walk, pulses = _tile_walk(monkeypatch, fixes)
    assert walk._step((1.5, 0, 0), (0, 0, 0))
    assert len(pulses) == 2
    assert pulses[0][0] == 0.
    assert 0.2 <= pulses[1][1] < pulses[0][1] <= 1.3


def test_t08_missing_camera_off_path_and_stalled_tiles(monkeypatch):
    for fix, count in ((_fix(0, 0, camera=None), 0), (_fix(3., 1.), 0), (_fix(0, 0), 3)):
        walk, pulses = _tile_walk(monkeypatch, [fix] * 10)
        assert not walk._step((1.5, 0., 0.), (0., 0., 0.))
        assert len(pulses) == count


def test_t08_waits_for_portal_exit_and_never_steers_across_grid(monkeypatch):
    spec = minigame_spec(20208)
    entry, exit_pos = next(iter(tile_portals(spec).items()))
    for confirmed in (True, False):
        fixes = [_fix(*entry[:2])] * 2
        if confirmed:
            fixes += [_fix(*exit_pos[:2])] * 2
        walk, pulses = _tile_walk(monkeypatch, fixes, spec.id)
        assert walk._step(entry, None) is confirmed
        assert pulses == []


def test_t08_all_catalogue_paths_step_between_adjacent_cells():
    import math

    for spec in minigame_specs(types=[8]):
        path = solve_t08_tile_walk(spec)
        assert path[0] == spec.object_world_pos(spec.objects_by_tag('entry')[0])
        portals = tile_portals(spec)
        for start, end in zip(path, path[1:]):
            assert math.dist(portals.get(start, start)[:2], end[:2]) < 1.8


def test_t04_uses_two_observed_fixes_at_other_gate_without_walking_to_it():
    spec = minigame_spec(20382)
    entry, other = sorted([spec.object_world_pos(o) for o in spec.objects_by_spawner(6021130)],
                           key=lambda p: abs(p[0] - spec.pos[0]))
    mg = WorldMinigames.__new__(WorldMinigames)
    mg.device = SimpleNamespace(image=None)
    mg._mg_dismount = lambda: None
    mg._aim_at_puzzle_target = lambda stop: None
    mg._try_puzzle_grid_slots = lambda *a, **k: False
    mg._mg_settle = lambda *_: None
    mg._mg_trigger_prompt = lambda *a, **k: None
    mg.is_in_main = lambda: True
    walked = []
    mg._mg_move_to = lambda plane, pos, **kw: walked.append(pos) or True
    mg._mg_claim_all_rewards = lambda *a, **k: DONE
    for observed, expected in (([entry, entry], FAILED), ([other, entry], FAILED), ([other, other], DONE)):
        samples = iter(observed)
        mg.loop = lambda **kw: range(2)
        mg.minimap = SimpleNamespace(position=spec.pos[:2], update=lambda *a, **kw: _fix(*next(samples)[:2]))
        assert mg.solve_t04_thunder_gate(spec) == expected
    assert set(walked) == {entry}


def test_mg_claim_does_not_count_harvested_chests_twice():
    mg = WorldMinigames.__new__(WorldMinigames)
    mg.is_in_main = lambda: True
    mg._mg_settle = lambda *_: None
    mg.chest_count = 3

    def harvest(**kwargs):
        mg.chest_count += 1
        return 1

    mg.harvest_nearby_chests = harvest
    assert mg._mg_claim_all_rewards(minigame_spec(20382)) == DONE
    assert mg.chest_count == 4


def test_t08_approaches_the_exposed_edge_before_crossing_the_start():
    import math

    from tasks.explore.minigames.tiles import entry_approach

    for spec in minigame_specs(types=[8]):
        path = solve_t08_tile_walk(spec)
        stage = entry_approach(path)
        if spec.id == 10193:
            assert stage is None
            continue
        assert 1.9 < math.dist(stage[:2], path[0][:2]) < 2.5
        assert all(math.dist(stage[:2], cell[:2]) > 1.4 for cell in path[1:])


def test_t08_counter_rejects_an_extra_tile_or_an_early_reset():
    path = solve_t08_tile_walk(minigame_spec(10172))
    walker = TileWalk(SimpleNamespace(loop=lambda **kw: range(2)), minigame_spec(10172))
    for index, observed, verified in [(1, 2, False), (1, 1, True), (2, 3, False), (4, None, False),
                                      (13, 13, True), (14, None, True)]:
        walker._count = lambda: (observed, 14) if observed is not None else None
        assert walker._progress(path[:index], path, index == len(path)) is verified


def test_t08_route_stops_outside_the_raised_starter_without_changing_record_identity():
    import math

    from tasks.explore.minigames.tiles import tile_route_target

    for spec in minigame_specs(types=[8]):
        original = spec.to_route_target()
        target = tile_route_target(original)
        assert target.key == original.key and target.ref == original.ref
        if spec.id == 10193:
            assert target == original
            continue
        assert all(math.dist(target.position, p[:2]) > 2.5 for p in solve_t08_tile_walk(spec))


@pytest.mark.parametrize('pl', [20385, 20386])
@pytest.mark.parametrize('case', ['direct', 'interrupted', 'wider', 'extra', 'threshold', 'height', 'jp'])
def test_monument_approach_only_brakes_during_a_direct_cn_flight(monkeypatch, pl, case):
    from tasks.explore.collectibles import WorldCollectibles
    from tasks.explore.minigames import runner
    from tasks.map.route.planner import RouteStop

    mg = WorldMinigames.__new__(WorldMinigames)
    if case == 'wider':
        mg.FLY_DASH_REMAIN = 70.
    initial = mg.FLY_DASH_REMAIN
    target = minigame_spec(pl).to_route_target()
    stop = RouteStop(target.position, 'minigame', target=target)
    via = [(701., -80.)] if case == 'extra' else []
    opts = {'threshold': 1.} if case == 'threshold' else {'height': target.height} if case == 'height' else {}
    monkeypatch.setattr(runner, 'game_lang', lambda: 'jp' if case == 'jp' else 'cn')

    def walk(ui, points, dest, **kw):
        assert points == via and dest is stop
        assert ui.FLY_DASH_REMAIN == (55. if case in ('direct', 'interrupted') else initial)
        if case == 'interrupted':
            raise RuntimeError('interrupted')
        return 'timeout'

    monkeypatch.setattr(WorldCollectibles, 'route_walk', walk)
    if case == 'interrupted':
        with pytest.raises(RuntimeError, match='interrupted'):
            mg.route_walk(via, stop, **opts)
    else:
        assert mg.route_walk(via, stop, **opts) == 'timeout'
    assert mg.FLY_DASH_REMAIN == initial
    assert ('FLY_DASH_REMAIN' in vars(mg)) == (case == 'wider')


def test_20401_keeps_the_first_point_within_range_then_uses_the_cage_height(monkeypatch):
    from tasks.explore.collectibles import WorldCollectibles
    from tasks.map.route.planner import RouteStop
    from tasks.map.route.walk import load_walk

    mg = WorldMinigames.__new__(WorldMinigames)
    mg.minimap = SimpleNamespace(plane=101000, position=None)
    target = minigame_spec(20401).to_route_target()
    stop = RouteStop(target.position, 'minigame', target=target)
    grid = load_walk(target.plane)
    mg.nav_walk = lambda pid: grid
    plan = grid.plan((-140.267, 88.819), stop.position, radius=3.6, heights=(248.57, target.height))
    via = plan.points[:-1]
    assert via[-5] == pytest.approx((-119.16, 151.2))
    seen = []

    def walk(ui, waypoints, final, **kwargs):
        seen.append((waypoints, final))
        return 'stuck'

    monkeypatch.setattr(WorldCollectibles, 'route_walk', walk)
    assert mg.route_walk(via, stop) == 'stuck'
    assert seen == [(via[:-4], stop)]
    assert mg.route_walk(via, stop, threshold=1.2) == 'stuck'
    assert seen[-1] == (via, stop)
    assert mg.route_walk(via, stop, height=target.height - 4.) == 'stuck'
    assert seen[-1] == (via, stop)


@pytest.mark.parametrize('case', ['walk', 'interrupt', 'jp', 'unchecked', 'inherited', 'disabled'])
def test_20401_avoids_the_waterfall_shortcut_only_for_a_verified_ground_leg(monkeypatch, case):
    from tasks.explore.collectibles import WorldCollectibles
    from tasks.explore.minigames import cage_route, runner
    from tasks.map.route.planner import RouteStop

    mg = WorldMinigames.__new__(WorldMinigames)
    target = minigame_spec(20401).to_route_target()
    stop = RouteStop(target.position, 'minigame', target=target)
    mg.map_mount = True
    if case != 'inherited':
        mg.NAV_FLY = case != 'disabled'
    via = [(-129., 120.), (-119.16, 151.2), (-118.85, 151.83)]
    monkeypatch.setattr(cage_route, 'cage_landing', lambda *args: None)
    monkeypatch.setattr(runner, 'game_lang', lambda: 'jp' if case == 'jp' else 'cn')
    mg._cage_approach = lambda route, dest: route[:-1]

    def verified(ui, dest, points):
        assert case != 'jp' and dest is stop and points == via[:-1]
        return case != 'unchecked'

    def walk(ui, points, dest, **kw):
        assert dest is stop and points == via[:-1]
        assert ui.map_mount and ui.NAV_FLY == (case in ('jp', 'unchecked'))
        if case == 'interrupt':
            raise RuntimeError('interrupted')
        return 'arrive'

    monkeypatch.setattr(cage_route, 'prefer_cage_walk', verified)
    monkeypatch.setattr(WorldCollectibles, 'route_walk', walk)
    if case == 'interrupt':
        with pytest.raises(RuntimeError, match='interrupted'):
            mg.route_walk(via, stop)
    else:
        assert mg.route_walk(via, stop) == 'arrive'
    assert mg.map_mount and mg.NAV_FLY == (case != 'disabled')
    assert ('NAV_FLY' not in vars(mg)) == (case == 'inherited')


@pytest.mark.parametrize('bad', ['drop', 'lip', 'layer', 'water', 'missing', 'outside'])
def test_t28_approach_preserves_detours_and_uncertain_layers(bad):
    from tasks.map.route.navmesh import WATER_TAG, LinkPoint
    from tasks.map.route.planner import RouteStop

    mg = WorldMinigames.__new__(WorldMinigames)
    target = minigame_spec(20401).to_route_target()
    stop = RouteStop(target.position, 'minigame', target=target)
    via = [(-119.16, 151.20), (-118.85, 151.83), (-119.26, 152.75)]
    if bad == 'drop':
        via[1] = LinkPoint(*via[1], 'drop')
    if bad == 'lip':
        mg._last_fly_lip_target = (via[1], target.height)
    if bad == 'outside':
        via[1] = (-135., 150.)
    mesh = SimpleNamespace(
        vertex_y=[target.height], tags=[0, WATER_TAG if bad == 'water' else 0],
        candidates=lambda *a, **k: [0, 1], contains=lambda *a: bad != 'missing',
        height=lambda t, pos: target.height + (10. if bad == 'layer' and t else 0.),
    )
    mg.nav_walk = lambda pid: SimpleNamespace(mesh=mesh)
    assert mg._cage_approach(via, stop) == via


def test_11003_can_check_the_exit_from_the_measured_trigger_only_on_a_direct_path():
    from tasks.explore.minigames.escort import _quiet_exit_in_reach
    from tasks.map.route.navmesh import LinkPoint
    from tasks.map.route.walk import load_walk

    spec = minigame_spec(11003)
    trigger = spec.object_world_pos(spec.objects_by_tag('trigger02')[0])
    out = spec.object_world_pos(spec.objects_by_tag('outCagePoint')[0])
    here = (-40.81, -310.81)
    ui = SimpleNamespace(nav_walk=load_walk)
    assert _quiet_exit_in_reach(ui, spec, here, trigger, out)
    assert not _quiet_exit_in_reach(ui, spec, (-39.3, -311.), trigger, out)
    assert not _quiet_exit_in_reach(ui, spec, here, trigger, (*out[:2], out[2] + 8.))
    line = SimpleNamespace(is_blocked=False, water=False, steep=False)
    route = SimpleNamespace(status='mesh', points=[out[:2]])
    mesh = SimpleNamespace(vertices=[], vertex_y=[], tags=[], route=lambda *a, **k: route)
    ui.nav_walk = lambda _: SimpleNamespace(mesh=mesh, line=lambda *_: line)
    for bad in ('water', 'steep', 'is_blocked'):
        setattr(line, bad, True)
        assert not _quiet_exit_in_reach(ui, spec, here, trigger, out)
        setattr(line, bad, False)
    for points in ([], [LinkPoint(*out[:2], 'drop')], [here, out[:2]], [here]):
        route.points = points
        assert not _quiet_exit_in_reach(ui, spec, here, trigger, out)


def test_solid_cage_and_npc_use_interaction_range_at_the_route_endpoint():
    from tasks.map.route.planner import RouteStop

    mg = WorldMinigames.__new__(WorldMinigames)
    for pl, expected in [(10236, 3.5), (12039, 2.6), (11006, 3.6), (20040, 2.6), (10172, mg.STOP_THRESHOLD)]:
        target = minigame_spec(pl).to_route_target()
        assert mg.route_threshold(RouteStop(target.position, 'minigame', target=target)) == expected


@pytest.mark.parametrize('fixes, visible, result', [
    ([True, True], [False, False], True),
    ([True, False], [False], None),
    ([True, True, True], [False, None, False], None),
    ([True, True], [True, True], False),
])
@pytest.mark.usefixtures('slow_looks')
def test_challenge_icon_needs_consecutive_fresh_absences(monkeypatch, fixes, visible, result):
    from tasks.map.route.planner import RouteStop

    spec = minigame_spec(62097)
    target = spec.to_route_target()
    stop = RouteStop(target.position, 'minigame', target=target)
    mg = WorldMinigames.__new__(WorldMinigames)
    mg.device = SimpleNamespace(stuck_record_add=lambda _: None, image=None)
    pos = (spec.pos[0] + 12., spec.pos[1])
    updates = iter(_fix(*pos) if good else SimpleNamespace(position=None) for good in fixes)
    mg.minimap = SimpleNamespace(position=pos, update=lambda _: next(updates))
    mg.is_in_main = lambda: True
    mg.goto_no_chest_detour = lambda wp: ['arrive']
    mg._has_nav_context = lambda: False
    mg.loop = lambda **kwargs: range(len(fixes))
    detections = iter(visible)
    monkeypatch.setattr('tasks.map.minimap.radar.minimap_check_target_icon', lambda *args: next(detections))
    assert mg._verify_minimap_icon_cleared(stop) is result


@pytest.mark.parametrize('count, allowed', [(None, True), ((1, 14), True), ((2, 14), False)])
def test_t08_raised_edge_recovery_only_before_the_first_tile(monkeypatch, count, allowed):
    walker, _ = _tile_walk(monkeypatch, [_fix(0., 0.)] * 6 + [_fix(1.2, 0.)] * 2)
    walker.ui.is_mounted = walker.ui.is_flying = lambda: False
    walker._count = lambda: count
    pulses = []
    walker._pulse = lambda heading, duration, hop=False: pulses.append(hop)
    assert walker._step((1.2, 0., 0.), None) is allowed
    assert pulses == ([False, False, True] if allowed else [False, False])


def test_nearby_interaction_rechecks_drift_after_dismount():
    import numpy as np

    mg = WorldMinigames.__new__(WorldMinigames)
    mg.device = SimpleNamespace(image=np.zeros((1, 1, 3)), screenshot=lambda: None)
    mg.minimap = SimpleNamespace(position=(1., 0.), update=lambda *a, **k: _fix(4.5, 0.))
    mg.is_in_main = lambda: True
    mg.nav_flying = False
    mg._mg_target_above_ground = lambda *_: 0.
    calls = []
    mg._nudge_goto = lambda wp: calls.append(wp.position) or ['timeout']
    assert not mg._mg_move_to(100000, (1., 0., 0.), speed='walk', allow_fly=False)
    assert calls == [(1., 0.)]


def _bridge_session():
    import numpy as np

    from tasks.map.route.planner import RouteStop
    from tasks.map.route.walk import load_walk

    mg = WorldMinigames.__new__(WorldMinigames)
    target = minigame_spec(11010).to_route_target()
    mg.minimap = SimpleNamespace(plane=target.plane, position=(-77.7, 448.3))
    mg.minimap.update = lambda *a, **k: SimpleNamespace(
        plane=target.plane, position=mg.minimap.position, local=True, similarity=.97, inlier=.73)
    mg.nav_walk = lambda plane=target.plane: load_walk(plane)
    mg.nav_gates_closed = lambda *a: []
    mg.nav_gate_at = lambda *a: None
    mg.nav_flying = False
    mg.nav_fly_has_stamina = False
    mg._nav_fly_plane_confirmed = {target.plane}
    mg.map_mount = True
    mg.nav_height_set(129.33, mg.minimap.position)
    mg.device = SimpleNamespace(image=np.zeros((720, 1280, 3), np.uint8))
    mg.loop = lambda **kwargs: range(2)
    mg.is_in_main = lambda: True
    mg.appear = mg.is_field_combat = mg.is_combo = mg.is_auto_fighting = lambda *a: False
    mg.is_mounted = mg.is_flying = lambda: False
    mg.field_kibo_plates = lambda: []
    mg.field_special_kibo = mg._mg_dismount = lambda: None
    return mg, RouteStop(target.position, 'minigame', target=target)


def test_t28_11010_real_bridge_and_valley_need_different_directed_routes():
    from tasks.explore.minigames import cage_route

    mg, stop = _bridge_session()
    mesh = mg.nav_walk().mesh
    here = (-63.7, 368.12)  # 14:26:19, 25.89 m from the cage horizontally.
    assert cage_route._floor(mesh, here) is None
    assert cage_route._floor(mesh, (-64.3, 364.)) is None
    lengths = []
    for level in (140.24, 161.93):
        plan = mesh.route(here, stop.position, radius=3.6, heights=(level, stop.target.height))
        assert plan.status == 'mesh'
        lengths.append(mg.nav_walk().length(here, plan.points))
    assert lengths == pytest.approx((183.3, 35.), abs=.25)
    mg.minimap.position = here
    assert cage_route.cage_landing(mg, stop) is None


@pytest.mark.parametrize('lang, expected, height', [
    ('cn', (-91., 354.5), 163.20), ('jp', (-89.70, 355.03), 162.68),
])
def test_t28_11010_real_lip_has_a_hidden_ridge_and_a_clear_alternative(monkeypatch, lang, expected, height):
    from tasks.explore.minigames import cage_route

    monkeypatch.setattr(cage_route, 'game_lang', lambda: lang)
    mg, stop = _bridge_session()
    target = stop.target
    grid = mg.nav_walk()
    start = mg.minimap.position
    assert mg._nav_target_has_roof(target.plane, stop.position, height=target.height)
    lip, lip_y, _ = mg.world_open_air_lip(target.plane, stop.position, target.height, radius=3.6)
    assert lip == pytest.approx((-67.87, 336.67), abs=.02)
    assert not cage_route._clear_flight(mg, target.plane, grid.mesh, start, lip, lip_y)
    pad, y = cage_route.cage_landing(mg, stop)
    assert pad == pytest.approx(expected, abs=.05)
    assert y == pytest.approx(height, abs=.05)
    assert cage_route._clear_pad(grid, pad, y)
    assert cage_route._clear_flight(mg, target.plane, grid.mesh, start, pad, y)
    assert cage_route._walk_in(mg, grid, pad, y, target)
    assert not mg._nav_target_has_roof(target.plane, pad, height=y)


@pytest.mark.parametrize('bad', [
    'unknown', 'glider', 'ground', 'no_flight', 'old_lip', 'no_roof', 'gate', 'flying', 'combat', 'popup',
    'shiny', 'wild', 'wrong_plane', 'global', 'moving', 'missing', 'lower_layer', 'stale_height', 'no_lip',
])
def test_t28_bridge_never_overrides_an_unsafe_or_unconfirmed_approach(bad):
    from tasks.explore.minigames import cage_route

    mg, stop = _bridge_session()
    if bad == 'unknown':
        mg._fly_plane_confirmed_set().clear()
    elif bad == 'glider':
        mg.nav_fly_has_stamina = True
    elif bad == 'ground':
        mg._collect_aerial_pass = False
    elif bad == 'no_flight':
        mg.nav_fly_allowed = lambda plane: False
    elif bad == 'old_lip':
        mg._last_fly_lip_target = ((1., 1.), 100.)
    elif bad == 'no_roof':
        mg._nav_target_has_roof = lambda *a, **k: False
    elif bad == 'gate':
        mg.nav_gate_at = lambda *a: object()
    elif bad == 'flying':
        mg.is_flying = lambda: True
    elif bad == 'combat':
        mg.is_field_combat = lambda: True
    elif bad == 'popup':
        mg.appear = lambda *a: True
    elif bad == 'shiny':
        mg.field_special_kibo = lambda: 'shiny'
    elif bad == 'wild':
        mg.field_kibo_plates = lambda: [object()]
    elif bad in ('wrong_plane', 'global', 'moving', 'missing'):
        positions = iter([(-77.7, 448.3), (-78.9, 448.4)]) if bad == 'moving' else iter([mg.minimap.position] * 2)
        mg.minimap.update = lambda *a, **k: SimpleNamespace(
            plane=101000 if bad == 'wrong_plane' else 100000, local=bad != 'global',
            position=None if bad == 'missing' else next(positions), similarity=.97, inlier=.7)
    elif bad == 'lower_layer':
        mg.minimap.position = (-72.7, 387.3)
    elif bad == 'stale_height':
        mg.nav_height_set(170., mg.minimap.position)
    elif bad == 'no_lip':
        mg.world_open_air_lip = lambda *a, **kw: None
    assert cage_route.cage_landing(mg, stop) is None


@pytest.mark.parametrize('bad', ['wall', 'unknown', 'nonfinite'])
def test_t28_landing_rejects_an_unsafe_or_unknown_chord(bad):
    from tasks.explore.minigames import cage_route

    mg, stop = _bridge_session()
    mg.nav_flight_clear_of_gates = lambda *a: bad != 'wall'
    mg.nav_flight_profile = lambda *a: (129.33, 162.68, None if bad == 'unknown' else float('nan'))
    assert not cage_route._clear_flight(mg, stop.target.plane, mg.nav_walk().mesh, mg.minimap.position,
                                        (-89.7, 355.03), 162.68)


@pytest.mark.parametrize('bad', ['water', 'steep', 'blocked', 'jump', 'grid', 'gate', 'wrong_floor'])
def test_t28_landing_requires_a_clean_same_layer_walk_in(bad):
    from tasks.explore.minigames import cage_route
    from tasks.map.route.navmesh import LinkPoint

    mg, stop = _bridge_session()
    mg.nav_flight_clear_of_gates = lambda *a: bad != 'gate'
    line = SimpleNamespace(is_blocked=bad == 'blocked', water=bad == 'water', steep=bad == 'steep')
    end = LinkPoint(*stop.position, 'jump') if bad == 'jump' else stop.position
    plan = SimpleNamespace(status='grid' if bad == 'grid' else 'mesh', points=[end])
    mesh = SimpleNamespace(candidates=lambda pt: [0], contains=lambda *a: True, tags=[0],
                           height=lambda *a: stop.target.height + (7. if bad == 'wrong_floor' else 0.))
    walk = SimpleNamespace(mesh=mesh, length=lambda *a: 5., line=lambda *a: line, plan=lambda *a, **k: plan)
    assert not cage_route._walk_in(mg, walk, (-60., 341.), stop.target.height, stop.target)


@pytest.mark.parametrize('lang', ['cn', 'jp'])
@pytest.mark.parametrize('status,landed,expected', [
    ('timeout', True, 'timeout'), ('arrive', False, 'stuck'), ('arrive', True, 'arrive'),
])
def test_t28_landing_is_a_via_only_and_replans_on_foot(monkeypatch, status, landed, expected, lang):
    from tasks.explore.collectibles import WorldCollectibles
    from tasks.explore.minigames import cage_route, runner

    mg, stop = _bridge_session()
    pad, y = (-89.7, 355.03), 162.68
    monkeypatch.setattr(cage_route, 'cage_landing', lambda *a: (pad, y))
    monkeypatch.setattr(runner, 'game_lang', lambda: lang)
    calls = []
    initial = mg.FLY_DASH_REMAIN

    def walk(ui, waypoints, final, **kw):
        calls.append(final)
        assert not waypoints
        if final.is_via:
            assert final.position == pad and kw == {'threshold': 2., 'height': y}
            assert ui.FLY_DASH_REMAIN == (max(72., initial) if lang == 'cn' else initial)
            ui.minimap.position = pad if landed else (-63.7, 368.12)
            return status
        assert lang == 'jp'
        assert final == stop and not ui.map_mount
        assert ui.nav_height_here(pad) == pytest.approx(y, abs=.05)
        return 'arrive'

    def precise(ui, dest):
        assert lang == 'cn' and dest is stop and not ui.map_mount
        assert ui.FLY_DASH_REMAIN == initial
        assert ui.nav_height_here(pad) == pytest.approx(y, abs=.05)
        calls.append(dest)
        return 'arrive'

    monkeypatch.setattr(cage_route, 'walk_to_covered_cage', precise)
    monkeypatch.setattr(WorldCollectibles, 'route_walk', walk)
    assert mg.route_walk([(-72.7, 387.3)], stop) == expected
    assert len(calls) == (2 if expected == 'arrive' else 1)
    assert mg.map_mount and not mg.chest_count
    assert mg.FLY_DASH_REMAIN == initial and 'FLY_DASH_REMAIN' not in vars(mg)


def test_11010_interrupted_flight_preserves_a_wider_braking_margin(monkeypatch):
    from tasks.explore.collectibles import WorldCollectibles
    from tasks.explore.minigames import cage_route

    mg, stop = _bridge_session()
    mg.FLY_DASH_REMAIN = 85.
    monkeypatch.setattr(cage_route, 'cage_landing', lambda *a: ((-89.7, 355.03), 162.68))

    def interrupted(ui, *args, **kw):
        assert ui.FLY_DASH_REMAIN == 85.
        raise RuntimeError('interrupted')

    monkeypatch.setattr(WorldCollectibles, 'route_walk', interrupted)
    with pytest.raises(RuntimeError, match='interrupted'):
        mg.route_walk([], stop)
    assert mg.map_mount and mg.FLY_DASH_REMAIN == 85.


def test_t28_no_candidate_preserves_the_original_route_and_does_not_retry_from_a_failure(monkeypatch):
    from tasks.explore.collectibles import WorldCollectibles
    from tasks.explore.minigames import cage_route
    from tasks.map.route.navmesh import LinkPoint

    mg, stop = _bridge_session()
    checks = []
    monkeypatch.setattr(cage_route, 'cage_landing', lambda *a: checks.append(a))
    seen = []
    monkeypatch.setattr(WorldCollectibles, 'route_walk',
                        lambda ui, via, end, **kw: seen.append((via, end, kw)) or 'timeout')
    for via, kwargs in [([], {}), ([LinkPoint(-80., 394., 'drop')], {}), ([], {'threshold': 2.}), ([], {'height': 9.})]:
        assert mg.route_walk(via, stop, **kwargs) == 'timeout'
        assert seen[-1][:2] == (via, stop)
    assert len(checks) == 1
    assert len(seen) == 4
