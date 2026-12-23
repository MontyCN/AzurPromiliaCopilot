"""The way out of a screen nobody knows, tasks/base/rescue.py: only what closes a screen is pressed"""
from types import SimpleNamespace

import pytest
from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image

from module.base.lang import set_game_lang
from module.exception import (
    FieldCombatBlockedError, GameBugError, GameNotRunningError, GameStuckError, GameTooManyClickError)
from module.main import Scheduler, upstream
from tasks.base import rescue
from tasks.base.rescue import RESCUE_BACK_LIMIT, RESCUE_STEP_LIMIT, is_blank_hint
from tasks.base.ui import UI
from tests.home.test_sale import collection


def record(main, monkeypatch):
    """What is pressed, in order"""
    out = []
    monkeypatch.setattr(main.device, 'click', lambda button, *args, **kwargs: out.append(button))
    monkeypatch.setattr(main.device, 'key_back', lambda *args, **kwargs: out.append('BACK'), raising=False)
    monkeypatch.setattr(rescue, 'save_frame', lambda *args, **kwargs: '')
    return out


def step(main, back_wait=60):
    main.rescue_reset(wait=0, back_wait=back_wait)
    return main.ui_rescue()


def spot(button):
    x1, y1, x2, y2 = button.button
    return (x1 + x2) // 2, (y1 + y2) // 2


class TestStep:
    @image('base/world_day.webp')
    @pytest.mark.parametrize('file', [
        'home/order_trade_error.webp',
        # 继续挑战 / 放弃挑战 of the abyss: neither
        'abyss/resume_prompt_lost_today.webp',
        'abyss/jp_resume_prompt.webp',
        # 确认 gives the new factors up, 取消 would do as well
        'kibo_grow/mutation_keep_dialog.webp',
        'home/scene_enter_dialog.webp',
        'home/jp_hatch_confirm.webp',
    ])
    def test_dialog_is_closed_with_its_x(self, main: UI, monkeypatch, file):
        clicks = record(main, monkeypatch)
        main.device.image = image_load(collection(file))
        assert step(main)
        assert len(clicks) == 1
        x, y = spot(clicks[0])
        assert 1000 < x < 1060 and 240 < y < 290

    @image('base/abyss_buff_anywhere_close.webp')
    def test_blank_hint_is_tapped(self, main: UI, monkeypatch):
        clicks = record(main, monkeypatch)
        assert step(main)
        x, y = spot(clicks[0])
        assert 440 < x < 840 and 600 < y < 715

    @image('login/resource_update.webp')
    def test_download_question_is_not_answered(self, main: UI, monkeypatch):
        clicks = record(main, monkeypatch)
        step(main)
        assert not clicks

    @image('base/world_day.webp')
    def test_known_page_is_left_alone(self, main: UI, monkeypatch):
        clicks = record(main, monkeypatch)
        assert not step(main, back_wait=0)
        assert not clicks

    @image('combat/hud_auto_on.webp')
    def test_back_comes_last_and_only_a_few_times(self, main: UI, monkeypatch):
        clicks = record(main, monkeypatch)
        monkeypatch.setattr(main, '_rescue_blank', lambda: False)
        monkeypatch.setattr(main, 'is_known_screen', lambda: False)
        assert not step(main)
        main.rescue_reset(wait=0, back_wait=0)
        for _ in range(RESCUE_STEP_LIMIT + 2):
            main._rescue_step.clear()
            main.ui_rescue()
        assert clicks == ['BACK'] * RESCUE_BACK_LIMIT

    @image('base/world_day.webp')
    @pytest.mark.parametrize('file', ['base/jp_loading_sky.webp', 'kibo/jp_loading_kibo.webp'])
    def test_a_loading_screen_is_waited_for(self, main: UI, monkeypatch, file):
        clicks = record(main, monkeypatch)
        main.device.image = image_load(collection(file))
        assert not step(main, back_wait=0) and not clicks
        # and the time without a page starts anew
        assert not main._rescue_wait.reached() and not main._rescue_back_wait.reached()

    @image('home/order_trade_error.webp')
    def test_steps_are_limited(self, main: UI, monkeypatch):
        clicks = record(main, monkeypatch)
        main.rescue_reset(wait=0)
        for _ in range(RESCUE_STEP_LIMIT + 5):
            main._rescue_step.clear()
            main.ui_rescue()
        assert len(clicks) == RESCUE_STEP_LIMIT

    @image('home/order_trade_error.webp')
    def test_waits_before_the_first_step(self, main: UI, monkeypatch):
        clicks = record(main, monkeypatch)
        main.rescue_reset()
        assert not main.ui_rescue()
        assert not clicks

    @image('home/order_trade_error.webp')
    def test_rescue_off(self, main: UI, monkeypatch):
        record(main, monkeypatch)
        with pytest.raises(GameStuckError):
            with main.rescue_off():
                assert not step(main)
                raise GameStuckError
        assert step(main)

    @image('base/world_day.webp')
    @pytest.mark.parametrize('file', [
        'kibo/get_pet.webp', 'kibo/jp_showcase.webp', 'kibo/starlink_bright.webp', 'kibo/plate_starlink_night.webp'])
    def test_catching_is_left_alone(self, main: UI, monkeypatch, file):
        clicks = record(main, monkeypatch)
        main.device.image = image_load(collection(file))
        monkeypatch.setattr(main, 'is_known_screen', lambda: False)
        set_game_lang('jp' if 'jp_' in file else 'cn')
        try:
            assert not step(main, back_wait=0)
        finally:
            set_game_lang('cn')
        assert not clicks


@pytest.mark.parametrize('text, hint', [
    ('点击空白处关闭', True),
    ('点击任意处继续', True),
    ('任意の場所をタップして閉じる', True),
    ('空白部分をタップ', True),
    ('点击直接释放奇波解谜技能', False),
    ('关闭', False),
    ('点击购买', False),
    ('', False),
])
def test_is_blank_hint(text, hint):
    assert is_blank_hint(text) is hint


class TestStuckTask:
    def play(self, main, monkeypatch, frames):
        """`frames`: what the game shows, one more after each click"""
        state = {'at': 0}

        def click(*args, **kwargs):
            state['at'] = min(state['at'] + 1, len(frames) - 1)

        monkeypatch.setattr(main, 'loop', lambda **kwargs: range(30))
        monkeypatch.setattr(main, 'is_in_main', lambda interval=0: frames[state['at']] == 'main')
        monkeypatch.setattr(main, 'is_catching', lambda: frames[state['at']] == 'catch')
        monkeypatch.setattr(main, 'ui_additional', lambda: False)
        monkeypatch.setattr(main, 'ui_rescue', lambda known=False: frames[state['at']] == 'dialog' and not click())
        return main.ui_rescue_main()

    @image('base/world_day.webp')
    def test_a_click_that_leads_to_main_saves_the_restart(self, main: UI, monkeypatch):
        assert self.play(main, monkeypatch, ['dialog', 'dialog', 'main'])

    @image('base/world_day.webp')
    @pytest.mark.parametrize('frames', [
        # may be frozen
        ['main'],
        ['unknown'],
        ['dialog', 'unknown'],
        ['catch', 'main'],
    ])
    def test_restart(self, main: UI, monkeypatch, frames):
        assert not self.play(main, monkeypatch, frames)

    @image('combat/field_elite.webp')
    def test_restart_with_enemies_around(self, main: UI, monkeypatch):
        assert not self.play(main, monkeypatch, ['dialog', 'main'])


class TestScheduler:
    """The restart is called only if the rescue does not reach the world"""

    def run(self, monkeypatch, error, rescued):
        called = []

        def fail():
            raise error

        scheduler = Scheduler.__new__(Scheduler)
        scheduler.__dict__.update(
            config=SimpleNamespace(task_call=called.append), device=SimpleNamespace(
                stuck_record_clear=lambda: None, click_record_clear=lambda: None), Mail=fail)
        monkeypatch.setattr(Scheduler, '_save_error_log', lambda self: None)
        monkeypatch.setattr(upstream, 'interruptable_sleep', lambda seconds: None)
        monkeypatch.setattr(UI, '__init__', lambda self, config, device: None)

        def rescue_main(self):
            if isinstance(rescued, Exception):
                raise rescued
            return rescued

        monkeypatch.setattr(UI, 'ui_rescue_main', rescue_main)
        assert scheduler._run_task_once('Mail') is False
        return called

    @pytest.mark.parametrize('error, rescued, called', [
        (GameStuckError('Wait too long'), True, []),
        (GameTooManyClickError('Too many click'), True, []),
        (GameStuckError('Wait too long'), False, ['RestartGame']),
        (GameStuckError('Wait too long'), GameNotRunningError('gone'), ['RestartGame']),
        # a fight that can not be left, and a bug the game reports itself, end with a restart only
        (FieldCombatBlockedError('Menu entry still blocked'), True, ['RestartGame']),
        (GameBugError('bug'), True, ['RestartGame']),
    ])
    def test_restart(self, monkeypatch, error, rescued, called):
        assert self.run(monkeypatch, error, rescued) == called
