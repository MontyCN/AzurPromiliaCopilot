"""
What the training sims leave alone: questions, guides, unknown pages (review of 2026-12-23)
"""
import os
from types import SimpleNamespace

import numpy as np
import pytest
from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image
from alasio.testing.screenshot_device import ScreenshotDevice

from assets.base.popup.asset import POPUP_CANCEL
from module.base.button import ClickButton
from module.base.lang import set_game_lang
from module.config.config import Config
from module.exception import GameNotRunningError, GameStuckError, GuideWaitsError
from tasks.base.page import Page, page_event_sim
from tasks.event.keywords import GameEvent
from tasks.event.page import EVENT_TABS
from tasks.event.sim import endless, run, sim
from tasks.event.sim.data import SimData
from tasks.event.sim.fight import SIM_GONE_FRAMES, SimFight
from tasks.event.sim.page import SIM_FAILED_BACK
from tasks.event.sim.sim import SIM_EVENT_GO, EventSim, SimOtherPageError, SimQuestError
from tests.event.test_sim_page import load_image
from tests.jp_util import jp

pytestmark = pytest.mark.usefixtures(jp.__name__)

EARLY = ['前置任务未完成,是否要提前体验内容?', '推荐完成前置任务,获得完整体验', '完成任务「风暴阴霾之下」']


def watch(main, monkeypatch):
    """
    Returns:
        list[str]: Names of what is clicked from now on
    """
    out = []
    monkeypatch.setattr(main.device, 'click', lambda button, **_: out.append(button.name))
    monkeypatch.setattr(main.device, 'click_record_clear', lambda: None, raising=False)
    monkeypatch.setattr(main.device, 'click_record_remove', lambda button: None, raising=False)
    main.sim_load(60002)
    return out


class Clock:
    """Every look at a timer is a second later"""

    def __init__(self):
        self.now = 1000.

    def __call__(self):
        self.now += 0.05
        return self.now


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr('alasio.base.timer.time.perf_counter', Clock())


class TestEarly:
    def test_known(self):
        assert EventSim.sim_early_known(EARLY)

    @pytest.mark.parametrize('rows', [
        EARLY[:2], EARLY[1:], [*EARLY, '完成任务「另一个」'], [],
        [EARLY[0], EARLY[1], '完成任务需要消耗秘虹晶'],
        [EARLY[0], EARLY[1], '完成任务「风暴阴霾之下」花费体力'],
        ['前置任务未完成，花费体力提前体验', *EARLY[1:]],
        [EARLY[0], '推荐完成前置任务，获得完整体验 60', EARLY[2]],
        [EARLY[0], '推荐使用秘虹晶，获得完整体验', EARLY[2]],
    ])
    def test_new(self, rows):
        assert not EventSim.sim_early_known(rows)


class TestLeave:
    @pytest.mark.parametrize('ident, text', [
        (60001, '「花逢ひの縁契りて」から退出しますか?'), (60001, '「花逢ひの縁契りて」から退出しますか？'),
        (60001, '是否离开「花会缘结之约」'), (60001, '是否离开「花会缘结之约」?'),
        (60002, '「刃鳴散る!狩猟の祭典」から退出しますか?現在の進捗は自動保存されます。'),
        (60002, '「刃鳴散る!狩猟の祭典」から退出しますか?現在の進渉は自動保存されます。'),
        (60002, '是否离开「刃鸣！狩猎盛典！」？当前进度将自动保存'),
        (60002, '是否离开「刃鸣！狩猎盛典！」\n当前进度将自动保存。')])
    @image('event/sim/jp_sim_leave.webp')
    def test_leave(self, main: EventSim, ident, text):
        main.sim_load(ident)
        assert main.sim_is_leave(text)

    @pytest.mark.parametrize('text', [
        # Gives the run up
        '是否放弃当前修习进度，重新开始花会缘结之约？',
        '現在の修行の進捗を放棄し、「花逢ひの縁契りて」をやり直しますか？',
        '現在の修行進捗を破棄し、「花逢ひの縁契りて」を最初からやり直しますか？',
        # Another place, or something more than the question
        '「花逢ひの縁契りて」から退出しますか?修行の進捗は失われます。', '是否离开「刃鸣！狩猎盛典！」',
        '狩猟から退出しますか？',
        '「修行の進捗」を放棄し、「花逢ひの縁契りて」から退出しますか?', '是否离开「花会缘结之约」？将放弃「修习进度」',
        '是否放弃当前进度，不保存？', '退出将不会保存已做出的修改，是否继续？',
        '是否离开「花会缘结之约」？当前进度将不会自动保存',
        '「花逢ひの縁契りて」から退出しますか?現在の進捗は自動保存されません。',
        '是否离开「花会缘结之约」？当前进度将自动清空',
        '是否离开「花会缘结之约」？需要消耗秘虹晶', '「花逢ひの縁契りて」', '是否离开', ''])
    @image('event/sim/jp_sim_leave.webp')
    def test_other_question(self, main: EventSim, text):
        main.sim_load(60001)
        assert not main.sim_is_leave(text)


class TestQuest:
    """After 提前体验 the event asks to go to its opening quest (CN live 12-23, JP live 12-22)"""
    CN = '解锁活动「刃鸣!狩猎盛典!」需要完成任务「开幕,狩猎盛典!」,是否立即前往?'
    JP = ('イベント「刃鳴散る！狩猟の祭典」を解放するにはクエスト「開幕、狩猟の祭典！」を完了する必要があります。'
          '今すぐ向かいますか？')

    @pytest.mark.parametrize('text, quest', [
        (CN, '开幕,狩猎盛典!'),
        ('解锁活动「刃鸣！狩猎盛典！」需要完成任务「开幕，狩猎盛典！」，是否\n立即前往？', '开幕，狩猎盛典！'),
        (JP, '開幕、狩猟の祭典！'),
        ('解锁活动「花会缘结之约」需要完成任务「开幕，狩猎盛典！」，是否立即前往？', ''),
        ('解锁活动「刃鸣！狩猎盛典！」需要消耗100秘虹晶，是否立即前往？', ''),
        ('解锁活动「刃鸣！狩猎盛典！」需要完成任务「开幕，狩猎盛典！」，是否消耗秘虹晶立即前往？', ''),
        ('是否离开「刃鸣！狩猎盛典！」？当前进度将自动保存', ''), ('', '')])
    @image('event/sim/jp_sim_leave.webp')
    def test_text(self, main: EventSim, text, quest):
        main.sim_load(60002)
        assert main.sim_quest_needed(text) == quest

    @pytest.mark.parametrize('text, quest', [(CN, '开幕,狩猎盛典!'), ('是否立即前往？', '')])
    @image('event/sim/jp_sim_leave.webp')
    def test_enter(self, main: EventSim, monkeypatch, fast, text, quest):
        TestEnter.enter(main, monkeypatch, 60002)
        clicks = []
        monkeypatch.setattr(main, 'event_tab_enter', lambda event: True)
        monkeypatch.setattr(main, 'event_tab_find', lambda event: (None, True))
        monkeypatch.setattr(main, 'click_interval', lambda button, interval: clicks.append(str(button)))
        monkeypatch.setattr(main, 'sim_question', lambda: text)
        main.config.EventSim.OpeningQuest = False

        def cancel():
            clicks.append('cancel')
            main.device.set_image(load_image('tabs'))

        monkeypatch.setattr(main, 'handle_popup_cancel', cancel)
        if quest:
            with pytest.raises(SimQuestError, match=quest):
                main.sim_enter()
            assert clicks == ['cancel']
        else:
            assert not main.sim_enter()
            assert clicks[0] == 'cancel' and set(clicks) <= {'cancel', 'SIM_EVENT_GO'}

    @pytest.mark.parametrize('lang, frame', [('cn', 'sim_quest_60002'), ('jp', 'jp_sim_quest_60002')])
    @pytest.mark.parametrize('wanted', [True, False])
    def test_question(self, monkeypatch, fast, store, lang, frame, wanted):
        """The question itself on both clients: 确认 if the player wants the quest played, else 取消"""
        set_game_lang(lang)
        try:
            picture = image_load(os.path.join(os.path.dirname(__file__), f'../../collection/event/sim/{frame}.webp'))
            main = EventSim(Config('template', task='EventSim'), device=ScreenshotDevice(picture))
            TestEnter.enter(main, monkeypatch, 60002)
            main.config.EventSim.OpeningQuest = wanted
            clicks = []
            monkeypatch.setattr(main, 'event_tab_enter', lambda event: True)

            def answer(name):
                clicks.append(name)
                main.device.set_image(load_image('tabs'))

            monkeypatch.setattr(main, 'handle_popup_cancel', lambda: answer('cancel'))
            monkeypatch.setattr(main, 'handle_popup_confirm', lambda: answer('confirm'))
            with pytest.raises(SimQuestError, match='狩') as error:
                main.sim_enter()
            assert clicks == ['confirm' if wanted else 'cancel'] and error.value.entered is wanted
        finally:
            set_game_lang('cn')

    @pytest.fixture
    def store(self, tmp_path, monkeypatch):
        from module.config.config_file import ConfigFile
        from tasks.story import side_story
        monkeypatch.setattr(side_story, 'ConfigFile', lambda config, name: ConfigFile(
            config, name, folder=str(tmp_path)))

    @pytest.mark.parametrize('text', [
        '解锁活动「刃鸣！狩猎盛典！」需要消耗100秘虹晶，是否立即前往？',
        '解锁活动「刃鸣！狩猎盛典！」需要完成任务「没有的任务」，是否立即前往？'])
    @image('event/sim/sim_quest_60002.webp')
    def test_other_question_cancelled(self, main: EventSim, monkeypatch, fast, store, text):
        TestEnter.enter(main, monkeypatch, 60002)
        clicks = []
        monkeypatch.setattr(main, 'event_tab_enter', lambda event: True)
        monkeypatch.setattr(main, 'event_tab_find', lambda event: (None, False))
        monkeypatch.setattr(main, 'click_interval', lambda button, interval: None)
        monkeypatch.setattr(main, 'sim_question', lambda: text)

        def cancel():
            clicks.append('cancel')
            main.device.set_image(load_image('tabs'))

        monkeypatch.setattr(main, 'handle_popup_cancel', cancel)
        monkeypatch.setattr(main, 'handle_popup_confirm', lambda: clicks.append('confirm'))
        try:
            main.sim_enter()
        except SimQuestError as e:
            assert not e.entered
        assert clicks == ['cancel']

    @pytest.mark.parametrize('done', [True, False])
    @image('event/sim/jp_sim_hub_60001.webp')
    def test_played_once(self, main: EventSim, monkeypatch, store, done):
        """Its quest is played, then the event is opened again. Still asked, it is left to the player"""
        from tasks.story.event_story import EventQuest
        main.sim_lost = False
        what, _ = TestEnter.play(main, monkeypatch, [60002], None)
        enter, played = main.sim_enter, []

        def quest():
            enter()
            if played and done:
                return True
            raise SimQuestError('开幕，狩猎盛典！', entered=main.sim_quest_wanted('开幕，狩猎盛典！'))

        monkeypatch.setattr(main, 'sim_enter', quest)
        monkeypatch.setattr(EventQuest, 'event_opening_run', lambda self, quest, limit: played.append(quest.id) or done)
        main.run()
        assert played == [900001] and what.count(('enter', 60002)) == 2
        told = [row for row in what if isinstance(row, tuple) and row[0] == 'need_you']
        assert (('play', 60002) in what) is done and len(told) == (not done)
        # Two more runs of the day, then it is not tried again
        for _ in range(4):
            main.run()
        assert done or len(played) == 3

    @image('event/sim/jp_sim_hub_60001.webp')
    def test_told_once(self, main: EventSim, monkeypatch):
        main.sim_lost = False
        done, records = TestEnter.play(main, monkeypatch, [60002, 60001], None)
        enter = main.sim_enter

        def quest():
            enter()
            if main.sim.id == 60002:
                raise SimQuestError('开幕，狩猎盛典！')
            return True

        monkeypatch.setattr(main, 'sim_enter', quest)
        for _ in range(2):
            main.run()
        # Looked at once in every turn, told once, the other event is played
        assert done.count(('enter', 60002)) == 2 and done.count(('play', 60001)) == 4
        told, = [row for row in done if isinstance(row, tuple) and row[0] == 'need_you']
        assert '开幕，狩猎盛典！' in told[1] and 'left' not in records['60002']['sim']


class TestEnter:
    """
    The page that opened has to have the name of the event, on both clients. On another one nothing is touched
    """

    @staticmethod
    def enter(main, monkeypatch, ident):
        clicks = watch(main, monkeypatch)
        main.sim_load(ident)
        monkeypatch.setattr(main, 'ui_ensure', lambda page: None)
        monkeypatch.setattr(main, 'ui_goto_main', lambda: None)
        monkeypatch.setattr(main, 'wait_until_stable', lambda *_, **__: None)
        monkeypatch.setattr(EVENT_TABS, 'insight', lambda *_, **__: True)
        monkeypatch.setattr(main, 'handle_sim_guide', lambda: False)
        monkeypatch.setattr(main, 'loop', lambda **_: iter(range(200)))
        monkeypatch.setattr(main.device, 'screenshot', lambda: main.device.image)
        return clicks

    @pytest.mark.parametrize('ident', [60001, 60002])
    @pytest.mark.parametrize('lang, frame, shown', [
        ('jp', 'jp_sim_hub_60001', 60001), ('jp', 'jp_sim_hub_60002', 60002), ('cn', 'sim_hub_60001', 60001)])
    def test_name(self, monkeypatch, fast, lang, frame, shown, ident):
        set_game_lang(lang)
        picture = image_load(os.path.join(os.path.dirname(__file__), f'../../collection/event/sim/{frame}.webp'))
        main = EventSim(Config('template', task='EventSim'), device=ScreenshotDevice(picture))
        clicks = self.enter(main, monkeypatch, ident)
        if ident == shown:
            assert main.sim_enter()
        else:
            with pytest.raises(SimOtherPageError, match='is not'):
                main.sim_enter()
        assert not clicks

    @pytest.mark.parametrize('there', [True, False])
    @pytest.mark.parametrize('stage', [False, True])
    @image('event/sim/jp_sim_tabs.webp')
    def test_tab_below_the_end_of_the_list(self, main: EventSim, monkeypatch, fast, stage, there):
        """The tab that was tapped became a banner and is cut off, the list has to be moved again"""
        clicks = self.enter(main, monkeypatch, 60002)
        shows = []
        # sim_enter() shows it once before
        needed = 1 if stage else 2
        tab = ClickButton((100, 500, 190, 524), name='EVENT_TAB'), False
        monkeypatch.setattr(main, 'event_tab_show',
                            lambda event: shows.append(event.id) or there or len(shows) < needed)
        monkeypatch.setattr(main, 'event_tab_find', lambda event: tab if len(shows) >= needed else None)
        opened = main.event_stage_wait(GameEvent.find(60002)) if stage else main.sim_enter()
        assert not opened
        assert len(shows) == needed and set(clicks) == ({'EVENT_TAB'} if there else set())

    @pytest.mark.parametrize('looks', [1, 2, 3])
    @image('event/sim/jp_sim_tabs.webp')
    def test_no_tab_is_looked_at_twice(self, main: EventSim, monkeypatch, fast, looks):
        self.enter(main, monkeypatch, 60002)
        done = []
        monkeypatch.setattr(main, 'ui_ensure', lambda page: done.append(page.name))
        monkeypatch.setattr(main, 'ui_goto_main', lambda: done.append('main'))
        monkeypatch.setattr(main, 'event_tab_show', lambda event: done.count('page_event') >= looks)
        assert main.event_tab_enter(GameEvent.find(60002)) is (looks <= 2)
        assert done == (['page_event'] if looks == 1 else ['page_event', 'main', 'page_event'])

    @image('event/sim/jp_sim_tabs.webp')
    def test_page_opens_while_the_tab_is_looked_for(self, main: EventSim, monkeypatch, fast):
        clicks = self.enter(main, monkeypatch, 60002)
        shows = []

        def show(event):
            shows.append(event.id)
            if len(shows) == 2:
                main.device.set_image(load_image('hub_60002'))
            return len(shows) < 2

        monkeypatch.setattr(main, 'event_tab_show', show)
        monkeypatch.setattr(main, 'event_tab_find', lambda event: None)
        # Not "no tab": the page of the event is there
        assert main.sim_enter() and len(shows) == 2 and not clicks

    @staticmethod
    def play(main, monkeypatch, events, wrong):
        """
        Plays a turn in which the page of one event has another name.

        Returns:
            list: What was done, in order
        """
        done, records = [], {}
        load = main.sim_load

        def enter():
            done.append(('enter', main.sim.id))
            if main.sim.id == wrong:
                raise SimOtherPageError('The page that opened is another one')
            return True

        monkeypatch.setattr(main, 'sim_load', load)
        monkeypatch.setattr(main, 'sim_events', lambda: events)
        monkeypatch.setattr(main, 'sim_enter', enter)
        monkeypatch.setattr(main, 'sim_play', lambda *_, **__: done.append(('play', main.sim.id)) or True)
        monkeypatch.setattr(main, 'ui_goto_main', lambda: done.append('main'))
        monkeypatch.setattr(sim, 'event_records', lambda config: records)
        monkeypatch.setattr(sim, 'event_record_set', lambda config, ident, **values: records.setdefault(
            str(ident), {}).update(values))
        monkeypatch.setattr(sim, 'save_frame', lambda *_, **__: done.append('frame') or 'log/event/x.png')
        monkeypatch.setattr('module.notify.send', lambda config, event, title, lines: done.append((event, *lines)))
        monkeypatch.setattr(sim, 'turn_delay', lambda config, more: done.append(more))
        return done, records

    @image('event/sim/jp_sim_hub_60001.webp')
    def test_no_event_running(self, main: EventSim, monkeypatch):
        done, _ = self.play(main, monkeypatch, [], 0)
        main.run()
        assert done == ['main', False]

    @pytest.mark.parametrize('events', [[60001, 60002], [60002, 60001]])
    @pytest.mark.parametrize('wrong', [60001, 60002])
    @image('event/sim/jp_sim_hub_60001.webp')
    def test_only_this_event_is_left_out(self, main: EventSim, monkeypatch, events, wrong):
        clicks = watch(main, monkeypatch)
        main.sim_lost = False
        done, records = self.play(main, monkeypatch, events, wrong)
        other, = set(events) - {wrong}
        main.run()
        # Opened once, never played. The other one gets both of its turns, then the way to the main screen
        assert done.count(('enter', wrong)) == 1 and ('play', wrong) not in done
        assert done.count(('play', other)) == 2 and done[-2:] == ['main', False]
        # The player is told, with the frame, and nothing was clicked on the page
        told, = [row for row in done if isinstance(row, tuple) and row[0] == 'need_you']
        assert 'log/event/x.png' in told[-1] and done.count('frame') == 1 and not clicks
        assert records[str(wrong)]['sim']['left'] == sim.server_day()
        # Later turns of the day leave it out too, the next day tries it again
        done.clear()
        main.run()
        assert ('enter', wrong) not in done and done.count(('play', other)) == 2
        monkeypatch.setattr(sim, 'server_day', lambda: '2030-01-01')
        done.clear()
        main.run()
        assert ('enter', wrong) in done


@pytest.mark.parametrize('ident, x, y, radius', [(60001, 948, 574, 16), (60002, 946, 604, 18)])
def test_enter_tap_is_off_the_give_up_button(ident, x, y, radius):
    left, up, right, low = SIM_EVENT_GO.area
    dx, dy = max(left - x, 0, x - right), max(up - y, 0, y - low)
    assert (dx * dx + dy * dy) ** 0.5 > radius + 20


class TestQuestion:
    @image('event/sim/jp_sim_giveup.webp')
    def test_connection(self, main: EventSim, monkeypatch):
        clicks = watch(main, monkeypatch)
        monkeypatch.setattr(main, 'dialog_text', lambda: '与服务器断开连接，请重新登录')
        with pytest.raises(GameNotRunningError):
            main.handle_sim_popup()
        assert clicks == []


class TestGuide:
    @image('event/sim/jp_sim_run_60002.webp')
    @pytest.mark.parametrize('text, ident', [
        ('修行ボタンを押してください', 5000108), ('点击修行按钮', 5000108),
        ('新たなスタートで千代さんの新しい剣技が解放されたよ', 5001401),
        ('心眼の修行を押してください', 5000208), ('戻るを押してください', 5000506),
        ('今回は居合を選択してみよう', 5001001),
        # They buy, or nobody knows them
        ('購入を押しておいしいお菓子を堪能しよう', None), ('点击购买', None),
        ('点击观测', None), ('点击全部购买', None), ('确认按钮', None), ('点击开始委托', None), ('点击兑换', None),
        ('集中値が低いと', None),
        # Only the sentence round it is that of a step
        *[(f'{word}を押してください', None)
          for word in ('購入', '交換', '召喚', '逃がす', '解放', '強化', '作成', '放棄')],
        *[(f'{word}ボタンを押してください', None) for word in ('購入', '抽選', '放棄')],
        *[(f'点击确认{word}', None) for word in ('购买', '兑换', '消耗')], ('点击返回商店', None),
    ])
    def test_step(self, main: EventSim, text, ident, monkeypatch):
        watch(main, monkeypatch)
        assert main.sim_guide_step(text) == ident
        if ident is None:
            main.sim_load(60001)
            assert main.sim_guide_step(text) is None

    @image('event/sim/jp_sim_run_60002.webp')
    def test_every_step_of_the_data(self, main: EventSim, monkeypatch):
        watch(main, monkeypatch)
        for ident in SimData.all_ids():
            main.sim_load(ident)
            assert len(main.sim.guides) > 50
            for row in main.sim.guides.values():
                for text in row['name'].values():
                    # The same words in two steps are the same to the player
                    found = main.sim_guide_step(text)
                    assert (found is None) == bool(row['buys']) or main.sim.guides[found]['name'] == row['name'], text

    # The three that buy with the money of the run: page, target, texts
    BUYS = {
        5000313: ('guide_buy_60002', (750, 286, 762, 298), [
            '購入を押しておいしいお菓子を堪能しよう', '点击购买享受这份美味吧']),
        5001207: ('guild_buy_60002', (1060, 640, 1072, 652), ['ここを押すと購入できるにゃ', '点击购买']),
        5001309: ('market_60002', (750, 100, 762, 112), [
            'こんなお得な機会は見逃せないよ千代さん安心して買ってね', '面对这样不容错过的优惠千代小姐放心购入吧']),
    }

    def buys(self, main, monkeypatch, ident, dim=1.):
        name, target, texts = self.BUYS[ident]
        watch(main, monkeypatch)
        main.device.image = (load_image(name) * dim).astype(np.uint8)
        return target, texts

    @image('event/sim/jp_sim_run_60002.webp')
    @pytest.mark.parametrize('dim', [1., 0.4])
    @pytest.mark.parametrize('ident', list(BUYS))
    def test_buys(self, main: EventSim, monkeypatch, ident, dim):
        target, texts = self.buys(main, monkeypatch, ident, dim)
        page = main.sim_page()
        assert page == main.sim.guides[ident]['buys']
        for text in texts:
            assert main.sim_guide_step(text, page, target) == ident
            # Outside of a run, on another page of it, only like it, in another sim
            for other in ('', 'hub', 'run', 'outing', {'shop': 'guild', 'guild': 'shop'}[page]):
                assert main.sim_guide_step(text, other, target) is None
            assert main.sim_guide_step(text[:-3], page, target) is None
            assert main.sim_guide_step('全部' + text, page, target) is None
            # Off the button, the talk on one
            for x, y in [(1100, 30), (1010, 32), (100, 650), (640, 360), (1225, 30), (0, 0)] if ident != 5001309 else [
                    (750, 255), (1140, 566)]:
                assert main.sim_guide_step(text, page, (x - 6, y - 6, x + 6, y + 6)) is None
            main.sim_load(60001)
            assert main.sim_guide_step(text, page, target) is None
            main.sim_load(60002)

    @image('event/sim/jp_sim_run_60002.webp')
    def test_no_other_buys(self, main: EventSim, monkeypatch):
        watch(main, monkeypatch)
        assert {i for i, row in main.sim.guides.items() if row['buys']} == set(self.BUYS)
        main.sim_load(60001)
        assert not any(row['buys'] for row in main.sim.guides.values())

    @image('event/sim/jp_sim_guide_buy_60002.webp')
    def test_buys_live(self, main: EventSim, monkeypatch, fast):
        # As it stood on JP, read off the screen
        clicks = watch(main, monkeypatch)
        monkeypatch.setattr(main, 'handle_guide_bubble', lambda: False)
        assert all(main.handle_sim_guide('shop') for _ in range(3))
        assert set(clicks) == {'SIM_GUIDE'}

    @image('event/sim/jp_sim_guide_buy_60002.webp')
    def test_buys_outside_a_run(self, main: EventSim, monkeypatch, fast):
        clicks = watch(main, monkeypatch)
        monkeypatch.setattr(main, 'handle_guide_bubble', lambda: False)
        with pytest.raises(GuideWaitsError):
            for _ in range(200):
                main.handle_sim_guide()
        assert clicks == []

    @image('event/sim/jp_sim_run_60002.webp')
    @pytest.mark.parametrize('noise', [True, False])
    @pytest.mark.parametrize('ident, areas', [
        # The money that is left, the price
        (5000313, [(996, 20, 1040, 56)]), (5000313, [(588, 282, 610, 304)]),
        (5001207, [(524, 20, 566, 56)]), (5001207, [(1160, 636, 1190, 668)]),
        # One article of six, both lines of its price
        (5001309, [(996, 20, 1040, 56)]), (5001309, [(924, 394, 944, 412), (924, 414, 944, 430)]),
    ])
    def test_buys_for_something_else(self, main: EventSim, monkeypatch, ident, areas, noise):
        target, texts = self.buys(main, monkeypatch, ident)
        page = main.sim_page()
        gem = image_load(os.path.join(os.path.dirname(run.__file__), '../../../assets/base/popup/POPUP_CONFIRM.webp'))
        for left, up, right, low in areas:
            # Another icon in its place, a white one is none that a bubble hides
            main.device.image[up:low, left:right] = np.resize(gem, (low - up, right - left, 3)) if noise else 250
        assert all(main.sim_guide_step(text, page, target) is None for text in texts)

    @image('event/sim/jp_sim_market_60002.webp')
    def test_price_under_the_bubble(self, main: EventSim, monkeypatch):
        watch(main, monkeypatch)
        main.device.image[215:300, 840:1010] = 245
        assert main.sim_sells_for_coins('shop', (750, 250, 762, 262))
        # That of the article it wants
        assert not main.sim_sells_for_coins('shop', (1130, 250, 1142, 262))
        # Outside of all of them
        assert not main.sim_sells_for_coins('shop', (560, 250, 572, 262))
        assert main.sim_sells_for_coins('shop', (560, 250, 572, 262), text=True)

    def look(self, main, monkeypatch, text, times):
        monkeypatch.setattr(run, 'read_guide', lambda image, **_: (text, (420, 470, 432, 482)))
        monkeypatch.setattr(main, 'handle_guide_bubble', lambda: False)
        for _ in range(times):
            assert main.handle_sim_guide()

    @image('event/sim/jp_sim_run_60002.webp')
    def test_known(self, main: EventSim, monkeypatch, fast):
        clicks = watch(main, monkeypatch)
        self.look(main, monkeypatch, '心眼の修行を押してください', 3)
        assert set(clicks) == {'SIM_GUIDE'}

    @image('event/sim/jp_sim_run_60002.webp')
    @pytest.mark.parametrize('text', ['点击全部购买', '点击观测', '購入を押しておいしいお菓子を堪能しよう'])
    def test_left(self, main: EventSim, monkeypatch, fast, text):
        clicks = watch(main, monkeypatch)
        with pytest.raises(GuideWaitsError, match=text):
            self.look(main, monkeypatch, text, 3000)
        assert clicks == []

    @image('event/sim/jp_sim_run_60002.webp')
    def test_no_effect(self, main: EventSim, monkeypatch, fast):
        clicks = watch(main, monkeypatch)
        with pytest.raises(GuideWaitsError):
            self.look(main, monkeypatch, '心眼の修行を押してください', 3000)
        assert len(clicks) == run.GUIDE_SPOT_TRIES


class TestUnknown:
    def quiet(self, main, monkeypatch):
        monkeypatch.setattr(main, 'sim_page', lambda: '')
        monkeypatch.setattr(main, 'handle_story_skip', lambda: False)
        monkeypatch.setattr(main, 'handle_sim_popup', lambda: False)
        monkeypatch.setattr(main, 'handle_sim_guide', lambda *_: False)
        monkeypatch.setattr(main, 'appear_then_click', lambda *args, **kwargs: False)
        monkeypatch.setattr(main.device, 'app_is_running', lambda: True, raising=False)
        monkeypatch.setattr(main, 'loop', lambda **_: iter(range(100000)))
        return watch(main, monkeypatch)

    @image('event/sim/jp_sim_soul.webp')
    def test_stuck(self, main: EventSim, monkeypatch, fast):
        clicks = self.quiet(main, monkeypatch)
        monkeypatch.setattr(main, 'ui_page_appear', lambda page: False)
        with pytest.raises(GameStuckError, match='not known'):
            main.sim_run()
        # Thirty in the first seconds, then one in ten
        assert 0 < len(clicks) < 60

    @image('event/sim/jp_sim_soul.webp')
    def test_died(self, main: EventSim, monkeypatch, fast):
        clicks = self.quiet(main, monkeypatch)
        monkeypatch.setattr(main.device, 'app_is_running', lambda: False, raising=False)
        with pytest.raises(GameNotRunningError):
            main.sim_run()
        assert len(clicks) < 10

    @image('event/sim/jp_sim_soul.webp')
    def test_elsewhere(self, main: EventSim, monkeypatch, fast):
        clicks = self.quiet(main, monkeypatch)
        monkeypatch.setattr(main, 'ui_page_appear', lambda page: page.name == 'page_shop')
        with pytest.raises(GameStuckError, match='page_shop'):
            main.sim_run()
        assert len(clicks) < 10


class TestTrial:
    @image('event/sim/jp_sim_trial_60002.webp')
    def test_skip(self, main: EventSim, monkeypatch):
        clicks = watch(main, monkeypatch)
        main.sim_on_trial()
        assert clicks == ['SIM_TRIAL_SKIP']

    @image('event/sim/jp_sim_result_60002.webp')
    def test_lost(self, main: EventSim, monkeypatch):
        clicks = watch(main, monkeypatch)
        main.sim_fights = run.SIM_FIGHTS_LOST
        main.sim_on_defeat()
        assert main.sim_lost and clicks == [SIM_FAILED_BACK.name]
        monkeypatch.setattr(main, 'sim_page', lambda: 'trial')
        assert main.sim_run() == 'lost'

    @image('event/sim/jp_sim_result_60002.webp')
    def test_endless_lost(self, main: EventSim, monkeypatch):
        clicks = watch(main, monkeypatch)
        pages = iter(['defeat', 'defeat', '', 'hub'])
        monkeypatch.setattr(main, 'sim_page', lambda: next(pages))
        monkeypatch.setattr(main, 'loop', lambda **_: iter(range(4)))
        monkeypatch.setattr(main, 'appear', lambda *args, **kwargs: False)
        monkeypatch.setattr(main, 'handle_sim_guide', lambda *_: False)
        assert main.sim_endless_fight(5000) == 0
        assert clicks == [SIM_FAILED_BACK.name]

    @image('event/sim/jp_sim_giveup.webp')
    def test_endless_question(self, main: EventSim, monkeypatch):
        clicks = watch(main, monkeypatch)
        monkeypatch.setattr(main, 'loop', lambda **_: iter(range(3)))
        with pytest.raises(GameStuckError):
            main.sim_endless_fight(5000)
        assert endless.SIM_ENDLESS_TIME <= 900 and set(clicks) == {POPUP_CANCEL.name}


class TestFirstRun:
    """
    The page opens by itself after the quest and stands under the forced guide 点击启行, which locks its X. The task
    tapped that until the click limit (CN live 12-23)
    """

    @pytest.mark.parametrize('lang, frame', [('cn', 'sim_first_60002'), ('jp', 'jp_sim_first_60002')])
    def test_enter_open_page(self, monkeypatch, fast, lang, frame):
        set_game_lang(lang)
        try:
            picture = image_load(os.path.join(os.path.dirname(__file__), f'../../collection/event/sim/{frame}.webp'))
            main = EventSim(Config('template', task='EventSim'), device=ScreenshotDevice(picture))
            clicks = TestEnter.enter(main, monkeypatch, 60002)
            monkeypatch.setattr(main, 'event_tab_enter', lambda event: pytest.fail('left the page'))
            # The guide is answered by sim_start(), here it would leave the page behind
            monkeypatch.setattr(main, 'handle_sim_guide', lambda: pytest.fail('started the run'))
            assert main.sim_enter()
            assert clicks == [] and main.sim_locked()
        finally:
            set_game_lang('cn')

    @image('event/sim/sim_first_bubble_60002.webp')
    def test_enter_bubble(self, main: EventSim, monkeypatch, fast):
        clicks = TestEnter.enter(main, monkeypatch, 60002)
        monkeypatch.setattr(main, 'event_tab_enter', lambda event: pytest.fail('left the page'))
        real = main.handle_guide_bubble
        answered = []

        def bubble():
            if not real():
                return False
            answered.append(1)
            main.device.set_image(image_load(os.path.join(
                os.path.dirname(__file__), '../../collection/event/sim/sim_first_60002.webp')))
            return True

        monkeypatch.setattr(main, 'handle_guide_bubble', bubble)
        assert main.sim_enter()
        assert answered == [1] and len(clicks) == 1 and 'CLOSE' not in clicks[0]

    @image('event/sim/sim_hub_60001.webp')
    def test_page_of_another_sim(self, main: EventSim, monkeypatch, fast):
        TestEnter.enter(main, monkeypatch, 60002)
        assert not main.sim_page_shown(GameEvent.find(60002))
        assert main.sim_page_shown(GameEvent.find(60001))

    @pytest.mark.parametrize('late', [False, True])
    @image('event/sim/sim_first_60002.webp')
    def test_play(self, main: EventSim, monkeypatch, fast, late):
        """Straight to the first direction, also when the time is up: there is no other way off the page"""
        clicks = watch(main, monkeypatch)
        for name in ('sim_claim', 'sim_endless', 'sim_hub_open', 'sim_grow'):
            monkeypatch.setattr(main, name, lambda *_, name=name: pytest.fail(name))
        saved, started = [], []
        monkeypatch.setattr(main, 'sim_record', dict)
        monkeypatch.setattr(main, 'sim_record_set', lambda **values: saved.append(values))
        monkeypatch.setattr(main, 'sim_start', lambda end: started.append(end) or True)
        monkeypatch.setattr(main, 'sim_run', lambda until: 'time')
        monkeypatch.setattr(main, 'sim_leave', lambda: None)
        assert main.sim_play(SimpleNamespace(reached=lambda: late)) is False
        assert started == [201] and saved == [{'end': 201, 'more': 0}] and clicks == []

    @image('event/sim/jp_sim_hub_60002.webp')
    def test_not_locked(self, main: EventSim, monkeypatch):
        watch(main, monkeypatch)
        monkeypatch.setattr(main, 'sim_start', lambda end: pytest.fail('started'))
        assert not main.sim_locked()
        assert main.sim_play(SimpleNamespace(reached=lambda: True)) is False


class TestInterrupted:
    def play(self, main, monkeypatch, record, running, result):
        saved = []
        monkeypatch.setattr(main, 'sim_record', lambda: record)
        monkeypatch.setattr(main, 'sim_record_set', lambda **values: saved.append(values))
        monkeypatch.setattr(main, 'appear', lambda *args, **kwargs: running())
        monkeypatch.setattr(main, 'sim_run', lambda until: result())
        return saved

    @image('event/sim/jp_sim_hub_60002.webp')
    def test_does_not_open(self, main: EventSim, monkeypatch, fast):
        watch(main, monkeypatch)
        saved = self.play(main, monkeypatch, {'end': 203}, lambda: True, lambda: 'hub')
        monkeypatch.setattr(main, 'sim_page', lambda: 'hub')
        monkeypatch.setattr(main, 'loop', lambda **_: iter(range(200)))
        with pytest.raises(GameStuckError, match='does not open'):
            main.sim_play(SimpleNamespace(reached=lambda: False))
        # The ending stays noted
        assert saved == []

    @image('event/sim/jp_sim_hub_60002.webp')
    def test_page_in_between(self, main: EventSim, monkeypatch):
        watch(main, monkeypatch)
        results = iter(['hub', 'time'])
        saved = self.play(main, monkeypatch, {'end': 203}, lambda: True, lambda: next(results))
        monkeypatch.setattr(main, 'sim_resume', lambda: None)
        monkeypatch.setattr(main, 'sim_leave', lambda: None)
        claims = []
        monkeypatch.setattr(main, 'sim_claim', lambda: claims.append(1) or [])
        assert main.sim_play(SimpleNamespace(reached=lambda: False)) is False
        # One ending is reached: what the days so far have earned is claimed, the run stays
        assert saved == [] and next(results, None) is None and claims == [1]

    @image('event/sim/jp_sim_hub_60002.webp')
    @pytest.mark.parametrize('goal', ['rewards', 'endings', 'ending_2'])
    @pytest.mark.parametrize('late', [False, True])
    def test_claims_for_every_goal(self, main: EventSim, monkeypatch, goal, late):
        """A run ends, with the time up or not. The goal only decides what is played"""
        watch(main, monkeypatch)
        order = []
        running, times = iter([True, False]), iter([False, late])
        self.play(main, monkeypatch, {'end': 202}, lambda: next(running), lambda: 'hub')
        main.config.EventSim.Goal = goal
        monkeypatch.setattr(main, 'sim_resume', lambda: None)
        monkeypatch.setattr(main, 'sim_run_over', lambda: True)
        monkeypatch.setattr(main, 'sim_hub_guides', lambda: None)
        monkeypatch.setattr(main, 'sim_locked', lambda: False)
        monkeypatch.setattr(main, 'sim_read_endings', lambda: 5)
        monkeypatch.setattr(main, 'sim_read_memories', lambda count: set(main.sim.ends))
        monkeypatch.setattr(main, 'sim_claim', lambda: order.append('claim') or [])
        monkeypatch.setattr(main, 'sim_endless', lambda missions: order.append('endless'))
        assert main.sim_play(SimpleNamespace(reached=lambda: next(times))) is not late
        assert order == (['claim', 'endless'] if goal == 'rewards' and not late else ['claim'])

    @image('event/sim/jp_sim_hub_60002.webp')
    def test_does_not_stay(self, main: EventSim, monkeypatch):
        watch(main, monkeypatch)
        saved = self.play(main, monkeypatch, {'end': 203}, lambda: True, lambda: 'hub')
        monkeypatch.setattr(main, 'sim_resume', lambda: None)
        with pytest.raises(GameStuckError, match='does not stay'):
            main.sim_play(SimpleNamespace(reached=lambda: False))
        assert saved == []


@pytest.mark.parametrize('name', ['soul', 'end_60002', 'endless_60001', 'endless_60002', 'trial_team_60002',
                                  'result_60002', 'run_60001', 'train_60002', 'outing_60002', 'memory_60002', 'leave'])
def test_no_page_of_the_game_in_a_sim(name):
    main = EventSim(Config('template', task='EventSim'), device=ScreenshotDevice(load_image(name)))
    assert [page.name for page in Page.iter_pages() if page.check_button is not None and page != page_event_sim
            and main.ui_page_appear(page)] == []


@image('event/sim/jp_sim_result_60002.webp')
def test_won_trial_is_left(main: EventSim, monkeypatch):
    # At once and whatever its score, a refight takes as long as it can save
    clicks = watch(main, monkeypatch)
    main.sim_fights = 1
    main.sim_on_result()
    assert clicks == ['SIM_RESULT_BACK'] and not main.sim_fighting


class TestShop:
    """The third tab with its six articles, all in one view"""
    @image('event/sim/jp_sim_market_60002.webp')
    @pytest.mark.parametrize('slots, drags', [(6, 0), (8, 1)])
    def test_no_drag_behind_the_last_article(self, main: EventSim, monkeypatch, slots, drags):
        watch(main, monkeypatch)
        done = []
        monkeypatch.setattr(main.device, 'drag', lambda *_, **__: done.append(1), raising=False)
        monkeypatch.setattr(main.device, 'screenshot', lambda: main.device.image)
        found = main.sim_shop_scan(None, slots)
        assert len(found) == 6 and len(done) == drags

    def test_slots(self):
        assert SimData.load(60002).slots == [6, 8, 6] and SimData.load(60001).slots == []

    @image('event/sim/jp_sim_market_60002.webp')
    def test_purchases_in_a_row(self, main: EventSim, monkeypatch, fast):
        clicks = watch(main, monkeypatch)
        monkeypatch.setattr(main.device, 'screenshot', lambda: main.device.image)
        goods = main.sim_read_goods()[:2]
        assert [main.sim.goods[g.ident]['cost'] for g in goods] == [400, 400]
        main.state.money = 5000
        # The first one at its price, the second one with a discount
        numbers = iter([5000, 5000, 4800, 4600, 4600, 4600, 4500, 4260, 4260])
        monkeypatch.setattr(main, 'sim_read_shop_money', lambda: next(numbers))
        assert main.sim_goods_buy(goods[0]) and main.state.money == 4600
        assert main.sim_goods_buy(goods[1]) and main.state.money == 4260
        assert clicks == ['SIM_GOODS_BUY'] * 2 and next(numbers, None) is None


@pytest.mark.parametrize('world', [True, False])
@image('event/sim/jp_sim_soul.webp')
def test_trial_gone(main: EventSim, monkeypatch, fast, world):
    fight = SimFight(config=main.config, device=main.device)
    monkeypatch.setattr(fight, 'is_in_main', lambda: world)
    monkeypatch.setattr('tasks.combat.combat.Combat.combat_execute_end', lambda self: False)
    kept = []
    monkeypatch.setattr('tasks.event.sim.fight.save_frame', lambda image, folder, name: kept.append((image, name)))
    looks = []
    for i in range(500):
        main.device.image = np.full((720, 1280, 3), i % 200 + 1, np.uint8)
        looks.append(i % 200 + 1)
        if fight.combat_execute_end():
            break
    assert bool(kept) is world
    # The last frames, one for each second, in their order, without the UID
    assert len(kept) <= SIM_GONE_FRAMES
    shown = [int(image[300, 640, 0]) for image, _ in kept]
    assert shown == [i for i in looks if i in shown]
    assert all(name == f'sim_gone_{i:02d}' and not image[700, 110:230].any() for i, (image, name) in enumerate(kept))
