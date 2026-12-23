from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from alasio.base.image.imfile import image_load
from alasio.base.timer import Timer
from alasio.testing.screenshot import image

from assets.story.asset import STORY_OPTION
from module.exception import GameStuckError, NeedPlayerError
from module.ui.draggable_list import DragList
from tasks.kiboduel.keywords import DuelArea, DuelQuestStage, DuelStage
from tasks.kiboduel.kiboduel import KiboDuel
from tasks.kiboduel.master import MASTER_AFTER_DUEL, MASTER_NAME_ROW, master_of, master_row, quest_names
from tasks.kiboduel.record import DuelRecord
from tasks.story.keywords import Quest
from tasks.story.side_journal import JOURNAL_AREA, OCR_JOURNAL_LIST, TrackedNote, quests_listed, rows_moved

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

    def exists(self):
        return bool(self.data)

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


    def test_row_by_name(self):
        # Live 12-23: 奇波对决·忒拉拉 and 乌尔 after the first talk
        assert master_row([('奇波对决·忒拉拉', BOX), ('乌尔', BOX)], TERARA) == ('duel', BOX)
        assert master_row([('キボファイト・テララ', BOX)], TERARA) == ('duel', BOX)
        # The text of a step tells more, wherever it stands
        rows = [('奇波对决·忒拉拉', BOX), ('强者对决', (1, 2, 3, 4))]
        assert master_row(rows, TERARA) == ('talk', (1, 2, 3, 4))
        assert master_row(rows, TERARA, won=True) == ('talk', (1, 2, 3, 4))
        assert master_row(rows[:1], TERARA, won=True) is None

    def test_row_of_everyone(self):
        # No duelist of the world and no other master has the row of a master, but 村长 with three duels of his own
        masters = [m for m in (master_of(a) for a in DuelArea.instances.values() if a.quest) if m]
        assert len(masters) == 9 and all(len(m.named) == 2 for m in masters)
        names = {(s.cn, s.jp) for cls in (DuelStage, DuelQuestStage) for s in cls.instances.values()}
        for master in masters:
            for row in (0, 1):
                texts = [MASTER_NAME_ROW[row].format(pair[row]) for pair in names]
                assert [t for t in texts if master_row([(t, BOX)], master)] == [master.named[row]]
        assert {m.named[0]: m.levels for m in masters if m.levels} == {'奇波对决·村长': (40, 50, 70)}
        # The level tells his own duel from them
        assert all(DuelQuestStage.find(m.stage).recommend_level not in m.levels for m in masters)

    @image('kiboduel/prep_ready.webp')
    def test_level(self, main: KiboDuel):
        # A trial of 20
        assert main.master_other_stage(replace(TERARA, levels=(20, 50)))
        assert not main.master_other_stage(replace(TERARA, levels=(40, 50))) and not main.master_other_stage(TERARA)


class Visit(KiboDuel):
    """
    A visit to the master without a device: the rows he shows one after the other, the results of the duels, the quest
    log at each look
    """
    config = None
    other_stage = False
    device = SimpleNamespace(stuck_record_clear=lambda: None, click_record_clear=lambda: None)

    def __init__(self, rows, results=(), reached=True, pages=(), log=(LISTED, GONE), left=None, over=(),
                 tracked='米蒂的成人礼', listed=True):
        self.over, self.skips = over, []
        self.tracked, self.tracks, self.listed = tracked, [], listed
        self.note_file = FakeFile()
        self.rows, self.results, self.is_reached = list(rows), list(results), reached
        self.pages, self.log, self.left = dict(pages), list(log), dict(left or {})
        self.calls, self.walks, self.waits = [], [], []

    def journal_read(self, find=()):
        return self.log.pop(0)

    def journal_tracked(self):
        return self.tracked

    def track_note(self):
        return TrackedNote(self.note_file)

    def track(self, names):
        # `listed`: what becomes of it, an error is raised
        self.tracks.append(names)
        if isinstance(self.listed, Exception):
            raise self.listed
        if self.listed:
            self.tracked = names if isinstance(names, str) else names[0]
        return self.listed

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

    def master_other_stage(self, master):
        return self.other_stage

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
    def test_another_duel_in_his_row(self):
        main, record = Visit(['duel', 'talk']), DuelRecord(FakeFile())
        main.other_stage = True
        assert main.duel_master(TERARA, record) == (False, 0)
        assert record.left[TERARA.stage][1] == 'stage' and record.away(TERARA.stage)
        assert TERARA.stage not in main.calls and main.tracked == '米蒂的成人礼'

    def test_whole_quest(self):
        main = Visit(['talk', 'duel', 'talk'], ['victory'])
        assert main.duel_master(TERARA, DuelRecord(FakeFile())) == (True, 1)
        assert main.calls == ['talk', 'duel', 3001, 'talk', 'main', 'main']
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
        assert main.calls == ['duel', 3001, 'exit', 'main', 'main']

    def test_stuck_talk(self):
        main = Visit(['talk'], pages={'talk': ''})
        assert main.duel_master(TERARA, DuelRecord(FakeFile())) == (False, 0)
        # Up to him a second time, not more
        assert main.calls == ['talk', 'talk', 'main', 'main'] and len(main.walks) == 2

    def test_tap_opens_nothing_once(self):
        # Live 12-23 15:19: the row went, the world HUD stayed; the next try opened the duel
        main = Visit(['duel', 'talk'], ['victory'])
        tap, tries = main.master_tap, []

        def first_lost(master, kind):
            tries.append(kind)
            return '' if len(tries) == 1 else tap(master, kind)
        main.master_tap = first_lost
        assert main.duel_master(TERARA, DuelRecord(FakeFile())) == (True, 1)
        assert tries == ['duel', 'duel', 'talk'] and len(main.walks) == 2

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
        monkeypatch.setattr('tasks.kiboduel.kiboduel.Login', lambda config, device: SimpleNamespace(
            app_restart=lambda: main.calls.append('restart')))
        record = DuelRecord(FakeFile())
        main = Visit(['talk', 'duel', 'talk'], ['victory'], left={look: reason})
        assert not main.duel_master(TERARA, record)[0]
        # The quest log is opened after it, for the quest tracked before
        assert main.calls[-2:] == ['restart', 'main'] and main.calls.count('main') == 1
        assert main.tracked == '米蒂的成人礼'
        assert record.left[3001][1] == reason and record.away(3001) and record.absences == {}


class TestTracked:
    QUEST = '米蒂的成人礼'

    def test_put_back(self):
        main = Visit(['talk', 'duel', 'talk'], ['victory'])
        noted = []
        main.duel_start = lambda: noted.append(main.track_note()) or True
        assert main.duel_master(TERARA, DuelRecord(FakeFile())) == (True, 1)
        # Noted in the file for as long as it is changed
        assert [(note.name, note.ours) for note in noted] == [(self.QUEST, [TERARA.names])]
        assert main.track_note().name is None
        assert main.tracks == [TERARA.names, self.QUEST] and main.tracked == self.QUEST
        assert main.calls[-1] == 'main'

    @pytest.mark.parametrize('error', [ValueError('own'), GameStuckError('stuck'), NeedPlayerError('player'),
                                       KeyboardInterrupt()])
    def test_after_an_error(self, error):
        main = Visit(['talk'])

        def tap(master, kind):
            raise error
        main.master_tap = tap
        with pytest.raises(type(error)):
            main.duel_master(TERARA, DuelRecord(FakeFile()))
        if isinstance(error, ValueError):
            assert main.tracked == self.QUEST and main.track_note().name is None
        else:
            # The page is left for the scheduler: nothing tapped, noted for the next run
            assert main.tracks == [TERARA.names] and main.calls == [] and main.track_note().name == self.QUEST

    def test_first_error_is_raised(self):
        main = Visit(['talk'])

        def tap(master, kind):
            main.listed = GameStuckError('gone')
            raise ValueError('own')
        main.master_tap = tap
        with pytest.raises(ValueError, match='own'):
            main.duel_master(TERARA, DuelRecord(FakeFile()))
        assert main.track_note().name == self.QUEST

    def test_open_note_is_kept(self):
        # Not put back after the visit before: no visit, the quest noted is not replaced by ours
        main = Visit(['talk'], tracked='新芽山谷强者对决·一', listed=False)
        main.track_note().add(self.QUEST, TERARA.names)
        assert main.duel_master(TERARA, DuelRecord(FakeFile())) == (False, 0)
        assert main.track_note().name == self.QUEST and main.walks == [] and main.tracks == [self.QUEST]
        assert not main.track_begin('新芽山谷强者对决·一', TERARA.names) and main.track_note().name == self.QUEST

    def test_not_readable(self):
        # Nothing is changed that could not be put back
        record = DuelRecord(FakeFile())
        main = Visit(['talk'], tracked=None)
        assert main.duel_master(TERARA, record) == (False, 0)
        assert main.tracks == [] and main.walks == [] and main.track_note().name is None and record.absences == {}

    def test_may_be_two(self):
        record = DuelRecord(FakeFile())
        main = Visit(['talk'], tracked='缘结一会—')
        assert main.duel_master(TERARA, record) == (False, 0)
        assert main.tracks == [] and main.walks == [] and main.track_note().name is None and main.calls == ['main']

    def test_not_taken(self):
        record = DuelRecord(FakeFile())
        main = Visit(['talk'], listed=False)
        assert main.duel_master(TERARA, record) == (False, 0)
        assert main.walks == [] and main.track_note().name is None and record.absences == {}

    def test_players_own_choice(self):
        # Tracked by the player already: nothing to change or put back
        main = Visit(['talk', 'duel', 'talk'], ['victory'], tracked='新芽山谷强者对决·一')
        assert main.duel_master(TERARA, DuelRecord(FakeFile())) == (True, 1)
        assert main.tracks == []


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
                               'reward': ('GET_REWARD',), 'level': ('DUEL_LEVEL_UP',),
                               'prep': ('DUEL_EDIT',)}.get(self.shown, ())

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
        assert main.master_tap(TERARA, 'talk') == '' and main.master_left == '' and 10 <= main.now < 13

    def test_page_opens_late(self, monkeypatch):
        main = Screens(monkeypatch, ['row', *['hud'] * 16, 'prep'], row='duel')
        assert main.master_tap(TERARA, 'duel') == 'prep' and main.taps == ['ROW']

    def test_level_up(self, monkeypatch):
        # Live 12-23: 新芽山谷 Ⅲ to Ⅳ came after the last talk, the visit ended on it as a page not known
        main = Screens(monkeypatch, ['row', 'story', *['level'] * 80, 'hud'])
        assert main.master_tap(TERARA, 'talk') == 'talk' and main.master_left == ''
        assert 'CLICK_BLANK_CONTINUE' in [getattr(tap, 'name', tap) for tap in main.taps]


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
        # A drag that does not take
        assert set(self.journal(monkeypatch, rows, lost=(3,))) == set(rows)
        # A list longer than what is read, one that does not come in, a tab that says it is empty
        assert self.journal(monkeypatch, [str(n) for n in range(200)]) is None
        assert self.journal(monkeypatch, []) is None
        assert self.journal(monkeypatch, [], empty='暂无该类型的任务') == []

    def test_no_drag_too_many(self, monkeypatch):
        rows = [f'{kind} {n}' for n in range(12) for kind in ('quest', 'map')]
        rows[6], rows[14] = '宝石之争', '传承意志'
        drags = []
        # The quest shows on the first screen, or on the way to the end; the pin tells the top
        assert self.journal(monkeypatch, rows, find=('宝石之争',), drags=drags) == rows[:10] and not drags
        lines = self.journal(monkeypatch, rows, find=('传承意志',), pinned=True, drags=drags)
        assert '传承意志' in lines and len(drags) == 2
        # On the way up, from the end of the list
        assert '宝石之争' in self.journal(monkeypatch, rows, at=14, find=('宝石之争',))
        drags.clear()
        assert set(self.journal(monkeypatch, rows, pinned=True, drags=drags)) == set(rows)
        # 4 to the end, one more and a slow one, away from it and back to it
        assert len(drags) == 8

    @pytest.mark.parametrize('pinned', [True, False])
    @pytest.mark.parametrize('lines', [2, 8, 10])
    def test_one_screen(self, monkeypatch, lines, pinned):
        # It never moves: known from the room under the last row, else after drags both ways
        rows = [f'{kind} {n}' for n in range(5) for kind in ('quest', 'map')][:lines]
        drags = []
        assert self.journal(monkeypatch, rows, pinned=pinned, drags=drags) == rows
        assert len(drags) == (2 if lines < 10 else 10)

    @pytest.mark.parametrize('first', range(1, 10))
    def test_wrong_end(self, monkeypatch, first):
        # The game takes no drag for a while, the list goes on: no answer without those rows
        rows = [f'{kind} {n}' for n in range(24) for kind in ('quest', 'map')]
        for count in range(1, 12):
            lost = range(first, first + count)
            lines = self.journal(monkeypatch, rows, step=8, pinned=True, lost=lost)
            assert lines is None or set(lines) == set(rows) or first == 1 and count >= 10 and lines == rows[:10]
            assert count > 5 or lines is not None

    @pytest.mark.parametrize('late', [1, 2, 3, 5, 9])
    @pytest.mark.parametrize('only', [None, 1, 2, 5, 7, 8])
    def test_drag_shows_late(self, monkeypatch, late, only):
        # Live 12-23: the list stood still for two looks after the finger, a second drag went past a screen
        rows = [f'{kind} {n}' for n in range(24) for kind in ('quest', 'map')]
        lines = self.journal(monkeypatch, rows, step=8, pinned=True, late=late, only=only)
        assert lines is None or set(lines) == set(rows)
        # Later than is waited for in every drag: no answer is fine, a wrong one is not
        assert lines is not None or only is None and late > 2

    def test_rows_moved(self):
        rows = [('宝石之争', (85, 85, 200, 105)), ('新芽山谷', (85, 106, 200, 126)),
                ('传承意志', (85, 147, 200, 167)), ('新芽山谷', (85, 168, 200, 188))]
        on = [(text, (box[0], box[1] - 61, box[2], box[3] - 61)) for text, box in rows]
        assert rows_moved(rows, rows) == 0 and rows_moved(rows, on) == 61 and rows_moved(on, rows) == -61
        # The last row alone, one name misread, a map alone is on many rows
        assert rows_moved(rows, on[2:]) == 61
        assert rows_moved(rows, [('室石之争', on[0][1]), *on[1:]]) == 61
        assert rows_moved(rows, on[3:]) is None and rows_moved(rows, []) is None

    @staticmethod
    def journal(monkeypatch, rows, at=0, step=4, lost=(), empty='', find=(), pinned=False, drags=None,
                late=0, only=None):
        """
        A list that shows 10 lines, a drag moves it by `step`, drags number `lost` do not. It shows `late` looks after
        the drag, with `only` for the drag of that number
        """
        state = SimpleNamespace(at=at, drags=0, coming=[])
        main = Screens(monkeypatch, ['log'])
        main.ui_ensure = lambda page: None
        main.match_multi = lambda button, search='full': [SimpleNamespace(area=(54, 97, 70, 118))] if pinned else []
        loop = main.loop
        x1, y1, x2, y2 = JOURNAL_AREA
        line = (y2 - y1) // 10
        content = np.random.default_rng(1).integers(0, 255, (max(len(rows), 10), 2, 2, 3), np.uint8)
        content = content.repeat(line // 2, 1).repeat(148, 2).reshape(-1, 296, 3)

        def moved(move):
            state.at = max(min(state.at + move, len(rows) - 10), 0)
            image = np.full((720, 1280, 3), 99, np.uint8)
            image[y1:y1 + 10 * line, x1:x1 + 296] = content[state.at * line:(state.at + 10) * line]
            main.device.image = image

        def looks(timeout=None, **kwargs):
            seconds = getattr(timeout, 'limit', timeout)
            for _ in loop(timeout=seconds):
                state.coming = [(left - 1, move) for left, move in state.coming]
                for move in [move for left, move in state.coming if left < 0]:
                    moved(move)
                state.coming = [c for c in state.coming if c[0] >= 0]
                yield

        def drag(start, end, **kwargs):
            state.drags += 1
            if drags is not None:
                drags.append(start)
            if state.drags not in lost:
                move = step if end[1] < start[1] else -step
                if abs(end[1] - start[1]) < 0.5 * (y2 - y1):
                    # The one away from an end
                    move //= 2
                if late and only in (None, state.drags):
                    state.coming.append((late, move))
                else:
                    moved(move)
        moved(0)
        main.loop, main.device.drag, main.device.click_record_pop = looks, drag, lambda b: 0
        monkeypatch.setattr(DragList, 'slow', Timer(1800))
        monkeypatch.setattr('tasks.story.side_journal.QUEST_TAB', SimpleNamespace(set=lambda state, main: True))
        monkeypatch.setattr('tasks.story.side_journal.OCR_JOURNAL_LIST', SimpleNamespace(
            detect_and_ocr=lambda image: [
                SimpleNamespace(ocr_text=t, box=(x1, y1 + n * line, x2, y1 + (n + 1) * line))
                for n, t in enumerate(rows[state.at:state.at + 10])]))
        monkeypatch.setattr('tasks.story.side_journal.OCR_JOURNAL_EMPTY', SimpleNamespace(
            ocr_single_line=lambda image: empty))
        return main.journal_read(find)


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

    @pytest.mark.parametrize('log, named', [(GONE, False), (['奇波对决中心的挑战'], True), (None, True)])
    def test_last_level_without_a_master(self, log, named):
        # 弗利斯 Ⅸ, a course the player goes through: named until the log does not have it any more
        gate = DuelArea.find(209)
        rows = [(s.cn, True) for s in DuelStage.instances.values()
                if s.kind == 'region' and (s.area, s.tier) == (gate.area, gate.level)]
        record = DuelRecord(FakeFile())
        main = Visit([], log=(log,))
        main.duel_final_look([(9, rows)], record)
        main.duel_blocked_report([(9, rows)], record)
        assert record.quests == ([gate.quest_cn] if named else [])
        # The log is left alone for a week, the fake has no second one
        if not named:
            main.duel_final_look([(9, rows)], record)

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
