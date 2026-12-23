"""
特殊兑换, the shop of the 村长 of 夏露露村 (shop 130100), for 精致的贝壳: 星赐 boxes, kibo 回响, equipment, 灵粹,
kibo eggs of four species and lore books.

The shop has no menu entry. The 村长 stands on the porch of his house (村长的好东西 on the big map), a part of the
navigation mesh of its own: the walk goes to the path in front of the porch first, then straight onto it. Within
2 m the interaction column right of the character lists 特殊兑换 and 村长 (talk); 特殊兑换 opens the shop: the
精致的贝壳 balance at the top right, a grid of three columns of cards (name, picture, 本周限购:n, price) and a
panel at the side for the card tapped (name, quantity, 消耗 [shell] price, 全部购买).

精致的贝壳 come from exploring 夏露露村, a finite stock: the plan (tasks/shop/planner.py) buys by value class alone,
gacha tickets would come first, then 星赐 boxes, equipment, 回响, 灵粹, eggs (codex-missing species, then labour)
last; never below SpecialExchange.ShellReserve.
"""
from alasio.base.scheduler.task_entry import alasio_task
from alasio.logger import logger

from assets.codex.shop.asset import SHOP_BUY, SHOP_SHELL
from module.base.button import ClickButton
from module.ocr.ocr import Digit, Ocr
from module.ui.draggable_list import DragList
from tasks.base.page import page_codex_shop, page_main
from tasks.map.interact import WorldInteract
from tasks.map.keywords import WorldInteraction_1011
from tasks.map.world.world import World
from tasks.shop.clerk import ShopClerk, ShopDialog
from tasks.shop.keywords import Shop_130100
from tasks.shop.planner import goods_class
from tasks.shop.ui import PanelGrid, PriceBarOcr

# 村长的好东西 on the map of 夏露露村 (world_markers 2005002): the 村长, object 400026 of worldmap_200, whose
# interaction 1011 特殊兑换 (range 2 m) opens shop 130100. He stands at (11.25, -77.15) on the porch of his house
SHOP_PLANE = 200000
# The path in front of the porch, north of it; then onto the porch, 0.85 m north of him (live 2026-12-03:
# arrived 0.8 m away; walking at him from the field stops 3.9 m short, under the house)
SHOP_APPROACH = (11.25, -71.0)
SHOP_POSITION = (11.25, -76.3)
# Three columns of cards 150 px apart. A drag starts between two columns: one that starts on a card does not move
# the grid, a swipe flings it (live)
SPECIAL_GRID = PanelGrid(
    'SPECIAL_GRID', area=(60, 170, 530, 610),
    drag=DragList('SPECIAL_GRID', area=(60, 170, 530, 610), direction='down', drag_vector=(0.5, 0.55),
                  drag_area=(362, 300, 374, 560)))
# The panel of the selected card
SPECIAL_PANEL = ShopDialog(
    name='SPECIAL_PANEL',
    check=SHOP_BUY,
    title=Ocr((795, 432, 1010, 464), name='OCR_SPECIAL_PANEL_NAME'),
    quantity=Digit((990, 570, 1055, 598), name='OCR_SPECIAL_PANEL_QUANTITY'),
    plus=ClickButton((1116, 568, 1158, 602), name='SPECIAL_PANEL_PLUS'),
    minus=ClickButton((886, 568, 930, 602), name='SPECIAL_PANEL_MINUS'),
    price=PriceBarOcr((712, 646, 790, 674), name='OCR_SPECIAL_PANEL_COST'),
    confirm=SHOP_BUY,
)
# Balance of 精致的贝壳 at the top right, the icon is SHOP_SHELL
OCR_SHELLS = Digit((1090, 22, 1185, 52), name='OCR_SHELLS')


class SpecialExchangeUI(ShopClerk, WorldInteract, World):
    def special_walk(self):
        """
        Returns:
            bool: If arrived next to the 村长

        Pages:
            in: Any
            out: page_main
        """
        logger.hr('Special exchange: to the village chief', level=2)
        if not self.world_goto(SHOP_PLANE, SHOP_APPROACH, threshold=1.5):
            logger.warning('Special exchange: the path in front of the porch was not reached')
        return self.world_goto(SHOP_PLANE, SHOP_POSITION, threshold=1.0)

    def special_open(self):
        """
        Returns:
            bool: If the shop is open

        Pages:
            in: Any
            out: page_codex_shop, or page_main if the 村长 was not reached
        """
        if self.ui_get_current_page() == page_codex_shop:
            return True
        self.ui_goto(page_main)
        if self.interact_row(WorldInteraction_1011) is None and not self.special_walk():
            logger.warning('Special exchange: the village chief was not reached')
            return False
        for _ in self.loop(timeout=15):
            if self.ui_page_appear(page_codex_shop):
                return True
            if not self.is_in_main():
                self.ui_additional()
                continue
            row = self.interact_row(WorldInteraction_1011)
            if row is not None:
                self.click_interval(row, interval=3)
        logger.warning('Special exchange: no 特殊兑换 row next to the village chief')
        return False

    def special_shells(self):
        """
        Returns:
            int: 精致的贝壳 owned, -1 if the balance is not the one of 精致的贝壳
        """
        return OCR_SHELLS.ocr_single_line(self.device.image) if self.appear(SHOP_SHELL) else -1

    def special_trade(self):
        """
        Buy what the plan asks for.

        Returns:
            int: Goods bought, -1 if the shop was not reached, its balance not read or a purchase is not told

        Pages:
            in: Any
            out: page_main
        """
        logger.hr('Special exchange', level=1)
        if not self.special_open():
            return -1
        conf = self.config.SpecialExchange
        shells = self.shop_balance(self.special_shells)
        if shells < 0:
            logger.warning('Special exchange: the balance of 精致的贝壳 is not read')
        bought = []
        if shells >= 0:
            bought = self.shop_trade(SPECIAL_GRID, SPECIAL_PANEL, Shop_130100.goods, shells, filter_text=conf.Filter,
                                     steady=False, reserve=conf.ShellReserve, record=self.shop_codex,
                                     labour=self.shop_labour)
            after = self.shop_balance(self.special_shells)
            logger.attr('Balance', f'{shells} -> {after}, spent {self.shop_spent}')
            eggs = sum(n for goods, n in bought if goods_class(goods) == 'eggs')
            with self.config.batch_set():
                if after >= 0:
                    self.config.KiboShell.set(after)
                self.config.KiboEggWeek.update()
                if eggs:
                    self.config.KiboEggWeek.add(eggs)
        self.ui_goto(page_main)
        # a purchase not told keeps its note: look it up again today, not next Monday when the note is over
        return sum(n for _, n in bought) if shells >= 0 and not self.shop_untold else -1


class SpecialExchange(SpecialExchangeUI):
    @alasio_task('SpecialExchange')
    def run(self):
        if not getattr(self.device, 'shop_ready', True):
            logger.warning('The shop of this server is not supported yet: its prices are real money, nothing is bought')
            self.config.task_delay(server_update='weekday1-04:00')
            return
        if self.special_trade() < 0:
            # one failure must not cost the eggs of a week
            self.shop_retry('SpecialExchange')
            return
        self.config.task_delay(server_update='weekday1-04:00')
