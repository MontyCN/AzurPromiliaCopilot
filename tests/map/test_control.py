"""
MapControl.goto around what the walk grid does not know, and riding long walks, with the point to point walk
replaced by a straight move that stops in front of walls.
"""
import math

import numpy as np
from alasio.testing.screenshot import image

from module.config.config_file import ConfigFile

from tasks.map.control.control import MapControl, MountMotion
from tasks.map.control.state import MOUNT_AREA
from tasks.map.control.waypoint import Waypoint
from tasks.map.route.walk import WalkPath


def plan_of(points):
    """A nav_plan() that plans points(start, end), a way on the mesh"""
    return lambda a, b, plane=None, radius=0., heights=None: WalkPath(points(a, b), 'mesh')


def crosses(p, q, a, b):
    def ccw(u, v, w):
        return (w[1] - u[1]) * (v[0] - u[0]) > (v[1] - u[1]) * (w[0] - u[0])
    return ccw(p, a, b) != ccw(q, a, b) and ccw(p, q, a) != ccw(p, q, b)


class FakeTracker:
    plane = 100000

    def __init__(self, position):
        self.position = position


class Walker:
    """
    Replaces MapControl._goto: the character goes straight to the waypoint and stops 1 m before a wall
    """

    def __init__(self, main, start, walls=()):
        self.main = main
        self.walls = list(walls)
        self.visited = []
        self.motions = []
        self.mounts = []
        self.riding = False
        main.__dict__['minimap'] = FakeTracker(start)
        main._goto = self.goto
        main.mount_set = self.mount_set
        main.nav_learn = lambda force=False: None
        main.nav_back_off = self.back_off
        main.nav_link = self.link
        main.NAV_FLY = False
        main.device.screenshot_interval_set = lambda interval=None: None
        self.backed = 0.5
        self.links = []

    def goto(self, waypoint, end=True, motion=None):
        here = self.main.minimap.position
        target = waypoint.position
        self.visited.append(target)
        self.motions.append(motion)
        for a, b in self.walls:
            if crosses(here, target, a, b):
                # Stop just before the wall
                d = math.dist(here, target)
                t = 0.
                while t < 1 and not crosses(here, (here[0] + (target[0] - here[0]) * t,
                                                   here[1] + (target[1] - here[1]) * t), a, b):
                    t += 0.5 / d
                t = max(t - 1 / d, 0.)
                self.main.minimap.position = (here[0] + (target[0] - here[0]) * t, here[1] + (target[1] - here[1]) * t)
                return ['stuck']
        self.main.minimap.position = target
        return ['arrive']

    def mount_set(self, ride):
        self.mounts.append(ride)
        self.riding = ride
        self.main.nav_riding = ride
        return True

    def link(self, kind, takeoff, landing):
        """Over a link of the mesh to its landing"""
        self.links.append(kind)
        self.main.minimap.position = tuple(landing)
        return 'over'

    def back_off(self, heading, seconds=0.8):
        """Steps back 0.5 m, or not at all when trapped"""
        here = self.main.minimap.position
        rad = math.radians(heading + 180)
        self.main.minimap.position = (here[0] + self.backed * math.sin(rad), here[1] + self.backed * math.cos(rad))
        return self.backed


class TestGotoAround:
    @image('map/minimap/landing_wolf_icons.webp')
    def test_straight(self, main: MapControl):
        walker = Walker(main, (-220., -612.))
        assert main.goto(Waypoint((-220., -596.6))) == ['arrive']
        assert walker.visited == [(-220., -596.6)]
        assert walker.mounts == []

    @image('map/minimap/landing_wolf_icons.webp')
    def test_around_unknown_wall(self, main: MapControl):
        # The wall the live demo ran into south of the camp: 12 m wide, across the straight line
        wall = ((-213., -618.), (-201., -618.))
        walker = Walker(main, (-207.1, -610.), walls=[wall])
        result = main.goto(Waypoint((-204.6, -628.9)))
        assert result == ['arrive']
        assert main.minimap.position == (-204.6, -628.9)
        # It went around: some via point lies beyond an end of the wall
        assert any(p[0] < -213. or p[0] > -201. for p in walker.visited[1:-1])
        assert main._nav_blocked[100000]

    @image('map/minimap/landing_wolf_icons.webp')
    def test_gives_up(self, main: MapControl):
        # A closed box around the target: stuck after REPLAN_MAX detours
        box = [((-210., -630.), (-200., -630.)), ((-200., -630.), (-200., -620.)),
               ((-200., -620.), (-210., -620.)), ((-210., -620.), (-210., -630.))]
        Walker(main, (-205., -605.), walls=box)
        assert main.goto(Waypoint((-205., -625.))) == ['stuck']

    @image('map/minimap/landing_wolf_icons.webp')
    def test_trapped(self, main: MapControl):
        # Stuck right away and stepping back does not move: trapped, no detour is tried
        wall = ((-210., -611.), (-200., -611.))
        walker = Walker(main, (-205., -610.5), walls=[wall])
        walker.backed = 0.
        assert main.goto(Waypoint((-205., -630.))) == ['stuck']
        assert main.nav_stats.get('trapped') == 1
        assert not main.nav_stats.get('replan', 0) > 1

    @image('map/minimap/landing_wolf_icons.webp')
    def test_stuck_riding_goes_on_foot(self, main: MapControl):
        # A ride of 100 m: riding from 50 m as before the dash on foot
        main.MOUNT_DISTANCE = 50.
        wall = ((-226., -560.), (-214., -560.))
        walker = Walker(main, (-220., -640.), walls=[wall])
        assert main.goto(Waypoint((-220., -540.))) == ['arrive']
        # On, off at the wall, then around on foot
        assert walker.mounts[:2] == [True, False]
        assert main.minimap.position == (-220., -540.)

    @image('map/minimap/landing_wolf_icons.webp')
    def test_no_way_is_not_walked(self, main: MapControl):
        # Neither the mesh nor the grid has a way: no blind line, the caller chooses another start
        walker = Walker(main, (-220., -612.))
        main.nav_plan = lambda a, b, plane=None, radius=0., heights=None: WalkPath([], 'no_route', 'test')
        assert main.goto(Waypoint((-220., -580.))) == ['unreachable']
        assert walker.visited == [] and main.nav_stats.get('unreachable') == 1

    @image('map/minimap/landing_wolf_icons.webp')
    def test_plan_to_the_arrival_range(self, main: MapControl):
        # The target inside a rock: the mesh's way ends next to it, walked to, then the target itself
        walker = Walker(main, (-220., -612.))
        radii = []

        def nav_plan(a, b, plane=None, radius=0., heights=None):
            radii.append(radius)
            return WalkPath([(-221., -600.), (-221.5, -583.)], 'mesh')

        main.nav_plan = nav_plan
        assert main.goto(Waypoint((-220., -580.), threshold=2., blocked_threshold=3.5)) == ['arrive']
        assert walker.visited == [(-221., -600.), (-221.5, -583.), (-220., -580.)]
        assert radii == [3.5]

    @image('map/minimap/landing_wolf_icons.webp')
    def test_results_per_waypoint(self, main: MapControl):
        # Hidden via points do not add results: one 'arrive' per waypoint of the caller
        wall = ((-213., -618.), (-201., -618.))
        Walker(main, (-207.1, -610.), walls=[wall])
        result = main.goto(Waypoint((-207., -614.)), Waypoint((-204.6, -628.9)))
        assert result == ['arrive', 'arrive']


class TestMount:
    @image('map/minimap/landing_wolf_icons.webp')
    def test_long_walk_rides(self, main: MapControl, monkeypatch):
        # One straight walk: the via points the walk grid puts around obstacles are not what this test is about
        monkeypatch.setattr(main, 'NAV_GRID', False)
        walker = Walker(main, (-220., -612.))
        # A straight walk: where the walk grid puts its via points is not the point here
        main.NAV_GRID = False
        target = (-100., -500.)
        assert main.goto(Waypoint(target)) == ['arrive']
        # On, then off before the end, the last metres on foot
        assert walker.mounts == [True, False]
        assert walker.motions[-1] is not MountMotion
        assert MountMotion in walker.motions
        dismount = walker.visited[-2]
        assert abs(math.dist(dismount, target) - main.DISMOUNT_DISTANCE) < 0.1

    @image('map/minimap/landing_wolf_icons.webp')
    def test_short_walk_on_foot(self, main: MapControl):
        walker = Walker(main, (-220., -612.))
        assert main.goto(Waypoint((-220., -580.))) == ['arrive']
        assert walker.mounts == []

    @image('map/minimap/landing_wolf_icons.webp')
    def test_mid_walk_on_foot(self, main: MapControl):
        # 120 m: on foot with the dash is faster than riding up to MOUNT_DISTANCE (bench 12-04)
        walker = Walker(main, (-220., -612.))
        assert main.goto(Waypoint((-220., -492.))) == ['arrive']
        assert walker.mounts == []

    @image('map/minimap/landing_wolf_icons.webp')
    def test_no_mount_when_disabled(self, main: MapControl):
        walker = Walker(main, (-220., -612.))
        main.map_mount = False
        assert main.goto(Waypoint((-220., -500.))) == ['arrive']
        assert walker.mounts == []


class TestState:
    @image('map/control/hud_on_foot.webp')
    def test_on_foot(self, main: MapControl):
        assert not main.is_mounted()
        assert main.is_mount_available()

    @image('map/control/hud_on_foot.webp')
    def test_on_foot_over_a_light_floor(self, main: MapControl):
        # 弗利斯 12-24 11:26: the wooden stage round the button counted 915 yellow px, the white saddle none
        x1, y1, x2, y2 = MOUNT_AREA
        y, x = np.mgrid[y1:y2, x1:x2]
        floor = np.hypot(x - 68, y - 566) > 26
        main.device.image = main.device.image.copy()
        main.device.image[y1:y2, x1:x2][floor] = (240, 205, 160)
        assert floor.sum() >= 900
        assert not main.is_mounted()
        assert main.is_mount_available()

    @image('map/control/hud_riding.webp')
    def test_riding(self, main: MapControl):
        assert main.is_mounted()
        assert main.is_mount_available()

    @image('map/control/hud_home.webp')
    def test_no_mount_in_the_homestead(self, main: MapControl):
        assert not main.is_mounted()
        assert not main.is_mount_available()

    @image('map/minimap/landing_wolf_icons.webp')
    def test_masked(self, main: MapControl):
        # The minimap captures black out the rest of the HUD: no mount button
        assert not main.is_mount_available()


class TestObstacleMemory:
    @image('map/minimap/landing_wolf_icons.webp')
    def test_two_runs_needed(self, main: MapControl):
        import tempfile
        folder = tempfile.mkdtemp()
        main._blocked_file = lambda plane: ConfigFile('apc', f'nav_{plane}', folder=str(folder))
        main.__dict__['minimap'] = FakeTracker((-207.1, -616.1))
        main.nav_block((-207.1, -616.1), 180.)
        cells = main.nav_blocked_cells(100000)
        assert cells, 'blocked for the rest of this run'
        main.nav_blocked_save()
        main.nav_blocked_save()
        assert main.nav_blocked_cells(100000) == cells, 'still blocked in this run after saving, counted once'

        # The next run: one stuck walk is not enough to trust the obstacle
        second = MapControl.__new__(type(main))
        second.__dict__.update({k: v for k, v in main.__dict__.items()
                                if not k.startswith('_nav') and k != 'nav_stats'})
        second._blocked_file = main._blocked_file
        second.__dict__['_nav_learned_planes'] = set()
        second.nav_learned_load()
        assert not second.nav_blocked_cells(100000)
        # Stuck there again: blocked now, and saved with two hits
        second.nav_block((-207.1, -616.1), 180.)
        second.nav_blocked_save()
        third = MapControl.__new__(type(main))
        third.__dict__.update({k: v for k, v in second.__dict__.items()
                               if not k.startswith('_nav') and k != 'nav_stats'})
        third._blocked_file = main._blocked_file
        third.__dict__['_nav_learned_planes'] = set()
        third.nav_learned_load()
        assert third.nav_blocked_cells(100000) == cells


class TestWalkCombat:
    @image('map/control/hud_on_foot.webp')
    def test_hp_full(self, main: MapControl):
        assert main.hp_ratio() == 1.
        assert not main.is_field_combat()

    @image('map/control/hud_on_foot.webp')
    def test_hurt_twice_hands_over(self, main: MapControl):
        readings = iter([0.98, 0.9, 0.9, 0.98, 0.9, 0.85, 0.85, 0.85, 0.3, 0.2, 0.2])
        main.hp_ratio = lambda: next(readings)
        handled = []

        def handle():
            handled.append(now)
            return len(handled) < 2

        main.handle_walk_combat = handle
        state = dict(hp=0., hurt=None, quiet=0.)
        now = 0.
        results = []
        for n in range(8):
            now += 0.35
            results.append(main._walk_combat(state, now))
            # Two quick looks are an effect over the bar
            assert bool(handled) == (n >= 6)
        # Down for HURT_SECONDS: handed over, the handler walks on (flees)
        assert not any(results)
        # quiet for 3 s, then a further drop: the handler says stop
        state['quiet'] = 0.
        assert main._walk_combat(state, now + 0.3) is False
        assert main._walk_combat(state, now + 0.6) is False
        assert main._walk_combat(state, now + 1.) is True

    @image('map/control/hud_on_foot.webp')
    def test_flee_while_healthy(self, main: MapControl):
        assert main.handle_walk_combat() is True


class TestMountButton:
    @image('map/control/hud_riding_stuck.webp')
    def test_riding_in_the_field(self, main: MapControl):
        assert main.is_mounted()
        assert main.is_mount_available()

    @image('map/control/hud_on_foot_flowers.webp')
    def test_on_foot_over_yellow_flowers(self, main: MapControl):
        # Pink and yellow flowers behind the translucent button are not a yellow saddle
        assert not main.is_mounted()
        assert main.is_mount_available()


class TestBackOff:
    @image('map/control/hud_on_foot.webp')
    def test_sides_when_the_way_back_is_blocked(self, main: MapControl):
        """Straight back does not move (the follower kibo behind), the first side with a dash does"""
        steps = []

        class Joystick:
            camera = 0.

            def steer(self, bearing, run=False):
                steps.append(bearing)

            def dash(self):
                steps.append('dash')

            def release(self):
                pass

        class Result:
            def __init__(self, position):
                self.position = position

        class Tracker(FakeTracker):
            def update(self, image, rotation=True):
                # The step straight back goes nowhere, the side step moves 1 m
                if len(steps) > 1:
                    self.position = (1., 0.)
                return Result(self.position)

        main.__dict__['minimap'] = Tracker((0., 0.))
        main.__dict__['joystick'] = Joystick()
        main.device.screenshot = lambda: main.device.image
        assert main.nav_back_off(0., seconds=0.3) == 1.
        assert steps == [180., 90., 'dash']

    @image('map/control/hud_on_foot.webp')
    def test_trapped(self, main: MapControl):
        class Joystick:
            camera = 0.

            def steer(self, bearing, run=False):
                pass

            def dash(self):
                pass

            def release(self):
                pass

        class Tracker(FakeTracker):
            def update(self, image, rotation=True):
                return self

        main.__dict__['minimap'] = Tracker((0., 0.))
        main.__dict__['joystick'] = Joystick()
        main.device.screenshot = lambda: main.device.image
        assert main.nav_back_off(90., seconds=0.1) == 0.


class TestRoadDetour:
    @image('map/minimap/landing_wolf_icons.webp')
    def test_roads_after_two_stuck(self, main: MapControl):
        """A wall the walk grid never learns: the straight line twice, then around by the roads, once"""
        start, target = (137.3, -311.6), (229.3, -329.6)
        wall = ((150., -326.), (150., -250.))
        walker = Walker(main, start, walls=[wall])
        main.nav_plan = plan_of(lambda a, b: [tuple(b)])
        main.nav_block = lambda position, heading, wide=False: None
        roads = []

        def road_path(a, b, plane=None):
            roads.append(a)
            return [(145., -335.), (200., -340.), tuple(b)]

        main.nav_road_path = road_path
        assert main.goto(Waypoint(target)) == ['arrive']
        assert main.nav_stats.get('road_detour') == 1
        assert len(roads) == 1
        assert main.minimap.position == target
        # Round the end of the wall
        assert (145., -335.) in walker.visited


class TestGridCells:
    @image('map/minimap/landing_wolf_icons.webp')
    def test_old_obstacles_on_the_grid_of_now(self, main: MapControl, tmp_path):
        """Obstacles remembered on a 4 m grid land on the cells of now they cover"""
        walk = main.nav_walk(100000)
        i, j = 100, 150
        ConfigFile('apc', 'nav_old', folder=str(tmp_path)).save(
            dict(plane=100000, cell=4.0, origin=list(walk.origin), blocked=[[i, j, 3]]))
        main.__dict__['minimap'] = FakeTracker((0., 0.))
        main._blocked_file = lambda plane: ConfigFile('apc', 'nav_old', folder=str(tmp_path))
        main._learned_file = lambda plane: ConfigFile('apc', 'walk_none', folder=str(tmp_path))
        main.__dict__['_nav_learned_planes'] = set()
        main.__dict__['_nav_blocked_saved'] = {}
        main.nav_learned_load()
        saved = main._nav_blocked_saved[100000]
        assert len(saved) == (4. / walk.cell) ** 2
        assert set(saved.values()) == {3}
        x0, z0 = walk.origin[0] + i * 4., walk.origin[1] - j * 4.
        for c in saved:
            x, z = walk.centre(*c)
            assert x0 <= x < x0 + 4 and z0 - 4 < z <= z0


class TestDash:
    @image('map/minimap/landing_wolf_icons.webp')
    def test_dash_due(self, main: MapControl):
        """On foot, running, with a fix, once a second, more than 8 m from a waypoint that is not a take-off"""
        from tasks.map.route.navmesh import LinkPoint
        far, near = Waypoint((0., 30.)), Waypoint((0., 6.))
        here = (0., 0.)
        assert main._nav_dash_due(far, here, run=True, reckoned=False, since=1.2)
        assert not main._nav_dash_due(far, here, run=True, reckoned=False, since=0.5)
        assert not main._nav_dash_due(near, here, run=True, reckoned=False, since=5.)
        assert not main._nav_dash_due(far, here, run=False, reckoned=False, since=5.)
        assert not main._nav_dash_due(far, here, run=True, reckoned=True, since=5.)
        assert not main._nav_dash_due(Waypoint(LinkPoint(0., 30., 'jump', 1.)), here, run=True, reckoned=False,
                                      since=5.)
        main.nav_riding = True
        assert not main._nav_dash_due(far, here, run=True, reckoned=False, since=5.)
        main.nav_riding = False
        main.NAV_DASH = False
        assert not main._nav_dash_due(far, here, run=True, reckoned=False, since=5.)

    @image('map/minimap/landing_wolf_icons.webp')
    def test_no_dash_in_water_or_at_an_edge(self, main: MapControl):
        """
        Bench 12-04 18:24: the herbs on the island west of 灰石遗迹, one ended in the lake below its west edge, one
        under water. The walk grid of 新芽山谷 tells the lake and the island's rocks
        """
        main.__dict__['minimap'] = FakeTracker((0., 0.))
        island = Waypoint((-444.6, -364.4))
        # Swimming in the lake east of the island
        assert not main._nav_dash_due(island, (-415., -360.), run=True, reckoned=False, since=5.)
        # On the island, its rocks between her and the herb
        assert not main._nav_dash_due(Waypoint((-480., -362.)), (-460., -363.), run=True, reckoned=False, since=5.)
        # The open road south of 狼嚎平原: dash
        assert main._nav_dash_due(Waypoint((-175., -689.8)), (-215., -620.5), run=True, reckoned=False, since=5.)


class TestHeight:
    @image('map/minimap/landing_wolf_icons.webp')
    def test_heights_of_a_plan(self, main: MapControl):
        # A waypoint without a height plans in 2D; with one, her height where known within 8 m of where it was set
        assert main.nav_heights((0., 0.), Waypoint((0., 30.))) is None
        assert main.nav_heights((0., 0.), Waypoint((0., 30.), height=208.66)) == (None, 208.66)
        main.nav_height_set(296.7, (1., 1.))
        assert main.nav_heights((0., 0.), Waypoint((0., 30.), height=208.66)) == (296.7, 208.66)
        assert main.nav_heights((0., 20.), Waypoint((0., 30.), height=208.66)) == (None, 208.66)


class TestLayerUnreachable:
    @image('map/minimap/landing_wolf_icons.webp')
    def test_no_way_to_the_layer(self, main: MapControl):
        # A waypoint of known height on a layer the mesh has no way to: not walked, the caller has a way of its own
        walker = Walker(main, (-220., -612.))
        layers = []

        def nav_reaches(start, end, plane=None, metres=None, heights=None):
            layers.append(heights)
            return False

        main.nav_reaches = nav_reaches
        assert main.goto(Waypoint((-220., -580.), height=208.66)) == ['unreachable']
        assert walker.visited == [] and layers == [(None, 208.66)]
        # Without a height: walked as before
        assert main.goto(Waypoint((-220., -580.))) == ['arrive']


class TestStaleFix:
    @image('map/control/hud_on_foot.webp')
    def test_stalled_loop_relocates(self, main: MapControl):
        """
        A fix, then 25 s without a frame (bench 12-04 23:14 on a loaded host: the joystick held all along, 98 m past
        the waypoint): the fix is too old to reckon from, the big map is asked; no answer, lost
        """
        import time

        class Joystick:
            camera = 0.

            def steer(self, bearing, run=False):
                pass

            def jump(self):
                pass

            def dash(self):
                pass

            def release(self):
                pass

        class Result:
            local = False
            camera = None
            rotation = None

            def __init__(self, position):
                self.position = position

        frames = []

        class Tracker(FakeTracker):
            def update(self, image, now=None, rotation=True):
                return Result((0., 0.) if len(frames) <= 1 else None)

            def reckon(self, position, radius, now=None):
                pass

        start = time.time()

        def screenshot():
            frames.append(1)
            return start if len(frames) <= 1 else start + 25.

        main.__dict__['minimap'] = Tracker((0., 0.))
        main.__dict__['joystick'] = Joystick()
        main.map_screenshot = screenshot
        main.is_in_main = lambda: True
        main.device.stuck_record_clear = main.device.click_record_clear = lambda: None
        asked = []
        main.nav_relocate = lambda: asked.append(1)
        assert main._goto(Waypoint((0., 60.)), end=True) == ['lost']
        assert asked == [1]


class TestReckonedStill:
    @image('map/control/hud_on_foot.webp')
    def test_relocated_at_the_same_spot_is_stuck(self, main: MapControl):
        """
        No fix of the minimap, reckoning walks on, the big map finds her at the same spot every time (homeicons,
        12-04 in the homestead: pinned among buildings until GameTooManyClickError): stuck at the second fix
        """
        import time

        class Joystick:
            camera = 0.

            def steer(self, bearing, run=False):
                pass

            def jump(self):
                pass

            def release(self):
                pass

        class Result:
            position = None
            local = False
            camera = None
            rotation = None

        class Tracker(FakeTracker):
            def update(self, image, now=None, rotation=True):
                return Result()

            def reckon(self, position, radius, now=None):
                pass

        main.__dict__['minimap'] = Tracker((0., 0.))
        main.__dict__['joystick'] = Joystick()
        main.map_screenshot = lambda: time.time()
        main.is_in_main = lambda: True
        main.device.stuck_record_clear = main.device.click_record_clear = lambda: None
        main.RECKON_RELOCATE = 0.3
        fixes = []
        main.nav_relocate = lambda: fixes.append(1) or (0.4, 0.2)
        assert main._goto(Waypoint((0., 60.)), end=True) == ['stuck']
        assert len(fixes) == 2 and main.nav_stats.get('relocate_still') == 1


class TestGates:
    @image('map/minimap/landing_wolf_icons.webp')
    def test_closed_gates(self, main: MapControl):
        """
        The world gates that close ground stand unless provably open (no quest reader: all of them): the storm wall
        before 迹影崖谷 until 歧路分途 node 4, the Suya poison boxes until 圣树的职责 node 11; the height-limit box
        around 弗利斯城邦's arrival point closes nothing
        """
        from tasks.map.keywords import Teleport
        from tasks.map.route.walk import BLOCKED
        main.__dict__['minimap'] = FakeTracker((0., 0.))
        assert {g.id for g in main.nav_gates_closed(100000)} == {200943, 1001409, 1800010, 1800017}
        assert {g.id for g in main.nav_gates_closed(101000)} == {1400034}
        landing = Teleport.find(1000005).landing
        assert main.nav_gate_at(100000, landing).id == 200943
        assert main.nav_gate_at(100000, (-220., -612.)) is None
        assert main.nav_gate_at(101000, Teleport.find('弗利斯城·星脉节点').landing) is None
        walk = main.nav_walk(100000)
        assert walk.classes[walk.cell_of(*landing)[::-1]] == BLOCKED
        # The storm wall taken down: its landing open (no poison box there)
        main.nav_condition = lambda condition: True if condition == '12045#106019#4' else None
        assert main.nav_gate_at(100000, landing) is None
        walk = main.nav_walk(100000)
        assert walk.classes[walk.cell_of(*landing)[::-1]] != BLOCKED
        # Put up by a quest step the account provably has not done: not there
        main.nav_condition = lambda condition: False if condition == '12045#102035#24' else None
        assert main.nav_gates_closed(101000) == []


class TestMarkSolid:
    @image('map/minimap/landing_wolf_icons.webp')
    def test_mark_has_no_gaps(self, main: MapControl):
        # On a fine grid the marked area is solid: every cell between the near and far edge is in it
        main.__dict__['minimap'] = FakeTracker((-220., -612.))
        main.nav_block((-220., -612.), 0.)
        walk = main.nav_walk(100000)
        cells = main._nav_blocked[100000]
        i0, j0 = walk.cell_of(-220., -612.)
        ahead = [walk.cell_of(-220. + side, -612. + 3.) for side in (-3., -1., 0., 1., 3.)]
        assert all(c in cells for c in ahead if c != (i0, j0))


class TestFollower:
    @image('map/control/follower_out.webp')
    def test_out(self, main: MapControl):
        assert main.follower_state() == 'out'

    @image('map/control/follower_away.webp')
    def test_away(self, main: MapControl):
        assert main.follower_state() == 'away'

    @image('map/control/hud_on_foot.webp')
    def test_stuck_twice_puts_it_away(self, main: MapControl):
        """Stuck twice at one spot: the follower goes away for the rest of the walk, and comes back at its end"""
        wall = ((-226., -560.), (-214., -560.))
        walker = Walker(main, (-220., -580.), walls=[wall])
        main.nav_plan = plan_of(lambda a, b: [tuple(b)])
        main.nav_block = lambda position, heading, wide=False: None
        walker.backed = 0.6
        states = []
        main.follower_state = lambda: 'out'

        def follower_set(out):
            states.append(out)
            return True

        main.follower_set = follower_set
        assert main.goto(Waypoint((-220., -540.))) == ['stuck']
        assert states == [False, True]
        assert main.nav_stats.get('follower_away') == 1
        assert not main.nav_follower_away


class TestLinks:
    """Links between parts of the navigation mesh: the take-off point is a LinkPoint with its kind"""

    @staticmethod
    def links(main, ok=True):
        crossed = []

        def nav_link(kind, takeoff, landing):
            crossed.append((kind, tuple(takeoff), tuple(landing)))
            if ok:
                main.minimap.position = tuple(landing)
            return 'over' if ok else 'failed'

        main.nav_link = nav_link
        return crossed

    @image('map/minimap/landing_wolf_icons.webp')
    def test_via_link(self, main: MapControl):
        from tasks.map.route.navmesh import LinkPoint
        walker = Walker(main, (-220., -612.))
        takeoff, landing, target = LinkPoint(-220., -600., 'drop', -3.3), (-220., -598.), (-220., -580.)
        main.nav_plan = plan_of(lambda a, b: [takeoff, landing, tuple(b)] if a[1] < -600.5 else [tuple(b)])
        crossed = self.links(main)
        assert main.goto(Waypoint(target)) == ['arrive']
        assert crossed == [('drop', (-220., -600.), landing)]
        assert walker.visited[0] == (-220., -600.)

    @image('map/minimap/landing_wolf_icons.webp')
    def test_failed_link_is_stuck(self, main: MapControl):
        """The link does not work: a stuck walk there, marked, and the way around without it"""
        from tasks.map.route.navmesh import LinkPoint
        Walker(main, (-220., -612.))
        takeoff, landing, target = LinkPoint(-220., -600., 'jump', 1.2), (-220., -597.), (-220., -580.)
        plans = []

        def nav_path(a, b):
            plans.append(a)
            return [takeoff, landing, tuple(b)] if len(plans) == 1 else [tuple(b)]

        main.nav_plan = plan_of(nav_path)
        marks = []
        main.nav_block = lambda position, heading, wide=False: marks.append(round(heading))
        crossed = self.links(main, ok=False)
        assert main.goto(Waypoint(target)) == ['arrive']
        assert len(crossed) == 1 and len(plans) == 2
        # Marked towards the landing, north
        assert marks == [0] or marks == [360]
        assert main.nav_stats.get('replan') == 1

    @image('map/minimap/landing_wolf_icons.webp')
    def test_riding_gets_off_before_a_link(self, main: MapControl):
        from tasks.map.route.navmesh import LinkPoint
        main.MOUNT_DISTANCE = 50.
        walker = Walker(main, (-220., -700.))
        takeoff, landing = LinkPoint(-220., -600., 'gap', 0.4), (-220., -598.)
        main.nav_plan = plan_of(lambda a, b: [takeoff, landing, tuple(b)] if a[1] < -600.5 else [tuple(b)])
        self.links(main)
        assert main.goto(Waypoint((-220., -560.))) == ['arrive']
        assert walker.mounts[:2] == [True, False]

    @image('map/minimap/landing_wolf_icons.webp')
    def test_caller_link_waypoint(self, main: MapControl):
        """World's waypoints keep the LinkPoints of its plan: one result per waypoint, the link crossed between"""
        from tasks.map.route.navmesh import LinkPoint
        Walker(main, (-220., -612.))
        main.nav_plan = plan_of(lambda a, b: [tuple(b)])
        crossed = self.links(main)
        takeoff = LinkPoint(-220., -600., 'drop', -3.3)
        result = main.goto(Waypoint(takeoff), Waypoint((-220., -598.)), Waypoint((-220., -580.)))
        assert result == ['arrive', 'arrive', 'arrive']
        assert crossed == [('drop', (-220., -600.), (-220., -598.))]

    @image('map/control/hud_on_foot.webp')
    def test_nav_link_jump(self, main: MapControl):
        from tasks.map.route.navmesh import LinkPoint
        actions = []

        class Joystick:
            camera = 0.

            def steer(self, bearing, run=False):
                actions.append(('steer', round(bearing), run))

            def jump(self):
                actions.append('jump')

            def release(self):
                actions.append('release')

        class Result:
            def __init__(self, position):
                self.position = position
                # The arrow points at the landing at once
                self.rotation = 90.

        landed = {}

        class Tracker(FakeTracker):
            def update(self, image, rotation=True):
                return Result(landed.get('at', self.position))

        main.__dict__['minimap'] = Tracker((0., 0.))
        main.__dict__['joystick'] = Joystick()
        main.device.screenshot = lambda: main.device.image
        main.LINK_HOLD = {'jump': 0., 'gap': 0., 'drop': 0.}
        main.LINK_TURN = 0.3
        main.LINK_SETTLE = 0.1
        takeoff = LinkPoint(0., 0., 'jump', 1.0)
        # Over: 2.5 m along a 2.2 m link
        landed['at'] = (2.5, 0.)
        assert main.nav_link('jump', takeoff, (2.2, 0.)) == 'over'
        # Face the landing at a walk, then run and jump
        assert actions == [('steer', 90, False), ('steer', 90, True), 'jump', 'release']
        # Against the wall at the take-off
        landed['at'] = (0.3, 0.)
        assert main.nav_link('jump', takeoff, (2.2, 0.)) == 'failed'
        # Far enough along, but 5.9 m off the line (the live check counted this one as over)
        landed['at'] = (2.5, 5.9)
        assert main.nav_link('jump', takeoff, (2.2, 0.)) == 'failed'
        assert main.nav_stats['link_jump'] == 3 and main.nav_stats['link_jump_ok'] == 1
        # Not across after the first jump: the second one in the air, the double jump; none once across
        actions.clear()
        main.LINK_HOLD = {'jump': 0.5, 'gap': 0.5, 'drop': 0.}
        main.LINK_JUMP_GAP = 0.
        landed['at'] = (0.3, 0.)
        assert main.nav_link('jump', takeoff, (2.2, 0.)) == 'failed'
        assert actions.count('jump') == 2
        actions.clear()
        landed['at'] = (2.5, 0.)
        assert main.nav_link('gap', takeoff, (2.2, 0.)) == 'over'
        assert actions.count('jump') == 1

    @image('map/control/hud_on_foot.webp')
    def test_nav_link_no_facing_no_jump(self, main: MapControl):
        from tasks.map.route.navmesh import LinkPoint
        actions = []

        class Joystick:
            camera = 0.

            def steer(self, bearing, run=False):
                actions.append(('steer', round(bearing), run))

            def jump(self):
                actions.append('jump')

            def release(self):
                actions.append('release')

        class Result:
            position = (0., 0.)
            # The arrow points elsewhere all the time
            rotation = 270.

        class Tracker(FakeTracker):
            def update(self, image, rotation=True):
                return Result()

        main.__dict__['minimap'] = Tracker((0., 0.))
        main.__dict__['joystick'] = Joystick()
        main.device.screenshot = lambda: main.device.image
        main.LINK_TURN = 0.2
        assert main.nav_link('gap', LinkPoint(0., 0., 'gap', 0.2), (2.2, 0.)) == 'alignment'
        assert 'jump' not in actions and actions[-1] == 'release'

    @image('map/control/hud_on_foot.webp')
    def test_nav_link_no_fix_is_unknown(self, main: MapControl):
        from tasks.map.route.navmesh import LinkPoint

        class Joystick:
            camera = 0.

            def steer(self, bearing, run=False):
                pass

            def jump(self):
                pass

            def release(self):
                pass

        class Result:
            position = None
            rotation = None

        class Tracker(FakeTracker):
            def update(self, image, rotation=True):
                return Result()

        main.__dict__['minimap'] = Tracker((0., 0.))
        main.__dict__['joystick'] = Joystick()
        main.device.screenshot = lambda: main.device.image
        main.LINK_HOLD = {'drop': 0.1}
        main.LINK_SETTLE = 0.1
        assert main.nav_link('drop', LinkPoint(0., 0., 'drop', -3.), (2.2, 0.)) == 'unknown'

    @image('map/control/hud_on_foot.webp')
    def test_nav_link_pad_and_dismount_braking(self, main: MapControl):
        from tasks.map.route.navmesh import LinkPoint

        class Joystick:
            camera = 0.
            steers = []
            releases = 0
            jumps = 0

            def steer(self, b, run=False):
                self.steers.append((round(b), run))

            def jump(self):
                self.jumps += 1

            def release(self):
                self.releases += 1

        class Result:
            def __init__(self, position):
                self.position = position

        positions = [(0.9, 0.), (0.3, 0.), (10., 0.), (10.1, 0.), (10.1, 0.)]

        class Tracker(FakeTracker):
            def update(self, image, rotation=True):
                return Result(positions.pop(0) if positions else (10.1, 0.))

        main.__dict__['minimap'] = Tracker((0.9, 0.))
        joy = Joystick()
        main.__dict__['joystick'] = joy
        main.device.screenshot = lambda: main.device.image
        main.nav_height_set(274.1, (0., 0.))
        takeoff = LinkPoint(0., 0., 'pad', 13.3)
        assert main.nav_link('pad', takeoff, (10., 0.)) == 'over'
        assert joy.jumps >= 1
        assert main.nav_stats.get('link_pad_ok') == 1
        assert abs(main.nav_height - 287.4) < 0.05

        # Mounted goto before a LinkPoint dismounts via _ride_to_dismount and enables end=True braking
        del main.__dict__['joystick']
        main.nav_stats.clear()
        main.MOUNT_DISTANCE = 50.
        walker = Walker(main, (-220., -700.))
        end_flags = []
        orig_goto = walker.goto

        def spy_goto(waypoint, end=True, motion=None):
            end_flags.append((tuple(waypoint.position), end, waypoint.threshold))
            return orig_goto(waypoint, end=end, motion=motion)

        main._goto = spy_goto
        pad_wp = LinkPoint(-220., -600., 'pad', 13.3)
        main.nav_plan = plan_of(lambda a, b: [tuple(b)])
        assert main.goto(Waypoint(pad_wp), Waypoint((-220., -590.)), Waypoint((-220., -560.))) == [
            'arrive', 'arrive', 'arrive']
        assert walker.mounts[:2] == [True, False]
        pad_call = next(c for c in end_flags if c[0] == (-220., -600.))
        assert pad_call[1] is True and pad_call[2] == main.PAD_TAKEOFF


class TestRoadDecayAndRobustness:
    @image('map/minimap/landing_wolf_icons.webp')
    def test_road_obstacle_protection_and_decay(self, main: MapControl, tmp_path):
        from tasks.map.route.walk import ROAD, load_walk
        walk = load_walk(100000)
        road_cell = (680, 582)
        assert walk.classes[road_cell[1], road_cell[0]] == ROAD
        main._blocked_file = lambda plane: ConfigFile('apc', f'nav_{plane}', folder=str(tmp_path))
        pos = walk.centre(*road_cell)
        main.__dict__['minimap'] = FakeTracker(pos)
        main._nav_blocked[100000] = {road_cell: 1}
        assert road_cell not in main.nav_blocked_cells(100000)
        # Persist across 2 runs (< ROAD_OBSTACLE_PERSIST=5) stays open, then decays on clean save
        main._nav_blocked_saved[100000] = {road_cell: 2}
        assert road_cell not in main.nav_blocked_cells(100000)
        main._nav_blocked[100000] = {}
        main.nav_blocked_save()
        assert main._nav_blocked_saved[100000].get(road_cell) == 1

    @image('combat/field_combo.webp')
    def test_lock_hijack_unlock(self, main: MapControl, clock):
        import glob
        import time as _t
        assert main.is_locked_on(main.device.image) is True
        for path in ('collection/combat/manual_weapon_combo.webp', 'collection/map/control/hud_on_foot.webp'):
            if glob.glob(path):
                from PIL import Image
                assert main.is_locked_on(np.asarray(Image.open(path).convert('RGB'))) is False

        taps = []

        class Joystick:
            camera = 0.

            def steer(self, b, run=False):
                pass

            def release(self):
                pass

            def tap(self, point):
                x, y = point
                taps.append((x, y))

        class Result:
            local = True
            camera = 0.
            rotation = None

            def __init__(self, pos):
                self.position = pos

        # Simulated divergence (>25 deg) while locked triggers FIGHT_LOCKON, then reaches goal cleanly
        steps = [(0., 0.), (2., 0.), (2., 2.), (0., 6.), (0., 10.)]
        idx = {'i': 0}

        class Tracker(FakeTracker):
            def update(self, image, now=None, rotation=True):
                i = min(idx['i'], len(steps) - 1)
                idx['i'] += 1
                self.position = steps[i]
                return Result(steps[i])

        main.__dict__['minimap'] = Tracker((0., 0.))
        main.__dict__['joystick'] = Joystick()
        main.is_in_main = lambda: True
        main.NAV_DASH = False
        main.map_screenshot = lambda: clock.sleep(0.35) or (wall0 + (_t.perf_counter() - perf0))
        wall0, perf0 = _t.time(), _t.perf_counter()
        main.device.stuck_record_clear = main.device.click_record_clear = lambda: None
        from tasks.map.control.control import FIGHT_LOCKON
        assert main._goto(Waypoint((0., 10.), threshold=1.5), end=True) == ['arrive']
        x1, y1, x2, y2 = FIGHT_LOCKON.area
        assert any(x1 <= x <= x2 and y1 <= y <= y2 for x, y in taps)
        assert main.nav_stats.get('unlock_hijack', 0) >= 1

    @image('map/minimap/landing_wolf_icons.webp')
    def test_minimap_freeze_fallback_and_duplicate_guard(self, main: MapControl, clock):
        import time as _t
        from tasks.map.minimap.minimap import MinimapTracker

        tracker = MinimapTracker(100000)
        base = main.device.image.copy()

        # Monkeypatch minimap_visible & update to drop tracking after frame 0 while viewport varies
        main.__dict__['minimap'] = tracker
        tracker.minimap_visible = lambda image: True
        calls = {'n': 0}

        class Result:
            local = False
            camera = 0.
            rotation = None

            def __init__(self, pos):
                self.position = pos

        def fake_update(image, now=None, rotation=True):
            calls['n'] += 1
            return Result((0., 0.) if calls['n'] == 1 else None)

        tracker.update = fake_update
        main.is_in_main = lambda: True
        main.NAV_DASH = False
        main.device.stuck_record_clear = main.device.click_record_clear = lambda: None

        wall0, perf0 = _t.time(), _t.perf_counter()

        def shot():
            clock.sleep(0.35)
            img = base.copy()
            img[250:300, 450:550] = (calls['n'] * 37) % 255
            main.device.image = img
            return wall0 + (_t.perf_counter() - perf0)

        main.map_screenshot = shot

        class Joystick:
            camera = 0.

            def steer(self, b, run=False):
                pass

            def release(self):
                pass

        main.__dict__['joystick'] = Joystick()
        # Static/duplicate frames must NOT false-trigger minimap_freeze
        static_calls = {'n': 0}

        def static_update(image, now=None, rotation=True):
            static_calls['n'] += 1
            return Result((0., 0.) if static_calls['n'] == 1 else None)

        def static_shot():
            clock.sleep(0.35)
            return wall0 + (_t.perf_counter() - perf0)

        tracker.update = static_update
        main.map_screenshot = static_shot
        assert main._goto(Waypoint((0., 50.)), end=True) == ['lost']
        assert main.nav_stats.get('minimap_freeze', 0) == 0

        # Live viewport change + frozen annulus triggers minimap_freeze stuck
        tracker.update = fake_update
        main.map_screenshot = shot
        assert main._goto(Waypoint((0., 50.)), end=True) == ['stuck']
        assert main.nav_stats.get('minimap_freeze') == 1

    @image('map/minimap/landing_wolf_icons.webp')
    def test_a_ride_goes_on_ahead_of_the_points_it_ran_past(self, main: MapControl):
        from tasks.map.route.navmesh import LinkPoint
        # 12-24 11:06 at 终战之痕: six brakes in 20 s, back to each of them
        way = [(652.4, 77.5), (656.9, 75.9), (657.8, 75.7), (658.1, 75.4), (658.6, 75.5), (659.7, 74.7), (663.7, 74.),
               (668., 74.)]
        main.minimap.position = (660.33, 76.59)
        assert main._ride_via_next(way, 1) == 6
        # Not past the point yet, too far beside the way, no fix, a drop on the way
        main.minimap.position = (655., 76.4)
        assert main._ride_via_next(way, 1) == 1
        main.minimap.position = (660.33, 82.)
        assert main._ride_via_next(way, 1) == 1
        main.minimap.position = None
        assert main._ride_via_next(way, 1) == 1
        main.minimap.position = (660.33, 76.59)
        way[3] = LinkPoint(658.1, 75.4, 'drop', 0.)
        assert main._ride_via_next(way, 1) == 3
        # A wall between: to the last one she sees
        way[3] = (658.1, 75.4)
        main._chord_clear_on_layer = lambda a, b: b[0] < 659.
        assert main._ride_via_next(way, 1) == 4

        # Walked to: only what is ahead. On foot every point as before
        del main._chord_clear_on_layer
        for riding, visited in ((True, [(663.7, 74.), (668., 74.)]), (False, None)):
            walker = Walker(main, (660.33, 76.59))
            main.minimap.position, main.nav_riding = (660.33, 76.59), riding
            main.nav_plan = plan_of(lambda a, b: [*way[1:-1], tuple(b)])
            # Inside goto() she gets off this near to the end
            assert main._goto_around(Waypoint(way[-1]), end=False) == ['arrive']
            assert (walker.visited == visited) is riding, walker.visited
        main.nav_riding = False

    @image('map/minimap/landing_wolf_icons.webp')
    def test_skip_passed_via_without_yoyo_and_keeps_links(self, main: MapControl):
        from tasks.map.route.navmesh import LinkPoint

        walker = Walker(main, (-152.99, 706.2))
        # Via[0] is (-152.3, 705.0) already within 3m; via[1] (-151.8, 704.8) coasted past toward (-138.9, 699.8)
        main.minimap.position = (-150.5, 704.2)
        main.nav_plan = plan_of(lambda a, b: [(-152.3, 705.0), (-151.8, 704.8), (-138.9, 699.8), tuple(b)])
        assert main.goto(Waypoint((-138.9, 699.8))) == ['arrive']
        assert (-152.3, 705.0) not in walker.visited and (-151.8, 704.8) not in walker.visited
        assert main.nav_stats.get('skip_via', 0) >= 2

        # LinkPoint takeoffs and landings passed directly to goto() must never be skipped even within 3m
        walker2 = Walker(main, (-220., -601.5))
        pad = LinkPoint(-220., -600., 'pad', 13.3)
        main.nav_plan = plan_of(lambda a, b: [tuple(b)])
        assert main.goto(Waypoint(pad), Waypoint((-220., -580.)), Waypoint((-220., -560.))) == [
            'arrive', 'arrive', 'arrive']
        assert walker2.links == ['pad'] and (-220., -600.) in walker2.visited

    @image('map/minimap/landing_wolf_icons.webp')
    def test_nav_height_track_follows_ground_under_overhang(self, main: MapControl):
        """Continuous height tracking stays locked on the ground layer across >8 m walks under overhangs."""
        tracker = FakeTracker((-250.2, 1037.0))
        tracker.plane = 101000
        main.__dict__['minimap'] = tracker
        main.nav_height_set(340.4, (-250.2, 1037.0))
        for pos in ((-246.0, 1033.5), (-241.5, 1030.0), (-237.2, 1026.3)):
            main.nav_height_track(pos)
        assert main.nav_height_here((-237.2, 1026.3)) is not None
        assert abs(main.nav_height - 339.5) < 2.0

    @image('map/minimap/landing_wolf_icons.webp')
    def test_cloud_web_flight_tuning_compensates_latency_and_climb_margin(self, main: MapControl):
        """CloudWeb enables wider takeoff windows, conservative climb rate, and safer cliff/drop margins."""
        main.device.is_cloud_web = False
        android = main._nav_flight_tuning()
        assert not android['is_cloud']
        assert android['takeoff_pad_s'] == 0.0
        assert android['climb_eff'] == 1.0

        main.device.is_cloud_web = True
        cloud = main._nav_flight_tuning()
        assert cloud['is_cloud']
        assert cloud['takeoff_pad_s'] >= 0.4
        assert cloud['drop_lead_s'] > android['drop_lead_s']
        assert cloud['touchup_radius_m'] > android['touchup_radius_m']
        assert cloud['climb_eff'] < 1.0
        assert cloud['cliff_margin_m'] > android['cliff_margin_m']
        assert cloud['climb_dt_cap'] < android['climb_dt_cap']


class TestUnknownRide:
    @image('map/control/hud_riding.webp')
    def test_gets_off(self, main: MapControl):
        """
        12-23 14:31: a late tap on the mount button left her riding, the walk went on with the speeds on foot
        (23 of 49 moves above 6 m/s) and circled the npc for 5.5 min
        """
        import time
        seen = []

        class Joystick:
            camera = 0.

            def steer(self, bearing, run=False):
                seen.append('steer')

            def release(self):
                seen.append('release')

        class Result:
            local = True
            camera = rotation = None
            position = (0., 0.)

        class Tracker(FakeTracker):
            def update(self, image, now=None, rotation=True):
                return Result()

        def mount_set(ride):
            seen.append(('mount', ride))
            main.device.image = main.device.image * 0
            Result.position = (0., 59.9)
            return True

        main.__dict__['minimap'] = Tracker((0., 0.))
        main.__dict__['joystick'] = Joystick()
        main.map_screenshot = lambda: time.time()
        main.is_in_main = lambda: True
        main.mount_set = mount_set
        main.device.stuck_record_clear = main.device.click_record_clear = lambda: None
        main.nav_riding = False
        assert main._goto(Waypoint((0., 60.)), end=True) == ['arrive']
        assert seen.count(('mount', False)) == 1
        assert main.nav_stats['unknown_ride'] == 1
        # On foot from there on, it is looked at once and not again
        assert not main.nav_riding
