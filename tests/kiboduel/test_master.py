from types import SimpleNamespace

import numpy as np
import pytest

from alasio.base.image.imfile import image_load
from alasio.base.timer import Timer
from alasio.testing.screenshot import image

from assets.story.asset import STORY_OPTION
from tasks.kiboduel.keywords import DuelArea, DuelStage
from tasks.kiboduel.kiboduel import KiboDuel
from tasks.kiboduel.master import MASTER_AFTER_DUEL, OCR_JOURNAL_LIST, master_of, master_row, quest_names, \
    quests_listed
from tasks.kiboduel.record import DuelRecord
from tasks.story.keywords import Quest

TERARA = master_of(DuelArea.find(103))
BOX = (850, 340, 1000, 365)
# The quest log with the quest of the level, and without it
LISTED = ['米蒂的成人礼', '弗利斯城邦', '新芽山谷强者对决·一', '新芽山谷']
GONE = ['米蒂的成人礼', '弗利斯城邦']
DONE_3 = [(name, True) for name in ('金尼', '巴鲁恩', '莉古', '坚尾', '赫露娅')]


FLORIS_1 = [(s.cn, False) for s in DuelStage.instances.values() if s.kind == 'region' and (s.area, s.tier) == (2, 1)]
LEVEL_4 = [(s.cn, False) for s in DuelStage.instances.values() if s.kind == 'region' and (s.area, s.tier) == (1, 4)]


# The last region level with duelists, the duel map stays on it after the quest
LAST_GATE = DuelArea.find(109)
LAST = master_of(LAST_GATE)
LEVEL_9 = [(s.cn, True) for s in DuelStage.instances.values() if s.kind == 'region' and (s.area, s.tier) == (1, 9)]


class FakeFile:
    def __init__(self):
        self.data = {}

    def load(self):
        return self.data

    def save(self, data):
        self.data = data


def test_masters():
    # The quests of nine levels are a talk, a duel and a talk; the one of 弗利斯 Ⅸ is a course with four duels indoors
    masters = {a.id: master_of(a) for a in DuelArea.instances.values() if a.quest}
    assert [m.stage for m in masters.values() if m] == [3001, 3002, 3003, 3004, 3005, 3006, 3007, 3008, 3009]
    assert masters.pop(209) is None and all(masters.values())
    # The dialogues that are skipped with their answers, all of them
    talks = [(m.first, m.last) for m in masters.values()]
    assert talks == [((611002,), (611003,)), ((611004,), (611005,)), ((611006,), (611007,)), ((611008,), (611009,)),
                     ((611010, 611012), (611011,)), ((611101,), (611102,)), ((611103,), (611104,)),
                     ((611105,), (611106,)), ((611107,), (611108,))]
    assert [m.stage for m in masters.values() if m.final] == [LAST.stage]
    assert TERARA.quest == 400102 and TERARA.plane == 100000 and TERARA.position == (-212.89, -585.82)


class TestRow:
    def test_step(self):
        assert master_row([('了解奇波对决', BOX)], TERARA) == ('talk', BOX)
        assert master_row([('与忒拉拉进行奇波对决', BOX)], TERARA) == ('duel', BOX)
        assert master_row([('强者对决', BOX)], TERARA) == ('talk', BOX)

    def test_jp(self):
        assert master_row([('キボファイトについて知る', BOX)], TERARA) == ('talk', BOX)
        assert master_row([('テララとキボファイトを行う', BOX)], TERARA) == ('duel', BOX)

    def test_only_rows_of_the_quest(self):
        # What else a character of the story may offer: a gift, another quest, a duel of the region
        others = [('交谈', BOX), ('赠礼', BOX), ('奇波对决·燎焰', BOX), ('与璐璐卡进行奇波对决', BOX)]
        assert master_row(others, TERARA) is None
        assert master_row([*others, ('强者对决', (1, 2, 3, 4))], TERARA) == ('talk', (1, 2, 3, 4))


class Visit(KiboDuel):
    """
    A visit to the master without a device: the rows he shows one after the other, the results of the duels, the quest
    log at each look
    """
    config = device = None

    def __init__(self, rows, results=(), reached=True, pages=(), log=(LISTED, GONE), left=None, over=()):
        self.over, self.skips = over, []
        self.rows, self.results, self.is_reached = list(rows), list(results), reached
        self.pages, self.log, self.left = dict(pages), list(log), dict(left or {})
        self.calls, self.walks, self.waits = [], [], []

    def master_journal(self):
        return self.log.pop(0)

    def world_goto(self, plane, position, threshold=1, height=None):
        self.walks.append(position)
        return self.is_reached

    def master_skip_log(self, master, *talks):
        self.skips.append(talks)

    def master_row_wait(self, master, seconds=5, own=False):
        self.waits.append(seconds)
        self.master_skipped = len(self.waits) in self.over
        self.master_left = self.left.get(len(self.waits), '')
        return self.rows[0] if self.rows and not self.master_left else ''

    def master_tap(self, master, kind):
        self.calls.append(kind)
        self.master_skipped = kind == 'talk'
        page = self.pages.get(kind, 'prep' if kind == 'duel' else 'talk')
        if page:
            self.rows.pop(0)
        return page

    def duel_start(self):
        return True

    def duel_fight(self, stage, record):
        self.calls.append(stage)
        return self.results.pop(0), 1

    def duel_exit(self):
        self.calls.append('exit')

    def ui_goto_main(self):
        self.calls.append('main')


class TestVisit:
    def test_whole_quest(self):
        main = Visit(['talk', 'duel', 'talk'], ['victory'])
        assert main.duel_master(TERARA, DuelRecord(FakeFile())) == (True, 1)
        assert main.calls == ['talk', 'duel', 3001, 'talk', 'main']
        # A talk has to follow the won duel: a longer look for its row
        assert main.waits == [5, 5, MASTER_AFTER_DUEL, 5]

    def test_goes_on_where_it_stands(self):
        # The duel was won in a run that ended before the last talk
        main = Visit(['talk'])
        assert main.duel_master(TERARA, DuelRecord(FakeFile())) == (True, 0)

    def test_the_talk_opens_the_duel(self):
        main = Visit(['talk', 'talk'], ['victory', 'victory'], pages={'talk': 'prep'})
        # No talk after the last duel: not done, whatever the log says
        assert main.duel_master(TERARA, DuelRecord(FakeFile())) == (False, 2)

    def test_last_row_does_not_come(self):
        record = DuelRecord(FakeFile())
        main = Visit(['talk', 'duel'], ['victory'])
        assert main.duel_master(TERARA, record) == (False, 1)
        # Tried again: nothing keeps him from the next run
        assert not record.away(3001) and not record.parked(3001)

    @pytest.mark.parametrize('log', [LISTED, None])
    def test_still_in_the_log(self, log):
        main = Visit(['talk'], log=(LISTED, log))
        assert main.duel_master(TERARA, DuelRecord(FakeFile())) == (False, 0)

    def test_lost(self):
        main = Visit(['duel', 'talk'], ['defeat'])
        assert main.duel_master(TERARA, DuelRecord(FakeFile())) == (False, 1)
        assert main.calls == ['duel', 3001, 'exit', 'main']

    def test_stuck_talk(self):
        main = Visit(['talk'], pages={'talk': ''})
        assert main.duel_master(TERARA, DuelRecord(FakeFile())) == (False, 0)
        assert main.calls == ['talk', 'main']

    @pytest.mark.parametrize('log, reason', [
        (['家园扩建·一', '家园'], 'unstarted'), ([], 'unstarted'), ([*LISTED, '奇波对决地区等级'], 'other')])
    def test_not_started(self, log, reason):
        # Its own state: no walk, and never the once a week of a master who is not reached
        record = DuelRecord(FakeFile())
        for day in range(5):
            main = Visit(['talk'], log=(log,))
            assert main.duel_master(TERARA, record) == (False, 0)
            assert main.walks == [] and main.calls == ['main']
        assert record.absences == {} and DuelRecord(record.file).left[3001][1] == reason
        now = record.left[3001][0]
        assert record.away(3001, now + 3600) and not record.away(3001, now + 86400)
        # Started: the reason goes with the first row
        record.reached(3001)
        assert DuelRecord(record.file).left == {}

    def test_log_not_read(self):
        record = DuelRecord(FakeFile())
        main = Visit(['talk'], log=(None,))
        assert main.duel_master(TERARA, record) == (False, 0)
        assert main.walks == [] and record.left == {} and record.absences == {}

    def test_not_there(self):
        record = DuelRecord(FakeFile())
        main = Visit([])
        assert main.duel_master(TERARA, record) == (False, 0)
        assert record.away(3001) and not record.parked(3001) and record.left == {}
        # Out of reach: not all of the spots
        main = Visit(['talk'], reached=False)
        assert main.duel_master(TERARA, DuelRecord(FakeFile())) == (False, 0)
        assert len(main.walks) == 3

    def test_search_ends(self, monkeypatch):
        now = [1000.]
        monkeypatch.setattr('alasio.base.timer.time.perf_counter', lambda: now[0])
        main = Visit([])
        goto = main.world_goto

        def slow(*args, **kwargs):
            now[0] += 110
            return goto(*args, **kwargs)
        main.world_goto = slow
        assert main.duel_master_reach(TERARA) == ''
        # The ride to the first spot does not count
        assert len(main.walks) == 4

    def test_unknown_page_repeats(self, monkeypatch):
        # A notice of the network the first time, a page of its own when it is there again
        monkeypatch.setattr('tasks.kiboduel.kiboduel.Login', lambda config, device: SimpleNamespace(
            app_restart=lambda: None))
        record = DuelRecord(FakeFile())
        for times, days in ((1, 1), (2, 7), (3, 7)):
            Visit(['talk'], left={2: 'unknown'}).duel_master(TERARA, record)
            last = record.left[3001][0]
            assert record.left[3001][1:] == ['unknown', times]
            assert record.away(3001, last + (days - 0.5) * 86400) and not record.away(3001, last + days * 86400)

    @pytest.mark.parametrize('look', [1, 2, 3])
    @pytest.mark.parametrize('reason', ['choice', 'unknown'])
    def test_left_to_the_player(self, monkeypatch, look, reason):
        # The page is not touched on the way back to the world HUD: the game starts again
        restarts = []
        monkeypatch.setattr('tasks.kiboduel.kiboduel.Login', lambda config, device: SimpleNamespace(
            app_restart=lambda: restarts.append(1)))
        record = DuelRecord(FakeFile())
        main = Visit(['talk', 'duel', 'talk'], ['victory'], left={look: reason})
        assert not main.duel_master(TERARA, record)[0]
        assert restarts == [1] and 'main' not in main.calls
        assert record.left[3001][1] == reason and record.away(3001) and record.absences == {}


class TestSkipped:
    FIRST, LAST = (611002,), (611003,)

    def skips(self, *args, master=TERARA, **kwargs):
        main = Visit(*args, **kwargs)
        main.duel_master(master, DuelRecord(FakeFile()))
        return main.skips

    def test_which_talk(self):
        assert self.skips(['talk', 'duel', 'talk'], ['victory']) == [(self.FIRST,), (self.LAST,)]
        assert self.skips(['talk'], ['victory'], pages={'talk': 'prep'}) == [(self.FIRST,)]
        # The last one alone: the quest is gone after it. Still in the log: it may be either
        assert self.skips(['talk']) == [(self.LAST,)]
        assert self.skips(['talk'], log=(LISTED, LISTED)) == [(self.FIRST, self.LAST)]
        assert self.skips(['talk'], pages={'talk': ''}) == [(self.FIRST, self.LAST)]

    def test_not_of_the_quest(self):
        # Before the first row and after the duel
        assert self.skips(['talk', 'duel'], ['victory'], over=(1, 3)) == [(), (self.FIRST,), ()]
        assert self.skips(['talk', 'duel'], ['defeat'], over=(2,)) == [(), (self.FIRST,)]

    def test_talk_of_two_dialogues(self):
        franta = next(master_of(a) for a in DuelArea.instances.values() if a.quest == 400106)
        assert franta.first == (611010, 611012)
        log = (['新芽山谷强者对决·五'], GONE)
        assert self.skips(['talk', 'duel'], ['defeat'], over=(2,), master=franta, log=log) == [(franta.first,)]

    def test_line(self, monkeypatch):
        lines = []
        monkeypatch.setattr('tasks.kiboduel.master.logger.info', lines.append)
        KiboDuel.master_skip_log(TERARA, TERARA.first)
        KiboDuel.master_skip_log(TERARA, TERARA.first, TERARA.last)
        KiboDuel.master_skip_log(TERARA)
        name = '新芽山谷强者对决·一: skipped dialogue '
        assert lines == [f'{name}611002', f'{name}611002 or 611003', f'{name}that is not of the quest']


class Screens(KiboDuel):
    """The device shows one screen after the other, half a second each, the last one stays"""

    def __init__(self, monkeypatch, screens, row='talk'):
        self.screens, self.shown, self.taps, self.now, self.row = list(screens), '', [], 0., row
        self.device = SimpleNamespace(image=np.full((720, 1280, 3), 99, np.uint8), click_record_remove=lambda b: 0,
                                      click=lambda b: self.taps.append(b.name))
        monkeypatch.setattr('alasio.base.timer.time.perf_counter', lambda: 1000 + self.now)

    def loop(self, timeout=None, **kwargs):
        end = self.now + timeout
        while self.now < end:
            self.shown = self.screens.pop(0) if len(self.screens) > 1 else self.screens[0]
            yield
            self.now += 0.5

    def is_in_main(self):
        return self.shown in ('hud', 'row')

    def appear(self, button, **kwargs):
        return button.name in {'story': ('STORY_SKIP',), 'choice': ('STORY_SKIP',), 'line': ('STORY_AUTO',),
                               'reward': ('GET_REWARD',), 'prep': ('DUEL_EDIT',)}.get(self.shown, ())

    def appear_then_click(self, button, interval=None):
        if self.shown == 'result' and button.name == 'DUEL_VICTORY_EXIT':
            self.taps.append('exit')
            return True
        return False

    def match_multi(self, button, search='full'):
        return [1] if self.shown == 'choice' and button.name == 'STORY_OPTION' else []

    def handle_story_skip(self, interval=2):
        if self.shown in ('story', 'choice'):
            self.taps.append('skip')
        return self.shown in ('story', 'choice')

    def handle_reward(self, interval=2):
        if self.shown == 'reward':
            self.taps.append('reward')
        return self.shown == 'reward'

    def handle_guide_card(self, interval=1):
        return False

    def master_row_read(self, master):
        return (self.row, 'ROW') if self.shown == 'row' else None

    def click_interval(self, button, interval=1):
        self.taps.append(button)
        return True


class TestPages:
    def test_waits_through_pages(self, monkeypatch):
        # The result page, a dialogue over the HUD and a reward before the row: seconds off the HUD do not count
        main = Screens(monkeypatch, ['result', *['story'] * 20, 'hud', 'reward', *['hud'] * 5, 'row'])
        assert main.master_row_wait(TERARA) == 'talk' and main.master_left == ''
        assert main.taps[0] == 'exit' and 'reward' in main.taps

    def test_no_row(self, monkeypatch):
        main = Screens(monkeypatch, ['hud'])
        assert main.master_row_wait(TERARA) == '' and main.master_left == '' and 5 <= main.now < 7

    def test_choice(self, monkeypatch):
        main = Screens(monkeypatch, ['choice'])
        assert main.master_row_wait(TERARA) == '' and main.master_left == 'choice' and main.taps == []
        # Over the world, before the row is tapped
        main = Screens(monkeypatch, ['choice'])
        assert main.master_tap(TERARA, 'talk') == '' and main.master_left == 'choice' and main.taps == []

    def test_choice_of_the_quest(self, monkeypatch):
        # Its answers are skipped, in the dialogue of the row and, of a talk of two, in the next one
        main = Screens(monkeypatch, ['row', 'story', 'choice', 'choice', 'hud'])
        assert main.master_tap(TERARA, 'talk') == 'talk' and main.master_left == ''
        assert main.taps == ['ROW', 'skip', 'skip', 'skip'] and main.master_skip_take() and not main.master_skip_take()
        main = Screens(monkeypatch, ['hud', 'choice', 'row'])
        assert main.master_row_wait(TERARA, own=True) == 'talk'
        # The row of the duel has no dialogue of its own
        main = Screens(monkeypatch, ['row', 'choice'], row='duel')
        assert main.master_tap(TERARA, 'duel') == '' and main.master_left == 'choice' and main.taps == ['ROW']
        # SKIP does not go past them: the player's
        main = Screens(monkeypatch, ['row', 'choice'])
        assert main.master_tap(TERARA, 'talk') == '' and main.master_left == 'choice' and main.now < 15

    def test_skip_not_pressed(self, monkeypatch):
        # SKIP without AUTO or the eye next to it is not tapped: it ends before the game counts as stuck
        main = Screens(monkeypatch, ['row', 'story'])
        main.handle_story_skip = lambda: False
        assert main.master_tap(TERARA, 'talk') == '' and main.master_left == 'unknown' and main.now < 40

    def test_line_without_skip(self, monkeypatch):
        main = Screens(monkeypatch, ['row', *['line'] * 9, 'hud'])
        assert main.master_tap(TERARA, 'talk') == 'talk'
        assert main.taps == ['ROW', 'MASTER_LINE'] and not main.master_skip_take()
        # It does not go on: before the game counts as stuck (60 s)
        for screens in (['row', 'line'], ['line']):
            main = Screens(monkeypatch, screens)
            assert main.master_tap(TERARA, 'talk') == '' and main.master_left == 'unknown' and main.now < 40

    def test_unknown_page(self, monkeypatch):
        main = Screens(monkeypatch, ['row', 'question'])
        assert main.master_tap(TERARA, 'talk') == '' and main.master_left == 'unknown'
        assert main.taps == ['ROW'] and main.now < 40

    def test_talk(self, monkeypatch):
        main = Screens(monkeypatch, ['row', 'story', 'story', 'reward', 'hud'])
        assert main.master_tap(TERARA, 'talk') == 'talk'
        assert main.taps == ['ROW', 'skip', 'skip', 'reward']
        assert Screens(monkeypatch, ['row', 'story', 'prep']).master_tap(TERARA, 'talk') == 'prep'

    def test_row_goes_without_a_talk(self, monkeypatch):
        main = Screens(monkeypatch, ['row', 'hud'])
        assert main.master_tap(TERARA, 'talk') == '' and main.master_left == ''


class TestLog:
    @image('story/journal_side.webp')
    def test_list(self, main: KiboDuel):
        lines = [row.ocr_text for row in OCR_JOURNAL_LIST.detect_and_ocr(main.device.image)]
        assert '木灵朵与巨树之家' in lines and '宝石之争' in lines
        assert not quests_listed(lines, TERARA.names) and not quests_listed(lines, TERARA.others)

    def test_names(self):
        assert TERARA.names == ('新芽山谷强者对决', '芽吹の谷の強者対決')
        assert TERARA.others == ('奇波对决地区等级', 'キボファイトエリアレベル')
        assert quests_listed(LISTED, TERARA.names) and quests_listed(['芽吹の谷の強者対決・1'], TERARA.names)
        assert not quests_listed(['弗利斯强者对决·一'], TERARA.names)
        # No other quest of the game shares a row with one of the others
        assert all(not master_of(a).others for a in DuelArea.instances.values()
                   if a.quest and master_of(a) and a.id != 103)

    def test_character_misread(self):
        assert quests_listed(['新芽山各强者对决·一'], TERARA.names)
        assert quests_listed(['芽吹の谷の強者対抉'], TERARA.names)
        # No other quest of the game is taken for one of them
        names = {name for a in DuelArea.instances.values() if a.quest for name in quest_names(Quest.find(a.quest))}
        for a in DuelArea.instances.values():
            master = a.quest and master_of(a)
            if master:
                own = set(master.names)
                assert not quests_listed(names - own, master.names)
                others = [q for q in Quest.instances.values() if not set(quest_names(q)) & own]
                assert [q.cn for q in others if quests_listed(quest_names(q), master.names)] == []

    def test_read_to_the_end(self, monkeypatch):
        rows = [f'{kind} {n}' for n in range(12) for kind in ('quest', 'map')]
        # Wherever the list stands when it opens
        for at in (0, 8, 14):
            lines = self.journal(monkeypatch, rows, at)
            assert lines[:10] == rows[:10] and set(lines) == set(rows)
        assert self.journal(monkeypatch, rows[:6]) == rows[:6]

    def test_not_the_whole_list(self, monkeypatch):
        rows = [f'{kind} {n}' for n in range(12) for kind in ('quest', '新芽山谷')]
        rows[1::2] = ['新芽山谷'] * 12
        # A glide over more than a screen
        assert self.journal(monkeypatch, rows, step=12) is None
        # A swipe that does not take
        assert set(self.journal(monkeypatch, rows, lost=(3,))) == set(rows)
        # A list longer than what is read, one that does not come in, a tab that says it is empty
        assert self.journal(monkeypatch, [str(n) for n in range(200)]) is None
        assert self.journal(monkeypatch, []) is None
        assert self.journal(monkeypatch, [], empty='暂无该类型的任务') == []

    @staticmethod
    def journal(monkeypatch, rows, at=0, step=4, lost=(), empty=''):
        """A list that shows 10 lines, a swipe moves it by `step`, swipes number `lost` do not"""
        state = SimpleNamespace(at=at, swipes=0)
        main = Screens(monkeypatch, ['log'])
        main.ui_ensure = lambda page: None

        def swipe(start, end, **kwargs):
            state.swipes += 1
            if state.swipes not in lost:
                move = step if end[1] < start[1] else -step
                state.at = max(min(state.at + move, len(rows) - 10), 0)
        main.device.swipe = swipe
        monkeypatch.setattr('tasks.kiboduel.master.QUEST_TAB', SimpleNamespace(set=lambda state, main: True))
        monkeypatch.setattr('tasks.kiboduel.master.OCR_JOURNAL_LIST', SimpleNamespace(
            detect_and_ocr=lambda image: [SimpleNamespace(ocr_text=t) for t in rows[state.at:state.at + 10]]))
        monkeypatch.setattr('tasks.kiboduel.master.OCR_JOURNAL_EMPTY', SimpleNamespace(
            ocr_single_line=lambda image: empty))
        return main.master_journal()


class TestChoice:
    @image('story/dialogue.webp')
    def test_dialogue_without_one(self, main: KiboDuel):
        assert main.match_multi(STORY_OPTION, search=None) == []

    @image('story/dialogue.webp')
    def test_open_choice(self, main: KiboDuel):
        # The icon of an answer where the game puts it
        icon = image_load('assets/story/STORY_OPTION.webp')
        height, width = icon.shape[:2]
        main.device.image = main.device.image.copy()
        main.device.image[353:353 + height, 838:838 + width] = icon
        assert not main.master_page(Timer(30)) and main.master_left == 'choice'
        assert not main.device.clicks


class TestFight:
    def test_deck_never_read(self):
        # Its power stays 0, a loss with it does not park the duel
        main = KiboDuel.__new__(KiboDuel)
        main.duel_deck, retries = [], []
        main.duel_play = lambda: 'defeat'
        main.duel_joined = lambda: None
        main.duel_retry = lambda: retries.append(1) or True
        record = DuelRecord(FakeFile())
        record.power = 225
        assert main.duel_fight(3001, record) == ('defeat', 3)
        assert len(retries) == 2


class TestNext:
    def test_reason_kept(self):
        # Only a look at a higher level of the region drops it
        main = Visit([])
        for looked, kept in (([], True), ([(0, [])], True), ([(1, FLORIS_1)], True), ([(3, DONE_3)], True),
                             ([(4, LEVEL_4)], False)):
            record = DuelRecord(FakeFile())
            record.left_to_player(3001, 'choice')
            main.duel_blocked_report(looked, record)
            assert (3001 in record.left) is kept, looked
    def test_after_the_last_duelist(self):
        record = DuelRecord(FakeFile())
        main = Visit([])
        assert main.duel_master_next([(3, DONE_3)], record) == TERARA
        assert main.duel_master_next([(3, [*DONE_3[:-1], ('赫露娅', False)])], record) is None
        assert main.duel_master_next([(3, DONE_3)], record, skip={3001}) is None

    @pytest.mark.parametrize('log', [([LAST.names[0]], GONE), (GONE,)])
    def test_after_the_last_level(self, log):
        # Played now or before: he is not named again, the log is looked at once a week
        record = DuelRecord(FakeFile())
        looked = [(9, LEVEL_9)]
        main = Visit(['talk'], log=log)
        assert main.duel_master_next(looked, record) == LAST
        main.duel_master(LAST, record)
        main.duel_blocked_report(looked, record)
        assert record.quests == [] and main.duel_master_next(looked, record) is None
        now = record.left[LAST.stage][0]
        assert record.away(LAST.stage, now + 6 * 86400) and not record.away(LAST.stage, now + 7 * 86400)

    def test_waits_like_a_duelist(self):
        record = DuelRecord(FakeFile())
        main = Visit([])
        record.power = 200
        record.lost(3001, 200)
        record.lost(3001, 200)
        assert main.duel_master_next([(3, DONE_3)], record) is None
        record.power = 210
        assert main.duel_master_next([(3, DONE_3)], record) == TERARA

    def test_visited_once_a_run(self, monkeypatch):
        # The level does not open: the run ends with the quest named, it does not visit him again
        main = Visit([])
        record = DuelRecord(FakeFile())
        visits = []
        monkeypatch.setattr(DuelRecord, 'for_config', classmethod(lambda cls, config: record))
        main.config = SimpleNamespace()
        main.duel_map_open = main.duel_map_panel_close = lambda: True
        main.duel_map_leave = lambda: None
        main.duel_pick = lambda record, skip: (None, None, [(3, DONE_3)])
        main.duel_master = lambda master, record: visits.append(master.stage) or (False, 1)
        assert main.duel_challenges() == 1
        assert visits == [3001] and record.quests == ['新芽山谷强者对决·一']
