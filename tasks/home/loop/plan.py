"""
The rules of 家园循环模式: pure functions over the state record (tasks/home/loop/state.py), no device.

For every station: until when does it run, and what stops it first. What a step needs until the horizon is taken out of
the ledger, a later step only sees the rest: food, seeds, workers and rows, orders, sales. The plan of a dry run is
logged and nothing else; the numbers in HomeParams are open until the model of the home (home-model) sets them.
"""
import math
from collections import defaultdict
from dataclasses import dataclass, field
from functools import cache

from tasks.home.keywords import HomeBuilding, HomeProduct, HomeSeed
from tasks.home.loop.state import key_of

# 耕作小屋, the station of the plots
FARM = 2017


@dataclass(frozen=True)
class HomeParams:
    """Open numbers, provisional: the home model replaces them"""
    # Satiety an hour the stations use beside the crafts (68-98 measured over intervals without crafts, 12-15..22)
    drain: float = 100
    # Bounds of the horizon in hours, and the one used while too few visits are known
    horizon: tuple = (8, 24)
    horizon_unknown: float = 12
    # Visits needed to tell a gap
    gaps_known: int = 10
    # Hours between two visits at least
    gap_min: float = 2
    # Harvests a seed brings, the seeds that come back counted
    harvests: float = 1.
    # A reading older than this many hours is asked for again
    young: float = 4


class Ledger:
    """What is in stock and what is spoken for. take() gives a step what is left for it, nobody else gets that"""

    def __init__(self, stock, keep=None):
        """
        Args:
            stock (dict[str, int | None]): key -> amount, None if unknown or in doubt
            keep (dict[str, int] | None): key -> amount no step may use (the event, the reserves of the player)
        """
        self.stock = {k: n for k, n in stock.items() if n is not None}
        self.held = defaultdict(int, keep or {})
        self.taken = defaultdict(dict)

    def spare(self, key):
        """
        Returns:
            int: Amount no step has taken, 0 for one that is unknown
        """
        return max(self.stock.get(key, 0) - self.held[key], 0)

    def take(self, step, key, amount):
        """
        Returns:
            int: What the step got, at most `amount`
        """
        got = max(min(self.spare(key), int(amount)), 0)
        if got:
            self.held[key] += got
            self.taken[step][key] = self.taken[step].get(key, 0) + got
        return got


@dataclass
class Outlook:
    """A station: when it stands still, and why"""
    building: int
    name: str
    # Unix seconds, None if it was never read
    until: 'int | None'
    # food, seed, worker, material, row, order, egg, card, not_visited
    cause: str = 'not_visited'
    # Key of what is missing, 'common_item:303007'
    stops_by: str = ''

    def stopped(self, now):
        return self.until is not None and self.until <= now


@dataclass
class LoopPlan:
    now: int
    horizon: float
    outlooks: list = field(default_factory=list)
    # Satiety: used until the horizon, on the table
    food_need: int = 0
    food_have: 'int | None' = None
    # Unix seconds of the next visit
    next_visit: int = 0
    # reading -> (hours old | None if never read, seconds it takes | None)
    unread: dict = field(default_factory=dict)


def horizon_hours(gaps, params=HomeParams()):
    """
    The hours a visit has to provide for: nine of ten gaps between visits are shorter.

    Args:
        gaps (list[float]): Hours between the last visits

    Returns:
        float:
    """
    if len(gaps) < params.gaps_known:
        return params.horizon_unknown
    gaps = sorted(gaps)
    low, high = params.horizon
    return min(max(gaps[math.ceil(len(gaps) * 0.9) - 1], low), high)


@cache
def station_recipes():
    """
    Returns:
        dict[int, tuple[HomeProduct]]: HomeBuilding id -> the recipes it makes
    """
    out = {}
    for building in HomeBuilding.instances.values():
        if building.production_group and building.queues:
            recipes = tuple(r for r in HomeProduct.all() if building.production_group in r.group)
            if recipes:
                out[building.id] = recipes
    return out


def recipe_missing(recipe, ledger):
    """
    Returns:
        str: Key of the first material there is not one piece of the product for, '' if all are there
    """
    for ref in recipe.materials:
        if ledger.spare(key_of(ref)) < ref[2]:
            return key_of(ref)
    for options in recipe.choices:
        if all(ledger.spare(key_of(ref)) < ref[2] for ref in options):
            return key_of(options[0])
    return ''


def station_cause(recipes, ledger, state, free, player_level=0):
    """
    Why a station stands still once its queue is empty.

    Args:
        recipes (Iterable[HomeProduct]):
        ledger (Ledger):
        state (HomeState):
        free (int | None): Rows free when it was left
        player_level (int): 0 if unknown: recipes that need a level are left out then

    Returns:
        tuple[str, str]: Cause, key of what is missing
    """
    if free == 0:
        return 'row', ''
    recipes = [r for r in recipes if r.player_level <= player_level]
    missing = defaultdict(int)
    for recipe in recipes:
        key = recipe_missing(recipe, ledger)
        if not key:
            # there was work for it
            return 'not_visited', ''
        if state.count(key) is not None:
            missing[key] += 1
    if not missing:
        # nothing of it was ever read, nobody looked
        return 'not_visited', ''
    return 'material', max(sorted(missing), key=missing.get)


def farm_until(queue, plots, read, params=HomeParams()):
    """
    Args:
        queue (list[tuple[int, int]]): (HomeSeed id, count), 0 for a seed not told apart
        plots (int): Plots placed
        read (int): Unix seconds the queue was read

    Returns:
        int | None: Unix seconds the last seed goes into the ground, None if the plots are unknown
    """
    if plots <= 0 or not read:
        return None
    known = [HomeSeed.find(s).grow_seconds for s, _ in queue if s]
    seconds = 0
    for seed, count in queue:
        # a sack not told apart grows as fast as the fastest one there
        grow = HomeSeed.find(seed).grow_seconds if seed else min(known, default=0)
        seconds += grow * count * params.harvests
    return int(read + seconds / plots)


def food_need(state, now, hours, params=HomeParams()):
    """
    Returns:
        int: Satiety used in the next hours: the stations, and the crafts in the queues
    """
    crafts = 0
    for station in state.stations.values():
        if station.until <= now:
            continue
        crafts += sum(_satiety(product) * amount for product, amount in station.queue)
    return int(params.drain * hours + crafts)


def _satiety(product):
    recipe = HomeProduct.find_or_none(product)
    return recipe.satiety if recipe is not None else 0


def loop_plan(state, now, buildings=(), plots=0, player_level=0, reset=None, keep=None, params=HomeParams()):
    """
    Args:
        state (HomeState):
        now (int): Unix seconds
        buildings (Iterable[int]): HomeBuilding ids of the stations that are placed and whose task the player has on
        plots (int): Plots placed, 0 if unknown or the farm is off
        player_level (int): 星识等级, 0 if unknown
        reset (int | None): Unix seconds of the next server reset
        keep (dict[str, int] | None): Amounts no step may use
        params (HomeParams):

    Returns:
        LoopPlan:
    """
    hours = horizon_hours(state.gaps(), params)
    plan = LoopPlan(now=now, horizon=hours)
    ledger = Ledger({k: state.count(k) for k in state.counts}, keep)
    plan.food_need = food_need(state, now, hours, params)
    plan.food_have = state.count('satiety')

    recipes = station_recipes()
    for building in sorted(set(buildings)):
        station = state.stations.get(building)
        name = HomeBuilding.find(building).cn
        if station is None:
            plan.outlooks.append(Outlook(building, name, None))
            continue
        cause, key = 'not_visited', ''
        if building in recipes:
            cause, key = station_cause(recipes[building], ledger, state, station.free, player_level)
        elif station.free == 0:
            cause = 'row'
        plan.outlooks.append(Outlook(building, name, station.until, cause, key))
    for building, (since, cause, key) in state.empty.items():
        plan.outlooks.append(Outlook(int(building), HomeBuilding.find(int(building)).cn, int(since), cause, key))
    if plots > 0:
        until = farm_until(state.seed_queue, plots, state.seed_time, params)
        plan.outlooks.append(Outlook(FARM, HomeBuilding.find(FARM).cn, until, 'seed', ''))
    # the first to stand still first, the ones never read at the end
    plan.outlooks.sort(key=lambda o: (o.until is None, o.until or 0, o.building))

    plan.next_visit = next_visit(plan, hours, reset, params)
    plan.unread = unread(state, now, sorted(set(buildings)), plots, params)
    return plan


def next_visit(plan, hours, reset=None, params=HomeParams()):
    """
    When the first station that still works stands still, not sooner than the smallest gap, not later than the horizon
    and the server reset. One that stands still already does not call: this visit gave it what there was.

    Returns:
        int: Unix seconds
    """
    ends = [o.until for o in plan.outlooks if o.until is not None and o.until > plan.now]
    target = min(ends, default=plan.now + hours * 3600)
    target = min(max(target, plan.now + params.gap_min * 3600), plan.now + hours * 3600)
    if reset is not None and plan.now < reset:
        target = min(target, reset)
    return int(target)


def unread(state, now, buildings, plots, params=HomeParams()):
    """
    Returns:
        dict[str, tuple]: Readings the plan needs that are missing, in doubt or old -> (hours old | None, seconds the
            reading takes | None if never measured)
    """
    times = {'satiety': _read(state, 'satiety'), 'coin': _read(state, 'coin'), 'board': state.board_time}
    if plots > 0:
        times['seeds'] = state.seed_time
    for building in buildings:
        if building != FARM:
            times[f'station:{building}'] = getattr(state.stations.get(building), 'time', 0)
    out = {}
    for name, read in times.items():
        if read and (now - read) / 3600 <= params.young:
            continue
        seconds = state.costs.get(name, (None,))[0]
        out[name] = (round((now - read) / 3600, 1) if read else None, seconds)
    return out


def _read(state, key):
    count = state.counts.get(key)
    return count.time if count is not None and count.doubt is None else 0
