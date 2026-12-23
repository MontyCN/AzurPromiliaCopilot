"""
How long the way to a kibo takes, and when to give a walk up. For the walks to one of many stops (KiboCollect,
KiboFarm, KiboRare): the next stop is worth more than the end of this walk (live 12-23: 257 s and 140 s for two stops
that were never reached, half of the slot).
"""
import math
import time
from dataclasses import dataclass

from alasio.logger import logger

# Seconds of a teleport with the page of the big map (live 12-23: 24 to 38)
TELEPORT_SECONDS = 30.
# Way of the walk against the straight line, where no route is planned
DETOUR = 1.3
# A walk that did not come PROGRESS_METRES nearer in PROGRESS_SECONDS is over
PROGRESS_METRES = 5.
PROGRESS_SECONDS = 15.
# So is one that takes this many times the planned seconds, short ones have LEAST_SECONDS
OVERTIME = 1.5
LEAST_SECONDS = 25.
# Ways on the ground shorter than this are walked: takeoff and landing take longer, and she lands beside the kibo she
# came for, which is awake then. Not those through water
WALK_METRES = 40.
# Seconds a frame counts for at most without getting nearer: a slow host has frames of 2 s and more, and one or two of
# them say nothing. The planned seconds are on the clock, a longer gap than HANDLED_SECONDS was a fight or a page
FRAME_SECONDS = 1.
HANDLED_SECONDS = 10.
# Farther than this from the way she was moved, awake at a landing or by a fight, and the rest of the walk is planned
# anew, so many times: one that runs in circles comes to an end
OFF_WAY_METRES = 20.
NEW_WAYS = 3
# The way is looked at so many metres ahead, one frame of a slow host may be a long run. A metre ahead weighs as much
# as AHEAD_WEIGHT metres beside the way, where it turns sharply back both ends are near
AHEAD_METRES = 60.
AHEAD_WEIGHT = .1


@dataclass(frozen=True)
class Pace:
    """
    Metres a second, for the seconds of a way. Fitted to 337 walks of 12-20..23 (median by distance): 75 m on foot
    15 s, 242 m 55 s; in the air 34 m 20 s, 94 m 26 s, 175 m 41 s, takeoff and landing included.
    """
    ground: float = 6.
    # 0 if the character has no mount that flies without stamina
    fly: float = 0.
    fly_seconds: float = 14.

    def seconds(self, metres, straight=None):
        """
        Args:
            metres (float): Of the route on the ground, inf if there is none
            straight (float): Of the way through the air
        """
        walk = metres / self.ground
        return min(walk, self.air(straight)) if self.fly and straight is not None else walk

    def air(self, straight):
        """
        Args:
            straight (float): Metres

        Returns:
            float: Seconds, with those of a slow mount if it is not known to fly without stamina
        """
        return straight / (self.fly or 4.) + self.fly_seconds


ON_FOOT = Pace()


class WalkLimit:
    """
    One walk along `points`, asked on every frame of it.
    """

    def __init__(self, points, pace):
        """
        Args:
            points (list[tuple[float, float]]): Via points and the target
            pace (Pace):
        """
        self.points = [(float(p[0]), float(p[1])) for p in points]
        self.pace = pace
        # The first position and the points, the metres left at each of them, and the leg she is on
        self.way = []
        self.left = []
        self.leg = 0
        self.new_ways = 0
        self.planned = 0.
        self.straight = 0.
        # Time of the last frame, seconds on the clock and in frames
        self.last = None
        self.clock = 0.
        self.walked = 0.
        # The shortest way left with the seconds in frames when it was
        self.best = None
        self.best_at = 0.
        self.flew = False

    def start(self, position, points):
        self.way = [position, *points]
        self.left = [0.] * len(self.way)
        for k in range(len(self.way) - 2, -1, -1):
            self.left[k] = self.left[k + 1] + math.dist(self.way[k], self.way[k + 1])
        self.leg = 0
        self.straight = math.dist(position, self.way[-1])
        self.planned = self.pace.seconds(self.left[0], self.straight)
        self.clock = self.walked = self.best_at = 0.
        self.best = None

    def way_left(self, position, whole=False):
        """
        Find the leg she is on. Only the way ahead of the last look counts: of a way round a lake the end is near all
        the time.

        Args:
            position (tuple[float, float]):
            whole (bool): Look at the whole way, after a flight

        Returns:
            tuple[float, float]: Metres to go along the way, and from the way
        """
        found, ahead = None, 0.
        for k in range(0 if whole else self.leg, len(self.way) - 1):
            a, b = self.way[k], self.way[k + 1]
            length = self.left[k] - self.left[k + 1]
            along = ((position[0] - a[0]) * (b[0] - a[0]) + (position[1] - a[1]) * (b[1] - a[1])) / length \
                if length > 0 else 0.
            along = min(max(along, 0.), length)
            share = along / length if length > 0 else 0.
            off = math.dist(position, (a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share))
            to_go = off + length - along + self.left[k + 1]
            # In the air she is past everything the flight goes over
            rank = to_go if whole else off + AHEAD_WEIGHT * ahead
            if found is None or rank < found[0] - .01:
                found = rank, to_go, off, k
            ahead += length - (along if k == self.leg else 0.)
            if not whole and ahead >= AHEAD_METRES:
                break
        self.leg = found[3]
        return found[1], found[2]

    def step(self, position, flying=False, now=None):
        """
        Args:
            position (tuple[float, float] | None): None if not known
            flying (bool): Climbing brings nobody nearer, in the air only the planned seconds count

        Returns:
            str: '' to walk on, or why the walk is over
        """
        now = time.time() if now is None else now
        gap = now - self.last if self.last is not None else 0.
        self.walked += min(gap, FRAME_SECONDS)
        self.clock += gap if gap <= HANDLED_SECONDS else FRAME_SECONDS
        self.last = now
        if position is None:
            return ''
        if not self.way:
            self.start(position, self.points)
        left, off = self.way_left(position, whole=flying or self.flew)
        self.flew = flying
        if flying:
            # The walk decides for itself when it flies, and leaves the way
            self.planned = max(self.planned, self.pace.air(self.straight))
        elif off > OFF_WAY_METRES and self.new_ways < NEW_WAYS:
            self.new_ways += 1
            self.start(position, self.way[self.leg + 1:])
            left = self.left[0]
        if self.clock > max(self.planned * OVERTIME, LEAST_SECONDS):
            return f'{self.clock:.0f} s for a way of {self.planned:.0f} s'
        if self.best is None or flying or left <= self.best - PROGRESS_METRES:
            self.best, self.best_at = left, self.walked
        elif self.walked - self.best_at > PROGRESS_SECONDS:
            return f'no nearer than {self.best:.0f} m in {self.walked - self.best_at:.0f} s'
        return ''


class WalkLimitMixin:
    """
    For a World task: kibo_goto() is world_goto() with a WalkLimit.
    """
    # Why the last kibo_goto() was given up, '' if it was not
    walk_given_up = ''
    _walk_limit = None
    _walk_limited = False

    def kibo_pace(self):
        """
        Returns:
            Pace: Of the character, as far as its mounts are known by now
        """
        if self.nav_fly_has_stamina is False:
            return Pace(fly=6.5)
        return ON_FOOT

    def kibo_goto(self, plane, position, **kwargs):
        """
        Args:
            plane (MapPlane | int):
            position (tuple[float, float]):
            kwargs: See world_goto()

        Returns:
            bool: If arrived. If not, `walk_given_up` tells whether the way is a bad one

        Pages:
            in: Any
            out: page_main
        """
        self.walk_given_up = ''
        self._walk_limited = True
        try:
            return bool(self.world_goto(plane, position, **kwargs))
        finally:
            self._walk_limited = False

    def route_walk(self, via, stop, threshold=None, height=None):
        # Walks inside of this one, e.g. to a special kibo met on the way, have no limit
        outer, self._walk_limit = self._walk_limit, None
        if self._walk_limited:
            self._walk_limited = False
            self._walk_limit = WalkLimit([*via, stop.position], self.kibo_pace())
        try:
            return super().route_walk(via, stop, threshold=threshold, height=height)
        finally:
            self._walk_limit = outer

    def _should_fly_shortcut(self, here, target, path, **kwargs):
        if self._walk_limit is not None and path:
            points = [here, *(point[:2] for point in path)]
            legs = list(zip(points, points[1:]))
            walk = kwargs.get('walk')
            water = sum(walk.line(a, b).water for a, b in legs) if walk is not None else 0.
            if sum(math.dist(a, b) for a, b in legs) < WALK_METRES and water < self.FLY_WATER_MIN:
                return False
        return super()._should_fly_shortcut(here, target, path, **kwargs)

    def nav_interrupts(self):
        checks = super().nav_interrupts()
        # Armed while the walk itself goes on, not while something met on it is handled
        if self._walk_limit is not None and self._special_armed:
            checks = checks + [self.is_walk_over]
        return checks

    def is_walk_over(self):
        """
        Returns:
            bool: If the walk of kibo_goto() is given up
        """
        self.walk_given_up = self._walk_limit.step(self.minimap.position, flying=self.nav_flying)
        if self.walk_given_up:
            logger.warning(f'Walk given up: {self.walk_given_up}')
        return bool(self.walk_given_up)
