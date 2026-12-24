import re
from dataclasses import dataclass

from alasio.logger import logger

from assets.base.page.asset import MENU_BACK
from assets.combat.prepare.asset import SETUP_CHECK
from assets.dungeon.page.asset import MAIN_QUEST_CARD_LOCK, MAIN_QUEST_CHAPTER_LOCK
from module.base.button import ClickButton, get_button
from module.ocr.keyword import names_of, normalize
from module.ocr.ocr import Ocr
from module.ui.draggable_list import DragList
from tasks.abyss.abyss import gold_pixels
from tasks.base.page import page_main_quest
from tasks.combat.combat import READY_WAIT, Combat
from tasks.dungeon.keywords import MainQuestChapter, MainQuestStage

# The chapter tabs at the bottom of page_main_quest, and the codes on the stage cards ("2-5")
OCR_MAIN_QUEST_CHAPTERS = (80, 645, 1240, 690)
OCR_MAIN_QUEST_STAGES = (430, 190, 1240, 250)
# The stage cards, three at a time in the right half (x 670-1085): a drag that starts left of them, on the art of
# the chapter, moves nothing (live 12-03 23:38)
MAIN_QUEST_CARD_LIST = DragList('MAIN_QUEST_CARD_LIST', area=(650, 150, 1240, 540), direction='right')
STAGE_CODE = re.compile(r'(\d)-(\d{1,2})')
# x between two stage cards
CARD_PITCH = 155


@dataclass
class OcrBox:
    """A code read in a slot, what main_quest_cards() takes of an OcrResult"""
    ocr_text: str
    box: tuple

    @property
    def button(self):
        return ClickButton(self.box, name=f'MAIN_QUEST_{self.ocr_text}')
# A card from the centre of its code: the three stars 42 px below it 25 px apart (gold once earned, a pale outline
# before), the padlock of a stage not unlocked yet ~110 px below it, under the name (live 12-16)
CARD_STAR_DY = 42
CARD_STAR_PITCH = 25
CARD_STAR_HALF = 11
# Gold pixels of an earned star: 85-150 on the 22x22 box, 0 on a pale one
CARD_STAR_GOLD = 30
CARD_LOCK_SEARCH = (-32, 85, 32, 140)
# The padlock of a chapter tab not unlocked yet, before its name (12-21: 🔒Chp.IV 狂风将至); the text detection
# may or may not take it into the box, so a strip around the left edge of the box is searched
CHAPTER_LOCK_SEARCH = (-30, -14, 30, 14)
# Clicks on a chapter tab that does not switch before the chapter is taken as not opening: each pass reads the tabs
# and the cards (~2.4 s), the click record would raise first (27 clicks on a locked Chp.IV, 12-21)
CHAPTER_CLICK_MAX = 3


@dataclass
class MainQuestCard:
    # '3-1'
    code: str
    # Area of the code on screen
    area: tuple
    # Stars earned, 0 to 3
    stars: int
    # The stage is not unlocked yet
    locked: bool

    @property
    def button(self):
        return ClickButton(self.area, name=f'MAIN_QUEST_CARD_{self.code}')

    @property
    def cleared(self):
        return self.stars > 0


def card_stars(image, center):
    """
    Args:
        image (np.ndarray): Screenshot, RGB
        center (tuple[int, int]): Centre of the code on the card

    Returns:
        int: Gold stars under the code
    """
    x, y = center
    y += CARD_STAR_DY
    stars = 0
    for n in (-1, 0, 1):
        sx = x + n * CARD_STAR_PITCH
        area = (sx - CARD_STAR_HALF, y - CARD_STAR_HALF, sx + CARD_STAR_HALF, y + CARD_STAR_HALF)
        if gold_pixels(image, area) >= CARD_STAR_GOLD:
            stars += 1
    return stars


class MainQuest(Combat):
    """
    主线委托: combat stages of the story in four chapters. A cleared stage can be fought again for its
    drops and the weekly task 完成5次主线委托 of the battle pass; new stages are story, left to the player.
    A stage card opens the same 单人挑战 setup page as the daily commissions, the 30 stamina are paid
    at the chest.
    """
    # True while fighting a main quest: it has no catalog, its fights come back to the setup page
    main_quest_running = False

    def is_combat_ready(self):
        if super().is_combat_ready():
            return True
        return self.main_quest_running and (self.appear(SETUP_CHECK) or self.ui_page_appear(page_main_quest))

    def combat_ready_wait(self):
        if not self.main_quest_running:
            return super().combat_ready_wait()
        # A fight that was left comes back to the chapter page: a ready page for the end of combat(), for the next run
        # the stage has to be opened from its card
        for _ in self.loop(skip_first=False, timeout=READY_WAIT):
            if self.appear(SETUP_CHECK):
                return True
            if self.ui_page_appear(page_main_quest):
                break
        return False

    def combat_reopen(self):
        if not self.main_quest_running:
            return super().combat_reopen()
        self.ui_ensure(page_main_quest)
        return self.main_quest_reopen()

    def main_quest_reopen(self):
        """
        Returns:
            bool: If the setup page of the stage fought is open again

        Pages:
            in: page_main_quest
            out: setup page of the stage
        """
        return False

    def main_quest_stages(self):
        """
        Returns:
            dict[str, OcrResult]: Stage cards on screen by their code
        """
        stages = {}
        for result in Ocr(OCR_MAIN_QUEST_STAGES, name='MainQuestStages').detect_and_ocr(self.device.image):
            match = STAGE_CODE.fullmatch(result.ocr_text.replace(' ', ''))
            if match:
                stages[f'{match.group(1)}-{match.group(2)}'] = result
        # A code the detection misses (JP 12-19: 3-7 at the right under its chapter's ornament) is read in the slot
        # where the next card stands, one pitch right of the last one found
        if stages and len(stages) < 3:
            x1, y1, x2, y2 = max((r.box for r in stages.values()), key=lambda box: box[0])
            box = (x1 + CARD_PITCH - 10, y1 - 4, x2 + CARD_PITCH + 10, y2 + 4)
            if box[2] <= OCR_MAIN_QUEST_STAGES[2]:
                result = Ocr(box, name='MainQuestStageNext').ocr_single_line(self.device.image)
                match = STAGE_CODE.fullmatch(result.replace(' ', ''))
                code = f'{match.group(1)}-{match.group(2)}' if match else None
                if code and code not in stages:
                    stages[code] = OcrBox(result, (x1 + CARD_PITCH, y1, x2 + CARD_PITCH, y2))
        return stages

    def main_quest_cards(self):
        """
        Returns:
            dict[str, MainQuestCard]: Stage cards on screen by their code, with their stars and lock

        Pages:
            in: page_main_quest
        """
        lock = get_button(MAIN_QUEST_CARD_LOCK)
        cards = {}
        for code, result in self.main_quest_stages().items():
            x1, y1, x2, y2 = result.box
            center = ((x1 + x2) // 2, (y1 + y2) // 2)
            dx1, dy1, dx2, dy2 = CARD_LOCK_SEARCH
            search = (center[0] + dx1, center[1] + dy1, center[0] + dx2, center[1] + dy2)
            locked = bool(lock.match(self.device.image, search=search))
            cards[code] = MainQuestCard(code=code, area=result.box, stars=card_stars(self.device.image, center),
                                        locked=locked)
        return cards

    def main_quest_chapter_set(self, chapter, skip_first_screenshot=True):
        """
        Args:
            chapter (int): 1 to 4

        Returns:
            bool: If the stage cards of the chapter show

        Pages:
            in: page_main_quest
        """
        name = MainQuestChapter.find(chapter).cn
        lock = get_button(MAIN_QUEST_CHAPTER_LOCK)
        clicks = 0
        for _ in self.loop(skip_first=skip_first_screenshot, timeout=20):
            if any(code.startswith(f'{chapter}-') for code in self.main_quest_stages()):
                logger.info(f'Main quest chapter {chapter} {name}')
                return True
            for result in Ocr(OCR_MAIN_QUEST_CHAPTERS, name='MainQuestChapters').detect_and_ocr(self.device.image):
                if any(n in normalize(result.ocr_text) for n in names_of(name)):
                    if self.main_quest_chapter_locked(result.box, lock):
                        logger.info(f'Main quest chapter {chapter} {name} is not unlocked yet')
                        return False
                    if clicks >= CHAPTER_CLICK_MAX:
                        logger.warning(f'Main quest chapter {chapter} {name} does not open after {clicks} clicks')
                        self.device.click_record_clear()
                        return False
                    if self.click_interval(result.button, interval=2):
                        clicks += 1
                    break
        logger.warning(f'Main quest chapter {chapter} {name} not shown')
        return False

    def main_quest_chapter_locked(self, box, lock=None):
        """
        Args:
            box (tuple): Area of the name of a chapter tab
            lock (ButtonWrapper): MAIN_QUEST_CHAPTER_LOCK

        Returns:
            bool: If the padlock of a chapter not unlocked yet stands before the name
        """
        if lock is None:
            lock = get_button(MAIN_QUEST_CHAPTER_LOCK)
        x1, y1, x2, y2 = box
        cy = (y1 + y2) // 2
        dx1, dy1, dx2, dy2 = CHAPTER_LOCK_SEARCH
        search = (max(x1 + dx1, 0), max(cy + dy1, 0), x1 + dx2, cy + dy2)
        return bool(lock.match(self.device.image, search=search))

    def main_quest_stage_set(self, code, skip_first_screenshot=True):
        """
        Open the setup page of a stage.

        Args:
            code (str): '1-1'

        Returns:
            bool: If the setup page of the stage is on screen

        Pages:
            in: page_main_quest
            out: setup page of the stage
        """
        chapter, index = (int(v) for v in code.split('-'))
        if not self.main_quest_chapter_set(chapter, skip_first_screenshot=skip_first_screenshot):
            return False
        dragged = False
        # Codes on screen before the last drag: the same after it is the end of the list (the cards look alike,
        # the image of a moved list can compare as unmoved)
        before = None
        for _ in self.loop(timeout=40):
            if self.appear(SETUP_CHECK):
                stage = MainQuestStage.find_code(code)
                logger.info(f'Main quest stage {code} {stage.cn}')
                self.combat_enemies = stage.enemy_elements
                if dragged:
                    # Drags that repeat on purpose, out of the record of clicks
                    self.device.click_record_clear()
                return True
            stages = self.main_quest_stages()
            if code in stages:
                self.click_interval(stages[code].button, interval=2)
                continue
            if stages:
                if before is not None and set(stages) == before:
                    break
                before = set(stages)
                # Three cards at a time, the list scrolls sideways
                shown = [int(c.split('-')[1]) for c in stages if c.startswith(f'{chapter}-')]
                dragged = True
                MAIN_QUEST_CARD_LIST.drag(self, forward=not (shown and index < min(shown)))
        logger.warning(f'Main quest stage {code} not found')
        return False

    def main_quest_leave(self, skip_first_screenshot=True):
        """
        Back from the setup page of a stage, which is not a page of the page graph

        Pages:
            in: setup page of a stage, or page_main_quest
            out: page_main_quest
        """
        for _ in self.loop(skip_first=skip_first_screenshot, timeout=30):
            if self.ui_page_appear(page_main_quest):
                return True
            if self.appear(SETUP_CHECK) and self.appear_then_click(MENU_BACK, interval=2):
                continue
            if self.ui_additional():
                continue
        return False
