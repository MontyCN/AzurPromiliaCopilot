"""
The forced guides of the game on a first visit: the screen is dimmed but for one button, a white bubble says what to do
with it, and a star on the side of the bubble points at the button. The game takes no other touch.

Those of the mount roulette, the snack bag and the maps are answered. All others stay for the player, a touch they ask
for may spend something.
"""
import re

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.ext.cache import cached_property
from alasio.logger import logger

from assets.base.popup.asset import GUIDE_SPOT
from module.base.button import ClickButton, get_button
from module.base.words import has_any_word, has_word
from module.ocr.ocr import Ocr
from tasks.base.popup import PopupHandler

# Words of the forced touches that are answered (guide_words of the client): opening, closing and selecting
GUIDE_SPOT_WORDS = (
    # The mount: roulette and snack bag
    '坐骑轮盘', '进行骑乘', '坐骑零食袋', '点击关闭',
    # The map: level, explored share, duelists
    '点击打开地图', '地图等级按钮', '区域探索度', '探索度奖励', '这位对决者', '地区等级',
)
# Words that mean something harmless only after another guide: 确认 closes the edited roulette, or sells goods
GUIDE_SPOT_AFTER = {'确认按钮': '坐骑轮盘'}
GUIDE_SPOT_AFTER_SECONDS = 30
# Fills the snack bag of the mount from the food. The setting 自动向坐骑零食袋放入食物 does so anyway: answered if it
# is on
GUIDE_SPOT_FEED = '一键添加按钮'
# A step answered this often without effect is left alone
GUIDE_SPOT_TRIES = 6
# Seconds after an answer in which the next step comes up: the pages the guide opened are left alone
GUIDE_SPOT_PAUSE = 5
# The star is the same on all sides of a bubble, turned by 90 degrees each. 0.954 and more on nine frames, no other
# frame of the collection has more than 0.932 or a bubble with more than 0.908
GUIDE_SPOT_SIMILARITY = 0.94
# The same at half the size: 0.939 and more
GUIDE_SPOT_FLOOR = 0.88
# From the star to the button: the middle of the lit area, but no further than this, a list is lit as a whole
GUIDE_SPOT_REACH = 57
# Mean brightness of a frame, no more than this under a guide (39 to 62 seen, a bright day in the world 110 to 150)
GUIDE_SPOT_DIMMED = 110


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


def guide_stars(image):
    """
    Args:
        image (np.ndarray):

    Returns:
        list[tuple[int, int, int, int]]: Areas that look like the star of a bubble, the best first
    """
    luma = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    half = _half(luma)
    found = [
        _find(luma, half, np.ascontiguousarray(np.rot90(template.image_luma, turns)),
              GUIDE_SPOT_FLOOR, GUIDE_SPOT_SIMILARITY)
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
        if width < 120 or not 45 <= height <= 200 or size < width * height * 0.6:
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


def read_guide(image):
    """
    Args:
        image (np.ndarray):

    Returns:
        tuple[str, tuple] | None: What the bubble of a forced guide says without punctuation, and the area to touch
    """
    # Only a dark screen is worth the search
    if image is None or image.shape[:2] != (720, 1280) or float(image[::16, ::16].mean()) > GUIDE_SPOT_DIMMED:
        return None
    for star in guide_stars(image):
        spot = guide_spot(image, star)
        if spot is None:
            continue
        bubble, target = spot
        text = ''.join(row.ocr_text for row in Ocr(bubble, name='OCR_GUIDE_SPOT').detect_and_ocr(image))
        return re.sub(r'\W', '', text), target
    return None


def is_answered(text, before=''):
    """
    Args:
        text (str): Of the bubble of a forced guide
        before (str): Text of the step answered just before

    Returns:
        bool: If APC does what it asks for
    """
    if has_any_word(text, *GUIDE_SPOT_WORDS):
        return True
    return any(has_word(text, word) and has_word(before, after) for word, after in GUIDE_SPOT_AFTER.items())


class GuideHandler(PopupHandler):
    @cached_property
    def guide_timer_look(self):
        return Timer(1)

    @cached_property
    def _guide_state(self):
        """
        Returns:
            dict: before: text of the last answer that says what the guide is about. paused: runs for GUIDE_SPOT_PAUSE
                after it. after: how long it explains the next step. tries: answers per text. left: the last guide
                nobody answers, for the log
        """
        return {
            'before': '', 'paused': Timer(GUIDE_SPOT_PAUSE), 'after': Timer(GUIDE_SPOT_AFTER_SECONDS), 'tries': {},
            'left': '',
        }

    def guide_running(self):
        """
        Returns:
            bool: If a step was answered a moment ago and the next one is about to come
        """
        paused = self._guide_state['paused']
        return paused.started() and not paused.reached()

    def handle_guide_spot(self, interval=2.5):
        """
        The forced guide of a first visit (12-22 a new player: 长按打开坐骑轮盘 at the first mount of a walk,
        GameStuckError; 请取消选择这位对决者 on the duel map, GameTooManyClickError).

        Returns:
            bool: If touched
        """
        if not self.guide_timer_look.reached():
            return False
        self.guide_timer_look.reset()
        found = read_guide(self.device.image)
        if found is None or not found[0]:
            return False
        text, target = found
        state = self._guide_state
        after = state['after']
        before = state['before'] if after.started() and not after.reached() else ''
        answered = is_answered(text, before) or has_word(text, GUIDE_SPOT_FEED) and self._guide_may_feed()
        if not answered or state['tries'].get(text, 0) >= GUIDE_SPOT_TRIES:
            if text != state['left']:
                state['left'] = text
                logger.warning(f'A guide of the game waits for the player: {text}')
            return False
        button = ClickButton(target, name='GUIDE_SPOT_TARGET')
        if not self.interval_is_reached(button, interval=interval):
            return False
        logger.info(f'Guide of the first visit: {text}')
        if has_word(text, '长按'):
            self.device.long_click(button)
        else:
            self.device.click(button)
        self.interval_reset(button, interval=interval)
        state['tries'][text] = state['tries'].get(text, 0) + 1
        if not any(has_word(text, word) for word in GUIDE_SPOT_AFTER):
            state['before'] = text
        state['paused'].reset()
        after.reset()
        # A guide has more steps than the click record has room for, the same step is bounded by the tries
        self.device.click_record_remove(button)
        return True

    def _guide_may_feed(self):
        """
        Returns:
            bool: The setting of the open world tasks to fill the snack bag of the mount
        """
        return bool(self.config.cross_get('WorldExplore', 'MountFeed', 'Enable'))
