"""滚地飞犰. Estimate lanes from real barrel placements and use the HUD to pace each turn."""
from __future__ import annotations

import math
import re
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CANCEL, POPUP_CONFIRM
from assets.explore.asset import MG_BOWLING_LEAVE, MG_BOWLING_LEAVE_CHECK, MG_BOWLING_ROLL, MG_EXIT
from module.base.imread import imread
from module.base.lang import game_lang
from module.base.words import variants
from module.ocr.ocr import DigitCounter, Ocr
from tasks.explore.minigames.bowling_opening import SWEEP
from tasks.explore.minigames.data import best_bowling_angles
from tasks.explore.minigames.look_time import EXIT_AGAIN
from tasks.map.resource.resource import angle_diff, bearing
from tasks.map.world.world import FAILED, SKIP


class BarrelCounter(DigitCounter):
    def format_result(self, result):
        # PL20203 rendered a 0/6 as 016 on all 28 observed frames. Only
        # recover a separator in a complete counter with a known denominator.
        text = ''.join(result.split()).replace('O', '0')
        match = re.fullmatch(r'([0-9]|10)[/／1](6|10)', text)
        if match:
            knocked, total = map(int, match.groups())
            if knocked <= total:
                return knocked, total - knocked, total
        return 0, 0, 0


OCR_BARRELS = BarrelCounter((125, 121, 185, 146), name='OCR_BARRELS')
OCR_ROLLS = Ocr((125, 148, 185, 174), name='OCR_ROLLS')


def _barrels(spec):
    """Keep the live denominator separate from medal thresholds and the turn list."""
    # PL20202 declares blq:blq0:blq1 and waveCount=3. Only blq has
    # placements, ten in all. Neither the empty tags nor the rebounds
    # create extra barrels, extra rolls or points towards the gold six.
    params = spec.parsed_params()
    tags = params.get('waveTagList', 'blq').split(':')
    if 'waveTagList' in params and (not tags or tags[0] != 'blq'
                                   or params.get('waveCount') != str(len(tags))):
        return []
    barrels = [o for o in spec.objects_by_tag('blq') if o.spawner == 6021640]
    if not spec.target_3star_score or not 0 < spec.target_3star_score <= len(barrels):
        return []
    return barrels


def bowling_lanes(spec):
    """The Rebound0 objects are rails. PL12036 has 11 rails and exactly 10 scoring barrels."""
    starts = spec.objects_by_tag('start')
    barrels = _barrels(spec)
    if len(starts) != 1 or not barrels:
        return []
    origin = spec.object_world_pos(starts[0])[:2]
    targets = [spec.object_world_pos(o)[:2] for o in barrels]
    return best_bowling_angles(origin, targets, cone_deg=5., shots=3)


def read_rolls(image, total):
    knocked, _, maximum = OCR_BARRELS.ocr_single_line(image)
    if maximum != total or not 0 <= knocked <= total:
        return None
    # The 3/3 in both captured PL12036 frames reads as 313. Only accept that slash
    # substitution between a valid attempt count and the fixed three-attempt maximum.
    text = ''.join(OCR_ROLLS.ocr_single_line(image).split())
    # PL20009 at the tree: 3l3. PL20203 over grass: 3i3. Only
    # accept these exact forms of a full opening turn counter.
    if game_lang() == 'cn' and text in ('3l3', '3i3'):
        text = '3/3'
    match = re.fullmatch(r'([0-3])[/／1]3', text)
    if match is None:
        return None
    return knocked, int(match[1])


def wait_for_roll(ui, total, remaining, floor=0):
    previous = None
    # A seconds-only Alasio timeout waits for 2 frames per second as well.
    # PL20203 needed 29 s for 28 frames. Bound waits on a slow cloud stream.
    for _ in ui.loop(skip_first=False, timeout=(14., 2)):
        if ui.appear(POPUP_CONFIRM):
            return None
        if not ui.appear(MG_BOWLING_ROLL) or not ui._mg_is_challenge_hud():
            previous = None
            continue
        result = read_rolls(ui.device.image, total)
        if result is not None and result[0] >= floor and result[1] == remaining and result == previous:
            return result
        previous = result
    return None


@lru_cache(maxsize=2)
def _faces(lang):
    """Match the full emblem, the upper half at night and the rim above the fence."""
    root = Path(__file__).resolve().parents[3] / 'assets' / 'explore'
    out = []
    # The upper crops have different offsets to the barrel centre. Return
    # scales relative to the 68 px-wide face used for bearing estimation.
    for name, angles, scales, offset, threshold in (
        ('BARREL', (0, 10), (.5, .6, .7, .8, .9, 1., 1.1), 0, .71),
        ('RIM', (0, 10, 20), (.6, .75, .9, 1., 1.12), 30, .735),
        ('FENCED_RIM', (0,), (.8, 1., 1.2, 1.4), 23, .76),
        ('DUSK_RIM', (0,), (.9, 1., 1.1), 23, .83),
        ('GRASS_RIM', (0,), (.9, 1., 1.1), 23, .83),
    ):
        if lang != 'cn' and name in ('DUSK_RIM', 'GRASS_RIM'):
            continue
        face = imread(str(root / f'MG_BOWLING_{name}.webp'), cv2.IMREAD_GRAYSCALE)
        if face is None:
            continue
        h, w = face.shape
        for angle in angles:
            matrix = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1)
            level = cv2.warpAffine(face, matrix, (w, h), borderMode=cv2.BORDER_REPLICATE)
            for scale in scales:
                patch = cv2.resize(level, None, fx=scale / 2, fy=scale / 2, interpolation=cv2.INTER_AREA)
                out.append((scale * w / 68, patch, round(offset * scale), threshold))
    return tuple(out)


def barrel_centres(image):
    """Match the rim and pale emblem, suppressing duplicate scales and the fixed HUD."""
    if getattr(image, 'shape', ()) != (720, 1280, 3):
        return []
    gray = cv2.cvtColor(image[250:480, 80:1230], cv2.COLOR_RGB2GRAY)
    small = cv2.resize(gray, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    candidates = []
    kernel = np.ones((9, 9), dtype=np.uint8)
    for size, face, offset, threshold in _faces(game_lang()):
        scores = cv2.matchTemplate(small, face, cv2.TM_CCOEFF_NORMED)
        peaks = (scores >= threshold) & (scores == cv2.dilate(scores, kernel))
        for y, x in zip(*np.where(peaks)):
            px, py = 80 + int(x) * 2 + face.shape[1], 250 + int(y) * 2 + (offset or face.shape[0])
            r = round(size * 18)
            body = image[py:py + round(size * 20), px - r:px + r]
            red, green, blue = body.mean(axis=(0, 1))
            if offset:
                # PL20095 has a brown fence in front of the emblem. PL12036
                # has a blue night cast. Keep the high rim threshold for both.
                valid = 55 <= green <= 210 and green >= red - 5 and green >= blue - 25
            else:
                top = image[py - round(size * 24):py - round(size * 8), px - r:px + r]
                contrast = green - top[:, :, 1].mean()
                valid = 18 <= contrast <= 76 and green >= 130 and green > red and green >= blue - 35
            if valid:
                candidates.append((float(scores[y, x]), px, py, size))
    out = []
    for _, x, y, size in sorted(candidates, reverse=True):
        if not any(math.hypot(x - u, y - v) < 38 * size for u, v, _ in out):
            out.append((x, y, size))
    return out


def _rear_view(image):
    # In the overhead replay both the HUD and roll button can be visible. The
    # controllable rear view has the armadillo's orange back below the lane.
    if getattr(image, 'shape', ()) != (720, 1280, 3):
        return False
    hud = cv2.cvtColor(image[596:682, 490:790], cv2.COLOR_RGB2HSV)
    warm = cv2.inRange(hud, (0, 60, 155), (23, 255, 255))
    # PL12036 02:35:25: MISS extended 17 px into this strip (610 px total).
    # The orange markings in the rear view form a taller connected region.
    _, _, stats, _ = cv2.connectedComponentsWithStats(warm)
    return any(h >= 20 and area >= 250 for _, _, _, h, area in stats[1:].tolist())


@lru_cache(maxsize=2)
def _night_rim(board):
    """Keep the two metal edges visible above the fence or tall grass."""
    root = Path(__file__).resolve().parents[3] / 'assets' / 'explore'
    name = 'FENCED_RIM' if board == 20095 else 'GRASS_RIM'
    face = imread(str(root / f'MG_BOWLING_{name}.webp'), cv2.IMREAD_GRAYSCALE)
    if face is None:
        return None
    if board == 20095:
        return cv2.flip(face[5:17, 5:41], 1), 12, face.shape[1] / 68
    return face[5:14, 5:39], 14, face.shape[1] / 68


def _night_hits(image, board, *, edge_size=None):
    """Keep the original centre coordinates of the visible metal rims."""
    if board not in (20095, 20203) or game_lang() != 'cn':
        return []
    rim = _night_rim(board)
    if rim is None:
        return []
    patch = rim[0]
    if edge_size is None:
        x1, y1, x2, y2 = 180, 275, 1100, 380
    elif board == 20203 and edge_size in ((42, 10), (40, 11)):
        # A 39° opening view puts the left pair beyond the normal
        # aiming window. This search is only for reorienting the camera.
        x1, y1, x2, y2 = 72, 300, 398, 370
        patch = cv2.resize(patch, edge_size, interpolation=cv2.INTER_CUBIC)
    else:
        return []
    grey = cv2.cvtColor(image[y1:y2, x1:x2], cv2.COLOR_RGB2GRAY)
    scores = cv2.matchTemplate(grey, patch, cv2.TM_CCOEFF_NORMED)
    peaks = (scores >= .735) & (scores == cv2.dilate(scores, np.ones((9, 9), np.uint8)))
    hits = []
    for v, u in zip(*np.where(peaks)):
        x, y = x1 + int(u) + patch.shape[1] // 2, y1 + int(v) + patch.shape[0] // 2
        # Two bright lines separated by a dark blue band above a green body.
        red, green, blue = np.median(image[y-10:y+15, x-8:x+8], axis=1).T
        upper = 4 + int(np.argmax(green[4:10]))
        lower = upper + 3 + int(np.argmax(green[upper+3:upper+7]))
        dark = upper + 1 + int(np.argmin(green[upper+1:lower]))
        body = slice(lower + 1, lower + 5)
        if (min(green[upper], green[lower]) - green[dark] >= 25 and green[dark] <= 76
                and 19 <= blue[dark] - red[dark] <= 55 and np.median(green[body] - red[body]) >= 6):
            hits.append((x, y, scores[v, u]))
    return hits


def _night_lane(image, board):
    """A cropped rim alone can match bridge rails. Require two lanes on this board."""
    hits = _night_hits(image, board)
    if not hits:
        return None
    _, offset, size = _night_rim(board)
    # PL20095: two close columns, 79px apart. PL20203: two groups
    # straddling a wider gap. A second barrel in one group cannot verify it.
    near, far, dy = (65, 100, 6) if board == 20095 else (93, 180, 15)
    lanes = [(x, y + offset, size) for x, y, score in hits if any(
        near <= abs(x - u) <= far and abs(y - v) <= dy and max(score, other) >= .80
        for u, v, other in hits)]
    return min(lanes, key=lambda lane: abs(lane[0] - 640), default=None)


def _visible_lane(image, board=None):
    if not _rear_view(image):
        return None
    barrels = barrel_centres(image)
    if not barrels:
        return _night_lane(image, board)
    # PL12035 has a wide fan. At yaw 136.8 the central barrel is at x=642,
    # but the apparent width of the two outer barrels (x=225 and x=1051)
    # alternates after every turn. Prefer an already aligned single barrel
    # to chasing their perspective enlargement. Preserve grouped lanes.
    wide = min(x for x, _, _ in barrels) < 280 and max(x for x, _, _ in barrels) > 1000

    def priority(item):
        x, _, size = item
        aligned = sum(abs(x - other[0]) <= 66 for other in barrels)
        return aligned, wide and aligned == 1 and abs(x - 640) <= 28, size, -abs(x - 640)

    return max(barrels, key=priority)


def _lane_angle(x, size):
    """Approximate the barrel bearing from the player, allowing for the camera behind it."""
    # PL12036: fitting the two rear views with the same four-barrel column
    # gives 616–662 px focal length and 2.6–3.7 m camera setback. A full-size
    # face was the front barrel at 8.2 m. Always measure again after a pan.
    observed = math.atan2(x - 640., 640.)
    distance = max(6., 11.2 / size - 3.)
    return math.degrees(observed + math.asin(3. * math.sin(observed) / distance))


def _roll_hold(spec, lanes, size):
    """Match the visible front barrel to the lane, regardless of which turn found it."""
    origin = spec.object_world_pos(spec.objects_by_tag('start')[0])[:2]
    points = []
    for barrel in _barrels(spec):
        x, z = spec.object_world_pos(barrel)[:2]
        dx, dz = x - origin[0], z - origin[1]
        points.append((math.degrees(math.atan2(dx, dz)), math.hypot(dx, dz)))
    # PL12036 first exposed the barrel at 8.2m, in the four-barrel
    # column. The third camera saw that same column again. The roll
    # number alone cannot select a different 15.1m lane.
    measured = max(6., 11.2 / size - 3.)
    choices = []
    for angle, distance, hits in lanes:
        group = [d for a, d in points if abs((a - angle + 180.) % 360. - 180.) <= 5.01]
        if group:
            choices.append((abs(min(group) - measured), -hits, distance))
    distance = min(choices)[2] if choices else measured
    return min(1650, max(650, round(distance * 95)))


def aim_roll(ui, total, remaining, floor, *, board=None):
    """Two consistent, current views of a launchable lane are required after every pan."""
    from tasks.explore.minigames.bowling_opening import take_opening

    opening = take_opening(ui, board, total, remaining, floor)
    previous = None
    turns = 0
    sweeps = 0
    correction = None
    pasture = None
    if board == 20203 and game_lang() == 'cn' and (total, remaining, floor) == (6, 3, 0):
        from tasks.explore.minigames.bowling_pasture import PastureAim

        pasture = PastureAim()
    for _ in ui.loop(skip_first=False, timeout=(35., 2)):
        if ui.appear(POPUP_CONFIRM) or ui.is_in_main():
            return None
        if not ui.appear(MG_BOWLING_ROLL) or not ui._mg_is_challenge_hud():
            previous = None
            opening = None
            continue
        image = ui.device.image
        if not _rear_view(image):
            previous = None
            opening = None
            continue
        state = read_rolls(image, total)
        if (state is None and board == 20009 and (total, remaining, floor) == (6, 3, 0)
                and game_lang() == 'cn'):
            from tasks.explore.minigames.bowling_exit import checked_opening

            state = checked_opening(ui)
        if state is None or state[1] != remaining or state[0] < floor:
            previous = None
            opening = None
            continue
        if previous and state == previous[0] and state[0] == total:
            return total, None, None
        if pasture:
            if state != (0, 3):
                return None
            tracking = pasture.tracking
            lane = pasture.observe(image, correction if tracking else None)
            if pasture.tracking:
                if not tracking:
                    previous = correction = None
                if lane is None:
                    previous = None
                    continue
        if not pasture or not pasture.tracking:
            lane = _visible_lane(image, board)
        if lane is None:
            # PL12036: the camera can reset to a cliff or a tree after
            # transforming. A sweep can only request another view, never a roll.
            turn = opening.observe(image) if opening and state == (0, 3) else None
            stable = previous and state == previous[0] and previous[1] is None
            previous = state, None
            if not stable or (opening and opening.first is not None and turn is None and state == (0, 3)):
                continue
            if sweeps >= 6:
                return None
            opening = None
            logger.info(f'T19: no barrels in rear view, scanning {turn or SWEEP:+.1f}° (pass {sweeps + 1})')
            ui.joystick.camera_turn(turn or SWEEP)
            ui._mg_settle(.65)
            sweeps += 1
            previous = correction = None
            continue
        opening = None
        x, y, size = lane
        stable = (previous and state == previous[0] and previous[1] is not None
                  and math.dist(previous[1][:2], (x, y)) <= 12 and abs(previous[1][2] - size) <= .12)
        previous = state, lane
        if not stable:
            continue
        if abs(x - 640) <= (14 if pasture and pasture.tracking else 28):
            return state[0], x, size
        if turns >= 5:
            return None
        angle = _lane_angle(x, size)
        # The first turn goes nearly all the way, one after a measured turn is careful
        gain, share = 1., .95
        if correction:
            old_angle, old_y, old_size, requested = correction
            observed = (old_angle - angle) / requested
            # A newly selected row is not a measurement of camera sensitivity.
            if abs(y - old_y) <= 45 and abs(size - old_size) <= .25 and .3 <= observed <= 2.:
                gain, share = observed, .68
        delta = math.copysign(min(45., max(2., abs(angle) * share / gain)), angle)
        correction = angle, y, size, delta
        logger.info(f'T19: barrel at ({x}, {y}), correcting camera by {delta:.1f} degrees')
        ui.joystick.camera_turn(delta)
        ui._mg_settle(0.65)
        previous = None
        turns += 1
    return None


def _gold_marker(ui, spec):
    """Only on a fresh local fix, project an unambiguous in-view marker onto the gold slot."""
    from tasks.chest.indicator import chest_indicators, indicator_position

    gold = spec.objects_by_tag('chest_2')
    if len(gold) != 1 or gold[0].spawner != 50030:
        return False
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if (fix.position is None or fix.camera is None or fix.similarity < 0.68 or fix.inlier < 0.42
            or not fix.local):
        return False
    pos = spec.object_world_pos(gold[0])[:2]
    others = [spec.object_world_pos(o)[:2] for o in spec.objects_by_tag('chest_0', 'chest_1')]
    for indicator in chest_indicators(ui):
        if indicator.side:
            continue
        target = indicator_position(indicator, fix.position, fix.camera)
        if target and math.dist(target, pos) <= 0.85 and all(math.dist(target, p) > 1.4 for p in others):
            return True
    return False


def _leave_dialog(image):
    """Confirm only the exact, known T19 abandon prompt, including its body."""
    from tasks.explore.minigames.runner import FORBIDDEN_DIALOG_WORDS, OCR_MG_DIALOG

    texts = [''.join(str(r.ocr_text or '').split()) for r in OCR_MG_DIALOG.detect_and_ocr(image)]
    if any(word in ''.join(texts) for word in FORBIDDEN_DIALOG_WORDS):
        return False
    expected = {'重新挑战', '是否重新开始当前挑战', '取消', '放弃挑战'}
    return set(texts) - {'X', 'x', '×'} == expected


def _leave_bowling(ui, spec=None):
    """Open T19's exit once and wait for the world. BACK cancels the abandonment dialog."""
    if spec is not None and spec.id == 20009 and game_lang() == 'cn':
        from tasks.explore.minigames.bowling_exit import leave_20009

        return leave_20009(ui, spec)
    opened = confirmed = False
    again = Timer(EXIT_AGAIN)
    seen = 0
    for _ in ui.loop(skip_first=False, timeout=(12., 2)):
        if ui.is_in_main():
            return True
        if ui.appear(POPUP_CONFIRM):
            return False
        if confirmed:
            if again.reached() and ui.appear(MG_BOWLING_LEAVE_CHECK) and _leave_dialog(ui.device.image):
                ui.device.click(MG_BOWLING_LEAVE)
                again.reset()
            continue
        if not opened:
            # A stale prompt, a replay without controls or another challenge
            # cannot establish that this is a live bowling session.
            if not (ui.appear(MG_BOWLING_ROLL) and ui.appear(MG_EXIT) and ui._mg_is_challenge_hud()):
                return False
            seen += 1
            if seen >= 2:
                ui.device.click(MG_EXIT)
                seen = 0
                opened = True
                again.reset()
            continue
        if not (ui.appear(MG_BOWLING_LEAVE_CHECK) and ui.appear(MG_BOWLING_LEAVE) and ui.appear(POPUP_CANCEL)):
            seen = 0
            if again.reached() and ui.appear(MG_BOWLING_ROLL) and ui.appear(MG_EXIT):
                ui.device.click(MG_EXIT)
                again.reset()
            continue
        seen += 1
        if seen >= 2:
            if not _leave_dialog(ui.device.image):
                logger.warning('T19: unexpected exit dialog, leaving it untouched')
                return False
            ui.device.click(MG_BOWLING_LEAVE)
            confirmed = True
            again.reset()
    return False


def finish_bowling(ui, spec, total, knocked):
    """A low score, an unknown score or the return to the world alone cannot award gold."""
    previous = None
    markers = 0
    misses = Timer(2., count=2)
    for _ in ui.loop(skip_first=False, timeout=(14., 2)):
        if ui.appear(POPUP_CONFIRM):
            return FAILED
        if ui._mg_is_challenge_hud():
            count, _, maximum = OCR_BARRELS.ocr_single_line(ui.device.image)
            if maximum == total and knocked <= count <= total and previous == count:
                knocked = count
            previous = count if maximum == total else None
            markers = 0
            continue
        previous = None
        if not ui.is_in_main():
            markers = 0
            continue
        if knocked >= spec.scores[0]:
            from tasks.explore.minigames.rewards import collect_result

            # A lower tier opens its own chests and counts them across visits, never gold
            return collect_result(ui, spec, gold=knocked >= spec.target_3star_score)
        if knocked < spec.scores[0] and not markers:
            logger.info(f'T19 pl={spec.id}: round finished at {knocked}/{total}, below the first chest')
        markers = markers + 1 if _gold_marker(ui, spec) else 0
        if markers >= 2:
            return ui._mg_claim_all_rewards(spec, require_chest=True)
        if not markers:
            if misses.start().reached():
                return FAILED
    return FAILED


def _launch_side(spec, entrance):
    """Approach the sign from inside the launch area, clear of the untransformed armadillo."""
    starts = spec.objects_by_tag('start')
    if len(starts) != 1:
        return None
    start = spec.object_world_pos(starts[0])
    distance = math.dist(start[:2], entrance[:2])
    if distance < 1. or abs(start[2] - entrance[2]) > 1.5:
        return None
    pose = tuple(a + (b - a) * .85 / distance for a, b in zip(entrance, start))
    if any(math.dist(pose[:2], spec.object_world_pos(o)[:2]) < 1. for o in spec.objects_by_tag('qb')):
        return None
    return pose


def _around_sign(spec, entrance, fix):
    """PL20009 stopped 0.7 m behind the solid sign. Walk around its free side."""
    start = _launch_side(spec, entrance)
    if start is None:
        return ()
    dx, dz = ((a - b) / .85 for a, b in zip(start[:2], entrance[:2]))
    x, z, y = entrance
    here = fix.position
    if math.dist(here, (x, z)) > 1.4 or (here[0] - x) * dx + (here[1] - z) * dz > -.25:
        return ()
    animals = [spec.object_world_pos(o)[:2] for o in spec.objects_by_tag('qb')]
    for side in (-1.35, 1.35):
        via = tuple((x + dx * t - dz * side, z + dz * t + dx * side, y) for t in (-.70, .90))
        if all(math.dist(p[:2], animal) >= 1.2 for p in via for animal in animals):
            return via
    return ()


def _pasture_entry(ui, spec, entrance, target=None):
    """Approach PL20203 from the open west side and read the row before touching the camera."""
    from tasks.explore.minigames.bowling_plan import remember_yaw
    from tasks.combat.enemy import enemy_bars
    from tasks.explore.minigames.bowling_brake import brake_point
    from tasks.explore.minigames.cage_route import _floor, _samples, _stable_position
    from tasks.explore.minigames.camps import _close_plate, _protected
    from tasks.explore.minigames.runner import OCR_MG_INTERACT

    signs = spec.objects_by_tag('npc')
    animals = spec.objects_by_tag('qb')
    if (spec.type != 19 or spec.plane != 101000 or len(signs) != 1 or signs[0].spawner != 6040898
            or entrance != spec.object_world_pos(signs[0]) or len(animals) != 1 or not ui._has_nav_context()):
        return False
    animal = spec.object_world_pos(animals[0])
    walk = ui.nav_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.tags is None or mesh.vertex_y is None:
        return False
    # 18:26:48 and 17:30:10: a stable transform row at x=393.23–393.27.
    # At (394.07, 289.72) six camera turns saw the back of the sign.
    stand = (393.23, 290.48)
    here = _stable_position(ui, spec.plane)
    if here is None or ui.is_mounted() or ui._mg_is_challenge_hud():
        return False
    if math.dist(here, stand) > .85:
        if math.dist(here, spec.pos[:2]) > 3.6:
            return False
        for goal, radius in (((394.1, 293.8), .85), (stand, .4)):
            if ui.nav_gate_at(spec.plane, here) or not ui.nav_flight_clear_of_gates(spec.plane, here, goal):
                return False
            line = walk.line(here, goal)
            if line.is_blocked or line.water or line.steep:
                return False
            for point in (here, *_samples(here, goal, .3)):
                y = _floor(mesh, point)
                if (y is None or abs(y - entrance[2]) > .6 or math.dist(point, entrance[:2]) < .65
                        or math.dist(point, animal[:2]) < 1.2):
                    return False
            requested = brake_point(ui, spec, walk, here, goal)
            if requested is None:
                return False
            logger.info(f'T19 pl={spec.id}: approach the launch side from {here} towards {requested}')
            # A walk timeout was followed by the exact row on W. Verify
            # the actual stop rather than authorizing a tap from the walk.
            ui._mg_move_to(spec.plane, (*requested, entrance[2]), threshold=radius, speed='walk',
                           allow_fly=False, timeout=14.)
            here = _stable_position(ui, spec.plane)
            # Always check the original western interaction radius, even
            # when the movement command ended earlier on the same line.
            if (here is None or ui.is_mounted() or ui._mg_is_challenge_hud()
                    or math.dist(here, goal) > radius + .45):
                return False

    def rows_here():
        return [r for r in OCR_MG_INTERACT.detect_and_ocr(ui.device.image)
                if 775 <= r.center[0] <= 915 and 300 <= r.center[1] <= 428] or None

    rows = rows_here() if target is not None else None
    if rows and _turn_keeping_prompt(ui, target, rows_here, rows) is None:
        return False
    previous = None
    for _ in ui.loop(skip_first=False, timeout=(5., 3)):
        if (not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui._mg_is_challenge_hud()
                or ui.is_field_combat() or ui.is_auto_fighting() or ui.is_combo() or ui.is_flying() or ui.is_mounted()
                or enemy_bars(ui.device.image) or _protected(ui) or _close_plate(ui.device.image)):
            return False
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (not fix.local or fix.plane != spec.plane or fix.position is None or fix.similarity < .68
                or fix.inlier < .42 or math.dist(fix.position, stand) > .85 or fix.position[0] >= entrance[0]
                or math.dist(fix.position, animal[:2]) < 1.2 or ui.nav_gate_at(spec.plane, fix.position)):
            return False
        y = _floor(mesh, fix.position)
        if y is None or abs(y - entrance[2]) > .6:
            return False
        rows = [r for r in OCR_MG_INTERACT.detect_and_ocr(ui.device.image)
                if 775 <= r.center[0] <= 915 and 300 <= r.center[1] <= 428]
        if not rows:
            previous = None
            continue
        if (len(rows) != 1 or rows[0].ocr_text.replace(' ', '') not in ('奇波变身', '滚地飞犰')
                or math.dist(rows[0].center, (825, 364)) > 12):
            return False
        row = rows[0]
        if (previous and math.dist(previous[0], fix.position) <= .25 and previous[1] == row.ocr_text
                and math.dist(previous[2], row.center) <= 6.):
            from tasks.explore.minigames.bowling_opening import remember_opening

            remember_opening(ui, spec, fix)
            remember_yaw(ui, fix)
            logger.info(f'T19 pl={spec.id}: verified transform on the west side at {fix.position}')
            ui.device.click(row.button)
            return True
        previous = fix.position, row.ocr_text, row.center
    return False


def _turn_keeping_prompt(ui, target, prompt, row):
    """
    Turn the view onto the first lane before the tap, the rear view keeps it. PL12036: rotating the camera
    concealed an already active transformation row, so turn back when the row is gone.

    Returns:
        The prompt row after the turn, None if it is gone even after turning back
    """
    if target is None:
        return row
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if not isinstance(fix.camera, (int, float)) or abs(angle_diff(target, fix.camera)) <= 2.5:
        return row
    before = fix.camera
    ui.camera_set(target, threshold=2.5, trials=6)
    row = prompt()
    if row is None:
        logger.info(f'T19: the transformation row is gone at the lane view, turning back to {before:.0f}°')
        ui.camera_set(before, threshold=5)
        row = prompt()
    return row


def _transform_before_turn(ui, spec, entrance, target=None):
    """PL12036: rotating the camera concealed an already active transformation row."""
    from tasks.explore.minigames.bowling_plan import remember_yaw
    from tasks.explore.minigames.runner import OCR_MG_INTERACT

    if game_lang() != 'cn' or getattr(ui.device.image, 'shape', None) != (720, 1280, 3):
        return None
    here = ui.minimap.position
    if here is None or math.dist(here, entrance[:2]) > 2.5:
        # PL20095: the row was already readable while still walking in,
        # more than 3m from the sign. Continue the ordinary approach.
        return None

    def prompt():
        rows = [r for r in OCR_MG_INTERACT.detect_and_ocr(ui.device.image)
                if 775 <= r.center[0] <= 915 and 352 <= r.center[1] <= 376]
        if len(rows) == 1 and rows[0].ocr_text.replace(' ', '') in ('奇波变身', '滚地飞犰'):
            return rows[0]
        return None

    first = prompt()
    if first is None:
        return None
    first = _turn_keeping_prompt(ui, target, prompt, first)
    if first is None:
        return None
    for _ in ui.loop(skip_first=False, timeout=(2.5, 2)):
        if not ui.is_in_main() or ui.is_field_combat() or ui.appear(POPUP_CONFIRM):
            return False
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (fix.position is None or not fix.local or fix.plane != spec.plane or fix.similarity < .68
                or fix.inlier < .42 or math.dist(fix.position, entrance[:2]) > 2.5):
            return False
        second = prompt()
        if second is None or first.ocr_text != second.ocr_text or math.dist(first.center, second.center) > 8:
            return False
        if spec.id == 20009:
            from tasks.explore.minigames.bowling_opening import remember_opening

            remember_opening(ui, spec, fix)
        logger.info(f'T19 pl={spec.id}: confirmed transformation before turning the camera')
        remember_yaw(ui, fix)
        ui.device.click(second.button)
        return True
    return False


def _enter(ui, spec, entrance, heading, target=None):
    """
    Args:
        heading (float): World bearing of the first lane
        target (float): Minimap cone reading for the first planned roll, None without a plan
    """
    from tasks.explore.minigames.bowling_plan import remember_yaw

    if spec.id == 20203 and game_lang() == 'cn':
        return _pasture_entry(ui, spec, entrance, target)
    # PL20009: 1.0 m behind the sign gave no prompt. PL12036 showed the
    # transformation on the launch side at 0.43 and 0.71 m, not behind it at 0.84 m.
    for goal, radius in ((entrance, .62), (_launch_side(spec, entrance), .40)):
        if goal is None or not ui.is_in_main() or ui.is_field_combat() or ui.appear(POPUP_CONFIRM):
            return False
        ready = _transform_before_turn(ui, spec, entrance, target)
        if ready is not None:
            return ready
        arrived = ui._mg_move_to(spec.plane, goal, threshold=radius, speed='walk', allow_fly=False, timeout=12.)
        if not ui.is_in_main() or ui.is_field_combat() or ui.appear(POPUP_CONFIRM):
            return False
        detour = ()
        if not arrived:
            fix = ui.minimap.update(ui.device.image, rotation=False)
            if (fix.position is None or not fix.local or fix.similarity < .68 or fix.inlier < .42
                    or math.dist(fix.position, entrance[:2]) > 2.5):
                continue
            if goal == entrance:
                detour = _around_sign(spec, entrance, fix)
        ready = _transform_before_turn(ui, spec, entrance, target)
        if ready is not None:
            return ready
        if goal != entrance:
            ui._mg_face_nearby(entrance)
        # The rear view keeps the yaw remembered below; the planned rolls turn from it. 20202 (12-15 17:54): turning
        # to the lane before any row was seen hid the sign at 1.6 m and the entry failed twice; the old heading turn
        # had found the row on 12-14 07:31.
        ui.camera_set(heading, threshold=8)
        if not ui.is_in_main() or ui.is_field_combat() or ui.appear(POPUP_CONFIRM):
            return False
        fix = ui.minimap.update(ui.device.image, rotation=False)
        remember_yaw(ui, fix)
        triggers = ('奇波变身', '滚地飞犰')
        trigger = ui._mg_trigger_prompt(spec, keywords=triggers, wait_s=3.)
        if trigger is None and target is not None and fix.position is not None:
            # PL12036: a view away from the sign can hide the row. Face the sign, the rear view turns later.
            from tasks.explore.minigames.bowling_plan import cone_target

            logger.info(f'T19 pl={spec.id}: no transformation row at the lane view, facing the sign')
            ui.camera_set(cone_target(bearing(fix.position, entrance)), threshold=8)
            remember_yaw(ui, ui.minimap.update(ui.device.image, rotation=False))
            trigger = ui._mg_trigger_prompt(spec, keywords=triggers, wait_s=3.)
        if trigger is not None:
            return any(trigger in variants(word) for word in triggers)
        for pos in detour:
            if not ui.is_in_main() or ui.is_field_combat() or ui.appear(POPUP_CONFIRM):
                return False
            # 20009 07:23: the detour stopped 0.85 m short and ended the challenge. Try the launch side next.
            if not ui._mg_move_to(spec.plane, pos, threshold=.45, speed='walk', allow_fly=False, timeout=6.):
                break
    return False


def _real_minimap(ui):
    from tasks.map.minimap.minimap import MinimapTracker

    return isinstance(getattr(ui, 'minimap', None), MinimapTracker)


def play_bowling(ui, spec):
    from tasks.explore.minigames.bowling_plan import cone_target, spec_plan

    vars(ui).pop('_bowling_opening', None)
    ui._bowling_yaw = None
    lanes = bowling_lanes(spec)
    plan = spec_plan(spec)
    entrances = spec.objects_by_tag('npc')
    if not lanes or len(entrances) != 1 or not spec.target_3star_score:
        return SKIP
    entrance = spec.object_world_pos(entrances[0])
    ui._mg_dismount()
    # Diagnostic: 雾叶密林 counted only one of 12035 / 12036 after full rounds of both; the tent tick tells which
    ticked = spec.id in (12035, 12036) and _real_minimap(ui)
    if ticked:
        from tasks.explore.minigames.marker import log_marker_tick

        log_marker_tick(ui, spec, 'before', back=True)
    guarded = spec.id == 20009 and game_lang() == 'cn'
    if guarded:
        from tasks.explore.minigames.bowling_exit import clear_20009_round

        clear_20009_round(ui)
    try:
        target = cone_target(plan[0][0]) if plan else None
        if not _enter(ui, spec, entrance, lanes[0][0], target):
            return FAILED
        ui._mg_settle(1.5)
        ui._mg_dismiss_intro()
        result = _play_turns(ui, spec, lanes, plan)
        if result == FAILED and not ui.is_in_main():
            _leave_bowling(ui, spec)
        if ticked and ui.is_in_main():
            log_marker_tick(ui, spec, 'after')
        return result
    finally:
        vars(ui).pop('_bowling_opening', None)
        if guarded:
            clear_20009_round(ui)
            if not ui.is_in_main():
                # The generic blank tap and BACK closed the validated
                # abandon page and trapped navigation inside PL20009.
                ui._mg_exit_unresolved = True
                logger.warning('T19 pl=20009: bowling exit unconfirmed, stopping this sweep')


def _planned_turns(ui, spec, total, plan):
    """Roll along the planned lanes from the yaw kept since the transformation, no barrel needs to be seen."""
    from tasks.explore.minigames.bowling_plan import aim_planned, charged_roll

    yaw = ui._bowling_yaw
    reference = None
    knocked = 0
    from tasks.explore.minigames.bowling_plan import PROBE_ARROWS, arrow_lane

    # Three rolls are always taken: the challenge only ends after the last one
    rolls = (plan * 3)[:3]
    from tasks.explore.minigames.bowling_plan import CHARGE_BY_BOARD, FIRST_LANE

    charge = CHARGE_BY_BOARD.get(spec.id)

    from tasks.explore.minigames.bowling_plan import SAME_LANE

    if spec.id in FIRST_LANE:
        logger.info(f'T19 pl={spec.id}: roll 1 along {FIRST_LANE[spec.id]:.1f}°, a lane that stayed in the area')
        rolls[0] = (FIRST_LANE[spec.id], 0, 0., rolls[0][3])
    if spec.id in SAME_LANE:
        rolls = [rolls[0]] * 3
    probe = arrow_lane(spec, rolls[0][0]) if PROBE_ARROWS.get(spec.id) else None
    if probe is not None:
        logger.info(f'T19 pl={spec.id}: roll 1 probes the arrow at {probe:.1f}° (planned {rolls[0][0]:.1f}°)')
        rolls[0] = (probe, 0, 0., rolls[0][3])
    for turn, (lane, hits, _, far) in enumerate(rolls):
        aim = aim_planned(ui, yaw, lane, total, 3 - turn, knocked, reference, spec)
        if aim is None:
            logger.warning(f'T19 pl={spec.id}: no settled rear view for roll {turn + 1}')
            if ui.is_in_main():
                return finish_bowling(ui, spec, total, knocked)
            # 雾叶密林 went 62 -> 63/67 after the 10:28 round of 12036, the only round that played all three rolls
            # (0/10). Rounds left after one roll never counted. Roll from the current view instead of abandoning.
            if not (ui.appear(MG_BOWLING_ROLL) and ui._mg_is_challenge_hud()):
                return FAILED
            logger.info(f'T19 pl={spec.id}: roll {turn + 1} from the current view to finish the round')
            charged_roll(ui, charge=charge)
            ui.device.stuck_record_clear()
            yaw, reference = lane, None
            if turn < 2:
                ui._mg_settle(3.0)
            continue
        knocked, yaw, reference = aim
        if knocked == total:
            break
        logger.info(f'T19 pl={spec.id}: {knocked}/{total}, roll {turn + 1} along {lane:.1f}° for {hits} barrels')
        # The release power follows the charge: fixed 1.1-1.6 s holds left 12036 short of its uphill pen
        charged_roll(ui, charge=charge)
        ui.device.stuck_record_clear()
        if turn < 2:
            ui._mg_settle(3.0)
    return finish_bowling(ui, spec, total, knocked)


def _play_turns(ui, spec, lanes, plan=()):
    total = len(_barrels(spec))
    if not total or not lanes:
        return FAILED
    if wait_for_roll(ui, total, 3) != (0, 3):
        return FAILED
    if spec.id == 20009 and game_lang() == 'cn':
        from tasks.explore.minigames.bowling_exit import mark_20009_round

        mark_20009_round(ui, spec)
    ui.device.stuck_record_clear()
    # Both counters and the launch control are visible during the opening countdown.
    ui._mg_settle(3.2)
    if plan and getattr(ui, '_bowling_yaw', None) is not None:
        return _planned_turns(ui, spec, total, plan)
    knocked = 0
    bank = None
    if spec.id == 20095 and game_lang() == 'cn':
        from tasks.explore.minigames.bowling_bank import BankAim

        bank = BankAim(spec)
    if spec.id == 12035 and game_lang() == 'cn':
        from tasks.explore.minigames.bowling_side import FanAim

        bank = FanAim(spec)
    for turn in range(3):
        aim = bank.aim(ui, 3 - turn, knocked) if bank else aim_roll(ui, total, 3 - turn, knocked, board=spec.id)
        if aim is None:
            logger.warning(f'T19 pl={spec.id}: no stable aligned lane for roll {turn + 1}')
            if ui.is_in_main():
                return finish_bowling(ui, spec, total, knocked)
            return FAILED
        knocked, x, size = aim
        if knocked == total:
            break
        # A bank shot travels farther than the direct line to the last row.
        hold_ms = 1650 if bank else _roll_hold(spec, lanes, size)
        lane = 'side rail' if bank else f'barrel x={x}'
        logger.info(f'T19 pl={spec.id}: {knocked}/{total}, roll {turn + 1}, {lane}, {hold_ms}ms')
        touch = ui.device.touch
        touch.down(1156, 610).commit().wait(hold_ms).up().commit().send()
        # A raw touch does not notify the normal button-click watchdog.
        ui.device.stuck_record_clear()
        if turn < 2:
            # The reset camera can point at the wall after the roll, then move
            # through an overhead replay. Reacquire from the active view only.
            ui._mg_settle(3.0)
    return finish_bowling(ui, spec, total, knocked)
