"""T02: fly a course seed by seed in three dimensions.

The minimap gives the planar position and the camera yaw, the game data gives every seed
in (x, z, y), and the seed counter is the only truth about which seed is next. Height is the
one quantity the screen does not show directly. The blue guidance marker above the next seed
shows its straight-line range, so with the planar distance from the minimap the vertical gap
is sqrt(range^2 - planar^2). The marker's screen row gives the side: a seed under the rider
sits on the bottom edge of the view. Dead reckoning with the measured climb and dive rates
carries the estimate between readings, and each pickup anchors it to the seed's height.

What was seen live (2026-12-14/15) and what this replaces:
- PL10107 climbed 16 m at about 7 m/s while the old fixed 4 m/s estimate kept climbing, then
  circled 9 m above the second seed for 16 s ("10m" marker on the bottom edge at 1.6 m planar).
- PL10053 and PL20116 orbited a seed at 4-10 m: the turning circle at full speed was larger
  than the gap. Brake and turn on the spot instead of chasing around it.
- PL20134 hovered against a rock for 16 s with the stick held from the countdown. Re-press
  the stick when it does not move, then climb over the obstacle.
- PL12081 and PL10077 left the course on per-course guards after a correct pickup.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.explore.race_result.asset import MG_RACE_CLEARED
from assets.explore.race.asset import MG_RACE_SEED
from module.base.button import get_button
from module.device.control import TouchBuilder
from module.ocr.ocr import Digit
from tasks.explore.minigames.race import _active, _score
from tasks.explore.minigames.race_ascent import OCR_SEED_METRES
from tasks.map.control.joystick import CONTACT_ACTION, FLY_DOWN_BUTTON, FLY_UP_BUTTON
from tasks.map.control.waypoint import FlyMotion, GotoController
from tasks.map.resource.const import CAMERA_FOCAL
from tasks.map.resource.resource import angle_diff, bearing

MARKER_SEARCH = (0, 60, 1280, 640)
# A seed out of the view puts its marker on this ellipse, centre and half axes in px. Fitted on
# 27 attempts: y=132 at the top, 600 at the bottom centre, 552 at x=894, x=225 and x=1047 at the sides.
MARKER_EDGE = (640, 366, 418, 234)
FOCAL = CAMERA_FOCAL
# The flight camera: pitch down, degrees, and distance behind the rider, metres
CAMERA_PITCH = 7.5
CAMERA_BACK = 6.
# A seed registers within this distance of the rider, in metres
PICKUP = 2.
# Vertical rates of the flight buttons, m/s. Measured live and corrected by every marker reading
CLIMB = 4.5
DIVE = 4.5


# The mount's speed on the HUD in cm/s. It shows what the stick does in flight (20017, 12061, 20118, 12-16 to 12-20):
# 805-926 with any push however small, 1409 for about 6 s after the ring that stands before most seeds, near 0 about
# a second after a release. So a flying mount has one speed, and "creeping" at a small push was a full speed circle.
OCR_SPEED = Digit((538, 514, 600, 540), name='OCR_T02_SPEED')
CRUISE = 8.5
# Fly along the view and turn the view onto the seed, release to turn or climb in place (Pilot._follow). Off until it
# was flown live
FOLLOW = False


@dataclass(frozen=True)
class Marker:
    x: int
    y: int
    metres: int | None

    @property
    def edge(self):
        """Normalised position on the edge ellipse, None while the seed is in view"""
        cx, cy, a, b = MARKER_EDGE
        u, v = (self.x - cx) / a, (self.y - cy) / b
        radius = math.hypot(u, v)
        return (u / radius, v / radius) if radius >= .95 else None

    @property
    def bottom(self):
        """The seed is out of the view under the rider"""
        edge = self.edge
        return edge is not None and edge[1] > .6

    @property
    def top(self):
        """The seed is out of the view over the rider"""
        edge = self.edge
        return edge is not None and edge[1] < -.6


def read_markers(image, ranged=True):
    """Every blue seed marker on screen, with the distance printed under it if `ranged`."""
    if getattr(image, 'shape', None) != (720, 1280, 3):
        return []
    hits = get_button(MG_RACE_SEED).match_multi(image, similarity=.85, search=MARKER_SEARCH)
    markers = []
    for hit in hits[:3]:
        x1, y1, x2, y2 = hit.area
        x, y = (x1 + x2) // 2, (y1 + y2) // 2
        metres = None
        label = image[y + 11:y + 28, x - 20:x + 20]
        if ranged and label.shape == (17, 40, 3):
            metres = _read_range(label)
        markers.append(Marker(x, y, metres))
    return markers


_RANGES = {}


def _read_range(label):
    """The printed range, OCR only for text pixels not seen recently: a hovering rider repeats them."""
    key = (cv2.cvtColor(label, cv2.COLOR_RGB2GRAY) > 200).tobytes()
    if key in _RANGES:
        return _RANGES[key]
    canvas = np.zeros((100, 240, 3), dtype=np.uint8)
    canvas[8:93, 20:220] = cv2.resize(label, (200, 85), interpolation=cv2.INTER_CUBIC)
    text = OCR_SEED_METRES.ocr_single_line(canvas).replace(' ', '')
    match = re.fullmatch(r'(\d{1,3})m', text)
    metres = int(match[1]) if match else None
    if len(_RANGES) >= 64:
        _RANGES.clear()
    _RANGES[key] = metres
    return metres


def marker_rise(marker, forward):
    """
    Height of the seed over the rider from the marker's screen row, metres, or None on the edge.

    Fitted on marker readings just after pickups on seven courses, where the rider is at the
    last seed's height (2026-12-15, 34 readings, residual 16-23 px): the camera looks 7.5 degrees
    down from 6 m behind the rider, at the rider's height.
    """
    if marker.edge is not None:
        return None
    angle = math.atan((marker.y - 360) / FOCAL) + math.radians(CAMERA_PITCH)
    return -(forward + CAMERA_BACK) * math.tan(angle)


def vertical_gap(metres, planar):
    """Bounds of the unsigned vertical gap from a rounded range and a planar distance, metres."""
    low = max(0., metres - .5) ** 2 - (planar + .8) ** 2
    high = (metres + .5) ** 2 - max(0., planar - .8) ** 2
    if high < 0.:
        return None
    return math.sqrt(max(0., low)), math.sqrt(high)


# Climb and dive rates believed, m/s. PL20039, flat and counted at every orb, fitted 6.4-6.9; on the
# other courses the fit ran to the old bounds of 3 and 12 (12-19 14:25: 20134 climb 12.0, 20017 and
# 20040 dive 3.0), and every held press then fell short or overshot by half.
# 20118 12-22 18:20-18:21, seed over and under the rider seen on screen: 35-40 m in the 2.4 s of a held button, both
# ways and four times over, 5-10 m for a .8 s pulse. With 8.5 as the limit it swung 30 m over and under seed 3 for 60 s.
RATE_MIN = 3.5
RATE_MAX = 16.
# The fit over the pickups only goes further than this where a seed seen on screen has shown it
FIT_MAX = 8.5


class Altitude:
    """
    Rider height from dead reckoning with the flight buttons, anchored at every pickup and
    corrected by the marker: its row gives the side and a first value, its range bounds the gap.
    The climb and dive rates are fitted on the height between pickups.
    """

    def __init__(self, height, climb=CLIMB, dive=DIVE):
        self.height = float(height)
        self.climb, self.dive = climb, dive
        # Seconds of climb and dive since the last pickup, and the fitted equations
        self.up = self.down = 0.
        self.anchored = None
        self.rows = []
        # Error of the row reading: offset plus slope with the depth, fitted after pickups
        self.samples = []
        self.offset = self.slope = 0.
        # Dead-reckoned climb and dive since the last confident reading, and that reading
        self.moved_up = self.moved_down = 0.
        self.measured = None
        # Seed, unsigned gap and height at the last range reading
        self.ranged = None
        # A reading that jumped the estimate further than the buttons fly, waiting for a second
        self.jumped = None

    # Largest correction one reading makes at once, metres; a larger one needs a second reading within
    # JUMP_AGREE of it. Dead reckoning already moves the estimate with the buttons between readings.
    JUMP = 12.
    JUMP_AGREE = 5.
    JUMP_READS = 3
    # Seconds between the first and the last of those, for a side guessed and for one seen
    JUMP_TIME = .9
    JUMP_SEEN = .4

    def move(self, direction, seconds):
        if direction > 0:
            self.height += self.climb * seconds
            self.up += seconds
            self.moved_up += self.climb * seconds
        elif direction < 0:
            self.height -= self.dive * seconds
            self.down += seconds
            self.moved_down += self.dive * seconds

    def anchor(self, height):
        """A pickup puts the rider at the seed's height. The climb since the last one fits the rates."""
        height = float(height)
        if self.anchored is not None and self.up + self.down >= .5:
            self.rows.append((self.up, self.down, height - self.anchored))
            self._fit()
        self.height = self.anchored = self.measured = height
        self.up = self.down = 0.
        self.moved_up = self.moved_down = 0.

    def _fit(self):
        """Least squares on climb * up - dive * down = rise, pulled towards the default rates."""
        weight = 2.
        a11 = weight + sum(u * u for u, _, _ in self.rows)
        a22 = weight + sum(d * d for _, d, _ in self.rows)
        a12 = -sum(u * d for u, d, _ in self.rows)
        # Pulled towards the rates the marker readings have measured so far
        b1 = weight * self.climb + sum(u * r for u, _, r in self.rows)
        b2 = weight * self.dive - sum(d * r for _, d, r in self.rows)
        det = a11 * a22 - a12 * a12
        if det <= 0:
            return
        self.climb = min(max(FIT_MAX, self.climb), max(RATE_MIN, (b1 * a22 - a12 * b2) / det))
        self.dive = min(max(FIT_MAX, self.dive), max(RATE_MIN, (a11 * b2 - a12 * b1) / det))

    def calibrate(self, marker, forward, seed):
        """
        Just after a pickup the rider is at the last seed's height. A row reading then shows the
        error of the camera model on this course: a different pitch or camera height.
        """
        rise = marker_rise(marker, forward)
        if rise is None or self.anchored is None:
            return
        depth = forward + CAMERA_BACK
        self.samples.append((depth, rise - (seed[2] - self.height)))
        # Least squares on offset + slope * depth = error, with priors of 1 m and 3 degrees
        sr, sa, sb = 1.2, 1., .05
        a11 = len(self.samples) / sr ** 2 + 1 / sa ** 2
        a12 = sum(d for d, _ in self.samples) / sr ** 2
        a22 = sum(d * d for d, _ in self.samples) / sr ** 2 + 1 / sb ** 2
        b1 = sum(e for _, e in self.samples) / sr ** 2
        b2 = sum(d * e for d, e in self.samples) / sr ** 2
        det = a11 * a22 - a12 * a12
        self.offset = (b1 * a22 - a12 * b2) / det
        self.slope = (a11 * b2 - a12 * b1) / det

    def measure(self, seed, planar, marker, forward, now):
        """
        Correct the estimate with a marker reading.

        Args:
            seed: (x, z, y)
            planar: Planar distance to the seed, metres
            marker (Marker):
            forward: Planar distance to the seed along the camera's view, metres
            now (float): Seconds

        Returns:
            float: Correction applied, metres
        """
        if marker is None:
            return 0.
        target = seed[2]
        before = self.height
        # PL20118 18:36:10-13: past the seed, behind the camera, its marker sat on the bottom edge,
        # then on the top edge 2 s later, with ranges of 23 and 29 m. Only a seed in front of the
        # camera gives its side by the row or the edge. Behind it, the range alone bounds the gap.
        ahead = forward + CAMERA_BACK >= 4.
        forward = max(0., forward)
        rise = marker_rise(marker, forward) if ahead else None
        side = None
        if rise is not None:
            rise -= self.offset + self.slope * (forward + CAMERA_BACK)
            # Two thirds of the way to the row's reading. Its error grows with the depth.
            sigma = .4 + (forward + CAMERA_BACK) * 20. / FOCAL
            self.height += .66 * (target - rise - self.height)
            if abs(rise) > max(1., 1.5 * sigma):
                side = 1 if rise > 0 else -1
        elif ahead and marker.bottom:
            side = -1
        elif ahead and marker.top:
            side = 1
        bounds = vertical_gap(marker.metres, planar) if marker.metres is not None else None
        seen = side is not None
        if bounds is not None:
            low, high = bounds
            if ahead and (marker.top or marker.bottom):
                # Out of the view above or below: not level with the rider
                low = min(high, max(low, 1.))
            under = (target - high, target - low)
            over = (target + low, target + high)
            # A side read off the screen, not guessed from the range's trend, can teach the rates (`seen`)
            if side is None:
                side = self._trend(seed, (low + high) / 2)
            if side is None:
                interval = min((under, over), key=lambda b: _outside(self.height, b))
            else:
                interval = under if side > 0 else over
            self.height = min(max(self.height, interval[0]), interval[1])
            self.ranged = seed, (low + high) / 2, self.height
        elif side is not None and (target - self.height) * side < 0:
            # The seed is on the other side of the estimate: at least level with it
            self.height = target
        # PL20134 23:24:44-25:26 (run 28, orb 3 at 224.6 m): each reading put the rider on the other side
        # of the orb, 197 <-> 245 m, 40-50 m jumps between frames the buttons cannot fly (4.5 m/s). Keep
        # the dead-reckoned height through such a jump until a second reading lands on the same side.
        # A side seen on screen twice is no guess: 20118 12-22 18:20:37, the seed at the bottom edge with 20 m, then
        # with 30 m, was refused as two different jumps while the probe went on climbing away from it.
        if abs(self.height - before) > self.JUMP:
            reads, wait, since = self.JUMP_READS, self.JUMP_TIME, now
            if self.jumped is not None and abs(self.height - self.jumped[0]) <= self.JUMP_AGREE:
                agree, since = self.jumped[1] + 1, self.jumped[2]
            elif self.jumped is not None and seen and (self.height - target) * (self.jumped[0] - target) > 0:
                agree, since = self.jumped[1] + 1, self.jumped[2]
                reads, wait = 2, self.JUMP_SEEN
            else:
                agree = 1
            if agree < reads or now - since < wait:
                self.jumped, self.height = (self.height, agree, since), before
                return 0.
            self.jumped = None
        else:
            self.jumped = None
        if side is not None and bounds is not None:
            self._learn_rate(seen)
        return self.height - before

    def _trend(self, seed, gap):
        """
        PL20118 20:13:22-27: behind the camera, a dive took the range from 23 to 47 m: the seed was above.
        The side whose gap, moved by the dead-reckoned height change since the last range, matches the
        new range best, when that move is clear.

        Returns:
            int | None: 1 if the seed is above the rider, -1 below
        """
        if self.ranged is None or self.ranged[0] != seed:
            return None
        _, last, height = self.ranged
        moved = self.height - height
        if abs(moved) < 2.:
            return None
        # Signed gap, seed minus rider, under each hypothesis for the last reading
        above = abs(abs(last - moved) - gap)
        below = abs(abs(-last - moved) - gap)
        if abs(above - below) < 1.5:
            return None
        return 1 if above < below else -1

    def _learn_rate(self, seen=True):
        """
        PL20118 17:23:18-24:00: by orb 2 every held climb or dive overshot 20 m at the default
        6.5 m/s, and no pickup came to fit the rates. Two confident readings around a move in one
        direction compare the measured change with the dead-reckoned one.
        """
        # PL20116 and PL20118 10:38-10:43: sides guessed wrongly from the trend booked 40 m swings as
        # moves and drove both rates to 20 m/s against a true 6.5, every press then fell short.
        # Learn from sides seen on screen only, a part at a time, within the fit's bounds.
        if self.measured is not None and seen:
            change = self.height - self.measured
            if self.moved_up >= 4. and not self.moved_down and change > 0:
                self.climb = min(RATE_MAX, max(RATE_MIN, self.climb * min(1.6, max(.8, change / self.moved_up))))
            elif self.moved_down >= 4. and not self.moved_up and change < 0:
                self.dive = min(RATE_MAX, max(RATE_MIN, self.dive * min(1.6, max(.8, -change / self.moved_down))))
        self.measured = self.height
        self.moved_up = self.moved_down = 0.


def _line_distance(point, a, b):
    """Distance of a point from the segment a-b, planar metres."""
    dx, dz = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dz * dz
    t = 0. if not length else max(0., min(1., ((point[0] - a[0]) * dx + (point[1] - a[1]) * dz) / length))
    return math.dist(point, (a[0] + t * dx, a[1] + t * dz))


def _outside(value, bounds):
    low, high = bounds
    return max(0., low - value, value - high)


class CameraFilter:
    """
    The minimap cone can misread by 60-110 degrees for a frame, and flip by about 180 degrees for
    many frames while the mount hovers. Follow agreeing readings only, a jump after AGREE of them over AGREE_TIME
    seconds: a misread lasts as long as the ground under it, and a drag takes about a second to turn the view.
    """

    JUMP = 25.
    AGREE = 3
    AGREE_TIME = 1.2

    def __init__(self):
        self.camera = None
        self.pending = []
        self.since = 0.

    def update(self, reading, now):
        if reading is None:
            return self.camera
        if self.camera is None or abs(angle_diff(reading, self.camera)) <= self.JUMP:
            self.camera = reading if self.camera is None else (self.camera + angle_diff(reading, self.camera) / 2) % 360
            self.pending = []
            return self.camera
        if self.pending and abs(angle_diff(reading, self.pending[-1])) > 15.:
            self.pending = []
        if not self.pending:
            self.since = now
        self.pending.append(reading)
        if len(self.pending) >= self.AGREE and now - self.since >= self.AGREE_TIME:
            self.camera, self.pending = reading, []
        return self.camera


def _clock_running(ui):
    """The race clock is on screen: the race is still on, whatever the challenge HUD check says."""
    from tasks.explore.minigames.race import OCR_RACE_CLOCK

    image = ui.device.image
    if getattr(image, 'shape', None) != (720, 1280, 3):
        return False
    return re.fullmatch(r'\d{2}[:：][0-5]\d', OCR_RACE_CLOCK.ocr_single_line(image).replace(' ', '')) is not None


# Joystick push to creep over a seed, pixels: half the walk radius
CREEP_RADIUS = 20


def fly_pulse(device, direction, seconds):
    """Press a flight button for a measured time, shorter than a frame."""
    button = FLY_UP_BUTTON if direction > 0 else FLY_DOWN_BUTTON
    TouchBuilder(device, contact=CONTACT_ACTION).down(*button).commit().wait(int(seconds * 1000)).up().commit().send()


class Pilot:
    """Fly through every remaining seed of a course. The counter decides which seed is next."""

    # Planar distance and height tolerance at a seed, metres
    LEVEL = .8
    # Brake and turn on the spot when the seed is this close and this far off the travel direction
    TURN_DISTANCE = 16.
    TURN_ANGLE = 75.
    # Full speed only on a straight approach further than this
    RUN_DISTANCE = 7.
    RUN_ANGLE = 30.
    # Seconds without planar motion while steering before pressing the stick again, then climbing
    STALL = 1.2
    # Seconds inside the pickup sphere without a count before the height estimate is moved out of it,
    # and after passing through it, the counter's delay
    MISS = .9
    COUNT_LAG = .6
    # Give up without any planar fix for this long
    LOST = 3.
    # Read the counter, and the marker's range, on every frame this close to the seed, planar metres
    COUNT_NEAR = 10.
    RANGE_NEAR = 25.
    # Turn the camera to a seed this far off the view, at most once per VIEW_INTERVAL seconds,
    # within 3 m of it only when behind
    VIEW_ANGLE = 35.
    VIEW_BEHIND = 110.
    VIEW_INTERVAL = 1.2
    # Largest push off the view the mount follows
    BANK = 110.
    # Round the seed by ORBIT_TURN degrees within ORBIT metres of it: stop, turn the view onto it and go straight. In
    # the rounds of 12-18 to 12-24 going past a seed and back to it was 150-236 degrees, a real circle went on to 1217
    ORBIT = 20.
    ORBIT_TURN = 270.
    # Slower than this is not going round the seed, m/s
    ORBIT_SPEED = 2.5
    # Seconds to stop in, at least and at most, and until the view has turned
    HALT_MIN = .5
    HALT_TIME = 2.
    HALT_VIEW = 1.1
    # Round the same seed again: fly out to LEAVE metres, LEAVE_TIME seconds at most
    LEAVE = 22.
    LEAVE_TIME = 4.
    # Off the line to the seed by more than TURN_SLOW degrees within TURN_NEAR metres: turn slowly
    TURN_SLOW = 35.
    TURN_NEAR = 25.
    # A counter jump of more than one needs the rider this close to its last seed, metres; LOWER frames
    # of a lower count correct a booked misread
    JUMP_NEAR = 25.
    LOWER = 3
    # Seconds a jump of the counter, and a lower count, have to be read for
    JUMP_TIME = .6
    LOWER_TIME = 1.2
    # Hover and probe the side within PROBE_NEAR metres of the seed when its range says the height is off
    # by PROBE_GAP or more; each probe is a PROBE_PULSE seconds vertical pulse
    PROBE_NEAR = 8.
    PROBE_GAP = 4.
    PROBE_PULSE = .8
    # Seconds the speed is measured over: a fix is 0.2-0.3 m off, between two quick looks that is 3 m/s
    SPEED_TIME = .4
    # Seconds until a pulse of a flight button shows in the picture
    PULSE_SEEN = .4
    # Frames in a row off the world HUD before leaving the round
    AWAY = 3
    # How far past the seed's height a vertical escape goes, metres; ESCAPE_CLIMB for the climb over an
    # obstacle the grid does not know (a tree, a rock)
    ESCAPE_CLIMB = 15.
    # That climb starts with pulling back until BACK_FREE metres away, ESCAPE_BACK seconds at most, then to the side for
    # ESCAPE_SIDE: pressed against a trunk or under its branches she rose 1.7 m in 3.5 s, 2 m further back 20 m in 3 s
    # (10041, 12-24 14:20:44 and 14:21:14). A mount turns round slowly, about 1 s without going anywhere
    ESCAPE_BACK = 1.6
    ESCAPE_SIDE = .8
    BACK_FREE = 2.5
    # Metres from the seed where it goes down again
    OVER_NEAR = 3.
    # How far past the seed's height a vertical escape goes, metres
    ESCAPE_HEIGHT = 5.
    # Longest release to slow down inside the turning circle, seconds, and only from this speed, m/s
    BRAKE_SPEED = 6.
    # Longest release to slow down inside the turning circle, seconds
    BRAKE = 2.
    # Longest flight-button pulse, seconds. A pulse blocks the loop, a longer gap is held across frames.
    PULSE_MAX = .35
    # Within this planar distance of the seed every vertical move is a pulse of at most NEAR_PULSE s
    NEAR = 8.
    NEAR_PULSE = .6
    # Pulses by the seed only for gaps under this, metres. PL12061 21:31:03-23: 7 m from orb 4 and 12 m
    # under it, 0.6 s pulses on 1.1 s frames climbed a few metres in 20 s
    NEAR_GAP = 6.

    def __init__(self, ui, course, timer, stick, *, index=0, height=None):
        self.ui, self.course, self.timer, self.stick = ui, course, timer, stick
        self.seeds = course.seeds
        self.index = index
        # Until when an escape pulls back from the obstacle, and climbs over one since the last seed
        self.back = 0.
        self.overs = 0
        if height is None:
            height = course.seeds[index - 1][2] if index else course.start[2]
        self.altitude = Altitude(height)
        self.camera = CameraFilter()
        self.vertical = 0
        self.accounted = 0.
        self.previous = None
        self.velocity = (0., 0.)
        # Places of the last second or so, the speed is taken over SPEED_TIME of them
        self.places = []
        self.speed = None
        self.pending = None
        self.pending_since = self.lower_since = 0.
        self.inside = None
        self.misses = 0
        self.stall = None
        self.stalls = 0
        # When the current release to slow down began
        self.braking = None
        # Planned way round an obstacle to the seed: planar waypoints
        self.detour = []
        # (until, vertical input, steering offset, where it stalled) while getting free of an obstacle
        self.escape = None
        # Steps left in the current escape cycle
        self.escapes = []
        self.frame = .4
        self.last = None
        self.picked = None
        self.view = None
        # (index, gap, direction, when its effect shows) of the last hover probe
        self.probe = None
        # (bearing from the seed, degrees gone round it), the stop out of a circle and the seed it was at, and since
        # when flying out of it
        self.circling = None
        self.halt = self.halted = None
        self.leaving = None
        # Lower counter readings in a row, and their value
        self.lower, self.lowered = 0, None
        # Frames since the counter was read
        self.unread = 0
        # Where it flew, a place every 2 m, and (since when, where, range, button) of a height that does not change
        self.trail = []
        self.pressed = None

    @property
    def total(self):
        return len(self.seeds)

    def _count(self, score, now):
        """
        Book the counter: one more at once, a larger jump only when read twice and the rider is by its
        last seed. PL20040 10:10:24: 1/15 read as 10/15 on two frames 1 s into the round, and the pilot
        flew for seed 11, 168 m off, while the counter showed 1/15 for the rest of the round. A lower
        count read on LOWER frames in a row corrects a booked misread.
        """
        if score is not None and score < self.index:
            if score != self.lowered:
                self.lower, self.lower_since = 0, now
            self.lower += 1
            self.lowered = score
            if self.lower >= self.LOWER and now - self.lower_since >= self.LOWER_TIME and score >= 1:
                logger.warning(f'T02: counter reads {score}/{self.total} under {self.index}, taking it')
                self.index, self.lower, self.lowered = score, 0, None
                self.detour, self.escape, self.escapes = [], None, []
                self.circling = self.leaving = self.halt = None
            return False
        self.lower, self.lowered = 0, None
        if score is None or score <= self.index or score > self.total:
            self.pending = None
            return False
        if score != self.index + 1 and score != self.pending:
            self.pending, self.pending_since = score, now
            return False
        if score != self.index + 1 and now - self.pending_since < self.JUMP_TIME:
            return False
        if score != self.index + 1 and self.previous is not None \
                and math.dist(self.previous[1], self.seeds[score - 1][:2]) > self.JUMP_NEAR:
            # Read twice, yet nowhere near the seed it would have just taken
            self.pending = None
            return False
        self.pending = None
        self.index = score
        self.altitude.anchor(self.seeds[score - 1][2])
        self.inside = None
        self.misses = 0
        self.stalls = 0
        self.escapes = []
        self.escape = None
        self.overs = 0
        self.detour = []
        self.circling = self.leaving = self.halt = self.halted = None
        return True

    def _counter_due(self, planar):
        """
        Read the counter near the seed, else every third frame. Counter and range OCR took 0.3-0.9 s
        of each 1.3-2.5 s frame on the first live run (2026-12-15 07:25), on a mount covering 15 m.
        A pickup only happens at the seed; a skipped read is caught on a later frame.
        """
        self.unread += 1
        if planar is not None and planar > self.COUNT_NEAR and self.unread < 3 and self.pending is None:
            return False
        self.unread = 0
        return True

    def _account(self, now):
        """Dead-reckon the held flight button up to now."""
        if self.vertical:
            self.altitude.move(self.vertical, max(0., now - self.accounted))
        self.accounted = now

    def _set_vertical(self, want):
        if want == self.vertical:
            if want:
                self.stick.action_keepalive()
            return
        self._account(self.timer.current_time())
        self.stick.fly_vertical_release()
        if want > 0:
            self.stick.fly_up_hold()
        elif want < 0:
            self.stick.fly_down_hold()
        self.vertical = want

    def _measure_speed(self, now, here):
        self.places = [p for p in self.places if now - p[0] <= 1.5]
        # The latest place SPEED_TIME ago, on slow looks the last one
        before = next((p for p in reversed(self.places) if now - p[0] >= self.SPEED_TIME), None)
        if before is None and self.places and now - self.places[0][0] > .05:
            before = self.places[0]
        self.places.append((now, here))
        if before is None:
            return
        span = now - before[0]
        step = here[0] - before[1][0], here[1] - before[1][1]
        if math.hypot(*step) <= FlyMotion.SPEED_MAX * span:
            self.velocity = step[0] / span, step[1] / span

    def _release(self):
        self.stick.release()
        self._set_vertical(0)

    def _probe(self, seed, planar, marker, now, here=(0., 0.), camera=0.):
        """
        Close to the seed and well off its height: hover and find the side by moving. Runs 20-37 lost more
        than half their time more than 4 m off the seed's height, the side cues (row, edge, range trend
        while flying) contradicting each other frame to frame (PL20134 run 28, 197 <-> 245 m round
        224.6). Held still, the range alone tells: a vertical pulse that shrinks the gap went the right
        way, one that grows it the wrong way, and the estimate takes that side.

        Returns:
            bool: If probing this frame (stick released, a vertical pulse sent)
        """
        if marker is None or marker.metres is None or planar > self.PROBE_NEAR:
            self.probe = None
            return False
        gap = math.sqrt(max(0., marker.metres ** 2 - planar ** 2))
        # Only from (nearly) still: PL12061 run 38 15:24:32 probed at speed and drifted 13 m on, out of reach
        if gap < self.PROBE_GAP or not self.ui.is_flying() or math.hypot(*self.velocity) > 3.:
            self.probe = None
            return False
        self.stick.release()
        self._set_vertical(0)
        if self.probe is not None and self.probe[0] == self.index:
            _, last, moved, seen_from = self.probe
            if now < seen_from:
                return True
            direction = moved
            if gap < last - 1.:
                # Moved towards it: the seed is that way, the range gives how far
                self.altitude.height = seed[2] - moved * gap
            elif gap > last + 1.:
                # Moved away: the seed is the other way
                direction = -moved
                self.altitude.height = seed[2] + moved * gap
        else:
            direction = 1 if seed[2] >= self.altitude.height else -1
            if (marker.top or marker.bottom) and abs(angle_diff(bearing(here, seed), camera)) < 60.:
                direction = 1 if marker.top else -1
        # Half the gap at the believed rate, so a faster mount than believed still lands short of it
        rate = self.altitude.climb if direction > 0 else self.altitude.dive
        seconds = max(.3, min(self.PROBE_PULSE, gap / (2. * rate)))
        fly_pulse(self.ui.device, direction, seconds)
        self.altitude.move(direction, seconds)
        self.probe = (self.index, gap, direction, now + seconds + self.PULSE_SEEN)
        return True

    # Seconds a flight button may stay without effect, and how far back the way it came is free, metres
    CEILING = 3.
    BACK = 12.

    def _ceiling(self, here, marker, now):
        """
        20017 12-22 18:37:03-38:10: under an arch the climb button was held for a minute, the seed 29 m off all the
        time. Height that does not change with the button held means a roof (or the ground): fly back out the way it
        came, on from there the climb is free.
        """
        if not self.trail or math.dist(self.trail[-1], here) >= 2.:
            self.trail = [*self.trail[-39:], here]
        if not self.vertical or marker is None or marker.metres is None or self.detour or not self.ui.is_flying():
            self.pressed = None
            return
        last = self.pressed
        if (last is None or last[3] != self.vertical or math.dist(last[1], here) > 1.5
                or abs(last[2] - marker.metres) >= 2):
            self.pressed = now, here, marker.metres, self.vertical
        elif now - last[0] > self.CEILING:
            self.pressed = None
            back = next((p for p in reversed(self.trail) if math.dist(p, here) >= self.BACK), None)
            if back is not None:
                logger.info(f'T02: no height gained at {here}, back out to {back}')
                self.detour = [back]
                self.trail = []

    def _leave_orbit(self, here, seed, now, speed=None):
        """
        PL12061 12:51:01-12:52:13: round orb 1 at 6-12 m for 70 s. 10041 12-24 14:21:27-51: three times round seed 10.
        A stick pushed far out for 3 s keeps the mount going when it is let go (joystick.RADIUS_RUN), so no brake and
        no small push of the pilot did anything, she followed the view round. The push is short enough now; a circle
        that comes about all the same ends after ORBIT_TURN degrees with a stop, the second one round the same seed by
        flying out to LEAVE metres.

        Returns:
            bool: If flying out now
        """
        planar = math.dist(here, seed[:2])
        if self.leaving is not None:
            if planar < self.LEAVE and now - self.leaving < self.LEAVE_TIME:
                return True
            self.leaving = self.circling = None
            return False
        if (planar > self.ORBIT or planar < 2.5 or self.detour or self.escape is not None or self.halt is not None
                or (speed is not None and speed < self.ORBIT_SPEED)):
            # Out of it, over the seed fixing the height, or not going round it at all: PL10053
            # 21:38:07-13 stood against a rock 9 m from orb 3, planned the way round, and this flew it
            # out instead. Pressed against something is a stall, the escape and its way round take it.
            self.circling = None
            return False
        side = bearing(seed, here)
        last, turned = self.circling or (side, 0.)
        turned += angle_diff(side, last)
        self.circling = side, turned
        if abs(turned) < self.ORBIT_TURN:
            return False
        self.circling = None
        if self.halted == self.index:
            logger.info(f'T02: round seed {self.index + 1} again, flying out')
            self.leaving = now
            return True
        logger.info(f'T02: round seed {self.index + 1} by {abs(turned):.0f} degrees, stopping')
        self.halt, self.halted = (now, None), self.index
        self.stick.rest()
        return False

    def _halting(self, here, seed, camera, now):
        """
        Out of a circle: stand, turn the view onto the seed, then go on.

        Returns:
            str | None: What it does on this look, None if it goes on
        """
        if self.halt is None:
            return None
        since, turned = self.halt
        self.stick.release()
        self.stall = None
        if turned is None:
            if now - since < self.HALT_MIN or (
                    math.hypot(*self.velocity) > self.ORBIT_SPEED and now - since < self.HALT_TIME):
                return 'stop'
            self.view = None
            if not self._turn_view(here, seed, camera, now):
                self.halt = None
                return None
            self.halt = since, now
        elif now - turned >= self.HALT_VIEW:
            self.halt = None
            return None
        return 'face'

    def _marker_camera(self, here, seed, marker, camera):
        """
        The view's yaw from where the seed's marker sits on screen, the camera CAMERA_BACK behind the
        rider. PL20039 08:19-08:20: the minimap cone was 4-42 degrees off it, and orbs went by 3-6 m
        aside on the way in.

        Returns:
            float | None: Yaw in degrees, None unless the marker is in view well in front
        """
        # Off the middle the game draws the marker on its edge ring before the seed leaves the view:
        # PL20116 12:47-12:49 read x 1000-1050 for a seed further out and circled orb 2 for 3 minutes
        if (marker.edge is not None or marker.metres is None or abs(marker.x - 640) > 300
                or math.dist(here, seed[:2]) < 2.5):
            return None
        yaw = camera
        for _ in range(4):
            rad = math.radians(yaw)
            eye = here[0] - CAMERA_BACK * math.sin(rad), here[1] - CAMERA_BACK * math.cos(rad)
            towards = bearing(eye, seed)
            if abs(angle_diff(towards, yaw)) > 60.:
                return None
            yaw = (towards - math.degrees(math.atan((marker.x - 640) / FOCAL))) % 360
        if abs(angle_diff(yaw, camera)) > 45.:
            return None
        return yaw

    def _pick(self, markers, here, seed, camera):
        """The seed's marker: a printed range that fits the planar distance, near the expected column."""
        planar = math.dist(here, seed[:2])
        relative = angle_diff(bearing(here, seed), camera)
        after = self.seeds[self.index + 1] if self.index + 1 < self.total else None
        best = None
        for marker in markers:
            if marker.metres is None:
                # Range not read on a far seed: only a marker in view where the seed should be
                if planar < 20. or marker.edge is not None or abs(relative) >= 45.:
                    continue
                column = 640 + FOCAL * math.tan(math.radians(relative))
                if abs(marker.x - column) <= 150 and (best is None or abs(marker.x - column) < best[0]):
                    best = abs(marker.x - column), marker
                continue
            if not planar - 2. <= marker.metres <= planar + 60.:
                continue
            if after is not None and planar < 8.:
                # Just past a pickup the marker moves on before the counter is read. A range that
                # fits the next seed far better is that seed's marker, not a height error here.
                height = self.altitude.height
                here_gap = abs(marker.metres - math.hypot(planar, seed[2] - height))
                after_gap = abs(marker.metres - math.hypot(math.dist(here, after[:2]), after[2] - height))
                if after_gap < 3. and after_gap < here_gap - 3.:
                    continue
            if abs(relative) < 45. and planar > 3. and marker.edge is None:
                column = 640 + FOCAL * math.tan(math.radians(relative))
                if abs(marker.x - column) > 220:
                    continue
                score = abs(marker.x - column)
            else:
                score = 1000.
            if best is None or score < best[0]:
                best = score, marker
        return best[1] if best else None

    def _steer_vertical(self, rise, hold=False, near=False):
        if not self.ui.is_flying():
            self._set_vertical(0)
            return
        want = 1 if rise > self.LEVEL else -1 if rise < -self.LEVEL else 0
        if not want:
            self._set_vertical(0)
            return
        rate = self.altitude.climb if want > 0 else self.altitude.dive
        seconds = abs(rise) / rate
        if near and not hold and seconds >= self.frame and abs(rise) < self.NEAR_GAP:
            # By the seed a held button overshot: PL20118 swung 20 m over and under its second orb on
            # every hold, the marker out of view on most frames. Measured pulses instead.
            self._set_vertical(0)
            seconds = min(self.NEAR_PULSE, seconds)
            fly_pulse(self.ui.device, want, seconds)
            self.altitude.move(want, seconds)
            return
        if seconds < self.frame and not hold:
            # Holding through a frame would overshoot the seed. Press for the gap, a part of it at most
            # per frame: a pulse blocks the loop, and PL10077 went from 15 m over to 20 m under its
            # fifth orb on 1.3-3 s frames.
            self._set_vertical(0)
            seconds = min(self.PULSE_MAX, max(.06, seconds))
            fly_pulse(self.ui.device, want, seconds)
            self.altitude.move(want, seconds)
            return
        self._set_vertical(want)

    def _steer(self, aim, run=False, radius=None):
        """
        Push the stick, at most BANK degrees off the view: a flying mount ignores a pull back against
        the view and flies on (PL20116 22:55, 900 m), a push at 110 degrees banks it round tightly.
        """
        camera = getattr(self.stick, 'camera', None)
        if camera is not None:
            off = angle_diff(aim, camera)
            if abs(off) > self.BANK:
                aim = (camera + math.copysign(self.BANK, off)) % 360
        if radius is None:
            self.stick.steer(aim, run=run)
        else:
            self.stick.steer(aim, run=run, radius=radius)

    def _turn_view(self, here, seed, camera, now):
        """
        PL20116 08:25:07-08:26:22: the mount flew along the camera's view while the stick pushed 90
        degrees off it, the view still for seconds at a time, round orb 4 at 13-37 m for 100 s. A
        flying mount goes where the view looks, and turns only on a wide arc off it, so the view is
        the wheel: turn it onto the seed while the stick stays pushed.
        """
        target = self._waypoint(here, seed)
        error = angle_diff(bearing(here, target), camera)
        distance = math.dist(here, target)
        limit = self.VIEW_ANGLE if distance >= 3. else self.VIEW_BEHIND
        if (abs(error) <= limit or distance < .5
                or (self.view is not None and now - self.view < self.VIEW_INTERVAL)):
            return None
        degree = max(-126., min(126., error))
        self.stick.camera_turn(degree)
        self.view = now
        # Expect the view where the turn should have put it. PL10053 17:35:15-45: taking the next cone
        # reading as it came, misread or flipped by 110-150 degrees, set off the next 90 degree turn,
        # round and round 25-38 m from orb 4 for 30 s. A reading far off it needs AGREE frames.
        self.camera.camera = (camera + degree) % 360
        self.camera.pending = []
        self.stall = None
        return True

    def _steer_planar(self, here, seed, rise, now):
        planar = math.dist(here, seed[:2])
        speed = math.hypot(*self.velocity)
        aim = bearing(here, self._waypoint(here, seed))
        error = angle_diff(aim, math.degrees(math.atan2(*self.velocity)) % 360) if speed > 1.5 else 0.
        if planar <= self.LEVEL + .4:
            # Over or under the seed: hold the position and fix the height
            self.stick.release()
            self.stall = None
            return 'hold'
        if speed > 3. and abs(error) > self.TURN_ANGLE and planar < self.TURN_DISTANCE:
            # Inside the turning circle at speed. Chasing it orbits the seed, stop first.
            if self.braking is None:
                self.braking = now
            # PL12061 06:05:36-06:06:05: released, the mount went on at 9 m/s for 30 s. Not slowing
            # within BRAKE seconds, bank round instead.
            # Runs 20-27: 730 s of the time lost in slow legs was released brakes, mostly cycles at
            # 3-5 m/s by the seed (release, stop, creep, release). A slow mount turns on a small circle
            # anyway: brake only from real speed, else turn at creep speed.
            if now - self.braking <= self.BRAKE and speed > self.BRAKE_SPEED:
                self.stick.release()
                self.stall = None
                return 'brake'
            self._steer(aim, run=False, radius=CREEP_RADIUS)
            return 'turn'
        else:
            self.braking = None
        rate = self.altitude.climb if rise > 0 else self.altitude.dive
        if abs(rise) / rate < self.frame:
            # Short gaps go in one pulse per frame
            rate *= min(1., self.PULSE_MAX / self.frame)
        climb_time = max(0., abs(rise) - self.LEVEL) / rate
        # Full speed only when the height is fixed a frame before arriving at the current speed
        run = (planar > self.RUN_DISTANCE and abs(error) < self.RUN_ANGLE
               and climb_time + (self.frame if climb_time else 0.) < planar / max(9., speed))
        if not run and speed > 3. and abs(error) < 20. and abs(rise) < self.LEVEL + .4:
            # Already on the line through the seed and at its height: keep the speed through it
            run = abs(planar * math.sin(math.radians(error))) < .8
        if climb_time > planar / max(4., speed) + self.frame and 6. <= planar < self.TURN_NEAR and not self.detour:
            # Runs 20-27: half the time lost was spent more than 4 m off the seed's height, flying past
            # it and back. Arriving before the height can be fixed: slow down and let the climb catch up.
            self._steer(aim, run=False, radius=CREEP_RADIUS)
            return 'climb'
        if climb_time > planar / 3. and planar < 6.:
            # Far too high or low for the remaining distance. Fix the height first, creeping over
            # the seed: PL20118 12:16:38-18:31 hovered 1.9-2.3 m beside its second orb for 114 s,
            # rising and diving through its height without a count.
            self.stall = None
            if planar <= 1.6:
                self.stick.release()
            else:
                self._steer(aim, run=False, radius=CREEP_RADIUS)
            return 'lift'
        # Fixes jitter by a few decimetres: stalled is less than a metre from where it was STALL ago
        if self.stick.point is None:
            self.stall = None
        elif self.stall is None or math.dist(self.stall[1], here) > 1.:
            self.stall = now, here
        elif now - self.stall[0] > self.STALL:
            self._escape(here, seed, rise, now)
            return 'stall'
        if self.escape is not None and now < self.escape[0]:
            aim = (aim + self.escape[2]) % 360
            run = False
        if speed > 4. and planar < self.TURN_NEAR and abs(error) > self.TURN_SLOW and not self.detour:
            # PL10053 19:45:56-46:07: legs of 15-20 m and a mount that takes 2 s to come round at 9 m/s.
            # Off the line by 53 degrees at 10 m it went by orb 2 at 5.4 m. Turn slowly, on a small circle.
            self._steer(aim, run=False, radius=CREEP_RADIUS)
            return 'turn'
        if not run and speed > 4. and planar < speed * self.frame + 4. + self._next_turn_margin(seed, speed):
            # PL12061 and PL20116 01:29-01:37: on 1.0-1.6 s frames a full push passed the orb 3-6 m
            # aside and carried on 15-20 m before the next frame, round and round it for a minute.
            # Slow down where the seed would be reached within a frame.
            self._steer(aim, run=False, radius=CREEP_RADIUS)
            return 'slow'
        if speed < 3. and planar < 15. and not run:
            # PL10077 17:17:51-18:19: from a stop the mount turns along a wide arc while it speeds up,
            # and passed orb 7 at 4-7 m for 100 s. Creep until the travel lines up with the seed.
            self._steer(aim, run=False, radius=CREEP_RADIUS)
            return 'creep'
        self._steer(aim, run=run)
        return 'run' if run else 'walk'

    # Seconds between where the rider is on a frame and where the next input finds him
    LAG = .35
    # Off the view by more than this, release and turn in place; within it, fly on while the view turns
    FOLLOW_ANGLE = 50.
    # A seed this near is passed on the current line, the view already turns to the next one
    PASS = 3.

    def _follow(self, here, seed, camera, rise, now):
        """
        One frame of flying seed to seed. The courses are smooth (no turn over 60 degrees on the six open ones) and
        need 2-6 m/s on average at 8-9 m/s of cruise: straight lines, the view as the wheel, no circle.
        """
        speed = OCR_SPEED.ocr_single_line(self.ui.device.image) / 100.
        if not 0. <= speed <= 30.:
            speed = math.hypot(*self.velocity)
        self.speed = speed
        # The measured direction of travel, at the speed on the HUD, over the lag
        travel = math.hypot(*self.velocity)
        lead = self.LAG * min(1., speed / travel) if travel > 1. else 0.
        ahead = here[0] + self.velocity[0] * lead, here[1] + self.velocity[1] * lead
        goal = self._waypoint(here, seed)
        planar = math.dist(ahead, goal)
        rate = self.altitude.climb if rise > 0 else self.altitude.dive
        climb = max(0., abs(rise) - self.LEVEL) / rate
        level = abs(rise) <= 1.6
        after = self.seeds[self.index + 1] if self.index + 1 < self.total else None
        passing = planar <= self.PASS and level and speed > 3. and not self.detour
        aim = bearing(ahead, after if passing and after is not None else goal)
        view = (camera + GotoController.CONE_OFFSET) % 360
        error = angle_diff(aim, view)
        # The view first, the stick then pushes along the new one
        turned = ''
        if abs(error) > 8. and planar > 1.2 and (self.view is None or now - self.view >= .4):
            degree = max(-126., min(126., error))
            self.stick.camera_turn(degree)
            self.camera.camera = (camera + degree) % 360
            self.camera.pending = []
            self.view = now
            turned = '+view'
            view = self.stick.camera
        if planar <= 1.2 and not passing:
            # Over or under it: stay and let the height come
            self.stick.release()
            mode = 'hold'
        elif abs(error) > self.FOLLOW_ANGLE and not passing:
            self.stick.release()
            mode = 'face'
        elif climb > planar / CRUISE + .3 and not passing and not self.detour:
            # It would be passed over or under: climb here, fly once the height comes in time
            self.stick.release()
            mode = 'climb'
        else:
            if self.stick.point is None:
                self.stall = None
            elif self.stall is None or math.dist(self.stall[1], here) > 1.:
                self.stall = now, here
            elif now - self.stall[0] > self.STALL + .8:
                self._escape(here, seed, rise, now)
                return 'stall'
            push = aim
            if self.escape is not None and now < self.escape[0]:
                push = (aim + self.escape[2]) % 360
            self.stick.steer((view + max(-60., min(60., angle_diff(push, view)))) % 360)
            mode = 'pass' if passing else 'fly'
        return f'{mode}{turned} s={speed:.1f} yaw={camera:.0f} err={error:+.0f}'

    def _next_turn_margin(self, seed, speed):
        """
        Extra slowing distance before a seed where the course turns hard to the next one, metres: a
        sharp turn after the pickup is the next seed's wide pass. Straight on, keep the speed.
        """
        if self.index + 1 >= self.total or self.previous is None:
            return 0.
        after = self.seeds[self.index + 1]
        turn = abs(angle_diff(bearing(seed, after), bearing(self.previous[1], seed)))
        if turn < self.TURN_SLOW:
            return 0.
        return speed * min(1., (turn - self.TURN_SLOW) / 60.)

    def _waypoint(self, here, seed):
        """The next point of a planned way round an obstacle, else the seed."""
        while self.detour and math.dist(here, self.detour[0]) < 1.5:
            self.detour.pop(0)
        return self.detour[0] if self.detour else seed[:2]

    def _walk(self):
        nav_walk = getattr(self.ui, 'nav_walk', None)
        if not callable(nav_walk):
            return None
        try:
            return nav_walk(getattr(self.ui.minimap, 'plane', None))
        except Exception as e:
            logger.warning(f'T02: no walk grid: {e}')
            return None

    def _plan_detour(self, here, seed):
        """
        PL10041 17:31:48-32:41: stuck 50 s at the fallen trunk 12 m before orb 7. The walk grid has the
        way: along the water channel under the trunk, (-56.0,-361.2) and (-55.8,-359.7). Low seeds by
        an obstacle follow the planned ground or water way at the seed's height.
        """
        walk = self._walk()
        if walk is None:
            return False
        path = walk.plan(here, seed[:2])
        points = [tuple(p) for p in path.points[:-1] if math.dist(p, here) > 1.5]
        straight = math.dist(here, seed[:2])
        length = sum(math.dist(a, b) for a, b in zip((here, *path.points), path.points))
        # 20:16:57-18:31: from (-56.8,-367.3) the grid line is open water, yet the bank stops the rider
        # at z=-361; the planned way keeps to x=-55.8. Take it when it leaves the straight line.
        off = max((_line_distance(p, here, seed[:2]) for p in points), default=0.)
        if path.status not in ('mesh', 'grid') or off < .8 or length > 3. * straight + 10.:
            return False
        self.detour = points
        logger.info(f'T02: way round to seed {self.index + 1} via {points}')
        return True

    def _escape(self, here, seed, rise, now):
        """
        PL20134: the stick held from the countdown did not move the rider, press it again.
        PL10041: the rider stuck in the canopy of the tree over the river, and PL20039 between
        a roof and a tree. Then try the seed's side vertically, the other side, and both sides.
        """
        self.stalls += 1
        self.stall = None
        self.stick.release()
        if not self.escapes:
            # In 700 stalls of the rounds from 12-16 to 12-24 the climb freed her 169 times of 206, the grid's way round
            # 22 of 24, pressing again 38 of 283, a step aside 8 of 189 and down 1 of 23. So up well over the obstacle
            # first (PL10117 12-20 12:24-27: 150 s against a tree or rock 35 m before orb 4 that the grid does not
            # have), then the grid's way, press again, aside, and the seed's side vertically, decided before the first
            # move changes the estimate. A stick held from the countdown (PL20134) is pressed again first.
            towards = 1 if rise >= 0 else -1
            self.escapes = [(1, 0., self.ESCAPE_CLIMB), 'detour', (0, 0.), (0, 70.), (towards, 0.), (0, -70.)]
            if len(self.trail) < 3:
                self.escapes.insert(0, (0, 0.))
            if not self.ui.is_flying():
                # On the ground: no climbing, the grid's way round once pressing again failed
                self.escapes = [(0, 0.), 'detour', (0, 70.), (0, -70.)]
        step = self.escapes.pop(0)
        if step == 'detour':
            if self._plan_detour(here, seed):
                self.escape = None
                return
            if not self.escapes:
                self.escape = None
                return
            step = self.escapes.pop(0)
        self._begin(step, here, seed, now)
        logger.info(f'T02: no planar motion towards seed {self.index + 1} at {here}, '
                    f'press again, vertical {step[0]}, aside {step[1]:.0f}')

    def _begin(self, step, here, seed, now):
        """Start a step of an escape: (vertical input, steering offset, metres past the higher or lower of the two)"""
        vertical, offset = step[:2]
        size = step[2] if len(step) > 2 else self.ESCAPE_HEIGHT
        if not self.ui.is_flying():
            vertical = 0
        # A vertical step goes `size` past the higher (lower) of the rider and the seed: 1.2 s of climb
        # after a dive the wrong way only came back to the seed's height, under the canopy
        if vertical > 0:
            target = max(self.altitude.height, seed[2]) + size
        elif vertical < 0:
            target = min(self.altitude.height, seed[2]) - size
        else:
            target = None
        duration = max(3., size / self.altitude.climb + 1.) if vertical else 1.2
        self.back = 0.
        if vertical > 0 and size == self.ESCAPE_CLIMB:
            self.back = now + self.ESCAPE_BACK
            duration += self.ESCAPE_BACK + self.ESCAPE_SIDE
            self.overs += 1
        self.escape = (now + duration, vertical, offset, here, target) if vertical or offset else None

    def _climb_back(self, here, seed, now):
        """
        The climb over an obstacle: back from it first, then straight up without the stick.

        Returns:
            bool: If the stick is taken care of on this look
        """
        if not self.back or self.escape is None or now >= self.escape[0]:
            self.back = 0.
            return False
        self.stall = None
        away = math.dist(here, seed[:2]) - math.dist(self.escape[3], seed[:2])
        if now >= self.back + self.ESCAPE_SIDE or away >= self.BACK_FREE:
            self.stick.release()
            return True
        aim = (bearing(here, seed) + 180.) % 360
        if now < self.back:
            self.stick.steer(aim)
        else:
            # Not coming back against the view: round to the side
            self._steer(aim)
        return True

    def _escape_rise(self, here, seed, rise, now):
        """
        Vertical input while getting free: the escape's own, then hold the new height until 6 m closer to the seed than
        where it stalled, past the obstacle, or OVER_NEAR from the seed. The second time all the way: the obstacle
        reaches further than that.
        """
        if self.escape is None:
            return rise
        until, vertical, _, origin, target = self.escape
        if now < until:
            if not vertical:
                return rise
            # No planar stall while on the way up or down, nor right after
            self.stall = None
            gap = target - self.altitude.height
            if gap * vertical > .5:
                return gap
            # There: hold it from here on
            until = now
            self.escape = (now, vertical, self.escape[2], origin, target)
        planar = math.dist(here, seed[:2])
        near = self.LEVEL + .4 if self.overs > 1 else min(self.OVER_NEAR, math.dist(origin, seed[:2]) - 6.)
        if vertical and now < until + 5. and planar > near:
            return 0.
        self.escape = None
        return rise

    def run(self):
        """
        Returns:
            bool: If every seed was counted, or the HUD went on the last one. Inputs are released.
        """
        try:
            return self._run()
        finally:
            self._release()

    def _run(self):
        ui, stick, total = self.ui, self.stick, self.total
        lost = Timer(self.LOST)
        grounded = Timer(1.5, count=2)
        # Looks in a row, and seconds: a HUD that is hard to read over bright water is so for more than one quick look
        inactive = Timer(1., count=1)
        away = Timer(1.5, count=self.AWAY - 1)
        self.last = self.timer.current_time()
        for _ in ui.loop(skip_first=False):
            now = self.timer.current_time()
            dt = now - self.last
            self.last = now
            if .02 <= dt <= 1.5:
                self.frame = .7 * self.frame + .3 * dt
            self._account(now)
            if self.timer.reached():
                logger.warning(f'T02: out of time at {self.index}/{total}')
                return False
            if ui.appear(POPUP_CONFIRM) or ui.is_field_combat():
                return False
            if not ui.is_in_main():
                # PL12081, 09:12:25: the HUD went on the last pickup, then the level-up banner. PL10053:
                # the CHALLENGE CLEARED screen. The caller waits for the world and checks the chests.
                if ui.appear(MG_RACE_CLEARED) or (inactive.started() and self.index >= total - 1 and self._near_last()):
                    self._release()
                    return True
                # PL10117 04:59:34: one frame off the world HUD 7 s into the round ended the pilot, and the
                # race ran on unflown for 2:50. Leave only on a few such frames in a row.
                if not away.start().reached():
                    self._release()
                    continue
                return False
            away.clear()
            if not _active(ui) and not _clock_running(ui):
                # The HUD goes when the last seed registers. Anything else is a failure. PL20041,
                # 07:35:53: the HUD check missed twice over bright water while the clock showed 00:40.
                self._release()
                if inactive.start().reached():
                    # The last two seeds can go in one frame gap, the counter never read in between
                    return self.index >= total - 2 and self._near_last()
                continue
            inactive.clear()
            # A flight course cannot be finished on the ground: the mount landed or ran out of stamina.
            # Take off again rather than leave the round, it counts once the clock ends.
            if self.course.kind != 1 or ui.is_flying():
                grounded.clear()
            elif grounded.start().reached():
                logger.warning(f'T02: landed on a flight course at {self.index}/{total}, taking off')
                self._release()
                grounded.clear()
                if not ui.fly_takeoff(climb_s=0, heading=bearing(self.previous[1], self.seeds[self.index])
                                      if self.previous else None):
                    logger.warning('T02: no take-off, staying in the round')
                continue
            fix = ui.minimap.update(ui.device.image, rotation=False)
            valid = (fix.position is not None and fix.local and fix.similarity >= .68 and fix.inlier >= .42)
            planar = math.dist(fix.position, self.seeds[self.index][:2]) if valid else None
            if self._counter_due(planar) and self._count(_score(ui, total), now):
                self.picked = now
                logger.info(f'T02: HUD {self.index}/{total} in {now:.1f}s, height {self.altitude.height:.1f}m')
                if self.index >= total:
                    return True
                if self.index + 1 in self.course.climbs and self.previous is not None and ui.is_flying():
                    logger.info(f'T02: something stands before seed {self.index + 1}, climbing over it')
                    self.stick.release()
                    self._begin((1, 0., self.ESCAPE_CLIMB), self.previous[1], self.seeds[self.index], now)
            camera = self.camera.update(fix.camera, now) if valid else None
            if not valid or camera is None:
                self._release()
                self.previous = None
                self.places = []
                if lost.start().reached():
                    # Hold still until the minimap reads again, the round runs on regardless
                    logger.warning(f'T02: lost the position at {self.index}/{total}')
                    lost.clear()
                continue
            lost.clear()
            ui.device.stuck_record_clear()
            stick.camera = (camera + GotoController.CONE_OFFSET) % 360
            here = fix.position
            self._measure_speed(now, here)
            self.previous = now, here
            seed = self.seeds[self.index]
            planar = math.dist(here, seed[:2])
            marker = None
            if planar <= 45.:
                # Far off the range adds little to the row, read it on every other frame only
                ranged = planar <= self.RANGE_NEAR or self.unread % 2 == 0
                marker = self._pick(read_markers(ui.device.image, ranged=ranged), here, seed, camera)
                seen = None if marker is None else self._marker_camera(here, seed, marker, camera)
                if seen is not None:
                    # Steer by the marker: the view's yaw it shows beats the cone's
                    camera = self.camera.camera = seen
                    stick.camera = (camera + GotoController.CONE_OFFSET) % 360
                # Along the camera's view, negative behind the rider
                forward = planar * math.cos(math.radians(angle_diff(bearing(here, seed), camera)))
                if (marker is not None and self.picked is not None and now - self.picked <= .8
                        and forward + CAMERA_BACK >= 4. and abs(self.altitude.height - self.altitude.anchored) < 1.):
                    self.altitude.calibrate(marker, max(0., forward), seed)
                self.altitude.measure(seed, planar, marker, forward, now)
            self._missed(seed, planar, marker, now)
            self._ceiling(here, marker, now)
            rise = seed[2] - self.altitude.height
            steer = self._escape_rise(here, seed, rise, now)
            escaping = self.escape is not None and now < self.escape[0] and bool(self.escape[1])
            crossing = self.escape is not None and bool(self.escape[1])
            if not crossing and self._probe(seed, planar, marker, now, here, camera):
                mode = 'probe'
            elif FOLLOW and self.course.kind == 1 and ui.is_flying():
                mode = self._follow(here, seed, camera, steer, now)
            elif self._climb_back(here, seed, now):
                mode = 'back' if now < self.back else 'over'
            elif self._leave_orbit(here, seed, now, math.hypot(*self.velocity)):
                # Straight on along the view, out of the circle
                self._steer(self.stick.camera, run=True)
                mode = 'leave'
            elif (halting := self._halting(here, seed, camera, now)) is not None:
                mode = halting
            else:
                turned = self._turn_view(here, seed, camera, now)
                mode = self._steer_planar(here, seed, rise, now) + ('+view' if turned else '')
            if mode != 'probe':
                self._steer_vertical(steer, hold=escaping, near=planar < self.NEAR)
            logger.info(f'T02 pilot {self.index}/{total} dt={dt:.2f} P={here} h={planar:.1f}m '
                        f'y={self.altitude.height:.1f} rise={rise:+.1f} '
                        f'M={None if marker is None else (marker.x, marker.y, marker.metres)} {mode} v={self.vertical}')
        return False

    def _missed(self, seed, planar, marker, now):
        """
        Through the pickup sphere by the estimate but no count: the estimate is wrong. Decide when
        the rider leaves the sphere, or stays in it, after the counter had time to change.
        """
        rise = seed[2] - self.altitude.height
        inside = planar <= PICKUP and math.hypot(planar, rise) <= PICKUP
        if inside and self.inside is None:
            self.inside = now
        if self.inside is None:
            return
        if now - self.inside < (self.MISS if inside else self.COUNT_LAG):
            if not inside:
                self.inside = None
            return
        self.inside = None
        # The marker on an edge of the view gives the side. Without it, search both sides in turn,
        # further each time.
        self.misses += 1
        gap = math.sqrt(max(0., PICKUP ** 2 - min(planar, PICKUP) ** 2)) + .5 * self.misses
        if marker is not None and (marker.bottom or marker.top):
            above = marker.bottom
        else:
            above = self.misses % 2 == 1
        self.altitude.height = seed[2] + gap if above else seed[2] - gap
        logger.info(f'T02: no count at seed {self.index + 1}, '
                    f'rider taken as {gap:.1f}m {"above" if above else "below"} it')

    def _near_last(self):
        if self.previous is None:
            return False
        # The HUD goes on the frame of the last pickup, a frame or two after the last fix, which
        # at full speed on a slow frame is 15-20 m before the seed
        reach = max(20., 5. + 2. * self.frame * math.hypot(*self.velocity))
        return math.dist(self.previous[1], self.seeds[-1][:2]) <= reach


def fly_course(ui, course, timer, stick, *, index=0, height=None):
    return Pilot(ui, course, timer, stick, index=index, height=height).run()
