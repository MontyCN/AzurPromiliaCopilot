"""
How far a drag turns the view, measured on the player's own drags.

The camera speed is a setting of the game and the drag reaches it by different ways (a cloud stream, MaaTouch on an
emulator), so one constant is right for nobody in particular. Joystick asks CameraDrag for the pixels of a turn and
tells it of every drag, the view cone of the minimap tells it where the view ended. Only clean turns count: a cone read
shortly before the drag, two alike after the view stopped, and nothing else that moves the view in between.

Measured 12-22/23: 39 drags in cloud frames .35 degrees per pixel (sd 4.5 degrees, the same to both sides and for 20 to
250 px), 91 turns in the logs of 12-05..22 .35. The looks round of the kibo farm, 60 degrees each, give the JP phone
(MaaTouch) the same value as the cloud: 176 and 244 turns.
"""
import atexit
import math
import statistics
import time

from alasio.logger import logger

from module.config.config_file import ConfigFile
from tasks.map.resource.resource import angle_diff

# Degrees the view turns per pixel of drag, until the player's own turns are measured
TURN_PER_PX = .35
# Seconds from the end of a drag until the view stands: it starts .2 s later and turns for about a second
TURN_SECONDS = 1.2


class CameraDrag:
    # What a measured turn can be, degrees per pixel: a drag that did not turn the view (a target locked on holds it) or
    # a misread cone says nothing about the speed
    RANGE = (.15, .625)
    # Pixels of a drag worth measuring: the cone is read to 2-4 degrees, and a turn near 180 has no side
    PX = (100, 360)
    # The last turns that count, and how many it takes to outvote TURN_PER_PX
    KEEP = 9
    ENOUGH = 3
    # Two turns in a row this many times over or under the others, and alike: the player changed the camera speed or the
    # emulator, the turns from before are dropped. The median of nine alone would take five of them. A turn this far
    # off the median does not count for the value either
    FAR = 1.25
    # Seconds a cone read before the drag stays good, and after its end until a turn is given up
    BEFORE = 2.
    GIVE_UP = 6.
    # Degrees between two reads of a view that stands
    ALIKE = 4.
    # Metres between two reads of a place she stands at. The minigames step without the Joystick, a hit moves her too
    STILL = .35

    def __init__(self, config=None, way='touch'):
        """
        Args:
            config: Config, or its name, the turns are kept with it. None to learn for this object only
            way (str): How the drags reach the game, every way has its own turns
        """
        name = config if isinstance(config, str) else getattr(config, 'config_name', None)
        # Configs named __*__ are templates and tests
        keep = isinstance(name, str) and name and not name.startswith('__')
        # Version 1 held plain numbers, written by unreleased code only
        self.file = ConfigFile(name, 'camera_drag', version=2) if keep else None
        self.way = way
        # Pixels and degrees of the turns, both positive
        self.turns = []
        if self.file is not None and self.file.exists():
            turns = self.file.load().get(way, [])
            self.turns = [(px, turned) for px, turned in turns if self._clean(px, turned)][-self.KEEP:]
        self.told = self.per_px
        # Turns the file does not have yet
        self.unsaved = False
        # Bearing, time and place of the last cone of a view at rest
        self.seen = None
        # Bearing before the drag, its pixels, when it ended, the place
        self.drag = None
        # The last cone since the drag
        self.last = None
        # When the last drag ended
        self.ended = 0.

    # The CameraDrag of a config and way: every Joystick of the process measures into the same one
    _shared = {}

    @classmethod
    def shared(cls, config, way):
        """
        Returns:
            CameraDrag: The one of this config and way, a new one if its turns are not kept
        """
        drag = cls(config, way)
        return drag if drag.file is None else cls._shared.setdefault((drag.file.file, way), drag)

    @classmethod
    def save_all(cls):
        """Keep what was measured: at the end of a task, and of the process for a run without the scheduler"""
        for drag in cls._shared.values():
            drag.save()

    def save(self):
        if not self.unsaved or self.file is None:
            return
        try:
            data = self.file.load() if self.file.exists() else {}
            data[self.way] = self.turns
            self.file.save(data)
        except OSError as e:
            logger.warning(f'Camera drag: the turns could not be saved: {e}')
            return
        self.unsaved = False

    @property
    def per_px(self):
        """
        Returns:
            float: Degrees the view turns per pixel
        """
        turns = self.turns + [(200, 200 * TURN_PER_PX)] * (self.ENOUGH - len(self.turns))
        middle = statistics.median(turned / px for px, turned in turns)
        near = [(px, turned) for px, turned in turns if 1 / self.FAR <= turned / px / middle <= self.FAR]
        if not near:
            return middle
        # The error of a turn is some degrees whatever its length: least squares, a long drag says more than a short one
        return sum(px * turned for px, turned in near) / sum(px * px for px, _ in near)

    def _clean(self, px, turned):
        return self.PX[0] <= abs(px) <= self.PX[1] and self.RANGE[0] <= turned / px <= self.RANGE[1]

    def moved(self):
        """Something else than a drag moves the view: she walks, flies, has just landed"""
        self.seen = self.drag = self.last = None

    def dragged(self, px, now=None):
        """
        Args:
            px (float): Pixels of a drag that just ended, positive to the right
            now (float):
        """
        now = self.ended = time.time() if now is None else now
        if self.drag is not None and now - self.drag[2] <= self.GIVE_UP:
            # On top of a turn that was not measured yet: measured as one
            self.drag = self.drag[0], self.drag[1] + px, now, self.drag[3]
        elif self.seen is not None and now - self.seen[1] <= self.BEFORE:
            self.drag = self.seen[0], px, now, self.seen[2]
        else:
            self.drag = None
        self.seen = self.last = None

    def cone(self, camera, now=None, place=None):
        """
        Args:
            camera (float): Bearing of the view cone
            now (float):
            place (tuple[float, float]): Where she stands, None if unknown

        Returns:
            float: Degrees turned by the last drag if this read completes a measurement, else None
        """
        now = time.time() if now is None else now
        last, self.last = self.last, camera
        rest = now - self.ended >= TURN_SECONDS
        # A view still turning is no start for the next measurement
        self.seen = (camera, now, place) if rest else None
        if self.drag is None:
            return None
        before, px, end, start = self.drag
        if now - end > self.GIVE_UP or (start and place and math.dist(start, place) > self.STILL):
            self.drag = None
            return None
        # This read is of a view that stands, the one before it says that it is no misread
        if not rest or last is None or abs(angle_diff(camera, last)) > self.ALIKE:
            return None
        self.drag = None
        turned = angle_diff(camera, before)
        if px * turned < 0 and abs(px * self.per_px) > 90:
            # Past the half circle
            turned += 360 if px > 0 else -360
        logger.info(f'Camera turned {turned:.0f} of {px * self.per_px:.0f}')
        self.learn(px, turned)
        return turned

    def learn(self, px, turned):
        if not self._clean(px, turned):
            return
        before = self.per_px
        self.turns = (self.turns + [(round(abs(px)), round(abs(turned), 1))])[-self.KEEP:]
        self.unsaved = True
        new = [turned / px for px, turned in self.turns[-2:]]
        if (len(self.turns) > self.ENOUGH and max(new) <= min(new) * self.FAR
                and (min(new) > before * self.FAR or max(new) < before / self.FAR)):
            self.turns = self.turns[-2:]
        now = self.per_px
        if abs(now / self.told - 1) > .1:
            logger.info(f'Camera drag: {1 / now:.2f} px per degree here, not {1 / self.told:.2f}')
            self.told = now


atexit.register(CameraDrag.save_all)
