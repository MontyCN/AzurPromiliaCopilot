"""
星结: catch the wild kibo near the player.

How it goes on the Android client (CN 1.0.1, 1280x720, found live on 2026-12-02):

- The star-link button of the world HUD, the selected 星结卡 with its count, enters star-link mode at once,
  with or without a kibo near. The world HUD hides (no spiral menu, no minimap), so it is not page_main.
- Star-link mode: the cards in a column on the left, weakest first, the selected one drawn bigger with its
  count under each card; the throw button 长按瞄准 at the bottom right; a red X leaves the mode. The crosshair
  is the centre of the screen.
- Aim: hold the throw button. The camera turns with the offset of the finger from where it went down, about
  AIM_GAIN px of scene per px of finger, settled within 0.4 s, and turns back when the finger does.
- With the crosshair on a kibo its success rate shows above the crosshair in white (「100%」) with a coloured
  arc around it. The rate lingers a moment after the crosshair left the kibo, a lock is confirmed on a still
  camera before throwing.
- Releasing throws. A miss costs nothing, the card comes back and the mode stays. A hit plays the star-link
  for ~6 s and leaves the mode by itself. A new species then shows its showcase (name, level, NEW,
  一键放生 / 选择小屋 / 查看详情), closed by tapping the blank area; a species caught before shows a StarLink
  banner (星结成功！) on the world HUD that turns into a notice: Lv.9 嘟噜, 奇波星结进度 3/5, +50.
- Riding a mount works the same, the throw button sits 35 px further left.
"""
import re
import time
from dataclasses import dataclass

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.page.asset import MAIN_GOTO_MENU
from assets.kibo.card.asset import CARD_BIG, CARD_SMALL
from assets.kibo.catch.asset import (
    CATCH_NOTICE, GET_PET_CHECK, GET_PET_CLOSE, LOCK_BONUS, STARLINK_CHECK, STARLINK_ENTER, STARLINK_EXIT,
    STARLINK_SUCCESS)
from module.base.button import ClickButton, get_button
from module.base.words import has_any_word
from module.device.control import TouchBuilder
from module.ocr.ocr import Digit, Ocr
from tasks.base.ui import UI
from tasks.kibo.card import FAMILIES
from tasks.kibo.keywords import KiboSpecies
from tasks.kibo.plate import guard_plates
from tasks.kibo.progress import LIMIT, lock_progress

# Where the throw button is held, the centre of its glyph; riding a mount it is at (1023, 526). The attack button of the
# world HUD lies under all of it: knocked out of the mode between the frame and the press she attacked the kibo (12-23
# 12:47, 木兜兜 Lv.61, 12 hits), and a press at the edge, (1085, 543), attacks as well (12-23 13:42, nobody near). The
# page of the browser client looks once more right before the touch, see AimHold.down()
THROW_POINT = (1057, 527)
# Seconds the finger stays down without a throw or a change of the rate. Every frame of the aim is checked for the mode,
# so this only ends a sweep that finds nothing: of 192 throws in the logs up to 12-23, 46 came later than 8 s after the
# press (nearly all by the sweep), 19 later than 25 s
AIM_DOWN_SECONDS = 25
# Knocked out of star-link mode this many times in a row by one kibo: it is left alone, the next try ends the same way
KNOCK_OUTS = 3
# Screenshots a press is tried from while the page of the browser client does not see the throw button in the video, or
# gets no new frame (1.5 s each)
AIM_PRESSES = 3
# Times a kibo that walked out of the crosshair before the release is looked for again in one aim, the first one too
AIM_LOCKS = 2
# px of scene the camera turns per px the finger moves while the throw button is held, across and up / down
AIM_GAIN = 4.1
AIM_GAIN_Y = 4.0
# The crosshair, the centre of the screen
CROSSHAIR = (640, 360)
# The success rate of the target under the crosshair, white text above it
RATE_AREA = (580, 300, 660, 345)
# White pixels of the rate, ~310-340 with a target locked, < 150 without or while it fades out;
# bright sky/clouds flood RATE_AREA (3600 px) with >1400 white pixels and must not register as a lock
RATE_WHITE = 200
RATE_WHITE_MAX = 1400


class OcrRate(Ocr):
    def pre_process(self, image):
        # White digits over the scene, a fading rate is grey and reads as nothing
        _, mask = cv2.threshold(image.min(axis=2), 215, 255, cv2.THRESH_BINARY_INV)
        return cv2.cvtColor(mask, cv2.COLOR_GRAY2RGB)

    def format_result(self, result):
        """
        Returns:
            float: Success rate in percent, 0 if unreadable. 「100%」, 「48.3%」
        """
        res = re.search(r'(\d{1,3}(?:\.\d)?)', result.replace(',', '.'))
        if res is None:
            return 0.
        rate = float(res.group(1))
        return rate if rate <= 100 else 0.


OCR_RATE = OcrRate((560, 296, 670, 348), name='OCR_STARLINK_RATE')
# Name of the kibo on its showcase, e.g. 嘟噜
OCR_GET_PET_NAME = Ocr((125, 64, 265, 98), name='OCR_GET_PET_NAME')
# Level and name on the notice of a catch, e.g. Lv.9 嘟噜
OCR_CATCH_NOTICE_NAME = Ocr((110, 382, 350, 410), name='OCR_CATCH_NOTICE_NAME')
# Top-center system flyTip / toast band (covers standard flyTip y=100..145 and stacked notices down to y=260)
OCR_STARLINK_TOAST_AREA = (320, 95, 960, 260)
BOX_FULL_KEYWORDS = ('奇波小屋已满', '整理奇波小屋', '小屋已满', '奇波小屋容量已满')


# ms of still camera before the selection is read: the rate shows a few hundred ms after the crosshair came near
AIM_SETTLE = 500
# Small finger moves for the aim assist, px from where the finger is, and ms after each: a few px each way, the
# camera turns ~4 px of scene per px
AIM_NUDGE = ((4, 0), (8, 0), (4, 0), (0, 0), (-4, 0), (-8, 0), (-4, 0), (0, 0), (0, 4), (0, 8), (0, 4), (0, 0))
AIM_NUDGE_WAIT = 120
# The release while the finger moves (AimHold.release_moving, wild throws after AimHold.jitter(); bosses are released
# still): 16 moves of 4 px back and forth, a quarter of a second
AIM_RELEASE_STEPS = 16
AIM_RELEASE_STEP = 4
# Moves of AimHold.jitter() before a wild throw, ~1 s: live 12-17 the selected kibo hung 80-150 px off a still
# crosshair, the card flew past and the kibo woke and fought (card used up)
AIM_ADSORB_STEPS = 60
# Finger px between two probes of the selection, and how far from where it was found its edge is looked for
AIM_STEP = 6
AIM_REACH = 72
# Finger offsets tried for a release that throws at nothing, and the red X that shows while the button is held
AIM_CANCEL = ((0, 0), (-110, 0), (110, 0), (0, -110))
AIM_CANCEL_X = (151, 274)
# The crosshair is on the body of a kibo when the body point under its plate is this close, px
AIM_ON = 10
# A plate farther than this from where the last one was is another kibo, px
AIM_SAME = 120
# Where the throws at one kibo go, screen px from the body point under its plate: a miss costs nothing (the card
# comes back) and the kibo stays, so each throw tries the next point: lower first (the plate floats above the
# body, a throw at the plate passes over it), then left / right, then wider
AIM_PATTERN = [(0, 0), (0, 14), (0, 28), (-14, 14), (14, 14), (0, -14), (-24, 28), (24, 28)]
# Retry offsets for hovering/flying plate-less kibos (`use_plates=False`): probe up & sideways, not strictly down
AIM_PATTERN_FLY = [(0, 0), (0, -12), (-12, -8), (12, -8), (0, 12)]
# Minimum catch rate (%) before `card='cheapest'` steps up to a stronger non-boss card (white/green/blue only).
# A throw that fails wakes the kibo: it fights or runs and is rarely in reach for a second card (live 12-17: a Lv.22
# kibo asleep, white 7.8 %, green 52.2 % missed, then it fought and left; production 12-10..16: 10 kibo escaped at
# 40-87 %). Finding a kibo costs minutes, a blue card a little home production: step up below 60 %
WILD_MIN_RATE = 60.0
# Non-boss card colour tiers eligible for automatic cheapest-mode step-up (NEVER purple/gold/chromatic).
# Up to 5 slots exist (`white` + 2 `green` + 2 `blue`), requiring up to 4 upgrades from slot 0 to slot 4.
NON_BOSS_FAMILIES = ('white', 'green', 'blue')
MAX_WILD_CARD_UPGRADES = 4


class AimHold:
    """
    The finger on the throw button while aiming: the camera turns with its offset from where it went down.

        hold = AimHold(self.device, THROW_POINT)
        hold.down()
        hold.move((40, -12), wait=500)
        hold.release()  # throws
        hold.cancel()   # throws nothing
    """

    def __init__(self, device, origin):
        self.device = device
        self.origin = origin
        self.point = origin
        self.builder = TouchBuilder(device, contact=3)

    @property
    def offset(self):
        return self.point[0] - self.origin[0], self.point[1] - self.origin[1]

    def _send(self):
        self.builder.send()
        self.device.stuck_record_clear()

    def down(self, on=None, off=None):
        """
        Args:
            on: The throw button. In the browser client the page looks for it in the video once more right before the
                touch; over ADB and in the native Bilibili client the last screenshot has to do
            off: Of the world HUD: the page takes the finger up when it shows

        Returns:
            bool: False if nothing was pressed
        """
        self.point = self.origin
        if on is not None and hasattr(self.device, 'touch_down_on'):
            down = self.device.touch_down_on(*self.origin, on, off=off, contact=self.builder.contact)
            self.device.stuck_record_clear()
            return down
        self.builder.down(*self.origin).commit().wait(30)
        self._send()
        return True

    def settle(self):
        # A finger that moves right after it went down
        self.builder.wait(250)
        self._send()

    def _move_to(self, target, wait=0):
        # Small steps, a jump of the finger turns the camera in a jerk
        target = (int(np.clip(target[0], 0, 1279)), int(np.clip(target[1], 0, 719)))
        x0, y0 = self.point
        distance = np.hypot(target[0] - x0, target[1] - y0)
        steps = max(int(distance // 12), 1)
        for i in range(1, steps + 1):
            t = i / steps
            self.builder.move(x0 + (target[0] - x0) * t, y0 + (target[1] - y0) * t).commit().wait(15)
        if wait:
            self.builder.wait(wait)
        self._send()
        self.point = target

    def move(self, offset, wait=0):
        """
        Args:
            offset (tuple): Finger px from where it went down, the finger stays right of the card column
            wait (int): ms to wait after the move
        """
        x = int(np.clip(self.origin[0] + offset[0], 700, 1272))
        y = int(np.clip(self.origin[1] + offset[1], 200, 712))
        self._move_to((x, y), wait=wait)

    def release(self):
        self.builder.up().commit()
        self._send()

    def release_moving(self, direction=(1, 0), steps=AIM_RELEASE_STEPS, step=AIM_RELEASE_STEP):
        """
        Release while the finger still moves: the aim assist of the game (准心吸附, mobile strength 3: capture within
        190 UI px, minInput 0.02) only pulls the crosshair onto a target while there is input, a finger held still
        releases the plain crosshair ray. The finger shakes along `direction` around where it is, one move per
        frame of the game (16 ms), so it gives input without turning the camera away, and lifts at the start point.

        Args:
            direction (tuple): Way to shake, e.g. towards the aimed point
            steps (int): Moves before the release, even
            step (float): px of each move
        """
        dx, dy = direction
        norm = float(np.hypot(dx, dy)) or 1.
        dx, dy = dx / norm * step, dy / norm * step
        x, y = self.point
        for i in range(steps):
            sign = 1 if i % 2 == 0 else 0
            self.builder.move(x + dx * sign, y + dy * sign).commit().wait(16)
        self.builder.up().commit()
        self._send()

    def jitter(self, steps=AIM_ADSORB_STEPS, step=AIM_RELEASE_STEP):
        """
        Small moves back and forth where the finger is, one per frame of the game: input for the aim assist
        (准心吸附 pulls the crosshair onto a kibo within ~127 px only while the finger moves), the camera stays.
        """
        x, y = self.point
        for i in range(steps):
            dx = step if i % 4 == 0 else (-step if i % 4 == 2 else 0)
            dy = step if i % 4 == 1 else (-step if i % 4 == 3 else 0)
            self.builder.move(x + dx, y + dy).commit().wait(16)
        self.builder.move(x, y).commit()
        self._send()

    def cancel(self):
        # Back to where the finger went down and up there: the camera turns back to where it was and the card flies
        # at nothing, it comes back to the column (「奇特的星结卡 x1」), a throw at nothing costs no card.
        # Releasing on the red X instead leaves the camera turned far up and left, the drag there turns it.
        # With a kibo under the crosshair there it is a real throw: KiboCatchUI.aim_cancel() looks first
        self._move_to(self.origin, wait=300)
        self.release()

    def cancel_x(self):
        self._move_to(AIM_CANCEL_X, wait=300)
        self.release()


def aim_sweep(left=300, right=210, step=15, rows=(0, 24, -24)):
    """
    Finger offsets of the aim, one continuous stroke: from straight ahead to the right on the horizon row,
    back across to the left on the lower row (for ground kibo close to the feet), back to the middle along
    the left horizon, then across the upper row (for tall or uphill kibo above the horizon) and back to `(0, 0)`.
    The finger stays on the screen: from the throw button it reaches ~210 px to the right and ~300 px to the
    left, the camera turns ~4 px of scene per px, which with the width of the screen covers ~200 degrees.

    Yields:
        tuple[int, int]: (dx, dy) px from where the finger went down
    """
    if len(rows) == 2:
        top, low = rows
        for dx in range(0, right + 1, step):
            yield dx, top
        for dx in range(right, -left - 1, -step):
            yield dx, low
        for dx in range(-left, 1, step):
            yield dx, top
        return
    mid, low, high = rows[0], rows[1], rows[2]
    back_step = min(step * 2, 30)
    for dx in range(0, right + 1, step):
        yield dx, mid
    for dx in range(right, -left - 1, -step):
        yield dx, low
    for dx in range(-left, 1, step):
        yield dx, mid
    for dx in range(0, right + 1, step):
        yield dx, high
    for dx in range(right - back_step, 0, -back_step):
        yield dx, high
    for dx in range(0, -left - 1, -step):
        yield dx, high
    for dx in range(-left, 0, back_step):
        yield dx, mid
    yield 0, mid


def boss_aim_sweep(left=160, right=160, step=20):
    """
    Fast, dense crosshair aim sweep for plate-less WorldBoss / elite catches (~10 s max): starts with a tight
    ring around straight ahead (after FIGHT_LOCKON centers the boss), then sweeps horizontally across mid
    and elevated rows at 20 px steps so flying bosses (`森彩灵蝶`, `怯影之翼`) are never stepped over.

    Yields:
        tuple[int, int]: (dx, dy) finger px from throw button origin
    """
    near = [
        (0, -18), (0, 24), (20, 0), (-20, 0),
        (20, -18), (-20, -18), (20, 24), (-20, 24),
    ]
    for pt in near:
        yield pt
    for dy in (0, -18):
        for dx in range(40, right + 1, step):
            yield dx, dy
        for dx in range(-40, -left - 1, -step):
            yield dx, dy
    yield 0, 0


def wild_fly_sweep(left=192, right=192, step=24):
    """
    Fast, dense serpentine 4-elevation crosshair sweep for plate-less (`behaviorType=2`) and aggroed
    wild kibos (covers both ground critters like `苗鸡`/`菜鸡`/`木灵仔` at `dy=+22` and hovering species
    like `小浮蝶`/`浮蝶`/`幻蝶` hovering 3-7 m up at `dy=-35`/`-60`):
    probes center across all 4 elevations first (`-35`, `+22`, `-60`, `0`), then sweeps `0` (horizon),
    `+22` (ground), `-35` (primary hover / uphill), and `-60` (high hover) at 24 px steps (~96 screen px,
    within mobile `准心吸附` 127 px capture radius).

    Yields:
        tuple[int, int]: (dx, dy) finger px from throw button origin
    """
    yield 0, -35
    yield 0, 22
    yield 0, -60
    yield 0, 0
    for dx in range(0, right + 1, step):
        yield dx, 0
    for dx in range(right, -left - 1, -step):
        yield dx, 22
    for dx in range(-left, right + 1, step):
        yield dx, -35
    for dx in range(right, -left - 1, -step):
        yield dx, -60
    for dx in range(-left + step, 0, step):
        yield dx, 0
    yield 0, 0


@dataclass
class CardSlot:
    # Position in the column, 0 is the weakest card
    index: int
    # One of FAMILIES, '' if the colour is not known
    family: str
    count: int
    selected: bool
    button: ClickButton

    def __str__(self):
        mark = '*' if self.selected else ''
        return f'CardSlot({self.index}{mark}, {self.family}, {self.count})'

    __repr__ = __str__


def card_family(image, area):
    """
    Colour of a card of the column by the median hue of its coloured pixels,
    filtering out `1000091 幻彩的星结卡` (chromatic/iridescent rainbow card).

    Args:
        image: Screenshot
        area (tuple): The card, (x1, y1, x2, y2)

    Returns:
        str: One of FAMILIES, 'chromatic' for 1000091, '' if none fits
    """
    x1, y1, x2, y2 = area
    card = image[y1:y2, x1:x2]
    if card.size == 0:
        return ''
    hsv = cv2.cvtColor(card, cv2.COLOR_RGB2HSV)
    # 1000091 幻彩的星结卡 has bright pastel iridescent sheen combined with pink & gold highlights
    if card.shape[0] > 18 and card.shape[1] > 14:
        inner = card[8:-8, 6:-6]
        ihsv = cv2.cvtColor(inner, cv2.COLOR_RGB2HSV)
        pastel = float(((card.mean(axis=2) > 155) & (hsv[..., 1] > 30) & (hsv[..., 1] < 140)).mean())
        pink = float(((ihsv[..., 0] >= 125) & (ihsv[..., 1] > 40)).mean())
        gold = float(((ihsv[..., 0] >= 10) & (ihsv[..., 0] <= 35) & (ihsv[..., 1] > 60)).mean())
        if pastel > 0.18 and pink > 0.01 and gold > 0.02:
            return 'chromatic'
    coloured = (hsv[..., 1] > 80) & (card.max(axis=2) > 60)
    if coloured.mean() < 0.1:
        return 'white'
    hue = float(np.median(hsv[..., 0][coloured]))
    if 5 <= hue < 40:
        return 'gold'
    if 45 <= hue < 86:
        return 'green'
    if 86 <= hue < 121:
        return 'blue'
    if 121 <= hue < 165:
        return 'purple'
    return ''


# Maximum slots any single colour family can occupy in the star-link column (white=1, green/blue/purple/gold=2)
_FAMILY_SLOT_CAP = {'white': 1, 'green': 2, 'blue': 2, 'purple': 2, 'gold': 2}


class AimStopped(Exception):
    """
    The aim ends without a throw. `hud`, what the last frame shows: 'world' if star-link mode is closed (she was hit),
    'starlink' if the finger was down too long, '' if neither is recognised
    """

    def __init__(self, reason, hud):
        super().__init__(reason)
        self.hud = hud


class _CardSelectionUnconfirmed(Exception):
    """The column disappeared or the selected card could not be verified."""


class KiboCatchUI(UI):
    # Species of the last kibo caught, None if unknown
    caught_kibo: 'KiboSpecies | None' = None
    # The name the showcase or the notice of the last catch read, '' if none (a special kibo: 异色.../星彩...)
    caught_name = ''
    # If the last catch() locked on a kibo, caught or not
    kibo_seen = False
    # The plate icon and the offset of the last plate aim, None if the throw was not aimed by a plate
    aim_last = None
    # px from the crosshair to the aimed point at the last look, the way the finger moves at the release
    aim_error = None
    # How the last throw was aimed ('ahead', 'assist', 'plate', 'sweep+plate', 'sweep') and the rate it showed
    aim_how = ''
    aim_rate = 0.
    # True when starlink_aim() cancelled a throw because catch rate was below `min_rate` (triggering card step-up)
    aim_low_rate = False
    # Star-link catches of the locked species so far as the lock panel showed them last, None if not shown
    aim_progress = None
    # True when starlink_aim() kept the card because the species already has `goal` catches
    aim_full = False
    # Since when the finger is down without a change of the rate, and if the rate showed
    _aim_down_timer = None
    _aim_locked = False
    # If the last aim ended on the world HUD, she was hit; and how many catch() in a row ended that way, set to 0 by
    # whoever goes to another kibo
    aim_knocked = False
    knocked_out = 0
    # Finger offset of the last throw released by starlink_aim()
    aim_offset = (0, 0)
    # What the hunt knew of the kibo before star-link (plate y on the world HUD, approach steps), for the throw log
    kibo_sighted = None
    # The throws of the last catch(): dict(plate, offset, rate, result 'hit' / 'miss')
    throws_log = []
    _card_stock = None
    _catch_record = None
    _last_slot_cards = None
    # Minimum slot index reached by automatic cheapest-mode card step-up on the last catch()
    last_card_min_index = 0

    def kibo_card_stock(self):
        if self._card_stock is None:
            from tasks.kibo.stock import CardStockRecord
            self._card_stock = CardStockRecord.for_config(self.config)
        return self._card_stock

    def kibo_catch_record(self):
        """
        Returns:
            KiboCatchRecord: Star-link catches of every species of this account
        """
        if self._catch_record is None:
            from tasks.kibo.catch_record import KiboCatchRecord
            self._catch_record = KiboCatchRecord.for_config(self.config)
        return self._catch_record

    def kibo_codex_add(self, species):
        """
        A species caught is in the codex from now on: it does not stay 'missing' until the next read of the codex.
        """
        from tasks.codex.record import CodexRecord
        record = CodexRecord.for_config(self.config)
        if record.known and record.add(species):
            logger.info(f'New in the codex: {species}')
            record.save()

    """
    Star-link mode
    """

    def is_in_starlink(self, interval=0):
        """
        Returns:
            bool: In star-link mode: the throw button not held, or the selected card of the column
                (the throw button is translucent and may not match over a bright scene)
        """
        return self.appear(STARLINK_CHECK, interval=interval) or self.appear(CARD_BIG, interval=interval)

    def is_target_locked(self):
        """
        Returns:
            bool: If the success rate of a kibo shows above the crosshair
        """
        x1, y1, x2, y2 = RATE_AREA
        white = int((self.device.image[y1:y2, x1:x2].min(axis=2) >= 230).sum())
        return RATE_WHITE <= white <= RATE_WHITE_MAX

    def is_target_aimed(self):
        """
        Returns:
            bool: If the crosshair is on a kibo right now: its rate shows and the bonus rows beside it.
                The rate lingers a moment after the crosshair left the kibo, the bonus rows do not
        """
        return self.is_target_locked() and self.appear(LOCK_BONUS)

    def starlink_rate(self):
        """
        Returns:
            float: Success rate of the target under the crosshair in percent, 0 if none
        """
        if not self.is_target_locked():
            return 0.
        return OCR_RATE.ocr_single_line(self.device.image)

    def starlink_progress(self):
        """
        Returns:
            int | None: Star-link catches of the locked species so far, None if the panel does not show it
        """
        return lock_progress(self.device.image)

    def handle_starlink_enter(self, interval=1.5):
        """
        Click the star-link button of the world HUD. It is the picture of the selected card,
        clicked by its place.

        Returns:
            bool: If clicked
        """
        if not self.is_in_main():
            return False
        timer = self.get_interval_timer(STARLINK_ENTER, interval=interval)
        if not timer.reached():
            return False
        self.device.click(STARLINK_ENTER)
        timer.reset()
        return True

    def starlink_enter(self, skip_first_screenshot=True):
        """
        Pages:
            in: page_main
            out: star-link mode
        """
        logger.info('Star-link enter')
        for _ in self.loop(skip_first=skip_first_screenshot):
            if self.is_in_starlink():
                break
            if self.handle_starlink_enter():
                continue
            if self.ui_additional():
                continue

    def handle_starlink_exit(self, interval=1.5):
        """
        Click the red X of star-link mode. Over a bright background the X does not match, it is clicked by
        its place, the same for riding a mount.

        Returns:
            bool: If clicked
        """
        if not self.is_in_starlink():
            return False
        timer = self.get_interval_timer(STARLINK_EXIT, interval=interval)
        if not timer.reached():
            return False
        self.device.click(STARLINK_EXIT)
        timer.reset()
        return True

    def starlink_leave(self, skip_first_screenshot=True):
        """
        Pages:
            in: star-link mode
            out: page_main
        """
        logger.info('Star-link leave')
        for _ in self.loop(skip_first=skip_first_screenshot):
            if self.is_in_main():
                break
            if self.handle_starlink_exit():
                continue
            if self.handle_get_pet():
                continue

    """
    Cards
    """

    def starlink_cards(self):
        """
        The cards of the column, weakest first.

        Returns:
            list[CardSlot]:

        Pages:
            in: star-link mode
        """
        image = self.device.image
        small_btns = self.match_multi(CARD_SMALL, search=None)
        big_btns = self.match_multi(CARD_BIG, search=None)
        if not big_btns and small_btns:
            # On CloudWeb WebRTC streams over bright foliage, the translucent ring around CARD_BIG can dip
            # to ~0.62..0.74 luma similarity while CARD_SMALL matches cleanly; probe down to 0.62 in non-overlapping y.
            small_ys = [0.5 * (b.area[1] + b.area[3]) for b in small_btns]
            relaxed = [
                b for b in self.match_multi(CARD_BIG, similarity=0.62, search=None)
                if all(abs(0.5 * (b.area[1] + b.area[3]) - sy) >= 36.0 for sy in small_ys)
            ]
            if len(relaxed) == 1:
                big_btns = relaxed
        marks = [(button, False) for button in small_btns]
        marks += [(button, True) for button in big_btns]
        marks.sort(key=lambda m: m[0].area[1])
        slots = []
        max_fam_idx = -1
        fam_counts = {}
        for index, (button, selected) in enumerate(marks):
            x1, y1, x2, y2 = button.area
            if selected:
                card = (x1 - 11, y1 - 27, x2 + 10, y2 + 22)
                count = (x1 + 1, y2 + 5, x2 - 1, y2 + 20)
            else:
                card = (x1 - 9, y1 - 17, x2 + 8, y2 + 12)
                count = (x1 - 4, y2 + 3, x2 + 6, y2 + 19)
            number = Digit(count, name=f'OCR_CARD_{index}').ocr_single_line(image)
            if (number <= 0 and not selected) or (selected and number in (0, 1)):
                # Single digits (e.g. '2' on slot 4) can touch the bright card border at y2+3 and read as '二',
                # and '11' on a selected card can clip one '1' inside `x1+1..x2-1`; retry with 3x white-text isolation.
                x1c, y1c = max(x1 - (3 if selected else 4), 0), max(y2 + 5, 0)
                x2c, y2c = min(x2 + (4 if selected else 6), image.shape[1]), min(y2 + 21, image.shape[0])
                crop = image[y1c:y2c, x1c:x2c]
                if crop.size:
                    up = cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
                    _, mask = cv2.threshold(up.min(axis=2), 185, 255, cv2.THRESH_BINARY_INV)
                    up_num = Digit((0, 0, up.shape[1], up.shape[0]), name=f'OCR_CARD_{index}_UP').ocr_single_line(
                        cv2.cvtColor(mask, cv2.COLOR_GRAY2RGB)
                    )
                    if number <= 0 or up_num >= 10:
                        number = up_num
            fam = card_family(image, card)
            if fam in FAMILIES:
                idx = FAMILIES.index(fam)
                if idx < max_fam_idx or fam_counts.get(fam, 0) >= _FAMILY_SLOT_CAP.get(fam, 2):
                    # Normal cards are strictly ordered weakest-first and capped at 1-2 per colour;
                    # an out-of-order / overflow slot at the bottom is 1000091 幻彩的星结卡
                    fam = 'chromatic'
                else:
                    max_fam_idx = idx
                    fam_counts[fam] = fam_counts.get(fam, 0) + 1
            slots.append(CardSlot(index=index, family=fam, count=number, selected=selected,
                                  button=ClickButton(card, name=f'CARD_SLOT_{index}')))
        logger.attr('StarlinkCards', slots)
        return slots

    @staticmethod
    def card_choose(slots, card='cheapest', reserve=0, min_index=0):
        """
        Args:
            slots (list[CardSlot]): The column
            card (str | tuple[str, ...]): 'cheapest' for the weakest card with more than the reserve,
                'boss' for purple then gold (bossStartNum==1 pity cards),
                a family of FAMILIES, or a sequence of families in preference order.
                Never selects chromatic (`1000091`) or unknown cards.
            reserve (int): Cards of a kind to keep
            min_index (int): Minimum slot index for `card='cheapest'` non-boss step-up (stays in white/green/blue)

        Returns:
            CardSlot | None: None if no card may be thrown
        """
        if isinstance(card, (tuple, list)):
            families = tuple(card)
            if not families or any(f not in FAMILIES for f in families):
                raise ValueError(f'Unknown card choice: {card}')
            for fam in families:
                for slot in slots:
                    if slot.family == fam and slot.count > reserve:
                        return slot
            return None
        if card == 'boss':
            for fam in ('purple', 'gold'):
                for slot in slots:
                    if slot.family == fam and slot.count > reserve:
                        return slot
            return None
        if card != 'cheapest' and card not in FAMILIES:
            raise ValueError(f'Unknown card choice: {card}')
        for slot in slots:
            if slot.family not in FAMILIES:
                continue
            if card == 'cheapest' and min_index > 0:
                if slot.index < min_index or slot.family not in NON_BOSS_FAMILIES:
                    continue
            elif card != 'cheapest' and slot.family != card:
                continue
            if slot.count > reserve:
                return slot
        return None

    def starlink_card_set(self, card='cheapest', reserve=0, skip_first_screenshot=True, min_index=0):
        """
        Select the card to throw.

        Returns:
            CardSlot | None: The card selected, None for a confirmed shortage

        Raises:
            _CardSelectionUnconfirmed: Selection timed out or the column could not be read

        Pages:
            in: star-link mode
        """
        logger.info(f'Star-link card: {card}, reserve {reserve}')
        timeout = Timer(9, count=16).start()
        scrolls = 0
        last_sig = None
        stable_sig = None
        stable_count = 0
        empty_confirm = 0
        clicked_want = None
        want_high = card == 'boss' or card in ('purple', 'gold') or (
            isinstance(card, (tuple, list)) and any(f in ('purple', 'gold') for f in card)
        )
        stock = self.kibo_card_stock()
        had_stock = stock.known

        def _sync_stock(cur_slots, cur_sig):
            nonlocal stock
            stock = self.kibo_card_stock()
            if len(cur_slots) < 5:
                # Entire column fits in the 5-slot viewport (confirmed stable): safe to zero unseen tiers
                self._last_slot_cards = stock.update_slots(cur_slots, known_zero_before=True)
            elif scrolls > 0 and cur_sig == last_sig:
                # Scrolled to the bottom and column did not move: preserve cards scrolled off top, zero unseen below
                self._last_slot_cards = stock.update_slots(cur_slots, known_zero_before=False, known_zero_after=True)
            else:
                # 5-slot viewport may be truncated (hiding purple/gold below): do NOT zero unseen tiers
                self._last_slot_cards = stock.update_slots(cur_slots, known_zero_before=False)

        for _ in self.loop(skip_first=skip_first_screenshot):
            if timeout.reached():
                logger.warning('Star-link card cannot be selected')
                raise _CardSelectionUnconfirmed
            slots = self.starlink_cards()
            # A hidden column or a missing selected ring is not a stock reading.
            # A card disappearing from the small slots does not confirm selection.
            if (sum(s.selected for s in slots) != 1
                    or any((s.family not in FAMILIES and s.family != 'chromatic') or s.count <= 0 for s in slots)):
                if self.is_in_main():
                    logger.warning('Star-link mode closed while the cards were read')
                    raise _CardSelectionUnconfirmed
                stable_sig = None
                stable_count = 0
                empty_confirm = 0
                continue
            sig = tuple((s.family, s.count) for s in slots)
            full_sig = tuple((s.family, s.count, s.selected) for s in slots)
            if full_sig == stable_sig:
                stable_count += 1
            else:
                stable_sig = full_sig
                stable_count = 1
                empty_confirm = 0
            # During Star-link fade-in or click/throw animations, 1-2 slots can briefly vanish (len < 5) or flash
            # a spurious colour. Require 2 identical frames before trusting a partial/anomalous column.
            if (len(slots) < 5 or any(s.family == 'chromatic' for s in slots)) and stable_count < 2:
                continue
            want = self.card_choose(slots, card=card, reserve=reserve, min_index=min_index)
            if clicked_want is not None and (
                want is None or (want.index, want.family) != clicked_want
            ):
                continue
            if want is None:
                if want_high and len(slots) >= 5 and scrolls < 3 and sig != last_sig:
                    # Cheaper cards can push purple/gold below the 5-slot viewport; do not let the truncated
                    # viewport we just read suppress scrolling down to check higher tiers
                    from tasks.combat.boss_catch import boss_card_families
                    should_scroll = (
                        not had_stock
                        or bool(boss_card_families(card=card, stock_record=stock, reserve=reserve))
                        or all(s.family not in ('purple', 'gold') for s in slots)
                        or slots[-1].family in ('purple', 'gold')
                    )
                    if should_scroll:
                        _sync_stock(slots, sig)
                        last_sig = sig
                        scrolls += 1
                        empty_confirm = 0
                        cx = int(round(0.5 * (slots[0].button.area[0] + slots[0].button.area[2])))
                        cx = max(48, min(cx, 84))
                        builder = TouchBuilder(self.device, contact=0)
                        builder.down(cx, 520).commit().wait(45)
                        for step_i in range(1, 11):
                            y_pos = int(round(520 - (340 * step_i / 10.0)))
                            builder.move(cx, y_pos).commit().wait(20)
                        builder.wait(80).up().commit().wait(240)
                        builder.send()
                        continue
                empty_confirm += 1
                if empty_confirm < 2:
                    continue
                _sync_stock(slots, sig)
                stock.save()
                logger.warning(f'No {card} card with more than {reserve} left')
                return None
            empty_confirm = 0
            if want.selected:
                _sync_stock(slots, sig)
                stock.save()
                logger.info(f'Card selected: {want}')
                return want
            if self.get_interval_timer(want.button, interval=2).reached():
                self.device.click(want.button)
                self.interval_reset(want.button, interval=2)
                # The slot, not its count: a count misread in the frame of the click (7 read as 17 on the white
                # card, live 12-17) waited for that count until the selection timed out and ended the hunt
                clicked_want = (want.index, want.family)
        raise _CardSelectionUnconfirmed

    def starlink_card_count(self):
        """
        Returns:
            int | None: Cards left of the selected card, None if the column is not readable

        Pages:
            in: star-link mode
        """
        self.device.screenshot()
        selected = [slot for slot in self.starlink_cards() if slot.selected]
        if len(selected) != 1 or selected[0].family not in FAMILIES:
            return None
        return selected[0].count

    """
    Aim and throw
    """

    def is_starlink_open(self):
        """
        Returns:
            bool: If this frame shows star-link mode, by the throw button or the selected card, and not the world HUD.
                Any press on the throw button needs it: the world HUD has the attack button there
        """
        return self.is_in_starlink() and not self.is_in_main()

    def aim_hud(self):
        """
        The HUD on this screenshot, on the next one if this shows neither (an effect over the button and the cards):
        one unsure frame says nothing, and lifting the finger in star-link mode throws a card.

        Returns:
            str: 'starlink', 'world', '' if neither shows twice
        """
        for look in range(2):
            if look:
                self.device.screenshot()
            if self.is_starlink_open():
                return 'starlink'
            if self.is_in_main():
                return 'world'
        return ''

    def aim_hold(self):
        """
        Put the finger on the throw button, the camera then turns with the finger. Looks again right before: what was
        read before (the cards, 2 s) says nothing about now, and right after: she may be knocked out in between. The
        press attacks then, so the finger does not stay down for the wait of the first aim.

        Returns:
            AimHold | None: Down already, None if star-link mode is closed: without a press, or up again

        Pages:
            in: star-link mode, the throw button not held
        """
        self._aim_down_timer = None
        self.aim_knocked = False
        for _ in range(AIM_PRESSES):
            # Before the screenshot: the picture is at most this old
            shot = time.time()
            self.device.screenshot()
            if not self.is_starlink_open():
                shot = time.time()
                hud = self.aim_hud()
                if hud != 'starlink':
                    self.aim_knocked = hud == 'world'
                    logger.warning('Star-link mode is closed, no press')
                    return None
            # The throw button of the last match, it moves when riding a mount
            origin = THROW_POINT
            if self.appear(STARLINK_CHECK):
                x1, y1, x2, y2 = get_button(STARLINK_CHECK).button
                origin = ((x1 + x2) // 2, (y1 + y2) // 2)
            hold = AimHold(self.device, origin)
            logger.info(f'Star-link aim from {origin}, at most {(time.time() - shot) * 1000:.0f} ms after the frame')
            if hold.down(on=STARLINK_CHECK, off=MAIN_GOTO_MENU):
                break
            logger.warning('The video does not show the throw button, no press')
        else:
            self.device.screenshot()
            self.aim_knocked = self.aim_hud() == 'world'
            return None
        self._aim_down_timer = Timer(AIM_DOWN_SECONDS).start()
        self._aim_locked = False
        try:
            self.aim_screenshot()
        except AimStopped as e:
            self.aim_stop(hold, e)
            return None
        hold.settle()
        return hold

    def aim_check(self):
        """
        For every frame while the finger is down.

        Raises:
            AimStopped: If star-link mode is gone, or the finger was down for AIM_DOWN_SECONDS without a change of
                the rate
        """
        hud = self.aim_hud()
        if hud == 'world':
            raise AimStopped('star-link mode is closed', hud=hud)
        if not hud:
            raise AimStopped('neither star-link mode nor the world HUD shows', hud=hud)
        timer = self._aim_down_timer
        if timer is None:
            return
        locked = self.is_target_locked()
        if locked != self._aim_locked:
            self._aim_locked = locked
            timer.reset()
        elif timer.reached():
            raise AimStopped(f'nothing within {AIM_DOWN_SECONDS} s', hud=hud)

    def aim_screenshot(self):
        """
        Raises:
            AimStopped: See aim_check()
        """
        self.device.screenshot()
        self.aim_check()

    def aim_stop(self, hold, stopped):
        """
        End an aim without a throw.

        Args:
            hold (AimHold):
            stopped (AimStopped):
        """
        logger.info(f'Star-link aim stopped: {stopped}')
        if stopped.hud == 'world':
            self.aim_knocked = True
            hold.release()
        elif stopped.hud == 'starlink':
            self.aim_cancel(hold)
        else:
            # It may still be open with a kibo locked: up on the red X throws nothing
            hold.cancel_x()

    def aim_probe(self, hold, offset, settle=AIM_SETTLE):
        """
        Move the camera to a finger offset and look if a kibo is selected there, on a still camera: the rate
        shows a few hundred ms after the crosshair came near a kibo and fades a moment after it left.

        Returns:
            bool: If the rate of a kibo shows
        """
        hold.move(offset, wait=settle)
        self.aim_screenshot()
        return self.is_target_locked()

    def aim_find(self, hold, sweep=None, settle=AIM_SETTLE, move_wait=0):
        """
        Sweep the camera until a kibo is selected. The rate shows one or two screenshots after the crosshair passed
        the kibo, so the sweep stops there and steps back on a still camera until the selection holds.

        Returns:
            bool: If a kibo is selected, the finger where it is

        Pages:
            in: star-link mode, the throw button held
        """
        if sweep is None:
            sweep = aim_sweep()
        trail = []
        for offset in sweep:
            hold.move(offset, wait=move_wait)
            trail.append(offset)
            if len(trail) % 10 == 0 and hasattr(self.device, 'stuck_record_clear'):
                self.device.stuck_record_clear()
            self.aim_screenshot()
            if not self.is_target_locked():
                continue
            for back in [trail[-1]] + trail[-2:-4:-1]:
                if self.aim_probe(hold, back, settle=settle):
                    logger.info(f'Star-link selection at {back[0]:+d},{back[1]:+d}')
                    return True
        logger.info('No kibo selected')
        return False

    def aim_cancel(self, hold):
        """
        Lift the finger without throwing at a kibo: where none is selected, else on the red X.

        Pages:
            in: star-link mode, the throw button held
            out: star-link mode, the throw button not held
        """
        # It ends within four looks
        self._aim_down_timer = None
        try:
            for offset in AIM_CANCEL:
                if self.aim_probe(hold, offset):
                    continue
                if offset == (0, 0):
                    hold.cancel()
                else:
                    hold.release()
                return
        except AimStopped as e:
            self.aim_stop(hold, e)
            return
        logger.info('Star-link aim cancelled on the red X')
        hold.cancel_x()

    def aim_edge(self, hold, start, direction, step=AIM_STEP, reach=AIM_REACH, settle=AIM_SETTLE):
        """
        Go from a selected finger offset in one direction until the selection is lost.

        Args:
            hold (AimHold):
            start (tuple): Finger offset where the kibo is selected
            direction (tuple): (1, 0), (-1, 0), (0, 1) or (0, -1)

        Returns:
            tuple | None: The last offset still selected, None if the selection did not end within `reach`
        """
        last = start
        for k in range(1, reach // step + 1):
            offset = (start[0] + direction[0] * step * k, start[1] + direction[1] * step * k)
            if not self.aim_probe(hold, offset, settle=settle):
                return last
            last = offset
        return None

    def aim_centre(self, hold, step=AIM_STEP, reach=AIM_REACH, settle=AIM_SETTLE):
        """
        Put the crosshair in the middle of the selection: the camera directions in which a kibo stays selected
        are a disc around the direction of the kibo, its middle is found edge to edge, across then up and down.
        Each edge is approached from inside, so the delay of the rate shifts both edges alike.

        Returns:
            bool: If the kibo is selected in the middle

        Pages:
            in: star-link mode, the throw button held, a kibo selected
            out: star-link mode, the throw button held, the crosshair in the middle of the selection
        """
        x, y = hold.offset
        middle = []
        for axis in (0, 1):
            ends = []
            for sign in (1, -1):
                start = (x, y)
                if not self.aim_probe(hold, start, settle=settle):
                    logger.info(f'Star-link selection lost at {x:+d},{y:+d}')
                    return False
                direction = (sign, 0) if axis == 0 else (0, sign)
                ends.append(self.aim_edge(hold, start, direction, step=step, reach=reach, settle=settle))
            if ends[0] is not None and ends[1] is not None:
                value = int(round((ends[0][axis] + ends[1][axis]) / 2))
                if axis == 0:
                    x = value
                else:
                    y = value
            middle.append(ends)
        logger.info(f'Star-link selection edges {middle}, middle {x:+d},{y:+d}')
        return self.aim_probe(hold, (x, y), settle=settle)

    def aim_plate(self, hold, steps=8, start=None, offset=(0, 0)):
        """
        Put the crosshair on the body of a kibo by its name plate: find the plate nearest to the crosshair (or to
        `start`), turn the camera by the distance from the crosshair to the body under the plate, look again,
        until it is on the body. The plate follows a walking kibo, so each look aims anew.

        Args:
            hold (AimHold):
            steps (int): Looks at most
            start (tuple): Screen point to take the nearest plate to, the crosshair if None
            offset (tuple): Screen px from the body point to aim at, see AIM_PATTERN

        Returns:
            bool: If the crosshair is on the body

        Pages:
            in: star-link mode, the throw button held
        """
        # Where the plate of the kibo is expected on the next look: after a turn of the camera the scene moves by
        # the turn, so the same kibo is looked for where it was minus that shift, not where it was
        expect = start if start is not None else CROSSHAIR
        tracking = False
        on = 0
        for _ in range(steps):
            self.aim_screenshot()
            # With the icon or, of a species never caught, without: no enemy with an HP bar
            plates = guard_plates(self.device.image)
            if not plates:
                logger.info('No kibo plate')
                return False
            plate = min(plates, key=lambda p: p.distance(expect))
            if tracking and plate.distance(expect) > AIM_SAME:
                logger.info(f'Kibo plate lost, nearest {plate} to {expect}')
                return False
            tracking = True
            body = plate.body
            ex, ey = body[0] + offset[0] - CROSSHAIR[0], body[1] + offset[1] - CROSSHAIR[1]
            if abs(ex) <= AIM_ON and abs(ey) <= AIM_ON:
                # Two fresh looks in a row on the kibo, the second one after the camera settled, or its rate shows
                on += 1
                self.aim_error = (ex, ey) if (ex, ey) != (0, 0) else (1, 0)
                if on >= 2 or self.is_target_locked():
                    self.aim_last = (plate.icon, offset)
                    logger.info(f'Crosshair on the kibo of {plate}, offset {offset}')
                    return True
                expect = body
                continue
            on = 0
            # A little less than the error, the camera settles within 0.4 s and a walking kibo moves meanwhile
            x, y = hold.offset
            move = (int(round(ex / AIM_GAIN * 0.9)), int(round(ey / AIM_GAIN_Y * 0.9)))
            hold.move((x + move[0], y + move[1]), wait=400)
            expect = (body[0] - move[0] * AIM_GAIN, body[1] - move[1] * AIM_GAIN_Y)
        logger.info('Crosshair not on the kibo within the looks')
        return False

    def aim_nudge(self, hold):
        """
        Small finger moves around where the crosshair is: the aim assist of the game (准心吸附, mobile strength 3,
        capture within ~127 px on 1280x720, minInput 0.02) pulls the crosshair onto a kibo only while there is input.
        Stops at the first frame that shows the rate of a kibo.

        Returns:
            bool: If a kibo is locked (its rate shows)

        Pages:
            in: star-link mode, the throw button held
        """
        x, y = hold.offset
        for dx, dy in AIM_NUDGE:
            hold.move((x + dx, y + dy), wait=AIM_NUDGE_WAIT)
            self.aim_screenshot()
            if self.is_target_locked():
                logger.info(f'Star-link lock by the assist at {x + dx:+d},{y + dy:+d}')
                return True
        return False

    def aim_lock_still(self, hold):
        """
        Hold the finger still until the camera settles, the throw goes on a lock that holds: on 12-02 three releases
        on held 100 % locks were three catches, the misses since were releases on a sweep or at 15-20 m.

        Returns:
            bool: If the rate still shows after the settle
        """
        hold.move(hold.offset, wait=AIM_SETTLE)
        self.aim_screenshot()
        return self.is_target_locked()

    def aim_lock(self, hold, sweep, centre, offset, use_plates, move_wait, still):
        """
        Find a kibo and put the crosshair on it. By its plate before the small moves for the aim assist: twelve looks,
        10 s on a slow host, and it had walked on (12-18..23: no plate left in 20 of 21 aims that came to it).

        Args:
            still (bool): A lock found on the way has to hold on a still camera; False if the caller looks again
            Others as starlink_aim()

        Returns:
            str: How it was found, '' if there is none
        """
        retry_offset = (offset[0] // 2, offset[1] // 2) if offset != (0, 0) else None
        if retry_offset and self.aim_probe(hold, retry_offset):
            return 'ahead+offset'
        if self.aim_lock_still(hold):
            return 'ahead'
        if use_plates and self.aim_plate(hold, offset=offset) and self.aim_locked(hold, still):
            return 'plate'
        if self.aim_nudge(hold) and self.aim_locked(hold, still):
            return 'assist'
        if not self.aim_find(hold, sweep, **({'move_wait': move_wait} if move_wait else {})):
            return ''
        found_offset = hold.offset
        if not use_plates or offset == (0, 0):
            # aim_find() already confirmed a settled lock via aim_probe(AIM_SETTLE); release at once
            # before a hovering or walking kibo drifts out of the crosshair during a redundant 2nd settle
            return 'sweep'
        if self.aim_plate(hold, offset=offset) and self.aim_lock_still(hold):
            return 'sweep+plate'
        if centre and self.aim_centre(hold):
            return 'sweep+centre'
        if hold.offset != found_offset:
            hold.move(found_offset, wait=AIM_SETTLE)
        return 'sweep' if self.aim_lock_still(hold) else ''

    def aim_locked(self, hold, still):
        return self.aim_lock_still(hold) if still else self.is_target_locked()

    def starlink_aim(
        self,
        sweep=None,
        centre=False,
        offset=(0, 0),
        use_plates=True,
        move_wait=0,
        min_rate=0.,
        adsorb=False,
        goal=None,
    ):
        """
        Hold the throw button and release on a held lock (the rate of a kibo showing on a still camera), in this
        order: a kibo locked at once (the approach put it ahead), a lock the aim assist pulls on with small finger
        moves, the crosshair onto the body under a plate in sight (when `use_plates=True`), a sweep of the camera.
        Without a lock the finger is released where it went down, a throw at nothing is refunded.

        Args:
            sweep: Finger offsets to go through, see aim_sweep() / boss_aim_sweep() / wild_fly_sweep()
            centre (bool): Search the middle of the selection when the sweep found one (the search lost walking
                kibo, off by default)
            offset (tuple): Screen px from the body point under a plate, see AIM_PATTERN
            use_plates (bool): False for plate-less targets (WorldBoss / elites / behaviorType=2 kibos)
            move_wait (int): ms pause per sweep step (e.g. 40 for aerial sweeps)
            adsorb (bool): Give the aim assist ~1 s of small finger moves on the lock and release moving
            min_rate (float): If > 0 and locked rate is `0 < rate < min_rate`, cancel without throwing and set
                `self.aim_low_rate = True` so the caller can step up to a stronger non-boss card
            goal (int): If the lock panel shows this many star-link catches of the species or more, cancel without
                throwing and set `self.aim_full = True`; None to throw at any species

        Returns:
            bool: If thrown at a kibo

        Pages:
            in: star-link mode, the throw button not held
            out: star-link mode, the card thrown or the aim cancelled
        """
        thrown = False
        stopped = None
        self.aim_last = None
        self.aim_error = None
        self.aim_rate = 0.
        self.aim_how = ''
        self.aim_low_rate = False
        self.aim_progress = None
        self.aim_full = False
        self.aim_offset = (0, 0)
        hold = self.aim_hold()
        if hold is None:
            return False
        try:
            for _ in range(AIM_LOCKS):
                self.aim_how = self.aim_lock(hold, sweep=sweep, centre=centre, offset=offset, use_plates=use_plates,
                                             move_wait=move_wait, still=not adsorb)
                if not self.aim_how:
                    break
                if adsorb:
                    hold.jitter()
                    self.aim_screenshot()
                self.aim_rate = self.starlink_rate()
                has_bonus = bool(hasattr(self, 'device') and self.appear(LOCK_BONUS))
                # Reject bright-sky / glare false positives where neither OCR rate nor LOCK_BONUS confirms a target
                if self.aim_rate <= 0 and not has_bonus:
                    logger.info(
                        f'Star-link rejected 0% glare lock ({self.aim_how}) '
                        f'at {hold.offset[0]:+d},{hold.offset[1]:+d}'
                    )
                    self.aim_how = ''
                    if use_plates:
                        # A kibo that walked out of the crosshair meanwhile is not far: no second sweep
                        sweep = ()
                        continue
                    break
                self.aim_progress = self.starlink_progress()
                if goal is not None and self.aim_progress is not None and self.aim_progress >= goal:
                    logger.info(f'Star-link catches {self.aim_progress}/{LIMIT}, goal {goal} reached, card kept')
                    self.aim_full = True
                elif min_rate > 0 and (0 < self.aim_rate < min_rate or (self.aim_rate <= 0 and has_bonus)):
                    logger.info(
                        f'Star-link rate {self.aim_rate:.1f}% < {min_rate:.0f}% on current card, '
                        f'cancelling to step up card tier'
                    )
                    self.aim_low_rate = True
                else:
                    self.aim_offset = hold.offset
                    thrown = True
                break
        except AimStopped as e:
            stopped = e
            self.aim_how = ''
        finally:
            if thrown and adsorb:
                hold.release_moving()
            elif thrown:
                hold.release()
            elif stopped is not None:
                self.aim_stop(hold, stopped)
            else:
                self.aim_cancel(hold)
        if thrown:
            logger.info(f'Star-link throw ({self.aim_how}) at {hold.offset[0]:+d},{hold.offset[1]:+d}, '
                        f'rate {self.aim_rate}%')
        return thrown

    def _level_camera_pitch(self):
        """
        Gently pitch camera downward toward the horizon after high-elevation aerial throws (`dy <= -25`),
        so bright blue sky behind top-left `MAIN_GOTO_MENU` never hides `page_main`.
        """
        if not hasattr(self, 'device') or not hasattr(self.device, 'touch'):
            return
        builder = TouchBuilder(self.device, contact=2)
        builder.down(640, 260).commit().wait(30)
        for y in (300, 340, 380, 420):
            builder.move(640, y).commit().wait(20)
        builder.wait(60).up().commit()
        builder.send()

    """
    Result
    """

    def is_get_pet(self):
        return self.appear(GET_PET_CHECK)

    def handle_get_pet(self, interval=3):
        """
        The showcase of a kibo just caught: remember which kibo, close it.

        Returns:
            bool: If handled
        """
        if not self.is_get_pet():
            return False
        if self.caught_kibo is None:
            name = OCR_GET_PET_NAME.ocr_single_line(self.device.image)
            self.caught_name = name
            self.caught_kibo = KiboSpecies.find_ocr(name)
            if self.caught_kibo is None:
                logger.warning(f'Unknown kibo caught: {name!r}')
            logger.attr('KiboCaught', self.caught_kibo)
        # Tap the blank area at the bottom, 一键放生 of the button row above must never be hit.
        # Do not gate on template matching GET_PET_CLOSE: translucent "点击空白区域关闭" can be washed
        # out by bright new-species showcase backgrounds, causing an infinite wait until GameStuckError.
        timer = self.get_interval_timer(GET_PET_CLOSE, interval=interval)
        if timer.reached():
            self.device.click(GET_PET_CLOSE)
            timer.reset()
        return True

    def handle_catch_notice(self):
        """
        The notice of a catch on the world HUD, for a kibo whose species was caught before.

        Returns:
            bool: If the notice shows
        """
        if not self.appear(CATCH_NOTICE):
            return False
        if self.caught_kibo is None:
            from module.base.base import get_button
            btn = get_button(CATCH_NOTICE)
            bx1, by1, _, _ = btn.button
            dx, dy = bx1 - 55, by1 - 444
            area = (max(0, 110 + dx), max(0, 382 + dy), min(1280, 350 + dx), min(720, 410 + dy))
            name = Ocr(area, name='OCR_CATCH_NOTICE_NAME').ocr_single_line(self.device.image)
            self.caught_name = name
            self.caught_kibo = KiboSpecies.find_ocr(name)
            if self.caught_kibo is None:
                logger.warning(f'Unknown kibo caught: {name!r}')
            logger.attr('KiboCaught', self.caught_kibo)
        return True

    def is_kibo_box_full_toast(self):
        """
        Check the top-center toast band for "奇波小屋已满" / "整理奇波小屋" when Star-link does not open.

        Returns:
            bool: True if a kibo box full toast is visible
        """
        image = getattr(getattr(self, 'device', None), 'image', None)
        if image is None:
            return False
        results = Ocr(OCR_STARLINK_TOAST_AREA, name='OCR_STARLINK_TOAST').detect_and_ocr(image)
        text = ''.join(r.ocr_text.replace(' ', '') for r in results)
        if has_any_word(text, *BOX_FULL_KEYWORDS):
            logger.warning(f'奇波小屋已满，停止星结（不会自动放生）: {text}')
            return True
        return False

    def catch(
        self,
        card='cheapest',
        reserve=0,
        throws=8,
        skip_first_screenshot=True,
        boss=False,
        stop_on_escape=False,
        sweep=None,
        use_plates=None,
        card_min_index=0,
        step_up=True,
        goal=None,
        min_rate=0.,
    ):
        """
        Catch the kibo in front of the player.

        Args:
            card (str | tuple[str, ...]): 'cheapest', 'boss', or card family, see card_choose()
            reserve (int): Cards of a kind to keep
            throws (int): Throws at a kibo before giving up
            boss (bool): True for plate-less open-world boss/elite catching (`boss_aim_sweep`, `use_plates=False`)
            step_up (bool): False to keep the card that `card` selects even when its rate is low. With
                'cheapest' a rate under WILD_MIN_RATE otherwise moves up to a stronger white / green / blue card
            min_rate (float): >0 to throw only at this rate or more, percent, else end with 'low_rate'
            stop_on_escape (bool): True to exit star-link back to `page_main` with `'escaped'` immediately when a
                card hits and breaks free (`hit_failed`), so the caller can re-check boss HP and shiny guard
            goal (int): Star-link catches of the species wanted: no card goes on a kibo whose lock panel shows that
                many already. None for a farm target or a special kibo, any number is wanted

        Returns:
            str: 'caught';
                'escaped' if `stop_on_escape=True` and a hit card broke free;
                'none' if no kibo came under the crosshair;
                'low_rate' if the rate is below `min_rate`, nothing was thrown;
                'missed' if every throw missed;
                'full' if the species already has `goal` catches, no card thrown at it;
                'no_card' if no card is left above the reserve;
                'card_unreadable' if the selected card could not be verified;
                'box_full' if 奇波小屋已满 prevented entering Star-link;
                'refused' if star-link mode does not open, e.g. in a fight

        Pages:
            in: page_main, a wild kibo or weakened boss in front of the player within ~25 m
            out: page_main
        """
        logger.hr('Kibo catch', level=2)
        self.caught_kibo = None
        self.caught_name = ''
        self.kibo_seen = False
        self.throws_log = []
        result = None
        knocked = False
        thrown = 0
        card_checked = False
        card_count = None
        thrown_card = None
        # Catches of the species before this one, from the lock panel
        progress = None
        card_min_index = max(0, int(card_min_index or 0))
        card_slot_index = card_min_index
        card_can_upgrade = (not boss and card == 'cheapest' and step_up)
        card_upgrades = 0
        high_pitch = False
        pitch_leveled = False
        sidesteps = 0
        consec_refund = 0
        wait_settle = False
        stock_synced = False
        # The star-link button tapped this long without star-link mode opening: refused, e.g. in a fight. The
        # button is tapped every 3 s
        refuse_timer = Timer(8, count=3)
        toast_timer = Timer(1, count=1)
        # After a hit the star-link plays 6 s or more with the rate gone for a while, a kibo caught before
        # ends on the StarLink banner without a showcase; after a miss the plain crosshair stays
        miss_timer = Timer(8, count=16)
        # A kibo still selected this long after the throw was missed: the star-link of a hit hides the rate
        # at once, the kibo of a miss stays in the crosshair
        throw_timer = Timer(3, count=6)
        # Minimum wall-clock time after a throw before a reduced card count is trusted as consumed rather than
        # an in-flight miss waiting to refund (long-arc misses take ~4-5 s to return; captures take ~6 s).
        # count=0 because miss_timer / throw_timer already enforce frame counts while this timer elapses.
        settle_timer = Timer(7, count=0)
        # Back on the world HUD after a throw, the notice of the catch follows the StarLink banner
        notice_timer = Timer(6, count=12)
        # Bound waiting on an interrupted transition when exiting with a known result (e.g. boss knockback)
        exit_timer = Timer(8, count=16)
        # A last throw that hit can end on the StarLink banner and the catch notice after the card column read
        # "not caught" (live 12-20: 浮蝶 counted missed, its notice on the HUD 3 s later)
        late_timer = Timer(4, count=8)
        opened = False
        for _ in self.loop(skip_first=skip_first_screenshot):
            if result is not None and self.is_in_main():
                if result == 'caught' and self.caught_kibo is None:
                    self.handle_catch_notice()
                if result == 'missed' and thrown:
                    if self.handle_catch_notice() or self.appear(STARLINK_SUCCESS):
                        # The StarLink banner of the world HUD too (live 12-21: 14 of 18 catches read as missed)
                        logger.info('Star-link catch notice after the throws ended')
                        result = 'caught'
                        break
                    late_timer.start()
                    if not late_timer.reached():
                        continue
                break
            if self.handle_get_pet():
                result = 'caught'
                continue
            if thrown and result in (None, 'missed') and self.appear(STARLINK_SUCCESS):
                logger.info('Star-link success')
                result = 'caught'
                continue
            if thrown and result in (None, 'missed') and self.handle_catch_notice():
                result = 'caught'
                continue
            if self.is_in_main():
                if result is not None:
                    break
                if thrown:
                    # Star-link mode closes by itself after a catch
                    if self.handle_catch_notice():
                        result = 'caught'
                        break
                    notice_timer.start()
                    if notice_timer.reached():
                        logger.warning('Star-link mode closed without a catch')
                        result = 'missed'
                        knocked = True
                        break
                    continue
                if refuse_timer.started():
                    if not toast_timer.started() or toast_timer.reached():
                        if self.is_kibo_box_full_toast():
                            result = 'box_full'
                            break
                        toast_timer.reset()
                    if refuse_timer.reached():
                        if self.is_kibo_box_full_toast():
                            result = 'box_full'
                            break
                        logger.warning('Star-link mode does not open')
                        result = 'refused'
                        break
                if self.handle_starlink_enter():
                    refuse_timer.start()
                    toast_timer.clear()
                continue
            notice_timer.clear()
            if not self.is_in_starlink():
                # The star-link playing over the HUD, a popup, or knocked out of star-link mode
                if self.ui_additional():
                    continue
                if result is not None:
                    if high_pitch and not pitch_leveled:
                        # Bright blue sky after a high-elevation throw can mask top-left MAIN_GOTO_MENU
                        self._level_camera_pitch()
                        pitch_leveled = True
                        continue
                    exit_timer.start()
                    if exit_timer.reached():
                        logger.warning(f'Star-link exit timed out with result={result}, returning')
                        break
                continue
            exit_timer.clear()
            # In star-link mode
            opened = True
            refuse_timer.clear()
            if result is not None:
                self.handle_starlink_exit()
                continue
            if thrown:
                locked = self.is_target_locked()
                if wait_settle and not settle_timer.reached():
                    continue
                if not wait_settle:
                    if locked and not throw_timer.reached():
                        # The kibo is still under the crosshair, or the star-link begins
                        miss_timer.clear()
                        continue
                    if not locked:
                        # The star-link of a hit plays with the rate gone, a miss leaves the plain crosshair
                        miss_timer.start()
                        if not miss_timer.reached():
                            continue
                # A card that missed comes back to the column once its flight ends; a card that hit stays used up
                count = self.starlink_card_count()
                if count is None or count <= 0:
                    logger.warning('Star-link: cannot verify the selected card after a throw')
                    result = 'card_unreadable'
                    continue
                if count is not None and card_count is not None and count < card_count and not settle_timer.reached():
                    # Long-arc misses can stay in flight past throw_timer (3 s) before refunding; wait for settle
                    wait_settle = True
                    continue
                wait_settle = False
                last_rate = float(self.throws_log[-1].get('rate') or 0.0) if self.throws_log else 0.0
                if (
                    count is not None
                    and card_count is not None
                    and count == card_count - 1
                    and last_rate >= 99.0
                ):
                    # Owned-species catches can keep Star-link open with CATCH_NOTICE covered by the card column;
                    # once settled, a consumed card at >=99% rate is a guaranteed catch
                    prev_count = card_count
                    card_count = count
                    if self.throws_log:
                        self.throws_log[-1]['result'] = 'caught'
                    if thrown_card is not None:
                        self.kibo_card_stock().set_card(thrown_card, count)
                        stock_synced = True
                    logger.info(f'Star-link caught ({last_rate:.1f}% card consumed: {prev_count} -> {count})')
                    miss_timer.clear()
                    result = 'caught'
                    continue
                logger.info('Star-link not caught')
                if self.throws_log and count is not None and card_count is not None:
                    self.throws_log[-1]['result'] = {card_count: 'miss_refunded', card_count - 1: 'hit_failed'}.get(
                        count, 'unknown')
                if count is not None:
                    card_count = count
                    if thrown_card is not None:
                        self.kibo_card_stock().set_card(thrown_card, count)
                    if count <= reserve:
                        # Do not throw into the reserve on the next attempt; re-select (e.g. purple -> gold) or stop
                        card_checked = False
                miss_timer.clear()
                if stop_on_escape and self.throws_log and self.throws_log[-1].get('result') == 'hit_failed':
                    logger.info('Boss escaped Star-link hit, exiting Star-link to re-check HP')
                    result = 'escaped'
                    continue
                if thrown >= throws:
                    logger.warning(f'Kibo not caught after {thrown} throws')
                    result = 'missed'
                    continue
                last_res = self.throws_log[-1].get('result') if self.throws_log else None
                if last_res == 'miss_refunded':
                    consec_refund += 1
                else:
                    consec_refund = 0
                if (
                    not boss
                    and use_plates is False
                    and consec_refund >= 2
                    and sidesteps < 2
                    and hasattr(self, 'joystick')
                ):
                    # Repeated refunded throws on a locked target usually mean a solid bush/rock/hill is
                    # blocking the card trajectory: sidestep ~2 m laterally inside Star-link to clear line of sight
                    # without running past the hovering target.
                    sidesteps += 1
                    consec_refund = 0
                    turn = 85 if sidesteps == 1 else -85
                    bearing = (self.joystick.camera + turn) % 360
                    logger.info(f'Star-link obstructed ({sidesteps}/2), sidestepping {turn:+d} deg inside Star-link')
                    self.joystick.hold(bearing, 0.7, run=False)
            if not card_checked:
                try:
                    slot = (
                        self.starlink_card_set(card=card, reserve=reserve, min_index=card_min_index)
                        if card_min_index > 0
                        else self.starlink_card_set(card=card, reserve=reserve)
                    )
                    if slot is None and card_min_index > 0:
                        # No stronger non-boss card left above reserve: fall back to current card without step-up
                        card_can_upgrade = False
                        card_min_index = 0
                        slot = self.starlink_card_set(card=card, reserve=reserve)
                except _CardSelectionUnconfirmed:
                    if self.is_in_main():
                        # She was hit, the cards are fine: this kibo is over, not the hunt
                        result = 'missed' if thrown else 'none'
                        knocked = True
                        continue
                    logger.warning('Star-link selection unconfirmed, stopping without another throw')
                    result = 'card_unreadable'
                    continue
                if slot is None:
                    result = 'no_card'
                    continue
                card_count = slot.count
                card_slot_index = slot.index
                thrown_card = (self._last_slot_cards or {}).get(slot.index)
                card_checked = True
            aim_use_plates = (not boss) if use_plates is None else bool(use_plates)
            pattern = AIM_PATTERN if (aim_use_plates or boss) else AIM_PATTERN_FLY
            offset = pattern[thrown % len(pattern)]
            aim_sweep_iter = sweep() if callable(sweep) else (boss_aim_sweep() if boss else None)
            aim_kwargs = {
                'sweep': aim_sweep_iter,
                'offset': offset,
                'use_plates': aim_use_plates,
                'adsorb': not boss,
                'goal': goal,
            }
            if sweep is not None and not boss:
                aim_kwargs['move_wait'] = 40
            if card_can_upgrade and card_upgrades < MAX_WILD_CARD_UPGRADES:
                aim_kwargs['min_rate'] = WILD_MIN_RATE
            if min_rate > 0:
                aim_kwargs['min_rate'] = min_rate
            aimed = self.starlink_aim(**aim_kwargs)
            # Of this throw only: the next lock may be another species
            progress = self.aim_progress
            if not aimed:
                if self.aim_full:
                    self.kibo_seen = True
                    result = 'full'
                    continue
                if getattr(self, 'aim_low_rate', False) and card_can_upgrade and card_upgrades < MAX_WILD_CARD_UPGRADES:
                    card_upgrades += 1
                    card_min_index = card_slot_index + 1
                    card_checked = False
                    continue
                if min_rate > 0 and self.aim_low_rate:
                    result = 'low_rate'
                    continue
                result = 'missed' if thrown else 'none'
                knocked = self.aim_knocked
                continue
            if getattr(self, 'aim_offset', (0, 0))[1] <= -25:
                high_pitch = True
            thrown += 1
            self.kibo_seen = True
            throw_timer.reset()
            settle_timer.reset()
            wait_settle = False
            plate = self.aim_last[0] if self.aim_last else None
            self.throws_log.append({'how': self.aim_how, 'rate': self.aim_rate, 'plate': plate,
                                    'offset': offset if plate else None, 'sighted': self.kibo_sighted,
                                    'count': card_count, 'result': 'unknown'})
            logger.info(f'Star-link throw {thrown}: plate {plate}, offset {offset if plate else "-"}')

        self.knocked_out = self.knocked_out + 1 if knocked and result != 'caught' else 0
        if self.knocked_out:
            logger.warning(f'Knocked out of star-link mode, {self.knocked_out} in a row')
        if opened and result != 'refused':
            # Its next catch is no click repeated on a stuck screen. One that does not open stays in the record
            self.device.click_record_remove(STARLINK_ENTER)
            self.device.click_record_remove(STARLINK_EXIT)
        self.last_card_min_index = card_min_index
        if high_pitch and not pitch_leveled and self.is_in_main():
            self._level_camera_pitch()
        if result == 'caught' and self.throws_log:
            self.throws_log[-1]['result'] = 'caught'
        if thrown_card is not None:
            stock = self.kibo_card_stock()
            if result == 'caught' and not stock_synced:
                stock.consume(thrown_card, 1)
            stock.save()
        if result == 'caught' and self.caught_kibo is not None:
            record = self.kibo_catch_record()
            if progress is None:
                record.caught(self.caught_kibo)
            else:
                record.set(self.caught_kibo, progress + 1)
            record.save()
            self.kibo_codex_add(self.caught_kibo)
            logger.attr('KiboProgress', f'{self.caught_kibo} {record.count(self.caught_kibo)}/{LIMIT}')
        logger.attr('KiboThrows', self.throws_log)
        logger.attr('KiboCatch', f'{result}, {self.caught_kibo}')
        return result
