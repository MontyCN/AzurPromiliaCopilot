from types import SimpleNamespace

import pytest

from alasio.base.timer import Timer
from alasio.testing.screenshot import image

from assets.base.page.asset import MENU_BACK
from assets.base.popup.asset import POPUP_CONFIRM
from assets.kiboduel.asset import (
    DUEL_AUTO_LOCKED, DUEL_CHECK, DUEL_DEFEAT, DUEL_EDIT, DUEL_EDITOR_GIVE_UP, DUEL_EDITOR_SAVE, DUEL_EXIT,
    DUEL_FIRST, DUEL_FORFEIT_CHECK, DUEL_FORFEIT_CONFIRM, DUEL_PAUSE, DUEL_SLOT_EMPTY, DUEL_START, DUEL_TEAM_SHORT)
from module.exception import GameStuckError
from tasks.base.page import page_duel_editor, page_duel_prep, page_duel_result, page_main
from tasks.kiboduel.keywords import DuelStage
from tasks.kiboduel.kiboduel import KiboDuel
from tasks.map.keywords import WorldInteraction_34


def clicks(main):
    return [str(c) for c in main.device.clicks]


def still(main, monkeypatch, frames):
    """The same frame every half second, the game counts as stuck after `frames` of them"""
    now = [0.]

    def screenshot():
        now[0] += 0.5
        if now[0] > frames / 2:
            raise GameStuckError
        return main.device.image
    monkeypatch.setattr(main.device, 'screenshot', screenshot)
    monkeypatch.setattr(main.device, 'stuck_record_clear', lambda: None, raising=False)
    monkeypatch.setattr(main.device, 'click_record_clear', lambda: None, raising=False)
    monkeypatch.setattr('alasio.base.timer.time.perf_counter', lambda: 1000 + now[0])
    return now


class TestDuelWorld:
    @image('kiboduel/world_duelist.webp')
    def test_interaction(self, main: KiboDuel):
        # Next to 燎焰 after world_goto: the row 奇波对决·燎焰 right of the character, world_interact 34 奇波对决·{0}
        assert main.is_in_main()
        rows = main.interact_rows(WorldInteraction_34)
        assert [r.matched_keyword for r in rows] == [WorldInteraction_34]
        assert main.interact_row(WorldInteraction_34) is not None

    @image('kiboduel/world_duelist.webp')
    def test_rows(self, main: KiboDuel):
        # The row is found by its icon, the name tells whose it is
        for name in (None, DuelStage.find(1001)):
            row, = main.duel_rows(name)
            x1, y1, x2, y2 = row.button
            assert 780 <= x1 < x2 <= 920 and 350 <= y1 < y2 <= 380
        assert main.duel_rows(DuelStage.find(1002)) == []

    @image('kiboduel/prep_ready.webp')
    def test_no_rows(self, main: KiboDuel):
        assert main.duel_rows() == []

    @image('kiboduel/world_duelist.webp')
    def test_row_ends_the_walk(self, main: KiboDuel):
        main.minimap = SimpleNamespace(position=(1., 2.))
        assert main.is_duelist_near not in main.nav_interrupts()
        main.duel_target, main.duel_other = DuelStage.find(1001), Timer(60)
        assert main.nav_interrupted() == 'is_duelist_near'
        assert main.duel_seen and main.duel_seen_at == (1., 2.)
        # The row of another duelist is read once, not on every frame
        main.duel_target, main.duel_seen = DuelStage.find(1002), False
        assert not main.is_duelist_near() and main.duel_other.started()
        main.duel_target = DuelStage.find(1001)
        assert not main.is_duelist_near() and not main.duel_seen

    @pytest.mark.parametrize('gait', ['', 'walk', 'run'])
    @image('kiboduel/world_duelist.webp')
    def test_row_that_does_not_open(self, main: KiboDuel, gait, monkeypatch):
        now = still(main, monkeypatch, frames=100)
        assert not main.duel_talk(DuelStage.find(1001), timeout=1, gait=gait, limit=20)
        assert main.duel_row_seen and len(main.device.clicks) > 3
        assert now[0] < 25

    @pytest.mark.parametrize('gait', ['', 'walk', 'run'])
    @image('kiboduel/map_floris.webp')
    def test_unknown_page_is_stuck(self, main: KiboDuel, gait, monkeypatch):
        # Neither the world nor the prep page: the records that end a stuck game are left alone
        still(main, monkeypatch, frames=100)
        cleared = []
        monkeypatch.setattr(main.device, 'stuck_record_clear', lambda: cleared.append(1), raising=False)
        monkeypatch.setattr(main, 'handle_story_skip', lambda: False)
        with pytest.raises(GameStuckError):
            main.duel_talk(DuelStage.find(1001), timeout=1, gait=gait)
        assert not cleared

    @image('kiboduel/prep_ready.webp')
    def test_talk_done(self, main: KiboDuel):
        # The prep page ends the talk, nothing is tapped
        assert main.duel_talk()
        assert not main.device.clicks


class TestDuelPrep:
    @image('kiboduel/prep_team_short.webp')
    def test_team_short(self, main: KiboDuel):
        # 6 trial kibo and 2 empty slots: the button reads 编成8只奇波开启对决, not 开始对决
        assert main.appear(DUEL_EDIT)
        assert not main.appear(DUEL_START)
        assert main.appear(DUEL_TEAM_SHORT)

    @image('kiboduel/prep_ready.webp')
    def test_ready(self, main: KiboDuel):
        assert main.appear(DUEL_CHECK)
        assert main.appear(DUEL_EDIT)
        assert main.appear(DUEL_START)
        assert not main.appear(DUEL_TEAM_SHORT)
        assert not main.appear(DUEL_EDITOR_SAVE)


class TestDuelEditor:
    @image('kiboduel/editor_two_empty.webp')
    def test_two_empty(self, main: KiboDuel):
        assert main.appear(DUEL_EDITOR_SAVE)
        assert not main.appear(DUEL_EDIT)
        assert len(main.match_multi(DUEL_SLOT_EMPTY, search=None)) == 2
        cards = main.duel_box_candidates()
        # The trial kibo of the first six cards are in the team, the highest own kibo come first: 菜鸡 Lv.50
        # (second row, third card) and 蓬尾狐 Lv.50 (fourth row, last card)
        assert [level for level, _ in cards[:2]] == [50, 50]
        assert sorted(card.name for _, card in cards[:2]) == ['DUEL_BOX_2_1', 'DUEL_BOX_3_3']
        assert all(not card.name.startswith(('DUEL_BOX_0_0', 'DUEL_BOX_1_0')) for _, card in cards)

    @image('kiboduel/editor_full.webp')
    def test_full(self, main: KiboDuel):
        assert main.appear(DUEL_EDITOR_SAVE)
        assert main.match_multi(DUEL_SLOT_EMPTY, search=None) == []


CN_QUESTION, JP_QUESTION = '是否保存和应用当前设置?', '現在の設定を保存して適用しますか?'


class Editor(KiboDuel):
    """
    The prep page and the deck editor, a look every half second: `short` kibo are missing in the saved deck, `changed`
    is an unsaved change, `reads` what is read of the question about it, look by look, the last one stays. 放弃 keeps
    the saved deck, 保存修改 beside it is never tapped (petDuelEditCore; live on JP 12-24, CN by the data).
    After the save the editor shows once more with `again`, the hint of the short deck stays `late` seconds, and for
    good with `refused`
    """
    SHOWN = {'prep': {DUEL_EDIT, DUEL_START}, 'editor': {DUEL_EDITOR_SAVE, MENU_BACK},
             'question': {DUEL_EDITOR_GIVE_UP}, 'duel': {DUEL_FIRST}}

    def __init__(self, page, short=0, changed=False, reads=(CN_QUESTION,), box=9, again=False,
                 late=0., refused=False):
        self.page, self.short, self.changed, self.reads, self.box = page, short, changed, list(reads), box
        self.again, self.late, self.refused, self.hint = again, late, refused, 0.
        self.device = SimpleNamespace(image=self)
        self.taps, self.saved, self.now = [], 0, 1000.

    def loop(self, timeout=None, **kwargs):
        for _ in range(40):
            self.now += 0.5
            yield

    def appear(self, button, **kwargs):
        if self.page == 'prep' and (self.short or self.now < self.hint):
            return button in (DUEL_EDIT, DUEL_TEAM_SHORT)
        return button in self.SHOWN[self.page]

    def appear_then_click(self, button, **kwargs):
        if not self.appear(button):
            return False
        self.taps.append(button.name)
        if button is MENU_BACK:
            self.page = 'question' if self.changed else 'prep'
        elif button is DUEL_EDITOR_GIVE_UP:
            self.page, self.changed = 'prep', False
        else:
            self.page = {DUEL_EDIT: 'editor', DUEL_START: 'duel'}[button]
        return True

    def duel_prep_levels(self):
        return []

    def duel_team_fill(self):
        assert self.page == 'editor'
        if self.box < self.short:
            self.changed = True
            return False
        self.page, self.hint = 'editor' if self.again else 'prep', self.now + self.late
        if self.refused:
            self.changed = self.again
        else:
            self.short, self.saved = 0, self.saved + 1
        return True


class Filling(KiboDuel):
    """
    The deck editor with `empty` places under the real loops, a look every `look` seconds. A drag fills one, or none
    if the game takes no kibo. The box shows 16 cards
    """
    def __init__(self, empty, look, takes=True):
        self.empty, self.look, self.takes = empty, look, takes
        self.device = SimpleNamespace(image=None, screenshot=self.screenshot)
        self.now, self.looks, self.drags, self.saved = 1000., 0, 0, False

    def screenshot(self):
        self.now += self.look
        self.looks += 1

    def appear(self, button, **kwargs):
        return button is (DUEL_EDIT if self.saved else DUEL_EDITOR_SAVE)

    def appear_then_click(self, button, **kwargs):
        assert button is DUEL_EDITOR_SAVE and not self.empty
        self.saved = True
        return True

    def match_multi(self, button, **kwargs):
        assert button is DUEL_SLOT_EMPTY
        return ['slot'] * self.empty

    def duel_box_candidates(self):
        return [(80 - i, SimpleNamespace(name=f'card {i}')) for i in range(16)]

    def duel_drag(self, source, target):
        self.drags += 1
        self.empty -= self.takes


class TestEditorLeft:
    @pytest.fixture(autouse=True)
    def patched(self, monkeypatch):
        self.mains = []
        monkeypatch.setattr('tasks.kiboduel.duel.read_dialog',
                            lambda image: image.reads.pop(0) if len(image.reads) > 1 else image.reads[0])
        monkeypatch.setattr('tasks.kiboduel.duel.save_frame', lambda *args, **kwargs: 'frame')
        monkeypatch.setattr('alasio.base.timer.time.perf_counter',
                            lambda: self.mains[-1].now if self.mains else 1000.)

    def editor(self, *args, **kwargs):
        self.mains.append(Editor(*args, **kwargs))
        return self.mains[-1]

    def test_opened_by_a_tap(self):
        # Nobody here opened it: what was changed in it is not saved
        for changed in (False, True):
            main = self.editor('editor', changed=changed)
            assert main.duel_start() and not main.saved
            assert main.taps == ['MENU_BACK', *['DUEL_EDITOR_GIVE_UP'] * changed, 'DUEL_START']

    def test_short(self):
        main = self.editor('prep', short=1)
        assert main.duel_start() and main.saved == 1
        assert main.taps == ['DUEL_EDIT', 'DUEL_START']
        # Open and short: left first, opened again for the place that is empty in the saved deck
        main = self.editor('editor', short=1, changed=True)
        assert main.duel_start() and main.saved == 1
        assert main.taps == ['MENU_BACK', 'DUEL_EDITOR_GIVE_UP', 'DUEL_EDIT', 'DUEL_START']

    def test_shown_again(self):
        # The deck is saved: left once more, the duel goes on
        main = self.editor('prep', short=1, again=True)
        assert main.duel_start() and main.saved == 1
        assert main.taps == ['DUEL_EDIT', 'MENU_BACK', 'DUEL_START']

    @pytest.mark.parametrize('late', [1.5, 4.])
    def test_hint_late(self, late):
        # The hint of the short deck goes a moment after the save: the editor stays closed
        main = self.editor('prep', short=1, late=late)
        assert main.duel_start() and main.saved == 1
        assert main.taps == ['DUEL_EDIT', 'DUEL_START']

    @pytest.mark.parametrize('again, left', [(False, []), (True, ['MENU_BACK', 'DUEL_EDITOR_GIVE_UP'])])
    def test_stays_short(self, again, left):
        # The save did nothing: no duel, the editor is not opened a second time
        main = self.editor('prep', short=1, refused=True, again=again)
        assert not main.duel_start() and not main.saved
        assert main.page == 'prep' and main.taps == ['DUEL_EDIT', *left] and main.now < 1010

    def test_fill_slow(self):
        # The limit is 90 s and 180 looks, both: a slow device fills all eight places
        main = Filling(empty=8, look=15.)
        self.mains.append(main)
        assert main.duel_team_fill() and main.saved
        assert main.drags == 8 and main.now > 1090

    @pytest.mark.parametrize('look', [0.3, 10.])
    def test_fill_ends(self, look):
        # No kibo is taken: every card is tried once, nothing is saved
        main = Filling(empty=2, look=look, takes=False)
        self.mains.append(main)
        assert not main.duel_team_fill() and not main.saved
        assert main.drags == 16

    def test_box_empty(self):
        main = self.editor('prep', short=3, box=1)
        assert not main.duel_start() and not main.saved
        assert main.page == 'prep' and main.taps == ['DUEL_EDIT', 'MENU_BACK', 'DUEL_EDITOR_GIVE_UP']

    @pytest.mark.parametrize('reads', [
        (CN_QUESTION,), (JP_QUESTION,), ('', CN_QUESTION), ('', '是否', '是否保存', CN_QUESTION)])
    def test_question(self, reads):
        # The text fades in
        main = self.editor('editor', changed=True, reads=reads)
        assert main.duel_editor_leave() and main.taps == ['MENU_BACK', 'DUEL_EDITOR_GIVE_UP']

    def test_other_question(self):
        # Its left button may do anything
        main = self.editor('editor', changed=True, reads=['是否放弃对决?'])
        assert not main.duel_start() and main.page == 'question' and main.taps == ['MENU_BACK']

    @image('kiboduel/editor_full.webp')
    def test_arrow(self, main: KiboDuel):
        assert main.appear(MENU_BACK) and not main.appear(DUEL_EDITOR_GIVE_UP)

    @image('kiboduel/jp_editor_question.webp')
    def test_give_up(self, main: KiboDuel):
        # 諦める left, 変更を保存 right from x 752 on
        assert not main.appear(DUEL_EDIT) and not main.appear(DUEL_EDITOR_SAVE) and not main.appear(MENU_BACK)
        assert main.appear_then_click(DUEL_EDITOR_GIVE_UP)
        x1, y1, x2, y2 = main.device.clicks[-1].button
        assert 580 < x1 < x2 < 735 and 442 < y1 < y2 < 482

    @image('base/popup_confirm.webp')
    def test_give_up_cn(self, main: KiboDuel):
        # The same dialog on CN with another question: its X is in the same place, so 放弃 of the deck is there by the
        # data (pageCommonTip), not seen live on CN
        assert main.appear(DUEL_EDITOR_GIVE_UP)


class TestDuelBattle:
    @image('kiboduel/battle.webp')
    def test_battle(self, main: KiboDuel):
        # Auto battle is locked below the region level III
        assert main.appear(DUEL_PAUSE)
        assert main.appear(DUEL_AUTO_LOCKED)
        assert not main.is_in_main()
        # A duel left running: any task's popup handling pauses it to give it up
        assert main.ui_additional()
        assert clicks(main) == ['DUEL_PAUSE']

    @image('kiboduel/forfeit_dialog.webp')
    def test_forfeit_dialog(self, main: KiboDuel):
        # 是否放弃对决？ with 取消 / 放弃对决: not the 提示 dialog, the duel leftover handler confirms it
        assert main.appear(DUEL_FORFEIT_CHECK)
        assert main.appear(DUEL_FORFEIT_CONFIRM)
        assert not main.appear(POPUP_CONFIRM)
        assert main.ui_additional()
        assert clicks(main) == ['DUEL_FORFEIT_CONFIRM']

    @image('kiboduel/defeat.webp')
    def test_defeat(self, main: KiboDuel):
        assert main.appear(DUEL_DEFEAT)
        assert main.appear(DUEL_EXIT)


def test_duels_needed():
    from tasks.kiboduel.kiboduel import duels_needed
    # Monday, nothing done: one today, the weekly is reached on the days left
    assert duels_needed(daily=1, weekly=3, days_left=6) == 1
    # Saturday with the week untouched: two today, one on Sunday
    assert duels_needed(daily=1, weekly=3, days_left=1) == 2
    # Sunday: the whole week at once
    assert duels_needed(daily=1, weekly=3, days_left=0) == 3
    # Done today, the weekly will be reached on the next days
    assert duels_needed(daily=0, weekly=2, days_left=3) == 0
    # Weekly done, the daily still wants its one
    assert duels_needed(daily=1, weekly=0, days_left=5) == 1


class TestDuelPages:
    @image('kiboduel/level_up.webp')
    def test_level_up(self, main: KiboDuel):
        clicks = []
        main.device.click = lambda button: clicks.append(str(button))
        assert main.handle_duel_level_up() and clicks == ['CLICK_BLANK_CONTINUE']
        # Not twice at once
        assert not main.handle_duel_level_up() and len(clicks) == 1

    @image('kiboduel/prep_ready.webp')
    def test_no_level_up(self, main: KiboDuel):
        assert not main.handle_duel_level_up()

    @image('kiboduel/prep_ready.webp')
    def test_prep(self, main: KiboDuel):
        assert main.ui_get_current_page() == page_duel_prep
        assert page_main in page_duel_prep.links

    @image('kiboduel/editor_two_empty.webp')
    def test_editor(self, main: KiboDuel):
        assert main.ui_get_current_page() == page_duel_editor
        assert page_duel_prep in page_duel_editor.links

    @image('kiboduel/defeat.webp')
    def test_result(self, main: KiboDuel):
        assert main.ui_get_current_page() == page_duel_result
        assert page_duel_result.links[page_main] == DUEL_EXIT


class TestDuelMapGuide:
    @image('kiboduel/map_guide_deselect.webp')
    def test_deselect_bubble(self, main: KiboDuel):
        # The tutorial of the first visit of the map (another player's error report 12-21): 请取消选择这位对决者 right
        # of 燎焰, the back key and taps on the map are ignored, the duelist of the bubble is tapped
        main.duel_map_deselect()
        assert clicks(main) == ['DUEL_MAP_GUIDE_DUELIST']
        assert 128 <= main.device.clicks[0].area[1] <= 141 <= main.device.clicks[0].area[3]

    @image('kiboduel/map_tier1.webp')
    def test_no_bubble(self, main: KiboDuel):
        assert not main.duel_map_guide_deselect()
