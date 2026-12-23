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
    """8 m/s where the stick points, 90 deg/s of turn; 0.45 s after a tap on the mount button she is off it, or on"""
    SPEED = 8.
    DISMOUNT = 0.45

    def __init__(self, position, heading, frame, seed):
        self.p, self.heading, self.frame = np.array(position, float), heading, frame
        self.rng = np.random.default_rng(seed)
        self.time, self.speed, self.stick, self.mounted, self.taps, self.count = 1000., self.SPEED, heading, True, [], 0

    def wait(self, seconds):
        for _ in range(max(int(seconds / 0.01), 1)):
            self.time += 0.01
            if self.taps and self.time >= self.taps[0]:
                self.taps.pop(0)
                self.mounted = not self.mounted
            if self.mounted:
                self.speed += (self.SPEED - self.speed) * 0.01 / 0.3
                if self.stick is not None:
                    self.heading += min(max(angle_diff(self.stick, self.heading), -0.9), 0.9)
            else:
                self.speed -= self.speed * 0.01 / 0.25
            rad = math.radians(self.heading)
            self.p = self.p + self.speed * 0.01 * np.array([math.sin(rad), math.cos(rad)])

    def tap(self, delay=0.):
        self.count += 1
        self.taps.append(self.time + delay + self.DISMOUNT)

    def seen(self):
        """What a screenshot shows: the moment in its middle, handed over at its end"""
        gap = self.frame * self.rng.uniform(0.75, 1.3)
        self.wait(gap * 0.5)
        now, state = self.time, (tuple(self.p + self.rng.normal(0, .15, 2)), self.mounted)
        self.wait(gap * 0.5)
        return now, state


def land(monkeypatch, frame, seed, metres=45.):
    """
    Returns:
        tuple[float, Flyer]: Metres from the target when she stands, and the flyer
    """
    rng = np.random.default_rng(seed)
    way = rng.uniform(0, 360)
    rad = math.radians(way)
    target = (metres * math.sin(rad), metres * math.cos(rad))
    flyer = Flyer((0., 0.), way + rng.uniform(-40, 40), frame, seed)
    monkeypatch.setattr(control.time, 'time', lambda: flyer.time)
    nav = _DummyNav()
    nav.minimap.plane = 0
    nav.map_camera = 0.
    nav.nav_fly_has_stamina = False
    nav.nav_flying = nav.nav_riding = True
    nav.nav_interrupted = lambda: None
    nav._walk_combat = lambda *_a: False
    nav.mount_can_dash = lambda: False
    nav.fly_takeoff = lambda climb_s=1., heading=None: True
    nav.nav_flight_profile = lambda *_a: (0., 0., 0.)
    nav._nav_observe_mount_satiety = lambda: None
    shown = [flyer.seen()[1]]
    nav.is_flying = nav.is_mounted = lambda: shown[0][1]

    def screenshot():
        now, shown[0] = flyer.seen()
        return now

    def update(image, now=None, rotation=False):
        flyer.wait(0.05)
        nav.minimap.position = shown[0][0]
        return type('Fix', (), {'position': shown[0][0], 'local': True, 'camera': 3.})()

    nav.map_screenshot = nav.device.screenshot = screenshot
    nav.minimap.position = (0., 0.)
    nav.minimap.update = update
    nav._tap_mount_button_quick = lambda delay_s=0.: flyer.tap(delay_s)
    nav.joystick = type('Stick', (), {
        'camera': 0., 'is_down': True, 'run': True,
        'steer': lambda self, bearing, **_kw: setattr(flyer, 'stick', bearing - self.camera),
        'release': lambda self: setattr(flyer, 'stick', None),
        'fly_vertical_release': lambda self: None, 'fly_up_hold': lambda self, *_a: None,
        'fly_down_hold': lambda self, *_a: None,
    })()
    stood = []

    def walk(waypoint, end=True, motion=None):
        flyer.wait(3.)
        stood.append(distance(tuple(flyer.p), target))
        return ['arrive']

    nav._goto = walk
    flyer.result = nav._goto_fly(Waypoint(target, threshold=1.4, speed='walk', height=0.), end=True, climb_s=0.)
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


@pytest.mark.parametrize('frame', [1.6, 2.])
def test_a_target_passed_between_two_looks_is_no_arrival(frame, monkeypatch):
    # The way between two looks goes by the target: enough for a via point, not for the end of the way
    for seed in range(60):
        off, flyer = land(monkeypatch, frame, seed)
        assert flyer.result != ['arrive'] or flyer.walked or off <= 5., (seed, off)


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
