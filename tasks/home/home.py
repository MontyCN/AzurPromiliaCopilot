from collections import Counter
from datetime import timedelta

from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import getnow
from alasio.logger import logger

from module.base.server_day import server_day
from tasks.base.page import page_home, page_home_cook, page_home_produce
from tasks.daily.calls import quests_call
from tasks.home.base import home_arg, home_coin_guide, home_hours
from tasks.home.collect import HomeCollect
from tasks.home.construct import HomeConstruct
from tasks.home.cook import HomeCook
from tasks.home.farm import HomeFarm
from tasks.home.feed import HomeFeed
from tasks.home.forge import HomeForge
from tasks.home.fruit_tree import HomeFruitTree
from tasks.home.hatch import HomeHatch
from tasks.home.labour import HomeLabour
from tasks.home.loop.notes import HomeLoopNotes
from tasks.home.mill import HomeMill
from tasks.home.order import HomeOrder
from tasks.home.produce import HomeProduce
from tasks.home.ranch import HomeRanch
from tasks.home.sale import HomeSale
from tasks.home.scene import HomeExpand
from tasks.home.tech import HomeTech
from tasks.home.totem import HomeTotem

# With an empty table the first batch is collected early, at most this many times in the pace of the Home task
HUNGRY_RUNS = 4
# Hours of food left on the table when the next batch is fetched: the device may be busy with other tasks for a while
FOOD_MARGIN = 2
# A batch ends a little later than its timer
CHORE_MARGIN = timedelta(minutes=2)


def chore_wait(finish, hours):
    """
    Seconds until the next run of a chore: when half of its working rows are done, not before half of the pace of the
    Home task (a run is 3-5 min of the device and the batches of the trickling materials are small: 12-22 HomeProduce
    came back after the first row of a few seconds, 13 runs in 3 h, the daily quests waited), not after the pace
    unless every row works longer.

    Args:
        finish (list[int]): Seconds until each working row is done
        hours (float): Home.RunInterval

    Returns:
        int:
    """
    pace = int(hours * 3600)
    if not finish:
        return pace
    rows = sorted(finish)
    half = rows[(len(rows) - 1) // 2]
    return min(max(half, pace // 2), max(pace, rows[0]))


def chore_delay(config, finish, *, food_hours=None):
    """
    Delay a chore to when half of its batches are done, see chore_wait(); if none works, to the pace of the Home task
    (Home.RunInterval).

    Args:
        config (Config):
        finish (list[int]): Seconds until each working row is done
        food_hours (float | None): Hours until the feeding table is empty: the first batch is collected FOOD_MARGIN
            before, but not after every batch of a minute or two, a cook without materials never fills the table
    """
    hours = home_hours(config)
    wait = chore_wait(finish, hours)
    if food_hours is not None and finish:
        wait = min(wait, max(min(finish), int(hours * 3600) // HUNGRY_RUNS, int((food_hours - FOOD_MARGIN) * 3600)))
    target = getnow() + timedelta(seconds=wait) + CHORE_MARGIN
    logger.info(f'Next run: {target.astimezone()} ({len(finish)} rows working)')
    config.task_delay(target=target, server_update=True)


class Home(HomeLoopNotes, HomeCollect, HomeExpand, HomeFarm, HomeFeed, HomeLabour, HomeRanch, HomeForge, HomeConstruct,
           HomeOrder, HomeTech, HomeTotem, HomeSale, HomeFruitTree):
    @alasio_task('Home')
    def run(self):
        """
        One trip to the homestead hub: collect, feed, labour, ranch, buildings, farm, 心得 and totems, forge, orders,
        then what walks about: buildings and fields put down, totems, fruit trees.
        The cooking pot, the hatchery and the production for the orders are tasks of their own (HomeCook, HomeHatch,
        HomeProduce), each back when its batches are done.
        """
        # feeding, forging and orders count for daily / weekly quests
        quest = False
        self.loop_begin()
        self.home_needs = Counter()
        if self.config.HomeCollect.Enable:
            self.collect_all()
        self.ui_ensure(page_home)
        self.home_state()
        # the food first: an empty table stops the work
        if self.config.HomeFeed.Enable:
            fed = self.feed() > 0
            quest |= fed
            if fed or self.table_low():
                # the stock of food went down or is gone, the pot cooks what the next feeds need
                self.config.task_call('HomeCook', force_call=False)
        # free places at once, a full pool once a day for better kibo
        if self.config.HomeLabour.Enable and (self.hub_chips.get('workers', 0) > 0 or self.labour_upgrade_due()):
            self.labour()
        elif self.config.HomeLabour.Enable and self.labour_watch_due():
            self.labour_watch()
        if self.config.HomeRanch.Enable:
            self.ranch()
        if self.config.HomeBuild.Enable:
            # takes what the buildings made
            self.construct()
        if self.config.HomeFarm.Enable:
            self.farm()
        # once a game day: the 心得点 of new levels, the totems still on sale
        today = server_day()
        if self.config.HomeTech.Enable and self.config.HomeTech.Day != today:
            self.tech()
            self.config.HomeTech.Day = today
        if self.config.HomeTotem.Buy and self.config.HomeTotem.Day != today:
            self.totem_buy()
        if self.config.HomeForge.Enable:
            quest |= self.forge() > 0
        if self.config.HomeOrder.Enable and self.config.HomeOrder.MaxSubmit > 0 and self.order_submit_all() > 0:
            quest = True
            # new orders on the board, production makes what they miss
            self.config.task_call('HomeProduce', force_call=False)
        # the products the forge and the buildings to craft lack are made by HomeProduce
        make = dict(self.forge_short or {})
        for ref, amount in self.construct_make.items():
            make[ref] = make.get(ref, 0) + amount
        reserve = dict(self.forge_reserve or {})
        for ref, amount in self.construct_reserve.items():
            reserve[ref] = reserve.get(ref, 0) + amount
        self.home_needs_save('home', make=make, reserve=reserve)
        guide_sale = home_coin_guide(self.config) and self.config.Home.SellBoosted
        if guide_sale or self.config.Home.SellSurplus:
            self.sell_guide_goods(guide=guide_sale, surplus=self.config.Home.SellSurplus)
        if quest:
            quests_call(self.config)
        # last what walks about the homestead for minutes (12-23: a search for ground kept the table without food).
        # 家园扩建 opens new ground, then the buildings and the fields go on it, the totems found and raised
        if self.config.HomeBuild.Enable:
            self.expand()
            self.build()
            if self.config.HomeTotem.Day != today:
                self.totem_scene()
        self.config.HomeTotem.Day = today
        if self.config.HomeFruitTree.Enable:
            # the one-time tree seeds of 栗栗花小铺, planted on 良田
            self.fruit_trees()
        self.loop_end('Home')
        minutes = self.config.Home.RunInterval * 60
        logger.info(f'Home done, next run in {minutes} min or after the server update')
        self.config.task_delay(minute=minutes, server_update=True)


class HomeCookTask(HomeLoopNotes, HomeCook):
    @alasio_task('HomeCook')
    def run(self):
        """
        Take the cooked food, cook what two feeds of the table need, put the food on the table if it holds less than
        one; back when the batch is done or the table needs it.
        """
        self.loop_begin()
        self.ui_ensure(page_home)
        self.home_state()
        if home_coin_guide(self.config):
            started, finish = self.cook_guide()
        else:
            started = self.cook()
            self.device.screenshot()
            in_cook = self.ui_page_appear(page_home_cook) or self.ui_page_appear(page_home_produce)
            finish = self.panel_finish_times() if in_cook else []
        # the food just taken goes to an empty table now, Home may be hours away (live 12-23: 74 biscuits lay in the bag
        # from 11:07 to 13:52, the table at 0)
        feeding = home_arg(self.config, 'HomeFeed', 'Enable', True)
        fed = self.feed() if feeding and self.table_low() else 0
        if started > 0 or fed > 0:
            # a cooking and a feeding count for the daily quests
            quests_call(self.config)
        self.loop_end('HomeCook')
        chore_delay(self.config, finish, food_hours=self.table_hours() if feeding else None)


class HomeMillTask(HomeLoopNotes, HomeMill):
    @alasio_task('HomeMill')
    def run(self):
        """
        Take the flours, grind the crops into the flours the stock and the pot lack; back when the queue is done while
        the targets need more rows, else at the pace of Home (the farm brings the next crops).
        """
        self.loop_begin()
        self.ui_ensure(page_home)
        self.home_state()
        finish = self.mill()
        if self.mill_started:
            # a production counts for the daily quests
            quests_call(self.config)
        self.loop_end('HomeMill')
        idle = timedelta(hours=home_hours(self.config))
        if finish and self.mill_more:
            target = getnow() + timedelta(seconds=max(finish)) + CHORE_MARGIN
        else:
            target = getnow() + max(timedelta(seconds=max(finish or [0])) + CHORE_MARGIN, idle)
        logger.info(f'Next mill run: {target.astimezone()}')
        self.config.task_delay(target=target, server_update=True)


class HomeHatchTask(HomeLoopNotes, HomeHatch):
    @alasio_task('HomeHatch')
    def run(self):
        """
        Take the kibo of the hatcheries and start new eggs.
        """
        self.loop_begin()
        self.hatch()
        if self.config.cross_get('HomeProduce', 'HomeProduce', 'CraftCards', default=True):
            from tasks.home.cards import needs_card_crafting
            from tasks.kibo.stock import CardStockRecord
            stock = CardStockRecord.for_config(self.config)
            if self.hatch_cards_out or needs_card_crafting(self.config, stock_record=stock):
                self.config.task_call('HomeProduce', force_call=False)
        self.loop_end('HomeHatch')
        chore_delay(self.config, [])


class HomeProduceTask(HomeLoopNotes, HomeProduce):
    @alasio_task('HomeProduce')
    def run(self):
        """
        Submit the orders the last batches completed, make in the production buildings what the soonest orders of the
        board and the forge miss; back when the first batch is done, the next run takes it and makes the next step of
        the chain.
        """
        self.loop_begin()
        self.home_needs = Counter()
        # the goods the last batches made complete orders: submit them before the board is read
        submitted = 0
        if self.config.cross_get('Home', 'HomeOrder', 'Enable', default=True):
            submitted = self.order_submit_all(read=True)
        finish = self.produce()
        self.home_needs_save('orders')
        if self.produce_made or submitted:
            # a production counts for the daily quests
            quests_call(self.config)
        self.loop_end('HomeProduce')
        chore_delay(self.config, finish)
