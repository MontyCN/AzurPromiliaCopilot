"""T05 变身菜鸡. Only advance through the seed course on observed collection progress."""
import math
import re
import time
from collections import deque

from alasio.base.exception import GameStuckError, GameTooManyClickError
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.explore.asset import MG_CHALLENGE_CHECK, MG_EXIT, MG_SUBMAP_CHALLENGE_CHECK, MG_SUBMAP_RESTART
from assets.explore.chick.asset import CHICK_FLIGHT, CHICK_SEED_LABEL
from assets.story.asset import STORY_AUTO, STORY_HIDE, STORY_SKIP
from module.base.lang import game_lang
from module.base.words import is_row
from module.ocr.ocr import DigitCounter, Ocr
from tasks.explore.minigames.data import MinigameSpec
from tasks.map.control.joystick import walk_pulse
from tasks.map.control.waypoint import GotoController
from tasks.map.keywords import WorldInteraction_4101, WorldInteraction_4104
from tasks.map.resource.resource import angle_diff, bearing
from tasks.map.world.world import DONE, FAILED, SKIP

OCR_REPLIES = Ocr((790, 255, 1250, 492), name='OCR_T05_REPLIES')
ACCEPT_REPLY = '我就不能辜负菜鸡的期待了'
DECLINE_REPLY = '抱歉,我还有点事'
OCR_SEEDS = DigitCounter((22, 120, 236, 148), name='OCR_T05_SEEDS')
OCR_WORLD_SEEDS = Ocr((112, 247, 181, 274), name='OCR_T05_WORLD_SEEDS')
OCR_SEED_SCORE = Ocr((1178, 81, 1255, 127), name='OCR_T05_SCORE')
OCR_SEED_GOAL = Ocr((838, 91, 868, 117), name='OCR_T05_GOAL')
OCR_CHICK_TIME = Ocr((559, 35, 656, 73), name='OCR_T05_TIME')


def _seed_label(ui):
    if ui.appear(CHICK_SEED_LABEL):
        return True
    # PL11027: the title was over a tree, at .75 for the entire
    # opening. This alternate read is scoped to the current transformation.
    return (getattr(ui, '_mg_chick_course', None) == 11027 and game_lang() == 'cn'
            and ui.appear(CHICK_FLIGHT) and ui.appear(MG_SUBMAP_CHALLENGE_CHECK)
            and ui.match_white(CHICK_SEED_LABEL, threshold=190, similarity=.85))


def _active(ui):
    # Live 13:16:47-13:17:12 20011: grass and sky behind the 挑战目标 heading kept it at .80 and
    # the restart row at .75 for 25 s while label and flight matched; the start gave up with the
    # course running. Read the heading's white text like the herd HUD does.
    if not ui.appear(CHICK_FLIGHT):
        return False
    restart, check = ui.appear(MG_SUBMAP_RESTART), ui.appear(MG_SUBMAP_CHALLENGE_CHECK)
    if _seed_label(ui):
        return restart or check or ui.match_white(MG_SUBMAP_CHALLENGE_CHECK, similarity=.83, threshold=215)
    # Live 12-19 15:18:19-34 20011: a pale rock behind 种子收集数 failed the label (and its white text) for 15 s
    # while the flight button, the heading and the restart row matched; the course never got another stride.
    # 16:32:19-34: a white wall behind the label and a pale trunk behind 重新挑战: then the seed counter itself,
    # the value _score reads anyway. The flight button only exists in the transformation.
    if not check:
        return False
    return restart or re.fullmatch(r'\d{1,2}[/／17]\d{1,2}',
                                   OCR_WORLD_SEEDS.ocr_single_line(ui.device.image).replace(' ', '')) is not None


def _parse_seeds(text, total):
    # PL10101 0/18 reads as 0118 or 0718 on the moving background.
    # Only repair the slash immediately before the exact goal from this course.
    match = re.fullmatch(rf'(0|[1-9]\d?)[/／17]{total}', text.replace(' ', ''))
    if match and int(match[1]) <= total:
        return int(match[1])
    return None


def _score(ui, total):
    if _active(ui):
        image = ui.device.image
        text = OCR_WORLD_SEEDS.ocr_single_line(image)
        count = _parse_seeds(text, total)
        if count is not None or re.fullmatch(r'\d{1,2}[/／17]\d{1,2}', text.replace(' ', '')):
            return count
        # PL10101 08:37: the upper right reads 00 then 01. The gold
        # threshold on the same bar must agree with this seed course.
        score = OCR_SEED_SCORE.ocr_single_line(image).strip()
        if (re.fullmatch(r'[0-9]{2}', score) and int(score) <= total
                and OCR_SEED_GOAL.ocr_single_line(image).strip() == str(total)):
            return int(score)
        return None
    elif ui.appear(MG_EXIT) and ui.appear(MG_CHALLENGE_CHECK):
        counter = OCR_SEEDS
    else:
        return None
    count, _, expected = counter.ocr_single_line(ui.device.image)
    return count if expected == total and 0 <= count <= total else None


def _tap_transform(ui, spec):
    previous = None
    for _ in ui.loop(skip_first=False, timeout=Timer(2.6)):
        if not ui.is_in_main() or ui.is_field_combat() or ui.appear(POPUP_CONFIRM):
            return False
        rows = ui.interact_rows([WorldInteraction_4101, WorldInteraction_4104])
        if len(rows) != 1:
            previous = None
            continue
        row = rows[0]
        if previous is not None and math.dist(previous, row.center) < 8:
            logger.info(f'T05 pl={spec.id}: starting 奇波变身')
            ui.device.click(row.button)
            return True
        previous = row.center
    return False


def _entry_pose(npc, chick):
    """Stand on Guagua's side of the pair, facing both within the interaction cone."""
    dx, dz = npc[0] - chick[0], npc[1] - chick[1]
    distance = math.hypot(dx, dz)
    if not .5 < distance < WorldInteraction_4101.range:
        return None
    ux, uz = dx / distance, dz / distance
    # 10101: the observed working pose was 0.67 m beyond Guagua, 2.43 m from the chick.
    # The opposite pose left the chick behind the player and gave no row for seven frames.
    offset = min(.8, WorldInteraction_4101.range - distance - .25)
    if offset < .45:
        return None
    outside = (npc[0] + offset * ux, npc[1] + offset * uz, npc[2])
    face = (npc[0] - .25 * ux, npc[1] - .25 * uz, npc[2])
    return outside, face


def _recover_transform(ui, spec, npc, chick):
    """PL10101: a late stride can leave the chick outside the three-metre interaction range."""
    from tasks.combat.enemy import enemy_bars
    from tasks.explore.minigames.cage_route import _floor, _samples
    from tasks.explore.minigames.camps import _close_plate, _protected
    from tasks.explore.minigames.runner import OCR_MG_INTERACT
    from tasks.map.control.waypoint import MotionModel

    if (game_lang() != 'cn' or spec.id != 10101 or spec.type != 5 or spec.plane != 100000
            or npc != spec.pos or chick.spawner != 281 or not ui._has_nav_context()):
        return False
    bird = spec.object_world_pos(chick)
    # 00:07: at (-362.73,-350.66) the player faced 77°, with the chick at
    # 217° and 3.34 m away. At the point below the prompt was visible in
    # repeated frames of the 17:46 run, with both characters in reach.
    stand = (-363.32, -351.20)
    if (math.dist(stand, npc[:2]) > .85 or math.dist(stand, bird[:2]) > 2.7
            or getattr(ui.device.image, 'shape', ()) != (720, 1280, 3)):
        return False
    walk = ui.nav_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.tags is None or mesh.vertex_y is None:
        return False
    previous = last_view = None
    stepped = False
    for _ in ui.loop(skip_first=False, timeout=Timer(7., count=5)):
        image = ui.device.image
        if (not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui._mg_is_challenge_hud()
                or ui.is_mounted() or ui.is_flying() or ui.is_field_combat() or ui.is_auto_fighting()
                or ui.is_combo() or enemy_bars(image)):
            return False
        fix = ui.minimap.update(image, rotation=True)
        here = fix.position
        if (not fix.local or fix.plane != spec.plane or here is None or fix.camera is None
                or fix.similarity < .68 or fix.inlier < .42 or _protected(ui) or _close_plate(image)
                or ui.nav_gate_at(spec.plane, here)):
            return False
        floor = _floor(mesh, here)
        height = ui.nav_height_here(here)
        if (floor is None or abs(floor - npc[2]) > .6
                or (height is not None and abs(height - floor) > 1.)):
            return False
        view = image[120:540:8, 240:1060:8].tobytes()
        if view == last_view:
            continue
        last_view = view
        stable = (previous and math.dist(previous[0].position, here) <= .2
                  and abs(angle_diff(previous[0].camera, fix.camera)) < 8.)
        gap = math.dist(here, stand)
        if not stepped:
            if (not .55 <= gap <= 1. or math.dist(here, (-362.73, -350.66)) > .3
                    or not WorldInteraction_4101.range < math.dist(here, bird[:2]) <= 3.6
                    or fix.rotation is None or abs(angle_diff(bearing(here, bird), fix.rotation)) < 120.
                    or OCR_MG_INTERACT.detect_and_ocr(image)):
                return False
            if not stable or abs(angle_diff(previous[0].rotation, fix.rotation)) > 10.:
                previous = fix, None
                continue
            line = walk.line(here, stand)
            if (line.is_blocked or line.water or line.steep or ui.nav_gate_at(spec.plane, stand)
                    or not ui.nav_flight_clear_of_gates(spec.plane, here, stand)):
                return False
            for point in _samples(here, stand, .1):
                y = _floor(mesh, point)
                if y is None or abs(y - floor) > .2:
                    return False
            logger.info(f'T05 pl=10101: step back towards Guagua from {here}')
            heading = bearing(here, stand) - fix.camera - GotoController.CONE_OFFSET
            walk_pulse(ui.device, heading, min(420, round(1000 * (gap - .15) / MotionModel.WALK_SPEED)))
            stepped = True
            previous = None
            continue
        # The 22:23 approach coasted a further 0.79 m along the pair.
        # Its sole transform row was below a separate map label at y=226.
        if gap > .85 or math.dist(here, npc[:2]) > 1.05 or math.dist(here, bird[:2]) > 2.8:
            previous = None
            continue
        rows = [r for r in OCR_MG_INTERACT.detect_and_ocr(image) if 300 <= r.center[1] <= 428]
        if not rows:
            previous = None
            continue
        if (len(rows) != 1 or rows[0].ocr_text.strip() != WorldInteraction_4101.cn
                or math.dist(rows[0].center, (824, 364)) > 10):
            return False
        if stable and math.dist(previous[1], rows[0].center) < 8:
            logger.info('T05 pl=10101: verified 奇波变身 after returning to Guagua')
            ui.device.click(rows[0].button)
            return True
        previous = fix, rows[0].center
    return False


def _engage(ui, spec, npc):
    ui._mg_dismount()
    if spec.id == 10105:
        from tasks.explore.minigames.chick_rewards import clear_lower_lids

        if not clear_lower_lids(ui, spec):
            return False
    here = ui.minimap.position
    if here is not None and math.dist(here, npc[:2]) <= 4:
        height = ui.nav_height_here(here)
        if height is not None and abs(height - npc[2]) > 3:
            logger.info(f'T05 pl={spec.id}: wrong height for the transformation row')
            return False
    if not ui._mg_move_to(spec.plane, npc, threshold=2.3, allow_fly=False, timeout=10):
        return False
    if _tap_transform(ui, spec):
        return True

    chicks = spec.objects_by_tag('qb')
    if len(chicks) != 1 or not ui.is_in_main() or ui.is_field_combat() or ui.appear(POPUP_CONFIRM):
        return False
    if hasattr(ui.device, 'stuck_record_add'):
        from tasks.explore.minigames.chick_entry import face_chick

        # The arrival can leave the chick in reach but behind the camera or
        # the player. Turn to it in place before the longer walk around Guagua.
        if face_chick(ui, spec, chicks[0]):
            return True
        if not ui.is_in_main() or ui.is_field_combat() or ui.appear(POPUP_CONFIRM):
            return False
    pose = _entry_pose(npc, spec.object_world_pos(chicks[0]))
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if (pose is None or fix.position is None or fix.similarity < .68 or fix.inlier < .42
            or math.dist(fix.position, npc[:2]) > 3.0):
        return False
    height = ui.nav_height_here(fix.position)
    if height is not None and abs(height - npc[2]) > 3:
        return False
    outside, face = pose
    logger.info(f'T05 pl={spec.id}: no transformation row, approaching Guagua from {outside[:2]}')
    if math.dist(fix.position, outside[:2]) > .45:
        ui._mg_move_to(spec.plane, outside, threshold=.45, speed='walk', allow_fly=False, timeout=4.5)
    if not ui.is_in_main() or ui.is_field_combat():
        return False
    ui._mg_face_nearby(face)
    return _tap_transform(ui, spec) or _recover_transform(ui, spec, npc, chicks[0])


def _reply_icon(row):
    """The speech bubble beside the decline choice sometimes reads as 电."""
    if row.ocr_text.strip() != '电':
        return False
    x1, y1, x2, y2 = row.box
    return 837 <= x1 < x2 <= 866 and 395 <= y1 < y2 <= 423


def _start(ui, total):
    from tasks.story.story import STORY_SCENE_LINE

    started = False
    previous = None
    reply_seen = False
    timeout = Timer(45.0)
    accepted = False
    for _ in ui.loop(skip_first=False, timeout=timeout):
        if ui.appear(POPUP_CONFIRM):
            return False
        if started or _active(ui):
            score = _score(ui, total)
            if score == previous == 0:
                return True
            previous = score
            if _active(ui):
                continue
        else:
            previous = None
        if ui.is_in_main() or ui.handle_guide_card(interval=1):
            reply_seen = False
            continue
        if ui.appear(STORY_SKIP) and (ui.appear(STORY_AUTO) or ui.appear(STORY_HIDE)):
            # 10101 goes directly from Guagua's dialogue into the transformation.
            # Advance the dialogue line only, never click SKIP or an unrecognised reply.
            rows = OCR_REPLIES.detect_and_ocr(ui.device.image)
            if game_lang() == 'cn' and total == 19 and len(rows) == 3:
                # PL10105: only discard a tiny icon on the same baseline
                # as the known second choice. An unknown third row blocks input.
                if (any(_reply_icon(row) for row in rows) and any(
                        is_row(r.ocr_text.replace(' ', '').replace('，', ',').rstrip('。.…'), DECLINE_REPLY)
                        and abs(r.center[1] - 410) <= 6 and r.box[0] >= 875 for r in rows)):
                    rows = [r for r in rows if not _reply_icon(r)]
            choices = {r.ocr_text.replace(' ', '').replace('，', ',').rstrip('。.…'): r for r in rows}
            # story_convenient 90001504. The first reply leads to 90001505. A JP reply wraps to two lines, so
            # the rows are told by their first characters, not counted
            accept = next((r for text, r in choices.items() if is_row(text, ACCEPT_REPLY)), None)
            decline = any(is_row(text, DECLINE_REPLY) for text in choices)
            if accept and decline and (len(rows) == 2 or game_lang() == 'jp'):
                if reply_seen and not accepted and ui.click_interval(accept.button, interval=2):
                    accepted = True
                    # The animation on PL10105 lasted another 17s. Let
                    # the transformation complete before exit handling.
                    timeout.reset()
                reply_seen = True
            else:
                reply_seen = False
                if not rows:
                    ui.click_interval(STORY_SCENE_LINE, interval=1.8)
            continue
        reply_seen = False
        if not started and ui._mg_try_start_intro_drawer():
            started = True
    return False


def chick_seeds(ui, spec: MinigameSpec):
    params = spec.parsed_params()
    seeds = [spec.object_world_pos(o) for o in spec.objects_by_tag('zz') if o.spawner == 6021410]
    npc = spec.objects_by_tag('npc')
    if (len(npc) != 1 or not seeds or len(set(seeds)) != len(seeds) or not params.get('tier3', '').isdigit()
            or params.get('maxGoals') != str(len(seeds)) or int(params['tier3']) != len(seeds)):
        return SKIP
    _marker_tick(ui, spec, 'before')
    if not _engage(ui, spec, spec.object_world_pos(npc[0])):
        return FAILED
    ui._mg_chick_course = spec.id
    ui._mg_chick_best = 0
    talked = getattr(ui.minimap, 'position', None)
    try:
        started = _start(ui, len(seeds))
        if started and talked is not None and getattr(ui.minimap, 'plane', None) == spec.plane:
            # Live 00:31:39 20011: the ~30 s transformation dialogue outlasted the minimap's
            # local search, the whole-plane search found nothing and the course ran out
            # with no position. The chick appears where the player talked.
            ui.minimap.reckon(talked, 6.)
        if not started:
            logger.warning(f'T05 pl={spec.id}: missing transformation or confirmed seed counter 0/{len(seeds)}')
            result = FAILED
        else:
            # PL10106 09:24 and PL11027 10:07: six dialogue taps were still in the
            # click record, so the sixth flight raised GameTooManyClickError mid-course.
            _forget_clicks(ui, 'STORY_SCENE_LINE')
            # A round was measured with a look every .3 s, its camera lock counts looks
            ui.device.screenshot_interval_set(.3)
            try:
                result = _collect(ui, spec, seeds)
            except (GameTooManyClickError, GameStuckError):
                # The click guard stopped the action. Never tap flight
                # again or hand a transformed HUD to generic BACK.
                logger.warning(f'T05 pl={spec.id}: controls interrupted, waiting for the end of the transformation')
                result = FAILED
            finally:
                ui.device.screenshot_interval_set()
        if result == FAILED and _course_running(ui):
            ui._mg_exit_unresolved = True
            if _wait_for_end(ui):
                ui._mg_exit_unresolved = False
        best = _best(ui)
        if result == FAILED and best >= _tier(spec, 'tier1') and _course_over(ui):
            # Live 08:45:34-38 20011: the counter read 20/25 (2★) as the clock hit 00:00, but the
            # last pickup was not the target seed, so the solver failed and left the earned
            # chest. Whatever the course gave counts: claim it.
            # The seed list shrinks with every pickup (run12 logged 16/9): log the tiers instead.
            tiers = '/'.join(str(_tier(spec, t)) for t in ('tier1', 'tier2', 'tier3'))
            logger.info(f'T05 pl={spec.id}: the course ended at {best} seeds (tiers {tiers}), claiming the earned tier')
            result = _claim_course_tier(ui, spec, best)
        _marker_tick(ui, spec, 'after')
        return result
    finally:
        ui._mg_chick_course = None


def _marker_tick(ui, spec, when):
    # Coordinator 12-15 20:0x: the panel cannot tell which challenge counted; the tent tick can
    if _real_minimap(ui):
        from tasks.explore.minigames.marker import log_marker_tick

        log_marker_tick(ui, spec, when, back=when == 'before')


def _real_minimap(ui):
    from tasks.map.minimap.minimap import MinimapTracker

    return isinstance(getattr(ui, 'minimap', None), MinimapTracker)


def _best(ui):
    best = getattr(ui, '_mg_chick_best', 0)
    return best if isinstance(best, int) else 0


def _tier(spec, name):
    value = spec.parsed_params().get(name, '')
    return int(value) if value.isdigit() else 10 ** 6


def _course_over(ui):
    """Two plain world frames with no challenge HUD and no transformed controls."""
    over = Timer(1., count=1)
    for _ in ui.loop(skip_first=False, timeout=Timer(3., count=4)):
        if ui.is_in_main() and not ui._mg_is_challenge_hud() and not ui.appear(CHICK_FLIGHT) and not _seed_label(ui):
            if over.start().reached():
                return True
        else:
            over.clear()
    return False


def _course_running(ui):
    """A seed sprite can cover the label for seconds (PL20010 12:47). Any transformed control keeps us waiting."""
    for _ in ui.loop(skip_first=True, timeout=Timer(2.5, count=4)):
        if ui.appear(POPUP_CONFIRM):
            return False
        if _seed_label(ui) or ui.appear(CHICK_FLIGHT):
            return True
    return False


def _forget_clicks(ui, name):
    if hasattr(ui.device, 'click_record_remove'):
        ui.device.click_record_remove(name)


def _wait_for_end(ui):
    # On a transformed character, BACK can open the account's exit-to-login dialog.
    # Let the game clock expire. Reset the no-progress timer only on a real decrement.
    previous = None
    sample = Timer(3.)
    clear = Timer(1., count=1)
    alive = Timer(20.).start()
    for _ in ui.loop(skip_first=False, timeout=165.):
        # Live 10:51:13 20011: with the clock label unreadable no decrement cleared the stuck
        # record and GameStuckError restarted the game mid-round. Standing still is the plan.
        if alive.reached():
            alive.reset()
            ui.device.stuck_record_clear()
        if ui.appear(POPUP_CONFIRM):
            return False
        # A seed flew across the text on PL20010. In recovery only,
        # the remaining flight control and bright heading allow reading
        # the real countdown, never a movement or another takeoff.
        covered = (getattr(ui, '_mg_chick_course', None) == 20010 and game_lang() == 'cn'
                   and ui.appear(CHICK_FLIGHT)
                   and ui.match_white(MG_SUBMAP_CHALLENGE_CHECK, threshold=215, similarity=.93))
        if not _seed_label(ui) and not covered:
            if not ui.appear(CHICK_FLIGHT) and ui.is_in_main() and not ui._mg_is_challenge_hud():
                if clear.start().reached():
                    return True
            else:
                clear.clear()
            continue
        clear.clear()
        if not sample.reached():
            continue
        sample.reset()
        text = OCR_CHICK_TIME.ocr_single_line(ui.device.image).replace(' ', '')
        match = re.fullmatch(r'0?([0-2])[:：]([0-5]\d)', text)
        if match:
            seconds = int(match[1]) * 60 + int(match[2])
            if previous is not None and seconds < previous:
                ui.device.stuck_record_clear()
            previous = seconds
    return False


def _bypass_pair(spec, origin, destination):
    """Keep the stick clear of Guagua and the original chick when returning from the first seed."""
    dx, dz = destination[0] - origin[0], destination[1] - origin[1]
    distance = math.hypot(dx, dz)
    if distance < 5:
        return []
    ux, uz = dx / distance, dz / distance
    pair = [spec.object_world_pos(o) for o in spec.objects_by_tag('npc', 'qb')]
    obstacles = []
    for x, z, _ in pair:
        x -= origin[0]
        z -= origin[1]
        forward = x * ux + z * uz
        lateral = z * ux - x * uz
        if 1.5 < forward < distance - 1.5 and abs(lateral) < 2.:
            obstacles.append((forward, lateral))
    if not obstacles:
        return []
    # PL10101: both characters block the direct segment to the low stack. With
    # that stack ahead, the screen-left side is open, the market stall is right.
    left = max(v for _, v in obstacles) + 2.9
    right = min(v for _, v in obstacles) - 2.9
    offset = left if left <= abs(right) or (spec.id == 10101 and dz < 0 and dx < 0) else right
    first = min(t for t, _ in obstacles)
    last = max(t for t, _ in obstacles)
    points = [first] if last - first < 1.2 else [first, last + .6]
    return [(origin[0] + ux * t - uz * offset, origin[1] + uz * t + ux * offset) for t in points]


def _crossed_seed(origin, here, target, duration):
    """Verify a short movement through the seed when the chick coasts past it."""
    if origin is None or duration <= 0. or math.dist(here, target[:2]) > 3.2:
        return False
    dx, dz = here[0] - origin[0], here[1] - origin[1]
    span = math.hypot(dx, dz)
    if not 1. <= span <= min(8., duration * 7.5 + .6):
        return False
    tx, tz = target[0] - origin[0], target[1] - origin[1]
    return 0 < (tx * dx + tz * dz) / span < span and abs(tx * dz - tz * dx) / span <= .85


def _column_pickup(here, target, remaining, gained):
    """A single column can pay out two or three seeds while rising or landing."""
    if gained < 1 or math.dist(here, target[:2]) > 2.5:
        return False
    available = 0
    for seed in remaining:
        if seed[:2] == target[:2]:
            available += 1
        elif math.dist(here, seed[:2]) <= 3.2:
            return False
    return available >= gained


def _passed_seed(here, target, remaining, gained, height):
    """PL10105 05:03: stepping off the ledge scored the deferred low seed 0.24 m away, 5.3 m from the target.

    Only a seed directly under the player, the sole one within reach. A late
    pickup of the target itself keeps its own, narrower checks above.
    """
    if gained != 1:
        return None
    reach = [p for p in remaining if p[:2] != target[:2] and math.dist(here, p[:2]) <= 3.2 and p[2] - height <= 3.]
    columns = {p[:2] for p in reach}
    if len(columns) != 1 or math.dist(here, next(iter(columns))) > .9:
        return None
    column = columns.pop()
    return min((p for p in remaining if p[:2] == column), key=lambda p: abs(p[2] - height))


def _can_cut_corner(spec, here, following):
    """Both characters must stay clear of the entire segment, including its endpoints."""
    dx, dz = following[0] - here[0], following[1] - here[1]
    span = dx * dx + dz * dz
    if span < .1:
        return False
    for obj in spec.objects_by_tag('npc', 'qb'):
        x, z, _ = spec.object_world_pos(obj)
        t = min(1., max(0., ((x - here[0]) * dx + (z - here[1]) * dz) / span))
        if math.hypot(x - here[0] - t * dx, z - here[1] - t * dz) < 2.6:
            return False
    return True


def _claim_course_tier(ui, spec, best):
    """
    The course ended at `best` seeds: claim the tier it earned.

    A course played to its end counts on the panel at any tier. 12-19 20011 claimed 2★ (22/25, two chests) and was
    recorded skipped, so nothing told the three star pass to come back. 1-2★: DONE with the stars, the route record
    keeps them (below_three_stars). 3★: DONE only with the gold chest verified, else claimed again on the next visit.
    """
    from tasks.explore.minigames.rewards import collect_result

    stars = sum(best >= _tier(spec, t) for t in ('tier1', 'tier2', 'tier3'))
    result = collect_result(ui, spec, gold=stars == 3)
    if 1 <= stars < 3 and result != DONE:
        logger.info(f'T05 pl={spec.id}: course played to its end at {best} seeds ({stars}★), done for now')
        result = DONE
    if result == DONE:
        ui._mg_stars = stars
    return result


def _steady(fix):
    """A fix good enough to steer by.

    Live 22:02:20-44 20011: hovering over the wall at (98.9, 700.9) the minimap matched at .95-.96
    with inliers .418-.473 for 24 s. Two consecutive fixes over .42 were rare, the chick never got
    another stride and the course ended at 16/25. A near-perfect match carries a slightly lower
    inlier share.
    """
    return fix.similarity >= .68 and (fix.inlier >= .42 or (fix.similarity >= .9 and fix.inlier >= .38))


def _taps(ui):
    """Flight taps since the course started. The button looks the same in flight and on foot, it toggles."""
    taps = getattr(ui, '_mg_chick_taps', 0)
    return taps if isinstance(taps, int) else 0


def _flight(ui):
    ui.device.click(CHICK_FLIGHT)
    ui._mg_chick_flew = True
    ui._mg_chick_taps = _taps(ui) + 1


def _phases(ui, seconds, lifted):
    """The pickup loop, and 10 s more once after a hop or lift inside it.

    Wave 9 20010 13:20:08: the lift came 12 s into a 16 s pickup and the loop
    ended 4 s later on the roof, before a single airborne stride.
    """
    yield from ui.loop(skip_first=False, timeout=seconds)
    if lifted():
        yield from ui.loop(skip_first=False, timeout=10.)


def _pick_up(ui, spec, target, total, collected, height, budget, *, via=(), remaining=(),
             airborne=False, same_column=False, previous_fix=None, rising=False, camera_check=None,
             first_flight=None, hovering=False, course=None, lift_at=None):
    """Use only the transformed HUD. A pulse has its own release, even if a frame stalls."""
    # A previous pickup ended on a verified frame. Reuse its position
    # only to line up the next move. A higher score always needs two new
    # reads, even when the next seed is directly above the previous one.
    last = (previous_fix, collected) if previous_fix is not None else None
    view = camera_check.observe(ui, previous_fix) if camera_check and previous_fix is not None else None
    origin = None
    duration = 0.
    # 10101: a clean 1.15 s pulse travelled 4.8 m. Start slightly conservatively.
    # PL10101 10:03: airborne 1.15 s pulses advanced only 2.9–3.3 m.
    speed = 2.7 if airborne else 4.2
    settling = None
    vertical = None
    settle_stack = Timer(2.6).start() if rising else None
    ledge = (spec.id == 10105 and game_lang() == 'cn' and total == 19 and collected == 12
             and rising and same_column and not via and height == 135.364
             and target == (161.336, -475.379, 138.116))
    west = False
    if spec.id == 10105 and collected == 13 and rising and same_column and not via:
        from tasks.explore.minigames.chick_west_return import west_landed, west_spread, west_stack

        west = west_stack(spec, target, remaining, height, total, collected, rising, same_column, via)
    roof = False
    if spec.id == 20010 and collected == 4 and rising and same_column and not via:
        from tasks.explore.minigames.chick_roof import landed_on_roof, roof_stack, roof_view

        roof = roof_stack(spec, target, remaining, height, total)
    last_view = takeoff = None
    first_seed = False
    if first_flight is not None and not collected and not (airborne or same_column or rising):
        from tasks.explore.minigames.chick_first_flight import FIRST

        first_seed = target == FIRST and height == spec.pos[2] and len(remaining) == total == 19
    descending = (spec.id == 10105 and game_lang() == 'cn' and total == 19 and collected == 15
                  and not (same_column or via or rising) and height == 140.286
                  and target == (171.506, -458.119, 134.431))
    if ledge or west or descending:
        history = deque(maxlen=3)
    pulses = 0
    hover = None
    toggled = False
    wall_lift = False
    blocked = 0
    waypoints = list(via)
    courtyard = spec.id == 20010 and not collected and bool(via)
    if courtyard:
        from tasks.explore.minigames.chick_courtyard import courtyard_step
    # PL10101: from the log to the second group is 24m, more than six
    # ordinary strides at the observed airborne speed with a slow HUD.
    transfer = bool(collected and previous_fix is not None
                    and math.dist(previous_fix.position, target[:2]) > 18.)
    lifted = None
    for _ in _phases(ui, 32. if courtyard else 24. if via or transfer else 16., lambda: lifted):
        if budget.reached() or ui.appear(POPUP_CONFIRM):
            return None
        if settling is not None and not settling.reached():
            continue
        if ledge or west or roof or descending or first_seed:
            prior_image, last_view = last_view, ui.device.image
        if not _active(ui):
            if west or descending:
                history.clear()
                takeoff = None
            last = None
            continue
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if fix.position is None or fix.plane != spec.plane or not fix.local or not _steady(fix):
            if west or descending:
                history.clear()
                takeoff = None
            last = None
            continue
        if course is not None:
            course.observe(fix.camera)
        count = _score(ui, total)
        if (roof or ledge or west) and takeoff is not None and count is not None and count > collected:
            # A late pickup still needs a second reading, but even one
            # higher value retires the evidence for an extra launch.
            takeoff = None
        if count is None or count < collected:
            if west or descending:
                history.clear()
                takeoff = None
            last = None
            continue
        prior, last = last, (fix, count)
        prior_view, view = view, camera_check.observe(ui, fix) if camera_check else None
        if (ledge or west or descending) and vertical is None:
            if (prior is None or prior[1] != collected or count != collected
                    or math.dist(prior[0].position, fix.position) > .5):
                history.clear()
            if count == collected:
                history.append((fix, last_view, time.perf_counter()))
        if prior is None or prior[1] != count or math.dist(prior[0].position, fix.position) > .5:
            continue
        distance = math.dist(fix.position, target[:2])
        if count > collected:
            if first_seed and count == 1 and vertical is not None and distance <= .7:
                first_flight.pickup(prior[0], fix, prior_image, last_view)
            # PL10101 08:37: the counter became 1/18 at 1.36m. By the time
            # the two stable samples agreed the chick was 2.67m beyond the seed.
            # PL10101: both the 6 -> 8 landing beside the log at 10:03:29 and
            # the lone airborne 4 -> 5 pickup at 10:37:56 measured 2.31 m.
            if (distance <= 2.0
                    or (not waypoints and (same_column or airborne or count - collected >= 2)
                        and _column_pickup(fix.position, target, remaining, count - collected))
                    or (not waypoints and count == collected + 1
                        and _crossed_seed(origin, fix.position, target, duration))):
                return count
            if (spec.id == 11027 and total == 18 and collected == 1 and count == 2 and height == 120.232
                    and pulses and not (via or waypoints or airborne or same_column or rising or vertical)):
                from tasks.explore.minigames.chick_ridge import second_seed

                if second_seed(spec, target, remaining, origin, duration, prior[0], fix):
                    return count
            passed = _passed_seed(fix.position, target, remaining, count - collected, height)
            if passed is not None:
                logger.info(f'T05 pl={spec.id}: {count}/{total} came from {passed} under {fix.position}, '
                            f'not {target}')
                ui._mg_chick_passed = passed
                return count
            return None
        if vertical is not None:
            # 10:02:52: 2/18 was still visible 2.1 s after takeoff, then 4/18.
            if vertical.reached():
                return None
            if takeoff is not None:
                from tasks.explore.minigames.chick_ascent import landed_on_ledge

                landed = landed_on_roof if roof else west_landed if west else landed_on_ledge
                if landed(takeoff, prior[0], fix, prior_image, last_view):
                    if west:
                        from tasks.combat.enemy import enemy_bars
                        from tasks.explore.minigames.camps import _close_plate, _protected

                        if (_protected(ui) or _close_plate(last_view) or enemy_bars(last_view)
                                or ui.is_auto_fighting() or ui.is_field_combat() or ui.is_combo()
                                or last_view is not ui.device.image or ui.appear(POPUP_CONFIRM) or not _active(ui)):
                            return None
                    if budget.reached() or not ui.appear(CHICK_FLIGHT):
                        return None
                    logger.info(f'T05 pl={spec.id}: lifting from the verified landing at {fix.position}')
                    _flight(ui)
                    takeoff = last = None
                    vertical.reset()
                    settling = Timer(.65).start()
            continue
        extra_turn = first_seed and first_flight.chest_aim is not None
        if pulses >= (8 if transfer else 6) + 2 * (len(via) + extra_turn):
            return None
        at_column = (same_column and origin is not None and math.dist(origin, fix.position) < .4
                     and _column_pickup(fix.position, target, remaining, 1))
        # PL10101: the bottom seed registered at 1.16m, then six
        # corrections circled the trunk without reaching the .7m mark.
        # Lift from the verified pickup only for an isolated upward stack.
        above = (spec.id == 10101 and game_lang() == 'cn' and total == 18
                 and same_column and target[2] > height + 1.3 and distance <= 1.2
                 and not waypoints and _column_pickup(fix.position, target, remaining, 1))
        # Live 20:06:03 20011: a stride to the lift point overshot under the middle seed and tapped
        # there. Flight toggles, so the lift at the open ground 9 s later folded instead of rising.
        pending_lift = lift_at is not None and lift_at in waypoints
        if (distance <= .7 or at_column or above) and not pending_lift:
            if settle_stack is not None and not settle_stack.reached():
                # The same lift produced 2 -> 3 -> 4 in two separate
                # readings. Do not toggle flight off between them.
                continue
            if (target[2] <= height + 1.3 or wall_lift) and not same_column:
                if descending and pulses and not waypoints:
                    from tasks.explore.minigames.chick_descent import over_stack

                    if over_stack(ui, spec, target, remaining, height, history):
                        if budget.reached() or not _active(ui) or ui.appear(POPUP_CONFIRM):
                            return None
                        logger.info(f'T05 pl=10105: fold above the last stack at {fix.position}')
                        _flight(ui)
                        vertical = Timer(7.).start()
                        settling = Timer(.65).start()
                        last = None
                        history.clear()
                        continue
                # Close on the right layer: let a delayed pickup settle without moving.
                # PL10105 05:03: after the opening lift the chick kept hovering over
                # the low stack and the bottom seed for 10 s each, scoring nothing.
                # A fold drops it through every layer of the column below it.
                # Only a column that reaches below the current level is worth one fold.
                below = any(p[:2] == target[:2] and p[2] < height - 1.3 for p in remaining)
                if hover is None:
                    hover = Timer(3.).start()
                # Wave 11 20011 15:00:57-15:01:10: after the stall hop the chick glided 0.08 m
                # from the first seed, wings spread above it, and waited 14 s for a pickup that
                # never came. A hop leaves it in flight: fold once to drop onto the seed.
                elif ((hovering and below) or wall_lift) and hover.reached() and not toggled and not descending \
                        and not waypoints:
                    if budget.reached() or not ui.appear(CHICK_FLIGHT):
                        return None
                    logger.info(f'T05 pl={spec.id}: no pickup over {target} at {fix.position}, fold through the column')
                    _flight(ui)
                    toggled = True
                    vertical = Timer(4.5).start()
                    settling = Timer(.65).start()
                    last = None
                continue
            # A partial stack identifies the horizontal column, not which
            # layers were collected. Try the flight button once at that column.
            if first_seed and first_flight.detour and not first_flight.step(
                    ui, spec, prior[0], fix, prior_image, last_view, target[:2]):
                return None
            if ledge:
                from tasks.explore.minigames.chick_ascent import ledge_view, spread_above_ledge

                takeoff = ledge_view(prior[0], fix, prior_image, last_view)
                if takeoff is None:
                    takeoff = spread_above_ledge(history)
                history.clear()
            elif west:
                takeoff = west_spread(history)
                history.clear()
            elif roof:
                takeoff = roof_view(prior[0], fix, prior_image, last_view)
            if budget.reached() or not ui.appear(CHICK_FLIGHT):
                return None
            logger.info(f'T05 pl={spec.id}: flight at {fix.position}, target={target}')
            _flight(ui)
            if first_seed:
                first_flight.launch(fix, last_view)
            # PL10105 on the ledge: the second independent folded view
            # was almost six seconds after the last spread view.
            vertical = Timer(7. if takeoff is not None else 4.5).start()
            last = None
            settling = Timer(.65).start()
            continue
        if fix.camera is None or prior[0].camera is None or abs(angle_diff(fix.camera, prior[0].camera)) > 15.:
            continue
        if (camera_check and collected == 6 and airborne and not pulses and not waypoints
                and height == 112.35 and target == (-368.512, -337.316, 112.35)):
            camera = camera_check.toward_log(prior_view, view, prior[0], fix)
        else:
            camera = camera_check.resolve(prior_view, view, fix.camera) if camera_check else fix.camera
        if camera is None:
            continue
        if course is not None:
            camera = course.resolve(camera)
        if waypoints:
            following = waypoints[1] if len(waypoints) > 1 else target[:2]
            gap = math.dist(waypoints[0], fix.position)
            # A 1.62 m overshoot of the final detour point cost three extra
            # reversals even though the entire path to the seed was clear.
            turn = gap <= 1.0 or (pulses and gap <= 2.5 and _can_cut_corner(spec, fix.position, following))
            if turn and courtyard:
                turn = courtyard_step(ui, spec, fix.position, following)
            if turn and spec.id == 10101 and collected == 9 and len(via) == 3:
                from tasks.explore.minigames.chick_market import market_corner

                turn = market_corner(ui, spec, fix.position, waypoints[0], following)
            if turn and lift_at is not None and waypoints[0] == lift_at:
                if gap > .8:
                    turn = False
                else:
                    # PL20011: lift on open ground, then only strides in the air (chick_pergola).
                    if budget.reached() or not ui.appear(CHICK_FLIGHT):
                        return None
                    if _taps(ui) % 2:
                        # Live 20:06:12: an odd tap count left the chick in flight under the
                        # canopy, so the lift folded it. Fold first, then lift from the ground.
                        logger.info(f'T05 pl={spec.id}: {_taps(ui)} taps so far, fold before the lift')
                        _flight(ui)
                        last = None
                        settling = Timer(1.2).start()
                        continue
                    logger.info(f'T05 pl={spec.id}: lift in the open at {fix.position} for {target}')
                    waypoints.pop(0)
                    _flight(ui)
                    wall_lift = True
                    blocked, origin, last = 0, None, None
                    speed = 2.7
                    pulses = 0
                    lifted = True
                    settling = Timer(1.6).start()
                    continue
            if turn:
                waypoints.pop(0)
                origin = None
                blocked = 0
        aim = waypoints[0] if waypoints else target[:2]
        if first_seed and pulses and not waypoints:
            previous_aim = first_flight.chest_aim
            aim = first_flight.approach(ui, spec, prior[0], fix, prior_image, last_view, remaining)
            if aim is None:
                return None
            if previous_aim != first_flight.chest_aim:
                logger.info(f'T05 pl=10105: pass the two chests via {aim} from {fix.position}')
                origin, blocked = None, 0
        gap = math.dist(fix.position, aim)
        if first_seed and first_flight.detour and not first_flight.step(
                ui, spec, prior[0], fix, prior_image, last_view, aim):
            return None
        if courtyard and (gap < .2 or not courtyard_step(ui, spec, fix.position, aim)):
            return None
        if spec.id == 10101 and collected == 9 and len(via) == 3:
            from tasks.explore.minigames.chick_market import market_step

            if not market_step(ui, spec, fix.position, aim):
                return None
        if origin is not None:
            moved = math.dist(origin, fix.position)
            gain = math.dist(origin, aim) - gap
            if moved > .65 and gain > .5:
                # Do not learn speed from a collision or a short turn in place.
                speed = max(2.5, min(7.5, (speed + moved / duration) / 2))
            blocked = blocked + 1 if gain < .2 else 0
            # PL10104 09:59-10:00: six seeds on the platform 4.5 m above the ring,
            # each walk stalled against its side. PL20010 12:46: the low roof
            # against the wall under the 216 m row. Take off once at the edge.
            # Wave 9: 20011 13:17:11 stood in the fenced pen under the pergola, 10104 13:24:14
            # behind Guagua and the balcony rail; every stride moved 0 m. Hop once on any stall.
            if (blocked >= 2 and not wall_lift
                    and not (first_seed or courtyard or ledge or west or roof or descending)):
                if budget.reached() or not ui.appear(CHICK_FLIGHT):
                    return None
                if not waypoints and target[2] >= height + 2.5 and gap <= 6.:
                    logger.info(f'T05 pl={spec.id}: blocked {gap:.2f}m below {target} at {fix.position}, '
                                f'lift over the edge')
                else:
                    logger.info(f'T05 pl={spec.id}: held at {fix.position} on the way to {aim}, hop over it')
                _flight(ui)
                wall_lift = True
                blocked, origin, last = 0, None, None
                speed = 2.7
                pulses = 0
                lifted = True
                settling = Timer(1.6).start()
                continue
            if blocked >= 2:
                logger.info(f'T05 pl={spec.id}: stalled at {fix.position}, next waypoint {aim}')
                return None
        heading = bearing(fix.position, aim) - camera - GotoController.CONE_OFFSET
        if budget.reached():
            return None
        # The next group on PL10101 begins 24 m away. Even at walking speed
        # a full 1.8 s pulse fits inside the remaining leg beyond 13.5 m.
        cap = 2.2 if airborne else 1.8 if collected and not waypoints and gap > 13.5 else 1.15
        if (first_flight is not None and collected == 1 and total == 19 and previous_fix is not None
                and not (pulses or via or same_column or airborne or rising)):
            early = first_flight.transfer(ui, spec, prior[0], fix, target, remaining, height)
            if early is None or budget.reached():
                return None
            if early:
                # Only this first long stride uses the aerial cap. Keep
                # the ordinary 1.15s cap on every subsequent correction.
                speed, cap = 2.7, 2.2
        duration = min(.45 if not pulses and not collected else cap, max(.10, (gap - .25) / speed))
        # A low board and an overhead seed can share the same horizontal
        # route. PL10104 also has three same-height seeds just 1.1m apart.
        # Avoid carrying a fast ground stride into a second nearby column.
        crowded = not waypoints and any(
            p[:2] != target[:2] and math.dist(p[:2], target[:2]) <= 1.8 for p in remaining)
        if (not collected and pulses and gap < 5.) or (crowded and not airborne):
            duration = min(duration, max(.10, (gap - .25) / 5.3))
        logger.info(f'T05 pl={spec.id}: {fix.position} -> {aim}, {gap:.2f}m, '
                    f'camera={camera:.0f}, stick={heading:.0f}, duration={duration:.2f}s')
        if camera_check:
            camera_check.sent(fix.position, aim, heading, duration)
        walk_pulse(ui.device, heading, round(duration * 1000))
        pulses += 1
        hover = None
        origin, last = fix.position, None
        settling = Timer(.4).start()
    return None


def _can_change_target(ui, spec, total, collected, budget):
    """Recheck the stopped chick and unchanged score before leaving a blocked column."""
    previous = None
    for _ in ui.loop(skip_first=False, timeout=3.5):
        if budget.reached() or ui.appear(POPUP_CONFIRM) or not _active(ui):
            return False
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (fix.position is None or fix.plane != spec.plane or not fix.local
                or fix.similarity < .68 or fix.inlier < .42 or fix.camera is None
                or _score(ui, total) != collected):
            return False
        if (previous is not None and math.dist(previous.position, fix.position) <= .5
                and abs(angle_diff(previous.camera, fix.camera)) <= 15.):
            return True
        previous = fix
    return False


def _tent_lift(spec, here, available):
    """Take the low stack outside the tent before approaching the roof."""
    if spec.id != 10101 or game_lang() != 'cn' or len(available) != 6:
        return None
    low = [p for p in available if abs(p[2] - here[2]) <= 1.2]
    if len(low) != 1 or not 8. <= math.dist(here[:2], low[0][:2]) <= 15.:
        return None
    stack = sorted(p[2] for p in available if p[:2] == low[0][:2])
    roof = [p for p in available if p[:2] != low[0][:2]]
    if (len(stack) != 3 or stack[0] != low[0][2] or stack[-1] - stack[0] < 4.
            or any(abs(p[2] - stack[-1]) > 1.2 or p[2] - here[2] < 4. for p in roof)):
        return None
    # The pickup at (-345.15,-363.28) is beside the tent. Walking
    # north from there meets the wall before the flight button is used.
    return low[0] if _can_cut_corner(spec, here[:2], low[0][:2]) else None


def _collect(ui, spec, seeds):
    from tasks.explore.minigames.chick_camera import market_camera

    budget = Timer(150).start()
    total = len(seeds)
    # The course starts on foot
    ui._mg_chick_taps = 0
    camera_check = market_camera(ui, spec, total)
    height = spec.pos[2]
    deferred = set()
    retrying = False
    last_column = None
    flight_window = None
    previous_frame = None
    first_flight = None
    lifted = False
    from tasks.explore.minigames.chick_start import CourseCamera

    # 10101's market camera measures its own corrections, keep its reads
    course = CourseCamera(spec.id) if camera_check is None else None
    if spec.id == 10105 and total == 19 and game_lang() == 'cn':
        from tasks.explore.minigames.chick_first_flight import FirstFlight

        first_flight = FirstFlight()
    while seeds:
        if budget.reached() or ui.appear(POPUP_CONFIRM) or not _active(ui):
            return FAILED
        same_frame = previous_frame is not None and ui.device.image is previous_frame
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if fix.position is None or fix.plane != spec.plane or not fix.local or not _steady(fix):
            same_frame = False
            # The opening dialogue can last long enough to force a global fix.
            # Wait for the next local frame before choosing the first destination.
            for _ in ui.loop(skip_first=False, timeout=4.):
                if ui.appear(POPUP_CONFIRM) or not _active(ui):
                    return FAILED
                fix = ui.minimap.update(ui.device.image, rotation=False)
                if fix.position is not None and fix.plane == spec.plane and fix.local and _steady(fix):
                    break
            else:
                return FAILED
        if course is not None:
            course.observe(fix.camera)
        here = (*fix.position, height)
        available = [p for p in seeds if p[:2] not in deferred]
        if not available:
            if retrying:
                return FAILED
            # One return pass only. A detour never counts as a pickup.
            retrying = True
            deferred.clear()
            available = seeds
        # A confirmed ascent can lead straight into a sequence of high seeds.
        # On PL10101 the chick crossed both 112.35 m seeds in the next 20 s.
        collected = total - len(seeds)
        flying = flight_window is not None and not flight_window.reached()
        # PL10101 after the 24m transfer: the next two ground seeds are
        # 7.3m and 7.6m apart. Climbing to the closer elevated route first
        # leaves an isolated low seed below the chick. Finish this level
        # before switching height, with the current column taking priority.
        nearest = min(available, key=lambda p: math.dist(here, p))
        radius = 12. if flying else min(12., math.dist(here, nearest) + 1.)
        level = [p for p in available if collected and abs(p[2] - height) <= 1.2
                 and math.dist(fix.position, p[:2]) <= radius]
        column = [p for p in available if p[:2] == last_column]
        dest = min(column or level or available, key=lambda p: math.dist(here, p))
        if spec.id == 10105 and total == 19 and collected in (11, 12) and not retrying and not deferred:
            from tasks.explore.minigames.chick_course import ledge_target

            dest = ledge_target(ui, spec, fix, seeds, height, last_column, flying, dest)
        lift = None
        if total == 18 and len(available) == 6 and not column and not flying:
            lift = _tent_lift(spec, here, available)
            if lift is not None:
                logger.info(f'T05 pl={spec.id}: approach the stack outside the tent at {lift[:2]}')
                dest = lift
        via = _bypass_pair(spec, fix.position, dest) if collected else []
        if not collected and first_flight is not None:
            opening = first_flight.opening(ui, spec, fix, seeds, dest)
            if opening is False:
                return FAILED
            if opening:
                dest, via = opening
        if spec.id == 10101 and collected == 9 and not via and not flying and not column:
            from tasks.explore.minigames.chick_market import market_transfer

            via = market_transfer(ui, spec, fix, seeds, dest, height, total)
        if not collected and spec.id == 20010 and game_lang() == 'cn' and hasattr(ui, '_has_nav_context'):
            from tasks.explore.minigames.chick_courtyard import opening

            south = opening(ui, spec, fix.position, seeds)
            if south:
                dest, via = south
        if not collected and not via and not flying and first_flight is None:
            from tasks.explore.minigames.chick_start import around_pair

            via = around_pair(ui, spec, fix.position, dest, height) or []
        if (not collected and not via and spec.id == 20011 and game_lang() == 'cn'
                and math.dist(fix.position, (83.13, 712.53)) <= 1.2 and math.dist(dest[:2], (85.68, 713.35)) < .1):
            # Live 10:49:52-10:50:16 and 22:26: from (83.1, 712.5) the chick reached the first
            # seed's column but never scored it (0/25). Both runs that scored it (19:34, 08:43)
            # came up from the south through (83.9, 710.1).
            via = [(83.6, 710.4)]
        lift_at = None
        if spec.id == 20011:
            from tasks.explore.minigames.chick_pergola import pergola_plan

            plan = pergola_plan(spec, here, available, dest, height, flying)
            if plan is not None:
                dest, via, lift_at = plan
                if lift_at is not None:
                    logger.info(f'T05 pl={spec.id}: up to {dest} from the open ground at {lift_at}')
        if via:
            logger.info(f'T05 pl={spec.id}: bypassing transformation pair via {via}')
        ui._mg_chick_passed = ui._mg_chick_flew = None
        count = _pick_up(ui, spec, dest, total, collected, height, budget, via=via, remaining=seeds,
                         airborne=bool(flying and level and not column and not via), same_column=bool(column),
                         rising=bool(flying and column and dest[2] > height + 1.3),
                         previous_fix=fix if same_frame else None, camera_check=camera_check,
                         first_flight=first_flight if collected <= 1 and not (retrying or deferred) else None,
                         hovering=lifted, course=course, lift_at=lift_at)
        # A seed scored right after a flight tap leaves the chick in the air until it lands or folds.
        lifted = count is not None and ui._mg_chick_flew is True
        previous_frame = None
        passed, ui._mg_chick_passed = ui._mg_chick_passed, None
        if count is not None and passed is not None:
            dest = passed
        if first_flight is not None and first_flight.blocked:
            return FAILED
        if count is None and spec.id == 10105 and collected == 1 and not retrying and len(deferred) == 2:
            from tasks.explore.minigames.chick_course import LOW, late_low_seed

            if late_low_seed(ui, spec, seeds, deferred, dest, height, budget):
                dest = LOW
                count = collected + 1
                deferred.remove(dest[:2])
        stack = sorted((p for p in seeds if p[:2] == dest[:2]), key=lambda p: abs(p[2] - height))
        if (count is None and collected and len(seeds) > len(stack)
                and _can_change_target(ui, spec, total, collected, budget)):
            if spec.id == 10106 and game_lang() == 'cn':
                from tasks.explore.minigames.chick_ascent import would_repeat_unverified_lift

                if would_repeat_unverified_lift(spec, seeds, dest, height, total):
                    logger.info('T05 pl=10106: no verified lift to the high columns, ending this attempt')
                    return FAILED
            # PL10101 06:29: one collision on the way back to the low stack
            # left 133 seconds on the clock. Try a different column instead.
            deferred.add(dest[:2])
            flight_window = None
            logger.info(f'T05 pl={spec.id}: still {collected}/{total}, deferring column {dest[:2]}')
            continue
        if count is None and collected >= _tier(spec, 'tier1') and _course_over(ui):
            # Wave 13b 10104 17:11:11: the clock ran out at 14/19 (1★ needs 11), the HUD
            # went and the solver reported a missing seed and left the earned chest.
            logger.info(f'T05 pl={spec.id}: the course ended at {collected}/{total}, claiming the earned tier')
            return _claim_course_tier(ui, spec, collected)
        if count is None or not 1 <= count - collected <= len(stack):
            ui._mg_chick_best = max(_best(ui), collected, count or 0)
            logger.warning(f'T05 pl={spec.id}: no verified seed after {dest} at {collected}/{total}')
            return FAILED
        previous_frame = ui.device.image
        previous_height = height
        for pickup in stack[:count - collected]:
            seeds.remove(pickup)
            height = pickup[2]
        if (column or (lift and count - collected == len(stack))) and height > previous_height + 1.3:
            flight_window = Timer(25.).start()
        elif height < previous_height - 1.3:
            flight_window = None
        last_column = dest[:2]
        # A verified pickup is progress. Only flights without a new seed may add up to the guard.
        _forget_clicks(ui, 'CHICK_FLIGHT')
        ui._mg_chick_best = max(_best(ui), count)
        logger.info(f'T05 pl={spec.id}: seeds {count}/{total}')
        if spec.id == 10105 and count == 16 and total == 19 and deferred and len(seeds) == 3:
            from tasks.explore.minigames.chick_course import return_to_last_stack

            if return_to_last_stack(ui, spec, ui.minimap.result, seeds, dest, height):
                deferred.discard(seeds[0][:2])
                logger.info('T05 pl=10105: eastern pickup confirmed, return to the last stack')
    returned = Timer(1., count=1)
    for _ in ui.loop(skip_first=False, timeout=Timer(8)):
        if ui.is_in_main() and not ui._mg_is_challenge_hud():
            if returned.start().reached():
                from tasks.explore.minigames.rewards import collect_result

                return collect_result(ui, spec, gold=True)
        else:
            returned.clear()
    return FAILED
