"""
The day plan of 家园循环模式: how many of what the homestead makes a day for the most coins, and what a visit does for
it. Pure functions over the catalog (tasks/home/loop/catalog.py) and what was read; every amount is under the key of
the first star.

The rates are a linear program: plot hours, seconds and rows of the stations, crops and ores that come in and the
satiety the crafts use are what a day has, the sales are what it is for. The numbers of the rules (buffers, hold days)
come from a simulation of three homes over two weeks with the visits of 12-15 to 12-22.
"""
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import numpy as np

# Satiety an hour the stations use without crafts
BASE_SATIETY = 85
# What a satiety is worth to the stations, coins: without food they work 40 % of the bonus of their kibo
SATIETY_WORTH = 40
# Part of the day a station and a plot can work
STATION_USE, PLOT_USE = 0.95, 0.97
# A stock above the orders' share is used up over this many days, and goods wait this long for a marked-up day
HOLD_DAYS = 7
# Visits a day the rows are planned for
VISITS = 6
# Marked up +35 %
MARKUP = 0.35
# Orders' worth of 高级 goods that lie ready
SENIOR_READY = 1.5
# Hours before Monday 04:00 the goods that waited are sold too, if the weekly cap has room
WEEK_END = 18
WEEK_HOURS = 168
# Open orders whose chains are started first
ORDERS_FIRST = 4


@dataclass
class DayPlan:
    """Amounts a day"""
    # Recipe key -> pieces
    rate: dict = field(default_factory=dict)
    # crop key -> seeds to buy, the ones with the most plot hours first
    seeds: dict = field(default_factory=dict)
    # key -> pieces eaten / bought
    feed: dict = field(default_factory=dict)
    buy: dict = field(default_factory=dict)
    # Satiety and coins a day
    satiety: float = 0.
    coins: float = 0.
    # Item key -> coins one more of it a day would bring
    worth: dict = field(default_factory=dict)
    # HomeBuilding id -> coins a day lost without a kibo in it, see gather.coins_lost()
    lost: dict = field(default_factory=dict)


@dataclass
class HomeStock:
    """What was read, as the rules need it"""
    # key -> amount
    stock: dict = field(default_factory=dict)
    # key -> amount a day that comes in by itself (ores, ranch goods)
    inflow: dict = field(default_factory=dict)
    # Plots placed, plot hours of the seeds in the queue
    plots: int = 0
    queue_hours: float = 0.
    # crop key -> seeds left in the shop today, all of them if not in it
    packs: dict = field(default_factory=dict)
    # key -> ingredients left in the shop this week
    basket: dict = field(default_factory=dict)
    # Satiety on the table and the most it holds
    table: int = 0
    table_max: int = 0
    # HomeBuilding id -> [(recipe key, amount), ...] of the rows, and rows free
    rows: dict = field(default_factory=dict)
    free: dict = field(default_factory=dict)
    # [(name, {key: amount}, coins)]
    orders: list = field(default_factory=list)
    # Coins the week's sales took, hours since Monday 04:00
    sold: int = 0
    week_hour: float = 0.


class Program:
    """max c x, A x <= b, x >= 0 with b >= 0, named rows and columns"""

    def __init__(self):
        # row -> what one more of it is worth, after solve()
        self.worth = {}
        self.limits = {}
        self.columns = []

    def limit(self, row, value):
        self.limits[row] = max(float(value), 0.)

    def column(self, name, coins, uses, most=None):
        """
        Args:
            name (tuple): Unique
            coins (float): A unit
            uses (dict): row -> amount a unit uses, below 0 what it brings
            most (float | None): Units at most
        """
        if most is not None:
            row = ('most', name)
            self.limit(row, most)
            uses = {**uses, row: 1.}
        self.columns.append((name, coins, uses))

    def solve(self):
        """
        Returns:
            dict[tuple, float]: Column -> units
        """
        at = {row: i for i, row in enumerate(self.limits)}
        matrix = np.zeros((len(at), len(self.columns)))
        for j, (_, _, uses) in enumerate(self.columns):
            for row, amount in uses.items():
                matrix[at[row], j] += amount
        scale = np.maximum(np.abs(matrix).max(axis=1, initial=0.), 1e-9)
        units, worth = simplex(np.array([coins for _, coins, _ in self.columns], float), matrix / scale[:, None],
                        np.array(list(self.limits.values()), float) / scale)
        self.worth = {row: float(worth[i] / scale[i]) for row, i in at.items()}
        return {name: float(x) for (name, _, _), x in zip(self.columns, units)}


def simplex(coins, matrix, limits, steps=5000):
    """
    The tableau method, 200 rows of a home take some tens of steps.

    Args:
        coins (np.ndarray): (n,)
        matrix (np.ndarray): (m, n)
        limits (np.ndarray): (m,), none below 0
        steps (int):

    Returns:
        tuple[np.ndarray, np.ndarray]: Units (n,), and what one more of each limit is worth (m,)
    """
    m, n = matrix.shape
    table = np.zeros((m + 1, n + m + 1))
    table[:m, :n] = matrix
    table[:m, n:n + m] = np.eye(m)
    # rows with nothing in them would make it go in circles
    table[:m, -1] = limits + 1e-7 * np.arange(1, m + 1)
    table[-1, :n] = -coins
    basis = np.arange(n, n + m)
    still = 0
    for _ in range(steps):
        costs = table[-1, :-1]
        if costs.min() > -1e-7:
            break
        enter = int(np.argmin(costs)) if still < 50 else int(np.argmax(costs < -1e-7))
        column = table[:m, enter]
        able = column > 1e-9
        if not able.any():
            raise ValueError(f'Home day plan without a limit, column {enter}')
        leave = int(np.argmin(np.where(able, table[:m, -1] / np.where(able, column, 1.), np.inf)))
        before = table[-1, -1]
        table[leave] /= table[leave, enter]
        factor = table[:, enter].copy()
        factor[leave] = 0.
        table -= np.outer(factor, table[leave])
        basis[leave] = enter
        still = still + 1 if table[-1, -1] <= before + 1e-9 else 0
    units = np.zeros(n + m)
    units[basis] = table[:m, -1]
    return np.maximum(units[:n], 0.), np.maximum(table[-1, n:n + m], 0.)


def day_plan(home, catalog, keep=None, hold=HOLD_DAYS):
    """
    What the homestead can turn into the most coins a day.

    Args:
        home (HomeStock):
        catalog (Catalog):
        keep (dict[str, int] | None): Amounts that are not to be used
        hold (int): Days a stock above that is used up over

    Returns:
        DayPlan:
    """
    keep = keep or {}
    program = Program()
    program.limit('plots', home.plots * 24 * PLOT_USE - home.queue_hours / 2)
    program.limit('satiety', 0)
    program.limit('base', BASE_SATIETY * 24)
    have = defaultdict(float, home.inflow)
    for key, amount in home.stock.items():
        have[key] += max(amount - max(catalog.demand.get(key, 0), keep.get(key, 0)), 0) / hold
    for building, count in catalog.buildings.items():
        rows = home_rows(building)
        program.limit(('time', building), 86400 * count * STATION_USE)
        program.limit(('rows', building), rows * count * VISITS)
    for key, crop in catalog.crops.items():
        program.column(('seeds', key), -crop.cost, {'plots': crop.hours, ('item', key): -crop.crops},
                       most=home.packs.get(key, crop.seeds))
        have[key] += 0
    for key, recipe in catalog.recipes.items():
        uses = defaultdict(float, {('time', recipe.building): recipe.seconds, 'satiety': recipe.satiety,
                                   ('rows', recipe.building): 1 / recipe.limit})
        uses['item', recipe.output] -= recipe.yields
        have[recipe.output] += 0
        for item, amount in recipe.materials:
            uses['item', item] += amount
            have[item] += 0
        program.column(('rate', key), 0., uses)
    for item, coins in catalog.shop.items():
        if item in have:
            program.column(('buy', item), -coins, {('item', item): -1.}, most=home.basket.get(item, 999) / 7)
    for item in have:
        program.limit(('item', item), have[item])
        if item in catalog.foods:
            program.column(('feed', item), 0., {('item', item): 1., 'satiety': -catalog.foods[item]})
        if item in catalog.price:
            coins = catalog.price[item] * (1 + MARKUP * catalog.chance.get(item, 0.))
            program.column(('sell', item), coins, {('item', item): 1.})
    program.column(('base', ''), SATIETY_WORTH, {'satiety': 1., 'base': 1.})
    units = program.solve()

    plan = DayPlan()
    coins = {name: c for name, c, _ in program.columns}
    plan.coins = sum(units[name] * coins[name] for name in units if name[0] != 'base')
    parts = {'rate': {}, 'seeds': {}, 'feed': {}, 'buy': {}, 'sell': {}, 'base': {}}
    for (kind, name), amount in units.items():
        if amount > 0.05:
            parts[kind][name] = amount
    plan.rate, plan.feed = parts['rate'], parts['feed']
    plan.worth = {row[1]: round(w, 2) for row, w in program.worth.items() if row[0] == 'item' and w >= 0.01}
    for item, amount in catalog.senior.items():
        maker = catalog.maker(item)
        lack = SENIOR_READY * amount - home.stock.get(item, 0)
        if maker is not None and lack > 0:
            plan.rate[maker.key] = max(plan.rate.get(maker.key, 0.), lack)
    plan.satiety = BASE_SATIETY * 24 + sum(catalog.recipes[k].satiety * v for k, v in plan.rate.items())
    plan.seeds = {k: math.ceil(v - 0.1) for k, v in sorted(
        parts['seeds'].items(), key=lambda kv: -kv[1] * catalog.crops[kv[0]].hours)}
    for item, amount in parts['buy'].items():
        # two days of it lie ready, the shop is a walk
        lack = int(min(2 * amount - home.stock.get(item, 0), home.basket.get(item, 999)))
        if lack > 0:
            plan.buy[item] = lack
    return plan


def home_rows(building):
    from tasks.home.keywords import HomeBuilding
    return HomeBuilding.find(building).queues or 4


def pick_orders(home):
    """
    The best paid orders first; what an open one still needs is held for it.

    Returns:
        tuple[list, dict[str, int]]: Orders to hand in, key -> amount the open ones hold
    """
    stock = Counter(home.stock)
    held = Counter()
    ready = []
    for order in sorted(home.orders, key=lambda o: -o[2]):
        _, needs, _ = order
        if all(stock[item] - held[item] >= amount for item, amount in needs.items()):
            ready.append(order)
            stock.subtract(needs)
        else:
            held.update(needs)
    return ready, dict(held)


def food_to_lay(home, catalog, plan, hours):
    """
    Args:
        home (HomeStock):
        catalog (Catalog):
        plan (DayPlan):
        hours (float): The table has to last

    Returns:
        dict[str, int]: key -> pieces, the ones that sell for the least a satiety first
    """
    want = min(plan.satiety / 24 * hours, home.table_max) - home.table
    foods = [f for f in catalog.foods if f in plan.feed]
    out = {}
    for item in sorted(foods, key=lambda f: catalog.price.get(f, 0) / catalog.foods[f]):
        if want <= 0:
            break
        pieces = int(min(home.stock.get(item, 0), math.ceil(want / catalog.foods[item])))
        if pieces > 0:
            out[item] = pieces
            want -= pieces * catalog.foods[item]
    return out


@dataclass(frozen=True)
class SaleRule:
    """What may go of a good: on a marked-up day, and on another"""
    marked_up: int
    usual: int


def sale_rules(home, catalog, plan, held=None, hold=HOLD_DAYS):
    """
    A marked-up good goes at once, another waits for its day until `hold` days of it lie there or the week ends. What
    recipes and the table use is not sold: a rate of theirs takes it.

    Args:
        home (HomeStock):
        catalog (Catalog):
        plan (DayPlan):
        held (dict[str, int] | None): Of the open orders, see pick_orders(), and of the player's reserves
        hold (int): Days

    Returns:
        dict[str, SaleRule]: key -> pieces, without the goods nothing may go of
    """
    held = held or {}
    used = {item for recipe in catalog.recipes.values() for item, _ in recipe.materials}
    made = defaultdict(float)
    for key, amount in plan.rate.items():
        recipe = catalog.recipes[key]
        made[recipe.output] += amount * recipe.yields
    outputs = {recipe.output for recipe in catalog.recipes.values()}
    out = {}
    for item, stock in home.stock.items():
        if item not in outputs or item in used or item in plan.feed or not catalog.price.get(item):
            continue
        free = int(stock - max(held.get(item, 0), catalog.demand.get(item, 0)))
        if free <= 0:
            continue
        usual = free
        if catalog.chance.get(item) and home.week_hour < WEEK_HOURS - WEEK_END:
            usual = max(int(free - made[item] * hold), 0)
        out[item] = SaleRule(free, usual)
    return out


def food_to_make(home, catalog, plan, hours):
    """
    The food the table lacks for the next hours, whatever the rates say: without it every station slows down.

    Returns:
        dict[str, int]: Recipe key -> pieces, the foods of the plan that give the most for what they sell for
    """
    foods = sorted((f for f in catalog.foods if f in plan.feed),
                   key=lambda f: catalog.price.get(f, 0) / catalog.foods[f])
    want = min(plan.satiety / 24 * hours, home.table_max) - home.table
    want -= sum(home.stock.get(food, 0) * catalog.foods[food] for food in foods)
    out = {}
    for food in foods:
        maker = catalog.maker(food)
        if want <= 0:
            break
        if maker is None:
            continue
        pieces = math.ceil(want / catalog.foods[food] / maker.yields)
        out[maker.key] = pieces
        # the wheat may not do for all of it, the next food fills the rest
        able = min((home.stock.get(item, 0) // n for item, n in maker.materials), default=pieces)
        want -= min(pieces, able) * maker.yields * catalog.foods[food]
    return out


def rows_to_start(home, catalog, plan, credit, lead, first=None):
    """
    The batches of a visit: the food that lacks, the chains of the best paid open orders, then what is the furthest
    behind its rate.

    Args:
        home (HomeStock):
        catalog (Catalog):
        plan (DayPlan):
        credit (dict[str, float]): Recipe key -> pieces it is behind its rate, see owe()
        lead (float): Hours the rows have to last
        first (dict[str, int] | None): Recipe key -> pieces, see food_to_make()

    Returns:
        list[tuple[str, int]]: (recipe key, pieces) in the order to start them
    """
    stock = Counter(home.stock)
    free = dict(home.free)
    queued = Counter()
    for rows in home.rows.values():
        for key, amount in rows:
            queued[key] += amount
    out = []

    def start(key, amount):
        recipe = catalog.recipes[key]
        amount = min([math.ceil(amount), recipe.limit] + [stock[i] // n for i, n in recipe.materials])
        if amount < 1 or free.get(recipe.building, 0) < 1:
            return 0
        free[recipe.building] -= 1
        queued[key] += amount
        for item, n in recipe.materials:
            stock[item] -= n * amount
        out.append((key, int(amount)))
        return amount

    for key, amount in (first or {}).items():
        start(key, amount - queued[key])
    for _, needs, _ in sorted(home.orders, key=lambda o: -o[2])[:ORDERS_FIRST]:
        # down the chain, at most ore -> ingot -> good -> order
        for _ in range(4):
            deeper = Counter()
            for item, amount in needs.items():
                recipe = catalog.maker(item)
                if recipe is None:
                    continue
                missing = amount - stock[item] - queued[recipe.key] * recipe.yields
                if missing <= 0:
                    continue
                pieces = math.ceil(missing / recipe.yields - 1e-9)
                pieces -= start(recipe.key, pieces)
                for material, n in recipe.materials:
                    deeper[material] += pieces * n
            needs = +deeper
            if not needs:
                break

    begun = Counter()
    late = {key: credit.get(key, 0.) + rate / 24 * lead - queued[key] for key, rate in plan.rate.items()}
    # a material made in the first round is there in the next visit, the rounds are for more rows than one limit
    for _ in range(3):
        for key in sorted(late, key=lambda k: -late[k] / plan.rate[k]):
            behind = late[key] - begun[key]
            if behind >= max(plan.rate[key] / 24, 1):
                begun[key] += start(key, behind)
    return out


def owe(credit, plan, hours, started=()):
    """
    Args:
        credit (dict[str, float]): Recipe key -> pieces it is behind
        plan (DayPlan):
        hours (float): Since the last visit
        started (Iterable[tuple[str, int]]): Batches begun since

    Returns:
        dict[str, float]: The new credit, not more than a day of the rate
    """
    out = {key: min(credit.get(key, 0.) + rate / 24 * hours, rate) for key, rate in plan.rate.items()}
    for key, amount in started:
        if key in out:
            out[key] -= amount
    return out
