"""T23 守护稻草人. The scarecrow must survive the waves until the timer runs out.

Game data, the same on all ten CN fields (20351-20356, 20393-20396): GuardTime 90 s, SpawnIntervals 10 s and four
MonsterGroupIndexes, each a world_enemy_group 23110 trio (two 柔风鹰 310031 and a 风剪鹰 elite 310032, groupType 0)
16-19 m around the post.

How the round is decided (client 3325092, blueprint ast_level_puzzle_guard_scarecrow_main, AI trees
bevtree_puzzle_time_limit_guard_monster and ast_behavior_enemy_02):
- TimeLimitGuardMainNode wins at GuardTime, or at once when every attacker is dead (autoSuccessAfterKillAllEnemy);
  it fails when the guarded unit's HP ratio reaches FailHpRatio 0.
- The guarded unit is the ally group 23108 (enemy 311000) at the post: Lv.40 at world difficulty 2 (the lowest of
  map 101), HP template 0.5x, about 1.6k HP. A 柔风鹰 (Lv.51, ATK about 544) ends it in a few hits. Killing all
  twelve birds (about 150k HP) is out of reach, surviving the 90 s is the way.
- A spawned bird walks toward the guard at its world run speed (2 m/s) and enters battle. Its battle target comes
  from EnemyTargetSelector (CD 5 s, onDamagedByNotCurTarget): a bird picks its target again when anything other
  than its target damages it. 12 lost defences at the post (12-13..12-16) show exactly that: the elite the
  character hit chased the character, the two 柔风鹰 nobody hit kept hitting the post.

Decision ('tag'): meet the first trio on its way in and every later one at its spawn, and hit each bird there so it
turns on the character; fight on, away from the post, and lead the birds along the outside to the next spawn.
Lock-on is tapped again every LOCK_CYCLE s so the hits spread over the trio instead of staying on the elite. When
the post loses HP anyway (a bird went back to it), fight at the post until it stops.
"""
import math
import re
import time

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.explore.asset import MG_SUBMAP_CHALLENGE_CHECK, MG_SUBMAP_RESTART
from module.base.lang import game_lang
from module.device.control import TouchBuilder
from module.ocr.ocr import Ocr
from tasks.combat.boss_catch import boss_active_layer_ratio, boss_hp_ratio
from tasks.combat.enemy import EnemyBar, enemy_bars
from tasks.combat.field import FIELD_RETREAT_HP
from tasks.explore.minigames.camps import _position
from tasks.explore.minigames.rewards import open_reward
from tasks.map.control.joystick import CONTACT_JOYSTICK, JOYSTICK_CENTER, RADIUS_RUN, angle_to_point
from tasks.map.control.waypoint import GotoController, MotionModel
from tasks.map.resource.resource import angle_diff, bearing
from tasks.map.world.world import DONE, FAILED, SKIP

# world_enemy_group 23110, the hostile trio of every wave: enemyList 310032|310031|310031 (CN tables)
ATTACKER_GROUP = 23110
ATTACKER_ENEMIES = (310031, 310032)
# Beyond this the character is walked back by the navigator instead of a joystick pulse
FAR_RETURN = 19.
# Seconds between clock reads once the defence runs
CLOCK_INTERVAL = 2.
# Seconds without a bar or a combo before the view turns to the lane of the current wave
QUIET_TURN = 2.5

# How each field is defended, flipped per challenge by the coordinator for live comparison:
# - 'tag' (default): meet each trio TAG_DISTANCE out on its lane, fight there within TAG_RADIUS (see the module doc).
# - 'hold': stay within HOLD_RADIUS of the post. Five strategies of that kind lost at the same rate (12-13..12-16):
#   the birds nobody hit never left the post.
GUARD_MODE = {}
# Not started for a player since 12-22: no round was ever won, the best one lasted 52 of its 87 s (20396, 12-21), and a
# lost one gives nothing. A wave script sets it to try a new defence; True for everyone after the first live win.
# Whether what stands there may be struck at all is another question, asked with minigame_attacks().
PLAYED = False
# 20396 18:56 (frames 01:17:27-01:15:64): standing at the post the character was idle for 3 s, COMBO frozen at 22,
# while the Lv.53 elite and a 柔风鹰 hovered 8-10 m away and the post kept losing HP. The fliers hit the post from
# range: the character must go to them. Fight anywhere within 14 m with lock-on, return only past 18 m.
HOLD_RADIUS = 14.
HOLD_LIMIT = 18.
# Birds walk 2 m/s (world_obj_property 2020 runSpeed) from 17-19 m: about 4 s after their spawn they pass 9 m out.
# The first loss of every recorded defence came 8-13 s after the timer started, as a trio spawned at 0 s would.
# The first trio is met TAG_DISTANCE out on its way in; the later ones OUT_DISTANCE out, at their spawn.
# 12-16 22:54-22:58 (9 m on every lane, 20396 20356 20395): 20395 met trio 1 and lost 7% in the first 20 s while the
# character fought 9-11 m out on lanes 1-2 with 1-2 bars in view; then, during the 5 s run to lane 3, the post went
# 90 -> 41%. Birds left behind go back to the post: lead them along the outside instead of crossing back.
TAG_DISTANCE = 9.
OUT_DISTANCE = 15.
TAG_RADIUS = 5.
# Leave for the next lane this long before its trio spawns. 12-19 06:01 (lead 4 s): 20396 left lane 1 at 6.6 s,
# before trio 1 got there, and the post took the usual 18% at 11 s. The trio of a lane is fought until 1 s before
# the next spawn; the next trio walks 2 m/s, the 15 m point is still ahead of it 2-3 s after its spawn.
TAG_LEAD = 1.
# The post losing more than TAG_DROP %/s over FALLBACK_WINDOW s: a bird is back on it, fight there for POST_STAY s
TAG_DROP = 1.5
FALLBACK_WINDOW = 3.
POST_STAY = 6.
POST_RADIUS = 6.
# Entry: closer than ON_TOP the character stands on a flat (damaged) post (20395: 0.29-0.45 m), step off to
# STEP_OFF. 20396 14:15 at 0.87 m only had its back to a standing post: a step toward it was enough.
ON_TOP = .6
STEP_OFF = 1.8
# Birds on screen for the ultimate and the kibo burst
BURST_BARS = 2
# Seconds between lock-on taps, so the hits move from bird to bird
LOCK_CYCLE = 2.5
# Seconds a plate at the post is read before it is left, and seconds without it that count as gone
PLATE_WAIT = 9.
PLATE_GONE = 1.5
# Px beside an unread plate that no strike goes to (a lunge and its area), and px per degree at the screen centre
STRIKE_CONE = 220.
PX_PER_DEGREE = 18.
OCR_GUARD_TIMER = Ocr((548, 12, 716, 50), name='OCR_T23_TIMER')
OCR_GUARD_HP = Ocr((59, 270, 111, 292), name='OCR_T23_HP')


def _edge_bars(image, mask):
    """PL20396: a Lv.51 attacker crossed the left HUD below the minimap.

    The regular field reader masks that entire rectangle. Only accept a thin
    framed gradient, with its own bright level text above the left half.
    """
    strip = cv2.morphologyEx(mask[85:325, :350], cv2.MORPH_OPEN, np.ones((1, 24), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(strip)
    for x, y, w, h, area in stats[1:].tolist():
        y += 85
        if not (2 <= h <= 10 and 24 <= w <= 245 and area >= .85 * w * h):
            continue
        if y <= 190 and x < 180:  # Never read inside the map disc.
            continue
        fill = image[y:y+h, x:x+w]
        # 09:46:58: the last 30 pixels of red were still visible behind
        # the objective. Its full secondary gauge was white for two frames.
        # Recognise that pair before moving the camera away from a near kill.
        if w < 40:
            if y < 205 or y + h + 10 >= len(image) or x < 160:
                continue
            band = image[y+h-1:y+h+10, x:x+72].min(axis=2)
            light = band.mean(axis=1)
            peak = int(light.argmax())
            if (2 <= peak <= 7 and light[peak] >= 210 and (band[peak] > 170).mean() > .83
                    and light[peak] - max(light[peak-2:peak].min(), light[peak+1:peak+3].min()) >= 60.):
                yield EnemyBar(x, y, w, h)
            continue
        if fill[0, :, 1].mean() - fill[-1, :, 1].mean() < 32:
            continue
        above = image[y-3:y-1, x:x+w, 0].mean()
        below = image[y+h+1:y+h+3, x:x+w, 0].mean()
        if fill[..., 0].mean() - max(above, below) < 40:
            continue
        text = image[y-max(22, h*5):y-3, x:x+w//2].min(axis=2)
        if (text > 175).sum() >= 10:
            yield EnemyBar(x, y, w, h)


def _right_bars(image, mask):
    """PL20396: the right flank crosses the portrait mask as the birds approach."""
    strip = cv2.morphologyEx(mask[100:318, 785:1120], cv2.MORPH_OPEN, np.ones((1, 35), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(strip)
    for x, y, w, h, area in stats[1:].tolist():
        x, y = x + 785, y + 100
        if not (800 <= x <= 1040 and 3 <= h <= 14 and 40 <= w <= 240 and area >= .88 * w * h):
            continue
        fill = image[y:y+h, x:x+w]
        # A red effect is not the vertical gradient of a framed health bar.
        border = max(image[y-3:y-1, x:x+w, 0].mean(), image[y+h+1:y+h+3, x:x+w, 0].mean())
        if (fill[..., 0].mean() - border < 60 or fill[0, :, 1].mean() - fill[-1, :, 1].mean() < 55
                or fill[..., 0].mean() < 170):
            continue
        # In the recorded wave the orange element disc spans 7..38 px, with
        # its own pale glyph and a separate white Lv.51 label to the right.
        size = max(20, h * 5)
        above = image[y-size:y-2, x:x+min(w, 3 * size)]
        warm = cv2.inRange(cv2.cvtColor(above, cv2.COLOR_RGB2HSV), (7, 78, 129), (25, 255, 255))
        icon = warm[:, :int(.75 * size)]
        _, _, parts, _ = cv2.connectedComponentsWithStats(icon)
        if not any(px <= 3 and .28 * size <= a <= .72 * size and .25 * size <= b <= .8 * size
                   and .60 <= a / b <= 1.4 and count >= .4 * a * b for px, _, a, b, count in parts[1:].tolist()):
            continue
        light = above.min(axis=2)
        split = int(.75 * size)
        # The distant Lv.51 behind the wheat (10:42:04) has nine light
        # pixels on a dark background. A bright sky alone is not a label.
        label = light[:, split:]
        if (light[:, :split] > 175).sum() >= 8 and (label > 155).sum() >= 8 and (label < 140).mean() > .65:
            yield EnemyBar(x, y, w, h)


def _wave_bars(image):
    """The airborne elite has a white secondary gauge even when the timer hides its level."""
    bars = enemy_bars(image)
    if bars:
        return bars
    top = image[:330]
    r, g, b = cv2.split(top)
    mask = ((r > 130) & (cv2.subtract(r, g) > 51) & (cv2.subtract(r, b) > 32)).astype(np.uint8)
    bars.extend(_edge_bars(top, mask))
    bars.extend(_right_bars(top, mask))
    mask[:65, 472:802] = 0  # Orange timer. PL20396's red gauge starts at y=65.
    mask[:205, :240] = mask[205:, :330] = mask[160:, 1080:] = 0
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((1, 27), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    for x, y, w, h, area in stats[1:].tolist():
        if y < 10 or y + h + 10 >= 330 or not (2 <= h <= 10 and w >= max(30, 8 * h) and area >= .75 * w * h):
            continue
        fill = top[y:y+h, x:x+w]
        if fill[..., 0].max(axis=0).mean() < 165:
            continue
        # A nearby regular enemy's red bar can be 10 px tall, with the Lv. text
        # above it and a pronounced light-to-dark vertical gradient in the fill.
        if 9 <= h <= 10 and w >= 80 and area >= .9 * w * h:
            text = top[max(0, y-38):y-4, x:x+w//2]
            gradient = fill[:2, :, 1].mean() - fill[-2:, :, 1].mean()
            if gradient > 55 and (text.min(axis=2) > 210).sum() >= 32:
                bars.append(EnemyBar(x, y, w, h))
                continue
        # A streak from a skill lacks the narrow white gauge between darker rows.
        band = top[y+h-1:y+h+10, x:x+w].min(axis=2)
        light = band.mean(axis=1)
        peak = int(light.argmax())
        if not 2 <= peak <= 7 or light[peak] < 147 or (band[peak] > 145).mean() < .58:
            continue
        if light[peak] - max(light[peak-2:peak].min(), light[peak+1:peak+3].min()) >= 45:
            bars.append(EnemyBar(x, y, w, h))
    # The sides overlap the central search. PL20396 returned one bar twice
    # at (252,176) and (253,176), incorrectly suggesting a group to the controller.
    distinct = []
    for bar in sorted(bars, key=lambda b: -b.w):
        if not any(abs(b.y - bar.y) <= 2 and abs(b.x - bar.x) <= 3 for b in distinct):
            distinct.append(bar)
    return distinct


def _lane_view(anchor, spawns, elapsed, interval):
    """The view from the post toward the spawn of the latest wave."""
    wave = max(0, min(len(spawns) - 1, int(elapsed // interval)))
    return bearing(anchor, spawns[wave])


def _view_turn(camera, view):
    """A partial turn: the cone reading after a drag is only approximate."""
    delta = angle_diff(view, camera)
    if abs(delta) < 35.:
        return None
    return max(-72., min(72., delta * .62))


def _plate_level(image, plate):
    """
    A kibo plate has a white Lv.NN left of its card icon. 20355 07:12: a 0.71 icon match on a far hillside
    had none (0 white pixels) and skipped the challenge; real plates had 9-23, on sky, wheat and at night.
    """
    icon = getattr(plate, 'icon', None)
    if not isinstance(image, np.ndarray) or image.shape != (720, 1280, 3) or icon is None:
        return True
    x, y = icon
    level = image[max(0, y - 9):y + 9, max(0, x - 60):max(0, x - 10)]
    return level.size == 0 or int((level.min(axis=2) > 175).sum()) >= 6


def _plates(ui, spec):
    """Every wild plate in view: the ordinary ones, the ones too near for the template, the pale ones over wheat."""
    from tasks.explore.minigames.camps import close_ring_at
    from tasks.explore.minigames.plate_identity import RING_PX, ClosePlate
    from tasks.explore.minigames.scarecrow_plate import meadow_plates, wheat_plates

    image = ui.device.image
    plates = [p for p in ui.field_kibo_plates() if _plate_level(image, p)]
    faint = {20354: wheat_plates, 20393: meadow_plates}.get(spec.id)
    if faint is not None and isinstance(image, np.ndarray):
        plates += [p for p in faint(image) if all(math.dist(p.icon, q.icon) > 8 for q in plates)]
    ring = close_ring_at(image)
    if ring is not None and all(math.dist(ring[:2], p.icon) > ring[2] for p in plates):
        plates.append(ClosePlate(ring[:2], 1., max(1., ring[2] / RING_PX)))
    return plates


def _plates_known(ui, spec, reader):
    """
    Before the start every plate has to be read as an ordinary kibo (coordinator, 12-22). One that is not yet: look
    on for PLATE_WAIT s, from two more camera angles, while it wanders on or its name comes clear of the wheat.

    Returns:
        bool: False to leave the post, the reason is logged
    """
    from tasks.explore.minigames.plate_identity import SPECIAL, UNKNOWN

    start = time.monotonic()
    unsure = None
    turns = [(3., 20.), (6., -40.)]
    kinds = []
    for _ in ui.loop(skip_first=False, timeout=Timer(PLATE_WAIT + 3., count=4)):
        now = time.monotonic()
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.field_special_kibo() is not None:
            logger.warning(f'T23 pl={spec.id}: a special kibo or a dialog while reading the plates, leaving')
            return False
        kinds = reader.look(_plates(ui, spec), now)
        if any(kind == SPECIAL for _, kind in kinds):
            logger.warning(f'T23 pl={spec.id}: the plate of a special kibo at the post, leaving')
            return False
        if any(kind == UNKNOWN for _, kind in kinds):
            unsure = now
        elif unsure is None or now - unsure >= PLATE_GONE:
            return True
        if now - start >= PLATE_WAIT:
            break
        if turns and now - start >= turns[0][0]:
            ui.joystick.camera_turn(turns.pop(0)[1])
    logger.warning(f'T23 pl={spec.id}: a plate at the post could not be identified in {PLATE_WAIT:.0f}s '
                   f'{[p for p, kind in kinds if kind == UNKNOWN]}, leaving it for the next visit')
    return False


def _hold_strike(ui, kinds, bars):
    """
    No strike in the direction of a plate nobody could read.

    Returns:
        float | None: Degrees to turn towards an attacker clear of it (0 without one) while the strike is held,
            None to strike
    """
    from tasks.explore.minigames.plate_identity import ATTACKER, UNKNOWN

    unknown = [p.body[0] for p, kind in kinds if kind == UNKNOWN]
    if not unknown:
        return None
    known = [bar.center[0] for bar in sorted(bars, key=lambda b: -b.w)]
    known += [p.body[0] for p, kind in kinds if kind == ATTACKER]
    if known and all(abs(known[0] - x) >= STRIKE_CONE for x in unknown):
        return None
    clear = [x for x in known if all(abs(x - u) >= STRIKE_CONE for u in unknown)]
    if not clear:
        return 0.
    return max(-40., min(40., (min(clear, key=lambda x: abs(x - 640)) - 640) / PX_PER_DEGREE))


def _return_step(ui, fix, anchor, distance):
    """Run only toward the protected point, with the release queued before the next screenshot."""
    heading = bearing(fix.position, anchor) - (fix.camera + GotoController.CONE_OFFSET)
    # PL20396: a .2 s joystick.hold waited for the next cloud frame before
    # release. Three corrections took six seconds. Account for residual motion
    # and keep 1.5 m clear of the solid centre, even on a longer displacement.
    seconds = (distance - 1.5 - MotionModel.COAST_RUN) / MotionModel.RUN_SPEED
    duration = max(160, min(650, round(seconds * 1000)))
    touch = TouchBuilder(ui.device, contact=CONTACT_JOYSTICK)
    touch.down(*JOYSTICK_CENTER).commit().wait(30)
    for scale in (.35, .7, 1.):
        touch.move(*angle_to_point(heading, scale * RADIUS_RUN)).commit().wait(15)
    touch.wait(duration).up().commit().send()
    ui.device.stuck_record_clear()
    logger.info(f'T23: back to guard from {distance:.1f}m, {duration}ms at {heading % 360:.0f}°')


def _reading(ui):
    """
    Returns:
        tuple[float, int] | None: Seconds left (MM:SS:hundredths) and the scarecrow's HP percent.
            PL20396 froze at 00:53:04 after the scarecrow's HP disappeared.
    """
    timer = OCR_GUARD_TIMER.ocr_single_line(ui.device.image).replace(' ', '')
    if not re.fullmatch(r'(?:00:[0-5]\d|01:[0-2]\d):\d{2}', timer) or timer == '00:00:00':
        return None
    hp = OCR_GUARD_HP.ocr_single_line(ui.device.image).replace(' ', '')
    if not re.fullmatch(r'(?:[1-9]\d?|100)%', hp):
        return None
    minutes, seconds, hundredths = map(int, timer.split(':'))
    return minutes * 60 + seconds + hundredths / 100, int(hp[:-1])


def _remaining(ui):
    reading = _reading(ui)
    return None if reading is None else reading[0]


def _active(ui):
    if ui.appear(MG_SUBMAP_CHALLENGE_CHECK, similarity=.75) or ui.appear(MG_SUBMAP_RESTART, similarity=.78):
        return True
    # PL20351: on yellow wheat the objective header scored .746 and there was no restart
    # row. The timer appears before the objective, so require both live numbers as well.
    return ui.appear(MG_SUBMAP_CHALLENGE_CHECK, similarity=.68) and _remaining(ui) is not None


def _face_post(ui, dummy, duration):
    """A short step toward the post, whatever the arrow reading says about the facing."""
    from tasks.map.control.joystick import walk_pulse

    fix = ui.minimap.update(ui.device.image, rotation=False)
    if fix.position is None or fix.camera is None or fix.similarity < .68 or fix.inlier < .42:
        return
    heading = bearing(fix.position, dummy) - (fix.camera + GotoController.CONE_OFFSET)
    logger.info(f'T23: facing the post from {math.dist(fix.position, dummy[:2]):.2f}m, {duration}ms')
    walk_pulse(ui.device, heading, duration)
    ui._mg_settle(.5)


def _start(ui, spec, dummy, reader=None):
    from tasks.explore.minigames.plate_identity import SPECIAL, UNKNOWN, PlateReader, enemy_names
    from tasks.explore.minigames.runner import find_safe_interact_row

    reader = reader or PlateReader(ui, spec, enemy_names(ATTACKER_ENEMIES))
    ui._mg_dismount()
    # PL20396: running to the solid centre from 2.02m left the
    # character on the far side facing 124° instead of 60°. A readable
    # prompt was seen at 1.34m on the north side. Slow the last step
    # without moving through a prompt that is already in reach.
    here = getattr(ui.minimap, 'position', None)
    near = here is not None and 1.65 < math.dist(here, dummy[:2]) <= 3.5
    if not ui._mg_move_to(spec.plane, dummy, threshold=1.6 if near else 2., allow_fly=False,
                          speed='walk' if near else 'run', timeout=10.):
        return FAILED
    # PL20396: the first four frames already offered 调查 at 1.35 m.
    # Turning the character first put the dummy behind it and lost the row.
    faced = False
    stepped = 0
    empty = 0
    previous = None
    actions = ('修复', '修复稻草人', '守护稻草人', '调查', '坚守之志', '开始挑战')
    # 20351 12:05: no scarecrow and a 宝箱 row with the chest marker 3 m away, on every read. The defence is
    # over and its chest is out: claim it instead of waiting for an investigation that no longer exists.
    chest = actions + ('宝箱',)
    for _ in ui.loop(skip_first=False, timeout=Timer(12., count=6)):
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM):
            return FAILED
        if ui.field_special_kibo() is not None:
            logger.warning(f'T23 pl={spec.id}: special kibo near the post, leaving')
            return SKIP
        here = _position(ui)
        if here is None or math.dist(here, dummy[:2]) > 3.:
            previous = None
            empty = 0
            continue
        if _active(ui):
            return 'active'
        if ui.is_field_combat() or ui.is_auto_fighting() or ui.is_combo() or enemy_bars(ui.device.image):
            return FAILED
        kinds = reader.look(_plates(ui, spec), time.monotonic())
        if any(kind in (SPECIAL, UNKNOWN) for _, kind in kinds):
            if not _plates_known(ui, spec, reader):
                return SKIP
            previous = None
            continue
        row = find_safe_interact_row(ui.device.image, keywords=chest)
        name = row[0] if row and (row[0] in actions or row[0] == '宝箱') else None
        if name and previous == name:
            if name == '宝箱':
                logger.info(f'T23 pl={spec.id}: the defence chest is out, no scarecrow to investigate')
                return 'chest'
            logger.info(f'T23 pl={spec.id}: {name}')
            ui.device.click(row[1])
            return 'triggered'
        empty = empty + 1 if not row else 0
        if empty == 2 and not faced:
            if spec.id == 20396 and game_lang() == 'cn':
                from tasks.explore.minigames.scarecrow_entry import face_and_verify

                result = face_and_verify(ui, spec, dummy, here)
                if result == 'triggered' or ui.field_special_kibo() is not None:
                    return result or SKIP
                if result is not None:
                    # 20396 12:06: the strict northwest check refused at 1.6 m (wild birds perched on the post) and
                    # ended the challenge. Fall back to the ordinary turn and step-in instead.
                    logger.info(f'T23 pl={spec.id}: northwest entry check {result}, facing the post instead')
            ui._mg_face_nearby(dummy)
            faced = True
        elif empty >= 5 and faced and stepped < 2:
            if not stepped and math.dist(here, dummy[:2]) < ON_TOP:
                # 20395 12-19 06:04: a post lost before lies flat on the ground (the damaged scarecrow) and the
                # character stood on it at 0.29-0.45 m: no row on any read, every step-in kept it on top. Step off
                # to the side it came from and face the post from there.
                away = here if math.dist(here, dummy[:2]) > .05 else (dummy[0], dummy[1] - 1.)
                k = STEP_OFF / max(math.dist(away, dummy[:2]), .05)
                point = (dummy[0] + (away[0] - dummy[0]) * k, dummy[1] + (away[1] - dummy[1]) * k, dummy[2])
                logger.info(f'T23 pl={spec.id}: no row on top of the post ({math.dist(here, dummy[:2]):.2f}m), '
                            f'stepping off to {STEP_OFF:.1f}m')
                ui._mg_move_to(spec.plane, point, threshold=.5, allow_fly=False, speed='walk', timeout=4.)
                ui._mg_face_nearby(dummy)
                stepped += 1
                empty = 0
                previous = name
                continue
            if not stepped:
                # 20351 10:25: 1.41 m from the post, facing away after the turn, no row on 10 frames. Step in.
                logger.info(f'T23 pl={spec.id}: no row at {math.dist(here, dummy[:2]):.2f}m after facing, stepping in')
                ui._mg_move_to(spec.plane, dummy, threshold=1., allow_fly=False, speed='walk', timeout=4.)
            # 20396 14:15: 0.87 m from the post with the character's back to it on 14 reads. The ordinary turn
            # skips under 0.9 m when the arrow reading says the character already faces the post. Always push
            # a short step toward the post here, the solid post stops it and the character turns to face it.
            _face_post(ui, dummy, 90 if not stepped else 160)
            stepped += 1
            empty = 0
        previous = name
    # 12-21 20:33:55 20395: 0.89 m from the post and facing it, still no row. Go round the post for it.
    from tasks.explore.minigames.prompt import open_prompt

    def guard():
        kinds = reader.look(_plates(ui, spec), time.monotonic())
        return not any(k in (SPECIAL, UNKNOWN) for _, k in kinds) or _plates_known(ui, spec, reader)

    if open_prompt(ui, spec, dummy, actions, guard=guard):
        return 'triggered'
    logger.warning(f'T23 pl={spec.id}: no investigation row at the post')
    return FAILED



def _steady(previous, now, fix):
    """Two close looks without a dash in between: a return heading read from them is trustworthy."""
    # 20:35:08: four returns issued while a skill still carried the character went from 7.4 to 21.9 m.
    return (previous is not None and .1 <= now - previous[0] <= 1.5 and math.dist(previous[1], fix.position) <= .6
            and abs(angle_diff(fix.camera, previous[2])) <= 10.)


class GuardPlan:
    """Where to fight at each moment of the defence, and the scarecrow's HP per wave for the comparison."""

    def __init__(self, spec_id, mode, anchor, spawns, interval):
        self.spec_id = spec_id
        self.mode = mode if mode in ('hold', 'tag') else 'tag'
        self.anchor = anchor
        self.spawns = spawns
        # The meeting point of each trio, TAG_DISTANCE out on the line from the post to its spawn
        self.points = []
        for index, spawn in enumerate(spawns):
            length = math.dist(spawn[:2], anchor[:2]) or 1.
            k = min(1., (TAG_DISTANCE if index == 0 else OUT_DISTANCE) / length)
            self.points.append(tuple(a + (b - a) * k for a, b in zip(anchor, spawn)))
        self.interval = interval
        self.samples = []
        self.waves = []
        # Elapsed time until which the post itself is defended after a loss
        self.post_until = None

    def lane(self, elapsed):
        """Index of the trio to meet, None to fight at the post."""
        if self.mode != 'tag' or (self.post_until is not None and elapsed < self.post_until):
            return None
        index = int((elapsed + TAG_LEAD) // self.interval)
        # After the last spawn, stay out where the last trio was met: the birds that follow are away from the post
        return max(0, min(len(self.spawns) - 1, index))

    def target(self, elapsed):
        """(point, leash radius) to fight around now."""
        index = self.lane(elapsed)
        if index is None:
            return self.anchor, HOLD_RADIUS if self.mode == 'hold' else POST_RADIUS
        return self.points[index], TAG_RADIUS

    def record(self, elapsed, hp):
        """Keep the HP reading, log a finished wave and go to the post on a fast loss."""
        if self.samples and elapsed <= self.samples[-1][0]:
            return
        wave = int(elapsed // self.interval)
        self.samples.append((elapsed, hp))
        # 10:26:40: the first reading after the boundary carries that wave's loss, close the wave with it
        done = int(self.samples[-2][0] // self.interval) if len(self.samples) > 1 else wave
        for closed in range(done + 1, wave + 1):
            self._close_wave(closed)
        if self.mode == 'tag' and (self.post_until is None or elapsed >= self.post_until):
            past = [(t, h) for t, h in self.samples if elapsed - t >= FALLBACK_WINDOW]
            if past:
                t, h = past[-1]
                rate = (h - hp) / (elapsed - t)
                if rate > TAG_DROP:
                    logger.warning(f'T23 pl={self.spec_id}: post losing {rate:.1f}%/s at {elapsed:.1f}s, '
                                   f'fighting at the post for {POST_STAY:.0f}s')
                    self.post_until = elapsed + POST_STAY

    def _close_wave(self, wave):
        """Wave `wave` ended at wave * interval: HP from the last reading of the wave before to the first after."""
        end = wave * self.interval
        begin = end - self.interval
        before = [h for t, h in self.samples if t < begin]
        inside = [h for t, h in self.samples if begin <= t < end]
        after = [h for t, h in self.samples if t >= end]
        first = before[-1] if before else (inside[0] if inside else None)
        last = after[0] if after else (inside[-1] if inside else None)
        if first is None or last is None:
            return
        self.waves.append(first - last)
        logger.info(f'T23 pl={self.spec_id}: wave {wave} ({self.mode}) scarecrow {first}% -> {last}%, '
                    f'-{first - last}% in {self.interval}s')

    def summary(self):
        return f'{self.mode}, HP lost per wave {self.waves}'


def unplayed_log():
    logger.warning('守护稻草人：目前的打法还没有赢过一次，先不打 / '
                   'Scarecrow defence: never won with the current way to play it, left out for now')


def defend_scarecrow(ui, spec):
    from tasks.explore.minigames.plate_identity import SPECIAL, UNKNOWN, PlateReader, enemy_names

    if not PLAYED:
        unplayed_log()
        return SKIP
    dummy = spec.objects_by_tag('dummy')
    chest = spec.objects_by_tag('chest')
    if len(dummy) != 1 or dummy[0].spawner != 6040891 or len(chest) != 1 or chest[0].spawner != 50030:
        return SKIP
    params = spec.parsed_params()
    # world_enemy_group: 23108 is the friendly objective, 23110 is one hostile trio.
    friendly = spec.objects_by_tag('guard')
    if len(friendly) != 1 or friendly[0].spawner != 99010 or friendly[0].expand_id != 23108:
        return SKIP
    indexes = params.get('MonsterGroupIndexes', '').split(',')
    attackers = [o for idx in indexes for o in spec.objects if str(o.idx) == idx]
    if (len(attackers) != 4 or len(indexes) != 4 or len({o.idx for o in attackers}) != 4
            or any(o.spawner != 99010 or o.expand_id != ATTACKER_GROUP for o in attackers)):
        return SKIP
    if not all(params.get(k, '').isdecimal() and int(params[k]) > 0 for k in ('GuardTime', 'SpawnIntervals')):
        return SKIP
    guard, interval = int(params['GuardTime']), int(params['SpawnIntervals'])
    anchor = spec.object_world_pos(dummy[0])
    spawns = [spec.object_world_pos(o) for o in attackers]
    if (min(math.dist(p[:2], anchor[:2]) for p in spawns) <= TAG_DISTANCE + TAG_RADIUS
            or math.dist(spec.object_world_pos(friendly[0])[:2], anchor[:2]) > 1):
        return SKIP
    reader = PlateReader(ui, spec, enemy_names(ATTACKER_ENEMIES))
    state = _start(ui, spec, anchor, reader)
    if state in (FAILED, SKIP):
        return state
    if state == 'chest':
        return DONE if open_reward(ui, spec, 'chest') else FAILED
    plan = GuardPlan(spec.id, GUARD_MODE.get(spec.id, 'tag'), anchor, spawns, interval)
    logger.info(f'T23 pl={spec.id}: defence mode {plan.mode}')
    target = anchor

    start = time.monotonic()
    deadline = clock = lost_at = previous = None
    manual = False
    missing = 0
    hp = None
    next_clock = next_turn = start
    last_hit = last_lock = start
    holding = False
    seen = 0
    try:
        for _ in ui.loop(skip_first=False, timeout=guard + interval + 24):
            now = time.monotonic()
            if ui.appear(POPUP_CONFIRM) or (deadline is None and now - start > 20):
                return FAILED
            if not ui.is_in_main():
                # The ultimate cuts away from the HUD
                if manual:
                    ui.control_release()
                previous = None
                if deadline is None and not ui.handle_guide_card(interval=1):
                    ui._mg_try_start_intro_drawer()
                continue
            frame = ui.device.image
            if ui.field_special_kibo() is not None:
                logger.warning(f'T23 pl={spec.id}: special kibo near the post, leaving')
                return SKIP
            if not _active(ui):
                if manual:
                    ui.control_release()
                if deadline is not None:
                    if not missing:
                        lost_at = now
                    missing += 1
                    if missing >= 3:
                        if lost_at < deadline - 2.:
                            logger.warning(f'T23 pl={spec.id}: guard lost with {deadline - lost_at:.1f}s left, '
                                           f'scarecrow last at {hp}%, {plan.summary()}')
                            return FAILED
                        break
                continue
            missing = 0
            if deadline is None or now >= next_clock:
                reading = _reading(ui)
                if reading is not None:
                    left, hp = reading
                    if deadline is None:
                        # Two ticking reads: the timer and the objective are live, the attackers are on their way
                        if clock and left < clock[1] and abs(now + left - (clock[0] + clock[1])) <= 2.:
                            deadline = now + left
                            logger.info(f'T23 pl={spec.id}: guarding for {left:.1f}s, spawn interval {interval}s')
                        clock = now, left
                    else:
                        if abs(now + left - deadline) > 3.:
                            logger.info(f'T23 pl={spec.id}: clock moved {now + left - deadline:+.1f}s')
                        deadline = now + left
                        own = ui.hp_ratio() if ui.is_hp_bar() else None
                        here = getattr(ui.minimap, 'position', None)
                        logger.info(f'T23 pl={spec.id}: {left:.0f}s left, scarecrow {hp}%, '
                                    f'{plan.mode} {"post" if target is anchor else f"lane {plan.lane(guard - left)}"}, '
                                    f'{seen} bars, own HP {"?" if own is None else f"{own:.0%}"}, '
                                    f'{"?" if here is None else f"{math.dist(here, anchor[:2]):.1f}"}m from the post')
                        plan.record(guard - left, hp)
                        next_clock = now + CLOCK_INTERVAL
                    ui.device.stuck_record_clear()
                elif deadline is not None:
                    # A skill effect over the timer: keep fighting, read again soon
                    next_clock = now + .5
                if deadline is None:
                    continue
            if boss_hp_ratio(frame) is not None or boss_active_layer_ratio(frame) is not None:
                return SKIP
            if ui.is_hp_bar() and ui.hp_ratio() < FIELD_RETREAT_HP:
                return FAILED
            if now >= deadline:
                if manual:
                    ui.control_release()
                continue
            elapsed = guard - (deadline - now)
            point, leash = plan.target(elapsed)
            if point is not target:
                where = ('the post' if point is anchor
                         else f'lane {plan.lane(elapsed) + 1} ({math.dist(point[:2], anchor[:2]):.0f}m out)')
                logger.info(f'T23 pl={spec.id}: {plan.mode}, moving to {where} at {elapsed:.1f}s')
                target = point
                if manual:
                    ui.control_release()
                # Back to the post: stop 3 m short of the solid centre
                ui._mg_move_to(spec.plane, point, threshold=3. if point is anchor else 2., allow_fly=False,
                               speed='run', timeout=4.)
                previous = None
                continue
            fix = ui.minimap.update(frame, rotation=False)
            located = (fix.position is not None and fix.local and fix.plane == spec.plane
                       and fix.similarity >= .68 and fix.inlier >= .42 and fix.camera is not None)
            if located:
                if math.dist(fix.position, anchor[:2]) > spec.range:
                    return FAILED
                distance = math.dist(fix.position, target[:2])
                if distance > leash:
                    if manual:
                        ui.control_release()
                    # Holding: pulled past HOLD_LIMIT by a chase, go back on this reading
                    urgent = target is anchor and distance > HOLD_LIMIT
                    if not urgent and not _steady(previous, now, fix):
                        previous = now, fix.position, fix.camera
                        continue
                    previous = None
                    if distance > FAR_RETURN:
                        logger.info(f'T23 pl={spec.id}: {distance:.1f}m from the fight point, walking back')
                        # 20356 12-19 06:03: the walk to a 15 m lane point gave up at 19.9 m and ended a running
                        # defence. Only leaving the challenge range ends it; the joystick pulses go on next look.
                        if not ui._mg_move_to(spec.plane, target, threshold=2., allow_fly=False, speed='run',
                                              timeout=8.):
                            logger.warning(f'T23 pl={spec.id}: walk back to the fight point gave up')
                    else:
                        _return_step(ui, fix, target, distance)
                    continue
                previous = now, fix.position, fix.camera
            bars = _wave_bars(frame)
            kinds = reader.look(_plates(ui, spec), now)
            if any(kind == SPECIAL for _, kind in kinds):
                logger.warning(f'T23 pl={spec.id}: the plate of a special kibo in the round, leaving')
                return SKIP
            unread = any(kind == UNKNOWN for _, kind in kinds)
            turn = _hold_strike(ui, kinds, bars)
            if turn is not None:
                if manual:
                    ui.control_release()
                if not holding:
                    logger.info(f'T23 pl={spec.id}: a plate not identified in the direction of the strike, holding')
                holding = True
                if abs(turn) >= 8. and now >= next_turn:
                    ui.joystick.camera_turn(turn)
                    next_turn = now + 1.
                    previous = None
                continue
            holding = False
            if bars or ui.is_combo():
                last_hit = now
            if not manual:
                manual = True
                ui.control_reset(keep_team=True, record_ocr=False)
            seen = len(bars)
            # An unread plate in view: the lock stays where it is
            if bars and not unread and getattr(ui, '_manual_locked', False) and now - last_lock >= LOCK_CYCLE:
                # The next look taps lock-on again: the hits move to another bird of the trio
                ui._manual_locked = False
                last_lock = now
            # The ultimate and the kibo (a taunting kibo on the combat squad, runner.mg_team_combat) are kept for
            # two birds and more on screen: a trio arriving, not the last bird of one
            action = ui.control_step(bars, no_burst=len(bars) < BURST_BARS)
            if action in ('switch', 'ultimate', 'skill', 'kibo'):
                logger.info(f'T23 pl={spec.id}: {action}, {len(bars)} visible bars')
            if located and now - last_hit >= QUIET_TURN and now >= next_turn:
                lane = plan.lane(guard - (deadline - now))
                view = (bearing(anchor, spawns[lane]) if lane is not None
                        else _lane_view(anchor, spawns, guard - (deadline - now), interval))
                turn = _view_turn(fix.camera, view)
                if turn is not None:
                    logger.info(f'T23 pl={spec.id}: quiet, view {fix.camera:.0f}° turn {turn:+.0f}° to the lane')
                    ui.control_release()
                    ui.joystick.camera_turn(turn)
                    previous = None
                next_turn = now + QUIET_TURN
        else:
            return FAILED
    finally:
        if manual:
            ui.control_end()
            ui.device.screenshot_interval_set()

    logger.info(f'T23 pl={spec.id}: defence over, {plan.summary()}')
    here = _position(ui)
    if here is None or math.dist(here, anchor[:2]) > spec.range:
        return FAILED
    return DONE if open_reward(ui, spec, 'chest') else FAILED
