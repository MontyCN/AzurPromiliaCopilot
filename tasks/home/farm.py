import math
from functools import cache

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.page.asset import MENU_CLOSE
from assets.home.farm.asset import (
    AUTO_SEED, AUTO_SEED_ON, FARM_CHECK, FARM_COLLECT, HIGH_STAR_SEED, HIGH_STAR_SEED_ON, SEED_CHECK, SEED_DEPOSIT,
    SEED_SLOT_EMPTY, SEED_STAR)
from assets.home.hub.asset import HARVEST_CHECK
from module.base.button import ClickButton, get_button
from module.config.config_file import ConfigFile
from module.ocr.ocr import Digit, Ocr
from tasks.base.page import page_home_farm, page_home_seed
from tasks.home.base import GUIDE_GOLD_LEVEL, home_coin_guide, known_player_level
from tasks.home.keywords import HomeSeed, HomeSellPrice
from tasks.home.needs import needs_load
from tasks.home.seed_shop import (
    SEED_TRIES, HomeSeedShop, plan_seed_purchase, seed_packs, seeds_wanted, shop_seed, stock_with_shop)
from tasks.home.strip import HomeStrip, icon_family
from tasks.item.icon import item_find
from tasks.item.keywords import Item

# The quantity card is drawn over the stack it is for, its parts are relative to its 存入 button (x1 of the template).
# Name of the seed, with its quality: "普通金麦种子"
SEED_CARD_TITLE = (-100, 206, 170, 236)
# Quantity between - and +
SEED_CARD_QUANTITY = (15, 452, 60, 480)
# The + button
SEED_CARD_PLUS = (74, 452, 118, 478)
# Inventory of the seed warehouse
SEED_STRIP = (60, 550, 1160, 680)
# y range of the stars under a seed icon
SEED_STAR_BAND = (640, 654)
SEED_STAR_PITCH = 8.7
# Count bar of a stack, x relative to the middle of the cell
SEED_STOCK = (-43, 652, 45, 674)
# Count of the last whole slot of the strip at its start, the 8th
OCR_SEED_LAST = Digit((990, 652, 1078, 674), name='OCR_SEED_LAST')
# The queue of the warehouse: 12 slots in 2 rows of 6, the top left of each slot.
# The kibo plant the slots in order, the seeds of a harvest go in by themselves (自动领取收获物中的种子)
SEED_SLOTS = tuple((284 + dx, 222 + dy) for dy in (0, 134) for dx in (0, 130, 260, 390, 519, 649))
SEED_QUEUE = (260, 200, 1040, 460)
# Relative to the top left of a slot: the sack of the seed, its count, 待添加 of an empty slot
SEED_SLOT_ICON = (-10, -10, 80, 70)
SEED_SLOT_COUNT = (14, 67, 47, 87)
SEED_SLOT_LABEL = (8, 59)
# The sacks of the queue are smaller than the ones of the strip
SCALE_SEED_SLOT = 0.32
# Crops planted when nothing asks for any: slow (longest per seed), fast (quickest turn),
# or economy (wheat -> textile crops -> fast-turning crops)
FILLERS = {'slow': -1, 'fast': 1}
WHEAT_CROP_ID = 1
TEXTILE_CROP_TYPE = 5
GUIDE_SEED_SLOTS = 8
# 红茄, 派派, 新月薯, 金麦, 狼椒, 丰盈玉米, 糖心包菜. Move 金麦 first before gold recipes unlock.
GUIDE_CROPS = (6, 8, 4, WHEAT_CROP_ID, 5, 2, 7)


def guide_crop_order(level):
    if level >= GUIDE_GOLD_LEVEL:
        return GUIDE_CROPS
    return (WHEAT_CROP_ID,) + tuple(crop for crop in GUIDE_CROPS if crop != WHEAT_CROP_ID)


def plan_guide_seeds(stock, queued, free_slots, level, reserve):
    """Load the guide's crop families in order, highest star first within each family."""
    order = {crop: i for i, crop in enumerate(guide_crop_order(level))}
    available = (seed for seed, count in stock.items()
                 if seed.crop_id in order and count > reserve and is_field_seed(seed))
    slots = max(0, min(free_slots, GUIDE_SEED_SLOTS - len(queued)))
    seeds = sorted(available, key=lambda seed: (order[seed.crop_id], -seed.star, seed.id))
    return [(seed, stock[seed] - reserve) for seed in seeds[:slots]]


def seed_hours(seed):
    """
    Returns:
        float: Hours from planting to the harvest
    """
    return seed.grow_seconds / 3600


def seed_crop(seed):
    """
    Returns:
        tuple[int, int] | None: (crop item id, crops per harvest)
    """
    if len(seed.harvest) < 2:
        return None
    return seed.harvest[0], seed.harvest[1]


@cache
def crop_item_family():
    """
    Returns:
        dict[int, int]: Harvest crop item id -> HomeSeed.crop_id (shared across 1★..5★ qualities)
    """
    out = {}
    for seed in HomeSeed.all():
        info = seed_crop(seed)
        if info is not None and seed.crop_id:
            out[info[0]] = seed.crop_id
    return out


def seed_crop_family(seed):
    """
    Returns:
        int | None: Crop family id (HomeSeed.crop_id, or harvest item id if crop_id is 0), None if no harvest
    """
    info = seed_crop(seed)
    if info is None:
        return None
    return seed.crop_id or info[0]


@cache
def _crop_sell_prices():
    return {p.item[1]: p.price for p in HomeSellPrice.all() if p.item and p.item[0] == 'common_item'}


def seed_coin_per_hour(seed):
    """
    Gross coin value per plot-hour from selling a seed's harvest at the trading post.
    """
    info = seed_crop(seed)
    hours = seed_hours(seed)
    if info is None or hours <= 0:
        return 0.0
    price = _crop_sell_prices().get(info[0], 0)
    return info[1] * price / hours


def _filler_sort_key(seed, left, filler):
    if filler == 'economy':
        if seed.crop_id == WHEAT_CROP_ID:
            return (0, -seed.star, seed.grow_seconds, -left[seed])
        if seed.crop_type == TEXTILE_CROP_TYPE:
            return (1, -seed_coin_per_hour(seed), seed.grow_seconds, -left[seed])
        return (2, seed.grow_seconds, -seed.star, -left[seed])
    return (FILLERS[filler] * seed.grow_seconds, -left[seed])


def is_field_seed(seed):
    """
    Crops of the hut only: fruit trees stay for days and the big ones do not fit (占地面积过大).
    """
    return not seed.regrow_seconds and tuple(seed.size or (0, 0)) <= (2, 2)


def plan_seeds(stock, queued, plots, hours, demand, reserve, free_slots, filler='slow'):
    """
    What to put into the free slots of the queue, so no plot stands empty until the next run.

    Args:
        stock (dict[HomeSeed, int]): Seeds in the warehouse
        queued (list[tuple[HomeSeed | None, int]]): Seeds already in the queue, None for a sack not told apart
        plots (int): Plots of the farm
        hours (float): Until the next run
        demand (dict[int, int]): Crop item id -> crops wanted (orders, feeding)
        reserve (int): Seeds kept of every kind
        free_slots (int):
        filler (str): 'economy', 'slow', 'fast' or 'none', the crops for the plots no demand takes

    Returns:
        list[tuple[HomeSeed, int]]: (seed, quantity) in planting order
    """
    # plot-hours to fill until the next run; what the queue holds is planted first, and counts for the demand
    budget = plots * hours
    families = crop_item_family()
    family_demand = {}
    for crop, amount in demand.items():
        if amount <= 0:
            continue
        fam = families.get(crop, crop)
        family_demand[fam] = family_demand.get(fam, 0) + amount
    for seed, count in queued:
        budget -= count * (seed_hours(seed) if seed is not None else 1)
        info = seed_crop(seed) if seed is not None else None
        fam = seed_crop_family(seed) if seed is not None else None
        if info is not None and fam in family_demand:
            family_demand[fam] -= count * info[1]
    left = {seed: count - reserve for seed, count in stock.items() if count > reserve and is_field_seed(seed)}
    plan = []

    def take(seed, amount):
        nonlocal budget
        amount = min(amount, left.get(seed, 0))
        if amount <= 0 or len(plan) >= free_slots:
            return 0
        left[seed] -= amount
        budget -= amount * seed_hours(seed)
        plan.append((seed, amount))
        return amount

    # crops something asks for, whatever the budget: an order pays more than the plot-hours
    for fam, amount in family_demand.items():
        if amount <= 0:
            continue
        for seed in sorted(left, key=lambda s: -s.star):
            info = seed_crop(seed)
            if info is None or seed_crop_family(seed) != fam or amount <= 0:
                continue
            amount -= take(seed, math.ceil(amount / info[1])) * info[1]
    # then whatever keeps the plots busy
    if filler == 'economy' or filler in FILLERS:
        for seed in sorted(left, key=lambda s: _filler_sort_key(s, left, filler)):
            if budget <= 0:
                break
            take(seed, math.ceil(budget / seed_hours(seed)))
    return plan


def farm_demand(config):
    """
    Crops the homestead is short of, from the needs file (tasks/home/needs.py).

    Returns:
        dict[int, int]: Crop item id -> amount
    """
    crops = {seed_crop(seed)[0] for seed in HomeSeed.all() if seed_crop(seed)}
    return {ident: amount for (table, ident), amount in needs_load(config).items()
            if table == 'common_item' and ident in crops}


def seed_item(seed):
    """
    Returns:
        Item | None: The item of a seed, None for the fruit trees that are no item
    """
    if not seed.seed_item:
        return None
    return Item.find_or_none(seed.seed_item)


@cache
def seed_options():
    """
    Returns:
        list[HomeSeed]: Every seed with an icon, the choices of HomeFarm.Seed
    """
    out = []
    for seed in HomeSeed.all():
        item = seed_item(seed)
        if item is not None and item.icon_file:
            out.append(seed)
    return out


@cache
def seed_icons():
    """
    Returns:
        dict[str, ItemIcon]: One icon per kind of seed, game icon path -> ItemIcon
    """
    return icon_family(seed_item(seed) for seed in seed_options())


class HomeFarm(HomeStrip, HomeSeedShop):
    def farm_enable_seed_option(self, label, on, page):
        """
        Turn a seed option on. Its label is a template of each server (the label's button is the switch, the JP
        label is longer and moves the farm switch right), the on state another one.
        """
        if not self.ui_page_appear(page) or not self.appear(label):
            logger.warning(f'Seed option {label} not found')
            return
        if self.appear(on):
            return
        logger.info(f'Turn on seed option {label}')
        self.device.click(label)
        for _ in self.loop(timeout=3):
            if self.ui_page_appear(page) and self.appear(on):
                break
        else:
            logger.warning(f'Seed option {label} could not be verified')

    def farm_collect(self):
        """
        Collect the harvest chest of the farm if it has something.

        Returns:
            bool: If collected

        Pages:
            in: page_home_farm
            out: page_home_farm
        """
        logger.hr('Farm collect', level=2)
        collected = False
        # The chest bobs and twinkles, give it a few frames
        empty_timer = Timer(1.5, count=3).start()
        for _ in self.loop():
            if self.appear(HARVEST_CHECK):
                collected = True
            if self.handle_home_popup():
                continue
            if self.appear(FARM_CHECK):
                if collected:
                    break
                if self.appear_then_click(FARM_COLLECT, interval=3):
                    empty_timer.reset()
                    continue
                if empty_timer.reached():
                    logger.info('Farm harvest chest is empty')
                    break
                continue
            if self.ui_additional():
                continue
        return collected

    def seed_stack(self, seed):
        """
        Args:
            seed (HomeSeed):

        Returns:
            ClickButton | None: The stack of the seed in the view of the warehouse inventory
        """
        icons = seed_icons()
        path = seed_item(seed).icon
        # The qualities of a crop share the picture, their stars tell them apart
        qualities = [s for s in seed_options() if seed_item(s).icon == path]
        for button in self.strip_stacks(icons[path], list(icons.values()), SEED_STRIP):
            if len(qualities) > 1 and self.strip_stars(SEED_STAR, button, SEED_STAR_BAND, SEED_STAR_PITCH) != seed.star:
                continue
            return button
        return None

    def find_seed(self, seed):
        """
        Args:
            seed (HomeSeed):

        Returns:
            ClickButton | None: The stack of the seed in the warehouse inventory, dragged into view

        Pages:
            in: page_home_seed
        """
        return self.strip_search(SEED_STRIP, lambda: self.seed_stack(seed), OCR_SEED_LAST)

    def get_seed_stock(self, button):
        """
        Args:
            button (ClickButton): Icon of a stack, see find_seed()

        Returns:
            int: Number in the dark bar under the seed icon
        """
        ocr = Digit(self.stack_area(button, SEED_STOCK), name='OCR_SEED_STOCK')
        return ocr.ocr_single_line(self.device.image)

    @staticmethod
    def seed_card_area(offset):
        """
        Args:
            offset (tuple): (x1, y1, x2, y2) of a part of the quantity card, x relative to its 存入 button

        Returns:
            tuple: (x1, y1, x2, y2) on the screenshot, where the last appear(SEED_DEPOSIT) found the card
        """
        x = get_button(SEED_DEPOSIT).area[0]
        return x + offset[0], offset[1], x + offset[2], offset[3]

    def get_seed_card(self):
        """
        Returns:
            HomeSeed | None: The seed of the quantity card, None if no card is open
        """
        if not self.appear(SEED_DEPOSIT):
            return None
        text = Ocr(self.seed_card_area(SEED_CARD_TITLE), name='OCR_SEED_TITLE').ocr_single_line(self.device.image)
        # Exact names only: a title cut while the card slides in is no seed, not the closest one
        return HomeSeed.find_ocr(text, threshold=1, candidates=seed_options())

    def seed_queue(self):
        """
        Returns:
            list[tuple[HomeSeed | None, int]]: (seed, count) of every filled slot in order, the seed of the
                lowest star of its crop (the stars do not show in the queue), None if the sack is not told apart
            int: Free slots

        Pages:
            in: page_home_seed, no quantity card
        """
        image = self.device.image
        icons = seed_icons()
        family = list(icons.values())
        # 待添加 under the empty slots
        empty = [b.area[:2] for b in self.match_multi(SEED_SLOT_EMPTY, search=SEED_QUEUE)]
        filled = []
        free = 0
        for x, y in SEED_SLOTS:
            if any(abs(ex - x - SEED_SLOT_LABEL[0]) < 40 and abs(ey - y - SEED_SLOT_LABEL[1]) < 40 for ex, ey in empty):
                free += 1
                continue
            area = (x + SEED_SLOT_ICON[0], y + SEED_SLOT_ICON[1], x + SEED_SLOT_ICON[2], y + SEED_SLOT_ICON[3])
            found = item_find(image, family, area, SCALE_SEED_SLOT)
            seed = None
            if found:
                # the best match first
                path = next(iter(found)).item.icon
                seed = min((s for s in seed_options() if seed_item(s).icon == path), key=lambda s: s.star)
            box = (x + SEED_SLOT_COUNT[0], y + SEED_SLOT_COUNT[1], x + SEED_SLOT_COUNT[2], y + SEED_SLOT_COUNT[3])
            count = Digit(box, name='OCR_SEED_SLOT').ocr_single_line(image)
            filled.append((seed, count))
        logger.attr('SeedQueue', f'{[(s.cn if s else None, c) for s, c in filled]}, {free} free')
        return filled, free

    def seed_stocks(self):
        """
        Returns:
            dict[HomeSeed, int]: Seeds in view of the warehouse strip

        Pages:
            in: page_home_seed, the strip at its start
        """
        icons = seed_icons()
        family = list(icons.values())
        out = {}
        for path, icon in icons.items():
            # the qualities of a crop share the picture, their stars tell them apart
            qualities = {s.star: s for s in seed_options() if seed_item(s).icon == path}
            for button in self.strip_stacks(icon, family, SEED_STRIP):
                star = self.strip_stars(SEED_STAR, button, SEED_STAR_BAND, SEED_STAR_PITCH) if len(qualities) > 1 else \
                    next(iter(qualities))
                seed = qualities.get(star)
                if seed is not None:
                    out[seed] = self.get_seed_stock(button)
        logger.attr('SeedStock', {s.cn + '★' * s.star: n for s, n in out.items()})
        return out

    def seed_type_quantity(self, seed, quantity):
        """
        Type the quantity into the number input of the card, then 存入.

        Returns:
            int: Quantity deposited, 0 if the card did not take it

        Pages:
            in: page_home_seed, quantity card of the seed open
            out: page_home_seed, card closed
        """
        box = self.seed_card_area(SEED_CARD_QUANTITY)

        def letter(image):
            # the number of the card of this seed, 0 on another card
            return Digit(box, name='OCR_SEED_QUANTITY').ocr_single_line(image) if self.get_seed_card() == seed else 0

        if not self.ui_input_number(quantity, button=ClickButton(box, name='SEED_QUANTITY'), letter=letter):
            logger.error(f'Bug: quantity {quantity} of {seed.cn} not set')
            self.bug_capture('seed_quantity')
            return 0
        logger.info(f'Deposit {quantity} {seed.cn}')
        for _ in self.loop(skip_first=False):
            if not self.appear(SEED_DEPOSIT):
                break
            if self.appear_then_click(SEED_DEPOSIT, interval=3):
                continue
        return quantity

    def seed_card_open(self, seed, stack):
        """
        Returns:
            bool: If the quantity card of the seed opened

        Pages:
            in: page_home_seed, no card
            out: page_home_seed, card of the seed
        """
        clicked = False
        for _ in self.loop():
            card = self.get_seed_card()
            if card == seed:
                return True
            if card is not None and clicked:
                # never deposit what was not asked for
                logger.warning(f'The stack opened {card.cn}, not {seed.cn}')
                self.seed_card_close()
                return False
            if self.appear(SEED_CHECK):
                if self.click_interval(stack, interval=3):
                    clicked = True
                continue
            if self.ui_additional():
                continue

    def seed_warehouse_enter(self):
        """
        Pages:
            in: Any
            out: page_home_seed, the inventory settled at its start
        """
        self.ui_goto(page_home_seed)
        self.strip_scrolled = False
        # the inventory slides in with the page
        self.wait_until_stable(ClickButton(SEED_STRIP, name='SEED_STRIP'))

    def seed_card_close(self):
        """
        Close a quantity card of another seed, left open by a run with another setting.
        The X closes the card and the warehouse with it.

        Pages:
            in: page_home_seed
            out: page_home_seed, no card
        """
        for _ in self.loop(skip_first=False):
            # the warehouse fades out over the farm, both titles are there on the first frames
            if self.ui_page_appear(page_home_farm) and not self.ui_page_appear(page_home_seed):
                break
            if self.appear(SEED_DEPOSIT) and self.appear_then_click(MENU_CLOSE, interval=3):
                continue
            if self.ui_additional():
                continue
        self.seed_warehouse_enter()

    def farm_plots(self):
        """
        Returns:
            int: Plots placed in the homestead: the 旱田 and 良田 the home level allows, less the ones the hub
                counts as 未开垦 (allowed, not placed yet); 0 until a 收获物品 receipt showed the level
        """
        level = self.home_level()
        if level is None:
            return 0
        return max(level.plots - self.hub_chips.get('plots', 0), 0)

    def farm_buy_seeds(self, stock, queued, plots, hours, demand, free, record=None):
        """
        Buy at 栗栗花小铺 the seeds the plan would plant beyond the stock, within the daily cap and the coin reserve.

        Returns:
            bool: If the trip to the shop was made, the warehouse is left then (coins spent or not: a pack
                bought out today is no purchase, the trip was made all the same)

        Pages:
            in: page_home_seed
            out: page_home_seed if nothing is to buy, else page_main in the open world
        """
        conf = self.config.HomeFarm
        dashboard = self.config.HomeSeedSpend
        unavailable = set()
        needs_reconcile = False
        if record is None and ConfigFile(self.config, 'seed_shop').exists():
            record = self.seed_shop_snapshot()
            if record is None:
                return False
        if record is not None:
            spent = record.budget_used
            held_cost = record.held_cost
            unavailable.update(record.exhausted)
            # the daily packs were tried a moment ago in this run: the second try is for the next one
            unavailable.update(record.failed if conf.BuyDailyPacks else record.given_up)
            unavailable.update(order.goods for order in record.holds if order.held_on == record.day)
            needs_reconcile = record.pending is not None or any(order.held_on != record.day for order in record.holds)
        else:
            spent = dashboard.Value
            held_cost = 0
        coins = self.config.HomeCoin.Value - held_cost
        level = known_player_level(self.config)
        shop = stock_with_shop(stock, conf.SeedReserve, level=level, unavailable=unavailable)
        plan = plan_seeds(shop, queued, plots, hours, demand, conf.SeedReserve, free, filler=conf.Filler)
        wanted = seeds_wanted(plan, stock, conf.SeedReserve)
        cap = self.seed_shop_cap(level)
        purchases = plan_seed_purchase(wanted, coins, spent, conf.CoinReserve, cap, level=level)
        logger.attr('SeedPurchases',
                    f'{[(g.cn, n) for g, n in purchases]}, spent {spent} of {cap} today (lv {level})')
        if not purchases and not needs_reconcile:
            return False
        if record is not None:
            return self.seed_shop_trip(purchases, conf.CoinReserve, expected_record=record) is not None
        return self.seed_shop_trip(purchases, conf.CoinReserve) is not None

    def farm_restock_daily(self, level):
        """Buy unlocked daily seed packs even when the queue is full. Planting uses its own allowlist."""
        conf = self.config.HomeFarm
        if not conf.BuySeeds:
            return
        record = self.seed_shop_snapshot()
        if record is None:
            return
        order = guide_crop_order(level)
        wanted = [(goods, shop_seed(goods)) for goods in seed_packs(level).values()]
        wanted = [(goods, seed) for goods, seed in wanted if seed is not None]
        priority = {crop: index for index, crop in enumerate(order)}
        wanted.sort(key=lambda pair: priority.get(pair[1].crop_id, len(order)))
        # Older versions could mark the whole day after an unconfirmed click. Use verified pack limits.
        held_today = {order.goods for order in record.holds if order.held_on == record.day}
        purchases = [(goods, goods.limit) for goods, _ in wanted
                     if goods.id not in record.exhausted and goods.id not in held_today
                     and goods.id not in record.given_up]
        needs_reconcile = record.pending is not None or any(order.held_on != record.day for order in record.holds)
        if not purchases and not needs_reconcile:
            if wanted and not held_today and conf.SeedShopDay != record.day:
                conf.SeedShopDay = record.day
                missed = [goods.cn for goods, _ in wanted if goods.id in record.given_up]
                if missed:
                    logger.warning(f'Not bought today, the shop could not be read in {SEED_TRIES} visits: {missed}')
            return
        cap = self.seed_shop_cap(level)
        budget = cap - record.spent
        available = min(cap - record.budget_used,
                        self.config.HomeCoin.Value - conf.CoinReserve - record.held_cost)
        if not needs_reconcile and not any(goods.cost[2] <= available for goods, _ in purchases):
            return
        _, complete = self.seed_shop_trip(purchases, conf.CoinReserve, budget=budget)
        if complete and purchases:
            final_record = self.seed_shop_record()
            if (final_record is not None and final_record.day == record.day
                    and all(goods.id in final_record.exhausted for goods, _ in wanted)):
                conf.SeedShopDay = record.day

    def farm_plant(self):
        """
        Fill the free slots of the seed queue, so no plot stands empty until the next run:
        crops the orders ask for first, then the filler crops, keeping SeedReserve of every seed.

        Returns:
            int: Seeds deposited

        Pages:
            in: Any
            out: page_home_seed
        """
        logger.hr('Farm plant', level=2)
        conf = self.config.HomeFarm
        guide = home_coin_guide(self.config)
        level = known_player_level(self.config, default=0) if guide or conf.BuyDailyPacks else 0
        if guide or conf.BuyDailyPacks:
            self.farm_restock_daily(level)
        # The warehouse retains its last frame. Read the receipts before entering and capturing stock.
        record = self.seed_shop_snapshot() if not guide and conf.BuySeeds else None
        self.seed_warehouse_enter()
        # a quantity card left open by an interrupted run covers the first slot
        if self.get_seed_card() is not None:
            logger.info('A quantity card is open, close it')
            self.seed_card_close()
        if guide:
            self.farm_enable_seed_option(HIGH_STAR_SEED, HIGH_STAR_SEED_ON, page_home_seed)
        queued, free = self.seed_queue()
        if not free or (guide and len(queued) >= GUIDE_SEED_SLOTS):
            logger.info('Seed queue is full')
            return 0
        stock = self.seed_stocks()
        if guide:
            if OCR_SEED_LAST.ocr_single_line(self.device.image):
                for _ in range(10):
                    if not self.strip_drag(SEED_STRIP):
                        break
                    for seed, count in self.seed_stocks().items():
                        stock[seed] = max(stock.get(seed, 0), count)
                self.strip_rewind(SEED_STRIP)
            plan = plan_guide_seeds(stock, queued, free, level, conf.SeedReserve)
        else:
            plots = self.farm_plots()
            hours = self.config.Home.RunInterval
            demand = farm_demand(self.config)
            if record is not None and self.farm_buy_seeds(stock, queued, plots, hours, demand, free, record=record):
                self.seed_warehouse_enter()
                queued, free = self.seed_queue()
                stock = self.seed_stocks()
            plan = plan_seeds(stock, queued, plots, hours, demand, conf.SeedReserve, free, filler=conf.Filler)
        logger.attr('SeedPlan', [(seed.cn + '★' * seed.star, amount) for seed, amount in plan])
        deposited = 0
        for seed, amount in plan:
            if guide:
                occupied, free_now = self.seed_queue()
                if not free_now or len(occupied) >= GUIDE_SEED_SLOTS:
                    break
            stack = self.find_seed(seed) if guide else self.seed_stack(seed)
            if stack is None or not self.seed_card_open(seed, stack):
                continue
            deposited += self.seed_type_quantity(seed, amount)
        logger.attr('SeedDeposited', deposited)
        return deposited

    def farm(self):
        """
        Pages:
            in: Any
            out: page_home_seed or page_home_farm
        """
        logger.hr('Home farm', level=1)
        # finish a quantity card left open by an interrupted run first
        if not (self.ui_get_current_page() == page_home_seed and self.appear(SEED_DEPOSIT)):
            self.ui_goto(page_home_farm)
            if home_coin_guide(self.config):
                self.farm_enable_seed_option(AUTO_SEED, AUTO_SEED_ON, page_home_farm)
            self.farm_collect()
        return self.farm_plant()
