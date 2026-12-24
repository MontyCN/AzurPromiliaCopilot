"""
The marker of a tracked node on the world HUD. 追踪 on the big map detail of a node (BigMap.teleport_track) puts its
icon on the world HUD where the node is, with the distance below ("296m"); 取消追踪 takes it off, the quest's own
marker comes back. The view cone of the minimap is drawn under the fog of war too: its bearing and the marker's
screen x give the bearing of the node, the distance the rest, a position where neither the minimap nor the big map
gives one (a map never explored is all fog).

Only a node of the map the character is on can be tracked: from another map the game asks to teleport there.
"""
import math
from dataclasses import dataclass

import cv2
import numpy as np

from module.ocr.ocr import Digit
from tasks.map.resource.resource import view_angle

# The marker's icon is the node's blue crystal with a white outline and no background of its own: found by colour,
# not a template (the scene behind it changes, a template with it did not match the same icon 712 m away)
CRYSTAL_SIZE = ((6, 16), (14, 30))
CRYSTAL_AREA = 40
# The distance below the crystal, from the crystal's bottom centre: white digits, a few dozen pixels of them
DISTANCE_OFFSET = (-22, 14, 30, 36)
DISTANCE_WHITE = (25, 150)
# Where the HUD has blue icons of its own: minimap, the icons of the quest list (the marker may pass over its
# text), top bar, right column, skills, bottom bar
HUD_AREAS = ((0, 0, 260, 220), (40, 220, 135, 400), (0, 0, 1280, 70), (1180, 0, 1280, 720),
             (840, 340, 1280, 720), (0, 620, 1280, 720))
# A node out of view has its icon on this ellipse round the view, as a chest has: centre and half axes, and the px the
# crystal is above the middle of the icon. The three captures of 12-03 lie within 1 % of it, the nodes of the two with a
# fix were some 125 degrees to the side. A marker inside this share of it is in view
HELD_CENTRE = (638, 364)
HELD_AXES = (416, 234)
HELD_ABOVE = 8
HELD_FROM = 0.97


@dataclass
class TrackedMarker:
    # Screen centre of the crystal
    point: tuple
    # Metres to the node, 0 if unreadable
    distance: int

    @property
    def held(self):
        """
        Returns:
            bool: If the node is out of view: where the marker is does not tell its direction, only the side
        """
        (cx, cy), (a, b) = HELD_CENTRE, HELD_AXES
        return math.hypot((self.point[0] - cx) / a, (self.point[1] + HELD_ABOVE - cy) / b) >= HELD_FROM

    def __str__(self):
        held = ', held' if self.held else ''
        return f'TrackedMarker(({self.point[0]:.0f}, {self.point[1]:.0f}), {self.distance}m{held})'

    __repr__ = __str__


def tracked_marker(main, kind=None):
    """
    Args:
        main (ModuleBase): On the world HUD
        kind (str): Kind of the node tracked, its icon is the same crystal for every kind

    Returns:
        TrackedMarker | None: The marker on the current frame, None if not on screen
    """
    image = main.device.image
    r, g, b = (image[..., k].astype(np.int16) for k in range(3))
    mask = ((b > 170) & (b - r > 60) & (g > 110)).astype(np.uint8)
    for x1, y1, x2, y2 in HUD_AREAS:
        mask[y1:y2, x1:x2] = 0
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    (wmin, wmax), (hmin, hmax) = CRYSTAL_SIZE
    for k in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[k])
        if not (wmin <= w <= wmax and hmin <= h <= hmax and area >= CRYSTAL_AREA):
            continue
        cx, bottom = x + w / 2, y + h
        dx1, dy1, dx2, dy2 = DISTANCE_OFFSET
        box = (int(cx + dx1), int(bottom + dy1), int(cx + dx2), int(bottom + dy2))
        text = image[box[1]:box[3], box[0]:box[2]]
        white = int((text.min(axis=2) > 225).sum()) if text.size else 0
        if not DISTANCE_WHITE[0] <= white <= DISTANCE_WHITE[1]:
            continue
        distance = Digit(box, name='OCR_TRACK_DISTANCE').ocr_single_line(image)
        if distance:
            return TrackedMarker(point=(cx, y + h / 2), distance=distance)
    return None


# The big map pins a tracked node that is off screen to its edge: its icon in a dark disc, an arrow toward the node.
# Its crystal is bigger than on the HUD; it lies within EDGE_BAND px of the screen border
EDGE_CRYSTAL_SIZE = ((10, 26), (26, 48))
EDGE_BAND = 140
# The buttons of the big map at the edges: title, close, filters, zoom, world map, kibo duel
BIGMAP_UI_AREAS = ((0, 0, 220, 75), (500, 0, 780, 75), (880, 0, 1280, 75), (1180, 290, 1280, 540),
                   (440, 630, 840, 690), (1040, 540, 1280, 720), (40, 500, 160, 600), (0, 680, 300, 720))
# The disc round the pinned icon is dark grey 18-22 px from the crystal's centre (61, 66, 68); a node drawn on the map
# has a light disc (150), the map behind an icon near the edge is coloured (water 54, 120, 132)
EDGE_DISC = (18, 22)
EDGE_DISC_MAX = 90
EDGE_DISC_SPREAD = 20


def bigmap_tracked_edge(image):
    """
    The marker of the tracked node pinned to the edge of the big map, when the node is off screen: a tap there
    centres the map on the node (live: 融冬湖 tracked, its icon then at the centre with a golden ring).

    Args:
        image (np.ndarray): The big map

    Returns:
        tuple[float, float] | None: Screen centre of its crystal
    """
    r, g, b = (image[..., k].astype(np.int16) for k in range(3))
    mask = ((b > 170) & (b - r > 60) & (g > 110)).astype(np.uint8)
    for x1, y1, x2, y2 in BIGMAP_UI_AREAS:
        mask[y1:y2, x1:x2] = 0
    h_img, w_img = mask.shape
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    (wmin, wmax), (hmin, hmax) = EDGE_CRYSTAL_SIZE
    for k in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[k])
        if not (wmin <= w <= wmax and hmin <= h <= hmax):
            continue
        cx, cy = x + w / 2, y + h / 2
        if min(cx, cy, w_img - cx, h_img - cy) > EDGE_BAND:
            continue
        yy, xx = np.ogrid[:h_img, :w_img]
        distance = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
        disc = image[(distance >= EDGE_DISC[0]) & (distance <= EDGE_DISC[1])].mean(axis=0)
        if disc.max() < EDGE_DISC_MAX and disc.max() - disc.min() < EDGE_DISC_SPREAD:
            return cx, cy
    return None


def marker_position(marker, node, camera, height=0.):
    """
    Where the player is from a tracked marker.

    Args:
        marker (TrackedMarker):
        node (tuple[float, float]): World (x, z) of the node tracked
        camera (float): Bearing of the screen centre, degrees clockwise from north (z up)
        height (float): Metres the node is above the player: the distance on the HUD is 3D (296 m to 雾叶密林 from
            灰石遗迹, 60 m higher, 290 m on the map; 712 m to 融冬湖 from 弗利斯城邦's landing, 99 m lower, 705 m)

    Returns:
        tuple[float, float] | None: World (x, z) of the player, None if the distance is unreadable or the node is held
    """
    if not marker.distance or marker.held:
        return None
    distance = math.sqrt(max(marker.distance ** 2 - height ** 2, 0.))
    bearing = math.radians(camera + view_angle(marker.point[0], distance))
    return (node[0] - distance * math.sin(bearing), node[1] - distance * math.cos(bearing))
