"""
家园循环模式 (tasks/home/loop): the record, the plan rules and the stoppage hours, and that the mode changes nothing.
"""
import time
from datetime import datetime
from types import SimpleNamespace

import pytest

from module.base.server_day import SERVER_TZ, server_day
from tasks.home.loop.daily import HomeDaily, game_days
from tasks.home.loop.plan import (
    HomeParams, Ledger, LoopPlan, Outlook, farm_until, food_need, horizon_hours, loop_plan, next_visit, station_cause,
    station_recipes)
from tasks.home.loop.state import Count, HomeState, fits

HOUR = 3600
T = int(datetime(2026, 12, 22, 12, tzinfo=SERVER_TZ).timestamp())
IRON_ORE, IRON = 'common_item:303007', 'common_item:353005'
SMELTER = 2020


@pytest.fixture
def state(tmp_path):
    return HomeState('test', folder=str(tmp_path))


class TestCounts:
    def test_lost_digit_is_not_used(self, state):
        assert state.note_count('coin', 816982, now=T)
        assert not state.note_count('coin', 81698, now=T + HOUR)
        assert state.count('coin') is None
        # the next read fits the old one: the doubt is gone
        assert state.note_count('coin', 817000, now=T + 2 * HOUR)
        assert state.count('coin') == 817000

    def test_second_read_confirms(self, state):
        # the player spent most of it
        state.note_count(IRON_ORE, 9000, now=T)
        assert not state.note_count(IRON_ORE, 300, now=T + HOUR)
        assert state.note_count(IRON_ORE, 320, now=T + 2 * HOUR)
        assert state.count(IRON_ORE) == 320

    def test_rise_needs_a_source(self):
        last = Count(1000, T)
        assert not fits(last, 10000, 4)
        assert fits(last, 10000, 4, due=9000)
        assert fits(last, 1300, 4, flow=1200)
        assert not fits(last, 3000, 4, flow=1200)
        assert not fits(last, -1, 4)

    def test_rounded_count(self, state):
        # 1.5万 and 1.6万 are 15000 and 16000: no 1000 came in for sure
        state.note_count(IRON_ORE, 15000, now=T, comes=True)
        assert state.note_count(IRON_ORE, 16000, now=T + 12 * HOUR, comes=True)
        assert state.flow(IRON_ORE) is None

    def test_own_use_is_no_drop(self, state):
        state.note_count(IRON_ORE, 1000, now=T)
        state.note_used(IRON_ORE, 990)
        assert state.note_count(IRON_ORE, 10, now=T + 60)
        assert state.count(IRON_ORE) == 10

    def test_flow_of_ore_used_every_visit(self, state):
        state.note_count(IRON_ORE, 0, now=T)
        for visit in range(1, 7):
            assert state.note_count(IRON_ORE, 40, now=T + 4 * HOUR * visit, comes=True)
            state.note_used(IRON_ORE, 40)
        assert state.flow(IRON_ORE) == 240

    def test_own_batch_is_no_inflow(self, state):
        # 坚岩 from the mine and from 元素石炉: only what the batch does not explain came in
        rock = 'common_item:301001'
        state.note_count(rock, 1000, now=T, comes=True)
        state.note_started(2009, 305001, 100, 10, now=T)
        assert state.note_count(rock, 1410, now=T + 12 * HOUR, comes=True)
        assert state.flow(rock) == 600
        assert state.pending == {}
        # what the visit logs of the mine
        assert state.came[rock] == (300, 12.)

    def test_dry_mine(self, state):
        copper = 'common_item:303000'
        for visit in range(5):
            state.note_count(IRON_ORE, 40, now=T + 8 * HOUR * visit, comes=True)
            state.note_count(copper, 40 + 100 * visit, now=T + 8 * HOUR * visit, comes=True)
        assert state.dried_up([IRON_ORE, copper, 'common_item:303001']) == [IRON_ORE]
        # not watched long enough
        assert state.dried_up([IRON_ORE], hours=48) == []

    def test_saved(self, tmp_path, state):
        state.note_count('coin', 5, now=T)
        state.note_started(SMELTER, 303005, 10, 20, now=T)
        state.note_seeds([(1, 200)], 9, now=T)
        state.note_board([(1105063, [3], [23])], now=T)
        state.note_visit(T)
        state.save()
        again = HomeState('test', folder=str(tmp_path))
        assert again.count('coin') == 5
        assert again.stations[SMELTER].until == T + 200
        assert again.seed_queue == [(1, 200)] and again.seed_free == 9
        assert again.board == [(1105063, [3], [23])]


class TestStations:
    def test_rows_run_one_after_the_other(self, state):
        state.note_started(SMELTER, 303005, 100, 10, now=T)
        state.note_started(SMELTER, 303005, 50, 10, now=T)
        assert state.stations[SMELTER].until == T + 1500
        # the waiting row reads as a minute: the end counted stays
        state.note_rows(SMELTER, [990, 60], 4, now=T + 10)
        assert state.stations[SMELTER].until == T + 1500
        assert state.stations[SMELTER].free == 2
        state.note_rows(SMELTER, [], 4, now=T + 2000)
        assert state.stations[SMELTER].until == T + 1500

    def test_speed_of_the_kibo(self, state):
        state.note_started(SMELTER, 303005, 100, 10, now=T)
        state.note_rows(SMELTER, [400], 4, now=T)
        assert state.stations[SMELTER].speed == 0.4
        assert state.stations[SMELTER].until == T + 400
        state.note_started(SMELTER, 303005, 100, 10, now=T + 500)
        assert state.stations[SMELTER].until == T + 900

    def test_visits(self, state):
        for hours in (0, 0.1, 4, 4.2, 12):
            state.note_visit(T + int(hours * HOUR))
        assert [round(g, 1) for g in state.gaps()] == [4.1, 7.8]


class TestRules:
    def test_ledger_order(self):
        ledger = Ledger({IRON_ORE: 100, 'seed:1': None}, keep={IRON_ORE: 5})
        assert ledger.take('food', IRON_ORE, 60) == 60
        assert ledger.take('orders', IRON_ORE, 60) == 35
        assert ledger.take('sales', IRON_ORE, 1) == 0
        # an amount in doubt is nothing to spend
        assert ledger.spare('seed:1') == 0

    def test_horizon(self):
        assert horizon_hours([]) == 12
        assert horizon_hours([4] * 20) == 8
        assert horizon_hours([4] * 17 + [10, 15, 40]) == 10
        assert horizon_hours([60] * 20) == 24

    def test_cause(self, state):
        recipes = [r for r in station_recipes()[SMELTER] if r.cn == '空铁锭']
        ledger = Ledger({IRON_ORE: 2})
        # the ore was never read: nobody looked
        assert station_cause(recipes, ledger, state, 4, 60)[0] == 'not_visited'
        state.note_count(IRON_ORE, 2, now=T)
        assert station_cause(recipes, ledger, state, 4, 60) == ('material', IRON_ORE)
        stocked = Ledger({key: 5000 for key in (IRON_ORE, 'common_item:350006', 'common_item:300000')})
        assert station_cause(recipes, stocked, state, 4, 60)[0] == 'not_visited'
        assert station_cause(recipes, stocked, state, 0, 60) == ('row', '')

    def test_farm(self):
        # 368 金麦 of 15 min on 92 plots
        assert farm_until([(1, 368)], 92, T) == T + 4 * 900
        assert farm_until([(1, 184), (0, 184)], 92, T) == T + 4 * 900
        assert farm_until([(1, 368)], 0, T) is None
        assert farm_until([], 92, T) == T

    def test_food(self, state):
        assert food_need(state, T, 10) == 1000
        product = station_recipes()[SMELTER][0]
        state.note_started(SMELTER, product.id, 200, 60, now=T)
        assert food_need(state, T, 10) == 1000 + 200 * product.satiety

    def test_next_visit(self):
        def plan(*hours):
            return LoopPlan(now=T, horizon=12, outlooks=[
                Outlook(i, '', None if h is None else T + int(h * HOUR)) for i, h in enumerate(hours)])
        assert next_visit(plan(5, 9), 12) == T + 5 * HOUR
        # one that ends at once waits for the smallest gap, one that stands still does not call
        assert next_visit(plan(0.1, 9), 12) == T + 2 * HOUR
        assert next_visit(plan(-3, None), 12) == T + 12 * HOUR
        assert next_visit(plan(9), 12, reset=T + 3 * HOUR) == T + 3 * HOUR

    def test_plan(self, state):
        state.note_count('satiety', 1800, now=T)
        state.note_rows(SMELTER, [], 4, now=T)
        state.note_started(2004, 303001, 100, 60, now=T)
        state.note_cost('board', 14)
        plan = loop_plan(state, T, buildings=[SMELTER, 2004, 2021], plots=92, player_level=55)
        assert [o.name for o in plan.outlooks] == ['熔炼铺', '熔炉', '耕作小屋', '制革铺']
        assert plan.outlooks[0].stopped(T) and not plan.outlooks[1].stopped(T)
        assert plan.food_have == 1800
        assert plan.unread['board'] == (None, 14)
        assert 'satiety' not in plan.unread and 'seeds' in plan.unread and 'station:2021' in plan.unread

    def test_new_home(self, state):
        # nothing built, nothing read, the level unknown
        plan = loop_plan(state, T)
        assert plan.outlooks == []
        assert plan.next_visit == T + HomeParams().horizon_unknown * HOUR


class TestDaily:
    def test_game_day(self):
        start = datetime(2026, 12, 22, 2, tzinfo=SERVER_TZ).timestamp()
        assert game_days(start, start + 5 * HOUR) == [('2026-12-21', 2.0), ('2026-12-22', 3.0)]
        assert game_days(start, start) == []

    @pytest.mark.skipif(not hasattr(time, 'tzset'), reason='the clock of the process can not be set')
    @pytest.mark.parametrize('zone', ['UTC', 'Asia/Shanghai', 'Asia/Tokyo', 'America/Los_Angeles'])
    def test_clock_of_the_server(self, zone, monkeypatch):
        # 04:00 of the server is 05:00 in Tokyo and the day before in Los Angeles: every PC counts the same day
        from tasks.home.loop.day import week_start
        from tasks.home.loop.notes import next_reset
        reset = int(datetime(2026, 12, 21, 4, tzinfo=SERVER_TZ).timestamp())
        monkeypatch.setenv('TZ', zone)
        time.tzset()
        try:
            assert game_days(reset - HOUR, reset + 2 * HOUR) == [('2026-12-20', 1.0), ('2026-12-21', 2.0)]
            for at in (reset - 1, reset, reset + 5 * HOUR):
                assert game_days(at, at + 1)[0][0] == server_day(at)
            assert week_start(reset - 1) == reset - 7 * 24 * HOUR and week_start(reset) == reset
            assert next_reset(reset - 1) == reset and next_reset(reset) == reset + 24 * HOUR
        finally:
            monkeypatch.undo()
            time.tzset()

    def test_hours(self, tmp_path):
        daily = HomeDaily('test', folder=str(tmp_path))
        before = {SMELTER: ('熔炼铺', T + HOUR, 'material')}
        daily.count(T, before)
        assert daily.days == {}
        daily.count(T + 4 * HOUR, before, table_empty=True, income=18900)
        day = daily.days['2026-12-22']
        assert day['stations'] == {'2020': {'name': '熔炼铺', 'stopped_h': 3.0, 'causes': {'material': 3.0}}}
        assert day['table_empty_h'] == 4.0 and day['income'] == 18900
        daily.save(LoopPlan(now=T, horizon=12, outlooks=[Outlook(SMELTER, '熔炼铺', T, 'material', IRON_ORE)]))
        again = HomeDaily('test', folder=str(tmp_path))
        assert again.days == daily.days
        assert again.now['2020']['stops_by'] == IRON_ORE

    def test_kept(self, tmp_path):
        daily = HomeDaily('test', folder=str(tmp_path))
        for i in range(1, 32):
            daily.day(f'2026-12-{i:02d}')
        daily.save(LoopPlan(now=T, horizon=12))
        assert len(daily.days) == 30 and '2026-12-01' not in daily.days


class Chores:
    """Readers of the chores with fixed results"""
    board = [(SimpleNamespace(id=1105063, cn=''), 3, 23)]

    def order_demands(self):
        return self.board

    def get_order_coin(self, record=True):
        return 816982

    def panel_finish_times(self):
        return [120, 60]

    def produce_building(self, building, plan):
        return self.panel_finish_times()

    def get_hub_satiety(self):
        return self.satiety

    satiety = (1800, 30700)

    # two orders on the board, one pays 260,000; an order may be refused, a sale not be confirmed
    done = True

    def order_cards(self):
        pays = [SimpleNamespace(reward=(('currency', 103, n), ('common_item', 5, 9))) for n in (40000, 260000)]
        return [(600, 200, pays[0], 1, 1), (600, 340, pays[1], 1, 1)]

    def order_submit_one(self, button):
        return self.done

    def sale_one(self, offer, used):
        return self.done

    def home_level(self):
        return SimpleNamespace(table_food_max=27700)


def task(mode, tmp_path, monkeypatch):
    from tasks.home.loop import notes

    class Task(notes.HomeLoopNotes, Chores):
        pass

    switches = {('Home', 'HomeLoop', 'Mode'): mode, ('HomeProduce', 'Scheduler', 'Enable'): True}
    main = Task()
    main.config = SimpleNamespace(
        is_template_config=False, config_name='test', task='HomeProduce',
        cross_get=lambda task, group, arg, default=None: switches.get((task, group, arg), default))
    monkeypatch.setattr(notes, 'HomeState', lambda config: HomeState('test', folder=str(tmp_path)))
    monkeypatch.setattr(notes, 'HomeDaily', lambda config: HomeDaily('test', folder=str(tmp_path)))
    monkeypatch.setattr(notes, 'known_player_level', lambda config, default=0: 55)
    monkeypatch.setattr('tasks.home.building.BuildingLayoutRecord.for_config',
                        lambda config: SimpleNamespace(slots={1: SMELTER, 2: 2014}))
    return main


class TestNotes:
    def visit(self, main):
        main.loop_begin()
        out = (main.order_demands(), main.get_order_coin(), main.get_hub_satiety(),
               main.produce_building(SimpleNamespace(id=SMELTER), []))
        return out, main.loop_end('HomeProduce')

    def test_off_reads_the_same_and_writes_nothing(self, tmp_path, monkeypatch):
        off, plan = self.visit(task('off', tmp_path, monkeypatch))
        assert plan is None
        assert list(tmp_path.iterdir()) == []
        dry, plan = self.visit(task('dry_run', tmp_path, monkeypatch))
        assert dry == off
        assert sorted(p.name for p in tmp_path.iterdir()) == ['test.home_loop.json', 'test.home_state.json']

    def test_dry_run(self, tmp_path, monkeypatch):
        main = task('dry_run', tmp_path, monkeypatch)
        _, plan = self.visit(main)
        # the mill is placed, its task is off: the player's switches stay in force
        assert [o.building for o in plan.outlooks] == [SMELTER]
        assert plan.food_have == 1800
        assert set(plan.unread) == set()

    def test_fault_does_not_stop_the_chore(self, tmp_path, monkeypatch):
        from tasks.home.loop import notes

        def broken(*args, **kwargs):
            raise KeyError('x')

        main = task('dry_run', tmp_path, monkeypatch)
        monkeypatch.setattr(notes, 'loop_day', broken)
        _, plan = self.visit(main)
        assert plan is None and main.loop_state is None

    def test_income(self, tmp_path, monkeypatch):
        # past a million the balance says 1m before and after: orders and sales are counted by their own amounts
        button, offer = SimpleNamespace(area=(601, 456, 700, 480)), SimpleNamespace(proceeds=49950)
        main = task('dry_run', tmp_path, monkeypatch)
        main.loop_begin()
        assert main.order_submit_one(button) and main.sale_one(offer, 0)
        assert main.loop_income == 260000 + 49950
        main.done = False
        assert not main.order_submit_one(button) and not main.sale_one(offer, 0)
        assert main.loop_income == 260000 + 49950
        main.done = True
        assert main.order_submit_one(SimpleNamespace(area=(100, 100, 200, 120)))
        assert main.loop_income == 260000 + 49950

    def test_income_off(self, tmp_path, monkeypatch):
        main = task('off', tmp_path, monkeypatch)
        main.order_cards = None
        main.loop_begin()
        assert main.order_submit_one(SimpleNamespace(area=(601, 456, 700, 480)))
        assert main.sale_one(SimpleNamespace(proceeds=49950), 0)
        assert main.loop_income == 0

    def test_capacity_misread(self, tmp_path, monkeypatch):
        main = task('dry_run', tmp_path, monkeypatch)
        main.satiety = (2912, 3070)
        _, plan = self.visit(main)
        assert plan.food_have is None
        assert 'satiety' in plan.unread


def test_week_counter(state):
    # LoopCoins: the counter the last visit left, and the last one read
    from tasks.home.loop.notes import HomeLoopNotes

    class Sale:
        def sale_used(self):
            return next(self.reads)

    class Task(HomeLoopNotes, Sale):
        pass

    main = Task()
    main.loop_state = state
    state.note_count('sold', 1000)
    main.reads = iter([1000, 317980, None])
    assert [main.sale_used() for _ in range(3)] == [1000, 317980, None]
    assert main.loop_week == (1000, 317980)


def test_tasks_note():
    # the notes wrap the readers of every home task, and the readers they wrap exist
    from tasks.home import home
    from tasks.home.loop.notes import HomeLoopNotes
    for cls in (home.Home, home.HomeCookTask, home.HomeMillTask, home.HomeHatchTask, home.HomeProduceTask):
        assert cls.__mro__[1] is HomeLoopNotes
    wraps = {'get_food_satiety': home.Home, 'farm_plant': home.Home, 'seed_stocks': home.Home,
             'seed_queue': home.Home, 'order_demands': home.HomeProduceTask, 'produce_recipe': home.HomeProduceTask,
             'produce_building': home.HomeProduceTask, 'cook_open': home.HomeCookTask, 'mill_card': home.HomeMillTask,
             'mill_open': home.HomeMillTask, 'panel_finish_times': home.HomeCookTask}
    for name, cls in wraps.items():
        assert any(name in vars(base) for base in cls.__mro__[2:]), name
