"""A shop run that is cut off: what it bought is counted, what it was buying is found out by the next run"""
import contextlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from alasio.ext import env
from alasio.ext.path import PathStr

from module.base import server_day
from module.exception import GameNotRunningError
from tasks.shop.clerk import UNMOVED, UNTOLD, ShopClerk, ShopReceipt, is_refreshed, plan_text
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
        # If the page of the shop is on the screen
        self.shown = True
        self.booked = []
        self.budget = []
        clerk = ShopClerk.__new__(ShopClerk)
        clerk.config = SimpleNamespace(config_name='template')
        monkeypatch.setattr(clerk, '_kibo_planner_shop_hints', lambda: (None, None))
        monkeypatch.setattr(clerk, 'shop_scan', lambda *args, **kwargs: self.cards())
        monkeypatch.setattr(clerk, 'shop_find', lambda grid, goods, *args, **kwargs: self.cards()[goods])
        monkeypatch.setattr(clerk, 'shop_buy', self.buy)
        monkeypatch.setattr(clerk, 'shop_page', lambda: None)
        monkeypatch.setattr(clerk, 'shop_page_shown', lambda *args, **kwargs: self.shown)
        monkeypatch.setattr(clerk, 'handle_reward', lambda *args, **kwargs: False)
        monkeypatch.setattr(clerk, 'loop', lambda **kwargs: range(6))
        monkeypatch.setattr(clerk, '_rescue_notice', lambda: None)
        monkeypatch.setattr(clerk, 'ui_additional', lambda: False)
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
        receipt.result(card.goods, count)
        return count

    def trade(self, goods=(A, B), counter='shiny', booked=None):
        booked = self.booked if booked is None else booked
        return self.clerk.shop_trade(None, None, list(goods), 10 ** 7, budget=10 ** 6, counter=counter,
                                     filter_text=' > '.join(str(g.id) for g in goods),
                                     book=lambda goods, count: booked.append((goods, count)))

    @property
    def receipt(self):
        return ShopReceipt(self.clerk.config, 'shiny')

    @property
    def open(self):
        """Goods whose purchase is not told yet"""
        return [note['id'] for note in self.receipt.pending()]


@pytest.fixture
def shop(monkeypatch):
    return Shop(monkeypatch)


def test_whole_run(shop):
    assert sorted(shop.trade(), key=str) == sorted([(A, 2), (B, 2)], key=str)
    assert sorted(shop.booked, key=str) == sorted([(A, 2), (B, 2)], key=str)
    assert shop.open == []


@pytest.mark.parametrize('made', [True, False])
def test_cut_after_the_confirm(shop, made):
    # The end of the grid is bought first
    shop.cut = {B: made}
    with pytest.raises(GameNotRunningError):
        shop.trade()
    assert shop.booked == []
    assert shop.open == [B.id]
    shop.trade()
    # A purchase that was made is counted, before anything new is planned
    assert shop.booked[0] == ((B, 2) if made else shop.booked[0])
    assert shop.budget[-1] == 10 ** 6 - (B.price * 2 if made else 0)
    # Whatever happened, APC has counted what the account has bought
    count = {A: 5 - shop.left[A], B: 4 - shop.left[B]}
    assert {g: sum(n for goods, n in shop.booked if goods == g) for g in (A, B)} == count
    assert shop.open == []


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
    assert shop.trade() == [(B, 2), (A, 2)]
    assert shop.booked == [(B, 2), (A, 2)]
    # and it says that nothing proves it
    assert shop.clerk.shop_assumed == ((B, 2),)
    assert '(assumed)' in plan_text([(B, 2), (A, 2)], shop.clerk.shop_assumed).split(', ')[0]
    assert '(assumed)' not in plan_text([(A, 2)], shop.clerk.shop_assumed)
    # What it paid itself, for the check of the balance
    assert shop.clerk.shop_spent == A.price * 2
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
    note, = shop.receipt.pending()
    note['time'] = int(note['time'] - timedelta(**kwargs).total_seconds())
    shop.receipt.file.save({'shiny': {str(note['id']): note}})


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
        assert shop.trade([DAILY]) == [(DAILY, 2), (DAILY, 2)]
        assert shop.clerk.shop_assumed == ((DAILY, 2),)
        assert shop.booked == [(DAILY, 2), (DAILY, 2)]

    def test_kept_until_the_end_of_the_week(self, shop):
        shop.receipt.open(shop.cards()[B], 2)
        rewind(shop, days=2)
        assert shop.open == [B.id]
        rewind(shop, days=1)
        assert shop.open == []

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


class Page:
    """
    What the page shows on the looks after a purchase, the last one stays: the limit on the card, None if the card is
    not in view, 'popup' for 获得, 'black' for a picture that is gone, 'dialog' for one that does not answer
    """

    def __init__(self, monkeypatch, clock, looks, goods=A):
        self.looks = list(looks)
        self.goods = goods
        clerk = ShopClerk.__new__(ShopClerk)
        clerk.config = SimpleNamespace(config_name='template')
        clerk.device = SimpleNamespace(screenshot=self.screenshot)
        self.clock = clock
        self.closed = 0
        for name, value in (
                ('handle_reward', self.reward), ('appear', self.appear), ('shop_settle', lambda grid: None),
                ('shop_names', lambda grid: {'other'}), ('_rescue_notice', lambda: None),
                ('ui_additional', lambda: False), ('shop_cards', self.cards),
                ('click_interval', lambda *args, **kwargs: True)):
            monkeypatch.setattr(clerk, name, value)
        self.clerk = clerk

    def screenshot(self):
        self.clock.tick(1)
        if len(self.looks) > 1:
            self.looks.pop(0)

    @property
    def look(self):
        return self.looks[0]

    def reward(self):
        if self.look == 'popup':
            self.closed += 1
            return True
        return False

    def appear(self, button):
        if button == 'dialog':
            return self.look == 'dialog'
        if button == 'page':
            return self.look not in ('popup', 'black', 'dialog')
        return self.look == 'popup'

    def cards(self, *args, **kwargs):
        left = self.look
        return [] if left is None else [ShopCard(goods=self.goods, button=None, left=left, price=0)]

    def bought(self, left, quantity, goods=A, candidates=(A, B), others=('other',)):
        # the frame before the first screenshot
        self.looks.insert(0, 'dialog')
        card = ShopCard(goods=goods, button=None, left=left, price=0)
        dialog = SimpleNamespace(check='dialog', close='close', name='dialog')
        return self.clerk.shop_bought(None, dialog, card, quantity, candidates, page='page', others=others)


@pytest.mark.parametrize('looks,left,quantity,result', [
    ([3], 5, 2, 2),
    # The limit goes down a moment after the page is back
    ([5, 5, 3], 5, 2, 2),
    # The page alone is no proof, nor is the popup against the card
    ([5], 5, 2, UNMOVED),
    (['popup', 5], 5, 2, UNMOVED),
    # Misread once
    ([5, None, 3], 5, 2, 2),
    ([5, 5, 0, 3], 5, 2, 2),
    # More than was bought is a misread, also twice on a still picture
    ([5, 5, 0], 5, 2, UNTOLD),
    (['popup', 0], 5, 2, 2),
    # All there was, and the card is gone
    ([None], 2, 2, 2),
    # Some should be left: where is the card?
    ([None], 5, 2, UNTOLD),
    (['popup', None], 5, 2, 2),
    # No limit on the card
    ([-1], -1, 2, UNTOLD),
    (['popup', -1], -1, 2, 2),
    # The popup comes seconds after the page: the card under it is not gone
    ([5, 5, 5, 'popup', 'popup', 3], 5, 2, 2),
    ([-1, -1, -1, -1, 'popup', -1], -1, 2, 2),
    ([2, 2, 2, 'popup', 2], 2, 2, UNMOVED),
    # Nothing to see: neither bought nor an error
    (['black'], 5, 2, UNTOLD),
    (['black'], 2, 2, UNTOLD),
    (['dialog'], 5, 2, UNTOLD),
    (['popup', 'black'], 5, 2, 2),
])
def test_what_tells_a_purchase(monkeypatch, clock, looks, left, quantity, result):
    assert Page(monkeypatch, clock, looks).bought(left, quantity) == result


def test_the_last_goods_of_a_small_shop(monkeypatch, clock):
    """Sold out it leaves an empty grid, the sign of the page is enough then"""
    page = Page(monkeypatch, clock, [None])
    monkeypatch.setattr(page.clerk, 'shop_names', lambda grid: set())
    assert page.bought(1, 1, others=()) == 1
    # One of two goods left
    page = Page(monkeypatch, clock, [None])
    assert page.bought(1, 1, others={'other'}) == 1
    # but not if the other cards are not to be seen
    page = Page(monkeypatch, clock, [None])
    monkeypatch.setattr(page.clerk, 'shop_names', lambda grid: set())
    assert page.bought(1, 1, others={'other'}) == UNTOLD


def test_a_twin_tells_nothing(monkeypatch, clock):
    goods = next(g for g in GOODS if any(o != g and same_goods(o, g) for o in GOODS))
    assert Page(monkeypatch, clock, [1], goods=goods).bought(2, 1, goods=goods, candidates=GOODS) == UNTOLD
    assert Page(monkeypatch, clock, ['popup', 1], goods=goods).bought(2, 1, goods=goods, candidates=GOODS) == 1


def not_told(shop, monkeypatch, result, made):
    """The next purchase ends with `result`, the ones after it work"""
    def buy(grid, dialog, card, count, candidates, receipt):
        monkeypatch.setattr(shop.clerk, 'shop_buy', shop.buy)
        receipt.open(card, count)
        receipt.result(card.goods, result)
        shop.left[card.goods] -= count if made else 0
        return result

    monkeypatch.setattr(shop.clerk, 'shop_buy', buy)


def counted(shop):
    return {g: sum(n for goods, n in shop.booked if goods == g) for g in (A, B)} == {
        A: 5 - shop.left[A], B: 4 - shop.left[B]}


@pytest.mark.parametrize('result', [UNMOVED, UNTOLD])
def test_a_second_look_tells(shop, monkeypatch, result):
    not_told(shop, monkeypatch, result, made=True)
    assert sorted(shop.trade(), key=str) == sorted([(A, 2), (B, 2)], key=str)
    assert shop.open == [] and shop.clerk.shop_untold == () and counted(shop)


@pytest.mark.parametrize('result', [UNMOVED, UNTOLD])
def test_a_second_look_shows_the_same_limit(shop, monkeypatch, result):
    """Nothing is booked, its note stays, the other goods are bought and the next run looks it up before it buys"""
    not_told(shop, monkeypatch, result, made=False)
    assert shop.trade() == [(A, 2)]
    # The note of A did not take its place
    assert shop.open == [B.id] and shop.clerk.shop_untold == (B,) and shop.booked == [(A, 2)]
    shop.trade()
    assert counted(shop) and shop.open == []


@pytest.mark.parametrize('made', [True, False])
def test_the_page_stays_away(shop, monkeypatch, made):
    """No error, nothing booked, nothing else bought in this shop, and the next run finds out"""
    not_told(shop, monkeypatch, UNTOLD, made=made)
    monkeypatch.setattr(shop.clerk, 'shop_page_shown', lambda *args, **kwargs: False)
    assert shop.trade() == []
    assert shop.booked == [] and shop.open == [B.id] and shop.clerk.shop_untold == (B,)
    monkeypatch.setattr(shop.clerk, 'shop_page_shown', lambda *args, **kwargs: True)
    shop.trade()
    assert counted(shop) and shop.open == []


def test_a_misread_in_the_second_look(shop, monkeypatch):
    """More gone than was bought, seconds after it: no proof. For a note of an earlier run it may be the player"""
    not_told(shop, monkeypatch, UNTOLD, made=False)
    shop.left[B] = 40
    cards = shop.cards
    looks = []

    def scan(*args, **kwargs):
        looks.append(1)
        if len(looks) == 2:
            return {**cards(), B: ShopCard(goods=B, button=None, left=4, price=0)}
        return cards()

    monkeypatch.setattr(shop.clerk, 'shop_scan', scan)
    assert shop.trade() == []
    assert len(looks) == 2 and shop.booked == [] and shop.open == [B.id]


def test_a_late_popup_tells(shop, monkeypatch):
    """No limit to read, and 获得 comes when nobody waits for it any more"""
    shop.left[B] = -1
    not_told(shop, monkeypatch, UNTOLD, made=False)
    popups = [True]
    monkeypatch.setattr(shop.clerk, 'handle_reward', lambda *args, **kwargs: bool(popups and popups.pop()))
    assert (B, 2) in shop.trade()
    assert shop.open == [] and shop.clerk.shop_assumed == ()


def test_no_page_to_settle_on(shop):
    """A page that is not there is no reason to take a purchase for made: the note stays"""
    shop.receipt.open(shop.cards()[B], 2)
    shop.shown = False
    shop.left = {}
    assert shop.trade() == []
    assert shop.open == [B.id] and shop.clerk.shop_untold == (B,) and shop.booked == []


def test_settled_when_nothing_is_affordable(shop):
    shop.receipt.open(shop.cards()[B], 2)
    shop.left[B] -= 2
    booked = []
    assert shop.clerk.shop_trade(None, None, [A, B], 0, counter='shiny', filter_text=f'{A.id} > {B.id}',
                                 book=lambda goods, count: booked.append((goods, count)),
                                 kibo_wants=None, egg_priority=None)[0] == (B, 2)
    assert booked[0] == (B, 2) and shop.open == []


PERMANENT = next(g for g in GOODS if g.period == 'permanent' and not any(o != g and same_goods(o, g) for o in GOODS))
WEEKLY = next(g for g in GOODS if g.period == 'weekly' and not any(o != g and same_goods(o, g) for o in GOODS))


@pytest.mark.parametrize('goods, left, count, after, shown, result', [
    # A permanent limit sold out leaves the grid, a weekly one stays with 0 left
    (PERMANENT, 1, 1, None, True, 1),
    (PERMANENT, 1, 1, None, False, UNTOLD),
    (PERMANENT, 3, 1, None, True, UNTOLD),
    (WEEKLY, 1, 1, None, True, UNTOLD),
    (WEEKLY, 1, 1, 0, True, 1),
    (WEEKLY, 3, 1, 3, True, UNMOVED),
    (WEEKLY, 3, 1, -1, True, UNTOLD),
])
def test_the_whole_grid(goods, left, count, after, shown, result):
    cards = {} if after is None else {goods: ShopCard(goods=goods, button=None, left=after, price=0)}
    note = {'id': goods.id, 'count': count, 'left': left, 'time': 0}
    assert ShopClerk.shop_told(note, cards, [goods], shown) == result


def test_sold_out_by_a_missing_card_is_assumed(shop):
    shop.receipt.open(ShopCard(goods=PERMANENT, button=None, left=1, price=0), 1)
    note, = shop.receipt.pending()
    settle = shop.clerk.shop_settle_receipt
    assert settle(note, {}, [PERMANENT], True) == (1, True, True)
    sold = ShopCard(goods=PERMANENT, button=None, left=0, price=0)
    assert settle(note, {PERMANENT: sold}, [PERMANENT], True) == (1, False, True)


def test_unmoved_before_a_refresh(shop, monkeypatch):
    """A daily limit that had not moved and is new today: nothing was bought"""
    receipt = shop.receipt
    card = ShopCard(goods=DAILY, button=None, left=3, price=0)
    receipt.open(card, 2)
    monkeypatch.setattr('tasks.shop.clerk.is_refreshed', lambda goods, since: True)
    receipt.result(DAILY, UNMOVED)
    settle = shop.clerk.shop_settle_receipt
    assert settle(receipt.pending()[0], {DAILY: card}, [DAILY], True) == (0, False, True)
    receipt.open(card, 2)
    assert settle(receipt.pending()[0], {DAILY: card}, [DAILY], True) == (2, True, True)


def test_the_open_purchase_is_scanned(shop, monkeypatch):
    """The filter may have changed since: its card is looked for all the same"""
    shop.receipt.open(ShopCard(goods=B, button=None, left=4, price=0), 2)
    scanned = []
    monkeypatch.setattr(
        shop.clerk, 'shop_scan', lambda grid, candidates, wanted, sections: scanned.extend(wanted) or shop.cards())
    shop.clerk.shop_trade(None, None, [A, B], 10 ** 7, counter='shiny', filter_text=str(A.id), buyable=[A])
    assert set(scanned) == {A, B}


class TestCallers:
    """A purchase that is not told is no flag for good and no week without a second try"""

    @pytest.fixture
    def totem(self, monkeypatch):
        from tasks.home import totem
        monkeypatch.setattr(totem, 'SHINY_BALANCE', SimpleNamespace(ocr_single_line=lambda image: 10 ** 6))
        main = totem.HomeTotem.__new__(totem.HomeTotem)
        main.config = SimpleNamespace(config_name='alas', is_template_config=False)
        main.device = SimpleNamespace(image=None)
        monkeypatch.setattr(main, 'shiny_goto', lambda: None)
        monkeypatch.setattr(main, 'shop_reserve', lambda: 0)
        monkeypatch.setattr(main, 'shop_page_shown', lambda *args: True)
        return main

    @pytest.mark.parametrize('plan, untold, shown, complete', [
        ((), (), True, True),
        ((), (), False, False),
        (('goods',), ('goods',), True, False),
        (('goods',), (), True, False),
        ((), ('goods',), True, False),
    ])
    def test_totems(self, totem, monkeypatch, plan, untold, shown, complete):
        from tasks.home.totem import TotemRecord

        def trade(*args, **kwargs):
            totem.shop_plan, totem.shop_untold = plan, untold
            return []

        monkeypatch.setattr(totem, 'shop_trade', trade)
        monkeypatch.setattr(totem, 'shop_page_shown', lambda *args: shown)
        assert totem.totem_buy() == 0
        assert TotemRecord(totem.config).complete is complete

    @pytest.mark.parametrize('untold, calls', [((A,), ['retry']), ((), ['delay'])])
    def test_special_exchange(self, monkeypatch, untold, calls):
        from tasks.shop import special
        done = []
        main = special.SpecialExchange.__new__(special.SpecialExchange)
        counter = SimpleNamespace(set=lambda n: None, update=lambda: None, add=lambda n: None)
        main.config = SimpleNamespace(
            SpecialExchange=SimpleNamespace(Filter=(), ShellReserve=0), KiboShell=counter, KiboEggWeek=counter,
            batch_set=lambda: contextlib.nullcontext(), task_delay=lambda **kwargs: done.append('delay'))
        main.device = SimpleNamespace(shop_ready=True)
        main.shop_codex = main.shop_labour = None
        main.shop_untold = untold
        for name, value in (('special_open', lambda: True), ('shop_balance', lambda read: 100),
                            ('shop_trade', lambda *args, **kwargs: []), ('ui_goto', lambda page: None),
                            ('shop_retry', lambda name: done.append('retry'))):
            monkeypatch.setattr(main, name, value)
        main.run()
        assert done == calls
