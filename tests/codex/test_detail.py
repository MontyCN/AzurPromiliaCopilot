import pytest
from alasio.testing.screenshot import image

from module.base.lang import set_game_lang
from tasks.codex.detail import KiboCodexDetailUI, parse_star_bar
from tasks.codex.keywords import CodexEntry


def order(label):
    return CodexEntry.find_label(label).order


class TestStarBar:
    def test_parse(self):
        assert parse_star_bar('星结成功可获取 X100 还可获取5次数奖励') == 0
        assert parse_star_bar('星结成功可获取X50 还可获取4次数奖励') == 1
        assert parse_star_bar('星絆成功ポーナスX50 残りあと3回') == 2
        # the exp and the catches left must fit
        assert parse_star_bar('星结成功可获取 X100 还可获取4次数奖励') is None
        assert parse_star_bar('星结成功可获取 X50 还可获取5次数奖励') is None
        assert parse_star_bar('星结成功可获取') is None

    @image('kibo_skill/detail_0of3.webp')
    def test_none_yet(self, main: KiboCodexDetailUI):
        assert main.codex_star_count() == 0

    @image('kibo_skill/detail_done_two_lines.webp')
    def test_all_done(self, main: KiboCodexDetailUI):
        assert main.codex_star_count() == 5

    @image('kibo/codex_strip_dragged.webp')
    def test_strip_dragged(self, main: KiboCodexDetailUI):
        assert main.codex_star_count() == 1
        strip = main.codex_strip()
        assert strip[order('NO.11A')] == 193 and strip[order('NO.14')] == 883 and len(strip) == 6

    @image('kibo_skill/detail_0of3.webp')
    def test_strip(self, main: KiboCodexDetailUI):
        strip = main.codex_strip()
        assert strip[order('NO.8')] == 172 and strip[order('NO.12A')] == 862 and len(strip) == 6


class TestJP:
    @pytest.fixture(autouse=True)
    def jp(self):
        set_game_lang('jp')
        yield
        set_game_lang('cn')

    @image('kibo_skill/jp_detail_0of3.webp')
    def test_bar(self, main: KiboCodexDetailUI):
        assert main.codex_star_count() == 2
        assert main.codex_strip()[order('NO.1')] == 172
