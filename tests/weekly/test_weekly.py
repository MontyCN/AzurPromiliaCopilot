import os

import numpy as np
import pytest
from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image
from alasio.testing.screenshot_device import ScreenshotDevice

from module.config.config import Config
from module.ocr.ocr import BoxedResult
from tasks.combat.difficulty import DIFFICULTY_NAMES
from tasks.planner.model import EXP, Need, Plan
from tasks.weekly.boss import boss_material, boss_pick
from tasks.weekly.keywords import WeeklyBoss
from tasks.weekly.weekly import WEEKLY_DIFFICULTY, Weekly
from tests.sim import SimDevice

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestWeekly:
    @image('weekly/catalog.webp')
    def test_catalog(self, main: Weekly):
        assert main.weekly_remain_get() == 3
        assert main.weekly_get_cost(WeeklyBoss.find("WeeklyBoss_1"), 1) == 40
        assert main.stamina_read_top() == 35

    @image('weekly/chest.webp')
    def test_chest(self, main: Weekly):
        assert main.weekly_remain_get(chest=True) == 3
        assert main.stamina_read_chest() == 36

    @image('weekly/catalog_low.webp')
    def test_catalog_low(self, main: Weekly):
        assert main.weekly_remain_get() == 1
        assert main.stamina_read_top() == 9
        assert main.weekly_boss_set(WeeklyBoss.find('WeeklyBoss_1'))


class TestWeeklyJP:
    @image('weekly/jp_boss_page.webp')
    def test_selected_boss_in_japanese(self, main: Weekly):
        from module.base.lang import set_game_lang
        set_game_lang('jp')
        try:
            # 暗焰兽 is シャドウブレイズ, already the boss of the page
            assert main.weekly_boss_set(WeeklyBoss.find('暗焰兽'))
        finally:
            set_game_lang('cn')


class SlidingBar(SimDevice):
    """往厄残影 while it opens: for its first looks the bar has no locks and the ring sits on I"""
    slide = 3

    def __init__(self, clock, file, slide=3):
        self.still = image_load(os.path.join(ROOT, 'collection', file))
        self.opening = self.still.copy()
        # the locks of III..VI, painted with the bar between them
        for x in (1002, 1058, 1113, 1169):
            self.opening[255:282, x - 10:x + 10] = self.still[255:282, 1026:1027]
        self.looks = 0
        self.slide = slide
        super().__init__(clock)

    def render(self):
        self.looks += 1
        return self.opening if self.looks <= self.slide else self.still


class TestTier:
    def test_opening_bar(self, clock):
        """Live 12-07 .. 12-21: 4 of 10 pages read VI unlocked, 0.2 s after the page was there"""
        main = Weekly(Config('template'), device=SlidingBar(clock, 'weekly/catalog.webp'))
        assert main.difficulty_unlocked(WEEKLY_DIFFICULTY) == 6
        assert main.difficulty_wait(lambda: WEEKLY_DIFFICULTY)[1] == 2

    def test_bar_never_stands(self, clock):
        # the last thing known is the selected one: never a tier that may be locked
        device = SlidingBar(clock, 'weekly/catalog.webp')
        frames = [device.opening, device.still]
        device.render = lambda: frames.append(frames.pop(0)) or frames[-1]
        main = Weekly(Config('template'), device=device)
        assert main.difficulty_wait(lambda: WEEKLY_DIFFICULTY)[1] == 1


def need(item, short):
    return Need(item=item, amount=max(short, 1), owner='a', part='star', short=short)


class TestBoss:
    def test_pick(self):
        first, second, third = sorted(WeeklyBoss.all(), key=lambda b: b.sort)[:3]
        bosses = [first, second, third]
        assert boss_pick(None, []) is None
        assert boss_pick(None, bosses) == first
        # What the first character of the plan lacks
        needs = [need(EXP, 100), need(boss_material(first), 0), need(boss_material(third), 1),
                 need(boss_material(second), 5)]
        plan = Plan(player_level=60, needs=needs)
        assert boss_pick(plan, bosses) == third
        # Its boss has no card yet
        assert boss_pick(plan, [first, second]) == second
        # Nothing is short: the least in the bag
        plan = Plan(player_level=60, stock={boss_material(first): 27, boss_material(second): 3,
                                            boss_material(third): 5})
        assert boss_pick(plan, bosses) == second


class CardRow(SimDevice):
    """Three boss cards, two fit on the page"""
    start = 0
    selected = 0

    def on_drag(self, p1, p2):
        self.start = min(max(self.start + (1 if p2[0] < p1[0] else -1), 0), 1)

    def on_click(self, button):
        self.selected = self.start + (button.area[0] > 300)


class TestCards:
    @pytest.fixture
    def main(self, clock, monkeypatch):
        bosses = sorted(WeeklyBoss.all(), key=lambda boss: boss.sort)
        main = Weekly(Config('template'), device=CardRow(clock))
        device = main.device

        class RowOcr:
            def __init__(self, area, name=''):
                self.area = area

            def ocr_single_line(self, image):
                return bosses[device.selected].cn

            def detect_and_ocr(self, image):
                assert self.area[2] > 600
                return [BoxedResult((150 + 260 * i, 630, 220 + 260 * i, 650), boss.cn, 0.9)
                        for i, boss in enumerate(bosses[device.start:device.start + 2])]
        monkeypatch.setattr('tasks.weekly.weekly.Ocr', RowOcr)
        main.bosses = bosses
        return main

    def test_all_read(self, main):
        assert main.weekly_bosses() == main.bosses

    @pytest.mark.parametrize('index', [0, 1, 2])
    @pytest.mark.parametrize('start', [0, 1])
    def test_select(self, main, index, start):
        main.device.start = start
        main.device.selected = 1 if index != 1 else 0
        assert main.weekly_boss_set(main.bosses[index])
        assert main.device.selected == index


class StubWeekly(Weekly):
    """A boss with every difficulty up to `unlocked` open; a fight at `lose` or above is lost"""

    def __init__(self, unlocked=2, lose=9, remain=3, level=60):
        super().__init__(Config('template', task='Weekly'), device=ScreenshotDevice(
            np.zeros((720, 1280, 3), dtype=np.uint8)))
        self.unlocked, self.lose, self.remain = unlocked, lose, remain
        self.runs = []
        self.delays = []
        self.config.task_delay = lambda **kwargs: self.delays.append(kwargs)
        self.plan = Plan(player_level=level)

    def combat_leftover(self, skip_first_screenshot=True):
        return False

    def ui_ensure(self, destination, skip_first_screenshot=True):
        pass

    def combat_call_quests(self):
        pass

    def weekly_remain_get(self, chest=False, skip_first_screenshot=True):
        return self.remain

    def weekly_bosses(self):
        return [WeeklyBoss.find('WeeklyBoss_1')]

    def weekly_boss_set(self, boss, skip_first_screenshot=True):
        return True

    def weekly_get_cost(self, boss, difficulty):
        return 40

    def stamina_get(self, chest=False, skip_first_screenshot=True):
        return 0

    def difficulty_set(self, bar, difficulty, *args, **kwargs):
        wanted = self.unlocked if difficulty == 'highest' else DIFFICULTY_NAMES.index(difficulty) + 1
        self.fighting = min(wanted, self.unlocked)
        return DIFFICULTY_NAMES[self.fighting - 1]

    def combat(self, cost, limit=0, reserve=0, claim=True):
        won = self.fighting < self.lose
        self.combat_result = 'won' if won else 'lost'
        self.combat_defeated = not won
        self.runs.append((self.fighting, claim and won))
        if won:
            self.unlocked = min(max(self.unlocked, self.fighting + 1), 6)
        done = limit if won else 0
        self.combat_claimed = done if claim else 0
        self.remain -= self.combat_claimed
        return done


@pytest.fixture
def stub(monkeypatch):
    def make(**kwargs):
        main = StubWeekly(**kwargs)
        monkeypatch.setattr('tasks.weekly.weekly.plan_load', lambda config: main.plan)
        return main
    return make


class TestRun:
    def test_defaults(self, stub):
        main = stub()
        assert (main.config.Weekly.Boss, main.config.Weekly.Difficulty) == ('auto', 'highest')

    def test_climb_then_claim_below_the_loss(self, stub):
        main = stub(unlocked=2, lose=4)
        main.run()
        # II and III won without the chest, IV lost: the claims of the week are made at III
        assert main.runs == [(2, False), (3, False), (4, False), (3, True)]
        assert main.remain == 0
        assert main.delays == [{'server_update': 'weekday1-04:00'}]

    def test_climb_to_the_top(self, stub):
        main = stub(unlocked=5, level=70)
        main.run()
        assert main.runs == [(5, False), (6, True)]

    def test_no_climb_above_the_player_level(self, stub):
        main = stub(unlocked=1, level=1)
        main.run()
        assert main.runs == [(1, True)]

    def test_chosen(self, stub):
        main = stub(unlocked=5, lose=4)
        main.config.Weekly.Difficulty = 'IV'
        main.run()
        assert main.runs == [(4, False), (3, True)]

    def test_every_one_lost(self, stub):
        main = stub(unlocked=2, lose=1)
        main.run()
        # I was cleared to open II: it gets a second try
        assert main.runs == [(2, False), (1, False), (1, False)]
        assert main.remain == 3
        assert main.delays == [{'server_update': '04:00'}]

    def test_not_unlocked(self, stub):
        main = stub()
        main.weekly_boss_set = lambda boss: False
        main.run()
        # Nothing read at all is no lock: the week is not given up
        main.weekly_bosses = lambda: []
        main.run()
        assert main.delays == [{'server_update': '04:00'}, {'minute': 60, 'server_update': '04:00'}]
