"""
The shops inside a run of 刃鸣！狩猎盛典！: 购物之道 with a tab for each shop, 狩猎凭证 with the vouchers. They take the
money of the run and nothing else, both are open from the outing map and cost no outing point.

What is on sale is read once, SimPolicy.goods_list() decides, then the list is bought.
"""
import re
from dataclasses import dataclass

import cv2
import numpy as np
from alasio.logger import logger

from assets.event.sim.asset import SIM_COIN, SIM_GOODS_BUY, SIM_PRICE_COIN, SIM_SHOP_LEAVE
from module.base.button import ClickButton, get_button
from module.ocr.ocr import Ocr, area_offset
from tasks.event.sim.page import SimPage

# The coin of the run in front of what is left of its money
SIM_COIN_AREA = {'shop': (996, 20, 1040, 56), 'guild': (524, 20, 566, 56)}
# Price of an article from the corner of its button, one on instalment has two. Price on the button of a voucher
SIM_GOODS_PRICE = (-150, -14, -10, 43)
SIM_HUNT_PRICE = (1140, 634, 1200, 676)
SIM_HUNT_BUY_AREA = (883, 632, 1255, 672)
# Of 购买 from the corner that is matched
SIM_GOODS_BUY_WIDTH = 145
# Columns of a price that are white for most of their height: a bubble of a guide stands on it, the icons of both lines
# together are not that high
SIM_PRICE_HIDDEN = 12
# The coin of a price is 16 px wide, those of one on instalment score 0.79 and anything else there 0.63 at most
SIM_PRICE_LIKE = 0.72
# Icons at the bottom left of the outing map
SIM_SHOP = ClickButton((326, 626, 362, 656), name='SIM_SHOP')
SIM_VOUCHER = ClickButton((226, 626, 262, 656), name='SIM_VOUCHER')
OCR_SIM_SHOP_MONEY = Ocr((1040, 26, 1222, 52), name='OCR_SIM_SHOP_MONEY')
OCR_SIM_SHOP_TABS = Ocr((472, 90, 1228, 116), name='OCR_SIM_SHOP_TABS')
SIM_GOODS_AREA = (470, 130, 1232, 606)
# One view on, slow enough to stop where it is let go
SIM_GOODS_DRAG = ((848, 500), (848, 210))
# A tab has two views at most
SIM_SHOP_VIEWS = 4
# 冒险者工会: the seven hunts by their number, the voucher of the one that was tapped with its price button
SIM_HUNT_XY = {1: (292, 165), 2: (602, 165), 3: (150, 372), 4: (445, 372), 5: (738, 372), 6: (292, 580), 7: (602, 580)}
# From their centers: the picture, a dark ? as long as it is not open, and the ribbon 进行中 below it
SIM_HUNT_PICTURE = (-40, -40, 40, 25)
SIM_HUNT_DONE = (-25, -25, 25, 25)
SIM_HUNT_RIBBON = (-42, 52, 42, 70)
OCR_SIM_HUNT = Ocr((916, 58, 1090, 88), name='OCR_SIM_HUNT')
# The number of a voucher is written out on CN
SIM_HUNT_NUMERALS = str.maketrans('一二三四五六七', '1234567')
SIM_HUNT_BUY = ClickButton((960, 642, 1080, 662), name='SIM_HUNT_BUY')
SIM_GUILD_BLANK = ClickButton((750, 170, 770, 190), name='SIM_GUILD_BLANK')
# The sign left of the title leaves too
SIM_GUILD_BACK = ClickButton((46, 30, 64, 48), name='SIM_GUILD_BACK')
SIM_GUILD_CLOSE = ClickButton((1218, 18, 1257, 57), name='SIM_GUILD_CLOSE')
# Label of the hunts on the outing map
HUNT_LABELS = ('悬赏令', '懸賞令')
# Its kind of goods
KIND_VOUCHER = 2
# From the upper left corner of the button of an article to its name, one line or two
SIM_GOODS_NAME = (-38, -104, 150, -62)

# Size of a character in the name of an article, and the most one of the same name differs: 0.56 were seen, 1.05 and
# more with another character
SIM_NAME_CHAR = 12
SIM_NAME_DIFF = 0.75


def picture_same(seen, picture):
    """
    Two names often differ in one character only, 幸运护符·燃运 and 幸运护符·骰运: over 0.95 as a whole, so the place
    where they are least alike counts too.

    Args:
        seen (np.ndarray):
        picture (np.ndarray): Of the same place, a drag may leave it some pixels off

    Returns:
        bool:
    """
    if seen.shape != picture.shape:
        return False
    seen, picture = seen.astype(np.uint8), picture.astype(np.uint8)
    seen = seen[3:-3, 3:-3]
    _, like, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(picture, seen, cv2.TM_CCOEFF_NORMED))
    if like <= 0.95:
        return False
    # A guide or a sold article makes all of it darker
    one, two = ((p - p.mean()) / max(p.std(), 1.) for p in (
        p.mean(axis=2, dtype=np.float32) for p in (seen, picture[y:y + seen.shape[0], x:x + seen.shape[1]])))
    return cv2.blur(np.abs(one - two), (SIM_NAME_CHAR, SIM_NAME_CHAR)).max() < SIM_NAME_DIFF


@dataclass
class SimGoods:
    """An article that can be bought, as it stands on the screen"""
    ident: int
    button: ClickButton


class SimShop(SimPage):
    """
    Pages:
        guild: 狩猎凭证, a hunt for a deposit. It stands on the map at once and pays by the checks that were passed
        shop: 购物之道
    """
    # Hunts that were tapped in vain today, taps on the one wanted
    sim_hunts_shut: set
    sim_hunt_tries: int
    # A hunt is in progress, the guild says
    sim_hunting: bool

    def sim_hunt_choice(self):
        """
        Returns:
            int | None: The voucher worth its deposit
        """
        goods = {i: g for i, g in self.sim.goods.items()
                 if g['kind'] == KIND_VOUCHER and i not in self.sim_hunts_shut | self.sim_hunts_done}
        return self.policy.goods_choice(self.state, {i: g['cost'] for i, g in goods.items()})

    def sim_hunt_wanted(self):
        """
        Returns:
            bool: If a voucher is worth a visit. One hunt at a time: the last one is over before the next is sold
        """
        if not self.sim.has_money or self.sim_hunted or any(p.label in HUNT_LABELS for p in self.sim_pins):
            return False
        return self.sim_hunt_choice() is not None

    def sim_hunts_over(self):
        """
        Returns:
            set[int]: Hunts with a golden flower, 完了
        """
        return {n for n, xy in SIM_HUNT_XY.items() if self.image_color_count(
            area_offset(SIM_HUNT_DONE, xy), color=(223, 193, 127), threshold=235, count=500)}

    def sim_hunt_shown(self):
        """
        Returns:
            int | None: Number of the voucher that is open, 狩猎凭证·三 on CN
        """
        text = OCR_SIM_HUNT.ocr_single_line(self.device.image).translate(SIM_HUNT_NUMERALS)
        m = re.search(r'(\d)\D*$', text)
        return int(m[1]) if m else None

    def sim_on_guild(self):
        self.sim_guild_seen = True
        # A tap on X while the pictures come in is lost, and the page does not take another one for long
        if not self.sim_guild_timer.reached():
            return
        if any(self.image_color_count(area_offset(SIM_HUNT_RIBBON, xy), color=(95, 38, 38), threshold=235, count=500)
               for xy in SIM_HUNT_XY.values()):
            # 进行中, the others are not sold until it is over
            self.sim_hunted = self.sim_hunting = True
        over = self.sim_hunts_over()
        dark = {n for n, xy in SIM_HUNT_XY.items() if self.image_crop(area_offset(SIM_HUNT_PICTURE, xy)).std() < 25}
        hunts = {i: goods['order'] for i, goods in self.sim.goods.items() if goods['kind'] == KIND_VOUCHER}
        self.sim_hunts_done |= {i for i, number in hunts.items() if number in over}
        # Not open yet
        self.sim_hunts_shut |= {i for i, number in hunts.items() if number in dark}
        pick = None if self.sim_hunted else self.sim_hunt_choice()
        if pick is None:
            self.sim_hunted = True
            # The voucher that is open covers the close button, which is too pale here for MENU_CLOSE
            if self.sim_hunt_shown():
                self.click_interval(SIM_GUILD_BLANK, interval=2)
            elif self.click_interval(SIM_GUILD_CLOSE if self.sim_guild_close < 2 else SIM_GUILD_BACK, interval=4):
                self.sim_guild_close += 1
            return
        number = self.sim.goods[pick]['order']
        if self.sim_hunt_shown() == number:
            clicked = self.click_interval(SIM_HUNT_BUY, interval=3)
        else:
            x, y = SIM_HUNT_XY[number]
            clicked = self.click_interval(ClickButton((x - 20, y - 20, x + 20, y + 20), name='SIM_HUNT'), interval=2)
        if clicked:
            logger.attr('SimHunt', number)
            self.sim_hunt_tries += 1
            if self.sim_hunt_tries > 5:
                logger.info(f'Hunt {number} is not open')
                self.sim_hunts_shut.add(pick)
                self.sim_hunt_tries = 0

    def sim_sells_for_coins(self, page, target, text=False):
        """
        Args:
            page (str): Of the run
            target (tuple): Area a guide wants touched
            text (bool): If the guide only talks of the articles

        Returns:
            bool: If the page shows the money of the run, all that can be bought there is paid with it, and the target
                is the button of an article, or none for one that only talks. The bubble of the guide may hide the
                price of an article, but not of the one it wants
        """
        image = self.device.image
        if page not in SIM_COIN_AREA or not get_button(SIM_COIN).match_multi(image, search=SIM_COIN_AREA[page]):
            return False
        x, y = (target[0] + target[2]) // 2, (target[1] + target[3]) // 2
        price = get_button(SIM_PRICE_COIN)
        if page == 'guild':
            left, up, right, low = SIM_HUNT_BUY_AREA
            return left <= x <= right and up <= y <= low and bool(
                price.match_multi(image, similarity=SIM_PRICE_LIKE, search=SIM_HUNT_PRICE))
        found = wanted = False
        for button in get_button(SIM_GOODS_BUY).match_multi(image, search=SIM_GOODS_AREA):
            left, up, _, low = button.area
            x1, y1, x2, y2 = SIM_GOODS_PRICE
            area = (left + x1, up + y1, left + x2, up + y2)
            on_it = left <= x <= left + SIM_GOODS_BUY_WIDTH and up <= y <= low
            wanted = wanted or on_it
            if price.match_multi(image, similarity=SIM_PRICE_LIKE, search=area):
                found = True
            elif on_it:
                return False
            elif ((self.image_crop(area).min(axis=2) > 200).mean(axis=0) > 0.85).sum() < SIM_PRICE_HIDDEN:
                return False
        return found and wanted is not text

    def sim_goods_buttons(self):
        """
        Returns:
            list[tuple[tuple, np.ndarray]]: Area of the button and picture of the name of the articles on the screen
        """
        out = []
        x1, y1, x2, y2 = SIM_GOODS_NAME
        for button in get_button(SIM_GOODS_BUY).match_multi(self.device.image, search=SIM_GOODS_AREA):
            left, up = button.area[:2]
            # Not one cut at the top
            if up + y1 >= SIM_GOODS_AREA[1]:
                out.append((button.area, self.image_crop((left + x1, up + y1, left + x2, up + y2)).astype(np.int16)))
        return out

    @staticmethod
    def sim_goods_same(rows, others):
        """
        Returns:
            bool: If both views show the same articles in the same place
        """
        return len(rows) == len(others) and all(
            abs(a[0][1] - b[0][1]) <= 2 and abs(a[0][0] - b[0][0]) <= 2 and a[1].shape == b[1].shape
            and np.abs(a[1] - b[1]).mean() < 8 for a, b in zip(rows, others))

    def sim_goods_settle(self):
        """
        Waits until the articles stand still. Leaves move behind them all the time, so only the articles are compared.

        Returns:
            list: sim_goods_buttons()
        """
        last = []
        for _ in self.loop(timeout=4):
            rows = self.sim_goods_buttons()
            if rows and self.sim_goods_same(rows, last):
                return rows
            last = rows
        return last

    def sim_goods_name(self, picture, area):
        """
        Returns:
            int | None: Article of this name, one seen before in this run is told by its picture
        """
        for ident, seen in self.sim_goods_seen:
            if picture_same(seen, picture):
                return ident
        rows = {i: g for i, g in self.sim.goods.items() if not self.state.end or self.state.end in g['starts']}
        ocr = Ocr(area, name='OCR_SIM_GOODS')
        text = ''.join(r.ocr_text for r in sorted(ocr.detect_and_ocr(self.device.image), key=lambda r: r.center[1]))
        ident = self.sim.match(text, rows, threshold=0.7)
        if ident is None:
            logger.info(f'An article nobody knows: {text}')
        else:
            self.sim_goods_seen.append((ident, picture))
        return ident

    def sim_read_goods(self):
        """
        Returns:
            list[SimGoods]: Articles on the screen that are still for sale
        """
        out = []
        x1, y1, x2, y2 = SIM_GOODS_NAME
        for (left, up, right, low), picture in self.sim_goods_buttons():
            # A sold one has a grey button
            if not self.image_color_count((left + 20, up + 6, right, low - 6), color=(196, 90, 92), threshold=200,
                                          count=100):
                continue
            ident = self.sim_goods_name(picture, (left + x1, up + y1, left + x2, up + y2))
            if ident is not None:
                button = ClickButton((left + 40, up + 8, left + 110, up + 22), name='SIM_GOODS_BUY')
                out.append(SimGoods(ident, button))
        return out

    def sim_read_shop_money(self):
        text = ''.join(c for c in OCR_SIM_SHOP_MONEY.ocr_single_line(self.device.image) if c.isdigit())
        return int(text) if text else None

    def sim_shop_tabs(self):
        """
        Returns:
            list[ClickButton]:
        """
        out = []
        for index, row in enumerate(OCR_SIM_SHOP_TABS.detect_and_ocr(self.device.image)):
            x, y = (int(v) for v in row.center)
            out.append(ClickButton((x - 30, y - 6, x + 30, y + 6), name=f'SIM_SHOP_TAB_{index + 1}'))
        return out

    """
    A visit
    """

    def sim_shop_visit(self):
        """
        Reads what every tab sells, then buys what the policy wants.

        Pages:
            in: shop of the run
            out: shop of the run
        """
        logger.hr('Sim shop', level=2)
        self.sim_goods_settle()
        self.state.money = self.sim_read_shop_money() or self.state.money
        tabs = self.sim_shop_tabs()[:len(self.sim.slots)]
        offers = {}
        for index, tab in enumerate(tabs):
            # The first tab is open
            for ident in self.sim_shop_scan(tab if index else None, self.sim.slots[index]):
                offers.setdefault(ident, index)
        wanted = self.policy.goods_list(self.state, {i: self.sim.price(i) for i in offers})
        logger.attr('SimShopping', [self.sim.goods[i]['name']['cn'] for i in wanted])
        for index, tab in enumerate(tabs):
            if todo := {i for i in wanted if offers[i] == index}:
                self.sim_shop_buy(tab, todo)

    def sim_shop_open(self, tab):
        """
        The tabs answer at once, the articles of the new one fade in. All of them begin at their top.
        """
        before = self.sim_goods_buttons()
        self.device.click(tab)
        for _ in self.loop(timeout=2):
            if not self.sim_goods_same(self.sim_goods_buttons(), before):
                break
        self.sim_goods_settle()

    def sim_shop_views(self, until):
        """
        From the top of a tab to its end, where a drag changes nothing.

        Args:
            until (callable): Works on the view, True ends it
        """
        for _ in range(SIM_SHOP_VIEWS):
            if until():
                return
            before = self.sim_goods_buttons()
            self.device.drag(*SIM_GOODS_DRAG, name='SIM_GOODS_DRAG')
            if self.sim_goods_same(self.sim_goods_settle(), before):
                return

    def sim_shop_scan(self, tab, slots):
        """
        Args:
            tab (ClickButton | None): None for the one that is open
            slots (int): Most articles the tab has, no drag looks for more

        Returns:
            list[int]: Articles for sale in a tab
        """
        if tab:
            self.sim_shop_open(tab)
        found, pictures = [], []

        def read():
            found.extend(g.ident for g in self.sim_read_goods() if g.ident not in found)
            # Sold ones too
            for _, picture in self.sim_goods_buttons():
                if not any(picture_same(seen, picture) for seen in pictures):
                    pictures.append(picture)
            return len(pictures) >= slots

        self.sim_shop_views(read)
        # Three tabs with up to three drags each, and the way back to buy
        self.device.click_record_clear()
        return found

    def sim_shop_buy(self, tab, todo):
        """
        Args:
            tab (ClickButton):
            todo (set[int]): Articles, all of this tab
        """
        self.sim_shop_open(tab)

        def buy():
            # The list stays as it is, a sold article stays in its place
            for goods in self.sim_read_goods():
                if goods.ident in todo:
                    todo.discard(goods.ident)
                    self.sim_goods_buy(goods)
            return not todo

        self.sim_shop_views(buy)

    def sim_goods_buy(self, goods):
        """
        Returns:
            bool: If the money went down
        """
        name, cost = self.sim.goods[goods.ident]['name']['cn'], self.sim.goods[goods.ident]['cost']
        before = last = self.state.money
        # Each article is one purchase, the last one says nothing about this one
        self.interval_clear(goods.button)
        for _ in self.loop(timeout=12):
            money = self.sim_read_shop_money()
            if money is not None and before is not None and money < before:
                # The number counts down, half way it would pass for the price of the next article. It is through at the
                # price of this one, with a discount when it stands still
                if money in (last, before - cost):
                    logger.info(f'Bought {name} for {before - money}')
                    self.state.money = money
                    self.device.click_record_clear()
                    return True
                last = money
                continue
            if self.appear(SIM_SHOP_LEAVE):
                self.click_interval(goods.button, interval=5)
        logger.warning(f'{name} was not bought')
        return False
