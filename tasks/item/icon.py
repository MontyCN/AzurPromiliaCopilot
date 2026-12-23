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
from functools import lru_cache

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
        self._pixels = {}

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
        self._pixels = {}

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

    def _shown(self, scale):
        """
        Returns:
            tuple[np.ndarray, np.ndarray, float]: Which pixels of the template are opaque, their colors less the mean
                of each channel, and the norm of those
        """
        try:
            return self._pixels[scale]
        except KeyError:
            pass
        rgb, mask = self.template(scale)
        shown = np.flatnonzero(mask[:, :, 0])
        colors = rgb.reshape(-1, 3)[shown].astype(np.float32)
        colors -= colors.mean(axis=0) if len(shown) else 0
        self._pixels[scale] = shown, colors, float(np.sqrt((colors ** 2).sum()))
        return self._pixels[scale]

    def match_at(self, image, center, scale, shift=3):
        """
        match() at a known place, the same similarity as cv2.TM_CCOEFF_NORMED with a mask: that takes 20 ms however
        small the image is.

        Args:
            image: Screenshot in RGB
            center (tuple[int, int]): Where the center of the icon is, `shift` pixels more or less
            scale (float): See SCALE_*
            shift (int):

        Returns:
            tuple[float, tuple]: Best similarity (0 to 1) and where, (x1, y1, x2, y2) on the screenshot
        """
        best = (0., (*center, *center))
        for step in SCALE_STEPS:
            step = round(scale * step, 4)
            height, width = self.template(step)[0].shape[:2]
            shown, colors, norm = self._shown(step)
            x1, y1 = center[0] - width // 2, center[1] - height // 2
            for y in range(max(y1 - shift, 0), min(y1 + shift, image.shape[0] - height) + 1):
                for x in range(max(x1 - shift, 0), min(x1 + shift, image.shape[1] - width) + 1):
                    seen = image[y:y + height, x:x + width].reshape(-1, 3)[shown].astype(np.float32)
                    seen -= seen.mean(axis=0)
                    spread = float(np.sqrt((seen ** 2).sum()))
                    sim = float((seen * colors).sum()) / (spread * norm) if spread * norm > 0 else 0.
                    if sim > best[0]:
                        best = (sim, (x, y, x + width, y + height))
            if best[0] < CELL_CLOSE:
                break
            # Found: another scale moves it by a pixel at most
            x1, y1, x2, y2 = best[1]
            center, shift = ((x1 + x2) // 2, (y1 + y2) // 2), 1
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


"""
The grid of the bag: cells at a fixed pitch, a dark bar with the count under each icon. Searching the whole grid for
64 icons took 30 s of CPU a view, looking into its cells takes 1 or 2.
"""
GRID_COLUMNS = tuple(156 + 99.4 * column for column in range(8))
GRID_PITCH = 111
# From the top of the bar to the center of the icon above it, and the height of the bar
GRID_ICON_UP, GRID_BAR = 40, 18
# The descriptor: a cell and an icon at a quarter of their size
CELL_SIZE, CELL_SHRINK = 88, 4
# Pixels an icon may be off the center of its cell: 3 sideways and 6 up or down were seen, match_at() looks 3 further
CELL_SHIFTS = tuple((dx, dy) for dy in (-9, -6, -3, 0, 3, 6, 9) for dx in (-3, 0, 3))
# Icons of a cell that get the full match: the best two of the descriptor. The right one was the first in every frame,
# but not by a fixed similarity: a dark card has 0.72 where most icons have 0.9
CELL_CANDIDATES, CELL_SIMILARITY = 2, 0.4
# A close look at the scale itself below this is no match at another one of SCALE_STEPS
CELL_CLOSE = 0.5


@lru_cache(maxsize=512)
def item_icon(item):
    """
    Returns:
        ItemIcon: The same one each time, with its templates
    """
    return ItemIcon(item)


@lru_cache(maxsize=512)
def _icon_descriptor(icon, scale):
    """
    Returns:
        tuple[np.ndarray, np.ndarray]: The icon in the middle of a cell and its opacity, at a quarter of the size
    """
    rgb, mask = icon.template(scale)
    height, width = rgb.shape[:2]
    canvas = np.zeros((CELL_SIZE, CELL_SIZE, 3), np.float32)
    opaque = np.zeros((CELL_SIZE, CELL_SIZE), np.float32)
    cut_y, cut_x = max(height - CELL_SIZE, 0) // 2, max(width - CELL_SIZE, 0) // 2
    rgb, mask = rgb[cut_y:cut_y + CELL_SIZE, cut_x:cut_x + CELL_SIZE], mask[cut_y:cut_y + CELL_SIZE,
                                                                            cut_x:cut_x + CELL_SIZE, 0]
    y, x = (CELL_SIZE - rgb.shape[0]) // 2, (CELL_SIZE - rgb.shape[1]) // 2
    canvas[y:y + rgb.shape[0], x:x + rgb.shape[1]] = rgb * mask[..., None]
    opaque[y:y + rgb.shape[0], x:x + rgb.shape[1]] = mask
    size = (CELL_SIZE // CELL_SHRINK,) * 2
    weight = cv2.resize(opaque, size, interpolation=cv2.INTER_AREA)
    small = cv2.resize(canvas, size, interpolation=cv2.INTER_AREA) / np.maximum(weight, 1e-6)[..., None]
    return small, np.where(weight > 0.5, weight, 0.)


def grid_cells(image, area):
    """
    Args:
        image: Screenshot in RGB
        area (tuple): (x1, y1, x2, y2) of the grid of the bag

    Returns:
        list[tuple[int, int]]: Center of the icon of each cell with a count under it, from top to bottom, left to
            right. Empty if no grid is seen
    """
    x1, y1, x2, y2 = area
    dark = image[y1:y2, x1:x2].max(axis=2) < 75
    columns = np.array([dark[:, int(x - x1) - 36:int(x - x1) + 36].mean(axis=1) for x in GRID_COLUMNS])
    total = np.concatenate([np.zeros((len(columns), 1)), np.cumsum(columns, axis=1)], axis=1)
    # Darkness of a bar that starts at each y, and of the line of the quality right above it
    bar = (total[:, GRID_BAR:] - total[:, :-GRID_BAR]) / GRID_BAR
    is_bar = bar > 0.7
    above = np.ones_like(bar)
    above[:, 4:] = (total[:, 3:3 + bar.shape[1] - 4] - total[:, :bar.shape[1] - 4]) / 3
    edge = is_bar & (above < 0.3)
    score = [edge[:, start::GRID_PITCH].sum() for start in range(GRID_PITCH)]
    start = int(np.argmax(score))
    if not score[start]:
        return []
    out = []
    for top in range(start, bar.shape[1], GRID_PITCH):
        out += [(round(x), y1 + top - GRID_ICON_UP) for x, seen in zip(GRID_COLUMNS, is_bar[:, top]) if seen]
    return out


def item_find_grid(image, items, area, scale=SCALE_BAG, similarity=DEFAULT_SIMILARITY):
    """
    item_find() for the grid of the bag: finds the cells, compares each with a small picture of every icon and matches
    only the best few of them in full size. The same icons as item_find() finds, for a hundredth of the search.

    Args:
        image: Screenshot in RGB
        items (list[ItemIcon]): Candidates
        area (tuple): (x1, y1, x2, y2)
        scale (float): See SCALE_*
        similarity (float):

    Returns:
        dict[ItemIcon, ClickButton]: Icons found and where, without those of the cells cut off at the top
    """
    half = CELL_SIZE // 2
    margin = half + max(dx for dx, _ in CELL_SHIFTS)
    cells = [(x, y) for x, y in grid_cells(image, area)
             if margin <= x <= image.shape[1] - margin and margin <= y <= image.shape[0] - margin and y >= area[1] + 25]
    if not items:
        return {}
    if not cells:
        # No bar of a count to go by
        return item_find(image, items, area, scale, similarity)
    size = (CELL_SIZE // CELL_SHRINK,) * 2
    seen = np.array([cv2.resize(image[y + dy - half:y + dy + half, x + dx - half:x + dx + half], size,
                                interpolation=cv2.INTER_AREA)
                     for x, y in cells for dx, dy in CELL_SHIFTS], np.float32).reshape(-1, size[0] * size[1], 3)
    pictures = [_icon_descriptor(icon, scale) for icon in items]
    icons = np.array([picture for picture, _ in pictures], np.float32).reshape(len(items), -1, 3)
    weights = np.array([weight for _, weight in pictures], np.float32).reshape(len(items), -1)
    weights /= np.maximum(weights.sum(axis=1, keepdims=True), 1e-6)
    seen -= seen.mean(axis=(1, 2), keepdims=True)
    icons = icons - (icons * weights[..., None]).sum(axis=1, keepdims=True)
    # Masked correlation of every cell with every icon, the colors one by one like cv2.TM_CCOEFF_NORMED
    product = sum(seen[..., c] @ (icons[..., c] * weights).T for c in range(3))
    spread = sum(seen[..., c] ** 2 @ weights.T - (seen[..., c] @ weights.T) ** 2 for c in range(3))
    norm = np.sqrt(np.maximum(spread, 1e-3) * np.maximum((icons ** 2 * weights[..., None]).sum(axis=(1, 2)), 1e-3))
    alike = (product / norm).reshape(len(cells), len(CELL_SHIFTS), len(items))
    shifts, alike = alike.argmax(axis=1), alike.max(axis=1)
    found = {}
    for (x, y), shift, row in zip(cells, shifts, alike):
        for index in np.argsort(-row)[:CELL_CANDIDATES]:
            if row[index] < CELL_SIMILARITY:
                break
            icon = items[index]
            dx, dy = CELL_SHIFTS[shift[index]]
            sim, where = icon.match_at(image, (x + dx, y + dy), scale)
            if sim >= similarity and sim > found.get(icon, (0.,))[0]:
                found[icon] = sim, where
    out, taken = {}, []
    for icon, (_, where) in sorted(found.items(), key=lambda row: row[1][0], reverse=True):
        x, y = (where[0] + where[2]) // 2, (where[1] + where[3]) // 2
        if any(x1 <= x <= x2 and y1 <= y <= y2 for x1, y1, x2, y2 in taken):
            continue
        taken.append(where)
        out[icon] = ClickButton(where, name=f'ICON_{icon.item.name}')
    return out
