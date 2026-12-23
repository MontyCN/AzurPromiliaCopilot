"""
The exchanges of the 商城 (ALAS module/shop/shop_general.py, one class per shop of a tab):
资源交换 > 危机讨伐 for 钥晶片 and 资源交换 > 日渡尘影 for 晦影星沙, 星轨兑换 > 星辉重聚 for 回归的星轨 and
星轨兑换 > 星轨回归 for 游离的星轨. 星轨兑换 > 追忆观测 sells for 秘虹晶 and is never opened.

The page: the bottom bar of tabs (it scrolls, 资源交换 is the last one), a bar of sub tabs at the top, the balance
at the top right (星轨兑换 shows 回归的星轨, 游离的星轨 and 秘虹晶 side by side), and a grid of two rows of cards
that scrolls to the right. A card opens a dialog: name, its limit, quantity (MIN - n + MAX) and the button with the
price.
"""
import numpy as np

from alasio.base.image.imfile import crop
from alasio.logger import logger

from assets.freebies.asset import SHOP_DIALOG_CLOSE
from module.base.button import ClickButton
from module.ocr.ocr import Digit, Ocr
from module.ui.draggable_list import DragList
from module.ui.switch import Switch
from tasks.base.page import page_shop
from tasks.shop.clerk import ShopClerk, ShopDialog, spent
from tasks.shop.keywords import Shop_401, Shop_402, Shop_502, Shop_504
from tasks.shop.ui import CardGrid, PriceBarOcr, PriceOcr


def label_luma(image, box):
    """
    Returns:
        tuple[float, float, float]: Luma of the darkest 5 %, the median and the brightest 5 % of a label
    """
    area = crop(image, box, copy=False).astype(np.float32)
    luma = (0.299 * area[..., 0] + 0.587 * area[..., 1] + 0.114 * area[..., 2]).ravel()
    p5, p50, p95 = np.percentile(luma, [5, 50, 95])
    return float(p5), float(p50), float(p95)


class LabelSwitch(Switch):
    """
    Tabs told by the labels of their bar (SRC/ALAS Switch with is_selector, the state read by OCR instead of a
    template per state). Measured on the 商城: the selected bottom tab is drawn with dark text on its gold frame,
    the others light on the bar; the label of the selected sub tab is white (luma 221-228), the others grey
    (194-207) on whatever the page shows behind the bar.
    """

    def __init__(self, name, area, labels, dark=False, drag=None, aliases=None):
        """
        Args:
            name (str):
            area (tuple[int, int, int, int]): The bar
            labels (list[str]): The labels of the tabs, the states
            dark (bool): True if the selected label is darker than its background, False if it is the brightest
            drag (DragList): The bar itself, if it scrolls
            aliases (dict[str, tuple[str, ...]]): The label of a state in the other languages of the game
        """
        super().__init__(name, is_selector=True)
        self.ocr = Ocr(area, name=f'OCR_{name}')
        self.labels = list(labels)
        # Every text a tab can carry, and the state it stands for
        self.alias_state = {alias: state for state, names in (aliases or {}).items() for alias in names}
        self.dark = dark
        self.drag = drag
        for label in self.labels:
            self.state_list.append({'state': label, 'check_button': None, 'click_button': None})
        self._image = None
        self._read = {}

    def read(self, main):
        """
        Returns:
            dict[str, tuple[tuple, tuple]]: label -> (its box, label_luma()), the labels in view
        """
        image = main.device.image
        if image is not self._image:
            self._image = image
            self._read = {}
            results = self.ocr.detect_and_ocr(image)
            for result in results:
                label = self.ocr._match_result(result.ocr_text, self.labels + list(self.alias_state))
                if label is not None:
                    self._read.setdefault(self.alias_state.get(label, label),
                                          (result.box, label_luma(image, result.box)))
            # Cross-platform OCR resilience: a 1-char glyph drift on a 4-char tab (e.g. 星轨兑撞 for 星轨兑换)
            # still matches uniquely when >= len(label) - 1 characters appear in order.
            missing = [lb for lb in self.labels if lb not in self._read and len(lb) >= 4]
            if missing:
                for res in results:
                    txt = res.ocr_text.replace(' ', '')
                    for lb in missing:
                        if lb in self._read:
                            continue
                        if sum(1 for ch in lb if ch in txt) >= len(lb) - 1:
                            self._read[lb] = (res.box, label_luma(image, res.box))
        return self._read

    def get(self, main):
        labels = self.read(main)
        if self.dark:
            for label, (_, (p5, p50, p95)) in labels.items():
                if p50 > (p5 + p95) / 2:
                    return label
            return 'unknown'
        bright = sorted(((p95, label) for label, (_, (_, _, p95)) in labels.items()), reverse=True)
        if bright and bright[0][0] >= 212 and (len(bright) == 1 or bright[0][0] - bright[1][0] >= 8):
            return bright[0][1]
        return 'unknown'

    def click(self, state, main):
        labels = self.read(main)
        if state not in labels:
            return False
        main.device.click(ClickButton(labels[state][0], name=f'{self.name}_{state}'))
        return True

    def handle_swipe(self, state, main):
        if self.drag is None or state in self.read(main):
            return False
        # the tabs of the exchanges are at the end of the bar
        self.drag.drag(main, forward=True)
        return True


# Bottom tabs of the 商城; the bar scrolls, 资源交换 is its last tab (y2=699 stays above the y=700..719 UID bar)
MALL_TAB = LabelSwitch(
    'MallTab', area=(0, 660, 1280, 699), labels=('资源交换', '星轨兑换'), dark=True,
    aliases={'资源交换': ('資源交換',), '星轨兑换': ('星軌交換',)},
    drag=DragList('MALL_TAB_BAR', area=(150, 660, 1130, 699), direction='right'))
# Sub tabs along the top
MALL_SUB_TAB = LabelSwitch('MallSubTab', area=(430, 80, 1240, 116),
                           labels=(Shop_502.cn, Shop_504.cn, Shop_401.cn, Shop_402.cn),
                           aliases={shop.cn: (shop.jp,) for shop in (Shop_502, Shop_504, Shop_401, Shop_402)
                                    if shop.jp})
# Shop -> its bottom tab
MALL_SHOP_TAB = {Shop_502: '资源交换', Shop_504: '资源交换', Shop_401: '星轨兑换', Shop_402: '星轨兑换'}
# Two rows of cards scrolling to the right; a drag starts between the rows
MALL_GRID = CardGrid(
    'MALL_GRID', area=(430, 140, 1232, 625),
    drag=DragList('MALL_GRID', area=(430, 140, 1232, 625), direction='right', drag_vector=(0.5, 0.65),
                  drag_area=(450, 378, 1210, 388)), dark_names=True)
# The dialog of a card: name, countdown, 本期限购, MIN - n + MAX, [icon] price | 兑换 (ShopClerk.shop_dialog_price)
MALL_DIALOG = ShopDialog(
    name='MALL_DIALOG',
    check=SHOP_DIALOG_CLOSE,
    title=Ocr((265, 195, 700, 240), name='OCR_MALL_DIALOG_TITLE'),
    quantity=Digit((716, 418, 956, 442), name='OCR_MALL_DIALOG_QUANTITY'),
    plus=ClickButton((962, 416, 1004, 444), name='MALL_DIALOG_PLUS'),
    minus=ClickButton((666, 416, 708, 444), name='MALL_DIALOG_MINUS'),
    price=PriceOcr((705, 458, 808, 494), name='OCR_MALL_DIALOG_PRICE'),
    confirm=ClickButton((690, 458, 980, 494), name='MALL_DIALOG_CONFIRM'),
    close=SHOP_DIALOG_CLOSE,
)
# Balance of the currency of each shop at the top right
MALL_BALANCE = {
    Shop_502: PriceBarOcr((1000, 26, 1100, 50), name='OCR_MALL_KEY_SHARD'),
    Shop_504: PriceBarOcr((1000, 26, 1100, 50), name='OCR_MALL_DUSK_SAND'),
    Shop_401: PriceBarOcr((660, 26, 760, 50), name='OCR_MALL_TRACK_RETURN'),
    Shop_402: PriceBarOcr((820, 26, 925, 50), name='OCR_MALL_TRACK_FREE'),
}


class MallShop(ShopClerk):
    def mall_goto(self, shop):
        """
        Args:
            shop (Shop): Shop_502, Shop_504, Shop_401 or Shop_402

        Pages:
            in: Any
            out: page_shop, the tab of the shop
        """
        self.ui_ensure(page_shop)
        MALL_TAB.set(MALL_SHOP_TAB[shop], main=self)
        MALL_SUB_TAB.set(shop.cn, main=self)
        self.shop_settle(MALL_GRID)

    def mall_balance(self, shop):
        """
        Returns:
            int: The currency of the shop owned, -1 if not read
        """
        return MALL_BALANCE[shop].ocr_single_line(self.device.image)

    def mall_trade(self, shop, conf):
        """
        Buy what the plan asks for in one shop of the 商城.

        Args:
            shop (Shop):
            conf: The config group of the shop, Filter

        Returns:
            list[tuple[ShopGoods, int]]: Bought

        Pages:
            in: Any
            out: page_shop
        """
        logger.hr(f'Shop {shop.cn}', level=2)
        self.mall_goto(shop)
        balance = self.shop_balance(lambda: self.mall_balance(shop))
        if balance < 0:
            logger.warning(f'{shop.cn}: balance not read, buy nothing')
            return []
        bought = self.shop_trade(MALL_GRID, MALL_DIALOG, shop.goods, balance, filter_text=conf.Filter,
                                 record=self.shop_codex, labour=self.shop_labour)
        if bought:
            after = self.shop_balance(lambda: self.mall_balance(shop))
            logger.attr('Balance', f'{balance} -> {after}, spent {spent(bought)}')
            if after >= 0 and balance - after != spent(bought):
                logger.warning(f'{shop.cn}: the balance went down by {balance - after}, not {spent(bought)}')
        return bought
