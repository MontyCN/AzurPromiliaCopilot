from datetime import datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest
from alasio.testing.screenshot import image
from alasio.testing.screenshot_device import ScreenshotDevice

import tasks.event.shop as mod
from module.base.server_day import SERVER_TZ
from module.config.config import Config
from tasks.base.page import page_event_shop, page_shop
from tasks.event.keywords import GameEvent
from tasks.shop.planner import EVENT_FILTER_DEFAULT, Offer, goods_class, parse_filter, plan_purchase
from tasks.shop.shop import Shop
from tasks.shop.ui import LimitOcr, ShopCard
from tests.jp_util import jp

EVENT = GameEvent.find(10001)
GOODS = [g for shop in mod.EventShop.event_shops(EVENT) for g in shop.goods]


def cards(main):
    return {c.goods.id: (c.left, c.price) for c in main.shop_cards(mod.EVENT_SHOP_GRID, GOODS)}


class TestPage:
    @image('event/shop_top.webp')
    def test_top(self, main: Shop):
        assert main.ui_get_current_page() == page_event_shop
        assert main.event_points() == 1703
        assert cards(main) == {
            1001505: (1, 200), 1001506: (1, 200), 1001507: (5, 220), 1001509: (1, 1000),
            1001510: (1, 1000), 1001513: (4, 400), 1001514: (6, 120), 1001515: (10, 60)}

    @image('shop/mall_crisis.webp')
    def test_mall_is_another_page(self, main: Shop):
        # The same icon, but it sells for real money too
        assert main.ui_get_current_page() == page_shop

    @pytest.mark.usefixtures(jp.__name__)
    @image('event/jp_event_shop.webp')
    def test_top_jp(self, main: Shop):
        assert main.ui_get_current_page() == page_event_shop
        assert main.event_points() == 100
        assert cards(main) == {
            1001507: (4, 220), 1001509: (1, 1000), 1001510: (1, 1000), 1001511: (1, 800),
            1001512: (3, 400), 1001514: (6, 120), 1001515: (10, 60), 1001516: (30, 20)}

    @image('event/shop_sold.webp')
    def test_sold(self, main: Shop):
        read = cards(main)
        # 已领取: bought before
        assert read[1001508][0] == 0 and read[1001511][0] == 0

    @image('event/shop_sections.webp')
    def test_twins_of_the_third_section(self, main: Shop):
        read = cards(main)
        # 传奇星赐启辉礼盒 is sold in 阶段一 too, for the same price with the same limit
        assert {1001701, 1001702, 1001703, 1001704} <= set(read)
        assert 1001515 not in read and 1001516 not in read

    @image('event/shop_dialog.webp')
    def test_dialog(self, main: Shop):
        dialog = mod.EVENT_SHOP_DIALOG
        assert main.appear(dialog.check)
        assert main.shop_dialog_goods(dialog, GOODS).cn == '传奇星赐启辉礼盒'
        assert dialog.quantity.ocr_single_line(main.device.image) == 1
        assert main.shop_dialog_price(dialog) == 60


def plan(balance, **kwargs):
    offers = [Offer(goods=g, left=g.limit) for g in GOODS]
    return plan_purchase(offers, balance, filter_text=EVENT_FILTER_DEFAULT, **kwargs)


class TestPlan:
    def test_saves_for_the_next(self):
        # Without saving, 100 points go into the cheap goods far down the list
        assert plan(100, save=True) == []
        assert plan(100)
        bought = plan(1703, save=True)
        assert [(g.cn, n) for g, n in bought[:1]] == [('纯粹忆痕', 5)]
        assert all(goods_class(g) in ('gacha', 'runes') for g, _ in bought)

    def test_never(self):
        bought = {g.cn for g, _ in plan(10 ** 6)}
        assert '幻彩的星结卡' not in bought and '尤尼*100' not in bought and '尤尼*2500' in bought


ECHO = '青华幼狐的回响'
ORDER = mod.EventShop.event_shop_order(SimpleNamespace(First=(ECHO,), Filter=Config('template').ShopEvent.Filter))
# The owner's shop on 2026-12-22: the first 回响 (3), the tickets and some more sold out
SOLD = {1001501: 0, 1001511: 0, 1001512: 0, 1001515: 0, 1001707: 0, 1001514: 2}


def first_plan(balance, sold=SOLD, order=ORDER, **kwargs):
    offers = [Offer(goods=g, left=sold.get(g.id, g.limit)) for g in GOODS]
    return [(g.cn, n) for g, n in plan_purchase(offers, balance, filter_text=order, **kwargs)]


class TestFirst:
    """ShopEvent.First: goods in front of the classes"""

    def test_saves(self):
        assert first_plan(250, save=True) == []
        assert first_plan(835, save=True) == [(ECHO, 2)]
        assert first_plan(1650, save=True) == [(ECHO, 4)]
        # Then the classes go on
        assert first_plan(1850, save=True) == [(ECHO, 4), ('永耀之星辰·煌', 2)]

    def test_nothing_kept_at_the_end(self):
        # The last days: the 回响 it can pay, the rest of the points on what comes after them
        bought = first_plan(835)
        assert bought[0] == (ECHO, 2) and len(bought) > 1
        prices = {g.cn: g.price for g in GOODS}
        assert sum(prices[name] * n for name, n in bought) > 835 - 10

    def test_before_the_tickets(self):
        assert first_plan(500, sold={}, save=True) == [(ECHO, 1)]
        assert first_plan(500, sold={}, order=EVENT_FILTER_DEFAULT, save=True) == [('纯粹忆痕', 4)]

    def test_empty_changes_nothing(self):
        conf = Config('template').ShopEvent
        assert conf.First == ()
        order = mod.EventShop.event_shop_order(conf)
        for balance in (250, 835, 1703, 9400):
            for save in (True, False):
                assert first_plan(balance, order=order, save=save) == \
                    first_plan(balance, order=EVENT_FILTER_DEFAULT, save=save)

    def test_options(self):
        from module.config.gen import event_shop_goods
        names = [g.cn for g in event_shop_goods()]
        assert ECHO in names and '幻彩的星结卡' not in names and '尤尼*100' not in names
        # Every option is found by the filter as goods
        assert parse_filter(names) == names

    @pytest.mark.parametrize('seen, scans, bought', [
        # Every card seen: 250 points are saved
        ([None], 1, []),
        # The 回响 missed once, then seen
        ([1001513, None], 2, []),
        # Never seen: nothing that comes after them is bought
        ([1001513, 1001513], 2, [])])
    def test_missed_card(self, monkeypatch, seen, scans, bought):
        main, made = self.trade(monkeypatch, seen)
        got = main.shop_trade(mod.EVENT_SHOP_GRID, None, GOODS, 250, filter_text=ORDER, save=True)
        assert got == bought and made['scans'] == scans and not made['bought']

    def test_missed_card_further_down(self, monkeypatch):
        # A card missed after what is bought today does not matter
        main, made = self.trade(monkeypatch, [1001706])
        main.shop_trade(mod.EVENT_SHOP_GRID, None, GOODS, 835, filter_text=ORDER, save=True)
        assert made == {'scans': 1, 'bought': [(1001513, 2)]}

    @staticmethod
    def trade(monkeypatch, seen):
        main = Game()
        made = {'scans': 0, 'bought': []}

        def scan(self, grid, candidates, wanted=None, sections=None):
            assert any(g.cn == ECHO for g in wanted)
            missed = seen[made['scans']]
            made['scans'] += 1
            return {g: ShopCard(goods=g, button=None, left=SOLD.get(g.id, g.limit), price=g.price)
                    for g in candidates if g.id != missed}

        def buy(self, grid, dialog, card, count, candidates, receipt=None):
            made['bought'].append((card.goods.id, count))
            return count
        monkeypatch.setattr(Game, 'shop_scan', scan)
        monkeypatch.setattr(Game, 'shop_trade', Shop.shop_trade)
        monkeypatch.setattr(Game, 'shop_buy', buy)
        monkeypatch.setattr(Game, 'shop_find', lambda self, grid, goods, candidates, forward=False: ShopCard(
            goods=goods, button=None, left=SOLD.get(goods.id, goods.limit), price=goods.price))
        return main, made


class TestTwoLimits:
    """青华幼狐的回响 is there twice in 阶段一, with a limit of 3 and of 4"""

    @image('event/shop_sold.webp')
    def test_sold_out(self, main: Shop):
        card = next(c for c in main.shop_cards(mod.EVENT_SHOP_GRID, GOODS) if c.goods.cn == ECHO)
        assert (card.goods.id, card.left, card.others) == (1001512, 0, ())

    @pytest.mark.parametrize('left', [1, 2, 3, 4])
    @image('event/shop_top.webp')
    def test_partly_bought(self, main: Shop, monkeypatch, left):
        # With 2 left it was taken for the one of 3, which is sold out
        results = mod.EVENT_SHOP_GRID.ocr.detect_and_ocr(main.device.image)
        limit = [r for r in results if '4/4' in r.ocr_text]
        assert len(limit) == 1
        limit[0].ocr_text = limit[0].ocr_text.replace('4/4', f'{left}/4')
        main._shop_det_cache = (mod.EVENT_SHOP_GRID.name, main.device.image, results)
        read = LimitOcr.ocr_single_line
        monkeypatch.setattr(LimitOcr, 'ocr_single_line',
                            lambda self, image: read(self, image).replace('4/4', f'{left}/4'))
        card = next(c for c in main.shop_cards(mod.EVENT_SHOP_GRID, GOODS) if c.goods.cn == ECHO)
        assert (card.goods.id, card.left) == (1001513, left)


class Game(Shop):
    def __init__(self):
        super().__init__(Config('template'), device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)))
        self.trades = []
        self.scans = 0

    def event_stage_enter(self, event):
        return self.has_tab

    def event_read_left(self, event):
        pass

    def ui_goto(self, *args, **kwargs):
        pass

    def shop_balance(self, read, timeout=4):
        return 1703

    def shop_scan(self, grid, candidates, wanted=None, sections=None):
        self.scans += 1
        return {g: ShopCard(goods=g, button=None, left=g.limit, price=g.price) for g in candidates}

    def _kibo_planner_shop_hints(self):
        return None, None

    def shop_trade(self, grid, dialog, candidates, balance, **kwargs):
        self.trades.append((balance, kwargs['save']))
        return []


@pytest.mark.parametrize('days, tab, trades', [
    (13, True, [(1703, True)]), (1, True, [(1703, False)]), (-1, True, []), (13, False, [])])
def test_trade(monkeypatch, days, tab, trades):
    main, records = shop(monkeypatch, days, tab)
    records['10001'] = {'shop_seen': '2026-12-01'}
    assert main.event_shop_trade(main.config.ShopEvent) == [] and main.trades == trades
    assert ('tab' in records['10001']) is not tab


def test_first_visit_only_lists(monkeypatch):
    main, records = shop(monkeypatch, 13, True)
    main.event_shop_trade(main.config.ShopEvent)
    record = records['10001']
    assert record['shop_seen'] == mod.server_day() and not main.trades
    # The same plan the purchase makes
    assert record['shop_plan'] == [[g.id, n] for g, n in plan(1703, save=True)]
    # Called again on that day: still nothing, and no second list
    main.event_shop_trade(main.config.ShopEvent)
    assert main.scans == 1 and not main.trades
    record['shop_seen'] = '2026-12-01'
    main.event_shop_trade(main.config.ShopEvent)
    assert main.trades == [(1703, True)]


def test_last_days_buy_at_once(monkeypatch):
    main, records = shop(monkeypatch, 1, True)
    main.event_shop_trade(main.config.ShopEvent)
    assert main.trades == [(1703, False)] and not main.scans


def shop(monkeypatch, days, tab):
    end = datetime.now(SERVER_TZ) + timedelta(days=days)
    records = {}
    monkeypatch.setattr(mod, 'event_window', lambda config, event: (None, end))
    monkeypatch.setattr(mod, 'event_records', lambda config: records)
    monkeypatch.setattr(mod, 'event_record_set',
                        lambda config, event, **values: records.setdefault(str(event), {}).update(values))
    main = Game()
    main.has_tab = tab
    return main, records


def test_scan_that_ended_early(monkeypatch):
    from tasks.shop.clerk import ShopClerk
    first, last = GOODS[0], next(g for g in GOODS if g.shop == max(g.shop for g in GOODS))
    scans = [{first: 1}, {first: 1, last: 2}]
    monkeypatch.setattr(ShopClerk, 'shop_scan', lambda self, *args, **kwargs: scans.pop(0))
    main = mod.EventShop.__new__(mod.EventShop)
    assert main.shop_scan(mod.EVENT_SHOP_GRID, GOODS) == {first: 1, last: 2} and not scans
    # The last section was seen: one scan
    scans[:] = [{last: 2}]
    assert main.shop_scan(mod.EVENT_SHOP_GRID, GOODS) == {last: 2}
