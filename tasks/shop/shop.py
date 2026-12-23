"""
Shop: the exchanges of the 商城 and 闪亮奇珍, every day after the reset (ALAS module/shop/shop_reward.py
RewardShop.run_frequent): 资源交换 (危机讨伐, 日渡尘影), 星轨兑换 (星辉重聚, 星轨回归), 闪亮奇珍,
and the shop of a running event (tasks/event/shop.py). What each buys is
tasks/shop/planner.py: gacha tickets first, then the goods with a limit by value class, eggs last; never 秘虹晶.
特殊兑换 is a task of its own, the 村长 is in the world (tasks/shop/special.py).
"""
from alasio.base.scheduler.task_entry import alasio_task
from alasio.logger import logger

from tasks.base.page import page_main
from tasks.event.shop import EventShop
from tasks.shop.clerk import plan_text
from tasks.shop.keywords import Shop_401, Shop_402, Shop_502, Shop_504
from tasks.shop.mall import MallShop
from tasks.shop.planner import GACHA, goods_class
from tasks.shop.shiny import ShinyShop


class Shop(MallShop, ShinyShop, EventShop):
    def shop_run(self):
        """
        Returns:
            list[tuple[ShopGoods, int]]: Bought in all shops

        Pages:
            in: Any
            out: page_main
        """
        conf = self.config
        bought = []
        self.shop_assumed = ()
        if conf.ShopCrisis.Enable:
            bought += self.mall_trade(Shop_502, conf.ShopCrisis)
        if conf.ShopDusk.Enable:
            bought += self.mall_trade(Shop_504, conf.ShopDusk)
        if conf.ShopStarTrack.Enable:
            bought += self.mall_trade(Shop_401, conf.ShopStarTrack)
            bought += self.mall_trade(Shop_402, conf.ShopStarTrack)
        if conf.ShopShiny.Enable:
            bought += self.shiny_trade(conf.ShopShiny)
        if conf.ShopEvent.Enable:
            bought += self.event_shop_trade(conf.ShopEvent)
        logger.attr('ShopBoughtAll', plan_text(bought, self.shop_assumed))
        tickets = sum(n for goods, n in bought if goods_class(goods) == GACHA)
        with self.config.batch_set():
            conf.ShopTickets.update()
            if tickets:
                conf.ShopTickets.add(tickets)
        self.ui_goto(page_main)
        return bought

    @alasio_task('Shop')
    def run(self):
        if not getattr(self.device, 'shop_ready', True):
            logger.warning('The shop of this server is not supported yet: its prices are real money, nothing is bought')
            self.config.task_delay(server_update=True)
            return
        self.shop_run()
        self.config.task_delay(server_update=True)
