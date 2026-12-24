import os
from types import SimpleNamespace

import numpy as np
import pytest
from alasio.base.image.imfile import image_load

from alasio.testing.screenshot import image

from assets.home.scene.asset import (
    BUILD_CHECK, FARM_GUIDE_CLOSE, FARM_MODE_ENTER, FARM_MODE_EXIT, FARM_SNAP_OFF, FARM_SNAP_ON, SEED_SHOP_CHECK,
    SHOP_BUY, SHOP_COIN)
from module.ocr.ocr import Ocr
from tasks.home.home import Home
from tasks.home.keywords import HomeShopGoods
from tasks.home.seed_shop import (
    OCR_PACK_COST, OCR_PACK_NAME, OCR_PACK_QUANTITY, OCR_SHOP_COINS, OCR_TALK, TALK_SHOP)

WHEAT_PACK = HomeShopGoods.find(2010102)  # 金麦种子*10
HEMP_PACK = HomeShopGoods.find(2010104)  # 月麻种子*10


def center(button):
    x1, y1, x2, y2 = button.area
    return (x1 + x2) // 2, (y1 + y2) // 2


def ocr(main, o):
    return o.ocr_single_line(main.device.image)


class TestScene:
    @image('home/scene_spawn.webp')
    def test_spawn(self, main: Home):
        # the HUD of the homestead: the world HUD with the level banner
        assert main.is_in_main()
        assert main.is_in_scene()
        # the spawn lies in a buildable area
        assert main.appear(FARM_MODE_ENTER)
        # no HP bar in the homestead, no fight on the walks there
        assert main.hp_ratio() == 1.
        assert not main.is_field_combat()

    @image('base/world_day.webp')
    def test_world(self, main: Home):
        assert main.is_in_main()
        assert not main.is_in_scene()

    @image('home/scene_enter_dialog.webp')
    def test_enter_dialog(self, main: Home):
        assert main.scene_dialog('进入')
        assert not main.scene_dialog('离开')

    @image('home/scene_leave_dialog.webp')
    def test_leave_dialog(self, main: Home):
        assert main.scene_dialog('离开')
        assert not main.scene_dialog('进入')


class TestFarmMode:
    @image('home/scene_farm_mode.webp')
    def test_counts(self, main: Home):
        assert main.appear(FARM_MODE_EXIT) and not main.appear(FARM_MODE_ENTER)
        assert main.field_counts() == ((24, 44), (0, 20))
        assert main.appear(FARM_SNAP_OFF) and not main.appear(FARM_SNAP_ON)

    @image('home/scene_farm_mode_snap.webp')
    def test_snap(self, main: Home):
        # a field made with the hoe: 25 of 44; the character stands on it, the hoe is grey
        from assets.home.scene.asset import FIELD_HOE_ON
        assert main.field_counts() == ((25, 44), (0, 20))
        assert main.appear(FARM_SNAP_ON)
        assert not main.appear(FIELD_HOE_ON)

    @image('home/scene_farm_mode.webp')
    def test_hoe_lit(self, main: Home):
        # free ground under the character: the hoe is lit
        from assets.home.scene.asset import FIELD_HOE_ON
        assert main.appear(FIELD_HOE_ON)

    @image('home/scene_farm_guide.webp')
    def test_guide(self, main: Home):
        assert main.appear(FARM_GUIDE_CLOSE)

    @image('home/scene_build_overlap.webp')
    def test_build(self, main: Home):
        # 建造模式 of the 锻造铺, 建筑重合 on the fields
        assert main.appear(BUILD_CHECK)
        assert not main.appear(FARM_MODE_EXIT)


class TestSeedShop:
    @image('home/scene_talk.webp')
    def test_talk(self, main: Home):
        assert any(TALK_SHOP in r.ocr_text for r in OCR_TALK.detect_and_ocr(main.device.image))

    @image('home/seed_shop.webp')
    def test_shop(self, main: Home):
        assert main.appear(SEED_SHOP_CHECK)
        assert ocr(main, OCR_SHOP_COINS) == 494290
        x, y = center(main.seed_shop_card(WHEAT_PACK))
        assert 240 < x < 350 and 220 < y < 300
        # 月麻 is further down
        assert main.seed_shop_card(HEMP_PACK) is None
        # nothing selected, nothing to buy
        assert not main.appear(SHOP_BUY)

    @image('home/seed_shop.webp')
    def test_cards(self, main: Home):
        # one read for all the packs in view, in the order of the grid, the row cut by the bottom too
        from tasks.home.seed_shop import card_button, seed_packs, spot_before
        cards = main.seed_shop_cards(list(seed_packs().values()))
        assert [goods.cn for goods, _, _ in cards] == [
            '金麦种子*10', '新月薯种子*10', '丰盈玉米种子*10', '脆心红萝种子*10', '红茄种子*10',
            '糖心包菜种子*10', '狼椒种子*10', '水灵瓜种子*10']
        assert not any(sold for _, _, sold in cards)
        spots = [spot for _, spot, _ in cards]
        # each card stands where the one after it goes when it leaves
        for before, after in zip(spots, spots[1:]):
            x, y = spot_before(after)
            assert abs(x - before[0]) < 8 and abs(y - before[1]) < 8
        assert [card_button(goods, spot) is None for goods, spot, _ in cards] == [False] * 5 + [True] * 3

    @image('home/seed_shop_scrolled.webp')
    def test_scrolled(self, main: Home):
        x, y = center(main.seed_shop_card(HEMP_PACK))
        assert 390 < x < 500 and 380 < y < 470

    @image('home/seed_shop_card.webp')
    def test_card(self, main: Home):
        # the panel of 月麻种子*10: one pack for 20 闪亮的硬币
        assert ocr(main, OCR_PACK_NAME) == '月麻种子*10'
        assert ocr(main, OCR_PACK_QUANTITY) == 1
        assert ocr(main, OCR_PACK_COST) == HEMP_PACK.cost[2] == 20
        assert main.appear(SHOP_COIN)
        assert main.appear(SHOP_BUY)


class TestBuildSkip:
    def test_nothing_waits(self):
        from module.config.config import Config
        from tasks.home.home import Home as H
        home = H.__new__(H)
        home.config = Config('template', task='Home')
        home.config.HomeLevel.Value = 36
        home.scene_enter = lambda: (_ for _ in ()).throw(AssertionError('scene entered'))
        # nothing to place: the scene is not entered
        home.hub_chips = {'workers': 0, 'plots': 0, 'pasture': 12}
        assert home.build() == 0

    def test_every_spot_full(self, monkeypatch):
        # 14 fields to place, but every spot was found full at these counts of the hub
        from module.config.config import Config
        from tasks.home import scene
        from tasks.home.home import Home as H
        from tasks.home.place import FIELD_SIZE, PlaceMemory
        home = H.__new__(H)
        home.config = Config('template', task='Home')
        home.config.HomeLevel.Value = 36
        home.hub_chips = {'workers': 0, 'plots': 14, 'pasture': 12}
        home.nav_walk = lambda plane: None
        home.scene_enter = lambda: (_ for _ in ()).throw(AssertionError('scene entered'))
        memory = PlaceMemory(home.config)
        memory.key = home.place_key(14)
        home.place_memory = memory
        for spot in home.build_spots(FIELD_SIZE):
            memory.mark(spot, FIELD_SIZE)
        monkeypatch.setattr(scene, 'PlaceMemory', lambda config: memory)
        assert home.build() == 0
        # a field removed by hand: 15 on the hub, the full spots are forgotten
        home.hub_chips = {'workers': 0, 'plots': 15, 'pasture': 12}
        entered = []
        home.scene_enter = lambda: entered.append(True)
        home.scene_leave = lambda: None
        home.build_fields = lambda count: 0
        home.build_buildings = lambda: 0
        home.build()
        assert entered and not memory.full

    def test_build_fields_good_soil_before_dry(self):
        from module.config.config import Config
        from tasks.home.home import Home as H
        from tasks.home.place import PlaceMemory
        home = H.__new__(H)
        home.config = Config('template', task='Home')
        home.place_memory = PlaceMemory(home.config)
        home.build_search = lambda size: iter([(0.0, 0.0)])
        home.build_goto = lambda spot: True
        home.farm_mode_enter = lambda: True
        home.farm_mode_exit = lambda: None
        home.appear = lambda asset: True
        home.field_counts = lambda: ((24, 44), (0, 20))
        calls = []

        def fake_fill(good, count, width=6, start=True):
            calls.append((good, count, start))
            return count

        home.field_fill = fake_fill
        assert home.build_fields(25) == 25
        # 良田 (good=True) fills all 20 first, then 旱田 (good=False) takes the remaining 5
        assert calls == [(True, 20, True), (False, 5, False)]


class TestBuildMode:
    @image('home/scene_build_fits.webp')
    def test_fits(self, main: Home):
        from assets.home.scene.asset import BUILD_CONFIRM
        # the 锻造铺 on free ground: the plot is green, the ✓ lit up
        assert main.appear(BUILD_CHECK)
        assert main.appear(BUILD_CONFIRM)

    @image('home/scene_build_outside.webp')
    def test_outside(self, main: Home):
        from assets.home.scene.asset import BUILD_CONFIRM
        from tasks.home.scene import OCR_BUILD_STATUS
        assert main.appear(BUILD_CHECK)
        assert not main.appear(BUILD_CONFIRM)
        assert ocr(main, OCR_BUILD_STATUS) == '超出放置区域'

    @image('home/scene_build_overlap.webp')
    def test_overlap(self, main: Home):
        from assets.home.scene.asset import BUILD_CONFIRM
        assert not main.appear(BUILD_CONFIRM)

    @image('home/scene_area.webp')
    def test_shortcut(self, main: Home):
        # the crafted 锻造铺 waits in the first cell of the 快捷栏, shown in the building areas
        from assets.home.scene.asset import SHORTCUT_BAR
        assert sum(main.build_shortcut_cells().values()) == 1
        assert main.appear(SHORTCUT_BAR)

    @image('home/scene_spawn.webp')
    def test_no_shortcut(self, main: Home):
        # the spawn lies outside the building areas: no 快捷栏, though the 耕作模式 pill shows
        from assets.home.scene.asset import SHORTCUT_BAR
        assert not main.appear(SHORTCUT_BAR)
        assert main.appear(FARM_MODE_ENTER)

    @image('home/scene_forge_placed.webp')
    def test_placed(self, main: Home):
        # placed: the cell is empty, the forge offers 锻造铺 and 移动
        assert main.build_shortcut_cells() == {}


class TestExpand:
    @image('home/rare_shop_items.webp')
    def test_items(self, main: Home):
        from assets.home.scene.asset import RARE_SHOP_CHECK
        from tasks.home.scene import OCR_RARE_GRID, PERMIT
        assert main.appear(RARE_SHOP_CHECK)
        assert any(PERMIT in r.ocr_text for r in OCR_RARE_GRID.detect_and_ocr(main.device.image))

    @image('home/rare_shop_permit.webp')
    def test_permit_card(self, main: Home):
        from assets.home.scene.asset import RARE_BUY, RARE_COIN
        from tasks.home.scene import OCR_RARE_CARD_TITLE, OCR_RARE_PRICE, PERMIT, PERMIT_PRICE, parse_wan
        # 家园扩建许可 for 10万 闪亮的硬币
        assert PERMIT in ocr(main, OCR_RARE_CARD_TITLE)
        assert parse_wan(ocr(main, OCR_RARE_PRICE)) == PERMIT_PRICE
        assert main.appear(RARE_COIN)
        assert main.appear(RARE_BUY)

    @image('home/rare_shop_sold.webp')
    def test_sold(self, main: Home):
        from tasks.home.scene import OCR_RARE_GRID, PERMIT
        from module.ocr.ocr import Ocr
        result = next(r for r in OCR_RARE_GRID.detect_and_ocr(main.device.image) if PERMIT in r.ocr_text)
        x1, y1, x2, y2 = result.box
        texts = [r.ocr_text for r in Ocr((x1 - 20, y1 - 75, x2 + 20, y1 - 45), name='T').detect_and_ocr(
            main.device.image)]
        assert any('售罄' in t for t in texts)

    @image('home/scene_talk_expand.webp')
    def test_talk(self, main: Home):
        from tasks.home.scene import OCR_TALK_MENU, TALK_EXPAND
        assert any(TALK_EXPAND in r.ocr_text for r in OCR_TALK_MENU.detect_and_ocr(main.device.image))

    @image('home/scene_expand_submit.webp')
    def test_submit(self, main: Home):
        from assets.home.scene.asset import EXPAND_SUBMIT
        assert main.appear(EXPAND_SUBMIT)

    def test_parse_wan(self):
        from tasks.home.scene import parse_wan
        assert parse_wan('10万') == 100000
        assert parse_wan('2.5万') == 25000
        assert parse_wan('5000') == 5000
        assert parse_wan('') == 0

    @image('home/scene_talk_expanded.webp')
    def test_talk_expanded(self, main: Home):
        # after the hand-in her menu has no 家园扩建
        from tasks.home.scene import OCR_TALK_MENU, TALK_EXPAND
        texts = [r.ocr_text for r in OCR_TALK_MENU.detect_and_ocr(main.device.image)]
        assert any('小铺' in t for t in texts) and not any(TALK_EXPAND in t for t in texts)

    @image('home/rare_shop_items.webp')
    def test_rare_shop_page(self, main: Home):
        from tasks.base.page import page_home_rare_shop
        assert main.ui_get_current_page() == page_home_rare_shop


class TestPackSettle:
    def test_waits_for_still_and_right(self):
        # the panel of 月麻种子*10 as it slides in: "201" mid-animation, then 20 twice: bought at 20
        from tasks.home.home import Home as H
        from tasks.home.keywords import HomeShopGoods
        goods = HomeShopGoods.find(2010104)
        from module.ocr.keyword import normalize
        name = normalize('月麻种子*10')
        reads = iter([(name, 1, 201, 398270), (name, 1, 20, 398270), (name, 1, 20, 398270)]
                     + [(name, 1, 20, 398270)] * 10)
        home = H.__new__(H)
        home.interval_timer = {}
        home.seed_shop_panel = lambda: next(reads)
        home.loop = lambda skip_first=False, timeout=0: iter(range(20))
        home.seed_shop_card = lambda g: None
        home.bug_capture = lambda name: None
        assert home.seed_shop_settle(goods, 1) == (name, 1, 20, 398270)

    def test_wrong_card_is_tapped_again(self):
        # 水灵瓜 asked, the panel still shows the pack selected before: the card is tapped again, then it reads right
        from module.ocr.keyword import normalize
        from tasks.home.home import Home as H
        from tasks.home.keywords import HomeShopGoods
        goods = HomeShopGoods.find(2010110)  # 水灵瓜种子*10, 160
        other, melon = normalize('月麻种子*10'), normalize('水灵瓜种子*10')
        reads = iter([(other, 1, 20, 398270)] * 3 + [(melon, 1, 160, 398270)] * 10)
        taps = []
        home = H.__new__(H)
        home.interval_timer = {}
        home.seed_shop_panel = lambda: next(reads)
        home.loop = lambda skip_first=False, timeout=0: iter(range(20))
        home.seed_shop_card = lambda g: 'CARD'
        class Device:
            def click(self, button):
                taps.append(button)

            def click_record_remove(self, button):
                pass

        class Timer:
            def reached(self):
                return True

            def reset(self):
                pass

        home.device = Device()
        home.get_interval_timer = lambda button, interval=0: Timer()
        home.bug_capture = lambda name: None
        assert home.seed_shop_settle(goods, 1) == (melon, 1, 160, 398270)
        assert taps and taps[0] == 'CARD'


class TestPackFrames:
    """Frames right after a tap on a card of 栗栗花小铺 (live 2026-12-03 16:54)"""

    def reads(self, *names):
        from alasio.base.image.imfile import image_load
        from module.config.config import Config
        from tasks.home.home import Home as H
        import os
        home = H.__new__(H)
        home.config = Config('template', task='Home')
        out = []
        for name in names:
            home.device = type('D', (), {})()
            home.device.image = image_load(os.path.join(os.path.dirname(__file__), '..', '..', 'collection', 'home',
                                                        f'{name}.webp'))
            out.append(home.seed_shop_panel())
        return out

    def settle(self, reads, goods):
        from tasks.home.home import Home as H
        home = H.__new__(H)
        home.interval_timer = {}
        it = iter(reads + [reads[-1]] * 10)
        home.seed_shop_panel = lambda: next(it)
        home.loop = lambda skip_first=False, timeout=0: iter(range(20))
        taps = []
        home.seed_shop_card = lambda g: 'CARD'
        home.seed_shop_find = lambda g: 'CARD'
        home.device = type('Device', (), {'click': lambda self, button: taps.append(button),
                                          'click_record_remove': lambda self, button: None})()
        home.bug_capture = lambda name: None
        return home.seed_shop_settle(goods, 1)

    def test_sliding_in(self):
        # 月麻种子*10 tapped: the first frame has no panel yet, the next ones show it; bought at 20
        from tasks.home.keywords import HomeShopGoods
        sliding, hemp = self.reads('seed_pack_sliding', 'seed_pack_hemp')
        assert sliding[2] != 20
        assert hemp[1:3] == (1, 20)
        assert self.settle([sliding, hemp, hemp], HomeShopGoods.find(2010104))[1:3] == (1, 20)

    def test_previous_pack(self):
        # 水灵瓜种子*10 tapped after 月麻: the first frame still shows 月麻, then 水灵瓜 for 160
        from module.ocr.keyword import normalize
        from tasks.home.keywords import HomeShopGoods
        previous, melon = self.reads('seed_pack_previous', 'seed_pack_melon')
        assert previous[0] == normalize('月麻种子*10')
        assert melon[0] == normalize('水灵瓜种子*10') and melon[1:3] == (1, 160)
        assert self.settle([previous, melon, melon], HomeShopGoods.find(2010110))[0] == melon[0]


class TestPackLimit:
    @image('home/seed_pack_limit.webp')
    def test_left_today(self, main: Home):
        # 月麻种子*10 at 4 packs, past the 3 planned (live 2026-12-03 22:56); 本日限购: 5 left today
        from tasks.home.seed_shop import (
            OCR_PACK_LIMIT, OCR_PACK_NAME, OCR_PACK_QUANTITY, PACK_MAX, PACK_MINUS, PACK_PLUS)
        assert ocr(main, OCR_PACK_NAME) == '月麻种子*10'
        assert ocr(main, OCR_PACK_QUANTITY) == 4
        assert ocr(main, OCR_PACK_LIMIT) == 5
        # - and + on both sides of the count
        x, _ = center(PACK_MINUS)
        assert 880 < x < 935
        x, _ = center(PACK_PLUS)
        assert 1110 < x < 1160
        assert 'MAX' in Ocr(PACK_MAX.area, name='PACK_MAX').ocr_single_line(main.device.image)


class TestShopOpening:
    @image('home/seed_shop_opening.webp')
    def test_opening(self, main: Home):
        # 0.8 s after the tap on 栗栗花小铺: the talk menu is gone, the shop not there yet; she walks about
        from assets.home.scene.asset import SEED_SHOP_CHECK
        from tasks.home.seed_shop import OCR_TALK, TALK_SHOP
        from assets.home.scene.asset import TALK_SHOP_ROW
        assert main.is_in_scene()
        assert not main.appear(SEED_SHOP_CHECK)
        # her nameplate reads 栗栗花小铺 like the row of the menu, only the row's icon tells the menu
        assert any(TALK_SHOP in r.ocr_text for r in OCR_TALK.detect_and_ocr(main.device.image))
        assert not main.appear(TALK_SHOP_ROW)

    @image('home/scene_talk.webp')
    def test_menu_row(self, main: Home):
        from assets.home.scene.asset import TALK_SHOP_ROW
        assert main.appear(TALK_SHOP_ROW)


    @image('home/seed_shop_visitor.webp')
    def test_visitor_beside_her(self, main: Home):
        # live 12-22: 兰香子 stands by, her 对话 is the only row; 栗栗花 is 3 m to the left, her plate cut by the edge
        from assets.home.scene.asset import TALK_SHOP_ROW
        from tasks.home.seed_shop import OCR_SHOP_PLATE, shop_plate
        assert not main.appear(TALK_SHOP_ROW)
        angle, distance = shop_plate(OCR_SHOP_PLATE.detect_and_ocr(main.device.image))
        assert -115 < angle < -80 and 2.5 < distance < 4

    @image('home/seed_shop_behind.webp')
    def test_back_to_her(self, main: Home):
        # live 12-08: she stands a step behind the character at the left, no row while it looks away
        from assets.home.scene.asset import TALK_SHOP_ROW
        from tasks.home.seed_shop import OCR_SHOP_PLATE, shop_plate
        assert not main.appear(TALK_SHOP_ROW)
        angle, distance = shop_plate(OCR_SHOP_PLATE.detect_and_ocr(main.device.image))
        assert -170 < angle < -120 and distance < 1.5

    def test_plate(self):
        from types import SimpleNamespace

        from tasks.home.seed_shop import shop_plate

        def plate(text, *box):
            return shop_plate([SimpleNamespace(ocr_text=text, box=box)])

        # as far as the character, to its right
        angle, distance = plate('栗栗花小铺', 760, 300, 880, 340)
        assert abs(angle - 90) < 1 and 0.9 < distance < 1.2
        # half as wide: twice as far, ahead
        angle, distance = plate('リリカの購買店', 610, 300, 670, 320)
        assert abs(angle) < 1 and 3.4 < distance < 3.6
        # her name alone, another plate, the end of a word in the middle of the screen
        assert plate('栗栗花', 400, 300, 480, 340) is None
        assert plate('兰香子', 700, 400, 820, 460) is None
        assert plate('小铺', 400, 300, 480, 340) is None


class TestShopFace:
    """栗栗花 walks about: steps towards the plate over her head until the row of her shop shows"""

    def run(self, monkeypatch, plates, row_after):
        from types import SimpleNamespace

        from tasks.home import seed_shop
        held, turned = [], []
        plates = iter(plates)
        main = seed_shop.HomeSeedShop.__new__(seed_shop.HomeSeedShop)
        main.device = SimpleNamespace(image=None, screenshot=lambda: None)
        main.joystick = SimpleNamespace(camera=30., hold=lambda bearing, seconds: held.append((bearing, seconds)),
                                        camera_turn=turned.append)
        monkeypatch.setattr(seed_shop, 'shop_plate', lambda results: next(plates))
        monkeypatch.setattr(seed_shop.OCR_SHOP_PLATE, 'detect_and_ocr', lambda image: [])
        monkeypatch.setattr(main, 'loop', lambda **kwargs: iter([None]), raising=False)
        monkeypatch.setattr(main, 'appear', lambda button: button is seed_shop.TALK_SHOP_ROW and
                            len(held) >= row_after, raising=False)
        return main.seed_shop_face(), held, turned

    def test_row_there(self, monkeypatch):
        assert self.run(monkeypatch, [], 0) == (True, [], [])

    def test_step(self, monkeypatch):
        done, held, turned = self.run(monkeypatch, [None, (-90., 3.4), (10., .5)], 2)
        assert done and turned == [120]
        assert held[0] == pytest.approx((-60., 1.5)) and held[1] == pytest.approx((40., .2))

    def test_gives_up(self, monkeypatch):
        done, held, _ = self.run(monkeypatch, [(0., 5.)] * 9, 99)
        assert not done and len(held) == 5


class TestShortcut:
    @image('home/scene_shortcut_four.webp')
    def test_four(self, main: Home):
        # 闪锡矿场, 磨坊, 孵化桩, 熔炉 crafted, one each
        assert main.build_shortcut_cells() == {0: 1, 1: 1, 2: 1, 3: 1}

    @image('home/scene_shortcut_first_empty.webp')
    def test_first_placed(self, main: Home):
        # the mine placed: its cell stays empty, the others do not move up
        assert main.build_shortcut_cells() == {1: 1, 2: 1, 3: 1}


def test_no_flight_in_the_homestead():
    from types import SimpleNamespace

    from tasks.home.scene import SCENE_PLANE, HomeScene
    main = HomeScene.__new__(HomeScene)
    main.minimap = SimpleNamespace(plane=SCENE_PLANE, position=None)
    assert main.nav_fly_allowed() is False
    assert main.nav_fly_allowed(plane=SCENE_PLANE) is False


class TestFieldCard:
    @pytest.mark.parametrize('name', ['scene_farm_mode', 'scene_farm_mode_snap'])
    def test_selected(self, name):
        # the golden frame of the card in use, by day and in the evening
        main = Home.__new__(Home)
        main.device = SimpleNamespace(image=image_load(os.path.join('collection', 'home', f'{name}.webp')))
        assert main.field_selected(good=False)
        assert not main.field_selected(good=True)


class TestPackCost:
    def test_line_further_left(self):
        # live 2026-12-24 04:40: read as 300, 300, 600 and 600, the box cut the first figure
        from tasks.home.seed_shop import OCR_PACK_COST
        rows = image_load(os.path.join('collection', 'home', 'seed_pack_costs.webp'))
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        costs = []
        for y in range(0, 160, 40):
            frame[640:680, 600:800] = rows[y:y + 40]
            costs.append(OCR_PACK_COST.ocr_single_line(frame))
        assert costs == [800, 600, 1600, 1600]

    @pytest.mark.parametrize('name, cost', [
        ('seed_pack_limit', 80), ('seed_pack_hemp', 20), ('seed_pack_melon', 160), ('seed_pack_card_price', 1600)])
    def test_line(self, name, cost):
        from tasks.home.seed_shop import OCR_PACK_COST
        assert OCR_PACK_COST.ocr_single_line(image_load(os.path.join('collection', 'home', f'{name}.webp'))) == cost

    @image('home/seed_pack_card_price.webp')
    def test_card(self, main: Home):
        # the price of one on every whole card, the one in use too
        from tasks.home.seed_shop import card_button, card_price_area, seed_packs
        from tasks.shop.ui import PriceBarOcr
        prices = {}
        for goods, spot, _ in main.seed_shop_cards(list(seed_packs().values())):
            card = card_button(goods, spot)
            if card is not None:
                prices[goods.cn] = PriceBarOcr(card_price_area(card), name='P').ocr_single_line(main.device.image)
        # the title of the card in use is under its count
        assert prices == {'红茄种子*10': 80, '糖心包菜种子*10': 60, '金沙南瓜种子*10': 160}
        middle = card_button(HomeShopGoods.find(2010110), (294, 378))
        assert PriceBarOcr(card_price_area(middle), name='P').ocr_single_line(main.device.image) == 160
