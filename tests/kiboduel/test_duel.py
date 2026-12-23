from types import SimpleNamespace

import pytest

from alasio.base.timer import Timer
from alasio.testing.screenshot import image

from assets.base.popup.asset import POPUP_CONFIRM
from assets.kiboduel.asset import (
    DUEL_AUTO_LOCKED, DUEL_CHECK, DUEL_DEFEAT, DUEL_EDIT, DUEL_EDITOR_SAVE, DUEL_EXIT, DUEL_FORFEIT_CHECK,
    DUEL_FORFEIT_CONFIRM, DUEL_PAUSE, DUEL_SLOT_EMPTY, DUEL_START, DUEL_TEAM_SHORT)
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
