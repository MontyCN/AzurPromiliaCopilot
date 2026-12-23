from datetime import timedelta

from tasks.home.keywords import HomeSeed
from tasks.home.seed_shop import plan_seed_purchase, seed_packs, shop_seed

HEMP = HomeSeed.find('月麻种子')
MELON = HomeSeed.find('普通水灵瓜种子')
WHEAT = HomeSeed.find('普通金麦种子')


def names(plan):
    return [(goods.cn, packs) for goods, packs in plan]


class TestSeedShop:
    def test_packs(self):
        packs = seed_packs()
        assert packs[HEMP.seed_item].cn == '月麻种子*10' and packs[HEMP.seed_item].cost[2] == 20
        # the free single 金麦 seeds and the fruit trees are no daily packs
        assert packs[WHEAT.seed_item].item[2] == 10
        assert all(g.refresh[0] == 4 for g in packs.values())
        assert shop_seed(packs[HEMP.seed_item]) == HEMP
        # player level 15: 月麻 unlocks at 20
        assert HEMP.seed_item not in seed_packs(level=15)

    def test_plan(self):
        # 48 月麻 seeds for an order, then 100 水灵瓜 to fill: 5 packs of 月麻 (100 coins), 10 of 水灵瓜 (1600)
        plan = plan_seed_purchase([(HEMP, 48), (MELON, 100)], coins=143690, spent=0, reserve=20000, cap=2000)
        assert names(plan) == [('月麻种子*10', 5), ('水灵瓜种子*10', 10)]

    def test_guards(self):
        # the daily cap: 300 coins left after 1700 today
        plan = plan_seed_purchase([(HEMP, 48), (MELON, 100)], coins=143690, spent=1700, reserve=20000, cap=2000)
        assert names(plan) == [('月麻种子*10', 5), ('水灵瓜种子*10', 1)]
        # never below the reserve
        assert plan_seed_purchase([(HEMP, 48)], coins=20050, spent=0, reserve=20000, cap=2000) == \
            [(plan[0][0], 2)]
        assert plan_seed_purchase([(HEMP, 48)], coins=19000, spent=0, reserve=20000, cap=2000) == []
        # the shop's daily limit, 15 packs, 12 bought today
        assert names(plan_seed_purchase([(HEMP, 480)], coins=143690, spent=0, reserve=20000, cap=2000,
                                        bought={plan[0][0].id: 12})) == [('月麻种子*10', 3)]

    def test_wanted(self):
        from tasks.home.farm import plan_seeds
        from tasks.home.seed_shop import seeds_wanted, stock_with_shop
        stock = {HomeSeed.find('普通金麦种子'): 55, HomeSeed.find('普通狼椒种子'): 12}
        # 50 plots for 4 hours: with the shop the slowest crops fill them, none of which is in stock
        shop = stock_with_shop(stock, reserve=10)
        plan = plan_seeds(shop, [], plots=50, hours=4, demand={}, reserve=10, free_slots=12)
        wanted = seeds_wanted(plan, stock, reserve=10)
        assert wanted and all(seed.grow_seconds >= 14400 for seed, _ in wanted)
        assert sum(amount for _, amount in wanted) == 50
        # what the stock covers is not bought
        assert seeds_wanted([(HomeSeed.find('普通金麦种子'), 40)], stock, reserve=10) == []
        assert seeds_wanted([(HomeSeed.find('普通金麦种子'), 50)], stock, reserve=10) == [
            (HomeSeed.find('普通金麦种子'), 5)]

    def test_card_distinguishes_1x_and_10x_packs(self, monkeypatch):
        from types import SimpleNamespace
        from module.config.config import Config
        from tasks.home.seed_shop import OCR_SHOP_GRID, HomeSeedShop
        from tests.sim import SimDevice

        packs = seed_packs()
        wheat_10x = packs[WHEAT.seed_item]
        assert wheat_10x.cn == '金麦种子*10'

        shop = HomeSeedShop(Config('template'), device=SimDevice(None))
        shop.device.image = None

        # 1x card '金麦种子' (not ellipsized) MUST NOT match '金麦种子*10'
        fake_1x = [SimpleNamespace(ocr_text='金麦种子', box=(100, 120, 220, 145))]
        monkeypatch.setattr(OCR_SHOP_GRID, 'detect_and_ocr', lambda _img: fake_1x)
        assert shop.seed_shop_card(wheat_10x) is None

        # Exact 10x card '金麦种子*10' matches
        fake_10x = [SimpleNamespace(ocr_text='金麦种子*10', box=(100, 120, 220, 145))]
        monkeypatch.setattr(OCR_SHOP_GRID, 'detect_and_ocr', lambda _img: fake_10x)
        btn = shop.seed_shop_card(wheat_10x)
        assert btn is not None and btn.area == (100, 150, 220, 230)

        # Genuinely ellipsized long title '丰盈玉米种子*1...' still matches '丰盈玉米种子*10'
        corn = HomeSeed.find('普通丰盈玉米种子')
        corn_10x = packs[corn.seed_item]
        fake_trunc = [SimpleNamespace(ocr_text='丰盈玉米种子*1...', box=(100, 120, 240, 145))]
        monkeypatch.setattr(OCR_SHOP_GRID, 'detect_and_ocr', lambda _img: fake_trunc)
        assert shop.seed_shop_card(corn_10x) is not None

    def test_settle_scales_timeout_for_large_pack_count(self, clock):
        from module.config.config import Config
        from tasks.home.seed_shop import PACK_PLUS, HomeSeedShop
        from tests.sim import SimDevice

        packs = seed_packs()
        wheat_10x = packs[WHEAT.seed_item]

        class PackSim(SimDevice):
            def __init__(self, clk):
                self.qty = 1
                super().__init__(clk)

            def render(self):
                return None

            def on_click(self, button):
                if button == PACK_PLUS:
                    self.qty += 1

        dev = PackSim(clock)
        shop = HomeSeedShop(Config('template'), device=dev)
        shop.seed_shop_panel = lambda: ('金麦种子10', dev.qty, dev.qty * 10, 400000)

        res = shop.seed_shop_settle(wheat_10x, 19)
        assert res == ('金麦种子10', 19, 190, 400000)
        # Tapped by what it is off, not one tap and a read for each pack
        assert dev.qty == 19 and clock.now - 1000 < 6

        # The game takes only every second tap: the count is read again and the rest tapped
        dev.qty = 1
        taps = iter(range(99))
        dev.on_click = lambda button: setattr(dev, 'qty', dev.qty + (next(taps) % 2 if button == PACK_PLUS else -1))
        assert shop.seed_shop_settle(wheat_10x, 12) == ('金麦种子10', 12, 120, 400000)

    def buy_all(self, clock, monkeypatch, popup):
        """Buy a pack to its limit with 1m on the bar: afterwards no pack is selected (live 2026-12-23 13:49:14)"""
        from module.config.config import Config
        from tasks.home.seed_shop import OCR_SHOP_BALANCE, SHOP_BUY, HomeSeedShop, SeedShopRecord
        from tests.sim import SimDevice

        goods = seed_packs()[WHEAT.seed_item]
        cost = goods.limit * goods.cost[2]
        device = SimDevice(clock)
        device.render = lambda: None
        state = {'bought': False, 'popup': 0}

        def buy(button):
            state.update(bought=True, popup=popup)

        def reward():
            if not state['popup']:
                return False
            state['popup'] -= 1
            return True

        device.on_click = buy
        shop = HomeSeedShop(Config('template'), device=device)
        shop.seed_shop_pack_limit = lambda _: goods.limit
        shop.seed_shop_settle = lambda *_: (goods.cn, goods.limit, cost, 2)
        shop.seed_shop_daily_limit = lambda _: None if state['bought'] else goods.limit
        shop.seed_shop_day = lambda: '2026-12-23'
        shop.seed_shop_cap = lambda level=None: 10000
        shop.handle_reward = reward
        shop.appear = lambda button, interval=0: button != SHOP_BUY or not state['bought']
        shop.bug_capture = lambda name: None
        saved = []

        def save(record, **changes):
            saved.append(changes)
            return True

        shop.seed_shop_save = save
        monkeypatch.setattr(shop.config.servertime.__class__, 'get_next_update',
                            lambda server, update: server.now() + timedelta(hours=5))
        monkeypatch.setattr(OCR_SHOP_BALANCE, 'ocr_single_line', lambda _: (1900000, False))
        start = clock.now
        result = shop.seed_shop_buy(goods, goods.limit, 0, 10000, SeedShopRecord(day='2026-12-23', spent=0))
        return goods, cost, result, saved, clock.now - start

    def test_bought_to_the_limit(self, clock, monkeypatch):
        goods, cost, result, saved, seconds = self.buy_all(clock, monkeypatch, popup=1)
        assert result == (goods.limit, cost)
        assert saved[-1] == {'spent': cost, 'pending': None, 'exhausted': [goods.id]}
        assert seconds < 5

    def test_no_receipt(self, clock, monkeypatch):
        # no popup, no limit, no exact balance: the purchase stays pending
        _, _, result, saved, _ = self.buy_all(clock, monkeypatch, popup=0)
        assert result is None
        assert saved[-1]['pending'] is not None
