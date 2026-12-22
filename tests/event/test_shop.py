from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest
from alasio.ext import env
from alasio.ext.path import PathStr
from alasio.testing.screenshot import image
from alasio.testing.screenshot_device import ScreenshotDevice

import tasks.event.shop as mod
from module.base.server_day import SERVER_TZ
from module.config.config import Config
from tasks.base.page import page_event_shop, page_shop
from tasks.event.keywords import GameEvent
from tasks.shop.clerk import ShopReceipt, limit_read
from tasks.shop.planner import EVENT_FILTER_DEFAULT, Offer, goods_class, parse_filter, plan_purchase
from tasks.shop.shop import Shop
from tasks.shop.ui import SOLD_TEXT, LimitOcr, ShopCard, shop_cn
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


# The first 回响 is sold out, the limit line of the second one was not read
UNREAD = [{1001513: (-1, ())}]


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

    @pytest.mark.parametrize('scans, balance, bought', [
        # The limit never read: 250 points stay for the 回响 of 400, the points for one of them too
        (UNREAD * 2, 250, []), (UNREAD * 2, 835, []),
        # Read in the second scan
        (UNREAD + [{}], 250, []), (UNREAD + [{}], 835, [(1001513, 2)]),
        # Its card taken for the sold out one, and the other way round
        ([{1001512: (-1, ()), 1001513: (0, (1001512,))}] * 2, 835, []),
        ([{1001512: (-1, ()), 1001513: (0, (1001512,))}, {}], 835, [(1001513, 2)]),
        # Only the sold out card was seen, without its total: it may be either of the two
        ([{1001512: (0, (1001513,)), 1001513: (0, (1001512,))}] * 2, 835, []),
        ([{1001512: (0, (1001513,)), 1001513: (0, (1001512,))}, {}], 835, [(1001513, 2)]),
        # The same with the other one seen, its limit not read
        ([{1001512: (0, (1001513,)), 1001513: (-1, ())}] * 2, 835, [])])
    def test_limit_not_read(self, monkeypatch, scans, balance, bought):
        main, made = self.trade(monkeypatch, [None, None], scans)
        main.shop_trade(mod.EVENT_SHOP_GRID, None, GOODS, balance, filter_text=ORDER, save=True)
        assert made == {'scans': 2, 'bought': bought}

    def test_sold_out_namesake(self, monkeypatch):
        # The total of the sold out one was not read, but the other one is on sale: that settles it
        main, made = self.trade(monkeypatch, [None], [{1001512: (0, (1001513,))}])
        main.shop_trade(mod.EVENT_SHOP_GRID, None, GOODS, 835, filter_text=ORDER, save=True)
        assert made == {'scans': 1, 'bought': [(1001513, 2)]}

    def test_limit_not_read_further_down(self, monkeypatch):
        # 永耀之星辰·煌 comes after the 回响: they are bought, nothing after 永耀之星辰·煌
        main, made = self.trade(monkeypatch, [None, None], [{1001514: (-1, ())}] * 2)
        main.shop_trade(mod.EVENT_SHOP_GRID, None, GOODS, 1850, filter_text=ORDER, save=True)
        assert made == {'scans': 2, 'bought': [(1001513, 4)]}

    def test_no_limit_is_read(self, monkeypatch):
        # 尤尼*100 and the like have no limit line, they hold nothing up
        main, made = self.trade(monkeypatch, [None], [{g.id: (-1, ()) for g in GOODS if g.limit < 0}])
        main.shop_trade(mod.EVENT_SHOP_GRID, None, GOODS, 1850, filter_text=ORDER, save=True)
        assert made == {'scans': 1, 'bought': [(1001514, 2), (1001513, 4)]}

    def test_limit_not_read_at_the_end(self, monkeypatch):
        # The last days: nothing is saved for, the points go into what is readable
        main, made = self.trade(monkeypatch, [None], UNREAD)
        main.shop_trade(mod.EVENT_SHOP_GRID, None, GOODS, 835, filter_text=ORDER, save=False)
        assert made['bought'] and all(goods != 1001513 for goods, _ in made['bought'])

    @pytest.mark.parametrize('unread, scans, bought', [
        # Cut off after 购买, no limit to tell if the 回响 were bought: the points left are not for what comes after
        (UNREAD * 2, 2, []),
        # The limit tells: 2 were bought, 2 are left to buy
        (({},), 1, [(1001513, 2)])])
    def test_cut_purchase(self, monkeypatch, tmp_path, unread, scans, bought):
        monkeypatch.setattr(env, 'PROJECT_ROOT', PathStr.new(str(tmp_path)))
        main, made = self.trade(monkeypatch, [None] * scans, unread)
        monkeypatch.setattr(Game, 'shop_page_shown', lambda *args, **kwargs: True)
        goods = next(g for g in GOODS if g.id == 1001513)
        receipt = ShopReceipt(main.config, 'event')
        receipt.open(ShopCard(goods=goods, button=None, left=4, price=400), 2)
        monkeypatch.setitem(SOLD, 1001513, 2)
        booked = []
        main.shop_trade(mod.EVENT_SHOP_GRID, None, GOODS, 835, filter_text=ORDER, save=True, counter='event',
                        book=lambda goods, count: booked.append((goods.id, count)))
        assert made == {'scans': scans, 'bought': bought}
        assert booked[0] == (1001513, 2) and not receipt.pending()

    def test_settled_further_down(self, monkeypatch, tmp_path):
        # 永耀之星辰·煌 is not told: the 回响 in front of it are bought, and nothing after it
        monkeypatch.setattr(env, 'PROJECT_ROOT', PathStr.new(str(tmp_path)))
        main, made = self.trade(monkeypatch, [None] * 2, [{1001514: (-1, ())}] * 2)
        monkeypatch.setattr(Game, 'shop_page_shown', lambda *args, **kwargs: True)
        goods = next(g for g in GOODS if g.id == 1001514)
        ShopReceipt(main.config, 'event').open(ShopCard(goods=goods, button=None, left=2, price=120), 1)
        main.shop_trade(mod.EVENT_SHOP_GRID, None, GOODS, 3000, filter_text=ORDER, save=True, counter='event')
        assert made == {'scans': 2, 'bought': [(1001513, 4)]}

    @staticmethod
    def trade(monkeypatch, seen, unread=({}, {})):
        """
        Args:
            seen (list[int | None]): Of each scan, the goods it misses
            unread (list[dict[int, tuple]]): Of each scan, id -> (left, ids of others) of cards read badly
        """
        main = Game()
        made = {'scans': 0, 'bought': []}

        def scan(self, grid, candidates, wanted=None, sections=None):
            assert any(g.cn == ECHO for g in wanted)
            missed, bad = seen[made['scans']], unread[made['scans']]
            made['scans'] += 1
            read = {g: bad.get(g.id, (SOLD.get(g.id, g.limit), ())) for g in candidates if g.id != missed}
            return {g: ShopCard(goods=g, button=None, left=left, price=g.price,
                                others=tuple(o for o in GOODS if o.id in others))
                    for g, (left, others) in read.items()}

        def buy(self, grid, dialog, card, count, candidates, receipt=None):
            made['bought'].append((card.goods.id, count))
            return count
        monkeypatch.setattr(Game, 'shop_scan', scan)
        monkeypatch.setattr(Game, 'shop_trade', Shop.shop_trade)
        monkeypatch.setattr(Game, 'shop_buy', buy)
        monkeypatch.setattr(Game, 'shop_find', lambda self, grid, goods, candidates, forward=False: ShopCard(
            goods=goods, button=None, left=SOLD.get(goods.id, goods.limit), price=goods.price))
        return main, made


@pytest.mark.parametrize('text', ['已领取', '受取済み'])
def test_sold_word(text):
    # The shop of an event says it this way (CN and JP 2026-12)
    assert SOLD_TEXT in shop_cn(text)


def without_limits(monkeypatch, main):
    """The limit lines of the image are not read"""
    results = [r for r in mod.EVENT_SHOP_GRID.ocr.detect_and_ocr(main.device.image) if '/' not in r.ocr_text]
    main._shop_det_cache = (mod.EVENT_SHOP_GRID.name, main.device.image, results)
    monkeypatch.setattr(LimitOcr, 'ocr_single_line', lambda self, image: '')


class TestTwoLimits:
    """青华幼狐的回响 is there twice in 阶段一, with a limit of 3 and of 4"""

    @image('event/shop_sold.webp')
    def test_sold_out(self, main: Shop):
        card = next(c for c in main.shop_cards(mod.EVENT_SHOP_GRID, GOODS) if c.goods.cn == ECHO)
        assert (card.goods.id, card.left, card.others) == (1001512, 0, ())

    @image('event/shop_top.webp')
    def test_not_read(self, main: Shop, monkeypatch):
        # 已售罄 of the one with 3 is on another view: nothing may count the 回响 as sold out
        without_limits(monkeypatch, main)
        card = next(c for c in main.shop_cards(mod.EVENT_SHOP_GRID, GOODS) if c.goods.cn == ECHO)
        assert card.left == -1 and not limit_read(card, {card.goods: card})

    @image('event/shop_sold.webp')
    def test_sold_out_not_read(self, main: Shop, monkeypatch):
        without_limits(monkeypatch, main)
        read = {c.goods.cn: c for c in main.shop_cards(mod.EVENT_SHOP_GRID, GOODS)}
        assert read[ECHO].left == 0 and not limit_read(read[ECHO], {read[ECHO].goods: read[ECHO]})
        # Goods that are there once are sold out, whatever their total
        assert read['青华幼狐'].left == 0 and limit_read(read['青华幼狐'], {})

    @image('event/shop_sold.webp')
    def test_sold_out_in_its_section(self, main: Shop, monkeypatch):
        # Goods that are there once in each section: the header or the goods around them tell which one is sold out
        fox = next(g for g in GOODS if g.cn == '青华幼狐')
        double = replace(fox, id=1001799, shop=GOODS[-1].shop, limit=2)
        read = {c.goods.cn: c for c in main.shop_cards(mod.EVENT_SHOP_GRID, [*GOODS, double])}
        assert read['青华幼狐'].goods.id == 1001511 and limit_read(read['青华幼狐'], {})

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
