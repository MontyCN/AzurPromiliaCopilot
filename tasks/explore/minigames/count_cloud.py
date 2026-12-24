"""数浮云. PL20403 starts through Guagua's conversation. The other three boards have no NPC."""
import math
import re
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import NamedTuple

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import GET_REWARD, POPUP_CONFIRM
from assets.explore.asset import (
    MG_CLOUD_BANK_STAR,
    MG_CLOUD_COUNTER,
    MG_CLOUD_DECOY,
    MG_CLOUD_DISTANT_HORN,
    MG_CLOUD_DISTANT_PROFILE,
    MG_CLOUD_DISTANT_SMALL,
    MG_CLOUD_HORN,
    MG_CLOUD_MUZZLE,
    MG_CLOUD_OVERHEAD_BACK,
    MG_CLOUD_OVERHEAD_LEFT,
    MG_CLOUD_OVERHEAD_REAR,
    MG_CLOUD_OVERHEAD_RIGHT,
    MG_CLOUD_OVERHEAD_SIDE,
    MG_CLOUD_OVERHEAD_TAIL,
    MG_CLOUD_PAUSED,
    MG_CLOUD_PROFILE,
    MG_CLOUD_RESULT_EXIT,
    MG_CLOUD_RESULT_FACE,
    MG_CLOUD_RESULT_GOLD,
    MG_CLOUD_RESULT_THREE,
    MG_CLOUD_RESUME,
    MG_CLOUD_RUNNING,
    MG_CLOUD_SIDE_CURL,
    MG_DRAWER_CHECKED,
    MG_DRAWER_GOLD,
    MG_DRAWER_SILVER,
    MG_DRAWER_START,
    MG_LINK_RESULT_HEADER,
)
from assets.story.asset import STORY_AUTO, STORY_HIDE, STORY_SKIP
from module.base.button import ClickButton, get_button
from module.base.lang import game_lang
from module.base.words import variants
from module.ocr.ocr import Ocr
from tasks.explore.minigames.look_time import EXIT_AGAIN
from tasks.map.world.world import FAILED

# The speaker name moves above or below the choice area as the dialogue advances.
OCR_CLOUD_LINE = Ocr((260, 501, 1030, 636), name='OCR_CLOUD_LINE')
OCR_CLOUD_CHOICES = Ocr((780, 180, 1250, 491), name='OCR_CLOUD_CHOICES')
OCR_CLOUD_WAVE = Ocr((583, 638, 706, 695), name='OCR_CLOUD_WAVE')
OCR_CLOUD_RESULT = Ocr((575, 446, 729, 491), name='OCR_CLOUD_RESULT')


class Cloud(NamedTuple):
    x: int
    y: int
    size: int
    confidence: float


@lru_cache(maxsize=1)
def _features():
    """Frontal mask and two views of the curled horn. The rail changes their apparent sizes."""
    examples = []
    for asset, widths, threshold in (
        (MG_CLOUD_MUZZLE, (9, 12, 16, 20), .78),
        (MG_CLOUD_HORN, (11, 14, 18, 23, 29), .73),
        # A rotating ram briefly shows just the inner curve. A .72 observation can
        # extend a track, but two such glimpses cannot authorize a tap.
        (MG_CLOUD_SIDE_CURL, (15, 19, 23, 26), .715),
        (MG_CLOUD_PROFILE, (10, 14, 18), .80),
    ):
        source = cv2.cvtColor(get_button(asset).templates[0].image, cv2.COLOR_RGB2GRAY)
        for width in widths:
            height = round(width * source.shape[0] / source.shape[1])
            small = cv2.resize(source, (width, height), interpolation=cv2.INTER_AREA)
            examples.append((asset, small, threshold))
            if asset != MG_CLOUD_MUZZLE:
                examples.append((asset, cv2.flip(small, 1), threshold))
    return examples


def _silhouette(image):
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    sample = cv2.resize(gray, (36, 30), interpolation=cv2.INTER_AREA).astype(np.float32)
    sample -= sample.mean()
    return sample / max(1., float(cv2.norm(sample)))


@lru_cache(maxsize=1)
def _overhead_views():
    views = []
    for asset in (MG_CLOUD_OVERHEAD_LEFT, MG_CLOUD_OVERHEAD_RIGHT, MG_CLOUD_OVERHEAD_SIDE,
                  MG_CLOUD_OVERHEAD_TAIL, MG_CLOUD_OVERHEAD_REAR, MG_CLOUD_OVERHEAD_BACK):
        tile = _silhouette(get_button(asset).templates[0].image)
        views.extend((tile, tile[:, ::-1]))
    return np.asarray(views)


def _overhead(image, x, y, w, h):
    """PL20405: the last rail looks down on the flock, often hiding the face completely."""
    pad = max(4, round(min(w, h) * .15))
    crop = image[y-pad:y+h+pad, x-pad:x+w+pad]
    sample = _silhouette(crop)
    score = float(np.max((_overhead_views() * sample).sum(axis=(1, 2))))
    if score < .71:
        return None
    pixels = image[y:y+h, x:x+w].reshape(-1, 3)
    low, high = pixels.min(axis=1), pixels.max(axis=1)
    coat = pixels[(low > 126) & (high - low < 44)].astype(np.int16)
    if len(coat) < 650:
        return None
    rg = float(np.median(coat[:, 0] - coat[:, 1]))
    blue = float(np.median(coat[:, 2]))
    return Cloud(x + w // 2, y + h // 2, round(.38 * h), score), rg, blue


def _overhead_flock(image, regions):
    """Estimate the lighting from the high-confidence outlines on the last rail."""
    candidates = {}
    for x, y, w, h, area in regions:
        if (780 < area < 9900 and 30 <= w < 152 and 26 <= h <= 118 and y >= 102
                and 28 < x < 1250 - w and .63 <= w / h < 2.2 and area > .39 * w * h):
            found = _overhead(image, x, y, w, h)
            if found:
                candidates[x, y] = found
    # PL20405: pink fleece was R-G 13..17 by day, -5..4 at dusk. The
    # white distractors visible at R-G 0..7 in daylight turn blue at dusk.
    # Never infer the palette of a flock from a single white shape.
    daylight = sum(cloud.confidence >= .80 and rg >= 9 for cloud, rg, _ in candidates.values())
    dusk = sum(cloud.confidence >= .78 and -5 <= rg <= 5 and 177 <= b <= 217
               for cloud, rg, b in candidates.values())
    hits = {}
    for key, (cloud, rg, blue) in candidates.items():
        if rg >= 9 and cloud.confidence >= (.76 if daylight >= 3 else .83):
            hits[key] = cloud
        elif not daylight and dusk >= 3 and -5 <= rg <= 5 and 177 <= blue <= 217:
            hits[key] = cloud
    return hits


@lru_cache(maxsize=1)
def _distant_views():
    views = []
    for asset in (MG_CLOUD_DISTANT_HORN, MG_CLOUD_DISTANT_SMALL, MG_CLOUD_DISTANT_PROFILE):
        tile = get_button(asset).templates[0].image_luma
        # PL20405 wave 2: 23 px curls at dusk. PL20406: 30 px on
        # the near bank. A 10 px coil also matched the horse's mane.
        for width in (12, 14, 16, 18, 20, 23, 26, 30):
            height = round(width * tile.shape[0] / tile.shape[1])
            sample = cv2.resize(tile, (width, height), interpolation=cv2.INTER_AREA)
            views.extend((sample, sample[:, ::-1]))
    return views


def _distant(gray, x, y, w, h):
    """Full-resolution search for coils across the riverbank and pasture."""
    roi = gray[y-3:y+h+3, x-3:x+w+3]
    best = .745
    for tile in _distant_views():
        th, tw = tile.shape
        if not h * .31 <= tw <= min(w * .75, h * .76) or th > roi.shape[0]:
            continue
        _, score, _, (u, v) = cv2.minMaxLoc(cv2.matchTemplate(roi, tile, cv2.TM_CCOEFF_NORMED))
        # A lamb's pale ear and the dark grass above it can mimic a curl.
        if score < best or not .22 * h <= v + th / 2 - 3 <= .8 * h:
            continue
        crop = roi[v:v+th, u:u+tw]
        inner = crop[round(.27*th):round(.74*th), round(.27*tw):round(.74*tw)]
        if (crop.max() - crop.min() >= 65 and inner.mean() <= 133 and inner.min() <= 93
                and np.median(crop[:, [0, -1]]) >= 120):
            best = score
            if best >= .84:
                break
    if best > .745:
        return Cloud(x + w // 2, y + h // 2, round(.4 * h), best)
    return None


def _faces(image, wool, overhead=False, distant=False):
    """Find a dark muzzle or a coiled horn within a region of pink fleece."""
    origin_y = 93 if overhead else 144
    regions = cv2.morphologyEx(wool[origin_y:580], cv2.MORPH_CLOSE, np.ones((6, 6), np.uint8))
    regions = cv2.morphologyEx(regions, cv2.MORPH_OPEN, np.ones((4, 4), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(regions)
    full_gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    gray = cv2.resize(full_gray, (640, 360), interpolation=cv2.INTER_AREA)
    boxes = [(x, y + origin_y, w, h, area) for x, y, w, h, area in stats[1:].tolist()]
    flock = _overhead_flock(image, boxes) if overhead else {}
    for x, y, w, h, area in boxes:
        if not (320 < area < 28000 and 18 <= w <= 290 and 16 <= h <= 175):
            continue
        if (x, y) in flock:
            yield flock[x, y]
            continue
        if (distant and 22 <= w <= 83 and 16 <= h <= 66 and 28 <= x <= 1220 and y >= 185
                and .63 <= w / h < 2.1 and area > .31 * w * h):
            small = _distant(full_gray, x, y, w, h)
            if small:
                yield small
                continue
        if (distant and w <= 36 and h < 26) or area <= 370 or y + h < 205 or w < .55 * h or area < .21 * w * h:
            continue
        # A horn can lie just outside a wool patch, or on one of two overlapping sheep.
        left, top = max(0, x // 2 - 10), y // 2 - 10
        patch = gray[top:(y + h) // 2 + 10, left:(x + w) // 2 + 10]
        for asset, template, threshold in _features():
            height, width = template.shape
            if width > min(patch.shape[1], h * .55) or height > patch.shape[0]:
                continue
            matches = cv2.matchTemplate(patch, template, cv2.TM_CCOEFF_NORMED)
            _, score, _, (px, py) = cv2.minMaxLoc(matches)
            if score < threshold:
                continue
            cx, cy = 2 * (px + left) + width, 2 * (py + top) + height
            radius = round(width * (1.15 if asset in (MG_CLOUD_HORN, MG_CLOUD_SIDE_CURL) else 1.52))
            if not (radius < cx < 1280 - radius and 155 + radius <= cy <= 588 - radius):
                continue
            fleece = wool[cy-radius:cy+radius, cx-radius:cx+radius]
            if cv2.countNonZero(fleece) / fleece.size < .23:
                continue
            # Pale castle walls and bales can correlate with small templates. Require
            # a dark centre for the face and real local contrast for both views.
            low, high = np.quantile(image[cy-radius:cy+radius, cx-radius:cx+radius, 1], [.08, .9])
            if high - low < 65 or high < 156:
                continue
            if asset == MG_CLOUD_MUZZLE and image[cy-3:cy+3, cx-4:cx+4, 1].min() > 90:
                continue
            yield Cloud(cx, cy, radius, score)
            # Keep looking through a merged flock, but skip redundant scales on a single face.
            if score >= .88 and w <= 1.65 * h and h < 90:
                break


def _backs(red, green, blue, wool, *, distant=False):
    """PL20404 wave 2 faces away. The hanging violet feet sit at the base of a round fleece."""
    red, green, blue = red[186:587], green[186:587], blue[186:587]
    if distant:
        # Dusk shifts the violet ribbons slightly towards blue, e.g.
        # PL20405 frame 44 RGB (109,111,150). Keep the round fleece test.
        colour = cv2.subtract(green, red) <= 8
        radii = (15, 19, 23, 28, 33, 39, 45, 54)
    else:
        colour = red >= green
        radii = (17, 22, 29, 39)
    violet = ((cv2.subtract(blue, green) >= 13) & (cv2.subtract(blue, red) >= 4)
              & (green < 138) & (green > 52) & colour & (red > 70)).astype(np.uint8)
    violet = cv2.morphologyEx(violet, cv2.MORPH_CLOSE, np.ones((4, 3), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(violet)
    for x, y, w, h, area in stats[1:].tolist():
        y += 186
        if not (70 < x < 1210 and 195 <= y < 570 and 5 <= h <= 30 and w <= min(25, 2 * h) and area >= 8):
            continue
        # A horse passing the lower edge of PL20406 at 09:55:05
        # exposed a similarly coloured leg but only part of its silhouette.
        if distant:
            if y + h > 551:
                continue
            # A bright horizontal row above dark grass left five violet
            # pixels at B-G 14. Real trailing ribbons have a saturated core.
            rows = slice(y - 186, y + h - 186)
            core = cv2.subtract(blue[rows, x:x+w], green[rows, x:x+w])
            if cv2.countNonZero(cv2.inRange(core, 20, 255)) < 8:
                continue
        best = None
        for radius in radii:
            cy = y + h - round(.96 * radius)
            for dx in (0, -round(.45 * radius), round(.45 * radius)):
                cx = x + w // 2 + dx
                if cx < radius or cx + radius > 1280:
                    continue
                block = wool[cy-radius:cy+radius, cx-radius:cx+radius]
                # The mask is binary. Count its set pixels directly,
                # without a floating-point reduction for every radius.
                score = cv2.countNonZero(block) / block.size
                if score < (.76 if distant else .62) or (best and score <= best.confidence):
                    continue
                below = wool[cy+radius+3:cy+radius+10, cx-radius:cx+radius]
                if cv2.countNonZero(below) / below.size > .2:
                    continue
                quadrants = block.reshape(2, radius, 2, radius).mean(axis=(1, 3))
                if (quadrants > .47).sum() >= 3:
                    best = Cloud(cx, cy, radius, score)
        if best:
            yield best


def _sunlit_bank(red, green, blue):
    """PL20406's daytime straw field, sampled below the cliff and the river."""
    r, g, b = (channel[255:560:4, 30:1240:4] for channel in (red, green, blue))
    straw = (r >= 145) & (g >= 100) & (cv2.subtract(r, g) > 22) & (cv2.subtract(g, b) > 32)
    # 18:10: 32–68% of the crop was golden. 09:54: at most 2.1%.
    return straw.mean() >= .20


def _dusk_bank(red, green, blue):
    """PL20406: green pasture at dusk, between the straw and the moonlit views."""
    r, g, b = (channel[284:539:4, 100:1180:4] for channel in (red, green, blue))
    grass = ((r >= 48) & (r <= 114) & (g >= 66) & (g <= 126) & (b >= 40) & (b <= 95) & (g > r) & (g > b))
    # 22:28: 65–73% of the field. 18:10 and 09:54: at most 5%.
    return grass.mean() >= .55


_CURL_RADIUS = np.hypot(*np.ogrid[-18:19, -18:19])
_CURL_INNER = (_CURL_RADIUS >= 4.5) & (_CURL_RADIUS <= 7.)
_CURL_OUTER = (_CURL_RADIUS >= 10.) & (_CURL_RADIUS <= 14.)


def _dusk_curls(image):
    """Recover a bright centre encircled by a dark horn and pale fleece on the far bank."""
    # PL20406: the grass split the wool near (132,336) and (222,332).
    # Start with small isolated cores instead of enlarging the global wool mask.
    white = cv2.inRange(image[265:525, 65:1215], (175, 159, 137), (255, 255, 255))
    _, _, stats, centres = cv2.connectedComponentsWithStats(white)
    for (_, _, w, h, area), (cx, cy) in zip(stats[1:].tolist(), centres[1:]):
        if not (6 <= area <= 42 and 3 <= w <= 9 and 3 <= h <= 8 and area >= .5 * w * h and .55 <= w / h <= 2.):
            continue
        x, y = round(cx) + 65, round(cy) + 265
        crop = image[y-22:y+23, x-22:x+23]
        gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
        patch = gray[4:-4, 4:-4]
        centre = patch[17:20, 17:20].mean()
        if centre < 198:
            continue
        ring = patch[_CURL_INNER]
        if (centre - ring.mean() < 55 or ring.min() > 105 or centre - ring.min() < 115
                or patch[_CURL_OUTER].mean() - ring.mean() < 22):
            continue
        r, g, b = cv2.split(crop[5:-5, 5:-5].astype(np.int16))
        wool = ((r > 150) & (g > 141) & (b > 127) & (r - g > -8) & (r - g < 30)
                & (b - g <= 20) & (g - b < 24))
        quadrants = (wool[:17, :17], wool[:17, 18:], wool[18:, :17], wool[18:, 18:])
        if wool.mean() < .40 or sum(q.mean() > .26 for q in quadrants) < 3:
            continue
        best, width = 0., 0
        for tile in _distant_views():
            th, tw = tile.shape
            if not 16 <= tw <= 26:
                continue
            top, left = 16 - th // 2, 16 - tw // 2
            roi = gray[top:top+th+12, left:left+tw+12]
            _, score, _, _ = cv2.minMaxLoc(cv2.matchTemplate(roi, tile, cv2.TM_CCOEFF_NORMED))
            if score > best:
                best, width = score, tw
        # A weak view may extend a track, but two weak views cannot authorize a tap.
        if best >= .65:
            yield Cloud(x, y, round(.7 * width), best)


@lru_cache(maxsize=1)
def _bank_stars():
    source = get_button(MG_CLOUD_BANK_STAR).templates[0].image_luma
    return tuple(cv2.resize(source, (w, w)) for w in (13, 15, 17, 18, 20, 23, 26))


def _bank_star(image, cloud):
    """The star can merge with the straw or rainbow into an irregular orange region."""
    x, y = cloud[:2]
    crop = image[y-86:y+2, max(0, x-64):x+64]
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    for template in _bank_stars():
        scores = cv2.matchTemplate(gray, template, cv2.TM_CCOEFF_NORMED)
        size = template.shape[0]
        inset = size // 4
        for top, left in zip(*np.where(scores >= .80)):
            centre = crop[top+inset:top+size-inset, left+inset:left+size-inset]
            red, green, blue = np.median(centre, axis=(0, 1))
            if red >= 225 and 153 <= green <= 205 and 87 <= blue <= 157 and red - green > 40:
                return True
    # Frame 91: the head hid the lower half of a star. Reject only a
    # compact saturated core enclosed by the pale rim, not scattered straw.
    r, g, b = cv2.split(crop)
    amber = ((r > 239) & (g > 163) & (g < 205) & (b > 81) & (b < 140)
             & (cv2.subtract(r, g) > 46) & (cv2.subtract(g, b) > 54))
    _, _, stats, _ = cv2.connectedComponentsWithStats(amber.astype(np.uint8))
    for u, v, w, h, area in stats[1:].tolist():
        if not (6 <= w <= 15 and 6 <= h <= 15 and area >= max(.5 * w * h, 24)
                and abs(max(0, x-64) + u + w / 2 - x) <= 35 and 6 <= 86 - v - h / 2 <= 55):
            continue
        edge = crop[v-2:v+h+2, u-2:u+w+2]
        if edge.shape[:2] != (h + 4, w + 4):
            continue
        rim = cv2.inRange(edge, (248, 204, 140), (255, 255, 255))
        rim[2:-2, 2:-2] = 0
        if cv2.countNonZero(rim) >= .5 * (4 * (w + h) + 16):
            return True
    return False


def _wool_mask(red, green, blue, *, overhead, daylight):
    """Keep global coordinates but evaluate colours only on rows visible in this shot."""
    first = 223 if daylight else 93 if overhead else 150
    wool = np.zeros(red.shape, np.uint8)
    red, green, blue = red[first:573], green[first:573], blue[first:573]
    rg, gb = cv2.subtract(red, green), cv2.subtract(green, blue)
    # PL20404 can change from moonlight (176,172,182) to sunlight (209,190,181)
    # within the same camera pass. Neither colour is sufficient without the features.
    warm = ((blue >= 130) & (green >= 140) & (rg >= 11) & (rg <= 38) & (gb <= 20)
            & (cv2.subtract(blue, green) < 10) & (rg + 1 >= gb))
    cool = ((blue >= 140) & (green >= 126) & (red >= 126) & (rg <= 22) & (cv2.subtract(green, red) <= 6)
            & (gb <= 8) & (cv2.subtract(blue, green) <= 22) & (cv2.subtract(blue, red) <= 22))
    if daylight:
        # Sunlit wool lost the green/blue balance of the evening route.
        # This extends only the search mask. A horn, muzzle or the existing
        # ribbon and rounded back are still needed to identify an animal.
        warm |= ((red >= 178) & (green >= 150) & (blue >= 115) & (rg >= 6) & (rg <= 36)
                 & (gb >= 8) & (gb <= 39) & (cv2.subtract(red, blue) <= 59))
    wool[first:573] = warm | cool
    return wool


def cloud_targets(image, *, overhead=False, distant=False, riverbank=False, flock_back=False,
                  dusk_curls=False) -> list[Cloud]:
    """Find 浮云 (220377). White 咩嗷仔, green-tinted balls and the progress mascot are distractors."""
    if getattr(image, 'shape', None) != (720, 1280, 3):
        return []
    red, green, blue = cv2.split(image)
    daylight = riverbank and distant and not overhead and game_lang() == 'cn' and _sunlit_bank(red, green, blue)
    wool = _wool_mask(red, green, blue, overhead=overhead, daylight=daylight)
    hits = [*_faces(image, wool, overhead, distant), *_backs(red, green, blue, wool)]
    # Existing face tracks take precedence over a partially visible back.
    hits.sort(key=lambda hit: -hit.confidence)
    if distant:
        hits.extend(_backs(red, green, blue, wool, distant=True))
    elif flock_back and not overhead and game_lang() == 'cn':
        # PL20403 before the fence: a turning ram showed a blue ribbon
        # and a full back at (624,350) then (540,340). Small patches also
        # matched the tail of an already detected face on the same row.
        hits.extend(hit for hit in _backs(red, green, blue, wool, distant=True)
                    if hit.size >= 28 and hit.confidence >= .90)
    clouds = []
    for hit in hits:
        # A horn on the edge of a profile can be only a few pixels from a decoy.
        # Move the tap in towards the fleece, without joining two touching animals.
        x, y, radius, confidence = hit
        if daylight and y < 242:
            continue
        reach = min(x, 1280 - x, round(1.7 * radius))
        mass = cv2.moments(wool[y-reach:y+reach, x-reach:x+reach])
        if mass['m00']:
            x += round(.65 * (mass['m10'] / mass['m00'] - reach))
            y += round(.65 * (mass['m01'] / mass['m00'] - reach))
        if all(math.dist(c[:2], (x, y)) > max(c.size, radius, 18) * 2 for c in clouds):
            # PL20406: a small marked animal reappeared at x=1221–1244
            # as its star slid out of the search area. Wait for a view
            # that includes both sides of the head before counting it.
            if daylight and radius < 22 and min(x, 1280 - x) < 64:
                continue
            cloud = Cloud(x, y, radius, confidence)
            if not daylight or (y >= 242 and not _bank_star(image, cloud)):
                clouds.append(cloud)
    if (dusk_curls and riverbank and distant and not overhead and not daylight and game_lang() == 'cn'
            and _dusk_bank(red, green, blue)):
        # Never move an existing detection. Keep both star checks and
        # reject a nearby decoy even on the first observation of a track.
        for hit in _dusk_curls(image):
            if (all(math.dist(c[:2], hit[:2]) > max(c.size, hit.size, 18) * 2 for c in clouds)
                    and not _bank_star(image, hit) and not _already_counted(image, hit)
                    and not _crowded(image, hit, hit[:2])):
                clouds.append(hit)
    return clouds


@lru_cache(maxsize=1)
def _decoy_templates():
    face = cv2.cvtColor(get_button(MG_CLOUD_DECOY).templates[0].image, cv2.COLOR_RGB2GRAY)
    return tuple(cv2.resize(face, (w, round(w * face.shape[0] / face.shape[1])), interpolation=cv2.INTER_AREA)
                 for w in (17, 22, 26, 32))


def _crowded(image, cloud, point):
    """PL20404: a 咩嗷仔 immediately below the adult cost a point as the camera moved."""
    x, y = point
    if not (45 < x < 1235 and 125 < y < 570) or (y < 155 and x > 965):
        return True
    x1, x2 = max(0, min(cloud.x, x) - 70), max(cloud.x, x) + 70
    y1, y2 = min(cloud.y, y) - 60, max(cloud.y, y) + 60
    area = cv2.cvtColor(image[y1:y2, x1:x2], cv2.COLOR_RGB2GRAY)
    small = cv2.resize(area, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)
    return any(cv2.matchTemplate(small, tile, cv2.TM_CCOEFF_NORMED).max() >= .80 for tile in _decoy_templates())


def _sunlit_texture(patch, labels, label, box):
    """Distinguish straw and shaded fleece from the orange star on the sunny riverbank."""
    x, y, w, h, area = box
    if (w < 7 or h < 8 or area < 35 or x < 2 or y < 2
            or x + w + 2 > patch.shape[1] or y + h + 2 > patch.shape[0]):
        return False
    pixels = patch[y:y+h, x:x+w][labels[y:y+h, x:x+w] == label]
    r, g, b = np.median(pixels, axis=0)
    # PL20406: the first true stars had 86–89% of the orange component
    # at R >= 239. Preserve bright, clipped and partially hidden stars.
    if np.count_nonzero(pixels[:, 0] >= 239) > .36 * area or r > 232:
        return False
    context = patch[y-2:y+h+2, x-2:x+w+2].astype(np.int16)
    red, green, blue = np.moveaxis(context, 2, 0)
    if g <= 180 and b <= 110 and r <= 225 and pixels[:, 0].max() <= 237:
        background = (red >= 130) & (red < 238) & (green >= 90) & (red - green > 28) & (green - blue > 48)
        coverage = .10
    elif 185 <= g <= 210 and 140 <= b <= 174 and r - g <= 33:
        bright = (pixels[:, 0] >= 236) & (cv2.subtract(pixels[:, 0], pixels[:, 1]).ravel() >= 39)
        if np.count_nonzero(bright) >= .12 * area:
            return False
        background = (red >= 202) & (green >= 180) & (blue >= 147) & (green - blue < 44) & (red - green < 32)
        coverage = .075
    else:
        return False
    background[2:-2, 2:-2] = False
    return background.mean() > coverage


def _already_counted(image, cloud, *, sunlit=False, horn_hits=None):
    """The orange star follows a counted ram through later waves (PL20406, waves 1–3)."""
    reach = min(65, max(54, cloud.size * 2))
    # PL20403: a near ram's 19px star can be 80px above the detected
    # fleece. Include the whole star, keeping the small-star window below.
    height = min(100, max(70, 3 * cloud.size + 8), cloud.y)
    patch = image[cloud.y-height:cloud.y-5, max(0, cloud.x-reach):cloud.x+reach]
    r, g, b = cv2.split(patch)
    star = ((r > 205) & (g > 125) & (g < 225) & (cv2.subtract(r, g) > 22)
            & (cv2.subtract(g, b) > 30)).astype(np.uint8)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(star)
    for label, box in enumerate(stats[1:].tolist(), 1):
        x, y, w, h, area = box
        above = height - y
        if (7 <= w <= 26 and 8 <= h <= 25 and .55 <= w / h <= 1.55 and area > .47 * w * h
                and (above <= 70 or (min(w, h) >= 14 and area >= .60 * w * h))):
            if sunlit and _sunlit_texture(patch, labels, label, box):
                continue
            if horn_hits is not None:
                from tasks.explore.minigames.cloud_horn import verified_horn

                if verified_horn(image, cloud, horn_hits, patch, labels, label, box):
                    continue
            return True
        # PL20405: partial occlusion by a storm cloud left a 5x8
        # patch. A second star was compressed to 12x7 in the overhead view.
        dx = abs(max(0, cloud.x - reach) + x + w / 2 - cloud.x)
        if (cloud.size <= 22 and 5 <= w <= 12 and 4 <= h <= 10 and .6 <= w / h <= 1.75
                and area >= max(19, .6 * w * h) and dx <= 35
                and (above <= 48 or (above <= 52 and dx <= 24 and area >= 50))):
            return True
    return False


@dataclass
class _Track:
    cloud: Cloud
    stamp: float
    velocity: tuple[float, float] = (0., 0.)
    tapped_at: float | None = None
    attempts: int = 0
    blocked: bool = False

    def predict(self, seconds):
        return tuple(v + speed * seconds for v, speed in zip(self.cloud[:2], self.velocity))


def _flock_match(previous, current, old, hit, dt, *, distant=False, velocity=(0., 0.)):
    """Verify the same moving patch across two observations of the PL20403 rail."""
    dx, dy = hit.x - old.x, hit.y - old.y
    # 10:34:14: a ram crossed 166px left in .96s. The nearest animal
    # in the next row can be just 56px above, moving the opposite way.
    if (not .1 <= dt <= (1.45 if distant else 1.1) or not -min(180., 215. * dt) <= dx <= min(18., 30. * dt)
            or abs(dy) > min(28., 10. + 36. * dt, 12. + .45 * abs(dx))
            or max(old.size, hit.size) > 1.8 * min(old.size, hit.size)):
        return None
    r = min(50, max(17, round(1.45 * min(old.size, hit.size))))
    if (min(hit.x, old.x) < r + 18 or max(hit.x, old.x) + r + 18 > 1280
            or min(hit.y, old.y) < r + 18 or max(hit.y, old.y) + r + 18 > 720):
        return None
    # Follow the same face or curl even when the centre returned by
    # wool segmentation shifts a few pixels. Reject featureless patches.
    patch = current[hit.y-r:hit.y+r, hit.x-r:hit.x+r]
    crop = previous[old.y-r-18:old.y+r+18, old.x-r-18:old.x+r+18]
    low, high, _, _ = cv2.minMaxLoc(patch)
    if high - low < 58:
        return None
    _, score, _, (u, v) = cv2.minMaxLoc(cv2.matchTemplate(crop, patch, cv2.TM_CCOEFF_NORMED))
    if (distant and 10 <= min(old.size, hit.size) and max(old.size, hit.size) <= 22
            and abs(old.size - hit.size) <= 5 and min(old.confidence, hit.confidence) >= .735
            and -155. * dt <= dx <= -32. * dt and abs(dy) <= 15):
        # PL20403 17:38: the two 13px horns at x=995 and 905 cross
        # the fence. Most of the old matching window was moving grass.
        # Verify the central feature at two sizes, near the same offset.
        scores = []
        for size in (10, 12):
            core = current[hit.y-size:hit.y+size, hit.x-size:hit.x+size]
            margin = size + 9
            search = previous[old.y-margin:old.y+margin, old.x-margin:old.x+margin]
            lo, hi, _, _ = cv2.minMaxLoc(core)
            if hi - lo < 60:
                break
            _, similarity, _, offset = cv2.minMaxLoc(cv2.matchTemplate(search, core, cv2.TM_CCOEFF_NORMED))
            if max(abs(p - 9) for p in offset) > 7:
                break
            scores.append((similarity, offset))
        if len(scores) == 2 and math.dist(scores[0][1], scores[1][1]) <= 5.:
            similarity = sum(s for s, _ in scores) / 2.
            # A slow OCR frame can confirm a track without allowing a tap.
            # Only reuse a modest correlation on a long gap when the last
            # two displacements both move left on the same row.
            steady = (-170. <= velocity[0] <= -45. and abs(velocity[1]) <= 18.
                      and abs(dx / dt - velocity[0]) <= 75. and max(old.confidence, hit.confidence) >= .80)
            if similarity >= (.78 if dt > 1.1 and not steady else .67):
                return max(score, similarity)
    if dt > 1.1:
        return None
    fast = math.hypot(dx, dy) > min(110., 165. * dt)
    if (score < (.82 if fast else .60) or abs(u - 18) >= 18 or abs(v - 18) >= 18
            or (fast and min(old.confidence, hit.confidence) < .73)):
        return None
    return score


def _middle_curl(before, middle, current, old, hit, fraction):
    """Verify one missed detection against the original and the latest horn patch."""
    # PL20403 17:38: the turn hid the face in frame 133. Both endpoint
    # patches independently put the same curl within 3px at (334,445).
    if not (.27 <= fraction <= .73 and min(old.confidence, hit.confidence) >= .73
            and max(old.confidence, hit.confidence) >= .76 and 11 <= min(old.size, hit.size)
            and max(old.size, hit.size) <= 21 and abs(old.size - hit.size) <= 4
            and 30 <= old.x - hit.x <= 150 and abs(old.y - hit.y) <= 12):
        return False
    x, y = (round(a + (b - a) * fraction) for a, b in zip(old[:2], hit[:2]))
    if not 75 < x < 1205 or not 201 < y < 537:
        return False
    gray = cv2.cvtColor(middle[y-38:y+38, x-38:x+38], cv2.COLOR_RGB2GRAY)
    offsets = []
    for frame, cloud in ((before, old), (current, hit)):
        core = frame[cloud.y-12:cloud.y+12, cloud.x-12:cloud.x+12]
        _, score, _, (u, v) = cv2.minMaxLoc(cv2.matchTemplate(gray, core, cv2.TM_CCOEFF_NORMED))
        if score < .75 or max(abs(u - 26), abs(v - 26)) > 23:
            return False
        offsets.append((x + u - 26, y + v - 26))
    if math.dist(*offsets) > 4. or not hit.x < offsets[0][0] < old.x:
        return False
    candidate = old._replace(x=offsets[0][0], y=offsets[0][1])
    return not _already_counted(middle, candidate) and not _crowded(middle, candidate, candidate[:2])


class CloudTracker:
    """Track individuals across the moving camera. Each target needs two fresh observations."""

    def __init__(self, *, dense=False):
        self.tracks = []
        self.last = None
        self.dense = dense
        self.distant = False
        self.riverbank = False
        self.bank_turn = False
        self.horn_check = False
        self._gray = None
        self._gap = None

    def pick(self, hits, now, tolerance, *, observe_only=False, image=None):
        # A tapped cloud can reappear after crossing a flock. Keep its identity briefly
        # through occlusion but never use a stale position for a new tap.
        pairs = []
        dense = self.dense
        if (dense or self.riverbank) and getattr(image, 'shape', None) != (720, 1280, 3):
            self.last = self._gray = self._gap = None
            return None
        sunlit = self.riverbank and game_lang() == 'cn' and _sunlit_bank(*np.moveaxis(image, 2, 0))
        horn_hits = hits if dense and self.horn_check else None
        if self.last is None:
            self._gap = None
        gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY) if dense else None
        verified = set()
        for i, track in enumerate(self.tracks):
            dt = now - track.stamp
            if not 0 < dt <= (1.45 if dense and self.distant else 1.25):
                continue
            predicted = track.predict(dt)
            for j, hit in enumerate(hits):
                distance = math.dist(predicted, hit[:2])
                if dense and track.stamp == self.last and self._gray is not None:
                    score = _flock_match(self._gray, gray, track.cloud, hit, dt, distant=self.distant,
                                         velocity=track.velocity)
                    if score is not None:
                        pairs.append((distance * .15 + (1. - score) * 100., i, j))
                elif dense and self.distant and self._gap is not None and track.stamp == self._gap[0]:
                    _, before, middle = self._gap
                    score = _flock_match(before, gray, track.cloud, hit, dt, distant=True)
                    if score is not None and _middle_curl(before, middle, gray, track.cloud, hit,
                                                         (self.last - track.stamp) / dt):
                        verified.add((i, j))
                        pairs.append((distance * .15 + (1. - score) * 100., i, j))
                elif distance <= min(96, 22 + 140 * dt):
                    pairs.append((distance, i, j))

        used, assigned = set(), set()
        ready = []
        for _, i, j in sorted(pairs):
            if i in used or j in assigned:
                continue
            used.add(i)
            assigned.add(j)
            track = self.tracks[i]
            hit = hits[j]
            dt = now - track.stamp
            velocity = tuple((b - a) / dt for a, b in zip(track.cloud[:2], hit[:2]))
            # A large jump between camera shots must not turn a first sighting into a tap.
            # A cloud keeps its star after a successful tap. Permit one retry on a
            # slow, clearly visible unmarked target once the scoring effect has passed.
            speed = math.hypot(*velocity)
            retry = (image is not None and track.attempts == 1 and now - track.tapped_at >= 2.5
                     and speed <= 60 and min(hit.confidence, track.cloud.confidence) >= .82)
            if ((not track.attempts or retry) and (track.stamp == self.last or (i, j) in verified) and not track.blocked
                    and speed <= (215 if dense else 165)
                    and max(hit.confidence, track.cloud.confidence) >= .74):
                ready.append(track)
            track.stamp, track.cloud, track.velocity = now, hit, velocity
        self.tracks = [t for t in self.tracks if now - t.stamp < (1.45 if dense and self.distant else 1.25)]
        self.tracks.extend(_Track(hit, now) for j, hit in enumerate(hits) if j not in assigned)
        if dense or self.riverbank:
            for track in self.tracks:
                if track.stamp == now:
                    # PL20406: the star at (184,354) was hidden for just
                    # one frame before returning at (233,360). Both views
                    # of the pair must be free of stars and decoys.
                    track.blocked = (_already_counted(image, track.cloud, sunlit=sunlit, horn_hits=horn_hits)
                                     or (self.riverbank and _bank_star(image, track.cloud))
                                     or _crowded(image, track.cloud, track.cloud[:2]))
        self._gap = ((self.last, self._gray, image.copy())
                     if dense and self.distant and self.last is not None and not hits else None)
        self._gray = gray
        self.last = now
        if not ready or observe_only:
            return None
        for target in sorted(ready, key=lambda t: math.hypot(*t.velocity) * .0005 - t.cloud.confidence):
            # PL20404 the camera travelled ~50 pixels between click and feedback.
            # Bound horizontal compensation by the configured pixel tolerance, and
            # vertical compensation by the fleece as the floating motion reverses.
            vx, vy = target.velocity
            lead = min(.45, tolerance / max(1., math.hypot(vx, vy)))
            point = (round(target.cloud.x + lead * vx), round(target.cloud.y + min(.18, lead) * vy))
            if target.blocked or (dense and any(
                    other is not target and other.stamp == now
                    and math.dist(point, other.predict(lead)) <= max(32, target.cloud.size + other.cloud.size)
                    for other in self.tracks)):
                continue
            if image is not None and (_already_counted(image, target.cloud, sunlit=sunlit, horn_hits=horn_hits)
                                      or _crowded(image, target.cloud, point)):
                continue
            if self.bank_turn:
                from tasks.explore.minigames.cloud_bank_turn import unsafe_bank_turn

                if unsafe_bank_turn(image, target.cloud, target.velocity, point):
                    continue
            target.tapped_at = now
            target.attempts += 1
            return point
        return None


def _text(raw):
    return re.sub(r'[\s，,、。.!！?？…]', '', raw or '')


def _board_retry(ui, spec, pos):
    """PL20406: walking to the centre left us 0.18m away without any interaction row."""
    from tasks.explore.minigames.flower_music import _level_floor
    from tasks.map.resource.resource import bearing

    if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat():
        return False
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if (fix.position is None or fix.plane != spec.plane or not fix.local
            or fix.similarity < .68 or fix.inlier < .42):
        return False
    gap = math.dist(fix.position, pos[:2])
    if gap >= .8:
        if not ui._mg_move_to(spec.plane, pos, threshold=1.2, allow_fly=False, speed='walk', timeout=6.):
            return False
    else:
        stage = spec.objects_by_tag('camStartPos')
        if len(stage) != 1:
            return False
        x, z, y = pos
        dx, dz, _ = spec.object_world_pos(stage[0])
        length = math.hypot(dx - x, dz - z)
        if length < 1.:
            return False

        def at(r):
            return x + (dx - x) * r / length, z + (dz - z) * r / length

        mesh = ui.nav_walk(spec.plane).mesh
        if mesh is None or not all(_level_floor(mesh, at(r), y, 1.) for r in (0., .45, .90, 1.45, 1.95)):
            return False
        ui._mg_move_to(spec.plane, (*at(1.45), y), threshold=.4, allow_fly=False, speed='walk', timeout=6.)
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat():
            return False
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (fix.position is None or not fix.local or fix.plane != spec.plane
                or fix.similarity < .68 or fix.inlier < .42 or not .8 <= math.dist(fix.position, pos[:2]) <= 2.):
            return False
        ui.camera_set(bearing(fix.position, pos), threshold=18, trials=2)
    if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat():
        return False
    ui._mg_face_nearby(pos)
    return True


def _trigger(ui, spec):
    from tasks.explore.minigames.runner import find_safe_interact_row

    start = spec.objects_by_tag('npc') or spec.objects_by_tag('board')
    if len(start) != 1 or start[0].spawner not in (6041161, 6043370):
        return False
    ui._mg_dismount()
    pos = spec.object_world_pos(start[0])
    if not ui._mg_move_to(spec.plane, pos, threshold=1.8, allow_fly=False, timeout=15.):
        return False
    for approach in range(2):
        if approach and not _board_retry(ui, spec, pos):
            return False
        previous = False
        for _ in ui.loop(skip_first=False, timeout=4.):
            if not ui.is_in_main() or ui.appear(POPUP_CONFIRM):
                return False
            row = find_safe_interact_row(ui.device.image, keywords=('数浮云',))
            valid = bool(row and row[0] == '数浮云')
            if previous and valid:
                ui.device.click(row[1])
                return True
            previous = valid
    return False


# The same lines in JP (story_convenient 90002801..05), the punctuation left out
_JP_DIZZY = ('コロコロどうしたの', '頭がくらくらするケロ')
_JP_MIXED = ('ほかのキボと混ざって', 'わからなくなる')
_JP_ASK = ('代わりに数えてくれない', 'クロディーメが何匹')
_JP_THANKS = '助かるケロ'


def _conversation(ui, accepted):
    """Return a known dialogue action, never a generic skip or an unknown choice."""
    from tasks.story.story import STORY_SCENE_LINE

    rows = OCR_CLOUD_LINE.detect_and_ocr(ui.device.image)
    lines = [_text(r.ocr_text) for r in rows]
    # PL20403: the first line can split at the comma. OCR returned
    # the taller right fragment first, or mistook the left one for
    # a separate speaker label. Only join these two adjacent boxes.
    if not accepted and game_lang() == 'cn' and sorted(lines) == ['你怎么了', '呱呱']:
        left, right = rows[lines.index('呱呱')], rows[lines.index('你怎么了')]
        if (min(left.score, right.score) >= .95 and math.dist(left.center, (583, 518)) <= 6.
                and math.dist(right.center, (663, 518)) <= 6. and abs(left.center[1] - right.center[1]) <= 3
                and -8 <= right.box[0] - left.box[2] <= 5):
            return '呱呱你怎么了', STORY_SCENE_LINE
    # In 90002802/05 a moving hand crosses the divider at (660, 560).
    # Keep the first question at y=518. Discard only the tiny divider
    # fragment between a known speaker and a complete expected reply.
    if (game_lang() == 'cn' and len(lines) == 3 and lines[0] == '呱呱' and len(lines[1]) <= 2
            and lines[2] == ('谢谢你呱' if accepted else '呱呱的头好晕呱')):
        x1, y1, x2, y2 = rows[1].box
        if (635 <= x1 < x2 <= 690 and 541 <= y1 < y2 <= 579
                and rows[0].center[1] < 546 and rows[2].center[1] >= 576):
            lines.pop(1)
    # 20403, 90002802: the header 呱呱 and the sentence both start with 呱呱.
    # Remove only a discrete speaker label, preserving the subject of the sentence.
    line = ''.join(lines[1:] if len(lines) > 1 and lines[0] in ('呱呱', 'コロコロ') else lines)
    # story_convenient 90002801..03. OCR can split the long third line.
    if not accepted and (line in ('呱呱你怎么了', '呱呱的头好晕呱', *_JP_DIZZY)
                         or ('浮云们和其他奇波' in line and '数不清楚' in line)
                         or all(word in line for word in _JP_MIXED)):
        return line, STORY_SCENE_LINE
    if not accepted and (('帮呱呱数一下' in line and '几只浮云' in line) or all(word in line for word in _JP_ASK)):
        # 90002804 Option1 -> 90002805. Option2 declines the challenge.
        rows = OCR_CLOUD_CHOICES.detect_and_ocr(ui.device.image)
        replies = [r for r in rows if _text(r.ocr_text) in variants('帮助呱呱')]
        if len(replies) == 1:
            return '帮助呱呱', replies[0].button
    if accepted and (line == '谢谢你呱' or line == _JP_THANKS):
        return line, STORY_SCENE_LINE
    return None


def _cloud_retry_drawer(ui):
    """PL20405/6: the green tick covers part of the second medal on every two-star replay."""
    if not ui.appear(MG_DRAWER_GOLD) or not ui.appear(MG_DRAWER_START):
        return False
    rows = ui.match_multi(MG_DRAWER_CHECKED, search=(820, 270, 866, 425))
    # Counting Clouds has a shorter description than Kibo Link. Keep
    # the measured 32px separation and reject ticks from other panels.
    return len(rows) == 2 and all(abs(row.area[0] - 835) <= 3 and abs(row.area[1] - y) <= 3
                                  for row, y in zip(rows, (328, 360)))


def start_cloud_challenge(ui, spec):
    params = spec.parsed_params()
    if [params.get(f'kiboConfigId_{i}') for i in (1, 2, 3)] != ['220377', '-1', '-1']:
        return False
    if not params.get('waveTags') or any(not params.get(k, '').isdecimal()
                                        for k in ('tier1', 'tier3', 'clickTolerancePixels')):
        return False
    if not 0 < int(params['tier1']) < int(params['tier3']) or int(params['clickTolerancePixels']) <= 0:
        return False
    if not _trigger(ui, spec):
        return False
    previous = None
    accepted = False
    has_npc = bool(spec.objects_by_tag('npc'))
    retry_seen = False
    for _ in ui.loop(skip_first=False, timeout=38.):
        last_retry, retry_seen = retry_seen, False
        if ui.appear(POPUP_CONFIRM) or ui.appear(GET_REWARD):
            return False
        if ui.is_in_main():
            previous = None
            continue
        if ui.appear(STORY_AUTO) or ui.appear(STORY_HIDE):
            if not has_npc or not ui.appear(STORY_SKIP):
                previous = None
                continue
            action = _conversation(ui, accepted)
            if action and action[0] == previous:
                if ui.click_interval(action[1], interval=1.5) and action[0] == '帮助呱呱':
                    accepted = True
                previous = None
            else:
                previous = action[0] if action else None
            continue
        previous = None
        if ui.handle_guide_card(interval=1.):
            continue
        ordinary = ui.appear(MG_DRAWER_GOLD) and ui.appear(MG_DRAWER_SILVER)
        if not ordinary:
            retry_seen = _cloud_retry_drawer(ui)
            if not (retry_seen and last_retry):
                continue
        if ui.appear_then_click(MG_DRAWER_START, interval=2.):
            logger.info(f'T41 pl={spec.id}: started from the medal drawer')
            return True
    return False


def _read_wave(ui, total):
    text = OCR_CLOUD_WAVE.ocr_single_line(ui.device.image).replace(' ', '')
    # PL20404: over the moving fill, 第5/5波 alternated with 第575波.
    if total == 5 and text == '第575波':
        return 5
    match = re.fullmatch(r'第([1-9])/([1-9])波', text)
    if match and int(match[2]) == total and int(match[1]) <= total:
        return int(match[1])
    return None


def _result_panel(image):
    """PL20404 shares the CHALLENGE label with Kibo Link but uses its own portrait and exit icon."""
    if not get_button(MG_CLOUD_RESULT_FACE).match(image) or not get_button(MG_LINK_RESULT_HEADER).match(image):
        return None
    door = get_button(MG_CLOUD_RESULT_EXIT).match(image)
    if not door:
        return None
    # PL20404 at 12/16: the green gold-tier tick appears a frame before the third
    # star finishes lighting. The generic link-game star differs in colour.
    three = get_button(MG_CLOUD_RESULT_GOLD).match(image) and get_button(MG_CLOUD_RESULT_THREE).match(image)
    return door.button, bool(three)


def _result_fraction(image, gold):
    text = OCR_CLOUD_RESULT.ocr_single_line(image).replace(' ', '')
    match = re.fullmatch(r'([0-9]{1,2})/([0-9]{1,2})', text)
    if match and int(match[1]) <= int(match[2]) and int(match[2]) >= gold:
        return int(match[1]), int(match[2])
    return None


def _result_count(image, gold):
    pair = _result_fraction(image, gold)
    return pair[0] if pair else None


def _interrupt(tracker, flock):
    """A pause, a dialog, an unread label or another light: positions before it say nothing about those after."""
    if tracker is not None:
        tracker.last = None
    if flock:
        flock[0].reset()
        flock[1].previous = None


def _sunlit_taps(ui, flock, image, now, confirmed, find, sent=0):
    """Tap an unmarked, twice-seen coiled horn where it will be on landing. `find` reads this light."""
    from tasks.explore.minigames.cloud_flock import GIVE_UP, TAPS_PER_FRAME

    flock, ground, landing = flock
    landing.observe(image, now)
    clouds, bodies = find(image)
    ready = flock.observe(clouds, now, ground.shift(image), bodies)
    # Motion is still learnt while the wave label or the score is unread, and
    # after the counter has gone down three times nothing more is risked.
    if not confirmed or flock.strikes >= GIVE_UP:
        landing.rest(time.monotonic())
        return 0
    placed = []
    for track in ready:
        # `sent`: taps the older search has already made on this screenshot.
        if len(placed) + sent >= (1 if flock.strikes else TAPS_PER_FRAME):
            break
        when = time.monotonic()
        point = flock.aim(track, when, landing.seconds, placed, landing.spread)
        if point is None or _crowded(image, track.cloud, (track.cloud.x, track.cloud.y)):
            continue
        x, y = point
        ui.device.click(ClickButton((x - 3, y - 3, x + 3, y + 3), name=f'T41_{x // 32}_{y // 32}'))
        flock.tapped(track, when)
        landing.sent(when, point)
        placed.append(point)
    landing.rest(time.monotonic())
    return len(placed)


def _count(ui, spec, total, gold, tolerance):
    from tasks.explore.minigames.cloud_curls import CurlHistory
    from tasks.explore.minigames.cloud_dusk import dusk_field, dusk_flock
    from tasks.explore.minigames.cloud_flock import GIVE_UP, Ground, Landing, SunlitFlock
    from tasks.explore.minigames.cloud_readings import StableDigits, read_cloud_pair
    from tasks.explore.minigames.cloud_sunlit import sunlit_field, sunlit_flock
    from tasks.explore.minigames.solvers_extra import OCR_T41_SCORE

    camera = spec.parsed_params().get('cameraId')
    tracker = CloudTracker(dense=camera == '152' and game_lang() == 'cn')
    tracker.riverbank = camera == '134' and spec.id == 20406 and game_lang() == 'cn'
    # Both boards were recorded in daylight on the CN client only.
    flock = (SunlitFlock(), Ground(), Landing()) if spec.id in (20403, 20406) and game_lang() == 'cn' else None
    wave_digits = StableDigits(wave=True)
    score_digits = StableDigits()

    def read_score():
        raw = OCR_T41_SCORE.ocr_single_line(ui.device.image).strip()
        return int(raw) if re.fullmatch(r'[0-9]{1,2}', raw) else None

    curls = None
    previous = None
    check_after = 0.
    wave = 0
    confirmed = False
    last_seen = None
    last_score = None
    score = 0
    taps = paused = 0
    falling = sunny = False
    trailing = between = third = None
    opening = afterglow = sun_third = None
    if tracker.dense and spec.id == 20403 and total == 4 and tolerance == 32:
        from tasks.explore.minigames.cloud_afterglow import Afterglow
        from tasks.explore.minigames.cloud_open_pair import OpeningPair
        from tasks.explore.minigames.cloud_sun_third import SunThird

        opening = OpeningPair()
        afterglow = Afterglow()
        sun_third = SunThird()
    lit = None
    start = time.monotonic()
    for _ in ui.loop(skip_first=False, timeout=24 + 16 * total):
        now = time.monotonic()
        # The rail flies back and counts every sheep after the final wave. PL20404
        # took over eight seconds for 16 animals, and PL20406 requires 21 for gold.
        delay = 20 if wave == total else 10
        if (last_seen is None and now - start > 24) or (last_seen is not None and now - last_seen > delay):
            return None
        if ui.appear(POPUP_CONFIRM) or ui.appear(GET_REWARD):
            return None
        if ui.appear(MG_CLOUD_PAUSED) and ui.appear(MG_CLOUD_RESUME):
            paused += 1
            if last_seen is not None and paused >= 2:
                ui.click_interval(MG_CLOUD_RESUME, interval=2.)
            _interrupt(tracker, flock)
            wave_digits.clear()
            score_digits.clear()
            if opening:
                opening.reset()
                afterglow = Afterglow()
                sun_third.reset()
            if between:
                between.reset()
                third.reset()
            previous = None
            confirmed = False
            continue
        paused = 0
        # The portrait is visible during 3-2-1. The door appears after START.
        if not (ui.appear(MG_CLOUD_COUNTER) and ui.appear(MG_CLOUD_RUNNING)):
            _interrupt(tracker, flock)
            wave_digits.clear()
            score_digits.clear()
            if opening:
                opening.reset()
                afterglow = Afterglow()
                sun_third.reset()
            if between:
                between.reset()
                third.reset()
            previous = None
            confirmed = False
            if last_seen is None:
                ui.handle_guide_card(interval=1.)
                continue
            if ui.is_in_main() or _result_panel(ui.device.image):
                return wave, score, taps
            continue
        last_seen = now
        if not confirmed or now >= check_after:
            pair = None
            if flock and confirmed and not falling:
                if wave_digits.peek(ui.device.image, now) is None and score_digits.peek(ui.device.image, now) is None:
                    pair = read_cloud_pair(ui.device.image, spec, total, wave, score, last_score, taps,
                                           confirmed=confirmed, falling=falling)
                current = wave_digits.read(ui.device.image, now, lambda: pair[0] if pair else _read_wave(ui, total))
            else:
                current = _read_wave(ui, total)
            # PL20405: reading two numbers on each pass cost up to 630 ms,
            # longer than a useful observation of a moving flock. Before there
            # have been enough taps for gold, read the counter at wave changes.
            count = last_score
            # 09:03 PL20406: a tap on any other kibo costs a point. On these two
            # boards the counter is watched throughout, whichever search is tapping.
            reading_score = not confirmed or current != wave or taps >= gold - 2 or bool(flock)
            if reading_score:
                if flock and confirmed and current == wave and not falling and score < gold - 2:
                    count = score_digits.read(ui.device.image, now, lambda: pair[1] if pair else read_score())
                else:
                    score_digits.clear()
                    count = read_score()
            if current is None or current < wave or count is None:
                # The pasture keeps moving behind an unread label. Only taps wait for it.
                tracker.last = None
                if opening:
                    opening.reset()
                    sun_third.reset()
                if between:
                    between.reset()
                    third.reset()
                score_digits.clear()
                wave_digits.clear()
                confirmed = False
                continue
            if reading_score and count == last_score:
                if flock and count < score:
                    flock[0].strikes += score - count
                    logger.info(f'T41 pl={spec.id}: count fell from {score} to {count}')
                score = count
            # One lower reading may be a misread. Taps wait for the next to settle it.
            falling = bool(flock) and count < score
            last_score = count
            confirmed = current == wave
            if current > wave:
                wave_digits.clear()
                score_digits.clear()
                wave = current
                ui.device.stuck_record_clear()
                logger.info(f'T41 pl={spec.id}: wave {wave}/{total}, count={count}, taps={taps}')
            # The older search cannot tap on a screenshot that waited for a reading,
            # so it keeps its interval. The daylight search allows for the wait.
            check_after = time.monotonic() + (1. if sunny or falling else 1.25 if count >= gold - 2 else 2.5)
        if score >= gold or last_score >= gold:
            continue
        image = ui.device.image
        sample = image[150:573:8, ::8]
        if previous is not None and np.array_equal(sample, previous):
            continue
        previous = sample.copy()
        sunny = bool(flock) and sunlit_field(image)
        if sun_third and (not sunny or wave not in (2, 3)):
            sun_third.reset()
        fading = bool(afterglow and wave in (1, 2) and afterglow.light(image, sunny))
        if between and (sunny or wave != 3):
            between.reset()
            third.reset()
        # 11:28 PL20406: 18 of 27 at dusk. The older search made one tap in wave 3
        # and four in the last, so the horn search adds its own beside it there.
        dusk = bool(flock) and not sunny and spec.id == 20406 and dusk_field(image)
        if (sunny or dusk) and (sunny, dusk) != lit:
            lit = sunny, dusk
            logger.info(f'T41 pl={spec.id}: {"daylight" if sunny else "dusk"} search')
        if sunny:
            tracker.last = None
            curls = None
            if sun_third and wave in (2, 3):
                # The narrow rail has groups walking beneath one another's stars.
                # Give it one search and one tap budget, also across the wave cut.
                points = sun_third.observe(image, now, not confirmed or falling, strikes=flock[0].strikes)
                sent = 0
                for x, y in points:
                    if time.monotonic() - now >= .3 or ui.device.image is not image:
                        break
                    ui.device.click(ClickButton((x - 3, y - 3, x + 3, y + 3), name=f'T41_{x // 32}_{y // 32}'))
                    flock[0].note(time.monotonic(), (x, y))
                    sent += 1
                if sent:
                    logger.info(f'T41 pl=20403: sunlit wave {wave}, {sent} guided taps')
            else:
                search = afterglow.find if afterglow and wave == 1 else sunlit_flock
                sent = _sunlit_taps(ui, flock, image, now, confirmed and not falling, search)
            taps += sent
            if opening and wave in (1, 2):
                if sent:
                    opening.reset()
                else:
                    point = opening.observe(image, now, None, not confirmed or falling or flock[0].strikes >= GIVE_UP
                                            or time.monotonic() - now >= .3,
                                            first=wave == 1 and taps == 0 and score == last_score == 0,
                                            second=wave == 2)
                    if point and time.monotonic() - now < .3:
                        x, y = point
                        logger.info(f'T41 pl=20403: opening at {point}')
                        ui.device.click(ClickButton((x - 3, y - 3, x + 3, y + 3), name=f'T41_{x // 32}_{y // 32}'))
                        flock[0].note(time.monotonic(), point)
                        sun_third.note(time.monotonic(), point)
                        taps += 1
            continue
        if not dusk and not fading:
            _interrupt(None, flock)
        overhead = camera == '154' and wave == total
        distant = (camera == '134' or (camera == '154' and not overhead)
                   or (camera == '152' and wave == total))
        tracker.distant = distant
        if camera == '134' and spec.id == 20406 and wave in (2, 3) and game_lang() == 'cn':
            hits = cloud_targets(image, overhead=overhead, distant=distant, riverbank=True, dusk_curls=True)
        elif camera == '134' and game_lang() == 'cn':
            hits = cloud_targets(image, overhead=overhead, distant=distant, riverbank=True)
        elif tracker.dense and wave < total:
            hits = cloud_targets(image, overhead=overhead, distant=distant, flock_back=True)
        else:
            hits = cloud_targets(image, overhead=overhead, distant=distant)
        # OCR frames still aid motion tracking. Do not send an input based on a
        # position measured before a slow read of the moving scene.
        recover = ((tracker.riverbank and wave in (2, 4))
                   or (tracker.dense and spec.id == 20403 and wave == total))
        if not recover:
            curls = None
        elif curls is None or tracker.last is None:
            # A normal wave transition keeps the previous tracking stamp
            # even when the previous wave did not use curl recovery.
            curls = CurlHistory()
        # A brief loss of the daylight view must not hand the taps to a search
        # that ignores the falling counter.
        halted = bool(flock) and (falling or flock[0].strikes >= GIVE_UP)
        observe_only = not confirmed or halted or time.monotonic() - now >= .3
        tracker.horn_check = (tracker.dense and spec.id == 20403 and wave == 1 and total == 4 and confirmed
                              and taps == 0 and score == last_score == 0)
        tracker.bank_turn = tracker.riverbank and wave == total == 5 and not dusk and tolerance == 32
        point = tracker.pick(hits, now, tolerance, image=image, observe_only=observe_only)
        if opening and wave in (1, 2):
            point = opening.observe(image, now, point, observe_only or time.monotonic() - now >= .3,
                                    first=wave == 1 and taps == 0 and score == last_score == 0,
                                    second=wave == 2)
            if time.monotonic() - now >= .3:
                point = None
        if tracker.dense and spec.id == 20403 and total == 4 and wave == 3 and tolerance == 32:
            from tasks.explore.minigames.cloud_pair import LastRam
            from tasks.explore.minigames.cloud_storm import BetweenStars
            from tasks.explore.minigames.cloud_third import ThirdWave

            if trailing is None:
                trailing = LastRam()
                between = BetweenStars()
                third = ThirdWave()
            point = trailing.observe(image, hits, now, point, observe_only or time.monotonic() - now >= .3)
            point = between.observe(image, hits, now, point, observe_only or time.monotonic() - now >= .3)
            # The olive pasture can hide a horn among dark grass. Use a
            # second view only for a gap left by the existing searches.
            if not point:
                point = third.observe(image, hits, now, None, observe_only or time.monotonic() - now >= .3
                                      or flock[0].strikes >= GIVE_UP - 1, strikes=flock[0].strikes)
                if point and time.monotonic() - now < .3:
                    logger.info(f'T41 pl=20403: third wave horn at {point}')
            else:
                # Never delay a ready tap for a second pass over the pasture.
                third.note(point)
            if time.monotonic() - now >= .3:
                point = None
        if curls is not None:
            point = curls.observe(tracker, image, hits, now, tolerance, wave, point,
                                  observe_only or time.monotonic() - now >= .3)
            if time.monotonic() - now >= .3:
                point = None
        if point:
            x, y = point
            ui.device.click(ClickButton((x - 3, y - 3, x + 3, y + 3), name=f'T41_{x // 32}_{y // 32}'))
            taps += 1
        if dusk or fading:
            if point:
                flock[0].note(time.monotonic(), point)
            # The older search earned 18 here on its own. Once two points are
            # lost the added search stands down a point before everything does.
            taps += _sunlit_taps(ui, flock, image, now, confirmed and not halted and flock[0].strikes < GIVE_UP - 1,
                                 afterglow.find if fading else dusk_flock, int(bool(point)))
    return None


def _finish(ui, spec, score, taps, bronze, gold):
    previous = revealed = None
    stable = score
    lower = None
    stars = world = 0
    exited = False
    again = Timer(EXIT_AGAIN)
    for _ in ui.loop(skip_first=False, timeout=17.):
        if ui.appear(POPUP_CONFIRM) or ui.appear(GET_REWARD):
            return FAILED
        if ui.is_in_main():
            world += 1
            if world < 2:
                continue
            # A tap is not a point. Only a stable count or the actual third star
            # permits a gold claim, and the chest collector must still confirm it.
            if taps < bronze or score < bronze:
                return FAILED
            if exited and lower is not None and score < gold and spec.id in (20403, 20406) and game_lang() == 'cn':
                from tasks.explore.minigames.cloud_rewards import collect_lower_rewards

                handled = collect_lower_rewards(ui, spec, stable, lower, taps)
                if handled is not None:
                    return FAILED
            from tasks.explore.minigames.rewards import collect_result

            return collect_result(ui, spec, gold=taps >= gold and score >= gold, verified=score <= taps)
        world = 0
        if exited:
            if again.reached() and (result := _result_panel(ui.device.image)):
                ui.device.click(ClickButton(result[0], name='T41_RESULT_EXIT'))
                again.reset()
            continue
        result = _result_panel(ui.device.image)
        if not result:
            previous = revealed = None
            stars = 0
            continue
        button, three = result
        fraction = _result_fraction(ui.device.image, gold)
        count = fraction[0] if fraction else None
        if previous != (button, fraction):
            revealed = time.monotonic()
            previous = button, fraction
            stars = int(three)
            continue
        was_three = stars > 0
        stars = stars + 1 if three else 0
        if stars >= 2 or (not three and time.monotonic() - revealed >= 3.2):
            if not three and not was_three:
                lower = fraction
            if count is not None:
                score = count
            elif stars >= 2:
                score = gold
            logger.info(f'T41 pl={spec.id}: settlement {count}, third star={stars >= 2}')
            ui.device.click(ClickButton(button, name='T41_RESULT_EXIT'))
            exited = True
            again.reset()
    ui._mg_diag(spec, 'cloud_result')
    return FAILED


def play_cloud_challenge(ui, spec):
    """Count on the rail, then require a recognizable settlement or a verified return to the world."""
    params = spec.parsed_params()
    total = len(params['waveTags'].split(';'))
    bronze, gold = int(params['tier1']), int(params['tier3'])
    tolerance = int(params['clickTolerancePixels'])
    # The searches compare two looks .22-.64 s apart: at .12 s most of them never answer
    ui.device.screenshot_interval_set(.3)
    try:
        result = _count(ui, spec, total, gold, tolerance)
    finally:
        ui.device.screenshot_interval_set()
    if not result or result[0] != total:
        ui._mg_diag(spec, 'cloud_unconfirmed')
        return FAILED
    _, score, taps = result
    logger.info(f'T41 pl={spec.id}: last stable count {score}, gold {gold}, taps {taps}')
    return _finish(ui, spec, score, taps, bronze, gold)
