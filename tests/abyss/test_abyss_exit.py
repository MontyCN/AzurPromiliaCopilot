"""
The way out of a lost stage, 退出挑战 > 保存并退出. Production log of 12-23, the same on 12-19, 12-21 and 12-22:

07:48:14.243 | Click ( 447,  569) @ DEFEAT_EXIT
07:48:15.479 | Leave the stage, keep its progress: '是否保存当前进度'
07:48:15.480 | Click ( 809,  463) @ ABYSS_SAVE_EXIT
07:49:14.426 | (the 60 s limit)
07:49:15.453 | [OCR_ABYSS_CONFIRM_BODY 0.375s] 有正在进行中的挑战,是否当前保存进度开始继续挑战?
"""
import cv2
import numpy as np
import pytest

from assets.base.popup.asset import POPUP_CANCEL
from module.base.button import get_button
from module.base.lang import set_game_lang
from module.config.config import Config
from tasks.abyss.abyss import Abyss, AbyssOverToday
from tests.sim import SimDevice

BLACK = np.zeros((720, 1280, 3), dtype=np.uint8)
# Screenshots of the loading screen between the stage and the world
LOADING = 20


def frame(name):
    return cv2.cvtColor(cv2.imread(f'collection/{name}.webp'), cv2.COLOR_BGR2RGB)


class ExitScreen(SimDevice):
    """DUEL DEFEAT > 退出挑战 > the question of the progress > loading > `then`"""

    def __init__(self, clock, frames, then):
        self.frames = {**frames, 'loading': BLACK}
        self.state = 'defeat'
        self.then = then
        self.looks = 0
        super().__init__(clock)

    def render(self):
        if self.state == 'loading':
            self.looks += 1
            if self.looks > LOADING:
                self.state = self.then
        return self.frames[self.state]

    def on_click(self, button):
        self.state = {
            ('defeat', 'DEFEAT_EXIT'): 'save', ('save', 'ABYSS_SAVE_EXIT'): 'loading',
            ('question', 'ABYSS_DIALOG_CLOSE'): 'main'}[self.state, str(button)]


@pytest.fixture(params=('cn', 'jp'))
def lost(request, clock, monkeypatch):
    """Returns a function: the Abyss on DUEL DEFEAT, and what stands there after 保存并退出"""
    set_game_lang(request.param)
    names = {
        'cn': ('abyss/defeat', 'abyss/resume_prompt_lost_today', 'abyss/stages_after_loss'),
        'jp': ('abyss/jp_duel_defeat', 'abyss/jp_resume_prompt2', 'abyss/jp_stages_mode2'),
    }[request.param]
    frames = dict(zip(('defeat', 'question', 'stages'), map(frame, names)), save=frame('abyss/jp_save_progress'),
                  main=frame('abyss/indoor_scene'))
    if request.param == 'cn':
        # No CN frame of this question: the JP one with the CN button on it
        x1, y1, x2, y2 = get_button(POPUP_CANCEL).area
        cancel = cv2.imread('assets/base/popup/POPUP_CANCEL.webp')
        frames['save'][y1:y2, x1:x2] = cv2.cvtColor(cancel, cv2.COLOR_BGR2RGB)

    def build(then):
        main = Abyss(Config('template', task='Abyss'), device=ExitScreen(clock, frames, then))
        monkeypatch.setattr(main.config, 'cross_set', lambda *args, **kwargs: None, raising=False)
        return main

    yield build
    set_game_lang('cn')


def test_the_question_of_the_stage_in_progress_ends_the_exit(lost, clock):
    main = lost('question')
    start = clock.now
    main.combat_defeat_exit(skip_first_screenshot=True)
    assert [str(b) for b in main.device.clicks] == ['DEFEAT_EXIT', 'ABYSS_SAVE_EXIT']
    # as long as the loading takes, not the 60 s of the limit
    assert clock.now - start < 10
    assert main.abyss_resume_question() and main.abyss_progress_kept


@pytest.mark.parametrize('then', ('main', 'stages'))
def test_other_ways_out(lost, clock, then):
    main = lost(then)
    start = clock.now
    main.combat_defeat_exit(skip_first_screenshot=True)
    assert main.device.state == then and clock.now - start < 12


def test_the_day_ends_at_the_question(lost, monkeypatch):
    """No try left: the task leaves for the world, the question is closed on the way and is no error"""
    main = lost('question')
    main.device.state = 'question'
    main.device.screenshot()
    monkeypatch.setattr(Abyss, 'abyss_tries_left', lambda self: 0)
    ways = []

    def goto_main():
        ways.append(main.device.state)
        main.handle_abyss_resume()

    monkeypatch.setattr(main, 'ui_goto_main', goto_main)
    monkeypatch.setattr('tasks.map.world.world.World.is_indoors', lambda self: False)
    assert main.abyss_end_outdoors() is False
    assert ways == ['question', 'main']
    assert [str(b) for b in main.device.clicks] == ['ABYSS_DIALOG_CLOSE']


@pytest.mark.parametrize('kept', (False, True))
def test_after_a_loss_the_next_fight_starts_from_the_stage_list(lost, monkeypatch, kept):
    from tasks.abyss.keywords import AbyssMode, AbyssStage
    main = lost('question')
    steps = []
    monkeypatch.setattr(main, 'abyss_stage_open', lambda mode, index: True)
    monkeypatch.setattr(main, 'abyss_teams_fill', lambda stage: True)
    monkeypatch.setattr(main, 'abyss_buff_choose', lambda *args, **kwargs: None)
    monkeypatch.setattr(main, 'abyss_fight', lambda: False)
    monkeypatch.setattr(main, 'abyss_stage_record', lambda stage, gained, lost: steps.append('record'))
    main.abyss_progress_kept = kept
    monkeypatch.setattr(main, 'abyss_mode_enter', lambda mode: steps.append('mode'))

    def ensure(page):
        steps.append(str(page))
        raise AbyssOverToday

    monkeypatch.setattr(main, 'ui_ensure', ensure)
    stage = AbyssStage.find(20007)
    if not kept:
        assert main.abyss_stage_run(AbyssMode.find(2), stage) is False
        assert steps == ['record']
    else:
        # The loss counts before the question ends the day
        with pytest.raises(AbyssOverToday):
            main.abyss_stage_run(AbyssMode.find(2), stage)
        assert steps == ['record', 'page_abyss']
