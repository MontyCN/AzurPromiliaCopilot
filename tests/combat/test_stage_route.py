"""
The way between the places of a stage fought by hand: the generated ground of its scene, the spots she may stand on, and
the walk over it in the small world of test_chest_walk.py with the walls of the real scene.
"""
import json
import math
import random
import time

import numpy as np
import pytest

from tasks.chest.indicator import ChestIndicator
from tasks.combat import marker_walk, stage_route
from tasks.combat.indicator_walk import frame_age
from tasks.combat.marker_walk import ApproachWalk, DistanceReader, MarkerPoint
from tasks.combat.stage_route import COAST, SPOTS, StagePosition, StageRoute
from tasks.crisis.keywords import CrisisStage
from tasks.map.control.waypoint import MotionModel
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
        run(position, 0, 0.5)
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
            run(position, -90, 1)
        # Along it and round its end, but not through it
        assert position.x[position.z > 132].min() > 134


def run(position, bearing, seconds):
    """The joystick that way until the frame shows it that long"""
    position.steer(position.at, bearing, 6.)
    position.move(position.at + seconds)


def on_ground(position, x, z, camera=0.):
    """All spots at one place of the way, the view that way"""
    position.x, position.z = np.full(SPOTS, float(x)), np.full(SPOTS, float(z))
    position.camera, position.speed, position.follow = np.full(SPOTS, camera), np.ones(SPOTS), np.zeros(SPOTS)
    position.aimed, position.track = True, []
    return position


class TestEdges:
    """Scene 620 (10402 on 12-23): a root, a cliff beside it and the game that put her back at the start of the stage"""
    BACK = 281., 161.

    def test_root_is_no_step(self):
        # At (296, 74) she ran against a root for 4 s: the way on is no ledge she does not walk up
        position = StagePosition(route := StageRoute.of(3003), 2)
        i, j, _ = position._cell(*(np.array([v]) for v in route.places[1][[0, 2]]))
        i, j = int(i[0]), int(j[0])
        while position.dist[i, j] > 1:
            k, m = (int(v[0]) for v in position._down(np.array([i]), np.array([j]), 1))
            assert (k, m) != (i, j)
            assert not route.fall[k, m]
            # As far as the root; a step up is 0.4 m a cell at the most, across two of them a bit more
            if route.origin[2] + i * route.cell > 65:
                assert position.height[k, m] - position.height[i, j] < 0.45 * math.hypot(k - i, m - j)
            i, j = k, m

    def test_put_back_at_the_start(self):
        # Every way has ground from the start of the stage on
        route = StageRoute.of(3003)
        for way in range(3):
            assert np.isfinite(StagePosition(route, way).left(*(np.array([v]) for v in self.BACK))[0]), way
        position = StagePosition(route, 2)
        x, z = self.BACK
        distance = round(float(position.metres(np.array([x]), np.array([z]))[0]))
        first = round(math.hypot(x - route.places[0][0], z - route.places[0][2]))
        assert position.start(distance, anywhere=True, first=first)
        assert math.hypot(np.median(position.x) - x, np.median(position.z) - z) < 12

    def drop(self, position):
        """A spot of the ground with a drop 3 m to its east and none within 8 m to its west"""
        fall, (rows, columns) = position.route.fall, np.nonzero(np.isfinite(position.dist))
        for i, j in zip(rows.tolist(), columns.tolist()):
            if (fall[i, j + 4:j + 7].any() and not fall[i, j - 16:j + 1].any()
                    and np.isfinite(position.dist[i, j - 16:j + 1]).all()):
                origin = position.route.origin
                return origin[0] + (j + 0.5) * 0.5, origin[2] + (i + 0.5) * 0.5
        raise AssertionError

    def test_no_blind_side_step_off_an_edge(self):
        position = StagePosition(StageRoute.of(3003), 2)
        on_ground(position, *self.drop(position))
        assert position.free(90, 4) < 0.1 and position.free(-90, 4) > 0.9

    def test_back_the_way_she_came(self):
        position = StagePosition(StageRoute.of(3003), 2)
        x, z = self.drop(position)
        on_ground(position, x - 6, z, camera=90.)
        assert position.back() is None
        for metres in (6, 4, 2, 0):
            position.x[:] = x - metres
            position.track.append((float(position.x.mean()), z))
        assert abs(abs(position.back()) - 180) < 1

    def test_looked_for_near_after_a_stall(self):
        position = StagePosition(StageRoute.of(3003), 2)
        x, z = self.drop(position)
        on_ground(position, x, z)
        distance = round(float(position.metres(position.x, position.z)[0]))
        assert position.start(distance, near=4)
        assert 1 < math.hypot(position.x.std(), position.z.std()) < 6
        assert math.hypot(np.median(position.x) - x, np.median(position.z) - z) < 4

    def test_view_turns_after_a_drag(self):
        # Nothing for 0.2 s, then a second long, and a frame is 0.6 s late
        position = on_ground(StagePosition(StageRoute.of(3003), 2), 281, 105)
        position.late[:] = 0.6
        position.until = position.at - position.late
        position.turn(0., 30)
        views = []
        for look in range(1, 5):
            position.move(0.6 * look)
            views.append(position.camera.mean())
        assert abs(views[0]) < 0.01 and 8 < views[1] < 16 and 27 < views[2] < 33 and abs(views[3] - views[2]) < 0.01

    def test_runs_on_after_the_stop(self):
        position = on_ground(StagePosition(StageRoute.of(3003), 2), 281, 105)
        position.late[:] = 0.1
        position.until = position.at - position.late
        position.steer(0., 0., MotionModel.RUN_SPEED)
        position.steer(0.4, 0., 0.)
        position.move(3.)
        gone = float(np.median(np.hypot(position.x - 281, position.z - 105)))
        assert abs(gone - 0.4 * MotionModel.RUN_SPEED - MotionModel.COAST_RUN) < 0.3

    def test_each_spot_learns_how_late_the_view_is(self):
        # A turn of 60 degrees sent at 0, on a frame of 1.4 s nearly all or half of it
        late = []
        for shown in (56, 25):
            position = on_ground(StagePosition(StageRoute.of(3003), 2), 281, 105)
            bearing = float(np.degrees(np.arctan2(position.goal[0] - 281, position.goal[2] - 105)))
            position.turn(0., 60)
            position.move(1.4)
            assert position.look(round(float(position.metres(position.x, position.z)[0])), bearing - shown)
            late.append(position.late.mean())
            # What is left of the turn comes on top
            left = (position._view(math.inf) - position.camera).mean()
            assert abs(left - 60 + shown) < 13
        assert late[1] - late[0] > 0.15

    def test_marker_tells_her_height(self):
        # 620 before the root: 318.8 m up at (289, 72), 2 m less at (288, 85)
        position = StagePosition(StageRoute.of(3003), 2)
        on_ground(position, 289, 72)
        position.x[::2], position.z[::2] = 288, 85
        position.pitch[:] = 4
        high, low = (float(position._rise(0)[n]) for n in (1, 0))
        assert low - high > 15
        # The metres fit both
        position.metres = lambda x, z: np.full(len(x), 65.)
        for _ in range(3):
            assert position.look(65, 0., rise=high)
        assert (position.z < 78).mean() > 0.9

    def test_camera_that_looks_another_way(self):
        # A target locked on: no spot has the marker that high, a few looks later all have
        position = on_ground(StagePosition(StageRoute.of(3003), 2), 281, 105)
        distance = round(float(position.metres(position.x, position.z)[0]))
        rise = float(np.median(position._rise(0))) + 400
        for _ in range(stage_route.RISE_LOOKS):
            assert position.look(distance, 0., rise=rise)
        assert abs(np.median(position._rise(0)) - rise) < 20

    @pytest.mark.parametrize('side', [-1, 1])
    def test_held_marker_tells_the_side(self, side):
        position = on_ground(StagePosition(StageRoute.of(3003), 2), 281, 105)
        goal = float(np.degrees(np.arctan2(position.goal[0] - 281, position.goal[2] - 105)))
        distance = round(float(position.metres(position.x, position.z)[0]))
        position.camera = goal - np.linspace(-60, 60, SPOTS)
        for _ in range(3):
            assert position.look(distance, side=side)
        off = goal - position.camera
        assert ((off * side > 5).mean()) > 0.95

    def test_frame_age(self, monkeypatch):
        monkeypatch.setattr('time.time', lambda: 100.)
        main = type('Main', (), {'device': type('Device', (), {'frame_time': 98.5})})
        assert frame_age(main) == 1.5
        # A stream that stands still, a device that does not know
        main.device.frame_time = 10.
        assert frame_age(main) == 5
        main.device.frame_time = None
        assert frame_age(main) == 0 and frame_age(main, 99.4) == pytest.approx(0.3) and frame_age(main, 90.) == 0.5

    def test_step_beside_a_drop_waits_for_its_frame(self, monkeypatch):
        now = [100.]
        monkeypatch.setattr('time.time', lambda: now[0])
        main = type('Main', (ApproachWalk,), {})()
        pushed = []

        def push(self, bearing, seconds, run=False):
            now[0] += seconds
            pushed.append((bearing, seconds))

        main.joystick = type('Stick', (), {'point': None, 'camera': 0., 'push': push})()
        main._approach_position = position = on_ground(StagePosition(StageRoute.of(3003), 2), 281, 105)
        target = MarkerPoint((640, 300), 60)
        main._approach_step(target, 10., 99.8, False)
        assert pushed == [(10., 0.4)] and position.steers[-2:] == [
            (100., 10., MotionModel.RUN_SPEED), (pytest.approx(100.4 + COAST), 10., 0.)]
        # Frames from before its end
        for frame in (100.2, 100.9):
            main._approach_step(target, 10., frame, False)
        assert len(pushed) == 1
        main._approach_step(target, 10., 101.1, False)
        assert len(pushed) == 2
        # The last one did not move her: to a side with ground
        main._approach_steps = 1
        monkeypatch.setattr(StagePosition, 'free', lambda self, bearing, metres: 1.)
        main._approach_step(target, 10., now[0] + 1, False)
        assert pushed[-1] == (50., 0.4)
        # Straight on over ground: a long one
        main._approach_steps = 0
        main._approach_step(target, 10., now[0] + 1, False, straight=True)
        assert pushed[-1] == (10., 1.2)

    def test_drop_ahead(self):
        position = StagePosition(StageRoute.of(3003), 2)
        on_ground(position, *self.drop(position))
        assert position.drop(90) == 1 and position.drop(-90) == 0
        # Known from the mesh only
        assert on_ground(StagePosition(StageRoute.of(3034), 1), 118, 66).drop(0) == 0

    @pytest.mark.parametrize('bearing, over_a_gap, jumps', [(90., False, 0), (-90., False, 1), (90., True, 1)])
    def test_no_jump_off_an_edge(self, monkeypatch, bearing, over_a_gap, jumps):
        done = []
        main = type('Main', (ApproachWalk,), {})()
        main.joystick = type('Stick', (), {
            'point': None, 'camera': 0., 'steer': lambda *a, **k: None, 'jump': lambda self: done.append('jump'),
            'push': lambda self, bearing, seconds, run=False: done.append(bearing)})()
        main._approach_position = position = StagePosition(StageRoute.of(3003), 2)
        on_ground(position, *self.drop(position))
        # Three steps did not move her: over it now
        main._approach_steps = 3
        main._approach_step(MarkerPoint((640, 300), 60), bearing, time.time(), over_a_gap)
        assert done == ['jump'] * jumps + [bearing]

    def test_a_step_that_did_not_move_her(self):
        position = on_ground(StagePosition(StageRoute.of(3003), 2), 281, 105)
        position.was = np.stack([position.x, position.z])
        position.x[::2] += 3
        position.stood()
        assert (position.x < 282).mean() > 0.85

    @pytest.mark.parametrize('point, metres, above', [
        # In view, beside it, below it, above it, further away than it was
        ((380, 177), (59, 59), True), ((226, 383), (69, 69), False), ((500, 580), (30, 30), False),
        ((700, 129), (40, 44), True), ((700, 129), (40, 46), False)])
    def test_place_above_the_view(self, point, metres, above):
        main = type('Main', (ApproachWalk,), {})()
        main.joystick = None
        for distance in metres:
            found = main._approach_is_above(MarkerPoint(point, distance))
        assert found is above

    def test_direction_of_a_place_above_the_view(self):
        position = on_ground(StagePosition(StageRoute.of(3003), 2), 281, 105)
        assert position.above(0, 230) == 0
        assert 10 < position.above(200, 200) < 40 and position.above(-200, 200) == -position.above(200, 200)

    def test_getting_on_ends(self, monkeypatch):
        # The same metres do not count twice when the way to a place begins again, and none do in a long fight
        now, got_on = [100.], []
        monkeypatch.setattr('time.time', lambda: now[0])
        monkeypatch.setattr(ApproachWalk, 'approach_got_on', lambda self: got_on.append(now[0]))
        main = type('Main', (ApproachWalk,), {'combat_dungeon': 3003})()
        main.approach_walk_begin()
        main._approach_begin_way(17)
        main._approach_distance, main._approach_least = 17, 5.
        main._approach_begin_way(17)
        assert main._approach_way == 0 and main._approach_least == 5
        main._approach_begin_way(60)
        assert main._approach_way == 1 and not main._approach_least
        main._approach_on()
        now[0] += marker_walk.ROUTE_ON_SECONDS - 1
        main._approach_on()
        now[0] += 1
        main._approach_on()
        assert len(got_on) == 2

    def test_getting_on_counts_in_the_fight(self):
        world = SceneWorld(0, StageRoute.of(DUNGEON), 3, 'projection')
        got_on = []
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(ApproachWalk, 'approach_got_on', lambda self: got_on.append(world.now))
            assert walk(patch, world, DUNGEON)
        assert got_on

    def test_fall_is_a_new_way(self, monkeypatch):
        now, warned = [100.], []
        monkeypatch.setattr('time.time', lambda: now[0])
        monkeypatch.setattr('time.perf_counter', lambda: now[0])
        monkeypatch.setattr(marker_walk.logger, 'warning', warned.append)
        main = type('Main', (ApproachWalk,), {'combat_dungeon': 3003})()
        steers = []
        main.joystick = type('Stick', (), {
            'point': (1, 1), 'camera': 0., 'run': True, 'release': lambda self: steers.append(None),
            'steer': lambda self, bearing, run=False: steers.append(bearing)})()
        main.approach_walk_begin()
        main._approach_way, main._approach_first, main._approach_distance = 1, 17, 12
        main._approach_begin_way(60)
        main._approach_metres = 60
        assert main._approach_route_step(ChestIndicator((640, 300), 138), False)
        position = main._approach_position
        assert (position.way, position.by) == (2, 1) and main._approach_falls == 1
        assert steers == [None] and 'Fell on the way' in warned[0]
        assert math.hypot(np.median(position.x) - self.BACK[0], np.median(position.z) - self.BACK[1]) < 12

    def test_known_place_is_kept_past_the_place_before(self):
        # 12-23: back at the 2nd place she was known to 2 m, and looked for within 12 m again before the narrow part
        route = StageRoute.of(3003)
        position = on_ground(StagePosition(route, 2, by=1), 283, 113, camera=30.)
        position.x += np.linspace(-2, 2, SPOTS)
        onward = position.onward()
        assert (onward.way, onward.by) == (2, 2) and onward.aimed
        assert abs(np.median(onward.x) - 283) < 1 and onward.x.std() < 2 and (onward.camera == 30).all()
        assert np.isfinite(onward.left(onward.x, onward.z)).all()
        position.x[:] = 0
        assert position.onward() is None

    def test_fall_starts_the_time_again(self, monkeypatch):
        from tasks.combat.combat import Combat
        from tasks.combat.marker_walk import FALLS_TIME
        now = [500.]
        monkeypatch.setattr('time.time', lambda: now[0])
        main = type('Main', (Combat,), {'__init__': lambda self: None, 'combat_dungeon': 3003})()
        main.__dict__['joystick'] = type('Stick', (), {
            'point': (1, 1), 'camera': 0., 'run': True, 'release': lambda self: None,
            'steer': lambda self, bearing, run=False: None})()
        main.approach_walk_begin()
        times = []
        for _ in range(FALLS_TIME + 1):
            main._approach_way, main._approach_first, main._approach_distance = 1, 17, 12
            main._approach_begin_way(60)
            main._approach_metres, main._progress_time = 60, 400.
            assert main._approach_route_step(ChestIndicator((640, 300), 138), False)
            times.append(main._progress_time)
        # Not for ever
        assert times == [500.] * FALLS_TIME + [400.]

    def test_given_up_way_is_tried_again(self, monkeypatch):
        now, begun = [100.], []
        monkeypatch.setattr('time.time', lambda: now[0])
        monkeypatch.setattr('time.perf_counter', lambda: now[0])
        monkeypatch.setattr(marker_walk, 'dungeon_marker', lambda image: ChestIndicator((640, 300), 40))
        main = type('Main', (ApproachWalk,), {
            'device': type('Device', (), {'image': None}), 'appear': lambda self, asset, **kwargs: False,
            '_approach_begin_way': lambda self, distance: begun.append(now[0])})()
        main.joystick = type('Stick', (), {
            'point': None, 'camera': 0., 'release': lambda self: None, 'camera_rest': lambda self: None,
            'camera_turn': lambda self, degree: None, 'steer': lambda self, bearing, run=False: None,
            'hold': lambda self, bearing, seconds, run=False: None,
            'jump': lambda self: None})()
        main.approach_walk_begin()
        main._approach_position, main._approach_left = False, 100.
        for _ in range(20):
            now[0] += 1
            main.approach_walk_step()
        assert begun and begun[0] > 114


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


class TestApproachGoal:
    def test_one_unread_look(self, monkeypatch):
        # 12-23: the line before a white wall is missed on 10 of 98 looks, and a look can take 7 s
        now, goal = [100.], [True]
        monkeypatch.setattr('time.time', lambda: now[0])
        main = type('Main', (ApproachWalk,), {'is_combat_approach': lambda self: goal[0], 'joystick': None})()
        main.approach_walk_begin()
        goal[0] = False
        assert not main.is_approach_goal()
        out = []
        main._approach_seen = now[0]
        for goal[0] in (True, False, True, False, False, True):
            out.append(main.is_approach_goal())
            now[0] += 5
        assert out == [True, True, True, True, False, True]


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
    """
    The world with the ground of a scene, the view turns 0.2 s after a drag and takes a second. The looks are those of
    10405 on 12-23 (scene 630, won): seconds between them, and frames taken while the last one was looked at
    """
    LOOKS = (.45, .5, .55, .6, .6, .65, .7, .7, .75, .8, .85, .9, .95, 1., 1.1, 1.2, 1.8, 2.3, 2.6, 4.5)
    image = None
    # Cells she falls from, and where the game puts her back then (620: 49 m from the 2nd place, 138 m from the 3rd)
    fall = None
    back = 281., 161.
    # Metres up she walks and jumps from a cell to the next
    step_up, jump_up = 0.4, 1.5

    def __init__(self, seed, route, way, reading, follow=-4.):
        super().__init__(seed, 10, reading)
        self.fallen = 0
        self.follow = follow
        self.dice = random.Random(seed + 77)
        # Seconds of an input and a frame through the stream, when the frame on hand was taken
        self.stream = self.dice.uniform(0.3, 0.8)
        self.frame_time = 0.
        # Metres the camera is above her, degrees it looks down
        self.above, self.pitch = 0.2, self.dice.uniform(2.5, 5.5)
        self.position = StagePosition(route, way)
        # The ground of the way before counts too
        self.grounds = [self.position, StagePosition(route, way, by=max(way - 1, 0))]
        rows, columns = np.nonzero(np.isfinite(route.dist[way]))
        x, z = (route.origin[0] + (columns + 0.5) * route.cell, route.origin[2] + (rows + 0.5) * route.cell)
        last = route.places[way - 1]
        spot = self.rng.choice(np.nonzero(np.hypot(x - last[0], z - last[2]) < 8)[0].tolist())
        self.x, self.y = float(x[spot]), float(z[spot])
        self.chest = float(route.places[way][0]), float(route.places[way][2])
        self.past = [(self.now, self.x, self.y, self.yaw)]
        self.turns = []
        self.jump, self.air = 0., None
        self.stop = None

    def project(self, x, y, yaw):
        """The marker as high in the view as the ground says, half a metre off here and there"""
        for ground in self.grounds:
            i, j, _ = ground._cell(np.array([x]), np.array([y]))
            if math.isfinite(ground.dist[i[0], j[0]]):
                off = 0.4 * math.sin(x / 3 + self.stream * 9) * math.sin(y / 4)
                self.below = float(ground.height[i[0], j[0]]) + off + self.above - self.position.goal[1]
                break
        return super().project(x, y, yaw)

    def next_look(self):
        look = self.dice.choice(self.LOOKS)
        self.run(look)
        age = 0.2 + self.dice.random() * 0.6 * look
        self.frame_time = self.now - age
        self.late = self.stream + age

    def step(self, x, y):
        """
        On the ground and not up a ledge; a jump carries her over both
        """
        here, there = (np.array([self.x]), np.array([self.y])), (np.array([x]), np.array([y]))
        if self.now < self.jump:
            # The last ground she was over, back there if the jump ends over none
            if self.air is None:
                self.air = self.x, self.y
            self.x, self.y = x, y
            if self.joined(*(np.array([v]) for v in (*self.air, x, y)), ledge=self.jump_up):
                self.air = x, y
            return
        if self.joined(*here, *there, ledge=self.step_up):
            self.x, self.y = x, y
        elif self.drop(x, y):
            self.put_back()

    def joined(self, *line, ledge):
        return any(ground._joined(*line, ledge=ledge)[0] for ground in self.grounds)

    def drop(self, x, y):
        if self.fall is None:
            return False
        i, j, _ = self.position._cell(np.array([x]), np.array([y]))
        return bool(self.fall[i[0], j[0]])

    def put_back(self):
        self.x, self.y = self.back
        self.air = None
        self.fallen += 1
        self.now += 4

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
            if self.stop and self.now >= self.stop:
                self.move = self.stop = None
            if self.move:
                bearing, speed = self.move
                way = math.radians(self.yaw + bearing)
                x, y = self.x + math.sin(way) * speed * 0.05, self.y + math.cos(way) * speed * 0.05
                self.step(x, self.y)
                self.step(self.x, y)
                self.yaw += self.follow * 0.05 * math.sin(math.radians(bearing))
            if self.air and self.now >= self.jump:
                if (self.x, self.y) != self.air and self.drop(self.x, self.y):
                    self.put_back()
                else:
                    self.x, self.y = self.air
                    self.air = None
            self.past.append((self.now, self.x, self.y, self.yaw))


class SceneStick(WorldStick):
    """A drag turns the view by as much as asked, 4.5 degrees off (39 drags of 12-23)"""

    def steer(self, bearing, run=False, radius=None):
        self.world.run(0.1)
        super().steer(bearing, run)
        self.world.move = self.world.move[0], MotionModel.RUN_SPEED if run else MotionModel.WALK_SPEED
        self.world.stop = None

    def release(self):
        # She runs on a bit
        if self.point is not None:
            self.world.stop = self.world.now + COAST
        self.point = None

    def camera_turn(self, degree):
        self.world.turning += degree + self.world.rng.gauss(0, 4.5)
        self.camera = degree
        self.world.run(0.35)

    def push(self, bearing, seconds, run=False):
        self.hold(bearing, seconds, run)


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
        device = world
        combat_dungeon = dungeon

        def appear(self, asset, **kwargs):
            return False

    main = Main()
    main.joystick = SceneStick(world)
    main.approach_walk_begin()
    main._approach_way = world.position.way - 1
    main._approach_first = round(math.dist(world.back, world.position.route.places[0][[0, 2]]))
    start = world.now
    while world.now - start < seconds:
        world.next_look()
        assert main.approach_walk_step()
        if world.distance <= 10:
            return main if get else world.now - start
    return main if get else None


class TestWalk:
    @pytest.mark.parametrize('follow', [-9., -4., 1.])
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
        world.LOOKS = (1.,)
        assert walk(monkeypatch, world, DUNGEON)
        assert not [line for line in logged if 'the host is slow' in line]
        world = SceneWorld(0, StageRoute.of(DUNGEON), 1, 'projection')
        world.LOOKS = (3.,)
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
