"""A shop that was not reached or not read must not be lost until its next refresh"""
from types import SimpleNamespace

import pytest

from module.config.config import Config
from module.config.config_file import ConfigFile
from tasks.shop import clerk, world
from tasks.shop.special import SpecialExchange
from tasks.shop.world import WORLD_NPCS, WorldShop
from tests.sim import SimDevice


@pytest.fixture
def files(monkeypatch, tmp_path):
    def make(config, name):
        return ConfigFile('test', name, folder=str(tmp_path))
    monkeypatch.setattr(clerk, 'ConfigFile', make)
    monkeypatch.setattr(world, 'ConfigFile', make)


@pytest.fixture
def delays(monkeypatch):
    calls = []
    monkeypatch.setattr(Config, 'task_delay', lambda self, **kwargs: calls.append(kwargs))
    return calls


def shop(cls, clock):
    return cls(Config('template'), device=SimDevice(clock))


class TestBalance:
    def test_two_frames_agree(self, clock):
        reads = iter([-1, 580, 80, 80, 7])
        assert shop(WorldShop, clock).shop_balance(lambda: next(reads)) == 80

    def test_never_read(self, clock):
        assert shop(WorldShop, clock).shop_balance(lambda: -1) == -1


class TestSpecial:
    def test_failures_of_a_day(self, clock, files, delays, monkeypatch):
        main = shop(SpecialExchange, clock)
        monkeypatch.setattr(main, 'special_trade', lambda: -1)
        monkeypatch.setattr(clerk, 'server_day', lambda: '2026-12-22')
        for _ in range(3):
            main.run()
        assert delays == [{'minute': 120}, {'minute': 120}, {'server_update': True}]
        monkeypatch.setattr(clerk, 'server_day', lambda: '2026-12-23')
        main.run()
        assert delays[-1] == {'minute': 120}

    def test_unread_balance_is_a_failure(self, clock, monkeypatch):
        main = shop(SpecialExchange, clock)
        monkeypatch.setattr(main, 'special_open', lambda: True)
        monkeypatch.setattr(main, 'special_shells', lambda: -1)
        monkeypatch.setattr(main, 'ui_goto', lambda page: None)
        assert main.special_trade() == -1


class TestWorld:
    def run(self, clock, monkeypatch, visit, uni=500_000):
        main = shop(WorldShop, clock)
        first, second = WORLD_NPCS[:2]
        goods = first.shops[0].goods[0]
        balances = []

        def plan(npcs, balance, *args, **kwargs):
            balances.append(balance)
            return {first: [(goods, 1)], second: [(second.shops[0].goods[0], 1)]}
        monkeypatch.setattr(world, 'world_plan', plan)
        monkeypatch.setattr(main, 'world_shop_settings', dict)
        monkeypatch.setattr(main, 'ui_goto', lambda page: None)
        monkeypatch.setattr(main, 'ui_ensure', lambda page: None)
        monkeypatch.setattr(world.OCR_BAG_UNI, 'ocr_single_line', lambda image: uni)
        monkeypatch.setattr(main, 'world_shop_visit', lambda npc, *args: visit(npc, goods))
        main.run()
        return balances

    def test_shop_not_reached(self, clock, files, delays, monkeypatch):
        self.run(clock, monkeypatch, lambda npc, goods: ([(goods, 1)], npc is WORLD_NPCS[0]))
        assert delays == [{'minute': 120}]

    def test_all_visited(self, clock, files, delays, monkeypatch):
        self.run(clock, monkeypatch, lambda npc, goods: ([], True))
        assert delays == [{'server_update': True}]

    def test_balance_is_read_not_remembered(self, clock, files, delays, monkeypatch):
        # the last visit left 100: what was earned since counts
        world.ConfigFile(None, 'world_shop').save({'uni': 100, 'time': 1})
        assert self.run(clock, monkeypatch, lambda npc, goods: ([], True)) == [500_000]

    @pytest.mark.parametrize('time, expected', [(50, 100), (150, 9000)])
    def test_bag_not_read(self, clock, files, delays, monkeypatch, time, expected):
        world.ConfigFile(None, 'world_shop').save({'uni': 100, 'time': 100})
        monkeypatch.setattr('tasks.planner.model.plan_load',
                            lambda config: SimpleNamespace(time=time, stock={('currency', 2): 9000}))
        monkeypatch.setattr(Config, 'cross_get', lambda self, *args, **kwargs: 0)
        assert self.run(clock, monkeypatch, lambda npc, goods: ([], True), uni=0) == [expected]
