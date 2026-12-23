from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from alasio.testing.screenshot_device import ScreenshotDevice

from module.config.config import Config
from tasks.combat.tiers import UNPAID_RUN
from tasks.dungeon.dungeon import Dungeon
from tasks.dungeon.keywords import DailyDungeon
from tasks.weekly.keywords import WeeklyBoss

WEAPON = 'DailyDungeon_301'
MATERIAL = 'DailyDungeon_102'


class StubDungeon(Dungeon):
    """Dungeon without the device: each combat() claims what `claims` says, or `stamina` runs at most"""

    def __init__(self, stamina=99):
        super().__init__(config=Config('template', task='Dungeon'),
                         device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)))
        self.stamina = stamina
        # Stages whose fights are lost
        self.lose = set()
        # Stages won by hand without reaching the chest
        self.no_chest = set()
        self.runs = []
        self.delays = []

    def combat_leftover(self, skip_first_screenshot=True):
        return False

    def potion_run(self, need):
        return 0

    def dungeon_prepare(self, dungeon, reserve):
        # Only I is open here, no fallback stage
        if self.dungeon_tier_cap(dungeon) == 0:
            return None
        return dungeon, 1, 30

    def combat(self, cost, limit=0, reserve=0, claim=True):
        if self._stage in self.no_chest:
            # Won by hand, the chest not reached: combat() ends with the limits of a loss
            self.runs.append((self._stage, 'no chest'))
            self.combat_claimed = 0
            self.combat_done = 1
            self.combat_defeated = True
            self.combat_result = 'won'
            return 1
        if self._stage in self.lose:
            self.runs.append((self._stage, 'lost'))
            self.combat_claimed = self.combat_done = 0
            self.combat_defeated = True
            self.combat_result = 'lost'
            return 0
        claimed = min(limit or self.stamina, self.stamina)
        self.stamina -= claimed
        self.runs.append((self._stage, claimed))
        self.combat_claimed = claimed
        self.combat_done = claimed
        self.combat_defeated = False
        self.combat_result = 'won'
        return claimed

    def dungeon_potion_left(self):
        return False

    def battle_pass_progress(self, tab='weekly'):
        return {}

    def combat_call_quests(self):
        pass

    def ui_ensure(self, destination, skip_first_screenshot=True):
        pass

    def stamina_get(self, chest=False, skip_first_screenshot=True):
        # Runs left, at the cost of a main quest
        return self.stamina * 30

    def team_active_set(self, slot, skip_first_screenshot=True):
        pass

    def main_quest_stage_set(self, code, skip_first_screenshot=True):
        self._stage = 'main'
        return True

    def main_quest_leave(self, skip_first_screenshot=True):
        return True

    def dungeon_stamina_delay(self, stamina, cost, reserve):
        self.delays.append('stamina')


@pytest.fixture
def stub(monkeypatch):
    main = StubDungeon()
    # The expiry check of a counter needs the server time of a real config
    for group in (main.config.DungeonWeekWeapon, main.config.DungeonWeekMaterial, main.config.DungeonRunsToday,
                  main.config.DungeonLossesToday, main.config.PotionUsedToday, main.config.DungeonWeeklyLosses,
                  main.config.MainQuestWeek):
        monkeypatch.setattr(type(group), 'update', lambda self: None)
    # Remember the stage each combat() is for
    prepare = StubDungeon.dungeon_prepare

    def dungeon_prepare(self, dungeon, reserve):
        self._stage = dungeon.name
        return prepare(self, dungeon, reserve)

    monkeypatch.setattr(StubDungeon, 'dungeon_prepare', dungeon_prepare)
    monkeypatch.setattr(StubDungeon, 'dungeon_weekly_reserve', lambda self: 0)
    return main


@pytest.mark.parametrize('difficulty', ['I', 'III', 'VI', 'highest'])
@pytest.mark.parametrize('enabled,left', [(False, 3), (True, 0), (True, 1), (True, 3)])
def test_dungeon_reserves_one_weekly_stage_after_monday_reset(difficulty, enabled, left):
    remaining = SimpleNamespace(Value=left, update=Mock())
    weekly = {'Boss': 'WeeklyBoss_1', 'Difficulty': difficulty}
    cfg = SimpleNamespace(is_task_enabled=lambda name: enabled and name == 'Weekly',
                          WeeklyRemnant=remaining, cross_get=lambda task, group, arg, default: weekly[arg])
    assert Dungeon.dungeon_weekly_reserve(SimpleNamespace(config=cfg)) == (40 if enabled and left else 0)
    assert remaining.update.call_count == int(enabled)


@pytest.mark.parametrize('difficulty,reserve', [('I', 20), ('II', 30), ('III', 30), ('highest', 50)])
def test_weekly_reserve_counts_only_stamina_up_to_the_requested_difficulty(monkeypatch, difficulty, reserve):
    stages = [SimpleNamespace(difficulty=i, cost=(('currency', 2, 999), ('item', 3, 5), ('currency', 3, amount)))
              for i, amount in enumerate((20, 30, 25, 50), 1)]
    monkeypatch.setattr(WeeklyBoss, 'find', lambda name: SimpleNamespace(stages=stages))
    cfg = SimpleNamespace(is_task_enabled=lambda name: True,
                          WeeklyRemnant=SimpleNamespace(Value=3, update=Mock()),
                          cross_get=lambda task, group, arg, default: {
                              'Boss': 'WeeklyBoss_1', 'Difficulty': difficulty}[arg])
    assert Dungeon.dungeon_weekly_reserve(SimpleNamespace(config=cfg)) == reserve


class TestWeeklyPlan:
    def test_plan(self, stub):
        stage = DailyDungeon.find('DailyDungeon_101')
        # Defaults: 5 runs of each tab a week; 银光闪闪 is a 基础材料 stage itself, only 武备获取 needs runs
        assert [(s.name, n) for s, n in stub.dungeon_weekly_plan(stage)] == [(WEAPON, 5)]
        stub.config.DungeonWeekWeapon.set(3)
        assert [(s.name, n) for s, n in stub.dungeon_weekly_plan(stage)] == [(WEAPON, 2)]
        stub.config.DungeonWeekWeapon.set(5)
        assert stub.dungeon_weekly_plan(stage) == []
        # A 首领挑战 stage configured: both tabs need their own runs
        boss = DailyDungeon.find('DailyDungeon_201')
        assert [(s.name, n) for s, n in stub.dungeon_weekly_plan(boss)] == [(MATERIAL, 5)]
        stub.config.Dungeon.WeeklyRuns = 0
        assert stub.dungeon_weekly_plan(boss) == []

    def test_counter(self, stub):
        assert stub.dungeon_week_counter(DailyDungeon.find(WEAPON)) is stub.config.DungeonWeekWeapon
        assert stub.dungeon_week_counter(DailyDungeon.find(MATERIAL)) is stub.config.DungeonWeekMaterial
        assert stub.dungeon_week_counter(DailyDungeon.find('DailyDungeon_201')) is None


class TestWeeklyRun:
    def test_order(self, stub):
        stub.stamina = 12
        stub.run()
        # The main quest first, the 5 runs of 武备获取, then the rest on the configured stage
        assert stub.runs == [('main', 5), (WEAPON, 5), ('DailyDungeon_101', 2)]
        assert stub.config.MainQuestWeek.Value == 5
        assert stub.config.DungeonWeekWeapon.Value == 5
        assert stub.config.DungeonWeekMaterial.Value == 2
        assert stub.config.DungeonRunsToday.Value == 12

    def test_stamina_out(self, stub):
        stub.stamina = 3
        stub.run()
        # Not enough for the weekly runs: the rest waits for the stamina
        assert stub.runs == [('main', 3)]
        assert stub.config.MainQuestWeek.Value == 3
        assert stub.delays == ['stamina']

    def test_week_done(self, stub):
        stub.config.DungeonWeekWeapon.set(5)
        stub.config.MainQuestWeek.set(5)
        stub.stamina = 4
        stub.run()
        assert stub.runs == [('DailyDungeon_101', 4)]
        assert stub.config.DungeonWeekMaterial.Value == 4

    def test_max_runs(self, stub):
        stub.config.Dungeon.MaxRuns = 2
        stub.stamina = 9
        stub.run()
        # Max runs of the day: the weekly runs take them
        assert stub.runs == [('main', 2)]

    def test_main_quest_off(self, stub):
        stub.config.Dungeon.WeeklyMainQuest = 'none'
        stub.stamina = 6
        stub.run()
        assert stub.runs == [(WEAPON, 5), ('DailyDungeon_101', 1)]

    def test_lost_waits_for_tomorrow(self, stub):
        # 武备获取 I lost (live 12-03: 苍雷之卫 and 烈炎之佑 with native auto): the configured stage goes on,
        # the next run of the task the same day does not try the weekly stage again
        stub.config.MainQuestWeek.set(5)
        stub.lose = {WEAPON}
        stub.stamina = 4
        stub.run()
        assert stub.runs == [(WEAPON, 'lost'), ('DailyDungeon_101', 4)]
        assert stub.config.DungeonWeeklyLosses.Value == 1
        stub.runs.clear()
        stub.stamina = 2
        stub.run()
        assert stub.runs == [('DailyDungeon_101', 2)]

    def test_no_chest_ends(self, stub):
        stub.config.MainQuestWeek.set(5)
        stub.no_chest = {WEAPON, 'DailyDungeon_101'}
        stub.stamina = 4
        stub.run()
        assert stub.runs == [(WEAPON, 'no chest')] * 2 + [('DailyDungeon_101', 'no chest')] * 2

    def test_hard_limit(self, stub):
        # Whatever the tiers say, a run ends
        stub.config.MainQuestWeek.set(5)
        stub.config.DungeonWeekWeapon.set(5)
        stub.lose = {'DailyDungeon_101'}
        stub.dungeon_tiers.lost = lambda *args: None
        stub.stamina = 4
        stub.run()
        assert len(stub.runs) == UNPAID_RUN

    def test_main_quest_lost(self, stub):
        # A lost main quest ends the weekly runs of the day, 武备获取 too
        stub.lose = {'main'}
        stub.stamina = 3
        stub.run()
        assert stub.runs == [('main', 'lost'), ('DailyDungeon_101', 3)]


    def test_pass_full(self, stub):
        # 游记 at its last level: its weekly tasks give only its experience, no runs for them
        stub.config.BattlePassLevel.set(70)
        stub.stamina = 4
        stub.run()
        assert stub.runs == [('DailyDungeon_101', 4)]


class TestWeeklySync:
    def test_sync_from_battle_pass(self, stub):
        # 游记 counts the runs done by hand: 主线委托 4/5 there, 3 in APC (coverage audit 12-03)
        from tasks.battle_pass.keywords import BattlePassTask
        from tasks.battle_pass.progress import TaskCard

        def card(name, current, claimed=False):
            task = BattlePassTask.find(name)
            return task, TaskCard(task=task, current=current, total=task.target, claimed=claimed)

        stub.config.MainQuestWeek.set(3)
        stub.config.DungeonWeekWeapon.set(1)
        cards = dict([card('BattlePassTask_1001205', 4), card('BattlePassTask_1001204', 5, claimed=True)])
        reads = []
        stub.battle_pass_progress = lambda tab='weekly': reads.append(tab) or cards
        stub.dungeon_weekly_sync(DailyDungeon.find('DailyDungeon_101'))
        assert reads == ['weekly']
        assert stub.config.MainQuestWeek.Value == 4
        assert stub.config.DungeonWeekMaterial.Value == 5
        # The 武备获取 card was not read: its counter stays
        assert stub.config.DungeonWeekWeapon.Value == 1

    def test_no_read_when_done(self, stub):
        # The counters say nothing is left this week: no visit to 游记
        stub.config.MainQuestWeek.set(5)
        stub.config.DungeonWeekWeapon.set(5)
        stub.battle_pass_progress = lambda tab='weekly': pytest.fail('no read when nothing is left')
        stub.dungeon_weekly_sync(DailyDungeon.find('DailyDungeon_101'))
