import pytest
from alasio.testing.screenshot import image

from assets.home.ranch.asset import HOME_GOTO_RANCH, RANCH_CARD, RANCH_CHECK, RANCH_GOTO_MANAGE, RANCH_MANAGE_CHECK
from tasks.base.page import page_home_ranch, page_home_ranch_manage
from tasks.home.home import Home
from tasks.home.labour import LabourTagOcr
from tasks.kibo.keywords import KiboSpecies
from tests.jp_util import jp, jp_only

pytestmark = pytest.mark.usefixtures(jp.__name__)


class TestRanchJP:
    @image('home/jp_ranch_manage.webp')
    def test_busy_tags(self, main: Home, monkeypatch):
        for tag, busy in (('派遣中', True), ('騎乗チーム', True), ('放牧中', True), ('', False), ('未派', False)):
            monkeypatch.setattr(LabourTagOcr, 'ocr_single_line', lambda self, image: tag)
            assert main.ranch_tile_busy(300, 300) is busy

    @image('home/jp_hub_ranch.webp')
    def test_hub(self, main: Home):
        # キボ牧場 of the hub (JP 12-18)
        assert jp_only(main, HOME_GOTO_RANCH)

    @image('home/jp_ranch.webp')
    def test_ranch(self, main: Home):
        # 牧場 with 牧場管理
        assert jp_only(main, RANCH_CHECK)
        # 牧场管理 / 牧場管理 differ by one stroke, the CN template takes the button too
        assert main.appear(RANCH_GOTO_MANAGE)
        assert main.ui_page_appear(page_home_ranch)

    @image('home/jp_ranch_manage.webp')
    def test_manage(self, main: Home):
        # 牧場管理, 牧場管理マニュアル 33/33
        assert jp_only(main, RANCH_MANAGE_CHECK)
        assert main.ui_page_appear(page_home_ranch_manage)
        assert main.ranch_pool() == (33, 33)

    @image('home/jp_ranch_card.webp')
    def test_card(self, main: Home):
        # the card of a kibo put on the ranch: ・ハルシヨン Lv.28, 獲得アイテム一覧
        assert jp_only(main, RANCH_CARD)
        assert main.ranch_card() == KiboSpecies.find(500045)
