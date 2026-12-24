"""Replays of short approaches and fly-to-walk transfers from the challenge sweep."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from alasio.testing.screenshot import image

from tasks.map.control.control import MountMotion
from tasks.map.control.waypoint import GotoController, MotionModel, Waypoint
from tasks.map.route.navmesh import LinkPoint
from tasks.map.route.planner import RouteStop
from tasks.map.route.walk import WalkPath, load_walk
from tasks.map.world.world import World
from tests.map.test_flight_nav import _DummyNav


def test_t11_approach_does_not_vault_over_trigger():
    # 18:46:49, T11 10187. Moving 0.4 m towards the trigger in slow frames triggered a running
    # vault despite the last fix being only 1.4 m out. The following three fixes overshot by 3.5 m.
    wp = Waypoint((3.4, 514.4), threshold=0.8, precise=True)
    ctrl = GotoController(wp, camera=43.)
    fixes = [(2.3, 513.), (2.3, 513.1), (2.3, 513.1), (2.2, 513.7)]
    for t, pos in zip((0., 0.934, 1.331, 1.922), fixes, strict=True):
        assert ctrl.step(pos, t).action == 'steer'
    assert ctrl.step((2.9, 514.2), 2.5).action == 'release'
    assert ctrl.step((2.9, 514.2), 3.).action == 'arrive'


@pytest.mark.parametrize('timeout, expected', [(1.0, 'timeout'), (9.0, 'stuck')])
def test_blocked_trigger_is_not_an_arrival(timeout, expected):
    wp = Waypoint((0., 0.), threshold=0.8, blocked_threshold=2.2, timeout=timeout, precise=True)
    ctrl = GotoController(wp)
    actions = []
    for t in range(10):
        cmd = ctrl.step((1.3, 0.), t)
        actions.append(cmd.action)
        if cmd.is_end:
            break
    assert actions[-1] == expected
    assert 'jump' not in actions


def test_solid_trigger_does_not_teach_a_wall_or_back_away():
    nav = _DummyNav()
    nav.minimap.position = (1.3, 0.)
    nav.nav_fly_allowed = lambda: False
    nav._goto = Mock(return_value=['stuck'])
    nav.nav_back_off = Mock(return_value=4.)
    nav.nav_block = Mock()
    assert nav._goto_around(Waypoint((0., 0.), threshold=0.8, precise=True), end=True) == ['stuck']
    nav.nav_back_off.assert_not_called()
    nav.nav_block.assert_not_called()


def test_t04_mounted_orbit_dismounts_and_replans_on_foot():
    # 20:59:41, T04. Crossing the old 7.5 m cutoff repeatedly reset the sweep even after two circles.
    via = (902., 1372.)
    fixes = [(903.1, 1368.4), (908.1, 1366.7), (911.5, 1369.2), (910.9, 1372.6),
             (908.2, 1375.2), (904.1, 1376.7), (899.9, 1375.9)]
    nav = _DummyNav()
    nav.minimap.position = fixes[0]
    nav.nav_riding = True
    nav.nav_fly_allowed = lambda: False
    nav.nav_plan = lambda _a, b, **_kw: WalkPath([via, b], 'mesh')
    nav._should_skip_via = lambda *_a: False
    nav._doorway_via_threshold = lambda *_a: None
    walked = []

    def replay(wp, end, motion):
        assert wp.precise
        if motion is MountMotion:
            assert wp.position == via and not end
            ctrl = GotoController(wp, motion=motion, end=end)
            for idx, pos in enumerate(fixes):
                nav.minimap.position = pos
                cmd = ctrl.step(pos, idx * 0.55)
                if cmd.is_end:
                    return [cmd.action]
            return ['timeout']
        assert motion is MotionModel
        walked.append(wp.position)
        nav.minimap.position = wp.position
        return ['arrive']

    nav._goto = replay
    target = Waypoint((1136.6, 1406.5), precise=True)
    assert nav._goto_around(target, end=False) == ['arrive']
    assert nav.events == [('mount_set', False)]
    assert walked == [via, target.position]


class TestMinigameRoute:
    @image('base/world_day.webp')
    def test_t17_lip_requires_a_landing_before_walking_inside(self, main: World):
        # 19:15:44, T17. The lip was reached in flight, then the mount orbited the next ground waypoint.
        lip, via, end = (290.3, 786.5), (296.2, 788.5), (300.2, 797.4)
        main._last_fly_lip_target = (lip, 349.7)
        main.minimap.position = (235.8, 813.8)
        main.joystick = nullcontext()
        main.nav_fly_allowed = lambda: True
        main._should_skip_via = lambda *_a: False
        main._doorway_via_threshold = lambda *_a: None
        main.device.screenshot_interval_set = lambda *_a: None
        calls = []

        def capture(wp, end):
            calls.append((wp.position, end, wp.precise))
            main.minimap.position = wp.position
            return ['arrive']

        main._goto_around = capture
        assert main.route_walk([lip, via], RouteStop(end, 'minigame')) == 'arrive'
        assert calls == [(lip, True, True), (via, False, True), (end, True, True)]
        assert main.route_walk([], RouteStop(end, 'goto')) == 'arrive'
        assert calls[-1] == (end, True, False)
        # The lip of an ordinary stop is a landing too: she got off in passing, 4.8 m behind it, twice (12-24 11:36)
        main._last_fly_lip_target = (lip, 349.7)
        main.minimap.position = (235.8, 813.8)
        assert main.route_walk([lip, via], RouteStop(end, 'goto')) == 'arrive'
        assert calls[4:] == [(lip, True, False), (via, False, False), (end, True, False)]

    @pytest.mark.parametrize('riding', [False, True])
    @pytest.mark.parametrize('fly', [True, False])
    @image('base/world_day.webp')
    def test_a_far_lip_is_flown_to_from_where_she_stands(self, main: World, riding, fly):
        # 12-24 11:35: 177 m to the lip of (313.0, 662.2), "Mount set: True" and then the take-off. With the lip as an
        # end she would ride to 10 m short of it first, by a plan without its height, get off and take off again there
        lip, via, end = (290.3, 786.5), (296.2, 788.5), (300.2, 797.4)
        main._last_fly_lip_target = (lip, 349.7)
        main.minimap.position = (100., 830.)
        main.joystick = nullcontext()
        main.nav_riding = riding
        main.nav_fly_allowed = lambda: fly
        main.nav_mount_allowed = lambda: True
        main._should_skip_via = lambda *_a: False
        main._doorway_via_threshold = lambda *_a: None
        main.device.screenshot_interval_set = lambda *_a: None
        events = []

        def mount_set(ride):
            events.append(('mount', ride))
            main.nav_riding = ride
            return True

        def capture(wp, end):
            events.append((wp.position, wp.height))
            main.minimap.position = wp.position
            return ['arrive']

        main.mount_set, main._goto_around = mount_set, capture
        assert main.route_walk([lip, via], RouteStop(end, 'goto')) == 'arrive'
        if fly:
            assert events[0] == (lip, 349.7), events
        else:
            # No flight: a long way is ridden as ever, and she gets off before the edge
            at = events.index((lip, 349.7))
            assert ('mount', True) in events[:at] and ('mount', False) in events[:at], events


@pytest.mark.parametrize('ground, expected', [(None, 'lost'), ((1.9, 0.), 'timeout'), ((0.4, 0.), 'arrive')])
def test_precision_flight_needs_a_fresh_ground_fix(ground, expected):
    nav = _DummyNav()
    nav.minimap.position = (0., 0.)
    nav.nav_fly_has_stamina = False
    nav.nav_flight_profile = lambda *_a: (0., 0., 0.)
    nav.fly_takeoff = lambda **_kw: nav.mount_set(True)
    nav.fly_land = lambda **_kw: nav.mount_set(False)
    nav._flying = True
    nav.joystick = Mock()
    nav.nav_interrupted = lambda: None
    nav._walk_combat = lambda *_a: False
    nav.map_screenshot = Mock(side_effect=[1., 2.])
    nav.minimap.update = Mock(side_effect=[SimpleNamespace(position=(0., 0.), local=True, camera=0.),
                                           SimpleNamespace(position=ground)])
    nav._goto = Mock(return_value=['timeout'])
    target = Waypoint((0., 0.), threshold=0.8, precise=True)
    assert nav._goto_fly(target) == [expected]
    assert nav._goto.call_count == int(expected == 'timeout')


def test_t17_flight_does_not_accept_lower_layer_inside_radius(monkeypatch):
    import tasks.map.control.control as ctrl_mod

    nav = _DummyNav()
    nav.minimap.plane = 100000
    nav.minimap.position = (575., 8.8)
    nav.nav_walk = lambda: load_walk(100000)
    nav.nav_fly_has_stamina = False
    # Two were seen flying on: the landing with the stick is meant here
    nav.nav_fly_ran_on = 2
    nav.nav_flight_profile = lambda *_a: (287.8, 287.8, 287.8)
    nav.fly_takeoff = lambda **_kw: nav.mount_set(True)
    nav.fly_land = lambda **_kw: nav.mount_set(False)
    nav._flying = True
    nav.joystick = Mock()
    nav.nav_interrupted = lambda: None
    nav._walk_combat = lambda *_a: False
    clock = [100.]
    monkeypatch.setattr(ctrl_mod.time, 'time', lambda: clock[0])

    def screenshot():
        clock[0] += 0.6
        return clock[0]

    nav.map_screenshot = screenshot
    fixes = [(577., 8.8), (582., 8.8), (586., 8.8), (600.8, 8.8), (600.2, 9.8)]
    nav.minimap.update = Mock(side_effect=[SimpleNamespace(position=p, local=True, camera=90.) for p in fixes])
    target = Waypoint((601.2, 8.8), threshold=2., height=287.8, precise=True)
    assert nav._goto_fly(target) == ['unreachable']
    nav.joystick.dash.assert_not_called()
    assert not nav.joystick.steer.call_args.kwargs['run']


@pytest.mark.parametrize('duplicate, outcome', [(False, 'arrive'), (True, 'timeout')])
def test_t13_10166_cross_drop_once_and_keep_terminal_check(duplicate, outcome):
    """The last three waypoints after hybrid flight. The local plan used to repeat the caller's drop."""
    nav = _DummyNav()
    nav.minimap.position = (251.79, -102.68)
    nav.minimap.plane = 100000
    nav.nav_height_set(138.7, nav.minimap.position)
    nav.nav_fly_allowed = lambda: False
    nav.nav_walk = lambda *a, **k: load_walk(100000)
    nav.joystick = nullcontext()
    takeoff = LinkPoint(250.58, -105.81, 'drop', -4.19)
    landing = (250.57, -108.03)
    target = (253.71, -120.15)
    if duplicate:
        # Also replay the old lower-layer subplan even when height tracing now picks the upper layer.
        def plan(start, end, **kwargs):
            if end == takeoff:
                return WalkPath([(251.7, -103.6), takeoff, landing, (250.38, -107.5)], 'mesh')
            return WalkPath([end], 'mesh')

        nav.nav_plan = plan
    visited = []

    def walk(wp, end, motion):
        visited.append(wp.position)
        if wp.position == target:
            assert end and nav.minimap.position == (251.1, -111.7)
            return [outcome]
        assert wp.position == takeoff and wp.height == pytest.approx(137.3, abs=0.25)
        nav.minimap.position = wp.position
        return ['arrive']

    def drop(kind, start, finish):
        nav.minimap.position = (251.1, -111.7)
        nav._nav_update_link_height(start, finish, start.height)
        return 'over'

    nav.nav_link = Mock(side_effect=drop)
    nav._goto = walk
    actual = nav.goto(Waypoint(takeoff, precise=True), Waypoint(landing, precise=True),
                      Waypoint(target, threshold=2., height=133.425, precise=True))
    assert actual == ['arrive', 'arrive', outcome]
    assert visited == [takeoff, target]
    nav.nav_link.assert_called_once_with('drop', takeoff, landing)


@pytest.mark.parametrize('status, clear, terminal, precise', [
    ('over', True, True, True), ('over', False, False, True),
    ('unknown', True, False, True), ('over', True, False, False),
])
def test_drop_preserves_terminal_blocked_unverified_and_ordinary_landings(status, clear, terminal, precise):
    nav = _DummyNav()
    nav.minimap.position = (0., 0.)
    nav.joystick = nullcontext()
    nav.nav_fly_allowed = lambda: False
    takeoff = LinkPoint(2., 0., 'drop', -4.)
    landing = (4., 0.)
    waypoints = [Waypoint(takeoff, precise=precise), Waypoint(landing, precise=precise)]
    if not terminal:
        waypoints.append(Waypoint((15., 0.), precise=precise))
    nav._chord_clear_on_layer = lambda *_a: clear
    nav._goto_around = Mock(return_value=['arrive'])

    def drop(*_a):
        nav.minimap.position = (8., 0.)
        return status

    nav.nav_link = drop
    assert nav.goto(*waypoints) == ['arrive'] * len(waypoints)
    assert [call.args[0].position for call in nav._goto_around.call_args_list] == [w.position for w in waypoints]


@pytest.mark.parametrize('first, correction, combat, expected', [
    ('timeout', 'arrive', False, 'arrive'), ('stuck', 'timeout', False, 'timeout'),
    ('combat', None, False, 'combat'), ('timeout', None, True, 'timeout'), ('lost', None, False, 'lost'),
])
def test_t28_11006_correct_overshoot_only_once_on_foot(first, correction, combat, expected):
    # 21:45:19. Landed 9.6 m off, passed through the radius mid-jump, stood still 3.44 m beyond it.
    nav = _DummyNav()
    target = Waypoint((489.523, -11.273), height=113.34, threshold=2., precise=True)
    nav.minimap.position = target.position
    nav.minimap.plane = 100000
    nav.nav_walk = lambda: load_walk(100000)
    nav.nav_fly_has_stamina = False
    nav.nav_flight_profile = lambda *_a: (113.34, 113.34, 113.34)
    nav.fly_takeoff = lambda **_kw: nav.mount_set(True)
    nav.fly_land = lambda **_kw: nav.mount_set(False)
    nav._flying = True
    nav.joystick = Mock()
    nav.nav_interrupted = lambda: None
    nav._walk_combat = lambda *_a: False
    nav.is_field_combat = lambda: combat
    nav.map_screenshot = Mock(side_effect=[1., 2., 3.])
    fixes = [target.position, (495.49, -3.81), (486.37, -12.66)]
    nav.minimap.update = Mock(side_effect=[
        SimpleNamespace(position=p, local=True, camera=44., similarity=0.895, inlier=0.81) for p in fixes
    ])
    nav._goto = Mock(side_effect=[[first], [correction]])
    assert nav._goto_fly(target) == [expected]
    assert nav._goto.call_count == 1 + int(correction is not None)
    if correction:
        retry = nav._goto.call_args
        wp = retry.args[0]
        assert wp.precise and wp.position == target.position and wp.threshold == target.threshold
        assert wp.speed == 'walk' and wp.timeout == 7.
        assert retry.kwargs['end'] and not retry.kwargs['motion'].JUMP


def test_landing_correction_rejects_ambiguous_layers_and_stale_or_distant_fixes():
    nav = _DummyNav()
    nav.minimap.plane = 100000
    nav.map_screenshot = lambda: 10.
    nav.is_field_combat = lambda: False
    mesh = load_walk(100000).mesh
    for pos in (None, (596., 8.8), (600.2, 9.8), (600.2, 8.8)):
        nav.minimap.update = Mock(return_value=SimpleNamespace(position=pos, similarity=0.95, inlier=0.8))
        assert not nav._landing_step_clear((601.2, 8.8), 287.8, mesh)


@pytest.mark.parametrize('precise, gap, expected_frame', [
    (True, 1.074, 4), (True, 0.4, 5), (False, 1.074, 5),
])
def test_t08_20082_land_at_last_safe_platform_frame(monkeypatch, precise, gap, expected_frame):
    """Replay the 22:13:37-40 approach. A fifth centre fix is only supplied to the control cases."""
    import tasks.map.control.control as ctrl_mod

    nav = _DummyNav()
    nav.device.is_cloud_web = True
    nav.minimap.plane = 101000
    nav.nav_walk = lambda: load_walk(101000)
    nav.nav_fly_has_stamina = False
    # Two were seen flying on: the landing with the stick is meant here
    nav.nav_fly_ran_on = 2
    nav.nav_flight_profile = lambda *_a: (265.09, 265.09, 265.09)
    nav.fly_takeoff = lambda **_kw: nav.mount_set(True)
    nav._flying = True
    nav.joystick = Mock()
    nav.nav_interrupted = lambda: None
    nav._walk_combat = lambda *_a: False
    nav._goto = Mock(return_value=['timeout'])
    target = Waypoint((112.43, 1151.06), threshold=2., height=265.09, precise=precise)
    fixes = [(100.5, 1154.3), (104.7, 1153.8), (108.2, 1154.5), (111.2, 1154.6), target.position]
    nav.minimap.position = fixes[0]
    frame = [0]
    times = iter((0.94, 0.74, 0.857, gap, 0.7, 0.7))
    clock = [100.]
    monkeypatch.setattr(ctrl_mod.time, 'time', lambda: clock[0])

    def screenshot():
        clock[0] += next(times)
        return clock[0]

    def update(*_a, **_kw):
        if nav._flying:
            nav.minimap.position = fixes[frame[0]]
            frame[0] += 1
        return SimpleNamespace(position=nav.minimap.position, local=True, camera=116.)

    nav.map_screenshot = screenshot
    nav.minimap.update = update
    nav.fly_land = lambda **_kw: nav.mount_set(False)
    # Landing on a safe part of the plateau still requires the separate walk to succeed.
    assert nav._goto_fly(target) == (['timeout'] if expected_frame == 4 else ['arrive'])
    assert frame[0] == expected_frame
    if expected_frame == 4:
        assert nav._goto.call_count == 1
        assert nav._goto.call_args.args[0].speed == 'walk'


def test_t28_held_stick_from_previous_via_cannot_give_one_frame_arrival():
    nav = _DummyNav()
    nav.joystick = Mock(is_down=True, run=True)
    nav.nav_interrupted = lambda: None
    nav._walk_combat = lambda *_: False
    nav.nav_track_add = nav.nav_height_track = lambda _: None
    nav.minimap.freeze_sample = lambda _: None
    nav.map_screenshot = Mock(side_effect=[1., 2.])
    nav.minimap.update = Mock(side_effect=[
        SimpleNamespace(position=(491.47, -10.09), local=True, camera=213.),
        SimpleNamespace(position=(495., -14.9), local=True, camera=213.),
    ])
    # The first fix is within 1 m, but coasting after release takes us more than 6 m away.
    wp = Waypoint((490.9, -10.3), threshold=1., precise=True, timeout=.5)
    assert nav._goto(wp, end=True) == ['timeout']
    assert nav.map_screenshot.call_count == 2
    assert nav.joystick.release.called
