"""What the scheduler tells the player when it stops, pauses a task or goes on, and what it keeps for the report"""
from datetime import timedelta
from types import SimpleNamespace

import pytest
from alasio.base.scheduler.scheduler import AlasioScheduler, SchedulerError
from alasio.base.scheduler.task_record import TaskRecordError
from alasio.base.timer import getnow

from module.exception import GameMaintenanceError, GameNotRunningError, GameStuckError, NeedPlayerError
from module.main import Scheduler
from module.pause import PauseEntry
from tests.scheduler import test_pause
from tests.scheduler.test_pause import TaskScheduler, stuck

project = test_pause.project


class Told(TaskScheduler):
    """The hooks of the real scheduler, the messages stay here"""
    notify_pause = Scheduler.notify_pause
    notify_resume = Scheduler.notify_resume


@pytest.fixture
def sent(monkeypatch):
    out = []

    def send(config, event, title, lines):
        out.append((event, title, list(lines)))
        return True

    monkeypatch.setattr('module.notify.send', send)
    return out


@pytest.fixture
def scheduler(sent):
    return Told()


class TestPause:
    def test_only_the_first_pause_of_a_row_is_sent(self, scheduler, sent):
        scheduler.errors['Dungeon'] = stuck(4)
        for _ in range(4):
            scheduler._run_task('Dungeon')
            scheduler._run_task('Gather')
            entry = scheduler.pause_record.get('Dungeon')
            if entry.pauses:
                # The pause is over, else this is a run by the player and starts a new row
                entry.until = getnow() - timedelta(seconds=1)
                scheduler.pause_record.save({'Dungeon': entry})
        assert entry.pauses > 1
        assert [event for event, _, _ in sent] == ['pause']
        _, title, lines = sent[0]
        assert title.startswith('「') and '暂停' in title and 'Dungeon' not in title
        assert '怎么办' in lines[1] and '再试这个任务' in lines[2]

    def test_a_game_that_is_back_is_told(self, scheduler, sent):
        scheduler.errors['RestartGame'] = [GameMaintenanceError('维护')]
        scheduler._run_task('RestartGame')
        scheduler._run_task('RestartGame')
        assert [(event, title) for event, title, _ in sent] == [
            ('pause', '游戏进不去：游戏正在维护'), ('pause', '游戏恢复了')]

    def test_a_task_that_works_again_is_not_told(self, scheduler, sent):
        now = getnow()
        scheduler.notify_resume(PauseEntry(task='Dungeon', reason='stuck', since=now, until=now + timedelta(hours=1)))
        assert sent == []


class TestStop:
    def stop(self, monkeypatch, scheduler, cause):
        def loop(self):
            raise SchedulerError from cause

        monkeypatch.setattr(AlasioScheduler, '_task_loop', loop)
        scheduler.config.task = 'Dungeon'
        with pytest.raises(SchedulerError):
            scheduler._task_loop()

    def test_the_reason_is_sent(self, monkeypatch, scheduler, sent):
        self.stop(monkeypatch, scheduler, NeedPlayerError('no_device'))
        (event, title, lines), = sent
        assert (event, title) == ('stop', 'APC 停了：没找到模拟器')
        assert '模拟器' in lines[1] and lines[2].startswith('停在：')
        assert scheduler.history.today()['tasks']['Dungeon']['error'] == 'no_device'

    def test_nothing_works(self, monkeypatch, scheduler, sent):
        scheduler.failure_streak.tasks[:] = ['Dungeon', 'Gather', 'Chest', 'Dungeon', 'Gather']
        self.stop(monkeypatch, scheduler, None)
        assert sent[0][1] == f'APC 停了：{scheduler._stop_reason(None).title()}'
        assert scheduler._stop_reason(None).key == 'nothing_works'

    def test_limit_of_upstream_names_the_last_failure(self, scheduler):
        scheduler._task_error = GameNotRunningError('')
        assert scheduler._stop_reason(TaskRecordError('3 times')).key == 'game_not_running'

    def test_a_failing_message_does_not_hide_the_stop(self, monkeypatch, scheduler):
        def send(*args):
            raise OSError('no network')

        monkeypatch.setattr('module.notify.send', send)
        self.stop(monkeypatch, scheduler, GameStuckError('Wait too long'))


class TestHistory:
    def test_runs_are_counted(self, scheduler):
        scheduler.errors['Dungeon'] = stuck(1)
        scheduler._run_task('Dungeon')
        assert scheduler.history.today()['tasks']['Dungeon']['error'] == 'stuck'
        scheduler._run_task('Dungeon')
        row = scheduler.history.today()['tasks']['Dungeon']
        assert (row['runs'], row['failed'], row['error']) == (2, 1, '')

    def test_a_full_box_is_told_once_a_day(self, monkeypatch, scheduler, sent):
        box = SimpleNamespace(fill=[600, 600])
        monkeypatch.setattr(scheduler.history, 'task_done', lambda *args: {'level': {'box': box.fill}})
        for _ in range(3):
            scheduler._run_task('Gather')
        assert [event for event, _, _ in sent] == ['need_you']

    def test_history_is_no_reason_to_stop(self, monkeypatch, scheduler):
        def broken(*args):
            raise OSError('disk full')

        monkeypatch.setattr(scheduler.history, 'task_done', broken)
        assert scheduler._run_task('Gather') is True
