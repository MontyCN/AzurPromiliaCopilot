"""Recognise the build challenge and its three separate chest ticks before making a choice."""
import math
import re
import time

import cv2
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.explore.asset import (
    MG_CLOUD_RESULT_EXIT, MG_DRAWER_CHECKED, MG_DRAWER_GOLD, MG_DRAWER_START, MG_LINK_RESULT_HEADER, MG_TOTEM_TITLE,
)
from assets.explore.totem.asset import MG_TOTEM_CHECK, MG_TOTEM_END, MG_TOTEM_PAUSED, MG_TOTEM_PLACE
from module.base.button import ClickButton, get_button
from module.base.lang import game_lang
from module.device.control import TouchBuilder
from module.ocr.ocr import Ocr
from tasks.explore.minigames.look_time import EXIT_AGAIN, older_by
from tasks.map.world.world import FAILED


def _first_row_top(ui):
    """
    Where the first reward row of the drawer starts. It sits at 308 on a CN drawer; a JP description wraps to more
    lines, the rows sit lower, and the gold chest of the first row, 8 px below the tick, tells where.
    """
    if game_lang() == 'jp':
        gold = get_button(MG_DRAWER_GOLD).match(ui.device.image)
        if gold:
            return gold.area[1] - 8
    return 308


def checked_rewards(ui):
    if ui.is_in_main() or ui.appear(POPUP_CONFIRM):
        return None
    if not ui.appear(MG_TOTEM_TITLE) or not ui.appear(MG_DRAWER_START):
        return None
    top = _first_row_top(ui)
    rows = ui.match_multi(MG_DRAWER_CHECKED, search=(820, top - 26, 866, top + 98))
    tiers = []
    for row in rows:
        x, y = row.area[:2]
        index = round((y - top) / 32)
        if (index not in (0, 1, 2) or index in tiers or abs(x - 835) > 4
                or abs(y - top - index * 32) > 4):
            return None
        tiers.append(index)
    return tuple(sorted(tiers))


def inspect_totem(ui):
    previous = None
    for _ in ui.loop(skip_first=False, timeout=7.):
        if ui.appear(POPUP_CONFIRM):
            return None
        tiers = checked_rewards(ui)
        if tiers is not None and tiers == previous:
            return tiers
        previous = tiers
    return None


OCR_STACK_CURRENT = Ocr((1097, 79, 1152, 140), name='OCR_STACK_CURRENT')
OCR_STACK_MAX = Ocr((1180, 82, 1247, 136), name='OCR_STACK_MAX')
OCR_STACK_SCORE = Ocr((731, 391, 784, 420), name='OCR_STACK_SCORE')
OCR_STACK_RESULT = Ocr((700, 488, 783, 521), name='OCR_STACK_RESULT')
# The five-digit score beside the height bar at the bottom left counts the carvings that stayed on the
# tower (10223 09:20: 00001 -> 00002 on the GOOD of the 4th throw). The top-right 03/17 counts throws.
OCR_STACK_STACKED = Ocr((118, 606, 280, 654), name='OCR_STACK_STACKED')


def running(ui):
    return not ui.appear(POPUP_CONFIRM) and ui.appear(MG_TOTEM_CHECK) and ui.appear(MG_TOTEM_PLACE)


def close_paused_challenge(ui):
    """The same explicit pause screen appears in the stack, link and cloud challenges."""
    if ui.appear(POPUP_CONFIRM) or not ui.appear(MG_TOTEM_PAUSED) or not ui.appear(MG_TOTEM_END):
        return False
    return ui.appear_then_click(MG_TOTEM_END, interval=2.)


def _moonlit_owl(image, x, y):
    """A blue-grey carved owl beneath the bird, lit from above at night."""
    # PL10219 after the seventh drop: only 27–34% of the carving
    # remained dark. Check the relief, not just a patch of blue sky.
    body = image[y + 24:y + 136, x - 30:x + 30]
    light = cv2.cvtColor(body, cv2.COLOR_RGB2GRAY)
    brow = light[:8, 17:43].mean()
    face = light[16:25]
    bridge = face[:, 20:40].mean()
    eyes = max(face[:, :16].mean(), face[:, 44:].mean())
    chin = light[32:48, 17:43].mean()
    belly = light[64:88, 17:43].mean()
    base = light[96:108, 17:43].mean()
    red, green, blue = body[64:88, 17:43].mean(axis=(0, 1))
    return (brow > bridge + 18 and bridge > eyes + 16 and 124 < belly < 178
            and belly > chin + 40 and belly > base + 55
            and 8 < blue - green < 46 and 8 < green - red < 46)


def _stone_on_sky(below):
    """
    PL10219 10:52 (wave 7b): from the 11th throw the bird carried a narrow grey stone owl. Its column under the
    head was 29-40% dark stone and the rest blue night sky (light pixels about (95,140,180)); the carving
    check needed a warm face, so the head was dropped on 60 of 120 frames and no flight could be fitted for
    a minute. A bird without a carving leaves the same column all sky.
    14:42 (wave 11): at the top of the right turn by day, wings spread, the lit grey rabbit carving and pale sky
    read 36% dark with light pixels (150,167,178); the head was dropped on every pass over the turn, no track
    started before the turn, and the 12th throw never went out (8 of 11 had stacked).
    """
    dark = below.max(axis=2) < 110
    light = below[~dark].astype('int16')
    return bool(.28 <= dark.mean() <= .45 and len(light)
                and 20 <= light[:, 2].mean() - light[:, 0].mean() <= 120
                and light[:, 1].mean() - light[:, 0].mean() >= 10)


def carrier(image):
    """Follow the gold bird's head above the sculpture, independent of the wing animation."""
    if getattr(image, 'shape', ()) != (720, 1280, 3):
        return None
    hsv = cv2.cvtColor(image[:260, 380:920], cv2.COLOR_RGB2HSV)
    hits = []
    # At dusk the bright wing tip can connect to the head; the narrower hue
    # range separates them. At night the head can shrink to 411 pixels.
    for lower, minimum in (((9, 66, 163), 385), ((15, 88, 162), 425)):
        mask = cv2.inRange(hsv, lower, (29, 185, 255))
        _, _, stats, centres = cv2.connectedComponentsWithStats(mask)
        for (x, y), (_, _, w, h, area) in zip(centres[1:], stats[1:].tolist()):
            if not (16 <= w <= 29 and 28 <= h <= 43 and minimum <= area <= 720
                    and area >= .52 * w * h and 10 <= y <= 210):
                continue
            x, y = round(x) + 380, round(y)
            if not 426 <= x <= 870:
                continue
            below = image[y + 28:y + 97, x - 20:x + 20]
            dark = (below.max(axis=2) < 110).mean()
            # PL10220: sunlight left only 27–30% of the statue in shadow for
            # the first 36 s. Require both the shadow and the lit wooden face.
            if dark <= .40:
                red, green, blue = cv2.split(below.astype('int16'))
                warm = (red > 150) & (red - green > 25) & (green - blue > 12)
                if dark < .17:
                    continue
                if warm.mean() < .46 and not (
                        game_lang() == 'cn' and 18 <= w <= 23 and 30 <= h <= 38
                        and (_moonlit_owl(image, x, y) or _stone_on_sky(below))):
                    continue
            if hits and math.dist(hits[0], (x, y)) > 4:
                return None
            hits.append((x, y))
    return hits[0] if hits else None


def crossing_delay(previous, sample, lag):
    """Use both coordinates of the figure-eight trajectory to distinguish opposite passes."""
    if previous is None:
        return None
    t0, x0, y0 = previous
    t, x, y = sample
    dt = t - t0
    if not .09 <= dt <= .95 or not .0 <= lag <= 1.05:
        return None
    # PL10220 swings from x=457 to x=832 in about 1.95 seconds. At the same
    # horizontal position the bird travels out on the high arc and back on the low arc.
    offset = x - 645
    if not 45 <= abs(offset) <= 205 or abs(x - x0) > dt * 340 + 28:
        return None
    if abs(offset) >= 173:
        # Near the turn, horizontal speed is close to zero. Use the bird's
        # downward motion, e.g. (788,64) -> (840,124) on the first PL10220 block.
        # Two observations can straddle the turn with nearly identical x.
        # Reject a jump from another object or an implausibly fast vertical change.
        if (x0 - 645) * offset <= 0 or not 12 <= y - y0 <= dt * 250 + 15:
            return None
        phase = math.asin(max(-1., min(1., (y - 115.) / 65.))) / 2.
        angle = math.pi / 2 - phase
    elif y >= 112 and abs(x - x0) >= 8 and offset * (x - x0) < 0:
        angle = math.asin(abs(offset) / 188.)
    else:
        return None
    # Account for the measured age of this frame and the forward carry of a falling block.
    delay = angle * 3.9 / (2 * math.pi) - lag
    # All three immediate releases (0–1 ms) in the 07:17 round missed.
    # Wait for the next pass if the planned release is already due.
    return delay if .018 <= delay <= .52 else None


def _right_arc(previous, sample, interval, delay, waited):
    """Choose a right-hand turn with enough time left for a controlled release."""
    # 10219/10221: all seven releases from the left missed. On the
    # right, a slow sample could put the statue beyond the centre by
    # the time the tap landed. Don't carry an expired prediction.
    if previous is None or sample[1] < 818 or interval > .42 or delay < .10:
        return False
    # Prefer the approach to the turn. If that frame repeatedly falls
    # between captures, allow a later pass with the same timing checks.
    return waited >= 10. or (sample[1] - previous[1] >= 16 and sample[2] - previous[2] <= 205 * interval)


def _right_approach_delay(previous, sample, interval):
    """Use horizontal motion when the head has just rounded the top of the right arc."""
    if previous is None or not .22 <= interval <= .42:
        return None
    before, x0, y0 = previous
    now, x, y = sample
    dt = now - before
    if not (.18 <= dt <= .55 and 685 <= x0 <= 778 and 810 <= x <= 829
            and 40 <= x - x0 <= dt * 340 + 28 and abs(y - y0) <= 15):
        return None
    # PL10219: x=762 -> 821 and 703 -> 827 changed y by only +9 and -11.
    # The head followed x=649+191*cos(a), y=123-58*sin(2a). Verify
    # both observations on the outbound branch and their elapsed phase.
    phases = []
    for px, py in ((x0, y0), (x, y)):
        phase = math.acos((px - 649.) / 191.)
        if abs(py - (123. - 58. * math.sin(2. * phase))) > 10.:
            return None
        phases.append(phase)
    seconds = 3.9 / (2 * math.pi)
    if abs((phases[0] - phases[1]) * seconds - dt) > .125:
        return None
    # The next centre crossings in the two uninterrupted passes were
    # 1.290s and 1.218s away. Keep the existing right-side carry and cap.
    delay = (math.pi / 2 + phases[1]) * seconds - .75 * interval - .50
    return delay if .10 <= delay <= .52 else None


def stack_count(ui, total):
    # Crop inside the right-hand bevel. At x=1158 the first '01' read as '011'.
    text = OCR_STACK_CURRENT.ocr_single_line(ui.device.image).strip()
    if not text.isdecimal():
        # the bevel of the box can be read as a glyph before the digits (品0 for 00, live on JP)
        text = re.sub(r'\D', '', text)
    if not text.isdecimal() or len(text) > 2 or int(text) > total:
        return None
    if OCR_STACK_MAX.ocr_single_line(ui.device.image).strip() != str(total):
        return None
    return int(text)


def _result_exit(image):
    """The stack panel places the header 32px higher and the exit 35px lower than Link."""
    if getattr(image, 'shape', ()) != (720, 1280, 3):
        return None
    header = get_button(MG_LINK_RESULT_HEADER).match(image, search=(545, 142, 735, 185))
    if not header:
        return None
    door = get_button(MG_CLOUD_RESULT_EXIT).match(image, search=(346, 578, 432, 657))
    if not door:
        return None
    return ClickButton(door.button, name='T16_RESULT_EXIT')


def _stack_score(image, total):
    # PL10220: current score 6, historical best 7, blocks stacked 6/10.
    # Reward ticks persist across runs, so neither the middle row nor ticks
    # establish that this particular round earned gold.
    score = OCR_STACK_SCORE.ocr_single_line(image).strip()
    stack = OCR_STACK_RESULT.ocr_single_line(image).replace(' ', '')
    pair = re.fullmatch(r'([0-9]{1,2})[/／]([0-9]{1,2})', stack)
    if not pair or not re.fullmatch(r'[0-9]{1,2}', score):
        return None
    found = int(score)
    if int(pair[1]) != found or int(pair[2]) != total or found > total:
        return None
    return found


def _finish_stack(ui, spec, total):
    """Wait for two matching scores, exit once, then verify the world before approaching any rewards."""
    from tasks.explore.minigames.rewards import collect_result

    previous = None
    exited = False
    again = Timer(EXIT_AGAIN)
    gold = False
    score_seen = 0
    for _ in ui.loop(skip_first=False, timeout=20.):
        if ui.appear(POPUP_CONFIRM):
            return FAILED
        if ui.is_in_main():
            # A lower result still leaves its chests by the tower (10224 12:32: 宝箱 beside 拆除 after 6/14).
            # Open them: they mark the challenge done even when gold must wait for another round.
            if not exited:
                return FAILED
            from tasks.explore.minigames.totem_demolish import remember_stack

            before = getattr(ui, 'chest_count', 0)
            result = collect_result(ui, spec, gold=gold)
            after = getattr(ui, 'chest_count', 0)
            opened = after - before if isinstance(after, int) and isinstance(before, int) else 0
            # The round ended: keep its score, how many chests it opened and the region's panel count.
            remember_stack(ui, spec, score_seen, opened=opened)
            return result
        if exited:
            if again.reached() and (door := _result_exit(ui.device.image)):
                ui.device.click(door)
                again.reset()
            continue
        door = _result_exit(ui.device.image)
        if door is None:
            previous = None
            continue
        score = _stack_score(ui.device.image, total)
        if score is not None and score == previous:
            goal = spec.target_3star_score
            gold = goal is not None and 0 < goal <= score
            logger.info(f'T16 pl={spec.id}: stack result {score}/{total}, gold requires {goal}, earned={gold}')
            score_seen = score
            ui.device.click(door)
            exited = True
            again.reset()
        previous = score
    return FAILED


def standing_tower(ui):
    """
    (tower, chest): an earlier round's tower stands (its exact 拆除 row), a chest row is in reach.
    Wave cl 12-15: 10224 read the chest row as '2宝箱' (its icon), 10223 showed only 拆除 with the chest 4 m off.
    """
    from tasks.explore.minigames.runner import OCR_MG_INTERACT

    if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or getattr(ui.device.image, 'shape', None) != (720, 1280, 3):
        return False, False
    texts = [(row.ocr_text or '').strip() for row in OCR_MG_INTERACT.detect_and_ocr(ui.device.image)]
    return '拆除祖赞卡之梯' in texts, any('宝箱' in t for t in texts)


class LeadSearch:
    """
    Shift the fitted release by the stacked score's answer, throw by throw.
    PL10219 on 12-15: at the same fitted timing (tau .91-.93 from the right turn) 10:51 stacked 5 of 11 and
    12:51 none of 12; the 12:51 carvings fell right of the stump at x 640 (released early for that view).
    The timing transfers between visits only up to an offset, so search it on the live score: after a miss
    try later first, then earlier, widening; keep an offset while it stacks, search again after two misses.
    """
    STEPS = (.08, .16, -.08, .24, -.16, .32)

    def __init__(self):
        self.offset = 0.
        self.base = 0.
        self.steps = iter(self.STEPS)
        self.stacked = 0
        self.locked = False
        self.misses = 0

    def observe(self, text):
        digits = re.sub(r'\D', '', text or '')
        if len(digits) != 5:
            return
        now = int(digits)
        hit = now > self.stacked
        self.stacked = now
        if hit:
            self.locked, self.misses = True, 0
            return
        self.misses += 1
        if self.locked and self.misses < 2:
            return
        if self.locked:
            self.locked, self.base, self.steps = False, self.offset, iter(self.STEPS)
        step = next(self.steps, None)
        if step is not None:
            self.offset = self.base + step


def play_totem(ui, spec):
    """Place a block only after the previous drop has advanced the visible counter."""
    from tasks.explore.minigames.totem_phase import CarrierTrack
    from tasks.explore.minigames.totem_pillow import PillowTrack
    from tasks.explore.minigames.totem_top import TowerTop

    total = int(spec.parsed_params().get('TargetMaxCount', 0))
    if not 1 <= total <= 20:
        return FAILED
    verify_resume = spec.type == 16 and game_lang() == 'cn'
    track = (CarrierTrack.for_board(spec) or PillowTrack.for_board(spec)) if verify_resume else None
    lead = LeadSearch() if track is not None else None
    # The fitted right turn replaces the older single-pair timings and their tower shift.
    prefer_right = verify_resume and spec.id in (10219, 10221) and track is None
    tower = TowerTop.for_board(spec) if verify_resume and track is None else None
    ready_at = None
    count = 0
    ready = False
    last_count = None
    previous = None
    frame_start = time.monotonic()
    opening = Timer(3.).start()
    # Seconds a throw waits for a planned release, less once one was not to be had
    patience = 25.
    # The flight of the bird is fitted on looks about .3 s apart
    ui.device.screenshot_interval_set(.3)
    try:
        for _ in ui.loop(skip_first=False, timeout=total * 15 + 40):
            now = time.monotonic()
            interval = now - frame_start
            frame_start = now
            if ui.appear(POPUP_CONFIRM):
                return FAILED
            # The world HUD still shows for a moment after START while the drawer closes (live on JP)
            if ui.is_in_main() and opening.reached():
                return FAILED
            if not running(ui):
                previous = last_count = None
                if track is not None:
                    track.reset()
                if verify_resume:
                    # The pause panel can disappear and return after just
                    # two HUD frames. Never carry the old count across it.
                    ready = False
                if ui.handle_guide_card(interval=1.):
                    frame_start = time.monotonic()
                continue
            if verify_resume and ready and interval > .95:
                # The carrier samples cannot span a slow capture either.
                # Reconfirm the current attempt before tracking another arc.
                ready = False
                previous = last_count = None
                if track is not None:
                    track.missed()
            if not ready:
                seen = stack_count(ui, total)
                if seen == last_count == count:
                    ready = True
                    if ready_at is None:
                        ready_at = time.monotonic()
                    stacked = (OCR_STACK_STACKED.ocr_single_line(ui.device.image).strip()
                               if count and getattr(ui.device.image, 'shape', None) == (720, 1280, 3) else '')
                    logger.info(f'T16 pl={spec.id}: verified {count}/{total} on the stack HUD'
                                + (f', stacked {stacked}' if stacked else ''))
                    if lead is not None and count:
                        lead.observe(stacked)
                        logger.info(f'T16 pl={spec.id}: release offset {lead.offset:+.2f}s')
                    ui.device.stuck_record_clear()
                last_count = seen
                frame_start = time.monotonic()
                continue
            image = ui.device.image
            point = carrier(image) if track is None else track.find(image)
            if (verify_resume and ready_at is not None and now - ready_at > patience
                    and running(ui) and image is ui.device.image):
                # 14:42 (wave 11) and 10:52 (wave 7b): no fitted flight for a minute before the 12th throw and the
                # game watchdog ended the round. A round played to its end counts on the panel whatever the stack
                # (coordinator 12-15): after a while without a planned release, throw anyway.
                logger.info(f'T16 pl={spec.id}: no planned release for {patience:.0f} s, '
                            f'throwing {count + 1}/{total} anyway')
                delay = 0.
                patience = 10.
            elif point is None or interval > .95:
                previous = None
                if track is not None:
                    track.missed()
                continue
            else:
                delay = None
            if delay == 0.:
                press = TouchBuilder(ui.device)
                press.down(1039, 531).commit().wait(45).up().commit().send()
                count += 1
                if track is not None:
                    track.reset()
                if count == total:
                    return _finish_stack(ui, spec, total)
                previous = last_count = None
                ready_at = None
                ready = False
                frame_start = time.monotonic()
                continue
            # All leads were measured on a picture PICTURE_AGE old: count from when this one would have been that old
            due = now + older_by(ui.device)
            sample = (due - interval / 2, *point)
            # PL10220: daytime samples put the acquisition delay near .75 of
            # an interval. Both left-to-right throws landed right of the base,
            # so allow an extra .13s of carry from that side.
            before = previous
            if track is not None:
                delay = track.observe(point, due, interval)
                if delay is None:
                    continue
                logger.info(f'T16 pl={spec.id}: approach from {track.pending[0]}, '
                            f'fit error {track.pending[1]:.1f}px over {len(track.samples)} samples')
            else:
                delay = crossing_delay(before, sample, min(.40, .75 * interval) + (.63 if point[0] < 645 else .50))
            previous = sample
            if prefer_right:
                if delay is None:
                    delay = _right_approach_delay(before, sample, interval)
                elif not _right_arc(before, sample, interval, delay, now - ready_at):
                    continue
            if tower is not None:
                revised = tower.observe(ui.device.image, count, before, sample, interval, delay)
                if revised != delay:
                    logger.info(f'T16 pl={spec.id}: tower left of centre, release {delay:.3f}s -> {revised:.3f}s')
                delay = revised
            if delay is None:
                continue
            if track is not None:
                if not running(ui) or image is not ui.device.image:
                    return FAILED
                delay += lead.offset
                delay += due - time.monotonic()
                if delay < .04:
                    track.missed()
                    continue
            else:
                delay = max(0., delay + due - now)
            logger.info(f'T16 pl={spec.id}: carrier {point}, interval={interval:.3f}s delay={delay:.3f}s')
            press = TouchBuilder(ui.device)
            if delay:
                press.wait(round(1000 * delay))
            press.down(1039, 531).commit().wait(45).up().commit().send()
            count += 1
            if track is not None:
                track.reset()
            if count == total:
                # The last in-game counter stayed at 09/10 until the score animation.
                # Give that animation its own timeout even after a slow final release.
                return _finish_stack(ui, spec, total)
            previous = last_count = None
            ready_at = None
            ready = False
            frame_start = time.monotonic()
    finally:
        ui.device.screenshot_interval_set()
    return FAILED
