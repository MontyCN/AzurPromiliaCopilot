"""PL20095 opening: verify both outer barrels when the rail hides the central emblems."""
import math
from functools import lru_cache
from pathlib import Path

import cv2

from module.base.imread import imread
from module.base.lang import game_lang
from tasks.explore.minigames.data import minigame_spec


def _outer_pixels(spec, yaw):
    # Same centre line as _bank_angles. The raised rear camera is about
    # 3 m behind the player and has a focal length of about 640 px.
    start, = spec.objects_by_tag('start')
    rail = min(spec.objects_by_tag('Rebound0'), key=lambda o: math.hypot(o.dx - start.dx, o.dz - start.dz))
    rotation = math.atan2(rail.dx - start.dx, rail.dz - start.dz)
    angle = rotation + math.radians(yaw)
    pixels = []
    for obj in spec.objects_by_tag('blq'):
        dx, dz = obj.dx - start.dx, obj.dz - start.dz
        u = dx * math.cos(rotation) - dz * math.sin(rotation)
        v = dx * math.sin(rotation) + dz * math.cos(rotation)
        if obj.spawner != 6021640 or not (2.5 < abs(u) < 3.2 and 15. < v < 16.):
            continue
        x = dx * math.cos(angle) - dz * math.sin(angle)
        depth = dx * math.sin(angle) + dz * math.cos(angle) + 3.
        pixels.append(640. + 640. * x / depth)
    return sorted(pixels)


@lru_cache(maxsize=2)
def _outer_face(scale):
    # The same full-face template and 10° rotation as bowling.barrel_centres.
    # Both far faces fall between its .5 and .6 scale levels.
    path = Path(__file__).resolve().parents[3] / 'assets' / 'explore' / 'MG_BOWLING_BARREL.webp'
    face = imread(str(path), cv2.IMREAD_GRAYSCALE)
    if face is None or face.shape != (60, 68):
        return None
    rotation = cv2.getRotationMatrix2D((34, 30), 10, 1)
    tilted = cv2.warpAffine(face, rotation, (68, 60), borderMode=cv2.BORDER_REPLICATE)
    return cv2.resize(tilted, None, fx=scale / 2, fy=scale / 2, interpolation=cv2.INTER_AREA)


def _face_at(image, small, predicted, scale):
    face = _outer_face(scale)
    if face is None:
        return None
    h, w = face.shape
    x0 = round((predicted - 80 - w) / 2) - 5
    y0 = (322 - 250 - h) // 2 - 2
    region = small[y0:y0 + h + 4, x0:x0 + w + 10]
    scores = cv2.matchTemplate(region, face, cv2.TM_CCOEFF_NORMED)
    _, score, _, (u, v) = cv2.minMaxLoc(scores)
    x, y = 80 + 2 * (u + x0) + w, 250 + 2 * (v + y0) + h
    if score < .71 or abs(x - predicted) > 10 or abs(y - 322) > 4:
        return None
    radius = round(scale * 18)
    body = image[y:y + round(scale * 20), x - radius:x + radius]
    top = image[y - round(scale * 24):y - round(scale * 8), x - radius:x + radius]
    red, green, blue = body.mean(axis=(0, 1))
    if not (18 <= green - top[:, :, 1].mean() <= 76 and green >= 130 and green > red and green >= blue - 35):
        return None
    return x, y


def opening_pair(spec, image, yaw):
    """Only a frontal reference for the camera turn. Never authorizes a launch."""
    if (game_lang() != 'cn' or spec.id != 20095 or spec != minigame_spec(20095)
            or getattr(image, 'shape', None) != (720, 1280, 3) or not -7. <= yaw <= -5.):
        return None
    predicted = _outer_pixels(spec, yaw)
    if len(predicted) != 2 or not 196 <= predicted[1] - predicted[0] <= 204:
        return None
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    small = cv2.resize(gray[250:480, 80:1230], None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)
    left = _face_at(image, small, predicted[0], .55)
    right = _face_at(image, small, predicted[1], .54)
    if (not left or not right or abs(left[1] - right[1]) > 2
            or abs(right[0] - left[0] - (predicted[1] - predicted[0])) > 5):
        return None
    views = [gray[y - 16:y + 16, x - 18:x + 18] for x, y in (left, right)]
    if cv2.matchTemplate(views[0], views[1], cv2.TM_CCOEFF_NORMED)[0, 0] < .76:
        return None
    return left, right
