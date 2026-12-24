"""
Knocked out of star-link mode while aiming: under the throw button lies the attack button of the world HUD. The frames
are of 12-23 12:47, when she attacked the kibo that way.
"""
from pathlib import Path

import cv2
import numpy as np
import pytest

import tasks.kibo.catch as catch
from module.config.config import Config
from tasks.kibo.catch import KiboCatchUI
from tasks.kibo.special_catch import SpecialKiboCatch

FRAMES = Path(__file__).parents[2] / 'collection' / 'kibo'


def frame(name):
    return cv2.cvtColor(cv2.imread(str(FRAMES / f'{name}.webp')), cv2.COLOR_BGR2RGB)


@pytest.fixture(scope='module')
def before():
    # In star-link mode, the rate of a kibo shows
    return frame('hit_before')


@pytest.fixture(scope='module')
def after():
    # Hit, back on the world HUD, two seconds after the cards were read
    return frame('hit_after')


@pytest.fixture(scope='module')
def unsure(before):
    # Star-link mode with a kibo locked, the throw button and the cards covered
    image = before.copy()
    image[480:580, 980:1100] = 128
    image[60:640, :260] = 128
    return image


def hold_down(hold):
    return ('d', *hold.origin)


class Screen:
    """Shows the frames one after another, the last one for ever, and keeps what the finger does"""
    frame_time = None

    def __init__(self, frames):
        self.frames = list(frames)
        self.image = self.frames[0]
        self.down = False
        self.log = []
        # ms waited with the finger down before the first frame after it
        self.blind = None

    def screenshot(self):
        self.image = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
        self.log.append('frame')
        self.down = False
        return self.image

    def touch_send(self, builder):
        for command in builder.commands:
            name, *rest = command.split()
            if name == 'd':
                self.down, self.blind = True, 0
            elif name == 'w' and self.down:
                self.blind += int(rest[0])
            if name in 'dmu':
                self.log.append((name, *map(int, rest[1:3])))
        builder.clear()

    def stuck_record_add(self, button):
        pass

    def stuck_record_clear(self):
        pass

    @property
    def touches(self):
        return [entry for entry in self.log if entry != 'frame']


def player(cls, frames):
    main = cls(Config('template'), device=Screen(frames))
    if cls is SpecialKiboCatch:
        main._special_only = True
        # Its sign is read by OCR, no part of this test
        main.special_target = lambda near=None: None
    return main


@pytest.mark.parametrize('cls', [KiboCatchUI, SpecialKiboCatch])
class TestClosed:
    def test_no_press(self, cls, before, after):
        # The cards were read on the frame before, the one right before the press shows the world HUD
        main = player(cls, [after])
        main.device.image = before
        assert not main.starlink_aim()
        assert main.device.log == ['frame']

    def test_the_page_does_not_see_the_button(self, cls, before, after):
        # The browser client: it was there on the screenshot and is gone from the video right before the touch
        main = player(cls, [before, after])
        asked = []

        def touch_down_on(x, y, button, off=None, contact=0):
            asked.append((x, y, contact))
            return False

        main.device.touch_down_on = touch_down_on
        assert not main.starlink_aim()
        assert len(asked) == 1 and not main.device.touches
        assert main.aim_knocked

    def test_pressed_once_the_page_sees_it(self, cls, before):
        # No new frame, or an effect over it: looked at again
        main = player(cls, [before])
        answers = [False, True]
        signs = []

        def touch_down_on(x, y, button, off=None, contact=0):
            signs.append((button, off))
            return answers.pop(0)

        main.device.touch_down_on = touch_down_on
        assert main.aim_hold() is not None
        assert signs == [(catch.STARLINK_CHECK, catch.MAIN_GOTO_MENU)] * 2
        assert main.device.log[:2] == ['frame', 'frame'] and not main.aim_knocked

    def test_the_page_never_sees_it(self, cls, before):
        main = player(cls, [before])
        asked = []
        main.device.touch_down_on = lambda *args, **kwargs: asked.append(args)
        assert main.aim_hold() is None
        # Star-link mode shows on the screenshots: not knocked out
        assert len(asked) == catch.AIM_PRESSES and not main.device.touches and not main.aim_knocked

    def test_no_press_on_any_other_screen(self, cls):
        main = player(cls, [np.zeros((720, 1280, 3), np.uint8)])
        assert not main.starlink_aim()
        assert not main.device.touches

    def test_finger_up_at_once(self, cls, before, after):
        # Hit after the press: up at the first frame without the mode, no move after it
        main = player(cls, [before, after])
        assert not main.starlink_aim()
        log = main.device.log
        assert log[0] == 'frame' and log[1][0] == 'd'
        assert log[2:] == ['frame', ('u',)]
        # The first look comes at once, she attacks as long as the finger is down
        assert main.device.blind <= 50

    def test_one_unsure_frame(self, cls, before, unsure):
        # An effect over the button and the cards for one frame, the kibo still locked: no card flies
        main = player(cls, [before, before, unsure, before])
        hold = main.aim_hold()
        main.aim_screenshot()
        assert main.device.log == ['frame', hold_down(hold), 'frame', 'frame', 'frame']

    def test_no_throw_when_unsure(self, cls, before, unsure):
        # Neither HUD twice in a row: star-link mode may be open, up on the red X and nowhere else
        main = player(cls, [before, before, unsure])
        assert not main.starlink_aim()
        moves = [touch for touch in main.device.touches if touch[0] == 'm']
        assert moves[-1] == ('m', *catch.AIM_CANCEL_X)
        assert main.device.touches[-1] == ('u',) and main.device.touches.count(('u',)) == 1
        assert main.device.log[-1] == ('u',)

    def test_unsure_while_cancelling(self, cls, before, unsure):
        main = player(cls, [before, before, unsure])
        main.aim_cancel(main.aim_hold())
        assert main.device.touches[-2:] == [('m', *catch.AIM_CANCEL_X), ('u',)]

    def test_hit_during_the_sweep(self, cls, before, after):
        plain = before.copy()
        # No rate: nothing is locked
        plain[290:400, 560:900] = 0
        main = player(cls, [plain] * 4 + [after])
        assert not main.starlink_aim()
        assert main.device.touches.count(('u',)) == 1
        assert main.device.log[-2:] == ['frame', ('u',)]

    def test_not_down_for_long(self, cls, before, monkeypatch):
        # Star-link mode stays and nothing is locked: up after the limit, where no kibo is under the crosshair
        monkeypatch.setattr(catch, 'AIM_DOWN_SECONDS', 0)
        plain = before.copy()
        plain[290:400, 560:900] = 0
        main = player(cls, [plain])
        assert not main.starlink_aim()
        assert main.device.touches[-1] == ('u',)
        assert main.device.log.count('frame') <= 4
