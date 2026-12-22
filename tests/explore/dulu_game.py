"""嘟噜回巢 as the client plays it, for the real HerdRound: its behaviour trees for the Dulu, and eyes and hands with the
errors measured on our recorded rounds.

A Dulu (bevtree_puzzle_herd_dulu, .._escape, .._idle): with the player within 8 m it stops for 0.35 s, then every 0.3 s
takes a point 3-5 m away in a cone straight away from him and runs there at 5 m/s. Out of his reach it stops, and 5 s
later strolls back to within 2 m of its first place at 2 m/s.
"""
import math
import random
from dataclasses import dataclass
from types import SimpleNamespace

import numpy as np

from tasks.explore.minigames import dulu, dulu_herd, escort
from tasks.explore.minigames.dulu_field import Ground
from tasks.explore.minigames.dulu_herd import HerdRound, Marker, prepare
from tasks.explore.minigames.dulu_pens import PENS
from tasks.map.control.waypoint import GotoController
from tasks.map.resource.resource import angle_diff

TICK = .05


@dataclass
class Errors:
    """Measured on 1275 frames of seven rounds, 12-21 and 12-22."""
    # Share of the markers that drop out, on screen and at the rim, and how likely the next look misses it too (42
    # dropouts: 25 of one look, 10 of two, 7 of three)
    unseen: float = .06
    unseen_rim: float = .06
    again: float = .4
    # A digit misread (2 of 1800, taken higher), a marker where none is
    digit: float = .005
    ghost: float = .02
    # The cone: spread in degrees, share of the reads that are far off
    cone: float = 1.5
    flip: float = .09
    # Metres of a place, share of the looks without one
    place: float = .15
    lost: float = .01
    # Seconds between two looks, share of the looks that take longer, and how long those take
    period: float = .6
    slow: float = .08
    pause: float = 1.4
    # Seconds from a look to the character's answer
    hand: float = .35
    # A drag turns the camera by more than was asked, two of 16 by much less, and takes this long to arrive
    turn: float = 1.46
    turn_spread: float = .09
    turn_weak: float = .12
    turn_seconds: float = 1.1


def parts(spec):
    return (spec.object_world_pos(spec.objects_by_tag('trigger')[0]),
            [spec.object_world_pos(o) for o in spec.objects_by_tag('qibo')])


class Bird:
    def __init__(self, place):
        self.place = self.home = place
        self.way = None
        self.goal = self.stroll = None
        self.pick = self.quiet = self.wait = 0.
        self.notice = -9.
        self.unread = False

    def step(self, player, move, ground, cone, now, rng):
        if math.dist(player, self.place) >= 8.:
            self.goal = None
            if now - self.quiet > 5.:
                if self.stroll is None or math.dist(self.place, self.stroll) < .3 or rng.random() < .003:
                    a, r = rng.uniform(0, 2 * math.pi), 2 * rng.random()
                    self.stroll = self.home[0] + r * math.cos(a), self.home[1] + r * math.sin(a)
                if self.way is not None and math.dist(self.place, self.home) > 3.:
                    # Its agent finds the way round fences
                    self.go(ground.down(self.way, self.place, 2.)[0], 2., move)
                else:
                    self.go(self.stroll, 2., move)
            return
        self.quiet, self.stroll = now, None
        if now - self.notice > 5. and self.goal is None:
            self.notice, self.wait = now, now + .35
        if now < self.wait:
            return
        if self.goal is None or now >= self.pick:
            self.pick = now + .3
            away = math.atan2(self.place[0] - player[0], self.place[1] - player[1])
            for _ in range(8):
                h, r = away + math.radians(rng.uniform(-cone / 2, cone / 2)), rng.uniform(3., 5.)
                self.goal = self.place[0] + r * math.sin(h), self.place[1] + r * math.cos(h)
                if ground.is_free([self.goal])[0]:
                    break
        self.go(self.goal, 5., move)

    def go(self, to, speed, move):
        far = math.dist(self.place, to)
        if far > .05:
            heading = math.atan2(to[0] - self.place[0], to[1] - self.place[1])
            self.place = move(self.place, heading, min(speed * TICK, far))


class Game:
    """What HerdRound needs of the UI, over a model of the round."""

    def __init__(self, spec, seed, monkeypatch, errors=None, mesh=None, driver=None):
        self.spec, self.rng, self.errors = spec, random.Random(seed), errors or Errors()
        self.pen, animals = parts(spec)
        self.cone, self.radius, rails = PENS[spec.id]
        self.mesh = mesh
        self.ground = Ground(self.pen, rails, mesh)
        self.birds = [Bird(tuple(a[:2])) for a in animals]
        for bird in self.birds:
            x, z = self.ground.x + self.pen[0] - bird.home[0], self.ground.z + self.pen[1] - bird.home[1]
            bird.way = self.ground.spread(np.where(np.hypot(x, z) < 2., 0., np.inf))
        self.total = len(self.birds)
        self.here = self.ground.nearest(tuple(spec.object_world_pos(spec.objects_by_tag('npc')[0])[:2]))
        self.now, self.duration = 0., float(spec.parsed_params()['gameDuration'])
        self.driver = driver or prepare(self, spec, self.pen, animals)
        # (from, degrees, start) of the last turn of the camera
        self.turning = self.rng.uniform(0, 360), 0., -9.
        self.stick, self.orders, self.facing = None, [], None
        self.map_camera = None
        self.trace = []
        self.device = SimpleNamespace(image=None)
        self.minimap = SimpleNamespace(update=self.fix, position=None)
        self.joystick = SimpleNamespace(camera=None, steer=self.steer, release=lambda: self.order(None),
                                        camera_turn=self.camera_turn)
        game = self

        class Clock:
            def __init__(self, limit, count=0):
                self.limit, self.started = limit, None

            def start(self):
                self.started = game.now
                return self

            reset = start

            def reached(self):
                return self.started is None or game.now - self.started >= self.limit

        monkeypatch.setattr(dulu_herd, 'Timer', Clock)
        monkeypatch.setattr(dulu_herd, 'time', SimpleNamespace(monotonic=lambda: game.now))
        monkeypatch.setattr(dulu_herd, 'read_markers', lambda image: self.markers())
        monkeypatch.setattr(dulu, 'escort_hud', lambda ui: self.left > 0 and bool(self.birds))
        monkeypatch.setattr(escort, '_herd_count', lambda ui, total: total - len(self.birds))
        monkeypatch.setattr(dulu_herd, 'OCR_HERD_CLOCK', SimpleNamespace(
            ocr_single_line=lambda image: f'{int(self.left) // 60:02d}:{int(self.left) % 60:02d}:00'))

    # ---- the world ----
    @property
    def left(self):
        return max(0., self.duration - self.now)

    @property
    def view(self):
        start, degrees, since = self.turning
        return (start + degrees * min(1., max(0., (self.now - since) / self.errors.turn_seconds))) % 360

    def move(self, place, heading, metres):
        for a in (0., .5, -.5, 1., -1., 1.4, -1.4):
            length = metres * max(math.cos(a), .2)
            to = place[0] + math.sin(heading + a) * length, place[1] + math.cos(heading + a) * length
            if self.free(to):
                return to
        return place

    def free(self, place):
        return bool(self.ground.is_free([place])[0])

    def run(self, seconds):
        """The world goes on for some seconds."""
        for _ in range(round(seconds / TICK)):
            self.now += TICK
            while self.orders and self.orders[0][0] <= self.now:
                self.stick = self.orders.pop(0)[1]
            if self.stick is not None:
                # Seen from the camera: she turns with it
                heading = (self.stick + self.view + GotoController.CONE_OFFSET) % 360
                self.facing = heading
                self.here = self.move(self.here, math.radians(heading), 4.25 * TICK)
            for bird in self.birds:
                bird.step(self.here, self.move, self.ground, self.cone, self.now, self.rng)
            self.birds = [b for b in self.birds if math.dist(b.place, self.pen[:2]) > self.radius]

    # ---- hands ----
    def steer(self, heading, run=False):
        self.order(heading - self.joystick.camera)

    def order(self, stick):
        self.orders.append((self.now + max(.1, self.rng.gauss(self.errors.hand, .08)), stick))

    def camera_turn(self, degrees):
        e, rng = self.errors, self.rng
        ratio = rng.gauss(e.turn, e.turn_spread) * (.6 if rng.random() < e.turn_weak else 1.)
        self.turning = self.view, degrees * ratio, self.now + .2
        self.run(.25)

    # ---- eyes ----
    def loop(self, **kwargs):
        while self.now < self.duration + 20.:
            e = self.errors
            self.run(e.pause if self.rng.random() < e.slow else max(.3, self.rng.gauss(e.period, .12)))
            yield

    def appear(self, *args):
        return False

    def is_in_main(self):
        return True

    def _has_nav_context(self):
        return self.mesh is not None

    def nav_walk(self, plane):
        return SimpleNamespace(mesh=self.mesh)

    def fix(self, *args, **kwargs):
        e, rng = self.errors, self.rng
        cone = self.view + (rng.uniform(40, 320) if rng.random() < e.flip else rng.gauss(0, e.cone))
        place = None if rng.random() < e.lost else tuple(v + rng.gauss(0, e.place) for v in self.here)
        return SimpleNamespace(position=place, camera=cone % 360, similarity=.97, local=True, rotation=self.facing)

    def markers(self):
        read, e, rng = [], self.errors, self.rng
        for bird in self.birds:
            r = math.dist(self.here, bird.place)
            rel = math.radians(math.degrees(math.atan2(bird.place[0] - self.here[0], bird.place[1] - self.here[1]))
                               - self.view + 4)
            ahead, side = r * math.cos(rel) + 5.25, r * math.sin(rel)
            shown = ahead > .5 and abs(side / ahead * 600) < 405
            bird.unread = rng.random() < (e.again if bird.unread else e.unseen if shown else e.unseen_rim)
            if bird.unread:
                continue
            metres = max(1, round(r))
            if rng.random() < e.digit:
                metres = rng.choice([metres % 10 or 1, metres + 10, abs(metres - rng.randint(2, 6)) or 1])
            if shown:
                read.append(Marker(640 + side / ahead * 600 + rng.gauss(0, 6), 360, metres))
            else:
                read.append(Marker(1055 if side > 0 else 225, 360, metres, 'right' if side > 0 else 'left'))
        if rng.random() < e.ghost:
            read.append(Marker(rng.uniform(300, 980), 300, rng.randint(1, 40)))
        return read

    def play(self):
        self.round = HerdRound(self, self.spec, self.pen, parts(self.spec)[1], self.duration, self.driver)
        return self.round.play()
