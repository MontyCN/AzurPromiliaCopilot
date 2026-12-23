"""
The mill (磨坊, HomeBuilding 2014): crops ground into flours and powders for the cooking pot.

The game data has the recipes of the mill with the dishes (products_multi_quality, HomeCooking 1028-1033): three crops
of a quality make one flour of the same quality (金麦 -> 金麦面粉, 新月薯 -> 新月薯泥, 狼椒 -> 狼椒粉,
红茄 -> 红茄酱, 丰盈玉米 -> 玉米粉, 派派 -> 派派粉), 3 s and 1 satiety a flour, 100 a row, 4 rows. No order of the board
asks for a flour, the dishes do (金麦面包 6 金麦面粉, 红茄汁 2 红茄酱 ...), and a flour sells for 1.5 times its crops.

The mill also makes 盐 from 3 尘石 (a plain product of its production group, products 400701): four dishes take it
(卷卷蛋饼, 茄红肉丸, 滋滋盐焗肉, 红茄烘蛋), 呱呱小铺 sells it for 4 coins, the mill for 3 尘石 that sell for 1 each.
It is kept at the stock target like a flour, never made beyond (it sells for 1), and its 尘石 keeps what the
production of the other buildings keeps (HomeProduce.MaterialReserve and the reserves of the forge and the buildings).

What to grind, row by row:
1. The flours under HomeMill.TargetStock, the furthest below first, raised to what the dish of HomeCook needs.
2. HomeMill.Filler: whatever crops are left over, the flour that gains the most coin first.
A crop is ground only above what is kept of it: HomeMill.CropReserve, what the dish of HomeCook needs, and every crop
something is short of (the needs file, read by the farm) is not ground at all. The satiety the rows burn stays above
what the kibo eat until the next feed (HomeFeed.feed_target without its production buffer).

The rows go one after the other: the task is back when the last one is done, or at the pace of Home when nothing is
left to grind (the farm brings the next crops, Home calls the mill after a harvest).
"""
import math
from dataclasses import dataclass
from functools import cache

from alasio.logger import logger

from module.ocr.keyword import normalize
from tasks.base.page import page_home_building, page_home_cook, page_home_produce
from tasks.home.base import GUIDE_GOLD_LEVEL, home_coin_guide, known_player_level
from tasks.home.building import HomeBuildingList
from tasks.home.feed import PRODUCTION_SATIETY_BUFFER, HomeFeed
from tasks.home.keywords import HomeBuilding, HomeCooking, HomeFood, HomeProduct, HomeSeed, HomeSellPrice
from tasks.home.needs import needs_file, needs_load, needs_ref, needs_save
from tasks.home.panel import DISH_QUALITIES, OCR_PANEL_NAME, ProductionPanel

MILL_ID = 2014
# Most flours of one row (products.numberLimit), the input box clamps above
MILL_BATCH = 100
# Items harvested on the farm
CROPS = frozenset(seed.harvest[0] for seed in HomeSeed.all() if seed.harvest)
# Red tomato and pai-pai are the bottlenecks. Their plain-quality flour also goes into gold dishes.
GUIDE_FLOUR_ORDER = (1400401, 1400601, 1400201, 1400101, 1400301, 1400501)
GUIDE_PLAIN_FLOURS = frozenset(GUIDE_FLOUR_ORDER[:2])


@dataclass(frozen=True)
class MillRecipe:
    """A recipe of the mill, the qualities of a multi-quality one side by side"""
    cn: str
    # item id of the input and of the output of each quality, 普通 first; one each for a plain recipe (盐)
    inputs: tuple
    outputs: tuple
    # inputs per output, seconds per output before the work of the kibo
    need: int
    time: int


@cache
def mill_multi_quality():
    """
    Returns:
        list[HomeCooking]: The multi-quality recipes whose products are made in the production group of the mill
    """
    group = HomeBuilding.find(MILL_ID).production_group
    out = []
    for recipe in HomeCooking.all():
        products = [HomeProduct.find_or_none(product) for _, product, _ in recipe.variants]
        if recipe.materials and products and all(p is not None and group in p.group for p in products):
            out.append(recipe)
    return out


@cache
def mill_recipes():
    """
    Returns:
        list[MillRecipe]: The recipes of the mill: the flours (HomeCooking 1028-1033), then the plain products of its
            production group that take one material (盐 from 3 尘石)
    """
    group = HomeBuilding.find(MILL_ID).production_group
    out = []
    variants = set()
    for recipe in mill_multi_quality():
        products = [HomeProduct.find(product) for _, product, _ in recipe.variants]
        variants.update(p.id for p in products)
        out.append(MillRecipe(cn=recipe.cn, inputs=tuple(recipe.materials[0].items),
                              outputs=tuple(item for _, _, item in recipe.variants),
                              need=recipe.materials[0].amount, time=products[0].time))
    for product in HomeProduct.all():
        if group in product.group and product.id not in variants and len(product.materials) == 1:
            table, item, amount = product.materials[0]
            out.append(MillRecipe(cn=product.cn, inputs=(item,), outputs=(product.output[1],), need=amount,
                                  time=product.time))
    return out


def is_mill_recipe(recipe):
    """
    Args:
        recipe (HomeCooking):
    """
    return recipe in mill_multi_quality()


@cache
def _prices():
    return {p.item[1]: p.price for p in HomeSellPrice.all() if p.item and p.item[0] == 'common_item'}


@dataclass(frozen=True)
class MillCard:
    """What the card of a mill recipe shows at one quality"""
    recipe: MillRecipe
    # 1 普通 to 5 臻品
    quality: int
    # flours in stock, crops owned and crops per flour
    stock: int
    owned: int
    need: int = 3

    @property
    def crop(self):
        """Item id of the crop of this quality"""
        return self.recipe.inputs[min(self.quality, len(self.recipe.inputs)) - 1]

    @property
    def flour(self):
        """Item id of the flour of this quality"""
        return self.recipe.outputs[min(self.quality, len(self.recipe.outputs)) - 1]

    @property
    def gain(self):
        """Coin a flour sells for above its crops"""
        prices = _prices()
        return prices.get(self.flour, 0) - self.need * prices.get(self.crop, 0)


def mill_plan(cards, rows, target, keep, blocked=(), satiety=None, filler=True, batch=MILL_BATCH, guide=False):
    """
    Args:
        cards (list[MillCard]):
        rows (int): Free rows of the queue
        target (dict[int, int] | int): Flour item id -> flours to keep, or one target of every flour
        keep (dict[int, int] | int): Crop item id -> crops kept, or one amount of every crop
        blocked (Iterable[int]): Crop item ids something else is short of, never ground
        satiety (int | None): Satiety the rows may burn, 1 a flour; None if unknown
        filler (bool): Grind the crops left over once the targets are met
        batch (int): Most flours of one row

    Returns:
        list[tuple[MillCard, int]]: (card, flours) of each row to start, in order
    """
    blocked = set(blocked)
    spare = {}
    for card in cards:
        if card.crop in blocked:
            continue
        kept = keep if isinstance(keep, int) else keep.get(card.crop, 0)
        spare[card] = max(card.owned - kept, 0) // card.need
    budget = satiety if satiety is not None else float('inf')
    plan = []

    def take(card, amount):
        nonlocal budget, rows
        while amount > 0 and rows > 0 and budget > 0 and spare.get(card, 0) > 0:
            n = int(min(amount, batch, spare[card], budget))
            plan.append((card, n))
            spare[card] -= n
            budget -= n
            amount -= n
            rows -= 1

    def short(card):
        wanted = target if isinstance(target, int) else target.get(card.flour, 0)
        return wanted - card.stock

    # 1. the flours under their target, the furthest below first
    wanted = [card for card in spare if short(card) > 0]
    if guide:
        wanted.sort(key=lambda card: (-card.quality, GUIDE_FLOUR_ORDER.index(card.recipe.outputs[0])))
    else:
        wanted.sort(key=lambda card: -short(card))
    for card in wanted:
        take(card, short(card))
    # 2. the crops left over, the best gain first
    if filler:
        for card in sorted(spare, key=lambda c: (-c.gain, -spare[c])):
            # 盐 sells for 1, under its 3 尘石: made for the stock only
            if card.gain > 0:
                take(card, spare[card])
    return plan


def mill_crop_short(cards, target, keep, blocked=()):
    """
    Crops the farm should bring: what the flours under their target take, above what is kept of the crop.

    Args:
        cards (list[MillCard]):
        target (dict[int, int]): Flour item id -> flours to keep
        keep (dict[int, int]): Crop item id -> crops kept
        blocked (Iterable[int]): Crops something else is short of, already asked for

    Returns:
        dict[tuple[str, int], int]: ('common_item', crop id) -> crops short
    """
    out = {}
    for card in cards:
        if card.crop in blocked:
            continue
        want = max(target.get(card.flour, 0) - card.stock, 0) * card.need + keep.get(card.crop, 0)
        if want > card.owned:
            out[('common_item', card.crop)] = want - card.owned
    return out


def mill_queue_seconds(finish, after, plan):
    """
    Args:
        finish (list[int]): Seconds left of each row working before the run, see ProductionPanel.panel_finish_times
        after (list[int]): The same read once the rows are started; a row 等待中 reads 60 more than the one before it
        plan (list[tuple[MillCard, int]]): Rows started

    Returns:
        int: Seconds until the whole queue is done. The rows go one after the other (等待中); a flour takes the time
            of the recipe sped up by the work of the kibo (生产效率提升, 3 s -> 1 s seen live), measured on the first
            row when it is one of the plan, else the time of the recipe
    """
    if not plan:
        return max(after, default=0)
    first = after[0] if after else 0
    if finish or not first:
        return max(finish, default=0) + sum(card.recipe.time * n for card, n in plan)
    rate = min(first / plan[0][1], plan[0][0].recipe.time)
    return int(first + rate * sum(n for _, n in plan[1:]))


def card_quality(name, default=1):
    """
    Args:
        name (str): The name on the card, the quality in front: "普通玉米粉", "上質なコーンミール"

    Returns:
        int: 1 普通 to 5 臻品, 1 if the name carries none
    """
    text = normalize(name)
    for index, quality in enumerate(DISH_QUALITIES):
        if text.startswith(normalize(quality)):
            return index % 5 + 1
    return default


def other_needs(config, source='mill'):
    """
    Returns:
        set[int]: Items the other tasks are short of (the needs file without the part of `source`)
    """
    file = needs_file(config)
    if config.is_template_config or not file.exists():
        return set()
    out = set()
    for name, part in file.load().get('sources', {}).items():
        if name == source:
            continue
        for key, amount in part.items():
            ref = needs_ref(key)
            if ref is not None and ref[0] == 'common_item' and amount > 0:
                out.add(ref[1])
    return out


class HomeMill(ProductionPanel, HomeBuildingList, HomeFeed):
    # Rows started by the last mill(), and whether the targets still need rows once they are done
    mill_started = ()
    mill_more = False

    def mill_cook_need(self):
        """
        What the dish of HomeCook takes of each flour and crop for its target, if the pot cooks.

        Returns:
            dict[int, int]: Item id of the plain quality -> amount
        """
        if not self.config.cross_get('HomeCook', 'Scheduler', 'Enable', default=False):
            return {}
        recipe = HomeCooking.find_or_none(self.config.cross_get('HomeCook', 'HomeCook', 'Recipe', default=''))
        if recipe is None:
            return {}
        target = self.config.cross_get('HomeCook', 'HomeCook', 'TargetStock', default=20)
        food = HomeFood.find_or_none(recipe.variants[0][2]) if recipe.variants else None
        if food is not None and food.pet_satiety:
            target = max(target, math.ceil(2 * self.feed_target() / food.pet_satiety))
        return {m.items[0]: m.amount * target for m in recipe.materials}

    def mill_open(self):
        """
        Returns:
            bool: If the panel of the mill is open, False if the homestead has none

        Pages:
            in: Any
            out: page_home_produce, the finished flours taken
        """
        self.building_list_open()
        self.building_collect()
        tile = self.building_find(HomeBuilding.find(MILL_ID))
        if tile is None:
            return False
        for _ in self.loop(skip_first=False, timeout=30):
            if self.ui_page_appear(page_home_produce) or self.ui_page_appear(page_home_cook):
                break
            if self.ui_page_appear(page_home_building):
                self.click_interval(tile, interval=3)
                continue
            if self.ui_additional():
                continue
        else:
            logger.warning('The panel of the mill did not open')
            return False
        self.panel_opened(HomeBuilding.find(MILL_ID))
        self.panel_collect()
        return True

    def mill_card(self, recipe, guide=False):
        """
        Returns:
            MillCard | None: The card of a recipe at the quality the game picks (优先低品质食材: the lowest owned),
                None if it is not shown, locked or unreadable

        Pages:
            in: page_home_produce
        """
        if not self.panel_select(recipe.cn, grid=False):
            return None
        if guide:
            # if it stays on 优先低品质食材 the card is taken as it is: its name says the quality, that decides below
            self.panel_quality_preference(high=True)
        card = self.panel_card([recipe.need])
        if card is None or self.panel_is_locked():
            return None
        stock, materials = card
        quality = card_quality(OCR_PANEL_NAME.ocr_single_line(self.device.image), default=0 if guide else 1)
        if guide and (quality <= 0 or (quality == 1 and recipe.outputs[0] not in GUIDE_PLAIN_FLOURS)):
            return None
        owned, need = materials[0]
        out = MillCard(recipe=recipe, quality=quality, stock=stock, owned=owned, need=need)
        logger.attr('MillCard', f'Q{quality} {recipe.cn} stock {stock}, crops {owned}/{need}')
        return out

    def mill(self):
        """
        Take the flours, fill the free rows of the mill.

        Returns:
            list[int] | None: Seconds until the queue is done, rows going one after the other (empty if it stands
                idle), None if the homestead has no mill

        Pages:
            in: Any
            out: page_home_produce
        """
        logger.hr('Home mill', level=1)
        conf = self.config.HomeMill
        self.mill_started = []
        self.mill_more = False
        if not self.mill_open():
            return None
        finish = self.panel_finish_times()
        rows = self.panel_idle_rows()
        logger.attr('MillRows', f'{rows} free, working {finish}')
        if not rows:
            # back when the queue is done to fill it again
            self.mill_more = True
            return finish
        guide = home_coin_guide(self.config)
        recipes = mill_recipes()
        if guide:
            if known_player_level(self.config, default=0) < GUIDE_GOLD_LEVEL:
                needs_save(self.config, 'mill', {})
                return finish
            recipes = [recipe for recipe in recipes if recipe.outputs[0] in GUIDE_FLOUR_ORDER]
        cards = [self.mill_card(recipe, guide=True) if guide else self.mill_card(recipe) for recipe in recipes]
        cards = [card for card in cards if card is not None]
        if guide:
            target = {c.flour: c.stock + c.owned // c.need for c in cards}
            keep = {c.crop: conf.CropReserve for c in cards}
        else:
            cook = self.mill_cook_need()
            target = {c.flour: max(conf.TargetStock, cook.get(c.recipe.outputs[0], 0)) for c in cards}
            keep = {c.crop: conf.CropReserve + cook.get(c.recipe.inputs[0], 0) for c in cards}
        # a material of the other buildings (尘石 of 盐) also keeps what production keeps of it
        reserved = needs_load(self.config, 'reserve')
        produce = self.config.cross_get('HomeProduce', 'HomeProduce', 'MaterialReserve', default=100)
        for c in cards:
            if c.crop not in CROPS:
                keep[c.crop] += produce + reserved.get(('common_item', c.crop), 0)
        blocked = other_needs(self.config) & {c.crop for c in cards}
        current, total = self.hub_satiety
        if not total:
            # the counter of the hub unreadable (live: "1600/"), the last one recorded
            current = int(self.config.cross_get('Dashboard', 'HomeSatiety', 'Value', default=0) or 0)
            total = int(self.config.cross_get('Dashboard', 'HomeSatiety', 'Total', default=0) or 0)
        # the table keeps what the kibo eat until the next feed; the production buffer of the feed target is for
        # the buildings, the mill among them
        buffer = 0 if guide else PRODUCTION_SATIETY_BUFFER
        satiety = max(current - max(self.feed_target() - buffer, 0), 0) if total else None
        if guide and satiety is None:
            satiety = 0
        logger.attr('MillSatiety', satiety)
        plan = mill_plan(cards, rows, target, keep, blocked=blocked, satiety=satiety,
                         filler=conf.Filler and not guide, guide=guide)
        # the targets left once these rows are done; crops short of a target go to the farm
        rest = mill_plan(cards, 99, target, keep, blocked=blocked, satiety=satiety, filler=False, guide=guide)
        planned = {}
        for card, n in plan:
            planned[card] = planned.get(card, 0) + n
        for card in cards:
            self.mill_more |= sum(n for c, n in rest if c is card) > planned.get(card, 0)
        needs_save(self.config, 'mill', {} if guide else mill_crop_short(cards, target, keep, blocked))
        logger.attr('MillPlan', [(f'Q{c.quality} {c.recipe.cn}', n) for c, n in plan])
        for card, n in plan:
            if guide:
                live = self.mill_card(card.recipe, guide=True)
                if live is None or live.quality != card.quality or live.owned - live.need * n < keep[live.crop]:
                    logger.info(f'Mill stock or quality changed: {card.recipe.cn}')
                    continue
            elif not self.panel_select(card.recipe.cn, grid=False):
                break
            if not self.panel_quantity_min() or not self.panel_set_quantity(n):
                break
            logger.info(f'Grind {n} Q{card.quality} {card.recipe.cn}')
            started = self.panel_start(retry=False) if guide else self.panel_start()
            if not started:
                break
            self.mill_started.append((card, n))
        self.device.screenshot()
        after = self.panel_finish_times()
        logger.attr('MillQueue', after)
        return [mill_queue_seconds(finish, after, self.mill_started)] if after else []
