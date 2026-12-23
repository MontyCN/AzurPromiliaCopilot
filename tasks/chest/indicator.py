"""
The chest indicator of the world HUD: near a chest that is still closed, the HUD draws a chest in a dark disc with
the distance below it ("20m"), where the chest is on screen, or at the edge of the screen with a green arrow
beside the disc pointing to where the chest is.

Chests are not on the big map, this is how a chest nearby shows: no indicator where a one-time chest of the data
should be means it was opened.
"""
import math
from dataclasses import dataclass

import numpy as np

from assets.chest.asset import CHEST_INDICATOR
from module.ocr.ocr import Digit
from tasks.map.resource.resource import view_angle

# Distance text below the disc, from the disc centre
DISTANCE_OFFSET = (-24, 13, 26, 31)
# Green of the arrow beside the disc
ARROW_SEARCH = 30
SCREEN_CENTRE_X = 640
# The ellipse the indicator of a chest out of view is held on, centre and half axes: 94 of 12-22 within 0.3 % of it.
# Where it is on it tells the direction: 90 degrees at the right end, behind at the bottom
HELD_CENTRE = (638, 364)
HELD_AXES = (416, 234)
HELD_FROM = 0.98


@dataclass
class ChestIndicator:
    # Screen centre of the disc
    point: tuple
    # Metres to the chest, 0 if unreadable
    distance: int
    # Where the arrow points: 'left', 'right', 'up', 'down', '' if the chest is on screen
    side: str = ''

    def _held(self):
        (cx, cy), (a, b) = HELD_CENTRE, HELD_AXES
        return (self.point[0] - cx) / a, (cy - self.point[1]) / b

    @property
    def held(self):
        """
        Returns:
            bool: If the chest is out of view, with an arrow beside the indicator or not
        """
        return math.hypot(*self._held()) >= HELD_FROM

    @property
    def bearing(self):
        """
        Returns:
            float: Degrees from the middle of the view to the chest, for the character, positive to the right
        """
        if self.held:
            return math.degrees(math.atan2(*self._held()))
        return view_angle(self.point[0], self.distance)

    def __str__(self):
        side = f', {self.side}' if self.side else ''
        return f'ChestIndicator(({self.point[0]:.0f}, {self.point[1]:.0f}), {self.distance}m{side})'

    __repr__ = __str__


def arrow_side(image, point):
    """
    Detect the green off-screen orbit arrow anywhere around the 360-degree disc perimeter
    (handling diagonal positions on the circular HUD indicator orbit ring, e.g. `above.webp`).

    Returns:
        str: Side of the disc the green arrow is on ('left', 'right', 'up', 'down'), '' if none
    """
    x, y = (int(v) for v in point)
    h, w = image.shape[:2]
    x1, y1 = max(0, x - 34), max(0, y - 34)
    x2, y2 = min(w, x + 35), min(h, y + 48)
    crop = image[y1:y2, x1:x2].astype(np.int16)
    if not crop.size:
        return ''
    yy, xx = np.ogrid[y1 - y:y2 - y, x1 - x:x2 - x]
    ring = (xx * xx + yy * yy) >= 15 * 15
    r, g, b = crop[..., 0], crop[..., 1], crop[..., 2]
    mask = (g > 180) & (g - r > 90) & (g - b > 60) & ring
    if int(mask.sum()) < 8:
        return ''
    ys, xs = np.nonzero(mask)
    mx = float(xs.mean()) + (x1 - x)
    my = float(ys.mean()) + (y1 - y)
    if abs(my) >= abs(mx) * 0.80:
        return 'down' if my > 0 else 'up'
    return 'right' if mx > 0 else 'left'


def chest_indicators(main):
    """
    Args:
        main (ModuleBase): On the world HUD

    Returns:
        list[ChestIndicator]: Nearest first
    """
    out = []
    for button in main.match_multi(CHEST_INDICATOR, similarity=0.8):
        x1, y1, x2, y2 = button.area
        point = ((x1 + x2) / 2, (y1 + y2) / 2)
        dx1, dy1, dx2, dy2 = DISTANCE_OFFSET
        area = (int(point[0] + dx1), int(point[1] + dy1), int(point[0] + dx2), int(point[1] + dy2))
        distance = Digit(area, name='OCR_CHEST_DISTANCE').ocr_single_line(main.device.image)
        out.append(ChestIndicator(point=point, distance=distance, side=arrow_side(main.device.image, point)))
    out.sort(key=lambda i: i.distance if i.distance else 999)
    return out


def indicator_position(indicator, position, camera):
    """
    Where the chest of an indicator is: its distance along the bearing of the indicator on screen.

    Args:
        indicator (ChestIndicator):
        position (tuple[float, float]): The player, world (x, z)
        camera (float): Bearing of the screen centre, degrees clockwise from north (z up)

    Returns:
        tuple[float, float] | None: World (x, z), None if the chest is off screen to the side or the distance is
            unreadable
    """
    if indicator.side in ('left', 'right') or not indicator.distance:
        return None
    bearing = math.radians(camera + indicator.bearing)
    return (position[0] + indicator.distance * math.sin(bearing),
            position[1] + indicator.distance * math.cos(bearing))
