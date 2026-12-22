"""
A maintenance day in fake time: the scheduler, the start of the cloud client and the login are the real ones, only the
answers of the server, the screens and the clock are made up.

The minutes of a case, one line per event:

    PYTHONPATH=. .venv/bin/python -m pytest -s -q tests/scheduler/test_maintenance_day.py -k minutes
"""
import time
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from alasio.base.image.imfile import image_load
from alasio.base.scheduler.scheduler import SchedulerError
from alasio.base.scheduler.task_record import TaskRecord

from assets.base.popup.asset import POPUP_CONFIRM
from assets.login.asset import LOGIN_START, LOGIN_UPDATE_CONFIRM
from module.base.button import get_button
from module.config.config import Config
from module.device import cloud_web
from module.device.cloud_web import CloudWebDevice
from module.device.device import StuckAndClickMixin
from module.exception import GameNotRunningError
from module.pause import PauseRecord
from tasks.login.login import Login
from tests.home.test_sale import collection
from tests.scheduler.test_pause import MAINTENANCE, FakeConfig, TaskScheduler
from tests.sim import SimDevice

DAY = datetime(2027, 1, 5).astimezone()
SERVER_DOWN = '服务器正在维护中，请星临者耐心等待'
RESTART = '检测到游戏更新，需要重启游戏完成更新'
# Made up, the client has no text for it in its tables
NEW_APP = '发现新版本，请前往应用商店更新'


def at(hour, minute=0):
    return DAY + timedelta(hours=hour, minutes=minute)


class DayConfig(FakeConfig):
    def __init__(self, day):
        super().__init__()
        self.day = day
        self.next_run = {'RestartGame': at(28), 'Gather': at(5, 40)}
        self.servertime.get_next_update = lambda reset: at(28)

    def task_call(self, task, force_call=True):
        self.called.append(task)
        self.next_run[task] = self.day.now()


class Day(TaskScheduler):
    """
    The day from 05:40. Gather stands for everything that plays: a run takes 10 minutes and is due again at once; when
    the servers go down under it, it ends with a lost connection two minutes later.
    """
    # The servers are down from..to
    down = (at(6), at(11))

    def __init__(self, clock, monkeypatch, client, folder):
        super().__init__()
        self.clock = clock
        self.start = clock.now
        self.events = []
        self.starts = []
        self.playing = True
        self.__dict__['config'] = DayConfig(self)
        self.__dict__['pause_record'] = PauseRecord('template', folder=folder)
        self.client = client(self, monkeypatch)
        for name in ('module.main', 'module.pause'):
            monkeypatch.setattr(f'{name}.getnow', self.now)

    def now(self):
        return at(5, 40) + timedelta(seconds=int(self.clock.now - self.start))

    def is_down(self):
        return self.down[0] <= self.now() < self.down[1]

    def tell(self, text):
        self.events.append((self.now(), text))

    def play(self, name):
        if name == 'Gather':
            if not self.playing:
                raise GameNotRunningError('Game not running')
            self.clock.tick(120)
            if self.is_down():
                self.playing = False
                raise GameNotRunningError('Connection lost')
            self.clock.tick(480)
        elif name == 'RestartGame':
            self.starts.append(self.now())
            self.client.start()
            self.playing = True
            self.config.next_run[name] = at(28)

    def _restart_wait(self, until):
        self.tell(f'wait until {until:%H:%M}')
        self.clock.tick((until - self.now()).total_seconds() + 1)
        return True

    def notify_pause(self, entry):
        super().notify_pause(entry)
        self.tell(f'message: {entry.reason}')

    def notify_resume(self, entry):
        super().notify_resume(entry)
        self.tell('message: the game is back')

    def run_until(self, end):
        """
        Returns:
            Day: self
        """
        try:
            while self.now() < end:
                self.config.called.clear()
                # A restart that is due comes before anything else
                task = 'RestartGame' if self.config.next_run['RestartGame'] <= self.now() else 'Gather'
                self.clock.tick(1)
                success = self._run_task(task)
                self.tell(f'{task}: {"done" if success else type(self._task_error).__name__}')
                for called in ('Freebies', 'DataUpdate'):
                    if called in self.config.called:
                        self.tell(f'{called} is called')
                if task == 'Gather' and success:
                    self.config.next_run[task] = self.now()
                assert success or isinstance(self._task_error, GameNotRunningError)
        except SchedulerError:
            self.tell('the scheduler stops')
        return self

    def back(self):
        """
        Returns:
            datetime: The first run of Gather that ended well after the servers went down
        """
        return next(t for t, text in self.events if t > self.down[1] and text == 'Gather: done')

    def told(self, text):
        return [t for t, event in self.events if text in event]


class Cloud:
    """The cloud client: the lobby page always loads, the answer comes after 开始游戏"""
    # Seconds of the queue once the servers are back
    queue = 0

    def __init__(self, day, monkeypatch):
        self.day = day
        clock = day.clock
        monkeypatch.setattr(cloud_web, 'time', SimpleNamespace(
            monotonic=lambda: clock.now, sleep=clock.tick, time=time.time))
        dev = self.device = CloudWebDevice.__new__(CloudWebDevice)
        dev.provider, dev.target_url = 'custom', 'https://example.invalid'
        dev._ensure_browser = lambda: MagicMock()
        dev.app_is_running = lambda: False
        dev._ensure_bridge = lambda: None
        dev._eval = lambda expr, **_: self.status() if 'status()' in expr else None
        dev._check_provider_cookie_auth = lambda: (True, '')
        dev._sync_session_meta = lambda st: {}
        dev._click_dom_text = self.click
        dev.stuck_record_clear = dev.click_record_clear = lambda: None

    def click(self, labels, exact):
        if labels is cloud_web._LOBBY_START_LABELS:
            self.clicked = self.day.clock.now
            return '开始游戏'

    def lobby(self):
        return {'url': 'https://example.invalid', 'hasToken': True, 'bodyText': '免排队 开始游戏'}

    def status(self):
        if self.clicked is None:
            return self.lobby()
        waited = self.day.clock.now - self.clicked
        if self.day.is_down():
            return {**self.lobby(), 'sessionTerminated': waited > 2, 'sessionTerminateMsg': MAINTENANCE}
        if waited < self.queue:
            left = int((self.queue - waited) // 60) + 1
            return {**self.lobby(), 'queueStatus': 'QUEUING', 'queueMinutes': left}
        return {'hasVideo': True, 'videoWidth': 1280, 'videoHeight': 720, 'connectionState': 'connected'}

    def start(self):
        self.clicked = None
        self.device.app_start()


class QueuedCloud(Cloud):
    queue = 80 * 60


class DeadLobbyCloud(Cloud):
    """The page is taken down with the servers"""

    def lobby(self):
        if self.day.is_down():
            return {'url': 'chrome-error://chromewebdata/', 'hasToken': False, 'bodyText': '无法访问此网站'}
        return super().lobby()


class Phone(StuckAndClickMixin, SimDevice):
    """The app on Android (a phone, an emulator on Windows): title page, dialogs, world"""

    def __init__(self, client):
        self.client = client
        self.frames = {name: image_load(collection(file)) for name, file in {
            'title': 'login/title.webp', 'dialog': 'base/popup_confirm.webp', 'world': 'base/world_day.webp',
            'resource': 'login/resource_update.webp'}.items()}
        self.screen = 'title'
        super().__init__(client.day.clock)

    def render(self):
        return self.frames[self.screen]

    def app_is_running(self):
        return self.screen != 'closed'

    def click(self, button, control_check=True):
        self.handle_control_check(get_button(button))
        super().click(button)

    def on_click(self, button):
        self.client.on_click(button.name)


class App:
    """After the maintenance the app goes on, see the classes below for updates"""

    def __init__(self, day, monkeypatch):
        self.day = day
        self.dialog = ''
        self.updated = False
        self.device = Phone(self)
        self.login = Login(Config('template'), device=self.device)
        monkeypatch.setattr(self.login, 'dialog_text', lambda: self.dialog if self.device.screen == 'dialog' else '')
        monkeypatch.setattr(self.login, 'update_progress', lambda: '')
        monkeypatch.setattr(self.login, 'handle_channel_sdk_login', lambda rows=None: False)
        monkeypatch.setattr(self.login, 'ui_additional', lambda *args, **kwargs: False)
        monkeypatch.setattr('tasks.login.login.save_frame', lambda *args, **kwargs: '')
        monkeypatch.setattr(
            'tasks.tool.game_settings.ensure_game_settings_calibrated_once', lambda *args, **kwargs: None)

    def show(self, dialog):
        self.device.screen, self.dialog = 'dialog', dialog

    def launch(self):
        self.device.screen = 'title'

    def on_click(self, name):
        if name == LOGIN_START.name:
            if self.day.is_down():
                self.show(SERVER_DOWN)
            else:
                self.device.screen = 'world'
        elif name == POPUP_CONFIRM.name:
            self.device.screen = 'title'

    def start(self):
        self.device.stuck_record_clear()
        self.device.click_record_clear()
        self.day.clock.tick(20)
        self.launch()
        self.login.handle_app_login()


class ResourceUpdateApp(App):
    """Told to restart once, then the resources are downloaded before the title page"""
    asked = False

    def launch(self):
        super().launch()
        if self.asked and not self.updated:
            self.device.screen = 'resource'

    def on_click(self, name):
        if name == LOGIN_UPDATE_CONFIRM.name:
            self.updated = True
            self.device.screen = 'title'
        elif name == LOGIN_START.name and not self.day.is_down() and not self.updated:
            self.asked = True
            self.show(RESTART)
        else:
            super().on_click(name)


class NewVersionApp(App):
    """Only the player can install the new version, which happens at 15:00"""

    def launch(self):
        super().launch()
        if self.day.down[1] <= self.day.now() < at(15):
            self.show(NEW_APP)

    def on_click(self, name):
        if name == POPUP_CONFIRM.name and self.dialog == NEW_APP:
            return
        super().on_click(name)


@pytest.fixture
def day(tmp_path, monkeypatch, clock):
    monkeypatch.setattr('module.main.upstream.interruptable_sleep', clock.tick)
    monkeypatch.setattr('module.notify.send', lambda *args, **kwargs: True)

    def build(client):
        return Day(clock, monkeypatch, client, str(tmp_path))

    TaskRecord().clear()
    yield build
    TaskRecord().clear()


@pytest.mark.parametrize('client', [Cloud, App])
def test_waits_and_goes_on(day, client):
    out = day(client).run_until(at(13))
    # One message when it begins, one when it is over, never a stop
    assert len(out.told('message: maintenance')) == 1
    assert len(out.told('the game is back')) == 1
    assert not out.told('stops')
    steps = [(b - a).total_seconds() / 60 for a, b in zip(out.starts, out.starts[1:])]
    assert [round(s) for s in steps[:4]] == pytest.approx([5, 10, 20, 30], abs=1)
    # The last wait is the longest
    assert out.down[1] < out.told('the game is back')[0] < out.down[1] + timedelta(minutes=33)
    assert out.told('Freebies') and out.told('DataUpdate')


@pytest.mark.parametrize('client', [Cloud, App])
def test_longer_than_the_limit_of_other_outages(day, client):
    out = day(client)
    out.down = (at(6), at(22))
    out.run_until(at(23, 30))
    assert not out.told('stops')
    assert out.back()


def test_queue_after_the_opening(day):
    out = day(QueuedCloud).run_until(at(14))
    # The place in the queue is kept, a new start would queue anew
    assert not out.told('stops')
    assert len([t for t in out.starts if t > out.down[1]]) == 1
    assert out.back() < at(13, 10)


def test_the_lobby_page_is_down_too(day):
    out = day(DeadLobbyCloud).run_until(at(13))
    # Not taken for a lost login, which would stop the scheduler
    assert not out.told('stops')
    assert out.back()


def test_resource_update(day):
    out = day(ResourceUpdateApp).run_until(at(13))
    assert not out.told('stops')
    # The restart the client asks for follows at once
    i = next(i for i, t in enumerate(out.starts) if t > out.down[1])
    assert out.starts[i + 1] - out.starts[i] < timedelta(minutes=2)
    assert out.told('the game is back')[0] < out.down[1] + timedelta(minutes=35)
    assert not out.told('message: game_update')
    # The restart in between is no reason to forget the compensation
    assert out.told('Freebies')


def test_new_version_of_the_app(day):
    out = day(NewVersionApp).run_until(at(16, 30))
    assert not out.told('stops')
    assert len(out.told('message: game_update')) == 1
    assert at(15) < out.told('the game is back')[0] < at(15, 33)


@pytest.mark.parametrize('client', [
    Cloud, QueuedCloud, DeadLobbyCloud, App, ResourceUpdateApp, NewVersionApp])
def test_minutes(day, client):
    out = day(client).run_until(at(16))
    print(f'\n{client.__name__}')
    for t, event in out.events:
        if event != 'Gather: done':
            print(f'{t:%H:%M:%S} {event}')
    assert out.starts
