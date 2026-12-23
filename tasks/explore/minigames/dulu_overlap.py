"""PL12054: the two right-edge hints overlap after a detour across the first spawn."""
import math

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from module.ocr.ocr import Digit
from tasks.chest.indicator import ChestIndicator, arrow_side
from tasks.explore.minigames import dulu
from tasks.explore.minigames.cage_route import _floor
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.dulu_flank import FIRST, SECOND, THIRD, HerdView, layout
from tasks.explore.minigames.herd_route import _dry_lane
from tasks.map.control.waypoint import GotoController
from tasks.map.resource.resource import angle_diff, bearing

STOP = (-6.2, -519.85)
OCR_UPPER = Digit((959, 238, 995, 258), name='OCR_T26_UPPER_HINT')
OCR_LOWER = Digit((976, 253, 1012, 273), name='OCR_T26_LOWER_HINT')


def _hints(image):
    """Match both partial discs to the one complete star in the same frame."""
    centres = list(dulu.marker_centres(image))
    if len(centres) != 1 or math.dist(centres[0], (392, 219)) > 4. or arrow_side(image, centres[0]):
        return None
    x, y = centres[0]
    star = cv2.cvtColor(image[y-12:y+13, x-12:x+13], cv2.COLOR_RGB2GRAY)
    area = cv2.cvtColor(image[205:256, 960:1010], cv2.COLOR_RGB2GRAY)
    scores = cv2.matchTemplate(area, star, cv2.TM_CCOEFF_NORMED)
    _, upper, _, (u1, v1) = cv2.minMaxLoc(scores[:13, :13])
    _, lower, _, (u2, v2) = cv2.minMaxLoc(scores[14:, 14:])
    top, bottom = (972 + u1, 217 + v1), (986 + u2, 231 + v2)
    if (upper < .63 or lower < .59 or math.dist(top, (978, 223)) > 2. or math.dist(bottom, (994, 237)) > 2.
            or not 20 <= math.dist(top, bottom) <= 24):
        return None
    for (x, y), fill, ring in ((top, 218, 60), (bottom, 65, 98)):
        patch = image[y-12:y+13, x-12:x+13]
        blue = cv2.inRange(cv2.cvtColor(patch, cv2.COLOR_RGB2HSV), (94, 127, 141), (115, 255, 255))
        white = cv2.inRange(patch, (145, 202, 223), (255, 255, 255))
        if (np.mean(blue[dulu._FILL]) < fill or np.mean(white[dulu._RING]) < ring
                or math.hypot((x - 640) / 420, (y - 360) / 205) < .97):
            return None
    return top, bottom


def _projected_x(position, camera, point):
    distance = math.dist(position, point[:2])
    angle = math.radians(angle_diff(bearing(position, point), camera - 4.))
    return 640. + 600. * distance * math.sin(angle) / (distance * math.cos(angle) + 5.25)


def _pair_ranges(image, fix):
    # The left marker at 38 m belongs to the northern spawn. Neither
    # right-hand X is a bearing, even when both distances are readable.
    marks = list(dulu._markers(image, include_distant=True))
    if (len(marks) != 1 or marks[0].side or marks[0].distance != 38
            or abs(math.dist(fix.position, SECOND[:2]) - 38.) > 1.
            or abs(marks[0].point[0] - _projected_x(fix.position, fix.camera, SECOND)) > 18.):
        return False
    return OCR_UPPER.ocr_single_line(image) == 17 and OCR_LOWER.ocr_single_line(image) == 13


def _separated(image, fix):
    # Only ordinary on-screen detections after the pan can identify an
    # animal. Verify that the 17 m neighbour did not become the near one.
    centres = list(dulu.marker_centres(image))
    if len(centres) != 2 or math.dist(*centres) < 40.:
        return None
    marks = []
    for x, y in centres:
        if arrow_side(image, (x, y)) or math.hypot((x - 640) / 420, (y - 360) / 205) >= .9:
            return None
        distance = Digit((x - 18, y + 16, x + 18, y + 36), name='OCR_T26_SEPARATED').ocr_single_line(image)
        marks.append(ChestIndicator((x, y), distance))
    near, other = sorted(marks, key=lambda mark: mark.distance)
    if (not 12 <= near.distance <= 14 or not 16 <= other.distance <= 18
            or abs(other.distance - math.dist(fix.position, THIRD[:2])) > 1.25
            or abs(other.point[0] - _projected_x(fix.position, fix.camera, THIRD)) > 28.
            or abs(near.point[0] - 640) > 160):
        return None
    point, _ = dulu._track(marks, fix.position, fix.camera, FIRST)
    if not point or math.dist(point, THIRD[:2]) < 3. or math.dist(point, FIRST[:2]) > 8.:
        return None
    return point


def _review(view, turned):
    from tasks.explore.minigames.escort import _herd_count

    prior = None
    for _ in view.ui.loop(skip_first=False, timeout=Timer(5., count=3)):
        fix = view.frame()
        if not fix:
            return False
        image = view.ui.device.image
        here = fix.position
        height = _floor(view.walk.mesh, here)
        if (math.dist(here, STOP) > .55 or height is None or abs(height - 120.27) > .35):
            return False
        # A previous single-run arrival used the animal's Y as its
        # waypoint height. Only accept that exact pin on the dry rear.
        tracked = view.ui.nav_height_here(here)
        if tracked is not None and tracked != FIRST[2] and not abs(height - tracked) <= 1.25:
            return False
        if not view.fresh():
            continue
        if not turned:
            centres = list(dulu.marker_centres(image))
            if (abs(angle_diff(fix.camera, 26.)) > 3. or len(centres) != 1
                    or math.dist(centres[0], (392, 219)) > 4.):
                if prior is None:
                    return None
                return False
            if not _hints(image) or not _pair_ranges(image, fix):
                prior = None
                continue
            point = None
        else:
            if not 42. <= fix.camera <= 73.:
                prior = None
                continue
            point = _separated(image, fix)
            if point is None or not _dry_lane(view.ui, view.walk, here, point):
                prior = None
                continue
        if _herd_count(view.ui, 3) != 0 or view.expired():
            return False
        if (prior and abs(angle_diff(prior[0].camera, fix.camera)) < 5.
                and math.dist(prior[0].position, here) <= .35
                and (not turned or math.dist(prior[1], point) <= 1.)):
            if turned:
                view.ui.map_camera = (fix.camera + GotoController.CONE_OFFSET) % 360.
                return point
            return True
        prior = fix, point
    return False


def review_overlap(ui, spawn, pen, budget):
    """Either leave ordinary views alone, stop, or return a freshly re-identified near marker."""
    if (not layout(minigame_spec(12054), spawn, pen) or not ui._has_nav_context()
            or ui.minimap.plane != 100000 or ui.minimap.position is None
            or math.dist(ui.minimap.position, STOP) > .65):
        return None
    walk = ui.nav_walk(100000)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.vertex_y is None or mesh.tags is None:
        return False
    view = HerdView(ui, walk, budget, 11.)
    ready = _review(view, False)
    if ready is not True:
        return ready
    if view.expired():
        return False
    logger.info('T26 pl=12054: check the overlapping right-edge markers with one camera turn')
    ui.joystick.camera_turn(32.)
    return _review(view, True)
