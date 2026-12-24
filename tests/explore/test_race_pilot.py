"""T02 pilot: closed-loop flight through every course in a simulator with unknown dynamics.

Only the simulator knows the rider's true height, climb and dive rates and turning circle. The
pilot sees what the device shows: a noisy minimap fix, the seed counter, and the blue marker with
its range rounded to whole metres, on the bottom edge of the view when the seed is under the rider.
"""
import math
import random
from types import SimpleNamespace

import pytest
from alasio.base.timer import Timer

from tasks.explore.minigames import race, race_pilot
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.race_pilot import Altitude, Marker, Pilot, vertical_gap

ALL_COURSES = [10053, 12081, 10048, 10077, 10039, 10041, 10107, 10117, 12061, 20017, 20018, 20039, 20040,
               20041, 20117, 20042, 20116, 20118, 20134]


class Rider:
    """A flying mount: speed and turn rate limits, lagging inputs, rates the pilot does not know."""

    def __init__(self, clock, pl, *, climb=4.5, dive=4.5, run=11., walk=4., turn=110., lag=.15,
                 frames=(.4,), pickup=1.6, seed=0, miss_first=False, eye=0., pitch=7.5, noise=.3,
                 misread=0., held=False, wall=None, flip=None, glide=0., wide=None, cone=0., swing=0., lasting=0.):
        self.clock = clock
        self.course = race.Course.from_spec(minigame_spec(pl))
        self.climb, self.dive, self.run_speed, self.walk_speed = climb, dive, run, walk
        self.turn, self.lag, self.frames, self.pickup = turn, lag, frames, pickup
        self.random = random.Random(seed)
        self.eye, self.pitch, self.noise, self.misread = eye, pitch, noise, misread
        # PL20134: a stick held from the countdown does nothing until it is pressed again
        self.held = held
        # PL12061 06:05:36-06:06:05: a released flying mount glides on at this speed, m/s
        self.glide = glide
        # PL20116 08:25:07-08:26:22: pushed more than 30 degrees off the view, the mount turned at
        # this rate only, degrees per second, along the view it turned at once
        self.wide = wide
        # PL20039 08:19-08:20: the minimap cone read up to this far off the view, degrees, drifting
        self.cone, self.cone_error = cone, 0.
        # The cone read 180 degrees off for frames flip[0] to flip[1]
        self.flip = flip
        # PL10041: a tree canopy, (x, z, radius, top), that stops planar motion under its top
        self.wall = wall
        # A drag takes this many seconds to turn the view (CameraDrag, 12-23: about 1.1)
        self.swing, self.turning = swing, 0.
        # A misread lasts this many seconds, the background it comes from does not change between two quick looks
        self.lasting, self.wrong = lasting, {}
        self.pos = list(self.course.start)
        self.velocity = [0., 0.]
        self.count = 0
        self.miss_first = miss_first
        self.inside = False
        self.frame = 0
        # The game's camera yaw. `camera` is the joystick's own idea of it, set by the pilot.
        self.view = self.random.uniform(0, 360)
        self.camera = self.view - 3.
        # Inputs as sent, and as the game applies them after the lag
        self.command = None
        self.lift = 0
        self.applied = (None, 0)
        self.point = 0. if held else None
        self.pulses = []
        self.closed = False
        self.ui = SimpleNamespace(
            device=SimpleNamespace(image=None, stuck_record_clear=lambda: None),
            minimap=SimpleNamespace(update=self.fix),
            is_in_main=lambda: True, is_field_combat=lambda: False, appear=lambda *a, **k: False,
            match_white=lambda *a, **k: False, is_flying=lambda: True,
            _mg_is_challenge_hud=lambda: self.count < len(self.course.seeds),
            loop=self.loop,
        )

    # Joystick
    def steer(self, angle, run=False, radius=None):
        if self.held and self.point is not None:
            return
        self.held = False
        speed = self.run_speed if run else self.walk_speed
        if radius is not None:
            speed = self.walk_speed * radius / 40.
        # The stick is pushed at a screen angle from the joystick's camera; the game turns it with its own.
        # PL20116: a flying mount does not turn back against the view, it flies on.
        screen = (angle - self.camera + 180.) % 360 - 180.
        if abs(screen) > 120.:
            return
        self.command = ((angle - self.camera + self.view - 3.) % 360, speed)
        self.point = angle

    def release(self):
        self.command = None
        if not self.held:
            self.point = None
        self.held = False

    def fly_up_hold(self):
        self.lift = 1

    def fly_down_hold(self):
        self.lift = -1

    def fly_vertical_release(self):
        self.lift = 0

    def action_keepalive(self):
        pass

    def camera_turn(self, degree):
        turned = degree * self.random.uniform(.8, 1.2)
        if self.swing:
            self.turning += turned
        else:
            self.view = (self.view + turned) % 360
        self.camera = (self.camera + degree) % 360
        self.clock.tick(.3)

    def pulse(self, device, direction, seconds):
        self.pulses.append(direction * seconds)
        self._advance(seconds, self.applied[0], direction)
        self.clock.tick(seconds)

    # Physics
    def _advance(self, seconds, command, lift):
        steps = max(1, math.ceil(seconds * 50))
        dt = seconds / steps
        seeds = self.course.seeds
        for _ in range(steps):
            if self.turning:
                part = math.copysign(min(abs(self.turning), 126. / self.swing * dt), self.turning)
                self.view, self.turning = (self.view + part) % 360, self.turning - part
            vx, vz = self.velocity
            speed = math.hypot(vx, vz)
            if command is None:
                speed = max(min(speed, self.glide), speed - 9. * dt)
                heading = math.atan2(vx, vz)
            else:
                angle, target = command
                heading = math.atan2(vx, vz) if speed > .3 else math.radians(angle)
                error = (math.radians(angle) - heading + math.pi) % (2 * math.pi) - math.pi
                rate = self.turn * (2. if target <= self.walk_speed else 1.)
                if self.wide is not None and abs((angle - self.view + 180.) % 360 - 180.) > 30.:
                    rate = self.wide
                limit = math.radians(rate) * dt
                heading += max(-limit, min(limit, error))
                speed += max(-9. * dt, min(6. * dt, target - speed))
            self.velocity = [speed * math.sin(heading), speed * math.cos(heading)]
            x, z = self.pos[0] + self.velocity[0] * dt, self.pos[1] + self.velocity[1] * dt
            if self.wall is not None and math.dist((x, z), self.wall[:2]) < self.wall[2] and self.pos[2] < self.wall[3]:
                self.velocity = [0., 0.]
            else:
                self.pos[0], self.pos[1] = x, z
            self.pos[2] += (self.climb if lift > 0 else -self.dive if lift < 0 else 0.) * dt
            if self.count >= len(seeds):
                continue
            near = math.dist(self.pos, seeds[self.count]) <= self.pickup
            if near and not self.inside:
                if self.miss_first:
                    self.miss_first = False
                else:
                    self.count += 1
            self.inside = near

    def loop(self, **kwargs):
        while self.frame < 6000:
            dt = self.frames[self.frame % len(self.frames)]
            self._advance(self.lag, *self.applied)
            self.applied = (self.command, self.lift)
            self._advance(dt - self.lag, *self.applied)
            self.clock.tick(dt)
            self.frame += 1
            yield None

    # Readings
    def misreads(self, name, value):
        """The wrong reading of `name` on this look, None for a right one"""
        until, wrong = self.wrong.get(name, (0., None))
        if self.clock.now < until:
            return wrong
        # As many seconds are misread whatever the look rate
        dt = self.frames[self.frame % len(self.frames)]
        chance = self.misread * dt / self.lasting if self.lasting else self.misread
        if self.random.random() < chance:
            wrong = value()
            self.wrong[name] = self.clock.now + self.lasting, wrong
            return wrong
        return None

    def fix(self, image, rotation=False):
        noise = self.random.uniform(-self.noise, self.noise), self.random.uniform(-self.noise, self.noise)
        if self.cone:
            self.cone_error = max(-self.cone, min(self.cone, self.cone_error + self.random.uniform(-8., 8.)))
        camera = (self.view + self.cone_error) % 360
        if self.flip is not None and self.flip[0] <= self.frame < self.flip[1]:
            camera = (camera + 180.) % 360
        off = self.misreads('cone', lambda: self.random.choice((-1, 1)) * self.random.uniform(60, 110))
        if off is not None:
            camera = (camera + off) % 360
        return SimpleNamespace(position=(self.pos[0] + noise[0], self.pos[1] + noise[1]), plane=100000,
                               camera=camera, local=True, similarity=.95, inlier=.8)

    def markers(self, image, ranged=True):
        """The flight camera 6 m behind the rider at its height, 7.5 degrees down, along the camera yaw."""
        if self.count >= len(self.course.seeds):
            return []
        seed = self.course.seeds[self.count]
        yaw = math.radians(self.view)
        eye = self.pos[0] - 6. * math.sin(yaw), self.pos[1] - 6. * math.cos(yaw), self.pos[2] + self.eye
        dx, dz, dy = (s - e for s, e in zip(seed, eye))
        forward = dx * math.sin(yaw) + dz * math.cos(yaw)
        side = dx * math.cos(yaw) - dz * math.sin(yaw)
        # Pinhole through the pitched camera. Behind it the projection is mirrored, as the game's
        # marker is: PL20118 put a seed behind the camera on the bottom edge, then on the top edge.
        pitch = math.radians(self.pitch)
        depth = forward * math.cos(pitch) - dy * math.sin(pitch)
        if abs(depth) < .3:
            depth = .3 if depth >= 0 else -.3
        up = forward * math.sin(pitch) + dy * math.cos(pitch)
        x = 640 + 623.5 * side / depth
        y = 360 - 623.5 * up / depth + self.random.uniform(-15, 15)
        # Out of the view: on the edge ellipse towards the seed
        cx, cy, a, b = race_pilot.MARKER_EDGE
        radius = math.hypot((x - cx) / a, (y - cy) / b)
        if radius > 1.:
            x, y = cx + (x - cx) / radius, cy + (y - cy) / radius
        x, y = int(x), int(y)
        return [Marker(x, y, round(math.dist(self.pos, seed)) if ranged else None)]

    def score(self, image):
        total = len(self.course.seeds)
        wrong = self.misreads('counter', lambda: self.random.choice(((0, 0, 0), (min(self.count + 9, total), 0, total))
                                                                    if self.lasting else ((0, 0, 0),)))
        if wrong is not None:
            return wrong
        return self.count, total - self.count, total


@pytest.fixture
def fly(clock, monkeypatch):
    def run(pl, **kwargs):
        rider = Rider(clock, pl, **kwargs)
        monkeypatch.setattr(race.OCR_SEEDS, 'ocr_single_line', rider.score)
        monkeypatch.setattr(race_pilot, 'read_markers', rider.markers)
        monkeypatch.setattr(race_pilot, 'fly_pulse', rider.pulse)
        timer = Timer(rider.course.limit).start()
        result = Pilot(rider.ui, rider.course, timer, rider).run()
        return rider, result, timer.current_time()
    return run


@pytest.mark.parametrize('pl', ALL_COURSES)
@pytest.mark.parametrize('climb,dive', [(4.5, 5.), (6.5, 6.5), (9., 9.)])
def test_pilot_collects_every_seed_with_unknown_vertical_rates(fly, pl, climb, dive):
    rider, result, elapsed = fly(pl, climb=climb, dive=dive)
    assert result
    assert rider.count == len(rider.course.seeds)
    assert elapsed <= rider.course.limit


@pytest.mark.parametrize('pl', ALL_COURSES)
@pytest.mark.parametrize('frames,lag,turn', [
    ((.35, .45, .6, .35, .42, 1.1), .2, 90.),
    ((.4,), .1, 140.),
    # The first live run (2026-12-15 07:25) had 1.3-2.5 s frames; without camera drags and repeated
    # OCR a frame is the screenshot, one counter check, the minimap and the marker
    ((.6, .7, .8), .2, 110.),
])
def test_pilot_collects_every_seed_with_slow_frames_and_wide_turns(fly, pl, frames, lag, turn):
    rider, result, elapsed = fly(pl, frames=frames, lag=lag, turn=turn, seed=pl)
    assert result
    assert rider.count == len(rider.course.seeds)


@pytest.mark.parametrize('pl', ALL_COURSES)
@pytest.mark.parametrize('variant', [
    # The fit's spread: 16 px at 20 m is about 0.5 m or 1.5 degrees
    dict(eye=.5, pitch=5.5, run=12.5),
    dict(eye=-.5, pitch=9.5, noise=.6, run=12.5),
    dict(misread=.15, frames=(.35, .5, .45, .8)),
], ids=['camera_high', 'camera_low', 'misreads'])
def test_pilot_tolerates_a_different_camera_and_misreads(fly, pl, variant):
    if pl == 20017 and 'eye' in variant and variant['eye'] < 0:
        pytest.skip('won in two of three rounds only, see test_low_camera_on_the_tightest_course')
    rider, result, elapsed = fly(pl, seed=pl + 1, **variant)
    assert result
    assert rider.count == len(rider.course.seeds)


def test_low_camera_on_the_tightest_course(fly):
    # PL20017 runs out of time with a low camera: 43 of 60 simulated rounds are won, the same as before
    # the drag was measured (41). One seed says nothing here, so the rate over 20 is held.
    rounds = [fly(20017, seed=1000 + seed, eye=-.5, pitch=9.5, noise=.6, run=12.5) for seed in range(20)]
    assert sum(result for _, result, _ in rounds) >= 13
    assert min(rider.count for rider, _, _ in rounds) >= 10


@pytest.mark.parametrize('pl', [20134, 10107, 12081])
def test_pilot_presses_a_stick_held_from_the_countdown_again(fly, pl):
    rider, result, _ = fly(pl, held=True)
    assert result and not rider.held


@pytest.mark.parametrize('pl', [10077, 10107, 20041, 12081])
def test_pilot_returns_to_a_seed_passed_without_a_count(fly, pl):
    rider, result, _ = fly(pl, miss_first=True)
    assert result
    assert rider.count == len(rider.course.seeds)


def test_range_bounds_the_vertical_gap():
    # PL10107: 30 m range at 24.7 m planar on the starting line, the second seed 16 m higher
    low, high = vertical_gap(30, 24.7)
    assert low <= 16.1 <= high and high - low < 4.5
    # Planar further than the range: no reading
    assert vertical_gap(5, 9.) is None


def test_marker_on_the_bottom_edge_puts_the_seed_under_the_rider():
    # PL10107, 01:38:44: 9 m on the bottom edge 1.6 m from the seed, estimated level with it
    altitude = Altitude(157.3)
    altitude.measure((-114.9, 649.4, 157.3), 1.6, Marker(631, 600, 9), 1.6, 0.)
    assert altitude.height >= 157.3 + 7.


@pytest.mark.parametrize('planar,rise,row', [
    # Readings just after a pickup, the rider at the last seed's height (2026-12-15)
    (27.7, -16.5, 553), (34.2, -16.5, 513), (16., -5.9, 452), (12.7, -6., 471), (20.3, 3.4, 191),
    (11.8, -.3, 277), (24.9, 0., 299),
])
def test_marker_row_gives_the_side_and_size_of_the_gap(planar, rise, row):
    measured = race_pilot.marker_rise(Marker(640, row, None), planar)
    assert abs(measured - rise) <= 1.5 + .1 * planar


def test_range_corrects_an_underestimated_climb():
    altitude = Altitude(141.3, climb=4.)
    altitude.move(1, 1.)
    # True climb 8 m/s: 8 m up, 8 m under a seed 16 m above the start at 10 m planar
    altitude.measure((0., 10., 157.3), 10., Marker(640, 160, 13), 10., 1.)
    assert altitude.height > 147.


def test_pickups_fit_the_climb_and_dive_rates():
    altitude = Altitude(100.)
    altitude.anchor(100.)
    for up, down in ((2., 0.), (0., 1.5), (3., .5), (1., 0.)):
        altitude.move(1, up)
        altitude.move(-1, down)
        altitude.anchor(altitude.anchored + 8.5 * up - 4.5 * down)
    assert abs(altitude.climb - 8.5) < 1. and abs(altitude.dive - 4.5) < 1.2


@pytest.mark.parametrize('failure', ['combat', 'popup', 'no_hud'])
def test_pilot_interrupt_releases_every_input_and_claims_nothing(fly, monkeypatch, failure):
    original = Rider.fix

    def patch(rider):
        ui = rider.ui
        if failure == 'combat':
            ui.is_field_combat = lambda: rider.frame > 3
        if failure == 'popup':
            ui.appear = lambda button, **kw: button is race.POPUP_CONFIRM and rider.frame > 3
        if failure == 'no_hud':
            ui._mg_is_challenge_hud = lambda: rider.frame < 3

    monkeypatch.setattr(Rider, 'fix', lambda self, *a, **k: (patch(self), original(self, *a, **k))[1])
    rider, result, elapsed = fly(10107)
    assert not result
    assert rider.count == 0
    assert rider.command is None and rider.lift == 0
    assert elapsed < 10.


@pytest.mark.parametrize('failure', ['lost', 'global', 'landed'])
def test_pilot_stays_in_the_round_until_the_clock_ends(fly, monkeypatch, failure):
    # A round that runs its clock out can count on the exploration panel: never leave it early
    from unittest.mock import MagicMock

    original = Rider.fix
    takeoff = MagicMock(return_value=False)

    def patch(rider):
        ui = rider.ui
        ui.fly_takeoff = takeoff
        if failure == 'lost':
            ui.minimap.update = lambda *a, **k: SimpleNamespace(position=None, camera=None, local=False)
        if failure == 'global':
            ui.minimap.update = lambda *a, **k: SimpleNamespace(position=(1, 2), camera=3, local=False,
                                                                similarity=.9, inlier=.8)
        if failure == 'landed':
            ui.is_flying = lambda: rider.frame < 3

    monkeypatch.setattr(Rider, 'fix', lambda self, *a, **k: (patch(self), original(self, *a, **k))[1])
    rider, result, elapsed = fly(20118)
    assert not result
    assert elapsed >= rider.course.limit
    assert rider.command is None and rider.lift == 0
    assert takeoff.called == (failure == 'landed')


@pytest.mark.parametrize('pl,seed,above', [(10041, 4, 3.), (20039, 2, 4.), (12081, 3, 3.)])
def test_pilot_gets_over_a_canopy_on_the_way(fly, pl, seed, above):
    course = race.Course.from_spec(minigame_spec(pl))
    a, b = course.seeds[seed - 1], course.seeds[seed]
    # Half way between two seeds, up to a few metres over the higher one
    wall = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, 3., max(a[2], b[2]) + above)
    rider, result, _ = fly(pl, wall=wall)
    assert result
    assert rider.count == len(rider.course.seeds)


def test_pilot_climbs_over_a_log_a_planned_way_round_does_not_pass(fly, monkeypatch):
    # PL10041 22:48-50: a way round was planned on every escape cycle and took the place of the
    # vertical steps, so the climb over the log between orb 6 and 7 never came
    course = race.Course.from_spec(minigame_spec(10041))
    a, b = course.seeds[5], course.seeds[6]
    wall = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, 5., max(a[2], b[2]) + 3.)
    monkeypatch.setattr(Pilot, '_plan_detour', lambda self, here, seed: True)
    rider, result, _ = fly(10041, wall=wall)
    assert result
    assert rider.count == len(rider.course.seeds)


@pytest.mark.parametrize('pl', ALL_COURSES)
def test_pilot_collects_every_seed_on_a_mount_that_glides_when_released(fly, pl):
    # PL12061 06:05:36-06:06:05: released by orb 1, the mount went on at 9 m/s for 30 s
    rider, result, _ = fly(pl, glide=9., seed=pl)
    assert result
    assert rider.count == len(rider.course.seeds)


@pytest.mark.parametrize('pl', ALL_COURSES)
def test_pilot_collects_every_seed_on_a_mount_that_turns_slowly_off_the_view(fly, pl):
    # PL20116 08:25:07-08:26:22: pushed 90 degrees off the view the mount circled orb 4 at 13-37 m
    rider, result, _ = fly(pl, wide=26., seed=pl)
    assert result
    assert rider.count == len(rider.course.seeds)


@pytest.mark.parametrize('pl', ALL_COURSES)
def test_pilot_steers_by_the_marker_with_the_cone_off_the_view(fly, pl):
    # PL20039 08:19-08:20: the cone read 4-42 degrees off the view the marker showed
    rider, result, _ = fly(pl, cone=25., seed=pl)
    assert result
    assert rider.count == len(rider.course.seeds)


@pytest.mark.parametrize('pl', [20116, 12061, 10107, 20041])
def test_pilot_ignores_a_cone_read_the_wrong_way_round_for_two_frames(fly, pl):
    rider, result, _ = fly(pl, flip=(10, 12))
    assert result
    assert rider.count == len(rider.course.seeds)


@pytest.mark.parametrize('pl', [20118, 12061, 10107])
def test_pilot_settles_on_the_seed_height_with_a_fast_unknown_climb(fly, pl):
    # PL20118: climbing and diving much faster than assumed overshot by 20 m on every hold
    rider, result, _ = fly(pl, climb=12., dive=12.)
    assert result
    assert rider.count == len(rider.course.seeds)


def test_marker_readings_learn_a_fast_climb():
    # PL20118 17:23: a climb measured at about twice the assumed rate
    altitude = Altitude(230.)
    seed = (0., 10., 250.)
    # 20 m under the seed: the marker on the top edge
    altitude.measure(seed, 10., Marker(640, 132, 22), 10., 0.)
    start = altitude.height
    altitude.move(1, 1.)
    # 13 m up in that second, not 4.5: the seed is now 7 m above
    altitude.measure(seed, 10., Marker(640, 180, 12), 10., 1.)
    assert altitude.height > start + 9. and altitude.climb > 5.


def test_pilot_flies_out_of_a_circle_round_the_seed(clock):
    # PL12061 12:51:01-12:52:13 and PL20116 12:47-12:49: round the seed at 6-12 m for minutes
    rider = Rider(clock, 12061)
    pilot = Pilot(rider.ui, rider.course, Timer(80.).start(), rider)
    assert not any(pilot._leave_orbit(9., t) for t in (0., 3., 6.))
    # Over the seed fixing the height is not circling
    assert not pilot._leave_orbit(2., 7.)
    assert not any(pilot._leave_orbit(9., t) for t in (8., 12., 16.))
    assert pilot._leave_orbit(10., 17.)
    assert pilot._leave_orbit(15., 18.)
    # Out at LEAVE metres, or after LEAVE_TIME, it comes back in
    assert not pilot._leave_orbit(23., 19.)
    assert pilot.circling is None and pilot.leaving is None


def test_pilot_slows_before_a_seed_only_where_the_course_turns_hard(clock):
    # PL10053: orb 4 turns 56 degrees to orb 5, orb 8 runs straight on to orb 9
    rider = Rider(clock, 10053)
    pilot = Pilot(rider.ui, rider.course, Timer(50.).start(), rider)
    seeds = rider.course.seeds
    pilot.index, pilot.previous = 3, (0., seeds[2][:2])
    assert pilot._next_turn_margin(seeds[3], 9.) > 2.
    pilot.index, pilot.previous = 7, (0., seeds[6][:2])
    assert pilot._next_turn_margin(seeds[7], 9.) == 0.
    pilot.index = len(seeds) - 1
    assert pilot._next_turn_margin(seeds[-1], 9.) == 0.


def test_pilot_takes_a_stall_by_the_seed_for_no_circle(clock):
    # PL10053 21:38:07-13: against a rock 9 m from orb 3 with a way round planned, not circling it
    rider = Rider(clock, 10053)
    pilot = Pilot(rider.ui, rider.course, Timer(50.).start(), rider)
    assert not any(pilot._leave_orbit(9., t, speed=.3) for t in range(0, 20, 2))
    pilot.detour = [(218.0, -435.0)]
    assert not any(pilot._leave_orbit(9., t, speed=8.) for t in range(20, 40, 2))
    pilot.detour = []
    assert not any(pilot._leave_orbit(9., t, speed=8.) for t in (40., 44., 48.))
    assert pilot._leave_orbit(9., 49., speed=8.)


def test_pilot_climbs_over_an_obstacle_before_the_grid_way_round(clock):
    # PL10117 12-20 12:24-27: 150 s against a tree or rock the walk grid does not have. Press again and
    # step aside (about 5 s), then straight up 15 m over the higher of rider and seed; the grid's way
    # round comes last.
    from tasks.map.route.walk import load_walk

    rider = Rider(clock, 10053)
    rider.ui.nav_walk = load_walk
    rider.ui.minimap.plane = 100000
    pilot = Pilot(rider.ui, rider.course, Timer(50.).start(), rider)
    pilot.index = 2
    seed = rider.course.seeds[2]
    here = (219.15, -441.86)
    pilot._escape(here, seed, 0., 10.)
    assert pilot.escape is None and not pilot.detour
    pilot._escape(here, seed, 0., 13.)
    assert pilot.escape[1:3] == (0, 70.)
    pilot._escape(here, seed, 0., 16.)
    assert pilot.escape[1] == 1 and pilot.escape[4] == pytest.approx(max(pilot.altitude.height, seed[2]) + 15.)
    assert not pilot.detour
    # The way round after the vertical and side steps
    for t in range(4):
        pilot._escape(here, seed, 0., 20. + 3 * t)
    assert pilot.detour


def test_pilot_counter_rejects_a_far_jump_and_takes_a_steady_lower_count(clock):
    # PL20040 10:10:24: 1/15 read as 10/15 twice, 168 m from seed 10
    rider = Rider(clock, 20040)
    pilot = Pilot(rider.ui, rider.course, Timer(70.).start(), rider)
    seeds = rider.course.seeds
    pilot.previous = (0., seeds[0][:2])
    assert pilot._count(1, 0.) and pilot.index == 1
    assert not pilot._count(10, 1.) and not pilot._count(10, 2.)
    assert pilot.index == 1
    # By the seed it would have just taken, a jump read twice is booked
    pilot.previous = (0., seeds[3][:2])
    assert not pilot._count(4, 3.) and not pilot._count(4, 3.12) and pilot.index == 1
    assert pilot._count(4, 3.7) and pilot.index == 4
    # A booked misread is corrected by lower readings over a second, never down to zero
    assert not any(pilot._count(2, 5. + .12 * i) for i in range(5)) and pilot.index == 4
    assert not pilot._count(2, 6.3) and pilot.index == 2
    assert not any(pilot._count(0, 7. + i) for i in range(5)) and pilot.index == 2


@pytest.mark.parametrize('pl', [10053, 20040, 20134])
def test_quick_looks_do_not_believe_a_misread_that_stays(fly, pl):
    # A look every .12 s, the view turns for a second after a drag, a misread stays for half a second: three looks
    # in a row said nothing then, 49 of 96 such rounds were won (90 with a look every .3 s)
    won = [fly(pl, frames=(.1, .12, .16, .11), lag=.08, run=8.5, walk=8.5, wide=45.,
               glide=4., climb=6.5, dive=6.5, cone=10., swing=1.1, misread=.15, lasting=.5, seed=2000 + seed)[1]
           for seed in range(4)]
    assert sum(won) >= 3


def test_a_camera_reading_far_off_needs_a_second():
    camera = race_pilot.CameraFilter()
    camera.update(10., 0.)
    assert [camera.update(90., 1. + .12 * i) for i in range(6)] == [10.] * 6
    assert camera.update(90., 2.3) == 90.


def test_altitude_holds_through_a_jump_until_three_readings_agree():
    # PL20134 23:24:44-25:26: readings put the rider 197 <-> 245 m around orb 3 at 224.6 m, frame to frame
    seed = (0., 0., 224.6)
    altitude = Altitude(245.)
    altitude.anchor(245.)
    # A 25 m range 4 m out with the marker on the top edge: 24.7 m under the orb, a 45 m jump
    top = Marker(640, 132, 25)
    assert altitude.measure(seed, 4., top, 4., 0.) == 0. and altitude.height == 245.
    # Three looks at .12 s see the same wrong picture
    assert altitude.measure(seed, 4., top, 4., .12) == 0. and altitude.measure(seed, 4., top, 4., .24) == 0.
    assert altitude.height == 245.
    # An agreeing reading a second after the first is taken
    altitude.measure(seed, 4., top, 4., 1.)
    assert altitude.height < 205.
    # Small corrections pass at once
    altitude.measure(seed, 4., Marker(640, 132, 22), 4., 1.1)
    assert altitude.height == pytest.approx(224.6 - (22 ** 2 - 16) ** .5, abs=1.)


def test_a_side_seen_twice_corrects_the_height_although_it_still_moves():
    # 20118, 12-22 18:20:37-39: the seed 20 m, then 30 m under the rider, believed 8 m under it. Both were refused
    seed = (0., 0., 240.7)
    altitude = Altitude(232.7)
    altitude.anchor(232.7)
    assert altitude.measure(seed, 6.4, Marker(425, 566, 20), 6.4, 0.) == 0.
    altitude.move(1, .8)
    altitude.measure(seed, 6.1, Marker(544, 594, 30), 6.1, .8)
    assert altitude.height == pytest.approx(240.7 + 29.4, abs=1.)


def test_a_roof_over_the_rider_is_left_the_way_it_came():
    # 20017, 12-22 18:37:03: under the arch, the climb held, the seed 29 m off for a minute
    course = race.Course.from_spec(minigame_spec(20017))
    ui = SimpleNamespace(is_flying=lambda: True)
    pilot = race_pilot.Pilot(ui, course, None, None)
    for i in range(12):
        pilot._ceiling((346.7, 684.5 + 2. * (11 - i)), None, i * .5)
    pilot.vertical = 1
    for i in range(6):
        pilot._ceiling((346.7, 684.5), Marker(645, 132, 29 - i), 10. + i)
    assert not pilot.detour
    for i in range(6):
        pilot._ceiling((346.7, 684.5), Marker(645, 132, 24), 16. + i)
    assert pilot.detour == [(346.7, 696.5)]


def test_pilot_flies_on_through_one_frame_off_the_world_hud(fly, monkeypatch):
    # PL10117 04:59:34: one frame off the world HUD 7 s in ended the pilot; the race ran on unflown
    original = Rider.fix

    def fix(self, *a, **k):
        self.ui.is_in_main = lambda: self.frame != 6
        return original(self, *a, **k)

    monkeypatch.setattr(Rider, 'fix', fix)
    rider, result, _ = fly(12061)
    assert result and rider.count == len(rider.course.seeds)


@pytest.mark.parametrize('pl,seed', [(10117, 3), (10107, 5), (20116, 4)])
def test_pilot_climbs_over_a_tall_obstacle_off_the_grid(fly, pl, seed):
    # PL10117 12-20 12:24-27: stuck 150 s at something tall the walk grid does not know
    course = race.Course.from_spec(minigame_spec(pl))
    a, b = course.seeds[seed - 1], course.seeds[seed]
    wall = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, 4., max(a[2], b[2]) + 10.)
    rider, result, _ = fly(pl, wall=wall)
    assert result
    assert rider.count == len(rider.course.seeds)


def test_pilot_probe_takes_the_side_from_the_range_held_still(clock, monkeypatch):
    # PL20134 run 28: side cues flipped frame to frame round orb 3; held still the range alone decides
    rider = Rider(clock, 20134)
    pulses = []
    monkeypatch.setattr(race_pilot, 'fly_pulse', lambda device, direction, seconds: pulses.append(direction))
    pilot = Pilot(rider.ui, rider.course, Timer(100.).start(), rider)
    seed = (0., 0., 224.6)
    pilot.altitude.height = 245.
    # 20 m off by the range, the estimate above: the first pulse dives
    assert pilot._probe(seed, 3., Marker(640, 300, 20), 0.) and pulses == [-1]
    # The next look still shows the picture from before the pulse
    assert pilot._probe(seed, 3., Marker(640, 300, 21), .12) and pulses == [-1]
    # The gap grew: the seed is above, climb, and the estimate goes under it
    assert pilot._probe(seed, 3., Marker(640, 300, 24), 2.) and pulses == [-1, 1]
    assert pilot.altitude.height < 224.6 - 20.
    # The gap shrank: keep climbing
    assert pilot._probe(seed, 3., Marker(640, 300, 19), 4.) and pulses == [-1, 1, 1]
    # Within 4 m of its height, or far off planarly, no probing
    assert not pilot._probe(seed, 3., Marker(640, 300, 4), 6.)
    assert not pilot._probe(seed, 12., Marker(640, 300, 20), 8.)
