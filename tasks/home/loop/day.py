"""
The day plan of 家园循环模式 on the state record: made once a game day, compared with what a visit started. In the dry
run it is only logged.
"""
from dataclasses import dataclass, field
from datetime import timedelta

from alasio.logger import logger

from module.base.server_day import RESET_HOUR, server_now
from tasks.home.keywords import HomeBuilding, HomeOrder, HomeSeed
from tasks.home.loop.catalog import Catalog, base_key, by_base, home_catalog, recipe_key
from tasks.home.loop.daily import game_days
from tasks.home.loop.economy import (
    DayPlan, HomeStock, day_plan, food_to_lay, food_to_make, owe, pick_orders, rows_to_start, sale_rules)
from tasks.home.loop.gather import coins_lost
from tasks.home.loop.state import key_of
from tasks.item.keywords import Item

# Hours a row is started ahead of its need: 1 to 24 h came within 1 % over the visits of 12-15 to 12-22, 12 is the
# cautious choice for a day with a long gap
LEAD_HOURS = 12
# A recipe the game showed as locked is looked at again after this many days
LOCKED_DAYS = 2
# What the mines bring: 风铜矿, 闪锡矿, 镜铁矿, 空铁矿. Three of the four 260000-coin orders are made of 空铁矿
MINED = ('common_item:303000', 'common_item:303001', 'common_item:303004', 'common_item:303007')
# Rates, foods and sales shown in the log
SHOWN = 12


@dataclass
class LoopDay:
    """What a visit of the loop would do, all keys are of the first star"""
    plan: DayPlan
    names: dict = field(default_factory=dict)
    # [(name, needs, coins)]
    orders: list = field(default_factory=list)
    feed: dict = field(default_factory=dict)
    # [(recipe key, amount)], and what the other modes began instead
    start: list = field(default_factory=list)
    began: list = field(default_factory=list)
    sales: dict = field(default_factory=dict)
    # Materials of the planned recipes that were never read
    blind: list = field(default_factory=list)
    # Ores of a mine that brought nothing for a day
    dry: list = field(default_factory=list)
    catalog: Catalog = field(default_factory=Catalog)
    # What was read, and the hours the table has to last
    stock: dict = field(default_factory=dict)
    hours: float = 0.

    def log(self):
        if self.dry:
            logger.warning(f'[LoopDry] No {", ".join(map(item_name, self.dry))} came in for a day: '
                           f'does a kibo work in the mine?')
        if not self.plan.rate:
            logger.info('[LoopDay] No plan of the day: nothing to make it from was read')
            return
        name = self.names.get
        logger.info(f'[LoopDay] {self.plan.coins:.0f} coins and {self.plan.satiety:.0f} satiety a day')
        logger.attr('LoopSeeds', {name(k): n for k, n in self.plan.seeds.items()})
        if self.plan.lost:
            logger.warning('[LoopLost] Without a kibo: ' + ', '.join(
                f'{HomeBuilding.find(int(b)).cn} {coins:.0f} coins a day' for b, coins in self.plan.lost.items()))
        rates = sorted(self.plan.rate.items(), key=lambda kv: -kv[1])
        logger.attr('LoopRates', {name(k): round(n) for k, n in rates})
        logger.attr('LoopOrders', [(o, coins) for o, _, coins in self.orders])
        logger.attr('LoopFeed', {name(k): n for k, n in self.feed.items()})
        logger.attr('LoopStart', [(name(k), n) for k, n in self.start])
        logger.attr('LoopBegan', [(name(k), n) for k, n in self.began])
        logger.attr('LoopSell', {name(k): f'{r.marked_up} marked up, else {r.usual}'
                                 for k, r in list(self.sales.items())[:SHOWN]})
        logger.attr('LoopBlind', [name(k) for k in self.blind[:SHOWN]])


def week_start(now):
    """
    Returns:
        int: Unix seconds of the last Monday 04:00 of the server
    """
    at = server_now(float(now)) - timedelta(hours=RESET_HOUR)
    monday = at.replace(hour=RESET_HOUR, minute=0, second=0, microsecond=0) - timedelta(days=at.weekday())
    return int(monday.timestamp())


def home_stock(state, now, placed, plots):
    """
    Args:
        state (HomeState):
        now (int): Unix seconds
        placed (dict[int, int]): Stations in use -> how many
        plots (int):

    Returns:
        HomeStock: What the rules can count on, a number in doubt is left out
    """
    counts = {k: state.count(k) for k in state.counts if k.startswith('common_item:')}
    out = HomeStock(stock=by_base({k: n for k, n in counts.items() if n is not None}), plots=plots)
    out.inflow = by_base({k: flow for k in counts if (flow := state.flow(k))})
    out.queue_hours = sum(HomeSeed.find(s).grow_seconds / 3600 * n for s, n in state.seed_queue if s)
    out.table = state.count('satiety') or 0
    out.table_max = state.table_max
    for building in placed:
        station = state.stations.get(building)
        if station is None:
            continue
        out.free[building] = station.free or 0
        if station.until > now:
            out.rows[building] = [(recipe_key(product), amount) for product, amount in station.queue]
    for ident, _, _ in state.board:
        order = HomeOrder.find_or_none(ident)
        if order is not None:
            coins = sum(amount for table, item, amount in order.reward if (table, item) == ('currency', 103))
            out.orders.append((order.cn, by_base({key_of(ref): ref[2] for ref in order.needs}), coins))
    week = week_start(now)
    out.week_hour = (now - week) / 3600
    sold = state.counts.get('sold')
    out.sold = sold.value if sold is not None and sold.time >= week else 0
    return out


def loop_day(state, now, placed, plots, player_level, hours, began=(), keep=None, foods=None):
    """
    Args:
        state (HomeState): Its day plan and credit are updated
        now (int): Unix seconds
        placed (dict[int, int]): Stations in use -> how many
        plots (int): Plots in use, 0 with the farm off
        player_level (int): 星识等级, 0 if unknown
        hours (float): The table has to last, the horizon
        began (Iterable[tuple[str, int]]): (recipe key, amount) this visit started, for the log
        keep (dict[str, int] | None): Amounts not to be used
        foods (Iterable[int] | None): HomeFood ids the player allows on the table, any if None

    Returns:
        LoopDay:
    """
    dry = state.dried_up(MINED)
    if player_level <= 0 or not placed:
        # without the level nobody knows what is unlocked
        return LoopDay(DayPlan(), dry=dry)
    speeds = {b: s.speed for b, s in state.stations.items() if s.speed != 1}
    locked = [key for key, seen in state.locked.items() if now - seen < LOCKED_DAYS * 86400]
    catalog = home_catalog(player_level, placed, speeds, foods=foods, locked=locked, ingredients=False)
    home = home_stock(state, now, placed, plots)
    materials = {item for recipe in catalog.recipes.values() for item, _ in recipe.materials}
    known = len(materials & set(home.stock))

    saved = dict(state.day_plan)
    day = game_days(now, now + 1)[0][0]
    stations = {str(b): n for b, n in sorted(placed.items())}
    # a mine that lost its kibo, or got one, makes another day
    mines = [int(b) for b, (_, cause, _) in sorted(state.empty.items()) if cause == 'worker']
    stations.update({f'empty:{b}': 1 for b in mines})
    if (saved.pop('day', ''), saved.pop('stations', None)) != (day, stations) or known > saved.pop('known', 0):
        plan = day_plan(home, catalog, keep=keep)
        plan.lost = coins_lost(home, catalog, plan, mines, player_level, keep=keep)
        state.day_plan = {'day': day, 'stations': stations, 'known': known, **vars(plan)}
    else:
        saved.pop('known', None)
        plan = DayPlan(**saved)
        # a recipe of an update that is gone
        plan.rate = {k: v for k, v in plan.rate.items() if k in catalog.recipes}
    state.credit = owe(state.credit, plan, (now - state.credit_time) / 3600 if state.credit_time else 0)
    state.credit_time = now

    out = LoopDay(plan, began=list(began), dry=dry)
    ready, held = pick_orders(home)
    out.orders = ready
    for item, amount in (keep or {}).items():
        held[item] = held.get(item, 0) + amount
    out.feed = food_to_lay(home, catalog, plan, hours)
    out.sales = sale_rules(home, catalog, plan, held)
    out.catalog, out.stock, out.hours = catalog, home.stock, hours
    out.start = rows_to_start(home, catalog, plan, state.credit, LEAD_HOURS,
                              first=food_to_make(home, catalog, plan, hours))
    made = {recipe.output for recipe in catalog.recipes.values()}
    wanted = {item for k in plan.rate for item, _ in catalog.recipes[k].materials}
    out.blind = sorted(i for i in wanted | (materials - made) if i not in home.stock and i.startswith('common_item:'))
    out.names = {k: item_name(r.output) for k, r in catalog.recipes.items()}
    out.names.update({k: item_name(k) for k in materials | made | set(home.stock) | set(catalog.crops)})
    return out


def item_name(key):
    _, _, ident = base_key(key).partition(':')
    item = Item.find_or_none(int(ident)) if ident.isdecimal() else None
    return item.cn if item is not None else key
