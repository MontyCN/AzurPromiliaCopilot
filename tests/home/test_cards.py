from types import SimpleNamespace
from unittest.mock import MagicMock

from tasks.home import needs as home_needs
from tasks.home.cards import (
    CARD_BENCH_ID, card_production_plan, compute_gather_short, needs_card_crafting,
    pick_tier_recipe, recipe_required_player_level, tier_recipes,
)
from tasks.home.construct import CONSTRUCT_ORDER, building_recipe
from tasks.home.home import HomeHatchTask
from tasks.home.keywords import HomeBuilding, HomeProduct
from tasks.home.place import building_size
from tasks.home.produce import (
    HomeProduce, item_recipe, merge_building_entries, p2_material_reserves, plan_priority_needs,
)
from tasks.kibo.kibo import KiboCatch
from tasks.kibo.stock import CardStockRecord

CLOTH_MOON = ('common_item', 313013)   # 月麻布
BRONZE = ('common_item', 353016)       # 青铜锭
CLOUD_CLOTH = ('common_item', 313011)  # 云棉布
MIRROR_INGOT = ('common_item', 353002) # 镜铁锭
SPARK = ('common_item', 312001)        # 细碎的星结之辉
TIN_ORE = ('common_item', 303001)      # 闪锡矿
MIRROR_ORE = ('common_item', 303004)   # 镜铁矿
CHARCOAL = ('common_item', 350006)     # 木炭
STONE = ('common_item', 301000)        # 尘石
WIND_ORE = ('common_item', 303000)     # 风铜矿
EARTH_PARTICLE = ('currency', 700)     # 地元素微粒


def test_construct_includes_card_bench():
    assert CARD_BENCH_ID in CONSTRUCT_ORDER
    bench = HomeBuilding.find(CARD_BENCH_ID)
    assert bench.cn == '共鸣石台'
    assert building_size(CARD_BENCH_ID) == (3, 4)
    recipe = building_recipe(bench)
    assert recipe is not None and recipe.materials


def test_tier_recipes_and_unlock_levels():
    assert [r.id for r in tier_recipes('basic')] == [501001, 501002, 501003]
    assert [r.id for r in tier_recipes('blue')] == [501004, 501005]
    assert [r.id for r in tier_recipes('boss')] == [501006, 501007, 501008, 501009]

    assert recipe_required_player_level(HomeProduct.find(501001)) == 1
    assert recipe_required_player_level(HomeProduct.find(501003)) == 15
    assert recipe_required_player_level(HomeProduct.find(501004)) == 20
    assert recipe_required_player_level(HomeProduct.find(501005)) == 25
    assert recipe_required_player_level(HomeProduct.find(501009)) == 60

    # Auto picks optimal value recipe per tier:
    # - basic: ore-free 奇特 (501002) -> 普通 (501001) -> 精美 (501003)
    # - blue: material-efficient 珍贵 (501004) -> 出众 (501005)
    # - boss: highest unlocked (501009 -> ... -> 501006)
    assert pick_tier_recipe('basic', 'auto').id == 501002
    assert pick_tier_recipe('basic', 'auto', locked={501002}).id == 501001
    assert pick_tier_recipe('basic', 'auto', locked={501002, 501001}).id == 501003
    assert pick_tier_recipe('blue', 'auto').id == 501004
    assert pick_tier_recipe('blue', 'auto', locked={501004}).id == 501005
    assert pick_tier_recipe('blue', 'auto', player_level=22).id == 501004
    assert pick_tier_recipe('boss', 'auto').id == 501009
    assert pick_tier_recipe('boss', 'auto', player_level=22) is None
    # Explicit user card selections are always 100% respected
    assert pick_tier_recipe('basic', 'HomeProduct_501003').id == 501003
    assert pick_tier_recipe('blue', 'HomeProduct_501005').id == 501005
    assert pick_tier_recipe('basic', 'HomeProduct_501002').id == 501002
    assert pick_tier_recipe('basic', 'none') is None


def _dummy_produce(materials_by_recipe, stock_by_recipe=None):
    """Build an offline HomeProduce stub whose panel reads return configured stocks/materials."""
    stock_by_recipe = stock_by_recipe or {}
    started = []

    p = HomeProduce.__new__(HomeProduce)
    p.config = SimpleNamespace(is_template_config=True, cross_get=lambda *args, default=None: default)
    p.device = SimpleNamespace(screenshot=lambda: None)
    p.produce_made = 0
    p.produce_select = lambda building, recipe: True
    p.panel_idle_rows = lambda: 4
    p.panel_set_quantity = lambda qty: True

    def panel_card(needs, quantity=True):
        return panel_card._cur

    p._cur_recipe = None

    def select(building, recipe):
        p._cur_recipe = recipe
        if recipe.id not in materials_by_recipe:
            return False
        panel_card._cur = (stock_by_recipe.get(recipe.id, 0), list(materials_by_recipe[recipe.id]))
        return True

    def start():
        started.append(p._cur_recipe.id)
        return True

    p.produce_select = select
    p.panel_card = panel_card
    p.panel_start = start
    p.panel_is_locked = lambda: False
    p.panel_visible_recipes = lambda names, **kwargs: set(names)
    return p, started


def test_reserve_protects_intermediate_cloth_and_bronze():
    # 501004 珍贵的星结卡: materials in order choices=[], fixed=[SPARK x5, CLOTH_MOON x2, BRONZE x2]
    # Suppose HomeForge + HomeOrder reserve 20 月麻布 and 12 青铜锭.
    # Exact reserve stock (20, 12) -> 0 cards made, intermediates completely untouched!
    p, started = _dummy_produce(
        {501004: [(500, 5), (20, 2), (12, 2)]},
        stock_by_recipe={501004: 0},
    )
    reserves = {CLOTH_MOON: 20, BRONZE: 12}
    made, stock, _ = p.produce_recipe(
        HomeBuilding.find(CARD_BENCH_ID), HomeProduct.find(501004), want=10,
        reserve=100, reserves=reserves,
    )
    assert (made, stock, started) == (0, 0, [])

    # With 26 月麻布 and 18 青铜锭 -> crafts at most 3 cards, leaving 20 月麻布 & 12 青铜锭 intact!
    p2, _ = _dummy_produce({501004: [(500, 5), (26, 2), (18, 2)]})
    made2, _, _ = p2.produce_recipe(
        HomeBuilding.find(CARD_BENCH_ID), HomeProduct.find(501004), want=10,
        reserve=100, reserves=reserves,
    )
    assert made2 == 3

    # Test `queued` tracking in same building visit (Priority 1 queues 5, Priority 2 needs 10 total -> starts 5 more)
    cloth_recipe = item_recipe(CLOTH_MOON)
    p3, _ = _dummy_produce({cloth_recipe.id: [(500, 2), (500, 1), (500, 3)]}, stock_by_recipe={cloth_recipe.id: 15})
    spinner = HomeBuilding.find(2008)
    m1, _, _ = p3.produce_recipe(spinner, cloth_recipe, want=20, reserve=100, queued=0)
    assert m1 == 5
    # Second entry in same visit sees stock still 15 + queued=5 -> wants 25 total -> makes only 5 more!
    m2, _, _ = p3.produce_recipe(spinner, cloth_recipe, want=25, reserve=100, queued=m1)
    assert m2 == 5


def test_priority_needs_and_dynamic_reserves():
    # HomeForge wants 20 月麻布, bag owns 15 -> make=5, reserve=20 (no order for 月麻布)
    p1 = plan_priority_needs([], make_loaded={CLOTH_MOON: 5, BRONZE: 4}, reserve_loaded={CLOTH_MOON: 20, BRONZE: 12})
    assert p1['want'][CLOTH_MOON] == 20
    assert p1['want'][BRONZE] == 12
    assert p1['unstarted'][BRONZE] == 4

    # While Priority 1's 4 青铜锭 have not started yet, their 8 闪锡矿 & 4 木炭 stay reserved from Priority 2!
    p2_res = p2_material_reserves(p1['direct'], p1['unstarted'])
    assert p2_res[CLOTH_MOON] == 20
    assert p2_res[BRONZE] == 12
    assert p2_res[TIN_ORE] == 8
    assert p2_res[CHARCOAL] == 4

    # Once 青铜锭 succeeds in Priority 1, those 8 闪锡矿 & 4 木炭 are released
    p1['unstarted'][BRONZE] = 0
    p2_res_after = p2_material_reserves(p1['direct'], p1['unstarted'])
    assert TIN_ORE not in p2_res_after and p2_res_after[BRONZE] == 12


def test_upstream_intermediate_expansion_and_auto_pool():
    specs = [('basic', 'auto', 30), ('blue', 'auto', 10), ('boss', 'auto', 2)]
    # Account already owns 73 奇特 (white+green pool >= 30 -> 0 basic needed!), 4 珍贵 (need 6 more blue),
    # 0 boss (need 2 boss), plus 25 月麻布 with 20 reserved for HomeForge (= 5 free 月麻布)
    stock = {
        ('common_item', 1000002): 73,
        ('common_item', 1000003): 4,
        CLOTH_MOON: 25,
        BRONZE: 0,
    }
    plan = card_production_plan(
        specs, stock=stock, reserved={CLOTH_MOON: 20}, locked={501005, 501007, 501008, 501009},
    )
    assert [r.id for r in plan.targets] == [501004, 501006]
    assert plan.targets[HomeProduct.find(501004)] == 6
    assert plan.targets[HomeProduct.find(501006)] == 2

    # 6 珍贵 need 12 月麻布 (- 5 free = 7 net) and 12 青铜锭
    # 2 闪耀 need 4 云棉布 and 4 镜铁锭
    assert plan.make_wants[CLOTH_MOON] == 12
    assert plan.make[CLOTH_MOON] == 7
    assert plan.make[BRONZE] == 12
    assert plan.make[CLOUD_CLOTH] == 4
    assert plan.make[MIRROR_INGOT] == 4
    assert SPARK in plan.make and TIN_ORE in plan.make and MIRROR_ORE in plan.make and CHARCOAL in plan.make

    # Merged per-building order places deeper ingredients before downstream goods on 熔炉 and P1 before P2
    p1 = plan_priority_needs([], make_loaded={BRONZE: 2}, reserve_loaded={BRONZE: 6})
    merged = merge_building_entries(p1, plan)
    furnace_recipes = [entry[0].output[:2] for entry in merged[2004][1]]
    assert furnace_recipes.index(CHARCOAL) < furnace_recipes.index(BRONZE)
    # P1 青铜锭 (want=6) precedes P2 青铜锭 (want=6+12=18)
    bronze_wants = [entry[1] for entry in merged[2004][1] if entry[0].output[:2] == BRONZE]
    assert bronze_wants == [6, 18]


def test_locked_card_fallback_and_persistence(tmp_path):
    record = CardStockRecord.for_config('cards_locked', folder=str(tmp_path))
    p = HomeProduce.__new__(HomeProduce)
    p.config = SimpleNamespace(is_template_config=True, cross_get=lambda *args, default=None: default)
    p.device = SimpleNamespace(screenshot=lambda: None)
    p.produce_made = 0
    p.ui_page_appear = lambda page: True
    p.wait_until_stable = lambda *args, **kwargs: None
    p.panel_collect = lambda: 0
    p.panel_finish_times = lambda: []
    p.panel_idle_rows = lambda: 4
    p.panel_set_quantity = lambda qty: True
    p.ui_goto = lambda page: None
    p.produce_open_tile = lambda building, tile: None
    # Single scan sees 奇特 + 普通 + 珍贵 + 闪耀; 精美/出众/无瑕/鎏光/卓然 are absent from the list
    visible_scans = []

    def panel_visible_recipes(names, tab=None, tabs=0, grid=True):
        visible_scans.append((tab, tabs, grid, list(names)))
        return {'奇特的星结卡', '普通的星结卡', '珍贵的星结卡', '闪耀的星结卡'}

    p.panel_visible_recipes = panel_visible_recipes
    cur_locked = [False]
    p.panel_is_locked = lambda: cur_locked[0]

    # 501006 闪耀 shows 前往查看 (locked=True) with stock=22; 501002 奇特 fails -> falls back to 501001 普通;
    # 501004 珍贵 (preferred auto blue) crafts 3 directly without touching 501005
    selected_ids = []

    def produce_recipe(building, recipe, want, reserve, reserves=None, queued=0, busy=False):
        selected_ids.append(recipe.id)
        if recipe.id == 501006:
            cur_locked[0] = True
            return 0, 22, [(1611, 15), (0, 2), (0, 2)]
        cur_locked[0] = False
        if recipe.id == 501002:
            return 0, None, []
        if recipe.id == 501001:
            return 4, 1, [(100, 2)]
        if recipe.id == 501004:
            return 3, 2, [(100, 5), (30, 2), (30, 2)]
        return 0, 0, []

    p.produce_recipe = produce_recipe
    stock = {}
    queued = {}
    busy, missing = p.produce_cards(
        HomeBuilding.find(CARD_BENCH_ID),
        [('basic', 'auto', 10), ('blue', 'auto', 10), ('boss', 'auto', 10)],
        record, home_level=15, stock=stock, queued=queued,
        p1_reserves={CLOTH_MOON: 20}, reserve=100, tile='T',
    )
    assert not missing and busy == []
    # Scanned once on tab 1 (星结), skipped absent 501003/501005/501007/501008/501009 without calling produce_recipe
    assert len(visible_scans) == 1 and visible_scans[0][:3] == (1, 3, False)
    assert selected_ids == [501002, 501001, 501004, 501006]
    assert queued[('common_item', 1000001)] == 4
    assert queued[('common_item', 1000003)] == 3
    for locked_id in (501002, 501003, 501005, 501006, 501007, 501008, 501009):
        assert record.is_locked(locked_id, home_level=15)
    assert not record.is_locked(501001, home_level=15)
    assert not record.is_locked(501004, home_level=15)
    assert record.count(1000003) == 2
    assert record.count(1000004) == 22
    assert stock[('common_item', 1000004)] == 22

    reloaded = CardStockRecord.for_config('cards_locked', folder=str(tmp_path))
    assert reloaded.is_locked(501002, home_level=15)
    assert reloaded.is_locked(501006, home_level=15)
    assert reloaded.is_locked(501009, home_level=15)
    assert not reloaded.is_locked(501002, home_level=16)


def test_compute_gather_short_reserves_and_fallbacks():
    # Abundant 细碎的星结之辉 (200 in stock) for 10 珍贵 (needs 50 细碎): 0 尘石 asked!
    short_abundant = compute_gather_short(
        p1_order_need={}, p1_order_have={}, p1_extra_make={},
        p2_cards_missing={HomeProduct.find(501004): 10},
        stock={SPARK: 200, CLOTH_MOON: 20, BRONZE: 20},
        queued={}, reserve=100,
    )
    assert STONE not in short_abundant and WIND_ORE not in short_abundant

    # Low 尘石 (80 in stock, reserve=100) when 2 细碎 are missing (need 30 尘石) -> asks for 50 尘石
    short_stone = compute_gather_short(
        p1_order_need={}, p1_order_have={}, p1_extra_make={},
        p2_cards_missing={HomeProduct.find(501001): 1},
        stock={SPARK: 0, STONE: 80, EARTH_PARTICLE: 500},
        queued={}, reserve=100,
    )
    assert short_stone[STONE] == 50

    # When 元素石炉 (2009) is unavailable or 地元素微粒 is 0, emits gatherable 细碎的星结之辉 directly
    short_no_stove = compute_gather_short(
        p1_order_need={}, p1_order_have={}, p1_extra_make={},
        p2_cards_missing={HomeProduct.find(501001): 3},
        stock={SPARK: 1},
        queued={}, reserve=100, unavailable_buildings={2009},
    )
    assert short_no_stove[SPARK] == 5 and STONE not in short_no_stove

    short_no_currency = compute_gather_short(
        p1_order_need={}, p1_order_have={}, p1_extra_make={},
        p2_cards_missing={HomeProduct.find(501001): 2},
        stock={SPARK: 0, EARTH_PARTICLE: 0},
        queued={}, reserve=100,
    )
    assert short_no_currency[SPARK] == 4


def test_needs_reserve_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(home_needs, 'needs_file', lambda cfg: home_needs.ConfigFile(cfg, 'needs', folder=str(tmp_path)))
    cfg = SimpleNamespace(is_template_config=False, config_name='test_cfg')
    home_needs.needs_save(cfg, 'home', short={STONE: 10}, make={CLOTH_MOON: 5}, reserve={CLOTH_MOON: 20})
    assert home_needs.needs_load(cfg, 'make') == {CLOTH_MOON: 5}
    assert home_needs.needs_load(cfg, 'reserve') == {CLOTH_MOON: 20}


def test_hatch_and_kibo_trigger_home_produce(tmp_path):
    def make_config(craft_cards=True):
        cfg = MagicMock()
        cfg.is_template_config = True

        def cross_get(task, group, arg, default=None):
            mapping = {
                ('HomeProduce', 'HomeProduce', 'CraftCards'): craft_cards,
                ('HomeProduce', 'HomeProduce', 'BasicCard'): 'auto',
                ('HomeProduce', 'HomeProduce', 'BasicCardTarget'): 30,
                ('HomeProduce', 'HomeProduce', 'BlueCard'): 'auto',
                ('HomeProduce', 'HomeProduce', 'BlueCardTarget'): 20,
                ('HomeProduce', 'HomeProduce', 'BossCard'): 'auto',
                ('HomeProduce', 'HomeProduce', 'BossCardTarget'): 10,
                ('Dashboard', 'HomeLevel', 'Value'): 15,
            }
            return mapping.get((task, group, arg), default)

        cfg.cross_get.side_effect = cross_get
        return cfg

    # needs_card_crafting check with populated CardStockRecord
    record = CardStockRecord.for_config('trigger_cfg', folder=str(tmp_path))
    record.update_counts({1000001: 40, 1000003: 5, 1000004: 20}, full=False, now=100)
    assert needs_card_crafting(make_config(True), stock_record=record)
    assert not needs_card_crafting(make_config(False), stock_record=record)

    # HomeHatchTask calls HomeProduce on hatch_cards_out
    hatch = HomeHatchTask.__new__(HomeHatchTask)
    hatch.config = make_config(True)
    hatch.hatch_cards_out = True
    hatch.hatch = lambda: 0
    hatch.run()
    hatch.config.task_call.assert_called_once_with('HomeProduce', force_call=False)

    # Disabled CraftCards suppresses HomeProduce call
    hatch2 = HomeHatchTask.__new__(HomeHatchTask)
    hatch2.config = make_config(False)
    hatch2.hatch_cards_out = True
    hatch2.hatch = lambda: 0
    hatch2.run()
    hatch2.config.task_call.assert_not_called()

    # KiboCatch calls HomeProduce on kibo_no_card
    kibo = KiboCatch.__new__(KiboCatch)
    kibo.config = make_config(True)
    kibo.config.turn = None
    kibo.config.KiboCatch.TimeLimit = 30
    kibo.kibo_missing = lambda: 1
    kibo.ui_goto_main = lambda: None
    kibo.kibo_no_card = True
    kibo.kibo_hunt = lambda need: 0
    kibo.run()
    kibo.config.task_call.assert_called_once_with('HomeProduce', force_call=False)


def test_produce_single_pass_with_cards_and_orders(tmp_path, monkeypatch):
    from tasks.home import building as home_building
    from tasks.kibo import stock as kibo_stock

    monkeypatch.setattr(home_needs, 'needs_file', lambda cfg: home_needs.ConfigFile(cfg, 'needs', folder=str(tmp_path)))
    monkeypatch.setattr(
        kibo_stock.CardStockRecord, 'for_config',
        classmethod(lambda cls, cfg: cls(home_needs.ConfigFile(cfg, 'cards', folder=str(tmp_path)))),
    )
    monkeypatch.setattr(
        home_building.BuildingLayoutRecord, 'for_config',
        classmethod(lambda cls, cfg: cls(home_needs.ConfigFile(cfg, 'buildings', folder=str(tmp_path)))),
    )
    cfg = SimpleNamespace(
        is_template_config=False,
        config_name='single_pass',
        HomeProduce=SimpleNamespace(Orders=['high'], MaterialReserve=100),
        cross_get=lambda task, group, arg, default=None: {
            ('HomeProduce', 'HomeProduce', 'CraftSaddles'): False,
            ('HomeProduce', 'HomeProduce', 'CraftCards'): True,
            ('HomeProduce', 'HomeProduce', 'BasicCard'): 'none',
            ('HomeProduce', 'HomeProduce', 'BasicCardTarget'): 0,
            ('HomeProduce', 'HomeProduce', 'BlueCard'): 'HomeProduct_501004',
            ('HomeProduce', 'HomeProduce', 'BlueCardTarget'): 5,
            ('HomeProduce', 'HomeProduce', 'BossCard'): 'none',
            ('HomeProduce', 'HomeProduce', 'BossCardTarget'): 0,
            ('Dashboard', 'HomeLevel', 'Value'): 20,
        }.get((task, group, arg), default),
    )
    home_needs.needs_save(cfg, 'home', short={}, make={CLOTH_MOON: 5}, reserve={CLOTH_MOON: 20})

    p = HomeProduce.__new__(HomeProduce)
    p.config = cfg
    p.device = SimpleNamespace(screenshot=lambda: None)
    p.home_needs = {}
    p._building_layout = None
    p.ui_ensure = lambda page: None
    p.ui_goto = lambda page: None
    p.order_demands = lambda: []
    p.building_collect = lambda: False

    enters = []
    visited = []
    # Simulated 2 pages: page 0 shows NO.4 共鸣石台, NO.8 元素石炉, NO.9 熔炉; page 1 shows NO.14 纺车
    scroll_pos = {'page': 0}

    def list_enter():
        enters.append(scroll_pos['page'])
        scroll_pos['page'] = 0

    def scroll_down(down=True):
        if scroll_pos['page'] == 0:
            scroll_pos['page'] = 1
            return True
        return False

    page_buildings = {
        0: [
            (HomeBuilding.find(CARD_BENCH_ID), 'TILE_BENCH', 4),
            (HomeBuilding.find(2009), 'TILE_STOVE', 8),
            (HomeBuilding.find(2004), 'TILE_FURNACE', 9),
        ],
        1: [
            (HomeBuilding.find(2008), 'TILE_SPINNER', 14),
        ],
    }

    def building_find(b):
        found_items, _ = view_scan(targets=[b], layout=p.building_layout())
        return found_items[0][1] if found_items else None

    def view_scan(targets=None, layout=None):
        items = page_buildings[scroll_pos['page']]
        if layout is not None:
            layout.update_slots({s: b.id for b, _, s in items})
        target_ids = {t.id for t in targets} if targets is not None else {b.id for b, _, _ in items}
        anchors = [(s, (171, 147)) for _, _, s in items]
        return [item for item in items if item[0].id in target_ids], anchors

    def produce_cards(bench, specs, record, home_level, stock, queued, p1_reserves, reserve, tile=None):
        if tile is None:
            tile = building_find(bench)
        # 2 珍贵 in bag (missing 3), 月麻布=15 (all reserved by P1=20), 青铜锭=2 (missing 4 -> needs 2009 + 2004!)
        visited.append((bench.id, p1_reserves.get(CLOTH_MOON, 0)))
        record.set_card(1000003, 2)
        stock[('common_item', 1000003)] = 2
        stock[CLOTH_MOON] = 15
        stock[BRONZE] = 2
        stock[SPARK] = 100
        return [], False

    def produce_building(b, entries, reserve, stock, queued=None, tile=None, p1_unstarted=None, saddle_args=None):
        visited.append((b.id, tile, [e[0].id for e in entries]))
        return []

    def goto(b):
        slots = p.building_layout().slots_of(b.id)
        for page, items in page_buildings.items():
            for item in items:
                if slots and item[2] == slots[0]:
                    scroll_pos['page'] = page
                    return item[1]
        return None

    p.building_list_open = lambda: None
    p.building_goto = goto
    p.building_list_enter = list_enter
    p.building_scroll = scroll_down
    p.building_find = building_find
    p.building_view_scan = view_scan
    p.produce_cards = produce_cards
    p.produce_building = produce_building

    p.produce()
    # 共鸣石台 kept 月麻布=20; straight to NO.8 and NO.9, their places are known; one sweep from the top for NO.14
    assert len(enters) == 1
    assert visited[0] == (CARD_BENCH_ID, 20)
    sweep_visits = visited[1:]
    assert [v[0] for v in sweep_visits] == [2009, 2004, 2008]
    assert [v[1] for v in sweep_visits] == ['TILE_STOVE', 'TILE_FURNACE', 'TILE_SPINNER']


def test_kibo_planner_card_floors_and_p1_reserve_protection(tmp_path, monkeypatch):
    from alasio.ext.path import PathStr
    from module.config.config import Config
    from tasks.home.cards import card_tier_specs
    from tasks.kibo_planner.model import KiboPlan, kibo_plan_save

    monkeypatch.setattr('module.config.config_file.env.PROJECT_ROOT', PathStr(str(tmp_path)))
    (tmp_path / 'config').mkdir()
    cfg = Config('template', task='HomeProduce')
    cfg.config_name = 'cards_kp'
    cfg.is_template_config = False
    cfg.auto_save = False

    # Planner asks for basic=15 (below default 30), blue=45 (above default 20), boss=60 (above default 10)
    kibo_plan_save(cfg, KiboPlan(card_floors={'basic': 15, 'blue': 45, 'boss': 60}))
    specs = dict((t, (c, n)) for t, c, n in card_tier_specs(cfg))
    assert specs['basic'] == ('auto', 30)  # max(30, 15)
    assert specs['blue'] == ('auto', 45)   # max(20, 45)
    assert specs['boss'] == ('auto', 60)   # max(10, 60)

    # Disabling a tier ('none') is respected even if KiboPlanner has a floor
    cfg._cross_get_group('HomeProduce', 'HomeProduce').BlueCard = 'none'
    specs2 = dict((t, (c, n)) for t, c, n in card_tier_specs(cfg))
    assert specs2['blue'] == ('none', 20)

    # HomeOrder P1 reserve is NEVER overridden by higher card floor:
    # free_pool subtracts reserved (313011=100) before netting upstream materials, and rainbow 1000091 is never queued.
    from tasks.home.cards import compute_gather_short
    mat_mid = ('common_item', 313011)  # upstream material of 无瑕的星结卡 (501009)
    plan_res = card_production_plan(
        card_tier_specs(cfg),
        stock={mat_mid: 100},
        reserved={mat_mid: 100},
        player_level=70,
    )
    plan_unres = card_production_plan(
        card_tier_specs(cfg),
        stock={mat_mid: 100},
        reserved={},
        player_level=70,
    )
    assert plan_res.make[mat_mid] == plan_unres.make.get(mat_mid, 0) + 100
    assert all(r.output[1] != 1000091 for r in plan_res.bench_wants if r.output)
    short_with_p1 = compute_gather_short(
        p1_order_need={('common_item', 312001): 120},
        p1_order_have={('common_item', 312001): 100},
        p1_extra_make={},
        p2_cards_missing=plan_res.targets,
        stock={('common_item', 312001): 100},
        queued={},
        reserve={},
    )
    short_only_p2 = compute_gather_short(
        p1_order_need={},
        p1_order_have={},
        p1_extra_make={},
        p2_cards_missing=plan_res.targets,
        stock={('common_item', 312001): 100},
        queued={},
        reserve={},
    )
    assert sum(short_with_p1.values()) > sum(short_only_p2.values())

