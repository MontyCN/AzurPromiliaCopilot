from types import SimpleNamespace

import numpy as np
import pytest

from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image

from module.exception import GameStuckError
from tasks.story.keywords import Quest
from tasks.story.side_journal import (
    OCR_JOURNAL_PANEL, SideJournal, TrackedNote, is_quest, names_missed, quests_listed, same_quest)

NAMES = ('新芽山谷强者对决', '芽吹の谷の強者対決')
ROWS = ['米蒂的成人礼', '缘结一会·一', '缘结一会·二', '宝石之争', '新芽山谷强者对决·一', '传承意志']


def paste(main, name, x, y):
    icon = image_load(f'assets/story/quest/{name}.webp')
    main.device.image[y:y + icon.shape[0], x:x + icon.shape[1]] = icon


class TestLook:
    @image('story/journal_side.webp')
    def test_none(self, main: SideJournal):
        # A diamond in the row of the quest selected, 追踪目标, no pin over the tab
        assert main.journal_tracked_look() == ''

    @image('story/journal_side.webp')
    def test_tracked(self, main: SideJournal):
        main.device.image = main.device.image.copy()
        paste(main, 'QUEST_TAB_SIDE_TRACKED', 686, 595)
        # One is tracked, not seen which
        assert main.journal_tracked_look() is None
        paste(main, 'QUEST_TRACKED_ROW', 54, 97)
        assert main.journal_tracked_look() == '木灵朵与巨树之家'

    @image('story/journal_main.webp')
    def test_other_tab(self, main: SideJournal):
        assert main.journal_tracked_look() is None


class TestPanel:
    @image('story/journal_side.webp')
    def test_name(self, main: SideJournal):
        panel = OCR_JOURNAL_PANEL.ocr_single_line(main.device.image)
        assert quests_listed([panel], ('木灵朵与巨树之家',)) and not quests_listed([panel], ('宝石之争',))


@pytest.mark.parametrize('name, text, same', [
    ('米蒂的成人礼', '米蒂的成人礼', True), ('米蒂的成人礼', '宝石之争', False),
    # One character misread, short names as well
    ('宝石之争', '室石之争', True), ('宝石之争', '口宝石之争', True), ('米蒂的成人礼', '米蒂的戌人礼', True),
    # The parts of a series, a stray character before the name
    ('缘结一会·一', '缘结一会·二', False), ('缘结一会·一', '口缘结一会二', False),
    ('缘结一会·二', '口缘结一会二', True),
    # 一 read as a dash is dropped: any part
    ('缘结一会·一', '缘结一会—', None), ('缘结一会·二', '缘结一会—', None),
    ('新芽山谷强者对决·一', '新芽山各强者对决·一', True), ('新芽山谷强者对决·一', '新芽山谷强者对决·五', False),
    # Newer than the data
    ('全新的一个任务', '全新的一个任务', True), ('全新的一个任务', '全新的一个仟务', None),
    ('全新的一个任务', '宝石之争', False),
])
def test_same_quest(name, text, same):
    assert same_quest(name, text) is same


def test_same_quest_jp():
    series = {}
    for quest in Quest.instances.values():
        if quest.jp and quest.jp[-1] in '12' and quest.jp[-2] in '・･':
            series.setdefault(quest.jp[:-1], set()).add(quest.jp)
    pairs = [sorted(names) for names in series.values() if len(names) == 2]
    assert pairs
    for one, two in pairs:
        assert same_quest(one, one) and same_quest(two, two) and same_quest(one, two) is False


def test_panel_line():
    # The map follows the name, its first character is no numeral of the series
    assert same_quest('缘结一会·一', '缘结一会一弗利斯城邦', tail=True)
    assert same_quest('缘结一会·二', '缘结一会一弗利斯城邦', tail=True) is False
    assert same_quest('木灵朵与巨树之家', '木灵朵与巨树之家家园', tail=True)


def test_names_missed():
    # Live 12-23: the first screen, one between two rows, the end
    tops = [85, 106, 148, 168, 208, 229, 270, 290, 330, 350, 393, 412, 451, 474, 516, 535]
    between = [94, 114, 153, 176, 217, 238, 277, 299, 338, 360, 400, 422, 461, 483, 522, 544]
    for screen in (tops, between, tops[:2], tops[:1], []):
        assert not names_missed(screen)
    # The upper half of the first row, or the lower half of the last one, is out of the list
    assert not names_missed([90, *[top - 24 for top in between[2:]]])
    assert not names_missed(tops[:-1])
    # A name between, the first one, a whole row
    for index in range(0, 14, 2):
        assert names_missed(tops[:index] + tops[index + 1:])
        assert index == 0 or names_missed(tops[:index] + tops[index + 2:])
    # A map is no name
    assert not names_missed(tops[:3] + tops[4:])


def test_is_quest():
    # A series without its number, and one quest in each language
    assert is_quest(NAMES, '新芽山谷强者对决·三') and is_quest(NAMES, '新芽山谷强者对决·三弗利斯城邦', tail=True)
    names = Quest.find(next(q.id for q in Quest.instances.values() if q.cn == '缘结一会·二'))
    names = (names.cn, names.jp)
    assert is_quest(names, '缘结一会·二') and is_quest(names, '缘结一会·一') is False


class FakeFile:
    def __init__(self):
        self.data = None

    def exists(self):
        return self.data is not None

    def load(self):
        return self.data

    def save(self, data):
        self.data = data


class Log(SideJournal):
    """
    The quest log on tab 长路余音: opens on the tracked quest at the top. A tap on a row selects it, 追踪目标 tracks
    it and leaves for the big map; taps number `lost` do nothing
    """

    def __init__(self, monkeypatch, tracked='', rows=ROWS, lost=(), read=None):
        # `read`: name -> what the OCR makes of it on the tracked row
        self.read = read or {}
        self.rows, self.now_tracked, self.lost = list(rows), tracked, lost
        self.opened, self.selected, self.taps, self.now = False, '', 0, 0.
        self.file = FakeFile()
        self.device = SimpleNamespace(image=np.zeros((720, 1280, 3), np.uint8), stuck_record_clear=lambda: None,
                                      click_record_clear=lambda: None)
        monkeypatch.setattr('alasio.base.timer.time.perf_counter', lambda: 1000 + self.now)
        monkeypatch.setattr('tasks.story.side_journal.OCR_JOURNAL_PANEL', SimpleNamespace(
            ocr_single_line=lambda image: f'{self.selected}新芽山谷'))

    def loop(self, timeout=None, **kwargs):
        end = self.now + timeout
        while self.now < end:
            yield
            self.now += 0.5

    def track_note(self):
        return TrackedNote(self.file)

    def ui_goto_main(self):
        self.opened = False

    def journal_side(self):
        if not self.opened:
            self.opened = True
            self.rows.sort(key=lambda name: name != self.now_tracked)
            self.selected = self.rows[0]

    def ui_page_appear(self, page):
        return self.opened

    def journal_tracked_look(self):
        return self.read.get(self.now_tracked, self.now_tracked)

    def journal_read(self, find=()):
        self.journal_side()
        self.journal_rows = [(name, (0, y, 1, 1)) for y, name in enumerate(self.rows)]
        return self.rows

    def tap(self):
        self.taps += 1
        return self.taps not in self.lost

    def click_interval(self, button, interval=1):
        if button.name == 'TRACK_CANCEL':
            if self.tap():
                self.now_tracked = ''
        elif self.tap():
            self.selected = self.rows[button.button[1]]
        return True

    def appear(self, button, **kwargs):
        tracked = self.selected == self.now_tracked
        return {'QUEST_TRACK_TARGET': not tracked, 'QUEST_TRACKED_ROW': tracked}[button.name]

    def appear_then_click(self, button, interval=None):
        if not self.appear(button):
            return False
        if self.tap():
            self.now_tracked = self.selected
            self.opened = False
        return True


class TestTrack:
    @pytest.mark.parametrize('lost', [(), (1,), (2,), (1, 3)])
    def test_track(self, monkeypatch, lost):
        main = Log(monkeypatch, tracked=ROWS[0], lost=lost)
        assert main.track(NAMES) is True and main.now_tracked == '新芽山谷强者对决·一'
        assert main.track(ROWS[0]) is True and main.now_tracked == ROWS[0]

    def test_not_in_the_log(self, monkeypatch):
        main = Log(monkeypatch, tracked=ROWS[0], rows=ROWS[:4])
        assert main.track(NAMES) is None and main.taps == 0
        # A line that may be it: neither tapped nor taken for its absence
        main = Log(monkeypatch, tracked=ROWS[0], rows=[ROWS[0], '缘结一会—'])
        assert main.track('缘结一会·二') is False and main.taps == 0

    def test_never_another_quest(self, monkeypatch):
        # The row does not take the taps: the button of the quest selected before is left alone
        main = Log(monkeypatch, tracked='', lost=range(1, 99))
        assert main.track(NAMES) is False and main.now_tracked == ''

    @pytest.mark.parametrize('player, now, lost', [
        ('缘结一会·二', '新芽山谷强者对决·一', ()),
        # Its twin is no proof
        ('缘结一会·二', '缘结一会·一', ()),
        # None was tracked
        ('', '新芽山谷强者对决·一', (1,)),
        # The game tracks none after a quest is done
        ('', '', ())])
    def test_restore(self, monkeypatch, player, now, lost):
        main = Log(monkeypatch, tracked=now, lost=lost)
        main.track_note().add(player, NAMES)
        assert main.track_restore(main.track_note()) and main.now_tracked == player


class TestNote:
    PLAYER, DUEL, SIDE = ROWS[0], (ROWS[4],), (ROWS[3], '宝石争奪戦')
    DASH = {'新芽山谷强者对决·一': '新芽山谷强者对决—', '缘结一会·一': '缘结一会—', '缘结一会·二': '缘结一会—'}

    def left(self, main):
        """The next run of a task"""
        main.opened = False
        main.track_end(later=True)
        return main.track_note().name

    def test_one_run(self, monkeypatch):
        main = Log(monkeypatch, tracked=self.PLAYER)
        with main.track_hold():
            for names in (self.SIDE, self.DUEL):
                main.track_player(names)
                assert main.track(names) is True
            note = main.track_note()
            assert note.name == self.PLAYER and note.ours == [self.SIDE, self.DUEL]
        assert main.now_tracked == self.PLAYER and main.track_note().name is None

    def test_nothing_noted(self, monkeypatch):
        # Not even a look at the quest log
        main = Log(monkeypatch, tracked=self.PLAYER)
        with main.track_hold():
            pass
        assert not main.opened and main.file.data is None

    @pytest.mark.parametrize('error', [ValueError('own'), GameStuckError('stuck')])
    def test_error(self, monkeypatch, error):
        main = Log(monkeypatch, tracked=self.PLAYER)
        with pytest.raises(type(error)):
            with main.track_hold():
                main.track_player(self.SIDE)
                main.track(self.SIDE)
                raise error
        # The page is left for the scheduler, the next run puts it back
        assert main.now_tracked == (self.PLAYER if isinstance(error, ValueError) else self.SIDE[0])
        assert self.left(main) is None and main.now_tracked == self.PLAYER

    def test_two_tasks(self, monkeypatch):
        # One died with its quest tracked and it is not put back: the next one does not take that for the player's
        main = Log(monkeypatch, tracked=self.PLAYER)
        assert main.track_begin(main.journal_tracked(), self.DUEL)
        main.lost = range(1, 99)
        with main.track_hold():
            main.track_player(self.SIDE)
            assert main.track_note().name == self.PLAYER
            main.lost = ()
        assert main.now_tracked == self.PLAYER and main.track_note().name is None

    def test_chosen_since(self, monkeypatch):
        main = Log(monkeypatch, tracked=ROWS[5])
        main.track_note().add(self.PLAYER, self.DUEL)
        assert self.left(main) is None and main.now_tracked == ROWS[5]

    def test_twin_chosen_since(self, monkeypatch):
        main = Log(monkeypatch, tracked=ROWS[2])
        main.track_note().add(self.PLAYER, (ROWS[1], '縁結び・一'))
        assert self.left(main) is None and main.now_tracked == ROWS[2]
        # A line that never tells is taken for ours: the note must not stay open for ever
        main = Log(monkeypatch, tracked=ROWS[1], read=self.DASH)
        main.track_note().add(self.PLAYER, (ROWS[1],))
        assert self.left(main) is None and main.now_tracked == self.PLAYER

    def test_tracked_by_the_game_in_the_run(self, monkeypatch):
        main = Log(monkeypatch, tracked=ROWS[5])
        main.track_note().add(self.PLAYER, self.DUEL)
        main.track_end()
        assert main.now_tracked == self.PLAYER

    def test_not_in_the_log(self, monkeypatch):
        # Done by the player, or a row not seen: two runs have to say so, the end of a run proves nothing
        main = Log(monkeypatch, tracked='', rows=ROWS[1:])
        main.track_note().add(self.PLAYER, self.DUEL)
        main.track_end()
        assert main.track_note().name == self.PLAYER and main.track_note().missed == 0
        assert self.left(main) == self.PLAYER and self.left(main) is None

    def test_not_put_back(self, monkeypatch):
        main = Log(monkeypatch, tracked=self.DUEL[0], lost=range(1, 99))
        main.track_note().add(self.PLAYER, self.DUEL)
        for _ in range(3):
            assert self.left(main) == self.PLAYER
        main.lost = ()
        assert self.left(main) is None and main.now_tracked == self.PLAYER

    def test_not_read(self, monkeypatch):
        # Read after the first quest of the run it would be one of the run
        main = Log(monkeypatch, tracked=self.PLAYER)
        names = [None, self.SIDE[0]]
        main.journal_tracked = lambda: names.pop(0)
        with main.track_hold():
            main.track_player(self.SIDE)
            main.track_player(self.DUEL)
            assert names == [self.SIDE[0]] and main.track_note().name is None

    def test_scheduler_error_is_raised(self, monkeypatch):
        main = Log(monkeypatch, tracked=self.DUEL[0])
        main.track_note().add(self.PLAYER, self.DUEL)

        def stuck():
            raise GameStuckError('gone')
        main.journal_tracked = stuck
        with pytest.raises(GameStuckError):
            self.left(main)
        assert main.track_note().name == self.PLAYER

    @pytest.mark.parametrize('player', [ROWS[0], ''])
    def test_dash_on_our_quest(self, monkeypatch, player):
        # The number of the duel quest is not read: tracked and put back all the same, also in a later run
        main = Log(monkeypatch, tracked=player, read=self.DASH)
        assert main.track_begin(main.journal_tracked(), NAMES) and main.now_tracked == ROWS[4]
        main.track_end()
        assert main.now_tracked == player and main.track_note().name is None
        main = Log(monkeypatch, tracked=ROWS[4], read=self.DASH)
        main.track_note().add(player, NAMES)
        assert self.left(main) is None and main.now_tracked == player

    def test_dash_on_the_players_quest(self, monkeypatch):
        # Which part it is can not be noted: a visit changes nothing, a run goes on without a note
        main = Log(monkeypatch, tracked=ROWS[2], read=self.DASH)
        assert not main.track_begin(main.journal_tracked(), NAMES) and main.taps == 0
        with main.track_hold():
            main.track_player(self.SIDE)
            assert main.track_note().name is None

    def test_finished_by_the_run(self, monkeypatch):
        # The player's own quest is done in the run: the log without it is read at its end and once more
        main = Log(monkeypatch, tracked=self.PLAYER)
        with main.track_hold():
            main.track_player(self.SIDE)
            main.rows, main.now_tracked, main.opened = ROWS[1:], '', False
            main.track_finished(self.SIDE)
            assert main.track_note().missed == 0
            main.track_finished((self.PLAYER, ''))
            assert main.track_note().name == self.PLAYER
        assert main.track_note().name is None

    def test_finished_was_misread(self, monkeypatch):
        # It is in the log on the second reading
        main = Log(monkeypatch, tracked=self.PLAYER)
        with main.track_hold():
            main.track_player(self.SIDE)
            main.track(self.SIDE)
            main.track_finished((self.PLAYER, ''))
        assert main.now_tracked == self.PLAYER and main.track_note().name is None

    def test_note_dropped_in_the_run(self, monkeypatch):
        # Missed by an earlier run, then done by this one: what is tracked after it is not the player's choice
        main = Log(monkeypatch, tracked=self.DUEL[0], lost=range(1, 99))
        note = main.track_note()
        note.add(self.PLAYER, self.DUEL)
        note.miss()
        with main.track_hold():
            main.lost = ()
            main.track_player((self.PLAYER, ''))
            main.track_finished((self.PLAYER, ''))
            assert main.track_note().name is None
            main.track_player(self.SIDE)
            assert main.track(self.SIDE) and main.track_note().name is None
        assert main.track_note().name is None
