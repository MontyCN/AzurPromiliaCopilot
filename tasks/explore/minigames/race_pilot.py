"""T02: fly a course seed by seed in three dimensions.

The minimap gives the place and the yaw of the view, the game data every seed and ring in (x, z, height), the counter
how many seeds are taken. Between two pictures the model of the mount (race_motion) carries place, direction, speed and
height on, with the inputs on their way, and every look it flies some thirty ways through the next three places ahead
and sends the first inputs of the soonest.

The height is the one quantity the screen does not show. The model knows it for as long as it knows the inputs. The blue
marker over the next seed corrects it: it shows the range, so with the distance on the map the vertical gap, and its row
on the screen the side, a seed under the rider sits on the bottom edge of the view.

Up to 12-24 the pilot believed in a turning circle, a slower speed at a smaller push, a mount that does not turn back
against the view, and guessed the rates of the flight buttons. None of that is so (race_motion), and what it flew
against it, slow circles, brakes and pulses beside a seed, was most of the time of a round.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

import cv2
import numpy as np
from alasio.base.image.imfile import crop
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
from tasks.explore.minigames.race_motion import CRUISE, DELAY, Motion, best_inputs, wrap
from tasks.map.control.joystick import CONTACT_ACTION, FLY_DOWN_BUTTON, FLY_UP_BUTTON
from tasks.map.control.waypoint import GotoController
from tasks.map.resource.const import CAMERA_FOCAL
from tasks.map.resource.resource import angle_diff, bearing

MARKER_SEARCH = (0, 60, 1280, 640)
# A seed out of the view puts its marker on this ellipse, centre and half axes in px. Fitted on
# 27 attempts: y=132 at the top, 600 at the bottom centre, 552 at x=894, x=225 and x=1047 at the sides.
MARKER_EDGE = (640, 366, 418, 234)
FOCAL = CAMERA_FOCAL
MARKER_YAW = range(-15, 16, 3)
# The flight camera: pitch down, degrees, and distance behind the rider, metres
CAMERA_PITCH = 7.5
CAMERA_BACK = 6.
# A seed registers within this distance of the rider, in metres
PICKUP = 2.
# The mount's speed on the HUD in cm/s: 805-926, 1409 after a ring
OCR_SPEED = Digit((538, 514, 600, 540), name='OCR_T02_SPEED')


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


_SPEEDS = {}


def read_speed(image):
    """
    The speed on the HUD, m/s. OCR only for text not seen before: she flies at four speeds, and 116 looks of a round
    had four pictures of them.
    """
    key = (cv2.cvtColor(crop(image, OCR_SPEED.area, copy=False), cv2.COLOR_RGB2GRAY) > 240).tobytes()
    if key not in _SPEEDS:
        if len(_SPEEDS) >= 64:
            _SPEEDS.clear()
        _SPEEDS[key] = OCR_SPEED.ocr_single_line(image) / 100.
    return _SPEEDS[key]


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
    """
    Bounds of the unsigned vertical gap from a printed range and a planar distance, metres. The range is cut to whole
    metres: over 1,300 looks of 12-22 to 12-24 it was up to 1 m under the planar distance, and as good as never over it
    by more than the height explains.
    """
    low = metres ** 2 - (planar + .8) ** 2
    high = (metres + 1.) ** 2 - max(0., planar - .8) ** 2
    if high < 0.:
        return None
    return math.sqrt(max(0., low)), math.sqrt(high)


class Altitude:
    """
    Height of the rider. The model of the flight carries it on (Motion), a seed taken bounds it, and the marker
    corrects it: its row gives the side and a first value, its range bounds the gap.
    """

    # A seed counts within about this many metres above and below it
    TAKEN = 2.5

    def __init__(self, height):
        self.height = float(height)
        # Its variance, m²
        self.var = 1.
        self.anchored = self.height
        # Estimate before the last seed taken
        self.before = None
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

    def move(self, change, seconds):
        """What the model says for the time since the last picture"""
        self.height += change
        self.var = min(25., self.var + .1 * seconds + (.15 * change) ** 2)

    def anchor(self, height):
        """A seed taken: she is at its height, or nearly"""
        self.before = self.height
        self._take(height)

    def _take(self, height):
        self.height = self.anchored = min(max(self.height, height - self.TAKEN), height + self.TAKEN)
        self.var = min(self.var, 1.)
        self.ranged = self.jumped = None

    def correct(self, height):
        """The last seed taken was another one, at this height"""
        if self.before is None:
            return
        since = self.height - self.anchored
        self.height = self.before
        self._take(height)
        self.height += since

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
            # The error of the row's reading grows with the depth
            sigma = .4 + (forward + CAMERA_BACK) * 20. / FOCAL
            gain = self.var / (self.var + sigma ** 2)
            self.height += gain * (target - rise - self.height)
            self.var *= 1. - gain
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

def marker_place(here, seed, rise, camera):
    """
    Where the marker of a seed `rise` metres over the rider is drawn, in half axes of MARKER_EDGE from its centre.
    Out of the view it sits on that ring, a seed behind the camera on its true side. Over 126 frames of eight recorded
    rounds the middle error is 0.09.
    """
    yaw, pitch = math.radians(camera), math.radians(CAMERA_PITCH)
    dx, dz = seed[0] - here[0], seed[1] - here[1]
    forward = dx * math.sin(yaw) + dz * math.cos(yaw) + CAMERA_BACK
    side = dx * math.cos(yaw) - dz * math.sin(yaw)
    depth = forward * math.cos(pitch) - rise * math.sin(pitch)
    up = forward * math.sin(pitch) + rise * math.cos(pitch)
    cx, cy, a, b = MARKER_EDGE
    scale = FOCAL / max(abs(depth), .3)
    u, v = (640 + scale * side - cx) / a, (360 - scale * up - cy) / b
    radius = math.hypot(u, v)
    return (u / radius, v / radius) if radius and (depth <= 0 or radius > 1.) else (u, v)


def marker_error(marker, here, seed, camera):
    """
    How far off the marker is drawn from the place of this seed at the printed range, over or under the rider. The
    range is cut to whole metres, and the view may read up to 15 degrees off: straight behind the camera the marker
    changes sides within a few degrees.
    """
    planar = math.dist(here, seed[:2])
    rises = {math.sqrt(max(0., (marker.metres + part) ** 2 - planar ** 2)) for part in (0., .5, 1.)}
    cx, cy, a, b = MARKER_EDGE
    seen = (marker.x - cx) / a, (marker.y - cy) / b
    error = min(math.dist(marker_place(here, seed, rise, camera + off), seen)
                for rise in rises | {-rise for rise in rises} for off in MARKER_YAW)
    # A range shorter than the planar distance is not that seed's either
    return error + .15 * max(0., planar - marker.metres - 1.)


def _line_distance(point, a, b):
    """Distance of a point from the segment a-b, planar metres."""
    dx, dz = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dz * dz
    t = 0. if not length else max(0., min(1., ((point[0] - a[0]) * dx + (point[1] - a[1]) * dz) / length))
    return math.dist(point, (a[0] + t * dx, a[1] + t * dz))


def closest(a, b, point):
    """Distance of a place from the way between two others, metres"""
    way, off = [q - p for p, q in zip(a, b)], [q - p for p, q in zip(a, point)]
    length = sum(w * w for w in way)
    t = 0. if not length else max(0., min(1., sum(w * o for w, o in zip(way, off)) / length))
    return math.dist(point, [p + t * w for p, w in zip(a, way)])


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


def fly_pulse(device, direction, seconds):
    """Press a flight button for a measured time, shorter than a frame."""
    button = FLY_UP_BUTTON if direction > 0 else FLY_DOWN_BUTTON
    TouchBuilder(device, contact=CONTACT_ACTION).down(*button).commit().wait(int(seconds * 1000)).up().commit().send()


class Pilot:
    """Fly through every remaining seed of a course. The counter decides which seed is next."""

    # Planar distance and height tolerance at a seed, metres
    LEVEL = .8
    # Seconds without planar motion while steering before pressing the stick again, then climbing
    STALL = 1.2
    # Seconds without a place on the minimap flown by the model, then she stands still, and until that is reported
    BLIND = 1.2
    LOST = 3.
    # Read the counter, and the marker's range, on every frame this close to the seed, planar metres
    COUNT_NEAR = 10.
    RANGE_NEAR = 25.
    # Turn the camera to a seed this far off the view, at most once per VIEW_INTERVAL seconds,
    # within 3 m of it only when behind
    VIEW_ANGLE = 35.
    VIEW_BEHIND = 110.
    VIEW_INTERVAL = 1.2
    # A counter jump of more than one needs the rider this close to its last seed, metres; LOWER frames
    # of a lower count correct a booked misread
    JUMP_NEAR = 25.
    LOWER = 3
    # Seconds a jump of the counter, and a lower count, have to be read for
    JUMP_TIME = .6
    LOWER_TIME = 1.2
    # The marker is another seed's: within SHOWN_FIT of its place and further off that of the seed flown to by SHOWN_OFF
    # (marker_error), on SHOWN_READS readings, two of three in SHOWN_WINDOW seconds, over SHOWN_TIME seconds
    SHOWN_FIT = .2
    SHOWN_OFF = .25
    SHOWN_READS = 3
    SHOWN_TIME = .4
    SHOWN_WINDOW = 1.5
    # Frames in a row off the world HUD before leaving the round
    AWAY = 3
    # How far past the seed's height a vertical escape goes, metres; ESCAPE_CLIMB for the climb over an
    # obstacle the grid does not know (a tree, a rock)
    ESCAPE_CLIMB = 15.
    ESCAPE_HEIGHT = 5.
    # The other side of the seed is only tried with less than this to its height, metres
    NEAR_GAP = 6.

    def __init__(self, ui, course, timer, stick, *, index=0, height=None):
        self.ui, self.course, self.timer, self.stick = ui, course, timer, stick
        self.seeds = course.seeds
        # The seeds taken, in the order they were, as many as the counter reads
        self.taken = list(range(index))
        # (when, seeds it fits) of the last readings of a marker that is not the seed flown to
        self.shown = []
        if height is None:
            height = course.seeds[index - 1][2] if index else course.start[2]
        # Seeds with a ring round them, and the rings on the way to a seed
        self.ringed, self.loose = self._rings()
        self.altitude = Altitude(height)
        self.camera = CameraFilter()
        self.motion = Motion()
        self.vertical = 0
        self.previous = None
        self.pending = None
        self.pending_since = self.lower_since = 0.
        # (seed, when) she went through by the estimate, the counter does not show it yet
        self.passed = None
        # When the speed was read last
        self.clocked = -math.inf
        self.misses = 0
        self.stall = None
        self.stalls = 0
        # Planned way round an obstacle to the seed (x, z, height)
        self.detour = []
        # (until, vertical input, steering offset, where it stalled) while getting free of an obstacle
        self.escape = None
        # Steps left in the current escape cycle
        self.escapes = []
        self.frame = .4
        self.last = None
        self.view = None
        # Lower counter readings in a row, and their value
        self.lower, self.lowered = 0, None
        # Frames since the counter was read
        self.unread = 0
        # Where it flew, a place every 2 m, and (since when, where, range, button) of a height that does not change
        self.trail = []
        self.pressed = None

    def _rings(self):
        places = [self.course.start, *self.seeds]
        ringed, loose = set(), {}
        for ring in self.course.rings:
            near = min(range(self.total), key=lambda i: math.dist(ring, self.seeds[i]))
            if math.dist(ring, self.seeds[near]) <= self.REACH:
                ringed.add(near)
                continue
            more, leg = min((math.dist(a, ring) + math.dist(ring, b) - math.dist(a, b), i)
                            for i, (a, b) in enumerate(zip(places, self.seeds)))
            if more <= self.ROUND:
                loose.setdefault(leg, []).append(ring)
        return ringed, {i: sorted(r, key=lambda p: math.dist(p, places[i])) for i, r in loose.items()}

    @property
    def total(self):
        return len(self.seeds)

    @property
    def count(self):
        return len(self.taken)

    @property
    def left(self):
        """The seeds not taken yet, in the order of the course"""
        return [i for i in range(self.total) if i not in self.taken]

    @property
    def index(self):
        """
        The seed to fly to: the first one not taken, the marker shows it. Every seed of the course can be taken at any
        time and the counter only says how many are. 10041 12-24 15:45:46: seed 14 passed at 3.7 m without a count, seed
        15 taken 0.4 s later as the fourteenth, and the pilot looked for it again for 36 s with the marker at seed 14,
        11 m away. 20118 lost four rounds the same way.
        """
        return next(iter(self.left), self.total)

    @property
    def after(self):
        """The seed to fly to once the next one is taken, None at the last one"""
        return next((self.seeds[i] for i in self.left[1:]), None)

    def _count(self, score, now):
        """
        Book the counter: one more at once, a larger jump only when read twice and the rider is by its
        last seed. PL20040 10:10:24: 1/15 read as 10/15 on two frames 1 s into the round, and the pilot
        flew for seed 11, 168 m off, while the counter showed 1/15 for the rest of the round. A lower
        count read on LOWER frames in a row corrects a booked misread.
        """
        if score is not None and score < self.count:
            if score != self.lowered:
                self.lower, self.lower_since = 0, now
            self.lower += 1
            self.lowered = score
            if self.lower >= self.LOWER and now - self.lower_since >= self.LOWER_TIME and score >= 1:
                logger.warning(f'T02: counter reads {score}/{self.total} under {self.count}, taking it')
                self.taken, self.lower, self.lowered = self.taken[:score], 0, None
                self.shown = []
                self.detour, self.escape, self.escapes = [], None, []
            return False
        self.lower, self.lowered = 0, None
        if score is None or score <= self.count or score > self.total:
            self.pending = None
            return False
        if score != self.count + 1:
            if score != self.pending:
                self.pending, self.pending_since = score, now
                return False
            if now - self.pending_since < self.JUMP_TIME:
                return False
            took = self.left[:score - self.count]
            if self.previous is not None and math.dist(self.previous[1], self.seeds[took[-1]][:2]) > self.JUMP_NEAR:
                # Read twice, yet nowhere near the seed it would have just taken
                self.pending = None
                return False
        else:
            # Very likely the next one. If it was not, the marker tells (_other_seed)
            took = [self.index]
        self.pending = None
        self.taken += took
        self.shown = []
        self.altitude.anchor(self.seeds[took[-1]][2])
        self.passed = None
        self.misses = 0
        self.stalls = 0
        self.escapes = []
        self.escape = None
        self.detour = []
        return True

    def _errors(self, marker, here, camera):
        """marker_error of every seed it can be. Those before the one shown are all taken, so not one far ahead"""
        return {i: marker_error(marker, here, self.seeds[i], camera) for i in range(min(self.count + 1, self.total))}

    def _other_seed(self, markers, here, camera, now):
        """
        The marker always shows the first seed not taken. Where it is drawn and its range tell which one that is, at
        any height of the rider: a seed taken for counted is still there, or the one flown to is gone.

        Returns:
            bool: If the marker on this look is another seed's
        """
        markers = [m for m in markers if m.metres is not None]
        if len(markers) != 1:
            return False
        off, fits = {}, set()
        first = marker_error(markers[0], here, self.seeds[self.index], camera)
        if first >= self.SHOWN_OFF:
            off = self._errors(markers[0], here, camera)
            fits = {i for i, e in off.items() if e <= min(self.SHOWN_FIT, first - self.SHOWN_OFF)}
        self.shown = [(t, f) for t, f in self.shown if now - t <= self.SHOWN_WINDOW] + [(now, fits)]
        for i in sorted(fits, key=off.get):
            looks = [t for t, f in self.shown if i in f]
            if (len(looks) >= self.SHOWN_READS and now - looks[0] >= self.SHOWN_TIME
                    and 3 * len(looks) >= 2 * sum(t >= looks[0] for t, _ in self.shown)):
                self._shows(i)
                break
        return bool(fits)

    def _shows(self, i):
        """The marker is at seed `i`: every seed before it is taken, it is not, another one was instead"""
        count, first = self.count, self.index
        later = [k for k in self.taken if k > i]
        if len(later) < count - i:
            place = self.previous[1] if self.previous is not None else self.seeds[i][:2]
            later += sorted((k for k in range(i + 1, self.total) if k not in later),
                            key=lambda k: (k != first, math.dist(place, self.seeds[k][:2])))
        later = later[:count - i]
        new = [k for k in later if k not in self.taken]
        self.taken = [*range(i), *later]
        if new:
            self.altitude.correct(self.seeds[new[-1]][2])
        logger.info(f'T02: the marker shows seed {i + 1}, not {first + 1}, taken instead: '
                    f'{", ".join(str(k + 1) for k in later) or "none"}')
        self.shown = []
        self.pressed = self.stall = self.passed = None
        self.misses = self.stalls = 0
        self.detour, self.escape, self.escapes = [], None, []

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

    def _set_vertical(self, want):
        if want == self.vertical:
            if want:
                self.stick.action_keepalive()
            return
        self.stick.fly_vertical_release()
        if want > 0:
            self.stick.fly_up_hold()
        elif want < 0:
            self.stick.fly_down_hold()
        self.motion.send(self.timer.current_time(), button=want)
        self.vertical = want

    def _pulse(self, button, seconds):
        """A flight button pressed for a time shorter than a look: the touch itself measures it"""
        self._set_vertical(0)
        now = self.timer.current_time()
        fly_pulse(self.ui.device, button, seconds)
        self.motion.send(now, button=button)
        self.motion.send(now + seconds, button=0)

    def _push(self, direction):
        """The stick towards a world direction, by the view as it is when the push takes effect"""
        now = self.timer.current_time()
        self.stick.camera = view = self.motion.view_at(now + DELAY + .1)
        self.stick.steer(direction % 360)
        self.motion.send(now, stick=wrap(direction - view))

    # How near a ring gives its speed, metres, and the seconds between two readings of the speed
    RING_NEAR = 2.
    CLOCK = .5

    def _read_speed(self, here, now):
        """
        The rings are known, the HUD shows what they gave: 8.05 to 9.26 m/s, half as much again after a ring, and
        anything while she starts or stops.
        """
        place = *here, self.altitude.height
        if any(math.dist(place, ring) <= self.RING_NEAR for ring in self.course.rings):
            self.motion.ringed = now
        if now - self.clocked < self.CLOCK or self.stick.point is None:
            return
        self.clocked = now
        self.motion.clock(read_speed(self.ui.device.image), now)

    def _let_go(self):
        self.stick.release()
        self.motion.send(self.timer.current_time(), stick=None)

    def _release(self):
        self._let_go()
        self._set_vertical(0)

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
                self.detour = [(*back, self.altitude.height)]
                self.trail = []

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
        after = self.after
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
                here_gap = abs(marker.metres + .5 - math.hypot(planar, seed[2] - height))
                after_gap = abs(marker.metres + .5 - math.hypot(math.dist(here, after[:2]), after[2] - height))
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

    def _turn_view(self, here, seed, camera, now):
        """
        The view towards the seed, so that its marker shows how high it is. The mount flies any way off the view, and
        the turn takes her along: the stick is pushed by the view.
        """
        target = self._waypoint(here, seed)
        error = angle_diff(bearing(here, target), camera)
        distance = math.dist(here, target)
        limit = self.VIEW_ANGLE if distance >= 3. else self.VIEW_BEHIND
        if (abs(error) <= limit or distance < .5
                or (self.view is not None and now - self.view < self.VIEW_INTERVAL)):
            return None
        degree = max(-126., min(126., error))
        begun = self.timer.current_time()
        self.stick.camera_turn(degree)
        self.motion.turn_view(begun, degree)
        self.view = now
        # Expect the view where the turn should have put it. PL10053 17:35:15-45: taking the next cone
        # reading as it came, misread or flipped by 110-150 degrees, set off the next 90 degree turn,
        # round and round 25-38 m from orb 4 for 30 s. A reading far off it needs AGREE frames.
        self.camera.camera = (camera + degree) % 360
        self.camera.pending = []
        self.stall = None
        return True

    # A seed counts from this near for the plan, metres: .4 m of the fix and .5 m of the height are kept off 3 m
    REACH = 2.4
    # And a ring, which gives the speed
    THROUGH = 1.7
    # Metres of a way round for a ring that stands on the way to a seed
    ROUND = 4.
    # Longest pulse of a flight button, seconds: she flies blind in it
    PULSE = .25
    # Metres over the top of an obstacle
    CLEAR = 1.5
    # Metres over or under a seed it is tried next, when it was passed without a count
    SEARCH = (0., 0., 2.5, -2.5, 5., -5., 0.)
    # Seconds until the counter shows a seed
    COUNTED = .8

    def _route(self, here, place):
        """
        Args:
            here: Place on the picture (x, z)
            place: Place and height when the next inputs take effect

        Returns:
            list: The next up to three places to pass (x, z, height, how near)
        """
        self._waypoint(here, self.seeds[self.index])
        if self.detour:
            return [(*p, self.REACH) for p in (*self.detour, self.seeds[self.index])][:3]
        left = self.left[:4]
        if len(left) > 1 and (self.passed is not None and self.passed[0] == self.index
                              or closest((*here, self.altitude.height), place, self.seeds[left[0]]) <= self.REACH):
            # Through it already, only the counter does not show it yet
            left = left[1:]
        route, start = [], here
        aside = self.SEARCH[min(self.misses, len(self.SEARCH) - 1)]
        for i in left:
            seed = self.seeds[i]
            route += self._over(start, seed, self.altitude.height if start is here else -math.inf)
            for ring in self.loose.get(i, ()):
                if start is not here or math.dist(here, seed[:2]) > math.dist(ring[:2], seed[:2]) + 1.:
                    route.append((*ring, self.THROUGH))
            height = seed[2] + (aside if i == self.index else 0.)
            route.append((*seed[:2], height, self.THROUGH if i in self.ringed else self.REACH))
            start = seed
        return route[:3]

    def _over(self, start, seed, height):
        """The way over what stands between two places: up where the climb is free, down on the other side"""
        for obstacle in self.course.obstacles:
            if obstacle.between(start, seed):
                up, down = ((*obstacle.place(p), obstacle.top + self.CLEAR, self.CLEAR) for p in (start, seed))
                return [down] if height >= obstacle.top + .5 else [up, down]
        return []

    def _fly(self, here, seed, now):
        """The inputs that bring her through this seed and the next ones soonest, tried out on the model of the mount"""
        if self.stick.point is None:
            self.stall = None
        elif self.stall is None or math.dist(self.stall[1], here) > 1.:
            self.stall = now, here
        elif now - self.stall[0] > self.STALL:
            obstacle = next((o for o in self.course.obstacles if o.between(here, seed)), None)
            if obstacle is not None and self.altitude.height > obstacle.top - 6.:
                # Against it, so she is lower than believed
                self.altitude.height, self.altitude.var, self.stall = obstacle.top - 6., 9., None
                return 'against'
            self._escape(here, seed, seed[2] - self.altitude.height, now)
            return 'stall'
        sent = self.timer.current_time()
        state = self.motion.ahead(self.altitude.height, sent + DELAY - self.motion.time)
        targets = self._route(here, state[:3])
        push, button, _ = best_inputs(state, self.motion.cruise, targets,
                                      [(o.a, o.b, o.top) for o in self.course.obstacles])
        if push is None:
            self._let_go()
        else:
            self._push(push)
        self._lift(button, targets[0][2])
        return 'wait' if push is None else 'fly'

    def _lift(self, button, height):
        """A flight button for this look, or as long as it takes to come to rest at a height"""
        if button:
            want, seconds = self.motion.press(self.altitude.height, self.timer.current_time(), height)
            if want != button:
                button = 0
            elif seconds < min(self.frame, self.PULSE):
                self._pulse(button, max(.06, seconds))
                return
        self._set_vertical(button)

    def _get_free(self, here, seed, now):
        """On the way out of an obstacle: beside the way to the seed, and well past its height, no matter how far"""
        rise = self._escape_rise(here, seed, seed[2] - self.altitude.height, now)
        aside = self.escape[2] if self.escape is not None and now < self.escape[0] else 0.
        self._push(bearing(here, self._waypoint(here, seed)) + aside)
        self._set_vertical(0 if abs(rise) <= self.LEVEL or not self.ui.is_flying() else 1 if rise > 0 else -1)
        return 'free'

    def _waypoint(self, here, seed):
        """The next point of a planned way round an obstacle, else the seed."""
        while self.detour and math.dist(here, self.detour[0][:2]) < 1.5:
            self.detour.pop(0)
        return self.detour[0][:2] if self.detour else seed[:2]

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
        self.detour = [(*p, seed[2]) for p in points]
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
        self._let_go()
        if not self.escapes:
            # A cycle: press again and a step aside (about 5 s), then straight up well over the obstacle,
            # the seed's side vertically, decided before the first move changes the estimate, the other
            # side and aside, and the walk grid's way round last. PL10117 12-20 12:24-27: 150 s against
            # a tree or rock 35 m before orb 4 that the grid does not have; the mount flies, height
            # clears it. PL12061 21:31:16: 12 m under orb 4, the other vertical side dove 8 m more.
            towards = 1 if rise >= 0 else -1
            self.escapes = [(0, 0.), (0, 70.), (1, 0., self.ESCAPE_CLIMB), (towards, 0.), (-towards, 0.),
                            (0, -70.), 'detour']
            if abs(rise) >= self.NEAR_GAP:
                self.escapes.remove((-towards, 0.))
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
        duration = max(3., size / CRUISE + 1.) if vertical else 1.2
        self.escape = (now + duration, vertical, offset, here, target) if vertical or offset else None
        logger.info(f'T02: no planar motion towards seed {self.index + 1} at {here}, '
                    f'press again, vertical {vertical}, aside {offset:.0f}')

    def _escape_rise(self, here, seed, rise, now):
        """
        Vertical input while getting free: the escape's own, then hold the new height until 6 m
        closer to the seed than where it stalled, past the obstacle, or 6 m from the seed.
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
        if vertical and now < until + 5. and planar > min(6., math.dist(origin, seed[:2]) - 6.):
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
        ui, total = self.ui, self.total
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
            if self.timer.reached():
                logger.warning(f'T02: out of time at {self.count}/{total}')
                return False
            if ui.appear(POPUP_CONFIRM) or ui.is_field_combat():
                return False
            if not ui.is_in_main():
                # PL12081, 09:12:25: the HUD went on the last pickup, then the level-up banner. PL10053:
                # the CHALLENGE CLEARED screen. The caller waits for the world and checks the chests.
                if ui.appear(MG_RACE_CLEARED) or (inactive.started() and self.count >= total - 1 and self._near_last()):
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
                    return self.count >= total - 2 and self._near_last()
                continue
            inactive.clear()
            # A flight course cannot be finished on the ground: the mount landed or ran out of stamina.
            # Take off again rather than leave the round, it counts once the clock ends.
            if self.course.kind != 1 or ui.is_flying():
                grounded.clear()
            elif grounded.start().reached():
                logger.warning(f'T02: landed on a flight course at {self.count}/{total}, taking off')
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
                logger.info(f'T02: HUD {self.count}/{total} in {now:.1f}s, height {self.altitude.height:.1f}m')
                if self.count >= total:
                    return True
            camera = None
            if valid:
                camera = self.camera.update(fix.camera, now)
            elif self.previous is not None and now - self.previous[0] <= self.BLIND:
                # The model knows where she is for a while
                camera = self.camera.camera
            swinging = self.motion.swinging(now)
            if swinging and camera is not None:
                # The cone shows where the view is on its way
                camera = (self.motion.view_at(now) - GotoController.CONE_OFFSET) % 360
                if valid and fix.camera is not None and abs(angle_diff(fix.camera, camera)) <= 25.:
                    camera = fix.camera
            if camera is None:
                self._release()
                self.previous = None
                if lost.start().reached():
                    # Hold still until the minimap reads again, the round runs on regardless
                    logger.warning(f'T02: lost the position at {self.count}/{total}')
                    lost.clear()
                continue
            lost.clear()
            ui.device.stuck_record_clear()
            before = None if self.motion.place is None else (*self.motion.place, self.altitude.height)
            span = 0. if self.motion.time is None else now - self.motion.time
            change = self.motion.fix(fix.position if valid else None, now, (camera + GotoController.CONE_OFFSET) % 360)
            self.altitude.move(change, span)
            here = self.motion.place
            self._read_speed(here, now)
            self.previous = now if valid else self.previous[0], here
            seed = self.seeds[self.index]
            if before is not None:
                self._pass(before, here, now)
            planar = math.dist(here, seed[:2])
            marker = None
            if planar <= 45.:
                # Far off the range adds little to the row, read it on every other frame only
                ranged = planar <= self.RANGE_NEAR or self.unread % 2 == 0
                markers = read_markers(ui.device.image, ranged=ranged)
                if self._other_seed(markers, here, camera, now):
                    if self.seeds[self.index] != seed:
                        continue
                    markers = []
                marker = self._pick(markers, here, seed, camera)
                seen = None if marker is None else self._marker_camera(here, seed, marker, camera)
                if seen is not None and not swinging:
                    # Steer by the marker: the view's yaw it shows beats the cone's
                    camera = self.camera.camera = seen
                    self.motion.view = (camera + GotoController.CONE_OFFSET) % 360
                # Along the camera's view, negative behind the rider
                forward = planar * math.cos(math.radians(angle_diff(bearing(here, seed), camera)))
                self.altitude.measure(seed, planar, marker, forward, now)
            self._ceiling(here, marker, now)
            turned = self._turn_view(here, seed, camera, now)
            free = self.escape is not None or not ui.is_flying()
            mode = (self._get_free if free else self._fly)(here, seed, now) + ('+view' if turned else '')
            rise = seed[2] - self.altitude.height
            logger.info(f'T02 pilot {self.count}/{total} dt={dt:.2f} P={here} h={planar:.1f}m '
                        f'y={self.altitude.height:.1f} rise={rise:+.1f} '
                        f'M={None if marker is None else (marker.x, marker.y, marker.metres)} {mode} v={self.vertical}')
        return False

    def _pass(self, before, here, now):
        """
        Through the seed by the estimate, since the last picture, but no count: the estimate is wrong. The counter
        takes some time to change.
        """
        seed = self.seeds[self.index]
        if self.passed is None:
            if closest(before, (*here, self.altitude.height), seed) <= PICKUP:
                self.passed = self.index, now
            return
        if now - self.passed[1] < self.COUNTED:
            return
        self.passed = None
        self.misses += 1
        logger.info(f'T02: no count at seed {self.index + 1}, passed at {here}, {self.altitude.height:.1f}m')
        # Lower or higher than believed: the markers may tell from here on
        self.altitude.var = max(self.altitude.var, 9.)

    def _near_last(self):
        if self.previous is None:
            return False
        # The HUD goes on the frame of the last pickup, a frame or two after the last fix, which
        # at full speed on a slow frame is 15-20 m before the seed
        reach = max(20., 5. + 2. * self.frame * self.motion.speed)
        return any(math.dist(self.previous[1], self.seeds[i][:2]) <= reach for i in self.left or [self.total - 1])


def fly_course(ui, course, timer, stick, *, index=0, height=None):
    return Pilot(ui, course, timer, stick, index=index, height=height).run()
