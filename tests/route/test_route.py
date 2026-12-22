"""
Route planner: walk grid, tour order, legs and bookkeeping on synthetic grids, and the real plans of the
game data (tasks/map/route, assets/map/<plane>/{objects,walk}.*).
"""
import math
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import numpy as np

from module.config.config_file import ConfigFile
import pytest

from tasks.map.keywords import MapLabel, MapPlane, Teleport
from tasks.map.route.objects import load_objects
from tasks.map.route.planner import RouteStop, joined, order_tour, plan_route, usable_teleports
from tasks.map.route.record import NEVER, RouteRecord, next_daily_reset, respawn_time
from tasks.map.route.target import RouteTarget, select_targets
from tasks.map.route.walk import BLOCKED, LAND, NEAR, OBSTACLE, ROAD, SNAP_M, WATER, WalkGrid, load_walk

UTC8 = timezone(timedelta(hours=8))


@dataclass
class FakeTeleport:
    id: int
    landing: tuple
    arrival_plane_id: int = 1
    is_gate: bool = False
    cn: str = ''


def synthetic_grid():
    """100 x 100 cells of 2 m, origin (0, 200): x 0..200, z 0..200. A wall at x 100..104 with a gap at the
    north, a lake at x 40..70, z 40..70"""
    classes = np.full((100, 100), LAND, np.uint8)
    classes[10:100, 50:52] = BLOCKED          # wall: rows 10.., z below 180
    classes[65:80, 20:35] = WATER              # lake: x 40..70, z 40..70
    return WalkGrid(classes, cell=2., origin=(0., 200.), plane=1)


def target(x, z, ident, kind='ore', plane=1, reborn='2'):
    return RouteTarget(position=(x, z), kind=kind, object_id=ident, spawner=1, plane=plane, reborn=reborn)


def walked(a, points):
    length, here = 0., a
    for point in points:
        length += math.hypot(point[0] - here[0], point[1] - here[1])
        here = point
    return length


"""
Walk grid
"""


def test_line_checks():
    grid = synthetic_grid()
    open_line = grid.line((10, 190), (90, 190))
    assert open_line.is_straight and not open_line.is_blocked
    assert open_line.length == pytest.approx(80) and open_line.cost == pytest.approx(80, rel=0.01)
    wall = grid.line((80, 100), (120, 100))
    assert wall.is_blocked and math.isinf(wall.cost) and wall.blocked == pytest.approx(4, abs=1)
    lake = grid.line((30, 55), (80, 55))
    assert not lake.is_blocked and lake.water == pytest.approx(30, abs=2) and not lake.is_straight
    # Outside the grid is blocked
    assert grid.line((10, 10), (-50, 10)).is_blocked


def test_detours():
    grid = synthetic_grid()
    # Straight line on land: one point
    assert grid.path((10, 190), (90, 190)) == [(90., 190.)]
    # Through the wall: around its northern gap, every leg of the detour is unblocked
    a, b = (80., 100.), (120., 100.)
    via = grid.path(a, b)
    assert via[-1] == b and len(via) >= 2
    here = a
    for point in via:
        assert not grid.line(here, point).is_blocked
        here = point
    assert max(z for _, z in via) >= 180
    # Around the lake when that is cheaper than swimming
    a, b = (35., 55.), (75., 55.)
    via = grid.path(a, b)
    assert grid.path_cost(a, via) < grid.line(a, b).cost
    assert all(grid.line(p, q).water < 5 for p, q in zip([a] + via, via))
    # A closed target: no plan, and no blind line to walk either
    closed = synthetic_grid()
    closed.classes[0:10, 50:52] = BLOCKED
    closed._cost = None
    assert closed.path((80., 100.), (120., 100.)) == []
    assert closed.plan((80., 100.), (120., 100.))[1:] == ('no_route', 'grid')


def test_vectorised_costs_match_lines():
    grid = synthetic_grid()
    rng = np.random.default_rng(3)
    a = rng.uniform(5, 195, (50, 2))
    b = rng.uniform(5, 195, (50, 2))
    single = [grid.line_costs([p], [q])[0] for p, q in zip(a, b)]
    lines = [grid.line(p, q).cost for p, q in zip(a, b)]
    assert np.allclose(single, lines, rtol=1e-5)


def test_learn(tmp_path):
    grid = synthetic_grid()
    # Walked ground is cheaper, a walked track through the wall does not open it: the wall is the game's geometry,
    # positions next to a wall are 1-2 m off
    assert grid.learn([(80, 100), (90, 100), (100, 100), (110, 100), (120, 100)]) > 0
    assert grid.line((80, 100), (120, 100)).is_blocked
    assert grid.cost[50, 45] < 1 and math.isinf(grid.cost[50, 50])
    # Jumps of a teleport are not joined
    assert grid.learn([(10, 10), (190, 190)]) == 0
    file = ConfigFile('apc', 'walk_1', folder=str(tmp_path))
    file.save(grid.learned())
    fresh = synthetic_grid()
    assert fresh.load_learned(file.load()) == int(grid.walked.sum())
    assert fresh.cost[50, 45] < 1 and fresh.line((80, 100), (120, 100)).is_blocked


"""
Tour and legs
"""


def test_order_tour():
    rng = np.random.default_rng(5)
    points = rng.uniform(0, 1000, (60, 2))
    d = np.hypot(points[:, None, 0] - points[None, :, 0], points[:, None, 1] - points[None, :, 1])
    tour = order_tour(d, start=0)
    assert tour[0] == 0 and sorted(tour) == list(range(60))
    nn = order_tour(d, start=0, passes=0)
    length = sum(d[a, b] for a, b in zip(tour, tour[1:]))
    assert length <= sum(d[a, b] for a, b in zip(nn, nn[1:])) + 1e-6
    # Points on a line are visited in order
    line = np.array([[x, 0.] for x in (0, 50, 10, 40, 20, 30)])
    d = np.abs(line[:, None, 0] - line[None, :, 0])
    assert [line[k][0] for k in order_tour(d)] == [0, 10, 20, 30, 40, 50]

    # Exact Held-Karp (n <= 16): matches brute-force global optimum on asymmetric directed costs
    import itertools
    rng2 = np.random.default_rng(19)
    asym = rng2.uniform(5.0, 100.0, (9, 9))
    np.fill_diagonal(asym, 0.0)
    exact = order_tour(asym, start=0)
    exact_len = sum(asym[a, b] for a, b in zip(exact, exact[1:]))
    brute_len = min(
        sum(asym[a, b] for a, b in zip((0,) + p, p))
        for p in itertools.permutations(range(1, 9))
    )
    assert exact_len == pytest.approx(brute_len, abs=1e-9)

    # Large open path (n=25): Or-opt + multi-start strictly improves over NN + pure 2-opt
    from tasks.map.route.planner import _nn_tour, _refine_2opt
    pts25 = rng2.uniform(0, 1000, (25, 2))
    d25 = np.hypot(pts25[:, None, 0] - pts25[None, :, 0], pts25[:, None, 1] - pts25[None, :, 1])
    old25 = _refine_2opt(d25, _nn_tour(d25, start=0), passes=30)
    new25 = order_tour(d25, start=0)
    assert sum(d25[a, b] for a, b in zip(new25, new25[1:])) <= sum(d25[a, b] for a, b in zip(old25, old25[1:])) + 1e-9


def test_plan_synthetic():
    grid = synthetic_grid()
    teleports = [FakeTeleport(1, (20., 180.)), FakeTeleport(2, (180., 20.)), FakeTeleport(3, (5., 5.), is_gate=True),
                 FakeTeleport(4, (100., 100.), arrival_plane_id=2)]
    assert [t.id for t in usable_teleports(1, teleports)] == [1, 2]
    west = [target(20 + 3 * k, 160, k) for k in range(5)]
    east = [target(150 + 3 * k, 40, 10 + k) for k in range(5)]
    other = target(10, 10, 99, plane=2)
    plan = plan_route(west + east + [other], teleports, walk=grid, plane=1)
    assert plan.unreachable == [other]
    assert {leg.teleport.id: len(leg.targets) for leg in plan.legs} == {1: 5, 2: 5}
    assert sorted(t.object_id for t in plan.targets) == sorted(t.object_id for t in west + east)
    for leg in plan.legs:
        assert isinstance(leg.stops[0], RouteStop)
        assert leg.length == pytest.approx(walked(leg.start, [s.position for s in leg.stops]))
    stats = plan.stats()
    assert stats['legs'] == 2 and stats['targets'] == 10 and stats['blocked_share'] == 0
    # A target behind the wall from its landing gets via points around it
    plan = plan_route([target(120, 100, 50)], [FakeTeleport(1, (80., 100.))], walk=grid, plane=1)
    stops = plan.legs[0].stops
    assert stops[-1].kind == 'ore' and any(s.is_via for s in stops)
    assert plan_route([target(1, 1, 1)], [], walk=grid, plane=1).unreachable


def test_leg_bounds():
    grid = WalkGrid(np.full((100, 100), LAND, np.uint8), cell=10., origin=(0., 1000.), plane=1)
    teleports = [FakeTeleport(1, (500., 500.)), FakeTeleport(2, (520., 500.))]
    # 40 targets around the landings: legs of at most 10 targets
    near = [target(500 + 10 * (k % 8), 520 + 10 * (k // 8), k) for k in range(40)]
    plan = plan_route(near, teleports, walk=grid, plane=1, max_leg_stops=10)
    assert all(len(leg.targets) <= 10 for leg in plan.legs) and len(plan.targets) == 40
    # A remote cluster 400 m away is walked in one leg: going back to a landing would not get closer
    remote = [target(500 + 5 * k, 900 + 2 * k, 100 + k) for k in range(30)]
    plan = plan_route(remote, teleports, walk=grid, plane=1, max_leg_length=450., max_leg_stops=10)
    assert len(plan.legs) == 1 and len(plan.targets) == 30


"""
Bookkeeping
"""


def unix(*args):
    return datetime(*args, tzinfo=UTC8).timestamp()


def test_respawn_rules():
    before, after = unix(2026, 12, 2, 3, 59), unix(2026, 12, 2, 4, 1)
    assert next_daily_reset(before) == unix(2026, 12, 2, 4, 0)
    assert next_daily_reset(after) == unix(2026, 12, 3, 4, 0)
    assert respawn_time('2', after) == unix(2026, 12, 3, 4, 0)
    assert respawn_time('5|1|4', after) == unix(2026, 12, 3, 4, 0)
    assert respawn_time('1|86400', after) == after + 86400
    assert respawn_time('6|600', after) == after + 600
    assert respawn_time('', after, 'chest') == NEVER
    assert respawn_time('', after, 'kibo') == unix(2026, 12, 3, 4, 0)


def test_record(tmp_path):
    file = ConfigFile('apc', 'route', folder=str(tmp_path / 'config'))
    record = RouteRecord(file)
    now = unix(2026, 12, 2, 10, 0)
    ore, chest, camp = target(1, 1, 1), target(2, 2, 2, kind='chest', reborn=''), target(3, 3, 3, 'enemy_fixed',
                                                                                         reborn='6|600')
    record.done(ore, now)
    record.done(chest, now)
    record.done(camp, now)
    assert record.filter([ore, chest, camp], now + 60) == []
    assert record.filter([ore, chest, camp], now + 601) == [camp]
    assert record.filter([ore, chest, camp], unix(2026, 12, 3, 4, 0)) == [ore, camp]
    # Failures: retried after 30 min, after 3 in a row it waits for the respawn
    missing = target(4, 4, 4)
    record.failed(missing, now)
    assert not record.available(missing, now + 60) and record.available(missing, now + 1801)
    record.failed(missing, now)
    record.failed(missing, now)
    assert not record.available(missing, now + 1801) and record.available(missing, unix(2026, 12, 3, 4, 0))
    record.save(now)
    again = RouteRecord(file)
    assert len(again) == 4 and not again.available(chest, now + 10 ** 7)
    # What was taken stays in the record after it is back, available again, with its count
    again.save(unix(2026, 12, 3, 5, 0))
    kept = RouteRecord(file)
    assert set(kept.entries) == {ore.key, chest.key, camp.key, missing.key}
    assert kept.available(ore, unix(2026, 12, 3, 5, 0)) and kept.entries[ore.key]['taken'] == 1


def test_a_stop_that_keeps_failing_waits_longer_each_time(tmp_path):
    record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
    now = unix(2026, 12, 2, 10, 0)
    stop = target(7, 7, 7, kind='chest', reborn='')
    record.failed(stop, now)
    assert not record.available(stop, now + 1799) and record.available(stop, now + 1801)
    record.failed(stop, now)
    assert not record.available(stop, now + 3500) and record.available(stop, now + 3601)
    # A target that never respawns is looked at again the next day, not every half hour
    record.failed(stop, now)
    assert not record.available(stop, now + 86000) and record.available(stop, now + 86401)


def test_record_learns(tmp_path, monkeypatch):
    import tasks.map.route.record as module
    data = {'version': 'resources 1'}
    monkeypatch.setattr(module, 'plane_data', lambda plane: data['version'])
    record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
    niche, known, fresh = target(1, 1, 1), target(2, 2, 2), target(3, 3, 3)
    day1, day2 = unix(2026, 12, 2, 10, 0), unix(2026, 12, 3, 10, 0)
    # Failed on one day: tried again, weighs less
    record.failed(niche, day1)
    assert record.available(niche, day1 + 1801) and record.weight(niche) == 0.6
    # Failed again the next server day: unreachable for 14 days, plans leave it out
    record.failed(niche, day2)
    assert record.entries[niche.key]['status'] == 'unreachable' and record.entries[niche.key]['days'] == [
        module.server_day(day1), module.server_day(day2)]
    assert not record.available(niche, day2 + 13 * 86400) and record.available(niche, day2 + 14 * 86400 + 1)
    assert record.filter([niche, fresh], day2 + 86400) == [fresh]
    # Until the game data of its plane changes
    data['version'] = 'resources 2'
    assert record.available(niche, day2 + 86400)
    # Taken in between: the failed days start over
    record.done(known, day1)
    record.failed(known, unix(2026, 12, 3, 5, 0))
    record.done(known, unix(2026, 12, 3, 6, 0))
    record.failed(known, unix(2026, 12, 4, 6, 0))
    assert record.entries[known.key]['status'] == 'failed' and record.entries[known.key]['taken'] == 2
    record.done(known, unix(2026, 12, 4, 7, 0))
    assert (record.weight(known), record.weight(fresh)) == (1.5, 1.)
    # Two failures on one day are not two days
    same = target(4, 4, 4)
    record.failed(same, day1)
    record.failed(same, day1 + 3600)
    assert record.entries[same.key]['status'] == 'failed'
    data['version'] = 'resources 1'
    assert record.summary([niche, known, fresh, same], day2 + 86400) == {
        'available': 2, 'waiting': 1, 'unreachable': 1, 'known': 1}
    # A wild kibo spot reached without a kibo is empty that day, not unreachable; the walks that did not get there
    # count
    spot = target(5, 5, 5, kind='kibo', reborn='')
    record.failed(spot, day1, reached=True)
    record.failed(spot, day2, reached=True)
    assert record.entries[spot.key]['status'] == 'failed' and 'days' not in record.entries[spot.key]
    assert record.weight(spot) == 1. and record.available(spot, unix(2026, 12, 4, 4, 1))
    record.failed(spot, day1)
    record.failed(spot, day2)
    assert record.entries[spot.key]['status'] == 'unreachable'
    # Other targets reached and not usable count: a node in a rock niche shows no row
    record.failed(fresh, day1, reached=True)
    record.failed(fresh, day2, reached=True)
    assert record.entries[fresh.key]['status'] == 'unreachable'


def test_minigame_solver_failure_clears_failed_walk_days_but_keeps_backoff(tmp_path):
    record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
    stop = target(45, 10, 20, kind='minigame', reborn='')
    now = unix(2026, 12, 2, 10, 0)
    record.failed(stop, now)
    record.failed(stop, now + 86400, reached=True)
    assert record.entries[stop.key]['status'] == 'failed' and 'days' not in record.entries[stop.key]
    assert not record.available(stop, now + 86400 + 3599)
    record.failed(stop, now + 2 * 86400, reached=True)
    assert not record.available(stop, now + 3 * 86400 - 1)
    assert record.available(stop, now + 3 * 86400)
    record.failed(stop, now + 3 * 86400)
    record.failed(stop, now + 4 * 86400)
    assert record.entries[stop.key]['status'] == 'unreachable'


def test_record_skipped_cooldown_never_unreachable(tmp_path):
    from tasks.map.route.record import SKIPPED_RETRY
    record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
    puzzle = target(9, 10, 20, kind='kibo_puzzle', reborn='')
    day1, day2 = unix(2026, 12, 2, 10, 0), unix(2026, 12, 3, 10, 0)
    record.skipped(puzzle, day1)
    assert record.entries[puzzle.key]['status'] == 'skipped'
    assert not record.available(puzzle, day1 + SKIPPED_RETRY - 1)
    assert record.available(puzzle, day1 + SKIPPED_RETRY + 1)
    # Skipping across multiple days never marks a puzzle permanently unreachable
    record.skipped(puzzle, day2)
    assert record.entries[puzzle.key]['status'] == 'skipped'
    assert 'days' not in record.entries[puzzle.key]
    assert record.available(puzzle, day2 + SKIPPED_RETRY + 1)

    # Empty periodic wild kibo_egg nests rest until the next 04:00 daily server reset
    egg = target(10, 30, 40, kind='kibo_egg', reborn='1|252000')
    record.skipped(egg, day1)
    next_reset = unix(2026, 12, 3, 4, 0)
    assert not record.available(egg, day1 + SKIPPED_RETRY + 60)
    assert not record.available(egg, next_reset - 1)
    assert record.available(egg, next_reset + 1)


"""
Real data
"""


def test_select_targets():
    chests = select_targets(100000, categories=['chest'])
    assert len(chests) == 67 and all(t.reborn == '' for t in chests)
    copper = select_targets(100000, items=['风铜矿'])
    assert len(copper) == 131 and all(t.kind == 'ore' and t.item_id == 303000 and t.reborn == '2' for t in copper)
    # One node yields several items: selected once
    both = select_targets(100000, items=['风铜矿', '尘石'])
    assert len(both) == len({t.object_id for t in both})
    wolves = select_targets(100000, species=['迅狼'])
    assert len(wolves) == 36 and all(t.kind == 'kibo' and t.ref == 500001 for t in wolves)
    boar, = select_targets(100000, bosses=['铁鬃霸主'])
    assert (boar.object_id, boar.ref, boar.reborn, boar.appear) == (200507, 102, '6|60', '2007#106013')
    assert not select_targets(100000, bosses=['铁鬃霸主'], conditional=False)
    berries = select_targets(101000, item_categories=['浆果'], regions=[101001])
    assert berries and all(t.region == 101001 for t in berries)
    assert load_objects(100000).find(200507)[0] == 'boss'


def test_walk_grids():
    for ident in (100000, 101000, 200000, 701001):
        walk = load_walk(ident)
        plane = MapPlane.find(ident)
        # From the navigation mesh of the scene
        assert walk.cell == 2 and walk.width * walk.cell >= plane.scene_size[0]
        assert walk.origin == pytest.approx((plane.centre[0] - plane.scene_size[0] / 2,
                                             plane.centre[1] + plane.scene_size[1] / 2))
        # Landings and labels reach the main walkable part of the map within SNAP_M, nearly every object too (an ore
        # on its rock, a fruit tree: the walk ends next to them)
        main = int(np.bincount(walk.labels.ravel())[1:].argmax()) + 1

        def reached(points):
            cells = [walk.cell_of(*p) for p in points if walk.contains(*walk.cell_of(*p))]
            return [walk.snap(cell, part=main) is not None for cell in cells]

        assert all(reached([t.landing for t in Teleport.instances.values()
                            if t.landing and t.arrival_plane_id == ident]))
        assert all(reached([label.position for label in MapLabel.instances.values() if label.plane_id == ident]))
        objects = reached([(r[0], r[1]) for rows in load_objects(ident).objects.values() for r in rows])
        assert np.mean(objects) > 0.98
        # 灌木 are obstacles, unless a road goes through their cell or the mesh has no ground there
        bushes = [walk.cell_of(r[0], r[1]) for r in load_objects(ident).rows('bush')]
        assert all(walk.classes[j, i] in (OBSTACLE, ROAD, BLOCKED) for i, j in bushes if walk.contains(i, j))


def test_snap_and_parts():
    grid = synthetic_grid()
    # An end on a blocked cell is searched from the nearest walkable cell, the path still ends there
    a, b = (90., 100.), (101., 150.)
    assert grid.classes[grid.cell_of(*b)[::-1]] == BLOCKED
    via = grid.path(a, b)
    assert via[-1] == b and not grid.line(a, via[0]).is_blocked
    # An end on a small island next to the main part moves to the main part; a far island has no path, no search
    island = synthetic_grid()
    island.classes[20:23, 20:23] = BLOCKED
    island.classes[21, 21] = LAND
    island._cost = None
    assert island.labels[21, 21] != island.labels[50, 10]
    found = island.astar((20., 100.), (43., 157.))
    assert found is not None and found[-1][0] != (21, 21)
    far = synthetic_grid()
    far.classes[0:40, 60:100] = BLOCKED
    far.classes[10, 80] = LAND
    far._cost = None
    assert far.astar((20., 100.), (161., 179.)) is None


def test_learned_from_coarser_grid(tmp_path):
    coarse = WalkGrid(np.full((50, 50), LAND, np.uint8), cell=4., origin=(0., 200.), plane=1)
    coarse.learn([(10., 190.), (20., 190.), (30., 190.)])
    file = ConfigFile('apc', 'walk_1', folder=str(tmp_path))
    file.save(coarse.learned())
    fine = synthetic_grid()
    assert fine.load_learned(file.load()) > 0
    # The 4 m cells (2..7, 2) are the 2 m cells (4..15, 4..5)
    assert fine.walked[4:6, 4:16].all() and not fine.walked[6:, :].any() and not fine.walked[:4, :].any()
    assert fine.cells_from([(0, 0)], 4., (0., 200.)) == [(0, 0), (0, 1), (1, 0), (1, 1)]


def test_near_cells_are_avoided():
    grid = synthetic_grid()
    # A band of 'near' cells across the straight line: the path goes around it when that is not much longer
    grid.classes[45:55, 25:35] = NEAR
    grid._cost = None
    a, b = (40., 100.), (90., 100.)
    via = grid.path(a, b)
    assert len(via) > 1 and grid.path_cost(a, via) < grid.line(a, b).cost


def test_plan_real(planner_clock):
    teleports = list(Teleport.instances.values())
    copper = select_targets(100000, items=['风铜矿'])
    plan = plan_route(copper, teleports)
    walk = load_walk(100000)
    landings = {t.landing for t in usable_teleports(100000, teleports)}
    # every target planned, or unresolved where neither the mesh nor the grid joins it to any landing
    planned = [t.object_id for t in plan.targets] + [t.object_id for t in plan.unreachable]
    assert sorted(planned) == sorted(t.object_id for t in copper) and len(plan.unreachable) <= 2
    for leg in plan.legs:
        assert leg.start in landings
        here = leg.start
        for stop in leg.stops:
            # No planned segment crosses a blocked cell, but where it leaves or reaches a node on a rock
            length = math.dist(here, stop.position)
            trim = SNAP_M + walk.cell
            if length > 2 * trim:
                t0, t1 = trim / length, 1 - trim / length
                inner = [(here[0] + (stop.position[0] - here[0]) * t, here[1] + (stop.position[1] - here[1]) * t)
                         for t in (t0, t1)]
                assert not walk.line(*inner).is_blocked
            here = stop.position
    stats = plan.stats()
    # blocked_share: straight segments that needed a detour, around rocks, cliffs and 灌木
    assert stats['metres_per_target'] < 80 and stats['blocked_share'] < 0.6
    # The big map shows only the activated teleports: with two of them every target still has a leg
    two = [Teleport.find('狼嚎平原·星脉节点'), Teleport.find('倚风林地·星脉节点')]
    plan = plan_route(copper, two)
    assert len(plan.targets) + len(plan.unreachable) == len(copper)
    assert {leg.teleport.id for leg in plan.legs} <= {1000001, 1000002}


def test_astar_skips_unwalkable_endpoints():
    grid = synthetic_grid()
    # Target surrounded by a > SNAP_M blocked region (part_goal == 0): astar must reject at once without full search
    grid.classes[40:55, 70:85] = BLOCKED
    grid._cost = None
    assert grid.labels[grid.cell_of(155., 105.)[::-1]] == 0

    calls = []
    orig = grid._astar
    grid._astar = lambda *a, **kw: calls.append(a) or orig(*a, **kw)
    assert grid.astar((20., 180.), (155., 105.)) is None
    assert calls == []
    assert grid.plan((20., 180.), (155., 105.)).status == 'no_route'

    # An end sealed off by added obstacles (e.g. a closed world gate) is not joined even if a mesh covers it
    from tests.route.test_navmesh import square_mesh
    mesh_grid = WalkGrid(np.full((40, 40), LAND, np.uint8), cell=2., origin=(0., 80.), plane=1)
    mesh_grid.classes[10:25, 25:40] = OBSTACLE
    mesh_grid._cost = None
    mesh_grid._mesh = square_mesh([(x, z) for x in range(2, 76, 2) for z in range(2, 76, 2)])
    assert not joined(mesh_grid, (10., 40.), (66., 44.))
    assert mesh_grid.mesh_route((10., 40.), (66., 44.)).status == 'no_route'


def test_plan_stops_refining_at_the_time_limit(planner_clock, monkeypatch):
    from tasks.map.route import planner
    rounds = []
    refine = planner._refine_2opt
    monkeypatch.setattr(planner, '_refine_2opt', lambda *a, **kw: rounds.append(1) or refine(*a, **kw))
    grid = WalkGrid(np.full((100, 100), LAND, np.uint8), cell=2., origin=(0., 200.), plane=1)
    rng = np.random.default_rng(1)
    spots = [target(*point, k) for k, point in enumerate(rng.uniform(20., 180., (30, 2)).tolist())]
    full = plan_route(spots, [FakeTeleport(1, (30., 30.))], walk=grid, plane=1)
    unlimited = len(rounds)
    rounds.clear()
    # Every look at the clock is past the limit
    planner_clock.step = 100.
    cut = plan_route(spots, [FakeTeleport(1, (30., 30.))], walk=grid, plane=1)
    assert len(rounds) < unlimited
    assert sorted(t.object_id for t in cut.targets) == sorted(t.object_id for t in full.targets) == list(range(30))


def test_only_the_tours_use_up_the_time_limit(planner_clock, monkeypatch):
    # On a busy board loading the map and the paths of the first legs took the whole limit, the later landings got
    # tours that were hardly refined: 47 to 49 legs instead of 38 (12-22)
    from tasks.map.route import planner
    grid = WalkGrid(np.full((100, 100), LAND, np.uint8), cell=2., origin=(0., 200.), plane=1)
    rng = np.random.default_rng(1)
    spots = [target(*point, k) for k, point in enumerate(rng.uniform(5., 195., (60, 2)).tolist())]
    landings = [FakeTeleport(1, (40., 100.)), FakeTeleport(2, (160., 100.))]

    def order():
        plan = plan_route(spots, landings, walk=grid, plane=1)
        return [[t.object_id for t in leg.targets] for leg in plan.legs]

    expected = order()
    for name in ('cost_matrix', 'distance_matrix', '_leg'):
        def slow(*args, _call=getattr(planner, name), **kwargs):  # noqa: B008
            planner_clock.now += 100.
            return _call(*args, **kwargs)
        monkeypatch.setattr(planner, name, slow)
    assert order() == expected


# Processor seconds of the four plans of the test below: 3 times the 35 s they took on 12-22 on the busy board. Only
# against a real slowdown, the work is counted
GATHER_SCALE_CPU = 105.


def test_plan_route_1451_gather_scale(planner_clock, monkeypatch):
    import cv2
    from tasks.gather.keywords import GatherCategory
    from tasks.map.keywords import MapRegion
    from tasks.map.keywords.classes import closed_gates
    from tasks.map.route.roads import load_roads

    def warm(plane):
        w = load_walk(plane)
        load_roads(plane)
        w.mesh._index()
        w.mesh._locator()
        w.mesh.strong()
        return w

    def check_top_stops(plan, walk, count=5):
        obstacles = walk.mesh_obstacles()
        trim = SNAP_M + walk.cell
        for leg in plan.legs[:count]:
            stops = leg.stops
            assert leg.is_resolved and stops
            here, prev_via = leg.start, False
            for stop in stops:
                length = math.dist(here, stop.position)
                ta = 0. if prev_via else trim
                tb = 0. if stop.is_via else trim
                if length > ta + tb:
                    t0, t1 = ta / length, 1 - tb / length
                    a = (here[0] + (stop.position[0] - here[0]) * t0, here[1] + (stop.position[1] - here[1]) * t0)
                    b = (here[0] + (stop.position[0] - here[0]) * t1, here[1] + (stop.position[1] - here[1]) * t1)
                    assert not walk._crossings(a, b, obstacles, set())
                    if walk.line(a, b).is_blocked:
                        mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                        assert walk.mesh.locate(mid, metres=2.) >= 0
                here, prev_via = stop.position, stop.is_via

    # Work instead of seconds: lines sampled and searches started, the 21-min hang was one full search per target
    work = {'line': 0, '_astar': 0}

    def count(name):
        call = getattr(WalkGrid, name)

        def counted(self, *args, **kwargs):
            work[name] += 1
            return call(self, *args, **kwargs)

        monkeypatch.setattr(WalkGrid, name, counted)

    for name in work:
        count(name)
    cpu = []

    def planned(targets, teleports, **kwargs):
        work.update(line=0, _astar=0)
        started = time.process_time()
        plan = plan_route(targets, teleports, **kwargs)
        cpu.append(time.process_time() - started)
        assert work['line'] <= 4 * len(targets) and work['_astar'] <= 40, work
        return plan

    # 1. 新芽山谷 (100000) all 1451 建材 targets
    walk_100 = warm(100000)
    bm_100 = select_targets(100000, item_categories=[GatherCategory.find(5)])
    assert len(bm_100) == 1451
    all_100 = usable_teleports(100000, list(Teleport.instances.values()))
    plan = planned(bm_100, all_100, plane=100000)
    assert len(plan.targets) + len(plan.unreachable) == 1451 and len(plan.unreachable) <= 10
    landings_100 = {t.landing for t in all_100}
    assert all(leg.start in landings_100 for leg in plan.legs)
    assert any(s.is_via for leg in plan.legs[:5] for s in leg.stops)
    check_top_stops(plan, walk_100)

    # 2. Activated landing subset on 1451 targets
    five = [Teleport.find(i) for i in (1000001, 1000002, 1000004, 1000011, 1000013)]
    plan_five = planned(bm_100, five, plane=100000)
    assert len(plan_five.targets) + len(plan_five.unreachable) == 1451
    assert {leg.teleport.id for leg in plan_five.legs} <= {t.id for t in five}

    # 3. Closed world gates (the live 21-min hang case: 288 targets behind closed gates on blocked cells)
    gates = closed_gates(100000, lambda condition: None)
    classes = walk_100.classes.copy()
    walked = walk_100.walked.copy()
    for gate in gates:
        polygons = [MapRegion.instances[r].polygon for r in gate.regions if r in MapRegion.instances]
        if gate.footprint:
            polygons.append(gate.footprint)
        mask = np.zeros(walk_100.classes.shape, dtype=np.uint8)
        for poly in polygons:
            pts = np.array([[(x - walk_100.origin[0]) / walk_100.cell, (walk_100.origin[1] - z) / walk_100.cell]
                            for x, z in poly], dtype=np.int32)
            cv2.fillPoly(mask, [pts], 1)
        m = mask.astype(bool)
        classes[m] = BLOCKED
        walked[m] = False
    walk_gated = WalkGrid(classes, walk_100.cell, walk_100.origin, plane=100000)
    walk_gated.walked = walked
    open_100 = [t for t in all_100 if not any(g.covers(*t.landing) for g in gates)]
    plan_gated = planned(bm_100, open_100, walk=walk_gated, plane=100000)
    assert len(plan_gated.targets) + len(plan_gated.unreachable) == 1451
    assert len(plan_gated.unreachable) >= 200
    assert {leg.teleport.id for leg in plan_gated.legs} <= {t.id for t in open_100}

    # 4. 弗利斯城邦 (101000) 1074 建材 targets
    walk_101 = warm(101000)
    bm_101 = select_targets(101000, item_categories=[GatherCategory.find(5)])
    assert len(bm_101) == 1074
    all_101 = usable_teleports(101000, list(Teleport.instances.values()))
    plan_101 = planned(bm_101, all_101, plane=101000)
    assert len(plan_101.targets) + len(plan_101.unreachable) == 1074
    landings_101 = {t.landing for t in all_101}
    assert all(leg.start in landings_101 for leg in plan_101.legs)
    check_top_stops(plan_101, walk_101)
    assert sum(cpu) < GATHER_SCALE_CPU, cpu

def test_record_skipped_node_rests_until_it_is_back(tmp_path):
    record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
    noon, reset = unix(2026, 12, 2, 10, 0), unix(2026, 12, 3, 4, 0)
    flower = target(11, 10, 20, kind='flower')
    assert flower.reborn
    for day in range(2):
        record.skipped(flower, noon + day * 86400)
        # Another look the same day is not another day
        record.skipped(flower, noon + day * 86400 + 60)
        assert record.entries[flower.key]['status'] == 'skipped'
        assert not record.available(flower, reset + day * 86400 - 1)
        assert record.available(flower, reset + day * 86400 + 1)
    # Never there: three days of rest from the third day on
    for day in (2, 5):
        record.skipped(flower, noon + day * 86400)
        assert not record.available(flower, noon + (day + 3) * 86400 - 1)
        assert record.available(flower, noon + (day + 3) * 86400)
    # Taken: it starts anew
    record.done(flower, noon + 8 * 86400)
    record.skipped(flower, noon + 9 * 86400)
    assert record.available(flower, reset + 9 * 86400 + 1)
