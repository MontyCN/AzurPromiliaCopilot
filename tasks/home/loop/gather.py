"""
The places of the homestead that bring goods without a queue, for the plan of 家园循环模式: the gathering buildings
(林果园, the mines, 元素祭坛, 投食点) and the ranch. What one without a kibo costs a day is the day plan with its goods
less the day plan as it is.
"""
from dataclasses import replace
from functools import cache

from tasks.home.advanced_planner import load_advanced_data
from tasks.home.keywords import HomeBuilding
from tasks.home.loop.catalog import SCORE_UNKNOWN, base_key, score_effect, tech_known
from tasks.home.loop.economy import day_plan
from tasks.home.ranch import species_products

# 采矿工具改良 I and II, 作坊丰产 I and II: +5 % each in the mines
MINE_TECHS = (1002301, 1105001, 1002501, 1010401)
MINES = (13002, 13011, 13012, 13013)


@cache
def gathering():
    """
    Returns:
        dict[int, dict[str, float]]: HomeBuilding id -> {item key: amount a day}, its main good first, with a kibo of
            no speed. A building that brings particles only (元素祭坛) has none
    """
    return {int(building): {key: amount for key, amount in goods.items() if key.startswith('common_item:')}
            for building, goods in load_advanced_data()['gathering'].items()}


def gathering_day(building, player_level, score=SCORE_UNKNOWN):
    """
    Args:
        building (int): HomeBuilding id
        player_level (int): 星识等级
        score (int): Of the kibo that would work there

    Returns:
        dict[str, float]: Item key -> amount a day, the field stations not counted
    """
    speed = 1 / (1 - score_effect(score, 'gather_time_reduct'))
    if building in MINES:
        speed *= 1.05 ** sum(tech_known(tech, player_level) for tech in MINE_TECHS)
    return {key: amount * speed for key, amount in gathering().get(building, {}).items()}


def main_good(building):
    """
    Returns:
        str: Key of the good a gathering building is there for, '' if none
    """
    return next(iter(gathering().get(building, {})), '')


def coins_lost(home, catalog, plan, empty, player_level, keep=None):
    """
    Args:
        home (HomeStock):
        catalog (Catalog):
        plan (DayPlan): With the buildings standing still
        empty (Iterable[int]): Gathering buildings without a kibo
        player_level (int):
        keep (dict[str, int] | None): See day_plan()

    Returns:
        dict[str, float]: HomeBuilding id -> coins a day more with a kibo in it, each one alone
    """
    out = {}
    for building in empty:
        inflow = dict(home.inflow)
        for key, amount in gathering_day(building, player_level).items():
            key = base_key(key)
            inflow[key] = inflow.get(key, 0) + amount
        better = day_plan(replace(home, inflow=inflow), catalog, keep=keep)
        # json keys
        out[str(building)] = max(better.coins - plan.coins, 0.)
    return out


def ranch_worth(plan):
    """
    Args:
        plan (DayPlan): With the worth of a piece of each good

    Returns:
        list[tuple[tuple[str, ...], float]]: Goods of a kind of kibo -> coins a day one more of them brings, the most
            first
    """
    out = {}
    for products in species_products().values():
        goods = {f'{table}:{item}': rate for (table, item), rate in products.items()}
        coins = sum(plan.worth.get(base_key(key), 0.) * rate for key, rate in goods.items())
        kind = tuple(sorted(goods))
        out[kind] = max(out.get(kind, 0.), coins)
    return sorted(((kind, coins) for kind, coins in out.items() if coins >= 1), key=lambda row: -row[1])


def labour_gaps(buildings, pool):
    """
    Args:
        buildings (Iterable[HomeBuilding]): On the homestead, once for each copy
        pool (dict[int, int]): Work type -> kibo of the pool that can do it

    Returns:
        tuple[dict[int, tuple[int, int]], dict[int, tuple[int, int]]]: Work types with fewer kibo than places, and with
            more -> (kibo, places). A kibo of two types counts for both, so a spare one may be needed for the other
    """
    from tasks.home.labour import WORK_TYPES, labour_demand
    if not pool:
        return {}, {}
    places = labour_demand(buildings)
    rows = {labor: (pool.get(labor, 0), places.get(labor, 0)) for labor in WORK_TYPES}
    return ({k: v for k, v in rows.items() if v[0] < v[1]}, {k: v for k, v in rows.items() if v[0] > v[1]})


def gathering_placed(slots):
    """
    Args:
        slots (Iterable[int]): HomeBuilding ids

    Returns:
        list[int]: The gathering buildings among them that need a kibo
    """
    return sorted({b for b in slots if b in gathering() and HomeBuilding.find(b).labor_places})
