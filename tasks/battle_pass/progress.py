import re
from dataclasses import dataclass

from alasio.logger import logger

from module.ocr.ocr import Ocr
from module.ui.draggable_list import DragList
from tasks.base.page import page_battle_pass
from tasks.base.ui import UI
from tasks.battle_pass.battle_pass import BATTLE_PASS_TAB, BATTLE_PASS_TASK_TAB
from tasks.battle_pass.keywords import BattlePassTask
from tasks.daily.activity import parse_progress

# The task cards of a tab of 游记, a row that drags sideways: the title over two lines, the progress (2/5) above
# the reward, the button 前往 or 已领取 at the bottom. A claimed card shows no progress
OCR_TASK_TITLES = (180, 360, 1000, 422)
OCR_TASK_PROGRESS = (180, 482, 1000, 520)
OCR_TASK_BUTTONS = (180, 550, 1000, 592)
# The row of cards between the tabs on the left and the art on the right. A drag that starts or ends on the art
# moves nothing (live 12-03 23:37, twelve drags from x 923-986), nor one that ends left of x ~300 (live 12-04
# 00:36: three of six; kept right of 320 all eleven moved)
# The finger goes over the card bodies, below the titles and above the buttons
TASK_CARD_LIST = DragList('BATTLE_PASS_TASK_LIST', area=(320, 440, 740, 560), direction='right')
# Drags to read a tab, the weekly one has 12 cards, three on screen, a drag moves one or two
TASK_LIST_DRAGS = 12
# The last level of a season of 游记
BATTLE_PASS_LEVEL_MAX = 70
# Under a card that is done, claimed or not: neither shows its progress
CLAIM_TEXT = re.compile('已领|领取|受け?取')
# Width of a card, its texts are grouped by their x
TASK_CARD_WIDTH = 180


@dataclass
class TaskCard:
    task: BattlePassTask
    current: int
    total: int
    claimed: bool

    @property
    def done(self):
        return self.claimed or self.current >= self.total

    def __str__(self):
        state = 'claimed' if self.claimed else f'{self.current}/{self.total}'
        return f'{self.task.cn} {state}'


class BattlePassProgress(UI):
    """
    What the tasks of 游记 have done this week, as the game counts them: also the runs the player did by hand
    """

    def battle_pass_task_cards(self, tab):
        """
        Returns:
            list[TaskCard]: The cards on screen, from left to right. Unreadable titles are left out
        """
        candidates = [t for t in BattlePassTask.instances.values() if t.tab == tab]
        image = self.device.image
        lines = Ocr(OCR_TASK_TITLES, name='BattlePassTaskTitle').detect_and_ocr(image)
        progress = Ocr(OCR_TASK_PROGRESS, name='BattlePassTaskProgress').detect_and_ocr(image)
        buttons = Ocr(OCR_TASK_BUTTONS, name='BattlePassTaskButton').detect_and_ocr(image)

        # The two lines of a title start at the same x
        columns = []
        for line in sorted(lines, key=lambda r: (r.box[1], r.box[0])):
            for column in columns:
                if abs(column[0] - line.box[0]) < 40:
                    column[1].append(line.ocr_text)
                    break
            else:
                columns.append((line.box[0], [line.ocr_text]))

        def under(results, x):
            return [r for r in results if x - 20 <= r.box[0] <= x + TASK_CARD_WIDTH]

        cards = []
        for x, texts in sorted(columns):
            task = BattlePassTask.find_ocr(''.join(texts), candidates=candidates)
            if task is None:
                continue
            # 已领取, cut to 已领 at the edge of the screen, or 领取 of a task done. JP 受取済み and 受け取る
            claimed = any(CLAIM_TEXT.search(r.ocr_text) for r in under(buttons, x))
            text = ''.join(r.ocr_text for r in under(progress, x))
            if not claimed and not text:
                # A card cut at the edge of the row: its progress is not on screen, read it in another view
                continue
            current, total = parse_progress(text, task.target) if text else (task.target, task.target)
            cards.append(TaskCard(task=task, current=task.target if claimed else current, total=total,
                                  claimed=claimed))
        return cards

    def battle_pass_progress(self, tab='weekly'):
        """
        Read every task card of a tab of 游记.

        Returns:
            dict[BattlePassTask, TaskCard]:

        Pages:
            in: Any
            out: page_battle_pass, the task tab
        """
        logger.hr(f'Battle pass progress {tab}', level=2)
        self.ui_ensure(page_battle_pass)
        BATTLE_PASS_TAB.set('task', main=self)
        # Through another tab: the row opens at its first card. A row that hit its start with a drag back can
        # ignore the drags after it until the tab is opened again (live 12-04 00:39-00:41)
        BATTLE_PASS_TASK_TAB.set('daily' if tab != 'daily' else 'weekly', main=self)
        BATTLE_PASS_TASK_TAB.set(tab, main=self)
        # The cards look alike, a row moved by two cards compares as unmoved (live 12-04 00:28): the end of the row
        # is where a drag that did not move it leaves the same cards on screen, or two that did
        def names():
            return [card.task.name for card in self.battle_pass_task_cards(tab)]

        found = {}
        same = 0
        for _ in range(TASK_LIST_DRAGS):
            cards = self.battle_pass_task_cards(tab)
            for card in cards:
                # A card read in several views: the most complete read
                known = found.get(card.task)
                if known is None or (card.claimed, card.current) > (known.claimed, known.current):
                    found[card.task] = card
            moved = TASK_CARD_LIST.drag(self, forward=True)
            same = same + 1 if names() == [card.task.name for card in cards] else 0
            if same >= (2 if moved else 1):
                break
        # Drags that repeat on purpose, out of the record of clicks
        self.device.click_record_clear()
        for card in found.values():
            logger.info(f'Battle pass {tab}: {card}')
        return found
