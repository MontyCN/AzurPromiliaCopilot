"""
试炼, the endless trial of a training sim: a fight with the lent team for points, on top of the final score of an
ending that was reached. Two missions ask for its total.
"""
import re

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.event.sim.asset import SIM_ENDLESS_APPLY, SIM_ENDLESS_GO, SIM_ENDLESS_RESULT
from module.base.button import ClickButton
from module.exception import GameStuckError
from module.ocr.ocr import Ocr
from tasks.event.sim.fight import SimFight
from tasks.event.sim.page import SIM_FAILED_BACK, SIM_TRIAL_GO
from tasks.event.sim.reward import SimReward

SIM_HUB_ENDLESS = ClickButton((1112, 455, 1126, 485), name='SIM_HUB_ENDLESS')
# 切换结局, back to the cards of the endings
SIM_ENDLESS_SWITCH = ClickButton((1020, 450, 1110, 470), name='SIM_ENDLESS_SWITCH')
SIM_ENDLESS_CLOSE = ClickButton((1218, 18, 1257, 57), name='SIM_ENDLESS_CLOSE')
# Final score of the ending in use, and of the card in the middle
OCR_SIM_ENDLESS_USED = Ocr((1010, 268, 1110, 302), name='OCR_SIM_ENDLESS_USED')
OCR_SIM_ENDLESS_CARD = {
    60001: Ocr((370, 560, 480, 592), name='OCR_SIM_ENDLESS_CARD'),
    60002: Ocr((370, 518, 470, 546), name='OCR_SIM_ENDLESS_CARD'),
}
SIM_ENDLESS_CARDS = ClickButton((340, 180, 900, 540), name='SIM_ENDLESS_CARDS')
# The cards beside it, a tap brings one to the middle
SIM_ENDLESS_LEFT = ClickButton((90, 300, 130, 340), name='SIM_ENDLESS_LEFT')
SIM_ENDLESS_RIGHT = ClickButton((1060, 300, 1100, 340), name='SIM_ENDLESS_RIGHT')
OCR_SIM_ENDLESS_SCORE = Ocr((770, 246, 930, 296), name='OCR_SIM_ENDLESS_SCORE')
SIM_ENDLESS_LEAVE = ClickButton((950, 610, 1050, 630), name='SIM_ENDLESS_LEAVE')
# What a fight of three minutes adds at least, 700 on 12-22
SIM_ENDLESS_POINTS = 700
SIM_ENDLESS_LUCK = 1.1
# Fights with the same best ending
SIM_ENDLESS_TRIES = 3
# Seconds for all of it: the way in, a fight of three minutes on a slow device, the way back
SIM_ENDLESS_TIME = 900


class SimEndless(SimReward):
    def sim_endless(self, missions):
        """
        Args:
            missions (list[SimQuest]): Missions that are left

        Returns:
            bool: If a fight was fought

        Pages:
            in: page of the sim
            out: page of the sim
        """
        record = self.sim_record()
        best = max([record.get('best', 0)] + [row.have for row in missions if not row.is_endless and row.have > 1000])
        # What the last fight added, a little more is luck
        points = record.get('points', 0) * SIM_ENDLESS_LUCK or SIM_ENDLESS_POINTS
        needs = [row.need for row in missions if row.is_endless and row.need <= best + points]
        tries = record.get('tries', 0) if record.get('tried', 0) >= best else 0
        if not needs or tries >= SIM_ENDLESS_TRIES:
            return False
        logger.hr(f'Sim endless trial, {best} for {needs}', level=2)
        self.sim_record_set(tried=best, tries=tries + 1)
        score = self.sim_endless_fight(best)
        logger.attr('SimEndlessScore', score)
        if score > best:
            self.sim_record_set(points=score - best)
        return True

    def sim_endless_number(self, ocr):
        return int(''.join(re.findall(r'\d', ocr.ocr_single_line(self.device.image))) or 0)

    def sim_endless_card(self, side=None):
        """
        Args:
            side (ClickButton): To the card there first

        Returns:
            int: Final score of the card in the middle
        """
        if side:
            self.device.click(side)
        self.wait_until_stable(SIM_ENDLESS_CARDS, timeout=Timer(3, count=5))
        return self.sim_endless_number(self.sim_layout(OCR_SIM_ENDLESS_CARD))

    def sim_endless_cards(self, side):
        """
        Returns:
            list[int]: Final scores from the card in the middle to the last one on this side
        """
        scores = [self.sim_endless_card()]
        for _ in self.sim.ends:
            score = self.sim_endless_card(side)
            if score == scores[-1]:
                break
            scores.append(score)
        return scores

    def sim_endless_choose(self):
        """
        Brings the ending with the best final score to the middle, its score is part of the total.

        Pages:
            in, out: SIM_ENDLESS_APPLY
        """
        # The one in use is shown first, there are cards on both sides of it
        self.sim_endless_cards(SIM_ENDLESS_LEFT)
        scores = self.sim_endless_cards(SIM_ENDLESS_RIGHT)
        logger.info(f'Endings for the trial: {scores}')
        # From the last one back
        for score in reversed(scores):
            if score == max(scores):
                break
            self.sim_endless_card(SIM_ENDLESS_LEFT)
        self.device.click_record_clear()

    def sim_endless_fight(self, best=0):
        """
        Args:
            best (int): Best final score of an ending

        Returns:
            int: The total of the fight, 0 if it was lost

        Pages:
            in: page of the sim
            out: page of the sim

        Raises:
            GameStuckError: If it takes too long
        """
        fighting = fought = chosen = False
        score = 0
        counted = Timer(4, count=6)
        for _ in self.loop(timeout=SIM_ENDLESS_TIME):
            if self.appear(POPUP_CONFIRM):
                logger.warning('The trial asks something, leave it')
                self.sim_question()
                self.handle_popup_cancel()
                continue
            page = self.sim_page()
            if page == 'defeat':
                fighting, fought = False, True
                self.click_interval(SIM_FAILED_BACK, interval=3)
                continue
            if page == 'hub':
                if fought:
                    return score
                self.click_interval(SIM_HUB_ENDLESS, interval=6)
                continue
            if self.appear(SIM_ENDLESS_RESULT):
                fighting, fought = False, True
                # The score counts up
                if counted.start().reached():
                    score = self.sim_endless_number(OCR_SIM_ENDLESS_SCORE)
                    self.click_interval(SIM_ENDLESS_LEAVE, interval=5)
                continue
            if self.handle_sim_guide():
                continue
            if fought and (self.appear(SIM_ENDLESS_GO) or self.appear(SIM_ENDLESS_APPLY)):
                self.click_interval(SIM_ENDLESS_CLOSE, interval=4)
                continue
            if self.appear(SIM_ENDLESS_APPLY):
                if not chosen:
                    self.sim_endless_choose()
                    chosen = True
                self.appear_then_click(SIM_ENDLESS_APPLY, interval=4)
                continue
            if self.appear(SIM_ENDLESS_GO):
                if not chosen and self.sim_endless_number(OCR_SIM_ENDLESS_USED) < best:
                    self.click_interval(SIM_ENDLESS_SWITCH, interval=4)
                else:
                    self.appear_then_click(SIM_ENDLESS_GO, interval=5)
                continue
            if page == 'trial_team':
                if self.click_interval(SIM_TRIAL_GO, interval=5):
                    fighting = True
                continue
            if fighting:
                SimFight(config=self.config, device=self.device).combat_execute()
                fighting = False
                continue
        raise GameStuckError('The endless trial did not come to its end')
