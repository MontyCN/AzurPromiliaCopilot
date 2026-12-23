"""Open-ended tasks share the time that is left, module/turns.py"""
from datetime import timedelta
from types import SimpleNamespace

import pytest
from alasio.base.servertime import ServerTime
from alasio.base.timer import getnow

from module import turns
from module.config.config import Config
from module.main import Scheduler
from module.turns import OPEN_ENDED, SLICE_MINUTES, Turn, TurnRecord, other_task_due, sort_turns, turn_delay


class FakeConfig:
    config_name = 'template'
    single_task = False
    turn = None

    def __init__(self, share=2, mode='codex'):
        self.task = ''
        self.share = share
        self.mode = mode
        self.servertime = ServerTime(8)
        self.due = []
        self.delayed = []

    def cross_get(self, task, group, arg, default=None):
        if arg == 'NextRun':
            return getnow() - timedelta(seconds=1)
        return {'ExploreShare': self.share, 'Mode': self.mode}.get(arg, default)

    def get_task_schedule(self):
        return sort_turns(self, items(*self.due), turn=self.turn), []

    def task_delay(self, minute=None, server_update=None, target=None, task=None):
        self.delayed.append((task, minute, server_update, target))


def items(*names):
    return [SimpleNamespace(TaskName=name) for name in names]


def names(tasks):
    return [t.TaskName for t in tasks]


@pytest.fixture(autouse=True)
def project(tmp_path, monkeypatch):
    from alasio.ext import env
    from alasio.ext.path import PathStr
    monkeypatch.setattr(env, 'PROJECT_ROOT', PathStr.new(str(tmp_path)))


class TestSort:
    def test_ordinary_tasks_first(self):
        tasks = items('HomeProduce', 'WorldExplore', 'Oculus', 'Gather', 'Chest', 'ParticleFarm', 'DataUpdate')
        assert names(sort_turns(FakeConfig(), tasks)) == [
            'HomeProduce', 'Oculus', 'DataUpdate', 'Chest', 'Gather', 'WorldExplore', 'ParticleFarm']

    def test_no_open_ended_task(self):
        tasks = items('Dungeon', 'DailyQuest')
        assert sort_turns(FakeConfig(), tasks) is tasks

    def test_side_quests_take_turns(self):
        """It came back every 30 min before the others: they had no time left"""
        config = FakeConfig()
        TurnRecord(config).add('SideQuest', 1800)
        assert names(sort_turns(config, items('SideQuest', 'Dungeon', 'Gather'))) == ['Dungeon', 'Gather', 'SideQuest']

    def test_least_time_first(self):
        config = FakeConfig()
        record = TurnRecord(config)
        record.add('Chest', 600)
        record.add('WorldExplore', 1000)
        record.add('Gather', 700)
        # WorldExplore has a double share: 1000 s count as 500
        assert names(sort_turns(config, items('WorldExplore', 'Gather', 'Chest'))) == [
            'WorldExplore', 'Chest', 'Gather']

    def test_story_waits_for_all_others(self, clock):
        config = FakeConfig()
        TurnRecord(config).add('WorldExplore', 3 * 3600)
        due = items('StoryQuest', 'WorldExplore')
        assert names(sort_turns(config, due)) == ['WorldExplore', 'StoryQuest']
        assert names(sort_turns(config, items('StoryQuest', 'SideQuest'))) == ['SideQuest', 'StoryQuest']
        # Not even its running slice is kept
        assert names(sort_turns(config, due, turn=Turn('StoryQuest'))) == ['WorldExplore', 'StoryQuest']

    def test_new_day(self, monkeypatch):
        config = FakeConfig()
        TurnRecord(config).add('Chest', 600)
        assert TurnRecord(config).load() == {'Chest': 600}
        monkeypatch.setattr(TurnRecord, '_day', lambda self: 'tomorrow')
        assert TurnRecord(config).load() == {}

    @pytest.mark.parametrize('mode, used, first', [
        # A target a day: an ordinary task
        ('codex', 900, True),
        # The first round of the day keeps its place, the others take turns
        ('farm', 0, True),
        ('farm', 900, False),
    ])
    def test_kibo_catch(self, mode, used, first):
        config = FakeConfig(mode=mode)
        if used:
            TurnRecord(config).add('KiboCatch', used)
        order = names(sort_turns(config, items('KiboCatch', 'DailyQuest', 'WorldExplore')))
        assert order == (['KiboCatch', 'DailyQuest', 'WorldExplore'] if first else
                         ['DailyQuest', 'WorldExplore', 'KiboCatch'])

    def test_running_task_keeps_its_slice(self, clock):
        """Stroll asks task_switched() after each leg"""
        config = FakeConfig()
        TurnRecord(config).add('Stroll', 900)
        turn = Turn('Stroll')
        due = items('Gather', 'Stroll')
        assert names(sort_turns(config, due, turn=turn)) == ['Stroll', 'Gather']
        # An ordinary task still comes first
        assert names(sort_turns(config, items('Dungeon', 'Gather', 'Stroll'), turn=turn))[0] == 'Dungeon'
        clock.tick(SLICE_MINUTES * 60)
        assert names(sort_turns(config, due, turn=turn)) == ['Gather', 'Stroll']


@pytest.mark.parametrize('share', [1, 2, 4])
def test_a_day_of_four_tasks(share):
    """12-2026: with all four due only WorldExplore ran, 36 min a slice"""
    minutes = {'WorldExplore': 36, 'Gather': 30, 'Chest': 38, 'ParticleFarm': 31}
    config = FakeConfig(share=share)
    record = TurnRecord(config)
    total = dict.fromkeys(minutes, 0)
    first = {}
    clock = 0
    while clock < 20 * 60:
        task = names(sort_turns(config, items(*minutes)))[0]
        first.setdefault(task, clock)
        clock += minutes[task]
        total[task] += minutes[task]
        record.add(task, minutes[task] * 60)
    # Everyone had a slice within two hours, then the time goes by share
    assert max(first.values()) <= 120
    for task in ('Gather', 'Chest', 'ParticleFarm'):
        assert total['WorldExplore'] / total[task] == pytest.approx(share, rel=0.25)


def test_a_day_with_every_open_ended_task():
    """养成活动 plays 60 min a slice, 支线 30: nobody waits for the whole day"""
    minutes = dict.fromkeys(OPEN_ENDED, 30) | {'WorldExplore': 36, 'Chest': 38, 'EventSim': 60}
    config = FakeConfig(mode='farm')
    record = TurnRecord(config)
    total = dict.fromkeys(minutes, 0)
    first = {}
    clock = 0
    while clock < 20 * 60:
        task = names(sort_turns(config, items(*minutes)))[0]
        first.setdefault(task, clock)
        clock += minutes[task]
        total[task] += minutes[task]
        record.add(task, minutes[task] * 60)
    # The main story waits for all others by design
    assert set(first) == set(OPEN_ENDED) - {'StoryQuest'}
    assert max(first.values()) <= 330
    shares = [total[task] for task in first if task != 'WorldExplore']
    assert max(shares) <= 2 * min(shares)


def test_every_task_has_a_place():
    """A task that is not in scheduler_priority never runs, without a word"""
    mod = Config('template').mod
    scheduled = {task for task, ref in mod.task_index_data().items()
                 if (group := getattr(ref, 'group', {}).get('Scheduler')) is not None and group.task == task}
    placed = {task for task, _ in mod.iter_task_scheduler_group()}
    assert scheduled == placed and set(OPEN_ENDED) < placed


class TestHelpers:
    def test_turn_delay(self):
        config = FakeConfig()
        turn_delay(config, more=True)
        turn_delay(config, more=False)
        (_, _, _, target), (_, _, update, _) = config.delayed
        assert abs((target - getnow()).total_seconds()) < 5
        assert update is True

    def test_other_task_due(self):
        config = FakeConfig()
        config.task = 'StoryQuest'
        config.due = ['StoryQuest']
        assert other_task_due(config) == ''
        config.due = ['StoryQuest', 'Dungeon', 'Gather']
        assert other_task_due(config) == 'Dungeon'
        config.single_task = True
        assert other_task_due(config) == ''


class TestScheduler:
    @pytest.fixture
    def scheduler(self):
        out = Scheduler('template')
        out.__dict__['config'] = FakeConfig()
        return out

    def test_time_is_measured(self, scheduler, clock):
        def gather():
            assert scheduler.config.turn.task == 'Gather'
            clock.tick(1800)

        scheduler.__dict__['Gather'] = gather
        assert scheduler._run_task('Gather') is True
        assert scheduler.config.turn is None
        assert TurnRecord(scheduler.config).load() == {'Gather': 1800}
        assert scheduler.config.delayed == []

    def test_empty_slices_do_not_spin(self, scheduler, clock):
        scheduler.__dict__['Gather'] = lambda: clock.tick(3)
        scheduler._run_task('Gather')
        assert scheduler.config.delayed == [('Gather', turns.SHORT_SLICE_DELAY, None, None)]


def test_config_sorts_the_queue(monkeypatch):
    config = Config('template')
    monkeypatch.setattr(type(config.mod), 'get_task_schedule', lambda self, *args, **kwargs: (
        items('WorldExplore', 'Oculus', 'Chest'), items('Dungeon')))
    pending, waiting = config.get_task_schedule()
    assert names(pending) == ['Oculus', 'Chest', 'WorldExplore']
    assert names(waiting) == ['Dungeon']
