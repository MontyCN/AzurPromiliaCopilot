"""
The amounts of the nine 元素微粒 as the game shows them: the 元素石炉 of the homestead (家园中枢 > 建筑管理).

No page lists all nine with their counts (bag, 星赐 and the item tips show one at a time; live 12-15). The panel of
the 元素石炉 has a recipe for each of them, 地 and 水 at the top of the list (the probe's view was scrolled past them;
live 12-15 19:50 OCR of the list): selecting one shows its 拥有数量 on the card.
The material icon of a card opens 选择使用的原料, a strip of the particles other than the recipe's own, in the
game's order 地 水 火 风 冰 雷 木 光 (暗's recipe), each with owned/needed in small digits. So: every card, the
picker of the 暗 card as a second reading of 地 水 火 风 冰 (logged when it disagrees, used where a card is
missing).

Nothing is made: the picker is closed with its X (never 使用), the panel with its own X.

The hold limits are not shown anywhere. Every particle has the same one (6000, +1000 for each 元素星楔 of the
homestead, home_building.elementalCurrencyLimitIncrease), so the cap is at least the highest amount rounded up to
1000, at least 6000; the highest seen is kept (ConfigFile 'particle').

The model is HomeProduce (tasks/home/produce.py): the building list finds the tile, ProductionPanel selects the
recipe and reads the card.
"""
import time

from alasio.logger import logger

from assets.particle.asset import PICKER_CHECK, PICKER_CLOSE
from module.base.button import ClickButton
from module.config.config_file import ConfigFile
from module.ocr.ocr import Ocr
from tasks.base.page import page_home_building, page_home_produce
from tasks.home.building import HomeBuildingList
from tasks.home.keywords import HomeBuilding
from tasks.home.panel import OCR_PANEL_STOCK, PANEL_QUEUE, ProductionPanel, parse_material
from tasks.item.keywords import Currency
from tasks.particle.plan import CURRENCY_PARTICLE, PARTICLE_CAP

# 元素石炉
STOVE = 2009
# The recipe whose picker is read: 暗, its picker holds 地 水 火 风 冰 in its first five slots
PICKER_RECIPE = 708
PICKER_ORDER = (700, 701, 702, 703, 704)
# The material icon of the card opens the picker
PICKER_OPEN = ClickButton((868, 223, 912, 267), name='PICKER_OPEN')
# owned/needed under each slot of the picker, pitch 123
OCR_PICKER_SLOTS = tuple(
    Ocr((313 + 123 * i, 307, 410 + 123 * i, 329), name=f'OCR_PICKER_SLOT_{i}') for i in range(len(PICKER_ORDER)))
# Steps of a hold limit: 元素星楔 add 1000 each
CAP_STEP = 1000


def particle_cap(amounts, known=0):
    """
    Args:
        amounts (dict[int, int]): currency id -> amount
        known (int): The cap seen before

    Returns:
        int: The shared hold limit, at least what is held, at least PARTICLE_CAP
    """
    highest = max(amounts.values(), default=0)
    rounded = -(-highest // CAP_STEP) * CAP_STEP
    return max(PARTICLE_CAP, known, rounded)


class ParticleUI(ProductionPanel, HomeBuildingList):
    @property
    def particle_file(self):
        """
        config/<name>.particle.json: the hold limit and the amounts of the last read, and when each map's big map was
        scanned (farm.py)
        """
        return ConfigFile(self.config, 'particle')

    def particle_last(self):
        """
        Returns:
            tuple[dict[int, int], dict[int, int]]: Amounts and hold limits of the last read as particle_read() gives
                them, ({}, {}) if there is none
        """
        file = self.particle_file
        data = file.load() if file.exists() else {}
        amounts = {int(c): n for c, n in (data.get('amounts') or {}).items()}
        cap = particle_cap(amounts, int(data.get('cap') or 0))
        return amounts, {c: cap for c in amounts}

    @staticmethod
    def particle_name(currency):
        """'火元素微粒' -> '火'"""
        return Currency.find(currency).cn[:1]

    def particle_stable(self, read, timeout=4):
        """
        Read until two reads in a row are the same (the card fades the new numbers in).

        Returns:
            The read, None if it never settled
        """
        last = None
        for _ in self.loop(skip_first=False, timeout=timeout):
            value = read()
            if value is not None and value == last:
                return value
            last = value
        logger.warning(f'Unstable read: {last}')
        return None

    def particle_card(self, currency):
        """
        Returns:
            int | None: 拥有数量 on the card of a particle's recipe, None if it was not selected or unreadable

        Pages:
            in: page_home_produce of the 元素石炉
        """
        name = Currency.find(currency).cn
        if not self.panel_select(name):
            return None
        value = self.particle_stable(
            lambda: OCR_PANEL_STOCK.ocr_single_line(self.device.image) if self.panel_selected(name) else None)
        return value

    def particle_picker(self):
        """
        The owned counts of the picker of the selected card

        Returns:
            dict[int, int]: currency id -> amount, {} if unreadable

        Pages:
            in: page_home_produce, the 暗 card selected
            out: page_home_produce
        """
        def read():
            values = []
            for ocr in OCR_PICKER_SLOTS:
                parsed = parse_material(ocr.ocr_single_line(self.device.image))
                if parsed is None:
                    return None
                values.append(parsed[0])
            return tuple(values)

        values = None
        for _ in self.loop(skip_first=False, timeout=10):
            if self.appear(PICKER_CHECK):
                values = self.particle_stable(read)
                break
            if self.ui_page_appear(page_home_produce):
                self.click_interval(PICKER_OPEN, interval=2)
                continue
        # Out with its X, never 使用
        for _ in self.loop(skip_first=False, timeout=10):
            if self.appear_then_click(PICKER_CLOSE, interval=2):
                continue
            if not self.appear(PICKER_CHECK) and self.ui_page_appear(page_home_produce):
                break
        if values is None:
            logger.warning('Particle picker unreadable')
            return {}
        return dict(zip(PICKER_ORDER, values))

    def particle_open_stove(self):
        """
        Returns:
            bool: If the panel of the 元素石炉 is open, False if the homestead has none

        Pages:
            in: Any
            out: page_home_produce of the 元素石炉, or page_home_building
        """
        self.building_list_enter()
        tile = self.building_find(HomeBuilding.find(STOVE))
        if tile is None:
            return False
        for _ in self.loop(skip_first=False, timeout=20):
            if self.ui_page_appear(page_home_produce):
                break
            if self.ui_page_appear(page_home_building):
                self.click_interval(tile, interval=3)
                continue
            if self.ui_additional():
                continue
        self.wait_until_stable(PANEL_QUEUE)
        return True

    def particle_read(self):
        """
        Returns:
            tuple[dict[int, int], dict[int, int]]: currency id -> amount, currency id -> hold limit; ({}, {}) if the
                homestead has no 元素石炉 or the panel was unreadable

        Pages:
            in: Any
            out: page_home_produce or page_home_building
        """
        logger.hr('Particle read', level=2)
        if not self.particle_open_stove():
            logger.warning('No 元素石炉 in the homestead, the particles cannot be read')
            return {}, {}
        # The 暗 card, then its picker: 地 水 火 风 冰 from a second place, to check the cards against
        amounts = {}
        dark = self.particle_card(PICKER_RECIPE)
        if dark is None:
            logger.warning('元素石炉: the 暗 card is unreadable')
            return {}, {}
        amounts[PICKER_RECIPE] = dark
        picker = self.particle_picker()
        for currency in CURRENCY_PARTICLE:
            if currency in amounts:
                continue
            # The card's 拥有数量 is the count, in its large digits; the small owned/needed of the picker lost a digit
            # live (12-15 19:50, 水 443 read as 45/10 on four reads)
            value = self.particle_card(currency)
            other = picker.get(currency)
            if value is None and other is not None:
                logger.info(f'{self.particle_name(currency)}: no card, the picker reads {other}')
                value = other
            elif value is not None and other is not None and value != other:
                logger.warning(f'{self.particle_name(currency)}: card {value} != picker {other}, the card counts')
            if value is None:
                logger.warning(f'{self.particle_name(currency)} unreadable')
                return {}, {}
            amounts[currency] = value
        file = self.particle_file
        data = file.load() if file.exists() else {}
        cap = particle_cap(amounts, int(data.get('cap') or 0))
        # 'read' tells the Planner how old the amounts are (tasks/planner/particle.py)
        data.update(cap=cap, amounts={str(c): amounts[c] for c in CURRENCY_PARTICLE}, read=int(time.time()))
        file.save(data)
        logger.attr('Particles', {self.particle_name(c): amounts[c] for c in CURRENCY_PARTICLE})
        logger.attr('ParticleCap', cap)
        return amounts, {c: cap for c in CURRENCY_PARTICLE}
