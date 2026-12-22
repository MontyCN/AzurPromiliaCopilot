"""Which way to run next so that the Dulu ends in the pen, from the rules it flees by.

The rules are the client's behaviour trees bevtree_puzzle_herd_dulu and .._escape: while the player is nearer than 8 m a
Dulu picks a point 3-5 m away every 0.3 s, inside a cone straight away from him (`dulu_pens`: 30 to 90 degrees), and
runs there at 5 m/s. Out of his reach it stops at once and strolls round its first place again after 5 s.
It is faster than he is: it can't be caught, only sent. Where it goes depends on where he stands.
"""
import math

import numpy as np

from tasks.explore.minigames.dulu_field import CELL, HALF, SHIFTS

FLEE = 8.
SPEED = 5.
RUN_SPEED = 4.25
# Seconds a plan looks ahead, the first part with one heading, then straight at the Dulu
AHEAD = 1.6
FIRST = .8
STEP = .1
# Directions tried around the one at the Dulu, degrees
HEADINGS = np.arange(-80, 81, 10)
# The values: directions the player may stand in from the Dulu, how far off, metres of one push
SIDES = 24
STAND = 8.4
PUSH = 2.
# Walking round by one side, and where a wall stands in between: another way round has to be found
ROUND = 2 * math.pi * STAND / SIDES / RUN_SPEED
DETOUR = 30.
NEVER = 300.
# Seconds another side has to be better than the one she walks to
KEEP = 3.
# Metres from the best side that count as there: she runs 2 m between two looks
ARRIVED = 1.3
# Seconds another side has to be better to stop a push
GIVE_UP = 2.5
# A push that does not move the Dulu for some seconds: the side costs more for a while
HELD_SECONDS, HELD_METRES = 3., 1.
FAILED_FOR, FAILED_COST = 25., 15.
# Metres beside the best side she may really stand at, and what is lost at most by it
BESIDE, SPOILT = 1., 15.


class Drive:
    """
    The seconds it takes to bring a Dulu in, for every place of the Dulu and every side the player stands on. The
    player is always near `STAND` metres from the one he drives, so these two are the whole game: he pushes, or walks
    round to another side. Solved once per round by value iteration.

    Args:
        ground: Ground round the pen
        radius: Radius of the pen
        cone: Degrees of the cone a Dulu flees in
        far: Metres of way to the pen the values reach
    """

    def __init__(self, ground, radius, cone, far=60.):
        self.ground, self.radius, self.far = ground, radius, far
        third = math.radians(cone) / 3
        self.cone = (0., -third, third)
        self.solve()

    def solve(self):
        ground = self.ground
        self.way = ground.to_pen(self.radius)
        cells = np.flatnonzero(ground.free & (self.way < self.far))
        dulu = np.stack([ground.x.ravel()[cells], ground.z.ravel()[cells]], 1) + ground.centre
        index = np.full(ground.free.size, -1)
        index[cells] = np.arange(len(cells))
        inside = np.hypot(*(dulu - ground.centre).T) <= self.radius
        angle = np.arange(SIDES) * 2 * math.pi / SIDES
        # Where a push leads for (sides, cone, Dulu): the state on both sides of the new direction, and their shares
        to = np.zeros((2, SIDES, len(self.cone), len(cells)), np.int32)
        share = np.zeros((SIDES, len(self.cone), len(cells)), np.float32)
        there = np.zeros((SIDES, len(cells)), bool)
        # The way from each side to the next one
        passed = np.ones((SIDES, len(cells)), bool)
        own = np.arange(len(cells))
        for k, a in enumerate(angle):
            u = np.array([math.sin(a), math.cos(a)])
            player = dulu + STAND * u
            after = player - PUSH * u
            there[k] = np.all([ground.is_free(player - d * u) for d in (0., .4, .8, 1.2, 1.6, PUSH)], axis=0)
            for part in (.25, .5, .75):
                b = a + part * 2 * math.pi / SIDES
                passed[k] &= ground.is_free(dulu + STAND * np.array([math.sin(b), math.cos(b)]))
            for i, c in enumerate(self.cone):
                run = np.array([-math.sin(a + c), -math.cos(a + c)]) * PUSH / 4
                moved = dulu
                for _ in range(4):
                    moved = self._slide(moved, run[0], run[1])
                rel = after - moved
                side = np.arctan2(rel[:, 0], rel[:, 1]) / (2 * math.pi) * SIDES
                low = np.floor(side).astype(int)
                j, i2 = ground.cell(moved)
                cell = index[j * ground.n + i2]
                cell = np.where(cell < 0, own, cell)
                to[0, k, i] = low % SIDES * len(cells) + cell
                to[1, k, i] = (low + 1) % SIDES * len(cells) + cell
                share[k, i] = side - low
        value = np.full((SIDES, len(cells)), NEVER, np.float32)
        value[:, inside] = 0.
        up = np.where(passed & there & np.roll(there, -1, 0), ROUND, DETOUR * ROUND).astype(np.float32)
        down = np.roll(up, 1, 0)
        # Only the states that a push can still improve are looked at again
        open_ = np.flatnonzero(there.ravel() & np.tile(~inside, SIDES))
        near = [t.transpose(0, 2, 1).reshape(-1, len(self.cone))[open_] for t in to]
        part = share.transpose(0, 2, 1).reshape(-1, len(self.cone))[open_]
        for _ in range(200):
            flat = value.ravel()
            pushed = (np.take(flat, near[0]) * (1 - part) + np.take(flat, near[1]) * part).mean(-1) + PUSH / RUN_SPEED
            new = value.copy()
            new.ravel()[open_] = np.minimum(flat[open_], pushed)
            for _ in range(2):
                new = np.minimum(new, np.minimum(np.roll(new, 1, 0) + down, np.roll(new, -1, 0) + up))
            new[:, inside] = 0.
            done = np.abs(new - value).max() < .05
            value = new
            if done:
                break
        self.value = np.full((SIDES, ground.free.size), NEVER, np.float32)
        self.value[:, cells] = value
        self.value = self.value.reshape(SIDES, *ground.free.shape)
        for _ in range(3):
            grown = np.min([np.roll(self.value, shift, (1, 2)) for shift in SHIFTS], axis=0) + .5
            self.value = np.where(self.value >= NEVER, np.minimum(grown, NEVER), self.value)

    def _slide(self, points, dx, dz):
        """Move points, along a wall if one is in the way."""
        moved = points + np.stack(np.broadcast_arrays(dx, dz), -1)
        held = np.flatnonzero(~self.ground.is_free(moved))
        if not len(held):
            return moved
        dx, dz = (np.broadcast_to(v, len(points))[held] for v in (dx, dz))
        moved[held] = points[held]
        for a in (.6, -.6, 1.2, -1.2):
            c, s = math.cos(a), math.sin(a)
            to = points[held] + np.stack([dx * c + dz * s, dz * c - dx * s], 1) * max(c, .35)
            ok = self.ground.is_free(to)
            moved[held[ok]] = to[ok]
            held, dx, dz = held[~ok], dx[~ok], dz[~ok]
            if not len(held):
                break
        return moved

    def left(self, players, dulu):
        """Seconds still needed, for (n, 2) players and Dulu."""
        rel = players - dulu
        apart = np.hypot(rel[:, 0], rel[:, 1])
        side = np.arctan2(rel[:, 0], rel[:, 1]) / (2 * math.pi) * SIDES
        low = np.floor(side).astype(int)
        j, i = self.ground.cell(dulu)
        share = side - low
        return (self.value[low % SIDES, j, i] * (1 - share) + self.value[(low + 1) % SIDES, j, i] * share
                + np.abs(apart - STAND) / RUN_SPEED * np.where(apart < STAND, .5, 1.))

    def play(self, here, headings, dulu, seconds=AHEAD, first=FIRST):
        """
        Run with each heading, then straight at the Dulu.

        Returns:
            tuple: (n, 2) players, (n, 2) Dulu, (n,) seconds until it is in the pen, inf if it is not
        """
        n = len(headings)
        players = np.repeat(np.asarray(here, float)[None], n, 0)
        dulu = np.repeat(np.asarray(dulu, float)[None], n, 0)
        run = np.stack([np.sin(np.radians(headings)), np.cos(np.radians(headings))], 1)
        inside = np.full(n, np.inf)
        for i in range(round(seconds / STEP)):
            away = dulu - players
            r = np.maximum(np.hypot(away[:, 0], away[:, 1]), 1e-6)
            if i * STEP >= first:
                run = away / r[:, None]
            players = self._slide(players, *(run * RUN_SPEED * STEP).T)
            moved = self._slide(dulu, *(away / r[:, None] * SPEED * STEP).T)
            dulu = np.where((r < FLEE)[:, None], moved, dulu)
            there = np.hypot(*(dulu - self.ground.centre).T) <= self.radius
            inside = np.where(there & np.isinf(inside), (i + 1) * STEP, inside)
        return players, dulu, inside

    def flee(self, last, here, dulu, seconds):
        """Where a Dulu is after the player went from one place to another."""
        dulu = np.array([dulu], float)
        steps = max(1, round(seconds / STEP))
        for i in range(steps):
            share = (i + 1) / steps
            away = dulu - [[last[0] + (here[0] - last[0]) * share, last[1] + (here[1] - last[1]) * share]]
            r = max(float(np.hypot(*away[0])), 1e-6)
            if r < FLEE:
                dulu = self._slide(dulu, *(away / r * SPEED * seconds / steps).T)
        return tuple(map(float, dulu[0]))

    def heading(self, here, dulu):
        """
        The best direction to run while pushing.

        Returns:
            tuple: (degrees, seconds until the Dulu is in)
        """
        straight = math.degrees(math.atan2(dulu[0] - here[0], dulu[1] - here[1]))
        headings = straight + HEADINGS
        players, after, inside = self.play(here, headings, dulu)
        cost = np.where(np.isfinite(inside), inside, AHEAD + self.left(players, after)) + np.abs(HEADINGS) / 400.
        best = int(np.argmin(cost))
        return float(headings[best] % 360), float(cost[best])

    def stand(self, here, dulu, others=(), keep=None, failed=()):
        """
        Way of the player to the best side of a Dulu.

        Args:
            here: (x, z) of the player
            dulu: (x, z)
            others: (x, z) of the Dulu that better stay where they are
            keep: Place she is on the way to. A Dulu left alone strolls about, for that she does not turn back
            failed: Places a push from did not move it

        Returns:
            np.ndarray: (n, n) seconds times RUN_SPEED until the Dulu is in the pen, by walking from each cell to a
                side and pushing from there
        """
        ground = self.ground
        x, z = ground.x + ground.centre[0], ground.z + ground.centre[1]
        apart = np.hypot(x - dulu[0], z - dulu[1])
        ring = np.flatnonzero((np.abs(apart - STAND) < .6) & ground.free)
        start = np.full(ground.free.shape, np.inf)
        places = np.stack([x.ravel()[ring], z.ravel()[ring]], 1)
        start.ravel()[ring] = self.sure(places, dulu) * RUN_SPEED
        for place in failed:
            start += FAILED_COST * RUN_SPEED * (np.hypot(x - place[0], z - place[1]) < 3.5)
        if keep is not None:
            start += KEEP * RUN_SPEED * (np.hypot(x - keep[0], z - keep[1]) > 4.)
        weight = 1. + 4. * (apart < FLEE) + 2. * ground.edge
        for o in others:
            weight += 1.5 * (np.hypot(x - o[0], z - o[1]) < FLEE)
        low = np.minimum(here, dulu) - ground.centre - 14. + HALF
        high = np.maximum(here, dulu) - ground.centre + 14. + HALF
        # A misread may lie outside
        i0, j0 = np.clip(low / CELL, 0, ground.n - 40).astype(int)
        i1, j1 = np.clip(high / CELL, 40, ground.n).astype(int)
        field = ground.spread(start, weight, np.s_[j0:j1, i0:i1])
        if np.isfinite(ground.at(field, [ground.nearest(here)])[0]):
            return field
        return ground.spread(start, weight)

    def sure(self, places, dulu):
        """
        Seconds needed from places round a Dulu, reached to a metre: a side that only works from one spot is none.
        """
        away = places - dulu
        aside = np.stack([away[:, 1], -away[:, 0]], 1) / np.maximum(np.hypot(*away.T), 1e-6)[:, None] * BESIDE
        n = len(places)
        cost = self.pushing(np.concatenate([places, places + aside, places - aside]),
                            np.repeat(np.asarray(dulu, float)[None], 3 * n, 0)).reshape(3, n)
        return np.where(cost[0] < NEVER, (2 * cost[0] + np.minimum(cost[1:], cost[0] + SPOILT).sum(0)) / 4, NEVER)

    def pushing(self, players, dulu):
        """Seconds needed if the player runs straight at the Dulu from there."""
        away = dulu - players
        u = away / np.maximum(np.hypot(away[:, 0], away[:, 1]), 1e-6)[:, None]
        total = 0.
        for a in self.cone:
            c, s = math.cos(a), math.sin(a)
            run = np.stack([u[:, 0] * c + u[:, 1] * s, u[:, 1] * c - u[:, 0] * s], 1) * PUSH / 4
            moved = dulu
            for _ in range(4):
                moved = self._slide(moved, *run.T)
            total = total + self.left(players + PUSH * u, moved)
        free = np.all([self.ground.is_free(players + d * u) for d in (.4, .8, 1.2, 1.6, PUSH)], axis=0)
        return np.where(free, total / len(self.cone) + PUSH / RUN_SPEED, NEVER)

    def ready(self, field, here, dulu, cost, place, pushing=False):
        """
        Whether to push from here: once the best side is reached, then until another one is clearly better.

        Args:
            cost: Seconds with the best heading from here, heading()
            place: Best side of the Dulu, None if there is none yet
        """
        apart = math.dist(here, dulu)
        if apart > 11.:
            return False
        if not pushing and place is not None and math.dist(here, place) < ARRIVED:
            return True
        return cost <= float(self.ground.at(field, [self.ground.nearest(here)])[0]) / RUN_SPEED + (
            GIVE_UP if pushing else .25)


class Driver:
    """
    Decides on every look which way to run, for one target after the other.

    Args:
        drive: Drive
    """
    # Run for this long without getting on: something stands in the way
    STUCK_SECONDS, STUCK_METRES = 1.4, 1.

    def __init__(self, drive):
        self.drive, self.ground = drive, drive.ground
        self.pushing = False
        self.keep = self.field = self.target = None
        self.since = None
        # (time, Dulu) a push started or last moved it, [(place, until)] of pushes that moved nothing
        self.held = None
        self.failed = []

    def new(self):
        """Another Dulu, or another side of the same one."""
        self.pushing = False
        self.held = None
        self.keep = self.field = self.target = None

    def cost(self, here, dulu):
        """Rough seconds to bring one in, to choose which."""
        return (float(self.ground.at(self.drive.way, [dulu])[0]) * 2 + math.dist(here, dulu)) / RUN_SPEED

    def decide(self, here, dulu, others, now):
        """
        Returns:
            tuple: (degrees to run in or None to stand, whether that pushes the Dulu, place she is on the way to)
        """
        self.failed = [f for f in self.failed if f[1] > now]
        if not self.pushing or self.held is None or math.dist(self.held[1], dulu) > HELD_METRES:
            self.held = now, dulu
        elif now - self.held[0] > HELD_SECONDS:
            self.failed.append((here, now + FAILED_FOR))
            self.new()
        heading, place = self._decide(here, dulu, others)
        if heading is None:
            self.since = None
        elif self.since is None or math.dist(self.since[1], here) > self.STUCK_METRES:
            self.since = now, here
        elif now - self.since[0] > self.STUCK_SECONDS:
            a = math.radians(heading)
            self.ground.block((here[0] + .8 * math.sin(a), here[1] + .8 * math.cos(a)), .6)
            self.since = self.field = None
            heading, place = self._decide(here, dulu, others)
        return heading, self.pushing, place

    def _decide(self, here, dulu, others):
        if (self.field is None or math.dist(self.target, dulu) > 1.2
                or not np.isfinite(self.ground.at(self.field, [self.ground.nearest(here)])[0])):
            self.field = self.drive.stand(here, dulu, others, None if self.pushing else self.keep,
                                          [f[0] for f in self.failed])
            self.target = dulu
        to, place = self.ground.down(self.field, here)
        heading, cost = self.drive.heading(here, dulu)
        self.pushing = self.drive.ready(self.field, here, dulu, cost, self.keep and place, self.pushing)
        if self.pushing:
            self.keep = None
            return heading, dulu
        self.keep = place
        if math.dist(to, here) <= .3:
            return None, self.keep
        return math.degrees(math.atan2(to[0] - here[0], to[1] - here[1])) % 360, self.keep
