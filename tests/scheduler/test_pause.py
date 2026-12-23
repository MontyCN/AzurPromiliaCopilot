"""Failing tasks are paused and the scheduler goes on, module/pause.py"""
import time
from contextlib import contextmanager
from datetime import timedelta
from types import SimpleNamespace

import numpy as np
import pytest
from alasio.base.scheduler.scheduler import AlasioScheduler, SchedulerError, SchedulerStop
from alasio.base.scheduler.task_record import TaskRecord
from alasio.base.timer import getnow
from alasio.ext import env
from alasio.ext.path import PathStr

from module import pause
from module.exception import (
    BrowserInUseError, GameMaintenanceError, GameNotRunningError, GameStuckError, RequestHumanTakeover, ScriptError,
    GameUpdateError, TaskStop, session_terminated)
from module.main import IDLE_RETRY, Scheduler, _RestartCalled
from module.pause import PauseRecord

MAINTENANCE = '《云·蓝色星原》目前正在维护更新中，星临者暂时将无法登录游戏'
RESET_IN = timedelta(hours=9)


class FakeConfig:
    """NextRun of the tasks in memory"""
    config_name = 'template'

    def __init__(self):
        self.single_task = False
        self.task = ''
        self.next_run = {}
        self.called = []
        self.Error = SimpleNamespace(HandleError=True)
        self.reset = getnow() + RESET_IN
        self.servertime = SimpleNamespace(
            get_next_update=lambda reset: self.reset, get_last_update=lambda reset: self.reset - timedelta(days=1))

    @contextmanager
    def batch_set(self):
        yield

    def release(self):
        pass

    def config_cache(self):
        pass

    def init_task(self, task=None):
        pass

    def task_call(self, task, force_call=True):
        self.called.append(task)
        self.next_run[task] = getnow() - timedelta(seconds=1)

    def task_delay(self, minute=None, server_update=None, target=None, task=None):
        self.next_run[task] = target

    def cross_get(self, task, group, arg, default=None):
        return self.next_run.get(task, default) if arg == 'NextRun' else default

    def cross_set(self, task, group, arg, value):
        self.next_run[task] = value


class TaskScheduler(Scheduler):
    """Its tasks raise what `errors` says, one after the other, and succeed when nothing is left"""

    def __init__(self):
        super().__init__('template')
        self.__dict__['config'] = FakeConfig()
        self.__dict__['device'] = SimpleNamespace(screenshot_deque=[], dialog_deque=[])
        self.errors = {}
        self.paused = []
        self.resumed = []
        self.waits = []

    def __getattribute__(self, name):
        if name in ('Dungeon', 'Gather', 'Chest', 'Shop', 'RestartGame', 'GotoMain'):
            return lambda: self.play(name)
        return super().__getattribute__(name)

    def play(self, name):
        errors = self.errors.get(name)
        if errors:
            raise errors.pop(0)

    def _save_error_log(self):
        pass

    def _on_idle(self):
        pass

    def _restart_wait(self, until):
        self.waits.append(round((until - getnow()).total_seconds() / 60))
        return True

    def notify_pause(self, entry):
        self.paused.append((entry.task, entry.reason))

    def notify_resume(self, entry):
        self.resumed.append(entry.task)


@pytest.fixture(autouse=True)
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(env, 'PROJECT_ROOT', PathStr.new(str(tmp_path)))
    monkeypatch.setattr('alasio.base.scheduler.scheduler.interruptable_sleep', lambda second: True)
    TaskRecord().clear()
    yield
    TaskRecord().clear()


@pytest.fixture
def scheduler():
    return TaskScheduler()


def minutes(scheduler, task):
    """Minutes until `task` runs again"""
    return round((scheduler.config.next_run[task] - getnow()).total_seconds() / 60)


def stuck(n):
    return [GameStuckError('Wait too long') for _ in range(n)]


class TestPause:
    def test_steps(self, scheduler):
        scheduler.errors['Dungeon'] = stuck(5)
        assert scheduler._run_task('Dungeon') is False
        # The first time it is retried at once, after a restart
        assert 'Dungeon' not in scheduler.config.next_run
        assert scheduler.config.called == ['RestartGame']
        steps = []
        for _ in range(4):
            # Its time has come, it is not the player who runs it
            entry = scheduler.pause_record.get('Dungeon')
            if entry.until:
                entry.until = getnow() - timedelta(seconds=1)
                scheduler.pause_record.save({'Dungeon': entry})
            scheduler._run_task('Chest')
            assert scheduler._run_task('Dungeon') is False
            steps.append(minutes(scheduler, 'Dungeon'))
        assert steps == [30, 120, 540, 540]
        assert scheduler.paused == [('Dungeon', 'stuck')] * 4
        assert scheduler._run_task('Dungeon') is True
        assert scheduler.resumed == ['Dungeon']
        assert scheduler.pause_record.load() == {}

    def test_pause_ends_at_the_reset(self, scheduler):
        scheduler.config.reset = getnow() + timedelta(minutes=10)
        scheduler.errors['Dungeon'] = stuck(2)
        scheduler._run_task('Dungeon')
        scheduler._run_task('Dungeon')
        assert minutes(scheduler, 'Dungeon') == 10

    def test_spending_task_rests_at_once(self, scheduler):
        scheduler.errors['Shop'] = stuck(1)
        scheduler._run_task('Shop')
        assert minutes(scheduler, 'Shop') == 540

    @pytest.mark.parametrize('task, level, tries', [
        # Black: the connection is gone though the client still runs. One more try, then it rests
        ('Shop', 0, [None, 540]),
        # A page of the game: its own failure
        ('Shop', 200, [540]),
        # A task that buys nothing goes its own steps
        ('Dungeon', 0, [None, 30]),
    ])
    def test_stuck_on_a_black_picture(self, scheduler, monkeypatch, task, level, tries):
        ticks = iter(range(0, 6000, 60))
        monkeypatch.setattr('module.main.time.perf_counter', lambda: next(ticks))
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        # The lines of text on a page
        image[:40] = level
        rescued = []
        monkeypatch.setattr(scheduler, '_rescue_game', lambda: rescued.append(task) or False)
        monkeypatch.setattr(scheduler, '_stop_on_client_check', lambda failed=True: None)
        scheduler.device.screenshot_deque = [{'image': image}] * 5
        for wait in tries:
            scheduler.errors[task] = stuck(1)
            assert scheduler._run_task(task) is False
            entry = scheduler.pause_record.get(task)
            assert (round((entry.until - getnow()).total_seconds() / 60) if entry.until else None) == wait
        black = task == 'Shop' and not level
        assert bool(rescued) is not black
        assert (entry.reason == 'game_not_running') is black

    @pytest.mark.parametrize('weekly, waits', [
        (timedelta(days=3), [None, 540, 540]),
        # Sunday night: the goods of the week are lost at the reset
        (timedelta(hours=5), [None, 30, 540]),
    ])
    def test_spending_task_that_was_cut_off(self, weekly, waits):
        record = PauseRecord('template')
        now = getnow()
        for wait in waits:
            entry = record.fail('Shop', GameNotRunningError('Cloud session terminated'), reset=now + RESET_IN,
                                weekly_reset=now + weekly, now=now)
            assert (entry.until and round((entry.until - now).total_seconds() / 60)) == wait

    def test_own_failure_of_a_spending_task_after_a_cut(self):
        record = PauseRecord('template')
        now = getnow()
        record.fail('Shop', GameNotRunningError(''), reset=now + RESET_IN, weekly_reset=now + timedelta(hours=5))
        entry = record.fail('Shop', GameStuckError(''), reset=now + RESET_IN, weekly_reset=now + timedelta(hours=5))
        assert entry.until == now + RESET_IN

    def test_run_by_the_player(self, scheduler):
        scheduler.errors['Dungeon'] = stuck(3)
        scheduler._run_task('Dungeon')
        scheduler._run_task('Dungeon')
        assert [e.task for e in PauseRecord('template').active()] == ['Dungeon']
        # Before its time: from the GUI. It starts anew, the next failure is a first one
        del scheduler.config.next_run['Dungeon']
        scheduler._run_task('Dungeon')
        assert scheduler.resumed == ['Dungeon']
        assert 'Dungeon' not in scheduler.config.next_run
        assert PauseRecord('template').active() == []

    @pytest.mark.parametrize('error', [ValueError('list index'), ScriptError('no such asset')])
    def test_exception_does_not_stop_the_scheduler(self, scheduler, error):
        scheduler.errors['Dungeon'] = [error, error]
        assert scheduler._run_task('Dungeon') is False
        assert scheduler.config.called == ['RestartGame']
        scheduler._run_task('Dungeon')
        entry = PauseRecord('template').active()[0]
        assert (entry.reason, entry.error, entry.failures) == ('exception', type(error).__name__, 2)

    def test_human_takeover_stops(self, scheduler):
        scheduler.errors['Dungeon'] = [RequestHumanTakeover('Log in first')]
        with pytest.raises(SchedulerError):
            scheduler._run_task('Dungeon')

    @pytest.mark.parametrize('attr', ['handle_error', 'single_task'])
    def test_exception_stops_without_the_setting(self, scheduler, attr):
        """启用异常处理 off, or one task run on its own"""
        if attr == 'handle_error':
            scheduler.config.Error.HandleError = False
        else:
            scheduler.config.single_task = True
        scheduler.errors['Dungeon'] = [ValueError()]
        with pytest.raises(SchedulerError):
            scheduler._run_task('Dungeon')
        assert scheduler.pause_record.load() == {}

    def test_game_gone_before_the_task_is_no_failure_of_it(self, scheduler):
        scheduler.errors['Dungeon'] = [GameNotRunningError('Cloud game is not running') for _ in range(3)]
        scheduler._run_task('Dungeon')
        assert scheduler.pause_record.load() == {}
        # But the game was just started: now it is the task that ends it
        for failures in (1, 2):
            scheduler._run_task('RestartGame')
            scheduler._run_task('Dungeon')
            assert scheduler.pause_record.get('Dungeon').failures == failures

    def test_nothing_works(self, scheduler):
        for task in ('Dungeon', 'Gather', 'Chest'):
            scheduler.errors[task] = stuck(2)
        with pytest.raises(SchedulerError):
            for task in ('Dungeon', 'Dungeon', 'Gather', 'Gather', 'Chest'):
                scheduler._run_task('RestartGame')
                last = task
                scheduler._run_task(task)
        assert last == 'Chest'

    def test_one_success_between_goes_on(self, scheduler):
        for task in ('Dungeon', 'Gather', 'Chest'):
            scheduler.errors[task] = stuck(2)
        for task in ('Dungeon', 'Dungeon', 'Gather', 'Gather', 'Shop', 'Chest', 'Chest'):
            scheduler._run_task(task)
        assert len(PauseRecord('template').active()) == 3

    def test_new_version_clears(self, scheduler, monkeypatch):
        monkeypatch.setattr(pause, 'apc_version', lambda: '0.4.11')
        monkeypatch.setattr('module.main.apc_version', lambda: '0.4.11')
        scheduler.errors['Dungeon'] = stuck(2)
        scheduler._run_task('Dungeon')
        scheduler._run_task('Dungeon')
        scheduler._pause_ended_by_update()
        assert minutes(scheduler, 'Dungeon') == 30
        scheduler._pause_version_checked = False
        monkeypatch.setattr('module.main.apc_version', lambda: '0.4.12')
        scheduler._pause_ended_by_update()
        assert minutes(scheduler, 'Dungeon') == 0
        assert scheduler.resumed == ['Dungeon']

    def test_failing_notification(self, scheduler, monkeypatch):
        def broken(entry):
            raise OSError('no network')

        monkeypatch.setattr(scheduler, 'notify_pause', broken)
        scheduler.errors['Shop'] = stuck(1)
        assert scheduler._run_task('Shop') is False
        assert minutes(scheduler, 'Shop') == 540

    def test_idle_task_does_not_restart_for_ever(self, scheduler):
        scheduler.errors['GotoMain'] = stuck(9)
        scheduler._waiting = True
        for _ in range(IDLE_RETRY):
            with pytest.raises(_RestartCalled):
                scheduler._run_task('GotoMain')
        assert scheduler._run_task('GotoMain') is False


class TestRestart:
    def test_texts_of_the_client(self):
        assert isinstance(session_terminated('Cloud session terminated', MAINTENANCE), GameMaintenanceError)
        error = session_terminated('Cloud session terminated', '网络连接已断开')
        assert isinstance(error, GameNotRunningError) and not isinstance(error, GameMaintenanceError)
        assert not isinstance(session_terminated('Cloud session terminated', None), GameMaintenanceError)

    def test_maintenance(self, scheduler):
        """12-17: the scheduler ended a minute after the maintenance began, at 06:00"""
        scheduler.errors['RestartGame'] = [session_terminated('', MAINTENANCE) for _ in range(6)]
        for _ in range(6):
            assert scheduler._run_task('RestartGame') is False
        assert scheduler.waits == [5, 10, 20, 30, 30, 30]
        # One notification for the whole outage
        assert scheduler.paused == [('RestartGame', 'maintenance')]
        assert scheduler._run_task('RestartGame') is True
        assert scheduler.resumed == ['RestartGame']
        # The compensation in the mail, the goods of the new version
        assert scheduler.config.called[-2:] == ['Freebies', 'DataUpdate']
        # Training.Done is dropped, cross_set() of this config keeps the last value: new lessons are looked for
        assert scheduler.config.next_run['Training'] == ''

    def test_browser_does_not_start(self, scheduler):
        """12-22 08:09: the first failed launch ended the scheduler"""
        scheduler.errors['RestartGame'] = [GameNotRunningError('Cloud game browser did not start')] * 7
        for _ in range(7):
            scheduler._run_task('RestartGame')
        assert scheduler.waits == [1, 5, 10, 20, 30, 30]
        assert scheduler.paused == [('RestartGame', 'game_not_running')]
        scheduler._run_task('RestartGame')
        assert 'Freebies' not in scheduler.config.called

    def test_browser_in_use(self, scheduler):
        """Another APC plays: wait for it however long it takes, then go on"""
        looks = [True] * 200 + [False]
        scheduler.device.browser_in_use = lambda: looks.pop(0)
        real = pause.PauseRecord.fail_restart

        def fail_restart(record, task, error, seconds=0., minutes=None):
            entries = record.load()
            if task in entries:
                entries[task].since -= timedelta(minutes=5)
                record.save(entries)
            return real(record, task, error, seconds=seconds)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(pause.PauseRecord, 'fail_restart', fail_restart)
            scheduler.errors['RestartGame'] = [BrowserInUseError('云游戏浏览器正被另一个正在运行的 APC 使用')]
            assert scheduler._run_task('RestartGame') is False
        # 16 h, and the restart task ran only once: one block in the log
        assert scheduler.waits == [1, 2] + [5] * 199
        assert looks == []
        assert scheduler.paused == [('RestartGame', 'browser_in_use')]
        assert '另一个正在运行的 APC' in scheduler.pause_record.get('RestartGame').detail
        assert scheduler.config.called[-1] == 'RestartGame'
        assert scheduler._run_task('RestartGame') is True
        assert scheduler._run_task('Dungeon') is True

    def test_player_changes_the_config_while_the_browser_is_in_use(self, scheduler, monkeypatch):
        """It may be another platform now: the restart is tried"""
        monkeypatch.setattr(scheduler, '_restart_wait', lambda until: False)
        scheduler.device.browser_in_use = lambda: True
        scheduler.errors['RestartGame'] = [BrowserInUseError('')]
        scheduler._run_task('RestartGame')
        assert scheduler.config.called[-1] == 'RestartGame'

    def test_one_failure_is_not_told(self, scheduler):
        scheduler.errors['RestartGame'] = [GameNotRunningError('')]
        scheduler._run_task('RestartGame')
        scheduler._run_task('RestartGame')
        assert (scheduler.waits, scheduler.paused, scheduler.resumed) == ([], [], [])

    def test_give_up(self, scheduler):
        scheduler.errors['RestartGame'] = [GameNotRunningError('')] * 2
        scheduler._run_task('RestartGame')
        entry = scheduler.pause_record.get('RestartGame')
        entry.last -= timedelta(hours=pause.RESTART_GIVE_UP, minutes=1)
        scheduler.pause_record.save({'RestartGame': entry})
        with pytest.raises(SchedulerError):
            scheduler._run_task('RestartGame')
        # The next start of the scheduler begins anew
        assert scheduler.pause_record.load() == {}

    def test_player_stops_the_start(self, scheduler):
        """The cloud start gives up with TaskStop when APC is stopped in the queue: the game is not back"""
        scheduler.errors['RestartGame'] = [GameMaintenanceError('维护'), TaskStop('given up')]
        scheduler._run_task('RestartGame')
        called = list(scheduler.config.called)
        assert scheduler._run_task('RestartGame') is True
        assert scheduler.resumed == []
        assert scheduler.config.called == called
        assert scheduler.pause_record.get('RestartGame').reason == 'maintenance'

    def test_each_kind_of_outage_is_told(self, scheduler):
        """The maintenance is over, but the game does not start"""
        scheduler.errors['RestartGame'] = [GameMaintenanceError('维护')] * 2 + [GameNotRunningError('')] * 5
        for _ in range(7):
            scheduler._run_task('RestartGame')
        assert scheduler.paused == [('RestartGame', 'maintenance'), ('RestartGame', 'game_not_running')]
        scheduler._run_task('RestartGame')
        assert scheduler.resumed == ['RestartGame']

    def test_failure_of_yesterday_does_not_count(self, scheduler):
        """The player stopped APC during an outage, the next day the first start fails once"""
        scheduler.errors['RestartGame'] = [GameNotRunningError('')] * 4
        for _ in range(3):
            scheduler._run_task('RestartGame')
        entry = scheduler.pause_record.get('RestartGame')
        entry.since -= timedelta(hours=15)
        entry.until -= timedelta(hours=14)
        scheduler.pause_record.save({'RestartGame': entry})
        assert scheduler._run_task('RestartGame') is False
        assert scheduler.pause_record.get('RestartGame').failures == 1

    @pytest.mark.parametrize('error', [GameMaintenanceError('维护'), BrowserInUseError('')])
    def test_failure_after_a_long_wait_does_not_give_up(self, scheduler, error):
        """15 h of maintenance, then the game comes back and its first start fails"""
        scheduler.device.browser_in_use = lambda: False
        scheduler.errors['RestartGame'] = [error, GameStuckError('')]
        scheduler._run_task('RestartGame')
        entry = scheduler.pause_record.get('RestartGame')
        entry.since -= timedelta(hours=15)
        scheduler.pause_record.save({'RestartGame': entry})
        assert scheduler._run_task('RestartGame') is False
        entry = scheduler.pause_record.get('RestartGame')
        # Its steps are its own
        assert entry.tries['stuck'] == 1 and entry.lost < 1

    def outage(self, scheduler, errors, hours=24, minutes=3):
        """
        Starts that take `minutes` and end in `errors` in turn

        Returns:
            tuple[int, int]: Starts, and hours until it gave up, None if it did not
        """
        start = now = getnow()
        starts = 0
        while now - start < timedelta(hours=hours):
            now += timedelta(minutes=minutes)
            entry, give_up = scheduler.pause_record.fail_restart(
                'RestartGame', errors[starts % len(errors)], seconds=minutes * 60, now=now)
            starts += 1
            if give_up:
                return starts, round((now - start).total_seconds() / 3600)
            now = max(now, entry.until)
        return starts, None

    @pytest.mark.parametrize('errors,starts,give_up', [
        ([GameUpdateError('')], 50, None),
        ([GameNotRunningError('')], 30, 12),
        # A reason that comes and goes does not start the steps anew, nor the time to give up
        ([GameUpdateError(''), GameNotRunningError('')], 55, 24),
        ([GameMaintenanceError('维护'), GameNotRunningError('')], 55, 24),
        ([GameMaintenanceError('维护'), GameUpdateError('')], 55, None),
        ([GameStuckError(''), GameNotRunningError('')], 35, 12),
    ])
    def test_alternating_reasons(self, scheduler, errors, starts, give_up):
        count, hours = self.outage(scheduler, errors, hours=30 if give_up else 24)
        assert count <= starts
        assert hours is None if give_up is None else abs(hours - give_up) <= 2

    def test_a_start_that_takes_hours_is_the_same_outage(self, scheduler):
        """The queue after the maintenance"""
        now = getnow()
        record = scheduler.pause_record
        record.fail_restart('RestartGame', GameMaintenanceError('维护'), now=now)
        entry, _ = record.fail_restart(
            'RestartGame', GameNotRunningError(''), seconds=3 * 3600, now=now + timedelta(hours=3, minutes=5))
        assert 'maintenance' in entry.tries

    def test_an_outage_is_no_failure_of_the_tasks(self, scheduler):
        scheduler.errors['RestartGame'] = [GameNotRunningError('')] * 9
        for _ in range(9):
            scheduler._run_task('RestartGame')
        assert scheduler.failure_streak.tasks == []

    def test_player_stops_the_wait(self, scheduler, monkeypatch):
        import threading

        class Bridge:
            scheduler_stopping = threading.Event()

            def send_worker_state(self, state):
                pass

        monkeypatch.setattr('module.main.BackendBridge', Bridge)
        monkeypatch.setattr('module.main.ConfigWatcher', lambda name: SimpleNamespace(init=lambda: None))
        threading.Timer(0.2, Bridge.scheduler_stopping.set).start()
        start = time.monotonic()
        with pytest.raises(SchedulerStop):
            Scheduler._restart_wait(scheduler, getnow() + timedelta(hours=1))
        assert time.monotonic() - start < 5


class TestLoop:
    def test_upstream_limit_is_not_reached(self, scheduler, monkeypatch):
        """12-20: 3 failures of one task in a row ended the scheduler, the daily claims behind it never ran"""
        scheduler.errors['Dungeon'] = stuck(9)
        task = SimpleNamespace(TaskName='Dungeon', NextRun=getnow() - timedelta(seconds=1))
        scheduler.config.override_clear = lambda: None
        scheduler.config.get_next_task = lambda: ([task], [], task)
        scheduler.skip_first_tasks.clear()
        monkeypatch.setattr(scheduler, '_on_task_switch', lambda name: None)
        monkeypatch.setattr(TaskRecord, 'EXECUTION_WINDOW', 0)
        for _ in range(4):
            assert AlasioScheduler._task_loop(scheduler) is True


def test_task_call_leaves_a_paused_task_alone(monkeypatch):
    from alasio.config.base.config_task import AlasioConfigBaseTask

    from module.config.config import Config
    config = Config('template')
    called = []
    monkeypatch.setattr(AlasioConfigBaseTask, 'task_call', lambda self, task, force_call=True:
                        called.append(task) or True)
    record = PauseRecord(config)
    record.fail('Shop', GameStuckError(''), reset=getnow() + RESET_IN)
    assert config.task_call('Shop') is False
    assert config.task_call('Gather') is True
    assert called == ['Gather']
