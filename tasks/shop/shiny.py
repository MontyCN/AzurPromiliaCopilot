"""
闪亮奇珍, the shop of the home hub that sells for 闪亮的硬币 (ALAS module/shop/shop_general.py): one list of five
sections, 角色养成, 星结卡, 奇波养成, 珍品道具 and 礼物 (shops 200022-200026), the tabs on the left jump to them.
Six cards a row; the price bar shows the price and the struck-through price before the discount, the balance at the
top right is shortened (38.9万). A sold-out card says 已售罄 and moves to the end of its section.

The coins come in every day from the home orders and the homestead spends them too (seeds, the 家园扩建许可), so
the shop spends at most ShopShiny.WeeklySpend a week (50000) on goods other than gacha tickets and keeps
ShopShiny.CoinReserve; the 纯粹忆痕 of 角色养成 (3000, 3000 and 30000) are bought as soon as they are unlocked.
"""
from alasio.logger import logger

from assets.freebies.asset import SHOP_DIALOG_CLOSE
from assets.home.scene.asset import RARE_BUY
from module.base.button import ClickButton
from module.base.lang import game_lang
from module.ocr.ocr import Digit, Ocr
from module.ui.draggable_list import DragList
from tasks.base.account import player_level_today
from tasks.base.page import page_home_rare_shop
from tasks.home.base import home_coin_guide, known_player_level
from tasks.shop.clerk import ShopClerk, ShopDialog, spent
from tasks.shop.keywords import Shop_200022, Shop_200023, Shop_200024, Shop_200025, Shop_200026
from tasks.shop.memory import SoldOut
from tasks.shop.planner import GACHA, goods_class
from tasks.shop.ui import CardGrid, PriceBarOcr, PriceOcr

# The sections of the list from the top
SHINY_SHOPS = (Shop_200022, Shop_200023, Shop_200024, Shop_200026, Shop_200025)
# The first tab on the left, 角色养成: the list from its top
SHINY_TAB_TOP = ClickButton((80, 150, 146, 220), name='SHINY_TAB_TOP')
# Above the grid, where the header 角色养成 is only while the list is at its top
OCR_SHINY_TOP = Ocr((234, 84, 420, 116), name='OCR_SHINY_TOP')
# Six columns of cards; a drag starts in the gap between the first two columns
SHINY_GRID = CardGrid(
    'SHINY_GRID', area=(195, 120, 1215, 690),
    drag=DragList('SHINY_GRID', area=(195, 120, 1215, 690), direction='down', drag_vector=(0.45, 0.55),
                  drag_area=(358, 160, 371, 650)),
    countdown=False)
# The dialog of a card: [coin] price, the struck-through price before the discount, | 购买 (ShopClerk.shop_dialog_price)
SHINY_DIALOG = ShopDialog(
    name='SHINY_DIALOG',
    check=SHOP_DIALOG_CLOSE,
    title=Ocr((265, 195, 700, 240), name='OCR_SHINY_DIALOG_TITLE'),
    quantity=Digit((646, 412, 700, 436), name='OCR_SHINY_DIALOG_QUANTITY'),
    plus=ClickButton((974, 408, 1020, 440), name='SHINY_DIALOG_PLUS'),
    minus=ClickButton((714, 408, 758, 440), name='SHINY_DIALOG_MINUS'),
    price=PriceOcr((705, 458, 808, 494), name='OCR_SHINY_DIALOG_PRICE'),
    confirm=RARE_BUY,
    close=SHOP_DIALOG_CLOSE,
)
SHINY_BALANCE = PriceBarOcr((1085, 26, 1182, 50), name='OCR_SHINY_COINS')


def guide_shiny_goods():
    """
    What the coin guide buys: the gacha tickets, the weekly growth goods and 星语果, and the permanent tiers of those
    items that cost less than the weekly tier it pays for anyway (清莹的星脉结晶*10 for 100 and 300 against 1000, 3000).
    """
    growth = [goods for shop in SHINY_SHOPS for goods in shop.goods
              if goods.shop == Shop_200022.id or goods.shop == Shop_200024.id and '星语果' in goods.cn]
    weekly = {}
    for goods in growth:
        if goods.period == 'weekly':
            weekly[goods.item[:2]] = max(goods.price, weekly.get(goods.item[:2], 0))
    return [goods for shop in SHINY_SHOPS for goods in shop.goods
            if goods_class(goods) == GACHA or goods in growth and (
                goods.period == 'weekly'
                or goods.period == 'permanent' and goods.price < weekly.get(goods.item[:2], 0))]


class ShinyMemory(SoldOut):
    code = ('tasks/shop/shiny.py',)
    templates = ('assets/home/scene/RARE_SHOP_CHECK', 'assets/home/scene/RARE_BUY', 'assets/freebies/SHOP_DIALOG_CLOSE')


class ShinyShop(ShopClerk):
    # If the header of the first section was above the first view of the last scan
    shiny_top = False

    def shop_scan_start(self, grid):
        if grid is SHINY_GRID:
            # Four characters are the whole one in CN and enough of キャラクター育成, which may not fit in the area
            header = getattr(SHINY_SHOPS[0], game_lang())[:4]
            self.shiny_top = OCR_SHINY_TOP.ocr_single_line(self.device.image).replace(' ', '').startswith(header)

    def shop_scan_whole(self, grid):
        """
        A goods that is not in the list looks like one the scan went past: a drag that went too far (live 12-18: a view
        without one goods of the view before), one more on top of a picture that came late, an end that was none.
        """
        if grid is not SHINY_GRID:
            return super().shop_scan_whole(grid)
        views = self._shop_scan_views
        level = known_player_level(self.config, default=0)
        # Goods with a weekly limit never leave the list, so the last section is complete with all of them
        last = {g.cn for g in SHINY_SHOPS[-1].goods if g.period != 'permanent' and g.player_level <= level}
        read = [{goods.cn for goods in view} for view in views]
        doubt = [text for text, bad in (
            ('it did not start at the top', not self.shiny_top),
            (f'{self._shop_scan_gaps} views may not go on where the one before ended', self._shop_scan_gaps),
            ('its end was not seen', not last or not last <= set().union(*read))) if bad]
        logger.attr('ShinyWhole', '; '.join(doubt) or 'yes')
        return not doubt

    def shop_reserve(self):
        """
        What other tasks (gifts, totems) leave to 闪亮奇珍. Its settings and its counter are groups of the task Shop.

        Returns:
            int: Coins 闪亮奇珍 keeps for itself: its reserve and what is left of its weekly budget
        """
        reserve = self.config.cross_get('Shop', 'ShopShiny', 'CoinReserve', default=20000)
        weekly = self.config.cross_get('Shop', 'ShopShiny', 'WeeklySpend', default=50000)
        spent_week = self.config.cross_get('Shop', 'ShopShinySpent', 'Value', default=0)
        # Shop resets its counter when it runs, Home comes before it on Monday: last week's spending is over
        time = self.config.cross_get('Shop', 'ShopShinySpent', 'Time', default=None)
        if time is not None and time < self.config.servertime.get_last_update('weekday1-04:00'):
            spent_week = 0
        return int(reserve) + max(int(weekly) - int(spent_week), 0)

    def shiny_goto(self):
        """
        Pages:
            in: Any
            out: page_home_rare_shop, the list at its top
        """
        self.ui_ensure(page_home_rare_shop)
        self.device.click(SHINY_TAB_TOP)
        self.shop_settle(SHINY_GRID)

    def shiny_trade(self, conf):
        """
        Buy what the plan asks for in 闪亮奇珍.

        Args:
            conf: ShopShiny, Filter and WeeklySpend

        Returns:
            list[tuple[ShopGoods, int]]: Bought

        Pages:
            in: Any
            out: page_home_rare_shop
        """
        logger.hr('Shop 闪亮奇珍', level=2)
        self.shiny_goto()
        balance = self.shop_balance(lambda: SHINY_BALANCE.ocr_single_line(self.device.image))
        if balance < 0:
            logger.warning('闪亮奇珍: balance not read, buy nothing')
            return []
        week = self.config.ShopShinySpent
        week.update()
        budget = max(conf.WeeklySpend - week.Value, 0)
        reserve = conf.CoinReserve
        logger.attr('ShinyBudget', f'{budget} of {conf.WeeklySpend} this week, keep {reserve}')
        guide = home_coin_guide(self.config)

        def book(goods, count):
            if goods_class(goods) != GACHA:
                week.add(goods.price * count)

        # the cards are told apart among every goods of the page, the guide only narrows what is bought
        candidates = [g for shop in SHINY_SHOPS for g in shop.goods]
        settings = (conf.Filter, conf.WeeklySpend, reserve, guide)
        memory = ShinyMemory(self.config, 'shiny', settings, level=known_player_level(self.config, default=0),
                             today=player_level_today(self.config))
        sold = memory.goods()
        logger.attr('ShinySoldOut', ', '.join(f'{g.cn}({g.id})' for g in sold) or 'not known, read everything')
        schedule = ('gacha', 'stamina', 'runes', 'materials', 'exp') if guide else conf.Filter
        bought = self.shop_trade(SHINY_GRID, SHINY_DIALOG, candidates, balance, filter_text=schedule,
                                 buyable=guide_shiny_goods() if guide else None,
                                 # to the end of the list for goods it does not find, only that proves they are gone
                                 sections=None, reserve=reserve, budget=budget,
                                 record=self.shop_codex, labour=self.shop_labour, expensive=guide, book=book,
                                 counter='shiny', sold=sold)
        if self.shop_read is not None:
            memory.learn(self.shop_read, self.shop_unseen if self.shop_whole else [])
        capped = spent([(g, n) for g, n in bought if goods_class(g) != GACHA])
        if bought:
            after = self.shop_balance(lambda: SHINY_BALANCE.ocr_single_line(self.device.image))
            logger.attr('Balance', f'{balance} -> {after}, spent {self.shop_spent}, {capped} of the week')
        return bought
