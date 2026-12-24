"""
The pages of the training sims, JP frames of 2026-12-22. Every page is told by an icon that both clients share.
"""
import collections
import os

import pytest
from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image
from alasio.testing.screenshot_device import ScreenshotDevice

from assets.base.popup.asset import POPUP_CANCEL, POPUP_CONFIRM
from assets.event.sim.asset import (
    SIM_ENDLESS_APPLY, SIM_ENDLESS_GO, SIM_ENDLESS_RESULT, SIM_HUB_RUNNING, SIM_SOUL_SKIP,
    SIM_TRIAL_TEAM)
from module.base.button import ClickButton
from module.base.lang import set_game_lang
from module.config.config import Config
from module.device.device import Device
from module.exception import GameTooManyClickError
from module.ocr.ocr import BoxedResult
from tasks.base.page import page_event_sim
from tasks.event import page as event_page
from tasks.event.keywords import GameEvent
from tasks.event.sim.digits import SIM_DIGITS
from tasks.event.sim.endless import OCR_SIM_ENDLESS_CARD, OCR_SIM_ENDLESS_SCORE, OCR_SIM_ENDLESS_USED
from tasks.event.sim.growth import find_level_tag, find_level_up
from tasks.event.sim.page import OCR_SIM_ATTRS, OCR_SIM_END_SCORE, OCR_SIM_GAINS, SIM_TRAIN_MOOD_AREA
from tasks.event.sim.reward import (
    OCR_SIM_QUEST, OCR_SIM_QUEST_STATE, OCR_SIM_REWARD_STATE, SIM_QUEST_TABS, parse_quests)
from tasks.event.sim.sim import OCR_SIM_TITLE, EventSim
from tests.jp_util import jp

pytestmark = pytest.mark.usefixtures(jp.__name__)


def load_image(name):
    return image_load(os.path.join(os.path.dirname(__file__), f'../../collection/event/sim/jp_sim_{name}.webp'))


def frame(name):
    return image(f'event/sim/jp_sim_{name}.webp')


class GrowthDevice(ScreenshotDevice):
    """The page of the supporters with the click record of a real device. A tap on a portrait opens its card"""
    click_record_add = Device.click_record_add
    click_record_check = Device.click_record_check
    click_record_clear = Device.click_record_clear
    click_record_remove = Device.click_record_remove

    def __init__(self, taps, card):
        self.pages = load_image('memory_60002'), load_image(card)
        self.click_record = collections.deque(maxlen=30)
        self.taps, self.opened, self.beside, self.open, self.time = taps, 0, 0, False, 1000.
        super().__init__(self.pages[0])

    def now(self):
        return self.time

    def screenshot(self):
        self.time += 0.5
        self.set_image(self.pages[self.open])
        return self.image

    def click(self, button, control_check=True):
        self.click_record_add(button)
        self.click_record_check()
        if str(button) == 'SIM_GROWTH_PORTRAIT':
            self.open, self.beside = True, 0
            self.opened += 1
        else:
            self.beside += 1
            self.open = self.beside != self.taps


class TestHub:
    @frame('hub_60001')
    def test_60001(self, main: EventSim):
        main.sim_load(60001)
        assert main.sim_page() == 'hub' and main.appear(SIM_HUB_RUNNING)
        assert main.ui_get_current_page() == page_event_sim
        assert main.sim_read_endings() == 2

    @frame('hub_60002')
    def test_60002(self, main: EventSim):
        main.sim_load(60002)
        assert main.sim_page() == 'hub' and main.appear(SIM_HUB_RUNNING)
        assert main.ui_get_current_page() == page_event_sim
        assert main.sim_read_endings() == 1


class TestEnter:
    @frame('tabs')
    def test_tabs(self, main: EventSim):
        # The name of the second one is as long as a banner, only its beginning tells that it is not selected
        assert main.event_tab_find(GameEvent.find(60001))[1]
        assert not main.event_tab_find(GameEvent.find(60002))[1]

    @image('event/sim/sim_tabs.webp')
    def test_tabs_cn(self, main: EventSim):
        set_game_lang('cn')
        assert not main.event_tab_find(GameEvent.find(60001))[1]
        assert main.event_tab_find(GameEvent.find(60002))[1]

    @pytest.mark.parametrize('box, selected', [((75, 198, 283, 230), False), ((60, 357, 189, 381), False),
                                               ((132, 456, 299, 486), True), ((135, 374, 247, 405), True)])
    @frame('tabs')
    def test_tab_edge(self, main: EventSim, monkeypatch, box, selected):
        rows = [BoxedResult(box, '刃鳴散る!狩猟の祭典', 1.)]
        monkeypatch.setattr(event_page.OCR_EVENT_TABS, 'detect_and_ocr', lambda image: rows)
        assert main.event_tab_find(GameEvent.find(60002))[1] is selected

    @pytest.mark.parametrize('ident', [60001, 60002])
    def test_title(self, ident):
        title = OCR_SIM_TITLE.ocr_single_line(load_image(f'hub_{ident}'))
        assert GameEvent.find_ocr(title) == GameEvent.find(ident)

    @frame('trial_team_60001')
    def test_team_on_bright_ground(self, main: EventSim):
        assert not main.appear(SIM_TRIAL_TEAM)
        assert main.sim_page() == 'trial_team'


class TestGrowth:
    @frame('growth_60001')
    def test_names(self, main: EventSim):
        main.sim_load(60001)
        names = {main.sim.assists[i]['name']['cn']: button for i, button in main.sim_growth_names().items()}
        # LV.4 is the highest
        assert {name for name, button in names.items() if button is None} == {'西芙莉雅', '枫糖', '寒悠悠'}
        # Read as コムキ
        assert names['小麦穗'] is not None and find_level_tag(main.device.image)
        assert find_level_up(main.device.image)

    def test_card_of_the_highest_level(self):
        image = load_image('growth_top_60001')
        assert find_level_tag(image) and find_level_up(image) is None

    @pytest.mark.parametrize('name', ['memory_60002', 'hub_60001', 'run_60001'])
    def test_no_card(self, name):
        assert not find_level_tag(load_image(name)) and find_level_up(load_image(name)) is None

    @pytest.mark.parametrize('taps', [1, 2, 0])
    @pytest.mark.parametrize('card', ['growth_60001', 'growth_top_60001'])
    def test_click_record(self, monkeypatch, card, taps):
        """
        Twenty supporters that can not be paid, or are at the highest level. A card closes at that many taps beside it,
        0 for never
        """
        device = GrowthDevice(taps, card)
        monkeypatch.setattr('alasio.base.timer.time.perf_counter', device.now)
        main = EventSim(Config('template', task='EventSim'), device=device)
        monkeypatch.setattr(main, 'sim_growth_money', lambda: 0)
        portrait = ClickButton((740, 346, 770, 370), name='SIM_GROWTH_PORTRAIT')
        if taps:
            for _ in range(20):
                assert main.sim_level_up(portrait) == 0 and not device.open
            assert device.opened == 20 and not device.click_record
        else:
            with pytest.raises(GameTooManyClickError):
                main.sim_level_up(portrait)


class TestRun:
    @frame('run_60001')
    def test_run_60001(self, main: EventSim):
        main.sim_load(60001)
        assert main.sim_page() == 'run'
        # Values nobody has seen before are read twice
        assert not main.sim_update_state() and main.sim_update_state()
        state = main.state
        assert (state.day, state.actions, state.stamina, state.mood) == (0, 3, 100, 2)
        assert state.attrs == {101: 60, 102: 60, 103: 80, 104: 60}
        # The attribute with the points of the start is what the run is for
        assert state.end == 103

    @frame('run_60002')
    def test_run_60002(self, main: EventSim):
        main.sim_load(60002)
        assert main.sim_page() == 'run'
        # Values nobody has seen before are read twice
        assert not main.sim_update_state() and main.sim_update_state()
        state = main.state
        assert (state.day, state.actions, state.stamina, state.mood) == (0, 3, 130, 2)
        assert state.attrs == {201: 80, 202: 100, 203: 80, 204: 80}
        assert (state.money, state.debt, state.end) == (10000, 20000, 202)

    @frame('train_60001')
    def test_train_60001(self, main: EventSim):
        main.sim_load(60001)
        assert main.sim_page() == 'train'
        training = main.sim_read_training()
        assert training.index == 2
        assert training.gains == {101: 3, 102: 0, 103: 15, 104: 3} and training.fail == 0
        assert main.sim_read_gauges() == {101: 60, 102: 60, 103: 80, 104: 60}
        assert main.sim_read_mood(SIM_TRAIN_MOOD_AREA) == 2

    @frame('train_60002')
    def test_train_60002(self, main: EventSim):
        main.sim_load(60002)
        assert main.sim_page() == 'train'
        training = main.sim_read_training()
        assert training.index == 0
        assert training.gains == {201: 45, 202: 5, 203: 5, 204: 5} and training.fail == 0.24
        assert main.sim_read_gauges() == {201: 787, 202: 475, 203: 440, 204: 572}
        assert main.sim_read_mood(SIM_TRAIN_MOOD_AREA) == 3 and main.sim_read_money() == 17247

    @frame('outing_60002')
    def test_outing(self, main: EventSim):
        main.sim_load(60002)
        assert main.sim_page() == 'outing'
        assert len(main.sim_read_pins()) == 5

    @frame('trial_60002')
    def test_trial_skip(self, main: EventSim):
        main.sim_load(60002)
        assert main.sim_page() == 'trial' and main.sim_trial_can_skip()

    @frame('trial_last_60002')
    def test_trial_new(self, main: EventSim):
        main.sim_load(60002)
        assert main.sim_page() == 'trial' and not main.sim_trial_can_skip()

    @frame('trial_team_60002')
    def test_trial_team(self, main: EventSim):
        assert main.sim_page() == 'trial_team'

    @frame('result_60002')
    def test_result(self, main: EventSim):
        assert main.sim_page() == 'result'

    @frame('end_60001')
    def test_end_60001(self, main: EventSim):
        main.sim_load(60001)
        assert main.sim_page() == 'end'
        text = main.sim_layout(OCR_SIM_END_SCORE).ocr_single_line(main.device.image)
        assert ''.join(c for c in text if c.isdigit()) == '16585'

    @frame('end_60002')
    def test_end(self, main: EventSim):
        main.sim_load(60002)
        assert main.sim_page() == 'end'
        assert main.sim_layout(OCR_SIM_END_SCORE).ocr_single_line(main.device.image).strip() == '9818'

    @frame('leave')
    def test_leave(self, main: EventSim):
        assert main.appear(POPUP_CONFIRM)
        main.sim_load(60002)
        assert main.sim_is_leave(main.sim_question())

    @frame('giveup')
    def test_give_up(self, main: EventSim):
        # Throws the run away, never confirmed
        assert main.appear(POPUP_CONFIRM)
        main.sim_load(60002)
        assert not main.sim_is_leave(main.sim_question())

    @pytest.mark.parametrize('leaving, text, button', [
        (True, '本日的行动力尚未用尽，退出后将无法继续游历，是否继续？', POPUP_CONFIRM),
        (True, '本日の行動力がまだ残っています。退出すると遊歴を続けられなくなりますが、よろしいですか？',
         POPUP_CONFIRM),
        (False, '本日的行动力尚未用尽，退出后将无法继续游历，是否继续？', POPUP_CANCEL),
        (True, '是否消耗秘虹晶增加一次行动？', POPUP_CANCEL),
        (True, '是否消耗秘虹晶恢复行动力？', POPUP_CANCEL),
        (True, '是否放弃当前修习进度，重新开始「花会缘结之约」？', POPUP_CANCEL),
        (True, '', POPUP_CANCEL),
        # As read on JP 12-23, the circle to tick is a C
        (False, 'このストーリーは閲覧済みです。スキップしますか?Cチェックを入れると、今回のログイン中、'
                'ステージ内の既読の物語が自動的にスキップされます。', POPUP_CONFIRM),
        (False, 'このストーリーは閲覧済みです。スキップしますか?', POPUP_CONFIRM),
        (False, '您已观看过该段剧情，是否直接跳过？', POPUP_CONFIRM),
        (False, '您已观看过该段剧情，是否直接跳过？消耗10秘虹晶', POPUP_CANCEL),
        (False, '您已观看过该段剧情，是否直接跳过？剧情奖励将消耗体力', POPUP_CANCEL),
        (False, '您已观看过该段剧情，是否直接跳过？是否放弃当前进度', POPUP_CANCEL),
        (False, 'ストーリーを開始しますか?', POPUP_CANCEL),
    ])
    @frame('giveup')
    def test_question(self, main: EventSim, monkeypatch, leaving, text, button):
        clicks = []
        monkeypatch.setattr(main.device, 'click', lambda b, **_: clicks.append(b.name))
        monkeypatch.setattr(main, 'dialog_text', lambda: text)
        main.sim_load(60002)
        main.sim_leaving = leaving
        assert main.handle_sim_popup()
        assert clicks == [button.name]

    @frame('giveup')
    def test_question_read(self, main: EventSim, monkeypatch):
        clicks = []
        monkeypatch.setattr(main.device, 'click', lambda b, **_: clicks.append(b.name))
        main.sim_load(60002)
        main.sim_leaving = True
        assert main.handle_sim_popup()
        assert clicks == [POPUP_CANCEL.name]

    @frame('run_60002')
    def test_day_ends_turn(self, main: EventSim, monkeypatch):
        main.sim_load(60002)
        asked = []
        monkeypatch.setattr(main.config, 'task_switched', lambda: asked.append(1) or True)
        assert main.sim_day_ends_turn() and not main.sim_day_ends_turn() and len(asked) == 1
        main.sim_reset_day()
        assert main.sim_day_ends_turn()

    @pytest.mark.parametrize('ident, gains', [
        (60001, ['+3', '', '+15', '+3']),
        (60002, ['+45', '+5', '+5', '+5']),
    ])
    def test_digits(self, ident, gains):
        main = object.__new__(EventSim)
        main.sim_load(ident)
        frame = load_image(f'train_{ident}')
        assert [SIM_DIGITS.read(frame, ocr.area, light=False, height=(10, 18)).strip('| ')
                for ocr in main.sim_layout(OCR_SIM_GAINS)] == gains
        frame = load_image(f'run_{ident}')
        row = '60 60 80 60' if ident == 60001 else '80 100 80 80'
        assert SIM_DIGITS.read(frame, OCR_SIM_ATTRS.area).strip('| ') == row

    @frame('options_60001')
    def test_options_60001(self, main: EventSim):
        main.sim_load(60001)
        assert main.sim_page() == 'text' and main.sim_options_ready()
        assert [o.number for o in main.sim_read_options()] == [1, 2, 3]

    @frame('options_60002')
    def test_options_60002(self, main: EventSim):
        main.sim_load(60002)
        assert main.sim_options_ready()
        assert [o.number for o in main.sim_read_options()] == [1, 2, 3]

    @frame('outing_60002')
    def test_no_options(self, main: EventSim):
        main.sim_load(60002)
        assert not main.sim_options_ready()

    @frame('guild_done_60002')
    def test_hunts_done(self, main: EventSim):
        main.sim_load(60002)
        assert main.sim_page() == 'guild'
        assert main.sim_hunts_over() == {3, 4, 5}

    @frame('guild_buy_60002')
    def test_voucher(self, main: EventSim):
        # 狩猟パス・4
        main.sim_load(60002)
        assert main.sim_page() == 'guild' and main.sim_hunt_shown() == 4

    def test_odd_values(self):
        main = object.__new__(EventSim)
        main.sim_load(60002)
        # 241 and 121 while they count up, JP 2026-12-23
        odd = {201: 1, 202: 231, 203: 212121, 204: 154}
        assert main.sim_attrs_odd(odd) and main.sim_attrs_odd(odd)
        attrs = {201: 241, 202: 231, 203: 121, 204: 154}
        assert main.sim_attrs_odd({**attrs, 201: 235}) and main.sim_attrs_odd(attrs)
        assert not main.sim_attrs_odd(attrs)


class TestStart:
    @frame('memory_60002')
    def test_memories(self, main: EventSim):
        main.sim_load(60002)
        assert main.sim_memories_shown() == {201}

    @frame('direction_60001')
    def test_direction_60001(self, main: EventSim):
        assert main.sim_direction_open()[0] == 2
        full, button = main.sim_team_row(2)
        assert not full and abs(button.area[1] - 172) < 5

    @frame('direction_60002')
    def test_direction_60002(self, main: EventSim):
        assert main.sim_direction_open()[0] == 1
        full, button = main.sim_team_row(1)
        assert not full and abs(button.area[1] - 172) < 5

    @frame('direction_hard_60002')
    def test_direction_hard(self, main: EventSim):
        main.sim_load(60002)
        assert main.sim_direction_open()[0] == 2
        full, button = main.sim_team_row(2)
        assert not full and abs(button.area[1] - 134) < 5

    @frame('team_60001')
    def test_team(self, main: EventSim):
        main.sim_load(60001)
        assert main.sim_page() == 'team'
        main.sim_helpers_seen = {}
        # The others are in the team or fixed
        (helper, button), = main.sim_helpers()
        assert abs(button.area[1] - 514) < 6
        # It raises 洞察 at each training
        attrs = main.sim.attr_names
        assert helper.raises(attrs[104]) and not helper.raises(attrs[103])
        # The second time it is told by its picture
        assert main.sim_helpers()[0][0] is helper

    @frame('team1_60002')
    def test_team_views(self, main: EventSim):
        main.sim_load(60002)
        main.sim_helpers_seen = {}
        found = [[helper for helper, _ in main.sim_helpers()]]
        main.device.image = load_image('team2_60002')
        found.append([helper for helper, _ in main.sim_helpers()])
        # In the second view the picture of the first one is out of sight
        assert len(found[0]) == 2 and found[1] == [found[0][1]]
        assert [helper.raises(main.sim.attr_names[203]) for helper in found[0]] == [True, False]


class TestReward:
    @frame('rewards_60002')
    def test_rewards(self, main: EventSim):
        texts = [r.ocr_text for r in OCR_SIM_REWARD_STATE.detect_and_ocr(main.device.image)]
        assert texts.count('受け取る') == 1 and texts.count('進行中') == 3

    @frame('soul')
    def test_soul(self, main: EventSim):
        assert main.appear(SIM_SOUL_SKIP)

    @frame('quests1_60002')
    def test_first_tab(self, main: EventSim):
        rows = parse_quests(OCR_SIM_QUEST.detect_and_ocr(main.device.image),
                            OCR_SIM_QUEST_STATE.detect_and_ocr(main.device.image))
        assert [(row.have, row.need, row.is_endless) for row in rows] == [
            (25, 100, False), (11, 20, False), (30, 120, False)]
        assert main.sim_tab_selected(SIM_QUEST_TABS[0]) and not main.sim_tab_selected(SIM_QUEST_TABS[1])

    @frame('quests_60002')
    def test_second_tab(self, main: EventSim):
        rows = parse_quests(OCR_SIM_QUEST.detect_and_ocr(main.device.image),
                            OCR_SIM_QUEST_STATE.detect_and_ocr(main.device.image))
        assert [(row.have, row.need, row.is_endless) for row in rows] == [
            (0, 20000, True), (9818, 10000, False), (9818, 12000, False), (9818, 15000, False)]
        assert main.sim_tab_selected(SIM_QUEST_TABS[1]) and not main.sim_tab_selected(SIM_QUEST_TABS[0])

    @frame('endless_60002')
    def test_endless(self, main: EventSim):
        main.sim_load(60002)
        assert main.appear(SIM_ENDLESS_RESULT) and main.sim_page() == ''

    @frame('endless_main_60002')
    def test_endless_main(self, main: EventSim):
        main.sim_load(60002)
        assert main.sim_page() == '' and main.appear(SIM_ENDLESS_GO) and not main.appear(SIM_ENDLESS_APPLY)
        assert main.sim_endless_number(OCR_SIM_ENDLESS_USED) == 9818

    @frame('endless_cards_60001')
    def test_endless_cards(self, main: EventSim):
        main.sim_load(60001)
        assert main.sim_page() == '' and main.appear(SIM_ENDLESS_APPLY) and not main.appear(SIM_ENDLESS_GO)
        assert main.sim_endless_number(OCR_SIM_ENDLESS_CARD[60001]) == 8756

    @frame('endless_cards_60002')
    def test_endless_cards_60002(self, main: EventSim):
        main.sim_load(60002)
        assert main.sim_page() == '' and main.appear(SIM_ENDLESS_APPLY) and not main.appear(SIM_ENDLESS_GO)
        assert main.sim_endless_number(OCR_SIM_ENDLESS_CARD[60002]) == 9818

    @frame('endless_60001')
    def test_endless_60001(self, main: EventSim):
        assert main.appear(SIM_ENDLESS_RESULT)
        assert main.sim_endless_number(OCR_SIM_ENDLESS_SCORE) == 12864


class TestEnding:
    @frame('ending_60001')
    def test_ending_60001(self, main: EventSim):
        main.sim_load(60001)
        assert main.sim_page() == 'ending' and main.sim_ending_chosen() == 2

    @frame('ending_60002')
    def test_ending(self, main: EventSim):
        main.sim_load(60002)
        assert main.sim_page() == 'ending' and main.sim_ending_chosen() == 1
