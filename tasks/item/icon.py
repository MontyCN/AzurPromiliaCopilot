"""
Find item icons on screen with the icons of the game data.

The icons in assets/item/icons are the game's own sprites on a transparent
background (see docs/DATA.md). On screen the game draws a sprite at a fixed
ratio of its source size, on top of a cell whose color tells the quality, so
an icon is matched with its alpha as the mask and only its scale to choose:

    from tasks.item.icon import ItemIcon
    from tasks.item.keywords import Item

    WHEAT_SEED = ItemIcon(Item.find(310001))
    button = WHEAT_SEED.find(self.device.image, area=SEED_STRIP, scale=SCALE_HOME_STRIP)
    if button is not None:
        self.device.click(button)

Items that only differ in quality share one picture: an icon tells the kind
of an item, not its quality.
"""
import json
import os

import cv2
import numpy as np

from alasio.base.image.imfile import crop
from alasio.ext import env

from module.base.button import ClickButton

ICON_INDEX = 'assets/item/icons/index.json'
# Screen pixels per source pixel of the sprite
# Item grid of the bag
SCALE_BAG = 0.32
# Inventory strips of the homestead: seed warehouse, food table
SCALE_HOME_STRIP = 0.34
# The scale is tried a few percent around the given one, a pixel more or less changes the result a lot
SCALE_STEPS = (1.0, 0.98, 1.02, 0.96, 1.04)
DEFAULT_SIMILARITY = 0.8


class IconIndex:
    _data = None

    @classmethod
    def source_size(cls, icon):
        """
        Args:
            icon (str): Icon path in the game, `Item.icon`

        Returns:
            tuple[int, int]: (width, height) of the game's sprite
        """
        if cls._data is None:
            file = os.path.join(str(env.PROJECT_ROOT), ICON_INDEX)
            with open(file, encoding='utf-8') as f:
                cls._data = json.load(f)['icons']
        return tuple(cls._data[icon]['source_size'])


class ItemIcon:
    def __init__(self, item):
        """
        Args:
            item (ItemBase): An Item or a Currency keyword with an exported icon
        """
        if not item.icon_file:
            raise ValueError(f'{item} has no icon in {os.path.dirname(ICON_INDEX)}')
        self.item = item
        self.name = item.name
        self._image = None
        self._templates = {}

    def __str__(self):
        return f'ItemIcon({self.item.name}, {self.item.cn})'

    __repr__ = __str__

    @property
    def image(self):
        """
        Returns:
            tuple[np.ndarray, np.ndarray]: RGB image and alpha
        """
        if self._image is None:
            file = os.path.join(str(env.PROJECT_ROOT), self.item.icon_file)
            data = cv2.imdecode(np.fromfile(file, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
            self._image = cv2.cvtColor(data[:, :, :3], cv2.COLOR_BGR2RGB), data[:, :, 3]
        return self._image

    def template(self, scale):
        """
        Args:
            scale (float): Screen pixels per source pixel

        Returns:
            tuple[np.ndarray, np.ndarray]: RGB template and its 3-channel mask at that scale
        """
        try:
            return self._templates[scale]
        except KeyError:
            pass
        rgb, alpha = self.image
        width, height = IconIndex.source_size(self.item.icon)
        size = (max(1, round(width * scale)), max(1, round(height * scale)))
        rgb = cv2.resize(rgb, size, interpolation=cv2.INTER_AREA)
        alpha = cv2.resize(alpha, size, interpolation=cv2.INTER_AREA)
        # Opaque pixels only, the soft edge blends with whatever the cell is
        mask = (alpha >= 250).astype(np.uint8)
        template = rgb, cv2.merge([mask, mask, mask])
        self._templates[scale] = template
        return template

    def release(self):
        self._image = None
        self._templates = {}

    @staticmethod
    def _match(image, rgb, mask):
        res = cv2.matchTemplate(image, rgb, cv2.TM_CCOEFF_NORMED, mask=mask)
        # A flat area under the mask has no variance
        res[~np.isfinite(res)] = 0
        return res

    def opacity(self, image, center, scale, shift=5):
        """
        How opaque the icon is drawn at a known place: a game greys an icon out by drawing it half transparent.

        Args:
            image: Screenshot in RGB
            center (tuple[int, int]):
            scale (float): See SCALE_*
            shift (int): Pixels it may be off its place

        Returns:
            tuple[float, float]: Similarity (0 to 1), and the contrast on screen as a part of the contrast of the icon,
                about 1 for an opaque one. Says nothing where the similarity is low
        """
        rgb, mask = self.template(scale)
        height, width = rgb.shape[:2]
        x, y = center[0] - width // 2, center[1] - height // 2
        cropped = crop(image, (x - shift, y - shift, x + width + shift, y + height + shift), copy=False)
        _, sim, _, (dx, dy) = cv2.minMaxLoc(self._match(cropped, rgb, mask))
        shown = mask > 0
        icon = rgb[shown].astype(np.float32)
        seen = cropped[dy:dy + height, dx:dx + width][shown].astype(np.float32)
        icon -= icon.mean()
        return float(sim), float((icon * (seen - seen.mean())).sum() / max(float((icon ** 2).sum()), 1.))

    def _candidates(self, cropped, scale, count=3):
        """
        A masked match costs a lot on a big area, so look for the places worth a closer look
        on a half size image first.

        Returns:
            list[tuple[int, int]]: Upper-left points in `cropped`, at full size
        """
        rgb, mask = self.template(scale)
        if rgb.shape[0] < 24 or rgb.shape[1] < 24:
            return []
        small = cv2.resize(cropped, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        rgb = cv2.resize(rgb, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        mask = cv2.resize(mask, (rgb.shape[1], rgb.shape[0]), interpolation=cv2.INTER_NEAREST)
        if rgb.shape[0] > small.shape[0] or rgb.shape[1] > small.shape[1] or not mask.any():
            return []
        res = self._match(small, rgb, mask)
        points = []
        for _ in range(count):
            _, sim, _, (x, y) = cv2.minMaxLoc(res)
            if sim <= 0.3:
                break
            points.append((x * 2, y * 2))
            # Not the same icon again
            height, width = rgb.shape[:2]
            res[max(y - height // 2, 0):y + height // 2 + 1, max(x - width // 2, 0):x + width // 2 + 1] = 0
        return points

    def match(self, image, area, scale):
        """
        Args:
            image: Screenshot in RGB
            area (tuple): (x1, y1, x2, y2) to search in
            scale (float): See SCALE_*

        Returns:
            tuple[float, tuple]: Best similarity (0 to 1) and where, (x1, y1, x2, y2) on the screenshot
        """
        x1, y1, x2, y2 = area
        cropped = image[y1:y2, x1:x2]
        best = (0., (x1, y1, x1, y1))
        for px, py in self._candidates(cropped, scale):
            for step in SCALE_STEPS:
                rgb, mask = self.template(round(scale * step, 4))
                height, width = rgb.shape[:2]
                # A few pixels around the candidate, the half size match is not exact
                wx1, wy1 = max(px - 6, 0), max(py - 6, 0)
                window = cropped[wy1:py + height + 6, wx1:px + width + 6]
                if height > window.shape[0] or width > window.shape[1] or not mask.any():
                    continue
                res = self._match(window, rgb, mask)
                _, sim, _, point = cv2.minMaxLoc(res)
                if sim > best[0]:
                    x, y = point[0] + wx1 + x1, point[1] + wy1 + y1
                    best = (float(sim), (x, y, x + width, y + height))
        return best

    def find(self, image, area, scale, similarity=DEFAULT_SIMILARITY):
        """
        Returns:
            ClickButton | None: The icon on screen, None if it is not in the area
        """
        sim, where = self.match(image, area, scale)
        if sim < similarity:
            return None
        return ClickButton(where, name=f'ICON_{self.item.name}')

    def find_all(self, image, area, scale, similarity=DEFAULT_SIMILARITY, limit=12):
        """
        Every place the icon appears, e.g. the stacks of an item that do not merge.

        Returns:
            list[ClickButton]: From top to bottom, left to right
        """
        x1, y1, x2, y2 = area
        image = image.copy()
        out = []
        for _ in range(limit):
            sim, where = self.match(image, area, scale)
            if sim < similarity:
                break
            out.append(ClickButton(where, name=f'ICON_{self.item.name}'))
            # Paint it over and look for the next one
            image[where[1]:where[3], where[0]:where[2]] = 0
        out.sort(key=lambda b: (b.area[1] // 40, b.area[0]))
        return out


def item_find(image, items, area, scale, similarity=DEFAULT_SIMILARITY):
    """
    Find which of the given items are in an area.

    Icons of one family look alike (every seed is a bag with its crop, 0.8 between two of them
    is common), so pass the whole family that the page can show, not just the one wanted:
    where two icons claim the same place the better one wins. Leave out what cannot be there,
    e.g. the stamina currency looks like the stamina potion.

    Args:
        image: Screenshot in RGB
        items (list[ItemIcon]): Candidates
        area (tuple): (x1, y1, x2, y2)
        scale (float): See SCALE_*
        similarity (float):

    Returns:
        dict[ItemIcon, ClickButton]: Icons found and where
    """
    found = []
    for icon in items:
        sim, where = icon.match(image, area, scale)
        if sim >= similarity:
            found.append((sim, icon, where))
    found.sort(key=lambda row: row[0], reverse=True)
    out = {}
    taken = []
    for sim, icon, where in found:
        x, y = (where[0] + where[2]) // 2, (where[1] + where[3]) // 2
        if any(x1 <= x <= x2 and y1 <= y <= y2 for x1, y1, x2, y2 in taken):
            continue
        taken.append(where)
        out[icon] = ClickButton(where, name=f'ICON_{icon.item.name}')
    return out
