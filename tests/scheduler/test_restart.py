from contextlib import contextmanager
from datetime import timedelta
from types import SimpleNamespace

import pytest
from alasio.base.scheduler.scheduler import AlasioScheduler
from alasio.base.timer import getnow
from alasio.ext import env
from alasio.ext.path import PathStr

from module.exception import GameNotRunningError
from module.main import Scheduler, _RestartCalled


class FakeConfig:
    """
    NextRun of the restart tasks, task_call and task_delay, nothing else
    """

    def __init__(self, **next_run):
        far = getnow() + timedelta(days=1)
        self.next_run = {'RestartDevice': far, 'RestartGame': far}
        self.next_run.update(next_run)
        self.delayed = []
        self.single_task = False
        self.Error = SimpleNamespace(HandleError=True)
        self.servertime = SimpleNamespace(get_next_update=lambda reset: far)

    @contextmanager
    def batch_set(self):
        yield

    def task_delay(self, server_update=None, target=None, task=None):
        self.delayed.append(task)

    def task_call(self, task):
        self.next_run[task] = getnow() - timedelta(seconds=1)

    def cross_get(self, task, group, arg, default=None):
        if group == 'Scheduler' and arg == 'NextRun':
            return self.next_run.get(task, default)
        return default


class FakeDevice:
    def __init__(self, running):
        self.running = running

    def app_is_running(self):
        return self.running


class RestartScheduler(Scheduler):
    def NotRunning(self):
        raise GameNotRunningError('Synthetic game not running')

    def Fine(self):
        return True


@pytest.fixture(autouse=True)
def project(tmp_path, monkeypatch):
    """The record of failures is written next to the configs"""
    monkeypatch.setattr(env, 'PROJECT_ROOT', PathStr.new(str(tmp_path)))


def scheduler_of(config, running=True):
    scheduler = RestartScheduler('template')
    scheduler.__dict__['config'] = config
    scheduler.__dict__['device'] = FakeDevice(running)
    return scheduler


def task(name):
    return SimpleNamespace(TaskName=name)


def test_skip_due_restart_when_the_game_runs():
    config = FakeConfig()
    scheduler = scheduler_of(config, running=True)
    assert scheduler._skip_first_tasks([task('RestartGame'), task('Home')], task('RestartGame')) is True
    assert config.delayed == ['RestartGame']
    assert 'RestartGame' not in scheduler.skip_first_tasks


def test_run_due_restart_when_the_game_is_not_running():
    config = FakeConfig()
    scheduler = scheduler_of(config, running=False)
    assert scheduler._skip_first_tasks([task('RestartGame')], task('RestartGame')) is False
    assert config.delayed == []
    assert not scheduler.skip_first_tasks


def test_first_task_not_a_restart_ends_the_skip():
    config = FakeConfig()
    scheduler = scheduler_of(config)
    assert scheduler._skip_first_tasks([task('Home')], task('Home')) is False
    assert not scheduler.skip_first_tasks
    # A restart called afterwards (game stuck) is not skipped
    assert scheduler._skip_first_tasks([task('RestartGame')], task('RestartGame')) is False
    assert config.delayed == []


def test_failed_task_during_wait_raises_the_restart():
    config = FakeConfig()
    scheduler = scheduler_of(config)
    scheduler._waiting = True
    with pytest.raises(_RestartCalled):
        scheduler._run_task('NotRunning')
    # Outside the wait a failure only returns False, as upstream
    scheduler._waiting = False
    assert scheduler._run_task('NotRunning') is False


def test_wait_stops_for_a_restart(monkeypatch):
    """GotoMain before the wait finds the game not running: the wait ends and the restart runs next"""
    config = FakeConfig()
    scheduler = scheduler_of(config)

    def upstream_wait(self, task, future):
        self._run_task('NotRunning')
        return True

    monkeypatch.setattr(AlasioScheduler, '_wait_future', upstream_wait)
    assert scheduler._wait_future('Home', getnow() + timedelta(hours=3)) is False
    assert scheduler._waiting is False


def test_wait_continues_without_a_restart(monkeypatch):
    config = FakeConfig()
    scheduler = scheduler_of(config)

    def upstream_wait(self, task, future):
        assert self._run_task('Fine') is True
        return True

    monkeypatch.setattr(AlasioScheduler, '_wait_future', upstream_wait)
    assert scheduler._wait_future('Home', getnow() + timedelta(hours=3)) is True
