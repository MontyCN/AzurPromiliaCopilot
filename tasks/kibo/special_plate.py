"""
The plate of a special kibo close by: the word SPECIAL in white letters on a glow from teal to purple, above its level
and name while it is calm and above its HP bar while it fights. It takes the place of the marker (tasks/kibo/marker.py)
within about 12 m, also in a fight, where no marker shows. Leaves and rocks in front of it hide parts of it, the marker
is back then (live 12-22, 岩甲蜥).

The same letters in the CN and JP client, they are no text of the language. The glow says where to look, the letters
are read there: 7 px high at 10 m, a template of them is not told apart from grass.
"""
import math
from dataclasses import dataclass, replace
from difflib import SequenceMatcher

import cv2
import numpy as np

from module.ocr.ocr import Ocr

WORD = 'SPECIAL'
# Hue ranges (0-180) of the left and the right end of the glow, saturation and value at least
TEAL = ((72, 71, 101), (100, 255, 255))
PURPLE = ((122, 51, 101), (155, 255, 255))
# Sizes looked at as a share of the plate in arm's reach (word 89 px wide), the ends of the glow and the way from the
# middle to each of them at that size, px
GLOW_SCALES = (0.4, 0.6, 0.85, 1.1)
GLOW_END = (34, 24)
GLOW_REACH = 33
# Share of both ends that has to be coloured: 0.21-0.83 on the plates seen
GLOW_SHARE = 0.18
GLOW_CANDIDATES = 3
# Where a plate can be, without the HUD
PLATE_AREA = (200, 90, 1080, 600)
# px read around the glow, and how much larger
READ_REACH = (75, 32)
READ_SCALE = 3
# From the word down to the middle of the kibo, in widths of the word
BODY_BELOW = 1.75
# Metres to the kibo times the width of the word: 36 px at 10 m
WIDTH_METRES = 360.
# Its name is in the middle below the word: px off to a side and down to it, in widths of the word (0.5 down on the
# plates seen). The plate of another kibo may stand in front of it (12-24, 摩空球 before a 辣鸡)
NAME_ASIDE = 0.35
NAME_DOWN = (0.35, 0.8)
# px around the word to read it alone, and around the last place to find its glow again
WORD_REACH = (60, 16)
TRACK_REACH = (170, 110)
# Skill buttons glow in the same colours
HUD_AREA = (880, 340, 1280, 720)
# Around the HP bar of an enemy: the word is above its level, px left and right of the bar's middle, above its top
BAR_SIDES = 95
BAR_ABOVE = 62


class OcrSpecialPlate(Ocr):
    def pre_process(self, image):
        # Letters of 7 px at 10 m
        return cv2.resize(image, None, fx=READ_SCALE, fy=READ_SCALE, interpolation=cv2.INTER_CUBIC)


@dataclass
class SpecialPlate:
    # Middle and width of the word, screen px
    point: tuple
    width: int
    text: str = WORD
    # As SpecialMarker.side: it is on screen
    side: str = ''
    # What was read below the word, '' if nothing
    name: str = ''

    @property
    def body(self):
        """
        Returns:
            tuple[int, int]: Screen point of the kibo itself
        """
        return self.point[0], int(self.point[1] + self.width * BODY_BELOW)

    @property
    def distance(self):
        """
        Returns:
            int: Metres to it, estimated
        """
        return max(int(round(WIDTH_METRES / self.width)), 1)

    def __str__(self):
        return f'SpecialPlate({self.point}, {self.width}px, {self.text!r})'


def is_special_word(text):
    """
    Args:
        text (str): As read, letters behind a leaf are missing

    Returns:
        bool:
    """
    text = ''.join(c for c in str(text).upper().replace('$', 'S') if c.isalpha() and c.isascii())
    if not 4 <= len(text) <= 9:
        return False
    same = sum(block.size for block in SequenceMatcher(None, text, WORD, autojunk=False).get_matching_blocks())
    return same >= 4 and 2 * same / (len(text) + len(WORD)) >= 0.6


def glow_candidates(image, area=PLATE_AREA, share=GLOW_SHARE):
    """
    Returns:
        list[tuple[int, int]]: Points with teal to the left and purple to the right, best first
    """
    x1, y1, x2, y2 = area
    hsv = cv2.cvtColor(image[y1:y2, x1:x2], cv2.COLOR_RGB2HSV)
    teal = cv2.inRange(hsv, *TEAL).astype(np.float32) / 255
    purple = cv2.inRange(hsv, *PURPLE).astype(np.float32) / 255
    best = np.zeros(teal.shape, np.float32)
    for scale in GLOW_SCALES:
        reach = int(GLOW_REACH * scale)
        if teal.shape[1] <= reach * 2:
            continue
        size = (int(GLOW_END[0] * scale) | 1, int(GLOW_END[1] * scale) | 1)
        left, right = cv2.boxFilter(teal, -1, size), cv2.boxFilter(purple, -1, size)
        part = best[:, reach:-reach]
        np.maximum(part, np.minimum(left[:, :-2 * reach], right[:, 2 * reach:]), out=part)
    hx, hy = max(HUD_AREA[0] - x1, 0), max(HUD_AREA[1] - y1, 0)
    best[hy:max(HUD_AREA[3] - y1, 0), hx:max(HUD_AREA[2] - x1, 0)] = 0
    points = []
    while len(points) < GLOW_CANDIDATES:
        _, value, _, (x, y) = cv2.minMaxLoc(best)
        if value < share:
            break
        points.append((x + x1, y + y1))
        best[max(y - 25, 0):y + 25, max(x - 50, 0):x + 50] = 0
    return points


def read_special(image, point, reach=READ_REACH):
    """
    Read the word around a point.

    Returns:
        SpecialPlate | None:
    """
    height, width = image.shape[:2]
    x1, y1 = max(int(point[0] - reach[0]), 0), max(int(point[1] - reach[1]), 0)
    x2, y2 = min(int(point[0] + reach[0]), width), min(int(point[1] + reach[1]), height)
    if x2 - x1 < 30 or y2 - y1 < 12:
        return None
    rows = []
    for row in OcrSpecialPlate((x1, y1, x2, y2), name='OCR_SPECIAL_PLATE').detect_and_ocr(image):
        # The box is in px of the larger picture, from the corner of the area
        left, top, right, bottom = row.box
        middle = x1 + ((left + right) // 2 - x1) // READ_SCALE, y1 + ((top + bottom) // 2 - y1) // READ_SCALE
        rows.append((middle, max(int((right - left) / READ_SCALE), 30), row.ocr_text))
    for middle, width, text in rows:
        if is_special_word(text):
            return SpecialPlate(middle, width, text, name=name_below(middle, width, rows))
    return None


def name_below(point, width, rows):
    """
    Args:
        point (tuple[int, int]): Middle of the word
        width (int): Of the word
        rows (list[tuple]): (middle, width, text) of what was read around it

    Returns:
        str: Name on the same plate, '' if none was read
    """
    names = [(y, text) for (x, y), _, text in rows
             if abs(x - point[0]) <= NAME_ASIDE * width and NAME_DOWN[0] * width <= y - point[1] <= NAME_DOWN[1] * width
             and not text.isascii()]
    return min(names)[1].strip() if names else ''


def special_plate_name(image, plate):
    """
    Returns:
        str: Name on the plate with this word. Close by the plate is larger than what is read around a glow
    """
    if plate.name:
        return plate.name
    (x, y), width = plate.point, plate.width
    near = read_special(image, (x, int(y + width * 0.35)), reach=(max(width * 1.1, READ_REACH[0]), width * 0.6))
    return near.name if near is not None else ''


def track_special(image, plate):
    """
    The glow of a word that was read a moment ago, ~3 ms where a reading takes half a second. It is no proof, before a
    card flies the word is read again.

    Args:
        image: Screenshot, RGB
        plate (SpecialPlate): Where it is expected now

    Returns:
        SpecialPlate | None:
    """
    (x, y), (dx, dy) = plate.point, TRACK_REACH
    area = (max(x - dx, PLATE_AREA[0]), max(y - dy, PLATE_AREA[1]),
            min(x + dx, PLATE_AREA[2]), min(y + dy, PLATE_AREA[3]))
    if area[2] - area[0] < 120 or area[3] - area[1] < 60:
        return None
    points = glow_candidates(image, area)
    return replace(plate, point=min(points, key=lambda p: math.dist(p, plate.point))) if points else None


def special_plates(image, area=PLATE_AREA):
    """
    Args:
        image: Screenshot, RGB
        area (tuple): Where to look

    Returns:
        list[SpecialPlate]:
    """
    plates = []
    for point in glow_candidates(image, area):
        plate = read_special(image, point)
        # Two glows can belong to one word
        if plate is not None and all(math.dist(plate.point, other.point) > plate.width for other in plates):
            plates.append(plate)
    return plates


def special_fight_plates(image, bars=None):
    """
    The word above the HP bars only, for the looks of a fight: the glow costs ~1 ms a bar, the letters are read where
    it shows.

    Args:
        image: Screenshot, RGB
        bars (list[EnemyBar] | None): enemy_bars()

    Returns:
        list[SpecialPlate]:
    """
    if bars is None:
        from tasks.combat.enemy import enemy_bars
        bars = enemy_bars(image)
    plates = []
    for bar in bars:
        x, y = int(bar.center[0]), int(bar.y)
        area = (max(x - BAR_SIDES, 0), max(y - BAR_ABOVE, 0), min(x + BAR_SIDES, image.shape[1]), y)
        if area[3] - area[1] < 20:
            continue
        points = glow_candidates(image, area)[:1]
        plates += [plate for plate in (read_special(image, point) for point in points) if plate is not None]
    return plates
