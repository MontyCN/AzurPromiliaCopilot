"""
What the endings and missions of a training sim pay: 灵子奖励 with a reward for one, two, three and all endings,
修行任务 with its two tabs. Both open from the page of the sim. The third icon there, the event shop, is not touched.
"""
import re
from dataclasses import dataclass

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.page.asset import MENU_CLOSE
from assets.event.sim.asset import SIM_BACK, SIM_HUB_CHECK, SIM_SOUL_SKIP
from module.base.button import ClickButton
from module.base.words import has_any_word, variants
from module.ocr.ocr import Ocr
from tasks.event.sim.page import SimPage

SIM_HUB_REWARD = ClickButton((52, 654, 72, 674), name='SIM_HUB_REWARD')
SIM_HUB_QUEST = ClickButton((142, 654, 162, 674), name='SIM_HUB_QUEST')
# The endings reached, 2/5 below 追忆
OCR_SIM_ENDINGS = Ocr((1186, 652, 1250, 680), name='OCR_SIM_ENDINGS')
SIM_QUEST_TABS = (ClickButton((500, 42, 540, 60), name='SIM_QUEST_TAB_1'),
                  ClickButton((880, 42, 920, 60), name='SIM_QUEST_TAB_2'))
# The state of the missions at their right end. What can be claimed is at the top, what was claimed at the bottom
OCR_SIM_QUEST_STATE = Ocr((1130, 110, 1240, 660), name='OCR_SIM_QUEST_STATE')
OCR_SIM_QUEST = Ocr((516, 110, 930, 660), name='OCR_SIM_QUEST')
SIM_QUESTS = ClickButton((500, 110, 1240, 660), name='SIM_QUESTS')
OCR_SIM_REWARD_STATE = Ocr((520, 490, 1012, 556), name='OCR_SIM_REWARD_STATE')
SIM_REWARD_CLOSE = ClickButton((1084, 237, 1100, 253), name='SIM_REWARD_CLOSE')


@dataclass
class SimQuest:
    """A mission that is not done yet"""
    text: str
    have: int
    need: int

    @property
    def is_endless(self):
        """「试炼」模式中, 最高分数超过 10,000: from the endless trial, not from a run"""
        return has_any_word(self.text, '试炼') or '試練' in self.text


def parse_quests(texts, states):
    """
    Args:
        texts (list): OCR results of what the missions ask for
        states (list): OCR results of their state

    Returns:
        list[SimQuest]: Those in progress
    """
    out = []
    for state in states:
        if not has_any_word(state.ocr_text, '进行中'):
            continue
        y = state.center[1]
        text = ''.join(r.ocr_text for r in sorted(texts, key=lambda r: r.center[1]) if -50 < r.center[1] - y < 40)
        count = re.search(r'(\d+)/(\d+)$', text)
        if not count:
            continue
        have, need = int(count[1]), int(count[2])
        if need == 1:
            # The endless trial only says 0/1
            numbers = [int(v.replace(',', '')) for v in re.findall(r'\d[\d,]*', text[:count.start()])]
            need = max(numbers, default=1)
        out.append(SimQuest(text, have, need))
    return out


class SimReward(SimPage):
    def sim_read_endings(self):
        """
        Returns:
            int | None: Endings reached so far
        """
        m = re.search(r'(\d)\s*/\s*\d', OCR_SIM_ENDINGS.ocr_single_line(self.device.image))
        return int(m[1]) if m else None

    def handle_sim_reward(self):
        """
        A 灵子 comes with a page of its own before the list of what was got

        Returns:
            bool: If clicked
        """
        return self.handle_reward() or self.appear_then_click(SIM_SOUL_SKIP, interval=2)

    def sim_hub_open(self, button):
        """
        Pages:
            in: page of the sim
            out: what the button opens
        """
        for _ in self.loop(timeout=20):
            if self.appear(SIM_HUB_CHECK):
                self.click_interval(button, interval=4)
                continue
            return
        logger.warning(f'{button} did not open')

    def sim_hub_back(self, close=None):
        """
        Args:
            close (ClickButton): Of a page without the usual one

        Pages:
            in: a page opened from the page of the sim
            out: page of the sim
        """
        for _ in self.loop(timeout=30):
            if self.appear(SIM_HUB_CHECK):
                return
            if self.handle_sim_reward():
                continue
            if close is None:
                self.appear_then_click(MENU_CLOSE, interval=3) or self.appear_then_click(SIM_BACK, interval=3)
            else:
                self.click_interval(close, interval=3)

    def sim_tab_selected(self, tab):
        return self.image_color_count(tab, color=(235, 233, 233), threshold=225, count=200)

    def sim_claim_rows(self, ocr):
        """
        Claim whatever a page has ready.

        Args:
            ocr (Ocr): Where its buttons are

        Returns:
            list: OCR results of the states that are left
        """
        confirm = Timer(1.5, count=2)
        rows = []
        for _ in self.loop(timeout=60):
            if self.handle_sim_reward():
                confirm.clear()
                continue
            rows = ocr.detect_and_ocr(self.device.image)
            ready = [r for r in rows if r.ocr_text in variants('领取') or r.ocr_text.endswith('取る')]
            if ready:
                confirm.clear()
                x, y = ready[0].center
                if self.click_interval(ClickButton((x - 25, y - 8, x + 25, y + 8), name='SIM_CLAIM'), interval=3):
                    logger.info('Claim a reward of the training sim')
                continue
            if rows and confirm.start().reached():
                break
        return rows

    def sim_claim(self):
        """
        Claims everything.

        Returns:
            list[SimQuest]: Missions that are left

        Pages:
            in: page of the sim
            out: page of the sim
        """
        logger.hr('Sim claim', level=2)
        self.sim_hub_open(SIM_HUB_REWARD)
        self.sim_claim_rows(OCR_SIM_REWARD_STATE)
        self.sim_hub_back(SIM_REWARD_CLOSE)
        self.sim_hub_open(SIM_HUB_QUEST)
        left = []
        for tab in SIM_QUEST_TABS:
            for _ in self.loop(timeout=10):
                if self.sim_tab_selected(tab):
                    break
                self.click_interval(tab, interval=2)
            self.wait_until_stable(SIM_QUESTS, timeout=Timer(3, count=5))
            self.sim_claim_rows(OCR_SIM_QUEST_STATE)
            # The rows move up when one is claimed
            self.wait_until_stable(SIM_QUESTS, timeout=Timer(3, count=5))
            states = OCR_SIM_QUEST_STATE.detect_and_ocr(self.device.image)
            left += parse_quests(OCR_SIM_QUEST.detect_and_ocr(self.device.image), states)
        self.sim_hub_back()
        logger.attr('SimQuests', [f'{q.have}/{q.need} {q.text}' for q in left])
        return left
