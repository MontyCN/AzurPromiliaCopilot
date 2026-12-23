"""
Markers of the big map, for what the tables cannot tell: content the server places (wild kibo eggs, elites and
bosses when they are up, special kibo, challenges), or whether something is still there.

    found = self.bigmap_markers()                           # on the current view
    found = self.bigmap_scan(MapPlane.find(100000))         # the explored part of a plane, view by view
    eggs = [m for m in found if m.kind is not None and m.kind.id == 91]

Everything the big map draws on top of its texture is found by comparing the screen with the texture itself
(assets/map/bigmap/texture, placed where the view was localised): icons, the player's arrow, area names. The
area names are where MapLabel says, the arrow is found by its colour, what is left are the markers. A marker
at the place of a static one of the data (assets/map/bigmap/markers.json: teleports, collection buildings,
bosses, shops ...) is that one; the others are named by the icons of the marker types (MapMarkerType.icon_files,
the game's sprites drawn at 0.66 of their size), a marker no icon explains is kept as unknown: a type the data
does not have, worth a look. Under the fog of war (black) the texture says nothing, there the icons are
searched directly.
"""
import json
import os
from dataclasses import dataclass

import cv2
import numpy as np

from alasio.ext import env

from module.base.imread import imread
from module.ocr.keyword import normalize
from module.ocr.ocr import Ocr
from tasks.map.bigmap.view import FOG_THRESHOLD, BigmapTexture, find_player, map_mask
from tasks.map.keywords import MapLabel, MapMarkerType

STATIC_MARKERS = 'assets/map/bigmap/markers.json'

# Screen px per sprite px of the map icons: 0.66 for most, more for the small sprites
ICON_SCALES = (0.66, 0.84, 1.0)
# Grey difference to the texture that is something drawn on the map
OVERLAY_THRESHOLD = 35
# Smallest overlay that can be a marker, px after the morphology
OVERLAY_AREA = 250
# Icon match that names a marker
SIMILARITY = 0.7
# Under the fog the static markers are checked where they are
FOG_SIMILARITY = 0.7
# Screen px around an area name that its letters cover, per character and in height
LABEL_CHAR_WIDTH = 30
LABEL_HEIGHT = 40
# Two markers of the same type closer than this are one, metres
MERGE_METRES = 8.
# An overlay this close to a static marker of the data is that marker, metres
STATIC_METRES = 10.
# An overlay larger than this is several markers drawn next to each other, px
LARGE_OVERLAY = 90
# An overlay wider or taller than this is a cloud, fog-rim, or map-border slab rather than an icon cluster;
# running masked matchTemplate over hundreds of pixels per icon stalls bigmap_scan for minutes on edge views
MAX_LARGE_OVERLAY = 280


@dataclass
class Marker:
    # MapMarkerType, None if no icon of the types searched explains it
    kind: object
    # Screen position of the icon centre
    point: tuple
    # World (x, z), set by the big map
    position: tuple = None
    similarity: float = 0.
    # Icon file that matched, '' if unknown
    icon: str = ''
    # (width, height) of the overlay on screen
    size: tuple = (0, 0)
    # Marker id (world_filter_mark) of a static marker, 0 for the others
    static: int = 0

    def __str__(self):
        name = self.kind.cn if self.kind is not None else 'unknown'
        where = f'({self.point[0]:.0f}, {self.point[1]:.0f})'
        if self.position is not None:
            where += f' = ({self.position[0]:.1f}, {self.position[1]:.1f})'
        return f'Marker({name}, {where}, {self.similarity:.3f})'

    __repr__ = __str__


class MarkerIcon:
    """
    A map icon at the sizes the big map draws it: most at 0.66 of the sprite, the small sprites larger
    """
    _cache = {}

    def __init__(self, file):
        data = imread(os.path.join(str(env.PROJECT_ROOT), file), cv2.IMREAD_UNCHANGED)
        if data is None:
            raise FileNotFoundError(file)
        self.file = file
        rgb = cv2.cvtColor(data[:, :, :3], cv2.COLOR_BGR2RGB)
        self.templates = []
        for scale in ICON_SCALES:
            size = (max(1, round(rgb.shape[1] * scale)), max(1, round(rgb.shape[0] * scale)))
            mask = (cv2.resize(data[:, :, 3], size, interpolation=cv2.INTER_AREA) >= 250).astype(np.uint8)
            if mask.sum() < 50:
                continue
            self.templates.append((cv2.resize(rgb, size, interpolation=cv2.INTER_AREA), cv2.merge([mask] * 3)))

    @classmethod
    def get(cls, file):
        try:
            return cls._cache[file]
        except KeyError:
            icon = cls(file)
            cls._cache[file] = icon
            return icon

    def match(self, image, point, radius=12):
        """
        Args:
            image (np.ndarray): Screenshot, RGB
            point (tuple[float, float]): Where the icon centre is expected
            radius (int): Search radius, px

        Returns:
            tuple[float, tuple[float, float]]: Similarity and the centre of the best match
        """
        best = (0., point)
        for rgb, mask in self.templates:
            h, w = rgb.shape[:2]
            x1, y1 = int(point[0] - w / 2 - radius), int(point[1] - h / 2 - radius)
            ox, oy = max(0, x1), max(0, y1)
            crop = image[oy:min(image.shape[0], y1 + h + 2 * radius), ox:min(image.shape[1], x1 + w + 2 * radius)]
            if crop.shape[0] < h or crop.shape[1] < w:
                continue
            result = cv2.matchTemplate(crop, rgb, cv2.TM_CCOEFF_NORMED, mask=mask)
            result[~np.isfinite(result)] = 0
            _, similarity, _, loc = cv2.minMaxLoc(result)
            if similarity > best[0]:
                best = (float(similarity), (ox + loc[0] + w / 2, oy + loc[1] + h / 2))
        return best


class StaticMarkers:
    _data = None

    @classmethod
    def of(cls, plane):
        """
        Returns:
            list[tuple[int, MapMarkerType | None, tuple[float, float]]]: (marker id, type, (x, z))
        """
        if cls._data is None:
            with open(os.path.join(str(env.PROJECT_ROOT), STATIC_MARKERS), encoding='utf-8') as f:
                data = json.load(f)
            cls._data = {
                int(key): [(marker, MapMarkerType.find_or_none(kind), (x, z)) for marker, kind, x, z in rows]
                for key, rows in data.items()
            }
        return cls._data.get(plane.id, [])


def is_arrow(image, area):
    """
    Returns:
        bool: If the area shows the orange arrow of the player
    """
    x1, y1, x2, y2 = area
    crop = image[y1:y2, x1:x2].astype(int)
    r, g, b = crop[..., 0], crop[..., 1], crop[..., 2]
    return int(((r >= 235) & (g >= 150) & (g <= 215) & (b <= 100)).sum()) >= 30


def fog_mask(image):
    """
    Returns:
        np.ndarray: bool (720, 1280), True under the fog of war with its golden rim and swirls
    """
    fog = (image.max(axis=2) < FOG_THRESHOLD).astype(np.uint8)
    fog = cv2.morphologyEx(fog, cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))
    return cv2.dilate(fog, np.ones((41, 41), np.uint8)) > 0


def overlays(image, view, panel=False):
    """
    What the big map draws on top of its texture: icons, the player's arrow, area names.

    Args:
        image (np.ndarray): Screenshot, RGB
        view (BigmapView): Where the map looks
        panel (bool): If the detail panel covers the right of the screen

    Returns:
        list[tuple[tuple[float, float], tuple[int, int, int, int]]]: (centre, (x1, y1, x2, y2)) of each overlay,
            area names and the player's arrow left out
    """
    texture = BigmapTexture.get(view.plane)
    s = view.scale / texture.image_scale
    matrix = np.float32([[s, 0, view.origin[0]], [0, s, view.origin[1]]])
    expected = cv2.warpAffine(texture.image, matrix, (1280, 720), flags=cv2.INTER_LINEAR)
    grey = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY).astype(np.float32)
    valid = (map_mask(panel=panel) > 0) & ~fog_mask(image)
    if valid.sum() < 10000:
        return []
    grey = cv2.GaussianBlur(grey, (5, 5), 0)
    expected = cv2.GaussianBlur(expected, (5, 5), 0)
    # The big map grades its texture a little
    a, b = np.linalg.lstsq(np.vstack([expected[valid], np.ones(int(valid.sum()))]).T, grey[valid], rcond=None)[0]
    diff = np.abs(grey - (a * expected + b))
    diff[~valid] = 0

    # Area names, where they are written
    for label in MapLabel.instances.values():
        if label.plane_id != view.plane.id:
            continue
        x, y = view.screen(*label.position)
        half = len(label.cn) * LABEL_CHAR_WIDTH / 2
        diff[max(0, int(y - LABEL_HEIGHT / 2)):max(0, int(y + LABEL_HEIGHT / 2)),
             max(0, int(x - half)):max(0, int(x + half))] = 0
    # The player's arrow
    arrow = find_player(image)
    if arrow is not None:
        x, y = (int(v) for v in arrow)
        diff[max(0, y - 22):y + 23, max(0, x - 22):x + 23] = 0

    mask = (diff > OVERLAY_THRESHOLD).astype(np.uint8)
    # Thin lines are edges of the texture a pixel off, icons are solid; the parts of an icon join up
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    mask = cv2.dilate(mask, np.ones((9, 9), np.uint8))
    count, _, stats, centroids = cv2.connectedComponentsWithStats(mask)
    out = []
    for i in range(1, count):
        x, y, w, h, area = stats[i]
        if area < OVERLAY_AREA:
            continue
        out.append(((float(centroids[i][0]), float(centroids[i][1])), (int(x), int(y), int(x + w), int(y + h))))
    return out


class MarkerFinder:
    def __init__(self, kinds, wanted=None):
        """
        Args:
            kinds (list[MapMarkerType]): Types to name the markers by, the ones without an exported icon are left out
            wanted (list[MapMarkerType]): Only these are looked for, the other markers are left out unless they are
                static. An overlay is compared with the icons of these first and with all icons only if one matches:
                the wanted markers found are the same, 20 times faster (0.4 to 6 s a view instead of 9 to 135)
        """
        # Overlays of the last find(), whether named or not, None before it
        self.overlays = None
        self.icons = []
        # Types that draw the same icon, e.g. 未知气息·头目 and 未知气息·影: the name under the icon tells them apart
        self.shared = {}
        for kind in kinds:
            for file in kind.icon_files:
                if file:
                    self.shared.setdefault(file, []).append(kind)
                    if len(self.shared[file]) == 1:
                        self.icons.append((kind, MarkerIcon.get(file)))
        self.wanted = None if wanted is None else [
            MarkerIcon.get(file) for file in dict.fromkeys(f for kind in wanted for f in kind.icon_files if f)]

    def is_wanted(self, image, centre, radius, area=None):
        """
        Returns:
            bool: If a wanted icon matches where name() or, with an area, name_all() would look for it
        """
        if self.wanted is None:
            return True
        return any(icon.match(image, centre, radius=radius)[0] >= SIMILARITY for icon in self.wanted) \
            or area is not None and bool(self.name_all(image, area, icons=[(None, icon) for icon in self.wanted]))

    def name(self, image, point, radius=12):
        """
        Returns:
            Marker: The best icon at a point, kind None if no icon reaches SIMILARITY
        """
        best = Marker(kind=None, point=point)
        for kind, icon in self.icons:
            similarity, centre = icon.match(image, point, radius=radius)
            if similarity > best.similarity:
                best = Marker(kind=kind, point=centre, similarity=similarity, icon=icon.file)
        if best.similarity < SIMILARITY:
            return Marker(kind=None, point=point, similarity=best.similarity)
        return best

    def name_by_label(self, image, marker):
        """
        Choose among the types that share the icon of a marker by the name written under the icon
        """
        kinds = self.shared.get(marker.icon, [])
        if len(kinds) < 2:
            return marker
        x, y = marker.point
        area = (int(max(0, x - 60)), int(y + 20), int(min(1280, x + 60)), int(min(720, y + 46)))
        if area[3] - area[1] < 10:
            return marker
        text = normalize(Ocr(area, name='OCR_MARKER_LABEL').ocr_single_line(image))
        named = [k for k in kinds if normalize(k.cn) in text]
        if named:
            marker.kind = max(named, key=lambda k: len(k.cn))
        return marker

    def name_all(self, image, area, margin=6, icons=None):
        """
        Every icon inside a large overlay, markers drawn next to each other join into one overlay.

        Args:
            icons (list[tuple[MapMarkerType, MarkerIcon]]): Default all

        Returns:
            list[Marker]: The icons that reach SIMILARITY, not overlapping
        """
        x1, y1, x2, y2 = area
        ox, oy = max(0, x1 - margin), max(0, y1 - margin)
        crop = image[oy:min(image.shape[0], y2 + margin), ox:min(image.shape[1], x2 + margin)]
        found = []
        for kind, icon in self.icons if icons is None else icons:
            for rgb, mask in icon.templates:
                h, w = rgb.shape[:2]
                if crop.shape[0] < h or crop.shape[1] < w:
                    continue
                result = cv2.matchTemplate(crop, rgb, cv2.TM_CCOEFF_NORMED, mask=mask)
                result[~np.isfinite(result)] = 0
                for _ in range(4):
                    _, similarity, _, (x, y) = cv2.minMaxLoc(result)
                    if similarity < SIMILARITY:
                        break
                    found.append(Marker(kind=kind, point=(ox + x + w / 2, oy + y + h / 2), similarity=float(similarity),
                                        icon=icon.file, size=(w, h)))
                    result[max(0, y - h // 2):y + h // 2 + 1, max(0, x - w // 2):x + w // 2 + 1] = 0
        found.sort(key=lambda m: -m.similarity)
        out = []
        for marker in found:
            if all(np.hypot(marker.point[0] - m.point[0], marker.point[1] - m.point[1]) > 0.6 * min(m.size)
                   for m in out):
                out.append(marker)
        return out

    def find(self, image, view, panel=False):
        """
        Args:
            image (np.ndarray): Screenshot of the big map, RGB
            view (BigmapView): Where the map looks
            panel (bool): If the detail panel covers the right of the screen

        Returns:
            list[Marker]: With their world positions
        """
        out = []
        seen = set()
        static = StaticMarkers.of(view.plane)
        drawn = overlays(image, view, panel=panel)
        self.overlays = len(drawn)
        for centre, (x1, y1, x2, y2) in drawn:
            x, z = view.world(*centre)
            known = [(np.hypot(px - x, pz - z), marker, kind, (px, pz)) for marker, kind, (px, pz) in static]
            known = min(known, key=lambda row: row[0]) if known else None
            if known is not None and known[0] <= STATIC_METRES:
                _, marker_id, kind, position = known
                # An icon in two pieces is still one marker
                if marker_id not in seen:
                    seen.add(marker_id)
                    out.append(Marker(kind=kind, point=view.screen(*position), similarity=1.,
                                      size=(x2 - x1, y2 - y1), static=marker_id))
                continue
            # Slivers along the edges of the texture
            if min(x2 - x1, y2 - y1) < 20:
                continue
            # The player off screen: the arrow in a dark disc at the edge
            if is_arrow(image, (x1, y1, x2, y2)):
                continue
            if max(x2 - x1, y2 - y1) > MAX_LARGE_OVERLAY:
                continue
            radius = int(max(12, max(x2 - x1, y2 - y1) / 2))
            large = max(x2 - x1, y2 - y1) > LARGE_OVERLAY
            if not self.is_wanted(image, centre, radius, area=(x1, y1, x2, y2) if large else None):
                continue
            if large:
                markers = self.name_all(image, (x1, y1, x2, y2))
                if markers:
                    out += markers
                    continue
            marker = self.name(image, centre, radius=radius)
            marker.size = (x2 - x1, y2 - y1)
            out.append(marker)
        # An overlay at the edge of the buttons is named by what is near it, which can lie on them: the icon of the
        # notice card 珍迹奇波 became a marker at a place that means nothing (live 12-22)
        on_map = map_mask(panel=panel) > 0
        out = [m for m in out if m.static
               or on_map[int(np.clip(m.point[1], 0, 719)), int(np.clip(m.point[0], 0, 1279))]]
        # Under the fog the texture says nothing: check the static markers that lie there
        fog = fog_mask(image) & (map_mask(panel=panel) > 0)
        if fog.mean() > 0.05:
            out += self.find_in_fog(image, view, fog, static)
        for marker in out:
            if marker.kind is not None and not marker.static:
                self.name_by_label(image, marker)
            marker.position = view.world(*marker.point)
        return out

    @staticmethod
    def find_in_fog(image, view, fog, static):
        """
        Static markers under the fog, by their own icon where they are, e.g. the grey 星脉节点 of a region
        not explored yet
        """
        out = []
        for marker_id, kind, position in static:
            if kind is None:
                continue
            x, y = view.screen(*position)
            if not (0 <= x < 1280 and 0 <= y < 720) or not fog[int(y), int(x)]:
                continue
            for file in kind.icon_files:
                if not file:
                    continue
                similarity, centre = MarkerIcon.get(file).match(image, (x, y), radius=8)
                if similarity >= FOG_SIMILARITY:
                    out.append(Marker(kind=kind, point=view.screen(*position), similarity=similarity, icon=file,
                                      static=marker_id))
                    break
        return out


def merge_markers(markers, metres=MERGE_METRES):
    """
    Markers seen in several views are one: same type and closer than `metres`

    Args:
        markers (list[Marker]): With positions

    Returns:
        list[Marker]: The best match of each marker
    """
    out = []
    for marker in sorted(markers, key=lambda m: -m.similarity):
        for kept in out:
            if kept.kind == marker.kind and np.hypot(kept.position[0] - marker.position[0],
                                                     kept.position[1] - marker.position[1]) <= metres:
                break
        else:
            out.append(marker)
    return out
