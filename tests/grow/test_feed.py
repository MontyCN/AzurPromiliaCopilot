"""
Grow after 日常委托 only for what it ran short of (12-22: Dungeon called Grow after each of four 结晶萃取 runs between
04:53 and 07:08, 6 min each, DailyQuest went past the slot after the server update).
"""
import pytest
from alasio.testing.screenshot import image

from module.config.config import Config
from module.config.config_file import ConfigFile
from tasks.dungeon.keywords import DailyDungeon
from tasks.grow import feed
from tasks.grow.feed import grow_record, grow_wanted, stage_drops
from tasks.grow.grow import Grow
from tasks.grow.keywords import GrowLine

HOUR = 3600
T0 = 1_000_000_000


def top(dungeon_id):
    return DailyDungeon.find(dungeon_id).stages[-1]


class TestDrops:
    def test_stages(self):
        # 结晶萃取: 星脉结晶 (the 星识经验 of every claim is not Grow's)
        assert stage_drops(top(102)) == {'crystal'}
        # 千锤百炼: 灵粹, gear enhancement
        assert stage_drops(top(103)) == {'gear'}
        # 银光闪闪: 尤尼
        assert stage_drops(top(101)) == {'uni'}
        # a boss: 尤尼 and a crystal, its ascension materials are not Grow's
        assert stage_drops(top(201)) == {'uni', 'crystal'}
        # 武备获取: pieces of gear for 一键装备
        assert stage_drops(top(301)) == {'gear'}

    def test_every_stage_is_known(self):
        for dungeon in DailyDungeon.instances.values():
            for stage in dungeon.stages:
                assert stage_drops(stage), f'{dungeon.cn} {stage.difficulty} gives nothing Grow spends'


@pytest.fixture
def config(tmp_path, monkeypatch):
    config = Config('template', task='Dungeon')
    monkeypatch.setattr(feed, 'grow_file', lambda c: ConfigFile(c, 'grow', folder=str(tmp_path)))
    return config


class TestWanted:
    def test_never_noted(self, config):
        assert grow_wanted(config, {'crystal'}, now=T0)

    def test_replay_1222(self, config):
        assert config.cross_get('Grow', 'Grow', 'DungeonInterval') == 3
        # Grow after the server update, 04:53: the 灵子 short of crystals, gear short of materials
        grow_record(config, {'crystal', 'gear'}, now=T0)
        # 结晶萃取 at 05:38 and 06:50: the crystals wait for the next Grow
        assert not grow_wanted(config, {'crystal'}, now=T0 + 0.75 * HOUR)
        assert not grow_wanted(config, {'crystal'}, now=T0 + 2 * HOUR)
        # three hours on, they are spent
        assert grow_wanted(config, {'crystal'}, now=T0 + 3 * HOUR)

    def test_drops_not_short(self, config):
        # team and 灵子 capped: crystals and 尤尼 have nothing to do, a day later still
        grow_record(config, {'gear'}, now=T0)
        assert not grow_wanted(config, {'crystal', 'uni'}, now=T0 + 24 * HOUR)
        assert grow_wanted(config, {'gear'}, now=T0 + 24 * HOUR)
        grow_record(config, set(), now=T0)
        assert not grow_wanted(config, {'crystal', 'gear', 'uni'}, now=T0 + 24 * HOUR)

    def test_interval_zero(self, config):
        # Dungeon runs, which has no group Grow: config.Grow is the default there
        config.cross_set('Grow', 'Grow', 'DungeonInterval', 0)
        grow_record(config, {'crystal'}, now=T0)
        assert grow_wanted(config, {'crystal'}, now=T0 + 60)
        assert not grow_wanted(config, {'uni'}, now=T0 + 60)

    def test_main_quest(self, config):
        # what a main quest stage gives again is not in the data: only the interval holds Grow back
        grow_record(config, set(), now=T0)
        assert not grow_wanted(config, None, now=T0 + HOUR)
        assert grow_wanted(config, None, now=T0 + 4 * HOUR)


class TestShort:
    @image('grow/level_panel.webp')
    def test_plan_short(self, main: Grow):
        panel = main.level_panel_read()
        # the stock reaches Lv50: nothing short
        main.plan_fn(GrowLine.hero(), 50, reserve=2, uni_reserve=0)(panel)
        assert main.grow_short == set()
        # not Lv80
        main.plan_fn(GrowLine.hero(), 80, reserve=2, uni_reserve=0)(panel)
        assert main.grow_short == {'crystal'}
        # 尤尼 above the reserve pays for 1000 exp only
        panel.uni = 100200
        main.plan_fn(GrowLine.hero(), 50, reserve=2, uni_reserve=100000)(panel)
        assert main.grow_short == {'crystal', 'uni'}

    @image('grow/level_panel.webp')
    def test_kibo_short_of_fruit(self, main: Grow):
        panel = main.level_panel_read()
        # a kibo short of its goal lacks 星语果, no commission gives them
        line = GrowLine.kibo()
        main.plan_fn(line, line.max_level, reserve=2)(panel)
        assert main.grow_short == {'fruit'}


class TestDungeon:
    def test_claims_note_drops(self, clock, monkeypatch):
        from tasks.dungeon.dungeon import Dungeon
        from tests.sim import SimDevice
        main = Dungeon(Config('template', task='Dungeon'), device=SimDevice(clock))
        monkeypatch.setattr(type(main.config.DungeonRunsToday), 'add', lambda self, n=1: None)
        main.dungeon_auto_claimed = lambda stage, difficulty, claimed: None
        main.dungeon_week_counter = lambda stage: None
        main.combat_claimed = 0
        main.dungeon_claimed_add(DailyDungeon.find(102), 6)
        assert main.dungeon_drops == set()
        main.combat_claimed = 3
        main.dungeon_claimed_add(DailyDungeon.find(102), 6)
        main.dungeon_claimed_add(DailyDungeon.find(101), 6)
        assert main.dungeon_drops == {'crystal', 'uni'}
        assert main.dungeon_drops_known
