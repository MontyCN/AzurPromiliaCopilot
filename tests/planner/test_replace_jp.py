import pytest
from alasio.testing.screenshot import image

from assets.grow.gear.asset import (
    GEAR_ENHANCE_CHECK, GEAR_ONE_KEY, GEAR_QUICK_ON, STAR_CANCEL, STAR_CONFIRM, STAR_CONFIRM_CHECK, STAR_ONE_KEY,
    STAR_RESULT)
from assets.planner.asset import (
    REPLACE_EQUIP, REPLACE_TAB_HAND, REPLACE_TAB_HEAD, REPLACE_TAB_SOUL, REPLACE_TAB_TOP, REPLACE_UNEQUIP)
from module.base.lang import set_game_lang
from module.ocr.ocr import Ocr
from tasks.base.ui import UI
from tasks.grow.gear import star_cost_uni
from tasks.planner.scan import STAR_RUNES, STAR_TABLE_ORDER, parse_star_state


@pytest.fixture(autouse=True)
def jp():
    set_game_lang('jp')
    yield
    set_game_lang('cn')


class TestReplaceJP:
    @image('planner/jp_replace_swap.webp')
    def test_gear_not_worn(self, main: UI):
        assert main.appear(REPLACE_EQUIP) is True
        assert main.appear(REPLACE_UNEQUIP) is False

    @image('planner/jp_replace_equipped.webp')
    def test_gear_worn(self, main: UI):
        assert main.appear(REPLACE_UNEQUIP) is True
        assert main.appear(REPLACE_EQUIP) is False

    @image('planner/jp_replace_tab_HEAD.webp')
    def test_slot_title_is_cut_by_the_game(self, main: UI):
        # ヘッドアクセ…: a long title is cut with an ellipsis, only its own slot matches
        assert main.appear(REPLACE_TAB_HEAD) is True
        assert main.appear(REPLACE_TAB_HAND) is False
        assert main.appear(REPLACE_TAB_TOP) is False

    @image('planner/jp_replace_tab_SOUL.webp')
    def test_soul_slot(self, main: UI):
        assert main.appear(REPLACE_TAB_SOUL) is True
        assert main.appear(REPLACE_TAB_HEAD) is False


class TestGearJP:
    @image('planner/jp_gear_enhance.webp')
    def test_enhance_page(self, main: UI):
        assert main.appear(GEAR_ENHANCE_CHECK) is True
        assert main.appear(GEAR_QUICK_ON) is False

    @image('planner/jp_gear_quick_on.webp')
    def test_quick_enhance_ticked(self, main: UI):
        assert main.appear(GEAR_QUICK_ON) is True

    @image('planner/jp_gear_tab.webp')
    def test_one_key_equip(self, main: UI):
        assert main.appear(GEAR_ONE_KEY) is True

    @image('planner/jp_star_char2.webp')
    def test_one_key_star(self, main: UI):
        assert main.appear(STAR_ONE_KEY) is True

    @image('planner/jp_star_char2.webp')
    def test_star_slots(self, main: UI):
        # only 轟く雷霆・輝 says 未授与, the fourth of the screen, the fourth of the table
        states = [(Ocr(state, name='T').ocr_single_line(main.device.image), '') for state, *_ in STAR_RUNES]
        assert '授与' in states[3][0]
        assert parse_star_state(4, states).slotted.count(False) == 1
        assert not parse_star_state(4, states).slotted[STAR_TABLE_ORDER.index(3)]

    @image('planner/jp_star_confirm.webp')
    def test_star_confirm_dialog(self, main: UI):
        # 40, 80, 40 particles and 8,000 尤尼
        assert star_cost_uni(main.device.image) == 8000
        assert main.appear(STAR_CONFIRM_CHECK) is True
        assert main.appear(STAR_CONFIRM) is True
        assert main.appear(STAR_CANCEL) is True
        assert main.appear(STAR_RESULT) is False

    @image('planner/jp_star_result.webp')
    def test_star_result(self, main: UI):
        assert main.appear(STAR_RESULT) is True
        assert main.appear(STAR_CONFIRM_CHECK) is False
