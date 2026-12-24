"""The way back to the stage of a fight from the world, combat_reopen() of each task that fights with combat()"""
import numpy as np
import pytest
from alasio.testing.screenshot_device import ScreenshotDevice

from assets.combat.prepare.asset import SETUP_CHECK
from module.config.config import Config
from tasks.combat.combat import Combat
from tasks.crisis.crisis import Crisis
from tasks.crisis.keywords import CrisisStage
from tasks.dungeon.dungeon import Dungeon
from tasks.dungeon.keywords import DailyDungeon
from tasks.dungeon.main_quest_clear import MainQuestClear
from tasks.weekly.keywords import WeeklyBoss
from tasks.weekly.weekly import Weekly


@pytest.fixture
def make(monkeypatch):
    def make(cls, task, *steps):
        main = cls(Config('template', task=task), device=ScreenshotDevice(np.zeros((720, 1280, 3), np.uint8)))
        main.steps = []
        monkeypatch.setattr(main, 'ui_ensure', lambda page: main.steps.append(page.name))

        def step(name):
            return lambda *args: main.steps.append((name, *args)) or True
        for name in steps:
            monkeypatch.setattr(main, name, step(name))
        return main
    return make


def test_unknown_way(make):
    assert not make(Combat, 'Dungeon').combat_reopen()


STAGES = {stage.difficulties: stage for stage in DailyDungeon.all()}


@pytest.mark.parametrize('difficulties', STAGES)
def test_commission(make, monkeypatch, difficulties):
    """The difficulty fought is the one opened again, also where the first slot of the bar is II or IV"""
    main = make(Dungeon, 'Dungeon', 'dungeon_stage_set')
    assert not main.combat_reopen()
    assert main.steps == []
    stage = STAGES[difficulties]
    slots = []
    # All open. The bar names its slots, not the difficulties
    monkeypatch.setattr(main, 'difficulty_wait', lambda bar: (None, len(difficulties)))
    main.difficulty_stood = False
    monkeypatch.setattr(main, 'difficulty_set', lambda bar, name: slots.append(name) or name)
    for difficulty in difficulties:
        monkeypatch.setattr(main, 'dungeon_tier_cap', lambda dungeon: difficulty)
        assert main.dungeon_select(stage) == (stage, difficulty)
        main.steps.clear()
        assert main.combat_reopen()
        assert main.steps == ['page_dungeon_daily', ('dungeon_stage_set', stage)]
        assert slots[-1] == slots[-2]
    # Another difficulty than the one fought is not the stage
    monkeypatch.setattr(main, 'dungeon_difficulty_set', lambda dungeon, name: difficulties[0] - 1)
    assert not main.combat_reopen()


def test_main_quest_of_the_week(make):
    main = make(Dungeon, 'Dungeon', 'main_quest_stage_set')
    main._dungeon_selected = DailyDungeon.find(101), 3
    main.main_quest_running = True
    assert main.combat_reopen()
    assert main.steps == ['page_main_quest', ('main_quest_stage_set', main.config.Dungeon.WeeklyMainQuest)]


def test_event_stage(make):
    main = make(Dungeon, 'Dungeon', 'event_stage_enter', 'event_stage_select')
    main._dungeon_selected = DailyDungeon.find(101), 3
    main.event_stage_running = True
    main._event_stage_selected = 'event', 4
    assert main.combat_reopen()
    assert main.steps == [('event_stage_enter', 'event'), ('event_stage_select', 'event', 4)]


def test_main_quest_card(make):
    main = make(MainQuestClear, 'Dungeon', 'main_quest_stage_set')
    main.main_quest_running = True
    assert not main.combat_reopen()
    main.main_quest_code = '2-5'
    main.steps.clear()
    assert main.combat_reopen()
    assert main.steps == ['page_main_quest', ('main_quest_stage_set', '2-5')]


@pytest.mark.parametrize('cls', [Dungeon, MainQuestClear])
def test_main_quest_chapter_page_is_not_the_stage(make, monkeypatch, cls):
    """A fight won by hand comes back to the chapter page: its card is opened, nothing else would tap it"""
    main = make(cls, 'Dungeon')
    main.main_quest_running = True
    monkeypatch.setattr(main, 'loop', lambda **kwargs: iter(range(3)))
    shown = {'page_main_quest'}
    monkeypatch.setattr(main, 'ui_page_appear', lambda page: page.name in shown)
    monkeypatch.setattr(main, 'appear', lambda button, **kwargs: button in shown)
    assert main.is_combat_ready()
    assert not main.combat_ready_wait()
    shown = {SETUP_CHECK}
    assert main.combat_ready_wait()


def test_crisis(make):
    main = make(Crisis, 'Crisis', 'crisis_tier_set', 'crisis_stage_set')
    main.crisis_stage = next(iter(CrisisStage.all()))
    main.crisis_column = {'I': None}
    assert main.combat_reopen()
    assert main.crisis_column == {}
    assert main.steps == ['page_crisis', ('crisis_tier_set', main.crisis_tier), ('crisis_stage_set', main.crisis_stage)]


def test_weekly(make, monkeypatch):
    main = make(Weekly, 'Weekly', 'weekly_boss_set')
    assert not main.combat_reopen()
    boss = next(iter(WeeklyBoss.all()))
    main._weekly_selected = boss, 3
    monkeypatch.setattr(main, 'difficulty_set', lambda bar, name: name)
    assert main.combat_reopen()
    assert main.steps == ['page_weekly_remnant', ('weekly_boss_set', boss)]
    # a lower one than the one fought is another stage
    monkeypatch.setattr(main, 'difficulty_set', lambda bar, name: 'I')
    assert not main.combat_reopen()
