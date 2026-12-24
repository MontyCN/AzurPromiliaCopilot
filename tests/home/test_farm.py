from alasio.testing.screenshot import image

from tasks.home.farm import plan_seeds
from tasks.home.home import Home
from tasks.home.keywords import HomeSeed

WHEAT = HomeSeed.find('普通金麦种子')
CORN = HomeSeed.find('普通丰盈玉米种子')
RADISH = HomeSeed.find('普通脆心红萝种子')
POTATO = HomeSeed.find('普通新月薯种子')
PEPPER = HomeSeed.find('普通狼椒种子')
HEMP = HomeSeed.find('月麻种子')
STOCK = {WHEAT: 95, CORN: 100, RADISH: 100, POTATO: 100, PEPPER: 100}


def names(plan):
    return [(seed.cn, amount) for seed, amount in plan]


class TestPlan:
    def test_fill_slow_first(self):
        # 60 plots for 4 hours: 狼椒 (1.5 h) and 新月薯 (1 h) first, a seed keeps a plot busy longest
        plan = plan_seeds(STOCK, [], plots=60, hours=4, demand={}, reserve=10, free_slots=12)
        assert names(plan) == [('普通狼椒种子', 90), ('普通新月薯种子', 90), ('普通脆心红萝种子', 20)]

    def test_queue_counts(self):
        # the queue already covers 50 狼椒 = 75 plot-hours
        plan = plan_seeds(STOCK, [(PEPPER, 50)], plots=60, hours=4, demand={}, reserve=10, free_slots=12)
        assert names(plan) == [('普通狼椒种子', 90), ('普通新月薯种子', 30)]

    def test_demand_first(self):
        # an order needs 48 月麻: 12 seeds of 4 crops, ahead of the fillers, even with the plots covered
        stock = {**STOCK, HEMP: 30}
        plan = plan_seeds(stock, [(PEPPER, 200)], plots=60, hours=4, demand={HEMP.harvest[0]: 48}, reserve=10,
                          free_slots=12)
        assert names(plan) == [('月麻种子', 12)]

    def test_reserve_and_slots(self):
        plan = plan_seeds({WHEAT: 12, PEPPER: 100}, [], plots=60, hours=4, demand={}, reserve=10, free_slots=1)
        assert names(plan) == [('普通狼椒种子', 90)]
        assert plan_seeds(STOCK, [], plots=60, hours=4, demand={}, reserve=10, free_slots=12, filler='none') == []

    def test_fast(self):
        plan = plan_seeds(STOCK, [], plots=10, hours=1, demand={}, reserve=10, free_slots=12, filler='fast')
        assert names(plan) == [('普通金麦种子', 40)]

    def test_economy_filler_order(self):
        # Economy filler: wheat (highest star first) -> textiles (云棉 > 月麻) -> fast-turning crops
        wheat_5 = HomeSeed.find('臻品金麦种子')
        cotton = HomeSeed.find('云棉种子')
        stock = {
            WHEAT: 30,     # 20 spare (5 plot-h)
            wheat_5: 20,   # 10 spare (2.5 plot-h)
            cotton: 30,    # 20 spare (10 plot-h)
            HEMP: 30,      # 20 spare (10 plot-h)
            CORN: 30,      # 20 spare (10 plot-h)
            PEPPER: 50,    # 40 spare (60 plot-h)
        }
        plan = plan_seeds(stock, [], plots=10, hours=4, demand={}, reserve=10, free_slots=12, filler='economy')
        # Budget = 40 plot-h: 5★ wheat (2.5) + 1★ wheat (5) + 云棉 (10) + 月麻 (10) + 玉米 (10) + 2 狼椒 (3)
        assert names(plan) == [
            ('臻品金麦种子', 10), ('普通金麦种子', 20), ('云棉种子', 20),
            ('月麻种子', 20), ('普通丰盈玉米种子', 20), ('普通狼椒种子', 2),
        ]

    def test_multistar_crop_family_demand_matching(self):
        # Demand for 1★ 金麦 (400101) is satisfied by 5★/3★/1★ wheat seeds (highest star first)
        wheat_3 = HomeSeed.find('卓越金麦种子')
        wheat_5 = HomeSeed.find('臻品金麦种子')
        stock = {WHEAT: 30, wheat_3: 15, wheat_5: 13}  # spare: 20, 5, 3
        plan = plan_seeds(stock, [], plots=10, hours=1, demand={400101: 40}, reserve=10, free_slots=12, filler='none')
        # Need 10 seeds (40 wheat): 3 of 5★ (12) + 5 of 3★ (20) + 2 of 1★ (8)
        assert names(plan) == [('臻品金麦种子', 3), ('卓越金麦种子', 5), ('普通金麦种子', 2)]
        # A higher-star wheat seed already queued also reduces 1★ demand
        plan2 = plan_seeds(stock, [(wheat_5, 6)], plots=10, hours=1, demand={400101: 40}, reserve=10,
                           free_slots=12, filler='none')
        # 6 queued = 24 wheat, remaining 16 wheat -> 3 of 5★ (12) + 1 of 3★ (4)
        assert names(plan2) == [('臻品金麦种子', 3), ('卓越金麦种子', 1)]


class TestWarehouse:
    @image('home/seed_queue_empty.webp')
    def test_empty(self, main: Home):
        assert main.seed_queue() == ([], 12)
        # the two single seeds of a higher star have no icon in the data yet
        assert main.seed_stocks() == STOCK

    @image('home/seed_queue_three.webp')
    def test_three(self, main: Home):
        # a 卓越 wheat seed of a harvest went in by itself; the queue shows no stars
        assert main.seed_queue() == ([(WHEAT, 24), (WHEAT, 1), (PEPPER, 50)], 9)

    @image('home/seed_card_typed.webp')
    def test_card(self, main: Home):
        from module.ocr.ocr import Digit
        from tasks.home.farm import SEED_CARD_QUANTITY
        assert main.get_seed_card() == WHEAT
        assert Digit(main.seed_card_area(SEED_CARD_QUANTITY), name='Q').ocr_single_line(main.device.image) == 40


class TestFeedTarget:
    def test_targets(self):
        from module.config.config import Config
        from tasks.home.feed import KIBO_SATIETY_PER_HOUR, PRODUCTION_SATIETY_BUFFER
        from tasks.home.keywords import HomeCooking
        from tasks.home.home import Home as H
        home = H.__new__(H)
        home.config = Config('template', task='Home')
        assert KIBO_SATIETY_PER_HOUR == 6.25
        assert PRODUCTION_SATIETY_BUFFER == 600
        # Default HomeFeed.Foods covers all 5 stars of 小份波波饼 (1★ -> 5★)
        assert home.config.HomeFeed.Foods == (
            'HomeFood_9002901', 'HomeFood_9002902', 'HomeFood_9002903', 'HomeFood_9002904', 'HomeFood_9002905',
        )
        assert [f.id for f in home.feed_allowed_foods()] == [9002901, 9002902, 9002903, 9002904, 9002905]
        # Default HomeFarm.Filler is economy
        assert home.config.HomeFarm.Filler == 'economy'
        home.hub_chips = {'workers': 7, 'plots': 36, 'pasture': 12}
        home.config.HomeLevel.Value = 35
        # level 35 has 29 worker places, 22 at work: int(22 x 6.25 x 4 x 1.5) + 600 = 825 + 600 = 1425
        assert home.feed_target() == 1425
        home.config.Home.RunInterval = 12
        # int(22 x 6.25 x 12 x 1.5) + 600 = 2475 + 600 = 3075
        assert home.feed_target() == 3075
        # two runs of feeding in 普通小份波波饼 of 50 (25 before the 12-17 update), the HomeCook task reads the interval
        # of the Home task
        from tasks.home.home import HomeCookTask
        cook = HomeCookTask.__new__(HomeCookTask)
        cook.config = home.config
        cook.hub_chips = home.hub_chips
        assert cook.cook_target(HomeCooking.find(1051)) == 123
        # 0 workers (level unknown): stays at the floor 1000 without adding production buffer
        home.config.HomeLevel.Value = 0
        assert home.feed_target() == 1000


class TestCookWheatNeedAndPlayerLevel:
    def test_cook_records_wheat_shortage_for_farm(self, tmp_path, monkeypatch):
        from types import SimpleNamespace
        from alasio.ext.path import PathStr
        from tasks.home import needs as home_needs
        from tasks.home.cook import HomeCook, WHEAT_KEY, cook_wheat_shortage
        from tasks.home.farm import farm_demand

        monkeypatch.setattr('module.config.config_file.env.PROJECT_ROOT', PathStr(str(tmp_path)))
        (tmp_path / 'config').mkdir()
        cfg = SimpleNamespace(
            is_template_config=False,
            config_name='cook_wheat',
            HomeCook=SimpleNamespace(Recipe='HomeCooking_1051', TargetStock=20, MaterialReserve=0),
            HomeWheat=SimpleNamespace(set=lambda v: None),
        )
        # Floor is max(400, 2 * target * 4)
        assert cook_wheat_shortage(100, target=30, wheat_per=4, cooked=0) == 300
        assert cook_wheat_shortage(500, target=100, wheat_per=4, cooked=20) == 380
        assert cook_wheat_shortage(900, target=100, wheat_per=4, cooked=0) == 0

        cook = HomeCook.__new__(HomeCook)
        cook.config = cfg
        cook.ui_ensure = lambda page: None
        cook.panel_collect = lambda: 0
        cook.panel_select = lambda name, tab=None, tabs=0: True
        cook.panel_card = lambda needs: (100, [(120, 4)])  # stock >= target=80, but wheat=120 < 640
        cook.panel_idle_rows = lambda: 4
        cook.cook_target = lambda recipe: 80
        assert cook.cook() == 0
        assert home_needs.needs_load(cfg) == {WHEAT_KEY: 520}
        assert farm_demand(cfg) == {400101: 520}

        # Once wheat is abundant, cook clears the 'cook' shortage
        cook.panel_card = lambda needs: (100, [(800, 4)])
        assert cook.cook() == 0
        assert farm_demand(cfg) == {}

    def test_cook_splits_batches_at_pot_limit_100(self, tmp_path, monkeypatch):
        from types import SimpleNamespace
        from alasio.ext.path import PathStr
        from tasks.home.cook import COOK_BATCH_MAX, HomeCook

        monkeypatch.setattr('module.config.config_file.env.PROJECT_ROOT', PathStr(str(tmp_path)))
        (tmp_path / 'config').mkdir()
        cfg = SimpleNamespace(
            is_template_config=False,
            config_name='cook_batch',
            HomeCook=SimpleNamespace(Recipe='HomeCooking_1051', TargetStock=20, MaterialReserve=0),
            HomeWheat=SimpleNamespace(set=lambda v: None),
        )
        batches = []
        cook = HomeCook.__new__(HomeCook)
        cook.config = cfg
        cook.ui_ensure = lambda page: None
        cook.panel_collect = lambda: 0
        cook.panel_select = lambda name, tab=None, tabs=0: True
        cook.panel_card = lambda needs: (0, [(1320, 4)])
        cook.panel_idle_rows = lambda: 4
        cook.cook_target = lambda recipe: 144
        cook.panel_set_quantity = lambda qty: (batches.append(qty), qty <= COOK_BATCH_MAX)[1]
        cook.panel_start = lambda: True

        # 144 cookies must split across 2 idle rows: 100 then 44 (pot clamps input >100 to 100)
        assert cook.cook() == 144
        assert batches == [100, 44]

        # With only 1 idle row, queues a single capped batch of 100 and stops cleanly
        batches.clear()
        cook.panel_idle_rows = lambda: 1
        assert cook.cook() == 100
        assert batches == [100]

    def test_farm_buy_seeds_filters_by_player_level(self, tmp_path, monkeypatch):
        from types import SimpleNamespace
        from alasio.ext.path import PathStr
        from tasks.home.base import known_player_level
        from tasks.home.farm import HomeFarm
        from tasks.home.keywords import HomeSeed
        from tasks.planner.model import Plan, plan_save

        monkeypatch.setattr('module.config.config_file.env.PROJECT_ROOT', PathStr(str(tmp_path)))
        (tmp_path / 'config').mkdir()
        cfg = SimpleNamespace(
            is_template_config=False,
            config_name='farm_lv',
            HomeFarm=SimpleNamespace(Filler='slow', SeedReserve=10, CoinReserve=20000, DailySpend=2000,
                                     BuyDailyPacks=False),
            HomeSeedSpend=SimpleNamespace(Value=0, update=lambda: None, set=lambda v: None),
            HomeCoin=SimpleNamespace(Value=100000),
        )
        assert known_player_level(cfg) == 999
        plan_save(cfg, Plan(player_level=18))
        assert known_player_level(cfg) == 18
        # Grow read the menu since, the Planner has not run again
        from tasks.base.account import player_level_save
        player_level_save(cfg, 0)
        assert known_player_level(cfg) == 18
        player_level_save(cfg, 19)
        assert known_player_level(cfg) == 19
        player_level_save(cfg, 18)

        bought_goods = []
        farm = HomeFarm.__new__(HomeFarm)
        farm.config = cfg
        farm.seed_shop_trip = lambda purchases, reserve: (bought_goods.extend(purchases), 100)[1]
        # At player level 18, slow filler must NOT plan locked 水灵瓜 (Lv20) or 金沙南瓜 (Lv25)
        farm.farm_buy_seeds(stock={HomeSeed.find('普通金麦种子'): 10}, queued=[], plots=50, hours=4, demand={}, free=12)
        assert bought_goods
        assert all(goods.player_level <= 18 for goods, _ in bought_goods)
        assert all(goods.cn not in ('水灵瓜种子*10', '金沙南瓜种子*10') for goods, _ in bought_goods)

        # failed a moment ago with the daily packs: not tried again in the same run, a run later it is
        from tasks.home.seed_shop import SeedShopRecord
        failed = bought_goods[0][0]
        farm.seed_shop_cap = lambda level=None: 10000
        farm.seed_shop_trip = lambda purchases, *_, **__: (bought_goods.extend(purchases), 100)[1]
        for daily, tries, out in ((True, 1, True), (False, 1, False), (False, 2, True)):
            cfg.HomeFarm.BuyDailyPacks = daily
            bought_goods.clear()
            farm.farm_buy_seeds(stock={HomeSeed.find('普通金麦种子'): 10}, queued=[], plots=50, hours=4, demand={},
                                free=12, record=SeedShopRecord('2026-12-24', 0, failed=[failed.id] * tries))
            assert bought_goods and (failed not in [goods for goods, _ in bought_goods]) == out


class TestQueuedDemand:
    def test_queue_covers_the_order(self):
        # 50 月麻 seeds queued already make 200 月麻, more than the 100 the orders miss: none planned, none bought
        stock = {**STOCK, HEMP: 40}
        plan = plan_seeds(stock, [(HEMP, 50)], plots=60, hours=4, demand={HEMP.harvest[0]: 100}, reserve=10,
                          free_slots=12, filler='none')
        assert plan == []
        # 10 queued make 40 of the 100: 15 seeds more
        plan = plan_seeds(stock, [(HEMP, 10)], plots=60, hours=4, demand={HEMP.harvest[0]: 100}, reserve=10,
                          free_slots=12, filler='none')
        assert names(plan) == [('月麻种子', 15)]


class TestDailyPacks:
    def test_cost(self):
        from tasks.home.seed_shop import daily_pack_cost
        # every daily pack to its limit, all unlocked (栗栗花小铺, data 12-17)
        assert daily_pack_cost() == 8300
        # 金麦 and 新月薯 only at player level 5
        assert daily_pack_cost(5) == 25 * 10 + 15 * 40

    def test_cap(self):
        from types import SimpleNamespace
        from tasks.home.seed_shop import HomeSeedShop
        shop = HomeSeedShop.__new__(HomeSeedShop)
        shop.config = SimpleNamespace(HomeFarm=SimpleNamespace(DailySpend=2000, BuyDailyPacks=False))
        assert shop.seed_shop_cap(60) == 2000
        shop.config.HomeFarm.BuyDailyPacks = True
        assert shop.seed_shop_cap(60) == 8300
        shop.config.HomeFarm.DailySpend = 20000
        assert shop.seed_shop_cap(60) == 20000
