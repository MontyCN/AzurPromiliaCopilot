"""
A number that is not readable does not stop a run. On CN the 1 of 剩余 1 DAYS was a C for OCR, look after look: the game
was restarted and stood on the same page again (2026-12-24).
"""
import os
from types import SimpleNamespace

import numpy as np
import pytest
from alasio.base.image.imfile import image_load
from alasio.base.timer import Timer
from alasio.testing.screenshot import image
from alasio.testing.screenshot_device import ScreenshotDevice

from assets.event.sim.asset import SIM_TEXT_NEXT
from module.config.config import Config
from module.exception import GameStuckError, GameTooManyClickError, GuideWaitsError
from tasks.event.sim import data, page, run, sim
from tasks.event.sim.data import SimData
from tasks.event.sim.page import SIM_OPTIONS_AREA
from tasks.event.sim.shop import picture_same
from tasks.event.sim.sim import EventSim

CROP = 80, 110


def load_image(name):
    return image_load(os.path.join(os.path.dirname(__file__), f'../../collection/event/sim/{name}.webp'))


def clicks_of(main, monkeypatch):
    out = []
    monkeypatch.setattr(main.device, 'click', lambda button, *_, **__: out.append(button.name))
    monkeypatch.setattr(main.device, 'click_record_clear', lambda: None, raising=False)
    monkeypatch.setattr(main.device, 'stuck_record_clear', lambda: None, raising=False)
    return out


class TestDays:
    @pytest.mark.parametrize('row, ident', [(0, 60001), (1, 60002), (2, 60002)])
    @pytest.mark.parametrize('left', [1, 2, 3, 4, 5])
    def test_all(self, row, ident, left):
        """The digits of both events, 刃鸣 on JP and on CN"""
        frame = np.zeros((720, 1280, 3), np.uint8)
        height, width = CROP
        frame[20:20 + height, 930:930 + width] = load_image('sim_days')[
            row * height:(row + 1) * height, (left - 1) * width:left * width]
        main = EventSim(Config('template', task='EventSim'), device=ScreenshotDevice(frame))
        main.sim_load(ident)
        assert main.sim_read_days() == left

    @image('event/sim/sim_run_60001.webp')
    def test_stop(self, main: EventSim):
        """The page of the stop. 境界 is under the mask, the day before tells the phase"""
        main.sim_load(60001)
        main.state.end, main.sim_day_next = 105, 2
        assert main.sim_read_days() == 1
        assert not main.sim_update_state() and main.sim_update_state()
        state = main.state
        assert (state.day, state.actions, state.stamina, state.mood) == (2, 3, 100, 3)
        assert state.attrs == {101: 258, 102: 89, 103: 113, 104: 93}
        assert main.sim_day_next == 3

    @pytest.mark.parametrize('frame, before', [
        ('sim_hub_day_60002', 2), ('jp_sim_hub_60001', 0), ('sim_run_60001', None)])
    def test_day_of_the_event_page(self, frame, before):
        main = EventSim(Config('template', task='EventSim'), device=ScreenshotDevice(load_image(frame)))
        main.sim_load(60002)
        assert main.sim_read_hub_day() == before

    @image('event/sim/sim_run_60001.webp')
    @pytest.mark.parametrize('rows, before', [
        (['旅立ち', '5日目'], 4), (['旅立ち', '12日目'], 11), (['4日目', '0'], 3), (['1日日', '0'], 0),
        (['第2天', '園'], 1),
        (['旅立ち'], None), (['0'], None), (['25日目'], None), ([], None)])
    def test_words_of_the_event_page(self, main: EventSim, monkeypatch, rows, before):
        monkeypatch.setattr(sim.OCR_SIM_HUB_DAY, 'detect_and_ocr', lambda *_: [
            SimpleNamespace(ocr_text=row) for row in rows])
        main.sim_load(60002)
        assert main.sim_read_hub_day() == before

    @image('event/sim/sim_run_60001.webp')
    @pytest.mark.parametrize('rank, left, known, day', [
        # What the page says goes first
        (1, 3, None, 0), (1, 1, 0, 2), (3, 4, 9, 3),
        # The trials of 刃鸣 for 境界 4 are in two phases
        (4, 5, None, 7), (4, 4, 3, 3), (4, 4, 8, 8), (4, 1, 6, 6), (4, 1, 11, 11),
        # 境界 not readable
        (None, 1, 2, 2), (None, 1, 6, 6),
    ])
    def test_find(self, main: EventSim, rank, left, known, day):
        main.sim_load(60002)
        main.sim_day_next = known
        if known not in (None, day):
            # Against what is known it has to be read twice
            assert main.sim_find_day(rank, left) is None
        assert main.sim_find_day(rank, left) == day

    @image('event/sim/sim_run_60001.webp')
    def test_read_wrong_once(self, main: EventSim):
        main.sim_load(60002)
        main.sim_day_next = 11
        assert main.sim_find_day(3, 1) is None
        assert main.sim_find_day(6, 1) == 11

    @image('event/sim/sim_run_60001.webp')
    @pytest.mark.parametrize('text, rank', [
        ('·下次出征推荐:猎人等级5', 5), ('下次考核推荐:修行境界1', 1), ('次の試験の推奨:修行境界3', 3),
        ('・次の出征の推奨:ハンターレペル6', 6), ('次の出征の推奨：ハンターレベル5。', 5),
        # A supporter talks over it
        ('にた多近つわ83', None), ('「仙狐さまの修行する姿、とても', None), ('', None)])
    def test_rank(self, main: EventSim, monkeypatch, text, rank):
        monkeypatch.setattr(page.OCR_SIM_TRIAL_RANK, 'ocr_single_line', lambda *_: text)
        main.sim_load(60002)
        assert main.sim_read_trial_rank() == rank

    @image('event/sim/sim_run_60001.webp')
    @pytest.mark.parametrize('rank, left, known, day', [
        # The day before tells it
        (1, None, 2, 2), (None, None, 6, 6), (4, None, 8, 8),
        # Another phase: its nearest day
        (3, None, 2, 3), (4, 4, 5, 3),
        # Nothing before it: the first that fits
        (3, None, None, 3), (4, 4, None, 3), (None, 2, None, 1), (None, None, None, 0), (9, 5, 7, 7),
    ])
    def test_not_readable(self, main: EventSim, rank, left, known, day):
        main.sim_load(60002)
        main.sim_day_next = known
        # Looked at again first
        assert main.sim_find_day(rank, left) is None
        main.sim_late = Timer(0)
        assert main.sim_find_day(rank, left) == day


class TestLate:
    @image('event/sim/sim_run_60001.webp')
    @pytest.mark.parametrize('name', ['attrs', 'stamina', 'actions', 'days'])
    def test_run(self, main: EventSim, monkeypatch, name):
        main.sim_load(60001)
        attrs = {101: 240, 102: 85, 103: 110, 104: 90}
        main.state.attrs, main.state.stamina, main.sim_day_next = dict(attrs), 70, 2
        monkeypatch.setattr(main, f'sim_read_{name}', lambda: None)
        assert not any(main.sim_update_state() for _ in range(3))
        main.sim_late = Timer(0)
        assert main.sim_update_state()
        state = main.state
        assert (state.day, state.actions, state.stamina) == (2, 3, 70 if name == 'stamina' else 100)
        assert state.attrs == (attrs if name == 'attrs' else {101: 258, 102: 89, 103: 113, 104: 93})

    @image('event/sim/sim_run_60001.webp')
    def test_second_action(self, main: EventSim, monkeypatch):
        """The actions count down by themselves, attributes that never stand still count as not readable"""
        main.sim_load(60001)
        main.sim_day_read, main.sim_actions, main.sim_late = True, 1, Timer(0)
        monkeypatch.setattr(main, 'sim_read_actions', lambda: None)
        values = iter(range(100, 200))
        monkeypatch.setattr(main, 'sim_read_attrs', lambda: dict.fromkeys(main.sim.attrs, next(values)))
        assert main.sim_update_state()
        assert main.state.actions == 1 and main.state.attrs == {} and main.state.end == 0

    @image('event/sim/jp_sim_train_60001.webp')
    def test_attributes_of_a_strange_run(self, main: EventSim, monkeypatch):
        """Neither page shows them, and nobody noted the ending"""
        main.sim_load(60001)
        monkeypatch.setattr(main, 'sim_read_gauges', lambda: None)
        main.sim_gauge_timer = Timer(0)
        main.sim_gauge_timer.start()
        assert main.sim_update_gauges()
        assert set(main.state.attrs.values()) == {run.SIM_ATTR_GUESS} and main.state.end == 101

    @image('event/sim/sim_train_60002.webp')
    def test_level(self, main: EventSim, monkeypatch):
        main.sim_load(60002)
        monkeypatch.setattr(main, 'sim_read_level', lambda *_: None)
        index = main.sim_training_chosen()
        assert main.sim_read_training() is None
        assert main.sim_read_training(late=True).level == 1
        main.sim_levels[index] = 3
        training = main.sim_read_training(late=True)
        assert training.level == 3 and training.fail == 0 and any(training.gains.values())

    @image('event/sim/sim_train_60002.webp')
    def test_numbers_that_move(self, main: EventSim, monkeypatch):
        main.sim_load(60002)
        clicks = clicks_of(main, monkeypatch)
        moving = iter(range(1, 100))
        monkeypatch.setattr(main, 'sim_read_training', lambda late=False: SimpleNamespace(
            gains={201: next(moving)}, level=2))
        for _ in range(4):
            main.sim_on_train()
        assert not main.sim_views and not clicks
        main.sim_late = Timer(0).start()
        main.sim_view_timer = Timer(0)
        main.sim_on_train()
        # On to the next one
        assert list(main.sim_views) == [main.sim_chosen] and main.sim_levels == {main.sim_chosen: 2}
        assert clicks and clicks[0].startswith('SIM_TRAINING_') and clicks[0] != 'SIM_TRAINING_GO'

    @image('event/sim/sim_train_60002.webp')
    def test_no_training_stands_out(self, main: EventSim, monkeypatch):
        """Never a tap on a training: the one that is chosen would be done"""
        main.sim_load(60002)
        clicks = clicks_of(main, monkeypatch)
        monkeypatch.setattr(main, 'sim_training_chosen', lambda: None)
        main.sim_late = Timer(0).start()
        for _ in range(3):
            main.sim_on_train()
        assert not clicks
        main.sim_moving = Timer(0)
        main.sim_on_train()
        assert clicks == ['MENU_CLOSE']

    @image('event/sim/sim_outing_60002.webp')
    def test_points(self, main: EventSim, monkeypatch):
        main.sim_load(60002)
        clicks_of(main, monkeypatch)
        assert main.sim_points == 3
        monkeypatch.setattr(main, 'sim_read_points', lambda: None)
        main.sim_points = 1
        main.sim_on_outing()
        assert not main.sim_pins_read
        main.sim_late = Timer(0)
        main.sim_on_outing()
        assert main.sim_pins_read and main.state.outing and main.sim_points == 1

    @image('event/sim/sim_outing_60002.webp')
    def test_card(self, main: EventSim, monkeypatch):
        """The card of the event that was chosen does not show its name again"""
        main.sim_load(60002)
        clicks = clicks_of(main, monkeypatch)
        event = next(iter(main.sim.events))
        pin = SimpleNamespace(event=event)
        main.sim_pin = main.sim_goal_pin = pin
        main.sim_pins = [pin]
        monkeypatch.setattr(main, 'sim_read_event', lambda: None)
        main.sim_on_card()
        assert not clicks
        main.sim_late = Timer(0)
        main.sim_on_card()
        assert clicks == ['SIM_CARD_START']
        assert main.sim_event == event and main.sim_pins == [] and main.sim_points == 2

    @image('event/sim/jp_sim_options_60002.webp')
    def test_options(self, main: EventSim, monkeypatch):
        main.sim_load(60002)
        option, = main.sim_last_option()
        last = main.sim_read_options()[-1]
        left, _, right, _ = SIM_OPTIONS_AREA
        assert abs(option.y - last.y) <= 12 and left < option.button.area[0] < option.button.area[2] < right
        clicks = clicks_of(main, monkeypatch)
        monkeypatch.setattr(main, 'sim_read_options', lambda: [])
        monkeypatch.setattr(main, 'sim_options_ready', lambda: True)
        main.sim_options_seen = True
        main.sim_on_text()
        assert not clicks
        main.sim_late = Timer(0)
        main.sim_on_text()
        assert clicks == ['SIM_OPTION_0']
        # The next text begins anew
        assert not main.sim_late.started()
        # Nothing to tap either: the text goes on
        main.sim_late = Timer(0)
        monkeypatch.setattr(main, 'sim_last_option', lambda: [])
        main.sim_option_timer.clear()
        main.sim_on_text()
        assert clicks == ['SIM_OPTION_0', 'SIM_TEXT_NEXT']


    @image('event/sim/jp_sim_options_60002.webp')
    def test_options_without_their_lines(self, main: EventSim, monkeypatch):
        """The way out comes before the click limit, on a fast and on a slow device"""
        for look in (0.45, 1, 2):
            main.sim_load(60002)
            now, record = [1000.], []
            monkeypatch.setattr('alasio.base.timer.time.perf_counter', lambda: now[0])
            clicks_of(main, monkeypatch)
            monkeypatch.setattr(main.device, 'click', lambda button, *_, **__: record.append(button.name))
            monkeypatch.setattr(main.device, 'click_record_remove', lambda button: record.remove(button.name),
                                raising=False)
            monkeypatch.setattr(main, 'sim_read_options', lambda: [])
            monkeypatch.setattr(main, 'sim_options_ready', lambda: False)
            main.sim_text_timer.reset()
            while 'SIM_OPTION_0' not in record:
                now[0] += look
                main.sim_on_text()
                assert record.count('SIM_TEXT_NEXT') < 5 and now[0] < 1020
            main.interval_clear(SIM_TEXT_NEXT)

    @image('event/sim/sim_outing_60002.webp')
    def test_card_of_the_last_pin(self, main: EventSim, monkeypatch):
        """It is still up on the look after the tap on start"""
        main.sim_load(60002)
        clicks = clicks_of(main, monkeypatch)
        event = next(iter(main.sim.events))
        main.sim_pin = main.sim_goal_pin = SimpleNamespace(event=event)
        main.sim_pins = []
        monkeypatch.setattr(main, 'sim_read_event', lambda: event)
        main.sim_on_card()
        assert clicks == ['SIM_CARD_START']

    @pytest.mark.parametrize('ident', SimData.all_ids())
    def test_no_option_goes_beyond_the_run(self, ident):
        """
        Why the last option may be taken unread: whatever the options do, they do it to the run. Its coins are all that
        one of them can cost. New data with another kind of effect has to be looked at.
        """
        known = {
            data.STAMINA_ADD, data.STAMINA_CUT, data.ATTR_ADD, data.ATTR_CUT, data.MOOD_ADD, data.MOOD_CUT, data.STATUS,
            data.BOND, data.HERO, data.EVENT, data.MONEY_ADD, data.MONEY_CUT, data.GOODS, data.WANTED, data.MARK,
            data.ONE_OF}
        sim = SimData.load(ident)
        assert sim.options
        for row in sim.options.values():
            if row['name']['cn']:
                assert {sim.effects[i][0] for i in (*row['effects'], *row['fail'])} <= known, row['name']['cn']


class TestStop:
    """The second stop on the same page of the same day of a run, or the third one of a game day"""
    def prepare(self, main, monkeypatch, stops):
        """
        Args:
            main (EventSim):
            monkeypatch:
            stops (dict): Event id -> page, day of the run and error of its stop, None if it is played

        Returns:
            tuple[list, dict]: What was done, the records
        """
        done, records = [], {}
        clicks_of(main, monkeypatch)

        def play(limit, extra):
            stop = stops.get(main.sim.id)
            done.append(('play', main.sim.id))
            if stop is None:
                return True
            main.sim_at, main.sim_day_next, error = stop
            raise error

        monkeypatch.setattr(main, 'sim_events', lambda: [60001, 60002])
        monkeypatch.setattr(main, 'sim_open', lambda limit: True)
        monkeypatch.setattr(main, 'sim_play', play)
        monkeypatch.setattr(main, 'sim_leave', lambda: done.append('leave'))
        monkeypatch.setattr(main, 'ui_goto_main', lambda: done.append('main'))
        monkeypatch.setattr(sim, 'event_records', lambda config: records)
        monkeypatch.setattr(sim, 'event_record_set', lambda config, ident, **values: records.setdefault(
            str(ident), {}).update(values))
        monkeypatch.setattr(sim, 'save_frame', lambda *_, **__: 'log/event/x.png')
        monkeypatch.setattr('module.notify.send', lambda config, event, title, lines: done.append(event))
        monkeypatch.setattr(sim, 'turn_delay', lambda config, more: done.append(more))
        main.sim_lost = False
        return done, records

    @image('event/sim/sim_run_60001.webp')
    @pytest.mark.parametrize('error', [GameStuckError, GameTooManyClickError])
    def test_second(self, main: EventSim, monkeypatch, error):
        stops = {60001: ('run', 2, error('Wait too long'))}
        done, records = self.prepare(main, monkeypatch, stops)
        records['60001'] = {'sim': {'end': 105}}
        # The first one restarts the game
        with pytest.raises(error):
            main.run()
        assert done == [('play', 60001)] and 'left' not in records['60001']['sim']
        # The second one leaves the run, the other sim gets its turns and the task ends
        done.clear()
        main.run()
        assert done == [('play', 60001), 'need_you', 'leave', ('play', 60002), ('play', 60002), 'main', False]
        record = records['60001']['sim']
        assert record['left'] == sim.server_day() and record['left_at'] == 'run' and record['end'] == 105
        # Not again on this day, but on the next
        done.clear()
        main.run()
        assert ('play', 60001) not in done
        monkeypatch.setattr(sim, 'server_day', lambda: '2030-01-01')
        with pytest.raises(error):
            main.run()

    @image('event/sim/sim_run_60001.webp')
    @pytest.mark.parametrize('second', [('train', 2), ('text', 2), ('run', 5)])
    def test_third(self, main: EventSim, monkeypatch, second):
        """Another page, or the same one on another day of the run, is no repeat. The third stop is enough anyway"""
        stops = {}
        done, records = self.prepare(main, monkeypatch, stops)
        for name, day in (('run', 2), second):
            stops[60001] = name, day, GameStuckError('')
            with pytest.raises(GameStuckError):
                main.run()
            assert 'left' not in records['60001']['sim']
        stops[60001] = 'trial', 7, GameStuckError('')
        done.clear()
        main.run()
        assert done[:3] == [('play', 60001), 'need_you', 'leave'] and done[-2:] == ['main', False]
        assert records['60001']['sim']['left'] == sim.server_day()

    @image('event/sim/sim_run_60001.webp')
    def test_same_day_after_a_restart(self, main: EventSim, monkeypatch):
        """Before the run page is read the day is the next one, not the one of the page before"""
        _, records = self.prepare(main, monkeypatch, {})
        monkeypatch.setattr(main, 'sim_leave_out', lambda *_, **__: None)
        main.sim_load(60001)
        main.sim_at = 'outing'
        # Day 2 was read and is over; then a new start that knows day 3 from the page of the event
        main.state.day, main.sim_day_next = 1, 2
        assert not main.sim_stuck_again(GameStuckError(''))
        main.sim_load(60001)
        main.sim_at, main.sim_day_next = 'run', 2
        assert not main.sim_stuck_again(GameStuckError(''))
        # Read meanwhile
        main.state.day, main.sim_day_read, main.sim_day_next = 2, True, 3
        assert main.sim_stuck_again(GameStuckError(''))
        assert records['60001']['sim']['stuck'] == {sim.server_day(): [['outing', 2], ['run', 2], ['run', 2]]}

    @image('event/sim/sim_run_60001.webp')
    def test_no_way_out(self, main: EventSim, monkeypatch):
        """The X of the outing map ends the outing: one more restart, then the sim is left out"""
        done, _ = self.prepare(main, monkeypatch, {60001: ('outing', 2, GameStuckError(''))})
        for _ in range(2):
            with pytest.raises(GameStuckError):
                main.run()
        assert 'leave' not in done
        done.clear()
        main.run()
        assert ('play', 60001) not in done and done[-1] is False

    @image('event/sim/sim_run_60001.webp')
    def test_guide(self, main: EventSim, monkeypatch):
        """A guide for the player is no stop of this kind"""
        _, records = self.prepare(main, monkeypatch, {60001: ('run', 2, GuideWaitsError(''))})
        for _ in range(3):
            with pytest.raises(GuideWaitsError):
                main.run()
        assert records == {}


class TestNames:
    def test_one_character(self):
        """フルーツスリング・初級 and フルーツスリング・中級, 0.956 alike"""
        sheet = load_image('jp_sim_goods_names').astype(np.int16)
        one, two = sheet[:len(sheet) // 2], sheet[len(sheet) // 2:]
        assert not picture_same(one, two) and not picture_same(two, one)
        for name in (one, two):
            # Two pixels off after a drag, and dark under a guide
            assert picture_same(name, name) and picture_same(name, (name * 0.4).astype(np.int16))
            assert picture_same(name, np.roll(name, 2, axis=0))


@image('event/sim/sim_run_60001.webp')
def test_question_that_fades(main: EventSim, monkeypatch):
    """The question to skip a story was answered, its rest is no other question to cancel (CN 12-24)"""
    main.sim_load(60002)
    clicks = clicks_of(main, monkeypatch)
    monkeypatch.setattr(main, 'appear', lambda *_, **__: True)
    monkeypatch.setattr(main, 'sim_question', lambda: '旅途还将继续，是否确认跳过本段剧情？')
    monkeypatch.setattr(main, 'handle_popup_cancel', lambda: clicks.append('cancel'))
    main.sim_story_asked.reset()
    assert main.handle_sim_popup() and not clicks
    main.sim_story_asked = Timer(0)
    assert main.handle_sim_popup() and clicks == ['cancel']
