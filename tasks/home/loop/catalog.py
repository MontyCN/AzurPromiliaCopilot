"""
What the homestead can make, from the game data and the player's 星识等级: recipes with the time and satiety a piece
takes, crops of the daily seed packs, prices, foods, what the orders of the level ask for.

All amounts are kept under the key of the first star ('common_item:400101' for every 金麦), see base_key().
"""
from dataclasses import dataclass, field
from functools import cache

from tasks.home.advanced_planner import load_advanced_data
from tasks.home.keywords import (
    HomeBuilding, HomeCooking, HomeFood, HomeLaborEfficiency, HomeOrder, HomeProduct, HomeSeed, HomeSellPrice,
    HomeShopGoods, HomeTechnology)
from tasks.home.loop.state import key_of

# Labour score taken while the pace of a station was not measured
SCORE_UNKNOWN = 40
# Odds that a harvest gives the same seed back: 0.25 +- 0.03 over the harvests of 12-18..22, the table says 0.20
# before the work of the kibo
SEED_RETURN = 0.25
# Harvest of ★3 and more in units of ★2: their seeds come back a little more often
SEED_NEXT_STAR = 1.2
# Purchases a week of the ingredients of 呱呱小铺
WEEKLY_LIMIT = 999
# Technologies the numbers depend on: (HomeTechnology id, ...)
TECH_FURNACE = 1104801
TECH_HANDICRAFT = (1003001, 1105601)
TECH_COOK = (2008001, 2204601)
TECH_FARM = (2008101, 2204701)
EXTRA_FURNACE, EXTRA_HANDICRAFT, EXTRA_COOK = 1002401, 1010701, 2009001
EXTRA_HARVEST = (2205001, 2007501)
TECH_FOOD = 2007601
FURNACES = (2004, 2020)
POTS = (10001, 2027)


@dataclass(frozen=True)
class Recipe:
    # '1250' or '1250#2', the HomeProduct id and the option of a material to choose
    key: str
    product: int
    output: str
    amount: int
    # ((key, amount), ...)
    materials: tuple
    building: int
    # Of a piece, by a fed kibo
    seconds: float
    satiety: float
    limit: int
    # Part of a piece the technologies add
    extra: float

    @property
    def yields(self):
        return self.amount * (1 + self.extra)


@dataclass(frozen=True)
class Crop:
    key: str
    # HomeSeed id of the first star
    seed: int
    # Seeds a day the shop sells, coins a seed
    seeds: int
    cost: float
    # Plot hours and crops of a bought seed, all the seeds that come back counted
    hours: float
    crops: float


@dataclass
class Catalog:
    recipes: dict = field(default_factory=dict)
    # HomeBuilding id -> how many are placed
    buildings: dict = field(default_factory=dict)
    crops: dict = field(default_factory=dict)
    # key -> coins, without a marked-up day
    price: dict = field(default_factory=dict)
    # key -> part of the days it is marked up
    chance: dict = field(default_factory=dict)
    # key -> satiety a piece puts on the table
    foods: dict = field(default_factory=dict)
    # key -> coins, the ingredients of 呱呱小铺
    shop: dict = field(default_factory=dict)
    # key -> the most one order asks for; the same for the 高级 orders alone
    demand: dict = field(default_factory=dict)
    senior: dict = field(default_factory=dict)

    def maker(self, key):
        """
        Returns:
            Recipe | None: The first recipe that makes an item
        """
        return next((r for r in self.recipes.values() if r.output == key), None)


@cache
def star_families():
    """
    Returns:
        dict[int, int]: Item id of each star -> of the first star, for crops, flours and dishes
    """
    out = {}
    first = {}
    for seed in HomeSeed.instances.values():
        if seed.harvest:
            first.setdefault((seed.crop_id, seed.crop_type), []).append(seed.harvest[0])
    for items in first.values():
        out.update({item: min(items) for item in items})
    for recipe in HomeCooking.all():
        items = [variant[2] for variant in recipe.variants]
        out.update({item: items[0] for item in items})
    return out


@cache
def star_products():
    """
    Returns:
        dict[int, int]: HomeProduct id of each star of a dish or flour -> of the first star
    """
    return {variant[1]: recipe.variants[0][1] for recipe in HomeCooking.all() for variant in recipe.variants}


@cache
def item_products():
    """
    Returns:
        dict[int, int]: Item id -> HomeProduct id that makes it, of the goods, flours and dishes
    """
    return {product.output[1]: product.id for product in HomeProduct.all()
            if product.type in (2, 3) and product.output[0] == 'common_item'}


def recipe_key(product):
    """HomeProduct id -> key of its recipe in the catalog"""
    return str(star_products().get(int(product), int(product)))


def base_key(key):
    """'common_item:400103' -> 'common_item:400101'"""
    table, _, ident = key.partition(':')
    if table != 'common_item' or not ident.isdecimal():
        return key
    return f'{table}:{star_families().get(int(ident), ident)}'


def by_base(amounts):
    """
    Args:
        amounts (dict[str, int]): key -> amount

    Returns:
        dict[str, int]: The stars of an item added up
    """
    out = {}
    for key, amount in amounts.items():
        key = base_key(key)
        out[key] = out.get(key, 0) + amount
    return out


def tech_known(ident, player_level):
    """A technology counts as learned from its 星识等级 on: HomeTech spends the points as they come"""
    tech = HomeTechnology.find_or_none(ident)
    return tech is not None and tech.player_level <= player_level


def score_effect(score, name):
    """
    Returns:
        float: Effect of a labour score, 0 to 1
    """
    return getattr(HomeLaborEfficiency.find(min(max(int(score), 1), 100)), name) / 10000


def station_speed(building, player_level, score=SCORE_UNKNOWN):
    """
    Returns:
        float: Seconds a piece takes over the seconds of the game data, for a fed kibo of the score
    """
    faster = 0.
    if building in FURNACES:
        faster = 0.2 * tech_known(TECH_FURNACE, player_level)
    elif building in POTS:
        faster = 0.1 * sum(tech_known(t, player_level) for t in TECH_COOK)
    elif 2 in HomeBuilding.find(building).labor_types:
        faster = 0.1 * sum(tech_known(t, player_level) for t in TECH_HANDICRAFT)
    return (1 - score_effect(score, 'time_reduct')) / (1 + faster)


def station_extra(building, player_level):
    if building in FURNACES:
        ident = EXTRA_FURNACE
    elif building in POTS:
        ident = EXTRA_COOK
    elif 2 in HomeBuilding.find(building).labor_types:
        ident = EXTRA_HANDICRAFT
    else:
        return 0.
    return 0.1 * tech_known(ident, player_level)


def recipe_open(product, player_level):
    if product.player_level > player_level:
        return False
    return not product.technology or tech_known(product.technology, player_level)


def raw_recipes(player_level):
    """
    Returns:
        list[tuple]: (key, HomeProduct id, output, amount, materials, groups, seconds, satiety, limit)
    """
    out = []
    cooked = set()
    for cooking in HomeCooking.all():
        product = HomeProduct.find_or_none(cooking.variants[0][1]) if cooking.variants else None
        if product is None or not cooking.materials:
            continue
        cooked.add(cooking.variants[0][2])
        if not recipe_open(product, player_level):
            continue
        materials = tuple((base_key(f'common_item:{m.items[0]}'), m.amount) for m in cooking.materials)
        out.append((str(product.id), product.id, f'common_item:{cooking.variants[0][2]}', 1, materials, product.group,
                    product.time, product.satiety, product.limit))
    families = star_families()
    for product in HomeProduct.all():
        # 2 the goods; 冒险 (saddles), 元素 of the 炼金台 and the dishes above are not theirs
        if product.type != 2 or product.tab in ('1009', '34', '201') or not product.time:
            continue
        if product.output[0] != 'common_item' or product.output[1] in families or not recipe_open(
                product, player_level):
            continue
        fixed = [(key_of(ref), ref[2]) for ref in product.materials]
        for i, option in enumerate(product.choices[0] if product.choices else (None,)):
            if option and option[0] == 'currency':
                # the particles of 元素石炉 belong to the player's kibo: not spent by a plan
                continue
            materials = tuple(fixed + ([(key_of(option), option[2])] if option else []))
            key = f'{product.id}#{i}' if i else str(product.id)
            out.append((key, product.id, key_of(product.output), product.output[2], materials, product.group,
                        product.time, product.satiety, product.limit))
    return out


def seed_crops(player_level, plots_speed=None):
    """
    The crops of the daily packs: a bought seed and the seeds its harvests bring.

    Returns:
        dict[str, Crop]:
    """
    out = {}
    hours_factor = 1.
    for ident in TECH_FARM:
        hours_factor *= 0.95 if tech_known(ident, player_level) else 1.
    if plots_speed is None:
        plots_speed = 1 - score_effect(SCORE_UNKNOWN, 'water_time_reduct')
    more = 0.1 * sum(tech_known(t, player_level) for t in EXTRA_HARVEST)
    packs = {}
    for goods in HomeShopGoods.instances.values():
        if goods.refresh[:1] == (4,) and goods.item[2] > 1:
            packs[goods.item[1]] = goods
    for seed in HomeSeed.instances.values():
        goods = packs.get(seed.seed_item)
        if goods is None or seed.star > 1 or not seed.seed_odds or goods.player_level > player_level:
            continue
        same = 1 / (1 - SEED_RETURN)
        harvests = same
        if seed.next_star:
            second = same * seed.seed_odds[0] / 10000 * same
            harvests += second + second * HomeSeed.find(seed.next_star).seed_odds[0] / 10000 * same * SEED_NEXT_STAR
        key = f'common_item:{seed.harvest[0]}'
        out[key] = Crop(key=key, seed=seed.id, seeds=goods.limit * goods.item[2], cost=goods.cost[2] / goods.item[2],
                        hours=harvests * seed.grow_seconds / 3600 * hours_factor * plots_speed,
                        crops=harvests * (seed.harvest[1] + more))
    return out


def marked_up_chance(player_level):
    """
    Returns:
        dict[str, float]: key -> part of the 行情 that marks it up
    """
    data = load_advanced_data()
    events = []
    for event in data['exchange_events']:
        low, _, high = str(event['unlock']).partition('|')
        if low.isdecimal() and int(low) > player_level or high.isdecimal() and int(high) < player_level:
            continue
        events.append(set(event['surge_tags']))
    if not events:
        return {}
    return {f'common_item:{item["item_id"]}': sum(bool(set(item['tags']) & tags) for tags in events) / len(events)
            for item in data['exchange_items'] if item['item_type'] == 3}


def order_demand(player_level, tier=1):
    """
    Returns:
        dict[str, int]: key -> the most one order of the level asks for
    """
    out = {}
    for order in HomeOrder.instances.values():
        if order.level < tier or len(order.player_levels) == 2 and not (
                order.player_levels[0] <= player_level <= order.player_levels[1]):
            continue
        for ref in order.needs:
            key = base_key(key_of(ref))
            out[key] = max(out.get(key, 0), ref[2])
    return out


def home_catalog(player_level, buildings, speeds=None, wild_satiety=5, foods=None, locked=(), ingredients=True):
    """
    Args:
        player_level (int): 星识等级
        buildings (dict[int, int]): HomeBuilding id -> how many are placed and in use
        speeds (dict[int, float] | None): HomeBuilding id -> measured pace, see Station.speed
        wild_satiety (int): Foods below it are left out: a wild fruit gives 1, and 500 of them are an order

    Returns:
        Catalog:
    """
    speeds = speeds or {}
    out = Catalog(buildings={b: n for b, n in buildings.items() if n > 0})
    pace = {b: speeds.get(b) or station_speed(b, player_level) for b in out.buildings}
    of_group = {}
    for building in out.buildings:
        of_group.setdefault(HomeBuilding.find(building).production_group, building)
    for key, product, output, amount, materials, groups, seconds, satiety, limit in raw_recipes(player_level):
        places = [of_group[g] for g in groups if g in of_group]
        if not places or key.partition('#')[0] in locked:
            continue
        # the quickest of the stations that make it, two pots work beside each other
        building = min(places, key=lambda b: (pace[b] / out.buildings[b], b))
        out.recipes[key] = Recipe(
            key=key, product=product, output=output, amount=amount, materials=materials, building=building,
            seconds=max(seconds * pace[building], 0.2), satiety=satiety, limit=limit or 100,
            extra=station_extra(building, player_level))
    out.crops = seed_crops(player_level)
    for price in HomeSellPrice.all():
        if price.item and price.price > 0 and price.item[0] == 'common_item':
            key = f'common_item:{price.item[1]}'
            if base_key(key) == key:
                out.price[key] = price.price
    out.chance = {k: v for k, v in marked_up_chance(player_level).items() if v > 0}
    more = 1.1 if tech_known(TECH_FOOD, player_level) else 1.
    allowed = None if foods is None else {base_key(f'common_item:{food}') for food in foods}
    for food in HomeFood.instances.values():
        key = f'common_item:{food.id}'
        if (food.pet_satiety or 0) >= wild_satiety and base_key(key) == key and (allowed is None or key in allowed):
            out.foods[key] = food.pet_satiety * more
    if ingredients:
        out.shop = {key_of(g.item): g.cost[2] for g in HomeShopGoods.instances.values()
                    if g.limit == WEEKLY_LIMIT and g.player_level <= player_level}
    out.demand = order_demand(player_level)
    out.senior = order_demand(player_level, tier=3)
    return out
