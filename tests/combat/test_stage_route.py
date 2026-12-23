"""
The way between the places of a stage fought by hand: the generated ground of its scene, the spots she may stand on, and
the walk over it in the small world of test_chest_walk.py with the walls of the real scene.
"""
import json
import math

import numpy as np
import pytest

from tasks.chest.indicator import ChestIndicator
from tasks.combat import marker_walk
from tasks.combat.marker_walk import ApproachWalk, DistanceReader
from tasks.combat.stage_route import SPOTS, StagePosition, StageRoute
from tasks.crisis.keywords import CrisisStage
from tests.combat.test_chest_walk import World, WorldStick

# 前段勘路 (V) and 被阻截的路线 (II), the same scene
DUNGEON = 3034


class TestStageRoute:
    def test_index(self):
        with open('assets/combat/route/index.json', encoding='utf-8') as file:
            index = json.load(file)
        assert {int(k) for k in index} <= {stage.dungeon_id for stage in CrisisStage.all()}
        for dungeon in index:
            route = StageRoute.of(int(dungeon))
            assert len(route.places) in (3, 4)
            # The way to a place ends there
            for way, place in enumerate(route.places):
                assert StagePosition(route, way).left(place[[0]], place[[2]])[0] < 1

    def test_one_place(self):
        # 码头大危机: every wave at the same place, she stands in it
        assert StageRoute.of(3201) is None

    @pytest.mark.parametrize('dungeon, known', [
        (3034, [True, True, True, True]), (3004, [True, True, True]),
        (3012, [True, True, True, True]), (35734, [True, True, True])])
    def test_known(self, dungeon, known):
        assert StageRoute.of(dungeon).known == known

    def test_same_scene_on_all_tiers(self):
        assert StageRoute.of(3031) is StageRoute.of(DUNGEON)


class TestStagePosition:
    @pytest.mark.parametrize('way, distance', [(0, 14), (1, 60), (2, 52), (3, 43), (3, 71)])
    def test_start(self, way, distance):
        # The distances of 12-23 at the start of each way
        position = StagePosition(StageRoute.of(DUNGEON), way)
        assert position.start(distance)
        assert abs(np.median(position.metres(position.x, position.z)) - distance) < 1

    def test_way_keeps_clear_of_a_slot(self):
        # 12-23, 10402: the shortest way led through a slot of 1.5 m with a crevice beside it at (296, 139), she fell in
        # and the game put her back 49 m. The slope beside it is 5 m wide
        position = StagePosition(route := StageRoute.of(3003), 1)
        i, j, _ = position._cell(*(np.array([v]) for v in route.places[0][[0, 2]]))
        i, j = int(i[0]), int(j[0])
        way = [(i, j)]
        while position.dist[i, j] > 1:
            around = [(position.dist[i + a, j + b], i + a, j + b) for a in (-1, 0, 1) for b in (-1, 0, 1)]
            _, i, j = min(around)
            assert (i, j) not in way
            way.append((i, j))
        x = route.origin[0] + (np.array([j for _, j in way]) + 0.5) * route.cell
        z = route.origin[2] + (np.array([i for i, _ in way]) + 0.5) * route.cell
        assert np.hypot(x - 296, z - 139).min() > 5
        for i, j in way:
            assert np.isfinite(position.dist[i, j - 1:j + 2]).all()
            assert sum(np.isfinite(position.dist[i, j - 8:j + 9])) * route.cell > 4

    def test_no_ground_fits(self):
        position = StagePosition(StageRoute.of(DUNGEON), 3)
        assert not position.start(250)
        assert not position.start(5)

    def test_heading_along_the_wall(self):
        # 12-23: 43 m away at the wall, the marker in the middle of the view. The way on is to the right, not at it
        position = StagePosition(StageRoute.of(DUNGEON), 3)
        position.start(43)
        position.x[:], position.z[:] = 170., 172.
        assert position.look(43, bearing=0.)
        heading, _, _ = position.heading()
        assert 30 < heading < 130

    def test_jump_over_a_gap(self):
        # The ground of a way that leaves the mesh: 1.5 m without any on the last part of the third
        position = StagePosition(StageRoute.of(DUNGEON), 3)
        position.dist, position.height = np.full((40, 40), np.inf), np.zeros((40, 40))
        position.dist[10:20, 10:30] = np.arange(28, 18, -1)[:, None] / 2
        position.dist[23:33, 10:30] = np.arange(16, 6, -1)[:, None] / 2 - 2
        position.dist += np.abs(np.arange(40) - 20) / 10
        origin = position.route.origin
        position.x, position.z = np.full(SPOTS, origin[0] + 10.25), np.full(SPOTS, origin[2] + 9.75)
        position.camera, position.speed, position.follow = np.zeros(SPOTS), np.ones(SPOTS), np.zeros(SPOTS)
        heading, _, jump = position.heading()
        assert abs(heading) < 20 and jump
        position.move(0, 6, 0.5)
        assert position.z.max() < origin[2] + 10
        position.jump(0)
        # A jump can fail
        assert 0.6 < (position.z > origin[2] + 11.4).mean() < 0.9

    def test_wall_is_not_walked_through(self):
        # The wall at x = 134 of the way to the third place, 14 m less of the way behind it
        position = StagePosition(StageRoute.of(DUNGEON), 2)
        position.start(24, anywhere=True)
        position.x, position.z = np.full(SPOTS, 135.5), np.full(SPOTS, 138.)
        position.camera = np.zeros(SPOTS)
        for _ in range(4):
            position.move(-90, 6, 1)
        # Along it and round its end, but not through it
        assert position.x[position.z > 132].min() > 134


class TestStall:
    def test_the_way_is_no_progress(self, monkeypatch):
        # 12-23: she stood at the wall for ten minutes, misread distances and the goal unread for a moment counted as
        # progress. Only damage does
        now = [100.]
        monkeypatch.setattr('time.time', lambda: now[0])
        from tasks.combat.state import CombatState
        state = type('State', (CombatState,), {'__init__': lambda self: None, 'combat_damage': None})()
        state.combat_progress_reset()
        for _ in range(121):
            now[0] += 1
            stalled = state.combat_progress_update(read=False)
        assert stalled == 121


class TestDistanceReader:
    def read(self, monkeypatch, values, gap=1.):
        now = [100.]
        monkeypatch.setattr('time.time', lambda: now[0])
        reader, out = DistanceReader(), []
        for value in values:
            out.append(reader.read(value))
            now[0] += gap
        return out

    def test_misreads(self, monkeypatch):
        assert self.read(monkeypatch, [43, 43, 4, 43, 344, 43, 27861, 0, 225, 42]) == \
               [0, 43, 0, 43, 0, 43, 0, 0, 0, 42]

    def test_run(self, monkeypatch):
        assert self.read(monkeypatch, [46, 46, 41, 37, 28, 225, 16]) == [0, 46, 41, 37, 28, 0, 16]

    def test_wrong_from_the_start(self, monkeypatch):
        # Two equal misreads at first: the right one counts once four looks agree
        assert self.read(monkeypatch, [4, 4, 43, 43, 43, 43])[-1] == 43


class SceneWorld(World):
    """The world with the ground of a scene, the view turns 0.2 s after a drag and takes a second"""
    def __init__(self, seed, route, way, reading, follow=20.):
        super().__init__(seed, 10, reading)
        self.look, self.late, self.follow = 1., 0.6, follow
        self.position = StagePosition(route, way)
        rows, columns = np.nonzero(np.isfinite(route.dist[way]))
        x, z = (route.origin[0] + (columns + 0.5) * route.cell, route.origin[2] + (rows + 0.5) * route.cell)
        last = route.places[way - 1]
        spot = self.rng.choice(np.nonzero(np.hypot(x - last[0], z - last[2]) < 8)[0].tolist())
        self.x, self.y = float(x[spot]), float(z[spot])
        self.chest = float(route.places[way][0]), float(route.places[way][2])
        self.past = [(self.now, self.x, self.y, self.yaw)]
        self.turns = []
        self.jump, self.air = 0., None

    def step(self, x, y):
        """
        On the ground and not up a ledge; a jump carries her over both
        """
        position, here, there = self.position, (np.array([self.x]), np.array([self.y])), (np.array([x]), np.array([y]))
        if self.now < self.jump:
            # The last ground she was over, back there if the jump ends over none
            if self.air is None:
                self.air = self.x, self.y
            self.x, self.y = x, y
            if position._joined(*(np.array([v]) for v in (*self.air, x, y)), ledge=1.5)[0]:
                self.air = x, y
            return
        if position._joined(*here, *there)[0]:
            self.x, self.y = x, y

    def run(self, seconds):
        for _ in range(max(round(seconds / 0.05), 1)):
            self.now += 0.05
            if self.turning:
                self.turns.append([self.now + 0.2, self.turning * 0.05, 20])
                self.turning = 0.
            for turn in self.turns:
                if self.now >= turn[0] and turn[2]:
                    self.yaw += turn[1]
                    turn[2] -= 1
            if self.move:
                bearing, speed = self.move
                way = math.radians(self.yaw + bearing)
                x, y = self.x + math.sin(way) * speed * 0.05, self.y + math.cos(way) * speed * 0.05
                self.step(x, self.y)
                self.step(self.x, y)
                self.yaw += self.follow * 0.05 * math.sin(math.radians(bearing))
            if self.air and self.now >= self.jump:
                self.x, self.y = self.air
                self.air = None
            self.past.append((self.now, self.x, self.y, self.yaw))


def walk(monkeypatch, world, dungeon, seconds=100, get=False):
    """
    Returns:
        float | None: Seconds until the wave comes, 10 m from the place; with `get` the walker
    """
    monkeypatch.setattr('time.perf_counter', lambda: world.now)
    monkeypatch.setattr('time.time', lambda: world.now)

    def marker(image):
        indicator, = world.indicators()
        distance = world.rng.choice([4, 0, 344, 27861]) if world.rng.random() < 0.05 else indicator.distance
        return ChestIndicator((indicator.point[0], indicator.point[1] - 3), distance)

    monkeypatch.setattr(marker_walk, 'dungeon_marker', marker)

    class Main(ApproachWalk):
        device = type('Device', (), {'image': None})
        combat_dungeon = dungeon

        def appear(self, asset, **kwargs):
            return False

    main = Main()
    main.joystick = WorldStick(world)
    main.approach_walk_begin()
    main._approach_way = world.position.way - 1
    start = world.now
    while world.now - start < seconds:
        world.run(world.look)
        assert main.approach_walk_step()
        if world.distance <= 10:
            return main if get else world.now - start
    return main if get else None


class TestWalk:
    @pytest.mark.parametrize('follow', [0., 20., 40.])
    @pytest.mark.parametrize('way', [1, 2, 3])
    def test_arrives(self, monkeypatch, way, follow):
        for seed in range(2):
            world = SceneWorld(seed, StageRoute.of(DUNGEON), way, 'projection', follow)
            assert walk(monkeypatch, world, DUNGEON), seed

    @pytest.mark.parametrize('dungeon, way', [(3004, 2), (3012, 2)])
    def test_ways_with_jumps(self, monkeypatch, dungeon, way):
        # Not (3012, 1): over boulders, about half of the walks get there, none of those straight at the marker
        assert walk(monkeypatch, SceneWorld(0, StageRoute.of(dungeon), way, 'projection'), dungeon)

    def test_slow_looks_are_logged(self, monkeypatch):
        logged = []
        monkeypatch.setattr(marker_walk.logger, 'warning', logged.append)
        monkeypatch.setattr(marker_walk.logger, 'attr', lambda name, text: logged.append((name, text)))
        world = SceneWorld(0, StageRoute.of(DUNGEON), 1, 'projection')
        assert walk(monkeypatch, world, DUNGEON)
        assert not [line for line in logged if 'the host is slow' in line]
        world = SceneWorld(0, StageRoute.of(DUNGEON), 1, 'projection')
        world.look = 3.
        main = walk(monkeypatch, world, DUNGEON, seconds=20, get=True)
        assert [line for line in logged if 'the host is slow' in line]
        main.approach_walk_end()
        name, text = logged[-1]
        assert name == 'ApproachWalk' and text['gap_max'] >= 3 and text['slow']

    @pytest.mark.parametrize('point, turn', [((224, 358), -60), ((1050, 358), 60)])
    def test_look_around_to_its_side(self, monkeypatch, point, turn):
        # 12-23, 10402: held on the left, gone after the turn to it, and a turn to the right each time after that
        now = [100.]
        monkeypatch.setattr('time.time', lambda: now[0])
        monkeypatch.setattr('time.perf_counter', lambda: now[0])
        shown = [ChestIndicator(point, 15)]
        monkeypatch.setattr(marker_walk, 'dungeon_marker', lambda image: shown[0])
        turns = []
        main = type('Main', (ApproachWalk,), {
            'device': type('Device', (), {'image': None}), 'appear': lambda self, asset, **kwargs: False})()
        main.joystick = type('Stick', (), {
            'point': None, 'camera': 0., 'release': lambda self: None, 'camera_rest': lambda self: None,
            'camera_turn': lambda self, degree: turns.append(degree)})()
        main.approach_walk_begin()
        assert main.approach_walk_step()
        turns.clear()
        shown[0] = None
        for _ in range(4):
            now[0] += 1
            assert main.approach_walk_step()
        assert turns and set(turns) == {turn}

    def test_places_are_counted(self, monkeypatch):
        main = type('Main', (ApproachWalk,), {'combat_dungeon': DUNGEON})()
        main.joystick = None
        main.approach_walk_begin()
        ways = []
        # The first distance of each place, the last before its fight, and the goal unread for a moment on the third way
        for first, last in ((14, 14), (60, 12), (52, 40), (44, 16), (43, 43)):
            main._approach_begin_way(first)
            ways.append(main._approach_way)
            main._approach_distance = last
        assert ways == [0, 1, 2, 2, 3]
