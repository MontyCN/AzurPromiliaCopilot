"""
The first run of 刃鸣！狩猎盛典！ on the CN client without a hand, frame by frame as it stood on 2026-12-23: the device
goes on when the task presses what brought the next frame up, and any other press fails.
"""
import os

import pytest
from alasio.base.image.imfile import image_load
from alasio.testing.screenshot_device import ScreenshotDevice

from assets.event.sim.asset import SIM_HUB_CHECK
from module.config.config import Config
from module.exception import GameStuckError
from tasks.event.keywords import GameEvent
from tasks.event.sim.sim import EventSim

FOLDER = os.path.join(os.path.dirname(__file__), '../../collection/event/sim')


def load(name):
    return image_load(os.path.join(FOLDER, f'{name}.webp' if name.startswith('jp_') else f'sim_{name}.webp'))


class Through(Exception):
    """The last frame was reached and pressed"""


class ReplayDevice(ScreenshotDevice):
    """
    Args:
        steps (list[tuple]): Frame, names of the buttons that go on, and where the press has to be, None for anywhere
        lag (float): Seconds a frame still shows after the press that ended it
    """
    LOOK = 0.4

    def __init__(self, steps, lag=0.8):
        self.steps, self.lag = steps, lag
        self.pages = {name: load(name) for name, *_ in steps}
        self.at, self.time, self.pressed = 0, 1000., 0.
        self.done = []
        super().__init__(self.pages[steps[0][0]])

    def now(self):
        return self.time

    def screenshot(self):
        self.time += self.LOOK
        shown = self.at - (self.time - self.pressed < self.lag)
        self.set_image(self.pages[self.steps[max(shown, 0)][0]])
        return self.image

    def click(self, button, *args, **kwargs):
        name = button.name
        frame, names, area = self.steps[self.at]
        if self.done and self.time - self.pressed < self.lag:
            # On an old picture. A forced guide takes no touch but its own
            if any('GUIDE' in n for n in names):
                return
            # The last button of a text stands where the text is tapped
            if name == 'SIM_TEXT_NEXT' and 'SIM_TEXT_BUTTON' in names:
                self.done.append((frame, 'late tap'))
                self.at, self.pressed = self.at + 1, self.time
                return
        assert name in names, f'{name} on {frame}, after {self.done}'
        if area:
            x, y = (button.button[0] + button.button[2]) / 2, (button.button[1] + button.button[3]) / 2
            assert area[0] < x < area[2] and area[1] < y < area[3], (name, frame, x, y)
        self.done.append((frame, name))
        self.at, self.pressed = self.at + 1, self.time
        if self.at == len(self.steps):
            raise Through

    def click_record_add(self, button):
        pass

    def click_record_clear(self):
        pass

    def click_record_remove(self, button):
        pass


def play(monkeypatch, steps, device=ReplayDevice, **kwargs):
    device = device(steps, **kwargs)
    monkeypatch.setattr('alasio.base.timer.time.perf_counter', device.now)
    main = EventSim(Config('template', task='EventSim'), device=device)
    main.sim_load(60002)
    main.state.end = 201
    return main, device


class FadingDevice(ReplayDevice):
    """The panel of a text loses its button first and looks like a text that goes on, with its arrow or without"""
    def __init__(self, steps, arrow, **kwargs):
        super().__init__(steps, **kwargs)
        self.fading = load('first_text_after').copy()
        if not arrow:
            self.fading[630:680, 995:1032] = self.fading[630:680, 1040:1077]

    def screenshot(self):
        super().screenshot()
        if self.done and self.done[-1][1] == 'SIM_TEXT_BUTTON' and self.time - self.pressed < self.lag:
            self.set_image(self.fading)
        return self.image


@pytest.mark.parametrize('arrow, page', [(True, 'text_next'), (False, 'text')])
def test_no_tap_on_a_text_that_fades(monkeypatch, arrow, page):
    # It hit 结束游历 behind it, CN 12-24 09:07:47. The map must not have a guide, the device takes no other tap then
    main, device = play(monkeypatch, [
        ('first_text_end', ['SIM_TEXT_BUTTON'], None), ('first_map', ['SIM_PIN'], None),
    ], device=FadingDevice, lag=0.9, arrow=arrow)
    image = device.image
    device.set_image(device.fading)
    assert main.sim_page() == page
    device.set_image(image)
    with pytest.raises(Through):
        main.sim_run()


class TestFirstOuting:
    def test_event_and_shop(self, monkeypatch):
        """半价风波·一 with the check of 心眼, then the shop. 清凉奶冻 is bought on JP frames in test_sim_guard"""
        main, device = play(monkeypatch, [
            ('guide_card_60002', ['SIM_GUIDE_LIT'], (810, 530, 1240, 570)),
            ('first_text_after', ['SIM_TEXT_NEXT'], None),
            ('guide_option_60002', ['SIM_GUIDE_LIT', 'SIM_OPTION_2'], (810, 530, 1240, 570)),
            ('guide_confirm_60002', ['SIM_GUIDE_LIT'], (810, 650, 1240, 690)),
            ('first_text_after', ['SIM_TEXT_NEXT'], None),
            ('first_text_end', ['SIM_TEXT_BUTTON'], None),
            # Any tap turns the bubble
            ('outing_60002', ['GUIDE_BUBBLE_NEXT', 'SIM_PIN'], None),
            ('first_shop_go', ['SIM_GUIDE'], (300, 600, 390, 700)),
            ('first_shop_talk', ['SIM_GUIDE', 'GUIDE_BUBBLE_NEXT'], None),
        ])
        with pytest.raises(Through):
            main.sim_run()

    def test_map_after_the_shop(self, monkeypatch):
        """The task waited here for good: 2/3 was read as 213444"""
        main, device = play(monkeypatch, [('first_map', ['SIM_PIN'], None)])
        with pytest.raises(Through):
            main.sim_run()

    def test_shop_after_the_trial(self, monkeypatch):
        """离开 was pressed until the click limit"""
        main, device = play(monkeypatch, [('guide_tab_60002', ['SIM_GUIDE'], (650, 80, 890, 130))])
        main.sim_shopped = True
        with pytest.raises(Through):
            main.sim_run()


class TestAfterTheRun:
    STEPS = [
        ('first_hub', ['GUIDE_BUBBLE_NEXT'], None),
        # 点击益友按钮 and 点击试炼 were not kept, they are texts of the data
        ('first_friends', ['SIM_ENDLESS_CLOSE'], None),
        ('guide_use_60002', ['SIM_GUIDE'], (900, 640, 1200, 700)),
        ('first_trial_talk', ['SIM_GUIDE', 'GUIDE_BUBBLE_NEXT'], None),
        ('first_trial', ['SIM_ENDLESS_CLOSE'], None),
        # The list of endings lies below it
        ('first_trial', ['SIM_ENDLESS_CLOSE'], None),
        # Its X leaves the event, nothing is pressed on it
        ('jp_sim_hub_60002', [], None),
    ]

    def test_guides(self, monkeypatch):
        main, device = play(monkeypatch, self.STEPS)
        main.sim_hub_guides()
        assert len(device.done) == len(self.STEPS) - 1
        assert main.sim_page() == 'hub'

    @pytest.mark.parametrize('name', ['first_hub', 'jp_sim_hub_60002', 'jp_sim_hub_60001'])
    def test_x_of_the_event_is_left(self, monkeypatch, name):
        """The mark of the page of the sim is hidden for good: its X is not taken for that of a page to close"""
        main, device = play(monkeypatch, [(name, [], None)])
        device.pages[name][560:, :300] = 0
        monkeypatch.setattr(main, 'handle_guide_bubble', lambda: False)
        assert not main.appear(SIM_HUB_CHECK)
        with pytest.raises(GameStuckError, match='do not end'):
            main.sim_hub_guides()
        assert device.done == []

    def test_led_out(self, monkeypatch):
        main, device = play(monkeypatch, [('tabs', [], None)])
        with pytest.raises(GameStuckError, match='led out'):
            main.sim_hub_guides()

    def test_page_that_does_not_close(self, monkeypatch):
        main, device = play(monkeypatch, [('first_friends', ['SIM_ENDLESS_CLOSE'], None)] * 9)
        with pytest.raises(GameStuckError, match='do not end'):
            main.sim_hub_guides()
        assert len(device.done) == 4

    def test_run_over_under_the_guide(self, monkeypatch):
        main, device = play(monkeypatch, [('first_hub', [], None)])
        assert main.sim_page() == 'hub' and main.sim_run_over()
        assert main.sim_read_endings() == 1

    @pytest.mark.parametrize('endings, through', [(1, True), (None, False)])
    def test_entered_in_the_middle(self, monkeypatch, endings, through):
        """The step leads off the page, so the rest of them is gone through before the name is read"""
        main, device = play(monkeypatch, [('jp_sim_hub_60002', [], None)])
        steps, order = iter([True]), []
        monkeypatch.setattr(main, 'sim_page_shown', lambda event: True)
        monkeypatch.setattr(main, 'sim_first_run', lambda: False)
        monkeypatch.setattr(main, 'sim_read_endings', lambda: endings)
        monkeypatch.setattr(main, 'handle_sim_guide', lambda: next(steps, False))
        monkeypatch.setattr(main, 'sim_hub_guides', lambda: order.append('guides'))
        monkeypatch.setattr('tasks.event.sim.sim.GameEvent.find_ocr', lambda text: GameEvent.find(60002))
        assert main.sim_enter()
        assert order == ['guides'] * through

    def test_part_of_the_run(self, monkeypatch):
        """The task goes through them before it opens another page"""
        main, device = play(monkeypatch, self.STEPS)
        order = []
        monkeypatch.setattr(main, 'sim_record', dict)
        monkeypatch.setattr(main, 'sim_record_set', lambda **_: None)
        monkeypatch.setattr(main, 'sim_start', lambda end: True)
        monkeypatch.setattr(main, 'sim_run', lambda until: order.append('run') or 'hub')
        monkeypatch.setattr(main, 'sim_run_over', lambda: True)
        monkeypatch.setattr(main, 'sim_hub_guides', lambda: order.append('guides'))
        monkeypatch.setattr(main, 'sim_endless', lambda missions: False)
        monkeypatch.setattr(main, 'sim_read_memories', lambda count: {201})
        monkeypatch.setattr(main, 'sim_grow', lambda end: None)
        monkeypatch.setattr(main, 'sim_claim', lambda: order.append('claim') or [])
        ends = iter([202, None])
        monkeypatch.setattr(main, 'sim_next_end', lambda *_: next(ends))
        monkeypatch.setattr(main, 'sim_locked', lambda: False)
        limit = type('Limit', (), {'reached': staticmethod(lambda: False)})
        assert main.sim_play(limit)
        assert order == ['claim', 'run', 'guides', 'claim']


class TestSlowGame:
    """结束游历 of the map lies behind 离开 and 结束: what is pressed while they go away ends the outing"""
    @pytest.mark.parametrize('lag', [0.8, 2.4, 4.4])
    def test_card(self, monkeypatch, lag):
        main, device = play(monkeypatch, [
            ('first_card', ['SIM_CARD_LEAVE'], None), ('first_map', ['SIM_PIN'], None)], lag=lag)
        with pytest.raises(Through):
            main.sim_run()

    def test_card_that_missed_its_tap(self, monkeypatch):
        main, device = play(monkeypatch, [('first_card', ['SIM_CARD_LEAVE'], None)] * 2)
        with pytest.raises(Through):
            main.sim_run()
        assert 6 <= device.time - 1000 < 12

    @pytest.mark.parametrize('lag', [0.3, 0.8, 1.2, 1.8])
    def test_text(self, monkeypatch, lag):
        """With an old picture the text is tapped twice and the second tap takes its last button"""
        main, device = play(monkeypatch, [
            ('first_text_after', ['SIM_TEXT_NEXT'], None), ('first_text_end', ['SIM_TEXT_BUTTON'], None),
            ('first_map', ['SIM_PIN'], None)], lag=lag)
        with pytest.raises(Through):
            main.sim_run()
        assert device.done[1][1] == ('SIM_TEXT_BUTTON' if lag < 0.6 else 'late tap')
