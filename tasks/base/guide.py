"""
The guides of the game on a first visit. Three kinds, all from the behaviour trees of the client (12-22):

- a card with pages (GUIDE_CARD_CHECK, PopupHandler.handle_guide_card);
- a talk: a bubble with a portrait, and an arrow in its corner once the text is written. Any tap goes on;
- a forced touch: the screen is dimmed but for one button, a white bubble says what to do with it, and a star on the
  side of the bubble points at the button. The game takes no other touch.

Forced touches that open, close, switch or select something are answered. One that spends, crafts, buys or fights waits
for the player: GuideWaitsError with the text of the bubble, or with the setting ErrorHandling.FirstVisitGuide the skip
button the game shows after 3 minutes. Hints that are not forced (no dimmed screen) go by
themselves after some seconds.
"""
import re

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.ext.cache import cached_property
from alasio.logger import logger

from assets.base.popup.asset import GUIDE_BUBBLE_NEXT, GUIDE_SPOT, POPUP_CONFIRM
from module.base.button import ClickButton, get_button
from module.base.words import has_any_word, has_word, variants
from module.exception import GuideWaitsError
from module.ocr.ocr import Ocr
from tasks.base.popup import PopupHandler

# Words of the forced touches that are answered, of the 135 active guides of the open world and the pages
# (guide_words of the client). Nothing here spends, sells, crafts, buys, feeds, pulls or starts a fight
GUIDE_SPOT_WORDS = (
    # The mount: roulette and snack bag
    '坐骑轮盘', '奇波进行骑乘', '坐骑零食袋',
    # Buttons of the main screen and the menu
    '角色按钮', '编队按钮', '奇波按钮', '委托按钮', '活跃按钮', '星之旅录', '主菜单', '心得按钮', '家园中枢',
    '编辑快捷背包', '点击打开地图', '点击关闭', '返回按钮', '退出按钮',
    # The map: level, explored share, duelists
    '地图等级按钮', '区域探索度', '探索度奖励', '这位对决者', '地区等级',
    # Characters: the level-up panel opens, items are selected, the button that uses them is not pressed
    '进入升级状态', '快速选择升级道具', '这里这里',
    # Squad: one free character into an empty place
    '点击进行编队', '选择忒拉拉',
    # Kibo: feeding panel opens, food is selected, not fed
    '喂食按钮', '点击一键选择', '源脉页签', '查看奇波', '因子突变按钮', '奇波羁绊', '编辑奇波网格', '一键装配奇波网格',
    # Commissions, activity, research, time
    '日常委托', '武备获取', '星协集会', '日渡尘影按钮', '点击危机讨伐', '点击周常活跃', '工业按钮', '时间调整按钮',
    # Home: farming mode, a kibo to its work
    '耕作模式', '奇波管理按钮', '伐木天赋',
    # Home: the sale and the order board open, the list is sorted
    '再看看出货箱', '按涨幅进行排序', '再看看订单看板',
    # A fight: the buttons it is fought with
    '切换操控', '释放奇波技能', '点击进行合击', '释放星决技',
)
# Answered if it is the whole text: 选择首发奇波 of a duel lesson is KiboDuel's
GUIDE_SPOT_TEXTS = ('选择奇波',)
# Answered only right after one of these steps (or the same one again): 确认 of the mount roulette, not that of a sale
GUIDE_SPOT_AFTER = {'确认按钮': ('坐骑轮盘',)}
GUIDE_SPOT_AFTER_SECONDS = 30
# Steps that set something up, for the log
GUIDE_SPOT_RESULT = {
    '选择忒拉拉': '忒拉拉 joins the squad',
    '一键装配奇波网格': 'the kibo grid is filled with kibo you own',
    '伐木天赋': 'a kibo that knows 伐木 works at home',
}
# Also the text of a hint without a mask (guide 30117, in a fight): touched under a dimmed screen only
GUIDE_SPOT_HINTS = ('释放奇波技能',)
# Guides only the player goes on with, those the game offers its skip for: pulls, crafting, buying, a fight, 多人模式.
# The sale and the order too: goods are given, but the guide takes the first card of the list whatever it is, that may
# be goods of the player. Not the steps of a duel lesson
GUIDE_LEFT_WORDS = (
    '点击观测', '点击展开菜单', '星结卡配方', '点击MAX', '开始生产按钮',
    '点击主线委托', '点击开始委托', '模式选择按钮', '多人模式', '选择金麦种子', '点击全部购买',
    '都是星临者需要的', '点击进行跳转', '我的宝贝货真价实', '这次是新客优惠', '一键添加按钮',
    '这次送你一些货物', '这批货物在涨价', '确认按钮', '试试完成一次地区订单',
)
# 跳过引导 at the top right, from the page of the client (pageGuideSkip). It shows up when a step stands for 180 s
GUIDE_SKIP = ClickButton((1174, 10, 1260, 47), name='GUIDE_SKIP')
OCR_GUIDE_SKIP = Ocr((1164, 4, 1270, 54), name='OCR_GUIDE_SKIP')
# Seconds the skip is waited for, with its question 是否跳过当前引导
GUIDE_SKIP_WAIT = 240
# Fills the snack bag of the mount from the food. The setting 自动向坐骑零食袋放入食物 does so anyway: answered if it
# is on
GUIDE_SPOT_FEED = '一键添加按钮'
# A step answered this often without effect is left to the player too. The same step has the same word and its button
# within this many pixels, the text may be read differently each time
GUIDE_SPOT_TRIES = 6
GUIDE_SPOT_SAME = 24
# Seconds a forced guide nobody answers stands before the player is asked. The text is written by then, hints that are
# not forced are gone (10 s), and tasks with an answer of their own (duel lessons) have given it
GUIDE_SPOT_WAIT = 15
# Seconds after an answer in which the next step comes up: the pages the guide opened are left alone
GUIDE_SPOT_PAUSE = 5
# Bubbles in a row that are no repeated click, the longest guide has 14
GUIDE_BUBBLE_LIMIT = 40
# The star is the same on all sides of a bubble, turned by 90 degrees each. 0.954 and more on nine frames, no other
# frame of the collection has more than 0.932 or a bubble with more than 0.908
GUIDE_SPOT_SIMILARITY = 0.94
# The same at half the size: 0.939 and more
GUIDE_SPOT_FLOOR = 0.88
# The arrow of a talk: 0.931 and more on six frames of the event page and the duel lessons, 0.785 at most elsewhere. At
# half the size 0.731 and more
GUIDE_BUBBLE_SIMILARITY = 0.87
GUIDE_BUBBLE_FLOOR = 0.62
# From the star to the button: the middle of the lit area, but no further than this, a list is lit as a whole
GUIDE_SPOT_REACH = 57
# Mean brightness of a frame, no more than this under a guide (39 to 62 seen, a bright day in the world 110 to 150)
GUIDE_SPOT_DIMMED = 110
# Of 144 fields of a dimmed frame, those with something bright: 9 to 36 seen, all of the bubble and the button. 69 and
# more under a guide that does not dim
GUIDE_SPOT_BRIGHT_FIELDS = 38
# The latency and the UID of the player stay bright, 3 fields more (12-23: they alone hid a guide that locked its page)
GUIDE_SPOT_UID = (0, 690, 270, 720)


def _half(luma):
    return cv2.resize(luma, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)


def _find(luma, half, template, floor, similarity, tries=8):
    """
    Search a small mark on the whole frame: at half the size first, a quarter of the time (this runs once a second)

    Args:
        luma (np.ndarray): The frame
        half (np.ndarray): The same at half the size
        template (np.ndarray): Luma of the mark
        floor (float): Similarity at half the size from which on a place is looked at in full
        similarity (float): Similarity in full
        tries (int): Places to look at

    Returns:
        tuple[float, tuple[int, int, int, int]] | None: Similarity and area of the best place
    """
    height, width = template.shape[:2]
    scores = cv2.matchTemplate(half, _half(template), cv2.TM_CCOEFF_NORMED)
    best = None
    for _ in range(tries):
        _, score, _, (x, y) = cv2.minMaxLoc(scores)
        if score < floor:
            break
        scores[max(y - 3, 0):y + 4, max(x - 3, 0):x + 4] = 0
        left, top = max(2 * x - 4, 0), max(2 * y - 4, 0)
        window = luma[top:2 * y + height + 5, left:2 * x + width + 5]
        if window.shape[0] < height or window.shape[1] < width:
            continue
        _, score, _, (dx, dy) = cv2.minMaxLoc(cv2.matchTemplate(window, template, cv2.TM_CCOEFF_NORMED))
        if score >= similarity and (best is None or score > best[0]):
            x, y = left + dx, top + dy
            best = score, (x, y, x + width, y + height)
    return best


def guide_arrow(image):
    """
    Args:
        image (np.ndarray):

    Returns:
        tuple[int, int, int, int] | None: Area of the arrow in the corner of a talk
    """
    luma = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    half = _half(luma)
    found = [
        _find(luma, half, template.image_luma, GUIDE_BUBBLE_FLOOR, GUIDE_BUBBLE_SIMILARITY)
        for template in get_button(GUIDE_BUBBLE_NEXT).templates]
    return max((f for f in found if f is not None), default=(0, None))[1]


def guide_stars(image, similarity=GUIDE_SPOT_SIMILARITY):
    """
    Args:
        image (np.ndarray):
        similarity (float):

    Returns:
        list[tuple[int, int, int, int]]: Areas that look like the star of a bubble, the best first
    """
    luma = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    half = _half(luma)
    found = [
        _find(luma, half, np.ascontiguousarray(np.rot90(template.image_luma, turns)),
              GUIDE_SPOT_FLOOR, similarity)
        for template in get_button(GUIDE_SPOT).templates for turns in range(4)]
    return [area for _, area in sorted((f for f in found if f is not None), reverse=True)]


def _lit_middle(image, x, y, dx, dy):
    """
    The lit area has a white line round it with a teal glow outside.

    Args:
        image (np.ndarray):
        x (int): Middle of the star
        y (int):
        dx (int): Way to the button, one of the two is 0
        dy (int):

    Returns:
        int: Distance to the middle of the lit area, GUIDE_SPOT_REACH if that is nearer or the lines are not seen
    """
    line = []
    for step in range(14, 2 * GUIDE_SPOT_REACH):
        px, py = x + dx * step, y + dy * step
        if not (0 <= px < image.shape[1] and 0 <= py < image.shape[0]):
            break
        side = image[py - 4 * abs(dx):py + 4 * abs(dx) + 1, px - 4 * abs(dy):px + 4 * abs(dy) + 1]
        line.append(side.reshape(-1, 3).mean(axis=0) if side.size else np.zeros(3))
    white = [bool(p[1] >= 220) for p in line]
    glow = [bool(p[1] - p[0] >= 25 and 90 <= p[1] < 220) for p in line]
    near = next((i for i in range(3, len(line)) if white[i] and any(glow[i - 3:i])), None)
    if near is None:
        return GUIDE_SPOT_REACH
    far = next((i for i in range(near + 16, len(line) - 3) if white[i] and any(glow[i + 1:i + 4])), None)
    if far is None:
        return GUIDE_SPOT_REACH
    return min(GUIDE_SPOT_REACH, 14 + (near + far) // 2)


def guide_spot(image, star):
    """
    Args:
        image (np.ndarray):
        star (tuple[int, int, int, int]): Area of the star

    Returns:
        tuple[tuple, tuple] | None: Area of the bubble, area to touch; None if no bubble hangs on the star
    """
    x, y = (star[0] + star[2]) // 2, (star[1] + star[3]) // 2
    left, top = max(x - 420, 0), max(y - 160, 0)
    white = (image[top:y + 160, left:x + 420].min(axis=2) > 200).astype(np.uint8)
    count, _, stats, _ = cv2.connectedComponentsWithStats(white, connectivity=4)
    best = None
    for x1, y1, width, height, size in stats[1:count].tolist():
        # The portrait of a talk covers a part, 0.57 is the least seen
        if width < 120 or not 45 <= height <= 200 or size < width * height * 0.5:
            continue
        area = (left + x1, top + y1, left + x1 + width, top + y1 + height)
        # Distance of the star to the four sides, and where the button is from there
        sides = [
            (abs(x - area[0]), area[1] <= y <= area[3], (-1, 0)),
            (abs(x - area[2]), area[1] <= y <= area[3], (1, 0)),
            (abs(y - area[1]), area[0] <= x <= area[2], (0, -1)),
            (abs(y - area[3]), area[0] <= x <= area[2], (0, 1)),
        ]
        near = [(distance, way) for distance, beside, way in sides if beside and distance <= 24]
        if near and (best is None or min(near)[0] < best[0]):
            best = (*min(near), area)
    if best is None:
        return None
    _, (dx, dy), area = best
    reach = _lit_middle(image, x, y, dx, dy)
    tx, ty = x + dx * reach, y + dy * reach
    if not (8 <= tx < 1272 and 8 <= ty < 712):
        return None
    return area, (tx - 6, ty - 6, tx + 6, ty + 6)


def is_dimmed(image):
    """
    Args:
        image (np.ndarray):

    Returns:
        bool: If the screen lies under a guide. The HUD on a dark night has bright icons all round it
    """
    bright = (image.min(axis=2) > 150).astype(np.uint8)
    x1, y1, x2, y2 = GUIDE_SPOT_UID
    bright[y1:y2, x1:x2] = 0
    height, width = bright.shape[0] // 9, bright.shape[1] // 16
    fields = bright[:height * 9, :width * 16].reshape(9, height, 16, width).sum(axis=(1, 3))
    return int((fields >= 20).sum()) <= GUIDE_SPOT_BRIGHT_FIELDS


def read_guide(image, similarity=GUIDE_SPOT_SIMILARITY):
    """
    Args:
        image (np.ndarray):
        similarity (float): Of the star. Lower for a task that knows every text a guide can have on its pages

    Returns:
        tuple[str, tuple] | None: What the bubble of a forced guide says without punctuation, and the area to touch
    """
    # Only a dark screen is worth the search
    if image is None or image.shape[:2] != (720, 1280) or float(image[::16, ::16].mean()) > GUIDE_SPOT_DIMMED:
        return None
    for star in guide_stars(image, similarity):
        spot = guide_spot(image, star)
        if spot is None:
            continue
        bubble, target = spot
        text = ''.join(row.ocr_text for row in Ocr(bubble, name='OCR_GUIDE_SPOT').detect_and_ocr(image))
        return re.sub(r'\W', '', text), target
    return None


def answered_word(text, before=''):
    """
    Args:
        text (str): Of the bubble of a forced guide
        before (str): Text of the step answered just before

    Returns:
        str: The word that makes APC do what it asks for, '' if it is left to the player
    """
    for word in GUIDE_SPOT_WORDS:
        if has_word(text, word):
            return word
    for word in GUIDE_SPOT_TEXTS:
        if text in variants(word):
            return word
    for word, after in GUIDE_SPOT_AFTER.items():
        if has_word(text, word) and has_any_word(before, word, *after):
            return word
    return ''


def is_answered(text, before=''):
    """
    Args:
        text (str): Of the bubble of a forced guide
        before (str): Text of the step answered just before

    Returns:
        bool: If APC does what it asks for
    """
    return bool(answered_word(text, before))


def find_waiting_guide(image):
    """
    For a task that got stuck in a loop without popups

    Args:
        image (np.ndarray): The last screenshot

    Returns:
        str: Text of the guide only the player can go on with, '' if there is none
    """
    found = read_guide(image)
    if found is None or not found[0] or is_answered(found[0]) or not is_dimmed(image):
        return ''
    return found[0]


def guide_on_screen(image):
    """
    For a look at a game the player may be working on

    Args:
        image (np.ndarray):

    Returns:
        str: Text of the guide, 'talk' for a talk, '' if there is none
    """
    found = read_guide(image)
    if found is not None and found[0] and is_dimmed(image):
        return found[0]
    if image is not None and image.shape[:2] == (720, 1280) and guide_arrow(image) is not None:
        return 'talk'
    return ''


class GuideHandler(PopupHandler):
    @cached_property
    def guide_timer_look(self):
        return Timer(1)

    @cached_property
    def _guide_state(self):
        """
        Returns:
            dict: before: text of the last answer. paused: runs for GUIDE_SPOT_PAUSE after it. after: how long that
                answer explains the next step. tries: [word, target, answers] of each step. spot, seen, wait: the guide
                nobody answers, when it was last seen and for how long. bubbles, bubble_seen: talks in a row
        """
        return {
            'before': '', 'paused': Timer(GUIDE_SPOT_PAUSE), 'after': Timer(GUIDE_SPOT_AFTER_SECONDS), 'tries': [],
            'spot': None, 'seen': Timer(10), 'wait': Timer(GUIDE_SPOT_WAIT),
            'bubbles': 0, 'bubble_seen': Timer(20),
        }

    def _guide_went_on(self, button):
        """
        A guide has more steps than a loop has seconds and the click record has room for
        """
        self.device.click_record_remove(button)
        self.loop_timeouts_reset()

    def handle_guide(self):
        """
        Returns:
            bool: If a talk or a forced touch was answered

        Raises:
            GuideWaitsError: If a forced guide only the player can go on with stands for GUIDE_SPOT_WAIT
        """
        if not self.guide_timer_look.reached():
            return False
        self.guide_timer_look.reset()
        return self.handle_guide_bubble() or self.handle_guide_spot()

    def guide_running(self):
        """
        Returns:
            bool: If a step was answered a moment ago and the next one is about to come
        """
        paused = self._guide_state['paused']
        return paused.started() and not paused.reached()

    def handle_guide_bubble(self, interval=1):
        """
        The guide of a page on its first visit: speech bubbles one after another, each with an arrow in its
        corner once its text is written. The page is drawn beneath them and matches, a tap only turns the bubble.

        Returns:
            bool: If clicked
        """
        image = self.device.image
        if image is None or image.shape[:2] != (720, 1280) or not self.interval_is_reached(
                GUIDE_BUBBLE_NEXT, interval=interval):
            return False
        area = guide_arrow(image)
        if area is None:
            return False
        self.device.click(ClickButton(area, name='GUIDE_BUBBLE_NEXT'))
        self.interval_reset(GUIDE_BUBBLE_NEXT, interval=interval)
        logger.info('Guide bubble: next')
        state = self._guide_state
        if not state['bubble_seen'].started() or state['bubble_seen'].reached():
            state['bubbles'] = 0
        state['bubble_seen'].reset()
        state['bubbles'] += 1
        if state['bubbles'] <= GUIDE_BUBBLE_LIMIT:
            self._guide_went_on(GUIDE_BUBBLE_NEXT)
        return True

    def handle_guide_spot(self, interval=2.5):
        """
        The forced guide of a first visit (12-22 a new player: 长按打开坐骑轮盘 at the first mount of a walk,
        GameStuckError; 请取消选择这位对决者 on the duel map, GameTooManyClickError).

        Returns:
            bool: If touched

        Raises:
            GuideWaitsError: See handle_guide()
        """
        found = read_guide(self.device.image)
        if found is None or not found[0]:
            self._guide_state['spot'] = None
            return False
        text, target = found
        state = self._guide_state
        after = state['after']
        before = state['before'] if after.started() and not after.reached() else ''
        word = answered_word(text, before)
        if not word and has_word(text, GUIDE_SPOT_FEED) and self._guide_may_feed():
            word = GUIDE_SPOT_FEED
        if not word:
            return self._guide_wait(text, target)
        if word in GUIDE_SPOT_HINTS and not is_dimmed(self.device.image):
            return False
        step = self._guide_step(word, target)
        if step[2] >= GUIDE_SPOT_TRIES:
            return self._guide_wait(text, target)
        button = ClickButton(target, name='GUIDE_SPOT_TARGET')
        if not self.interval_is_reached(button, interval=interval):
            return False
        logger.info(f'Guide of the first visit: {text}')
        if has_word(text, '长按'):
            self.device.long_click(button)
        else:
            self.device.click(button)
        self.interval_reset(button, interval=interval)
        if word in GUIDE_SPOT_RESULT and not step[2]:
            logger.info(f'Set up by the guide of the game: {GUIDE_SPOT_RESULT[word]}')
        step[2] += 1
        state.update(before=text, spot=None)
        state['paused'].reset()
        after.reset()
        self._guide_went_on(button)
        return True

    def _guide_step(self, word, target):
        """
        Args:
            word (str): The word the step is answered for
            target (tuple[int, int, int, int]): Its button

        Returns:
            list: The entry of `tries` it belongs to
        """
        tries = self._guide_state['tries']
        for step in tries:
            if step[0] == word and all(abs(a - b) <= GUIDE_SPOT_SAME for a, b in zip(step[1], target)):
                return step
        tries.append([word, target, 0])
        return tries[-1]

    def _guide_may_feed(self):
        """
        Returns:
            bool: The setting of the open world tasks to fill the snack bag of the mount
        """
        return bool(self.config.cross_get('WorldExplore', 'MountFeed', 'Enable'))

    def _guide_wait(self, text, target):
        """
        Returns:
            bool: If the guide was skipped

        Raises:
            GuideWaitsError: If the guide stands for GUIDE_SPOT_WAIT
        """
        state = self._guide_state
        # The text is written letter by letter, its place stays
        old = state['spot']
        same = old is not None and all(abs(a - b) <= 8 for a, b in zip(old, target)) and not state['seen'].reached()
        state['spot'] = target
        state['seen'].reset()
        if not same:
            logger.warning(f'A guide of the game waits for the player: {text}')
            state['wait'].reset()
            return False
        # In the open world a hint may stand until its button is used, the rest of the screen answers meanwhile
        if not state['wait'].reached() or not is_dimmed(self.device.image):
            return False
        if self.guide_may_skip(text) and self.guide_skip():
            state['spot'] = None
            self.loop_timeouts_reset()
            return True
        raise GuideWaitsError(text)

    def guide_may_skip(self, text):
        """
        Args:
            text (str): Of a guide nobody answers

        Returns:
            bool: If the player wants the skip of the game for it
        """
        return self.config.ErrorHandling.FirstVisitGuide == 'skip' and has_any_word(text, *GUIDE_LEFT_WORDS)

    def guide_skip(self):
        """
        Wait for the skip the game itself offers when a step of a guide stands for 3 minutes, and take it. Nothing but
        跳过引导 and the 确认 of its question is pressed.

        Returns:
            bool: If the guide is gone
        """
        logger.info('The game offers to skip this guide after 3 minutes, wait for it')
        look = Timer(1)
        gone = Timer(4, count=3).start()
        asked = False
        for _ in self.loop(timeout=GUIDE_SKIP_WAIT):
            # Nothing moves until then
            self.device.stuck_record_clear()
            if not look.reached():
                continue
            look.reset()
            if asked and has_word(self.dialog_text(), '是否跳过当前引导'):
                self.appear_then_click(POPUP_CONFIRM, interval=3)
                gone.reset()
                continue
            found = read_guide(self.device.image)
            if found is None:
                if gone.reached():
                    logger.info('The guide is over' if asked else 'The guide is gone, somebody went on with it')
                    return True
                continue
            gone.reset()
            if not has_any_word(found[0], *GUIDE_LEFT_WORDS):
                logger.info(f'The guide went on: {found[0]}')
                return True
            if has_word(OCR_GUIDE_SKIP.ocr_single_line(self.device.image), '跳过引导') \
                    and self.click_interval(GUIDE_SKIP, interval=8):
                asked = True
        logger.warning('The skip of the game did not show up')
        return False
