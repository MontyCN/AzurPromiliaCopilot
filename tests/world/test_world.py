"""
The open-world navigator on stubs: route_run() with teleports, walks and handlers that answer as told.
The screenshot only provides the offline device the module runs on.
"""
import math
import time
from dataclasses import dataclass

import pytest

from alasio.testing.screenshot import image

from module.config.config_file import ConfigFile

from tasks.map.keywords import MapPlane, Teleport
from tasks.map.route.navmesh import WATER_TAG
from tasks.map.route.planner import RouteLeg, RoutePlan, RouteStop
from tasks.map.route.record import RouteRecord
from tasks.map.route.select import StartChoice
from tasks.map.route.target import RouteTarget
from tasks.map.world.world import DONE, FAILED, SKIP, World


@dataclass
class FakeTeleport:
    id: int
    cn: str
    landing: tuple
    arrival_plane: int = 100000
    arrival_plane_id: int = 100000
    is_gate: bool = False


def target(ident, x=0., z=0.):
    return RouteTarget(position=(x, z), kind='flower', object_id=ident, spawner=11420, plane=100000, reborn='2')


def stops(*targets, via=()):
    out = [RouteStop(position=p, kind='via') for p in via]
    return out + [RouteStop(position=t.position, kind=t.kind, object_id=t.object_id, target=t) for t in targets]


class Script:
    """Stubs of the device-facing methods of World, recording the calls"""

    def __init__(self, world, goto=(), teleport=True, relocate=True, nearest=None, locked=(), starts=(),
                 real_start=False):
        self.calls = []
        # StartChoices world_start() comes to, one per walk, None (a plane without a walk grid) after them;
        # real_start: the choice of World on the walk grid of 100000
        self.starts = list(starts)
        self.world = world
        self.goto_results = list(goto)
        self.teleport_result = teleport
        # Ids of teleports that are not activated, all of them if teleport=False
        self.locked = set(locked)
        self.nearest = nearest or FakeTeleport(9, 'nearest', (5., 5.))
        world.teleport = self.teleport
        world.teleport_nearest = self.teleport_nearest
        world.map_init = lambda plane, position=None, radius=None: self.calls.append(('init', position))
        world.goto = self.goto
        world.world_relocate = lambda: relocate
        world.handle_world_combat = lambda: self.calls.append(('combat',)) or True
        world.ui_goto_main = lambda: self.calls.append(('main',))
        if not real_start:
            world.world_start = self.world_start

    def world_start(self, plane, position, standing=None, radius=None, landing=False, height=None):
        self.calls.append(('start', tuple(position), landing))
        if not self.starts:
            return None
        choice = self.starts.pop(0)
        if choice.kind == 'teleport':
            # Carried out
            self.teleport(choice.teleport)
            self.world.map_init(plane, choice.teleport.landing)
        return choice

    def teleport(self, teleport):
        self.calls.append(('teleport', teleport.id))
        return self.teleport_result and teleport.id not in self.locked

    def teleport_nearest(self, plane, position):
        self.calls.append(('nearest', position))
        return self.nearest

    def goto(self, *waypoints):
        self.calls.append(('goto', [w.position for w in waypoints]))
        if self.goto_results:
            return self.goto_results.pop(0)
        return ['arrive'] * len(waypoints)


class TestRouteRun:
    @image('base/world_day.webp')
    def test_legs_and_record(self, main: World, tmp_path):
        script = Script(main)
        a, b, c = target(1, 10, 10), target(2, 20, 20), target(3, 30, 30)
        plan = RoutePlan(plane=100000, legs=[
            RouteLeg(teleport=FakeTeleport(1, 'one', (0., 0.)), stops=stops(a, b, via=[(5., 5.)])),
            RouteLeg(teleport=FakeTeleport(2, 'two', (40., 40.)), stops=stops(c)),
        ], unreachable=[])
        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        handled = []
        run = main.route_run(plan, lambda stop: handled.append(stop.object_id) or DONE, record=record)
        assert (run.done, run.failed, run.skipped, run.legs, run.aborted) == (3, 0, 0, 2, '')
        assert handled == [1, 2, 3]
        # The via point of the first target is walked with it
        assert ('goto', [(5., 5.), (10., 10.)]) in script.calls
        assert [c for c in script.calls if c[0] == 'teleport'] == [('teleport', 1), ('teleport', 2)]
        # A rerun skips what has not respawned, without teleporting
        script.calls.clear()
        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        run = main.route_run(plan, lambda stop: DONE, record=record)
        assert (run.done, run.skipped, run.legs) == (0, 3, 0) and script.calls == []

    @image('base/world_day.webp')
    def test_locked_teleport(self, main: World, monkeypatch):
        import tasks.map.world.world as module
        script = Script(main, locked={1})
        nearest = [FakeTeleport(9, 'nearest', (5., 5.))]
        monkeypatch.setattr(module, 'nearest_teleport', lambda plane, position, exclude=(): nearest[0])
        plan = RoutePlan(plane=100000, legs=[
            RouteLeg(teleport=FakeTeleport(1, 'locked', (0., 0.)), stops=stops(target(1, 10, 10)))], unreachable=[])
        run = main.route_run(plan, lambda stop: DONE)
        assert run.locked == ['locked'] and run.done == 1
        # The nearest activated teleport replaces it, the walk starts at its landing
        assert [c for c in script.calls if c[0] in ('teleport', 'init')] == [
            ('teleport', 1), ('teleport', 9), ('init', (5., 5.))]
        # Its landing 300 m away: the leg is skipped, the route goes on
        nearest[0] = FakeTeleport(9, 'far', (-290., 10.))
        run = main.route_run(plan, lambda stop: DONE)
        assert (run.done, run.skipped, run.aborted) == (0, 1, '')
        # No activated teleport on the map at all: the route stops
        nearest[0] = None
        plan.legs.append(RouteLeg(teleport=FakeTeleport(2, 'two', (0., 0.)), stops=stops(target(2, 20, 20))))
        run = main.route_run(plan, lambda stop: DONE)
        assert (run.done, run.skipped, run.legs, run.aborted) == (0, 1, 1, 'teleports')

    @image('base/world_day.webp')
    def test_interrupt_resumes(self, main: World):
        # The fight stops the walk at the second waypoint, the route goes on from there
        script = Script(main, goto=[['arrive', 'is_world_combat'], ['arrive']])
        plan = RoutePlan(plane=100000, legs=[
            RouteLeg(teleport=FakeTeleport(1, 'one', (0., 0.)), stops=stops(target(1, 10, 10), via=[(5., 5.)]))],
            unreachable=[])
        run = main.route_run(plan, lambda stop: DONE)
        assert run.done == 1 and ('combat',) in script.calls
        gotos = [c[1] for c in script.calls if c[0] == 'goto']
        assert gotos == [[(5., 5.), (10., 10.)], [(10., 10.)]]

    @image('base/world_day.webp')
    def test_combat_interrupt_false_aborts_route_walk(self, main: World):
        # handle_world_combat() returning False (e.g. WorldBoss aggro handoff) aborts route_walk with 'combat'
        script = Script(main, goto=[['is_world_combat'], ['arrive']])
        main.handle_world_combat = lambda: script.calls.append(('combat_false',)) or False
        stop = RouteStop(position=(10., 10.), kind='goto')
        assert main.route_walk([(5., 5.)], stop) == 'combat'
        assert ('combat_false',) in script.calls
        # goto() must NOT be called a second time after handle_world_combat() returned False
        assert len([c for c in script.calls if c[0] == 'goto']) == 1

    @image('base/world_day.webp')
    def test_failures_and_lost(self, main: World):
        # Every walk is stuck
        stuck = [['stuck']] * 40
        Script(main, goto=stuck)
        plan = RoutePlan(plane=100000, legs=[
            RouteLeg(teleport=FakeTeleport(1, 'one', (0., 0.)), stops=stops(*[target(k, k, k) for k in range(1, 8)]))],
            unreachable=[])
        run = main.route_run(plan, lambda stop: DONE)
        assert (run.failed, run.aborted) == (main.FAILURES_IN_ROW, 'failures')
        # Lost and not found on the big map: teleport again and walk from the landing
        script = Script(main, goto=[['lost']], relocate=False)
        run = main.route_run(plan, lambda stop: DONE)
        assert (run.done, run.failed) == (7, 0)
        assert [c for c in script.calls if c[0] == 'teleport'] == [('teleport', 1), ('teleport', 1)]
        # Lost again after that: the rest of the leg is skipped
        Script(main, goto=[['lost'], ['lost']], relocate=False)
        run = main.route_run(plan, lambda stop: DONE)
        assert (run.done, run.failed) == (0, 1)
        # Lost and found again: the walk goes on
        Script(main, goto=[['lost'], ['arrive']])
        run = main.route_run(plan, lambda stop: FAILED if stop.object_id == 1 else DONE)
        assert (run.done, run.failed) == (6, 1)
        # Lost over and over at the same spot (an air wall the minimap cannot follow): found every time, still the
        # walk gives up after RELOCATIONS, then once more from the landing
        lost = 2 * (main.RELOCATIONS + 1)
        script = Script(main, goto=[['lost']] * lost)
        run = main.route_run(plan, lambda stop: DONE)
        assert (run.done, run.failed) == (0, 1)
        assert len([c for c in script.calls if c[0] == 'goto']) == lost

    @image('base/world_day.webp')
    def test_record_reached(self, main: World, tmp_path):
        # The record learns from failures whether the walk got there
        class Record(RouteRecord):
            def failed(self, target, now=None, reached=False, tried=False):
                calls.append((target.object_id, reached))

        calls = []
        Script(main, goto=[['stuck'], ['arrive']])
        plan = RoutePlan(plane=100000, legs=[
            RouteLeg(teleport=FakeTeleport(1, 'one', (0., 0.)), stops=stops(target(1, 10, 10), target(2, 20, 20)))],
            unreachable=[])
        main.route_run(plan, lambda stop: FAILED, record=Record(ConfigFile('apc', 'route', folder=str(tmp_path))))
        assert calls == [(1, False), (2, True)]

    @image('base/world_day.webp')
    def test_record_skipped_and_periodic_save(self, main: World, tmp_path):
        saves = []
        skipped = []

        class Record(RouteRecord):
            def skipped(self, target, now=None, cooldown=3600):
                skipped.append(target.object_id)
                super().skipped(target, now=now, cooldown=cooldown)

            def save(self, now=None):
                saves.append(len(self.entries))
                super().save(now=now)

        Script(main)
        all_targets = [target(i, i * 5, i * 5) for i in range(1, 8)]
        plan = RoutePlan(
            plane=100000,
            legs=[RouteLeg(teleport=FakeTeleport(1, 'one', (0., 0.)), stops=stops(*all_targets))],
            unreachable=[],
        )
        record = Record(ConfigFile('apc', 'route', folder=str(tmp_path)))
        run = main.route_run(plan, lambda stop: SKIP if stop.object_id == 2 else DONE, record=record)
        assert (run.done, run.skipped) == (6, 1)
        assert skipped == [2]
        assert not record.available(all_targets[1])
        # Periodic save fired mid-leg (at RECORD_SAVE_EVERY=5) + leg end + route_run finally
        assert len(saves) >= 2 and saves[0] == main.RECORD_SAVE_EVERY

    @image('base/world_day.webp')
    def test_deadline(self, main: World):
        Script(main)
        plan = RoutePlan(plane=100000, legs=[
            RouteLeg(teleport=FakeTeleport(1, 'one', (0., 0.)), stops=stops(target(1), target(2)))], unreachable=[])
        run = main.route_run(plan, lambda stop: DONE, deadline=time.time() - 1)
        assert run.aborted == 'time' and run.done == 0

    @image('base/world_day.webp')
    def test_teleports_to_plan_with(self, main: World):
        main.teleport_locked = {Teleport.find(1000001)}
        teleports = main.world_teleports(100000)
        assert Teleport.find(1000001) not in teleports and Teleport.find(1000002) in teleports
        assert all(t.arrival_plane_id == 100000 and not t.is_gate for t in teleports)
        main.teleport_locked = set()
        # 迹影崖谷 behind the storm wall until 歧路分途 node 4: not its landing
        assert Teleport.find(1000005) not in teleports
        main.nav_condition = lambda condition: True if condition == '12045#106019#4' else None
        assert Teleport.find(1000005) in main.world_teleports(100000)
        del main.nav_condition

    @image('base/world_day.webp')
    def test_no_start_into_a_closed_region(self, main: World):
        script = Script(main, real_start=True)
        inside = Teleport.find(1000005).landing
        started = time.time()
        assert main.world_start(100000, inside, Teleport.find(1000001).landing).kind == 'unresolved'
        # Turned away before any plan
        assert time.time() - started < 2 and script.calls == []


class TestWorldGoto:
    @image('base/world_day.webp')
    def test_walk_or_teleport(self, main: World):
        wolf = Teleport.find(1000001)
        far = max(main.world_teleports(100000), key=lambda t: math.dist(t.landing, wolf.landing))
        script = Script(main, nearest=far, real_start=True)
        walks = []
        main.route_walk = lambda via, stop, threshold=None, height=None: walks.append((via, stop.position)) or 'arrive'
        main.world_position = lambda toward=None: (MapPlane.find(100000), wolf.landing)
        # A node 36 m from where the player stands: walk from there, along the road where it is cheaper
        assert main.world_goto(100000, (-252.3, -627.9))
        assert script.calls == [] and walks[-1][1] == (-252.3, -627.9)
        # The landing of the farthest teleport: teleport there, the walk is nothing
        assert main.world_goto(100000, far.landing)
        assert script.calls == [('teleport', far.id), ('init', far.landing)]
        # Another map: a landing
        script.calls.clear()
        main.world_position = lambda toward=None: (MapPlane.find(101000), (0., 0.))
        assert main.world_goto(100000, (-252.3, -627.9))
        assert script.calls[0] == ('teleport', wolf.id)
        # That one is locked: the next one that has a way there, the big map closed when walking on
        script.calls.clear()
        script.locked = {wolf.id}
        assert main.world_goto(100000, (-252.3, -627.9))
        teleports = [c[1] for c in script.calls if c[0] == 'teleport']
        assert teleports[0] == wolf.id and len(teleports) == 2 and teleports[1] != wolf.id
        # Nowhere a walk gets: not walked
        walks.clear()
        main.world_position = lambda toward=None: (MapPlane.find(100000), wolf.landing)
        assert not main.world_goto(100000, (5000., 5000.))
        assert walks == []
        del main.route_walk, main.world_position

    @image('base/world_day.webp')
    def test_no_route_points(self, main: World, monkeypatch):
        # The planner has no way to the point itself (inside a counter): the walk goes on to it, planning to within
        # its arrival range; a locked leg's fallback with no way known skips the leg
        import tasks.map.world.world as module
        from tasks.map.route.roads import RoadRoute
        monkeypatch.setattr(module, 'route_points', lambda *args, **kwargs: RoadRoute([], 0., 0., (0., 0.)))
        Script(main, real_start=True)
        walks = []
        main.route_walk = lambda via, stop, threshold=None, height=None: walks.append((via, stop.position)) or 'arrive'
        wolf = Teleport.find(1000001)
        main.world_position = lambda toward=None: (MapPlane.find(100000), wolf.landing)
        assert main.world_goto(100000, (-252.3, -627.9))
        assert walks == [([], (-252.3, -627.9))]
        assert main.route_fallback(FakeTeleport(1, 'one', (0., 0.)), (-252.3, -627.9)) is False
        del main.route_walk, main.world_position

    @image('base/world_day.webp')
    def test_house_without_a_map(self, main: World):
        # 弗利斯领主家: no position to walk by in there, world_goto does not try
        from tasks.map.world.world import world_has_map
        assert not world_has_map(263000) and world_has_map(100000) and world_has_map(250000)
        opened = []
        main.bigmap_player = lambda: opened.append(1)
        main.world_position = lambda toward=None: opened.append(2)
        assert main.world_goto(263000, (117.4, 78.3)) is False
        assert opened == []
        del main.bigmap_player, main.world_position


class TestLayers:
    """
    The 灯炭矿场 entrance (733.8, 1057.3) at y 208.66 (story's step 10201907, 12-04 23:00): the mesh has a cliff layer
    at 296.7 m over it. Planned in 2D, she was put on the cliff and walked a 16 m "mesh way" across the layers
    """
    HERE, DOOR, DOOR_Y = (749.06, 1055.91), (733.8, 1057.3), 208.66

    def test_plan_keeps_to_the_layers(self):
        from tasks.map.route.walk import load_walk
        walk = load_walk(101000)
        # 2D: the way across the layers, as live
        assert walk.plan(self.HERE, self.DOOR, radius=2., heights=None).status == 'mesh'
        # The entrance's layer: no mesh way there from her spot, the cross-layer way is gone
        assert walk.mesh.reaches(self.HERE, self.DOOR, radius=2., heights=(None, self.DOOR_Y)) is False
        assert walk.plan(self.HERE, self.DOOR, radius=2., heights=(None, self.DOOR_Y)).status != 'mesh'

    def test_pocket_is_unresolved(self):
        # The entrance's layer is a one-way pocket of the mesh: no start reaches it, not the grid's 2D line either
        from tasks.map.keywords import Teleport
        from tasks.map.route.select import choose_start
        from tasks.map.route.walk import load_walk
        walk = load_walk(101000)
        landings = [t for t in Teleport.instances.values() if t.arrival_plane_id == 101000 and t.landing
                    and not t.is_gate]
        choice = choose_start(walk, self.HERE, self.DOOR, landings, radius=2., heights=(None, self.DOOR_Y))
        assert choice.kind == 'unresolved'
        # Without the height: the 2D choice as before
        assert choose_start(walk, self.HERE, self.DOOR, landings, radius=2.).kind == 'walk'

    @image('base/world_day.webp')
    def test_world_goto_passes_the_height(self, main: World, monkeypatch):
        import tasks.map.world.world as module
        from tasks.map.route.select import StartChoice
        seen = []
        monkeypatch.setattr(module, 'choose_start', lambda *args, **kwargs: seen.append(kwargs.get('heights'))
                            or StartChoice('unresolved'))
        Script(main, real_start=True)
        main.world_position = lambda toward=None: (MapPlane.find(101000), self.HERE)
        assert not main.world_goto(101000, self.DOOR, height=self.DOOR_Y)
        # Her height unknown here: the target's layer only
        assert seen[-1] == (None, self.DOOR_Y)
        # Known within 8 m of where it was set: both ends
        main.nav_height_set(296.7, (750., 1056.))
        main.world_goto(101000, self.DOOR, height=self.DOOR_Y)
        assert seen[-1] == (296.7, self.DOOR_Y)
        # No height: 2D as before
        main.world_goto(101000, self.DOOR)
        assert seen[-1] is None
        main.nav_height_set(None, None)
        del main.world_position


class TestIndoors:
    """Indoors the minimap draws no map and the big map does not open (fight's frames and check, 12-04)"""

    @image('abyss/indoor_scene.webp')
    def test_indoor_scene(self, main: World):
        # After production's fight of VII (12-04 14:52), where the story had stopped: the quest star 26 m away on grey
        assert main.is_indoors()

    @image('map/minimap/fog_all.webp')
    def test_fog(self, main: World):
        # A map all fog is dark too, but blue: the world
        assert not main.is_indoors()

    @image('map/minimap/home.webp')
    def test_home(self, main: World):
        assert not main.is_indoors()

    @image('map/minimap/village_running.webp')
    def test_village(self, main: World):
        assert not main.is_indoors()

    @image('map/minimap/night.webp')
    def test_night(self, main: World):
        assert not main.is_indoors()

    @image('abyss/indoor_scene.webp')
    def test_position_leaves_once(self, main: World):
        # Indoors: out through the homestead towards where the caller goes, then the minimap tells; the big map is
        # not tried in there
        calls = []
        fixes = [None, (MapPlane.find(100000), (1., 2.))]
        main.ui_goto_main = lambda: None
        main.world_locate = lambda timeout=None: fixes.pop(0)
        main.bigmap_player = lambda: calls.append('bigmap')
        main.world_leave_indoors = lambda plane=None, position=None: calls.append(('leave', plane, position)) or True
        assert main.world_position(toward=(100000, (5., 6.))) == (MapPlane.find(100000), (1., 2.))
        assert calls == [('leave', 100000, (5., 6.))]
        # StoryQuest walks indoors by the quest marker: off, no way out tried, no position
        calls.clear()
        fixes[:] = [None]
        main.WORLD_LEAVE_INDOORS = False
        assert main.world_position() is None and calls == []
        del main.ui_goto_main, main.world_locate, main.bigmap_player, main.world_leave_indoors, main.WORLD_LEAVE_INDOORS

    @image('abyss/indoor_scene.webp')
    def test_leave_through_the_homestead(self, main: World, monkeypatch):
        from tasks.home.scene import HomeScene
        entered = []
        monkeypatch.setattr(HomeScene, 'scene_enter', lambda self: entered.append(1))
        script = Script(main, nearest=FakeTeleport(1000001, 'wolf', (-220., -612.)))
        assert main.world_leave_indoors(100000, (-252.3, -627.9))
        assert entered == [1]
        assert script.calls == [('nearest', (-252.3, -627.9)), ('init', (-220., -612.))]
        # No target: the open world near 日渡塔遗迹
        script.calls.clear()
        assert main.world_leave_indoors()
        assert script.calls[0] == ('nearest', Teleport.find(100101).landing)


    @image('base/world_day.webp')
    def test_detour(self, main: World):
        main.DETOUR_SIDES = (1, -1)
        # Stuck going north: step back and to the right (east), then the walk goes on
        script = Script(main, goto=[['stuck'], ['arrive'], ['arrive']])
        main.minimap.position = (0., 0.)
        plan = RoutePlan(plane=100000, legs=[
            RouteLeg(teleport=FakeTeleport(1, 'one', (0., 0.)), stops=stops(target(1, 0., 20.)))], unreachable=[])
        run = main.route_run(plan, lambda stop: DONE)
        assert run.done == 1
        gotos = [c[1] for c in script.calls if c[0] == 'goto']
        assert gotos == [[(0., 20.)], [(6., -3.)], [(0., 20.)]]
        main.minimap.position = None

    @image('base/world_day.webp')
    def test_enough(self, main: World):
        # The caller has what it went for after two stops
        Script(main)
        done = []
        plan = RoutePlan(plane=100000, legs=[
            RouteLeg(teleport=FakeTeleport(1, 'one', (0., 0.)), stops=stops(*[target(k, k, k) for k in range(1, 5)]))],
            unreachable=[])
        run = main.route_run(plan, lambda stop: done.append(stop.object_id) or DONE, enough=lambda: len(done) >= 2)
        assert (run.done, run.aborted, done) == (2, 'enough', [1, 2])

    @image('base/world_day.webp')
    def test_close_stop(self, main: World):
        # A stop that needs to be close: run to 3 m, walk the rest
        script = Script(main)
        main.route_threshold = lambda stop: 0.8
        plan = RoutePlan(plane=100000, legs=[
            RouteLeg(teleport=FakeTeleport(1, 'one', (0., 0.)), stops=stops(target(1, 10., 10.)))], unreachable=[])
        assert main.route_run(plan, lambda stop: DONE).done == 1
        assert [c[1] for c in script.calls if c[0] == 'goto'] == [[(10., 10.), (10., 10.)]]

    @image('base/world_day.webp')
    def test_trapped_restart(self, main: World):
        # Stuck on the way to the first stop: the second one starts at the landing again
        main.DETOUR_SIDES = ()
        script = Script(main, goto=[['stuck']])
        plan = RoutePlan(plane=100000, legs=[
            RouteLeg(teleport=FakeTeleport(1, 'one', (0., 0.)), stops=stops(target(1, 10, 10), target(2, 20, 20)))],
            unreachable=[])
        run = main.route_run(plan, lambda stop: DONE)
        assert (run.done, run.failed) == (1, 1)
        assert [c for c in script.calls if c[0] in ('teleport', 'init')] == [
            ('teleport', 1), ('init', (0., 0.)), ('teleport', 1), ('init', (0., 0.))]
        del main.DETOUR_SIDES

    @pytest.mark.parametrize('outcome, teleports', [(FAILED, 2), (DONE, 1)])
    @image('base/world_day.webp')
    def test_restart_after_a_stop_failed_where_the_walk_got_stuck(self, main: World, outcome, teleports):
        # Close enough for the challenge, yet nothing came of it: the second stop does not start from that spot
        main.DETOUR_SIDES = ()
        script = Script(main, goto=[['stuck']])
        main.route_stuck_arrived = lambda stop: stop.object_id == 1
        plan = RoutePlan(plane=100000, legs=[
            RouteLeg(teleport=FakeTeleport(1, 'one', (0., 0.)), stops=stops(target(1, 10, 10), target(2, 20, 20)))],
            unreachable=[])
        run = main.route_run(plan, lambda stop: outcome if stop.object_id == 1 else DONE)
        assert run.done == (2 if outcome == DONE else 1)
        assert len([c for c in script.calls if c[0] == 'teleport']) == teleports
        del main.DETOUR_SIDES

    @image('base/world_day.webp')
    def test_start_unresolved(self, main: World):
        # No start has a way to the first stop: not walked, counted apart, the route goes on
        script = Script(main, starts=[StartChoice('unresolved'), StartChoice('walk')])
        plan = RoutePlan(plane=100000, legs=[
            RouteLeg(teleport=FakeTeleport(1, 'one', (0., 0.)), stops=stops(target(1, 10, 10), target(2, 20, 20)))],
            unreachable=[])
        handled = []
        run = main.route_run(plan, lambda stop: handled.append(stop.object_id) or DONE)
        assert (run.done, run.failed, run.unresolved, handled) == (1, 0, 1, [2])
        assert [c[1] for c in script.calls if c[0] == 'goto'] == [[(20., 20.)]]
        assert 'unresolved=1' in str(run)

    @image('base/world_day.webp')
    def test_start_teleport(self, main: World):
        # A landing is sooner for the second stop: teleported there, the leg goes on with it (lost, it teleports
        # there again)
        three = FakeTeleport(3, 'three', (18., 18.))
        script = Script(main, goto=[['arrive'], ['lost'], ['arrive']], relocate=False,
                        starts=[StartChoice('walk'), StartChoice('teleport', three)])
        plan = RoutePlan(plane=100000, legs=[
            RouteLeg(teleport=FakeTeleport(1, 'one', (0., 0.)), stops=stops(target(1, 10, 10), target(2, 20, 20)))],
            unreachable=[])
        run = main.route_run(plan, lambda stop: DONE)
        assert run.done == 2
        assert [c for c in script.calls if c[0] in ('teleport', 'init')] == [
            ('teleport', 1), ('init', (0., 0.)), ('teleport', 3), ('init', (18., 18.)), ('teleport', 3),
            ('init', (18., 18.))]

    @image('base/world_day.webp')
    @pytest.mark.parametrize('result', ['stuck', 'timeout', 'combat'])
    def test_start_after_stuck(self, main: World, result):
        # Stuck on the way to the first stop, out of time there (12-22 13:01, circling a via point), or stopped for her
        # HP (12-24 07:38): the start of the second one is a landing if one has a way there
        script = Script(main, goto=[[result]], starts=[StartChoice('walk'), StartChoice('walk')])
        plan = RoutePlan(plane=100000, legs=[
            RouteLeg(teleport=FakeTeleport(1, 'one', (0., 0.)), stops=stops(target(1, 10, 10), target(2, 20, 20)))],
            unreachable=[])
        main.route_run(plan, lambda stop: DONE)
        assert [c for c in script.calls if c[0] == 'start'] == [('start', (10., 10.), False),
                                                                 ('start', (20., 20.), True)]

    @image('base/world_day.webp')
    def test_unreachable_starts_again(self, main: World):
        # The walk found no way on from where it got: once more from the start chosen then, a landing first
        script = Script(main, goto=[['unreachable'], ['arrive']], starts=[StartChoice('walk'), StartChoice('walk')])
        plan = RoutePlan(plane=100000, legs=[
            RouteLeg(teleport=FakeTeleport(1, 'one', (0., 0.)), stops=stops(target(1, 10, 10)))], unreachable=[])
        assert main.route_run(plan, lambda stop: DONE).done == 1
        assert [c for c in script.calls if c[0] == 'start'] == [('start', (10., 10.), False),
                                                                 ('start', (10., 10.), True)]

    @image('base/world_day.webp')
    def test_fight_plans_again(self, main: World):
        # A fight on the way to the via point: the walk goes on to the stop from where the fight left her
        script = Script(main, goto=[['is_world_combat'], ['arrive']])
        plan = RoutePlan(plane=100000, legs=[
            RouteLeg(teleport=FakeTeleport(1, 'one', (0., 0.)), stops=stops(target(1, 10, 10), via=[(5., 5.)]))],
            unreachable=[])
        assert main.route_run(plan, lambda stop: DONE).done == 1
        assert [c[1] for c in script.calls if c[0] == 'goto'] == [[(5., 5.), (10., 10.)], [(10., 10.)]]

    @image('base/world_day.webp')
    def test_link_points_reach_the_walk(self, main: World):
        # A take-off point of the navigation mesh stays a LinkPoint in the waypoint the walk gets
        from tasks.map.route.navmesh import LinkPoint
        seen = []
        main.goto = lambda *waypoints: seen.extend(waypoints) or ['arrive'] * len(waypoints)
        jump = LinkPoint(5., 5., 'jump', 1.2)
        stop = RouteStop(position=(10., 10.), kind='goto')
        assert main.route_walk([jump, (7., 7.)], stop) == 'arrive'
        assert seen[0].position.kind == 'jump' and seen[0].position.height == 1.2 and seen[1].position == (7., 7.)
        del main.goto

    @image('base/world_day.webp')
    def test_nav_relocate(self, main: World):
        # A walk reckoning in the fog asks the big map; another map or no fix is no position
        main.ui_goto_main = lambda: None
        plane, main.minimap.plane = main.minimap.plane, 100000
        for found, expected in (((MapPlane.find(100000), (1., 2.)), (1., 2.)),
                                ((MapPlane.find(101000), (1., 2.)), None), (None, None)):
            main.bigmap_player = lambda found=found: found
            assert main.nav_relocate() == expected
        del main.bigmap_player, main.ui_goto_main
        main.minimap.plane = plane


def test_teleport_record(tmp_path):
    from module.config.config_file import ConfigFile
    from tasks.map.route.record import next_daily_reset
    from tasks.map.world.teleports import TeleportRecord
    file = ConfigFile('apc', 'teleports', folder=str(tmp_path))
    record = TeleportRecord(file)
    wolf, fog, far = Teleport.find(1000001), Teleport.find(1000003), Teleport.find(1000005)
    now = 1796170000.
    record.update({fog, far}, {wolf}, now=now)
    record.save()
    # Locked until the next daily reset, then cleared; activated persists across daily reset
    again = TeleportRecord(file)
    assert again.teleports(now=now + 60) == {fog, far}
    assert again.activated_teleports() == {wolf}
    after_reset = next_daily_reset(now) + 1
    assert again.teleports(now=after_reset) == set()
    assert again.activated_teleports() == {wolf}
    # One that worked since leaves locked and enters activated; the other keeps its time
    again.update({far}, {wolf, fog}, now=now + 120)
    again.save()
    reloaded = TeleportRecord(file)
    assert reloaded.locked == {far.id: int(next_daily_reset(now))}
    assert reloaded.activated_teleports() == {wolf, fog}
    # Stale activated node later reported locked is removed from activated
    reloaded.update({wolf, far}, {fog}, now=after_reset)
    assert wolf.id not in reloaded.activated
    assert wolf in reloaded.teleports(now=after_reset + 60)
    # Partial caller updating with only newly activated node preserves previously activated nodes
    reloaded.update(set(), {far}, now=after_reset + 60)
    assert reloaded.activated_teleports() == {fog, far}


class TestRouteHeightWiring:
    @image('base/world_day.webp')
    def test_route_leg_wires_target_height_and_preserves_links(self, main: World, monkeypatch):
        import tasks.map.world.world as module
        from tasks.map.route.navmesh import LinkPoint
        from tasks.map.route.select import StartChoice
        from tasks.map.route.walk import WalkPath

        seen_starts, seen_walk = [], []
        monkeypatch.setattr(module, 'choose_start',
                            lambda walk, pos, tgt, landings=(), radius=0., heights=None:
                            seen_starts.append(heights)
                            or StartChoice('walk', None, WalkPath([LinkPoint(1., 2., 'pad', 13.3), (3., 4.),
                                                                   (10., 10.)], 'mesh'), 10.))
        Script(main, real_start=True)
        main.minimap.position = (0., 0.)
        main.goto = lambda *waypoints: seen_walk.extend(waypoints) or ['arrive'] * len(waypoints)
        from tasks.map.route.target import RouteTarget
        t = RouteTarget(position=(10., 10.), kind='flower', object_id=1, spawner=11420, plane=101000, height=289.6)
        tp = FakeTeleport(1, 'one', (0., 0.), arrival_plane=101000, arrival_plane_id=101000)
        plan = RoutePlan(plane=101000, legs=[RouteLeg(teleport=tp, stops=stops(t))], unreachable=[])
        run = main.route_run(plan, lambda stop: DONE)
        del main.goto
        assert run.done == 1
        assert seen_starts and seen_starts[0][1] == 289.6
        assert seen_walk[0].position.kind == 'pad' and seen_walk[-1].height == 289.6

    @image('base/world_day.webp')
    def test_leg_failures_skip_moves_to_next_leg(self, main: World):
        Script(main, goto=[['stuck'], ['stuck'], ['stuck'], ['arrive'], ['arrive']])
        leg1 = RouteLeg(
            teleport=FakeTeleport(1, 'tower', (0., 0.)),
            stops=stops(*[target(k, k, k) for k in range(1, 6)]),
        )
        leg2 = RouteLeg(
            teleport=FakeTeleport(2, 'plains', (100., 100.)),
            stops=stops(target(6, 105, 105), target(7, 110, 110)),
        )
        prev_skip, prev_row = main.LEG_FAILURES_SKIP, main.FAILURES_IN_ROW
        main.LEG_FAILURES_SKIP = 3
        main.FAILURES_IN_ROW = 12
        try:
            run = main.route_run(RoutePlan(plane=100000, legs=[leg1, leg2], unreachable=[]), lambda stop: DONE)
        finally:
            main.LEG_FAILURES_SKIP, main.FAILURES_IN_ROW = prev_skip, prev_row
        # A stop reached with nothing there (an empty daily spot) in between: no failures in a row
        Script(main, goto=[['timeout'], ['timeout'], ['arrive'], ['timeout'], ['timeout']])
        main.LEG_FAILURES_SKIP = 3
        try:
            mixed = main.route_run(RoutePlan(plane=100000, legs=[leg1], unreachable=[]), lambda stop: SKIP)
        finally:
            main.LEG_FAILURES_SKIP = prev_skip
        assert (mixed.failed, mixed.skipped) == (4, 1)
        # Leg 1 skipped after 3 failures; Leg 2 still ran and completed both stops without aborting the plan
        assert (run.legs, run.failed, run.done, run.aborted) == (2, 3, 2, '')

    @image('base/world_day.webp')
    def test_world_open_air_lip_resolves_cliff_balcony_under_roof(self, main: World):
        # spirit_puzzle 400260 sits on a disconnected y=264.8m cliff balcony under a y=290.6m overhang
        pos, h = (-327.1, -546.5), 264.8
        Script(main, real_start=True)
        prev_stamina = main.nav_fly_has_stamina
        try:
            # Unconfirmed flight keeps strict unresolved behavior (does not break non-flyer tests)
            main.nav_fly_has_stamina = None
            choice_unconfirmed = main.world_start(100000, pos, standing=None, radius=2.5, height=h)
            assert choice_unconfirmed.kind == 'unresolved'

            # Confirmed true flyer resolves via nearest open-air lip on the same y=264.6m shelf + walk-in
            main.nav_fly_has_stamina = False
            choice = main.world_start(100000, pos, standing=None, radius=2.5, height=h)
            assert choice.kind == 'teleport'
            assert choice.path is not None and choice.path.reason == 'fly_fallback'
            assert len(choice.path.points) >= 2
            lip = choice.path.points[0]
            assert not main.nav_has_roof_above(100000, lip, h)
            assert math.dist(lip, pos) < 15.0

            # Un-meshed cave grotto under a +36m mountain roof (`丰饶谷地 wumi 2500154` at `(-60.8, 947.6, y=259.6)`)
            # must NOT drop `heights` onto the `y=295.7m` roof; resolves via open-sky SE cave mouth clear of overhang.
            cave_pos, cave_h = (-60.8, 947.6), 259.6
            choice_cave = main.world_start(101000, cave_pos, standing=None, radius=2.5, height=cave_h)
            assert choice_cave.kind == 'teleport'
            assert choice_cave.path is not None and choice_cave.path.reason == 'fly_fallback'
            cave_lip = choice_cave.path.points[0]
            assert not main.nav_has_roof_above(101000, cave_lip, cave_h)
            assert not main._nav_target_has_roof(101000, cave_lip, height=258.74)
            assert math.dist(cave_lip, cave_pos) < 42.0

            # `迷迹森林 puzzle 1300576` (`(79.6, 169.6, y=221.4)` under `y=232.1m` roof) must stay on its
            # `y~225.5m` cave-mouth layer (`<= 5.5m` vertical delta), never climbing onto the `y=230.4m` roof.
            lip_1300576 = main.world_open_air_lip(101000, (79.6, 169.6), 221.4, radius=2.5)
            assert lip_1300576 is not None
            lip_xy_576, lip_y_576, _pts_576 = lip_1300576
            assert abs(lip_y_576 - 221.4) <= 5.5
            assert not main.nav_has_roof_above(101000, lip_xy_576, lip_y_576)
        finally:
            main.nav_fly_has_stamina = prev_stamina

    @image('base/world_day.webp')
    def test_world_open_sky_teleports_avoids_roofed_launch_pads(self, main: World):
        # 日渡尘影·日渡塔遗迹 (100101), 弗利斯城邦 (1000101), and 瀑布湖·简易节点 (1010012) sit under overhangs
        open_100 = {t.id for t in main.world_open_sky_teleports(100000)}
        open_101 = {t.id for t in main.world_open_sky_teleports(101000)}
        assert 100101 not in open_100
        assert 1000014 in open_100  # 风障山坞·简易节点 (open sky, y=178.4)
        assert 1000101 not in open_101 and 1010012 not in open_101

        # Flying to Sunspire pinnacle astraxiom 400309 (y=293.4) must NOT pick roofed 日渡尘影 (100101)
        Script(main, real_start=True)
        prev_stamina, prev_speed = main.nav_fly_has_stamina, main.nav_fly_speed
        try:
            main.nav_fly_has_stamina = False
            main.nav_fly_speed = 12.0
            choice = main.world_start(100000, (597.6, 9.5), standing=None, radius=2.0, height=293.4)
            assert choice.kind == 'teleport'
            assert choice.teleport.id == 1000014  # 风障山坞·简易节点 beats lower 缘岩山地 & roofed 日渡尘影
            assert not main.nav_has_roof_above(100000, choice.teleport.landing, choice.teleport.landing_height)
        finally:
            main.nav_fly_has_stamina, main.nav_fly_speed = prev_stamina, prev_speed


class TestFaceSpot:
    @staticmethod
    def stand(monkeypatch, main, positions, camera=30):
        """
        Args:
            positions (list): Where the minimap has her, one for each read

        Returns:
            list: Filled with (bearing, metres a walk gets by MotionModel)
        """
        walks = []
        stick = type('Stick', (), {
            'camera': camera, '__enter__': lambda self: self, '__exit__': lambda self, *args: None,
            'hold': lambda self, bearing, seconds, run=False: walks.append(
                (round(bearing) % 360, round(main._face_metres(seconds), 2)))})()
        reads = iter(positions)
        monkeypatch.setattr(main, 'joystick', stick)
        monkeypatch.setattr(main.device, 'screenshot', lambda: None)
        monkeypatch.setattr(main, 'FACE_STAND', 0)
        monkeypatch.setattr(main, 'minimap', type('M', (), {
            'plane': 100000, 'update': lambda self, image: type('R', (), {'position': next(reads)})()})())
        return walks

    @image('base/world_day.webp')
    def test_walk_ends_before_the_spot(self, main: World, monkeypatch):
        walks = self.stand(monkeypatch, main, [(1., 0.)])
        assert main.world_face_spot((0., 0.))
        assert walks == [(270, .7)]

    @image('base/world_day.webp')
    def test_no_room(self, main: World, monkeypatch):
        # The shortest walk is 0.58 m, it would end past the spot with her back to it: a step away first
        walks = self.stand(monkeypatch, main, [(.5, 0.), (1.3, 0.)])
        monkeypatch.setattr(main, 'world_step_off', lambda here, position, height: (here[0] + .7, 0.))
        assert main.world_face_spot((0., 0.))
        assert walks == [(90, .7), (270, 1.)]

    @image('base/world_day.webp')
    def test_each_look_reads_the_position(self, main: World, monkeypatch):
        # The first walk went past the spot: the second look starts from there
        walks = self.stand(monkeypatch, main, [(1., 0.), (-.2, 0.), (-.9, 0.)])
        monkeypatch.setattr(main, 'world_step_off', lambda here, position, height: (here[0] - .7, 0.))
        assert main.world_face_spot((0., 0.)) and main.world_face_spot((0., 0.), step_off=True)
        assert walks == [(270, .7), (270, .7), (90, .6)]

    @image('base/world_day.webp')
    def test_no_level_ground(self, main: World, monkeypatch):
        walks = self.stand(monkeypatch, main, [(.5, 0.), None])
        monkeypatch.setattr(main, 'world_step_off', lambda here, position, height: None)
        assert not main.world_face_spot((0., 0.))
        # Position not known
        assert not main.world_face_spot((0., 0.))
        assert walks == []

    @image('base/world_day.webp')
    def test_step_off_keeps_off_a_ledge(self, main: World, monkeypatch):
        class Mesh:
            """Ground at 10 m, 4 m lower east of x = `edge`"""
            vertex_y = True
            tags = [0]
            edge = 1.

            def candidates(self, point):
                return [0]

            def contains(self, triangle, point):
                return True

            def height(self, triangle, point):
                return 6. if point[0] > self.edge else 10.

        self.stand(monkeypatch, main, [])
        mesh = Mesh()
        monkeypatch.setattr(main, 'nav_walk', lambda: type('W', (), {'mesh': mesh})())
        # Straight away from the spot is over the ledge: to the side instead
        x, z = main.world_step_off((.5, 0.), (0., 0.), 10.)
        assert x <= .51 and math.dist((x, z), (.5, 0.)) == pytest.approx(.7)
        mesh.edge = 9.
        assert main.world_step_off((.5, 0.), (0., 0.), 10.) == pytest.approx((1.2, 0.))
        # On the spot itself: back from where the camera looks
        x, z = main.world_step_off((0., 0.), (0., 0.), 10.)
        assert (x, z) == pytest.approx((.7 * math.sin(math.radians(210)), .7 * math.cos(math.radians(210))))
        # Water all around is no ground
        mesh.tags = [WATER_TAG]
        assert main.world_step_off((.5, 0.), (0., 0.), 10.) is None
        # No mesh, nothing to tell by
        monkeypatch.setattr(main, 'nav_walk', lambda: None)
        assert main.world_step_off((.5, 0.), (0., 0.), 10.) is None


class TestEmptyInRow:
    @image('base/world_day.webp')
    def test_empty_nodes(self, main: World, monkeypatch, tmp_path):
        from tasks.map.route.record import SKIPPED_RETRY
        from tasks.map.world.world import RouteRun

        def stop(ident, kind='flower'):
            target = RouteTarget((float(ident), 0.), kind, ident, 1, 100000, reborn='2')
            return RouteStop(position=target.position, kind=kind, object_id=ident, target=target)

        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        run = RouteRun()
        monkeypatch.setattr(main, 'EMPTY_IN_ROW', 3)
        stops = [stop(1), stop(2), stop(3, kind='kibo_egg'), stop(4)]
        ends = []
        for one in stops:
            record.skipped(one.target)
            ends.append(main._route_empty(run, one, record))
        # An empty nest is none of them
        assert ends == [False, False, False, True] and run.aborted == 'empty'
        for one in (stops[0], stops[1], stops[3]):
            entry = record.entries[one.target.key]
            assert entry['until'] - entry['time'] == SKIPPED_RETRY and 'empty' not in entry
        # Off for the other tasks
        monkeypatch.setattr(main, 'EMPTY_IN_ROW', 0)
        run = RouteRun()
        assert not any(main._route_empty(run, one, record) for one in stops * 5)
