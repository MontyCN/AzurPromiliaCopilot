"""
Where a flight ends on a simulated flyer: it glides on until the dismount reaches it, and a frame of a busy machine
takes a second. Measured landings (log of 12-22 12:52): 0.8 s per frame, 12.6 m carried on, 13 m off the chest.
"""
import math

import numpy as np
import pytest

import tasks.map.control.control as control
from tasks.map.control.waypoint import Waypoint
from tasks.map.resource.resource import angle_diff, distance
from tests.map.test_flight_nav import _DummyNav


class Flyer:
    """
    8 m/s where the stick points, 120 deg/s of turn; 0.45 s after a tap on the mount button she is off it, or on.
    Live 12-23 22:14: every touch works 0.18 s later, without the stick it stands after 0.65 s and 0.53 s of its speed,
    pushes of 0.15, 0.3, 0.5 and 0.8 s from hovering give 0.5, 1.4, 4.3 and 7.5 m
    """
    LAG = 0.18
    SPEED = 8.
    DISMOUNT = 0.45

    def __init__(self, position, heading, frame, seed, brake=0.33):
        # Seconds in which it slows down without the stick, None: it flies on
        self.brake = brake
        self.p, self.heading, self.frame = np.array(position, float), heading, frame
        self.rng = np.random.default_rng(seed)
        self.time, self.speed, self.mounted, self.taps, self.count = 1000., self.SPEED, True, [], 0
        self.pushes = 0
        self.later = [(0., heading)]

        # Height, the finger on up (1) or down (-1), the ground below, and the fall when she got off the mount
        self.y, self.vertical, self.ground, self.fall = 0., [(0., 0)], lambda _p: 0., None

    def lift(self, way):
        self.vertical.append((self.time + self.LAG, way))

    @property
    def flying(self):
        return self.mounted and self.y > self.ground(self.p) + 0.2

    def wait(self, seconds):
        for _ in range(max(int(seconds / 0.01), 1)):
            self.time += 0.01
            if self.taps and self.time >= self.taps[0]:
                self.taps.pop(0)
                self.mounted = not self.mounted
                self.fall = None if self.mounted else self.y - self.ground(self.p)
            if self.mounted:
                stick = next(a for t, a in reversed(self.later) if t <= self.time)
                if stick is None and self.brake:
                    self.speed -= self.speed * 0.01 / self.brake
                else:
                    self.speed += (self.SPEED - self.speed) * 0.01 / 0.3
                if stick is not None:
                    self.heading += min(max(angle_diff(stick, self.heading), -1.2), 1.2)
            else:
                self.speed -= self.speed * 0.01 / 0.25
                self.y = self.ground(self.p)
            if self.mounted:
                # Up 4 m/s (measured at 日渡塔), down 6.5 m/s
                way = next(w for t, w in reversed(self.vertical) if t <= self.time)
                self.y = max(self.y + (4. if way > 0 else 6.5 * way) * 0.01, self.ground(self.p))
            rad = math.radians(self.heading)
            self.p = self.p + self.speed * 0.01 * np.array([math.sin(rad), math.cos(rad)])

    @property
    def stick(self):
        return self.later[-1][1]

    @stick.setter
    def stick(self, angle):
        self.later.append((self.time + self.LAG, angle))

    def tap(self, delay=0.):
        self.count += 1
        self.taps.append(self.time + delay + self.DISMOUNT)

    def seen(self):
        """What a screenshot shows: the moment in its middle, handed over at its end"""
        gap = self.frame * self.rng.uniform(0.75, 1.3)
        self.wait(gap * 0.5)
        now, state = self.time, (tuple(self.p + self.rng.normal(0, .15, 2)), self.mounted, self.flying)
        self.wait(gap * 0.5)
        return now, state


class Ledge:
    """Walkable ground of a round ledge 10 m up and of the plain below it"""
    def __init__(self, middle, radius):
        self.middle, self.radius = middle, radius

    def candidates(self, position, radius=1.):
        return ['ledge', 'plain'] if distance(position, self.middle) <= self.radius + radius else ['plain']

    def contains(self, tri, position):
        return tri == 'plain' or distance(position, self.middle) <= self.radius

    def height(self, tri, position):
        return 10. if tri == 'ledge' else 0.


def land(monkeypatch, frame, seed, metres=45., brake=0.33, ledge=None, height=0., held=0, peak=None,
         cloud=False, turn=0., deaf=False):
    """
    Args:
        brake (float): Seconds in which the flyer slows down without the stick, None: it never does
        held (int): Times the stick is let go without her stopping
        height (float): Metres above the ground the whole way
        peak (float): The way leads over something this high, from a start as high as the ledge
        deaf (bool): Without the stick she flies on, after the second touch too
        turn (float): Degrees the view turns once she flies near the target, the cone shows it
        cloud (bool): The timings of the cloud game
        ledge (float): Radius of the ledge the target is on, 10 m above the ground; None: open ground

    Returns:
        tuple[float, Flyer]: Metres from the target when she stands, and the flyer
    """
    rng = np.random.default_rng(seed)
    way = rng.uniform(0, 360)
    rad = math.radians(way)
    target = (metres * math.sin(rad), metres * math.cos(rad))
    flyer = Flyer((0., 0.), way + rng.uniform(-40, 40), frame, seed, brake)
    monkeypatch.setattr(control.time, 'time', lambda: flyer.time)
    nav = _DummyNav()
    nav.minimap.plane = 0
    nav.map_camera = 0.
    nav.nav_fly_has_stamina = False
    nav.nav_flying = nav.nav_riding = True
    nav.nav_interrupted = lambda: None
    nav._walk_combat = lambda *_a: False
    nav.mount_can_dash = lambda: False

    def takeoff(climb_s=1., heading=None):
        flyer.y += 4. * climb_s
        return True

    nav.fly_takeoff = takeoff
    nav.nav_flight_profile = lambda *_a: (height, 0., height)
    nav._nav_observe_mount_satiety = lambda: None
    shown = [flyer.seen()[1]]
    nav.is_mounted = lambda: shown[0][1]
    nav.is_flying = lambda: shown[0][2] if peak or height else shown[0][1]
    nav._nav_is_cloud = lambda: cloud
    flyer.y = height

    def screenshot():
        now, shown[0] = flyer.seen()
        return now

    def update(image, now=None, rotation=False):
        flyer.wait(0.05)
        nav.minimap.position = shown[0][0]
        view = turn if distance(shown[0][0], target) < 14. else 0.
        return type('Fix', (), {'position': shown[0][0], 'local': True, 'camera': (view + 3.) % 360})()

    def steer(stick, bearing, **_kw):
        view = turn if distance(tuple(flyer.p), target) < 14. else 0.
        flyer.stick = bearing - stick.camera + view

    nav.map_screenshot = nav.device.screenshot = screenshot
    nav.minimap.position = (0., 0.)
    nav.minimap.update = update
    nav._tap_mount_button_quick = lambda delay_s=0.: flyer.tap(delay_s)

    def push(stick, bearing, seconds, run=False):
        flyer.pushes += 1
        stick.steer(bearing)
        flyer.wait(seconds)
        stick.release()

    def release(stick, after=0.):
        nonlocal held
        if after:
            flyer.wait(after)
        if held or deaf:
            held -= 1
        else:
            flyer.stick = None

    def fly_down(stick, seconds):
        flyer.lift(-1)
        flyer.wait(seconds)
        flyer.lift(0)

    def rest(stick):
        if not deaf:
            flyer.stick = None

    nav.joystick = type('Stick', (), {
        'camera': 0., 'is_down': True, 'run': True,
        'steer': steer,
        'release': release, 'rest': rest, 'fly_down': fly_down,
        'fly_vertical_release': lambda self: flyer.lift(0), 'fly_up_hold': lambda self, *_a: flyer.lift(1),
        'fly_down_hold': lambda self, *_a: flyer.lift(-1), 'push': push, 'hold': push,
    })()
    if ledge is not None:
        nav.minimap.plane = 101000
        nav.nav_flight_profile = lambda *_a: (10., 10., 10.)
        nav.nav_walk = lambda: type('Walk', (), {'mesh': Ledge(target, ledge)})()
        flyer.ground = lambda p: 10. if distance(tuple(p), target) <= ledge else 0.
        flyer.y = 10.
        if peak:
            nav.nav_flight_profile = lambda _plane, start, *_a: (
                10., 10., peak if distance(start, target) > metres / 2 else 10.)
    stood = []

    def walk(waypoint, end=True, motion=None):
        flyer.wait(3.)
        stood.append(distance(tuple(flyer.p), target))
        return ['arrive']

    nav._goto = walk
    flyer.result = nav._goto_fly(Waypoint(target, threshold=1.4, speed='walk', height=0.), end=True,
                                   climb_s=None if peak else 0.)
    flyer.walked = bool(stood)
    if not stood:
        flyer.wait(3.)
        stood.append(distance(tuple(flyer.p), target))
    return stood[0], flyer


@pytest.mark.parametrize('frame,metres', [(0.25, 2.5), (0.45, 3.), (0.75, 4.), (1.1, 5.)])
def test_a_flight_comes_down_on_the_target(frame, metres, monkeypatch):
    landings = [land(monkeypatch, frame, seed) for seed in range(30)]
    off = sorted(metres for metres, _ in landings)
    assert off[15] <= metres, off
    # Off the mount, not on it again after a second tap on an old frame
    assert not any(flyer.mounted for _, flyer in landings)


@pytest.mark.parametrize('frame', [0.3, 0.6, 0.85, 1.2])
@pytest.mark.parametrize('height', [10., 18.])
def test_sinking_before_the_landing_waits_for_no_frame(height, frame, monkeypatch):
    # 102 landings of 12-20 to 12-23 from 9 to 20 m: 0.6 s of sinking took 3.4 s, 12 m flown on, 9 m off
    off = sorted(land(monkeypatch, frame, seed, height=height)[0] for seed in range(30))
    assert off[15] <= 4.5 and off[27] <= 9., off


@pytest.mark.parametrize('frame', [0.3, 0.85])
def test_one_that_flies_on_lands_no_further_off_than_before(frame, monkeypatch):
    # 12-23 22:24:38, 9 m/s without the stick: 18 m of sinking would carry her 25 m further
    new = [land(monkeypatch, frame, seed, height=18., deaf=True) for seed in range(30)]
    monkeypatch.setattr(control.MapControl, '_fly_stops', lambda self: False)
    old = [land(monkeypatch, frame, seed, height=18., deaf=True) for seed in range(30)]
    new, old = (sorted(metres for metres, _ in flown) for flown in (new, old))
    assert new[15] <= old[15] + 1. and new[27] <= old[27] + 2., (new, old)


@pytest.mark.parametrize('frame', [1.6, 2.])
def test_a_target_passed_between_two_looks_is_no_arrival(frame, monkeypatch):
    # The way between two looks goes by the target: enough for a via point, not for the end of the way
    for seed in range(60):
        off, flyer = land(monkeypatch, frame, seed)
        assert flyer.result != ['arrive'] or flyer.walked or off <= 5., (seed, off)


@pytest.mark.parametrize('frame', [0.3, 0.6, 0.85, 1.2])
@pytest.mark.parametrize('radius', [2., 4.])
def test_a_ledge_is_met_with_slow_and_with_fast_looks(radius, frame, monkeypatch):
    # 12-23: ledges 9302302, 9302305 and 9302013 circled at 5 to 20 m until the time was up, with 0.8 s a look
    off, flown = [], []
    for seed in range(20):
        metres, flyer = land(monkeypatch, frame, seed, ledge=radius)
        off.append(metres)
        flown.append(flyer.time - 1000.)
    assert sum(m <= radius + 0.5 for m in off) >= 16, sorted(off)
    assert max(flown) <= 60., sorted(flown)


def test_a_lift_the_game_did_not_take_is_done_again(monkeypatch):
    # 12-23 22:24:38: let go after a long straight flight, 39 m further in 4 s
    off = sorted(land(monkeypatch, 0.8, seed, ledge=4., held=1)[0] for seed in range(20))
    assert off[15] <= 4.5, off


def test_a_mount_that_never_hovers_is_asked_once(monkeypatch):
    asked = []
    hover = control.MapControl._fly_hover
    monkeypatch.setattr(control.MapControl, '_fly_hover', lambda self, *a: asked.append(1) or hover(self, *a))
    for seed in range(10):
        asked.clear()
        _, flyer = land(monkeypatch, 0.8, seed, brake=None, ledge=3.)
        assert len(asked) <= 1


def test_a_flight_to_a_stop_gets_off_before_the_last_metres():
    # route_walk(): via, a run up to the stop, a walk onto it. The run may turn into a flight (12-22 13:05: 'arrive'
    # 1.5 m off still flying, on the ground 30 m further)
    nav = _DummyNav()
    nav.minimap.plane = 0
    nav.minimap.position = (0., 0.)
    nav.nav_fly_allowed = nav.nav_mount_allowed = lambda *_a: False
    nav.nav_learn = lambda: None
    nav.joystick = type('Stick', (), {'__enter__': lambda self: self, '__exit__': lambda self, *_a: None})()
    walked = []

    def around(waypoint, end, land=False):
        walked.append((waypoint.position, end, land))
        nav.minimap.position = waypoint.position
        return ['arrive']

    nav._goto_around = around
    stop = (20., 0.)
    assert nav.goto(Waypoint((8., 6.)), Waypoint(stop, threshold=4.), Waypoint(stop, threshold=1.4)) == ['arrive'] * 3
    assert walked == [((8., 6.), False, False), (stop, False, True), (stop, True, False)]


@pytest.mark.usefixtures('slow_looks')
def test_mounted_without_knowing_gets_off(monkeypatch):
    nav = _DummyNav()
    nav.minimap.plane = 0
    clock = [0.]
    monkeypatch.setattr(control.time, 'time', lambda: clock[0])
    nav.map_screenshot = lambda: clock.__setitem__(0, clock[0] + .5) or clock[0]
    nav.map_camera = 0.
    nav._walk_combat = lambda *_a: False
    nav.nav_interrupted = lambda: ''
    nav.minimap.update = lambda *_a, **_kw: type('Fix', (), {'position': (0., 9.), 'local': True, 'camera': 3.})()
    nav.nav_track_add = nav.nav_height_track = lambda *_a: None
    nav.is_locked_on = lambda *_a: False
    nav.joystick = type('Stick', (), {
        'camera': 0., 'is_down': False, 'run': False, 'steer': lambda self, *_a, **_kw: None,
        'release': lambda self: None, 'jump': lambda self: None, 'dash': lambda self: None})()
    nav._mounted = True
    nav._goto(Waypoint((0., 0.), speed='walk', timeout=3.), end=True)
    assert nav.events == [('mount_set', False)] and not nav.nav_riding


def test_every_flight_tells_how_it_landed(monkeypatch):
    lines = []
    monkeypatch.setattr(control.logger, 'info', lambda text, *_a, **_kw: lines.append(str(text)))
    land(monkeypatch, 0.6, 1)
    land(monkeypatch, 0.6, 1, ledge=4.)
    # Without a stop in the air: today's landing
    land(monkeypatch, 0.6, 1, ledge=4., brake=None)
    told = [line for line in lines if line.startswith('Flight landing')]
    assert ['open ground, in passing' in told[0], 'ledge, from hovering' in told[1], 'ledge' in told[2]] == [True] * 3
    assert 'from hovering' not in told[2] and len(told) == 3, told
    assert any('flies on after the release (stick at' in line for line in lines)


def test_closing_in_has_a_time_limit(monkeypatch):
    monkeypatch.setattr(control.MapControl, 'FLY_HOVER_LIMIT', 0.)
    asked = []
    close = control.MapControl._fly_hover_in
    monkeypatch.setattr(control.MapControl, '_fly_hover_in', lambda self, *a: asked.append(1) or close(self, *a))
    for seed in range(5):
        asked.clear()
        land(monkeypatch, 0.6, seed, ledge=3.)
        assert len(asked) <= 1


@pytest.mark.parametrize('frame', [0.3, 0.85, 1.5, 2.])
def test_no_higher_fall_onto_a_ledge_with_slow_looks(frame, monkeypatch):
    # A way over a rise, the ledge as high as the start: the sinking of the approach is cut short by the hovering
    flown = [land(monkeypatch, frame, seed, metres=150., ledge=4., peak=22., cloud=True) for seed in range(20)]
    falls = sorted(flyer.fall if flyer.fall is not None else 99. for _, flyer in flown)
    assert falls[16] <= 8.5, falls


@pytest.mark.parametrize('turn', [-70., 80.])
def test_closing_in_follows_a_view_that_turns(turn, monkeypatch):
    # 12-23 20:49:11: the cone of a flight read 141, 137, 136, 73, 346
    off = sorted(land(monkeypatch, 0.6, seed, ledge=4., turn=turn)[0] for seed in range(20))
    assert sum(metres <= 4. for metres in off) >= 16, off


@pytest.mark.parametrize('look_s', [0.06, 0.3])
@pytest.mark.parametrize('turn_speed,known', [(0., True), (90., False)])
def test_a_view_that_turns_is_not_read_as_steady(turn_speed, known, look_s, monkeypatch):
    # From one look of 60 ms to the next it turns by 5 degrees only
    nav, clock = _DummyNav(), [0.]
    monkeypatch.setattr(control.time, 'time', lambda: clock[0])
    nav._flying = nav._mounted = True
    nav.nav_interrupted = lambda: None
    nav.joystick = type('Stick', (), {'release': lambda self: None})()
    nav.minimap.update = lambda *_a, **_kw: type('Fix', (), {
        'position': (0., 0.), 'local': True, 'camera': 40. + turn_speed * clock[0]})()

    def look():
        clock[0] += look_s
        return clock[0]

    nav.map_screenshot = look
    position, view = nav._fly_hover()
    assert position == (0., 0.) and (view is not None) == known


class TestGettingOff:
    """What fly_land() touches, on a mount that hovers, one that never does, and when she is off it already"""

    @staticmethod
    def land(monkeypatch, stamina=False, off_after_sinking=False, flies_on=0., from_touch=0,
             off_after_looks=99, seen=True, ran_on=0, rest_ends=False):
        nav, clock, touched = _DummyNav(), [0.], []
        # Where she was when a second touch ended a flight that went on by itself
        ended = []
        monkeypatch.setattr(control.time, 'time', lambda: clock[0])
        nav.nav_flying = nav._flying = nav._mounted = True
        nav.nav_fly_has_stamina = stamina

        def update(*_a, **_kw):
            # Where she is counts from the last look, as in the tracker
            nav.minimap.position = (flies_on * (ended[0] if ended else clock[0]), 0.) \
                if len(touched) >= from_touch else (0., 0.)
            return type('Fix', (), {'position': nav.minimap.position, 'local': seen, 'camera': 3.})()

        nav.minimap.update = update
        nav.minimap.position = (0., 0.)

        def look():
            clock[0] += .4
            if clock[0] > off_after_looks * .4:
                nav._flying = nav._mounted = False
            return clock[0]

        nav.map_screenshot = nav.device.screenshot = look

        def tap(delay_s=0.):
            touched.append('tap')
            nav._flying = nav._mounted = not nav._mounted

        def fly_down(stick, seconds):
            touched.append(round(seconds, 1))
            clock[0] += seconds
            if off_after_sinking:
                nav._flying = nav._mounted = False

        nav._tap_mount_button_quick = tap
        nav.joystick = type('Stick', (), {
            'camera': 0., 'steer': lambda self, *_a, **_kw: None, 'release': lambda self, after=0.: None,
            'rest': lambda self: ended.append(clock[0]) if rest_ends else None,
            'fly_vertical_release': lambda self: None, 'fly_down': fly_down,
            'fly_down_hold': lambda self, *_a: touched.append('look by look')})()
        nav.fly_land(quick=True, drop_height=30., target_pos=(0., 0.))
        assert not nav._mounted
        assert nav.nav_fly_ran_on == ran_on
        return touched

    def test_sinks_by_touches_with_a_look_between(self, monkeypatch):
        assert self.land(monkeypatch) == [2.5, 2.3, 'tap']

    def test_no_tap_once_she_is_off(self, monkeypatch):
        assert self.land(monkeypatch, off_after_sinking=True) == [2.5]
        assert self.land(monkeypatch, off_after_looks=1) == []

    @pytest.mark.parametrize('stamina', [True, None])
    def test_a_glider_sinks_look_by_look(self, stamina, monkeypatch):
        # It flies on without the stick, 2.5 s are 13 m
        assert self.land(monkeypatch, stamina=stamina) == ['look by look', 'tap']

    def test_one_that_flies_on_sinks_look_by_look(self, monkeypatch):
        assert self.land(monkeypatch, flies_on=9., ran_on=1) == ['look by look', 'tap']
        assert self.land(monkeypatch, flies_on=9., from_touch=1) == [2.5, 'look by look', 'tap']

    def test_a_push_to_the_side_ends_a_flight_that_goes_on(self, monkeypatch):
        assert self.land(monkeypatch, flies_on=9., rest_ends=True) == [2.5, 2.3, 'tap']

    def test_a_lost_minimap_is_no_flying_on(self, monkeypatch):
        # Lands with the stick, but the next flight may sink by touches again
        assert self.land(monkeypatch, seen=False) == ['look by look', 'tap']
