"""
The pages of a training sim (花会缘结之约, 刃鸣！狩猎盛典！) and what is written on them. The two events have the same
pages in other colours and moved a little, so a page is told by a language-free icon of each event (assets/event/sim)
and the texts are read in boxes that hold both.
"""
import re
from dataclasses import dataclass

import cv2
import numpy as np
from alasio.base.image.imfile import crop
from alasio.logger import logger

from assets.combat.finish.asset import DEFEAT_CHECK
from assets.event.sim.asset import (
    SIM_CARD_LEAVE,
    SIM_CARD_START,
    SIM_DAY_CHECK,
    SIM_END_CHECK,
    SIM_ENDING_GO,
    SIM_GUILD_CHECK,
    SIM_HUB_CHECK,
    SIM_OUTING_CHECK,
    SIM_PANEL_CHECK,
    SIM_RESULT_CHECK,
    SIM_RUN_CHECK,
    SIM_SHOP_LEAVE,
    SIM_TEAM_CLOSE,
    SIM_TEXT_BUTTON,
    SIM_TEXT_NEXT,
    SIM_TRAIN_CHECK,
    SIM_TRIAL_SKIP,
    SIM_TRIAL_START,
    SIM_TRIAL_TEAM,
)
from module.base.button import ClickButton
from module.ocr.keyword import normalize
from module.ocr.ocr import Ocr
from tasks.event.sim.data import SimData
from tasks.event.sim.digits import SIM_DAY_DIGITS, SIM_DIGITS
from tasks.event.sim.policy import RunState
from tasks.event.stage import EnlargedOcr

# Run page
OCR_SIM_STAMINA = Ocr((262, 242, 398, 270), name='OCR_SIM_STAMINA')
OCR_SIM_ATTRS = Ocr((36, 408, 420, 438), name='OCR_SIM_ATTRS')
# 下次考核推荐：修行境界1, the end tells the next trial
OCR_SIM_TRIAL_RANK = Ocr((70, 264, 402, 292), name='OCR_SIM_TRIAL_RANK')
# 剩余 3 DAYS, a digit in the hand of the event: 17 px further right on CN than on JP in 60001. What stands beside it
# is less high
SIM_DAYS_AREA = {60001: (948, 32, 1003, 82), 60002: (982, 30, 1026, 86)}
SIM_DAYS_HEIGHT = (30, 50)
# 3/3 right of it
OCR_SIM_ACTIONS = Ocr((1040, 56, 1160, 88), name='OCR_SIM_ACTIONS')
OCR_SIM_MONEY = Ocr((590, 24, 758, 56), name='OCR_SIM_MONEY')
# 下次出征后需还款：40000 below it
OCR_SIM_DEBT = Ocr((510, 54, 748, 77), name='OCR_SIM_DEBT')
OCR_SIM_STATUS = Ocr((30, 485, 420, 622), name='OCR_SIM_STATUS')
# The face behind the stamina: green in a good mood, blue in a calm one, else low
SIM_MOOD_AREA = (336, 244, 418, 268)
SIM_TRAIN = ClickButton((1002, 330, 1024, 440), name='SIM_TRAIN')
SIM_REST = ClickButton((1100, 440, 1132, 540), name='SIM_REST')

# Training page: the four trainings, the chosen one stands higher
SIM_TRAIN_X = (433, 571, 708, 845)
SIM_TRAIN_Y = 588
SIM_TRAIN_CHOSEN_Y = 552
# The name of the chosen one has left the row of the others
SIM_TRAIN_NAME_Y = (653, 663)
# LV.1 of the chosen one, which stands higher still when it is sure to fail
SIM_LEVEL_Y = (630, 653)
SIM_LEVEL_LOST_Y = (598, 622)
# The bubbles +25 at the four gauges, in the order of the attributes. One that gains nothing has none
OCR_SIM_GAINS = {
    60001: tuple(Ocr((x - 30, y - 14, x + 30, y + 12), name='OCR_SIM_GAIN')
                 for x, y in ((1040, 287), (1190, 287), (1040, 439), (1190, 439))),
    60002: tuple(Ocr((x - 30, y - 14, x + 30, y + 12), name='OCR_SIM_GAIN')
                 for x, y in ((1069, 252), (1221, 252), (1069, 393), (1221, 393))),
}
# 修行失败率 33%, the number from the middle of the chosen training
SIM_FAIL_AREA = {60001: (8, 500, 80, 520), 60002: (42, 490, 114, 510)}
SIM_SUPPORTS_AREA = (62, 92, 98, 120)
# 618/800 below the gauges
OCR_SIM_GAUGES = {
    60001: tuple(Ocr(area, name='OCR_SIM_GAUGE') for area in (
        (950, 374, 1035, 398), (1100, 374, 1185, 398), (950, 526, 1035, 550), (1100, 526, 1185, 550))),
    60002: tuple(Ocr(area, name='OCR_SIM_GAUGE') for area in (
        (975, 350, 1075, 373), (1127, 350, 1227, 373), (975, 491, 1075, 514), (1127, 491, 1227, 514))),
}
SIM_TRAIN_MOOD_AREA = (905, 60, 960, 84)
OCR_SIM_TRAIN_STAMINA = Ocr((815, 58, 918, 86), name='OCR_SIM_TRAIN_STAMINA')

# The panel of an event, for the teal frame of a guide: 440 x 70 with 4,700 to 5,300 pixels, 0 to 6 without a guide
SIM_LIT_AREA = (770, 0, 1262, 720)

# Outing map
OCR_SIM_POINTS = Ocr((1085, 60, 1260, 90), name='OCR_SIM_POINTS')
OCR_SIM_MAP = tuple(EnlargedOcr(area, name='OCR_SIM_MAP') for area in (
    (120, 250, 420, 670), (400, 250, 760, 706), (740, 250, 1240, 600), (740, 590, 1000, 706)))
# The options are blue, below them stands 点击选项选择 between two thin lines
SIM_OPTIONS_AREA = (810, 200, 1240, 640)
SIM_OPTIONS_LINES = (860, 672, 1175, 687)
# From the label of an event up to its picture
SIM_PIN_UP = 38
# From the days an event stays up to its label
SIM_PIN_DAYS = 17
# Title of an event, - 融冬湖神·一 -
OCR_SIM_TITLE = Ocr((820, 156, 1230, 196), name='OCR_SIM_TITLE')
# The options 1. 2. 3. end the text of an event
OCR_SIM_TEXT = Ocr((810, 200, 1240, 640), name='OCR_SIM_TEXT')

# 返回 of the result of a trial
SIM_RESULT_BACK = ClickButton((925, 614, 1065, 626), name='SIM_RESULT_BACK')
# 再挑战 of CHALLENGE FAILED, 试炼开始 below the team of a trial
OCR_SIM_END_SCORE = {
    60001: Ocr((1085, 201, 1200, 229), name='OCR_SIM_END_SCORE'),
    60002: Ocr((1085, 180, 1200, 208), name='OCR_SIM_END_SCORE'),
}
SIM_END_BACK = ClickButton((1040, 661, 1140, 679), name='SIM_END_BACK')
# 选择故事走向, asked once two endings could be had: 壹 to 伍 round the picture, the chosen one is red or pink
SIM_ENDING_XY = {
    60001: ((638, 92), (400, 155), (883, 155), (245, 285), (1038, 285)),
    60002: ((638, 93), (357, 171), (920, 175), (184, 358), (1074, 358)),
}
SIM_ENDING_COLOR = {60001: (238, 165, 186), 60002: (205, 45, 55)}
SIM_FAILED_AGAIN = ClickButton((710, 566, 930, 588), name='SIM_FAILED_AGAIN')
SIM_FAILED_BACK = ClickButton((370, 566, 560, 588), name='SIM_FAILED_BACK')
SIM_TRIAL_GO = ClickButton((850, 624, 980, 641), name='SIM_TRIAL_GO')
# Its gold beside the text, where the buttons of both events are, and nearly all pixels of each spot
SIM_TRIAL_GO_COLOR = (245, 213, 109)
SIM_TRIAL_GO_SPOTS = (((790, 620, 830, 646), 930), ((948, 620, 966, 646), 420))
# A tap that does nothing on any page of a run, it goes on where a tap anywhere does
SIM_TAP = ClickButton((610, 285, 670, 315), name='SIM_TAP')


@dataclass
class SimTraining:
    """One training as its page shows it"""
    index: int
    level: int
    gains: dict
    fail: float
    supports: int


@dataclass
class SimPin:
    """An event on the outing map"""
    x: int
    y: int
    label: str
    days: int
    # Its event once its card was read, and the taps for it
    event: int = None
    tries: int = 0

    @property
    def button(self):
        x, y = self.x, self.y - SIM_PIN_UP
        return ClickButton((x - 12, y - 12, x + 12, y + 12), name='SIM_PIN')

    def same(self, other):
        return abs(self.x - other.x) < 12 and abs(self.y - other.y) < 12


@dataclass
class SimOption:
    """A line of the options of an event"""
    number: int
    text: str
    x: int
    y: int

    @property
    def button(self):
        return ClickButton((self.x - 60, self.y - 6, self.x + 60, self.y + 6), name=f'SIM_OPTION_{self.number}')


# A whole number in what SIM_DIGITS reads: nothing unknown at its ends
NUMBER = r'(?<![\d?|/])(\d{1,6})(?![\d?|/])'


def longest_run(row):
    """
    Args:
        row (np.ndarray): bool

    Returns:
        int: Most of them in a row that are true
    """
    edges = np.flatnonzero(np.diff(np.concatenate(([0], row.astype(np.int8), [0]))))
    return int((edges[1::2] - edges[::2]).max()) if len(edges) else 0


def parse_attrs(results, attrs):
    """
    Args:
        results (list): OCR results of the row of values, left to right
        attrs (list[int]):

    Returns:
        dict[int, int] | None: None if not all of them were read
    """
    rows = [(r.center[0], int(m[1])) for r in results if (m := re.search(r'(\d+)', r.ocr_text))]
    if len(rows) != len(attrs):
        return None
    return dict(zip(attrs, [value for _, value in sorted(rows)]))


def parse_gain(text):
    """
    Args:
        text (str): Bubble at a gauge, +25

    Returns:
        int: 0 without a bubble
    """
    m = re.fullmatch(r'\D{0,2}(\d{1,3})\D?', text.replace(' ', ''))
    return int(m[1]) if m else 0


def parse_options(results):
    """
    Args:
        results (list): OCR results of the text of an event

    Returns:
        list[SimOption]: 1. 2. 3., a long one takes two lines
    """
    rows = sorted(((int(r.center[1]), int(r.center[0]), r.ocr_text.strip()) for r in results))
    out = []
    for y, x, text in rows:
        m = re.match(r'([1-9])\s*[.．、,]\s*(.*)', text)
        if m and int(m[1]) == len(out) + 1:
            out.append(SimOption(int(m[1]), '', x, y))
    for index, option in enumerate(out):
        # The number may be read apart from its text, which stands beside it or goes on in the line below
        end = out[index + 1].y - 12 if index + 1 < len(out) else option.y + 40
        parts = sorted((max(y - option.y - 11, 0) // 12, x, text) for y, x, text in rows if option.y - 12 < y < end)
        option.text = re.sub(r'^[1-9]\s*[.．、,]\s*', '', ''.join(text for *_, text in parts))
    return out


class SimPage:
    """
    Mixin of a UI: reads the pages of the sim `self.sim`.
    """
    sim: SimData
    state: RunState
    # Level of each training as it was read last
    sim_levels: dict

    def sim_page(self):
        """
        Returns:
            str: Name of the page of the run on the screenshot, '' if it is none of them
        """
        if self.appear(SIM_PANEL_CHECK):
            if self.appear(SIM_CARD_START) and self.appear(SIM_CARD_LEAVE):
                return 'card'
            if self.appear(SIM_TEXT_BUTTON):
                return 'text_button'
            if self.appear(SIM_TEXT_NEXT):
                return 'text_next'
            return 'text'
        if self.appear(SIM_SHOP_LEAVE):
            return 'shop'
        if self.appear(SIM_ENDING_GO):
            return 'ending'
        if self.appear(SIM_END_CHECK):
            return 'end'
        if self.appear(SIM_GUILD_CHECK):
            return 'guild'
        if self.appear(SIM_TEAM_CLOSE):
            return 'team'
        if self.appear(SIM_OUTING_CHECK):
            return 'outing'
        if self.appear(SIM_TRAIN_CHECK):
            return 'train'
        if self.appear(SIM_RUN_CHECK):
            return 'trial' if self.appear(SIM_TRIAL_START) else 'run'
        if self.appear(SIM_DAY_CHECK):
            return 'day'
        if self.appear(SIM_RESULT_CHECK):
            return 'result'
        if self.is_sim_trial_team():
            return 'trial_team'
        if self.appear(DEFEAT_CHECK):
            return 'defeat'
        if self.appear(SIM_HUB_CHECK):
            return 'hub'
        return ''

    def sim_lit_button(self):
        """
        A guide on the panel of an event leaves the panel bright and puts a teal frame around the only button that
        reacts. Its star lies on the text of the panel, read_guide does not find it there.

        Returns:
            tuple[int, int, int, int] | None: Area of that button
        """
        x, y = SIM_LIT_AREA[:2]
        r, g, b = cv2.split(crop(self.device.image, SIM_LIT_AREA, copy=False).astype(np.int16))
        teal = (g - r >= 20) & (b - r >= 20) & (g >= 170) & (g >= b - 14)
        count, _, stats, _ = cv2.connectedComponentsWithStats(teal.astype(np.uint8), connectivity=8)
        for left, top, width, height, size in stats[1:count].tolist():
            if width >= 400 and 50 <= height <= 110 and size >= 3000:
                # Without the glow
                return x + left + 30, y + top + 18, x + left + width - 30, y + top + height - 18
        return None

    def is_sim_trial_team(self):
        """
        The mark of the page is thin and lies on the blurred world, a bright place takes its score to 0.8. The start
        button is solid.
        """
        if self.appear(SIM_TRIAL_TEAM):
            return True
        return all(self.image_color_count(area, color=SIM_TRIAL_GO_COLOR, threshold=221, count=count)
                   for area, count in SIM_TRIAL_GO_SPOTS) and self.appear(SIM_TRIAL_TEAM, similarity=0.6)

    def sim_ending_chosen(self):
        """
        Returns:
            int | None: Index of the ending that is chosen
        """
        color = self.sim_layout(SIM_ENDING_COLOR)
        for index, (x, y) in enumerate(self.sim_layout(SIM_ENDING_XY)):
            if self.image_color_count((x - 20, y - 20, x + 20, y + 20), color=color, threshold=190, count=300):
                return index
        return None

    def sim_layout(self, table):
        """
        Args:
            table (dict): Event id -> what is at another place in each event

        Returns:
            Its entry for this sim. A new event is drawn like the latest one until its own place is known
        """
        return table.get(self.sim.id) or table[max(table)]

    def sim_trial_can_skip(self):
        return self.appear(SIM_TRIAL_SKIP)

    """
    Run page
    """

    def sim_read_stamina(self, ocr=OCR_SIM_STAMINA):
        m = re.search(r'(?<![\d?|])(\d{1,3})/1\d\d', SIM_DIGITS.read(self.device.image, ocr.area)) \
            or re.search(r'(\d{1,3})\s*/\s*1\d\d', ocr.ocr_single_line(self.device.image))
        return int(m[1]) if m else None

    def sim_attr_near(self, attr, value):
        """
        Returns:
            bool: If the value can be what comes after the one known: a digit lost to the picture behind it cannot
        """
        before = self.state.attrs.get(attr)
        return before is None or before - 50 <= value <= before + 250

    def sim_read_attrs(self):
        text = SIM_DIGITS.read(self.device.image, OCR_SIM_ATTRS.area)
        values = [int(value) for value in re.findall(r'\d+', text)]
        if len(values) == len(self.sim.attrs) and '?' not in text:
            attrs = dict(zip(self.sim.attrs, values))
            # Something touches a number: only next to one that is known
            if '|' not in text.strip('| ') or self.state.attrs and all(map(self.sim_attr_near, attrs, values)):
                return attrs
        if not values:
            # A supporter says something over them
            return None
        return parse_attrs(OCR_SIM_ATTRS.detect_and_ocr(self.device.image), self.sim.attrs)

    def sim_read_trial_rank(self):
        """
        Returns:
            int | None: 境界 the next trial recommends
        """
        # Only behind its words: a supporter talks over the line, にた多近つわ83 was read there
        m = re.search(r'(?:境界|等[级級]|レ[ベペ]ル)\D?(\d)\D?$', OCR_SIM_TRIAL_RANK.ocr_single_line(self.device.image))
        return int(m[1]) if m else None

    def sim_read_days(self):
        """
        Returns:
            int | None: Days to the next trial, today included
        """
        text = SIM_DAY_DIGITS.read(self.device.image, self.sim_layout(SIM_DAYS_AREA), height=SIM_DAYS_HEIGHT)
        # One digit and nothing beside it, OCR took a part of a 1 for a C
        m = re.fullmatch(r'\D*([1-5])\D*', text)
        return int(m[1]) if m else None

    def sim_read_counter(self, ocr):
        """
        Returns:
            int | None: What is left of a counter such as 「2/3」
        """
        # The total does not matter and is not always a glyph that is known. OCR takes the slash for a 1
        m = re.search(r'(\d)/[\d?]', SIM_DIGITS.read(self.device.image, ocr.area))
        if not m:
            text = ocr.ocr_single_line(self.device.image)
            m = re.search(r'(\d)\s*/\s*\d', text) or re.search(r'(\d)\s*1\s*\d', text)
        return int(m[1]) if m else None

    def sim_read_actions(self):
        return self.sim_read_counter(OCR_SIM_ACTIONS)

    def sim_read_points(self):
        """
        Returns:
            int | None: Outing points left today
        """
        return self.sim_read_counter(OCR_SIM_POINTS)

    def sim_read_money(self):
        text = SIM_DIGITS.read(self.device.image, OCR_SIM_MONEY.area, height=(8, 20))
        values = re.findall(NUMBER, text)
        if len(values) == 1 and '?' not in text:
            return int(values[0])
        text = re.sub(r'\D', '', OCR_SIM_MONEY.ocr_single_line(self.device.image))
        return int(text) if text else None

    def sim_read_debt(self):
        """
        Returns:
            int: To pay after the next trial, with the instalments of what was bought
        """
        m = re.search(r'(\d{4,6})\D*$', OCR_SIM_DEBT.ocr_single_line(self.device.image).replace(',', ''))
        return int(m[1]) if m else 0

    def sim_read_mood(self, area=SIM_MOOD_AREA):
        """
        Returns:
            int: 1 low, 2 calm, 3 good
        """
        if self.image_color_count(area, color=(81, 190, 81), threshold=200, count=60):
            return 3
        if self.image_color_count(area, color=(62, 150, 222), threshold=200, count=60):
            return 2
        return 1

    def sim_read_status(self):
        """
        Returns:
            list[int]: The 缘 / 机缘 the run has
        """
        out = []
        for r in OCR_SIM_STATUS.detect_and_ocr(self.device.image):
            ident = self.sim.match(r.ocr_text, self.sim.status, threshold=0.75)
            if ident is not None and ident not in out:
                out.append(ident)
        return out

    """
    Training page
    """

    def sim_training_chosen(self):
        """
        Returns:
            int | None: Index of the training that stands higher, None while they move
        """
        up, low = SIM_TRAIN_NAME_Y
        counts = [int((self.device.image[up:low, x - 40:x + 40].min(axis=2) > 215).sum()) for x in SIM_TRAIN_X]
        chosen = [i for i, count in enumerate(counts) if count <= 12]
        if len(chosen) != 1 or sorted(counts)[1] < 80:
            return None
        return chosen[0]

    def sim_read_level(self, x, rows):
        area = (x - 35, rows[0], x + 35, rows[1])
        text = SIM_DIGITS.read(self.device.image, area).replace('|', '')
        m = re.search(r'LV(\d)', text)
        if not m and 'LV' in text:
            # Its digit is none of the glyphs
            m = re.search(r'LV\D{0,2}(\d)', Ocr(area, name='OCR_SIM_LEVEL').ocr_single_line(self.device.image))
        return int(m[1]) if m else None

    def sim_read_gain(self, ocr):
        left, up, right, low = ocr.area
        if (self.device.image[up:low, left:right].min(axis=2) > 190).mean() < 0.4:
            return 0
        text = SIM_DIGITS.read(self.device.image, ocr.area, light=False, height=(10, 18))
        m = re.search(r'\+(\d{1,3})(?![\d?])', text)
        return int(m[1]) if m else parse_gain(ocr.ocr_single_line(self.device.image))

    def sim_read_fail(self, x):
        """
        Returns:
            float: 0 without the bubble of 修行失败率
        """
        left, up, right, low = self.sim_layout(SIM_FAIL_AREA)
        ocr = Ocr((x + left, up, x + right, low), name='OCR_SIM_FAIL')
        if (self.device.image[up:low, x + left:x + right].min(axis=2) > 190).mean() < 0.3:
            return 0.
        text = SIM_DIGITS.read(self.device.image, ocr.area, light=False, height=(10, 18))
        m = re.match(r'\|? ?(\d{1,3})(?![\d?])', text) \
            or re.search(r'(\d{1,3})\s*%', ocr.ocr_single_line(self.device.image))
        return min(int(m[1]) / 100, 1.) if m else 0.

    def sim_read_training(self, late=False):
        """
        Args:
            late (bool): Take the last known level for one that is not readable, and a training without points

        Returns:
            SimTraining | None: The chosen training, None while the page moves
        """
        index = self.sim_training_chosen()
        if index is None:
            return None
        x, fail = SIM_TRAIN_X[index], 0.0
        level = self.sim_read_level(x, SIM_LEVEL_Y)
        if level is None:
            level, fail = self.sim_read_level(x, SIM_LEVEL_LOST_Y), 1.0
            if level is None and not late:
                return None
            if level is None:
                level, fail = self.sim_levels.get(index, 1), 0.0
        gains = {attr: self.sim_read_gain(ocr) for attr, ocr in zip(self.sim.attrs, self.sim_layout(OCR_SIM_GAINS))}
        if not any(gains.values()) and not late:
            return None
        fail = fail or self.sim_read_fail(x)
        m = re.search(r'x(\d)', SIM_DIGITS.read(self.device.image, SIM_SUPPORTS_AREA))
        return SimTraining(index=index, level=level, gains=gains, fail=fail, supports=int(m[1]) if m else 0)

    def sim_read_gauges(self):
        """
        Returns:
            dict[int, int] | None: The attributes, None if one was not read
        """
        attrs = {}
        for attr, ocr in zip(self.sim.attrs, self.sim_layout(OCR_SIM_GAUGES)):
            m = re.search(r'(\d{2,4})/', SIM_DIGITS.read(self.device.image, ocr.area))
            if not m or not self.sim_attr_near(attr, int(m[1])):
                m = re.search(r'(\d{2,4})\s*/', ocr.ocr_single_line(self.device.image))
                if not m or not self.sim_attr_near(attr, int(m[1])):
                    return None
            attrs[attr] = int(m[1])
        return attrs

    def sim_training_button(self, index, chosen=False):
        x, y = SIM_TRAIN_X[index], SIM_TRAIN_CHOSEN_Y if chosen else SIM_TRAIN_Y
        name = 'SIM_TRAINING_GO' if chosen else f'SIM_TRAINING_{index + 1}'
        return ClickButton((x - 18, y - 12, x + 18, y + 12), name=name)

    """
    Outing
    """

    def sim_read_pins(self):
        """
        Returns:
            list[SimPin]: Events on the map by their labels, or by the days below a label that was not read
        """
        labels = {normalize(name) for name in self.sim.labels}
        pins, digits = [], []
        for ocr in OCR_SIM_MAP:
            for r in ocr.detect_and_ocr(self.device.image):
                x, y = (int(v) for v in r.center)
                text = normalize(r.ocr_text)
                if m := re.fullmatch(r'\D{0,2}(\d)', text):
                    digits.append((x, y, int(m[1])))
                elif self.sim.match_label(text, labels):
                    pin = SimPin(x, y, text, 0)
                    if not any(pin.same(p) for p in pins):
                        pins.append(pin)
        for x, y, days in digits:
            near = [p for p in pins if abs(p.x - x) < 24 and 8 < y - p.y < 26]
            if near:
                near[0].days = days
            else:
                pin = SimPin(x, y - SIM_PIN_DAYS, '', days)
                if not any(pin.same(p) for p in pins):
                    pins.append(pin)
        logger.attr('SimPins', [(p.x, p.y, p.label, p.days) for p in pins])
        return pins

    def sim_read_event(self):
        """
        Returns:
            int | None: The event whose card or text is open
        """
        text = re.sub(r'^\W+|\W+$', '', OCR_SIM_TITLE.ocr_single_line(self.device.image))
        return self.sim.match(text, self.sim.events)

    def sim_options_ready(self):
        """
        Returns:
            bool: If all of the text is written and an option can be chosen, told by the lines below them
        """
        left, up, right, low = SIM_OPTIONS_LINES
        gray = self.device.image[up:low, left:right].mean(axis=2)
        dark = np.minimum(gray[:-6], gray[6:]) - gray[3:-3] > 5
        half = dark.shape[1] // 2
        return all(any(longest_run(row) >= 30 for row in part) for part in (dark[:, :half], dark[:, half:]))

    def sim_blue_rows(self):
        """
        Returns:
            np.ndarray: y of the rows with blue text. The options are, and names in the text above them
        """
        left, up, right, low = SIM_OPTIONS_AREA
        crop = self.device.image[up:low, left:right].astype(np.int16)
        red, blue = crop[..., 0], crop[..., 2]
        return up + np.flatnonzero(((blue < 200) & (blue - red > 30)).sum(axis=1) >= 6)

    def sim_last_option(self):
        """
        Returns:
            list[SimOption]: The last one by its place alone, for a text whose options are not readable. No option
                goes beyond the run or ends it, at most it costs coins of the run
        """
        rows = self.sim_blue_rows()
        return [SimOption(0, '', SIM_OPTIONS_AREA[0] + 100, int(rows[-1]) - 8)] if len(rows) else []

    def sim_read_options(self):
        """
        Returns:
            list[SimOption]:
        """
        left, up, right, low = SIM_OPTIONS_AREA
        rows = self.sim_blue_rows()
        if len(rows):
            ocr = Ocr((left, max(int(rows[0]) - 10, up), right, low), name='OCR_SIM_OPTIONS')
            if options := parse_options(ocr.detect_and_ocr(self.device.image)):
                return options
        return parse_options(OCR_SIM_TEXT.detect_and_ocr(self.device.image))
