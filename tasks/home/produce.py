"""
Make what the orders of the board miss, in the production buildings of 建筑管理.

The orders tell what is missing (tasks/home/order.py), the recipes of the game data tell
what makes it: HomeProduct.group is the production group of the buildings that make a
recipe, a material may be made itself (风铜锭 from 风铜矿 and 木炭), the chain ends at raw
materials that only gathering brings.
"""
from collections import defaultdict
from functools import cache

from alasio.logger import logger

from tasks.base.page import page_home_building, page_home_order, page_home_produce
from tasks.home.base import home_coin_guide
from tasks.home.building import HomeBuildingList
from tasks.home.cards import (
    CARD_BENCH_ID, card_production_plan, card_tier_specs, compute_gather_short,
    tier_candidates, tier_recipes,
)
from tasks.home.keywords import HomeBuilding, HomeProduct
from tasks.home.needs import needs_load
from tasks.home.order import HomeOrder, guide_costly_order
from tasks.home.panel import PANEL_QUEUE, PANEL_RECIPES, PanelTabs, ProductionPanel
from tasks.home.saddle import (
    SADDLE_TAB, SaddleRecord, WORKSHOP_ID, is_flying_saddle, load_owned_kibos,
    saddle_buildings_needed, saddle_candidates_for_building, saddle_priority_key,
)
from tasks.item.keywords import resolve_item
from tasks.kibo.stock import CardStockRecord

# Most of one product per run, whatever the orders and the stock allow
PRODUCE_BATCH = 200
# Preferred buildings first within each production step. The basic building can cover recipes it knows.
GUIDE_SUPPLY_BUILDINGS = ((2020, 2004), (2021, 2007), (2023, 1000))
GUIDE_SMELTING = (301002, 304005, 304003, 304006, 304001, 306002, 306001)
GUIDE_LEATHER = (308002, 308001)
# 彩窗装饰 is the chosen gold craft. 铁艺花园雕塑 and the marked low-value recipes are orders only.
GUIDE_CRAFTS = (800017, 800028, 800027, 800024, 800022, 800016, 800015, 800012, 800007,
                800021, 800018, 800011, 800013, 800026, 800029, 800001)
GUIDE_STOCK_TARGETS = {301002: 300, 302001: 2000, 302002: 1000}
GUIDE_RESERVE = 1000
GUIDE_PLANK_RESERVE = 2000


@cache
def production_buildings():
    """
    Returns:
        dict[int, HomeBuilding]: Production group (home_building_production.groupId) -> the building of it
    """
    return {b.production_group: b for b in HomeBuilding.instances.values() if b.production_group}


def recipe_buildings(recipe):
    """
    Args:
        recipe (HomeProduct):

    Returns:
        list[HomeBuilding]: Buildings that make it, the basic one first (熔炉 before 熔炼铺)
    """
    groups = production_buildings()
    return [groups[g] for g in recipe.group if g in groups]


@cache
def item_recipes():
    """
    Returns:
        dict[tuple[str, int], HomeProduct]: (table, id) of an output -> the recipe that makes it in a building
    """
    out = {}
    for recipe in HomeProduct.all():
        key = recipe.output[:2]
        if key not in out and recipe_buildings(recipe):
            out[key] = recipe
    return out


def item_recipe(ref):
    """
    Args:
        ref: (table, id) or (table, id, amount)

    Returns:
        HomeProduct | None: The recipe that makes the item, None for a raw material
    """
    return item_recipes().get(tuple(ref[:2]))


def production_needs(missing, depth=4):
    """
    What to make for what the orders miss, materials included, without the stock of the materials.

    Args:
        missing (dict[tuple[str, int], int]): (table, id) -> amount the orders miss
        depth (int): Longest chain followed

    Returns:
        tuple[dict[tuple[str, int], int], dict[tuple[str, int], int]]:
            Products to make, deepest material first: (table, id) -> amount;
            raw materials they need: (table, id) -> amount
    """
    make = defaultdict(int)
    raw = defaultdict(int)
    level = {}

    def add(key, amount, d):
        # currencies (元素微粒 ...) are not made for orders, their recipes only exchange one for another
        recipe = item_recipe(key) if key[0] == 'common_item' else None
        if recipe is None or d > depth:
            raw[key] += amount
            return
        make[key] += amount
        level[key] = max(level.get(key, 0), d)
        for table, ident, per in recipe.materials:
            add((table, ident), per * amount, d + 1)
        # one material of each choice slot, whichever the building has; counted by its first option
        for options in recipe.choices:
            table, ident, per = options[0]
            raw[(table, ident)] += per * amount

    for key, amount in missing.items():
        if amount > 0:
            add(tuple(key), amount, 0)
    order = sorted(make, key=lambda k: -level[k])
    return {k: make[k] for k in order}, dict(raw)


def material_keys(recipe, materials):
    """
    The items of the counters of a card: a card draws the choice slots first (闪锡矿: the element particle,
    then 风铜矿), the fixed materials in the order of the data.

    Args:
        recipe (HomeProduct):
        materials (list[tuple[int, int]]): (owned, needed) of one product, along the path of the card

    Returns:
        list[tuple[str, int] | None]: (table, id) of each counter, None if the needs do not fit the recipe
    """
    fixed = [m for m in recipe.materials]
    choices = [c[0] for c in getattr(recipe, 'choices', ())]
    needs = [need for _, need in materials]
    for refs in (choices + fixed, fixed + choices):
        if [r[2] for r in refs] == needs:
            return [tuple(r[:2]) for r in refs]
    return [None] * len(materials)


@cache
def recipe_height(ref):
    """Bottom-up chain height of a craftable item (1 for recipes of raw materials, higher for downstream)."""
    recipe = item_recipe(ref) if ref[0] == 'common_item' else None
    if recipe is None:
        return 0
    return 1 + max((recipe_height((t, i)) for t, i, _ in recipe.materials), default=0)


def iter_order_needs(order, owned=None, amount=None):
    """
    Yield `(item_key, have, need)` for every material of `order.needs` (supports both 1-need int
    counters and multi-need tuple/list counters).
    """
    is_seq = isinstance(owned, (tuple, list)) and isinstance(amount, (tuple, list))
    for idx, need_ref in enumerate(order.needs):
        key = tuple(need_ref[:2])
        if is_seq:
            have_i = owned[idx] if idx < len(owned) else 0
            amt_i = amount[idx] if idx < len(amount) else need_ref[2]
        else:
            have_i = owned if (idx == 0 and owned is not None) else 0
            amt_i = amount if (idx == 0 and amount is not None) else need_ref[2]
        yield key, have_i, amt_i


def plan_priority_needs(demands, make_loaded, reserve_loaded):
    """
    Combine Priority 1 needs (HomeOrder + HomeForge + HomeConstruct) without double-counting
    shared owned inventory.

    Returns:
        dict: order_need, order_have, direct, extra_make, have, make, raw, want, unstarted
    """
    order_need = defaultdict(int)
    order_have = defaultdict(int)
    for order, owned, amount in demands:
        for key, have_i, amt_i in iter_order_needs(order, owned, amount):
            order_need[key] += amt_i
            order_have[key] = max(order_have[key], have_i)

    extra_make = {
        k: max(reserve_loaded.get(k, 0), make_loaded.get(k, 0))
        for k in set(make_loaded) | set(reserve_loaded)
        if item_recipe(k) is not None
    }
    direct = {}
    for k in set(order_need) | set(make_loaded) | set(reserve_loaded):
        direct[k] = order_need.get(k, 0) + max(reserve_loaded.get(k, 0), make_loaded.get(k, 0))

    have = {}
    for k in set(order_have) | set(extra_make):
        if k in order_have:
            have[k] = order_have[k]
        else:
            have[k] = max(reserve_loaded.get(k, 0) - make_loaded.get(k, 0), 0)

    missing = {
        k: max(direct[k] - have.get(k, 0), 0)
        for k in set(order_need) | set(extra_make)
        if direct[k] > have.get(k, 0)
    }
    make, raw = production_needs(missing)
    want = {k: amount + have.get(k, 0) for k, amount in make.items()}
    unstarted = {k: max(want[k] - have.get(k, 0), 0) for k in make}
    return {
        'order_need': dict(order_need),
        'order_have': dict(order_have),
        'extra_make': extra_make,
        'direct': direct,
        'have': have,
        'make': make,
        'raw': raw,
        'want': want,
        'unstarted': unstarted,
    }


def p2_material_reserves(p1_direct, p1_unstarted):
    """
    Compute per-item reserve protections for Priority 2 (card crafting) so it never steals
    intermediates/materials needed by HomeOrder, HomeForge, HomeConstruct, or unstarted Priority 1 recipes.
    """
    res = dict(p1_direct)
    for key, amt in p1_unstarted.items():
        if amt <= 0 or key[0] != 'common_item':
            continue
        recipe = item_recipe(key)
        if recipe is None:
            continue
        for table, ident, per in recipe.materials:
            mk = (table, ident)
            if item_recipe(mk) is not None:
                res[mk] = res.get(mk, 0) + per * amt
    return res


def merge_building_entries(p1, card_plan, unavailable_buildings=(), reserve_fn=None):
    """
    Merge Priority 1 (`orders`/`forge`/`construct`) and Priority 2 (`card_plan` intermediates)
    per production building, ordered inside each building by `(recipe_height, priority)`.

    Returns:
        dict[int, tuple[HomeBuilding, list]]: building_id -> (HomeBuilding, entries)
    """
    raw_entries = defaultdict(list)
    p1_make = p1['make']
    p1_want = p1['want']
    p1_direct = p1['direct']
    p2_make = card_plan.make if card_plan is not None else {}
    p2_wants = card_plan.make_wants if card_plan is not None else {}

    all_keys = list(p1_make) + [k for k in p2_make if k not in p1_make]
    for key in all_keys:
        recipe = item_recipe(key)
        if recipe is None:
            continue
        candidates = [b for b in recipe_buildings(recipe) if b.id not in unavailable_buildings]
        building = candidates[0] if candidates else recipe_buildings(recipe)[0]
        h = recipe_height(key)
        if key in p1_make:
            raw_entries[building.id].append((h, 0, building, recipe, p1_want[key], p1_direct, True))
        if key in p2_make:
            total_want = p1_want.get(key, p1_direct.get(key, 0)) + p2_wants[key]
            raw_entries[building.id].append((h, 1, building, recipe, total_want, reserve_fn, False))

    merged = {}
    for bid, items in raw_entries.items():
        items.sort(key=lambda item: (item[0], item[1]))
        building = items[0][2]
        entries = [(recipe, want, res, is_p1) for _, _, _, recipe, want, res, is_p1 in items]
        merged[bid] = (building, entries)
    return merged


class HomeProduce(ProductionPanel, HomeBuildingList, HomeOrder):
    # Products started by the last produce()
    produce_made = 0

    def order_plan(self, board, record, layout, ranks, reserve):
        """
        Rank the orders of the board by the days until they can be submitted (tasks/home/order_plan.py).

        Args:
            board (list): HomeOrder.order_demands()
            record (OrderRecord):
            layout (BuildingLayoutRecord):
            ranks (list[int]): Order levels production works for, HomeProduce.Orders
            reserve (int): HomeProduce.MaterialReserve

        Returns:
            OrderPlan:
        """
        from tasks.home.construct import CONSTRUCT_ORDER
        from tasks.home.keywords import HomeLevel
        from tasks.home.order_plan import plan_orders, raw_keys, source_rates
        home_level = int(self.config.cross_get('Dashboard', 'HomeLevel', 'Value', default=0) or 0)
        level = HomeLevel.find_or_none(f'HomeLevel_{home_level}')
        constructible = {b for b in CONSTRUCT_ORDER if level is not None and level.cap(b)}
        rates = source_rates(
            raw_keys(board), record,
            shop=bool(self.config.cross_get('WorldShop', 'Scheduler', 'Enable', default=False)),
            farm=bool(self.config.cross_get('Home', 'Scheduler', 'Enable', default=False)),
            gather=bool(self.config.cross_get('Gather', 'Scheduler', 'Enable', default=False)),
        )
        plan = plan_orders(board, record.amounts(), rates, absent=set(layout.absent),
                           constructible=constructible, reserve=reserve, levels=ranks)
        logger.attr('OrderPlan', [str(a) for a in plan.ranked])
        logger.attr('OrderFocus', [str(a) for a in plan.focus])
        if plan.hopeless:
            logger.attr('OrderHopeless', [str(a) for a in plan.hopeless])
        return plan

    def produce_select(self, building, recipe):
        """
        Select a recipe on the panel of a building: its tab, then its cell.

        Returns:
            bool: If the card shows the recipe

        Pages:
            in: page_home_produce
        """
        tab = building.tabs.index(recipe.tab) if recipe.tab in building.tabs else None
        return self.panel_select(recipe.cn, tab=tab, tabs=len(building.tabs), grid=building.list_type != 2)

    def produce_recipe(self, building, recipe, want, reserve, reserves=None, queued=0, busy=False, guide=False):
        """
        Make what the stock of a product misses of `want` (counting `queued` already started this visit),
        from the materials in stock, keeping `reserve` of each raw material plus per-item `reserves`.

        Returns:
            tuple[int, int | None, list[tuple[int, int]]]:
                Made, stock before (None if unselectable/locked), (owned, needed) of the materials

        Pages:
            in: page_home_produce
            out: page_home_produce
        """
        if not self.produce_select(building, recipe):
            return 0, None, []
        card = self.panel_card([m[2] for m in recipe.materials] + [c[0][2] for c in recipe.choices])
        if card is None:
            return 0, None, []
        stock, materials = card
        logger.attr('Product', f'{recipe.cn} stock {stock}, materials {materials}')
        if self.panel_is_locked():
            logger.info(f'{recipe.cn} is locked on {building.cn}')
            return 0, stock, materials
        if busy:
            return 0, stock, materials
        keys = material_keys(recipe, materials)
        if guide and None in keys:
            logger.warning(f'Guide material counters do not match {recipe.cn}')
            return 0, stock, materials
        # keep `reserve` on raw items, plus any explicit per-item reservation (orders/forge/construct)
        keep = [
            (reserve if key is None or key[0] != 'common_item' or item_recipe(key) is None else 0)
            + (reserves.get(key, 0) if reserves and key is not None else 0)
            for key in keys
        ]
        can = min(max(owned - k, 0) // need for (owned, need), k in zip(materials, keep)) if materials else 0
        short = want - (stock + queued) if want is not None else PRODUCE_BATCH
        make = min(short, can, recipe.limit or PRODUCE_BATCH, PRODUCE_BATCH)
        if make <= 0:
            logger.info(
                f'Make no {recipe.cn}: want {want}, stock {stock}, queued {queued}, materials allow {max(can, 0)}'
            )
            return 0, stock, materials
        if not self.panel_idle_rows():
            logger.info(f'No free row in {building.cn}')
            return 0, stock, materials
        if not self.panel_set_quantity(make):
            return 0, stock, materials
        logger.info(f'Make {make} {recipe.cn} in {building.cn}')
        started = self.panel_start(retry=False) if guide else self.panel_start()
        if not started:
            return None if guide else 0, stock, materials
        return make, stock, materials

    def produce_guide_goods(self, layout, existing_reserves, busy_buildings, reserve):
        """Use idle buildings for the guide's goods after orders and other configured needs."""
        finish = []
        recipe_groups = (GUIDE_SMELTING, GUIDE_LEATHER, (302001, 302002) + GUIDE_CRAFTS)
        for buildings, recipe_ids in zip(GUIDE_SUPPLY_BUILDINGS, recipe_groups):
            self.building_list_enter()
            for ident in buildings:
                if ident in busy_buildings or layout.known_absent(ident):
                    continue
                building = HomeBuilding.find(ident)
                tile = self.building_find(building)
                if tile is not None:
                    break
            else:
                continue

            self.produce_open_tile(tile)
            recipes = [HomeProduct.find(r) for r in recipe_ids]
            recipes = [r for r in recipes if building.production_group in r.group]
            tab = building.tabs.index('1008') if '1008' in building.tabs else None
            if not self.panel_idle_rows():
                finish += self.panel_finish_times()
                self.ui_goto(page_home_building)
                continue
            visible = self.panel_visible_recipes([r.cn for r in recipes], tab=tab, tabs=len(building.tabs),
                                                 grid=building.list_type != 2)
            friss_crafts = HomeProduct.find(800027).cn in visible
            for recipe in recipes:
                if not self.panel_idle_rows():
                    break
                if recipe.cn not in visible or (recipe.id in (800026, 800029) and not friss_crafts):
                    continue
                reserves = dict(existing_reserves)
                item = resolve_item(recipe.output[:2])
                if recipe.tab == '1008' and item.quality == 1:
                    for table, ident, _ in recipe.materials:
                        key = (table, ident)
                        floor = GUIDE_PLANK_RESERVE if ident == 350000 else GUIDE_RESERVE
                        reserves[key] = reserves.get(key, 0) + floor
                if recipe.id == 302001:
                    # Softwood is also the primary source of charcoal.
                    wood = ('common_item', 300000)
                    reserves[wood] = reserves.get(wood, 0) + GUIDE_STOCK_TARGETS[301002]
                made, _, _ = self.produce_recipe(building, recipe, GUIDE_STOCK_TARGETS.get(recipe.id), reserve,
                                                 reserves=reserves, guide=True)
                if made is None:
                    return finish + self.panel_finish_times()
                self.produce_made += made
            finish += self.panel_finish_times()
            self.ui_goto(page_home_building)
        return finish

    def produce_open_tile(self, tile):
        """
        Open a building tile from page_home_building, settle, and collect any finished rows.

        Pages:
            in: page_home_building
            out: page_home_produce
        """
        for _ in self.loop(skip_first=False):
            if self.ui_page_appear(page_home_produce):
                break
            if self.ui_page_appear(page_home_building):
                self.click_interval(tile, interval=3)
                continue
            if self.ui_additional():
                continue
        self.wait_until_stable(PANEL_QUEUE)
        self.panel_collect()

    def produce_cards(self, bench, specs, record, home_level, stock, queued, p1_reserves, reserve, tile=None):
        """
        Visit 共鸣石台 (once), collect finished cards, craft any unlocked configured cards whose
        materials are on hand above reserves, and populate `record` / `stock` / locked recipes.

        Returns:
            tuple[list[int], bool]: (busy finish times, True if 共鸣石台 is not placed yet)
        """
        if tile is None:
            tile = self.building_find(bench)
            if tile is None:
                return [], True
        logger.hr(f'Produce {bench.cn}', level=2)
        self.produce_open_tile(tile)
        busy = self.panel_finish_times()
        if busy and record.known:
            logger.info(f'{bench.cn} is still producing, done in {max(busy)}s')
            self.ui_goto(page_home_building)
            return busy, False

        # Scan visible recipes per tab once so unreached tiers aren't searched individually
        active_tiers = [(tier, choice, target) for tier, choice, target in specs
                        if target > 0 and choice and choice != 'none']
        by_tab = {}
        seen_ids = set()
        locked_set = record.locked_recipes(home_level=home_level)
        for tier, choice, _ in active_tiers:
            for recipe in tier_candidates(tier, choice=choice, locked=locked_set):
                if recipe.id in seen_ids:
                    continue
                seen_ids.add(recipe.id)
                by_tab.setdefault(recipe.tab, []).append(recipe)
        for tab_id, group in by_tab.items():
            tab = bench.tabs.index(tab_id) if tab_id in bench.tabs else None
            visible = self.panel_visible_recipes(
                [r.cn for r in group], tab=tab, tabs=len(bench.tabs), grid=bench.list_type != 2,
            )
            for recipe in group:
                if recipe.cn not in visible:
                    logger.info(f'{recipe.cn} not shown on {bench.cn}, remembering')
                    record.mark_locked(recipe.id, home_level=home_level)

        started = 0
        for tier, choice, target in active_tiers:
            candidates = tier_candidates(tier, choice=choice, locked=record.locked_recipes(home_level=home_level))
            for recipe in candidates:
                key = recipe.output[:2]
                if choice == 'auto':
                    other = sum(
                        record.count(r.output[1], 0) + queued.get(r.output[:2], 0)
                        for r in tier_recipes(tier) if r.id != recipe.id
                    )
                    want = max(target - other, 0)
                else:
                    want = target
                idle = self.panel_idle_rows()
                made, card_stock, materials = self.produce_recipe(
                    bench, recipe, want, reserve,
                    reserves=p1_reserves, queued=queued.get(key, 0), busy=bool(busy or not idle),
                )
                if card_stock is None:
                    logger.info(f'{recipe.cn} unavailable/locked on {bench.cn}, remembering')
                    record.mark_locked(recipe.id, home_level=home_level)
                    continue
                record.set_card(key[1], card_stock)
                stock[key] = card_stock
                for mkey, (owned, need) in zip(material_keys(recipe, materials), materials):
                    if mkey is not None:
                        stock[mkey] = owned - made * need
                if self.panel_is_locked():
                    logger.info(f'{recipe.cn} is locked on {bench.cn}, remembering')
                    record.mark_locked(recipe.id, home_level=home_level)
                    continue
                record.clear_locked(recipe.id)
                if made:
                    started += made
                    queued[key] = queued.get(key, 0) + made
                    self.produce_made += made
                break

        record.save()
        if started:
            self.device.screenshot()
            busy = self.panel_finish_times()
        self.ui_goto(page_home_building)
        return busy, False

    def produce_building_saddles(self, building, record, owned_kibos, home_level, reserve, reserves, stock, queued):
        """
        Craft missing mount saddles on an already-open `工作台` / `工作室` panel (tab 冒险 '1009').

        Prioritizes flying mounts (owned kibos first), then amphibious/ground mounts. Respects
        raw `reserve` and higher-priority `reserves` (orders / forging / construction).

        Returns:
            int: Number of saddles started in this visit
        """
        if SADDLE_TAB not in building.tabs:
            return 0
        if self.panel_idle_rows() <= 0:
            return 0
        candidates = saddle_candidates_for_building(building, record, owned_kibos, home_level=home_level)
        if not candidates:
            return 0

        tab_idx = building.tabs.index(SADDLE_TAB)
        PanelTabs(len(building.tabs)).set(tab_idx, main=self)
        self.device.screenshot()

        started = 0
        tried = set()
        seen_ids = set()
        full_scan = False
        grid = building.list_type != 2

        def _try_craft_on_page(recipes_pool):
            nonlocal started
            while True:
                if self.panel_finished_rows():
                    self.panel_collect()
                if self.panel_idle_rows() <= 0:
                    break
                cells = self._panel_recipe_cells(grid=grid)
                matches = []
                for recipe in recipes_pool:
                    if recipe.id in tried or record.is_owned(recipe.saddle):
                        continue
                    btn = self._match_recipe_cell(recipe.cn, cells, grid=grid)
                    if btn is not None:
                        seen_ids.add(recipe.id)
                        matches.append((recipe, btn))
                if not matches:
                    break
                matches.sort(key=lambda pair: saddle_priority_key(pair[0], owned_kibos))
                progressed = False
                for recipe, btn in matches:
                    if self.panel_idle_rows() <= 0:
                        break
                    tried.add(recipe.id)
                    for _ in self.loop(skip_first=False, timeout=5):
                        if self.panel_selected(recipe.cn):
                            break
                        self.click_interval(btn, interval=1.5)
                    else:
                        logger.warning(f'Saddle card did not open: {recipe.cn}')
                        continue
                    card = self.panel_card([m[2] for m in recipe.materials], quantity=False)
                    if card is None:
                        continue
                    item_stock, materials = card
                    logger.attr('Saddle', f'{recipe.cn} stock {item_stock}, materials {materials}')
                    if self.panel_is_locked():
                        logger.info(f'{recipe.cn} is locked on {building.cn}')
                        record.mark_locked(recipe.id, home_level=home_level)
                        continue
                    record.clear_locked(recipe.id)
                    if item_stock >= 1:
                        record.mark_owned(recipe.saddle)
                        continue
                    keys = material_keys(recipe, materials)
                    res_map = reserves() if callable(reserves) else (reserves or {})
                    keep = [
                        (reserve if key is None or key[0] != 'common_item' or item_recipe(key) is None else 0)
                        + (res_map.get(key, 0) if key is not None else 0)
                        for key in keys
                    ]
                    if any(owned - need < k for (owned, need), k in zip(materials, keep)):
                        logger.info(f'Skip {recipe.cn}: materials {materials} would dip below reserve')
                        continue
                    if not self.panel_idle_rows():
                        break
                    logger.info(f'Craft saddle {recipe.cn} in {building.cn}')
                    if self.panel_start():
                        started += 1
                        self.produce_made += 1
                        record.mark_owned(recipe.saddle)
                        for key, (owned, need) in zip(keys, materials):
                            if key is not None:
                                stock[key] = max(owned - need, 0)
                        progressed = True
                        break
                if not progressed:
                    break

        flying_pool = [r for r in candidates if is_flying_saddle(r)]
        other_pool = [r for r in candidates if not is_flying_saddle(r)]

        # Phase 1: sweep top-to-bottom crafting flying saddles first while tracking all visible saddles
        for _ in range(10):
            cells = self._panel_recipe_cells(grid=grid)
            for r in candidates:
                if self._match_recipe_cell(r.cn, cells, grid=grid, tap=False) is not None:
                    seen_ids.add(r.id)
            if flying_pool and self.panel_idle_rows() > 0:
                _try_craft_on_page(flying_pool)
            if self.panel_idle_rows() <= 0:
                break
            if not PANEL_RECIPES.drag(self, forward=True):
                full_scan = True
                break
            self.device.screenshot()

        if full_scan:
            # Record recipes not visible anywhere on a full scan so owned / locked saddles are skipped next run
            for r in candidates:
                if r.id not in seen_ids and not record.is_owned(r.saddle):
                    if not r.unlock and not r.player_level:
                        record.mark_owned(r.saddle)
                    else:
                        record.mark_locked(r.id, home_level=home_level)

        # Phase 2: if idle rows remain after all flying saddles, craft remaining saddles sweeping back up
        if other_pool and self.panel_idle_rows() > 0:
            for _ in range(10):
                _try_craft_on_page(other_pool)
                if self.panel_idle_rows() <= 0:
                    break
                if not PANEL_RECIPES.drag(self, forward=False):
                    break
                self.device.screenshot()

        record.save()
        if started and not self.ui_page_appear(page_home_produce):
            # A newly queued 1/1 saddle shows 制造中 instead of 开始生产 (PRODUCE_CHECK). PRODUCE_BUSY tells the page
            # then, a server without its template switches back to tab 0 so ui_goto(page_home_building) knows it.
            PanelTabs(len(building.tabs)).set(0, main=self)
        return started

    def produce_building(self, building, plan, reserve, stock, queued=None, tile=None,
                         reset_list=True, p1_unstarted=None, saddle_args=None):
        """
        Open a building and make what the plan asks of it.

        Args:
            building (HomeBuilding):
            plan (list): Tuples `(recipe, want)` or `(recipe, want, reserves[, is_p1])`
            reserve (int):
            stock (dict[tuple[str, int], int]): Updated with live stock read from cards
            queued (dict[tuple[str, int], int] | None): Already queued items in this pass
            tile (ClickButton | None): Pre-located tile on page_home_building
            reset_list (bool): Whether to scroll back to top after returning
            p1_unstarted (dict[tuple[str, int], int] | None): Updated as Priority 1 recipes run
            saddle_args (tuple | None): Optional `(saddle_record, owned_kibos, home_level, reserve_fn)`

        Returns:
            list[int]: Seconds until each working row of the building is done
        """
        if queued is None:
            queued = {}
        logger.hr(f'Produce {building.cn}', level=2)
        if tile is None:
            self.building_collect()
            tile = self.building_find(building)
            if tile is None:
                if reset_list:
                    self.building_list_enter()
                return []
        self.produce_open_tile(tile)
        busy = self.panel_finish_times()
        if busy:
            # what the rows make is not in stock yet, making it again would waste the materials
            logger.info(f'{building.cn} is still producing, done in {max(busy)}s')
            plan = []
        started = 0
        for entry in plan:
            if len(entry) == 2:
                recipe, want = entry
                reserves_arg, is_p1 = None, False
            elif len(entry) == 3:
                recipe, want, reserves_arg = entry
                is_p1 = False
            else:
                recipe, want, reserves_arg, is_p1 = entry
            reserves = reserves_arg() if callable(reserves_arg) else reserves_arg
            out_key = recipe.output[:2]
            made, item_stock, materials = self.produce_recipe(
                building, recipe, want, reserve, reserves=reserves, queued=queued.get(out_key, 0),
            )
            started += made
            if item_stock is not None:
                stock[out_key] = item_stock
            queued[out_key] = queued.get(out_key, 0) + made
            if is_p1 and p1_unstarted is not None:
                if item_stock is not None:
                    p1_unstarted[out_key] = max(want - (item_stock + queued[out_key]), 0)
                else:
                    p1_unstarted[out_key] = max(p1_unstarted.get(out_key, 0) - made, 0)
            for key, (owned, need) in zip(material_keys(recipe, materials), materials):
                if key is not None:
                    stock[key] = owned - made * need
        if started:
            self.produce_made += started
        if saddle_args is not None:
            saddle_record, owned_kibos, home_level, saddle_reserves = saddle_args
            saddles_made = self.produce_building_saddles(
                building, saddle_record, owned_kibos, home_level, reserve, saddle_reserves, stock, queued,
            )
            started += saddles_made
        if started:
            self.device.screenshot()
            busy = self.panel_finish_times()
        self.ui_goto(page_home_building)
        if reset_list:
            self.building_list_enter()
        return busy

    def produce(self):
        """
        Make what Priority 1 (orders, forging, construction) and Priority 2 (starlink cards) miss,
        protecting Priority 1 reserves across every intermediate material and visiting placed
        buildings in a single top-to-bottom sweep.

        Returns:
            list[int]: Seconds until each working row of the buildings visited is done

        Pages:
            in: Any
            out: page_home_building or page_home_order
        """
        logger.hr('Home produce', level=1)
        conf = self.config.HomeProduce
        self.produce_made = 0
        levels = {'high': 3, 'middle': 2, 'normal': 1}
        ranks = [levels[o] for o in conf.Orders if o in levels]
        from tasks.home.order_plan import OrderRecord, board_stock
        self.ui_ensure(page_home_order)
        layout = self.building_layout()
        record = OrderRecord(self.config)
        board = self.order_demands()
        plan = self.order_plan(board, record, layout, ranks, conf.MaterialReserve)
        guide = home_coin_guide(self.config)
        costly = [a for a in plan.ranked if guide and guide_costly_order(a.order)]
        refresh = costly + [a for a in plan.hopeless if a not in costly]
        if refresh and self.config.cross_get('Home', 'HomeOrder', 'Refresh', default=True):
            if self.order_refresh(refresh, limit=len(refresh)):
                board = self.order_demands()
                plan = self.order_plan(board, record, layout, ranks, conf.MaterialReserve)
        # only the soonest orders get production, a giant order does not take the materials of the small ones
        demands = [a.demand for a in plan.focus if not guide or not guide_costly_order(a.order)]

        p1 = plan_priority_needs(
            demands,
            needs_load(self.config, 'make'),
            needs_load(self.config, 'reserve'),
        )
        logger.attr('ProduceMake', {resolve_item(k).cn: v for k, v in p1['make'].items()})
        logger.attr('ProduceRaw', {getattr(resolve_item(k), 'cn', k): v for k, v in p1['raw'].items()})

        stock = {}
        queued = defaultdict(int)
        finish = []
        unavailable_buildings = {2009} if guide else set()  # 元素石炉
        busy_buildings = set()
        p1_unstarted = dict(p1['unstarted'])

        home_level = int(self.config.cross_get('Dashboard', 'HomeLevel', 'Value', default=0) or 0)
        specs = card_tier_specs(self.config)
        card_record = CardStockRecord.for_config(self.config)
        list_ready = False
        cards_visited = False

        if specs:
            pre_stock = {**card_record.stock_dict(), **stock}
            pre_plan = card_production_plan(
                specs, stock=pre_stock, reserved=p1['direct'],
                locked=card_record.locked_recipes(home_level=home_level),
            )
            if layout.known_absent(CARD_BENCH_ID):
                unavailable_buildings.add(CARD_BENCH_ID)
            elif pre_plan.targets or not card_record.known:
                self.building_list_enter()
                self.building_collect()
                list_ready = True
                bench = HomeBuilding.find(CARD_BENCH_ID)
                card_busy, bench_missing = self.produce_cards(
                    bench, specs, card_record, home_level, stock, queued, p1['direct'], conf.MaterialReserve,
                )
                finish += card_busy
                if bench_missing:
                    unavailable_buildings.add(CARD_BENCH_ID)
                    layout.mark_absent([CARD_BENCH_ID])
                else:
                    layout.mark_present(CARD_BENCH_ID)
                    if card_busy:
                        busy_buildings.add(CARD_BENCH_ID)
                cards_visited = not bench_missing

        card_plan = None
        if specs and CARD_BENCH_ID not in unavailable_buildings:
            combined_stock = {**card_record.stock_dict(), **stock}
            card_plan = card_production_plan(
                specs, stock=combined_stock, queued=queued, reserved=p1['direct'],
                locked=card_record.locked_recipes(home_level=home_level),
            )
            logger.attr('CardMake', {HomeProduct.find(r.id).cn: n for r, n in card_plan.targets.items()})

        reserve_fn = lambda: p2_material_reserves(p1['direct'], p1_unstarted)
        building_entries = merge_building_entries(
            p1, card_plan,
            unavailable_buildings=unavailable_buildings,
            reserve_fn=reserve_fn,
        )

        saddle_building_ids = set()
        saddle_record = None
        owned_kibos = set()
        if self.config.cross_get('HomeProduce', 'HomeProduce', 'CraftSaddles', default=True):
            saddle_record = SaddleRecord.for_config(self.config)
            owned_kibos = load_owned_kibos(self.config)
            saddle_buildings = saddle_buildings_needed(
                saddle_record, owned_kibos, home_level=home_level,
                unavailable_buildings=unavailable_buildings,
                workshop_present=bool(layout.slots_of(WORKSHOP_ID)),
            )
            for sb in saddle_buildings:
                saddle_building_ids.add(sb.id)
                if sb.id not in building_entries:
                    building_entries[sb.id] = (sb, [])

        if building_entries:
            if not list_ready:
                self.building_list_enter()
                self.building_collect()
            elif cards_visited:
                bench_slots = layout.slots_of(CARD_BENCH_ID)
                if not bench_slots or bench_slots[0] > 6:
                    self.building_list_enter()

            for bid in list(building_entries):
                if layout.known_absent(bid):
                    unavailable_buildings.add(bid)
            remaining = {bid: b for bid, (b, _) in building_entries.items() if bid not in unavailable_buildings}

            max_seen = 0
            at_bottom = False
            steps = 0
            while remaining and steps < 20:
                steps += 1
                found, anchors = self.building_view_scan(targets=list(remaining.values()), layout=layout)
                for num, _ in anchors:
                    max_seen = max(max_seen, num)
                for b, tile, slot_no in found:
                    max_seen = max(max_seen, slot_no)
                    entries = building_entries[b.id][1]
                    saddle_args = (
                        (saddle_record, owned_kibos, home_level, reserve_fn)
                        if b.id in saddle_building_ids and saddle_record is not None else None
                    )
                    kwargs = {'saddle_args': saddle_args} if saddle_args is not None else {}
                    busy = self.produce_building(
                        b, entries, conf.MaterialReserve, stock,
                        queued=queued, tile=tile, reset_list=False, p1_unstarted=p1_unstarted,
                        **kwargs,
                    )
                    finish += busy
                    if busy:
                        busy_buildings.add(b.id)
                    remaining.pop(b.id, None)
                    if remaining and len(found) > 1:
                        break
                else:
                    if not remaining:
                        break
                    if not self.building_scroll_down_to_next():
                        at_bottom = True
                        break
            if at_bottom:
                if max_seen > 0 and layout.slots:
                    layout.mark_scanned(layout.slots, max_seen=max_seen)
                layout.mark_absent(remaining.keys())
                unavailable_buildings.update(remaining.keys())
            layout.save()

        if guide:
            for_goods = reserve_fn()
            if card_plan is not None:
                for key, count in card_plan.make.items():
                    for_goods[key] = for_goods.get(key, 0) + count
            finish += self.produce_guide_goods(layout, for_goods, busy_buildings, conf.MaterialReserve)

        short = compute_gather_short(
            p1_order_need=p1['order_need'],
            p1_order_have=p1['order_have'],
            p1_extra_make=p1['extra_make'],
            p2_cards_missing=card_plan.targets if card_plan is not None else {},
            stock=stock,
            queued=queued,
            reserve=conf.MaterialReserve,
            unavailable_buildings=unavailable_buildings,
            busy_buildings=busy_buildings,
        )
        logger.attr('OrderShort', {f'{t}:{i}': n for (t, i), n in sorted(short.items())})
        if self.home_needs is not None:
            self.home_needs.update(short)
        # what the next plan starts from: the cards read, what the rows make, the counts of the board
        seen = {k: max(n, 0) + queued.get(k, 0) for k, n in stock.items()}
        seen.update(board_stock(board))
        record.update(seen)
        record.save()
        logger.attr('ProduceFinish', finish)
        return finish
