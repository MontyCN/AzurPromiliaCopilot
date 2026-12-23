from alasio.testing.screenshot import image

from tasks.home.fruit_tree import (
    OCR_CLEAR_DIALOG, FieldCrop, FruitRecord, card_goods, card_prices, clear_order, crop_kind, dialog_crop, fruit_goods,
    fruit_items, goods_on_panel, is_tree_name, near, parse_crop_time, parse_held, plan_fruit_buys, plant_order,
    plant_spots, tree_fields, tree_named, tree_room, tree_seed)
from tasks.home.home import Home
from tasks.home.seed_shop import OCR_SHOP_BALANCE

SOURCE, STAR, FACTOR = 311914, 310975, 310970


def goods(ident):
    return next(f for f in fruit_goods() if f.goods.id == ident)


class TestData:
    def test_goods(self):
        # six seeds of 栗栗花小铺, 永久限购 1, the cheap ones first, then 源脉 > 因子 > 星语
        assert [(f.goods.id, f.price) for f in fruit_goods()] == [
            (2010202, 5000), (2010201, 5000), (2010304, 50000), (2010301, 50000), (2010303, 50000), (2010401, 100000)]
        assert all(f.goods.limit == 1 for f in fruit_goods())

    def test_seed(self):
        # common_item.subId: 310975 星语 58, 311914 源脉 88, 310970 因子 83
        assert tree_seed(STAR).id == 58 and tree_seed(SOURCE).id == 88 and tree_seed(FACTOR).id == 83
        # a field seed is no tree
        assert tree_seed(310001) is None

    def test_fields(self):
        assert tree_fields(tree_seed(STAR)) == 1 and tree_fields(tree_seed(SOURCE)) == 1
        # 因子: a 2x2 block of 良田
        assert tree_fields(tree_seed(FACTOR)) == 4
        assert set(fruit_items()) == {SOURCE, STAR, FACTOR}

    def test_card(self):
        assert card_goods('源脉果树种子', False) == '源脉果树种子'
        # JP titles, a long one cut with …
        assert card_goods('因子の果樹の種', False) == '因子果树种子'
        assert card_goods('星満の果樹', True) == '星语果树种子'
        assert card_goods('金麦种子', False) is None
        # the same seed at two prices
        assert goods_on_panel('星语果树种子', 50000).goods.id == 2010303
        assert goods_on_panel('星语果树种子', 5000).goods.id == 2010201
        assert goods_on_panel('星语果树种子', 4000) is None
        # the price at the bottom of the card, 147 px under its title (live 12-21)
        prices = [(50000, (130, 334, 176, 352)), (100000, (275, 334, 330, 352)), (10, (288, 516, 312, 534)),
                  (7, (410, 334, 425, 352)), (50000, (430, 334, 476, 352))]
        assert card_prices((100, 186, 210, 206), prices) == [50000]
        assert card_prices((250, 186, 360, 206), prices) == [100000]
        assert card_prices((250, 370, 360, 390), prices) == [10]
        # the coin icon read as 7
        assert card_prices((400, 186, 510, 206), prices) == [7, 50000]
        # the balance once over a million: 1m (1.0m without its .0), a lower bound
        from tasks.home.seed_shop import SeedBalanceOcr
        ocr = SeedBalanceOcr((1090, 25, 1185, 52), name='OCR_TEST_BALANCE')
        assert ocr.format_result('1m') == (900000, False) and ocr.format_result('1.2m') == (1100000, False)
        assert ocr.format_result('923382') == (923382, True)
        assert parse_held('持有1') == 1 and parse_held('持有 12') == 12 and parse_held('') == 0


class TestPlan:
    def test_owner(self):
        # lv62, ~1m coins, the 5000 ones sold: all four, 因子 before 星语 at the same price
        on_sale = [goods(g) for g in (2010304, 2010301, 2010303, 2010401)]
        plan = plan_fruit_buys(on_sale, 1000000, 22000, 12, level=62, block=True)
        assert [f.goods.id for f in plan] == [2010304, 2010301, 2010303, 2010401]
        # no 2x2 block of 良田 known: the 因子 seeds wait
        plan = plan_fruit_buys(on_sale, 1000000, 22000, 12, level=62)
        assert [f.goods.id for f in plan] == [2010304, 2010303]

    def test_reserve(self):
        # 120000 coins, 22000 kept: 5000 + 5000 + 50000, the next 50000 would go below
        plan = plan_fruit_buys(fruit_goods(), 120000, 22000, 12, level=62)
        assert [f.goods.id for f in plan] == [2010202, 2010201, 2010304]

    def test_level(self):
        plan = plan_fruit_buys(fruit_goods(), 10 ** 7, 0, 99, level=25, block=True)
        assert [f.goods.id for f in plan] == [2010202, 2010201, 2010301]
        assert plan_fruit_buys(fruit_goods(), 10 ** 7, 0, 99, level=19, block=True) == []

    def test_room(self):
        # three 良田: 因子 needs four, the others take one each
        plan = plan_fruit_buys(fruit_goods(), 10 ** 7, 0, 3, level=62, block=True)
        assert [f.goods.id for f in plan] == [2010202, 2010201, 2010304]
        assert plan_fruit_buys(fruit_goods(), 10 ** 7, 0, 0, level=62) == []

    def test_tree_room(self):
        # 42/42 良田, crops may be cleared: all but the ones of the trees
        assert tree_room(42, 42, [SOURCE, FACTOR], clear_crop=True) == 37
        # not cleared: only new or empty 良田
        assert tree_room(42, 42, [SOURCE], clear_crop=False) == 0
        assert tree_room(42, 40, [], clear_crop=False, empty=1) == 3

    def test_plant_order(self):
        order = plant_order({STAR: 1, FACTOR: 1, SOURCE: 2})
        assert [f.item.id for f in order] == [FACTOR, SOURCE, SOURCE, STAR]
        assert plant_order({310001: 3}) == []


class TestRecord:
    def test_held(self, tmp_path):
        record = FruitRecord('alas', folder=str(tmp_path))
        assert record.held() == {} and not record.complete(level=62)
        record.sold = [2010202, 2010304, 2010201]
        record.seeds = {SOURCE: 1, STAR: 1, FACTOR: 0}
        record.trees = [(SOURCE, -11.3, 22.1)]
        assert record.held() == {SOURCE: 1, STAR: 1}
        record.save()
        loaded = FruitRecord('alas', folder=str(tmp_path))
        assert loaded.trees == [(SOURCE, -11.3, 22.1)] and loaded.held() == {SOURCE: 1, STAR: 1}

    def test_complete(self, tmp_path):
        record = FruitRecord('alas', folder=str(tmp_path))
        record.sold = [2010202, 2010201, 2010304, 2010301, 2010303]
        record.trees = [(SOURCE, 0, 0), (SOURCE, 1, 0), (STAR, 2, 0), (STAR, 3, 0), (FACTOR, 4, 0)]
        # 因子 100000 opens at lv45
        assert record.complete(level=44) and not record.complete(level=45)
        # a seed still to plant
        record.seeds = {STAR: 1}
        assert not record.complete(level=44)


class TestShop:
    @image('home/fruit_shop.webp')
    def test_cards(self, main: Home):
        # 12-21: the four still on sale at the top of the grid, told apart by their price
        cards = main.fruit_cards()
        assert sorted(f.goods.id for f, _ in cards) == [2010301, 2010303, 2010304, 2010401]
        coins, _ = OCR_SHOP_BALANCE.ocr_single_line(main.device.image)
        assert coins == 923382

    @image('home/fruit_shop_sold.webp')
    def test_sold(self, main: Home):
        # the 5000 星语 sold: 永久限购: 0, one seed held and not planted
        assert main.fruit_panel_read(goods(2010201)) == (0, 1)
        # the sold cards are fruit-tree cards too (their panels say 0)
        assert sorted(f.goods.id for f, _ in main.fruit_cards()) == [2010201, 2010202]


class TestField:
    @image('home/fruit_field_crop.webp')
    def test_crop(self, main: Home):
        # standing on a field with a crop: its HUD with 铲除
        from assets.home.fruit.asset import CROP_ERADICATE
        assert main.appear(CROP_ERADICATE)
        assert main.field_state_read() == 'crop'

    @image('home/fruit_field_empty.webp')
    def test_empty(self, main: Home):
        # cleared: no HUD, the seed bar holds both tree seeds of the owner
        assert main.field_state_read() == 'empty'
        seeds = main.bar_seeds()
        assert STAR in seeds and SOURCE in seeds and 310001 in seeds

    @image('home/fruit_field_ripe.webp')
    def test_ripe(self, main: Home):
        # 丰盈玉米 已成熟, its 收获 row in range: harvested, not cleared
        assert main.field_state_read() == 'ripe'
        from assets.home.fruit.asset import FARM_ROW
        assert main.appear(FARM_ROW)

    @image('home/fruit_tree_sown.webp')
    def test_sown(self, main: Home):
        name = main.tree_crop()
        assert is_tree_name(name) and tree_named(name) == '星语果树'
        assert main.field_state_read() == 'tree'

    @image('home/fruit_tree_young.webp')
    def test_young(self, main: Home):
        # read as 屈语果树 / 屈语集树 live: never cleared
        assert main.field_state_read() in ('tree', 'unknown')

    @image('home/fruit_clear_dialog.webp')
    def test_dialog(self, main: Home):
        text = OCR_CLEAR_DIALOG.ocr_single_line(main.device.image)
        assert dialog_crop(text) == '派派' and crop_kind(dialog_crop(text)) == 'crop'
        assert crop_kind(dialog_crop('是否确认铲除星语果树?')) == 'tree'
        assert dialog_crop('ペペを取り除きますか？') == 'ペペ' and crop_kind('ペペ') == 'crop'
        assert dialog_crop('是否要离开家园?') == '' and crop_kind('') == 'unknown'

    def test_names(self):
        assert is_tree_name('屈语果树') and is_tree_name('星満の果樹') and not is_tree_name('派派')
        assert tree_named('屈语果树') == '星语果树' and tree_named('源脉果树') == '源脉果树'
        assert crop_kind('派派') == 'crop' and crop_kind('普通金麦') == 'crop' and crop_kind('屈语集树') == 'tree'
        assert crop_kind('ペペ') == 'crop' and crop_kind('星満の果樹') == 'tree' and crop_kind('##') == 'unknown'


class TestSpots:
    def test_spots(self):
        # the 良田 cultivated, without the one under a tree or a dry one, once each
        fields = [(-53.6, 29.7), (-11.6, -31.9), (-11.7, -31.5), (-56.8, 27.3), (-61.7, 37.5)]
        spots = plant_spots(fields, trees=[(-53.5, 30.5)], dry=[(-61.5, 37.2)])
        assert spots == [(-11.6, -31.9), (-56.8, 27.3)]
        assert plant_spots([], [], []) == []
        assert near((1.0, 1.0), [(1.8, 0.4)]) and not near((1.0, 1.0), [(2.2, 1.0)])


class TestClearOrder:
    def test_time(self):
        assert parse_crop_time('34分02秒后成熟') == 34 * 60 + 2
        assert parse_crop_time('01时14分后成熟') == 3600 + 14 * 60
        assert parse_crop_time('20时25分后成熟') == 20 * 3600 + 25 * 60
        assert parse_crop_time('09分58秒后成熟') == 9 * 60 + 58
        assert parse_crop_time('已成熟') == 0
        assert parse_crop_time('') is None and parse_crop_time('后成熟') is None

    def test_pick(self):
        crops = [
            FieldCrop((1, 1), '狼椒', 34 * 60),
            FieldCrop((2, 2), '派派', 59 * 60),
            FieldCrop((3, 3), '红茄', 0),
            FieldCrop((4, 4), '屈语集树', 20 * 3600),
            FieldCrop((5, 5), '##', 3600),
            FieldCrop((6, 6), '新月薯', None),
        ]
        assert clear_order(crops, 'never') == []
        # ripe only; the tree, the unread name and the unread time never
        assert [c.spot for c in clear_order(crops, 'ripe')] == [(3, 3)]
        # then the growing crop sown last (the longest time left) first
        assert [c.spot for c in clear_order(crops, 'growing')] == [(3, 3), (2, 2), (1, 1)]
        assert clear_order([], 'growing') == []


class TestTrips:
    def trip(self, monkeypatch, tmp_path, sold, seeds=(), day=''):
        from types import SimpleNamespace
        record = FruitRecord('alas', folder=str(tmp_path))
        record.sold, record.seeds, record.day = list(sold), dict(seeds), day
        main = Home.__new__(Home)
        main.config = SimpleNamespace()
        trips = []
        monkeypatch.setattr('tasks.home.fruit_tree.FruitRecord', lambda config: record)
        monkeypatch.setattr('tasks.home.fruit_tree.known_player_level', lambda config: 66)
        monkeypatch.setattr('tasks.home.fruit_tree.server_day', lambda: '2026-12-23')
        main.fruit_room = lambda record: 40
        main.seed_shop_acquire = lambda: SimpleNamespace(release=lambda: None)
        main.scene_enter = main.scene_leave = lambda: None
        main.fruit_shop = lambda record: trips.append('shop')
        main.fruit_plant_all = lambda record: 0
        main.fruit_trees()
        return trips

    def test_nothing_to_buy(self, monkeypatch, tmp_path):
        # 12-23: only 因子 left, it takes a 2x2 block nobody looks for: 2 min to the shop and back every day
        single = [2010201, 2010202, 2010303, 2010304]
        assert self.trip(monkeypatch, tmp_path, sold=single) == []
        assert self.trip(monkeypatch, tmp_path, sold=single[1:]) == ['shop']
        assert self.trip(monkeypatch, tmp_path, sold=single, seeds={STAR: 1}) == ['shop']

    def test_once_a_day(self, monkeypatch, tmp_path):
        # 12-22: a seed no field took was tried again every run, 7 trips of 4 to 14 min
        assert self.trip(monkeypatch, tmp_path, sold=[], seeds={STAR: 1}, day='2026-12-23') == []
