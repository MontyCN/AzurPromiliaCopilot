"""
Read what the big map shows of a whole plane: the markers of tasks/map/bigmap/markers.py, view after view.

    class Eggs(BigmapScan):
        def run(self):
            for marker in self.bigmap_scan(MapPlane.find(100000), kinds=[MapMarkerType.find(91)]):
                print(marker.kind, marker.position)

The map is zoomed out to 35 % first (the markers of most types show from 33 %, the map opens at 50 %), then the
views step over the regions of the plane (MapRegion polygons); a view under the fog of war shows only the static
markers that lie in it. A marker seen in two views is one. 22 views on 新芽山谷, 37 on 弗利斯城邦, 3 to 4 s each to
drag there. Naming every marker takes 15 s and more a view: ask for the `wanted` types only, and for the `areas` that
matter.
"""
import numpy as np

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.map.bigmap.asset import BIGMAP_DETAIL_CHECK
from module.turns import turn_stopped
from tasks.map.bigmap.bigmap import BigMap
from tasks.map.bigmap.markers import MarkerFinder, StaticMarkers, fog_mask, merge_markers
from tasks.map.bigmap.view import SCREEN_CENTRE, BigmapView, default_scale, fog_ratio
from tasks.map.keywords import MapMarkerType, MapRegion

# Screen px between two views: the map on screen less a margin
SCAN_STEP_PX = (976, 530)
# Zoom of the scan, percent of the slider: egg / shiny / rare markers show from 33 %
SCAN_ZOOM = 38
# A marker list that stays the same this long is complete: markers far from the player are drawn a few seconds
# after the map opens, the first view waits for them
SETTLE_SECONDS = 1.5
# The same if the naming takes no time itself, it took 10 s and more before
SETTLE_SECONDS_WANTED = 3


def scan_points(plane, step):
    """
    Centres of the views that cover the regions of a plane, in rows from north to south.

    Args:
        plane (MapPlane):
        step (tuple[float, float]): Metres between two views, (x, z)

    Returns:
        list[tuple[float, float]]: World (x, z)
    """
    polygons = [np.array(r.polygon) for r in MapRegion.instances.values() if r.plane_id == plane.id]
    if not polygons:
        return []
    points = np.vstack(polygons)
    x1, z1 = points.min(axis=0)
    x2, z2 = points.max(axis=0)
    xs = np.arange(x1 + step[0] / 2, x2 + step[0] / 2, step[0])
    zs = np.arange(z2 - step[1] / 2, z1 - step[1] / 2, -step[1])
    out = []
    for row, z in enumerate(zs):
        # Back and forth, the shortest drags
        for x in (xs if row % 2 == 0 else xs[::-1]):
            if any(_near_polygon(p, (x, z), max(step) / 2) for p in polygons):
                out.append((float(x), float(z)))
    return out


def scan_views(plane, px_per_m):
    """
    The views that cover the regions of a plane.

    Args:
        plane (MapPlane):
        px_per_m (float): Screen px per metre at the zoom of the scan

    Returns:
        list[tuple]: ((x, z) of the centre, (x1, z1, x2, z2) of the part of the map the view is for). The map does not
            scroll past its edges: a centre beyond is moved to where the map ends, views that end up the same are one
    """
    step = (SCAN_STEP_PX[0] / px_per_m, SCAN_STEP_PX[1] / px_per_m)
    scale = px_per_m / plane.px_per_m
    out = {}
    for x, z in scan_points(plane, step=step):
        u, v = plane.world_to_map(x, z)
        view = BigmapView(plane, scale, (SCREEN_CENTRE[0] - scale * u, SCREEN_CENTRE[1] - scale * v)).clamped()
        area = (x - step[0] / 2, z - step[1] / 2, x + step[0] / 2, z + step[1] / 2)
        centre = tuple(round(float(value), 1) for value in view.centre)
        if centre in out:
            a = out[centre]
            area = (min(a[0], area[0]), min(a[1], area[1]), max(a[2], area[2]), max(a[3], area[3]))
        out[centre] = area
    return list(out.items())


def areas_meet(a, b):
    """
    Returns:
        bool: If two areas (x1, z1, x2, z2) have a part in common
    """
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _near_polygon(polygon, point, margin):
    """
    If the point is inside the polygon or within `margin` metres of one of its vertices
    """
    x, z = point
    inside = False
    n = len(polygon)
    for i in range(n):
        ax, az = polygon[i]
        bx, bz = polygon[(i + 1) % n]
        if (az > z) != (bz > z) and x < (bx - ax) * (z - az) / (bz - az) + ax:
            inside = not inside
    if inside:
        return True
    return bool((np.hypot(polygon[:, 0] - x, polygon[:, 1] - z) <= margin).any())


class BigmapScan(BigMap):
    def bigmap_markers(self, kinds=None, finder=None, settle=True):
        """
        Markers on the current view.

        Args:
            kinds (list[MapMarkerType]): Types to name the markers by, None for all with an icon
            finder (MarkerFinder): To reuse one
            settle (bool): Wait until the map stops adding markers, right after it opened

        Returns:
            list[Marker]: With world positions, [] if the view cannot be localised

        Pages:
            in: page_bigmap
        """
        if finder is None:
            finder = MarkerFinder(kinds if kinds is not None else
                                  [k for k in MapMarkerType.instances.values() if k.icon_files])
        found = []
        drawn = 0
        timer = Timer(SETTLE_SECONDS if finder.wanted is None else SETTLE_SECONDS_WANTED, count=2).start()
        for _ in self.loop(timeout=8):
            view = self.bigmap_locate(labels=False)
            if view is None:
                return []
            current = finder.find(self.device.image, view, panel=self.appear(BIGMAP_DETAIL_CHECK))
            if not settle:
                return current
            if finder.wanted is not None:
                # The wanted ones may be drawn last: all overlays tell whether the map is done
                found = merge_markers(found + current)
                if finder.overlays > drawn:
                    drawn = finder.overlays
                    timer.reset()
            elif len(current) > len(found):
                found = current
                timer.reset()
            if timer.reached():
                break
        return found

    # (x1, z1, x2, z2) of the views the last bigmap_scan() read, and of what it did not get to see: a map that did not
    # open, a view that could not be brought on screen or located, the rest after a stop
    bigmap_scanned = ()
    bigmap_missed = ()

    def bigmap_scan(self, plane, kinds=None, wanted=None, areas=None):
        """
        Every marker the big map shows on a plane. A stop of an open-ended task (module/turns.py) ends it between two
        views; bigmap_scanned and bigmap_missed tell what was looked at.

        Args:
            plane (MapPlane):
            kinds (list[MapMarkerType]): Types to name the markers by, None for all with an icon
            wanted (list[MapMarkerType]): Only these are looked for, much faster (MarkerFinder)
            areas (list[tuple]): (x1, z1, x2, z2) in world metres, only the views on them; None for the whole plane

        Returns:
            list[Marker]: One per marker, with world positions; the static ones carry their marker id

        Pages:
            in: Any
            out: page_bigmap
        """
        logger.hr(f'Bigmap scan {plane.cn}', level=2)
        self.bigmap_scanned = []
        self.bigmap_missed = list(areas or ())
        if not self.bigmap_plane_set(plane):
            return []
        if self.bigmap_zoom_changed():
            self.ui_goto_main()
            self.bigmap_plane_set(plane)
        finder = MarkerFinder(kinds if kinds is not None else
                              [k for k in MapMarkerType.instances.values() if k.icon_files], wanted=wanted)
        # The markers far from the player show up a few seconds after the map opened
        found = self.bigmap_markers(finder=finder)
        if not self.bigmap_zoom_set(SCAN_ZOOM):
            logger.warning('Bigmap scan at the opening zoom')
        px_per_m = self.view.px_per_m if self.view is not None else default_scale(plane) * plane.px_per_m
        views = scan_views(plane, px_per_m)
        if areas is not None:
            views = [view for view in views if any(areas_meet(view[1], area) for area in areas)]
        self.bigmap_missed = [covered for _, covered in views]
        for index, (point, covered) in enumerate(views):
            if turn_stopped(self.config):
                break
            logger.info(f'Bigmap scan view {index + 1}/{len(views)} at ({point[0]:.0f}, {point[1]:.0f})')
            # Each view starts from where the last one ended, under the fog that is all there is to go by.
            # Never zoom out to 15% during scans: zoom=(33, 100) markers (eggs, special/rare kibos) vanish at 15%.
            screen = self.bigmap_goto(
                point,
                area=(SCREEN_CENTRE[0] - 120, SCREEN_CENTRE[1] - 80,
                      SCREEN_CENTRE[0] + 120, SCREEN_CENTRE[1] + 80),
                prior=self.view,
                allow_zoom_out=False,
            )
            if screen is None:
                continue
            if fog_ratio(self.device.image) > 0.9:
                # Nothing but the static markers under the fog
                for marker in finder.find_in_fog(self.device.image, self.view, fog_mask(self.device.image),
                                                 StaticMarkers.of(plane)):
                    marker.position = self.view.world(*marker.point)
                    found.append(marker)
            else:
                finder.overlays = None
                found += self.bigmap_markers(finder=finder, settle=False)
                if finder.overlays is None:
                    logger.warning('Bigmap scan: the view was not located')
                    continue
            self.bigmap_missed.remove(covered)
            self.bigmap_scanned.append(covered)
        markers = merge_markers([m for m in found if m.position is not None])
        for marker in markers:
            logger.info(f'Bigmap marker {marker}')
        logger.attr('BigmapMarkers', len(markers))
        return markers
