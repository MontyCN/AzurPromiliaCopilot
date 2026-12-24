import re
from functools import cached_property

import cv2
import numpy as np

from alasio.base.image.imfile import crop
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.page.asset import MENU_BACK
from assets.kibo.catch.asset import GET_PET_CHECK, GET_PET_CLOSE
from assets.training.asset import TRAINING_CHECK

from assets.kiboduel.asset import (
    DUEL_AREA_FLORIS, DUEL_AREA_FLORIS_GOTO, DUEL_AREA_SPROUT, DUEL_AREA_SPROUT_GOTO, DUEL_AREA_VILLAGE,
    DUEL_AREA_VILLAGE_GOTO, DUEL_CARD_IN, DUEL_DEFEAT, DUEL_EDIT, DUEL_EDITOR_GIVE_UP, DUEL_EDITOR_SAVE, DUEL_EXIT,
    DUEL_FIRST,
    DUEL_GOTO_MAP, DUEL_GUIDE_ARROW, DUEL_GUIDE_DRAG, DUEL_GUIDE_FIRST, DUEL_GUIDE_NEXT, DUEL_GUIDE_REPLACE,
    DUEL_MAP_CHECK, DUEL_MAP_GUIDE_DESELECT, DUEL_MAP_WON, DUEL_PAUSE, DUEL_REGION_CHECK, DUEL_REGION_CLAIM,
    DUEL_REGION_DOT, DUEL_RESERVE, DUEL_RETRY, DUEL_ROW, DUEL_SLOT_EMPTY, DUEL_START, DUEL_TEAM_SHORT,
    DUEL_VICTORY, DUEL_VICTORY_EXIT, LESSON_CHEST, LESSON_CLEAR, LESSON_ELEMENT, LESSON_ENTRY, LESSON_RESONANCE,
    LESSON_ROLE, LESSON_TAB)
from module.base.button import ClickButton, get_button
from module.base.frames import save_frame
from module.base.words import has_any_word, has_word
from module.device.control import insert_swipe
from module.ocr.keyword import normalize
from module.ocr.ocr import Ocr
from tasks.base.guide import read_guide
from tasks.base.page import page_duel_center, page_training
from tasks.base.rescue import read_dialog
from tasks.kibo.box_record import BoxRecord
from tasks.kibo.keywords import KiboSpecies
from tasks.kiboduel.plan import is_row_of, on_plane, tier_of
from tasks.map.interact import WorldInteract

# Kibo box of the team editor: 4 columns of cards, the level "Lv.N" at the top of each card
OCR_DUEL_BOX = Ocr((28, 95, 425, 610), name='OCR_DUEL_BOX')
BOX_COLUMNS = (80, 177, 273, 370)
BOX_ROW_TOP = 118
BOX_ROW_PITCH = 129
BOX_ROWS = 4

# What the editor asks on the way out with a change in it: 是否保存和应用当前设置？ / 現在の設定を保存して適用しますか？
DECK_QUESTION = ('保存和应用', '保存して適用')
# Seconds a dialog with another text shows there before it is taken for one nobody knows
QUESTION_UNKNOWN = 2
# Seconds the prep page may still say that kibo are missing after the deck was saved. In production 开始对决 was tapped
# 1.2-1.6 s after the save
DECK_STILL_SHORT = 5


def box_cell(x, y):
    """
    Args:
        x, y: Centre of the Lv text of a card

    Returns:
        tuple[int, int]: (column, row) of the card in the box
    """
    column = min(range(len(BOX_COLUMNS)), key=lambda i: abs(BOX_COLUMNS[i] - x))
    row = max(0, round((y - BOX_ROW_TOP) / BOX_ROW_PITCH))
    return column, row


def box_card_centre(column, row):
    return BOX_COLUMNS[column], BOX_ROW_TOP + 42 + BOX_ROW_PITCH * row


def box_level_area(column, row):
    """
    Returns:
        tuple[int, int, int, int]: Where the "Lv.N" of a card of the box is
    """
    x, y = BOX_COLUMNS[column], BOX_ROW_TOP + BOX_ROW_PITCH * row
    return x - 28, y - 10, x + 16, y + 10


# The text of an interaction row, from the left of its box: 奇波对决·<name>
OCR_DUEL_ROW = Ocr((640, 200, 1100, 600), name='OCR_DUEL_ROW')


def duel_row_area(icon):
    """
    Args:
        icon: Area of DUEL_ROW

    Returns:
        tuple[tuple, tuple]: The text of its row, which may be a long name, and where the row is tapped
    """
    x1, y1, x2, y2 = icon
    return (x1 + 43, y1 - 3, x1 + 284, y2 + 2), (x1 + 44, y1 + 2, x1 + 170, y2 - 2)


# Duel map (1280x720): the list of the duelists of a region level, a row every 60.5 px from y 113, the name under
# the level. The region levels in the left column scroll, the one shown is told by its duelists (plan.tier_of)
MAP_ROW_TOP = 113
MAP_ROW_PITCH = 60.5
MAP_ROWS = 9
OCR_DUEL_MAP = Ocr((190, 110, 285, 670), name='OCR_DUEL_MAP')
# A spot of the map right of the duelist list (9 rows reach y 657): a tap there closes the panel of the duelist
# selected (JP 12-18)
DUEL_MAP_BLANK = ClickButton((300, 655, 330, 685), name='DUEL_MAP_BLANK')


def map_name_area(index):
    y = round(MAP_ROW_TOP + MAP_ROW_PITCH * index)
    return 195, y + 27, 278, y + 48


def map_row_area(index):
    y = round(MAP_ROW_TOP + MAP_ROW_PITCH * index)
    return 125, y + 8, 275, y + 50


# Where the map shows the glow of a selected duelist (left of the panel, right of the list), the max channel
# difference and the pixels it takes
MAP_GLOW_AREA = (290, 60, 860, 640)
MAP_GLOW_DIFF = 60
MAP_GLOW_PIXELS = 30
# Mean max channel change of a still map between two frames (birds and clouds move on it)
MAP_STILL = 2
# Seconds after a tap on a row before the map is watched for stillness
MAP_SETTLE = 1.2
GLOW_RING = cv2.circle(np.zeros((91, 91), np.float32), (45, 45), 37, 1, 6)


# The areas of the duel map: the emblem of the one shown at the bottom right (a tap opens the list of areas), and the
# emblem in that list
MAP_AREAS = {
    'floris': (DUEL_AREA_FLORIS, DUEL_AREA_FLORIS_GOTO),
    'sprout': (DUEL_AREA_SPROUT, DUEL_AREA_SPROUT_GOTO),
    'village': (DUEL_AREA_VILLAGE, DUEL_AREA_VILLAGE_GOTO),
}
# Map plane the duelists of an area stand on
AREA_PLANE = {'floris': 101000, 'sprout': 100000, 'village': 200000}


def map_row_of(y):
    """
    Returns:
        int: The row of the list a y belongs to (the check right of the level is 17 px under the row top)
    """
    return round((y - MAP_ROW_TOP - 17) / MAP_ROW_PITCH)


# A duelist who runs about: seconds to wait for him to come by, and to keep tapping his row once he did
CHASE_WAIT = 45
CHASE_SECONDS = 180
# Seconds without the row until a duelist who walks (1 m/s, the row reaches 3 m) is gone
ROW_LOST = 4
# Seconds the prep page may take after a tap on the row of one who stands still
ROW_OPEN = 10
# Seconds a talk may take on the world HUD, whatever shows there
TALK_LIMIT = 300


# Duel lessons (入门训练): a guide bubble is pressed here (its text, not its portrait), a press lasts this many ms;
# the head of the guide's arrow sits this far right of the centre of the card it points at; one step at a time
GUIDE_BUBBLE = (650, 360)
GUIDE_PRESS = 150
GUIDE_ARROW_OFFSET = 20
# y of the round icons of the kibo on the field while a card replaces one (the field full)
GUIDE_REPLACE_Y = 555
GUIDE_INTERVAL = 1.2
# The clock of a duel, on 选择首发奇波 the countdown: it stands still while the guide of a lesson waits for a step. Two
# frames of a standing clock match with 0.999 and more, dimmed or not, those of two seconds with 0.92 at most
DUEL_CLOCK = (600, 20, 680, 56)
CLOCK_SAME = 0.99
# Seconds on a standing clock without a step made until a lesson is given up, and the steps that count there: a lesson
# has 12 at most, one that is answered again and again does not go on
LESSON_HELD = 60
# Never pressed for a guide, whatever page it is on
GUIDE_NEVER = ('秘虹晶', '购买', '放生')
LESSON_STEPS = 20


# The duel lessons in their order, and where the CLEAR badge of one cleared sits right of the left of its name (px)
LESSONS = (LESSON_ROLE, LESSON_ELEMENT, LESSON_ENTRY, LESSON_RESONANCE)
LESSON_CLEAR_RANGE = 40
LESSON_READS = 3
# Seconds the tab shows before its dots are trusted
LESSON_SETTLE = 2
# Seconds the chest is watched for its glow
LESSON_CHEST_WAIT = 4


# Battle (1280x720, measured on the live duels of 12-16):
DECK_SIZE = 8
FIELD_MAX = 3
# Looks at the levels of 选择首发奇波: the cards slide in during the first, more of them read the still page alike
FIRST_READS = 2
# 选择首发奇波: the 8 cards of the deck upright in a row, "Lv N" under each
FIRST_CARD_X0 = 268
FIRST_CARD_PITCH = 105.9
OCR_DUEL_FIRST = Ocr((200, 600, 1080, 622), name='OCR_DUEL_FIRST')
# The card chosen there stands above the row in large, an arrow over it in the row. OCR takes the 3, 5 and 8 of the
# small font for each other, the same way on every look at the still page (12-23: 80 as "LvBD", 32 as 52)
OCR_FIRST_LARGE = Ocr((325, 391, 405, 412), name='OCR_FIRST_LARGE')
OCR_FIRST_NAME = Ocr((290, 345, 440, 369), name='OCR_FIRST_NAME')
FIRST_LARGE_ART = (290, 190, 440, 340)
FIRST_ARROW_Y = (456, 469)
# Seconds the cards may be looked at in large, 选择首发奇波 counts down from 15
FIRST_LOOK = 6
# Prep page: the own 8 cards, "Lv.N" under each
PREP_CARD_X0 = 385
PREP_CARD_PITCH = 106.7
OCR_DUEL_PREP = Ocr((350, 587, 1165, 608), name='OCR_DUEL_PREP')
# Own bar: portraits of the kibo on the field from x 217 (67 px each), then the diamonds
RESERVE_X0 = 217
RESERVE_PORTRAIT = 67
# Max channel inside a diamond: ~215 bright (card in hand), ~110 dim (kibo defeated)
RESERVE_BRIGHT = 165
# The hand: a fan centred at x 638, a card every 103 px; y 630 is inside every card of the arc
HAND_X0 = 638
HAND_PITCH = 103
HAND_Y = 630
# Where cards are dropped on the field, in turn when a drag did not take (the camera follows the character)
SUMMON_POINTS = ((520, 390), (450, 430), (590, 360))


def parse_level(text):
    """
    Args:
        text (str): OCR of "Lv 20", "Ly20", "Lv.56"

    Returns:
        int: The level, 0 if none: "LvBD" and "LvB7" are no level, not 0 and not 7
    """
    res = re.search(r'[vy][vy.]*(\d{1,2})[^0-9a-z]*$', text.replace(' ', ''), re.IGNORECASE)
    return int(res.group(1)) if res else 0


def level_votes(reads):
    """
    Args:
        reads (list[list[int]]): Levels of the deck as read, 0 for a card not read

    Returns:
        list[set[int]]: The levels read for each card: one if all the reads agree, none if it was never read
    """
    return [{level for level in card if level} for card in zip(*reads)]


def levels_filled(levels):
    """
    Args:
        levels (list[int | None]): None for a level not known

    Returns:
        list[int]: What the cards are ordered by: one not known stands in the middle of the others, not behind them
    """
    known = sorted(level for level in levels if level)
    middle = known[len(known) // 2] if known else 0
    return [level or middle for level in levels]


def clock_still(before, now):
    """
    Args:
        before (np.ndarray): DUEL_CLOCK of a frame
        now (np.ndarray): Of a later one

    Returns:
        bool: If the clock shows the same second
    """
    if cv2.absdiff(before, now).mean() < 1:
        return True
    return float(cv2.matchTemplate(before, now, cv2.TM_CCOEFF_NORMED)[0][0]) >= CLOCK_SAME


def first_level_area(index):
    x = round(FIRST_CARD_X0 + FIRST_CARD_PITCH * index)
    return x - 26, 601, x + 26, 621


def prep_level_area(index):
    x = round(PREP_CARD_X0 + PREP_CARD_PITCH * index)
    return x - 30, 587, x + 30, 608


def first_card_area(index):
    x = round(FIRST_CARD_X0 + FIRST_CARD_PITCH * index)
    return x - 30, 500, x + 30, 580


def hand_card(index, count):
    """
    Returns:
        tuple[int, int]: A point on a card of the hand
    """
    return round(HAND_X0 + (index - (count - 1) / 2) * HAND_PITCH), HAND_Y


class KiboDuelUI(WorldInteract):
    # If duel_talk() saw the row it was to tap
    duel_row_seen = False
    # Levels of the own deck as read on the prep page
    duel_prep = ()

    def duel_rows(self, name=None):
        """
        The rows 奇波对决·<name> (world_interact 34) on screen: found by their icon, only the name is read.

        Args:
            name (DuelStage | None): Only the row of this duelist, None for any

        Returns:
            list[ClickButton]: From top to bottom

        Pages:
            in: page_main
        """
        areas = [duel_row_area(icon.area) for icon in self.match_multi(DUEL_ROW, search=None)]
        if name is not None and areas:
            texts = OCR_DUEL_ROW.ocr_multi_lines([crop(self.device.image, text, copy=False) for text, _ in areas])
            areas = [area for area, (text, _) in zip(areas, texts) if is_row_of(text, name)]
        return [ClickButton(button, name='DUEL_ROW') for _, button in areas]

    def duel_talk(self, name=None, timeout=30, gait='', limit=TALK_LIMIT):
        """
        Start the conversation with the duelist standing next to the character: his row is tapped until the prep
        page shows (SRC combat_enter_from_map).
        Duelists stand in pairs (燎焰 and 阿缇娜 1.5 m apart): with a name, only his row is tapped.

        Args:
            name (DuelStage | None): The duelist to talk to, None for any
            timeout (int, float): Seconds to wait for his row, and for the prep page after a tap
            gait (str): DuelStage.gait. The row of one who moves is tapped on every look, a second apart: it goes
                as he does (莱拉伊 12-23, one tap in 3 s). One who runs (阿拿 plays tag with 乌松 round 夏露露村)
                shows it for a moment as he passes and a tap takes only now and then (28 taps live 12-17), so keep
                tapping while he comes by again
            limit (int, float): Seconds at most, also with a row that shows but does not open

        Returns:
            bool: If the prep page opened

        Pages:
            in: page_main, next to the duelist
            out: page_duel_prep
        """
        logger.hr('Duel talk', level=2)
        wait = Timer(timeout, count=3).start()
        limit = Timer(limit, count=3).start()
        self.duel_row_seen = False
        for _ in self.loop():
            if self.appear(DUEL_EDIT):
                return True
            if not self.is_in_main():
                # A few duelists speak first (卡露缇, AUTO / SKIP), then the VS splash before the prep page
                if self.handle_story_skip():
                    continue
                wait.reset()
                continue
            if wait.reached() or limit.reached():
                break
            if gait:
                # Minutes on the world HUD, tapping a row that comes and goes. A page that is not known stays a stuck
                # game
                self.device.stuck_record_clear()
                self.device.click_record_clear()
            rows = self.duel_rows(name)
            if not rows:
                continue
            if not self.duel_row_seen:
                self.duel_row_seen = True
                seconds = {'run': CHASE_SECONDS, 'walk': ROW_LOST}.get(gait, max(timeout, ROW_OPEN))
                wait = Timer(seconds, count=3).start()
            elif gait == 'walk':
                wait.reset()
            if self.click_interval(rows[0], interval=1 if gait else 3):
                logger.info(f'Duel interaction: {name.cn if name is not None else rows[0]}')
                if not gait:
                    wait.reset()
        if self.duel_row_seen:
            logger.warning(f"The duelist went away: {save_frame(self.device.image, 'duel', 'row_lost')}")
        else:
            logger.warning('No duelist to talk to here')
        return False

    def duel_box_candidates(self):
        """
        Returns:
            list[tuple[int, ClickButton]]: Level and card of the kibo of the box that are not in the team,
                highest level first. Trial kibo of the duel are always in the team.

        Pages:
            in: the duel team editor
        """
        taken = set()
        for button in self.match_multi(DUEL_CARD_IN, search=None):
            x1, y1, x2, y2 = button.area
            # The minus sits at the upper right of its card, its Lv text 40 px left of it
            taken.add(box_cell((x1 + x2) // 2 - 40, (y1 + y2) // 2 + 10))
        cells = [(column, row) for row in range(BOX_ROWS) for column in range(len(BOX_COLUMNS))
                 if (column, row) not in taken]
        # Each level read on its own line: a detection pass over the whole box misses some of them
        crops = [crop(self.device.image, box_level_area(column, row), copy=False) for column, row in cells]
        cards = []
        for (column, row), (text, _) in zip(cells, OCR_DUEL_BOX.ocr_multi_lines(crops)):
            res = re.search(r'(\d+)$', text.replace(' ', ''))
            if not res or not re.match(r'^[LlIi1]?[vVyY]', text.replace(' ', '')):
                continue
            x, y = box_card_centre(column, row)
            card = ClickButton((x - 20, y - 20, x + 20, y + 20), name=f'DUEL_BOX_{column}_{row}')
            cards.append((int(res.group(1)), card))
        cards.sort(key=lambda card: -card[0])
        return cards

    def duel_drag(self, source, target):
        """
        Long press a card of the box and drop it on a slot of the team, a plain swipe scrolls the box
        """
        p1 = ((source.button[0] + source.button[2]) // 2, (source.button[1] + source.button[3]) // 2)
        p2 = ((target.button[0] + target.button[2]) // 2, (target.button[1] + target.button[3]) // 2)
        logger.info(f'Duel team: {source} -> {target}')
        builder = self.device.touch
        builder.down(*p1).commit().wait(900)
        for point in insert_swipe(p0=p1, p3=p2, speed=12)[1:]:
            builder.move(*point).commit().wait(15)
        builder.move(*p2).commit().wait(300)
        builder.up().commit()
        builder.send()

    def duel_team_fill(self):
        """
        Fill the empty slots of the duel team with the kibo of the box, highest level first,
        then save. Only the duel team changes.

        Returns:
            bool: If the team is full

        Pages:
            in: the duel team editor
            out: the duel prep page
        """
        logger.hr('Duel team', level=2)
        tried = set()
        # The cards of the box come in a moment after the editor opens
        empty = Timer(3, count=6)
        for _ in self.loop(timeout=90):
            if not self.appear(DUEL_EDITOR_SAVE):
                empty.clear()
                continue
            slots = self.match_multi(DUEL_SLOT_EMPTY, search=None)
            if not slots:
                break
            cards = [card for card in self.duel_box_candidates() if card[1].name not in tried]
            if not cards:
                empty.start()
                if empty.reached():
                    logger.warning('No kibo left in the box for the duel team')
                    return False
                continue
            empty.clear()
            level, card = cards[0]
            tried.add(card.name)
            logger.info(f'Duel team add a Lv.{level} kibo')
            self.duel_drag(card, slots[0])
            # The card settles into the slot: one empty slot less
            for _ in self.loop(timeout=3):
                if len(self.match_multi(DUEL_SLOT_EMPTY, search=None)) < len(slots):
                    break
        else:
            logger.warning('The duel team was not filled in time')
            return False
        for _ in self.loop(timeout=30):
            if self.appear(DUEL_EDIT):
                break
            if self.appear_then_click(DUEL_EDITOR_SAVE, interval=3):
                continue
        return True

    def duel_editor_leave(self):
        """
        Leave the deck editor without saving, whatever was changed in it. A tap on an own card of the prep page opens
        it, and 保存修改 is where 阵容编辑 was: a deck with a kibo less was saved that way in a test (12-24).
        A changed deck asks 是否保存和应用当前设置？: 放弃 left, 保存修改 right (JP 12-24, 諦める kept the deck as it
        was). One without a change closes at once.

        Returns:
            bool: If the prep page shows

        Pages:
            in: the duel team editor
            out: the duel prep page
        """
        # The question fades in and out, one look at half of its text tells nothing
        unknown = Timer(QUESTION_UNKNOWN, count=4)
        for _ in self.loop(timeout=20):
            if self.appear(DUEL_EDITOR_GIVE_UP):
                text = read_dialog(self.device.image)
                if any(word in text for word in DECK_QUESTION):  # cn-only: both listed
                    unknown.clear()
                    self.appear_then_click(DUEL_EDITOR_GIVE_UP, interval=3)
                elif unknown.start().reached():
                    logger.warning(f'Unknown question of the deck editor: {text}, '
                                   f"{save_frame(self.device.image, 'duel', 'editor_question')}")
                    return False
                continue
            unknown.clear()
            if self.appear(DUEL_EDIT):
                return True
            if self.appear(DUEL_EDITOR_SAVE) and self.appear_then_click(MENU_BACK, interval=3):
                continue
        logger.warning('The deck editor was not left')
        return False

    def duel_start(self):
        """
        The deck editor is only used, and saved, if it was opened here for a deck that is short of kibo, and once: a
        deck that is short after that too is no duel.

        Returns:
            bool: If the duel started

        Pages:
            in: the duel prep page
            out: the screen choosing the first kibo (DUEL_FIRST), or the duel
        """
        logger.hr('Duel start', level=2)
        self.duel_prep = []
        opened = filled = False
        short = Timer(DECK_STILL_SHORT, count=6)
        for _ in self.loop(timeout=60):
            if self.appear(DUEL_PAUSE) or self.appear(DUEL_FIRST):
                return True
            if self.appear(DUEL_EDITOR_SAVE):
                if not opened or filled:
                    # Opened by nobody here, or again after the deck was saved
                    logger.warning('The deck editor is open and nothing is missing here: left without saving')
                    if not self.duel_editor_leave():
                        return False
                    continue
                if not self.duel_team_fill():
                    self.duel_editor_leave()
                    return False
                filled = True
                continue
            if not self.appear(DUEL_EDIT):
                # Loading, the first kibo countdown
                continue
            if self.appear_then_click(DUEL_START, interval=5):
                # From the page just left: no countdown runs here
                self.duel_prep = self.duel_prep_levels()
                continue
            if self.appear(DUEL_TEAM_SHORT):
                if filled:
                    if short.start().reached():
                        logger.warning('The deck is still short of kibo after it was saved')
                        return False
                    continue
                if self.appear_then_click(DUEL_EDIT, interval=5):
                    opened = True
                    continue
        logger.warning('Duel did not start')
        return False

    def duel_forfeit(self):
        """
        Give the duel up, taking part is what the quests count.

        Pages:
            in: the duel
            out: page_duel_result (DUEL DEFEAT)
        """
        logger.hr('Duel forfeit', level=2)
        for _ in self.loop(timeout=90):
            if self.appear(DUEL_DEFEAT):
                return True
            if self.handle_duel_leftover():
                continue
        return False

    """
    Battle
    """

    def duel_result(self):
        """
        Returns:
            str: 'victory', 'defeat' or '' while the duel goes on
        """
        if self.appear(DUEL_VICTORY):
            return 'victory'
        if self.appear(DUEL_DEFEAT):
            return 'defeat'
        return ''

    def duel_first_levels(self):
        """
        Returns:
            list[int]: Levels of the 8 cards of the screen 选择首发奇波, in deck order, 0 if not read.
                The hand of the duel keeps this order.

        Pages:
            in: DUEL_FIRST
        """
        crops = [crop(self.device.image, first_level_area(i), copy=False) for i in range(DECK_SIZE)]
        return [parse_level(text) for text, _ in OCR_DUEL_FIRST.ocr_multi_lines(crops)]

    def duel_prep_levels(self):
        """
        Returns:
            list[int]: Levels of the own 8 cards, in the order of 选择首发奇波, 0 if not read

        Pages:
            in: the duel prep page
        """
        crops = [crop(self.device.image, prep_level_area(i), copy=False) for i in range(DECK_SIZE)]
        return [parse_level(text) for text, _ in OCR_DUEL_PREP.ocr_multi_lines(crops)]

    def duel_first_chosen(self):
        """
        Returns:
            int: The card of 选择首发奇波 the arrow stands over, -1 if none

        Pages:
            in: DUEL_FIRST
        """
        y1, y2 = FIRST_ARROW_Y
        for i in range(DECK_SIZE):
            x = round(FIRST_CARD_X0 + FIRST_CARD_PITCH * i)
            if self.device.image[y1:y2, x - 2:x + 3].min(axis=2).max() > 240:
                return i
        return -1

    def duel_first_look(self, index, votes, limit):
        """
        Choose a card to see it in large, where its level is read well. The first kibo is chosen after it.

        Args:
            index (int): The card, from the left
            votes (set[int]): The levels read for it in small
            limit (Timer): Of all the looks

        Returns:
            int | None: Its level: one of `votes` if there are any, or the one level the 奇波盘点 knows of its species

        Pages:
            in: DUEL_FIRST
            out: DUEL_FIRST
        """
        before = None
        last = None
        name = ''
        tap = Timer(1.5)
        for _ in self.loop(timeout=2.5):
            if limit.reached() or not self.appear(DUEL_FIRST):
                break
            art = crop(self.device.image, FIRST_LARGE_ART)
            if self.duel_first_chosen() != index:
                before = art
                if tap.reached():
                    self.device.click(ClickButton(first_card_area(index), name=f'DUEL_FIRST_{index + 1}'))
                    tap.reset()
                continue
            if before is not None and cv2.absdiff(before, art).mean() < 5:
                # Still the card chosen before
                continue
            read = (OCR_FIRST_NAME.ocr_single_line(self.device.image),
                    parse_level(OCR_FIRST_LARGE.ocr_single_line(self.device.image)))
            name = read[0]
            if read == last:
                if read[1] and (not votes or read[1] in votes):
                    return read[1]
                break
            last = read
        species = KiboSpecies.find_ocr(name) if name else None
        if species is None:
            return None
        known = {kibo.level for kibo in BoxRecord.for_config(self.config).kibo if kibo.species_id == species.id}
        known = known & votes if votes else known
        return known.pop() if len(known) == 1 else None

    def duel_deck_read(self, reads, look=True):
        """
        Args:
            reads (list[list[int]]): Levels of the cards of 选择首发奇波, of several looks
            look (bool): Look at the cards in large whose reads differ, or that were not read

        Returns:
            list[int | None]: Levels of the deck, None for one that is not known

        Pages:
            in: DUEL_FIRST
            out: DUEL_FIRST
        """
        votes = level_votes([*reads, self.duel_prep] if len(self.duel_prep) == DECK_SIZE and look else reads)
        levels = [next(iter(card)) if len(card) == 1 else None for card in votes]
        limit = Timer(FIRST_LOOK).start()
        for i, level in enumerate(levels):
            if level is None and look and not limit.reached():
                levels[i] = self.duel_first_look(i, votes[i], limit)
                logger.info(f'Duel card {i + 1}: read as {sorted(votes[i])}, level {levels[i]}')
        return levels

    def duel_reserve(self):
        """
        Read the own bar of the duel: a portrait per kibo on the field, then a diamond per card, bright for a card
        in hand, dim for a defeated kibo.

        Returns:
            tuple[int, int] | None: (kibo on the field, cards in hand), None if the bar is covered
                (a summon close-up, the BATTLE START banner)
        """
        diamonds = self.match_multi(DUEL_RESERVE, similarity=0.7, search=None)
        if not diamonds:
            return None
        image = self.device.image
        hand = 0
        for button in diamonds:
            x1, y1, x2, y2 = button.area
            if image[y1 + 6:y2 - 6, x1 + 6:x2 - 6].max(axis=2).mean() > RESERVE_BRIGHT:
                hand += 1
        first = min(button.area[0] for button in diamonds)
        field = round((first - RESERVE_X0) / RESERVE_PORTRAIT)
        if not 0 <= field <= FIELD_MAX or field + len(diamonds) > DECK_SIZE:
            return None
        return field, hand

    def duel_summon(self, index, count, target):
        """
        Drag a card of the hand onto the field: a quick press, a swipe to the field, release.
        A card that can not be paid for goes back to the hand ("部署点数不足无法部署").

        Args:
            index (int): The card in the hand, from the left
            count (int): Cards in the hand
            target (tuple[int, int]): Where on the field
        """
        p1 = hand_card(index, count)
        logger.info(f'Duel summon card {index + 1}/{count} -> {target}')
        builder = self.device.touch
        builder.down(*p1).commit().wait(120)
        for point in insert_swipe(p0=p1, p3=target, speed=24)[1:]:
            builder.move(*point).commit().wait(12)
        builder.move(*target).commit().wait(100)
        builder.up().commit()
        builder.send()

    def duel_play(self, timeout=360, lesson=False):
        """
        Play a duel to its end. The kibo fight by themselves and walk to the opponent's 星结之印; the player
        summons them, at most 3 on the field: an empty field lowers the own duel score, so a card goes in as soon
        as a place is free. The first kibo is the highest level card, then the highest level card left;
        a card that can not be paid for yet is tried again, and when the field is empty the next card in line.

        Args:
            timeout (int): Seconds
            lesson (bool): A duel lesson of 入门训练: its guide pauses the duel with bubbles and asks for the first
                kibo and for given cards (duel_guide()); in between, and once it lets go, the duel is played as
                any other

        Returns:
            str: 'victory', 'defeat', '' if the duel did not end in time, or 'held' if the guide of a lesson waits for
                a step that is not known

        Pages:
            in: DUEL_FIRST, or the duel
            out: DUEL_VICTORY or DUEL_DEFEAT
        """
        logger.hr('Duel play', level=2)
        # Levels of the deck on 选择首发奇波, what DuelRecord compares decks by
        self.duel_deck = []
        # Levels of the cards in hand, in hand order (the deck's), None until read
        hand = None
        # Card last dragged, failed drags in a row
        pending = None
        tries = 0
        summon = Timer(1.2)
        last = None
        first_reads = []
        self.lesson_clock = None
        for _ in self.loop(timeout=timeout):
            result = self.duel_result()
            if result:
                logger.attr('DuelResult', result)
                return result
            if lesson:
                # The guide holds the duel (its clock stops) for minutes at the beginning
                self.device.stuck_record_clear()
                self.device.click_record_clear()
                # A guide card of the lesson's rule (天候, JP 12-18), paged to 关闭
                step = self.duel_guide() or self.handle_guide_card()
                if self.lesson_held(step):
                    file = save_frame(self.device.image, 'duel', 'lesson_held')
                    logger.warning(f'Duel lesson: nothing goes on for {LESSON_HELD} s, give it up: {file}')
                    return 'held'
                if step:
                    last = None
                    continue
            if self.appear(DUEL_FIRST):
                if hand is None:
                    # The cards slide in and OCR misreads a level at times
                    first_reads.append(self.duel_first_levels())
                    if len(first_reads) < FIRST_READS:
                        continue
                    # The guide of a lesson says which card to choose
                    read = self.duel_deck_read(first_reads, look=not lesson)
                    self.duel_deck = levels = levels_filled(read)
                    first = max(range(len(levels)), key=lambda i: (levels[i], -i))
                    logger.info(f'Duel deck levels {read}, first kibo: card {first + 1}')
                    self.device.click(ClickButton(first_card_area(first), name=f'DUEL_FIRST_{first + 1}'))
                    hand = levels[:first] + levels[first + 1:]
                continue
            if not self.appear(DUEL_PAUSE):
                continue
            # A duel takes minutes on the same screen, often with nothing to do while the field is full
            self.device.stuck_record_clear()
            reserve = self.duel_reserve()
            # Two equal reads in a row: a summon close-up or an effect can hide diamonds for a frame
            if reserve is None or reserve != last:
                last = reserve
                continue
            field, count = reserve
            if hand is None:
                # A duel resumed, its deck unknown
                hand = [0] * count
            if count > len(hand):
                # The first kibo not out yet, or a misread deck: unknown cards
                hand = hand + [0] * (count - len(hand))
            elif count < len(hand):
                # The card dragged last went in
                index = pending if pending is not None and pending < len(hand) else len(hand) - 1
                hand = hand[:index] + hand[index + 1:]
                hand = (hand + [0] * count)[:count]
                pending = None
                tries = 0
            if field >= FIELD_MAX or not count or not summon.reached():
                continue
            order = sorted(range(count), key=lambda i: (-hand[i], i))
            # An empty field costs score: after two failed drags of the best card, the next ones in line
            pending = order[min(tries // 2, count - 1)] if field == 0 else order[0]
            self.duel_summon(pending, count, SUMMON_POINTS[tries % len(SUMMON_POINTS)])
            tries += 1
            summon.reset()
            last = None
        logger.warning('Duel did not end in time')
        return ''

    def duel_exit(self):
        """
        Leave the result page back to the world, or to 入门训练 after a lesson.

        Pages:
            in: DUEL_VICTORY or DUEL_DEFEAT
            out: page_main or page_training
        """
        for _ in self.loop(timeout=60):
            # A lesson goes back to 入门训练
            if self.is_in_main() or self.appear(TRAINING_CHECK):
                return True
            if self.appear_then_click(DUEL_VICTORY_EXIT, interval=3):
                continue
            if self.appear_then_click(DUEL_EXIT, interval=3):
                continue
        return False

    def duel_retry(self):
        """
        Start the same duel again from the defeat page, without walking back to the duelist.

        Returns:
            bool: If the next duel is on

        Pages:
            in: DUEL_DEFEAT
            out: DUEL_FIRST or the duel
        """
        for _ in self.loop(timeout=60):
            if self.appear(DUEL_FIRST) or self.appear(DUEL_PAUSE):
                return True
            if self.appear_then_click(DUEL_RETRY, interval=3):
                continue
        return False

    """
    Duel map
    """

    def duel_map_open(self):
        """
        Pages:
            in: Any
            out: page_duel_map, the next duelist to beat selected
        """
        self.ui_ensure(page_duel_center)
        for _ in self.loop(timeout=30):
            if self.appear(DUEL_MAP_CHECK):
                return True
            if self.appear_then_click(DUEL_GOTO_MAP, interval=3):
                continue
        return False

    def duel_map_rows(self):
        """
        Returns:
            tuple[int, list[tuple[str, bool]]]: Region level of the list (0 if not read), (name, beaten) per duelist

        Pages:
            in: page_duel_map
        """
        beaten = {map_row_of((b.area[1] + b.area[3]) / 2) for b in self.match_multi(DUEL_MAP_WON, search=None)}
        crops = [crop(self.device.image, map_name_area(i), copy=False) for i in range(MAP_ROWS)]
        names = []
        for text, _ in OCR_DUEL_MAP.ocr_multi_lines(crops):
            # Below the last duelist: nothing, or specks of the map read as digits
            if len(normalize(text)) < 2 or text.isdigit():
                break
            names.append(text)
        return tier_of(names), [(name, i in beaten) for i, name in enumerate(names)]

    def duel_map_read(self, area=''):
        """
        duel_map_rows() read twice the same, the list slides in when the map opens.

        Args:
            area (str): MAP_AREAS, the list has to be the one of this area: after a change of the area the old one may
                still show for a moment. '' for any

        Pages:
            in: page_duel_map
        """
        last = None
        for _ in self.loop(timeout=10):
            read = self.duel_map_rows()
            if read[1] and read == last and (
                    not area or on_plane([name for name, _ in read[1]], AREA_PLANE[area])):
                logger.attr('DuelMap', f'level {read[0]}, {read[1]}')
                return read
            last = read
        logger.warning('Duel map list not read')
        return 0, []

    def duel_map_guide_deselect(self):
        """
        The tutorial of the first visit of the map (12-21 client) ends on 请取消选择这位对决者: its bubble stands
        right of the selected duelist and the game takes nothing but a tap on that duelist (the back key and taps on
        the map are ignored, another player's KiboDuel looped on them until GameTooManyClickError).

        Returns:
            bool: If the duelist of the bubble was tapped
        """
        result = get_button(DUEL_MAP_GUIDE_DESELECT).match(self.device.image)
        if not result.match:
            return False
        y = (result.area[1] + result.area[3]) // 2
        self.device.click(ClickButton((150, y - 12, 250, y + 12), name='DUEL_MAP_GUIDE_DUELIST'))
        logger.info('Duel map guide: deselect the duelist')
        return True

    def duel_map_deselect(self):
        """
        One try to close the panel of the duelist selected: the back key (CN), a tap on the map beside the list
        (JP 1.0.0 ignores the back key on the duel map, a tap on the map closes the panel); in the tutorial of the
        first visit, a tap on the duelist its bubble asks to deselect
        """
        if self.duel_map_guide_deselect():
            return
        self.device.key_back()
        self.device.click(DUEL_MAP_BLANK)

    def duel_map_leave(self):
        """
        The return arrow of the map shows only while no duelist is selected: the panel goes with the back key.

        Pages:
            in: page_duel_map
            out: page_main
        """
        back = Timer(3)
        for _ in self.loop(timeout=30):
            if not self.appear(DUEL_MAP_CHECK):
                break
            if not self.appear(DUEL_REGION_CHECK) and self.appear_then_click(MENU_BACK, interval=3):
                continue
            if back.reached():
                self.duel_map_deselect()
                back.reset()
        self.ui_goto_main()

    def duel_region_claim(self):
        """
        Claim the region level rewards (100 秘虹晶 and a kibo, cards or items each): the emblem of the duel map
        has a red dot while one is waiting, its panel 地区等级 claims one level per 领取. A kibo of a reward shows its
        showcase first (closed with the blank area, 一键放生 is never touched).

        Returns:
            int: Levels claimed

        Pages:
            in: page_duel_map, no duelist selected
            out: page_duel_map
        """
        logger.hr('Duel region claim', level=2)
        claimed = 0
        opened = False
        tapped = False
        # The showcase of a claimed kibo comes up seconds after the tap, the panel stays under it
        settled = Timer(4, count=3).start()
        for _ in self.loop(timeout=90):
            if self.appear(GET_PET_CHECK):
                self.appear_then_click(GET_PET_CLOSE, interval=2)
                settled.reset()
                continue
            if self.handle_reward():
                settled.reset()
                continue
            if self.appear(DUEL_REGION_CHECK):
                opened = True
                if self.appear_then_click(DUEL_REGION_CLAIM, interval=3):
                    claimed += 1
                    settled.reset()
                    continue
                if self.appear(DUEL_REGION_CLAIM):
                    settled.reset()
                    continue
                # 尚未达成: the next level is not reached
                if settled.reached():
                    break
                continue
            settled.reset()
            if self.appear(DUEL_MAP_CHECK):
                if self.appear_then_click(DUEL_REGION_DOT, interval=3):
                    tapped = True
                    continue
                # No red dot, nothing to claim; a dot tapped opens the panel in a moment
                if not opened and not tapped:
                    break
        # The panel goes with the back key; over it MENU_BACK seems to show but does nothing
        back = Timer(3)
        for _ in self.loop(timeout=20):
            if not self.appear(DUEL_REGION_CHECK):
                break
            if back.reached():
                self.device.key_back()
                back.reset()
        logger.attr('DuelRegionClaimed', claimed)
        return claimed

    def duel_map_panel_close(self):
        """
        Close the panel of the duelist selected, the back key does; the emblem and the return arrow show then.

        Pages:
            in: page_duel_map
            out: page_duel_map, no duelist selected
        """
        # One back key per 3 s: a second one before the arrow shows leaves the map for 奇波对决中心
        back = Timer(3)
        # The tutorial of the first visit has twelve steps, a bubble without a button goes on with any tap
        for _ in self.loop(timeout=60):
            if not self.appear(DUEL_MAP_CHECK):
                logger.warning('Duel map left while closing its panel')
                return False
            if self.handle_guide():
                back.reset()
                continue
            if self.appear(MENU_BACK) and not self.appear(DUEL_REGION_CHECK):
                return True
            if back.reached():
                self.duel_map_deselect()
                # Bounded by the timeout; the tutorial takes more taps than the guard against repeated clicks allows
                self.device.click_record_remove('KEY_BACK')
                self.device.click_record_remove(DUEL_MAP_BLANK)
                back.reset()
        return False

    def duel_map_area(self):
        """
        Returns:
            str: Area the duel map shows (MAP_AREAS), '' if its emblem is not known

        Pages:
            in: page_duel_map, no duelist selected
        """
        return next((area for area, (check, _) in MAP_AREAS.items() if self.appear(check)), '')

    def duel_map_area_goto(self, area):
        """
        Show another area on the duel map, over the list its emblem opens.

        Args:
            area (str): MAP_AREAS

        Returns:
            bool: If the map shows the area, False if it is not in the list or does not open

        Pages:
            in: page_duel_map, no duelist selected
            out: page_duel_map, no duelist selected
        """
        check, goto = MAP_AREAS[area]
        taps = 0
        for _ in self.loop(timeout=20):
            if self.appear(check):
                logger.attr('DuelMapArea', area)
                return True
            if self.appear(goto):
                # An area that is not open yet stays in the list
                if taps >= 2 and self.interval_is_reached(goto, interval=3):
                    break
                if self.appear_then_click(goto, interval=3):
                    taps += 1
                continue
            now = self.duel_map_area()
            if now and self.appear_then_click(MAP_AREAS[now][0], interval=3):
                continue
        logger.warning(f'Duel map: area {area} not shown')
        # The back key closes the duel map with the list of areas (live 12-23): it is opened again
        if not self.duel_map_panel_close() and self.duel_map_open():
            self.duel_map_panel_close()
        return False

    def duel_map_locate(self, index):
        """
        Where a duelist of the list stands, from the duel map itself: a tap on his row selects him (the map pans
        to him, a white glow rings his icon), a second tap lets him go without panning. The glow is what changed
        between the two frames, its centre is his icon; the map localised like the big map (same texture and
        scale) turns it into world (x, z). The data puts a few duelists in a layer of the map (阿拿 of 夏露露村
        stands 8 m from any of his placements), the map shows where he is.

        Args:
            index (int): Row of the duelist in the list

        Returns:
            tuple[float, float] | None: World (x, z)

        Pages:
            in: page_duel_map
            out: page_duel_map, no duelist selected
        """
        row = ClickButton(map_row_area(index), name=f'DUEL_MAP_ROW_{index + 1}')
        shots = []
        for _ in range(2):
            self.device.click(row)
            # The pan and the glow settle: a moment for them to start, then two frames alike
            settle = Timer(MAP_SETTLE).start()
            last = None
            for _ in self.loop(timeout=6):
                if not settle.reached():
                    continue
                image = self.device.image.astype(np.int16)
                if last is not None and np.abs(image - last).max(axis=2).mean() < MAP_STILL:
                    break
                last = image
            view = self.bigmap_locate(labels=False)
            if view is None:
                return None
            shots.append((self.device.image.astype(np.int16).sum(axis=2), view))
        (selected, view), (released, other) = shots
        # The selection may pan the map: the released frame moved onto the selected one
        dx = round(view.origin[0] - other.origin[0])
        dy = round(view.origin[1] - other.origin[1])
        released = np.roll(released, (dy, dx), axis=(0, 1))
        x1, y1, x2, y2 = MAP_GLOW_AREA
        # The duelist's glow brightens the selected frame; the player's arrow glows (yellow) when nobody is
        # selected, the other way round. The ring of the glow, 37 px round his icon, is where most of it is
        gain = ((selected - released)[y1:y2, x1:x2] > MAP_GLOW_DIFF).astype(np.float32)
        score = cv2.filter2D(gain, -1, GLOW_RING)
        y, x = np.unravel_index(score.argmax(), score.shape)
        if score[y, x] < MAP_GLOW_PIXELS:
            logger.warning('Duel map: no glow of the selected duelist')
            return None
        x, y = float(x + x1), float(y + y1)
        position = view.world(x, y)
        logger.attr('DuelMapLocate', f'row {index + 1} at ({x:.0f}, {y:.0f}) -> ({position[0]:.1f}, {position[1]:.1f})')
        return position

    def duel_press(self, point):
        """
        Press a point for a moment: the guide of a duel lesson takes no short tap (live 12-03 and 12-17)
        """
        builder = self.device.touch
        builder.down(*point).commit().wait(GUIDE_PRESS)
        builder.up().commit()
        builder.send()

    def duel_guide(self):
        """
        Follow the guide of a duel lesson one step: a bubble goes on with a press, 选择首发奇波 is pressed when the
        guide points there, a card is dragged to the field when its arrow points at it.

        Returns:
            bool: If a step was done

        Pages:
            in: a duel lesson, the first pick or the duel
        """
        if not self.guide_timer.reached():
            return False
        if self.appear(DUEL_GUIDE_NEXT):
            logger.info('Duel guide: next')
            self.duel_press(GUIDE_BUBBLE)
            self.guide_timer.reset()
            return True
        if self.appear(DUEL_FIRST) and self.appear(DUEL_GUIDE_FIRST):
            logger.info('Duel guide: first kibo')
            x1, y1, x2, y2 = get_button(DUEL_FIRST).button
            self.duel_press(((x1 + x2) // 2, (y1 + y2) // 2))
            self.guide_timer.reset()
            return True
        if self.appear(DUEL_GUIDE_REPLACE):
            # The field is full, the card dragged replaces a kibo of the field: the bubble points down at the round
            # icon of the kibo to replace (JP 12-18)
            x1, _, x2, _ = get_button(DUEL_GUIDE_REPLACE).button
            logger.info('Duel guide: replace a kibo of the field')
            self.duel_press(((x1 + x2) // 2, GUIDE_REPLACE_Y))
            self.guide_timer.reset()
            return True
        if self.duel_guide_touch():
            self.guide_timer.reset()
            return True
        if self.appear(DUEL_GUIDE_DRAG):
            arrows = self.match_multi(DUEL_GUIDE_ARROW, search=None)
            reserve = self.duel_reserve()
            if not arrows or reserve is None or not reserve[1]:
                return False
            count = reserve[1]
            x = (arrows[0].area[0] + arrows[0].area[2]) / 2 - GUIDE_ARROW_OFFSET
            index = min(range(count), key=lambda i: abs(hand_card(i, count)[0] - x))
            logger.info(f'Duel guide: drag card {index + 1}/{count}')
            self.duel_summon(index, count, SUMMON_POINTS[0])
            self.guide_timer.reset()
            return True
        return False

    def is_duel_guide(self):
        """
        Returns:
            bool: If the guide of a duel lesson waits for a step
        """
        return (self.appear(DUEL_GUIDE_DRAG) or self.appear(DUEL_GUIDE_NEXT) or self.appear(DUEL_GUIDE_REPLACE)
                or read_guide(self.device.image) is not None)

    def duel_guide_touch(self):
        """
        A forced touch without a template: the bubble with the star says what to press, the star points at it.
        点击替换奇波 (CN 12-24 06:53, the lesson waited there until the game was gone: only JP had a template).
        Only on the two pages of a running lesson: what its guide asks for there belongs to the trial duel, nothing is
        spent. The frame is kept, for a template.

        Returns:
            bool: If the button was pressed

        Pages:
            in: a duel lesson, the first pick or the duel
        """
        if not self.appear(DUEL_PAUSE) and not self.appear(DUEL_FIRST):
            return False
        guide = read_guide(self.device.image)
        if guide is None or not guide[0] or has_any_word(guide[0], *GUIDE_NEVER):
            return False
        text, (x1, y1, x2, y2) = guide
        point = ((x1 + x2) // 2, (y1 + y2) // 2)
        if has_word(text, '替换奇波'):
            # The star points at the ring round the icon
            point = (point[0], GUIDE_REPLACE_Y)
        logger.info(f'Duel guide: {text} -> {point}')
        save_frame(self.device.image, 'duel', 'lesson_guide')
        self.duel_press(point)
        return True

    @cached_property
    def guide_timer(self):
        return Timer(GUIDE_INTERVAL)

    # The clock of the lesson as it was when it last moved, None before the first look; steps made since
    lesson_clock = None
    lesson_steps = 0

    @cached_property
    def lesson_timer(self):
        return Timer(LESSON_HELD, count=10)

    def lesson_held(self, step):
        """
        Args:
            step (bool): If a step of the guide was made on this screenshot

        Returns:
            bool: If the lesson does not go on: its clock stands and no step is made. Also a picture that stands still

        Pages:
            in: a duel lesson
        """
        clock = cv2.cvtColor(crop(self.device.image, DUEL_CLOCK), cv2.COLOR_RGB2GRAY)
        if self.lesson_clock is None or not clock_still(self.lesson_clock, clock):
            self.lesson_clock = clock
            self.lesson_steps = 0
            self.lesson_timer.reset()
            return False
        if step and self.lesson_steps < LESSON_STEPS:
            self.lesson_steps += 1
            self.lesson_timer.reset()
            return False
        return self.lesson_timer.reached()

    """
    Duel lessons (入门训练 > 奇波对决训练)
    """

    def lesson_tab(self):
        """
        Pages:
            in: Any
            out: page_training, tab 奇波对决训练
        """
        self.ui_ensure(page_training)
        for _ in self.loop(timeout=20):
            if self.appear(LESSONS[0]):
                return True
            if self.appear_then_click(LESSON_TAB, interval=3):
                continue
        return False

    def lesson_todo(self):
        """
        Returns:
            list[ClickButton]: The cards of the duel lessons not cleared yet: no CLEAR badge under their name.
                Not the red dot right of the name: it goes once a lesson was opened, cleared or not (live 12-17)

        Pages:
            in: page_training, tab 奇波对决训练
        """
        # A badge is the card's whose name it stands under: their middles (the JP names are wider, 登場スキル's left
        # edge is 15 px left of its badge's, live 12-19)
        badges = [(b.area[0] + b.area[2]) // 2 for b in self.match_multi(LESSON_CLEAR, search=None)]
        cards = []
        for asset in LESSONS:
            names = self.match_multi(asset, search=None)
            if not names:
                continue
            x1, y1, x2, y2 = names[0].area
            x = (x1 + x2) // 2
            if any(abs(b - x) <= LESSON_CLEAR_RANGE for b in badges):
                continue
            cards.append(ClickButton((x - 30, 250, x + 30, 400), name=f'{asset.name}_CARD'))
        return cards

    def lesson_read(self):
        """
        lesson_todo() read until three reads agree, after the tab settled: the cards slide in

        Pages:
            in: page_training, tab 奇波对决训练
        """
        reads = []
        settle = Timer(LESSON_SETTLE).start()
        for _ in self.loop(timeout=10):
            reads.append([card.name for card in self.lesson_todo()])
            if not settle.reached():
                continue
            if len(reads) >= LESSON_READS and all(r == reads[-1] for r in reads[-LESSON_READS:]):
                break
        return self.lesson_todo()

    def lesson_claim(self):
        """
        Claim the chest of 奇波对决训练 (5 秘虹晶 a lesson)

        Pages:
            in: page_training, tab 奇波对决训练
        """
        # Its glow pulses: a chest not seen lit for a few seconds has nothing to claim
        idle = Timer(LESSON_CHEST_WAIT, count=6).start()
        for _ in self.loop(timeout=30):
            if self.handle_reward():
                idle.reset()
                continue
            if self.appear_then_click(LESSON_CHEST, interval=3):
                idle.reset()
                continue
            if not self.appear(LESSONS[0]):
                idle.reset()
                continue
            if idle.reached():
                break
