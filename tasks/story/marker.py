"""
The marker of the tracked main quest on the world HUD: the glowing gold star of 星之旅谣 (QuestType 1 map icon, drawn at
about 0.6 of the sprite) where the target is on screen, with the distance below it ("784m"). A target out of view
is held on an ellipse round the view with a chevron beside the star pointing out: at x ~1052 on the right, low at the
middle when it is behind (live 12-04: walking at a star at (669, 560) took the distance from 86 m to 122 m).

    marker = quest_marker(self.device.image)      # QuestMarker((442, 318), 784m) or None
    marker.bearing                                # degrees right of the screen centre, the way to steer

A player walks towards it; StoryQuest does where the data has no world position for the target (inside a story
dungeon, a target placed by the server) and to follow an NPC that walks ahead.
"""
import math
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np

from alasio.ext import env

from module.base.imread import imread
from module.ocr.ocr import Digit
from tasks.map.resource.const import MINIMAP_CENTER, MINIMAP_CENTER_OFFSET, MINIMAP_RADIUS
from tasks.map.resource.resource import view_angle
from tasks.story.keywords import QuestType

# Where the HUD draws its own buttons: the minimap, the icons of the quest tracker (the marker may pass over the
# tracker's text, live 12-04: 10m at (275, 295)), the top bar, the team column, the bottom bar
MARKER_EXCLUDE = ((0, 0, 240, 210), (30, 210, 82, 420), (0, 0, 1280, 90), (1100, 0, 1280, 720), (0, 650, 1280, 720))
# The star's glow: gold pixels, blobs (dilated 5 px) of this many pixels at least and no larger than this
GOLD_AREA = 60
GOLD_SIZE = 90
# Scales of the map icon on the HUD and the match that makes a marker (0.70-0.77 on the captures of 12-03, other
# gold things of the scene below 0.6)
MARKER_SCALES = (0.5, 0.6, 0.7)
MARKER_SIMILARITY = 0.62
# The distance under the star: white digits within this box from the star centre
DISTANCE_BOX = (-42, 14, 46, 64)
DISTANCE_WHITE = 215
# For tasks/combat only, its walks are fitted to it: goes with their change to CAMERA_FOCAL
CAMERA_FOV = 70.
SCREEN_CENTRE_X = 640
# The ellipse an out-of-view star is held on: centre and half axes, fitted to the held stars of 12-03 / 12-04
# ((1052, 297..344) on the right, (1005, 434) right and behind, (800, 542) .. (669, 560) behind, all within 1 %)
HELD_CENTRE = (640, 326)
HELD_AXES = (412, 235)
# A star counts as held within this band of the ellipse, above HELD_TOP within a narrower one: stars of far targets up a
# slope are drawn high on the view near it, 0.95 at (404, 148), while 16 held ones of 12-04 to 12-22 lie at 0.99 to 1.00
# (a target 95 degrees to the right had its star at (957, 176)). Not when it is this near low in the middle: only a
# target at her feet is drawn that low ahead (live 12-04: a target 10 m behind, held at (566, 556), was taken for one
# ahead at 10 m and the walk turned back and forth for a minute; a near one at a side edge is held, 5 m at (1054, 314)
# while following)
HELD_BAND = (0.95, 1.05)
HELD_TOP = 208
HELD_BAND_TOP = (0.98, 1.02)
HELD_NEAR = 4
HELD_MIDDLE = 0.6


@dataclass
class QuestMarker:
    # Screen centre of the star
    point: tuple
    # Metres to the target, 0 if unreadable
    distance: int
    similarity: float = 0.

    def _held(self):
        """
        Returns:
            tuple[float, float]: The star on the held ellipse: (right, up) of its centre, 1 at the ellipse
        """
        (cx, cy), (a, b) = HELD_CENTRE, HELD_AXES
        return (self.point[0] - cx) / a, (cy - self.point[1]) / b

    @property
    def held(self):
        """
        Returns:
            bool: If the star is held on the ellipse round the view, the target out of view
        """
        right, up = self._held()
        if 0 < self.distance <= HELD_NEAR and abs(right) < HELD_MIDDLE:
            return False
        low, high = HELD_BAND_TOP if self.point[1] < HELD_TOP else HELD_BAND
        return low <= math.hypot(right, up) <= high

    @property
    def side(self):
        """
        Returns:
            str: 'right' / 'left' if the star is held (the target is out of view, behind counts too), else ''
        """
        if not self.held:
            return ''
        return 'right' if self.point[0] >= HELD_CENTRE[0] else 'left'

    @property
    def bearing(self):
        """
        Returns:
            float: Degrees from the view to the target, positive to the right: the star's angle on the screen, or
                where it is held on the ellipse (90 on the right, 180 behind, -90 on the left)
        """
        if self.held:
            right, up = self._held()
            return math.degrees(math.atan2(right, up))
        return view_angle(self.point[0], self.distance)

    def __str__(self):
        side = f', {self.side}' if self.side else ''
        return f'QuestMarker(({self.point[0]:.0f}, {self.point[1]:.0f}), {self.distance}m{side})'

    __repr__ = __str__


class MarkerIcon:
    """The quest type's map icon at the HUD scales, RGB with the alpha as mask"""
    _cache = {}

    def __init__(self, file):
        data = imread(f'{env.PROJECT_ROOT}/{file}', cv2.IMREAD_UNCHANGED)
        if data is None:
            raise FileNotFoundError(file)
        self.templates = []
        for scale in MARKER_SCALES:
            size = (round(data.shape[1] * scale), round(data.shape[0] * scale))
            rgb = cv2.cvtColor(cv2.resize(data[:, :, :3], size, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
            mask = (cv2.resize(data[:, :, 3], size, interpolation=cv2.INTER_AREA) >= 200).astype(np.uint8)
            # Only the opaque part, the match of a blob costs a fifth: its middle from the middle of the icon
            ys, xs = np.nonzero(mask)
            x1, y1, x2, y2 = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
            offset = size[0] / 2 - (x1 + x2) / 2, size[1] / 2 - (y1 + y2) / 2
            self.templates.append((rgb[y1:y2, x1:x2], cv2.merge([mask[y1:y2, x1:x2]] * 3), offset))

    @classmethod
    def of(cls, quest_type=1):
        file = QuestType.find(quest_type).map_icon_file
        if file not in cls._cache:
            cls._cache[file] = cls(file)
        return cls._cache[file]

    def match(self, image, point, radius=14):
        """
        Returns:
            tuple[float, tuple[float, float]]: Best similarity near `point` and the icon centre there
        """
        best = (0., point)
        for rgb, mask, (dx, dy) in self.templates:
            h, w = rgb.shape[:2]
            x1, y1 = int(point[0] - dx - w / 2 - radius), int(point[1] - dy - h / 2 - radius)
            ox, oy = max(x1, 0), max(y1, 0)
            crop = image[oy:y1 + h + 2 * radius, ox:x1 + w + 2 * radius]
            if crop.shape[0] < h or crop.shape[1] < w:
                continue
            result = cv2.matchTemplate(crop, rgb, cv2.TM_CCOEFF_NORMED, mask=mask)
            result[~np.isfinite(result)] = 0
            _, similarity, _, loc = cv2.minMaxLoc(result)
            if similarity > best[0]:
                best = (float(similarity), (ox + loc[0] + w / 2 + dx, oy + loc[1] + h / 2 + dy))
        return best


def gold_blobs(image):
    """
    Returns:
        list[tuple[float, float]]: Centres of the gold glows on the view, the HUD left out
    """
    r, g, b = (image[..., k].astype(np.int16) for k in range(3))
    return _glow_centres((r > 200) & (g > 120) & (g < 215) & (b < 120) & (r - b > 110))


def blue_blobs(image):
    """Centres of the cyan-blue glows of 长路余音, excluding the HUD."""
    r, g, b = (image[..., k].astype(np.int16) for k in range(3))
    return _glow_centres((b > 170) & (g > 110) & (r < 175) & (b - r > 70))


def teal_blobs(image):
    """
    Centres of the teal glows of 活动任务, excluding the HUD: the colours of the icon itself. Found on 27 of 28 frames
    of the HUD (JP, 12-22), the last one has it behind her hair. Grass has less blue than red, the sky and water more
    blue than green.
    """
    r, g, b = (image[..., k].astype(np.int16) for k in range(3))
    return _glow_centres((g > 90) & (g - r > 45) & (b - r > 25) & (b <= g + 5))


# QuestType -> the glow of its marker, gold for the others
MARKER_BLOBS = {2: blue_blobs, 4: teal_blobs}


def _glow_centres(mask):
    mask = mask.astype(np.uint8)
    for x1, y1, x2, y2 in MARKER_EXCLUDE:
        mask[y1:y2, x1:x2] = 0
    # The glow of a near marker at night breaks into pieces (live 12-04: 23 + 11 px at 10 m)
    mask = cv2.dilate(mask, np.ones((5, 5), np.uint8))
    count, _, stats, centres = cv2.connectedComponentsWithStats(mask, 8)
    out = []
    for k in range(1, count):
        _, _, w, h, area = stats[k]
        if area >= GOLD_AREA and w <= GOLD_SIZE and h <= GOLD_SIZE:
            out.append((float(centres[k][0]), float(centres[k][1])))
    return out


def marker_distance(image, point):
    """
    Args:
        image (np.ndarray): Screenshot, RGB
        point (tuple): Centre of the star

    Returns:
        int: Metres written under the star, 0 if unreadable
    """
    x1, y1, x2, y2 = DISTANCE_BOX
    x1, y1 = max(int(point[0] + x1), 0), max(int(point[1] + y1), 0)
    x2, y2 = int(point[0] + x2), int(point[1] + y2)
    crop = image[y1:y2, x1:x2]
    if not crop.size:
        return 0
    white = crop.min(axis=2) > DISTANCE_WHITE
    rows, cols = np.where(white.any(axis=1))[0], np.where(white.any(axis=0))[0]
    if not len(rows) or not len(cols):
        return 0
    box = (x1 + int(cols[0]) - 3, y1 + int(rows[0]) - 3, x1 + int(cols[-1]) + 4, y1 + int(rows[-1]) + 4)
    return Digit(box, name='OCR_MARKER_DISTANCE').ocr_single_line(image)


def quest_markers(image, quest_type=1):
    """
    Args:
        image (np.ndarray): Screenshot of the world HUD, RGB
        quest_type (int): QuestType of the tracked quest, 1 for 星之旅谣, 2 for 长路余音, 4 for 活动任务

    Returns:
        list[QuestMarker]: The markers on this frame, one per target of the step (在客厅中四处走走 0/4 shows four)
    """
    icon = MarkerIcon.of(quest_type)
    out = []
    blobs = MARKER_BLOBS.get(quest_type, gold_blobs)(image)
    for blob in blobs:
        similarity, point = icon.match(image, blob)
        if similarity < MARKER_SIMILARITY:
            continue
        # one star may come out of two blobs of its glow
        if any(math.dist(point, m.point) < 20 for m in out):
            continue
        out.append(QuestMarker(point=point, distance=0, similarity=similarity))
    for marker in out:
        marker.distance = marker_distance(image, marker.point)
    return out


def quest_marker(image, quest_type=1):
    """
    Args:
        image (np.ndarray): Screenshot of the world HUD, RGB
        quest_type (int): QuestType of the tracked quest, 1 for 星之旅谣

    Returns:
        QuestMarker | None: The marker on this frame, the nearest of several (a distance unread counts as far);
            None if none is on screen
    """
    markers = quest_markers(image, quest_type)
    if not markers:
        return None
    return min(markers, key=lambda m: (m.distance <= 0, m.distance, -m.similarity))


"""
The quest's star on the minimap: the same star, small, at the target's place on the minimap, held at the minimap's rim
(MINIMAP_STAR_HELD px from its centre) when the target is farther than the minimap shows. The minimap is the map
image at its own scale (the tracker matches it 1:1), so a star within the rim is the target's world position: an NPC
followed through the streets of 弗利斯城 (its HUD marker says only how far).
"""
MINIMAP_STAR_FILE = 'assets/story/marker/MINIMAP_STAR.png'
# Matched on the lowest channel: the star is white on every ground (the yellow sand of 新芽山谷, its own yellow glow
# in range): 0.74-1.0 on 9 captures of 12-03 / 12-04
MINIMAP_STAR_SIMILARITY = 0.65
# Distance from the minimap centre of a star held at the rim (52-54 px on the captures), and the arrow of the player
# left out at the centre
MINIMAP_STAR_HELD = 48
MINIMAP_STAR_ARROW = 10


@dataclass
class MinimapStar:
    # Centre of the star on the screen
    point: tuple
    similarity: float
    # Held at the rim: the target farther than the minimap shows, its direction only
    held: bool

    @property
    def offset(self):
        """
        Returns:
            tuple[float, float]: Screen pixels from the player on the minimap to the star
        """
        (cx, cy), (dx, dy) = MINIMAP_CENTER, MINIMAP_CENTER_OFFSET
        return self.point[0] + 0.5 - (cx + 0.5 + dx), self.point[1] + 0.5 - (cy + 0.5 + dy)


@lru_cache(maxsize=1)
def minimap_star_template():
    data = imread(f'{env.PROJECT_ROOT}/{MINIMAP_STAR_FILE}')
    if data is None:
        raise FileNotFoundError(MINIMAP_STAR_FILE)
    return data.min(axis=2).astype(np.float32)


def minimap_stars(image):
    """
    Args:
        image (np.ndarray): Screenshot of the world HUD, RGB

    Returns:
        list[MinimapStar]: The quest's stars on the minimap, best match first
    """
    template = minimap_star_template()
    half = template.shape[0] // 2
    (cx, cy), r = MINIMAP_CENTER, MINIMAP_RADIUS - 2
    crop = image[cy - r:cy + r, cx - r:cx + r].min(axis=2).astype(np.float32)
    result = cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED)
    result[~np.isfinite(result)] = 0
    out = []
    for _ in range(6):
        _, similarity, _, loc = cv2.minMaxLoc(result)
        if similarity < MINIMAP_STAR_SIMILARITY:
            break
        cv2.circle(result, loc, half, -1., -1)
        x, y = loc[0] + half + cx - r, loc[1] + half + cy - r
        distance = math.hypot(x - cx, y - cy)
        if distance < MINIMAP_STAR_ARROW:
            continue
        out.append(MinimapStar(point=(x, y), similarity=float(similarity), held=distance >= MINIMAP_STAR_HELD))
    return out


def star_world(tracker, star):
    """
    Args:
        tracker (MinimapTracker): With a fix
        star (MinimapStar): Not held

    Returns:
        tuple[float, float] | None: World (x, z) of the star's target, None without a fix
    """
    if tracker.position is None or tracker.map is None:
        return None
    u, v = tracker.map.world_to_image(*tracker.position)
    du, dv = star.offset
    return tracker.map.image_to_world(u + du, v + dv)


# The quest tracker's area on the HUD (tasks/story/tracker.py OCR_TRACKER)
TRACKER_AREA = (40, 215, 430, 480)
# Around a marker's star: the star and the distance under it
MARKER_BOX = (-42, -32, 48, 66)


def tracker_image(image, quest_type=1):
    """
    The screenshot with the quest's marker blanked where it lies over the quest tracker: its distance would be
    read into a line (live 12-04: 寻找莉莉30m).

    Args:
        image (np.ndarray): Screenshot, RGB

    Returns:
        np.ndarray: The same image, or a copy with the marker black
    """
    marker = quest_marker(image, quest_type)
    if marker is None:
        return image
    x, y = marker.point
    x1, y1, x2, y2 = TRACKER_AREA
    if not (x1 - 50 <= x <= x2 + 50 and y1 - 70 <= y <= y2 + 30):
        return image
    dx1, dy1, dx2, dy2 = MARKER_BOX
    image = image.copy()
    image[max(int(y + dy1), 0):int(y + dy2), max(int(x + dx1), 0):int(x + dx2)] = 0
    return image
