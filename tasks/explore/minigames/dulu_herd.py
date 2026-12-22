"""One round of 嘟噜回巢 played until its clock ends, on the run the whole time.

Up to 12-22 every step was a run of a few metres, a stop, two looks and a plan: 3 to 4.5 s, about 15 steps for a Dulu,
and all of them aimed at the centre of the pen, whose fences are open on one side only (`dulu_pens`).
Here the stick stays held. Every look gives the places, the driver (`dulu_plan`) the direction, and nothing ends the
round but its clock. Every remaining Dulu has a marker with its distance (up to 70 m, held at the rim of the view when
it is outside). One whose marker is not read is never pushed: walk on to where a push starts, then stand and look.
"""
import math
import re
import time
from dataclasses import dataclass

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from module.ocr.ocr import Ocr
from tasks.chest.indicator import arrow_side
from tasks.explore.minigames.camera_track import CameraTrack
from tasks.explore.minigames.dulu_field import Ground
from tasks.explore.minigames.dulu_pens import PENS
from tasks.explore.minigames.dulu_plan import FLEE, RUN_SPEED, Drive, Driver
from tasks.map.control.joystick import CAMERA_DRAG_MAX, CAMERA_PX_PER_DEG
from tasks.map.control.waypoint import GotoController
from tasks.map.resource.resource import angle_diff, bearing

# The countdown over the score panel, minutes and seconds; an activity icon covers the hundredths
OCR_HERD_CLOCK = Ocr((542, 40, 652, 70), name='OCR_T26_CLOCK')
# The marker at the screen's rim: its side is known, its bearing only roughly (measured 36-126 degrees for one place)
RIM = .97
# Seconds the round is played on after the last readable counter
HUD_LOST = 3
# From the frame to the character's answer: what she runs on meanwhile
LAG = .3
# Looks without its marker after which a Dulu is not pushed any more
UNSEEN = 2
# Metres a marker may be off its Dulu's expected place before a second look has to confirm it, for one at the rim and
# one on screen (2 of 1800 distances were misread, but a Dulu held up by a wall is quickly far from where it should be),
# and metres between the two looks, it runs on meanwhile
DOUBT, DOUBT_SHOWN, AGREE = 3.5, 9., 7.
# The camera turns further than a drag asks for: 1.4 times, the same for both directions and all lengths (39 drags of
# 12-22, spread 4.4 degrees; 91 in the logs since 12-05), from .2 s after its start, for 1.1 s. A client set to another
# camera speed has another factor, so it is taken from the turns of the round. A longer drag is cut off
DRAG, DRAG_RANGE = 1.4, (.6, 3.)
DRAG_MOST = CAMERA_DRAG_MAX / CAMERA_PX_PER_DEG
DRAG_START, DRAG_SECONDS = .2, 1.1
# Where a Dulu is looked for when only the side is known, degrees from the view
BEHIND = 110.
# Degrees beside the middle of the view up to which a Dulu is on the screen
VIEW = 31.
# Metres from the pen beyond which a Dulu is left to walk home (more if its home is further), and for how many seconds.
# The round is lost for whoever goes 60 m away.
FAR, REST = 37., 9.


@dataclass
class Dulu:
    position: tuple
    # Looks since its marker was last read
    missed: int = 0
    # Where it stands as long as nobody came near it
    spawn: tuple = None
    # A place read once far from the expected one
    doubt: tuple = None
    # Where it walks to when left alone, and until when it is
    home: tuple = None
    rests: float = 0.


@dataclass
class Marker:
    x: float
    y: float
    distance: int
    side: str = ''

    @property
    def rim(self):
        """Degrees beside the view a Dulu has to be at least for a marker held at the side."""
        ray = math.atan2(420. * RIM, 600.)
        return math.degrees(ray + math.asin(min(1., 5.25 * math.sin(ray) / max(self.distance, 1))))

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
        if off * sign <= 0 and abs(off) <= 150 or abs(off) < m.rim - 10.:
            # Not where it was thought to be: anywhere on that side outside the view
            off = sign * BEHIND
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


def prepare(ui, spec, pen, animals):
    """
    Everything about a pen that does not change: its ground and the values of every place. Takes some seconds, so it
    is done before the round is started.

    Returns:
        Driver:
    """
    cone, radius, rails = PENS[spec.id]
    walk = ui.nav_walk(spec.plane) if ui._has_nav_context() else None
    started = time.monotonic()
    ground = Ground(pen, rails, walk.mesh if walk is not None else None)
    way = ground.at(ground.to_pen(radius), [a[:2] for a in animals])
    drive = Drive(ground, radius, cone, far=float(max(way)) + 12.)
    logger.info(f'T26 pl={spec.id}: way into the pen {[round(float(w)) for w in way]} m, '
                f'planned in {time.monotonic() - started:.1f}s')
    return Driver(drive)


class HerdRound:
    """
    Args:
        ui: WorldMinigames
        spec: The challenge
        pen: (x, z, height) of the pen
        animals: Spawns of the Dulu
        duration: Seconds of the round
        driver: What `prepare` gave
    """

    def __init__(self, ui, spec, pen, animals, duration, driver):
        self.ui, self.spec, self.pen, self.driver = ui, spec, pen, driver
        self.herd = [Dulu(tuple(a[:2]), spawn=tuple(a[:2]), home=tuple(a[:2])) for a in animals]
        self.total = len(animals)
        self.far = max(FAR, max(math.dist(a[:2], pen[:2]) for a in animals) + 5.)
        self.count = 0
        self.left = float(duration)
        self.clock = Timer(duration + 20.).start()
        self.counter = Timer(1.5)
        self.track = CameraTrack()
        self.target = None
        self.here = None
        self.now = self.seen = time.monotonic()
        # (bearing seen from the camera, time) of the run going on
        self.run = None
        # (camera before, degrees, start) of the last turn
        self.turned = None
        self.drag, self.measured = DRAG, True
        self.sweeps = self.gone = 0

    # ---- reading ----
    def look(self):
        """
        One look at the round, while she runs.

        Returns:
            bool: Whether the places are known

        Raises:
            RoundOver: Once the HUD is gone, every Dulu is in, or a dialog is open
        """
        from tasks.explore.minigames.dulu import escort_hud

        ui = self.ui
        if ui.appear(POPUP_CONFIRM):
            raise RoundOver('dialog')
        if not ui.is_in_main():
            return False
        if not escort_hud(ui):
            self.gone += 1
            if self.gone >= HUD_LOST:
                raise RoundOver('hud')
            return False
        self.gone = 0
        self.read_count()
        before, self.now = self.now, time.monotonic()
        fix = ui.minimap.update(ui.device.image, rotation=True)
        if fix.position is None or not getattr(fix, 'local', True) or fix.similarity < .6:
            return False
        here, last = tuple(fix.position[:2]), self.here
        self.here, self.seen = here, self.now
        markers = read_markers(ui.device.image)
        self.expect(last or here, here, self.now - before)
        for d in self.herd:
            if d.spawn and math.dist(here, d.spawn) < FLEE + 2.:
                d.spawn = None
        if self.turning():
            # What is on the screen moves: the Dulu are where they flee to, the camera where the drag takes it
            ui.map_camera = (self.camera(LAG) + GotoController.CONE_OFFSET) % 360
            return True
        self.track.cone(fix.camera)
        landmark = landmark_camera(markers, here, self.herd)
        if landmark is not None:
            self.track.witness(landmark, 2.)
        facing = getattr(fix, 'rotation', None)
        if (self.run and facing is not None and last is not None and self.now - self.run[1] > .8
                and math.dist(last, here) > .8):
            # She faces where the stick points, seen from the camera
            self.track.witness(facing - self.run[0] - GotoController.CONE_OFFSET, 1.)
        camera = self.camera()
        if camera is None:
            return False
        self.learn_drag(camera)
        ui.map_camera = (camera + GotoController.CONE_OFFSET) % 360
        self.assign(markers, here, camera)
        return True

    def read_count(self):
        """Counter and clock, every look while a Dulu is about to go in."""
        from tasks.explore.minigames.escort import _herd_count

        if not self.counter.reached() and not (self.driver.pushing and self._close(4.)):
            return
        self.counter.reset()
        left = clock_left(OCR_HERD_CLOCK.ocr_single_line(self.ui.device.image))
        if left is not None and left <= self.left + 1:
            self.left = left
        count = _herd_count(self.ui, self.total)
        if count is not None and count > self.count:
            self._delivered(count)
            if self.count >= self.total:
                raise RoundOver('won')

    def expect(self, last, here, seconds):
        """Where the Dulu are now, from how they flee."""
        for d in self.herd:
            d.position = self.driver.drive.flee(last, here, d.position, seconds)

    def assign(self, markers, here, camera):
        """Markers to their Dulu. One far from where it should be counts once a second look agrees."""
        expected = [(d, d.position, d.missed) for d in self.herd]
        shown = {id(d) for d in follow(self.herd, markers, here, camera)}
        for d, place_, missed in expected:
            if d.missed:
                continue
            gap = math.dist(place_, d.position)
            if id(d) not in shown:
                # The rim tells the distance only
                gap = abs(math.dist(here, place_) - math.dist(here, d.position))
            if gap <= DOUBT:
                if id(d) in shown:
                    d.position = tuple(.4 * p + .6 * q for p, q in zip(place_, d.position))
                d.doubt = None
            elif gap <= DOUBT_SHOWN and id(d) in shown:
                d.doubt = None
            elif d.doubt is None or math.dist(d.doubt, d.position) > AGREE:
                d.doubt, d.position, d.missed = d.position, place_, missed + 1
            else:
                d.doubt = None

    def _delivered(self, count):
        for _ in range(count - self.count):
            if self.herd:
                gone = min(self.herd, key=lambda d: math.dist(d.position, self.pen[:2]))
                self.herd.remove(gone)
        self.count = count
        self.target = None
        logger.info(f'T26 pl={self.spec.id}: {count}/{self.total} in the pen, {self.left:.0f}s left')

    # ---- moving ----
    def stand(self):
        self.ui.joystick.release()
        self.run = None

    def turning(self):
        return self.turned is not None and self.now - self.turned[2] < DRAG_START + DRAG_SECONDS

    def learn_drag(self, camera):
        """How far the last drag really turned the camera, once a turn."""
        if self.measured or self.turned is None or not self.track.settled:
            return
        self.measured = True
        before, degrees, _ = self.turned
        factor = self.drag * angle_diff(camera, before) / degrees
        # Up to 130 degrees, beyond it could have been the other way round
        if 30. <= abs(degrees) <= 130. and DRAG_RANGE[0] <= factor <= DRAG_RANGE[1]:
            self.drag += .4 * (factor - self.drag)

    def camera(self, ahead=0.):
        """Where the camera points, some seconds ahead while it turns."""
        if not self.turning():
            return self.track.read()
        start, degrees, since = self.turned
        return start + degrees * min(1., max(0., (self.now + ahead - since - DRAG_START) / DRAG_SECONDS))

    def turn(self, off):
        """Turn the view by some degrees, she runs on meanwhile."""
        camera = self.track.read()
        off = max(-DRAG_MOST * self.drag, min(DRAG_MOST * self.drag, off))
        logger.info(f'T26 pl={self.spec.id}: turn the view by {off:.0f}°')
        self.turned = camera, off, time.monotonic()
        self.measured = False
        self.ui.joystick.camera_turn(off / self.drag)
        self.track.turned((camera + off) % 360)
        if self.run:
            self.run = self.run[0], self.turned[2] + DRAG_START + DRAG_SECONDS

    def choose(self):
        """The Dulu that takes the least time, once chosen it stays until it is in or can't be found."""
        if self.target in self.herd and self.target.rests <= self.now:
            off = math.dist(self.target.position, self.pen[:2])
            if off > self.far or self.driver.cornered(self.target.position, self.now):
                # Nothing but its own way home brings it back from there
                logger.info(f'T26 pl={self.spec.id}: the Dulu {off:.0f} m from the pen '
                            f'{"stands in a corner" if off <= self.far else "is too far"}, let it go home')
                self.target.rests = self.now + REST
                self.target = None
        if self.target not in self.herd:
            self.target = min(self.herd, key=lambda d: self.driver.cost(self.here, d.position) + 4. * min(d.missed, 5)
                              + 40. * (d.rests > self.now))
            self.driver.new()
            self.sweeps = 0
            logger.info(f'T26 pl={self.spec.id}: next Dulu at ({self.target.position[0]:.0f}, '
                        f'{self.target.position[1]:.0f}), {math.dist(self.here, self.target.position):.0f} m off')
        return self.target

    def step(self):
        """What to do after one look: run on, stand, or turn the view."""
        ui = self.ui
        target = self.choose()
        view = self.camera() - 4.
        ahead = self.here
        if self.run:
            # Where she will be when the new direction counts
            a = math.radians(self.run[0] + ui.map_camera)
            reached = self.here[0] + RUN_SPEED * LAG * math.sin(a), self.here[1] + RUN_SPEED * LAG * math.cos(a)
            if self.driver.ground.line(self.here, reached):
                ahead = reached
        others = [d.position for d in self.herd if d is not target]
        if target.rests > self.now:
            # The only one left: on to the side it is pushed from at its home
            heading, push, place_ = self.driver.decide(ahead, target.home, others, self.now, push=False)
        else:
            heading, push, place_ = self.driver.decide(ahead, target.position, others, self.now)
        off = angle_diff(bearing(self.here, target.position), view)
        if push and target.missed > UNSEEN:
            # Never blind: stand, look where it should be, then all round
            self.search(off)
            return
        if push:
            self.sweeps = 0
        if heading is None:
            self.stand()
        else:
            ui.joystick.camera = ui.map_camera
            ui.joystick.steer(heading, run=True)
            stick = (heading - ui.map_camera) % 360
            if self.run is None or abs(angle_diff(stick, self.run[0])) > 8.:
                logger.info(f'T26 pl={self.spec.id}: {"push" if push else "walk"} {heading:.0f}° from '
                            f'({self.here[0]:.1f}, {self.here[1]:.1f}), Dulu ({target.position[0]:.1f}, '
                            f'{target.position[1]:.1f}){f" unseen {target.missed}" if target.missed else ""}, '
                            f'view {view % 360:.0f}°')
                self.run = stick, self.now
        if self.turning():
            return
        if push or heading is None:
            if abs(off) > VIEW:
                self.turn(off)
        elif math.dist(self.here, place_) > 5.:
            # Look early to where the Dulu will be once she arrives, one turn instead of three
            later = angle_diff(bearing(place_, target.position), view)
            if abs(later) > VIEW and (self.turned is None or self.now - self.turned[2] > 5.):
                self.turn(later)

    def search(self, off):
        """The marker of the target is not read: look where it should be, then all round, then take another one."""
        self.stand()
        if self.turning() or self.target.missed <= UNSEEN + 2 * self.sweeps:
            return
        self.sweeps += 1
        if self.sweeps == 1 and abs(off) > VIEW / 2:
            self.turn(off)
        elif self.sweeps <= 5:
            self.turn(75.)
        else:
            self.target.missed += 5
            self.target = None

    # ---- the round ----
    def play(self):
        """
        Returns:
            bool: If every Dulu went into the pen
        """
        ui = self.ui
        try:
            for _ in ui.loop(skip_first=False, timeout=self.clock):
                if hasattr(ui.device, 'stuck_record_clear'):
                    ui.device.stuck_record_clear()
                if self.look():
                    if self.herd:
                        self.step()
                elif self.gone or time.monotonic() - self.seen > 1.2:
                    # Without a place she does not run on
                    self.stand()
        except RoundOver as e:
            return self.result(str(e))
        finally:
            ui.joystick.release()
        return self.result('clock')

    def result(self, why):
        # The last one in ends the round at once, 3/3 is seen on few rounds. A round over with time on its clock and the
        # last Dulu sent into the pen is won; one over at 00:00 is not (20113, 12-21 22:20: 2/3, logged as won).
        won = why == 'won' or (why == 'hud' and self.left > 6.
                               and all(math.dist(d.position, self.pen[:2]) <= FLEE + 2. for d in self.herd))
        logger.info(f'T26 pl={self.spec.id}: round over ({why}), {self.count}/{self.total}, {self.left:.0f}s left, '
                    f'{"won" if won else "not won"}')
        return won

    def _close(self, metres=FLEE):
        return min((math.dist(d.position, self.pen[:2]) for d in self.herd), default=99.) <= metres


class RoundOver(Exception):
    pass
