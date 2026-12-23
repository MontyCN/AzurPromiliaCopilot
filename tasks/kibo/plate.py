"""
Name plates of wild kibo.

A wild kibo carries a plate above it, on the world HUD and in star-link mode: 「Lv.N」 in a dark box with the name
below. The round icon right of the box (a white card glyph in a cyan ring) is the count of the star-link catches of the
species: the ring is lit by a fifth per catch. A species that was never caught has no icon (live 12-23: 木兜兜 and
林蓬蓬, 0 / 5, seen from 5 m in 13 pictures, and on 44 kept pictures no icon without a lit ring).

    plates = kibo_plates(self.device.image)         # those with the icon
    plates = kibo_level_plates(self.device.image)   # every plate, by its Lv.
    plates[0].body  # where to put the crosshair

The body of the kibo is below the icon, a little to the left (PLATE_BODY, measured on 嘟噜 and 萤萤 at 5-20 m, day and
night). A plate near the camera is larger, up to twice.
"""
import math
from dataclasses import dataclass

import cv2
import numpy as np

from alasio.base.image.color import rgb2luma

from assets.kibo.plate.asset import KIBO_PLATE_ICON, KIBO_PLATE_LEVEL
from module.base.button import get_button


# The body of a kibo from the centre of the icon of its plate, screen px: measured on 10 labelled frames of
# 嘟噜, 目绒兔 and 萤萤 at 5-20 m, day and night (r4 / r5 sessions): dx -7 to -18, mean -13; dy 30 to 47, mean 38.
# The plate keeps this offset at any distance, the hit cylinder is 0.5 m: ~62 px at 5 m, ~31 at 10 m, ~16 at 20 m
PLATE_BODY = (-13, 38)
# Plates are looked for in this area: the card column, the buttons and the top bar never carry one
PLATE_AREA = (100, 40, 1180, 640)
# The dot of the crosshair in the plain ring looks like the icon (0.66-0.69), a plate is never right on it
CROSSHAIR_DOT = (640, 360)


@dataclass
class KiboPlate:
    # Centre of the icon of the plate
    icon: tuple
    similarity: float
    # Size of the plate against that of a far one
    scale: float = 1.
    # Found by its 「Lv.」: whether it has the icon is not known, `icon` is where that would be
    level: bool = False
    # Read once by plate_name(), None if not yet
    name: str | None = None

    @property
    def body(self):
        return (self.icon[0] + int(round(PLATE_BODY[0] * self.scale)),
                self.icon[1] + int(round(PLATE_BODY[1] * self.scale)))

    def distance(self, point):
        return math.hypot(self.body[0] - point[0], self.body[1] - point[1])

    def __str__(self):
        return f'KiboPlate({self.icon[0]}, {self.icon[1]}, {self.similarity:.2f})'

    __repr__ = __str__


def kibo_plates(image, area=PLATE_AREA, similarity=None):
    """
    Args:
        image: Screenshot, RGB
        area (tuple): (x1, y1, x2, y2) to look in
        similarity (float): None for the similarity of KIBO_PLATE_ICON

    Returns:
        list[KiboPlate]: Best first
    """
    templates = get_button(KIBO_PLATE_ICON).templates
    similarity = templates[0].similarity if similarity is None else similarity
    th, tw = templates[0].image_luma.shape[:2]
    x1, y1, x2, y2 = area
    luma = rgb2luma(image[y1:y2, x1:x2])
    # The icon over a dark scene, the sky, bright grass: the best of the frames
    res = np.max([cv2.matchTemplate(luma, t.image_luma, cv2.TM_CCOEFF_NORMED) for t in templates], axis=0)
    res[~np.isfinite(res)] = -1
    plates = []
    while True:
        _, sim, _, (x, y) = cv2.minMaxLoc(res)
        if sim < similarity:
            break
        res[max(y - 12, 0):y + 13, max(x - 12, 0):x + 13] = -1
        icon = (x + x1 + tw // 2, y + y1 + th // 2)
        if abs(icon[0] - CROSSHAIR_DOT[0]) <= 4 and abs(icon[1] - CROSSHAIR_DOT[1]) <= 4:
            continue
        plates.append(KiboPlate(icon=icon, similarity=round(float(sim), 3)))
    return plates


def _half_templates():
    templates = get_button(KIBO_PLATE_ICON).templates
    return [cv2.resize(t.image_luma, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA) for t in templates]


_HALF = []


def kibo_plates_fast(image, area=PLATE_AREA, similarity=None, pre=0.6):
    """
    kibo_plates() for every frame of a walk: the icon is looked for at half size first (a sixteenth of the work),
    each candidate is confirmed at full size in a small window around it. kibo_plates() takes ~0.3 s on the host
    (four 16 px templates over the whole scene), too slow for the 0.3 s screenshots of the navigator.

    Args:
        image: Screenshot, RGB
        area (tuple): (x1, y1, x2, y2) to look in
        similarity (float): None for the similarity of KIBO_PLATE_ICON
        pre (float): Similarity a half-size candidate needs

    Returns:
        list[KiboPlate]: Best first
    """
    templates = get_button(KIBO_PLATE_ICON).templates
    if not _HALF:
        _HALF.extend(_half_templates())
    similarity = templates[0].similarity if similarity is None else similarity
    th, tw = templates[0].image_luma.shape[:2]
    x1, y1, x2, y2 = area
    luma = rgb2luma(image[y1:y2, x1:x2])
    small = cv2.resize(luma, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)
    res = np.max([cv2.matchTemplate(small, t, cv2.TM_CCOEFF_NORMED) for t in _HALF], axis=0)
    res[~np.isfinite(res)] = -1
    plates = []
    for _ in range(40):
        _, sim, _, (x, y) = cv2.minMaxLoc(res)
        if sim < pre:
            break
        res[max(y - 6, 0):y + 7, max(x - 6, 0):x + 7] = -1
        wx, wy = max(x * 2 - 8, 0), max(y * 2 - 8, 0)
        window = luma[wy:y * 2 + th + 8, wx:x * 2 + tw + 8]
        if window.shape[0] < th or window.shape[1] < tw:
            continue
        full = np.max([cv2.matchTemplate(window, t.image_luma, cv2.TM_CCOEFF_NORMED) for t in templates], axis=0)
        full[~np.isfinite(full)] = -1
        _, sim, _, (px, py) = cv2.minMaxLoc(full)
        if sim < similarity:
            continue
        icon = (wx + px + x1 + tw // 2, wy + py + y1 + th // 2)
        if abs(icon[0] - CROSSHAIR_DOT[0]) <= 4 and abs(icon[1] - CROSSHAIR_DOT[1]) <= 4:
            continue
        if any(abs(icon[0] - p.icon[0]) <= 12 and abs(icon[1] - p.icon[1]) <= 12 for p in plates):
            continue
        plates.append(KiboPlate(icon=icon, similarity=round(float(sim), 3)))
    plates.sort(key=lambda p: -p.similarity)
    return plates


# Sizes of the 「Lv.」 against the template, that of a kibo right before the camera
LEVEL_SCALES = (.4, .46, .53, .61, .7, .81, .93, 1.07)
# Size of the template's plate against that of a far one, whose icon KIBO_PLATE_ICON is
LEVEL_FAR = .41
# The scene is made smaller instead of the template larger: the template is matched at this size
LEVEL_SEARCH = .52
# From the middle of the 「Lv.」 to that of the icon, on a far plate
LEVEL_ICON = (24, -2)
# The tracker of the quests names levels too (「Lv.77呼姆猴」)
TRACKER_AREA = (40, 150, 300, 300)


def kibo_level_plates(image, area=PLATE_AREA, similarity=None):
    """
    The plates of every wild kibo, also of a species that was never caught: by the 「Lv.」 at any size. Costs about
    twice kibo_plates(), for a look round, not for every frame of a walk.

    An enemy with an HP bar has a 「Lv.」 too, and a word of the scene may look like one: read the name before anything
    is done about a kibo.

    Args:
        image: Screenshot, RGB
        area (tuple): (x1, y1, x2, y2) to look in
        similarity (float): None for the similarity of KIBO_PLATE_LEVEL

    Returns:
        list[KiboPlate]: Best first
    """
    button = get_button(KIBO_PLATE_LEVEL).templates[0]
    similarity = button.similarity if similarity is None else similarity
    template = cv2.resize(button.image_luma, None, fx=LEVEL_SEARCH, fy=LEVEL_SEARCH, interpolation=cv2.INTER_AREA)
    th, tw = template.shape[:2]
    x1, y1, x2, y2 = area
    luma = rgb2luma(np.ascontiguousarray(image[y1:y2, x1:x2]))
    found = []
    for scale in LEVEL_SCALES:
        zoom = LEVEL_SEARCH / scale
        scene = cv2.resize(luma, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_AREA if zoom < 1 else cv2.INTER_LINEAR)
        if scene.shape[0] < th or scene.shape[1] < tw:
            continue
        res = cv2.matchTemplate(scene, template, cv2.TM_CCOEFF_NORMED)
        res[~np.isfinite(res)] = -1
        while True:
            _, sim, _, (x, y) = cv2.minMaxLoc(res)
            if sim < similarity:
                break
            res[max(y - th, 0):y + th + 1, max(x - tw, 0):x + tw + 1] = -1
            size = scale / LEVEL_FAR
            icon = (int(round((x + tw / 2) / zoom + x1 + LEVEL_ICON[0] * size)),
                    int(round((y + th / 2) / zoom + y1 + LEVEL_ICON[1] * size)))
            found.append(KiboPlate(icon=icon, similarity=round(float(sim), 3), scale=round(size, 2), level=True))
    plates = []
    for plate in sorted(found, key=lambda p: -p.similarity):
        x, y = plate.icon
        if TRACKER_AREA[0] <= x <= TRACKER_AREA[2] and TRACKER_AREA[1] <= y <= TRACKER_AREA[3]:
            continue
        if all(abs(plate.icon[0] - p.icon[0]) > 24 * p.scale or abs(plate.icon[1] - p.icon[1]) > 14 * p.scale
               for p in plates):
            plates.append(plate)
    return plates


def has_label(image, plate):
    """
    A plate carries 「Lv.N」 in a dark box left of its icon. A firefly above the PL10222 tent matched the icon at
    0.71 with a flat night sky there (grey std 2.3); real plates measured 28-48, near or far, day or night.
    """
    x, y = plate.icon
    if getattr(image, 'shape', None) is None or x < 44 or y < 6:
        return True
    level = cv2.cvtColor(np.ascontiguousarray(image[y - 6:y + 6, x - 44:x - 10]), cv2.COLOR_RGB2GRAY)
    return level.size == 0 or float(level.std()) >= 12.
