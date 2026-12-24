import itertools
from datetime import timedelta
from types import SimpleNamespace

from module.config.config import Config
from tasks.home.keywords import HomeSeed
from tasks.home.seed_shop import plan_seed_purchase, seed_packs, shop_seed
from tests.sim import SimDevice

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
        from tasks.home.seed_shop import OCR_SHOP_GRID, HomeSeedShop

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
        from tasks.home.seed_shop import PACK_PLUS, HomeSeedShop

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

    def settle(self, clock, monkeypatch, reads, card=True, price=None, cost=0.2):
        """One pack of 金麦, the panel reads `reads` one after the other, then the last of them"""
        from tasks.home import seed_shop as module
        goods = seed_packs()[WHEAT.seed_item]
        device = SimDevice(clock)
        device.screenshot_cost = cost
        shop = module.HomeSeedShop(Config('template'), device=device)
        name = module.normalize(goods.cn)
        reads = [(name if right else '', 1, number, 2) for right, number in reads]
        shop.seed_shop_panel = lambda: reads.pop(0) if len(reads) > 1 else reads[0]
        shop.seed_shop_card = lambda _: None
        shop.seed_shop_find = lambda _: None
        shop.bug_capture = lambda name: None
        shop.seed_card = module.card_button(goods, (144, 190)) if card else None
        monkeypatch.setattr(module.PriceBarOcr, 'ocr_single_line', lambda *_: price or goods.cost[2])
        start = clock.now
        return shop.seed_shop_settle(goods, 1), clock.now - start

    def test_cost_counts(self, clock, monkeypatch):
        # a fast host: the cost still counts, four looks and a higher number twice are no verdict before 2 s
        price = seed_packs()[WHEAT.seed_item].cost[2]
        counting = [(True, price * 9)] * 4 + [(True, price * 5)] * 2
        read, _ = self.settle(clock, monkeypatch, [*counting, (True, price)])
        assert read[2] == price
        # the final cost is not readable: what was read while it counted is no verdict, the card decides
        read, _ = self.settle(clock, monkeypatch, [*counting, *[(True, n % 3) for n in range(99)]])
        assert read[2] == price
        # still higher after that: not bought
        read, seconds = self.settle(clock, monkeypatch, [(True, price * 9)])
        assert read is None and 2 < seconds < 4

    def test_time_up_before_enough_looks(self, clock, monkeypatch):
        # a slow host, the pack shows at the last looks only: its card decides
        price = seed_packs()[WHEAT.seed_item].cost[2]
        late = [(False, number) for number in range(13)]
        read, _ = self.settle(clock, monkeypatch, [*late, (True, 0), (True, 1)], cost=1.5)
        assert read[1:3] == (1, price)
        read, _ = self.settle(clock, monkeypatch, [*late, (True, 0), (True, 1)], cost=1.5, price=price + 1)
        assert read is None
        read, _ = self.settle(clock, monkeypatch, [*late, (True, price * 9), (True, 1)], cost=1.5)
        assert read is None

    def test_no_card(self, clock, monkeypatch):
        assert self.settle(clock, monkeypatch, [(True, 0)], card=False)[0] is None

    def buy_all(self, clock, monkeypatch, popup):
        """Buy a pack to its limit with 1m on the bar: afterwards no pack is selected (live 2026-12-23 13:49:14)"""
        from tasks.home.seed_shop import OCR_SHOP_BALANCE, SHOP_BUY, HomeSeedShop, SeedShopRecord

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
        shop.seed_shop_count = lambda *_: None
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


class ShopSim(SimDevice):
    """
    栗栗花小铺 as seen on 2026-12-23: three cards a row, a pack bought to its limit goes to the end of the grid. The OCR
    of the shop reads from here.
    """
    COLUMNS = (144, 294, 443)

    def __init__(self, clock, cards, bought=None, max_works=True, price=None, moves=(), cost_reads=None,
                 card_price=True, lost=None, button=True):
        # (name, goods or None)
        self.cards = list(cards)
        self.left = {goods.id: goods.limit for _, goods in cards if goods is not None}
        self.left.update(bought or {})
        self.max_works = max_works
        self.price = price or {}
        # after which purchase a card is not where it should be
        self.moves = moves
        # what the cost line reads one after the other instead of the cost, and if the price of a card is readable
        self.cost_reads = itertools.cycle(cost_reads) if cost_reads else None
        self.card_price = card_price
        # the pack whose card goes to the end of the grid and is not selected any more once its count is set
        self.lost = lost
        self.button = button
        self.offset = 0
        self.selected = None
        self.count = 1
        self.popup = False
        self.grid_reads = 0
        self.purchases = []
        super().__init__(clock)

    def render(self):
        return None

    def spot(self, index):
        return self.COLUMNS[index % 3], 190 + index // 3 * 186 - self.offset

    def grid(self):
        self.grid_reads += 1
        self.clock.tick(5)
        out = []
        for index, (name, goods) in enumerate(self.cards):
            x, y = self.spot(index)
            if 180 <= y <= 588:
                out.append(SimpleNamespace(ocr_text=name, box=(x - 45, y, x + 45, y + 21)))
                if goods is not None and not self.left[goods.id] and y <= 480:
                    out.append(SimpleNamespace(ocr_text='售罄', box=(x - 25, y + 50, x + 25, y + 70)))
        return out

    def drag_grid(self, forward=True):
        end = max((len(self.cards) - 1) // 3 * 186 - 250, 0)
        offset = min(self.offset + 280, end) if forward else max(self.offset - 280, 0)
        moved, self.offset = offset != self.offset, offset
        self.clock.tick(2)
        return moved

    def on_click(self, button):
        name = button.name
        goods = self.selected
        if self.popup:
            return
        if name.startswith('PACK_2'):
            x, y = (button.area[0] + button.area[2]) / 2, (button.area[1] + button.area[3]) / 2
            for index, (_, card) in enumerate(self.cards):
                cx, cy = self.spot(index)
                if abs(cx - x) < 60 and cy < y < cy + 160:
                    self.selected, self.count = card, 1
        elif name == 'PACK_MAX' and self.max_works:
            self.count = self.left[goods.id]
            if goods.cn == self.lost:
                index = next(i for i, (_, card) in enumerate(self.cards) if card is goods)
                self.cards.append(self.cards.pop(index))
                self.lost = self.selected = None
        elif name == 'PACK_PLUS':
            self.count = min(self.count + 1, self.left[goods.id])
        elif name == 'PACK_MINUS':
            self.count = max(self.count - 1, 1)
        elif name == 'SHOP_BUY':
            self.purchases.append((goods.cn, self.count))
            self.left[goods.id] -= self.count
            self.popup = True
            if not self.left[goods.id]:
                index = next(i for i, (_, card) in enumerate(self.cards) if card is goods)
                self.cards.append(self.cards.pop(index))
                self.selected = None
                # live 12-24: bought further down, the grid is back at its start
                self.offset = 0
            if len(self.purchases) in self.moves:
                self.cards.insert(0, ('因子果树种子', None))

    def reward(self):
        popup, self.popup = self.popup, False
        return popup


# The grid of 2026-12-23 15:50, in its order
GRID = ['因子果树种子', '因子果树种子', '金麦种子*10', '丰盈玉米种子*1...', '脆心红萝种子*1...', '糖心包菜种子*1...',
        '狼椒种子*10', '水灵瓜种子*10', '金沙南瓜种子*1...', '月麻种子*10', '云棉种子*10', '金麦种子',
        '源脉果树种子', '源脉果树种子', '星语果树种子', '星语果树种子', '新月薯种子*10', '红茄种子*10', '派派种子*10']


class TestSeedTrip:
    def trip(self, clock, monkeypatch, bought=None, coins=1900000, pending=None, **kwargs):
        """Packs planned in the order of the crops, not that of the grid"""
        from tasks.home import seed_shop as module
        cards = []
        for name in GRID:
            goods = next((g for g in seed_packs().values() if module.card_named(name, g)), None)
            cards.append((name, goods))
        sold = {goods.id: 0 for name, goods in cards[-3:]}
        device = ShopSim(clock, cards, bought={**sold, **(bought or {})}, **kwargs)

        def panel_name(_):
            return device.selected.cn if device.selected else ''

        def cost(_):
            goods = device.selected
            if goods and device.cost_reads:
                return next(device.cost_reads)
            return device.count * device.price.get(goods.id, goods.cost[2]) if goods else 0

        def limit(_):
            return f'本日限购:{device.left[device.selected.id]}' if device.selected else ''

        monkeypatch.setattr(module.OCR_PACK_NAME, 'ocr_single_line', panel_name)
        monkeypatch.setattr(module.OCR_PACK_QUANTITY, 'ocr_single_line', lambda _: device.count)
        monkeypatch.setattr(module.OCR_PACK_COST, 'ocr_single_line', cost)
        monkeypatch.setattr(module.PriceBarOcr, 'ocr_single_line', lambda self, _: (
            device.selected.cost[2] if device.card_price and device.selected else -1))
        monkeypatch.setattr(module.OCR_SHOP_COINS, 'ocr_single_line', lambda _: 1)
        monkeypatch.setattr(module.OCR_PACK_LIMIT_TEXT, 'ocr_single_line', limit)
        monkeypatch.setattr(module.OCR_SHOP_BALANCE, 'ocr_single_line', lambda _: (coins, False))
        monkeypatch.setattr(module.SHOP_LIST, 'drag', lambda main, forward=True: device.drag_grid(forward))
        shop = module.HomeSeedShop(Config('template'), device=device)
        monkeypatch.setattr(shop.config.servertime.__class__, 'get_next_update',
                            lambda server, update: server.now() + timedelta(hours=5))
        monkeypatch.setattr(module.Ocr, 'detect_and_ocr', lambda self, _: [])
        monkeypatch.setattr(module.OCR_SHOP_GRID, 'detect_and_ocr', lambda _: device.grid())
        record = module.SeedShopRecord(day='2026-12-23', spent=0, pending=pending)
        shop.seed_shop_record = lambda: record
        shop.seed_shop_sync_spend = lambda _: None
        shop.seed_shop_day = lambda: '2026-12-23'
        shop.seed_shop_cap = lambda level=None: 10000
        shop.scene_enter = shop.scene_leave = shop.seed_shop_close = lambda: None
        shop.seed_shop_open = lambda: True
        shop.config.HomeFarm.CoinReserve = 0
        shop.handle_reward = device.reward
        shop.appear = lambda button, interval=0: not device.popup and (device.button or button != module.SHOP_BUY)
        shop.bug_capture = lambda name: None

        def save(record, **changes):
            for name, value in changes.items():
                setattr(record, name, value)
            return True

        shop.seed_shop_save = save
        purchases = [(goods, goods.limit) for goods in reversed(list(seed_packs().values()))]
        spent, complete = shop.seed_shop_locked_trip(purchases, 0, 10000, None)
        device.record = record
        return device, spent, complete

    def expected(self, *without):
        return {(goods.cn, goods.limit) for goods in seed_packs().values()
                if goods.cn not in without + ('新月薯种子*10', '红茄种子*10', '派派种子*10')}

    def test_whole_shop(self, clock, monkeypatch):
        # 9 kinds in one trip: the grid was read 19 times, now once a view
        device, spent, complete = self.trip(clock, monkeypatch)
        assert set(device.purchases) == self.expected() and len(device.purchases) == 9
        assert complete and spent == sum(g.cost[2] * g.limit for g in seed_packs().values()
                                         if (g.cn, g.limit) in self.expected())
        assert device.grid_reads <= 6

    def test_max_without_effect(self, clock, monkeypatch):
        device, _, complete = self.trip(clock, monkeypatch, max_works=False)
        assert set(device.purchases) == self.expected() and complete

    def test_card_elsewhere(self, clock, monkeypatch):
        # a card that is not where it should be is looked for, never another pack bought
        device, _, complete = self.trip(clock, monkeypatch, moves=(2, 5))
        assert set(device.purchases) == self.expected() and complete

    def test_other_price(self, clock, monkeypatch):
        # the price of the open pack is not that of the game data: not bought, the others are
        corn = next(g for g in seed_packs().values() if g.cn == '丰盈玉米种子*10')
        device, _, complete = self.trip(clock, monkeypatch, price={corn.id: corn.cost[2] + 1})
        assert set(device.purchases) == self.expected(corn.cn)
        assert not complete

    def test_cost_not_readable(self, clock, monkeypatch):
        # live 12-24: 300, 600, 500 and 0 for 14 s, good seeds were given up. The price of one on the card is enough
        start = clock.now
        device, spent, complete = self.trip(clock, monkeypatch, cost_reads=[3, 6, 5, 0])
        assert set(device.purchases) == self.expected() and complete
        assert spent == sum(g.cost[2] * g.limit for g in seed_packs().values()
                            if (g.cn, g.limit) in self.expected())
        assert clock.now - start < 120

    def test_cost_always_low(self, clock, monkeypatch):
        device, _, complete = self.trip(clock, monkeypatch, cost_reads=[3])
        assert set(device.purchases) == self.expected() and complete

    def test_cost_higher(self, clock, monkeypatch):
        # a cost that keeps reading higher is taken as it is, whatever the card shows
        device, spent, complete = self.trip(clock, monkeypatch, cost_reads=[99999, 99999, 3])
        assert not device.purchases and not spent and not complete

    def test_no_proof(self, clock, monkeypatch):
        device, spent, complete = self.trip(clock, monkeypatch, cost_reads=[3, 6, 5, 0], card_price=False)
        assert not device.purchases and not spent and not complete

    def test_failed_visits(self, clock, monkeypatch):
        # what could not be read is counted for the day, what the coins did not pay for is not
        device, _, _ = self.trip(clock, monkeypatch, cost_reads=[3, 6, 5, 0], card_price=False)
        failed = device.record.failed
        assert len(failed) == 9 and not device.record.given_up
        device.record.failed = failed * 2
        assert device.record.given_up == set(failed)
        device, _, complete = self.trip(clock, monkeypatch, coins=100)
        assert not complete and not device.record.failed

    def test_no_button(self, clock, monkeypatch):
        # the button to buy never shows: a failed visit too
        device, spent, _ = self.trip(clock, monkeypatch, button=False)
        assert not spent and len(device.record.failed) == len(set(device.record.failed)) == 9

    def test_no_third_trip(self, monkeypatch):
        # packs that failed in two visits are no reason to walk there again that day
        from tasks.home import farm
        from tasks.home.home import Home
        from tasks.home.seed_shop import SeedShopRecord
        packs = list(seed_packs().values())
        record = SeedShopRecord(day='2026-12-24', spent=0, failed=[packs[0].id, packs[1].id] * 2)
        home = Home(Config('template'), device=SimDevice(None))
        home.config.HomeFarm.BuySeeds = True
        home.config.HomeFarm.CoinReserve = 0
        home.config.HomeCoin.Value = 100000
        home.seed_shop_snapshot = lambda: record
        home.seed_shop_cap = lambda level=None: 10000
        trips, warnings = [], []
        home.seed_shop_trip = lambda purchases, *args, **kwargs: (trips.append(purchases), (0, False))[1]
        monkeypatch.setattr(farm.logger, 'warning', warnings.append)
        home.farm_restock_daily(999)
        assert {g.id for g, _ in trips.pop()} == {g.id for g in packs[2:]} and not warnings
        record.exhausted = [g.id for g in packs[2:]]
        home.farm_restock_daily(999)
        home.farm_restock_daily(999)
        assert not trips and home.config.HomeFarm.SeedShopDay == record.day
        assert len(warnings) == 1 and packs[0].cn in warnings[0]

    def test_grid_left_further_down(self, clock, monkeypatch):
        # the pack had to be looked for down to the end of the grid and was not bought: those above it still are
        wheat = next(g for g in seed_packs().values() if g.cn == '金麦种子*10')
        device, _, _ = self.trip(clock, monkeypatch, lost=wheat.cn, price={wheat.id: wheat.cost[2] + 1})
        assert set(device.purchases) == self.expected(wheat.cn)

    def test_few_coins(self, clock, monkeypatch):
        # not enough for all of them: the order of the plan counts, not that of the grid
        first = next(g for g in reversed(list(seed_packs().values())) if (g.cn, g.limit) in self.expected())
        device, _, complete = self.trip(clock, monkeypatch, coins=first.cost[2] * first.limit)
        assert device.purchases[0] == (first.cn, first.limit)
        assert not complete

    def test_after_a_pending_purchase(self, clock, monkeypatch):
        # its receipt is looked for at the end of the grid, the rest is bought from the start on
        from tasks.home.seed_shop import SeedPurchase
        potato = next(g for g in seed_packs().values() if g.cn == '新月薯种子*10')
        cost = potato.limit * potato.cost[2]
        pending = SeedPurchase(potato.id, potato.limit, potato.limit, cost, 0., day='2026-12-23')
        device, _, complete = self.trip(clock, monkeypatch, pending=pending)
        assert set(device.purchases) == self.expected() and complete
