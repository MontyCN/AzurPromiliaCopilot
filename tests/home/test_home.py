from alasio.testing.screenshot import image

from assets.home.cook.asset import COOK_START
from assets.home.farm.asset import FARM_COLLECT, SEED_DEPOSIT, SEED_SLOT_EMPTY
from assets.home.hub.asset import HOME_COLLECT, HOME_COLLECT_RANCH
from tasks.base.page import (
    page_home, page_home_building, page_home_cook, page_home_farm, page_home_food, page_home_order, page_home_seed,
    page_main, page_menu)
from tasks.home.panel import OCR_PANEL_STOCK
from tasks.home.feed import OCR_FOOD_SATIETY
from tasks.home.home import Home
from tasks.home.keywords import HomeSeed
from tasks.home.order import OCR_ORDER_COIN, OCR_ORDER_COUNT


WHEAT = HomeSeed.find('普通金麦种子')


def ocr(main, o):
    return o.ocr_single_line(main.device.image)


class TestPage:
    @image('base/menu.webp')
    def test_menu_entry(self, main: Home):
        from assets.home.hub.asset import MENU_GOTO_HOME
        assert main.appear(MENU_GOTO_HOME)
        assert main.ui_get_current_page() == page_menu

    @image('home/hub.webp')
    def test_hub(self, main: Home):
        assert main.ui_get_current_page() == page_home
        assert main.appear(HOME_COLLECT)
        assert main.appear(HOME_COLLECT_RANCH)
        assert main.get_hub_satiety() == (25, 12100)
        assert main.get_hub_chips() == {'workers': 3, 'plots': 12, 'pasture': 3}

    @image('home/hub_low_food.webp')
    def test_hub_low_food(self, main: Home):
        assert main.ui_get_current_page() == page_home

    @image('home/order_top.webp')
    def test_order(self, main: Home):
        assert main.ui_get_current_page() == page_home_order

    @image('home/food.webp')
    def test_food(self, main: Home):
        assert main.ui_get_current_page() == page_home_food

    @image('home/farm_ready.webp')
    def test_farm(self, main: Home):
        assert main.ui_get_current_page() == page_home_farm

    @image('home/seed_empty.webp')
    def test_seed(self, main: Home):
        assert main.ui_get_current_page() == page_home_seed

    @image('home/building.webp')
    def test_building(self, main: Home):
        assert main.ui_get_current_page() == page_home_building

    @image('home/cook_finished.webp')
    def test_cook(self, main: Home):
        assert main.ui_get_current_page() == page_home_cook

    @image('home/harvest.webp')
    def test_harvest_is_not_a_page(self, main: Home):
        for page in (page_main, page_menu, page_home):
            assert not main.ui_page_appear(page)
        assert main.handle_home_popup()

    @image('home/hub_particle_cap.webp')
    def test_particle_cap(self, main: Home):
        # 上限已满 over the hub after the basket (issue #54, the reporter's frame): 确认 collects the rest
        assert not main.ui_page_appear(page_home)
        assert main.handle_particle_cap()
        assert [c.name for c in main.device.clicks] == ['POPUP_CONFIRM']

    @image('home/labour_dialog_riding.webp')
    def test_particle_cap_other_dialog(self, main: Home):
        # any other 提示 is left alone
        assert not main.handle_particle_cap()
        assert not main.device.clicks

    @image('home/upgrade.webp')
    def test_upgrade(self, main: Home):
        assert not main.ui_page_appear(page_home)
        assert main.handle_home_popup()


class TestOrder:
    @image('home/order_top.webp')
    def test_top(self, main: Home):
        assert ocr(main, OCR_ORDER_COIN) == 22890
        assert ocr(main, OCR_ORDER_COUNT) == (8, 7, 15)
        buttons = main.iter_order_submit()
        assert len(buttons) == 1
        x, y = buttons[0].button.center()
        assert abs(x - 936) < 10 and abs(y - 392) < 10

    @image('home/order_bottom.webp')
    def test_bottom(self, main: Home):
        buttons = main.iter_order_submit()
        assert len(buttons) == 1
        x, y = buttons[0].button.center()
        assert abs(x - 1138) < 10 and abs(y - 571) < 10


class TestFeed:
    @image('home/food.webp')
    def test_food(self, main: Home):
        assert ocr(main, OCR_FOOD_SATIETY) == (25, 12375, 12400)


class TestFarm:
    @image('home/farm_ready.webp')
    def test_ready(self, main: Home):
        assert main.appear(FARM_COLLECT)

    @image('home/farm_empty.webp')
    def test_empty(self, main: Home):
        assert not main.appear(FARM_COLLECT)

    @image('home/seed_empty.webp')
    def test_seed_empty(self, main: Home):
        assert main.appear(SEED_SLOT_EMPTY)
        assert main.get_seed_stock(main.find_seed(WHEAT)) == 448
        assert not main.appear(SEED_DEPOSIT)

    @image('home/seed_queued.webp')
    def test_seed_queued(self, main: Home):
        assert not main.appear(SEED_SLOT_EMPTY)
        assert main.get_seed_stock(main.find_seed(WHEAT)) == 432

    @image('home/seed_quantity.webp')
    def test_seed_quantity(self, main: Home):
        assert main.ui_get_current_page() == page_home_seed
        assert main.appear(SEED_DEPOSIT)
        assert main.get_seed_card() == WHEAT


class TestCook:
    @image('home/cook_finished.webp')
    def test_finished(self, main: Home):
        rows = main.panel_finished_rows()
        assert len(rows) == 1
        x, y = rows[0].button.center()
        assert abs(x - 316) < 8 and abs(y - 386) < 8
        assert main.panel_idle_rows() == 3
        assert main.appear(COOK_START)
        assert ocr(main, OCR_PANEL_STOCK) == 0
        # the quantity row of a dish, 12 px above the one of goods
        assert main.panel_quantity_row() == 549
        assert ocr(main, main.panel_quantity_ocr(549)) == 1
        assert main.panel_materials([4]) == [(5, 4)]

    @image('home/cook_idle.webp')
    def test_idle(self, main: Home):
        assert main.panel_finished_rows() == []
        assert main.panel_idle_rows() == 4
        # read as "974" on the plain area
        assert main.panel_materials([4]) == [(9, 4)]

    @image('home/cook_idle_2.webp')
    def test_idle_2(self, main: Home):
        assert ocr(main, OCR_PANEL_STOCK) == 2
        # read as "7674" on the plain area
        assert main.panel_materials([4]) == [(76, 4)]


class TestLive:
    @image('home/hub_wide_satiety.webp')
    def test_hub_wide_satiety(self, main: Home):
        # 2000/18700 is wider than the counter used to be, the old box read "2000/1870"
        assert main.ui_get_current_page() == page_home
        assert main.get_hub_satiety() == (2000, 18700)
        assert main.get_hub_chips() == {'workers': 8, 'plots': 32, 'pasture': 9}

    @image('home/hub_no_basket.webp')
    def test_hub_no_basket(self, main: Home):
        # the baskets are gone when there is nothing to collect
        assert main.ui_get_current_page() == page_home
        assert not main.appear(HOME_COLLECT)
        assert not main.appear(HOME_COLLECT_RANCH)
        assert main.get_hub_satiety() == (50, 17700)

    @image('home/cook_tab_all.webp')
    def test_recipe_grid(self, main: Home):
        from tasks.home.keywords import HomeCooking
        biscuit = HomeCooking.find('小份波波饼')
        assert not main.panel_selected(biscuit.cn)
        assert main.panel_selected(HomeCooking.find('玉米煎饼').cn)
        # 全部, the second of the five tabs
        from tasks.home.cook import COOK_TAB_ALL, COOK_TABS
        from tasks.home.panel import PanelTabs
        assert PanelTabs(COOK_TABS).get(main) == COOK_TAB_ALL
        cell = main.panel_recipe_cell(biscuit.cn)
        x, y = cell.button.center()
        assert abs(x - 429) < 20 and abs(y - 475) < 25
        # a caption merged with its neighbour by the detector
        cell = main.panel_recipe_cell('红萝排骨汤')
        x, _ = cell.button.center()
        assert abs(x - 745) < 25

    @image('home/food_fed.webp')
    def test_food_fed(self, main: Home):
        assert ocr(main, OCR_FOOD_SATIETY)[::2] == (500, 17700)

    @image('home/order_none.webp')
    def test_order_none(self, main: Home):
        assert main.ui_get_current_page() == page_home_order
        assert main.iter_order_submit() == []
        assert ocr(main, OCR_ORDER_COIN) == 81090
        assert ocr(main, OCR_ORDER_COUNT)[::2] == (7, 15)


class TestHubJP:
    @image('home/jp_hub.webp')
    def test_chips(self, main: Home):
        from module.base.lang import set_game_lang
        set_game_lang('jp')
        try:
            assert main.get_hub_chips()['workers'] == 13
        finally:
            set_game_lang('cn')


class TestChoreWait:
    def test_short_rows(self):
        from tasks.home.home import chore_wait
        # 12-22 04:02: rows of a few seconds made HomeProduce come back in 2 min, 13 runs in 3 h
        finish = [1565, 60, 60, 21, 41, 60, 8, 60, 99, 60, 60, 60]
        assert chore_wait(finish, 4) == 2 * 3600

    def test_half_done(self):
        from tasks.home.home import chore_wait
        # half of the rows done after 3 h
        assert chore_wait([600, 3 * 3600, 3 * 3600, 5 * 3600], 4) == 3 * 3600

    def test_long_rows(self):
        from tasks.home.home import chore_wait
        # every row longer than the pace: back when the first is done
        assert chore_wait([6 * 3600, 9 * 3600], 4) == 6 * 3600
        # past the pace when half of them work longer, at the pace
        assert chore_wait([3600, 8 * 3600, 9 * 3600], 4) == 4 * 3600

    def test_idle(self):
        from tasks.home.home import chore_wait
        assert chore_wait([], 4) == 4 * 3600


class TestSatietyRate:
    def test_rate(self):
        from datetime import datetime, timedelta

        from tasks.home.base import satiety_rate
        t = datetime(2026, 12, 22, 0, 40)
        # 12-22: 605 at 00:40, 495 at 00:48 -> 825/h
        assert satiety_rate(605, t, 495, t + timedelta(minutes=8), 0) == 0
        assert round(satiety_rate(605, t, 495, t + timedelta(minutes=12), 0)) == 550
        # half the new measure, half the old one
        assert satiety_rate(1000, t, 500, t + timedelta(hours=1), 300) == 400
        # an empty table: at least that much
        assert satiety_rate(500, t, 0, t + timedelta(hours=1), 800) == 800
        assert satiety_rate(900, t, 0, t + timedelta(hours=1), 300) == 900
        # a feed between, a gap too long or no read before: unchanged
        assert satiety_rate(500, t, 1800, t + timedelta(hours=1), 300) == 300
        assert satiety_rate(5000, t, 100, t + timedelta(hours=20), 300) == 300
        assert satiety_rate(None, None, 100, t, 300) == 300

    def test_feed_target(self):
        from types import SimpleNamespace

        from tasks.home.home import Home
        main = Home.__new__(Home)
        main.config = SimpleNamespace(is_template_config=False, task='Home',
                                      Home=SimpleNamespace(RunInterval=4, CoinGuide=True),
                                      HomeFeed=SimpleNamespace(TargetSatiety=1000))
        main.hub_chips = {'workers': 0}
        main.home_level = lambda: SimpleNamespace(worker_max=32)
        main.satiety_rate = lambda: 0.
        # the model: 32 x 6.25/h x 4 h x 1.5
        assert main.feed_target() == 1200
        main.satiety_rate = lambda: 825.
        assert main.feed_target() == 4950


class TestChoreDelay:
    def minutes(self, monkeypatch, finish, hungry, hours=4):
        from types import SimpleNamespace

        from alasio.base.timer import getnow

        from tasks.home import home
        monkeypatch.setattr(home, 'home_hours', lambda config: hours)
        targets = []
        config = SimpleNamespace(task_delay=lambda target, server_update: targets.append(target))
        home.chore_delay(config, finish, collect_early=hungry)
        return round((targets[0] - getnow()).total_seconds() / 60)

    def test_hungry(self, monkeypatch):
        # the first batch is done after 80 min, half of them after 3 h
        finish = [4800, 3 * 3600, 5 * 3600]
        assert self.minutes(monkeypatch, finish, hungry=False) == 182
        assert self.minutes(monkeypatch, finish, hungry=True) == 82

    def test_hungry_and_short_batches(self, monkeypatch):
        # batches of 1-2 min while the table never fills: not a run after each of them
        assert self.minutes(monkeypatch, [0, 60, 120], hungry=True) == 62
        assert self.minutes(monkeypatch, [60], hungry=True, hours=1) == 17

    def test_nothing_cooks(self, monkeypatch):
        assert self.minutes(monkeypatch, [], hungry=True) == 242

    def test_never_later(self, monkeypatch):
        finish = [9 * 3600, 10 * 3600]
        assert self.minutes(monkeypatch, finish, hungry=True) == self.minutes(monkeypatch, finish, hungry=False)
