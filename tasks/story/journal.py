"""
The quest log 任务 (the note icon of the world HUD, 任务 of the main menu). Tabs at the bottom: 星之旅谣, 偕绊任务,
长路余音, 活动任务; the selected one is a dark pill with its label, the others round icons.

- 星之旅谣: the main quest alone, its name and map in the bar at the top ("美食更胜言语 · 新芽山谷"), the step's text,
  one line a target with a circle before it ("寻找可疑的营地 (在10点到14点继续)"), the rewards, 查看目标.
  The tab is empty (暂无该类型的任务) between two quests, e.g. while the next one waits for a 星识等级.
- 长路余音: the side quests in a list on the left (name, map), the one selected on the right, 追踪目标.
- 活动任务: quests of events, the same list. The one that opens a training sim is not in it, see event_story.py.
"""
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.story.quest.asset import QUEST_TAB_EVENT, QUEST_TAB_MAIN, QUEST_TAB_SIDE
from module.base.button import ClickButton
from module.base.words import has_any_word
from module.ocr.ocr import Ocr
from module.ui.switch import Switch
from tasks.base.page import page_quest
from tasks.base.ui import UI
from tasks.story.tracker import QuestState, match_quest, match_target, parse_window

# Tab 长路余音 with 活动任务 selected: a tab right of the selected one stands 143 px further right
QUEST_TAB_SIDE_LEFT = ClickButton((614, 632, 650, 668), name='QUEST_TAB_SIDE_LEFT')


class QuestTab(Switch):
    def click(self, state, main):
        if state == 'side' and self.get(main=main) == 'event':
            main.device.click(QUEST_TAB_SIDE_LEFT)
            return True
        return super().click(state, main=main)


QUEST_TAB = QuestTab('QuestTab', is_selector=True)
QUEST_TAB.add_state('main', QUEST_TAB_MAIN)
QUEST_TAB.add_state('side', QUEST_TAB_SIDE)
QUEST_TAB.add_state('event', QUEST_TAB_EVENT)

# Name and map of the main quest in the bar, read as one line: "美食更胜言语新芽山谷"
OCR_JOURNAL_NAME = Ocr((86, 108, 820, 142), name='OCR_JOURNAL_NAME')
# Its targets, one line each after a circle
OCR_JOURNAL_TARGETS = Ocr((115, 236, 820, 420), name='OCR_JOURNAL_TARGETS')
# 暂无该类型的任务, an empty tab
OCR_JOURNAL_EMPTY = Ocr((400, 330, 880, 370), name='OCR_JOURNAL_EMPTY')
JOURNAL_EMPTY = ('暂无该类型的任务', '敬请期待')


class QuestJournal(UI):
    def journal_main_read(self):
        """
        Returns:
            QuestState | None: The main quest of tab 星之旅谣, None if the tab is empty or not readable

        Pages:
            in: page_quest, tab main
        """
        name = OCR_JOURNAL_NAME.ocr_single_line(self.device.image)
        quest = match_quest(name, main=True)
        if quest is None:
            return None
        lines = [r.ocr_text for r in OCR_JOURNAL_TARGETS.detect_and_ocr(self.device.image)]
        for line in lines:
            text, window = parse_window(line)
            target = match_target(quest, text)
            if target is not None:
                return QuestState(quest=quest.instances.get(target.quest, quest), target=target, text=text,
                                  window=window)
        text, window = parse_window(lines[0]) if lines else ('', None)
        return QuestState(quest=quest, text=text, window=window)

    def journal_main(self, skip_first_screenshot=True):
        """
        Read the main quest on the quest log until two reads agree.

        Returns:
            QuestState | None: None if 星之旅谣 has no quest now

        Pages:
            in: Any
            out: page_quest, tab main
        """
        logger.hr('Quest journal', level=3)
        self.ui_ensure(page_quest)
        QUEST_TAB.set('main', main=self)
        last = None
        # The text may show while the list loads
        empty = Timer(1., count=1)
        timeout = Timer(10, count=10).start()
        for _ in self.loop(skip_first=skip_first_screenshot):
            if timeout.reached():
                logger.warning('Quest journal not readable')
                return last
            state = self.journal_main_read()
            if state is None:
                text = OCR_JOURNAL_EMPTY.ocr_single_line(self.device.image)
                if has_any_word(text, *JOURNAL_EMPTY):
                    if empty.start().reached():
                        logger.info('No main quest now')
                        return None
                else:
                    empty.clear()
                continue
            empty.clear()
            if state.same(last):
                logger.attr('JournalMain', state)
                return state
            last = state
