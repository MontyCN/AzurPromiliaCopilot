"""
The goto decision on a simulated character: a point that moves along `joystick angle + camera` at walk or run
speed after a short acceleration, observed at about 3 frames per second with noise and latency.
"""
from dataclasses import replace

import numpy as np
import pytest

from tasks.map.control.control import MountMotion
from tasks.map.control.waypoint import (
    Command, DeadReckoning, FlyRideMotion, GotoController, MotionModel, Waypoint, ensure_waypoints)
from tasks.map.resource.resource import angle_diff, distance


class Wall:
    def __init__(self, a, b, jumpable):
        self.a = np.array(a, float)
        self.b = np.array(b, float)
        self.jumpable = jumpable

    def crosses(self, p, q):
        def ccw(a, b, c):
            return (c[1] - a[1]) * (b[0] - a[0]) > (b[1] - a[1]) * (c[0] - a[0])
        a, b = self.a, self.b
        return ccw(p, a, b) != ccw(q, a, b) and ccw(p, q, a) != ccw(p, q, b)


class Character:
    # First order response: coasting ACCEL * speed after the release, 1.5 m running, as measured
    ACCEL = 0.35
    # At full speed much sooner than she stands: timed runs of .34 to .66 s went 1.1 m further than the seconds alone
    # (12-23 in 弗利斯城)
    ACCEL_UP = 0.09
    # Measured: walking starts about 0.35 s after the push, running 0.15 s
    START_WALK = 0.35
    START_RUN = 0.15

    def __init__(self, position, camera, walls=(), motion=MotionModel, ignore_touches=0, ignore_releases=0):
        self.p = np.array(position, float)
        self.camera = camera
        self.walls = list(walls)
        self.motion = motion
        self.speed = 0.
        self.direction = 0.
        self.down = False
        self.down_time = 0.
        self.screen = 0.
        self.run = False
        self.jump_until = -1.
        self.time = 0.
        # The game ignores the first touches after idling
        self.ignore_touches = ignore_touches
        self.ignored = False
        # A mount that runs on after the first releases
        self.ignore_releases = ignore_releases

    def apply(self, command: Command):
        if command.action in ('steer', 'jump'):
            if not self.down:
                self.down_time = self.time
                self.ignored = self.ignore_touches > 0
                self.ignore_touches -= 1
            self.down = True
            self.screen = (command.bearing - command.camera) % 360
            self.run = command.run
            if command.action == 'jump':
                self.jump_until = self.time + 0.6
        elif command.action == 'release' and self.ignore_releases > 0:
            self.ignore_releases -= 1
        elif command.action == 'release' or command.is_end:
            self.down = False

    def advance(self, seconds):
        steps = max(int(seconds / 0.01), 1)
        dt = seconds / steps
        for _ in range(steps):
            self.time += dt
            start = self.START_RUN if self.run else self.START_WALK
            if self.down and not self.ignored and self.time - self.down_time >= start:
                target = self.motion.RUN_SPEED if self.run else self.motion.WALK_SPEED
                self.direction = (self.screen + self.camera) % 360
            else:
                target = 0.
            # First order response, coasting distance about speed * ACCEL
            self.speed += (target - self.speed) * min(dt / (self.ACCEL_UP if target > self.speed else self.ACCEL), 1.)
            rad = np.radians(self.direction)
            q = self.p + self.speed * dt * np.array([np.sin(rad), np.cos(rad)])
            if any(w.crosses(self.p, q) and not (w.jumpable and self.time < self.jump_until) for w in self.walls):
                self.speed = 0.
                continue
            self.p = q


def simulate(controller, character, seconds=40., interval=0.33, age=0.15, noise=0.15, blackout=None, seed=0,
             cone=None, reckon=False):
    """
    Args:
        cone: callable(t, character, rng) -> the view cone the minimap reads, None if not readable
        reckon: In the blackout, go on by dead reckoning as MapControl does in the fog

    Returns:
        tuple[str, list]: Final action, log of (time, position, command)
    """
    rng = np.random.default_rng(seed)
    t = 0.
    log = []
    dead = None
    while t < seconds:
        position = tuple(character.p + rng.normal(0, noise, 2))
        if blackout is not None and blackout[0] <= t < blackout[1]:
            position = None
            if reckon:
                if dead is None:
                    dead = DeadReckoning(controller.last_position, controller.last_time)
                position = dead.update(controller, t)
        else:
            dead = None
        if cone is not None:
            controller.camera_hint(cone(t, character, rng), t)
        command = controller.step(position, t, age=age)
        log.append((t, tuple(character.p), command))
        # The command takes effect after the processing time
        character.advance(age)
        if command.action == 'push':
            character.apply(replace(command, action='steer'))
            character.advance(command.seconds)
            character.apply(replace(command, action='release'))
            t += command.seconds
        else:
            character.apply(command)
        if command.is_end:
            return command.action, log
        gap = interval * rng.uniform(0.8, 1.2)
        character.advance(gap - age)
        t += gap
    return 'running', log


class TestGoto:
    def test_arrive_with_unknown_camera(self):
        waypoint = Waypoint((30., 20.))
        character = Character((0., 0.), camera=73.)
        action, log = simulate(GotoController(waypoint), character)
        assert action == 'arrive'
        assert distance(character.p, waypoint.position) <= waypoint.endpoint_threshold + 0.3
        assert log[-1][0] < 20

    def test_learns_camera(self):
        controller = GotoController(Waypoint((-40., 10.)))
        character = Character((0., 0.), camera=200.)
        action, _ = simulate(controller, character)
        assert action == 'arrive'
        assert abs((controller.camera - 200. + 180) % 360 - 180) < 15

    def test_camera_hint(self):
        controller = GotoController(Waypoint((12., -25.)))
        controller.camera_hint(130.)
        character = Character((0., 0.), camera=120.)
        action, log = simulate(controller, character)
        assert action == 'arrive'
        assert distance(character.p, (12., -25.)) <= 1.8

    def test_camera_turned_by_the_landing(self):
        # 12-22 20:25: 319 of the flight, the cone read 102 and she ran 15 m the wrong way
        controller = GotoController(Waypoint((12., -25.)), camera=319.)
        controller.camera_hint(102.)
        assert controller.camera == 319.
        controller.camera_hint(102., direct=True)
        assert controller.camera == (102. + GotoController.CONE_OFFSET) % 360

    def test_slow_frames(self):
        waypoint = Waypoint((25., 25.))
        character = Character((0., 0.), camera=0.)
        action, _ = simulate(GotoController(waypoint), character, interval=0.5, age=0.25)
        assert action == 'arrive'
        assert distance(character.p, waypoint.position) <= waypoint.endpoint_threshold + 0.3

    def test_deadman_release(self):
        controller = GotoController(Waypoint((60., 0.)))
        character = Character((0., 0.), camera=0.)
        _, log = simulate(controller, character, seconds=4.5, blackout=(2., 10.))
        released = [t for t, _, c in log if c.action == 'release' and t >= 2.]
        assert released and released[0] <= 2. + controller.DEADMAN + 0.5
        assert not character.down

    def test_lost(self):
        controller = GotoController(Waypoint((60., 0.)))
        character = Character((0., 0.), camera=0.)
        action, _ = simulate(controller, character, seconds=20., blackout=(1., 30.))
        assert action == 'lost'

    def test_discontinuity(self):
        controller = GotoController(Waypoint((40., 0.)))
        assert controller.step((0., 0.), 0.).action == 'steer'
        assert controller.step((0.5, 0.), 0.3).action == 'steer'
        assert controller.step((30., 25.), 0.6).action == 'release'
        assert controller.step((30.4, 25.), 0.9).action == 'steer'

    def test_global_fix_is_discontinuity(self):
        controller = GotoController(Waypoint((40., 0.)))
        controller.step((0., 0.), 0.)
        assert controller.step((0.6, 0.), 0.3, local=False).action == 'release'

    def test_stuck_wall(self):
        wall = Wall((10., -50.), (10., 50.), jumpable=False)
        controller = GotoController(Waypoint((30., 0.)))
        character = Character((0., 0.), camera=0., walls=[wall])
        action, log = simulate(controller, character)
        assert action == 'stuck'
        assert sum(c.action == 'jump' for _, _, c in log) == GotoController.JUMP_MAX
        assert character.p[0] < 10.

    def test_blocked_close_enough(self):
        # A gatherable on a bush: blocked 3 m before it is an arrival when the waypoint allows it
        wall = Wall((27., -50.), (27., 50.), jumpable=False)
        waypoint = Waypoint((30., 0.), blocked_threshold=4.)
        character = Character((0., 0.), camera=0., walls=[wall])
        action, log = simulate(GotoController(waypoint), character)
        assert action == 'arrive'
        assert not any(c.action == 'jump' for _, _, c in log)
        assert 3. <= distance(character.p, waypoint.position) <= 4.

    def test_jump_over_low_wall(self):
        wall = Wall((10., -50.), (10., 50.), jumpable=True)
        waypoint = Waypoint((30., 0.))
        character = Character((0., 0.), camera=0., walls=[wall])
        action, log = simulate(GotoController(waypoint), character)
        assert action == 'arrive'
        assert 1 <= sum(c.action == 'jump' for _, _, c in log) <= GotoController.JUMP_MAX

    def test_waypoint_passes_through(self):
        controller = GotoController(Waypoint((5., 0.)), end=False)
        character = Character((0., 0.), camera=0.)
        action, log = simulate(controller, character)
        assert action == 'arrive'
        assert all(c.action != 'release' for _, _, c in log)

    def test_ignored_touch(self):
        controller = GotoController(Waypoint((20., 5.)))
        character = Character((0., 0.), camera=30., ignore_touches=1)
        action, log = simulate(controller, character)
        assert action == 'arrive'
        assert controller.retouches == 1
        assert distance(character.p, (20., 5.)) <= 1.8

    @staticmethod
    def cone(t, character, rng):
        # The cone reads CONE_OFFSET off the camera, with noise, one reading in eight far off
        if rng.uniform() < 0.125:
            return float(rng.uniform(0, 360))
        return (character.camera - GotoController.CONE_OFFSET + rng.normal(0, 4)) % 360

    def test_cone_is_the_camera(self):
        controller = GotoController(Waypoint((-30., 25.)), camera=300.)
        character = Character((0., 0.), camera=140.)
        action, log = simulate(controller, character, cone=self.cone)
        assert action == 'arrive'
        assert distance(character.p, (-30., 25.)) <= 1.8
        assert abs(angle_diff(controller.camera, 140.)) < 8

    def test_cone_follows_a_turned_camera(self):
        # The game turns the camera on its own (after a jump on a mount): the cone follows within frames
        controller = GotoController(Waypoint((40., 30.)))
        character = Character((0., 0.), camera=40.)

        def cone(t, character, rng):
            if t > 2.:
                character.camera = 160.
            return self.cone(t, character, rng)

        action, log = simulate(controller, character, cone=cone)
        assert action == 'arrive'
        assert abs(angle_diff(controller.camera, 160.)) < 8

    def test_cone_misreads_in_a_row(self):
        # On water: readings off by 60-110 deg, 3 of 5, the camera stays
        controller = GotoController(Waypoint((50., 0.)))
        offset = GotoController.CONE_OFFSET
        for reading in (118, 118, 193, 118, 182, 230, 121, 124):
            controller.camera_hint(reading - offset)
        assert abs(angle_diff(controller.camera, 120.)) < 6

    def test_cone_flips_to_the_opposite_side(self):
        # 灰石遗迹 12-03 14:29: the cone read 300 and 120 by turns, 2-5 frames each; the free run tells the right one
        def cone(t, character, rng):
            flipped = int(t / 1.4) % 2 == 1
            return (character.camera - GotoController.CONE_OFFSET + (180. if flipped else 0.) + rng.normal(0, 3)) % 360

        controller = GotoController(Waypoint((-40., -30.)))
        character = Character((0., 0.), camera=300.)
        action, log = simulate(controller, character, cone=cone, seconds=30.)
        assert action == 'arrive'
        assert distance(character.p, (-40., -30.)) <= 1.8
        assert log[-1][0] < 20

    def test_cone_readings_of_the_canyon_walk(self):
        # The readings of the walk at 灰石遗迹 (12-03 14:29:20-31, one per frame, the camera 300 the whole time):
        # the walk keeps the camera through the runs of 120
        readings = [309, 307, 341, 310, 288, 324, 336, 295, 296, 299, 307, 120, 121, 122, 121, 120, 298, 295, 294,
                    295, 119, 119, 121, 119, 120, 294, 297, 295, 297, 296, 295, 122, 120]
        cameras = []

        def cone(t, character, rng):
            cameras.append(controller.camera)
            return readings[min(len(cameras) - 1, len(readings) - 1)]

        controller = GotoController(Waypoint((-30., -25.)))
        character = Character((0., 0.), camera=303.)
        action, log = simulate(controller, character, cone=cone, seconds=20.)
        assert action == 'arrive'
        assert all(abs(angle_diff(c, 300.)) < 30 for c in cameras[1:] if c is not None)

    def test_carried_by_a_river(self):
        # 残迹深涧 12-03 19:19: carried east by the water whatever the joystick does, the cone reading the camera
        # (0 deg) all the time: the camera stays with the cone, it does not swing with the run
        class River(Character):
            def advance(self, seconds):
                super().advance(seconds)
                self.p = self.p + np.array([8. * seconds, 0.])

        def cone(t, character, rng):
            return (character.camera - GotoController.CONE_OFFSET + rng.normal(0, 2)) % 360

        cameras = []
        controller = GotoController(Waypoint((-40., 5.)))
        character = River((0., 0.), camera=0.)

        def watch(t, character, rng):
            cameras.append(controller.camera)
            return cone(t, character, rng)

        simulate(controller, character, cone=watch, seconds=8.)
        assert all(abs(angle_diff(c, 0.)) < 15 for c in cameras[2:] if c is not None)

    def test_travel_corrects_a_flipped_camera(self):
        # The camera taken from a flipped reading: the first free run the other way puts it right
        controller = GotoController(Waypoint((50., 0.)), camera=270.)
        character = Character((0., 0.), camera=90.)
        action, log = simulate(controller, character, seconds=30.)
        assert action == 'arrive'
        assert abs(angle_diff(controller.camera, 90.)) < 15

    def test_slide_not_learnt_while_the_cone_reads(self):
        # Pushed east, the character slides north along a wall: with the cone readable the camera stays
        controller = GotoController(Waypoint((50., 0.)))
        t, position = 0., (0., 0.)
        for _ in range(12):
            controller.camera_hint(0. - GotoController.CONE_OFFSET)
            controller.step(position, t)
            t += 0.33
            position = (position[0], position[1] + 1.2)
        assert abs(angle_diff(controller.camera, 0.)) < 1

    def test_riding_does_not_jump(self):
        class Riding(MotionModel):
            JUMP = False

        wall = Wall((10., -50.), (10., 50.), jumpable=True)
        character = Character((0., 0.), camera=0., walls=[wall])
        action, log = simulate(GotoController(Waypoint((30., 0.)), motion=Riding), character)
        assert action == 'stuck'
        assert not any(c.action == 'jump' for _, _, c in log)

    def test_fog_dead_reckoning(self):
        # 4 s of fog half way: the walk goes on by the joystick and the speed it measured, then arrives on fixes
        waypoint = Waypoint((40., 10.))
        character = Character((0., 0.), camera=30.)
        action, log = simulate(GotoController(waypoint), character, blackout=(4., 8.), reckon=True)
        assert action == 'arrive'
        assert distance(character.p, waypoint.position) <= waypoint.endpoint_threshold + 0.3
        # It kept walking in the fog: no release in the blackout
        assert all(c.action != 'release' for t, _, c in log if 4.5 <= t < 8.)

    def test_fog_without_reckoning_stops(self):
        controller = GotoController(Waypoint((40., 10.)))
        character = Character((0., 0.), camera=30.)
        action, log = simulate(controller, character, blackout=(4., 30.))
        assert action == 'lost'

    def test_reckoning_drift(self):
        # Straight run, the fix lost: reckoned 15 m against the truth
        controller = GotoController(Waypoint((100., 0.)))
        character = Character((0., 0.), camera=0.)
        dead = None
        t = 0.
        while t < 9.:
            if t < 3.:
                command = controller.step(tuple(character.p), t)
            else:
                if dead is None:
                    dead = DeadReckoning(controller.last_position, controller.last_time)
                command = controller.step(dead.update(controller, t), t)
            character.advance(0.15)
            character.apply(command)
            character.advance(0.18)
            t += 0.33
        assert dead.metres > 15
        assert distance(dead.position, character.p) < 0.1 * dead.metres + 1.

    def test_runs_on_after_the_release(self):
        # A mount does not take the release: it runs past the target and on at 7.9 m/s, the walk steers it back
        class Riding(MotionModel):
            WALK_SPEED = 7.9
            RUN_SPEED = 7.9
            COAST_RUN = 2.
            COAST_WALK = 2.

        controller = GotoController(Waypoint((60., 0.)), motion=Riding)
        character = Character((0., 0.), camera=0., motion=Riding, ignore_releases=1)
        action, log = simulate(controller, character)
        assert action == 'arrive'
        assert distance(character.p, (60., 0.)) <= 3.
        released = [t for t, _, c in log if c.action == 'release']
        assert released and any(c.action == 'steer' for t, _, c in log if t > released[0])

    def test_already_there(self):
        controller = GotoController(Waypoint((1., 1.)))
        assert controller.step((1.2, 0.9), 0.).action == 'arrive'

    def test_blocked_near_endpoint_jumps_instead_of_steer_release_oscillation(self):
        # Blocked 1.75 m from endpoint (inside endpoint_threshold + COAST_WALK = 1.95 m):
        # standstill predictive stop must NOT loop steer -> release -> steer until timeout;
        # stall detection must fire, jump over a jumpable step, or return stuck/arrive promptly.
        wall = Wall((8.25, -20.), (8.25, 20.), jumpable=False)
        controller = GotoController(Waypoint((10., 0.), timeout=30.), camera=0.)
        character = Character((6., 0.), camera=0., walls=[wall])
        action, log = simulate(controller, character, seconds=15., noise=0.05)
        assert action == 'stuck'
        assert log[-1][0] < 10.
        assert sum(c.action == 'jump' for _, _, c in log) == GotoController.JUMP_MAX
        assert sum(c.action == 'release' for _, _, c in log) <= 3

    def test_blocked_near_endpoint_with_jumpable_step_arrives(self):
        wall = Wall((8.25, -20.), (8.25, 20.), jumpable=True)
        controller = GotoController(Waypoint((10., 0.), timeout=30.), camera=0.)
        character = Character((6., 0.), camera=0., walls=[wall])
        action, log = simulate(controller, character, seconds=15., noise=0.05)
        assert action == 'arrive'
        assert log[-1][0] < 10.
        assert sum(c.action == 'jump' for _, _, c in log) >= 1

    def test_decelerating_run_to_walk_keeps_camera_against_flipped_cliff_cone(self):
        # 迹影崖谷 400339 (12-07 17:31:29-38): walking at ~2.2-2.8 m/s moves ~0.6 m per 0.28 s frame (< 1.0 m),
        # while bright canyon sky behind the translucent minimap makes the cone read 180 deg opposite (~12 deg vs
        # true camera 207 deg) across both the final 5 m walk-in to the pad and the plateau walk to the cliff lip.
        def flipped_after_1s(t, character, rng):
            flipped = t >= 0.9
            return (character.camera - GotoController.CONE_OFFSET + (180. if flipped else 0.) + rng.normal(0, 3)) % 360

        pad_wp = Waypoint((-253.6, 306.4), threshold=1.5, speed='walk')
        c1 = GotoController(pad_wp, camera=207.)
        ch = Character((-252.5, 297.8), camera=207.)
        act1, _ = simulate(c1, ch, cone=flipped_after_1s, interval=0.28, noise=0.05, seconds=15.)
        assert act1 == 'arrive'
        assert abs(angle_diff(c1.camera, 207.)) < 25

        lip_wp = Waypoint((-258.4, 309.2), threshold=0.72, speed='walk')
        c2 = GotoController(lip_wp, camera=c1.camera)
        act2, _ = simulate(
            c2,
            ch,
            cone=lambda t, character, rng: (
                (character.camera - GotoController.CONE_OFFSET + 180. + rng.normal(0, 3)) % 360
            ),
            interval=0.28,
            noise=0.05,
            seconds=15.,
        )
        assert act2 == 'arrive'
        assert distance(ch.p, (-258.4, 309.2)) <= 1.0
        assert abs(angle_diff(c2.camera, 207.)) < 25


class Mount:
    """Rides on at 8 m/s and turns 70 deg/s at most, as in the logs of 12-22; standing it starts in any direction"""
    SPEED = 8.
    TURN_RATE = 70.

    def __init__(self, heading, turn_rate=TURN_RATE):
        self.p, self.heading, self.turn_rate = np.zeros(2), heading, turn_rate
        self.speed, self.steer = self.SPEED, heading

    def advance(self, seconds):
        for _ in range(max(int(seconds / 0.01), 1)):
            self.speed += ((self.SPEED if self.steer is not None else 0.) - self.speed) * 0.01 / 0.25
            if self.steer is not None:
                limit = (self.turn_rate if self.speed > 2.5 else 400.) * 0.01
                self.heading += min(max(angle_diff(self.steer, self.heading), -limit), limit)
            rad = np.radians(self.heading)
            self.p = self.p + self.speed * 0.01 * np.array([np.sin(rad), np.cos(rad)])


def ride(target, heading, interval, seed, threshold=None, age=0.25, motion=MountMotion):
    """
    Returns:
        str: How the walk of a running mount to a via point ends, one frame every `interval` seconds
    """
    rng = np.random.default_rng(seed)
    mount = Mount(heading, rng.uniform(55, 85))
    controller = GotoController(Waypoint(target, threshold=threshold), end=False, camera=0., motion=motion)
    t = 0.
    while t < 60:
        controller.camera_hint(3.)
        command = controller.step(tuple(mount.p + rng.normal(0, .15, 2)), t, age=age)
        if command.is_end:
            return command.action
        mount.advance(age)
        if command.action != 'wait':
            mount.steer = None if command.action == 'release' else (command.bearing - command.camera) % 360
        gap = max(interval * rng.uniform(.75, 1.35), age + .02)
        mount.advance(gap - age)
        t += gap
    return 'running'


@pytest.mark.parametrize('motion', [MountMotion, FlyRideMotion])
@pytest.mark.parametrize('interval', [0.13, 0.3, 0.6, 0.85, 1.1])
def test_a_mount_does_not_circle_a_via_point(interval, motion):
    # 12-22 13:01, 13:17 and 13:22: 7 m from the via point, round and round at 8 m/s until the time was up. With
    # these frames 9 of 40 ended like that at 1.1 s, and as many were given up in a turn at any frame time
    results = []
    for seed in range(40):
        rng = np.random.default_rng(1000 + seed)
        way, metres = rng.uniform(0, 2 * np.pi), rng.uniform(4, 22)
        results.append(ride((metres * np.sin(way), metres * np.cos(way)), rng.uniform(0, 360), interval, seed,
                            motion=motion))
    assert results.count('arrive') >= 38, results


def test_a_mount_at_a_wall_does_not_brake():
    # 弗利斯 12-24 11:27, looks of 0.13 s: the wall 3 m before the via point, fixes up to 0.8 m apart along it. Three
    # brakes "behind or inside the turning circle", then "circles", without a metre made
    controller = GotoController(Waypoint((810.1, 507.3)), end=False, camera=345., motion=MountMotion)
    for i in range(40):
        z = (506.3, 507.0, 507.8, 507.1)[i % 4]
        command = controller.step((807., z), i * .13, age=.08)
        if command.action in ('arrive', 'stuck'):
            break
    # Blocked this near to a via point is good enough
    assert command.action == 'arrive'
    assert controller.brakes == 0


def test_a_fast_mount_passes_a_via_point_between_two_frames():
    controller = GotoController(Waypoint((0., 10.)), end=False, camera=0., motion=MountMotion)
    assert controller.step((0., 0.), 0., age=.2).action == 'steer'
    # Seen 5 m before and 5 m after it, never within 3 m
    assert controller.step((0., 5.), 1.2, age=.2).action == 'steer'
    assert controller.step((0.5, 15.), 2.4, age=.2).action == 'arrive'
    # The end of a walk is where she stands, not where she came by
    controller = GotoController(Waypoint((0., 10.)), end=True, camera=0., motion=MountMotion)
    for t, z in ((0., 0.), (1.2, 5.), (2.4, 15.)):
        assert controller.step((0., z), t, age=.2).action != 'arrive'


def test_ensure_waypoints():
    assert len(ensure_waypoints((1., 2.))) == 1
    assert len(ensure_waypoints([(1., 2.), (3., 4.)])) == 2
    assert ensure_waypoints(Waypoint((1., 2.)).walk())[0].speed == 'walk'
    assert Waypoint((0., 0.)).set_threshold(4).get_threshold(True) == 4


class TestSlowLooks:
    """
    12-23 14:31 on a host at load 36-40: looks 1.6 s and 8 m apart, 27 m to an npc not made in 5.5 min
    """

    @staticmethod
    def cone(t, character, rng):
        return (character.camera - GotoController.CONE_OFFSET + rng.normal(0, 5)) % 360

    @pytest.mark.parametrize('interval, age', [(1.1, 0.5), (1.6, 0.8), (2.4, 1.2)])
    def test_arrives(self, interval, age):
        for seed in range(20):
            controller = GotoController(Waypoint((7.1, 26.), threshold=1.6), push=True)
            character = Character((0., 0.), camera=20. + 17 * seed)
            action, log = simulate(controller, character, seconds=90., interval=interval, age=age, seed=seed,
                                   cone=self.cone)
            assert action == 'arrive', seed
            assert distance(character.p, (7.1, 26.)) <= 2.5

    @pytest.mark.parametrize('threshold', [1.5, 5.])
    @pytest.mark.parametrize('interval', [0.8, 1.2, 1.6, 2.])
    def test_mounted(self, interval, threshold):
        # The way of a look is longer than the place is wide: she ran past it and back again
        for seed in range(10):
            controller = GotoController(Waypoint((25., 30.), threshold=threshold), push=True, motion=MountMotion,
                                        camera=17. * seed)
            character = Character((0., 0.), camera=17. * seed, motion=MountMotion)
            action, log = simulate(controller, character, interval=interval, age=0.6 * interval, seed=seed,
                                   cone=self.cone)
            assert action == 'arrive' and log[-1][0] < 30, seed
            ways = [distance(p, (25., 30.)) for _, p, _ in log]
            nearest = ways.index(min(ways))
            assert max(ways[nearest:]) - ways[nearest] < 3., seed

    @pytest.mark.parametrize('interval', [0.8, 1.2, 1.6])
    def test_mounted_at_a_wall(self, interval):
        # The finger goes down and up again before each look: a stall all the same
        for seed in range(10):
            controller = GotoController(Waypoint((0., 20.), threshold=1.6), push=True, motion=MountMotion)
            character = Character((0., 0.), camera=0., walls=[Wall((-50., 14.), (50., 14.), jumpable=False)],
                                  motion=MountMotion)
            action, log = simulate(controller, character, seconds=90., interval=interval, age=0.9 * interval,
                                   seed=seed, cone=self.cone)
            assert action == 'stuck' and log[-1][0] < 25, seed

    def test_a_turned_camera_is_no_stall(self):
        for seed in range(10):
            controller = GotoController(Waypoint((25., 30.), threshold=3.), push=True, camera=180.)
            action, _ = simulate(controller, Character((0., 0.), camera=0.), interval=1.4, age=0.8, seed=seed,
                                 cone=self.cone, seconds=60.)
            assert action == 'arrive', seed

    def test_a_fast_host_never_pushes(self):
        for seed in range(10):
            controller = GotoController(Waypoint((7.1, 26.)), push=True)
            action, log = simulate(controller, Character((0., 0.), camera=100.), interval=0.4, seed=seed,
                                   cone=self.cone)
            assert action == 'arrive'
            assert not [c for _, _, c in log if c.action == 'push']

    def test_only_for_a_caller_that_knows_it(self):
        controller = GotoController(Waypoint((7.1, 26.)))
        _, log = simulate(controller, Character((0., 0.), camera=100.), interval=2., age=1., cone=self.cone)
        assert not [c for _, _, c in log if c.action == 'push']

    def test_a_wall_ends_the_pushes(self):
        controller = GotoController(Waypoint((0., 12.)), push=True)
        character = Character((0., 0.), camera=0., walls=[Wall((-50., 6.), (50., 6.), jumpable=False)])
        action, log = simulate(controller, character, seconds=90., interval=1.6, age=0.8, cone=self.cone)
        assert action == 'stuck'
        assert 1 <= len([c for _, _, c in log if c.action == 'push']) <= 8

    def test_pace_goes_on_in_the_next_walk(self):
        first = GotoController(Waypoint((0., 60.)), push=True)
        for i in range(4):
            first.step((0., 5. * i), 2. * i)
        assert first.slow
        assert GotoController(Waypoint((0., 60.)), before=first).slow
        # A dialogue in between is no slow look
        paused = GotoController(Waypoint((0., 60.)))
        for t in (0., 0.3, 0.6, 30., 30.3):
            paused.step((0., 0.), t)
        assert not paused.slow

    def test_turned_view_is_believed_after_seconds(self):
        # 14:31:59: the cone read 188 for 5 s, the walk steered by 20 and ran the wrong way
        controller = GotoController(Waypoint((0., 50.)), camera=20.)
        for t in (0., 1.8, 3.8):
            assert abs(angle_diff(controller.camera, 20.)) < 1
            controller.camera_hint(188. - GotoController.CONE_OFFSET, t)
        assert abs(angle_diff(controller.camera, 188.)) < 1
        # The walk ends in between: the readings before count for the next one, unless they are old
        for pause, camera in ((1.8, 188.), (60., 20.)):
            first = GotoController(Waypoint((0., 50.)), camera=20.)
            first.camera_hint(188. - GotoController.CONE_OFFSET, 0.)
            first.camera_hint(188. - GotoController.CONE_OFFSET, 1.8)
            second = GotoController(Waypoint((0., 50.)), camera=20., before=first)
            second.camera_hint(188. - GotoController.CONE_OFFSET, 1.8 + pause)
            assert abs(angle_diff(second.camera, camera)) < 1

    def test_cone_and_travel_turn_the_camera_at_once(self):
        # Steered by 20 with the cone at 188, she comes back: the very look that shows it corrects the camera
        controller = GotoController(Waypoint((0., 50.)), camera=20.)
        controller.camera_hint(188. - GotoController.CONE_OFFSET, 0.)
        controller.step((0., 0.), 0.)
        controller.camera_hint(188. - GotoController.CONE_OFFSET, 1.5)
        controller.step((0., -2.), 1.5)
        controller.camera_hint(188. - GotoController.CONE_OFFSET, 3.)
        command = controller.step((0., -8.), 3.)
        assert abs(angle_diff(command.camera, 188.)) < 1

    def test_a_via_point_passed_between_two_looks_counts(self):
        controller = GotoController(Waypoint((0., 15.)), end=False, camera=0.)
        actions = [controller.step((0., z), 2. * i).action for i, z in enumerate((-16., -8., 0., 8., 24.))]
        assert actions[-1] == 'arrive'

    @pytest.mark.parametrize('interval', [0.6, 1.])
    def test_short_ways_from_standing(self, interval):
        # 12-23 16:59 in 弗利斯城: 3 of 10 ways of 1.5 to 3 m did not arrive, every push went 1.1 m too far
        for seed in range(30):
            rng = np.random.default_rng(seed)
            way, metres = rng.uniform(0, 2 * np.pi), rng.uniform(1.5, 3.)
            target = (metres * np.sin(way), metres * np.cos(way))
            controller = GotoController(Waypoint(target, threshold=.8), push=True)
            controller.interval, controller.gaps = interval, [interval, interval]
            character = Character((0., 0.), camera=20. + 17 * seed)
            action, log = simulate(controller, character, interval=interval, age=.3, noise=.08, seed=seed,
                                   cone=self.cone)
            assert action == 'arrive', seed
            assert distance(character.p, target) <= 1.2
            assert log[-1][0] < 9.

    def test_a_push_after_the_jump_knows_the_stick_is_down(self):
        controller = GotoController(Waypoint((0., 12.)), push=True, camera=0.)
        character = Character((0., 0.), camera=0., walls=[Wall((-50., 6.), (50., 6.), jumpable=False)])
        down = []
        step = controller.step

        def watched(*args, **kwargs):
            command = step(*args, **kwargs)
            down.append((command.action, controller.down))
            return command
        controller.step = watched
        simulate(controller, character, seconds=90., interval=1., age=.4, cone=self.cone)
        assert [d for action, d in down if action == 'jump'] == [True]
