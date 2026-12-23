import os

import numpy as np
import pytest
from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image

from assets.login.asset import LOGIN_START, LOGIN_UPDATE_CHECK, LOGIN_UPDATE_CONFIRM
from module.base.base import ModuleBase
from module.base.lang import set_game_lang
from module.config.config import Config
from module.config.server import is_system_question_package
from module.device.app_control import AppControl
from module.device.device import StuckAndClickMixin
from module.exception import GameNotRunningError, NeedPlayerError
from tasks.base.popup import POPUP_CONFIRM
from tasks.login.login import Login, is_update_progress
from tests.sim import SimDevice

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GAME = 'com.Yostar.AzurpromiliaJP'
PERMISSION = 'com.android.permissioncontroller'
INSTALLER = 'com.miui.packageinstaller'
SDK = 'com.bilibili.lib.account'


class TestResourceUpdate:
    @image('login/resource_update.webp')
    def test_dialog(self, main: ModuleBase):
        # 需要更新454.82M的游戏资源 with 退出 / 确定, before the title page
        assert main.appear(LOGIN_UPDATE_CHECK)
        assert main.appear(LOGIN_UPDATE_CONFIRM)
        # The generic 提示 confirm is 确认 elsewhere, it does not take this dialog
        assert not main.appear(POPUP_CONFIRM)
        assert not main.appear(LOGIN_START)

    @image('base/world_day.webp')
    def test_not_on_world(self, main: ModuleBase):
        assert not main.appear(LOGIN_UPDATE_CHECK)
        assert not main.appear(LOGIN_UPDATE_CONFIRM)

    @pytest.mark.parametrize('text,expect', [
        ('(88.13%) 更新中 3.15M/s(21.39M/24.80M)', True),
        ('(8.62%) 资源合并中', True),
        # JP writes other words, the share is the same
        ('(58.87%) リソース', True),
        ('本地资源比对中', False),
        ('8519/8519', False),
        ('', False),
    ])
    def test_progress_text(self, text, expect):
        assert is_update_progress(text) is expect


@pytest.mark.parametrize('package, expect', [
    (PERMISSION, True),
    ('com.google.android.permissioncontroller', True),
    ('com.google.android.packageinstaller', True),
    ('com.miui.packageinstaller', True),
    ('com.lbe.security.miui', True),
    ('com.android.launcher3', False),
    ('com.bilibili.lib.account', False),
    (GAME, False),
    ('', False),
])
def test_system_question(package, expect):
    assert is_system_question_package(package) is expect


class Launch(StuckAndClickMixin, SimDevice):
    """
    A phone whose game starts: the title page, a tap on its start label leads to the world.

    Args:
        front (list[tuple[int, str]]): From that second on, the package in front. '' if the system does not tell
        dies (int): Second the process ends
        again (list[tuple[int, str]]): `front` after the game was started again, by default the same
    """
    package = GAME
    is_bilibili_cloud = False
    app_is_running = AppControl.app_is_running
    is_channel_sdk_focused = AppControl.is_channel_sdk_focused

    def __init__(self, clock, front, dies=10 ** 6, again=None):
        self.frames = {name: image_load(os.path.join(ROOT, 'collection', file)) for name, file in {
            'title': 'login/title.webp', 'world': 'base/world_day.webp'}.items()}
        self.screen = 'title'
        self.front = front
        self.again = again or front
        self.calls = []
        self.dies = dies
        self.start = clock.now
        super().__init__(clock)

    def seconds(self):
        return self.clock.now - self.start

    def render(self):
        return self.frames[self.screen]

    def app_current(self):
        return [package for since, package in self.front if since <= self.seconds()][-1]

    def app_process_alive(self):
        return self.seconds() < self.dies

    def app_stop(self):
        self.calls.append('stop')

    def app_start(self):
        if 'stop' in self.calls:
            self.screen, self.front, self.start = 'title', self.again, self.clock.now
        self.calls.append('start')

    def on_click(self, button):
        # A window in front of the game takes the tap
        assert self.app_current() not in (PERMISSION, INSTALLER) or not self.app_process_alive()
        # The game takes a while until it listens
        if button.name == LOGIN_START.name and self.app_current() == GAME and self.seconds() > 16:
            self.screen = 'world'


class TestLaunch:
    @pytest.fixture
    def launch(self, clock, monkeypatch):
        def run(front, start='handle_app_login', **kwargs):
            device = self.device = Launch(clock, front, **kwargs)
            login = Login(Config('template'), device=device)
            for name in ('handle_channel_sdk_login', 'ui_additional', 'handle_dorm'):
                monkeypatch.setattr(login, name, lambda *args, **kwargs: False)
            monkeypatch.setattr(login, 'dialog_text', lambda: '')
            monkeypatch.setattr(login, 'update_progress', lambda: '')
            monkeypatch.setattr('tasks.login.login.save_frame', lambda *args, **kwargs: '')
            monkeypatch.setattr(
                'tasks.tool.game_settings.ensure_game_settings_calibrated_once', lambda *args, **kwargs: None)
            getattr(login, start)()
            return device
        return run

    @pytest.mark.parametrize('front', [
        # JP 12-22 21:29:56: in front once, then the question about notifications that was refused for good flashes up
        [(0, GAME), (14, PERMISSION), (18, GAME)],
        # The player takes a while to answer
        [(0, GAME), (14, PERMISSION), (100, GAME)],
        # The launcher or nothing for a moment, also after the game was in front
        [(0, 'com.android.launcher3'), (50, GAME)],
        [(0, GAME), (14, ''), (60, GAME)],
        [(0, ''), (10, PERMISSION), (30, ''), (70, GAME)],
        [(0, GAME), (10, PERMISSION), (70, ''), (100, GAME)],
        # B服: the login by hand takes longer than the timers have, a moment without an answer before and after it
        [(0, GAME), (10, ''), (24, SDK), (106, ''), (115, GAME)],
        # The same between two questions, the second one is not out of time at once
        [(0, GAME), (10, PERMISSION), (30, SDK), (160, PERMISSION), (166, GAME)],
    ])
    def test_the_game_runs_behind_a_window(self, launch, front):
        device = launch(front)
        assert device.screen == 'world'

    def test_reads_of_the_sdk_page(self, launch, monkeypatch):
        """
        A read of the whole screen takes 3 s and more: 10 of them at the login of 12-23, 6 on the world HUD. None there,
        and on a screen that does not change one in SDK_SCREEN_SECONDS
        """
        reads = []
        real = Login._sdk_screen_changed

        def changed(login):
            result = real(login)
            if result:
                reads.append((login.device.screen, round(login.device.seconds())))
            return result

        monkeypatch.setattr(Login, '_sdk_screen_changed', changed)
        launch([(0, GAME)])
        assert 'world' not in {screen for screen, _ in reads}
        assert 1 <= len(reads) <= 3

    def test_nobody_answers(self, launch):
        with pytest.raises(NeedPlayerError) as e:
            launch([(0, GAME), (14, PERMISSION)])
        assert e.value.key == 'system_question'

    def test_window_of_another_app(self, launch):
        # An installation another app offers: the game comes in front of it with its next start
        device = launch([(0, GAME), (14, INSTALLER)], start='app_start', again=[(0, GAME)])
        assert device.screen == 'world' and device.calls == ['start', 'stop', 'start']

    @pytest.mark.parametrize('start, calls', [
        ('app_start', ['start', 'stop', 'start']), ('app_restart', ['stop', 'start', 'stop', 'start'])])
    def test_question_that_returns(self, launch, clock, start, calls):
        # A permission the game itself asks for: one more start, then it is the turn of the player
        begin = clock.now
        with pytest.raises(NeedPlayerError) as e:
            launch([(0, GAME), (14, PERMISSION)], start=start)
        assert e.value.key == 'system_question' and self.device.calls == calls
        assert 240 < clock.now - begin < 300

    def test_other_reasons_are_no_restart(self, launch):
        # A game that is lost is the scheduler's, as before
        with pytest.raises(GameNotRunningError):
            launch([(0, GAME), (14, 'com.miui.securitycenter')], start='app_start')
        assert self.device.calls == ['start']

    def test_unknown_window(self, launch):
        # Not known to ask anything: 60 s, then the game counts as lost
        with pytest.raises(GameNotRunningError):
            launch([(0, GAME), (10, 'com.miui.securitycenter'), (90, GAME)])

    @pytest.mark.parametrize('front', [
        # The process is gone, whatever is in front
        [(0, GAME), (14, 'com.android.launcher3')],
        [(0, GAME), (14, PERMISSION)],
    ])
    def test_the_game_died(self, launch, clock, front):
        start = clock.now
        with pytest.raises(GameNotRunningError):
            launch(front, dies=14)
        assert clock.now - start < 30

    def test_never_comes_to_the_front(self, launch, clock):
        start = clock.now
        with pytest.raises(GameNotRunningError):
            launch([(0, 'com.android.launcher3')])
        assert 60 < clock.now - start < 90


class WorldLaunch(Launch):
    """
    The world shows with `file`, for some seconds with the letter over it: the HUD dimmed, a bright sheet in the middle.
    """

    def __init__(self, clock, file, letter=0.):
        super().__init__(clock, [(0, GAME)])
        self.frames['world'] = image_load(os.path.join(ROOT, 'collection', file))
        self.frames['letter'] = (self.frames['world'] * 0.4).astype(np.uint8)
        self.frames['letter'][120:560, 300:980] = 235
        self.letter = letter
        # When the world showed, when the letter was closed
        self.world_since = None

    def render(self):
        if self.screen == 'world':
            if self.world_since is None:
                self.world_since = self.clock.now
            if self.letter and self.clock.now - self.world_since >= self.letter:
                self.screen = 'letter'
        return super().render()


class TestWorldReached:
    """12-23: the world HUD was there, 6 confirmations took 27 s, each with a text read of the login window"""

    @pytest.fixture
    def login(self, clock, monkeypatch):
        def run(file, letter=0.):
            device = WorldLaunch(clock, file, letter=letter)
            login = Login(Config('template'), device=device)
            reads = []

            def sdk(rows=None):
                # A text read under load
                reads.append(device.screen)
                clock.tick(4)
                if device.screen == 'letter':
                    device.letter, device.screen = 0, 'world'
                    return True
                return False

            def progress():
                reads.append(device.screen)
                clock.tick(2)
                return ''

            monkeypatch.setattr(login, 'handle_channel_sdk_login', sdk)
            monkeypatch.setattr(login, 'update_progress', progress)
            monkeypatch.setattr(login, 'dialog_text', lambda: '')
            for name in ('ui_additional', 'handle_dorm'):
                monkeypatch.setattr(login, name, lambda *args, **kwargs: False)
            monkeypatch.setattr(
                'tasks.tool.game_settings.ensure_game_settings_calibrated_once', lambda *args, **kwargs: None)
            login.handle_app_login()
            return clock.now - device.world_since, reads
        return run

    @pytest.mark.parametrize('file, lang', [
        ('base/world_day.webp', 'cn'),
        ('base/world_night.webp', 'cn'),
        ('kibo/plate_world_bright.webp', 'cn'),
        ('kibo/plate_world_pink.webp', 'cn'),
        # Bright enough for a login window
        ('explore/stronghold/jp_hud_two_objectives.webp', 'jp'),
        ('shop/jp_world_town_row.webp', 'jp'),
    ])
    def test_nothing_is_read_on_the_world(self, login, file, lang):
        set_game_lang(lang)
        try:
            seconds, reads = login(file)
        finally:
            set_game_lang('cn')
        # The title page is still read
        assert 'title' in reads and 'world' not in reads
        assert 3 <= seconds < 5

    @pytest.mark.parametrize('file', ['base/world_day.webp', 'base/world_night.webp'])
    @pytest.mark.parametrize('letter', [0.1, 2])
    def test_the_letter_over_the_world_is_read(self, login, file, letter):
        # 附加服务 has no template, its text closes it, also when it shows while the world is being confirmed
        seconds, reads = login(file, letter=letter)
        assert reads.count('letter') == 1 and 'world' not in reads
        assert seconds < letter + 2.5 + 4 + 5

    @pytest.mark.parametrize('file', [
        'login/title.webp', 'login/title_2.webp', 'login/resource_update.webp', 'login/jp_resource_update.webp',
        'login/jp_download_failed.webp', 'base/popup_get_reward.webp', 'base/popup_confirm.webp',
        'base/guide_card_bright_training.webp'])
    @pytest.mark.parametrize('lang', ['cn', 'jp'])
    def test_no_window_is_taken_for_the_world(self, clock, file, lang):
        device = SimDevice(clock)
        device.set_image(image_load(os.path.join(ROOT, 'collection', file)))
        set_game_lang(lang)
        try:
            assert not Login(Config('template'), device=device).is_in_main()
        finally:
            set_game_lang('cn')
