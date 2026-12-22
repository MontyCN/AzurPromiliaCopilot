"""
入门训练 (委托 > 地区委托, the card at the bottom left): lessons in three tabs, 战斗训练 (5), 角色训练 (one a character)
and 奇波对决训练 (kibo duels, tasks/kiboduel). A lesson is a dungeon with a trial team (TrainingLesson.team) whose
挑战目标 line asks for one move after the other (切换角色，施放入场型星携技 0/1, 再次切换…, 使用传送阵，继续前进 ...,
live 12-17); finishing a lesson is its star, the stars of a tab fill its chest (the counter 0/1 at the bottom left,
dungeon_entrust_reward type 3: 5 秘虹晶 a star in 战斗训练, 10 in 角色训练).

Stage 1 plays 战斗训练. Each lesson is fought by ObjectiveFight (tasks/combat/objective.py): the move its step asks
for, the walk to the blue marker, the fight of Combat where a step asks for none. Team strength does not matter (a
trial team); a lesson whose step does not move for LESSON_STALL seconds is left and waits for a new version of the
solver (Training.Fails, a week), the run goes on with the next one.
"""
import time
from datetime import date
from difflib import SequenceMatcher

from alasio.base.scheduler.task_entry import alasio_task
from alasio.logger import logger

from assets.combat.finish.asset import DEFEAT_CHECK
from assets.training.asset import (
    TRAINING_CARD_CLEAR, TRAINING_GO, TRAINING_HERO_CLEAR, TRAINING_START, TRAINING_TAB_BATTLE, TRAINING_TAB_HERO)
from module.base.button import ClickButton, get_button
from module.base.lang import game_lang
from module.base.server_day import server_day
from module.ocr.keyword import normalize
from module.ocr.ocr import Ocr
from module.ui.draggable_list import DragList
from tasks.abyss.abyss import gold_pixels
from tasks.base.page import page_training
from tasks.combat.combat import Combat
from tasks.combat.objective import ObjectiveFight
from tasks.training.keywords import TrainingLesson

# Tabs at the bottom of the page
TAB_BUTTONS = {
    1: ClickButton((600, 664, 682, 692), name='TRAINING_TAB_BATTLE_CLICK'),
    2: ClickButton((305, 664, 388, 692), name='TRAINING_TAB_HERO_CLICK'),
}
TAB_CHECKS = {1: TRAINING_TAB_BATTLE, 2: TRAINING_TAB_HERO}
# The names under the lesson cards of 战斗训练 (they slide in, x moves by ~15 px)
OCR_LESSON_NAMES = Ocr((225, 462, 1080, 512), name='OCR_LESSON_NAMES')
# 角色训练: tall character cards in a row on the right, six at a time, the name low on each (staggered, y 424-486),
# the selected one opens with 前往训练 below them (live 12-16 / 12-17)
OCR_HERO_NAMES = Ocr((690, 418, 1275, 492), name='OCR_HERO_NAMES')
# The CLEAR ribbon of a finished lesson under its name (live 12-18: 涂山小玉, name centre (886, 473), ribbon
# (897, 497))
HERO_CLEAR_SEARCH = (-30, 5, 60, 55)
# A card whose name ends right of this is cut by the edge of the screen
HERO_CARD_EDGE = 1245
# A name read alike enough
HERO_NAME_RATIO = 0.66
HERO_CARD_LIST = DragList('HERO_CARD_LIST', area=(700, 70, 1270, 540), direction='right')
# A card from its name: the art above it is the button
CARD_DY = -160
# The CLEAR ribbon of a finished lesson at the bottom of its card: right of the name's centre, at a fixed height
# (live 12-17: 入场技/留场技 cleared, the ribbon at (319, 530), its name's first line at (297, 475))
CLEAR_SEARCH_X = (-45, 70)
CLEAR_SEARCH_Y = (505, 560)
# The chest of the tab and its counter (stars / stars of its next level, 0/1)
TRAINING_CHEST = ClickButton((28, 538, 100, 606), name='TRAINING_CHEST')
CHEST_READY_GOLD = 800
# Tabs played: 1 战斗训练, 2 角色训练 (3 奇波对决训练 is the kibo duel's, tasks/kiboduel)
TRAINING_GROUPS = (1, 2)
# Seconds without a new step before a lesson is left
LESSON_STALL = 180
# A lesson that goes on longer than this is left at its next stall
LESSON_MAX = 600
# Days a lesson that was not finished waits before it is tried again
FAIL_DAYS = 7


# Kanji the OCR reads for the katakana they look like, on the JP client (回避力ウン for 回避カウンター, live 12-18)
KANA_LOOKALIKE = str.maketrans({'力': 'カ', '夕': 'タ', '口': 'ロ', '工': 'エ', '二': 'ニ', '八': 'ハ', '卜': 'ト'})


def lesson_text(text):
    """
    Returns:
        str: A name read off a card, normalized, look-alike kanji made katakana on the JP client
    """
    text = normalize(text)
    if game_lang() == 'jp':
        text = text.translate(KANA_LOOKALIKE)
    return text


def match_hero_name(text, candidates):
    """
    Args:
        text (str): A name read under a character card, 源干代 for 源千代 (live 12-17, the thin 千)
        candidates (list[TrainingLesson]):

    Returns:
        TrainingLesson | None: The lesson of the most alike name, at least 2/3 of it alike
    """
    text = lesson_text(text)
    if len(text) < 2:
        return None
    best, best_ratio = None, 0.
    for lesson in candidates:
        ratio = SequenceMatcher(None, text, normalize(lesson.text(game_lang()))).ratio()
        if ratio > best_ratio:
            best, best_ratio = lesson, ratio
    return best if best_ratio >= HERO_NAME_RATIO else None


def parse_fails(text):
    """
    Args:
        text (str): Training.Fails, "204:2026-12-17": lessons not finished and the game day of the try

    Returns:
        dict[int, str]:
    """
    out = {}
    for item in str(text or '').split(';'):
        ident, _, day = item.partition(':')
        if ident.isdigit():
            out[int(ident)] = day
    return out


def dump_fails(fails):
    return ';'.join(f'{ident}:{day}' for ident, day in sorted(fails.items()))


def fail_waits(day, today):
    """
    Returns:
        bool: If a lesson that was not finished on `day` waits still: a week, for a newer version of the moves
    """
    if not day:
        return False
    try:
        return (date.fromisoformat(today) - date.fromisoformat(day)).days < FAIL_DAYS
    except ValueError:
        return False


class TrainingFight(ObjectiveFight, Combat):
    # No chest, no auto battle: every lesson is by hand
    combat_auto_exists = False
    combat_manual_reason = '入门训练: a lesson is fought by hand, step by step'
    combat_stall = LESSON_STALL

    def is_combat_ready(self):
        return self.appear(TRAINING_START) or self.ui_page_appear(page_training)

    def handle_combat_ready(self, interval=5):
        return self.appear_then_click(TRAINING_START, interval=interval)

    def handle_combat_popup(self):
        # The guide cards of the lesson's moves (角色训练·源千代·其二), paged to 关闭
        if self.handle_guide_card():
            return True
        # 结束教程 at the end asks 确定退出副本? (live 12-17), the lesson is finished by then
        if self.objective is not None and '完成教程' in self.objective.words and self.handle_popup_confirm():
            logger.info('Lesson finished, leave it')
            return True
        return False

    def combat_execute_end(self):
        """
        Returns:
            bool | None: True back on the page of 入门训练 (the lesson finished), False on CHALLENGE FAILED
        """
        if self.appear(DEFEAT_CHECK):
            return False
        if self.ui_page_appear(page_training):
            return True
        return None

    _lesson_start = None

    def objective_reset(self):
        super().objective_reset()
        self._lesson_start = time.time()

    def objective_update(self):
        before = self.objective
        objective = super().objective_update()
        if objective is not None and not objective.same(before):
            # A step done is progress, damage or not (a walk, a switch deal none); a lesson is done in 2-5 min, one
            # still going after LESSON_MAX is not getting through (夏儿's 投枪 for 1.5 h, live 12-18)
            if self._lesson_start is None or time.time() - self._lesson_start < LESSON_MAX:
                self.combat_progress_reset()
        return objective


class Training(TrainingFight):
    def training_tab_set(self, group, skip_first_screenshot=True):
        """
        Pages:
            in: page_training
        """
        for _ in self.loop(skip_first=skip_first_screenshot, timeout=20):
            if self.appear(TAB_CHECKS[group]):
                return True
            self.click_interval(TAB_BUTTONS[group], interval=2)
        return False

    def training_hero_cards(self):
        """
        Returns:
            dict[TrainingLesson, ClickButton]: The character cards of 角色训练 on screen, the name is the button
        """
        candidates = [lesson for lesson in TrainingLesson.instances.values() if lesson.group == 2]
        out = {}
        for result in OCR_HERO_NAMES.detect_and_ocr(self.device.image):
            lesson = match_hero_name(result.ocr_text, candidates)
            if lesson is None or lesson in out:
                continue
            button = ClickButton(result.box, name=f'TRAINING_CARD_{lesson.id}')
            x1, y1, x2, y2 = result.box
            cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
            dx1, dy1, dx2, dy2 = HERO_CLEAR_SEARCH
            button.cleared = bool(get_button(TRAINING_HERO_CLEAR).match(
                self.device.image, search=(cx + dx1, cy + dy1, cx + dx2, cy + dy2)))
            out[lesson] = button
        return out

    def training_cards(self, group):
        """
        Returns:
            dict[TrainingLesson, ClickButton]: The lesson cards of the tab on screen, `.cleared` set on each: the
                CLEAR ribbon of a finished lesson
        """
        candidates = [lesson for lesson in TrainingLesson.instances.values() if lesson.group == group]
        out = {}
        # A long name takes two lines on its card (入场技 / ·/留场技·): a line that is a part of one name is that card,
        # its first line is the one kept
        for result in sorted(OCR_LESSON_NAMES.detect_and_ocr(self.device.image), key=lambda r: r.box[1]):
            text = lesson_text(result.ocr_text)
            if len(text) < 2:
                continue
            for lesson in candidates:
                if lesson in out or text not in normalize(lesson.text(game_lang())):
                    continue
                x1, y1, x2, y2 = result.box
                cx, cy = (x1 + x2) // 2, (y1 + y2) // 2 + CARD_DY
                button = ClickButton((cx - 30, cy - 30, cx + 30, cy + 30), name=f'TRAINING_CARD_{lesson.id}')
                search = (cx + CLEAR_SEARCH_X[0], CLEAR_SEARCH_Y[0], cx + CLEAR_SEARCH_X[1], CLEAR_SEARCH_Y[1])
                button.cleared = bool(get_button(TRAINING_CARD_CLEAR).match(self.device.image, search=search))
                out[lesson] = button
                break
        return out

    def training_chest_ready(self):
        """
        Returns:
            bool: If the chest of the tab glows gold: its counter is full (3/3), a claim waits (0 gold pixels on a
                chest not ready, ~1950 on a ready one, live 12-17; the counter's slash is read as a 1, 3/3 -> 313)
        """
        return gold_pixels(self.device.image, TRAINING_CHEST.area) >= CHEST_READY_GOLD

    def training_chest(self):
        """
        Claim the chest of the tab while it glows: each claim moves its counter to the next level (1/1 -> 1/2).

        Returns:
            int: Chests claimed

        Pages:
            in: page_training, a tab
        """
        claimed = 0
        for _ in self.loop(timeout=30):
            if self.handle_reward():
                continue
            if self.training_chest_ready():
                if self.click_interval(TRAINING_CHEST, interval=3):
                    claimed += 1
                continue
            break
        logger.attr('TrainingChest', claimed)
        return claimed

    def training_lesson(self, lesson, button):
        """
        Returns:
            bool | None: If the lesson was finished, None if its page did not open (tried again next run)

        Pages:
            in: page_training, its tab
            out: page_training
        """
        logger.hr(f'入门训练 {lesson.cn}', level=1)
        selected = False
        for _ in self.loop(timeout=20):
            if self.appear(TRAINING_START):
                break
            if self.handle_reward():
                continue
            if self.ui_page_appear(page_training):
                # 角色训练: the card selects its lesson, 前往训练 opens it; a card of 战斗训练 opens it at once
                if lesson.group == 2 and selected and self.appear_then_click(TRAINING_GO, interval=3):
                    continue
                if self.click_interval(button, interval=3):
                    selected = True
        else:
            logger.warning(f'{lesson.cn}: its page did not open')
            return None
        self.objective_reset()
        self.combat(cost=0, limit=1)
        self.ui_ensure(page_training)
        if self.combat_defeated:
            logger.warning(f'{lesson.cn} was not finished')
            return False
        return True

    def training_hero_find(self, lesson, skip_first_screenshot=True):
        """
        Bring the card of a 角色训练 lesson on screen: the row scrolls sideways, forward to its end, then back

        Returns:
            ClickButton | None: The card, None if it is not in the row (a lesson of the other avatar)
        """
        before = None
        forward = True
        turns = 0
        # The card as read on the screenshot before: a row still sliding after a drag hides the ribbon (cleared
        # lessons were played again, live 12-18), the card counts once two reads agree
        last = None
        edge_drags = 0
        for _ in self.loop(skip_first=skip_first_screenshot, timeout=60):
            cards = self.training_hero_cards()
            if lesson in cards and cards[lesson].area[2] > HERO_CARD_EDGE and edge_drags < 2:
                # Cut by the right edge: its ribbon may be out of view (枫糖, name ending at 1253, read as not
                # cleared, live 12-18); the last card of the row stays there
                last = None
                edge_drags += 1
                HERO_CARD_LIST.drag(self, forward=True)
                continue
            if lesson in cards:
                card = cards[lesson]
                if last is None or last.cleared != card.cleared or abs(last.area[0] - card.area[0]) > 4:
                    last = card
                    continue
                self.device.click_record_clear()
                return card
            last = None
            if not cards:
                continue
            if before is not None and set(cards) == before:
                # The end of the row this way
                turns += 1
                if turns >= 2:
                    break
                forward = not forward
            before = set(cards)
            HERO_CARD_LIST.drag(self, forward=forward)
        self.device.click_record_clear()
        return None

    def training_group(self, group, fails, today):
        """
        Play the lessons of a tab that are not cleared, the tab's chest claimed after each

        Pages:
            in: page_training
            out: page_training
        """
        self.training_tab_set(group)
        self.training_chest()
        for lesson in sorted((x for x in TrainingLesson.instances.values() if x.group == group),
                             key=lambda x: x.sort):
            if fail_waits(fails.get(lesson.id), today):
                logger.info(f'{lesson.cn} was not finished on {fails[lesson.id]}, it waits a week')
                continue
            self.device.screenshot()
            if group == 2:
                card = self.training_hero_find(lesson)
            else:
                card = self.training_cards(group).get(lesson)
            if card is None:
                logger.info(f'{lesson.cn}: no card on the page')
                continue
            if card.cleared:
                if fails.pop(lesson.id, None) is not None:
                    self.config.Training.Fails = dump_fails(fails)
                continue
            if self.training_lesson(lesson, card) is False:
                fails[lesson.id] = today
                self.config.Training.Fails = dump_fails(fails)
            self.training_tab_set(group)
            self.training_chest()

    @alasio_task('Training')
    def run(self):
        self.combat_leftover()
        self.ui_ensure(page_training)
        fails = parse_fails(self.config.Training.Fails)
        today = server_day()
        for group in TRAINING_GROUPS:
            self.training_group(group, fails, today)
        self.config.task_delay(server_update=True)
