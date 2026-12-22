"""A shop run that is cut off: what it bought is counted, what it was buying is found out by the next run"""
import json
from types import SimpleNamespace

import pytest
from alasio.ext import env
from alasio.ext.path import PathStr

from module.exception import GameNotRunningError
from tasks.shop.clerk import ShopClerk, ShopReceipt
from tasks.shop.keywords import Shop_200022, Shop_200024
from tasks.shop.planner import GACHA, goods_class
from tasks.shop.ui import ShopCard, same_goods

GOODS = Shop_200022.goods + Shop_200024.goods
# Two goods without a twin that count for the budget of the week, gacha tickets do not
A, B = [g for g in GOODS if g.limit > 1 and goods_class(g) != GACHA
        and not any(o != g and same_goods(o, g) for o in GOODS)][:2]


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

    def buy(self, grid, dialog, card, count, candidates):
        # The order of shop_buy(): note, confirm, read, close
        self.clerk.shop_receipt.open(card, count)
        made = self.cut.pop(card.goods, None)
        if made is not False and self.left[card.goods] > 0:
            self.left[card.goods] -= count
        if made is not None:
            raise GameNotRunningError('Cloud session terminated')
        self.clerk.shop_receipt.close()
        return count

    def trade(self):
        return self.clerk.shop_trade(None, None, [A, B], 10 ** 7, budget=10 ** 6, filter_text=f'{A.id} > {B.id}',
                                     book=lambda goods, count: self.booked.append((goods, count)))


@pytest.fixture
def shop(monkeypatch):
    return Shop(monkeypatch)


def test_whole_run(shop):
    assert sorted(shop.trade(), key=str) == sorted([(A, 2), (B, 2)], key=str)
    assert sorted(shop.booked, key=str) == sorted([(A, 2), (B, 2)], key=str)
    assert ShopReceipt(shop.clerk.config).pending() == {}


@pytest.mark.parametrize('made', [True, False])
def test_cut_after_the_confirm(shop, made):
    # The end of the grid is bought first
    shop.cut = {B: made}
    with pytest.raises(GameNotRunningError):
        shop.trade()
    assert shop.booked == []
    assert ShopReceipt(shop.clerk.config).pending()['id'] == B.id
    shop.trade()
    # A purchase that was made is counted, before anything new is planned
    assert shop.booked[0] == ((B, 2) if made else shop.booked[0])
    assert shop.budget[-1] == 10 ** 6 - (B.price * 2 if made else 0)
    # Whatever happened, APC has counted what the account has bought
    count = {A: 5 - shop.left[A], B: 4 - shop.left[B]}
    assert {g: sum(n for goods, n in shop.booked if goods == g) for g in (A, B)} == count
    assert ShopReceipt(shop.clerk.config).pending() == {}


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


def test_old_receipt_is_forgotten(shop, tmp_path):
    shop.clerk.shop_receipt.open(shop.cards()[B], 2)
    file = tmp_path / 'config' / 'template.shop_receipt.json'
    data = json.loads(file.read_text(encoding='utf-8'))
    data['time'] -= ShopReceipt.MAX_AGE + 1
    file.write_text(json.dumps(data), encoding='utf-8')
    assert shop.clerk.shop_receipt.pending() == {}
