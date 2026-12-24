"""Sell the guide's boosted finished goods through 货品出售 (JP 商品の売却)."""
import re
import unicodedata
from dataclasses import dataclass
from functools import cache

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.page.asset import MENU_CLOSE
from assets.base.popup.asset import POPUP_CONFIRM
from assets.home.hub.asset import HOME_GOTO_SALE
from assets.home.sale.asset import (
    SALE_CHECK, SALE_CONFIRM, SALE_MAX_MODE, SALE_REPORT_CLOSE, SALE_SORT_OFF, SALE_TITLE)
from module.base.button import ClickButton
from module.ocr.keyword import normalize
from module.ocr.ocr import Digit, DigitCounter, Ocr
from tasks.base.page import page_home
from tasks.home.base import HomeUI, known_player_level
from tasks.home.cook import GUIDE_GOLD_DISHES
from tasks.home.keywords import HomeCooking, HomeOrder, HomeProduct, HomeSellPrice

# Cards of the stock panel 我的背包, two columns: name, 数量N at the top right, unit price below the name
OCR_SALE_STOCK = Ocr((425, 175, 880, 585), name='OCR_HOME_SALE_STOCK')
# Cart total above 预计收入, right-aligned against the coin icon (the icon reads as 0, the box stops before it)
OCR_SALE_INCOME = Digit((1040, 120, 1190, 160), name='OCR_HOME_SALE_INCOME')
# Bottom right 本周获取上限：0/10000000 (JP 今週の獲得上限), right-aligned
OCR_SALE_WEEK = DigitCounter((940, 678, 1240, 703), name='OCR_HOME_SALE_WEEK')
# The stock list, for drags and settling
SALE_STOCK = ClickButton((437, 165, 870, 585), name='HOME_SALE_STOCK')
# Distance between the two card columns
SALE_CARD_PITCH = 220
WEEKLY_SALE_CAP = 10_000_000
GUIDE_SALE_VIEWS = 8
GUIDE_SALE_STACKS = 4
REGEX_QUANTITY = re.compile(r'数量[:：]?(\d+)')
# The dialog after 出售, the game's notice_exchange_sell_immediately: 是否确认出售选中的货品？ /
# 選択した商品を売却しますか？ Any other dialog is cancelled, notice_exchange_sell_base_material too:
# 确定售卖基础素材么 / 基本素材を売却しますか？
OCR_SALE_DIALOG = Ocr((300, 320, 980, 410), name='OCR_HOME_SALE_DIALOG')
SALE_DIALOG_WORDS = ('出售选中', '商品を売却しますか')
# A stack the senior orders ask for is sold only when it holds this many orders' worth
SALE_ORDER_KEEP = 5


def sale_text(text):
    return re.sub(r'[\s,，]', '', unicodedata.normalize('NFKC', text))


def sale_name(text):
    """
    A goods name to compare, without the (han)dakuten of JP kana: OCR reads パ as バ (普通のペペバウダー).
    The card's price has to agree as well, names that differ only there never meet.
    """
    return ''.join(c for c in unicodedata.normalize('NFD', normalize(text)) if c not in '\u3099\u309a')


@cache
def guide_sale_prices():
    """Prices by the item name in every language of the game (CN and JP names never meet on one screen)"""
    dishes = {('common_item', item) for ident in GUIDE_GOLD_DISHES
              for _, _, item in HomeCooking.find(ident).variants}
    boards = {HomeProduct.find(ident).output[:2] for ident in (302001, 302002)}
    crafts = {r.output[:2] for r in HomeProduct.all() if r.tab == '1008' and r.output[0] == 'common_item'} - boards
    return {name: price for price in HomeSellPrice.all()
            if price.item in dishes or price.item in crafts
            for name in map(sale_name, price.normalized.values())}


# Item type of the 异化作物 (耀目的金麦...): "不可食用，但能够高价出售", no recipe, order or quest takes them
SELL_ONLY_TYPE = 358


@cache
def sell_only_prices():
    """Prices of the goods that are only for sale, by the item name in every language of the game"""
    from tasks.item.keywords import Item
    out = {}
    for price in HomeSellPrice.all():
        if not price.item or price.item[0] != 'common_item':
            continue
        item = Item.find_or_none(price.item[1])
        if item is not None and item.type == SELL_ONLY_TYPE:
            for name in map(sale_name, price.normalized.values()):
                out[name] = price
    return out


def sale_goods(guide=True, surplus=False):
    """
    Args:
        guide (bool): The guide's boosted gold dishes and handicrafts, sold at the boosted price only
        surplus (bool): The goods only for sale (耀目 crops), sold at any price the card shows, boosted or not

    Returns:
        dict[str, tuple[HomeSellPrice, bool]]: Normalized name -> (price, if the base price is accepted too)
    """
    goods = {}
    if surplus:
        goods.update({name: (price, True) for name, price in sell_only_prices().items()})
    if guide:
        goods.update({name: (price, False) for name, price in guide_sale_prices().items()})
    return goods


def sale_boosted_price(price):
    return (135 * price + 99) // 100


def sale_dialog_known(text):
    """
    Args:
        text (str): Text of the dialog after 出售

    Returns:
        bool: If it asks to confirm the sale of the goods in the cart
    """
    text = normalize(text)
    return any(word in text for word in SALE_DIALOG_WORDS)


@cache
def order_goods(player_level):
    """
    The goods the senior orders ask for at a level: 23 彩窗装饰 are 260000 coins as an order and 23000 in the sale.

    Args:
        player_level (int): 星识等级, 0 if unknown

    Returns:
        dict[tuple[str, int], int]: (table, id) -> the most one order asks
    """
    out = {}
    for order in HomeOrder.instances.values():
        if order.level < 3 or (player_level and len(order.player_levels) == 2 and not
                               order.player_levels[0] <= player_level <= order.player_levels[1]):
            continue
        for table, ident, amount in order.needs:
            out[table, ident] = max(out.get((table, ident), 0), amount)
    return out


@dataclass(frozen=True)
class SaleOffer:
    name: str
    count: int
    unit_price: int
    button: ClickButton

    @property
    def proceeds(self):
        return self.count * self.unit_price


def sale_week(image, expected=None):
    """
    Args:
        image (np.ndarray):
        expected (int): What the counter should show, read with its cap before (and the sale since then)

    Returns:
        int | None: Coins the sales took this week, None if the counter is not read with its 10000000 cap. The
            expected count also counts with a zero of the cap dropped: on a still page that repeats on every frame
            (live 12-23: 651074/1000000 six times, nothing was sold)
    """
    current, _, total = OCR_SALE_WEEK.ocr_single_line(image)
    if total == WEEKLY_SALE_CAP and current <= WEEKLY_SALE_CAP:
        return current
    if expected is not None and current == expected and total == WEEKLY_SALE_CAP // 10:
        return current
    return None


def sale_offers(rows, remaining, goods=None, keep=None):
    """
    Read a card only when its exact name, quantity and unit price agree: the marked-up price, or for the goods
    only for sale, the base price as well.

    Args:
        rows (list[BoxedResult]):
        remaining (int): Coins the weekly cap still takes
        goods (dict): sale_goods(), the guide's goods if None
        keep (dict): order_goods(), a stack under SALE_ORDER_KEEP orders' worth stays
    """
    keep = keep or {}
    if goods is None:
        goods = {name: (price, False) for name, price in guide_sale_prices().items()}
    offers = []
    for row in rows:
        x1, y1, x2, y2 = row.box
        name, _, quantity = sale_text(row.ocr_text).partition('数量')
        price, base_ok = goods.get(sale_name(name), (None, False))
        if price is None or price.price <= 0:
            continue
        height = max(y2 - y1, 12)
        if not quantity:
            counts = [match[1] for cell in rows if x2 <= cell.box[0] < x1 + SALE_CARD_PITCH
                      and abs(cell.box[1] - y1) <= height
                      and (match := REGEX_QUANTITY.fullmatch(sale_text(cell.ocr_text)))]
            if len(counts) != 1:
                continue
            quantity = counts[0]
        quantity = quantity.lstrip(':')
        if not quantity.isdecimal() or len(quantity) > 6:
            continue
        count = int(quantity)
        if count < SALE_ORDER_KEEP * keep.get(tuple(price.item[:2]), 0):
            continue
        shown = {sale_text(cell.ocr_text) for cell in rows
                 if x1 - 14 <= cell.box[0] < x1 + SALE_CARD_PITCH / 2 and y2 < cell.box[1] <= y2 + 4 * height}
        units = [sale_boosted_price(price.price)] + ([price.price] if base_ok else [])
        unit_price = next((unit for unit in units if str(unit) in shown), 0)
        if unit_price and 0 < count * unit_price <= remaining:
            offers.append(SaleOffer(price.cn, count, unit_price, ClickButton(row.box, name='HOME_SALE_ITEM')))
    return sorted(offers, key=lambda offer: -offer.proceeds)


class HomeSale(HomeUI):
    def is_in_sale(self):
        return self.appear(SALE_CHECK) and self.appear(SALE_TITLE)

    def sale_used(self, skip_first=True, expected=None):
        """
        Args:
            skip_first (bool):
            expected (int): See sale_week()

        Returns:
            int | None: The week's sales off the counter, read again on a few frames (the counter fades in after the
                page, OCR drops a zero of 10000000 at times), None if it is never read with its cap
        """
        for _ in self.loop(skip_first=skip_first, timeout=3):
            if self.handle_sale_report():
                continue
            used = sale_week(self.device.image, expected=expected)
            if used is not None:
                return used
        logger.warning('Weekly sale counter not read')
        return None

    def handle_sale_report(self):
        """
        The 财报 (market report) of the day, it covers 货品出售 on its first open of a game day and slides in a moment
        after the page.

        Returns:
            bool: If closed
        """
        if self.appear_then_click(SALE_REPORT_CLOSE, interval=2):
            logger.info('Close the market report')
            return True
        return False

    def sale_open(self):
        self.ui_ensure(page_home)
        if not self.appear_then_click(HOME_GOTO_SALE, interval=2):
            logger.warning('货品出售 entry not found in the home hub')
            return False
        # The 财报 of the day slides in over the page a moment after it (12-21: the page was taken, the report came
        # on top and stayed open after Home, HomeCook found no page under it): the page is taken once it stayed
        confirm = Timer(1.5, count=3).start()
        for _ in self.loop(timeout=10):
            if self.handle_sale_report():
                confirm.reset()
                continue
            if not self.is_in_sale():
                confirm.reset()
                continue
            if confirm.reached():
                return True
        logger.warning('货品出售 did not open')
        return False

    def sale_one(self, offer, used):
        logger.info(f'Sale: {offer.count} x {offer.name} at {offer.unit_price}')
        # the stack is tapped on the sale page only, a page that left (a popup, the hub) is not tapped into
        for _ in self.loop(skip_first=False, timeout=3):
            if not self.is_in_sale():
                return False
            if self.click_interval(offer.button, interval=2):
                break
        else:
            return False
        for _ in self.loop(timeout=5):
            if not self.is_in_sale() or sale_week(self.device.image, expected=used) != used:
                continue
            if OCR_SALE_INCOME.ocr_single_line(self.device.image) != offer.proceeds:
                continue
            if self.appear_then_click(SALE_CONFIRM, interval=2):
                break
        else:
            logger.warning(f'Guide sale preview was not verified for {offer.name}')
            return False
        # Before 12-22 the dialog was taken for an unknown one and cancelled: not one sale went through since the
        # guide mode was there, a million coins of goods lay in stock
        unknown = Timer(1.5, count=3)
        for _ in self.loop(timeout=20):
            # 获得 lies over the page and its counter (live 12-22: a sale of 316980 was not seen under it). It is
            # tapped only while its own text shows, so no tap falls through to the page
            if self.handle_reward():
                continue
            if self.appear(POPUP_CONFIRM):
                text = OCR_SALE_DIALOG.ocr_dialog(self.device.image)
                if sale_dialog_known(text):
                    self.handle_popup_confirm()
                    continue
                # its text fades in
                unknown.start()
                if unknown.reached():
                    logger.warning(f'Unexpected confirmation during guide sale of {offer.name}: {text}')
                    self.bug_capture('sale_dialog')
                    self.handle_popup_cancel()
                    return False
                continue
            after = used + offer.proceeds
            if sale_week(self.device.image, expected=after) == after:
                return True
        logger.warning(f'Guide sale receipt unconfirmed: {offer.name}, {offer.count}, expected {offer.proceeds}')
        return False

    def sale_sort_by_boost(self):
        """
        Turn on 按涨幅进行排序, the boosted goods come first.

        Returns:
            bool: If the list was re-sorted
        """
        if not self.appear(SALE_SORT_OFF):
            return False
        self.device.click(SALE_SORT_OFF)
        for _ in self.loop(timeout=3):
            if not self.appear(SALE_SORT_OFF):
                break
        self.wait_until_stable(SALE_STOCK)
        return True

    def sell_guide_goods(self, guide=True, surplus=False):
        """
        Args:
            guide (bool): Sell the guide's boosted gold dishes and handicrafts
            surplus (bool): Sell the goods only for sale (耀目 crops), Home.SellSurplus

        Returns:
            int: Coins of the verified sales
        """
        if not self.sale_open():
            return 0
        goods = sale_goods(guide=guide, surplus=surplus)
        keep = order_goods(known_player_level(getattr(self, 'config', None), default=0))
        sold = 0
        total = 0
        sorted_by_boost = False
        used = None
        # Views of the stock list read, the first one is on screen; sold stacks are counted apart, so a list with
        # nothing to sell ends after GUIDE_SALE_VIEWS views instead of dragging until the repeated-click guard
        view = 1
        for _ in range(GUIDE_SALE_VIEWS + GUIDE_SALE_STACKS):
            used = self.sale_used(skip_first=False, expected=used)
            image = self.device.image
            if not self.is_in_sale() or used is None or used >= WEEKLY_SALE_CAP:
                break
            if OCR_SALE_INCOME.ocr_single_line(image) != 0 or not self.appear(SALE_MAX_MODE):
                logger.info('Guide sale needs an empty cart in 最大模式')
                break
            if not sorted_by_boost:
                sorted_by_boost = True
                if self.sale_sort_by_boost():
                    continue
            offers = sale_offers(OCR_SALE_STOCK.detect_and_ocr(image), WEEKLY_SALE_CAP - used, goods, keep)
            if offers:
                if not self.sale_one(offers[0], used):
                    break
                sold += 1
                total += offers[0].proceeds
                used += offers[0].proceeds
                if sold >= GUIDE_SALE_STACKS:
                    break
                self.device.screenshot()
                continue
            if view >= GUIDE_SALE_VIEWS:
                logger.info('No guide goods to sell in the stock list')
                break
            x = (SALE_STOCK.area[0] + SALE_STOCK.area[2]) // 2
            self.device.drag((x, 520), (x, 300), name='HOME_SALE_DRAG')
            self.wait_until_stable(SALE_STOCK)
            view += 1
        for _ in self.loop(skip_first=False, timeout=5):
            if self.ui_page_appear(page_home):
                break
            if self.handle_sale_report():
                continue
            self.appear_then_click(MENU_CLOSE, interval=2)
        logger.attr('GuideSale', f'{sold} stacks, {total} coins verified')
        return total
