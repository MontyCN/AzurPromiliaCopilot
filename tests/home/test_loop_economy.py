"""
The day plan of 家园循环模式: the catalog of the game data, the linear program and the rules of a visit.
"""
from datetime import datetime

import numpy as np
import pytest

from module.base.server_day import SERVER_TZ
from tasks.home.loop.catalog import (
    Catalog, Crop, Recipe, base_key, by_base, home_catalog, order_demand, recipe_key, seed_crops, station_speed)
from tasks.home.loop.day import loop_day, week_start
from tasks.home.loop.economy import (
    DayPlan, HomeStock, SaleRule, day_plan, food_to_lay, food_to_make, owe, pick_orders, rows_to_start, sale_rules,
    simplex)
from tasks.home.loop.state import HomeState

HOUR = 3600
T = int(datetime(2026, 12, 23, 12, tzinfo=SERVER_TZ).timestamp())
POT, FURNACE, WORKSHOP = 10001, 2004, 2023
WHEAT, BISCUIT, SOUP, ORE, INGOT, TOY = 'wheat', 'biscuit', 'soup', 'ore', 'ingot', 'toy'
PLACED = {1000: 2, 2004: 2, 2007: 2, 2008: 2, 2009: 1, 2014: 1, 2020: 1, 2021: 1, 2022: 1, 2023: 1, 2027: 1, 10001: 2}


def recipe(key, output, materials, building, seconds, satiety, limit=100):
    return Recipe(key=key, product=0, output=output, amount=1, materials=materials, building=building,
                  seconds=seconds, satiety=satiety, limit=limit, extra=0.)


@pytest.fixture
def small():
    """One pot, one furnace, one workshop"""
    return Catalog(
        recipes={'b': recipe('b', BISCUIT, ((WHEAT, 4),), POT, 10, 2, 50),
                 'i': recipe('i', INGOT, ((ORE, 5),), FURNACE, 5, 3, 500),
                 't': recipe('t', TOY, ((INGOT, 2),), WORKSHOP, 20, 8)},
        buildings={POT: 1, FURNACE: 1, WORKSHOP: 1},
        crops={WHEAT: Crop(WHEAT, 1, 250, 1, .4, 7)},
        price={TOY: 100, ORE: 1}, chance={TOY: .3}, foods={BISCUIT: 50, SOUP: 100},
        demand={TOY: 60, ORE: 100}, senior={TOY: 60})


PLAN = DayPlan(rate={'b': 48, 'i': 240, 't': 120}, feed={BISCUIT: 48}, satiety=4800)


def order(name, amount, coins):
    return name, {TOY: amount}, coins


class TestCatalog:
    def test_stars_are_one_good(self):
        assert base_key('common_item:400103') == 'common_item:400101'
        assert by_base({'common_item:400101': 5, 'common_item:400102': 7, 'currency:103': 1}) == {
            'common_item:400101': 12, 'currency:103': 1}
        # 卓越 dish and flour, a good without stars
        assert recipe_key(9100103) == '9100101'
        assert recipe_key(400102) == '400101'
        assert recipe_key(800017) == '800017'

    def test_level_opens_recipes(self):
        low, high = home_catalog(15, PLACED), home_catalog(55, PLACED)
        assert set(low.recipes) < set(high.recipes)
        # 彩窗装饰, 260000 coins an order
        assert '800017' in high.recipes and '800017' not in low.recipes
        assert high.recipes['800017'].building == WORKSHOP
        assert high.senior[high.recipes['800017'].output] == 23

    def test_no_particles(self):
        # the element particles are the player's
        for item in home_catalog(55, PLACED).recipes.values():
            assert not any(key.startswith('currency') for key, _ in item.materials), item

    def test_measured_speed(self):
        usual = home_catalog(55, PLACED).recipes['800017'].seconds
        assert home_catalog(55, PLACED, {WORKSHOP: .25}).recipes['800017'].seconds < usual
        assert station_speed(FURNACE, 55) < station_speed(FURNACE, 20)

    def test_missing_station(self):
        assert not any(r.building == WORKSHOP for r in home_catalog(55, {1000: 1, 2004: 1}).recipes.values())

    def test_wild_fruit_is_no_food(self):
        # it gives 1, and 500 of them are an order
        assert min(home_catalog(55, PLACED).foods.values()) >= 5

    def test_only_allowed_foods(self):
        assert set(home_catalog(55, PLACED, foods=[9002901, 9002902]).foods) == {'common_item:9002901'}
        assert home_catalog(55, PLACED, foods=[]).foods == {}

    def test_locked(self):
        assert '800017' not in home_catalog(55, PLACED, locked=['800017']).recipes

    def test_crops(self):
        crops = seed_crops(55)
        assert len(crops) == 12
        wheat = crops['common_item:400101']
        assert wheat.seeds == 250 and wheat.cost == 1
        # a bought seed comes back now and then: more than the 4 of one harvest
        assert 6 < wheat.crops < 9
        assert set(seed_crops(5)) < set(crops)

    def test_demand_of_the_level(self):
        assert order_demand(20, tier=3) != order_demand(55, tier=3)
        assert len(order_demand(55, tier=3)) == 4


class TestProgram:
    def test_simplex(self):
        # max 3x + 5y, x <= 4, 2y <= 12, 3x + 2y <= 18: 36 at (2, 6)
        units, worth = simplex(np.array([3., 5.]), np.array([[1., 0.], [0., 2.], [3., 2.]]), np.array([4., 12., 18.]))
        assert units == pytest.approx([2, 6], abs=1e-4)

    def test_without_limit(self):
        with pytest.raises(ValueError):
            simplex(np.array([1.]), np.array([[-1.]]), np.array([1.]))

    def test_small_home(self, small):
        plan = day_plan(HomeStock(inflow={ORE: 1000}, plots=10), small)
        # every ore an ingot, every two ingots a toy; an order and a half of them lies ready
        assert plan.rate['i'] == pytest.approx(200, abs=1)
        assert plan.rate['t'] == pytest.approx(100, abs=1)
        assert plan.satiety > 85 * 24 and plan.seeds[WHEAT] > 0 and plan.feed[BISCUIT] > 0

    def test_nothing_read(self, small):
        # only the toys the 高级 orders may ask for are wanted, they start when there is something to make them of
        plan = day_plan(HomeStock(), small)
        assert plan.seeds == {} and plan.rate == {'t': 90} and plan.coins == pytest.approx(0, abs=1)
        assert rows_to_start(HomeStock(free={WORKSHOP: 4}), small, plan, {'t': 90}, 12) == []

    @pytest.mark.parametrize('level, coins', [(15, 100000), (30, 300000), (55, 500000)])
    def test_real_homes(self, level, coins):
        # 软木, 风铜矿 and 尘石 as staffed places bring them
        inflow = dict.fromkeys(('common_item:300000', 'common_item:303000', 'common_item:301000'), 8000)
        catalog = home_catalog(level, PLACED)
        ores = {item for r in catalog.recipes.values() for item, _ in r.materials
                if catalog.maker(item) is None and item not in catalog.crops}
        plan = day_plan(HomeStock(inflow={**dict.fromkeys(ores, 1000), **inflow}, plots=80), catalog)
        assert plan.coins > coins
        # nothing is planned above the time of its station
        used = {}
        for key, rate in plan.rate.items():
            item = catalog.recipes[key]
            used[item.building] = used.get(item.building, 0) + rate * item.seconds
        assert all(seconds <= 86400 * PLACED[b] * 1.05 for b, seconds in used.items())
        assert all(n <= catalog.crops[k].seeds for k, n in plan.seeds.items())


class TestVisit:
    def test_best_paid_order_first(self):
        ready, held = pick_orders(HomeStock(stock={TOY: 60}, orders=[order('a', 10, 18000), order('b', 60, 260000)]))
        assert [o[0] for o in ready] == ['b'] and held == {TOY: 10}

    def test_goods_wait_for_the_better_order(self):
        ready, held = pick_orders(HomeStock(stock={TOY: 50}, orders=[order('a', 10, 18000), order('b', 60, 260000)]))
        assert not ready and held == {TOY: 70}

    def test_food(self, small):
        home = HomeStock(stock={BISCUIT: 500, SOUP: 9}, table_max=30000)
        # 4800 a day over 12 h; 汤 is not in the plan
        assert food_to_lay(home, small, PLAN, 12) == {BISCUIT: 48}
        home.table = 2400
        assert food_to_lay(home, small, PLAN, 12) == {}
        home.table, home.table_max = 0, 1000
        assert food_to_lay(home, small, PLAN, 12) == {BISCUIT: 20}

    def test_sale(self, small):
        # one order's worth stays, seven days of 120 wait for a marked-up day
        assert sale_rules(HomeStock(stock={TOY: 500}), small, PLAN) == {TOY: SaleRule(440, 0)}
        assert sale_rules(HomeStock(stock={TOY: 1000}), small, PLAN) == {TOY: SaleRule(940, 100)}
        # the week ends
        assert sale_rules(HomeStock(stock={TOY: 500}, week_hour=155), small, PLAN) == {TOY: SaleRule(440, 440)}
        assert sale_rules(HomeStock(stock={TOY: 500}), small, PLAN, held={TOY: 499}) == {TOY: SaleRule(1, 0)}
        # a material and a food are not sold
        assert sale_rules(HomeStock(stock={INGOT: 999, BISCUIT: 999}), small, PLAN) == {}

    def test_furthest_behind_first(self, small):
        home = HomeStock(stock={WHEAT: 400, ORE: 1000, INGOT: 40}, free={POT: 4, FURNACE: 4, WORKSHOP: 4})
        got = rows_to_start(home, small, PLAN, {'i': 120}, 6)
        assert got[0] == ('i', 180)
        # 40 ingots are 20 toys
        assert sorted(got[1:]) == [('b', 12), ('t', 20)]

    def test_order_chain_first(self, small):
        home = HomeStock(stock={ORE: 1000, INGOT: 40}, free={FURNACE: 4, WORKSHOP: 4},
                         orders=[order('b', 60, 260000)])
        assert rows_to_start(home, small, DayPlan(), {}, 6) == [('t', 20), ('i', 80)]

    def test_food_before_orders(self, small):
        home = HomeStock(stock={WHEAT: 120, INGOT: 200}, free={POT: 1, WORKSHOP: 4}, table_max=30000,
                         orders=[order('b', 60, 260000)])
        first = food_to_make(home, small, PLAN, 12)
        assert first == {'b': 48}
        # wheat for 30 of them
        assert rows_to_start(home, small, PLAN, {}, 1, first=first)[:2] == [('b', 30), ('t', 60)]
        home.stock[BISCUIT] = 48
        assert food_to_make(home, small, PLAN, 12) == {}

    def test_full_rows(self, small):
        home = HomeStock(stock={ORE: 1000}, free={FURNACE: 0}, rows={FURNACE: [('i', 9)] * 4})
        assert rows_to_start(home, small, PLAN, {'i': 240}, 6) == []

    def test_owe(self):
        credit = owe({}, PLAN, 6)
        assert credit['i'] == 60
        assert owe(credit, PLAN, 0, [('i', 180), ('gone', 5)])['i'] == -120
        # a day at most after a long absence
        assert owe({}, PLAN, 72)['i'] == 240


class TestDay:
    def visit(self, state, now=T, level=55):
        return loop_day(state, now, PLACED, 80, level, 12)

    def test_level_unknown(self, tmp_path):
        state = HomeState('test', folder=str(tmp_path))
        day = self.visit(state, level=0)
        assert day.plan.rate == {} and state.day_plan == {}
        day.log()

    def test_once_a_day(self, tmp_path):
        state = HomeState('test', folder=str(tmp_path))
        state.note_count('common_item:301000', 5000, now=T)
        for building in PLACED:
            state.note_rows(building, [], 4, now=T)
        first = self.visit(state)
        assert first.plan.seeds and first.names
        first.log()
        state.save()
        # the plan is kept over the day and a restart, what was started counts
        state = HomeState('test', folder=str(tmp_path))
        key = max(first.plan.rate, key=first.plan.rate.get)
        state.credit[key] -= 40
        later = self.visit(state, now=T + 2 * HOUR)
        assert later.plan.rate == first.plan.rate
        assert state.credit[key] == pytest.approx(min(first.plan.rate[key] / 12, first.plan.rate[key]) - 40, abs=1)
        # a new day, a new plan
        state.note_count('common_item:301000', 3000, now=T + 20 * HOUR)
        self.visit(state, now=T + 20 * HOUR)
        assert state.day_plan['day'] == '2026-12-24'

    def test_week(self):
        # Wednesday 12-23: the week began on Monday 04:00
        assert week_start(T) == int(datetime(2026, 12, 21, 4, tzinfo=SERVER_TZ).timestamp())
        before = datetime(2026, 12, 21, 3, tzinfo=SERVER_TZ).timestamp()
        assert week_start(before) == int(datetime(2026, 12, 14, 4, tzinfo=SERVER_TZ).timestamp())


def test_mined_are_the_four_ores():
    # two of the ids named no item until 12-22: a 空铁矿场 without a kibo was never warned about
    from tasks.home.loop.day import MINED, item_name
    assert [item_name(key) for key in MINED] == ['风铜矿', '闪锡矿', '镜铁矿', '空铁矿']


def test_every_key_of_the_loop_is_an_item():
    import re
    from pathlib import Path

    from tasks.item.keywords import Item
    folder = Path(__file__).parents[2] / 'tasks/home/loop'
    keys = {key for file in folder.glob('*.py') for key in re.findall(r"common_item:(\d+)", file.read_text('utf-8'))}
    assert keys and not [key for key in keys if Item.find_or_none(int(key)) is None]
