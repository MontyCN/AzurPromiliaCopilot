"""The account logs in on another device: APC waits, or stops until the player starts it. Marker of such a stop"""
import json
from datetime import timedelta
from types import SimpleNamespace

import numpy as np
import pytest
from alasio.base.image.imfile import image_load
from alasio.base.scheduler.scheduler import SchedulerError
from alasio.base.scheduler.task_record import TaskRecord
from alasio.base.timer import getnow
from alasio.ext import env
from alasio.ext.path import PathStr

from module.config.config import Config
from module.exception import (
    GameNotRunningError, GameStuckError, NeedPlayerError, OtherDeviceError, server_notice, session_terminated)
from module.gui import autorun
from module.main import Scheduler, _RestartCalled
from module.pause import PauseRecord
from tasks.base import rescue
from tasks.login.login import Login
from tests.home.test_sale import collection
from tests.scheduler.test_pause import TaskScheduler

DIALOG = '您已断开连接\n原因：该账号已在其它设备上登录'
BLACK = np.zeros((720, 1280, 3), dtype=np.uint8)


class PhoneScheduler(TaskScheduler):
    def __init__(self):
        super().__init__()
        self.config.ErrorHandling = SimpleNamespace(OtherDevice='wait', OtherDeviceMinutes=30)
        # What the player does during a wait, one after the other
        self.changes = []

    def _restart_wait(self, until):
        super()._restart_wait(until)
        if self.changes:
            self.changes.pop(0)()
            return False
        return True


@pytest.fixture(autouse=True)
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(env, 'PROJECT_ROOT', PathStr.new(str(tmp_path)))
    monkeypatch.setattr('alasio.base.scheduler.scheduler.interruptable_sleep', lambda second: True)
    TaskRecord().clear()
    yield tmp_path
    TaskRecord().clear()


@pytest.fixture
def scheduler():
    return PhoneScheduler()


def elsewhere():
    return OtherDeviceError('该账号已在其它设备上登录')


def restarted(**record):
    """A new scheduler process"""
    TaskRecord().clear()
    scheduler = PhoneScheduler()
    scheduler._started_by_player()
    return scheduler


def test_settings():
    config = Config('template')
    assert (config.ErrorHandling.OtherDevice, config.ErrorHandling.OtherDeviceMinutes) == ('wait', 30)


class TestText:
    @pytest.mark.parametrize('text', [
        DIALOG, '该账号已在其它设备上登录', '重复登录',
        '接続が切断されました\n原因：このアカウントは他のデバイスでログイン中です。', '重複ログインが検出されました。'])
    def test_other_device(self, text):
        assert type(server_notice(text)) is OtherDeviceError
        assert type(session_terminated('Cloud', text)) is OtherDeviceError

    @pytest.mark.parametrize('text', ['您已断开连接', '您已断开连接，请重新登录', '接続が切断されました'])
    def test_an_ordinary_disconnect(self, text):
        assert type(server_notice(text)) is GameNotRunningError


class TestWait:
    def test_waits_before_the_restart(self, scheduler):
        scheduler.errors['Gather'] = [elsewhere()]
        assert scheduler._run_task('Gather') is False
        assert scheduler.waits == [30]
        assert scheduler.config.called[-1] == 'RestartGame'
        assert scheduler.paused == [('RestartGame', 'other_device')]
        # No failure of the task
        assert scheduler.pause_record.get('Gather') is None and not scheduler.failure_streak.tasks
        assert scheduler._run_task('RestartGame')
        assert scheduler.resumed == ['RestartGame']
        assert scheduler.pause_record.get('RestartGame') is None

    def test_again_after_it_came_back(self, scheduler):
        for _ in range(2):
            scheduler.errors['Gather'] = [elsewhere()]
            scheduler._run_task('Gather')
            scheduler._run_task('RestartGame')
        assert scheduler.waits == [30, 30]

    def test_login_refused(self, scheduler):
        """Still in use elsewhere: the same wait again, for as long as it takes, one message"""
        scheduler.errors['RestartGame'] = [elsewhere() for _ in range(40)]
        for _ in range(40):
            assert scheduler._run_task('RestartGame') is False
        assert scheduler.waits == [30] * 40
        assert scheduler.paused == [('RestartGame', 'other_device')]

    def test_minutes(self, scheduler):
        scheduler.config.ErrorHandling.OtherDeviceMinutes = 120
        scheduler.errors['Gather'] = [elsewhere()]
        scheduler._run_task('Gather')
        assert scheduler.waits == [120]

    def test_a_task_that_buys_was_cut_off(self, scheduler, monkeypatch):
        """Like by any lost connection: once more after the restart, then it rests"""
        ticks = iter([0., 60., 60., 60.])
        monkeypatch.setattr('module.main.time.perf_counter', lambda: next(ticks))
        scheduler.errors['Shop'] = [elsewhere()]
        scheduler._run_task('Shop')
        entry = scheduler.pause_record.get('Shop')
        assert entry.cuts == 1 and not entry.is_active()
        assert scheduler.waits == [30]

    def test_found_at_the_end_of_the_queue(self, scheduler):
        """GotoMain before the wait for the next task"""
        scheduler._waiting = True
        scheduler.errors['GotoMain'] = [elsewhere()]
        with pytest.raises(_RestartCalled):
            scheduler._run_task('GotoMain')
        assert scheduler.waits == [30]

    @pytest.mark.parametrize('error', [
        GameNotRunningError('Game died'), GameStuckError('Wait too long'), KeyError('x'), None])
    def test_dialog_confirmed_before_it_was_read(self, scheduler, monkeypatch, error):
        monkeypatch.setattr(rescue, 'read_dialog', lambda image: DIALOG)
        monkeypatch.setattr(rescue, 'is_dialog', lambda image: image is not BLACK)
        monkeypatch.setattr('module.main.save_frame', lambda *args, **kwargs: '')
        monkeypatch.setattr(scheduler, '_rescue_game', lambda: pytest.fail('nothing to rescue'))
        scheduler.device.dialog_deque.append(image_load(collection('base/popup_confirm.webp')))
        scheduler.device.screenshot_deque.append({'image': BLACK})
        scheduler.errors['Gather'] = [error] if error else []
        assert scheduler._run_task('Gather') is False
        assert scheduler.waits == [30]
        # Not found again after the restart
        assert scheduler._run_task('RestartGame')
        assert scheduler.waits == [30]


class TestPlayer:
    def test_another_setting_does_not_end_the_wait(self, scheduler):
        scheduler.changes = [lambda: None, lambda: None]
        scheduler.errors['Gather'] = [elsewhere()]
        scheduler._run_task('Gather')
        assert scheduler.waits == [30, 30, 30]

    def test_minutes_changed(self, scheduler):
        scheduler.changes = [lambda: setattr(scheduler.config.ErrorHandling, 'OtherDeviceMinutes', 60)]
        scheduler.errors['Gather'] = [elsewhere()]
        scheduler._run_task('Gather')
        assert scheduler.waits == [30, 60]

    def test_restart_run_by_the_player(self, scheduler):
        scheduler.changes = [lambda: scheduler.config.cross_set('RestartGame', 'Scheduler', 'NextRun', getnow())]
        scheduler.errors['Gather'] = [elsewhere()]
        scheduler._run_task('Gather')
        assert scheduler.waits == [30]

    def test_changed_to_stop(self, scheduler):
        scheduler.changes = [lambda: setattr(scheduler.config.ErrorHandling, 'OtherDevice', 'stop')]
        scheduler.errors['Gather'] = [elsewhere()]
        with pytest.raises(SchedulerError):
            scheduler._run_task('Gather')

    @pytest.mark.parametrize('changed', ['OtherDevice', 'HandleError'])
    def test_stop(self, scheduler, project, changed):
        if changed == 'OtherDevice':
            scheduler.config.ErrorHandling.OtherDevice = 'stop'
        else:
            scheduler.config.Error.HandleError = False
        scheduler.errors['Gather'] = [elsewhere()]
        with pytest.raises(SchedulerError) as e:
            scheduler._run_task('Gather')
        assert e.value.__cause__.key == 'other_device_stop'
        assert scheduler.waits == []
        assert '启动' in autorun.stop_mark(str(project), 'template')

    def test_start_after_a_stop(self, scheduler, project):
        scheduler.config.ErrorHandling.OtherDevice = 'stop'
        scheduler.errors['Gather'] = [elsewhere()]
        with pytest.raises(SchedulerError):
            scheduler._run_task('Gather')
        self.logs_in_at_once(restarted(), project)

    def test_start_during_the_wait(self, scheduler, project):
        def stop():
            raise KeyboardInterrupt

        scheduler.changes = [stop]
        scheduler.errors['Gather'] = [elsewhere()]
        with pytest.raises(KeyboardInterrupt):
            scheduler._run_task('Gather')
        self.logs_in_at_once(restarted(), project)

    def logs_in_at_once(self, scheduler, project):
        assert autorun.stop_mark(str(project), 'template') == ''
        assert scheduler.config.next_run['RestartGame'] <= getnow()
        # The report does not touch the game
        scheduler.NO_DEVICE_TASKS = {'Chest'}
        scheduler._run_task('Chest')
        # The dialog is still on the screen
        scheduler.errors['Gather'] = [elsewhere(), elsewhere()]
        scheduler._run_task('Gather')
        assert scheduler.waits == [] and scheduler.config.called[-1] == 'RestartGame'
        assert scheduler._run_task('RestartGame')
        # The next one is a new one
        scheduler._run_task('Gather')
        assert scheduler.waits == [30]

    def test_the_player_brought_the_game_back(self, scheduler, project):
        scheduler.pause_record.end_wait('RestartGame', 'other_device')
        scheduler._run_task('Gather')
        scheduler.errors['Gather'] = [elsewhere()]
        scheduler._run_task('Gather')
        assert scheduler.waits == [30]


    @pytest.mark.parametrize('handle_error', [True, False])
    def test_the_restart_at_the_start_is_not_left_out(self, scheduler, handle_error):
        """The game with the dialog on it runs, the first restart after a start is left out otherwise"""
        scheduler.config.ErrorHandling.OtherDevice = 'stop'
        scheduler.errors['Gather'] = [elsewhere()]
        with pytest.raises(SchedulerError):
            scheduler._run_task('Gather')
        scheduler = restarted()
        scheduler.config.Error.HandleError = handle_error
        scheduler.device.app_is_running = lambda: True
        restart, gather = (SimpleNamespace(TaskName=name) for name in ('RestartGame', 'Gather'))
        assert scheduler._skip_first_tasks([restart, gather], restart) is False
        assert scheduler._run_task('RestartGame')
        assert scheduler.pause_record.get('RestartGame') is None

    def test_an_ordinary_start_leaves_the_game_alone(self):
        scheduler = restarted()
        scheduler.device.app_is_running = lambda: True
        restart = SimpleNamespace(TaskName='RestartGame')
        assert scheduler._skip_first_tasks([restart], restart) is True

    def test_an_old_wait_is_about_another_login(self, scheduler):
        scheduler.pause_record.end_wait('RestartGame', 'other_device', now=getnow() - timedelta(hours=3))
        scheduler.errors['Gather'] = [elsewhere()]
        scheduler._run_task('Gather')
        assert scheduler.waits == [30]

    def test_the_wait_is_no_time_to_give_up(self, scheduler):
        now = getnow()
        record = scheduler.pause_record
        entry, _ = record.fail_restart('RestartGame', elsewhere(), now=now, minutes=720)
        entry, give_up = record.fail_restart(
            'RestartGame', GameNotRunningError(''), now=entry.until + timedelta(minutes=2))
        assert not give_up and entry.lost == pytest.approx(2)


class TestLogin:
    def test_not_confirmed(self, monkeypatch):
        """The phone logs in while APC does: a confirm would take the account back"""
        monkeypatch.setattr('tasks.login.login.save_frame', lambda *args, **kwargs: '')
        login = Login.__new__(Login)
        login.device = SimpleNamespace(image=BLACK, click=lambda button: pytest.fail('confirmed'))
        monkeypatch.setattr(login, 'appear', lambda button, interval=0: True)
        monkeypatch.setattr(login, 'dialog_text', lambda: DIALOG)
        with pytest.raises(OtherDeviceError):
            login.handle_login_dialog()


class TestPlannedRestart:
    """The restart at 04:00 finds the dialog"""

    def login(self, monkeypatch, single_task=False):
        done = []
        monkeypatch.setattr(rescue, 'read_dialog', lambda image: DIALOG)
        monkeypatch.setattr(Login, 'app_restart', lambda self: done.append('restart'))
        monkeypatch.setattr('tasks.trial.level.map_level_restore_pending', lambda config, device: None)
        login = Login.__new__(Login)
        login.config = SimpleNamespace(
            config_name='template', single_task=single_task, task_delay=lambda **kwargs: None)
        login.device = SimpleNamespace(
            app_is_running=lambda: True, screenshot=lambda: None, image=BLACK, screenshot_deque=[{'image': BLACK}])
        return login, done

    def test_waits_first(self, monkeypatch):
        login, done = self.login(monkeypatch)
        with pytest.raises(OtherDeviceError):
            login.restart_game()
        assert done == []

    def test_after_the_wait(self, monkeypatch):
        PauseRecord('template').fail_restart('RestartGame', elsewhere(), now=getnow() - timedelta(minutes=30))
        login, done = self.login(monkeypatch)
        login.restart_game()
        assert done == ['restart'] and login.device.screenshot_deque == []

    def test_run_on_its_own(self, monkeypatch):
        login, done = self.login(monkeypatch, single_task=True)
        login.restart_game()
        assert done == ['restart']

    @pytest.mark.parametrize('key,stops', [('cloud_login', False), ('client_check', True)])
    def test_no_screenshot(self, monkeypatch, key, stops):
        """An expired login is for the start of the client to judge"""
        def screenshot():
            raise NeedPlayerError(key)

        login, done = self.login(monkeypatch)
        login.device.screenshot = screenshot
        if stops:
            with pytest.raises(NeedPlayerError):
                login.restart_game()
        else:
            login.restart_game()
        assert done == ([] if stops else ['restart'])


class TestMarker:
    def scheduler(self):
        scheduler = Scheduler('template')
        scheduler.__dict__['config'] = SimpleNamespace(cross_set=lambda *args: pytest.fail('no restart'))
        return scheduler

    @pytest.mark.parametrize('key,marked', [
        ('client_check', True), ('account_banned', True), ('cloud_login', False), ('game_login', False)])
    def test_kinds(self, project, key, marked):
        self.scheduler()._save_client_check(NeedPlayerError(key, 'x'))
        assert bool(autorun.stop_mark(str(project), 'template')) is marked

    def test_cleared_by_a_start(self, project):
        self.scheduler()._save_client_check(NeedPlayerError('client_check'))
        self.scheduler()._started_by_player()
        assert autorun.stop_mark(str(project), 'template') == ''

    def test_autorun(self, project, monkeypatch, capsys):
        self.scheduler()._save_client_check(NeedPlayerError('client_check'))
        started = []
        monkeypatch.setattr(autorun, 'read_deploy', lambda root: ('127.0.0.1', 22267, 'x'))
        monkeypatch.setattr(autorun, 'wait_backend', lambda host, port: True)
        monkeypatch.setattr(autorun, 'login', lambda *args: '')
        monkeypatch.setattr(autorun, 'start_configs', lambda host, port, cookie, configs: started.append(configs))
        autorun.autorun(str(project), ['template', 'other'])
        out = capsys.readouterr().out
        assert started == [['other']]
        assert 'template is not started' in out and '游戏报告客户端行为异常' in out and 'reported the client' in out
        autorun.autorun(str(project), ['template'])
        assert started == [['other']]

    def test_broken_file(self, project):
        """Not started rather than started by mistake"""
        (project / 'config').mkdir(exist_ok=True)
        for text in ('', '[]', json.dumps({'key': 'client_check'})):
            (project / 'config' / 'template.stopped.json').write_text(text, encoding='utf-8')
            assert 'can not be read' in autorun.stop_mark(str(project), 'template')
            self.scheduler()._started_by_player()
            assert autorun.stop_mark(str(project), 'template') == ''
