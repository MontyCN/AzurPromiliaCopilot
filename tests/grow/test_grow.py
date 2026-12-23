import pytest
from alasio.base.image.imfile import image_load
from alasio.ext import env
from alasio.testing.screenshot import image

from assets.grow.kibo.asset import FEED_CHECK, FRUIT_CHECK, FRUIT_MINUS, TEAM_CHECK
from assets.grow.level.asset import CELL_MINUS, LEVEL_CAPPED, LEVEL_UP_POPUP
from assets.grow.soul.asset import SOUL_ENHANCE, SOUL_MINUS, SOUL_PICKER_CHECK
from tasks.base.page import (
    Page, page_character, page_kibo, page_level, page_menu, page_soul, page_soul_picker, page_soul_replace)
from tasks.grow.character import (
    OCR_CHAR_EXP, OCR_CHAR_LEVEL, OCR_PLAYER_LEVEL, POPUP_BLANK, Stats, leading_number, roster_selected)
from tasks.grow.content import stage_of, unlock_player_level
from tasks.grow.grow import Grow
from tasks.grow.keywords import ExpItem, GrowLine
from tasks.grow.soul import parse_level_cap
from tasks.dungeon.keywords import DailyDungeon

CRYSTAL = {i.exp: i for i in ExpItem.of('hero_soul')}
FRUIT = {i.exp: i for i in ExpItem.of('kibo')}


@pytest.mark.parametrize('file, row', [
    ('grow/character_avatar', 2), ('grow/character_member', 1), ('grow/gear_tab', 1), ('grow/gear_tab_empty', 6),
    ('grow/gear_tab_fading', None), ('grow/star_tab', 2), ('grow/star_rank_ready', 1), ('planner/jp_gear_tab', 1),
    ('planner/jp_star_char2', 2), ('planner/star_tab_full', 0), ('planner/star_tab_partial', 1),
    ('planner/character_no_kibo', None), ('affinity/character_pengpeng', 4),
])
def test_roster_selected(file, row):
    # The portrait with the white ring, on every tab
    assert roster_selected(image_load(f'{env.PROJECT_ROOT}/collection/{file}.webp')) == row


class TestCharacterPage:
    @image('grow/character_avatar.webp')
    def test_avatar(self, main: Grow):
        assert main.ui_get_current_page() == page_character
        assert main.roster_team_rows() == [0, 1, 2]
        assert OCR_CHAR_LEVEL.ocr_single_line(main.device.image) == 32
        assert OCR_CHAR_EXP.ocr_single_line(main.device.image) == (1646, 654, 2300)
        assert main.character_kibo_level() == 50

    @image('grow/character_member.webp')
    def test_member(self, main: Grow):
        assert main.ui_get_current_page() == page_character
        assert main.roster_team_rows() == [0, 1, 2]
        assert OCR_CHAR_LEVEL.ocr_single_line(main.device.image) == 49
        assert OCR_CHAR_EXP.ocr_single_line(main.device.image) == (2046, 1954, 4000)
        # "23⁄乌尔", the slash after the level is not a digit
        assert main.character_kibo_level() == 23

    @image('grow/character_member.webp')
    def test_stats_member(self, main: Grow):
        # 末音 Lv49 with her gear: 2913 / 696 / 116 (the 装备 summary had 2443+512 at Lv50)
        assert main.character_stats_read() == Stats(hp=2913, atk=696, defence=116)

    @image('grow/character_avatar.webp')
    def test_stats_avatar(self, main: Grow):
        assert main.character_stats_read() == Stats(hp=2611, atk=359, defence=80)

    @image('base/menu.webp')
    def test_player_level(self, main: Grow):
        assert main.ui_get_current_page() == page_menu
        assert leading_number(OCR_PLAYER_LEVEL.ocr_single_line(main.device.image).replace('Lv.', '')) == 20


class TestLevelPanel:
    @image('grow/level_panel.webp')
    def test_panel(self, main: Grow):
        assert main.ui_get_current_page() == page_level
        panel = main.level_panel_read()
        assert (panel.level, panel.exp, panel.total) == (32, 1646, 2300)
        assert panel.uni == 903018
        assert not panel.capped
        assert panel.stock == {CRYSTAL[100]: 84, CRYSTAL[500]: 50, CRYSTAL[2000]: 29, CRYSTAL[5000]: 1}
        assert all(cell.given == 0 for cell in panel.cells)

    @image('grow/level_given.webp')
    def test_given(self, main: Grow):
        assert main.ui_get_current_page() == page_level
        given = {cell.item: cell.given for cell in main.level_cells()}
        assert given == {CRYSTAL[100]: 1, CRYSTAL[500]: 0, CRYSTAL[2000]: 25, CRYSTAL[5000]: 1}
        # The ring previews the level the given items reach: 55100 exp from Lv32 1646/2300
        panel = main.level_panel_read()
        assert (panel.level, panel.exp) == (50, 46)
        assert GrowLine.hero().level_after(32, 1646, 55100, 100)[:2] == (50, 46)

    @image('grow/level_given.webp')
    def test_cell_given(self, main: Grow):
        # The count of one cell alone, as read between two taps
        cells = {cell.item: cell for cell in main.level_cells()}
        assert main.cell_given(cells[CRYSTAL[2000]], CELL_MINUS) == 25
        assert main.cell_given(cells[CRYSTAL[500]], CELL_MINUS) == 0
        assert main.cell_given(cells[CRYSTAL[5000]], CELL_MINUS) == 1

    @image('grow/level_capped.webp')
    def test_capped(self, main: Grow):
        assert main.ui_get_current_page() == page_level
        assert main.appear(LEVEL_CAPPED)
        panel = main.level_panel_read()
        assert panel.capped
        assert panel.level == 50
        assert panel.cells == []

    @image('grow/level_up_popup.webp')
    def test_popup(self, main: Grow):
        assert main.appear(LEVEL_UP_POPUP)
        assert main.handle_level_up_popup()
        assert main.device.clicks[-1] == POPUP_BLANK

    @image('grow/level_panel.webp')
    def test_plan(self, main: Grow):
        panel = main.level_panel_read()
        fn = main.plan_fn(GrowLine.hero(), 50, reserve=2, uni_reserve=100000)
        plan = fn(panel)
        # 55054 exp to Lv50; 纯粹 is not given, one is all there is and 2 are kept
        assert CRYSTAL[5000] not in plan
        assert 55054 <= sum(item.exp * n for item, n in plan.items()) < 55054 + 500
        assert plan[CRYSTAL[2000]] <= 27
        # The team level-ups leave a week of daily level-ups: 7 more 普通 than the reserve
        keep = main.plan_fn(GrowLine.hero(), 50, reserve=2, uni_reserve=100000, keep_small=7)(panel)
        assert keep.get(CRYSTAL[100], 0) <= 84 - 2 - 7
        # 尤尼 above the reserve pays for 1000 exp only
        panel.uni = 100200
        assert sum(item.exp * n for item, n in main.plan_fn(
            GrowLine.hero(), 50, reserve=2, uni_reserve=100000)(panel).items()) <= 1000


class TestSoul:
    @image('grow/soul_replace.webp')
    def test_replace(self, main: Grow):
        assert main.ui_get_current_page() == page_soul_replace
        assert main.appear(SOUL_ENHANCE)

    @image('grow/soul_enhance.webp')
    def test_enhance(self, main: Grow):
        assert main.ui_get_current_page() == page_soul
        panel, cap = main.soul_read()
        assert (panel.level, cap, panel.exp, panel.total) == (6, 50, 0, 35)
        assert not panel.capped
        assert panel.uni == 902858

    @image('grow/soul_picker.webp')
    def test_picker(self, main: Grow):
        # The picker is over the level-up page, it is found first
        assert main.appear(SOUL_PICKER_CHECK)
        assert main.ui_get_current_page() == page_soul_picker
        cells = main.soul_cells()
        assert {cell.item: cell.count for cell in cells} == {
            CRYSTAL[100]: 82, CRYSTAL[500]: 49, CRYSTAL[2000]: 29, CRYSTAL[5000]: 1}
        assert {cell.item: cell.given for cell in cells}[CRYSTAL[100]] == 1
        # Only the experience items, never a 灵子 of the rows below
        assert len(cells) == 4

    @image('grow/soul_replace_30.webp')
    def test_replace_read(self, main: Grow):
        assert main.ui_get_current_page() == page_soul_replace
        assert main.soul_replace_read() == (30, 50, 0, 1750)

    @image('grow/soul_picker.webp')
    def test_picker_given(self, main: Grow):
        cells = {cell.item: cell for cell in main.soul_cells()}
        assert main.cell_given(cells[CRYSTAL[100]], SOUL_MINUS) == 1
        assert main.cell_given(cells[CRYSTAL[500]], SOUL_MINUS) == 0

    def test_parse(self):
        assert parse_level_cap('6 / 50') == (6, 50)
        assert parse_level_cap('30/50') == (30, 50)


class TestKibo:
    @image('grow/team_kibo.webp')
    def test_team(self, main: Grow):
        assert main.appear(TEAM_CHECK)
        assert main.is_kibo_detail()

    @image('grow/team_kibo_bright.webp')
    def test_team_bright(self, main: Grow):
        # The magnifier over a bright kibo
        assert main.appear(TEAM_CHECK)
        assert main.is_kibo_detail()

    @image('grow/feed.webp')
    def test_feed(self, main: Grow):
        assert main.appear(FEED_CHECK)
        assert not main.appear(FRUIT_CHECK)
        panel, cap = main.kibo_read()
        assert (panel.level, cap, panel.exp, panel.total) == (23, 50, 293, 400)
        assert not panel.capped

    @image('grow/fruit_given.webp')
    def test_fruits(self, main: Grow):
        assert main.appear(FRUIT_CHECK)
        cells = main.fruit_cells()
        assert {cell.item: cell.count for cell in cells} == {FRUIT[100]: 100, FRUIT[500]: 17, FRUIT[2000]: 16,
                                                             FRUIT[5000]: 0}
        assert {cell.item: cell.given for cell in cells} == {FRUIT[100]: 1, FRUIT[500]: 0, FRUIT[2000]: 0,
                                                             FRUIT[5000]: 0}

    @image('grow/fruit_given_second.webp')
    def test_fruits_second(self, main: Grow):
        # The - of the second card sits lower on its card than on the first
        cells = {cell.item: cell for cell in main.fruit_cells()}
        assert {item: cell.given for item, cell in cells.items()} == {FRUIT[100]: 0, FRUIT[500]: 1, FRUIT[2000]: 0,
                                                                      FRUIT[5000]: 0}
        assert cells[FRUIT[500]].count == 22
        assert main.cell_given(cells[FRUIT[500]], FRUIT_MINUS) == 1
        assert main.cell_given(cells[FRUIT[100]], FRUIT_MINUS) == 0

    @image('grow/kibo_box.webp')
    def test_box(self, main: Grow):
        assert main.ui_get_current_page() == page_kibo


class TestContent:
    def test_unlock(self):
        assert unlock_player_level('2004#25|13112#10102#1') == 25
        assert unlock_player_level('2004#1') == 1
        assert unlock_player_level('') == 0

    def test_stage(self):
        silver = DailyDungeon.find('银光闪闪')
        # 星识等级 25 opens III (2004#25), not IV (2004#35)
        assert stage_of(silver.stages, 'highest', 25).recommended_level == 45
        assert stage_of(silver.stages, 'II', 25).recommended_level == 35
        weapon = DailyDungeon.find('苍雷之卫')
        assert stage_of(weapon.stages, 'highest', 25).recommended_level == 50


class FakeConfig:
    """cross_get of the settings of other tasks"""

    def __init__(self, values):
        self.values = values

    def cross_get(self, task, group, arg, default=None):
        return self.values.get((task, group, arg), default)


class TestContentLevel:
    def test_owner_like(self):
        from tasks.grow.content import content_level
        config = FakeConfig({
            ('Dungeon', 'Scheduler', 'Enable'): True,
            ('Dungeon', 'Dungeon', 'Stage'): 'DailyDungeon_101',
            ('Dungeon', 'Dungeon', 'Difficulty'): 'highest',
            ('Dungeon', 'Dungeon', 'WeeklyWeapon'): 'none',
            ('Dungeon', 'Dungeon', 'WeeklyMaterial'): 'DailyDungeon_102',
            ('Weekly', 'Scheduler', 'Enable'): False,
            ('Crisis', 'Scheduler', 'Enable'): False,
        })
        # 星识等级 25: 银光闪闪 III and 结晶萃取 III, both recommended Lv45
        assert content_level(config, 25) == 45

    def test_weapon(self):
        from tasks.grow.content import content_level
        config = FakeConfig({
            ('Dungeon', 'Scheduler', 'Enable'): True,
            ('Dungeon', 'Dungeon', 'Stage'): 'DailyDungeon_101',
            ('Dungeon', 'Dungeon', 'Difficulty'): 'I',
            ('Dungeon', 'Dungeon', 'WeeklyWeapon'): 'DailyDungeon_301',
        })
        # 苍雷之卫 at 星识 25: II (Lv50, 2004#20) is the highest open
        assert content_level(config, 25) == 50

    def test_nothing_enabled(self):
        from tasks.grow.content import content_level
        assert content_level(FakeConfig({}), 25) == 0


class TestGear:
    @image('grow/gear_tab.webp')
    def test_gear_tab(self, main: Grow):
        from assets.grow.character.asset import EQUIP_TAB_ON
        from assets.grow.gear.asset import GEAR_ONE_KEY
        assert main.ui_get_current_page() == page_character
        assert main.appear(EQUIP_TAB_ON)
        assert main.appear(GEAR_ONE_KEY)

    @image('grow/gear_replace.webp')
    def test_replace(self, main: Grow):
        # The 装备替换 of a piece of gear is the page of the 灵子: the same title, 强化 and return arrow
        assert main.ui_get_current_page() == page_soul_replace
        assert main.appear(SOUL_ENHANCE)

    @image('grow/gear_enhance.webp')
    def test_enhance(self, main: Grow):
        from assets.grow.gear.asset import GEAR_ENHANCE_CHECK, GEAR_QUICK_OFF
        from tasks.grow.gear import OCR_GEAR_LEVEL
        assert main.appear(GEAR_ENHANCE_CHECK)
        assert main.appear(GEAR_QUICK_OFF)
        assert OCR_GEAR_LEVEL.ocr_single_line(main.device.image) == 0
        assert main.gear_enhance_affordable(uni_reserve=100000) == (True, 500, 931498)
        # The reserve stops it
        assert main.gear_enhance_affordable(uni_reserve=931200)[0] is False

    @image('grow/gear_enhance_short.webp')
    def test_enhance_short(self, main: Grow):
        from tasks.grow.gear import OCR_GEAR_LEVEL
        # The second material is short (its count in red): no 强化 although the 尤尼 are there
        assert OCR_GEAR_LEVEL.ocr_single_line(main.device.image) == 2
        assert main.gear_enhance_affordable(uni_reserve=100000)[0] is False

    @image('grow/star_tab.webp')
    def test_star(self, main: Grow):
        from assets.grow.gear.asset import STAR_ONE_KEY, STAR_TAB_ON
        assert main.ui_get_current_page() == page_character
        assert main.appear(STAR_TAB_ON) and main.appear(STAR_ONE_KEY)

    @image('grow/soul_replace_avatar.webp')
    def test_soul_name(self, main: Grow):
        assert main.soul_replace_name().cn == '远古秘钥'
        assert main.soul_replace_read() == (6, 50, 0, 35)


class TestLivePopups:
    """Screens the live run of round 2 met (2026-12-04 00:04-00:25)"""

    @image('grow/star_confirm.webp')
    def test_star_confirm(self, main: Grow):
        from assets.grow.gear.asset import STAR_CANCEL, STAR_CONFIRM
        from tasks.base.page import page_star_confirm
        assert main.ui_get_current_page() == page_star_confirm
        assert main.appear(STAR_CONFIRM) and main.appear(STAR_CANCEL)
        # The first frame only stores the read, the second confirms when they agree
        assert main.handle_star_confirm(uni_reserve=100000) is None
        assert main.handle_star_confirm(uni_reserve=100000) == 2000
        assert str(main.device.clicks[-1]) == 'STAR_CONFIRM'

    @image('grow/star_confirm.webp')
    def test_star_confirm_reserve(self, main: Grow):
        # 879,618 owned, 2,000 to pay
        main.handle_star_confirm(uni_reserve=877619)
        assert main.handle_star_confirm(uni_reserve=877619) == 0
        assert str(main.device.clicks[-1]) == 'STAR_CANCEL'

    @image('grow/star_confirm.webp')
    def test_star_confirm_reserve_exact(self, main: Grow):
        main.handle_star_confirm(uni_reserve=877618)
        assert main.handle_star_confirm(uni_reserve=877618) == 2000

    @image('grow/star_result.webp')
    def test_star_result(self, main: Grow):
        from tasks.base.page import page_star_result
        assert main.ui_get_current_page() == page_star_result

    @image('grow/feed_refund.webp')
    def test_feed_refund(self, main: Grow):
        from tasks.base.page import page_feed_refund
        assert main.ui_get_current_page() == page_feed_refund
        assert main.handle_feed_refund()

    @image('grow/feed_capped.webp')
    def test_feed_capped(self, main: Grow):
        from tasks.base.page import page_feed
        assert main.ui_get_current_page() == page_feed
        panel, cap = main.kibo_read()
        # 音霸蛙 at the cap of 星识 25 after the feed
        assert (panel.level, cap) == (50, 50) and panel.capped

    @image('grow/soul_capped.webp')
    def test_soul_capped_page(self, main: Grow):
        # 12-22 07:01: 80/80, no page is known by it and it stayed until the game was restarted
        assert not any(main.ui_page_appear(page) for page in Page.iter_pages() if page.check_button is not None)
        assert main.ui_additional()

    @image('grow/character_member.webp')
    def test_soul_capped_not_character(self, main: Grow):
        assert not main.handle_soul_capped()

    @image('codex/page_08.webp')
    def test_soul_capped_not_codex(self, main: Grow):
        assert not main.handle_soul_capped()

    @image('grow/feed_refund.webp')
    def test_level_up_refund(self, main: Grow):
        # 材料返还 comes after a 灵子 or a character went over its cap too
        assert main.handle_level_up_popup()

    @image('base/world_day.webp')
    def test_soul_breakthrough_cap_detected(self, main: Grow, monkeypatch):
        from tasks.grow import soul as soul_mod
        monkeypatch.setattr(soul_mod.OCR_SOUL_LEVEL, 'ocr_single_line', lambda img: '60 / 70')
        monkeypatch.setattr(soul_mod.OCR_SOUL_EXP, 'ocr_single_line', lambda img: (6340, 0, 6340))
        monkeypatch.setattr(soul_mod.OCR_UNI, 'ocr_single_line', lambda img: 1000000)
        monkeypatch.setattr(soul_mod.OCR_SOUL_CAP_LOCK, 'ocr_single_line', lambda img: '星识等级需达到40级')
        monkeypatch.setattr(main, 'appear', lambda btn, *a, **kw: btn is soul_mod.SOUL_CLOSE)
        panel, cap = main.soul_read()
        assert panel.capped is True and panel.level == 60 and cap == 70
        monkeypatch.setattr(soul_mod.OCR_SOUL_CAP_LOCK, 'ocr_single_line', lambda img: '必要星識レベル40')
        assert main.soul_read()[0].capped is True

    @image('base/world_day.webp')
    def test_soul_leave_and_grow_team_soul_handle_capped_first_member(self, main: Grow, monkeypatch):
        from assets.grow.character.asset import CHARACTER_CHECK
        from tasks.grow import soul as soul_mod
        from tasks.grow.keywords import Soul

        # 1. soul_leave closes a breakthrough-capped soul page where SOUL_CHECK is hidden but SOUL_CLOSE is visible
        state = {'stage': 'capped_soul'}
        clicked = []

        def fake_appear(btn, *a, **kw):
            if state['stage'] == 'capped_soul':
                return btn is soul_mod.SOUL_CLOSE
            if state['stage'] == 'replace':
                return btn is soul_mod.SOUL_REPLACE_BACK
            return btn is CHARACTER_CHECK

        def fake_appear_then_click(btn, *a, **kw):
            if fake_appear(btn):
                clicked.append(btn.name)
                state['stage'] = 'replace' if btn is soul_mod.SOUL_CLOSE else 'character'
                return True
            return False

        monkeypatch.setattr(main.device, 'screenshot', lambda: main.device.image)
        monkeypatch.setattr(main, 'appear', fake_appear)
        monkeypatch.setattr(main, 'appear_then_click', fake_appear_then_click)
        monkeypatch.setattr(main, 'handle_level_up_popup', lambda: False)
        main.soul_leave()
        assert clicked == ['SOUL_CLOSE', 'SOUL_REPLACE_BACK']

        # 2. grow_team_soul queries soul_stock on the first uncapped team member (skipping Lv60/60 capped member 0)
        any_soul = next(iter(Soul.instances.values()))
        peeks = {
            0: (60, 60, 0, 0),
            2: (58, 60, 0, 6080),
        }
        stocked_rows = []
        monkeypatch.setattr(main, 'character_enter', lambda: None)
        monkeypatch.setattr(main, 'roster_team_rows', lambda: [0, 2])

        def fake_peek(row):
            main.soul_peeked = any_soul
            return peeks[row]

        monkeypatch.setattr(main, 'soul_peek', fake_peek)
        monkeypatch.setattr(main, 'soul_stock', lambda row: (stocked_rows.append(row) or {}))
        assert main.grow_team_soul() is False
        assert stocked_rows == [2]

    @image('base/world_day.webp')
    def test_grow_team_kibo_targets_content_cap_when_all_team_kibos_equal(self, main: Grow, monkeypatch):
        # When all 3 combat Kibos sit at Lv53 and player_level=38 (cap=60, TargetLevel=60),
        # grow_team_kibo raises them to Lv60 instead of stopping at max({53, 53, 53}) == 53.
        fed_rows = []
        monkeypatch.setattr(main.config.Grow, 'TargetLevel', 60)
        monkeypatch.setattr(main, 'character_enter', lambda: None)
        monkeypatch.setattr(main, 'roster_team_rows', lambda: [0, 1, 2])
        monkeypatch.setattr(main, 'character_select', lambda row: (60, 0, 7800))
        monkeypatch.setattr(main, 'character_kibo_level', lambda: 53)
        monkeypatch.setattr(main, 'kibo_team_enter', lambda row: None)
        monkeypatch.setattr(main, 'kibo_leave', lambda: None)
        monkeypatch.setattr(main, 'kibo_feed', lambda plan_fn, what='': (fed_rows.append(what) or (53, 60)))
        assert main.grow_team_kibo(player_level=38) is True
        assert len(fed_rows) == 3

    @image('base/world_day.webp')
    def test_ocr_star_owned_parses_1m_and_gear_affordable_detects_count_shortfall(self, main: Grow, monkeypatch):
        from tasks.grow import gear as gear_mod
        from tasks.planner.stock import OcrBagUni

        # 1. `OCR_STAR_OWNED` uses `OcrBagUni` so `'1m'` (`1,000,000+` 尤尼) parses as `1000000` instead of `1`.
        assert isinstance(gear_mod.OCR_STAR_OWNED, OcrBagUni)
        assert gear_mod.OCR_STAR_OWNED.format_result(gear_mod.OCR_STAR_OWNED.after_process('1m')) == 1_000_000

        # 2. `gear_enhance_affordable` flags `owned < needed` from `counts` even when CloudWeb shows the red too thin.
        monkeypatch.setattr(main, 'appear', lambda btn, *a, **kw: btn is gear_mod.GEAR_ENHANCE_CONFIRM)
        monkeypatch.setattr(gear_mod, 'red_pixels', lambda _img, _area: 0)
        monkeypatch.setattr(main.device, 'screenshot', lambda: None)
        monkeypatch.setattr(gear_mod.OCR_GEAR_COST, 'ocr_single_line', lambda _img: 500)
        monkeypatch.setattr(gear_mod.OCR_UNI, 'ocr_single_line', lambda _img: 1_000_000)
        vals = dict(zip(gear_mod.GEAR_MATERIALS, ['0/2', '3689/8', '3456/100', '']))
        monkeypatch.setattr(gear_mod.Ocr, 'ocr_single_line', lambda self, _img: vals[self.area])
        ok, cost, uni = main.gear_enhance_affordable(uni_reserve=100_000)
        assert ok is False and cost == 500 and uni == 1_000_000


def test_kibo_badge_level():
    from tasks.grow.character import kibo_badge_level
    assert kibo_badge_level('31小夜蝠') == 31
    # the 1 of a Lv.1 badge reads as a letter or not at all (12-18 live: 'y笑般若')
    assert kibo_badge_level('y笑般若') == 1
    assert kibo_badge_level('笑般若') == 1
    assert kibo_badge_level('') == 0
    assert kibo_badge_level('M') == 0
