import os
from datetime import datetime, timedelta

import numpy as np
import pytest
from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image
from alasio.testing.screenshot_device import ScreenshotDevice

import tasks.event.stage as mod
from module.base.server_day import SERVER_TZ
from module.base.words import has_word
from module.config.config import Config
from tasks.base.page import page_event, page_event_road, page_event_stage
from tasks.dungeon.dungeon import Dungeon
from tasks.event.keywords import EventStage, GameEvent
from tasks.event.page import EVENT_GOTO_STAGE, OCR_EVENT_LEFT, event_end, time_left
from tests.jp_util import jp
from tests.sim import SimDevice

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EVENT = GameEvent.find(10001)
STAGES = {s.index: s for s in EventStage.all() if s.event == EVENT.id}


class TestPages:
    @image('event/hub_stage_tab.webp')
    def test_hub(self, main: Dungeon):
        assert main.ui_get_current_page() == page_event
        button, selected = main.event_tab_find(EVENT)
        assert selected and button.name == 'EVENT_TAB'
        assert not main.event_tab_find(GameEvent.find('星临旅记'))[1]
        assert main.appear(EVENT_GOTO_STAGE)

    @image('event/stages_new.webp')
    def test_new(self, main: Dungeon):
        assert main.ui_get_current_page() == page_event_stage
        # Only while a stage is fought
        assert main.is_event_stage_page() and not main.is_combat_ready()
        main.event_stage_running = True
        assert main.is_combat_ready()
        shown = main.event_stages_shown(EVENT)
        assert {i: o for i, (_, o) in shown.items()} == {1: True, 2: False, 3: False, 4: False, 5: False, 6: False}
        assert main.event_stage_top(EVENT) == 1
        assert main.event_stage_select(EVENT, 1) == STAGES[1]
        assert main.event_stage_cost(STAGES[1]) == 0
        assert main.event_read_bonus() == 6
        assert main.stamina_get() == 35
        assert main.event_road_claim() == 0 and not main.device.clicks

    @image('event/stages_top.webp')
    def test_top(self, main: Dungeon):
        shown = main.event_stages_shown(EVENT)
        assert sorted(i for i, (_, is_open) in shown.items() if is_open) == [6, 7]
        assert not any(shown[i][1] for i in (8, 9, 10, 11))
        assert main.event_stage_top(EVENT) == 7
        # The selected one was cleared today
        assert main.event_stage_select(EVENT, 6) == STAGES[6]
        assert main.event_stage_cost(STAGES[6]) == 30
        assert main.event_read_bonus() == 0
        assert mod.red_dots(main.device.image, mod.EVENT_ROAD_DOT)

    @image('event/road.webp')
    def test_road(self, main: Dungeon):
        assert main.ui_get_current_page() == page_event_road
        # Only star tasks in view
        assert main.event_clears_read() is None
        rows = [r for r in mod.OCR_EVENT_ROAD.detect_and_ocr(main.device.image) if r.ocr_text == '领取']
        # The fifth is cut off
        assert len(rows) == 4

    @image('event/road_claimed.webp')
    def test_road_claimed(self, main: Dungeon):
        assert main.ui_get_current_page() == page_event_road
        assert main.event_clears_read() == 8
        assert not [r for r in mod.OCR_EVENT_ROAD.detect_and_ocr(main.device.image) if r.ocr_text == '领取']

    @image('event/chest_free.webp')
    def test_chest_free(self, main: Dungeon):
        main.event_stage_running = True
        main.combat_claim, main.combat_cost, main.combat_done, main.combat_claimed = True, 0, 0, 0
        assert main._combat_chest_decide() and main.combat_claimed == 1
        assert main.stamina_get(chest=True) == 35


@pytest.mark.usefixtures(jp.__name__)
class TestPagesJp:
    @image('event/jp_event_hub_stage_tab.webp')
    def test_hub(self, main: Dungeon):
        assert main.event_tab_find(EVENT)[1]
        assert main.appear(EVENT_GOTO_STAGE)

    @image('event/jp_event_stages.webp')
    def test_stages(self, main: Dungeon):
        shown = main.event_stages_shown(EVENT)
        assert shown[1][1] and not any(is_open for index, (_, is_open) in shown.items() if index > 1)
        assert len(shown) >= 5
        assert main.event_stage_select(EVENT, 1) == STAGES[1]
        assert main.event_stage_cost(STAGES[1]) == 0
        assert main.event_read_bonus() == 6
        assert main.stamina_get() == 360
        assert time_left(OCR_EVENT_LEFT.ocr_single_line(main.device.image)) == timedelta(days=13, hours=15)
        assert not main.handle_guide_bubble()

    @image('event/jp_event_stages_top.webp')
    def test_top(self, main: Dungeon):
        shown = main.event_stages_shown(EVENT)
        assert {i: is_open for i, (_, is_open) in shown.items()} == {
            6: True, 7: True, 8: False, 9: False, 10: False, 11: False}
        assert main.event_stage_select(EVENT, 6) == STAGES[6]
        assert main.event_stage_cost(STAGES[6]) == 30
        assert main.event_read_bonus() == 0

    @image('event/jp_chest_paid.webp')
    def test_chest_price(self, main: Dungeon):
        main.event_stage_running = True
        assert main.chest_get_cost(default=0) == 30
        assert main.stamina_get(chest=True) == 270
        assert not has_word(mod.OCR_EVENT_CHEST_COST.ocr_single_line(main.device.image), mod.FREE_CLAIM)

    @image('event/jp_event_road.webp')
    def test_road(self, main: Dungeon):
        assert main.ui_get_current_page() == page_event_road


class TestSelect:
    """The list of the stages takes seconds to read (12-23: 199 s for 23 reads), one name does not"""

    @staticmethod
    def page(monkeypatch, titles, frame='stages_top'):
        """
        Args:
            titles (list[int]): Index of the stage the title shows after so many clicks, the last one stays
        """
        main = Dungeon(Config('template'), device=ScreenshotDevice(
            image_load(os.path.join(ROOT, f'collection/event/{frame}.webp'))))
        made = {'lists': 0, 'clicks': [], 'drags': []}
        read = main.event_stages_shown

        def shown(event):
            made['lists'] += 1
            return read(event)

        def title(self, image):
            return STAGES[titles[min(len(made['clicks']), len(titles) - 1)]].cn
        monkeypatch.setattr(main, 'event_stages_shown', shown)
        monkeypatch.setattr(type(mod.OCR_EVENT_STAGE_TITLE), 'ocr_single_line',
                            lambda self, image, *args, read=mod.Ocr.ocr_single_line, **kwargs: title(self, image)
                            if self is mod.OCR_EVENT_STAGE_TITLE else read(self, image, *args, **kwargs))
        monkeypatch.setattr(main.device, 'screenshot', lambda: main.device.image)
        monkeypatch.setattr(main.device, 'click', lambda button, *args, **kwargs: made['clicks'].append(button.name))
        monkeypatch.setattr(mod.EVENT_STAGE_LIST, 'drag',
                            lambda main, forward=True: made['drags'].append(forward) or bool(made['drags'][1:]))
        return main, made

    @pytest.mark.parametrize('titles, clicks', [
        # The page opens with another stage, a click later it is the one
        ([6, 7], 1),
        # The first click is lost (12-23, VII)
        ([6, 6, 7], 2),
        ([7], 0)])
    def test_one_read(self, monkeypatch, titles, clicks):
        main, made = self.page(monkeypatch, titles)
        assert main.event_stage_top(EVENT) == 7
        assert main.event_stage_select(EVENT, 7) == STAGES[7]
        assert made == {'lists': 1, 'clicks': ['EVENT_STAGE_7'] * clicks, 'drags': []}
        # The view belongs to the selection right after it only
        assert main._event_stages_view is None

    def test_list_moved(self, monkeypatch):
        # VII is no longer where top() saw it: nothing is clicked there, the list is read again
        main, made = self.page(monkeypatch, [6, 7])
        assert main.event_stage_top(EVENT) == 7
        main._event_stages_view = {7: (mod.ClickButton((600, 300, 660, 330), name='OLD'), True)}
        assert main.event_stage_select(EVENT, 7) == STAGES[7]
        assert made['lists'] == 2 and made['clicks'] == ['EVENT_STAGE_7']

    def test_name_misread(self, monkeypatch):
        # One name never read alone (12-23, IX as 品扬之章): the list just read is good enough for the click
        main, made = self.page(monkeypatch, [6, 7])
        monkeypatch.setattr(main, 'event_stage_banner', lambda banner, stage: False)
        assert main.event_stage_top(EVENT) == 7
        assert main.event_stage_select(EVENT, 7) == STAGES[7]
        assert made['lists'] == 2 and made['clicks'] == ['EVENT_STAGE_7']

    def test_drag(self, monkeypatch):
        # XII is not in view: every drag needs a new read
        main, made = self.page(monkeypatch, [6, 12])
        read = main.event_stages_shown
        banner = (mod.ClickButton((400, 300, 460, 330), name='EVENT_STAGE_12'), True)
        monkeypatch.setattr(main, 'event_stages_shown', lambda event: {
            **read(event), **({12: banner} if len(made['drags']) == 2 else {})})
        assert main.event_stage_select(EVENT, 12) == STAGES[12]
        assert made == {'lists': 3, 'clicks': ['EVENT_STAGE_12'], 'drags': [True, True]}

    @pytest.mark.parametrize('frame', ['stages_new', 'stages_top'])
    def test_name(self, frame):
        self.names(frame)

    @pytest.mark.usefixtures(jp.__name__)
    @pytest.mark.parametrize('frame', ['jp_event_stages', 'jp_event_stages_top'])
    def test_name_jp(self, frame):
        self.names(frame)

    @staticmethod
    def names(frame):
        main = Dungeon(Config('template'), device=ScreenshotDevice(
            image_load(os.path.join(ROOT, f'collection/event/{frame}.webp'))))
        shown = main.event_stages_shown(EVENT)
        assert len(shown) >= 5
        for index, (banner, _) in shown.items():
            assert [i for i, stage in STAGES.items() if main.event_stage_banner(banner, stage)] == [index]


class TestDamageRow:
    """The HUD of these stages has no damage row, the COMBO counter alone tells that the fight goes on"""

    @staticmethod
    def fight(monkeypatch, frame):
        import tasks.combat.state as state
        now = [0.]
        main = Dungeon(Config('template'), device=ScreenshotDevice(
            image_load(os.path.join(ROOT, f'collection/combat/{frame}.webp'))))
        main.event_stage_running = True
        monkeypatch.setattr(state.time, 'time', lambda: now[0])
        main.combat_progress_reset()
        return main, now

    def test_not_read(self, monkeypatch):
        # A fight of an event stage (JP 12-22, hits land)
        main, now = self.fight(monkeypatch, 'jp_auto_combo')
        monkeypatch.setattr(main, 'combat_damage', lambda: pytest.fail('there is no damage row'))
        for t in range(0, 300, 3):
            now[0] = float(t)
            assert main.combat_progress_update() == 0.

    def test_stall(self, monkeypatch):
        # No hits: digits read from the scenery cannot hide it, the limit is the same
        from tasks.combat.combat import FIGHT_STALL
        main, now = self.fight(monkeypatch, 'hud_auto_off')
        assert not main.is_combo()
        monkeypatch.setattr(main, 'combat_damage', lambda: int(now[0]) * 10)
        for t in range(0, FIGHT_STALL + 6, 3):
            now[0] = float(t)
            assert main.combat_progress_update() == t
        assert main.combat_progress_update() > main.combat_stall == FIGHT_STALL

    def test_other_stages_read_it(self, monkeypatch):
        main, now = self.fight(monkeypatch, 'stall_28404')
        main.event_stage_running = False
        for t in (0, 4):
            now[0] = float(t)
            main.combat_progress_update()
        assert main._progress_damage == 28404


@pytest.mark.parametrize('frame', (1, 2, 3, 4))
def test_guide_lies_over_the_page(frame, monkeypatch):
    monkeypatch.setattr(ScreenshotDevice, 'click_record_remove', lambda self, button: 0, raising=False)
    main = Dungeon(Config('template'), device=ScreenshotDevice(
        image_load(os.path.join(ROOT, f'collection/event/jp_event_guide{frame}.webp'))))
    assert main.is_event_stage_page()
    assert main.handle_guide_bubble()


def test_chest_with_a_price_is_left(clock):
    class Still(SimDevice):
        def render(self):
            return frame
    frame = image_load(os.path.join(ROOT, 'collection/combat/chest.webp'))
    main = Dungeon(Config('template'), device=Still(clock))
    main.event_stage_running = True
    main.combat_claim, main.combat_cost, main.combat_done, main.combat_claimed = True, 0, 0, 0
    assert not main._combat_chest_decide() and main.combat_claimed == 0


def test_free_claim_on_jp():
    assert has_word('初回受け取りでは原初の潮を消費しません。', mod.FREE_CLAIM)
    assert has_word('獲得可能な報酬一覧(初回は原初の潮を消費しない)', mod.FREE_CLAIM)
    assert not has_word('報酬の受け取りに必要な消費30', mod.FREE_CLAIM)
    assert not has_word('领取奖励需要消耗30', mod.FREE_CLAIM)


def test_clears_need():
    need = Dungeon.event_clears_need
    # Ten days of claims are enough
    assert need(0, 10) == 0 and need(10, 13) == 0 and need(60, 0) == 0
    # Seven days with today's six done: 42 by claims, 18 wins over the days
    assert need(6, 6) == 10
    # The last day: 57 can be 60, 41 cannot get past 50
    assert need(57, 0) == 3 and need(41, 0) == 9 and need(40, 0) == 10
    # Never for less than a reward
    assert need(6, 0) == 4


def test_time_left():
    assert time_left('剩余:13日18时') == timedelta(days=13, hours=18)
    assert time_left('残り:5時間20分') == timedelta(hours=5, minutes=20)
    assert time_left('剩余:3小时') == timedelta(hours=3)
    assert time_left('剩余:') is None
    # Both read on 12-22, the event ends 01-05 03:59
    for clock, text in (('09:57', '13日18时'), ('10:21', '13日17时')):
        now = datetime.strptime(f'2026-12-22 {clock}', '%Y-%m-%d %H:%M').replace(tzinfo=SERVER_TZ)
        assert event_end(time_left(text), now) == datetime(2027, 1, 5, 3, 59, tzinfo=SERVER_TZ)


class Game(Dungeon):
    """The pages of the event as numbers: the plan is under test, not the clicks"""
    bonus, stamina, top, cleared = 6, 300, 1, 0
    potions, lose, has_tab = 0, (), True

    def __init__(self):
        super().__init__(Config('template'), device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)))
        self.fights = []
        self.record = {}
        self.visits = 0

    def event_stage_enter(self, event):
        self.visits += 1
        return self.has_tab

    def event_read_left(self, event):
        pass

    def event_read_bonus(self):
        return self.bonus

    def event_road_claim(self):
        return 0

    def event_stage_top(self, event):
        return min(self.cleared + 1, 12)

    def event_stage_select(self, event, index):
        return STAGES[index]

    def event_stage_cost(self, stage):
        return 30 if stage.index <= self.cleared else 0

    def stamina_get(self, chest=False, skip_first_screenshot=True):
        return self.stamina

    def potion_run(self, need):
        if not self.potions:
            return 0
        self.potions -= 1
        self.stamina += 60
        return 1

    def ui_ensure(self, *args, **kwargs):
        pass

    def team_active_set(self, slot, skip_first_screenshot=True):
        self.fights.append(f'slot {slot}')

    def combat(self, cost, limit=0, reserve=0, claim=True):
        index = next(s.index for s in STAGES.values() if s.enemy_elements == self.combat_enemies
                     and s.index == min(self.picked, 12))
        self.combat_claimed, self.combat_defeated, self.combat_result = 0, False, 'won'
        if index in self.lose:
            self.combat_defeated, self.combat_result = True, 'lost'
            self.fights.append((index, 'lost'))
            return
        while not limit or self.combat_claimed < limit:
            if self.stamina - cost < (reserve if cost else 0):
                break
            self.stamina -= cost
            self.combat_claimed += 1
            self.bonus = max(self.bonus - 1, 0)
        self.cleared = max(self.cleared, index)
        self.fights.append((index, cost, self.combat_claimed))

    def event_stage_fight(self, event, stage, cost, limit, reserve):
        self.picked = stage.index
        super().event_stage_fight(event, stage, cost, limit, reserve)


@pytest.fixture
def game(monkeypatch, tmp_path):
    records = {}
    monkeypatch.setattr(mod, 'event_records', lambda config: records)
    monkeypatch.setattr(mod, 'event_record_set',
                        lambda config, event, **values: records.setdefault(str(event), {}).update(values))
    monkeypatch.setattr(mod, 'event_window', lambda config, event: (None, None))
    from tasks.combat.tiers import TierMemory
    main = Game()
    main.dungeon_tiers = TierMemory(main.config, folder=tmp_path)
    main.records = records
    return main


class TestPlan:
    def test_first_day_is_free(self, game):
        assert game.event_stage_run(0) == 0
        assert game.fights == ['slot 1', *((i, 0, 1) for i in range(1, 7))]
        assert game.stamina == 300 and game.config.DungeonRunsToday.Value == 0 and game.event_claimed == 6
        # Not again today
        visits = game.visits
        assert game.event_stage_run(0) == 0 and game.visits == visits

    def test_all_cleared(self, game):
        game.cleared = 12
        assert game.event_stage_run(0) == 0
        assert game.fights == ['slot 1', (12, 30, 6)] and game.stamina == 120
        assert game.config.DungeonRunsToday.Value == 6

    def test_waits_for_stamina(self, game):
        game.cleared, game.stamina = 12, 75
        assert game.event_stage_run(reserve=40) == 30
        assert game.fights == ['slot 1', (12, 30, 1)] and game.stamina == 45
        assert game.records['10001']['bonus'] == 5
        # The next visit is for one claim, not for a chest of three
        game.dungeon_event_cost = 30
        assert game.dungeon_batch_cost(30) == 30

    def test_potions_go_on(self, game):
        game.cleared, game.stamina, game.potions = 12, 0, 2
        assert game.event_stage_run(0) == 30
        assert game.potions == 0 and [f[2] for f in game.fights[1:]] == [2, 2]

    def test_lost_stage(self, game):
        game.cleared, game.lose = 7, (8,)
        assert game.event_stage_run(0) == 0
        # Once, then the best one the team wins
        assert game.fights == ['slot 1', (8, 'lost'), (7, 30, 6)]

    def test_no_tab(self, game):
        game.has_tab = False
        assert game.event_stage_run(0) == 0 and game.visits == 1
        assert game.event_stage_run(0, every=True) == 0 and game.visits == 1

    def test_every_stamina(self, game):
        game.cleared, game.bonus = 12, 0
        game.records['10001'] = {'day': mod.server_day(), 'bonus': 0, 'tab': True}
        assert game.event_stage_run(0) == 0 and not game.fights
        assert game.event_stage_run(0, every=True) == 30
        assert game.fights == ['slot 1', (12, 30, 10)]

    def test_setting_and_end(self, game, monkeypatch):
        game.config.Dungeon.EventStage = 'skip'
        assert game.event_stage_open() is None
        game.config.Dungeon.EventStage = 'bonus'
        assert game.event_stage_open() == EVENT
        monkeypatch.setattr(mod, 'event_window', lambda config, event: (None, datetime(2026, 1, 1, tzinfo=SERVER_TZ)))
        assert game.event_stage_open() is None

    def test_max_runs(self, game):
        game.cleared, game.config.Dungeon.MaxRuns = 12, 2
        assert game.event_stage_run(0) == 0
        assert game.fights == ['slot 1', (12, 30, 2)]
