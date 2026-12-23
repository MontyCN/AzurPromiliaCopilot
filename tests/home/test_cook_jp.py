import pytest
from alasio.testing.screenshot import image

from assets.home.cook.asset import COOK_CHECK, COOK_START
from module.base.lang import set_game_lang
from tasks.home.home import HomeCookTask
from tasks.home.panel import parse_material


@pytest.fixture(autouse=True)
def jp():
    set_game_lang('jp')
    yield
    set_game_lang('cn')


class TestCookJP:
    @image('home/jp_cook_grid.webp')
    def test_pot_and_card(self, main: HomeCookTask):
        assert main.appear(COOK_CHECK) is True
        assert main.appear(COOK_START) is True
        assert main.panel_idle_rows() == 4
        # the card names the dish with its quality, the name wraps and the voicing marks are misread
        assert main.panel_selected('小份波波饼') is True
        assert main.panel_selected('红萝排骨汤') is False

    @image('home/jp_cook_grid.webp')
    def test_recipe_cells_are_read_by_column(self, main: HomeCookTask):
        names = [cell[0] for cell in main._panel_recipe_cells()]
        assert 'コーンクラッ' in ''.join(names)
        assert main.panel_recipe_cell('友爱团子') is not None
        # a glyph lost or wrong in a caption still finds it, an unseen recipe is not guessed
        assert main.panel_recipe_cell('红萝排骨汤') is not None  # 紅あまコンソメスープ
        assert main.panel_recipe_cell('小份波波饼') is None

    @image('home/jp_cook_queue.webp')
    def test_queue_rows(self, main: HomeCookTask):
        assert main.panel_idle_rows() == 2
        # 06秒 left, and a row that waits (開始待ち)
        # the second row waits for the first
        assert main.panel_finish_times() == [6, 66]
        assert main.panel_finished_rows() == []

    def test_counter_with_k(self):
        assert parse_material('4.1K/24') == (4100, 24)
