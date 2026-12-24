from itertools import combinations

import cv2
import pytest
from alasio.base.image.imfile import crop
from alasio.testing.screenshot import image
from alasio.testing.screenshot_device import ScreenshotDevice

from assets.kiboduel.asset import (
    DUEL_FIRST, DUEL_GUIDE_DRAG, DUEL_GUIDE_FIRST, DUEL_GUIDE_NEXT, DUEL_VICTORY, DUEL_VICTORY_EXIT, LESSON_CHEST)
from module.config.config import Config
from tasks.base.page import page_training
from tasks.kiboduel import duel as module
from tasks.kiboduel.kiboduel import KiboDuel
from tests.base.test_guide_spot import frame_of


class TestLessonTab:
    @image('kiboduel/lesson_tab_todo.webp')
    def test_todo(self, main: KiboDuel):
        # 奇波对决训练 with the 4 lessons not cleared, no CLEAR badge
        assert main.ui_get_current_page() == page_training
        assert [card.name for card in main.lesson_todo()] == [
            'LESSON_ROLE_CARD', 'LESSON_ELEMENT_CARD', 'LESSON_ENTRY_CARD', 'LESSON_RESONANCE_CARD']
        assert not main.appear(LESSON_CHEST)

    @image('kiboduel/lesson_tab_chest.webp')
    def test_chest(self, main: KiboDuel):
        # 奇波定位 cleared (CLEAR; the cards shifted left), its chest lit 1/1
        assert [card.name for card in main.lesson_todo()] == [
            'LESSON_ELEMENT_CARD', 'LESSON_ENTRY_CARD', 'LESSON_RESONANCE_CARD']
        assert main.appear(LESSON_CHEST)


class TestLessonGuide:
    @image('kiboduel/lesson_first_guide.webp')
    def test_first(self, main: KiboDuel):
        # 点击选择首发奇波: the guide is followed, not the usual first pick
        assert main.appear(DUEL_FIRST)
        assert main.appear(DUEL_GUIDE_FIRST)
        assert not main.appear(DUEL_GUIDE_NEXT)
        # duel_guide() presses 选择首发奇波 through the touch stream, which the screenshot device has not

    @image('kiboduel/lesson_bubble.webp')
    def test_bubble(self, main: KiboDuel):
        assert main.appear(DUEL_GUIDE_NEXT)
        assert not main.appear(DUEL_GUIDE_DRAG)

    @image('kiboduel/lesson_drag.webp')
    def test_drag(self, main: KiboDuel):
        # 请拖拽奇波至部署区域: the arrow is over the first of the 6 cards in hand (浮云)
        assert main.appear(DUEL_GUIDE_DRAG)
        assert not main.appear(DUEL_GUIDE_NEXT)
        assert main.duel_reserve() == (2, 6)

    @image('kiboduel/lesson_victory.webp')
    def test_victory(self, main: KiboDuel):
        # A lesson won: 退出挑战 alone, further left than on a duelist's victory page
        assert main.appear(DUEL_VICTORY)
        assert main.appear(DUEL_VICTORY_EXIT)
        assert main.duel_result() == 'victory'


@image('kiboduel/lesson_tab_two.webp')
def test_lesson_opened_not_cleared(main: KiboDuel):
    # 属性克制 and 星脉共鸣 were opened (no red dot) but are not cleared: still to do; 2 chests to claim
    assert [card.name for card in main.lesson_todo()] == ['LESSON_ELEMENT_CARD', 'LESSON_RESONANCE_CARD']
    assert main.appear(LESSON_CHEST)


class TestReplace:
    """点击替换奇波 (CN 12-24 06:53): the field is full, the card dragged takes the place of a kibo"""

    @pytest.fixture
    def main(self, monkeypatch):
        main = KiboDuel(Config('template', task='KiboDuel'), device=ScreenshotDevice(
            frame_of('kiboduel/jp_duel_guide_replace.webp')))
        main.pressed = []
        monkeypatch.setattr(main, 'duel_press', main.pressed.append)
        monkeypatch.setattr(module, 'save_frame', lambda *args, **kwargs: '')
        return main

    def test_no_words_of_a_template(self, main, monkeypatch):
        # The JP frame on the CN client: no template has its words, the star tells the kibo
        assert not main.appear(module.DUEL_GUIDE_REPLACE)
        _, target = module.read_guide(main.device.image)
        monkeypatch.setattr(module, 'read_guide', lambda image: ('点击替换奇波', target))
        assert main.duel_guide()
        (x, y), = main.pressed
        assert abs(x - 498) < 10 and y == module.GUIDE_REPLACE_Y

    def test_an_unknown_touch(self, main, monkeypatch):
        monkeypatch.setattr(module, 'read_guide', lambda image: ('点击释放技能', (100, 200, 112, 212)))
        assert main.duel_guide()
        assert main.pressed == [(106, 206)]

    def test_only_in_a_running_lesson(self, main, monkeypatch):
        monkeypatch.setattr(module, 'read_guide', lambda image: ('点击购买按钮', (100, 200, 112, 212)))
        assert not main.duel_guide_touch()
        # A real forced touch of another page: 点击地图等级按钮
        monkeypatch.undo()
        monkeypatch.setattr(main, 'duel_press', main.pressed.append)
        main.device.image = frame_of('trial/guide_map_level.webp')
        assert module.read_guide(main.device.image) is not None
        assert not main.duel_guide_touch()
        assert not main.pressed

    def test_left_over(self, main):
        assert main.is_duel_guide()
        main.device.image = frame_of('kiboduel/battle.webp')
        assert not main.is_duel_guide()


def clock_of(name):
    return cv2.cvtColor(crop(frame_of(name), module.DUEL_CLOCK), cv2.COLOR_RGB2GRAY)


class TestHeld:
    def test_clock(self):
        # The same second under the guide and without it: 292 on CN, 273 on JP
        for lit, dimmed in (('lesson_drag', 'lesson_bubble'), ('jp_duel_guide_drag', 'jp_duel_guide_replace')):
            assert module.clock_still(clock_of(f'kiboduel/{lit}.webp'), clock_of(f'kiboduel/{dimmed}.webp'))
        # 292, 265, 296, 204, 273
        frames = ['lesson_drag', 'battle', 'battle_hand7', 'battle_field0', 'jp_duel_guide_drag']
        for one, other in combinations(frames, 2):
            assert not module.clock_still(clock_of(f'kiboduel/{one}.webp'), clock_of(f'kiboduel/{other}.webp'))

    @pytest.fixture
    def main(self, monkeypatch):
        main = KiboDuel(Config('template', task='KiboDuel'), device=ScreenshotDevice(
            frame_of('kiboduel/lesson_drag.webp')))
        main.now = 1000.
        monkeypatch.setattr('alasio.base.timer.time.perf_counter', lambda: main.now)
        return main

    def look(self, main, seconds, step=lambda i: False):
        """Seconds until the lesson counts as held, None if it does not"""
        for i in range(seconds):
            main.now += 1
            if main.lesson_held(step(i)):
                return i
        return None

    def test_nothing_goes_on(self, main):
        assert module.LESSON_HELD <= self.look(main, 200) <= module.LESSON_HELD + 1

    def test_steps_go_on(self, main):
        # The guide talks for a while before the duel starts, the clock stands
        assert self.look(main, 60, step=lambda i: i % 5 == 0) is None
        assert self.look(main, 40) is None

    def test_the_same_step_for_ever(self, main):
        held = self.look(main, 400, step=lambda i: i % 2 == 0)
        assert held is not None and held < 2 * module.LESSON_STEPS + module.LESSON_HELD + 3

    def test_the_duel_goes_on(self, main):
        frames = [frame_of(f'kiboduel/{name}.webp') for name in ('lesson_drag', 'battle')]
        for i in range(300):
            main.now += 1
            main.device.image = frames[i // 30 % 2]
            assert not main.lesson_held(False)

    def test_play_gives_up(self, main, monkeypatch):
        def loop(**kwargs):
            while main.now < 1600:
                main.now += 1
                yield
        kept = []
        for name in ('stuck_record_clear', 'click_record_clear'):
            monkeypatch.setattr(main.device, name, lambda: None, raising=False)
        monkeypatch.setattr(main, 'loop', loop)
        monkeypatch.setattr(main, 'duel_result', lambda: None)
        monkeypatch.setattr(main, 'duel_guide', lambda: False)
        monkeypatch.setattr(main, 'handle_guide_card', lambda: False)
        monkeypatch.setattr(main, 'duel_summon', lambda *args: None)
        monkeypatch.setattr(module, 'save_frame', lambda image, folder, name: kept.append(name) or 'file')
        assert main.duel_play(timeout=600, lesson=True) == 'held'
        assert main.now < 1070 and kept == ['lesson_held']
