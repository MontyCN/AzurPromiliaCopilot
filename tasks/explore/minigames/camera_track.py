"""Where the camera points between two turns of ours, from everything that shows it.

The camera only turns when we drag it, so every reading since the last drag is of the same direction. Up to 12-22 one
reading was kept as a prior against the cone: 20111, 18:24:57, read 68 degrees while the drag was still turning, the
next 60 readings said 102 and lost against it, all 25 runs up to the next drag went 25-45 degrees beside their aim.
"""
import math

from tasks.map.resource.resource import angle_diff


class CameraTrack:
    # Readings of one direction differ by less, measured +-4 degrees between two turns
    SAME = 12.
    # Two reads in a row this close: the turn has ended
    SETTLED = 6.
    # Seconds of readings kept, a cone read backwards for 6 s (20115, 12-19) loses against them
    KEEP = 10.

    def __init__(self):
        self.samples = []
        self.last = None
        self.guess = None

    def turned(self, guess=None):
        """
        The camera was or may have been turned.

        Args:
            guess: Direction the turn aimed at, for a cone that stays unreadable
        """
        self.samples = []
        self.last = None
        self.guess = guess

    @property
    def settled(self):
        return bool(self.samples)

    def cone(self, angle, now=0.):
        """A read of the view cone, it counts if the one before agrees: not while turning, not a single misread."""
        if angle is not None and self.last is not None and abs(angle_diff(angle, self.last)) <= self.SETTLED:
            self.witness(angle, 1., now)
        self.last = angle

    def witness(self, angle, weight=3., now=0.):
        """A direction known from something else than the cone, e.g. which way a run went."""
        self.samples = [s for s in self.samples if now - s[2] <= self.KEEP] + [(angle % 360, weight, now)]

    def read(self):
        """
        Returns:
            float: The direction most readings agree with, None if unknown
        """
        if not self.samples:
            return self.guess if self.guess is not None else self.last

        def group(angle):
            return [(a, w) for a, w, _ in self.samples if abs(angle_diff(a, angle)) <= self.SAME]

        # The newest one of two equal groups
        best = max((group(a) for a, _, _ in reversed(self.samples)), key=lambda g: sum(w for _, w in g))
        x = sum(w * math.sin(math.radians(a)) for a, w in best)
        z = sum(w * math.cos(math.radians(a)) for a, w in best)
        return math.degrees(math.atan2(x, z)) % 360
