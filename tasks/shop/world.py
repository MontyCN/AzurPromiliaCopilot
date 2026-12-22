"""
The NPC shops of the world that sell for 尤尼 (ALAS module/shop/shop_general.py, a shop reached by walking like
tasks/shop/special.py): 城镇商店 of 新芽山谷 and 弗利斯 (漫漫商店 on the big map), the 云游商店 of both (缇缇的惊喜收获,
two tabs: 百炼 and 杂物), 水果商店 of 夏露露村 (缇娜娜果摊), 伊冬书铺 in 弗利斯 (柳德米拉的伊冬特选).

Where they are is the game data: the objects of the scene tables (assets/map/<plane>/objects.json, the big map marker
of each) whose interaction opens the shop group (worldmap_<scene> interactOverrideParams 7#pageShop,<group>). The
云游 merchants do not wander: one object each, no AI, no appear condition, the same spot every day. Within 2 m the
interaction column lists the shop (城镇商店 / 云游商店 / 水果商店 / 伊冬书铺, world_interact 1000 / 1001 / 1002 / 1012).

The shop page is the one of 特殊兑换: a grid of three columns of cards (name, picture, 本日限购:n, price), the panel
of the card tapped at the side (name, quantity, 消耗 [尤尼] price, 全部购买), the 尤尼 balance at the top right; a
shop group of two shops shows a tab for each on the left.

What to buy and where: tasks/shop/world_plan.py.
"""
import math
from dataclasses import dataclass
from functools import cached_property

from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.shop.world.asset import WORLD_SHOP_CHECK, WORLD_SHOP_UNI
from module.base.button import ClickButton
from module.config.config_file import ConfigFile
from tasks.base.page import page_bag, page_main
from tasks.map.interact import WorldInteract
from tasks.map.keywords import (
    WorldInteraction_1000, WorldInteraction_1001, WorldInteraction_1002, WorldInteraction_1012)
from tasks.map.route.objects import load_objects
from tasks.map.world.world import World
from tasks.planner.stock import OCR_BAG_UNI
from tasks.shop.clerk import ShopClerk, plan_text
from tasks.shop.keywords import (
    Shop_1000, Shop_1110, Shop_1120, Shop_1211, Shop_1212, Shop_1221, Shop_1222, Shop_130200)
from tasks.shop.special import SPECIAL_GRID, SPECIAL_PANEL
from tasks.shop.ui import PriceBarOcr
from tasks.shop.world_plan import exp_caps, held_back, plan_shorts, plan_week_uni, world_plan


@dataclass(frozen=True, eq=False)
class ShopNpc:
    """A shop NPC of the world"""
    name: str
    plane: int
    # Object of the scene table
    object: int
    # The row of the interaction column that opens the shop
    interaction: object
    # The shops of its group in the order of the tabs
    shops: tuple

    @cached_property
    def position(self):
        """
        Returns:
            tuple[float, float]: World (x, z)
        """
        _, row = load_objects(self.plane).find(self.object)
        return row[0], row[1]

    def __str__(self):
        return self.name


# Object ids of the scene tables and their shop groups (interactOverrideParams 7#pageShop,<group>)
WORLD_NPCS = (
    # 漫漫商店, worldmap_100 800187, 7#pageShop,11010
    ShopNpc('SproutTown', 100000, 800187, WorldInteraction_1000, (Shop_1110,)),
    # 缇缇的惊喜收获, worldmap_100 200504, 7#pageShop,12010
    ShopNpc('SproutTraveller', 100000, 200504, WorldInteraction_1001, (Shop_1212, Shop_1211)),
    # 漫漫商店, worldmap_101 400384, 7#pageShop,11020
    ShopNpc('FrisTown', 101000, 400384, WorldInteraction_1000, (Shop_1120,)),
    # 柳德米拉的伊冬特选, worldmap_101 400132, 7#pageShop,13020
    ShopNpc('FrisBooks', 101000, 400132, WorldInteraction_1012, (Shop_130200,)),
    # 缇缇的惊喜收获, worldmap_101 400385, 7#pageShop,12020
    ShopNpc('FrisTraveller', 101000, 400385, WorldInteraction_1001, (Shop_1222, Shop_1221)),
    # 缇娜娜果摊, worldmap_200 400044, 7#pageShop,11011
    ShopNpc('VillageFruit', 200000, 400044, WorldInteraction_1002, (Shop_1000,)),
)
# The last metres to an NPC run straight at it from this far, from the side the character stands first, then turned
# by these degrees around the NPC
APPROACH = 3.5
APPROACH_TURNS = (0, 90, -90)
APPROACH_STOP = 1.6
# Seconds the row is looked for after each walk of the approach
APPROACH_WATCH = 2.5
# Walks up to an NPC whose shop did not open
OPEN_TRIES = 3
# The tabs of a shop group of two shops under the title, from the left: 百炼 and 杂货 of the 云游商店
WORLD_TABS = (
    ClickButton((226, 132, 290, 156), name='WORLD_TAB_1'),
    ClickButton((306, 132, 370, 156), name='WORLD_TAB_2'),
)
# 尤尼 owned at the top right, its icon is WORLD_SHOP_UNI; a large balance is shortened (98.6万)
OCR_WORLD_UNI = PriceBarOcr((1075, 22, 1185, 52), name='OCR_WORLD_UNI')


class WorldShopUI(ShopClerk, WorldInteract, World):
    @cached_property
    def world_shop_record(self):
        return ConfigFile(self.config, 'world_shop')

    def world_shop_row(self, npc):
        """
        Returns:
            ClickButton | None: The row of the shop in the interaction column. The name plate over the NPC says the
                shop too (伊冬书铺 over 柳德米拉, live: in the column's area, above the rows), the row is right of it
        """
        rows = self.interact_rows(npc.interaction)
        if not rows:
            return None
        return max(rows, key=lambda r: r.box[0]).button

    def world_shop_approach(self, npc):
        """
        Walk up to the NPC facing it: the row shows within 2 m and only while the character looks at the NPC
        (world_interact interactHeroAngle 0#225; live: standing 1 m beside 漫漫 with the back to her, no row).
        So the walk ends with a few metres straight at the NPC, from the side the character came from, then from
        two other sides.

        Returns:
            ClickButton | None: The row of the shop, None if it does not show

        Pages:
            in: Any
            out: page_main
        """
        logger.hr(f'World shop: to {npc}', level=2)
        # no shortcut on a row already in view: both towns show 城镇商店, both merchants 云游商店
        if not self.world_goto(npc.plane, npc.position, threshold=3.):
            logger.warning(f'World shop: {npc} was not reached')
            return None
        x, z = npc.position
        for turn in APPROACH_TURNS:
            self.device.screenshot()
            row = self.world_shop_row(npc)
            if row is not None:
                return row
            found = self.world_locate()
            here = found[1] if found is not None else (x, z + APPROACH)
            dx, dz = here[0] - x, here[1] - z
            length = math.hypot(dx, dz) or 1.
            angle = math.atan2(dz, dx) + math.radians(turn)
            start = (x + APPROACH * math.cos(angle), z + APPROACH * math.sin(angle))
            logger.info(f'World shop: approach {npc} from ({start[0]:.1f}, {start[1]:.1f}), {length:.1f} m away now')
            self.world_goto(npc.plane, start, threshold=1., allow_teleport=False)
            row = self.world_shop_watch(npc)
            if row is not None:
                return row
            # stop short of the NPC, still facing it: walking on passes it and turns away (live)
            self.world_goto(npc.plane, npc.position, threshold=APPROACH_STOP, allow_teleport=False)
            row = self.world_shop_watch(npc)
            if row is not None:
                return row
        self.device.screenshot()
        return self.world_shop_row(npc)

    def world_shop_watch(self, npc, seconds=APPROACH_WATCH):
        """
        The row of the shop for a few seconds after a walk: it may come a moment after the character stopped, or show
        only while she still turns (JP 12-19: 街のショップ listed on the way, gone on the one look after the stop)

        Returns:
            ClickButton | None:
        """
        for _ in self.loop(timeout=seconds):
            row = self.world_shop_row(npc)
            if row is not None:
                return row
        return None

    def world_shop_open(self, npc):
        """
        Returns:
            bool: If the shop of the NPC is open

        Pages:
            in: Any
            out: the shop page, or page_main if the NPC was not reached
        """
        for _ in range(OPEN_TRIES):
            row = self.world_shop_approach(npc)
            if row is None:
                break
            # at once, the row goes away if the character drifts on. The tap walks the character up to the NPC
            # first, the shop opens a few seconds after it (live: 4 s), the row is gone meanwhile
            self.device.click(row)
            self.interval_reset(row)
            gone = Timer(6, count=12).start()
            for _ in self.loop(timeout=15):
                if self.appear(WORLD_SHOP_CHECK):
                    self.shop_settle(SPECIAL_GRID)
                    return True
                if not self.is_in_main():
                    gone.reset()
                    self.ui_additional()
                    continue
                row = self.world_shop_row(npc)
                if row is not None:
                    gone.reset()
                    self.click_interval(row, interval=3)
                    continue
                if gone.reached():
                    # out of range again (live 弗利斯: the row went away after the tap, no shop), walk up again
                    logger.info(f'World shop: the row of {npc} went away, approach again')
                    break
        logger.warning(f'World shop: {npc} did not open its shop')
        return False

    def world_shop_tab(self, npc, shop):
        """
        Returns:
            bool: If the tab of `shop` is open

        Pages:
            in: page_world_shop of the NPC
            out: page_world_shop, the tab of `shop`
        """
        if len(npc.shops) < 2:
            return True
        # the two tabs sell different goods: the tab is open once the grid shows goods of its shop
        tab = WORLD_TABS[npc.shops.index(shop)]
        for _ in self.loop(timeout=10):
            self.shop_settle(SPECIAL_GRID)
            if self.shop_cards(SPECIAL_GRID, shop.goods, read_unique_price=False):
                return True
            self.click_interval(tab, interval=2)
        logger.warning(f'World shop: the tab of {shop.cn} did not open')
        return False

    def world_shop_close(self):
        """
        Pages:
            in: page_world_shop
            out: page_main
        """
        self.ui_goto(page_main)

    def world_shop_balance(self):
        """
        Returns:
            int: 尤尼 owned, -1 if the balance is not the one of 尤尼
        """
        return OCR_WORLD_UNI.ocr_single_line(self.device.image) if self.appear(WORLD_SHOP_UNI) else -1


class WorldShop(WorldShopUI):
    def world_shop_settings(self):
        """
        Returns:
            dict: plan_purchase() arguments of the day: filter, reserve, caps
        """
        from tasks.home.needs import needs_load
        from tasks.planner.farm import farm_days
        from tasks.planner.model import plan_load
        from tasks.planner.planner import plan_sources

        conf = self.config.WorldShop
        reserve = self.config.cross_get('Grow', 'Grow', 'UniReserve', 0) + conf.UniReserve
        plan = plan_load(self.config)
        level = 999
        if plan is not None:
            daily, weekly, stamina = plan_sources(self.config, plan.player_level)
            days = farm_days(daily, plan.needs, stamina_day=stamina, weekly=weekly)
            week = plan_week_uni(plan, days)
            logger.attr('PlanUniWeek', week)
            reserve += week
            level = plan.player_level or level
        exp, fruit = plan_shorts(plan)
        try:
            from tasks.kibo_planner.model import kibo_plan_hints
            fruit = max(fruit, int((kibo_plan_hints(self.config).get('farm_hints') or {}).get('fruit_deficit', 0)))
        except Exception as e:
            logger.warning(f'Kibo plan not read: {e}')
        caps, worth = exp_caps(exp, fruit)
        caps.update(needs_load(self.config, 'items'))
        logger.attr('WorldShopReserve', reserve)
        logger.attr('WorldShopNeeds', {f'{k[0]}:{k[1]}': v for k, v in caps.items() if v > 0})
        return dict(filter_text=conf.Filter, reserve=reserve, caps=caps, worth=worth, level=level)

    def world_shop_left(self):
        """
        Returns:
            dict: {'<goods id>': [left, time]} of the last visits
        """
        return self.world_shop_record.load().get('left', {})

    def world_shop_save(self, shop, cards, balance, now):
        """
        Keep what is left of the limits read on the cards and the balance.

        Args:
            shop (Shop):
            cards (dict[ShopGoods, ShopCard]): shop_scan() of the whole grid
            balance (int): -1 if not read
            now (float):
        """
        data = self.world_shop_record.load()
        left = data.get('left', {})
        for goods, card in cards.items():
            if card.left >= 0 and not card.locked:
                left[str(goods.id)] = [card.left, int(now)]
        for goods in shop.goods:
            # a permanent limit sold out leaves the grid (live: 特级星赐启辉礼盒 after both were bought)
            if goods not in cards and goods.period == 'permanent':
                left[str(goods.id)] = [0, int(now)]
        data['left'] = left
        if balance >= 0:
            data['uni'] = balance
            data['time'] = int(now)
        self.world_shop_record.save(data)

    def world_shop_visit(self, npc, plan, visited, settings):
        """
        Buy what the plan of the day gives to a shop, planned again from the cards and the balance on screen.

        Returns:
            tuple[list[tuple[ShopGoods, int]], bool]: Bought, and if every shop of the plan was reached and read

        Pages:
            in: Any
            out: page_main
        """
        import time
        if not self.world_shop_open(npc):
            return [], False
        visited.add(npc)
        done = True
        bought = []
        for shop in npc.shops:
            if not any(goods.shop == shop.id for goods, _ in plan.get(npc, [])):
                continue
            logger.hr(f'World shop: {shop.cn}', level=2)
            if not self.world_shop_tab(npc, shop):
                done = False
                continue
            balance = self.shop_balance(self.world_shop_balance)
            if balance < 0:
                logger.warning('World shop: the balance of 尤尼 is not read')
                done = False
                break
            reserve = settings['reserve'] + held_back(plan, visited)
            kwargs = dict(settings, reserve=reserve)
            got = self.shop_trade(SPECIAL_GRID, SPECIAL_PANEL, shop.goods, balance, steady=False,
                                  record=self.shop_codex, labour=self.shop_labour, **kwargs)
            bought += got
            after = self.shop_balance(self.world_shop_balance)
            logger.attr('Balance', f'{balance} -> {after}, spent {self.shop_spent}')
            cards = self.shop_scan(SPECIAL_GRID, shop.goods)
            self.world_shop_save(shop, cards, after, time.time())
        self.world_shop_close()
        return bought, done

    def world_shop_uni(self):
        """
        尤尼 owned now, on the bar of the bag. What the last visit or the Planner read is old: a balance too low then
        would plan nothing, visit no shop and never be read again.

        Returns:
            int: The last one known if the bag does not show it, 0 if there is none

        Pages:
            in: Any
            out: page_bag
        """
        self.ui_ensure(page_bag)
        uni = self.shop_balance(lambda: OCR_BAG_UNI.ocr_single_line(self.device.image) or -1)
        if uni >= 0:
            return uni
        from tasks.planner.model import plan_load
        data = self.world_shop_record.load()
        plan = plan_load(self.config)
        known = [(data.get('time', 0), data.get('uni', 0))]
        if plan is not None:
            # the Planner takes the reserve of Grow off
            stock = self.config.cross_get('Grow', 'Grow', 'UniReserve', 0)
            known.append((plan.time, plan.stock.get(('currency', 2), 0) + stock))
        uni = max(known)[1]
        logger.warning(f'World shop: 尤尼 not read in the bag, the last ones known are {uni}')
        return uni

    def world_shop_run(self):
        """
        Returns:
            tuple[list[tuple[ShopGoods, int]], list[ShopNpc]]: Bought in all shops, and the shops of the plan that were
                not reached or not read

        Pages:
            in: Any
            out: page_main
        """
        logger.hr('World shops', level=1)
        settings = self.world_shop_settings()
        balance = self.world_shop_uni()
        plan = world_plan(WORLD_NPCS, balance, self.world_shop_left(), self.config.servertime, **settings)
        for npc, goods in plan.items():
            logger.attr(f'WorldShopPlan {npc}', plan_text(goods))
        visited = set()
        bought = []
        missed = []
        self.shop_assumed = ()
        for npc in WORLD_NPCS:
            if npc in plan:
                got, done = self.world_shop_visit(npc, plan, visited, settings)
                bought += got
                if not done:
                    missed.append(npc)
        logger.attr('WorldShopBought', plan_text(bought, self.shop_assumed))
        self.ui_goto(page_main)
        return bought, missed

    @alasio_task('WorldShop')
    def run(self):
        if not getattr(self.device, 'shop_ready', True):
            logger.warning('The shop of this server is not supported yet: its prices are real money, nothing is bought')
            self.config.task_delay(server_update=True)
            return
        _, missed = self.world_shop_run()
        if missed:
            logger.warning(f'World shops not visited: {", ".join(npc.name for npc in missed)}')
            self.shop_retry('WorldShop')
            return
        self.config.task_delay(server_update=True)
