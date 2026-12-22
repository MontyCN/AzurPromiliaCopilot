"""A shop run that is cut off: what it bought is counted, what it was buying is found out by the next run"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from alasio.ext import env
from alasio.ext.path import PathStr

from module.base import server_day
from module.exception import GameNotRunningError
from tasks.shop.clerk import ShopClerk, ShopReceipt, is_refreshed
from tasks.shop.keywords import Shop_200022, Shop_200024, Shop_200025, ShopGoods
from tasks.shop.planner import GACHA, goods_class
from tasks.shop.ui import ShopCard, same_goods

GOODS = Shop_200022.goods + Shop_200024.goods
# Two goods without a twin that count for the budget of the week, gacha tickets do not
A, B = [g for g in GOODS if g.limit > 1 and goods_class(g) != GACHA
        and not any(o != g and same_goods(o, g) for o in GOODS)][:2]

DAILY = next(g for g in ShopGoods.instances.values() if g.period == 'daily' and goods_class(g) != GACHA)


@pytest.fixture(autouse=True)
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(env, 'PROJECT_ROOT', PathStr.new(str(tmp_path)))


class Shop:
    """What the account has bought, whatever APC knows of it"""

    def __init__(self, monkeypatch):
        self.left = {A: 5, B: 4}
        # Goods whose purchase the connection does not survive: True if the game still made it
        self.cut = {}
        self.booked = []
        self.budget = []
        clerk = ShopClerk.__new__(ShopClerk)
        clerk.config = SimpleNamespace(config_name='template')
        monkeypatch.setattr(clerk, '_kibo_planner_shop_hints', lambda: (None, None))
        monkeypatch.setattr(clerk, 'shop_scan', lambda *args, **kwargs: self.cards())
        monkeypatch.setattr(clerk, 'shop_find', lambda grid, goods, *args, **kwargs: self.cards()[goods])
        monkeypatch.setattr(clerk, 'shop_buy', self.buy)
        monkeypatch.setattr('tasks.shop.clerk.unseen_first', lambda *args, **kwargs: None)
        monkeypatch.setattr('tasks.shop.clerk.plan_purchase', self.plan)
        self.clerk = clerk

    def cards(self):
        return {g: ShopCard(goods=g, button=None, left=n, price=g.price) for g, n in self.left.items()}

    def plan(self, offers, balance, budget=None, **kwargs):
        self.budget.append(budget)
        return [(offer.goods, 2) for offer in offers if offer.left != 0]

    def buy(self, grid, dialog, card, count, candidates, receipt):
        # The order of shop_buy(): note, confirm, read, close
        receipt.open(card, count)
        made = self.cut.pop(card.goods, None)
        if made is not False and self.left[card.goods] > 0:
            self.left[card.goods] -= count
        if made is not None:
            raise GameNotRunningError('Cloud session terminated')
        receipt.close()
        return count

    def trade(self, goods=(A, B), counter='shiny', booked=None):
        booked = self.booked if booked is None else booked
        return self.clerk.shop_trade(None, None, list(goods), 10 ** 7, budget=10 ** 6, counter=counter,
                                     filter_text=' > '.join(str(g.id) for g in goods),
                                     book=lambda goods, count: booked.append((goods, count)))

    @property
    def receipt(self):
        return ShopReceipt(self.clerk.config, 'shiny')


@pytest.fixture
def shop(monkeypatch):
    return Shop(monkeypatch)


def test_whole_run(shop):
    assert sorted(shop.trade(), key=str) == sorted([(A, 2), (B, 2)], key=str)
    assert sorted(shop.booked, key=str) == sorted([(A, 2), (B, 2)], key=str)
    assert shop.receipt.pending() == {}


@pytest.mark.parametrize('made', [True, False])
def test_cut_after_the_confirm(shop, made):
    # The end of the grid is bought first
    shop.cut = {B: made}
    with pytest.raises(GameNotRunningError):
        shop.trade()
    assert shop.booked == []
    assert shop.receipt.pending()['id'] == B.id
    shop.trade()
    # A purchase that was made is counted, before anything new is planned
    assert shop.booked[0] == ((B, 2) if made else shop.booked[0])
    assert shop.budget[-1] == 10 ** 6 - (B.price * 2 if made else 0)
    # Whatever happened, APC has counted what the account has bought
    count = {A: 5 - shop.left[A], B: 4 - shop.left[B]}
    assert {g: sum(n for goods, n in shop.booked if goods == g) for g in (A, B)} == count
    assert shop.receipt.pending() == {}


def test_earlier_purchases_of_a_cut_run_are_counted(shop):
    shop.cut = {A: False}
    with pytest.raises(GameNotRunningError):
        shop.trade()
    assert shop.booked == [(B, 2)]


def test_no_limit_to_read(shop):
    """It may have been bought: count it, and do not buy it again now"""
    shop.left[B] = -1
    shop.cut = {B: True}
    with pytest.raises(GameNotRunningError):
        shop.trade()
    assert shop.trade() == [(A, 2)]
    assert shop.booked == [(B, 2), (A, 2)]
    # The next run buys it again
    assert (B, 2) in shop.trade()


def test_another_shop_leaves_the_receipt_alone(shop):
    """What a gift trade buys or settles is counted by Affinity, not by Shop, and the other way round"""
    gift = next(g for g in Shop_200025.goods if g.limit > 1)
    shop.left[gift] = 9
    shop.cut = {gift: True}
    gifts = []
    with pytest.raises(GameNotRunningError):
        shop.trade([gift], counter='affinity', booked=gifts)
    shop.trade([A, B, gift])
    assert gifts == []
    # only what it bought itself: the gift that was cut off stays with its own counter
    assert sorted(shop.booked, key=str) == sorted([(A, 2), (B, 2), (gift, 2)], key=str)
    shop.trade([gift], counter='affinity', booked=gifts)
    # left 9 -> 7 by the cut, -> 5 by Shop: never more than the purchase itself
    assert gifts[0] == (gift, 2)


def test_goods_no_longer_wanted_are_counted(shop):
    shop.cut = {B: True}
    with pytest.raises(GameNotRunningError):
        shop.trade()
    shop.trade([A])
    assert shop.booked == [(B, 2), (A, 2)]


def rewind(shop, **kwargs):
    """The open purchase was made that long ago"""
    data = shop.receipt.pending()
    data['time'] -= timedelta(**kwargs).total_seconds()
    data['time'] = int(data['time'])
    shop.receipt.file.save({'shiny': data})


WEDNESDAY = datetime(2026, 12, 23, 12, tzinfo=timezone(timedelta(hours=8)))


class TestRefresh:
    @pytest.fixture(autouse=True)
    def now(self, monkeypatch):
        monkeypatch.setattr('tasks.shop.clerk.time.time', WEDNESDAY.timestamp)
        real = server_day.server_now
        monkeypatch.setattr(server_day, 'server_now', lambda now=None: real(WEDNESDAY if now is None else now))

    def test_daily_goods_after_the_refresh_are_counted(self, shop):
        """The limit is full again and tells nothing"""
        shop.left = {DAILY: 10}
        shop.cut = {DAILY: True}
        with pytest.raises(GameNotRunningError):
            shop.trade([DAILY])
        shop.left = {DAILY: 10}
        rewind(shop, hours=9)
        # and today's may be bought
        assert shop.trade([DAILY]) == [(DAILY, 2)]
        assert shop.booked == [(DAILY, 2), (DAILY, 2)]

    def test_kept_until_the_end_of_the_week(self, shop):
        shop.receipt.open(shop.cards()[B], 2)
        rewind(shop, days=2)
        assert shop.receipt.pending()['id'] == B.id
        rewind(shop, days=1)
        assert shop.receipt.pending() == {}

    @pytest.mark.parametrize('goods, ago, refreshed', [
        ('daily', timedelta(hours=7), False),
        ('daily', timedelta(hours=9), True),
        ('weekly', timedelta(days=2), False),
        ('weekly', timedelta(days=3), True),
        ('monthly', timedelta(days=20), False),
        ('monthly', timedelta(days=23), True),
        ('permanent', timedelta(days=99), False),
    ])
    def test_is_refreshed(self, goods, ago, refreshed):
        assert is_refreshed(SimpleNamespace(period=goods), (WEDNESDAY - ago).timestamp()) is refreshed


def test_caps_shrink_by_what_was_bought(shop, monkeypatch):
    seen = []
    monkeypatch.setattr('tasks.shop.clerk.plan_purchase', lambda *args, caps=None, **kwargs: seen.append(caps) or [])
    shop.receipt.open(shop.cards()[B], 1)
    shop.left[B] -= 1
    item = tuple(B.item[:2])
    shop.clerk.shop_trade(None, None, [A, B], 10 ** 7, filter_text=f'{B.id}', counter='shiny', caps={item: 10 ** 6})
    assert seen == [{item: 10 ** 6 - int(B.item[2] or 1)}]
