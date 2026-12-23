import os

import pytest

from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image

from assets.freebies.asset import SHOP_DIALOG_CLOSE
from module.config.config import Config
from tasks.shop.keywords import Shop_401, Shop_402, Shop_502, ShopGoods
from tasks.shop.mall import MALL_BALANCE, MALL_DIALOG, MALL_GRID, MALL_SUB_TAB, MALL_TAB, MallShop
from tasks.shop.planner import plan_purchase
from tasks.shop.ui import parse_limit, parse_price, shop_offers
from tests.sim import SimDevice

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def cards(main, shop):
    return [(c.goods.id, c.left, c.price, c.locked) for c in main.shop_cards(MALL_GRID, shop.goods)]


class TestParse:
    def test_price(self):
        assert parse_price('3000') == 3000
        assert parse_price('2.5万') == 25000
        assert parse_price('10万') == 100000
        assert parse_price(';120') == 120
        # the price and the struck-through one before the discount, a leading 0 of the coin icon
        assert parse_price('3000 30万') == 3000
        assert parse_price('03000 30万') == 3000
        assert parse_price('免费') == 0
        assert parse_price('') == -1

    def test_limit(self):
        assert parse_limit('本周限购:1/1') == ('weekly', 1)
        assert parse_limit('本期限购：24/24') == ('monthly', 24)
        assert parse_limit('永久限购:0') == ('permanent', 0)
        assert parse_limit('本日限购:10') == ('daily', 10)
        assert parse_limit('本周限购:') == ('weekly', -1)
        assert parse_limit('已售罄') == ('', 0)
        assert parse_limit('30天06小时') == ('', -1)


class TestTabs:
    @image('shop/mall_crisis.webp')
    def test_crisis(self, main: MallShop):
        assert MALL_TAB.get(main) == '资源交换'
        assert MALL_SUB_TAB.get(main) == '危机讨伐'

    @image('shop/mall_track_return.webp')
    def test_track(self, main: MallShop):
        assert MALL_TAB.get(main) == '星轨兑换'
        assert MALL_SUB_TAB.get(main) == '星辉重聚'

    @image('shop/mall_track_bar.webp')
    def test_bar_scrolled(self, main: MallShop):
        # the bar scrolled to its end: 资源交换 in view, not selected
        assert MALL_TAB.get(main) == '星轨兑换'
        assert '资源交换' in MALL_TAB.read(main)

    @pytest.mark.parametrize('file', ['shop/mall_crisis.webp', 'shop/mall_track_return.webp'])
    def test_one_read_per_image(self, monkeypatch, file):
        # 12-23: the sub tabs are never all in view, each look at them read the same image twice
        from module.ocr.ocr import Ocr
        reads = []
        read = Ocr.detect_and_ocr
        monkeypatch.setattr(Ocr, 'detect_and_ocr', lambda ocr, *args: reads.append(ocr.name) or read(ocr, *args))
        device = SimDevice()
        main = MallShop(Config('template'), device=device)
        device.set_image(image_load(os.path.join(ROOT, 'collection', file)))
        for _ in range(2):
            MALL_SUB_TAB.get(main)
            MALL_TAB.get(main)
        assert sorted(reads) == ['OCR_MallSubTab', 'OCR_MallTab']

    @image('shop/mall_featured_daily.webp')
    def test_other_tab(self, main: MallShop):
        # 甄选星品 > 日常珍供: none of the exchanges
        assert MALL_TAB.get(main) == 'unknown'
        assert MALL_SUB_TAB.get(main) == 'unknown'


class TestGrid:
    @image('shop/mall_crisis.webp')
    def test_crisis(self, main: MallShop):
        assert MALL_BALANCE[Shop_502].ocr_single_line(main.device.image) == 692
        # whole cards only, the fifth column is cut; 尤尼*1000 has no limit
        assert cards(main, Shop_502) == [
            (502015, 1, 12, False), (502009, 8, 120, False), (502011, 24, 25, False), (502013, 40, 2, False),
            (502001, 20, 16, False), (502010, 24, 50, False), (502012, 40, 10, False), (502014, -1, 16, False)]

    # The capture is from before the 12-17 update, which renamed the eggs of this shop (冰鳞之蛋 -> 光滑的冰鳞之蛋,
    # 闪耀的奇波蛋·火 -> 光滑的灼华之蛋 ...): the names on it are no goods of the data any more. Needs a new capture.
    @pytest.mark.xfail(reason='capture predates the 12-17 egg renames', strict=True)
    @image('shop/mall_crisis_scrolled.webp')
    def test_crisis_scrolled(self, main: MallShop):
        found = cards(main, Shop_502)
        # 冰鳞之蛋 at 星识 30, the eggs at 25 (this capture is from before 星识 25), 无瑕的星结卡 at 45;
        # a locked card shows its price grey, not read
        assert (502017, 12, -1, True) in found and (502008, 10, -1, True) in found
        assert len(found) == 8 and all(locked for *_, locked in found)

    @image('shop/mall_track_return.webp')
    def test_track_return(self, main: MallShop):
        assert MALL_BALANCE[Shop_401].ocr_single_line(main.device.image) == 50
        assert MALL_BALANCE[Shop_402].ocr_single_line(main.device.image) == 1650
        # the tickets for 10 回归的星轨 have no limit; the 灵子 for 240 are red, 50 do not buy one
        assert cards(main, Shop_401) == [
            (40101, -1, 10, False), (40103, -1, 10, False), (40105, 2, 240, False), (40107, 2, 240, False),
            (40102, -1, 10, False), (40104, 2, 240, False), (40106, 2, 240, False), (40108, 2, 240, False)]

    @image('shop/mall_crisis.webp')
    def test_plan(self, main: MallShop):
        cards = {c.goods: c for c in main.shop_cards(MALL_GRID, Shop_502.goods)}
        plan = plan_purchase(shop_offers(cards), balance=692)
        # the monthly 灵粹, the best first; never 尤尼 without a limit, no 潜能训练补给 (APC never trains)
        assert plan[0] == (ShopGoods.find(502009), 5)
        assert ShopGoods.find(502015) not in dict(plan)
        assert ShopGoods.find(502014) not in dict(plan)
        assert sum(g.price * n for g, n in plan) <= 692


class TestDialog:
    @image('freebies/shop_dialog_daily_box.webp')
    def test_dialog(self, main: MallShop):
        # the dialog of the daily box of 甄选星品: the same dialog as the exchanges, MIN - 1 + MAX
        assert main.appear(SHOP_DIALOG_CLOSE)
        assert MALL_DIALOG.quantity.ocr_single_line(main.device.image) == 1


class CrisisGrid(SimDevice):
    """危机讨伐 on real frames: its start and its end, a drag to the left shows the end, to the right the start"""
    frames = {'start': 'shop/mall_crisis.webp', 'end': 'shop/mall_crisis_scrolled.webp'}

    def __init__(self, clock, state):
        self.state = state
        self.images = {k: image_load(os.path.join(ROOT, 'collection', v)) for k, v in self.frames.items()}
        super().__init__(clock)

    def render(self):
        return self.images[self.state]

    def on_drag(self, p1, p2):
        self.state = 'end' if p2[0] < p1[0] else 'start'


class TestTradeFromEnd:
    def test_scrolled_to_end(self, clock, monkeypatch):
        # live 12-03: a grid left at its end was read from there, the plan spent all on the last goods. The trade
        # goes back to the start first and buys what a read from the start plans
        start = MallShop(Config('template'), device=CrisisGrid(clock, 'start'))
        cards = {c.goods: c for c in start.shop_cards(MALL_GRID, Shop_502.goods)}
        expected = plan_purchase(shop_offers(cards), balance=692)
        assert expected[0] == (ShopGoods.find(502009), 5)

        device = CrisisGrid(clock, 'end')
        main = MallShop(Config('template'), device=device)
        bought = []

        def buy(grid, dialog, card, count, candidates):
            bought.append((card.goods, count))
            return count

        monkeypatch.setattr(main, 'shop_buy', buy)
        result = main.shop_trade(MALL_GRID, MALL_DIALOG, Shop_502.goods, 692)
        assert sorted((g.id, n) for g, n in result) == sorted((g.id, n) for g, n in expected)
        assert sorted((g.id, n) for g, n in bought) == sorted((g.id, n) for g, n in expected)

    def test_trade_drag_and_ocr_reduction(self, clock, monkeypatch):
        from module.ocr.ocr import Ocr
        device = CrisisGrid(clock, 'end')
        main = MallShop(Config('template'), device=device)
        single_calls = []
        det_calls = []
        orig_single = Ocr.ocr_single_line
        orig_det = Ocr.text_lines

        def wrap_single(ocr_self, img, direct_ocr=False):
            single_calls.append(ocr_self.name)
            return orig_single(ocr_self, img, direct_ocr=direct_ocr)

        def wrap_det(ocr_self, img):
            det_calls.append(ocr_self.name)
            return orig_det(ocr_self, img)

        monkeypatch.setattr(Ocr, 'ocr_single_line', wrap_single)
        monkeypatch.setattr(Ocr, 'text_lines', wrap_det)
        monkeypatch.setattr(main, 'shop_buy', lambda grid, dialog, card, count, candidates: count)

        result = main.shop_trade(MALL_GRID, MALL_DIALOG, Shop_502.goods, 692)
        assert len(result) == 5
        # Drags: 3 (drag_to_start: 1 back + 2 stays) + 3 (scan: 1 fwd + 2 stays) + 1 (find first item) = 7 drags
        assert len(device.drags) <= 8
        # Single-line OCRs: before optimization > 200; now only duplicate-name prices + occasional partial limit (<= 10)
        assert len(single_calls) <= 10
        # det_rec: 2 scan views + 1 find-after-drag (same-screenshot cache skips redundant det_rec!)
        assert 2 <= len(det_calls) <= 5

    def test_unseen_first(self):
        # what a full view buys first was not seen: 幻彩的灵粹 is missing from a read of the end only
        from tasks.shop.clerk import unseen_first
        from tasks.shop.ui import ShopCard
        from module.base.button import ClickButton
        button = ClickButton((0, 0, 1, 1))
        seen = {ShopGoods.find(i): ShopCard(ShopGoods.find(i), button, left, 0) for i, left in
                ((502011, 24), (502013, 40), (502012, 40))}
        assert unseen_first(seen, Shop_502.goods, 692) == ShopGoods.find(502009)
        seen[ShopGoods.find(502009)] = ShopCard(ShopGoods.find(502009), button, 8, 120)
        assert unseen_first(seen, Shop_502.goods, 692) is None
