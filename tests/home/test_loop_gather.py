"""
The places without a queue in the plan of 家园循环模式: a mine without a kibo, the ranch, the hatcheries, and the plan
beside what the homestead earned.
"""
from datetime import datetime
from types import SimpleNamespace

import pytest

from module.base.server_day import SERVER_TZ, server_day
from tasks.home.keywords import HomeBuilding
from tasks.home.loop.catalog import home_catalog
from tasks.home.loop.daily import HomeDaily
from tasks.home.loop.day import loop_day
from tasks.home.loop.economy import HomeStock, day_plan
from tasks.home.loop.gather import (
    coins_lost, gathering, gathering_day, gathering_placed, labour_gaps, main_good, ranch_worth)
from tasks.home.loop.plan import loop_plan
from tasks.home.loop.state import HomeState

HOUR = 3600
T = int(datetime(2026, 12, 23, 12, tzinfo=SERVER_TZ).timestamp())
IRON_MINE, TIN_MINE, ORCHARD, ALTAR, HATCHERY = 13013, 13011, 13001, 13004, 3023
IRON_ORE = 'common_item:303007'
PLACED = {1000: 2, 2004: 2, 2007: 2, 2008: 2, 2009: 1, 2014: 1, 2020: 1, 2021: 1, 2022: 1, 2023: 1, 2027: 1, 10001: 2}


@pytest.fixture
def state(tmp_path):
    return HomeState('test', folder=str(tmp_path))


class TestGathering:
    def test_goods(self):
        assert set(gathering()) == {13001, 13002, 13003, 13004, 13005, 13011, 13012, 13013}
        assert main_good(IRON_MINE) == IRON_ORE
        # particles only
        assert main_good(ALTAR) == '' and gathering_day(ALTAR, 55) == {}

    def test_speed(self):
        base = gathering()[IRON_MINE][IRON_ORE]
        low, high = gathering_day(IRON_MINE, 5)[IRON_ORE], gathering_day(IRON_MINE, 55)[IRON_ORE]
        # 采矿工具改良 I, 作坊丰产 I and II are learned at 55, 采矿工具改良 II at 60
        assert base < low and high == pytest.approx(low * 1.05 ** 3)
        assert gathering_day(IRON_MINE, 55, score=80)[IRON_ORE] > high

    def test_measured(self):
        # 闪锡矿场 brought 1987 to 1989 a day at 星识等级 55 with its field stations and a kibo of 31 (12-15 to 12-22)
        ore = gathering_day(TIN_MINE, 55, score=31)['common_item:303001']
        assert 0.7 * 1988 < ore < 1988

    def test_placed(self):
        assert gathering_placed([IRON_MINE, 2020, ORCHARD, ORCHARD]) == [ORCHARD, IRON_MINE]


class TestLost:
    def home(self, **stock):
        catalog = home_catalog(55, PLACED)
        ores = {item for r in catalog.recipes.values() for item, _ in r.materials
                if catalog.maker(item) is None and item not in catalog.crops}
        inflow = {ore: 1500 for ore in ores if ore != IRON_ORE}
        return HomeStock(inflow=inflow, plots=80), catalog

    def test_an_empty_mine_costs_coins(self):
        home, catalog = self.home()
        plan = day_plan(home, catalog)
        lost = coins_lost(home, catalog, plan, [IRON_MINE], 55)
        assert lost[str(IRON_MINE)] > 20000
        # the one row that is missing is worth something, what there is plenty of is not
        assert plan.worth[IRON_ORE] > 0

    def test_ranch(self):
        home, catalog = self.home()
        rows = ranch_worth(day_plan(home, catalog))
        coins = [c for _, c in rows]
        assert coins == sorted(coins, reverse=True)
        assert ranch_worth(SimpleNamespace(worth={})) == []


class TestLabour:
    def test_gaps(self):
        buildings = [HomeBuilding.find(b) for b in (13002, 13011, 13012, 13013, 13003, ORCHARD)]
        short, spare = labour_gaps(buildings, {7: 4, 3: 4, 5: 8})
        assert short[7] == (4, 5)
        assert spare[3] == (4, 1) and spare[5][0] == 8
        assert labour_gaps(buildings, {}) == ({}, {})


class TestOutlook:
    def test_empty_places(self, state):
        state.note_empty(IRON_MINE, 'worker', IRON_ORE, now=T - 5 * HOUR)
        # seen again: it stands still since the first time
        state.note_empty(IRON_MINE, 'worker', IRON_ORE, now=T)
        state.save()
        plan = loop_plan(state, T)
        row = next(o for o in plan.outlooks if o.building == IRON_MINE)
        assert (row.until, row.cause, row.stops_by) == (T - 5 * HOUR, 'worker', IRON_ORE)
        # no panel of a mine is asked for
        assert not any(name.startswith('station:') for name in plan.unread)
        state.note_empty(IRON_MINE)
        assert loop_plan(state, T).outlooks == []

    def test_a_kibo_in_the_mine_makes_another_plan(self, state):
        state.note_count('common_item:301000', 5000, now=T)
        state.note_empty(IRON_MINE, 'worker', IRON_ORE, now=T)
        day = loop_day(state, T, PLACED, 80, 55, 12)
        assert str(IRON_MINE) in day.plan.lost
        day.log()
        # kept over the day
        assert str(IRON_MINE) in loop_day(state, T + HOUR, PLACED, 80, 55, 12).plan.lost
        state.note_empty(IRON_MINE)
        assert loop_day(state, T + 2 * HOUR, PLACED, 80, 55, 12).plan.lost == {}


class TestNotes:
    def main(self, state, tmp_path, monkeypatch, record):
        from tasks.home.loop import notes
        main = notes.HomeLoopNotes()
        main.loop_state = state
        main.config = SimpleNamespace(config_name='test')
        main.loop_slots = lambda: [IRON_MINE, TIN_MINE, 2020]
        monkeypatch.setattr(notes, 'ConfigFile', lambda config, name: SimpleNamespace(load=lambda: record))
        return main

    def test_mines(self, state, tmp_path, monkeypatch):
        record = {'watched': server_day(), 'unstaffed': ['空铁矿场']}
        main = self.main(state, tmp_path, monkeypatch, record)
        main.loop_mines()
        assert set(state.empty) == {str(IRON_MINE)}
        # a look of yesterday says nothing new
        record.update(watched='2026-12-01', unstaffed=[])
        main.loop_mines()
        assert set(state.empty) == {str(IRON_MINE)}
        record['watched'] = server_day()
        main.loop_mines()
        assert state.empty == {}

    @pytest.mark.parametrize('busy, eggs_out, cards_out, incubate, cause', [
        (0, True, False, True, 'egg'), (0, False, True, True, 'card'), (2, True, False, True, None),
        (0, True, False, False, None), (0, False, False, True, None)])
    def test_hatcheries(self, state, busy, eggs_out, cards_out, incubate, cause):
        from tasks.home.loop.notes import HomeLoopNotes

        class Hatch:
            hatch_eggs_out, hatch_cards_out = eggs_out, cards_out

            def hatch_tiles(self):
                return [('tile', '空闲中')]

            def hatchery_visit(self, tile):
                return 0, 3, busy, ''

            def hatch(self):
                for tile, _ in self.hatch_tiles():
                    self.hatchery_visit(tile)
                return 0

        class Task(HomeLoopNotes, Hatch):
            pass

        main = Task()
        main.config = SimpleNamespace(HomeHatch=SimpleNamespace(Incubate=incubate))
        assert main.hatch() == 0
        main.loop_state = state
        assert main.hatch() == 0
        assert state.empty.get(str(HATCHERY), [None, None])[1] == cause


def test_plan_beside_the_income(tmp_path):
    daily = HomeDaily('test', folder=str(tmp_path))
    before = {IRON_MINE: ('空铁矿场', T, 'worker', IRON_ORE)}
    daily.count(T, before, planned=1200000)
    # the hours of a day that was watched from noon on only
    daily.count(T + 6 * HOUR, before, income=300000, planned=1200000)
    day = daily.days['2026-12-23']
    assert (day['hours'], day['planned'], day['income']) == (6.0, 300000, 300000)
    assert day['stations'][str(IRON_MINE)] == {
        'name': '空铁矿场', 'stopped_h': 6.0, 'causes': {'worker': 6.0}, 'lacks': {IRON_ORE: 6.0}}
