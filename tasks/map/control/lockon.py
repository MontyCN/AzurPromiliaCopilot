"""
The lock-on button of the HUD on foot, on or off. One reading for the walk and the fights.

Locked on, its disc fills with gold and gets a dark rim; the four spikes stay white. The button is see-through, so gold
alone tells little: over 12-20 to 12-23 the walk took the orange star of a tracked quest behind the button for the lock
10 to 14 times a day and tapped lock-on on instead of off, and sunlit ground reads as gold all over.
"""
import cv2
import numpy as np

from alasio.base.image.color import rgb2luma

from assets.combat.lock.asset import LOCK_STAR
from module.base.button import ClickButton, get_button

FIGHT_LOCKON = ClickButton((819, 519, 843, 543), name='FIGHT_LOCKON')
# Share of gold inside the button: 0.50 to 0.68 locked on
LOCKON_GOLD = 0.30
# The same in the quarter that has the least of it: 0.32 to 0.58 locked on, up to 0.19 with a quest star behind
LOCKON_GOLD_QUARTER = 0.25
# Brightness of the rim against that of the disc: 0.25 to 0.77 locked on, 0.98 and more on golden ground
LOCKON_RIM = 0.88
# Pixels from the middle of the button
LOCKON_DISC = (16., 22.)
LOCKON_EDGE = (24.5, 26.5)

# Where the star is looked for: the scene without the edge
LOCK_STAR_AREA = (60, 40, 1220, 680)
# Red over the other channels in the glow around the star, more than farther out: 34 to 120 on 14 frames of 12-24, a
# lamp or a sparkle has none
LOCK_STAR_RED = 15
LOCK_STAR_GLOW = (7., 12.)
LOCK_STAR_OUT = (19., 23.)


def _rings():
    size = int(LOCKON_EDGE[1]) + 1
    y, x = np.mgrid[-size:size, -size:size] + 0.5
    away = np.hypot(x, y)
    return size, *((away >= low) & (away < high) for low, high in (LOCKON_DISC, LOCKON_EDGE))


LOCKON_SIZE, LOCKON_DISC_MASK, LOCKON_EDGE_MASK = _rings()


def is_lockon_active(image):
    """
    Args:
        image (np.ndarray | None): Screenshot, 1280x720

    Returns:
        bool: If the lock-on button is on

    Pages:
        in: page_main, on foot
    """
    if not isinstance(getattr(image, 'ndim', None), int) or image.ndim < 3:
        return False
    x1, y1, x2, y2 = FIGHT_LOCKON.area
    patch = image[y1:y2, x1:x2]
    if patch.shape[:2] != (y2 - y1, x2 - x1):
        return False
    rgb = patch.astype(np.int16)
    hue, saturation, value = cv2.split(cv2.cvtColor(patch, cv2.COLOR_RGB2HSV))
    gold = ((hue >= 15) & (hue <= 32) & (saturation >= 75) & (value >= 120)
            & (rgb[..., 0] >= rgb[..., 1] - 4) & (rgb[..., 0] - rgb[..., 2] >= 28))
    if gold.mean() < LOCKON_GOLD:
        return False
    y, x = gold.shape[0] // 2, gold.shape[1] // 2
    if min(part.mean() for part in (gold[:y, :x], gold[:y, x:], gold[y:, :x], gold[y:, x:])) < LOCKON_GOLD_QUARTER:
        return False
    x, y = (x1 + x2) // 2, (y1 + y2) // 2
    light = image[y - LOCKON_SIZE:y + LOCKON_SIZE, x - LOCKON_SIZE:x + LOCKON_SIZE].max(axis=2)
    return bool(np.median(light[LOCKON_EDGE_MASK]) < LOCKON_RIM * np.median(light[LOCKON_DISC_MASK]))


def lock_star(image):
    """
    Where the thing is that is locked on: it wears a star. The button only tells that something is.

    Args:
        image (np.ndarray): Screenshot, RGB

    Returns:
        tuple[int, int] | None: On the screen, None if no star shows, or if the button is off
    """
    if not is_lockon_active(image):
        return None
    button = get_button(LOCK_STAR)
    x1, y1, x2, y2 = LOCK_STAR_AREA
    luma = rgb2luma(np.ascontiguousarray(image[y1:y2, x1:x2]))
    found = np.max([cv2.matchTemplate(luma, t.image_luma, cv2.TM_CCOEFF_NORMED) for t in button.templates], axis=0)
    found[~np.isfinite(found)] = -1
    half = button.templates[0].image_luma.shape[0] // 2
    size = int(LOCK_STAR_OUT[1]) + 1
    rows, columns = np.mgrid[-size:size + 1, -size:size + 1]
    away = np.hypot(rows, columns)
    glow, out = ((away >= low) & (away < high) for low, high in (LOCK_STAR_GLOW, LOCK_STAR_OUT))
    for _ in range(5):
        _, similarity, _, (x, y) = cv2.minMaxLoc(found)
        if similarity < button.templates[0].similarity:
            return None
        found[max(y - half, 0):y + half + 1, max(x - half, 0):x + half + 1] = -1
        x, y = x + x1 + half, y + y1 + half
        part = image[y - size:y + size + 1, x - size:x + size + 1].astype(np.int16)
        red = part[..., 0] - part[..., 1:].max(axis=2)
        if red[glow].mean() - red[out].mean() >= LOCK_STAR_RED:
            return x, y
    return None
