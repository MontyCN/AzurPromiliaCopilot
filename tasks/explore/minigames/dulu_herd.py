"""One round of 嘟噜回巢 played until its clock ends, any Dulu in reach first.

The rounds before 12-22 kept a fixed order and gave up once the driven Dulu was out of sight for a few looks: 70 of 75
rounds between 12-19 and 12-21 ended like that or at a fence, 46 of them in the first half of the clock.
Here nothing ends the round but its clock. Every remaining Dulu has a marker with its distance (up to 70 m, held at the
rim of the view when it is outside), so all of them are followed, and the cheapest one to bring in is the target.
"""
import math
import re
from dataclasses import dataclass

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from module.ocr.ocr import Ocr
from tasks.chest.indicator import arrow_side
from tasks.explore.minigames.camera_track import CameraTrack
from tasks.explore.minigames.dulu_plan import FLEE_TO, flight, plan_step, seconds_left
from tasks.map.control.waypoint import GotoController
from tasks.map.resource.resource import angle_diff, bearing

# The countdown over the score panel, minutes and seconds; an activity icon covers the hundredths
OCR_HERD_CLOCK = Ocr((542, 40, 652, 70), name='OCR_T26_CLOCK')
# Beyond this the way to a Dulu is walked by the navigation, nearer it is a step of the plan
FAR = 18.
# The marker at the screen's rim: its side is known, its bearing only roughly (measured 36-126 degrees for one place)
RIM = .97
# Seconds the round is played on after the last readable counter
HUD_LOST = 3


@dataclass
class Dulu:
    position: tuple
    # Looks since its marker was last read
    missed: int = 0
    # Where it stands as long as nobody came near it
    spawn: tuple = None


@dataclass
class Marker:
    x: float
    y: float
    distance: int
    side: str = ''

    @property
    def offset(self):
        """Degrees from the view to the Dulu as the player sees it, the camera stands 5.25 m behind him."""
        ray = math.atan2(self.x - 640., 600.)
        sine = 5.25 * math.sin(ray) / max(self.distance, 1)
        return math.degrees(ray + math.asin(max(-1., min(1., sine))))


def read_markers(image):
    """Every Dulu marker with its distance; `side` for one held at the rim."""
    from tasks.explore.minigames.dulu import _range, _ranges, marker_centres

    centres = list(marker_centres(image))
    ranges = _ranges(image, centres) if len(centres) > 1 else [_range(image, *c) for c in centres]
    markers = []
    for (x, y), distance in zip(centres, ranges):
        if not 1 <= distance <= 90:
            continue
        side = ''
        # On screen up to the rim. A Dulu on a ledge above shows at the top of the rim without an arrow too (20113),
        # at the sides the arrow fades on every other frame (20112, 12-20 14:27: x=229)
        if (math.hypot((x - 640) / 420, (y - 360) / 205) >= RIM
                and (abs(x - 640) >= 280 or y >= 340 or arrow_side(image, (x, y)))):
            side = 'left' if x < 640 else 'right'
        markers.append(Marker(x, y, distance, side))
    return markers


def place(marker, here, camera):
    """(x, z) of a marker on screen, with the cone's camera."""
    heading = math.radians(camera - 4. + marker.offset)
    return here[0] + marker.distance * math.sin(heading), here[1] + marker.distance * math.cos(heading)


def landmark_camera(markers, here, herd):
    """
    The camera from the Dulu nobody came near yet: two of them on screen are landmarks, their places are in the data.

    Returns:
        float: or None unless exactly one direction puts two markers on two of them
    """
    rays = [(m, d, (bearing(here, d.spawn) - m.offset + 4.) % 360) for m in markers if not m.side
            for d in herd if d.spawn and abs(math.dist(here, d.spawn) - m.distance) <= 1.5]
    found = [a for i, (m, d, a) in enumerate(rays) for n, e, b in rays[i + 1:]
             if n is not m and e is not d and abs(angle_diff(a, b)) <= 6.]
    if not found or any(abs(angle_diff(a, found[0])) > 10. for a in found):
        return None
    return found[0]


def follow(herd, markers, here, camera):
    """
    Give every marker its Dulu and move it there.

    Returns:
        list: Dulu whose marker is on screen
    """
    shown, free = [], list(herd)
    pairs = sorted(((math.dist(place(m, here, camera), d.position), i, j) for i, m in enumerate(markers) if not m.side
                    for j, d in enumerate(herd)), key=lambda p: p[0])
    used = set()
    for gap, i, j in pairs:
        if i in used or herd[j] not in free or (gap > 14. and markers[i].distance <= 20):
            continue
        used.add(i)
        free.remove(herd[j])
        herd[j].position = place(markers[i], here, camera)
        herd[j].missed = 0
        shown.append(herd[j])
    # Any Dulu counts: a marker near nobody is one that ran, taken for the one missed longest
    for i, m in enumerate(markers):
        if m.side or i in used or not free:
            continue
        dulu = max(free, key=lambda d: d.missed)
        free.remove(dulu)
        dulu.position, dulu.missed = place(m, here, camera), 0
        shown.append(dulu)
    for m in sorted((m for m in markers if m.side), key=lambda m: m.distance):
        if not free:
            break
        sign = -1 if m.side == 'left' else 1

        def misfit(d):
            off = angle_diff(bearing(here, d.position), camera - 4.)
            return abs(math.dist(here, d.position) - m.distance) + (0. if off * sign > 0 or abs(off) > 150 else 6.)

        dulu = min(free, key=misfit)
        free.remove(dulu)
        off = angle_diff(bearing(here, dulu.position), camera - 4.)
        if off * sign <= 0 and abs(off) <= 150 or abs(off) < 25:
            off = sign * 90.
        heading = math.radians(camera - 4. + off)
        dulu.position = (here[0] + m.distance * math.sin(heading), here[1] + m.distance * math.cos(heading))
        dulu.missed = 0
    for d in free:
        d.missed += 1
    return shown


def clock_left(text):
    """Seconds of '02:16:63' or None."""
    m = re.match(r'0?(\d)[:：.](\d\d)', text.replace(' ', '').replace('O', '0'))
    return int(m.group(1)) * 60 + int(m.group(2)) if m and int(m.group(2)) < 60 else None


class HerdRound:
    """
    Args:
        ui: WorldMinigames
        spec: The challenge
        pen: (x, z, height) of the pen
        animals: Spawns of the Dulu
        props: (x, z) of fence pieces and barrels
        rails: (x, z) along the rails of the pen, the Dulu has to pass between them
        duration: Seconds of the round
    """

    def __init__(self, ui, spec, pen, animals, props, duration, rails=()):
        self.ui, self.spec, self.pen, self.props = ui, spec, pen, props
        self.rails = list(rails)
        self.floor = {a[:2]: a[2] for a in animals}
        self.herd = [Dulu(tuple(a[:2]), spawn=tuple(a[:2])) for a in animals]
        self.total = len(animals)
        self.count = 0
        self.left = float(duration)
        self.clock = Timer(duration + 20.).start()
        self.track = CameraTrack()
        self.target = None
        # (place, heading) of runs that gained nothing
        self.walls = []
        self.hopped = None
        self.expected = None
        self.sweeps = 0
        self.bad_routes = set()
        self.walk = ui.nav_walk(spec.plane) if ui._has_nav_context() else None

    # ---- reading ----
    def look(self):
        """
        One look at the round.

        Returns:
            tuple: (position, Dulu whose marker is on screen), position None if the minimap gave none for 8 s

        Raises:
            RoundOver: Once the HUD is gone, every Dulu is in, or a dialog is open
        """
        from tasks.explore.minigames.dulu import escort_hud
        from tasks.explore.minigames.escort import _herd_count

        ui = self.ui
        gone = looks = 0
        last = None
        for _ in ui.loop(skip_first=False, timeout=Timer(8., count=6)):
            if hasattr(ui.device, 'stuck_record_clear'):
                ui.device.stuck_record_clear()
            if ui.appear(POPUP_CONFIRM):
                raise RoundOver('dialog')
            if not ui.is_in_main():
                continue
            if not escort_hud(ui):
                gone += 1
                if gone >= HUD_LOST:
                    raise RoundOver('hud')
                continue
            gone = 0
            left = clock_left(OCR_HERD_CLOCK.ocr_single_line(ui.device.image))
            if left is not None and left <= self.left + 1:
                self.left = left
            count = _herd_count(ui, self.total)
            if count is not None and count > self.count:
                self._delivered(count)
                if self.count >= self.total:
                    raise RoundOver('won')
            fix = ui.minimap.update(ui.device.image, rotation=self.expected is not None)
            if fix.position is None or not getattr(fix, 'local', True) or fix.similarity < .6:
                last = None
                continue
            here = tuple(fix.position[:2])
            markers = read_markers(ui.device.image)
            self.check_run(here, getattr(fix, 'rotation', None))
            for d in self.herd:
                if d.spawn and math.dist(here, d.spawn) < FLEE_TO + 1.5:
                    d.spawn = None
            self.track.cone(fix.camera)
            landmark = landmark_camera(markers, here, self.herd)
            if landmark is not None:
                self.track.witness(landmark, 2.)
            looks += 1
            if not self.track.settled and looks < 4:
                continue
            camera = self.track.read()
            if camera is None:
                continue
            if last is not None and (math.dist(last[0], here) > .8 or abs(angle_diff(last[1], camera)) > 12.):
                last = None
            old = {id(d): d.position for d in self.herd}
            shown = follow(self.herd, markers, here, camera)
            ui.map_camera = (camera + GotoController.CONE_OFFSET) % 360
            # One look is enough where the Dulu stands where the run should have sent it, else two alike
            near = [d for d in shown if math.dist(old[id(d)], d.position) <= 2.5]
            if near or last is not None or not markers:
                return here, shown
            last = here, camera
        return None, []

    def _delivered(self, count):
        for _ in range(count - self.count):
            if self.herd:
                gone = min(self.herd, key=lambda d: math.dist(d.position, self.pen[:2]))
                self.herd.remove(gone)
        self.count = count
        self.target = None
        self.walls = []
        logger.info(f'T26 pl={self.spec.id}: {count}/{self.total} in the pen, {self.left:.0f}s left')

    # ---- choosing ----
    def choose(self, here):
        """The Dulu that takes the least time, the one being driven unless another is clearly quicker."""
        def cost(d):
            seconds = float(seconds_left([here[:2]], self._row(d.position), self.pen)[0])
            return seconds + 4. * min(d.missed, 3) - (5. if d is self.target else 0.)

        self.target = min(self.herd, key=cost)
        return self.target

    @staticmethod
    def _row(point):
        import numpy as np

        return np.array([point[:2]], float)

    def walled(self, here, end):
        heading = bearing(here, end)
        return any(math.dist(here, p) <= 2.5 and abs(angle_diff(heading, h)) <= 40. for p, h in self.walls)

    def allowed(self, here):
        """Whether the player can run there and the Dulu's way is free of props."""
        from tasks.explore.minigames.dulu import _flank_clearance, _lane_clearance

        def check(end, before, after):
            if self.walled(here, end):
                return False
            if self.props and _flank_clearance(here, end, self.props) < .9:
                return False
            if self.props and math.dist(before, after) > .5 and _lane_clearance(before, after, self.props) < .8:
                return False
            if self.rails and math.dist(before, after) > .5 and _lane_clearance(before, after, self.rails) < .6:
                return False
            if self.walk is None:
                return True
            line = self.walk.line(here, end)
            return not (line.water or line.steep or line.is_blocked)
        return check

    # ---- moving ----
    def turn(self, target):
        logger.info(f'T26 pl={self.spec.id}: look to {target % 360:.0f}°')
        self.ui.camera_set(target % 360, threshold=10, trials=0)
        self.track.turned((target - GotoController.CONE_OFFSET) % 360)

    def approach(self, here, dulu):
        """Walk round to behind a Dulu far off."""
        from tasks.explore.minigames.escort import herd_approach

        height = min(self.floor.items(), key=lambda f: math.dist(f[0], dulu.position))[1]
        animal = (*dulu.position, height)
        others = [d.position for d in self.herd if d is not dulu]
        route = herd_approach(here, animal, self.pen, [*self.props, *others])
        if not route:
            return False
        side, behind = route
        if (round(side[0]), round(side[1])) in self.bad_routes:
            side = tuple(2 * a - s for a, s in zip(animal[:2], side[:2])) + (height,)
        logger.info(f'T26 pl={self.spec.id}: walk to the Dulu at ({animal[0]:.0f}, {animal[1]:.0f}), '
                    f'{math.dist(here, animal[:2]):.0f} m off')
        ok = self.ui._mg_sprint_batch(self.spec.plane, [(side, 2.5), (behind, 2.)],
                                      timeout=max(6., min(14., self.left)))
        self.track.turned()
        if not ok:
            self.bad_routes.add((round(side[0]), round(side[1])))
        return ok

    def drive(self, here, dulu):
        """One run of the plan."""
        from tasks.explore.minigames.dulu import _step

        allowed = self.allowed(here)
        step = plan_step(here, dulu.position, self.pen, allowed)
        if step is None:
            logger.info(f'T26 pl={self.spec.id}: no free run from ({here[0]:.1f}, {here[1]:.1f}), taking the best one')
            step = (plan_step(here, dulu.position, self.pen, lambda end, *_: not self.walled(here, end))
                    or plan_step(here, dulu.position, self.pen))
        end, after, near = step
        logger.info(f'T26 pl={self.spec.id}: run ({here[0]:.1f}, {here[1]:.1f}) -> ({end[0]:.1f}, {end[1]:.1f}), '
                    f'Dulu ({dulu.position[0]:.1f}, {dulu.position[1]:.1f}) -> ({after[0]:.1f}, {after[1]:.1f}), '
                    f'pen {math.dist(dulu.position, self.pen[:2]):.1f} m, passes at {near:.1f} m')
        _step(self.ui, here, end, hop=self.hopped == 'next')
        self.hopped = 'done' if self.hopped == 'next' else None
        self.expected = here, end, bearing(here, end) - (self.ui.map_camera or 0.)
        for d in self.herd:
            moved, _ = flight(here, [end], d.position, self.pen)
            d.position = tuple(map(float, moved[0]))

    def check_run(self, here, facing=None):
        """
        What the last run shows: the way it went is where the stick pointed, seen from the camera. One that gained
        nothing ran into something: jump on the next one, then keep away from that direction.
        """
        if self.expected is None:
            return
        start, end, stick = self.expected
        self.expected = None
        wanted, moved = math.dist(start, end), math.dist(start, here)
        went = facing if facing is not None else bearing(start, here) if moved >= max(1.5, .6 * wanted) else None
        if went is not None:
            # Standing still it may be the direction of the run before, the touch got lost
            self.track.witness(went - stick - GotoController.CONE_OFFSET, 3. if moved >= 1. else 1.)
        if wanted < 2. or moved >= .35 * min(wanted, 6.):
            return
        # 20113, 12-22 18:17:24-49: six runs against the same bushes, every second one only to try a jump
        if self.hopped is None and all(math.dist(here, p) > 4. for p, _ in self.walls):
            self.hopped = 'next'
        else:
            self.walls.append((here, bearing(start, end)))
            self.hopped = None

    def search(self, here):
        """No marker of the target on screen: look where it should be, then all round, then go on to the next one."""
        target = self.target
        self.sweeps += 1
        aim = bearing(here, target.position)
        now = self.track.read()
        now = aim if now is None else now
        if self.sweeps == 1 or (target.missed == 0 and self.sweeps <= 3):
            # Held at the rim: its side is known
            self.turn(aim if abs(angle_diff(aim, now)) <= 100. else now + math.copysign(80., angle_diff(aim, now)))
        elif self.sweeps <= 5:
            self.turn(now + 75.)
        else:
            self.sweeps = 0
            target.missed += 3
            other = self.choose(here)
            if math.dist(here, other.position) > 6.:
                self.approach(here, other)

    # ---- the round ----
    def play(self):
        """
        Returns:
            bool: If every Dulu went into the pen
        """
        try:
            while not self.clock.reached():
                here, shown = self.look()
                if here is None:
                    self.turn((self.track.read() or 0.) + 90.)
                    continue
                if not self.herd:
                    continue
                target = self.choose(here)
                if math.dist(here, target.position) > FAR:
                    self.approach(here, target)
                    continue
                if target not in shown:
                    self.search(here)
                    continue
                self.sweeps = 0
                self.drive(here, target)
        except RoundOver as e:
            return self.result(str(e))
        return self.result('clock')

    def result(self, why):
        # The last one in ends the round at once, 3/3 is seen on few rounds. A round over with time on its clock and the
        # last Dulu sent into the pen is won; one over at 00:00 is not (20113, 12-21 22:20: 2/3, logged as won).
        won = why == 'won' or (why == 'hud' and self.count == self.total - 1 and self.left > 6.
                               and bool(self.herd) and self._close())
        logger.info(f'T26 pl={self.spec.id}: round over ({why}), {self.count}/{self.total}, {self.left:.0f}s left, '
                    f'{"won" if won else "not won"}')
        return won

    def _close(self):
        return min(math.dist(d.position, self.pen[:2]) for d in self.herd) <= FLEE_TO


class RoundOver(Exception):
    pass


def pen_rails(spec, pen):
    """
    Points along the rails (6040801 / 6040810, 3.4 m) and the board (6040808) of a pen. Their direction is not in the
    data, they stand round the pen: taken as tangents.
    """
    points = []
    for o in spec.objects_by_spawner(6040801, 6040810, 6040808):
        x, z = spec.object_world_pos(o)[:2]
        r = math.dist((x, z), pen[:2])
        if not .5 < r <= 6.:
            continue
        tx, tz = -(z - pen[1]) / r, (x - pen[0]) / r
        points += [(x + k * tx, z + k * tz) for k in ((0.,) if o.spawner == 6040808 else (-1.3, 0., 1.3))]
    return points
