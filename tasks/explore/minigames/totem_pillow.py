"""The pillow challenge at PL20100: its preview (only the build row can open it) and the flight of its pillows."""
import math

import cv2
import numpy as np

from assets.base.popup.asset import GET_REWARD, POPUP_CONFIRM
from assets.explore.asset import MG_DRAWER_CHECKED, MG_DRAWER_GOLD, MG_DRAWER_SILVER, MG_DRAWER_START
from assets.explore.pillow.asset import MG_PILLOW_GOLD, MG_PILLOW_TITLE
from assets.explore.totem.asset import MG_TOTEM_PAUSED
from module.base.lang import game_lang
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.totem_phase import RIGHT_LEAD

_BASE = (-97.23, 621.676, 236.133)


def _layout(spec, base):
    if (game_lang() != 'cn' or spec.id != 20100 or spec.plane != 101000 or spec.type != 16
            or spec != minigame_spec(20100) or spec.scores != (2, 7, 11) or base != _BASE):
        return False
    bases = spec.objects_by_tag('base')
    params = spec.parsed_params()
    return (len(bases) == 1 and bases[0].spawner == 6044000 and spec.object_world_pos(bases[0]) == base
            and params.get('IsActiveJenga') == '1' and params.get('TargetMaxCount') == '14'
            and params.get('JengaArchiveName') == 'TestDieDieLe_8')


def inspect_pillow(ui, spec):
    """Verify the distinct pillow preview, including its gold condition and the original start button."""
    if not _layout(spec, _BASE):
        return None
    before = None
    for _ in ui.loop(skip_first=False, timeout=7.):
        if ui.appear(POPUP_CONFIRM) or ui.appear(GET_REWARD) or ui.appear(MG_TOTEM_PAUSED):
            return None
        if (ui.is_in_main() or not all(ui.appear(a) for a in (
                MG_PILLOW_TITLE, MG_PILLOW_GOLD, MG_DRAWER_GOLD, MG_DRAWER_SILVER, MG_DRAWER_START))):
            before = None
            continue
        rows = ui.match_multi(MG_DRAWER_CHECKED, search=(820, 278, 866, 411))
        checked = []
        for row in rows:
            x, y = row.area[:2]
            i = round((y-308)/32)
            if i not in (0, 1, 2) or i in checked or abs(x-835) > 4 or abs(y-308-32*i) > 4:
                return None
            checked.append(i)
        current = tuple(sorted(checked))
        image = ui.device.image
        sample = image[100:563:6, 90:680:6]
        if before and before[0] == current and np.count_nonzero(cv2.absdiff(sample, before[1]).max(axis=2) > 23) >= 24:
            return current
        before = current, sample.copy()
    return None


def pillow_eyes(image):
    """
    Middle of the two red eyes of the carried pillow (6044000), None if not seen exactly once.
    The bird of the stone totems is no part of this challenge: its detector saw none of 201 frames of the round on
    12-22 18:28, nothing was thrown and the round never ended. The eyes were read on 180 of them.
    """
    hsv = cv2.cvtColor(image[:270, 380:920], cv2.COLOR_RGB2HSV)
    red = cv2.inRange(hsv, (0, 70, 50), (8, 255, 215)) | cv2.inRange(hsv, (165, 70, 50), (180, 255, 215))
    red = cv2.morphologyEx(red, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    _, _, stats, centres = cv2.connectedComponentsWithStats(red)
    eyes = [(x + 380, y) for (x, y), (_, _, w, h, area) in zip(centres[1:], stats[1:].tolist())
            if 12 <= w <= 28 and 9 <= h <= 26 and area >= 90]
    pairs = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a in eyes for b in eyes
             if 32 <= b[0] - a[0] <= 46 and abs(a[1] - b[1]) <= 6]
    return pairs[0] if len(pairs) == 1 else None


class PillowTrack:
    """
    The flight of the carried pillow: x = 640 + 166 cos(a), y = level - 53 sin(2a), a falling by 1.6 per second
    (180 heads of one round lie within 1.4 px of that curve). It never stops while nothing is thrown, so all heads
    since the last throw tell where it is, however far apart the screenshots are.
    """
    CENTRE, WIDTH, HEIGHT, RATE = 640., 166., 53., 1.6
    # Seconds a head is used, and heads needed
    KEEP, LEAST = 5., 4
    # Mean distance of the heads from the fit in px, .1 s of the screenshot's age are up to 27 px
    ERROR = 24.
    # Seconds a release is planned ahead at most
    AHEAD = 1.2
    PHASES = np.arange(720) * math.pi / 360.

    def __init__(self):
        self.reset()

    @classmethod
    def for_board(cls, spec):
        return cls() if _layout(spec, _BASE) else None

    def reset(self):
        """A new pillow, after a throw or a pause."""
        self.samples = []
        self.seen = []
        self.pending = None

    def missed(self):
        """One screenshot without a head changes nothing."""

    def find(self, image):
        """Middle of the eyes, or where they are in the shape that moves: the pillows 6044010 and 6044020 differ."""
        if getattr(image, 'shape', None) != (720, 1280, 3):
            return None
        shot = cv2.resize(image[:300, 360:940], (145, 75), interpolation=cv2.INTER_AREA)
        self.seen = self.seen[-6:] + [shot]
        point = pillow_eyes(image)
        if point is not None or len(self.seen) < 5:
            return point
        still = np.median(np.stack(self.seen), axis=0)
        moved = (np.abs(shot.astype(np.float32) - still).max(axis=2) > 22).astype(np.uint8)
        moved = cv2.morphologyEx(moved, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
        _, _, stats, _ = cv2.connectedComponentsWithStats(moved)
        if len(stats) < 2:
            return None
        x, y, w, h, area = max(stats[1:].tolist(), key=lambda s: s[4])
        if area < 250 or not 20 <= w <= 46 or h < 14:
            return None
        return (x + w / 2) * 4 + 360, (y + h) * 4 - 42.

    def observe(self, point, now, interval):
        """
        Returns:
            float: Seconds until the button has to be pressed, None if not known or too far ahead
        """
        self.pending = None
        self.samples = [s for s in self.samples if now - s[0] <= self.KEEP] + [(now, *point)]
        if len(self.samples) < self.LEAST or now - self.samples[0][0] < 1.2:
            return None
        t, x, y = np.asarray(self.samples, dtype=np.float64).T
        angle = self.PHASES[:, None] - self.RATE * (t - now)
        level = y + self.HEIGHT * np.sin(2 * angle)
        middle = np.clip(np.median(level, axis=1), 55., 165.)
        error = np.hypot(self.CENTRE + self.WIDTH * np.cos(angle) - x, level - middle[:, None]).mean(axis=1)
        best = int(error.argmin())
        if error[best] > self.ERROR:
            return None
        # From the right turn (a = 0) it crosses the middle at a = -90 degrees
        crossing = ((self.PHASES[best] + math.pi / 2) % math.tau) / self.RATE
        delay = crossing - RIGHT_LEAD
        if not .055 <= delay <= self.AHEAD:
            return None
        self.pending = 'right', float(error[best])
        return float(delay)
