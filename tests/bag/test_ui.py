from alasio.testing.screenshot import image

from assets.bag.asset import (
    BAG_BOX_OPEN, BOX_EXCHANGE_CHECK, BOX_EXCHANGE_CONFIRM, COMPOSE_CHECK, COMPOSE_CONFIRM, RUNE_COMPOSE_SOURCE)
from module.config.config import Config
from tasks.bag import bag as B
from tasks.bag.bag import BagBox
from tasks.bag.keywords import GiftBox
from tasks.bag.plan import Choice
from tasks.item.keywords import Item
from tasks.kibo.keywords import KiboEgg
from tests.sim import SimDevice

HIGH = GiftBox.find(1520003)
EGGS = GiftBox.find(1600050)


def options(main, box):
    candidates = [B.content_keyword(c[:2]) for c in box.contents]
    classes = list({type(k) for k in candidates})
    return B.OCR_BOX_OPTIONS.matched_ocr(main.device.image, classes, candidates=candidates)


class TestBagGrid:
    @image('bag/s01_special.webp')
    def test_special_tab(self, main: BagBox):
        image = main.device.image
        assert B.grid_rows(image) == [190, 301, 411, 522]
        cells = B.grid_cells(image)
        # 3 rows of 8 and 2 in the last one, the empty cells left out
        assert len(cells) == 26
        assert [c.name for c in cells if B.is_selected(image, c)] == ['BAG_CELL_0_0']
        assert main.appear(BAG_BOX_OPEN)
        assert B.box_of(B.OCR_BAG_DETAIL_TITLE.ocr_single_line(image)) == GiftBox.find(1520005)

    @image('bag/s07_after.webp')
    def test_counts(self, main: BagBox):
        image = main.device.image
        cells = B.grid_cells(image)
        assert [c.name for c in cells if B.is_selected(image, c)] == ['BAG_CELL_0_4']
        read = [B.Digit(B.cell_count_area(c), name='T').ocr_single_line(image) for c in cells[:8]]
        assert read == [3, 1, 1, 12, 24, 64, 51, 8]

    @image('bag/s14_rune_hui_panel.webp')
    def test_material_tab_dragged(self, main: BagBox):
        # The list dragged: the first row is cut at the top and left out
        image = main.device.image
        assert B.grid_rows(image) == [283, 393, 504, 615]
        assert main.appear(RUNE_COMPOSE_SOURCE)
        assert not main.appear(BAG_BOX_OPEN)
        assert Item.find_ocr(B.OCR_BAG_DETAIL_TITLE.ocr_single_line(image)) == Item.find(1532004)


    @image('bag/t05_hui_panel.webp')
    def test_compose_source_higher(self, main: BagBox):
        # A shorter text moves the ways to get it up
        assert main.appear(RUNE_COMPOSE_SOURCE)
        assert Item.find_ocr(B.OCR_BAG_DETAIL_TITLE.ocr_single_line(main.device.image)) == Item.find(1532001)


class TestBoxExchange:
    @image('bag/s03_high_open_b.webp')
    def test_options(self, main: BagBox):
        assert main.appear(BOX_EXCHANGE_CHECK)
        assert not main.appear(BOX_EXCHANGE_CONFIRM)
        assert B.box_of(B.OCR_BOX_TITLE.ocr_single_line(main.device.image), [HIGH]) == HIGH
        found = {r.matched_keyword.cn: r for r in options(main, HIGH)}
        assert set(found) == {'桃华迷梦·辉', '妙笔丹青·辉', '垂光镇厄·辉', '雾月之心·辉', '长河悬空·辉', '花之冠冕·辉'}
        assert B.OCR_BOX_PICKED.ocr_single_line(main.device.image) == (0, 25, 25)
        assert B.OCR_BOX_QUANTITY.ocr_single_line(main.device.image) == 0
        # Cards fully in view: the two upper rows
        whole = {i for i, r in found.items() if B.OPTION_TOP <= (r.box[1] + r.box[3]) // 2 <= B.OPTION_BOTTOM}
        assert whole == {'桃华迷梦·辉', '妙笔丹青·辉', '垂光镇厄·辉', '雾月之心·辉'}
        assert not any(B.is_option_picked(main.device.image, B.option_card(r.button)) for r in found.values())

    @image('bag/s04_pick_wuyue.webp')
    def test_picked(self, main: BagBox):
        assert main.appear(BOX_EXCHANGE_CONFIRM)
        found = {r.matched_keyword.cn: r for r in options(main, HIGH)}
        picked = [i for i, r in found.items() if B.is_option_picked(main.device.image, B.option_card(r.button))]
        assert picked == ['雾月之心·辉']
        assert B.OCR_BOX_PICKED.ocr_single_line(main.device.image) == (1, 24, 25)
        assert B.OCR_BOX_QUANTITY.ocr_single_line(main.device.image) == 1

    @image('bag/s08_egg_open.webp')
    def test_eggs(self, main: BagBox):
        assert main.appear(BOX_EXCHANGE_CHECK)
        names = [r.matched_keyword.cn for r in options(main, EGGS)]
        assert names[:4] == ['恒光的导电螳蛋', '恒光的鹰嘴兽蛋', '恒光的雪球蛋', '恒光的宝蓝雏龙蛋']
        assert all(isinstance(r.matched_keyword, KiboEgg) for r in options(main, EGGS))

    @image('bag/s09_egg_scroll1.webp')
    def test_eggs_scrolled(self, main: BagBox):
        names = {r.matched_keyword.cn for r in options(main, EGGS)}
        assert {'恒光的甘霖之蛋', '恒光的金穗之蛋', '恒光的冰鳞之蛋'} <= names


class TestNoReward:
    def test_not_counted_as_opened(self, clock, monkeypatch):
        # 打开 never showed its reward: the plan's stock must not grow by what the boxes would have given
        main = BagBox(Config('template'), device=SimDevice(clock))
        monkeypatch.setattr(main, 'wait_until_stable', lambda *args, **kwargs: None)
        monkeypatch.setattr(main, 'appear', lambda button, **kwargs: button is B.USE_CHECK)
        monkeypatch.setattr(main, 'handle_reward', lambda: False)
        monkeypatch.setattr(main, 'ui_page_appear', lambda page: True)
        monkeypatch.setattr(B.OCR_USE_NAME, 'ocr_single_line', lambda image: EGGS.cn)
        monkeypatch.setattr(B.OCR_USE_QUANTITY, 'ocr_single_line', lambda image: 3)
        choice = Choice(box=EGGS, count=3)
        assert main.box_use(choice) == 0
        rewards = iter([False, True])
        monkeypatch.setattr(main, 'handle_reward', lambda: next(rewards, False))
        assert main.box_use(choice) == 3


class TestCompose:
    @image('bag/s15_compose_hui.webp')
    def test_page(self, main: BagBox):
        image = main.device.image
        assert main.appear(COMPOSE_CHECK) and main.appear(COMPOSE_CONFIRM)
        assert B.RuneRecipe.find_ocr(B.OCR_COMPOSE_TITLE.ocr_single_line(image)).id == 1532004
        # '39/6' over the material's picture, read '3916'
        assert B.parse_material(B.OCR_COMPOSE_MATERIAL.ocr_single_line(image), 6) == 39
        assert B.OCR_COMPOSE_QUANTITY.ocr_single_line(image) == 1

    @image('bag/s19_after_compose.webp')
    def test_after(self, main: BagBox):
        assert B.parse_material(B.OCR_COMPOSE_MATERIAL.ocr_single_line(main.device.image), 6) == 9

    @image('bag/s12_compose.webp')
    def test_lower_tier(self, main: BagBox):
        image = main.device.image
        assert B.RuneRecipe.find_ocr(B.OCR_COMPOSE_TITLE.ocr_single_line(image)).id == 1531004
        assert B.parse_material(B.OCR_COMPOSE_MATERIAL.ocr_single_line(image), 5) == 265


def test_parse_material():
    assert B.parse_material('39/6', 6) == 39
    assert B.parse_material('3916', 6) == 39
    assert B.parse_material('916', 6) == 9
    assert B.parse_material('26515', 5) == 265
    assert B.parse_material('39/8', 6) == 0
    assert B.parse_material('', 6) == 0
