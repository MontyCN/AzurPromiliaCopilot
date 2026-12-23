"""
邂逅 / 良友, what a training sim keeps between its runs: every run pays a currency, and levels of the supporters (their
bond at the start of a run, attributes from the main ones) or lasting effects cost it.

A tap on a portrait or an effect opens a card with 升级 and its price, a tap on that buys at once. Nothing else is sold
for this currency, so all of it is spent.
"""
import re

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from module.base.button import ClickButton
from module.ocr.ocr import Ocr
from tasks.event.sim.reward import SimReward

SIM_HUB_GROWTH = ClickButton((1030, 444, 1052, 466), name='SIM_HUB_GROWTH')
OCR_SIM_GROWTH_MONEY = Ocr((1080, 24, 1184, 52), name='OCR_SIM_GROWTH_MONEY')
# The lasting effects around the center of 刃鸣！狩猎盛典！, the best first: all attributes, 集中 30 more, money at the
# start, money from the rests
SIM_GROWTH_EFFECTS = {60002: ((454, 429), (762, 524), (518, 528), (637, 570))}
# The names on the map of supporters, its upper and its lower half
OCR_SIM_GROWTH = (Ocr((20, 60, 1260, 390), name='OCR_SIM_GROWTH'), Ocr((20, 380, 1260, 690), name='OCR_SIM_GROWTH'))
# From a name up to its portrait
SIM_GROWTH_UP = 80
SIM_GROWTH_VIEW = ClickButton((20, 60, 1260, 690), name='SIM_GROWTH_VIEW')
# Drags that show all of the map, one after the other from its center: upper left, upper right, lower right, lower left
SIM_GROWTH_DRAGS = (((380, 230), (840, 500)), ((1040, 360), (240, 360)), ((640, 560), (640, 160)),
                    ((240, 360), (1040, 360)))
SIM_GROWTH_CLOSE = ClickButton((1218, 18, 1257, 57), name='SIM_GROWTH_CLOSE')
# Beside a card, one after the other: the map moves with a card and a portrait may come to stand there
SIM_GROWTH_BLANK = tuple(ClickButton((x - 8, y - 6, x + 8, y + 6), name='SIM_GROWTH_BLANK') for x, y in (
    (250, 290), (1030, 290), (640, 80)))
# Level ups in one visit, a loop that buys nothing ends there
SIM_GROWTH_MOST = 40


def find_level_up(image):
    """
    Args:
        image (np.ndarray):

    Returns:
        tuple | None: Area of the golden 升级 of a card, wherever the card is
    """
    red, green, blue = (image[..., i].astype(np.int16) for i in range(3))
    mask = (red > 225) & (green > 180) & (green < 225) & (blue > 60) & (blue < 130)
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    for x, y, width, height, count in stats[1:]:
        if count > 8000 and 300 < width < 420 and 36 < height < 60:
            return int(x), int(y), int(x + width), int(y + height)
    return None


def find_level_tag(image):
    """
    Args:
        image (np.ndarray):

    Returns:
        bool: If a card is open, by its orange Lv.1
    """
    red, green, blue = (image[..., i].astype(np.int16) for i in range(3))
    mask = (red > 215) & (green > 95) & (green < 165) & (blue < 125)
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    return any(count > 800 and 50 < width < 95 and 15 < height < 28 for _, _, width, height, count in stats[1:])


class SimGrowth(SimReward):
    def sim_growth_money(self):
        text = OCR_SIM_GROWTH_MONEY.ocr_single_line(self.device.image)
        return int(''.join(re.findall(r'\d', text)) or 0)

    def sim_level_up(self, button):
        """
        Args:
            button (ClickButton): A portrait or an effect

        Returns:
            int: Levels bought

        Pages:
            in: 邂逅 without a card
            out: 邂逅 without a card
        """
        bought = opens = closes = 0
        away = Timer(1.5, count=3).start()
        # A card fades in, its button last
        shown = Timer(1, count=2).start()
        for _ in self.loop(timeout=40):
            area = find_level_up(self.device.image)
            if area is None and not find_level_tag(self.device.image):
                shown.reset()
                if closes or opens >= 3:
                    if away.reached():
                        break
                elif self.click_interval(button, interval=3):
                    opens += 1
                    away.reset()
                continue
            away.reset()
            if area is not None and not closes and bought < SIM_GROWTH_MOST:
                x1, y1, x2, y2 = area
                price = re.search(r'\d+', Ocr((x1 + 60, y1 + 6, x1 + 130, y2 - 6), name='OCR_SIM_LEVEL_PRICE')
                                  .ocr_single_line(self.device.image))
                if price is not None and int(price[0]) <= self.sim_growth_money():
                    level_up = ClickButton((x1 + 170, y1 + 14, x2 - 40, y2 - 14), name='SIM_LEVEL_UP')
                    if self.click_interval(level_up, interval=1.5):
                        bought += 1
                        self.device.click_record_remove(level_up)
                    continue
            # The highest level, or too little left
            if shown.reached() and self.click_interval(SIM_GROWTH_BLANK[closes % len(SIM_GROWTH_BLANK)], interval=2):
                closes += 1
        return bought

    def sim_growth_names(self):
        """
        Returns:
            dict[int, ClickButton]: Supporters of the map on screen, id -> portrait
        """
        rows = {i: row for i, row in self.sim.assists.items() if not row['kibo']}
        out = {}
        for ocr in OCR_SIM_GROWTH:
            for result in ocr.detect_and_ocr(self.device.image):
                ident = self.sim.match(result.ocr_text, rows, threshold=0.7)
                x, y = result.center
                if ident is None or ident in out or y - SIM_GROWTH_UP < 60:
                    continue
                y -= SIM_GROWTH_UP
                out[ident] = ClickButton((x - 15, y - 12, x + 15, y + 12), name='SIM_GROWTH_PORTRAIT')
        return out

    def sim_grow(self, end):
        """
        Spends the currency of the runs.

        Args:
            end (int): Ending of the next run, the supporter of its attribute comes first

        Pages:
            in: page of the sim
            out: page of the sim
        """
        logger.hr('Sim growth', level=2)
        self.sim_hub_open(SIM_HUB_GROWTH)
        self.wait_until_stable(SIM_GROWTH_VIEW, timeout=Timer(4, count=6))
        money = self.sim_growth_money()
        logger.attr('SimGrowthMoney', money)
        for xy in SIM_GROWTH_EFFECTS.get(self.sim.id, ()):
            if self.sim_growth_money() < self.sim.growth:
                break
            x, y = xy
            self.sim_level_up(ClickButton((x - 8, y - 8, x + 8, y + 8), name='SIM_GROWTH_EFFECT'))
        # Those of the team the direction brings along first, then whoever is there
        fixed = set(self.sim.starts[str(end)]['assists'])
        seen = set()
        for wanted in (fixed, set(self.sim.assists)):
            for drag in (None, *SIM_GROWTH_DRAGS):
                if self.sim_growth_money() < self.sim.growth or wanted <= seen:
                    break
                if drag:
                    self.device.drag(*drag, name='SIM_GROWTH_DRAG')
                    self.wait_until_stable(SIM_GROWTH_VIEW, timeout=Timer(2, count=4))
                # The map moves with every card, so the names are read again
                while todo := {i: b for i, b in self.sim_growth_names().items() if i in wanted and i not in seen}:
                    ident, button = next(iter(todo.items()))
                    seen.add(ident)
                    bought = self.sim_level_up(button)
                    logger.info(f'{self.sim.assists[ident]["name"]["cn"]}: {bought} levels')
                    if self.sim_growth_money() < self.sim.growth:
                        break
        logger.attr('SimGrowthMoney', self.sim_growth_money())
        self.device.click_record_clear()
        self.sim_hub_back(SIM_GROWTH_CLOSE)
