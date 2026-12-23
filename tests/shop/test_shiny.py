import os
from datetime import timedelta
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from alasio.base.image.imfile import image_load
from alasio.base.timer import getnow
from alasio.testing.screenshot import image

from assets.freebies.asset import SHOP_DIALOG_CLOSE
from assets.home.scene.asset import RARE_BUY
from module.config.config import Config
from module.exception import GameNotRunningError
from tasks.shop.clerk import UNTOLD, ShopReceipt
from module.ui import draggable_list
from tasks.shop.keywords import ShopGoods
from tasks.shop.shiny import SHINY_BALANCE, SHINY_DIALOG, SHINY_GRID, SHINY_SHOPS, ShinyShop, guide_shiny_goods
from tasks.shop.ui import PriceBarOcr, ShopCard, match_card, match_goods, views_overlap
from tests.sim import SimDevice

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CANDIDATES = [g for shop in SHINY_SHOPS for g in shop.goods]


def cards(main):
    return [(c.goods.id, c.left, c.price, c.locked) for c in main.shop_cards(SHINY_GRID, CANDIDATES)]


class TestGrid:
    @image('shop/shiny_top.webp')
    def test_top(self, main: ShinyShop):
        # a capture from before 星识 25: 角色养成 at the top, the two 纯粹忆痕 for 3000 told apart by the order of the
        # data; 追忆的丝绪 for 1000 and for 2000 by the price
        assert SHINY_BALANCE.ocr_single_line(main.device.image) == 389000
        assert cards(main) == [
            (2030101, 2, 3000, False), (2030201, 2, 3000, False), (2030102, 1, 2000, False),
            (2030104, 5, 1000, False), (2030203, 20, 2000, False), (2030103, 1, 2500, False),
            (2030112, 1, 2000, False), (2030107, 1, 500, False), (2030108, 1, 500, False),
            (2030109, 1, 500, False), (2030110, 1, 500, False), (2030111, 1, 500, False)]

    @image('shop/shiny_kibo.webp')
    def test_kibo(self, main: ShinyShop):
        found = cards(main)
        # 星彩的恩赞奇波蛋 for 1000 (permanent 2) and 2500 (permanent 3); the monthly 潜能训练补给 shows 本期限购:5/5
        assert found[:6] == [
            (2040103, 2, 1000, False), (2040202, 3, 2500, False), (2040203, 5, 1000, False),
            (2040102, 2, 90, False), (2040201, 30, 30, False), (2040101, 4, 18, False)]
        # the second row is above 星识 24
        assert all(locked for *_, locked in found[6:]) and len(found) == 12

    @image('home/rare_shop_sold.webp')
    def test_sold(self, main: ShinyShop):
        found = {g: (left, locked) for g, left, _, locked in cards(main)}
        # 家园扩建许可 bought: 已售罄, 永久限购:0
        assert found[2080301] == (0, False)
        assert found[2080302] == (1, False)

    @image('shop/shiny_end.webp')
    def test_end(self, main: ShinyShop):
        found = {g: (left, locked) for g, left, _, locked in cards(main)}
        # the end of the list: the gifts, the four for 1000 weekly 20; the row above is cut
        assert found[2060201] == (20, False) and found[2060204] == (20, False)
        assert found[2060301][1] and found[2060304][1]


class TestDialog:
    @image('home/rare_shop_permit.webp')
    def test_dialog(self, main: ShinyShop):
        assert main.appear(SHOP_DIALOG_CLOSE) and main.appear(RARE_BUY)
        assert main.shop_dialog_goods(SHINY_DIALOG, CANDIDATES) == ShopGoods.find(2080301)
        assert SHINY_DIALOG.quantity.ocr_single_line(main.device.image) == 1
        assert main.shop_dialog_price(SHINY_DIALOG) == 100000


class PermitShop(SimDevice):
    """
    闪亮奇珍 on real frames: the card of 家园扩建许可 opens its dialog, 购买 gives the 获得 popup, a tap on it shows
    the grid with the permit sold out (moved to the end of its section)
    """
    frames = {'grid': 'home/rare_shop_items.webp', 'dialog': 'home/rare_shop_permit.webp',
              'reward': 'base/popup_get_reward.webp', 'sold': 'home/rare_shop_sold.webp'}

    def __init__(self, clock):
        self.state = 'grid'
        self.images = {k: image_load(os.path.join(ROOT, 'collection', v)) for k, v in self.frames.items()}
        super().__init__(clock)

    def render(self):
        return self.images[self.state]

    def on_click(self, button):
        if self.state == 'grid' and button.name == 'SHOP_CARD_2080301':
            self.state = 'dialog'
        elif self.state == 'dialog' and button.name == 'RARE_BUY':
            self.state = 'reward'
        elif self.state == 'reward' and button.name == 'GET_REWARD':
            self.state = 'sold'


class MemoryFile:
    """A ConfigFile that is not written, the assets stay where the project is"""
    data = None

    def exists(self):
        return self.data is not None

    def load(self):
        return self.data

    def save(self, data):
        self.data = data


class TestBuy:
    def test_buy_once(self, clock):
        device = PermitShop(clock)
        main = ShinyShop(Config('template'), device=device)
        card = next(c for c in main.shop_cards(SHINY_GRID, CANDIDATES) if c.goods.id == 2080301)
        assert (card.left, card.price) == (1, 100000)
        assert main.shop_buy(SHINY_GRID, SHINY_DIALOG, card, 1, CANDIDATES) == 1
        assert device.state == 'sold'
        # the buy button once, whatever the game takes to answer
        assert sum('RARE_BUY' in str(b) for b in device.clicks) == 1

    @pytest.mark.parametrize('after', ['black', 'frozen', 'notice'])
    def test_cut_after_the_tap(self, clock, monkeypatch, after):
        """Live 12-22: the picture went black and the purchase was counted without a look at the card"""
        class Cut(PermitShop):
            def on_click(self, button):
                super().on_click(button)
                if button.name == 'RARE_BUY':
                    self.state = {'black': 'black', 'frozen': 'dialog', 'notice': 'grid'}[after]

        device = Cut(clock)
        device.images['black'] = np.zeros((720, 1280, 3), dtype=np.uint8)
        main = ShinyShop(Config('template'), device=device)
        card = next(c for c in main.shop_cards(SHINY_GRID, CANDIDATES) if c.goods.id == 2080301)
        if after == 'notice':
            def notice():
                raise GameNotRunningError('您已断开连接')
            monkeypatch.setattr(main, '_rescue_notice', notice)
        receipt = ShopReceipt(main.config, 'shiny')
        receipt.file = MemoryFile()
        if after == 'notice':
            # The game itself says that the connection is gone
            with pytest.raises(GameNotRunningError):
                main.shop_buy(SHINY_GRID, SHINY_DIALOG, card, 1, CANDIDATES, receipt=receipt)
        else:
            assert main.shop_buy(SHINY_GRID, SHINY_DIALOG, card, 1, CANDIDATES, receipt=receipt) == UNTOLD
        assert [note['id'] for note in receipt.pending()] == [2080301]
        assert sum('RARE_BUY' in str(b) for b in device.clicks) == 1

    def test_late_popup(self, clock):
        """The page is back before the popup: the card under the popup is not gone, the one after it tells"""
        class Late(PermitShop):
            shots = None

            def on_click(self, button):
                super().on_click(button)
                if button.name == 'RARE_BUY':
                    self.state, self.shots = 'grid', 18

            def screenshot(self):
                if self.shots is not None and self.state == 'grid':
                    self.shots -= 1
                    if not self.shots:
                        self.state = 'reward'
                return super().screenshot()

        device = Late(clock)
        main = ShinyShop(Config('template'), device=device)
        card = next(c for c in main.shop_cards(SHINY_GRID, CANDIDATES) if c.goods.id == 2080301)
        assert main.shop_buy(SHINY_GRID, SHINY_DIALOG, card, 1, CANDIDATES) == 1
        assert device.state == 'sold'

    def test_wrong_price(self, clock):
        # the dialog of the permit for goods of another price: closed, nothing bought
        device = PermitShop(clock)
        main = ShinyShop(Config('template'), device=device)
        card = next(c for c in main.shop_cards(SHINY_GRID, CANDIDATES) if c.goods.id == 2080301)
        card.goods = ShopGoods.find(2080302)
        assert main.shop_buy(SHINY_GRID, SHINY_DIALOG, card, 1, CANDIDATES) == 0
        assert not any('RARE_BUY' in str(b) for b in device.clicks)


class TestMatch:
    def test_price_then_period(self):
        # 奇特的星结卡 for 0 (permanent 1) and for 100 (permanent 50): the price tells them apart and the period
        # rule after it keeps what the price left (live 12-03: the rules were applied side by side, 100 -> 2050101)
        assert match_goods(ShopGoods.find(2050101), CANDIDATES, 100, 'permanent', 50, {}).id == 2050102
        assert match_goods(ShopGoods.find(2050102), CANDIDATES, 0, 'permanent', 1, {}).id == 2050101
        # equal goods take the order of the data, the 30000 one by its price
        taken = {}
        found = [match_goods(ShopGoods.find(2030101), CANDIDATES, price, 'permanent', 2, taken).id
                 for price in (3000, 3000, 30000)]
        assert found == [2030101, 2030201, 2030301]


class TestBoughtOut:
    @image('shop/shiny_top_bought.webp')
    def test_permanent_gone(self, main: ShinyShop):
        # after the purchases of 12-03: the 纯粹忆痕, 追忆的丝绪 for 1000, 耕种之时, 洪流之怒 and
        # 历战勇士 bought out left the grid, 未竟的征途 shows one of its two left
        from tasks.shop.clerk import unseen_first
        found = {c.goods.id: c for c in main.shop_cards(SHINY_GRID, CANDIDATES)}
        assert not {2030101, 2030201, 2030301, 2030104, 2030103, 2030112} & set(found)
        assert found[2030302].left == 1
        # what a full view would buy first is no sold-out permanent good: no second scan (12-04: 纯粹忆痕 asked for one)
        assert unseen_first(found_cards(found), CANDIDATES, 279000, reserve=20000, budget=0) is None


def found_cards(found):
    return {card.goods: card for card in found.values()}


class ShinyMultiGrid(SimDevice):
    """Multi-page 闪亮奇珍 grid over real captures: 角色养成 -> 奇波养成 -> 珍品道具 -> 礼物."""
    frames = ('shop/shiny_top.webp', 'shop/shiny_kibo.webp', 'home/rare_shop_sold.webp', 'shop/shiny_end.webp')

    def __init__(self, clock, start_idx=0):
        self.idx = start_idx
        self.images = [image_load(os.path.join(ROOT, 'collection', f)) for f in self.frames]
        super().__init__(clock)

    def render(self):
        return self.images[self.idx]

    def on_drag(self, p1, p2):
        # drag_points(forward=True) for direction='down' drags upward (p2[1] < p1[1])
        if p2[1] < p1[1]:
            self.idx = min(self.idx + 1, len(self.images) - 1)
        else:
            self.idx = max(self.idx - 1, 0)


class TestSpeed:
    def _count_single_line(self, monkeypatch):
        from module.ocr.ocr import Ocr
        calls = []
        orig = Ocr.ocr_single_line

        def wrapped(ocr_self, img, direct_ocr=False):
            calls.append(ocr_self.name)
            return orig(ocr_self, img, direct_ocr=direct_ocr)

        monkeypatch.setattr(Ocr, 'ocr_single_line', wrapped)
        return calls

    @image('shop/shiny_end.webp')
    def test_unwanted_view_zero_per_card_ocr(self, main: ShinyShop, monkeypatch):
        calls = self._count_single_line(monkeypatch)
        # Gifts are not wanted when looking for 斗士之果 -> 0 Limit/State/Price OCR calls
        found = main.shop_cards(SHINY_GRID, CANDIDATES, wanted_names={'斗士之果'}, read_unique_price=False)
        assert found == []
        assert calls == []

    @image('shop/shiny_kibo.webp')
    def test_find_single_item_ocr_reduction(self, main: ShinyShop, monkeypatch):
        calls = self._count_single_line(monkeypatch)
        # 查找 斗士之果: det_rec reads limit & locked state, unique name skips PriceBarOcr -> 0 single-line OCRs
        found = main.shop_cards(SHINY_GRID, CANDIDATES, wanted_names={'斗士之果'}, read_unique_price=False)
        assert [(c.goods.id, c.left, c.locked) for c in found] == [(2040307, 1, True)]
        assert calls == []

    @image('shop/shiny_top.webp')
    def test_top_wanted_and_overlap_skip_ocr_reduction(self, main: ShinyShop, monkeypatch):
        from tasks.shop.planner import SHINY_FILTER_DEFAULT, filter_wanted
        calls = self._count_single_line(monkeypatch)
        wanted_names = {g.cn for g in filter_wanted(CANDIDATES, SHINY_FILTER_DEFAULT)}
        cards1 = main.shop_cards(SHINY_GRID, CANDIDATES, wanted_names=wanted_names, read_unique_price=False)
        assert len(cards1) == 12  # includes weekly 原初水滴 (2030102)
        # Before optimization: ~38 single-line OCRs; now only partial limits + 4 duplicate-name prices (<= 8)
        assert len(calls) <= 8
        # Re-scanning with skip_goods reuses already-seen unique cards (e.g. 耕种之时, 洪流之怒, 历战勇士 x5)
        seen = {c.goods: c for c in cards1}
        calls.clear()
        main.shop_cards(SHINY_GRID, CANDIDATES, wanted_names=wanted_names, skip_goods=seen, read_unique_price=False)
        assert len(calls) <= 6

    def test_scan_stops_at_unwanted_section(self, clock, monkeypatch):
        from tasks.shop.planner import SHINY_FILTER_DEFAULT, filter_wanted
        device = ShinyMultiGrid(clock, start_idx=0)
        main = ShinyShop(Config('template'), device=device)
        # The captures lie further apart than a drag goes, there is no distance to find between them
        monkeypatch.setattr(draggable_list, 'view_shift', lambda before, after, distances, **kwargs:
                            0 if np.array_equal(before, after) else None)
        calls = self._count_single_line(monkeypatch)
        wanted = filter_wanted(CANDIDATES, SHINY_FILTER_DEFAULT)
        seen = main.shop_scan(SHINY_GRID, CANDIDATES, wanted=wanted, sections=tuple(s.id for s in SHINY_SHOPS))
        # Stopped right at 珍品道具 (idx=2), never dragged to 礼物 (idx=3)
        assert device.idx == 2
        # Only 2 non-moving drags at start (instead of 6) + 2 forward drags = 4 total drags
        assert len(device.drags) == 4
        assert 2030104 in {g.id for g in seen} and 2040103 in {g.id for g in seen}
        assert 2060201 not in {g.id for g in seen}
        # Only <= 12 single-line OCRs across all 3 views (vs ~112 before)
        assert len(calls) <= 12

    def test_shop_trade_skips_when_unaffordable_and_prunes_budget_zero(self, clock, monkeypatch):
        from tasks.shop.planner import SHINY_FILTER_DEFAULT
        from tasks.shop.shiny import SHINY_DIALOG
        device = ShinyMultiGrid(clock, start_idx=0)
        main = ShinyShop(Config('template'), device=device)
        scanned = []

        def fake_scan(grid, candidates, wanted=None, sections=None):
            scanned.append([g.id for g in (wanted or [])])
            return {}

        monkeypatch.setattr(main, 'shop_scan', fake_scan)
        # Below reserve (balance <= reserve) with non-free filter -> skips grid scan completely (0 drags, 0 OCR)
        bought = main.shop_trade(
            SHINY_GRID, SHINY_DIALOG, CANDIDATES, balance=20000,
            filter_text='gacha > runes', sections=tuple(s.id for s in SHINY_SHOPS), reserve=20000, budget=50000,
        )
        assert bought == []
        assert scanned == []
        # budget=0 keeps only gacha tickets (200022) and 0-cost free cards (2050101), pruning 200024 kibo items!
        main.shop_trade(
            SHINY_GRID, SHINY_DIALOG, CANDIDATES, balance=389000,
            filter_text=SHINY_FILTER_DEFAULT, sections=tuple(s.id for s in SHINY_SHOPS), reserve=20000, budget=0,
        )
        assert len(scanned) == 1
        assert 2030101 in scanned[0] and 2050101 in scanned[0]
        assert not any(gid // 1000 == 204 for gid in scanned[0])



class TestGuide:
    """Live 12-21 and 12-22: the coin guide took the permanent 星脉结晶 for the weekly ones and bought neither"""
    # name, price, period, left as the logs of 12-22 07:25 and the goods data show them
    CARDS = [
        ('清莹的星脉结晶*10', 300, 'permanent', 2, 2030106), ('清莹的星脉结晶*10', 100, 'permanent', 21, 2030202),
        ('清莹的星脉结晶*10', 1000, 'weekly', 40, 2030307), ('清莹的星脉结晶*10', 3000, 'weekly', 0, 2030408),
        ('纯澈的星脉结晶*10', 6000, 'permanent', 4, 2030308), ('纯澈的星脉结晶*10', 10000, 'weekly', 10, 2030409)]

    def test_goods(self):
        goods = {g.id for g in guide_shiny_goods()}
        assert {card[-1] for card in self.CARDS} <= goods
        # no monthly gear and no permanent goods without a weekly tier
        assert all(g.period in ('weekly', 'permanent') for g in guide_shiny_goods())
        assert not {2030302, 2030103} & goods

    def test_trade(self, clock, monkeypatch):
        main = ShinyShop(Config('template'), device=ShinyMultiGrid(clock))
        dialogs = []

        def scan(grid, candidates, wanted=None, sections=None):
            taken = {}
            cards = {}
            for name, price, period, left, ident in self.CARDS:
                keyword = next(g for g in candidates if g.cn == name)
                goods = match_goods(keyword, candidates, price, period, left, taken)
                assert goods.id == ident
                cards[goods] = ShopCard(goods=goods, button=None, left=left, price=price)
            return cards

        def buy(grid, dialog, card, count, candidates, receipt=None):
            dialogs.append((card.goods.id, count))
            # the dialog shows the price of the card tapped, shop_dialog_quantity compares it with the data
            assert card.price == card.goods.price
            return count

        monkeypatch.setattr(main, 'shiny_goto', lambda: None)
        monkeypatch.setattr(main, 'shop_scan', scan)
        monkeypatch.setattr(main, 'shop_find', lambda grid, goods, candidates, forward: scan(grid, candidates)[goods])
        monkeypatch.setattr(main, 'shop_buy', buy)
        monkeypatch.setattr('tasks.shop.shiny.home_coin_guide', lambda config: True)
        monkeypatch.setattr(PriceBarOcr, 'ocr_single_line', lambda *args, **kwargs: 791000)
        monkeypatch.setattr(main, '_kibo_planner_shop_hints', lambda: (None, None))
        week = SimpleNamespace(Value=0, update=lambda: None, add=lambda amount: added.append(amount))
        added = []
        monkeypatch.setattr(main, 'config', SimpleNamespace(
            is_template_config=True, config_name='template', ShopShinySpent=week))
        conf = SimpleNamespace(WeeklySpend=1000000, CoinReserve=300000, Filter=())
        bought = main.shiny_trade(conf)
        assert {g.id: n for g, n in bought} == {
            2030106: 2, 2030202: 21, 2030307: 40, 2030308: 4, 2030409: 10}
        assert len(dialogs) == 5
        # Counted purchase by purchase: a run that is cut off keeps what it spent
        assert sorted(added) == sorted([2 * 300, 21 * 100, 40 * 1000, 4 * 6000, 10 * 10000])


class TestSoldNamesake:
    """
    Live 12-22 12:44: 清莹的星脉结晶*10 for 3000 (2030408) was sold out and showed no price. On the way back to the one
    for 1000 with 40 left (2030307) it was taken for that one, "left 0", and none was bought.
    """
    ON_SALE = [(300, 'permanent', 2), (100, 'permanent', 21), (1000, 'weekly', 40)]
    SOLD = [(-1, 'weekly', 0)]

    @staticmethod
    def view(rows):
        keyword = ShopGoods.find(2030307)
        taken = {}
        found = []
        for price, period, left in rows:
            goods, others = match_card(keyword, CANDIDATES, price, period, left, taken)
            found.append(ShopCard(goods=goods, button=None, left=left, price=price, others=others))
        return found

    def shop(self, clock, monkeypatch, views, start=0):
        device = ShinyMultiGrid(clock, start_idx=start)
        main = ShinyShop(Config('template'), device=device)

        def read(grid, candidates, **kwargs):
            found = self.view(views[device.idx]) if device.idx < len(views) else []
            return found, [card.goods for card in found]

        monkeypatch.setattr(main, '_read_cards', read)
        return main

    def test_card(self):
        goods, others = match_card(ShopGoods.find(2030307), CANDIDATES, -1, 'weekly', 0, {})
        assert {goods.id, *(g.id for g in others)} == {2030307, 2030408}
        # The price tells them apart, a goods alone of its name needs none
        assert match_card(ShopGoods.find(2030307), CANDIDATES, 3000, 'weekly', 0, {})[1] == ()
        assert match_card(ShopGoods.find(2030102), CANDIDATES, -1, 'weekly', 0, {})[1] == ()
        # Its equal twin 2030201 is no other goods, the 纯粹忆痕 for another price are
        goods, others = match_card(ShopGoods.find(2030101), CANDIDATES, -1, 'permanent', 0, {})
        assert goods.id == 2030101 and {g.id for g in others} == {2030301, 2030401}

    def test_find_goes_past_the_sold_one(self, clock, monkeypatch):
        main = self.shop(clock, monkeypatch, [self.ON_SALE, self.SOLD], start=1)
        card = main.shop_find(SHINY_GRID, ShopGoods.find(2030307), CANDIDATES)
        assert (card.goods.id, card.left, card.price) == (2030307, 40, 1000)

    @pytest.mark.parametrize('views', [[ON_SALE, SOLD], [SOLD, ON_SALE]])
    def test_scan(self, clock, monkeypatch, views):
        main = self.shop(clock, monkeypatch, views)
        wanted = [ShopGoods.find(i) for i in (2030106, 2030202, 2030307, 2030408)]
        seen = main.shop_scan(SHINY_GRID, CANDIDATES, wanted=wanted)
        assert {goods.id: card.left for goods, card in seen.items()} == {
            2030106: 2, 2030202: 21, 2030307: 40, 2030408: 0}

    def test_bought_is_not_read_off_the_sold_one(self, clock, monkeypatch):
        main = self.shop(clock, monkeypatch, [self.SOLD])
        card = ShopCard(goods=ShopGoods.find(2030307), button=None, left=40, price=1000)
        # Its 0 left are not those of the card
        assert main.shop_card_tells(SHINY_GRID, card, 40, CANDIDATES) == 40
        # 35 should be on sale still, and nothing says that any was bought
        assert main.shop_card_tells(SHINY_GRID, card, 5, CANDIDATES) is None


class TestReserve:
    """What gifts and totems leave to 闪亮奇珍: the settings of the task Shop"""

    @staticmethod
    def reserve(monkeypatch, spent, time):
        values = {('Shop', 'ShopShiny', 'CoinReserve'): 300000, ('Shop', 'ShopShiny', 'WeeklySpend'): 1000000,
                  ('Shop', 'ShopShinySpent', 'Value'): spent, ('Shop', 'ShopShinySpent', 'Time'): time}
        shop = ShinyShop(Config('template'), device=object())
        monkeypatch.setattr(shop.config, 'cross_get', lambda *key, default=None: values[key])
        return shop.shop_reserve()

    def test_settings_of_the_player(self, monkeypatch):
        assert self.reserve(monkeypatch, 584000, getnow()) == 300000 + 416000
        assert self.reserve(monkeypatch, 1200000, getnow()) == 300000

    def test_spending_of_last_week_is_over(self, monkeypatch):
        assert self.reserve(monkeypatch, 584000, getnow() - timedelta(days=8)) == 1300000


class LongList(SimDevice):
    """
    闪亮奇珍 with ten rows of cards off real frames, a finger moves it as far as it goes.

    Args:
        fault (str): What happens to the second drag: '' nothing, 'missed' the game does not take it, 'late' its picture
            comes only after the list was given up as not moved
    """
    ROW = 240

    def __init__(self, clock, fault=''):
        x1, self.y1, x2, self.y2 = SHINY_GRID.area
        self.columns = slice(x1, x2)
        rows = []
        for file in ('shop/shiny_top', 'shop/shiny_kibo', 'home/rare_shop_sold', 'shop/shiny_cards',
                     'shop/shiny_top_bought'):
            self.frame = image_load(os.path.join(ROOT, 'collection', f'{file}.webp'))
            # The first row of a list at its top starts here
            rows.append(self.frame[self.y1 + 5:self.y1 + 5 + 2 * self.ROW, self.columns])
        self.list = np.concatenate(rows)
        self.fault = fault
        self.place = self.shown = 0
        self.shown_at = 0.
        self.count = 0
        super().__init__(clock)

    def on_drag(self, p1, p2):
        self.render()
        self.count += p1[1] > p2[1]
        if self.count == 2 and self.fault == 'missed':
            self.count += 1
            return
        self.place = min(max(self.place + p1[1] - p2[1], 0), len(self.list) - (self.y2 - self.y1))
        self.shown_at = self.clock.now
        if self.count == 2 and self.fault == 'late':
            self.count += 1
            self.shown_at += 3

    def render(self):
        if self.clock.now >= self.shown_at:
            self.shown = self.place
        out = self.frame.copy()
        out[self.y1:self.y2, self.columns] = self.list[self.shown:self.shown + self.y2 - self.y1]
        return out


class TestWhole:
    """What proves that the scan saw the whole list: every view goes on where the one before ended"""

    @pytest.fixture
    def scan(self, clock, monkeypatch):
        def run(fault):
            monkeypatch.setattr('tasks.shop.shiny.known_player_level', lambda config, default=0: 60)
            main = ShinyShop(Config('template'), device=LongList(clock, fault))
            # Only the pictures are of interest: the names are fine in every scan
            monkeypatch.setattr(main, '_read_cards', lambda *args, **kwargs: ([], list(SHINY_SHOPS[-1].goods)))
            monkeypatch.setattr(main, 'shop_scan_start', lambda grid: setattr(main, 'shiny_top', True))
            main.shop_scan(SHINY_GRID, CANDIDATES)
            assert main.device.shown == len(main.device.list) - 570
            return main.shop_scan_whole(SHINY_GRID), len(main._shop_scan_views)
        return run

    def test_drags(self, scan):
        whole, views = scan('')
        assert whole and views >= 7

    def test_missed_drag_repeated(self, scan):
        whole, views = scan('missed')
        assert whole and views >= 7

    def test_skipped_row(self, scan):
        # The picture of a drag comes late, the repeat goes on top of it
        whole, views = scan('late')
        assert not whole

    @staticmethod
    def compressed(view):
        return cv2.imdecode(cv2.imencode('.jpg', view, [cv2.IMWRITE_JPEG_QUALITY, 40])[1], cv2.IMREAD_COLOR)

    @pytest.mark.parametrize('order', [range(10), (4, 5, 0, 1, 2, 3, 8, 9, 6, 7), (2, 6, 1, 9, 4, 0, 7, 3, 8, 5)])
    def test_overlap(self, clock, order):
        rows = LongList(clock).list.reshape(10, 240, -1, 3)
        rows = np.concatenate([rows[i] for i in order])
        for top in range(0, 1200, 170):
            before = self.compressed(rows[top:top + 570])

            def after(distance):
                y = top + int(distance)
                part = distance % 1
                # The list between two pixels
                view = (1 - part) * rows[y:y + 570] + part * rows[y + 1:y + 571]
                return self.compressed(np.round(view).astype(np.uint8))
            for distance in (0, 40, 257, 285.25, 285.5, 313.5, 320):
                assert views_overlap(before, after(distance)), distance
            # Nothing in common, or too little of it to tell
            for distance in (345, 440.5, 480, 540, 570, 600, 626):
                assert not views_overlap(before, after(distance)), distance

    def test_real_views(self):
        # Two captures of one list, 293.25 px apart (audit-code-b): a comparison by whole pixels came to 0.827
        x1, y1, x2, y2 = SHINY_GRID.area
        cards, kibo = (image_load(os.path.join(ROOT, 'collection', 'shop', f'{file}.webp'))[y1:y2, x1:x2]
                       for file in ('shiny_cards', 'shiny_kibo'))
        assert views_overlap(cards, kibo)
        # Not the other way round, the scan only goes on
        assert not views_overlap(kibo, cards)

    def test_star_link_cards(self):
        # Recorded live 12-23 before and after one drag: the rows of 星结卡 are the most alike of the list
        first, second = (image_load(os.path.join(ROOT, 'collection', 'shop', f'shiny_list_cards_{i}.webp'))
                         for i in (1, 2))
        assert views_overlap(first, second)
        rows = np.concatenate([first, second[570 - 263:]])
        # Lower views, so that a whole row can be skipped between two of them: up to 0.888 alike
        height = 250
        for top in range(0, len(rows) - 2 * height, 5):
            for distance in (240, 243, 246, 250):
                before, after = rows[top:top + height], rows[top + distance:top + distance + height]
                assert not views_overlap(before, after), (top, distance)

    def test_empty_views(self):
        blank = np.full((570, 1020, 3), 40, dtype=np.uint8)
        assert not views_overlap(blank, blank)


def test_sold_out_card_has_no_price(monkeypatch):
    """A stray number on a card with 已售罄 must not settle which one of its name it is (audit-code-b)"""
    device = SimDevice()
    device.set_image(image_load(os.path.join(ROOT, 'collection', 'shop/shiny_top.webp')))
    main = ShinyShop(Config('template'), device=device)
    monkeypatch.setattr('tasks.shop.ui._det_state', lambda *args: '已售罄')
    monkeypatch.setattr(PriceBarOcr, 'ocr_single_line', lambda *args, **kwargs: 7)
    silk = [c for c in main.shop_cards(SHINY_GRID, CANDIDATES) if c.goods.cn == '追忆的丝绪']
    assert len(silk) == 2 and all(c.sold_out and c.left == 0 and c.price == -1 for c in silk)
