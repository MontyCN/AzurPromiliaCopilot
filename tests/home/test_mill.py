"""
The mill (tasks/home/mill.py): the recipes from the game data, what to grind row by row, the card of a mill recipe read
on the live panel (普通玉米粉 selected, 9055 普通丰盈玉米, the four rows idle).
"""
import os

from alasio.base.image.imfile import image_load
from alasio.testing.screenshot_device import ScreenshotDevice

from module.config.config import Config
from tasks.home.cook import cook_recipes
from tasks.home.keywords import HomeCooking
from tasks.home.panel import OCR_PANEL_NAME, OCR_PANEL_STOCK
from tasks.home.mill import (
    CROPS, MILL_BATCH, HomeMill, MillCard, card_quality, mill_crop_short, mill_multi_quality, mill_plan,
    mill_queue_seconds, mill_recipes)

FOLDER = os.path.join(os.path.dirname(__file__), '..', '..', 'collection', 'home')

RECIPES = {r.cn: r for r in mill_recipes()}
WHEAT = RECIPES['金麦面粉']
POTATO = RECIPES['新月薯泥']
PEPPER = RECIPES['狼椒粉']
TOMATO = RECIPES['红茄酱']
CORN = RECIPES['玉米粉']
PEPE = RECIPES['派派粉']
SALT = RECIPES['盐']


def frame(name):
    return image_load(os.path.join(FOLDER, f'{name}.webp'))


class TestRecipes:
    def test_mill_recipes(self):
        # the seven of the panel seen live
        assert list(RECIPES) == ['金麦面粉', '新月薯泥', '狼椒粉', '红茄酱', '玉米粉', '派派粉', '盐']

    def test_salt(self):
        # 盐 (353006) from 3 尘石 (301000), one quality, sells for 1 under its 3 尘石 of 1
        assert (SALT.inputs, SALT.outputs, SALT.need, SALT.time) == ((301000,), (353006,), 3, 3)
        card = MillCard(SALT, 1, 0, 32000)
        assert (card.crop, card.flour, card.gain) == (301000, 353006, -2)
        assert 301000 not in CROPS and 400101 in CROPS

    def test_salt_stock_only(self):
        cards = [MillCard(SALT, 1, 0, 32000)]
        assert [n for _, n in mill_plan(cards, rows=4, target=100, keep=200)] == [100]
        assert mill_plan([MillCard(SALT, 1, 100, 32000)], rows=4, target=100, keep=200) == []

    def test_not_cooked_in_the_pot(self):
        pot = cook_recipes()
        assert not set(mill_multi_quality()) & set(pot)
        assert [r.cn for r in mill_multi_quality()] == list(RECIPES)[:6]
        assert HomeCooking.find('小份波波饼') in pot

    def test_items(self):
        # 3 普通丰盈玉米 (400301) make 1 普通玉米粉 (1400501), 臻品 to 臻品
        card = MillCard(CORN, 1, stock=0, owned=0)
        assert (card.crop, card.flour, card.need) == (400301, 1400501, 3)
        assert (MillCard(CORN, 5, 0, 0).crop, MillCard(CORN, 5, 0, 0).flour) == (400305, 1400505)

    def test_gain(self):
        # 普通红茄酱 72 for 3 普通红茄 of 16, 普通金麦面粉 9 for 3 普通金麦 of 2
        assert MillCard(TOMATO, 1, 0, 0).gain == 24
        assert MillCard(WHEAT, 1, 0, 0).gain == 3

    def test_quality(self):
        assert card_quality('普通玉米粉') == 1
        assert card_quality('臻品金麦面粉') == 5
        assert card_quality('上質なコーンミール') == 2
        assert card_quality('玉米粉') == 1


class TestPlan:
    # the account seen live: no flour, 5324 金麦, 542 新月薯, 456 狼椒, 457 红茄, 9055 玉米, 24 派派
    cards = [
        MillCard(WHEAT, 1, 0, 5324), MillCard(POTATO, 1, 0, 542), MillCard(PEPPER, 1, 0, 456),
        MillCard(TOMATO, 1, 0, 457), MillCard(CORN, 1, 0, 9055), MillCard(PEPE, 1, 0, 24),
    ]

    def test_targets_first(self):
        plan = mill_plan(self.cards, rows=4, target=100, keep=100)
        # the furthest below the target first, every one 100 short: the order of the cards; 派派 has no spare crop
        assert [(c.recipe.cn, n) for c, n in plan] == [
            ('金麦面粉', 100), ('新月薯泥', 100), ('狼椒粉', 100), ('红茄酱', 100)]

    def test_keep_and_crops(self):
        # 456 狼椒 keeping 100: 118 flours at most
        plan = mill_plan([MillCard(PEPPER, 1, 0, 456)], rows=4, target=200, keep=100)
        assert [n for _, n in plan] == [100, 18]

    def test_stock_reached(self):
        cards = [MillCard(CORN, 1, 150, 9055)]
        assert mill_plan(cards, rows=4, target=100, keep=100, filler=False) == []
        # filler: the spare corn fills every row
        assert [n for _, n in mill_plan(cards, rows=4, target=100, keep=100)] == [MILL_BATCH] * 4

    def test_filler_best_gain(self):
        cards = [MillCard(WHEAT, 1, 500, 32000), MillCard(TOMATO, 1, 500, 457), MillCard(CORN, 1, 500, 9055)]
        plan = mill_plan(cards, rows=3, target=100, keep=100)
        # 红茄酱 gains 24 a flour, 玉米粉 6, 金麦面粉 3
        assert [(c.recipe.cn, n) for c, n in plan] == [('红茄酱', 100), ('红茄酱', 19), ('玉米粉', 100)]

    def test_blocked(self):
        # 金麦 the cooking pot is short of is never ground
        plan = mill_plan(self.cards[:1], rows=4, target=100, keep=100, blocked={400101})
        assert plan == []

    def test_per_item_target_and_keep(self):
        plan = mill_plan(self.cards[:2], rows=4, target={1400101: 30, 1400201: 0}, keep={400101: 5224, 400201: 0},
                         filler=False)
        assert [(c.recipe.cn, n) for c, n in plan] == [('金麦面粉', 30)]

    def test_live_run(self):
        # 12-17 live: 2200 satiety, the kibo eat 1200 until the next feed (feed target 1800 less its 600 production
        # buffer): 1000 flours allowed, the four rows of 100 take the first cards
        plan = mill_plan(self.cards, rows=4, target=100, keep=100, satiety=1000)
        assert [n for _, n in plan] == [100] * 4

    def test_crop_short(self):
        # 12-17 live: only 派派 lacks crops (24 owned, 100 flours + 100 kept); 9970 玉米 held back by satiety is not
        # short of crops
        cards = self.cards[:4] + [MillCard(CORN, 1, 0, 9970), MillCard(PEPE, 1, 0, 24)]
        flours = {c.flour: 100 for c in cards}
        crops = {c.crop: 100 for c in cards}
        assert mill_crop_short(cards, flours, crops) == {('common_item', 401001): 376}
        assert mill_crop_short(cards, flours, crops, blocked={401001}) == {}
        # 新月薯 after its row: 242 left, 100 flours in stock
        assert mill_crop_short([MillCard(POTATO, 1, 100, 242)], {1400201: 100}, {400201: 100}) == {}

    def test_satiety(self):
        plan = mill_plan(self.cards, rows=4, target=100, keep=100, satiety=150)
        assert [n for _, n in plan] == [100, 50]
        assert mill_plan(self.cards, rows=4, target=100, keep=100, satiety=0) == []

    def test_queue_seconds(self):
        plan = [(MillCard(CORN, 1, 0, 0), 100), (MillCard(CORN, 1, 0, 0), 100), (MillCard(CORN, 1, 0, 0), 50)]
        # live: four rows of 100 started on an idle mill, the first one 1 min 22 s left, the others 等待中
        assert mill_queue_seconds([], [82, 60, 60], plan) == 82 + 123
        # rows working before: the time of the recipe, 3 s a flour
        assert mill_queue_seconds([120], [120, 60, 60, 60], plan) == 120 + 750
        assert mill_queue_seconds([300], [300], []) == 300
        assert mill_queue_seconds([], [], []) == 0


class TestCard:
    def test_card(self):
        main = HomeMill(Config('template'), device=ScreenshotDevice(frame('mill_card_corn')))
        assert main.panel_selected(CORN.cn)
        assert main.panel_idle_rows() == 4
        assert main.panel_finish_times() == []
        assert main.panel_quantity_row()
        assert OCR_PANEL_STOCK.ocr_single_line(main.device.image) == 0
        assert main.panel_materials([3]) == [(9055, 3)]
        assert card_quality(OCR_PANEL_NAME.ocr_single_line(main.device.image)) == 1

    def test_guide_goes_by_the_name_of_the_card(self, monkeypatch):
        # the switch does not turn over: 优先低品质食材 stays, the name says the crop is plain
        main = HomeMill(Config('template'), device=ScreenshotDevice(frame('mill_card_corn')))
        asked = []
        monkeypatch.setattr(main, 'panel_select', lambda name, grid=True: True)
        monkeypatch.setattr(main, 'panel_quality_preference', lambda high: asked.append(high) or False)
        monkeypatch.setattr(main, 'panel_card', lambda needs: (0, [(9055, 3)]))
        monkeypatch.setattr(main, 'panel_is_locked', lambda: False)
        card = main.mill_card(TOMATO, guide=True)
        assert card.quality == 1 and card.owned == 9055 and asked == [True]
        # plain crops are for 红茄酱 and 派派粉 only
        assert main.mill_card(PEPE, guide=True) is not None
        assert main.mill_card(CORN, guide=True) is None
