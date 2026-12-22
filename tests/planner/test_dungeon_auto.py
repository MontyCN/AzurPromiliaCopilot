"""
Dungeon.Stage = auto on the stub of the Dungeon task (tests/dungeon/test_weekly.py): the stage the plan lacks most,
for the claims it stays that, the claims counted into the plan.
"""
import pytest

from tasks.dungeon.keywords import DailyDungeon
from tasks.planner import dungeon as auto
from tasks.planner.model import EXP, UNI, Need, Plan
from tests.dungeon.test_weekly import StubDungeon

SILVER = DailyDungeon.find('DailyDungeon_101')
CRYSTAL = DailyDungeon.find('DailyDungeon_102')
FORGE = DailyDungeon.find('DailyDungeon_103')
ESSENCE = ('common_item', 1600033)


@pytest.fixture
def stub(monkeypatch):
    main = StubDungeon()
    for group in (main.config.DungeonWeekWeapon, main.config.DungeonWeekMaterial, main.config.DungeonRunsToday,
                  main.config.DungeonLossesToday, main.config.PotionUsedToday, main.config.DungeonWeeklyLosses,
                  main.config.MainQuestWeek):
        monkeypatch.setattr(type(group), 'update', lambda self: None)
    prepare = StubDungeon.dungeon_prepare

    def dungeon_prepare(self, dungeon, reserve):
        self._stage = dungeon.name
        stage, _, cost = prepare(self, dungeon, reserve)
        return stage, 3, cost

    monkeypatch.setattr(StubDungeon, 'dungeon_prepare', dungeon_prepare)
    monkeypatch.setattr(StubDungeon, 'dungeon_weekly_reserve', lambda self: 0)
    # Without an event, as in tests/dungeon/conftest.py
    monkeypatch.setattr(StubDungeon, 'event_stage_open', lambda self, every=False: None)
    # The weekly runs of the battle pass are done this week
    main.config.DungeonWeekWeapon.set(5)
    main.config.DungeonWeekMaterial.set(5)
    main.config.MainQuestWeek.set(5)
    # The plan on disk, using real DailyStage.rewards
    store = {}
    monkeypatch.setattr(auto, 'plan_load', lambda config: store.get('plan'))
    monkeypatch.setattr(auto, 'plan_save', lambda config, plan: store.__setitem__('plan', plan))
    main.store = store
    return main


def plan(*needs):
    return Plan(player_level=30, needs=list(needs))


class TestDungeonAuto:
    def test_default(self, stub):
        assert stub.config.Dungeon.Stage == 'auto'
        assert stub.dungeon_is_auto()

    def test_no_plan(self, stub):
        stub.stamina = 3
        stub.run()
        # No plan yet: 银光闪闪
        assert stub.runs == [(SILVER.name, 3)]

    def test_exp_then_essence(self, stub):
        stub.store['plan'] = plan(Need(item=EXP, amount=20800, owner='a', part='level', short=20800),
                                  Need(item=ESSENCE, amount=30, owner='a', part='gear', weight=0.5, short=30))
        stub.stamina = 6
        stub.run()
        # Two claims close the experience, the rest goes to 灵粹
        assert stub.runs == [(CRYSTAL.name, 2), (FORGE.name, 4)]
        needs = stub.store['plan'].needs
        assert needs[0].short == 0
        assert needs[1].short == 30 - 4 * 3
        assert stub.config.DungeonRunsToday.Value == 6

    def test_nothing_short(self, stub):
        stub.store['plan'] = plan(Need(item=EXP, amount=1000, owner='a', part='level', short=0))
        stub.stamina = 2
        stub.run()
        assert stub.runs == [(SILVER.name, 2)]

    def test_rerun_same_day(self, stub):
        stub.store['plan'] = plan(Need(item=EXP, amount=31200, owner='a', part='level', short=31200),
                                  Need(item=UNI, amount=100000, owner='a', part='gear', weight=0.5, short=42000))
        stub.stamina = 2
        stub.run()
        assert stub.runs == [(CRYSTAL.name, 2)]
        # Later the same day: the claims are in the plan, one more claim of experience, then 尤尼
        stub.runs.clear()
        stub.stamina = 3
        stub.run()
        assert stub.runs == [(CRYSTAL.name, 1), (SILVER.name, 2)]
        assert [n.short for n in stub.store['plan'].needs] == [0, 0]

    def test_configured_stage(self, stub):
        stub.config.Dungeon.Stage = 'DailyDungeon_103'
        stub.store['plan'] = plan(Need(item=EXP, amount=20800, owner='a', part='level', short=20800))
        stub.stamina = 2
        stub.run()
        # A stage set by the user is farmed whatever the plan says, its claims still count into the plan
        assert stub.runs == [(FORGE.name, 2)]
        assert stub.store['plan'].stock[ESSENCE] == 6
