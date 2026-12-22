"""
Bill calculation, stock reserve protection, allocation, and downstream consumer
exports (`card_floors`, `shop_wants`, `egg_priority`, `catch_queue`, `farm_hints`)
for KiboPlanner (`奇波捕捉养成规划`).
"""
from typing import Dict, List, Optional, Tuple

from tasks.codex.keywords import EggHatch
from tasks.home.cards import tier_candidates
from tasks.kibo.card import CARDS
from tasks.kibo.keywords import KiboSpecies
from tasks.planner.model import FRUIT, UNI
from tasks.shop.keywords import ShopGoods

from . import catalog
from .model import KiboBillRow, KiboGoal, KiboPlan

# Safety ban: items never planned for shop purchase or crafting
SHOP_BANNED_ITEMS = {
    catalog.FIXED_RAINBOW_CARD_ID,
}


def build_stock_pool(
    planner_stock: Optional[Dict[tuple, int]] = None,
    raw_counts: Optional[Dict[tuple, int]] = None,
    fruit_reserve: int = 0,
    uni_reserve: int = 0,
) -> Dict[tuple, int]:
    """
    Build available post-reserve resource pool without double-subtracting reserves.

    - `planner_stock` (`Plan.stock` from `<config>.planner.json`) ALREADY had
      `FruitReserve` and `UniReserve` subtracted by `Planner.planner_stock()`,
      so it is copied directly (clamped >= 0).
    - `raw_counts` (optional raw item counts, e.g. from custom scans or tests) has
      `fruit_reserve * smallest_fruit_exp` / `uni_reserve` deducted here.
    """
    pool: Dict[tuple, int] = {}
    if planner_stock:
        for key, amount in planner_stock.items():
            if amount > 0:
                pool[tuple(key)] = int(amount)

    if raw_counts:
        for key, amount in raw_counts.items():
            key = tuple(key)
            val = int(amount)
            if key == UNI:
                val = max(val - max(uni_reserve, 0), 0)
            elif key == FRUIT:
                # If raw exp passed with fruit_reserve, preserve at least fruit_reserve * 100 exp worth
                val = max(val - max(fruit_reserve, 0) * 100, 0)
            if val > 0:
                pool[key] = pool.get(key, 0) + val
    return pool


def card_stock_by_tier(
    card_counts: Optional[Dict[int, int]], reserve: int = 0
) -> Tuple[Dict[str, int], Dict[str, int]]:
    """
    Aggregate card counts (`{card_item_id: count}`) into HomeProduce tiers (`basic`, `blue`, `boss`).

    Returns:
        (raw_by_tier, net_by_tier) where `net_by_tier` protects `reserve` (`KiboCatch.CardReserve`).
    """
    raw = {'basic': 0, 'blue': 0, 'boss': 0}
    if card_counts:
        item_to_tier: Dict[int, str] = {}
        for card in CARDS:
            tier = catalog.COLOUR_TO_TIER.get(card.colour)
            if tier and card.item:
                item_to_tier[card.item] = tier
        for tier_name in raw:
            for recipe in tier_candidates(tier_name):
                if recipe.output:
                    item_to_tier.setdefault(recipe.output[1], tier_name)

        for key, count in card_counts.items():
            item_id = key[1] if isinstance(key, tuple) else int(key)
            tier = item_to_tier.get(item_id)
            if tier and count > 0:
                raw[tier] += int(count)

    # Protect `reserve` across tiers where cards exist or are expected
    net = {tier: max(count - max(reserve, 0), 0) for tier, count in raw.items()}
    return raw, net


def goal_bill(goal: KiboGoal, player_level: int = 0) -> Dict[tuple, int]:
    """
    Compute full item needs for a single `KiboGoal`.
    """
    needs: Dict[tuple, int] = {}
    species_id = goal.species_id
    cap = catalog.kibo_level_cap(player_level)

    def add_all(items: Dict[tuple, int]):
        for k, v in items.items():
            if v > 0:
                needs[k] = needs.get(k, 0) + int(v)

    if goal.kind == 'combat_build':
        target_lv = min(goal.target_level or cap, cap)
        add_all(catalog.exp_cost(max(1, goal.current_level), max(0, goal.current_exp), target_lv))

        # Evolution stones when upgrading from pre-evolution stage
        if species_id > 0:
            if goal.current_species_id > 0:
                evo_from = goal.current_species_id
            else:
                evo_from = goal.routes[0].species_id if goal.routes else 0
            if evo_from and evo_from != species_id:
                add_all(catalog.evolution_cost(species_id, from_species_id=evo_from))

            # StarSoul upgrade costs gated by level cap & optional max_nodes
            max_nodes = goal.target_starsoul or None
            ss = catalog.starsoul_cost(species_id, level_cap=target_lv, max_nodes=max_nodes)
            if goal.owned_echoes > 0:
                sp = KiboSpecies.instances.get(species_id)
                if sp and sp.starsoul_item:
                    echo_key = ('common_item', sp.starsoul_item)
                    if echo_key in ss:
                        ss[echo_key] = max(ss[echo_key] - goal.owned_echoes, 0)
                        if ss[echo_key] == 0:
                            del ss[echo_key]
            add_all(ss)

            # Sparring supply budget only (`1760000 潜能训练补给`, ZERO training sacrifice)
            if goal.train_attempts > 0:
                add_all(catalog.train_supply_cost(species_id, attempts=goal.train_attempts, recommend=True))

            if goal.target_potential > 1:
                add_all(catalog.potential_fruit_cost(species_id, target_level=goal.target_potential))

    elif goal.kind == 'labour_build':
        # Optional light level-up + evolution if pre-evo caught
        if goal.target_level > goal.current_level:
            target_lv = min(goal.target_level, cap)
            add_all(catalog.exp_cost(max(1, goal.current_level), max(0, goal.current_exp), target_lv))
        if goal.routes:
            evo_from = goal.routes[0].species_id
            if evo_from and evo_from != species_id:
                add_all(catalog.evolution_cost(species_id, from_species_id=evo_from))

    elif goal.kind == 'factor_farm':
        # Direct farming (e.g. Boss `森彩灵蝶` x10) consumes cards and optional sparring supply budget
        if goal.train_attempts > 0:
            add_all(catalog.train_supply_cost(species_id, attempts=goal.train_attempts, recommend=True))

    elif goal.kind == 'codex':
        # Pure collection goal: cards / eggs only, zero growth material waste
        pass

    goal.needs = needs
    return needs


def _is_purchasable_wanted(item_key_tuple: tuple) -> bool:
    table, ident = item_key_tuple
    if table != 'common_item':
        return False
    if ident in SHOP_BANNED_ITEMS:
        return False
    if (
        499000 <= ident < 500000
        or ident == catalog.SUPPLY_ITEM_ID
        or 1720001 <= ident <= 1720004
        or ident == catalog.SELECT_EGG_ITEM_ID
        or ident == 2300000
    ):
        return any(
            g.limit > 0 and g.item and g.item[0] == table and g.item[1] == ident
            for g in ShopGoods.instances.values()
        )
    return False


def _compute_card_floors(
    goals: List[KiboGoal],
    card_reserve: int,
) -> Dict[str, int]:
    """
    Compute required minimum starlink card inventory floor per tier (`basic`, `blue`, `boss`).
    If any goal needs cards of a tier, floor = expected throws across those goals + `card_reserve`.
    Returns `{tier: floor}` (omitting tiers with 0 demand unless already active, always protecting `card_reserve`).
    """
    needed_by_tier = {'basic': 0, 'blue': 0, 'boss': 0}
    for goal in goals:
        if goal.remaining <= 0 or goal.cards_needed <= 0:
            continue
        tier = goal.card_tier or 'basic'
        if tier in needed_by_tier:
            needed_by_tier[tier] += goal.cards_needed

    floors: Dict[str, int] = {}
    for tier, amount in needed_by_tier.items():
        if amount > 0:
            floors[tier] = amount + max(card_reserve, 0)
    return floors


def _compute_egg_priority(goals: List[KiboGoal]) -> Dict[int, float]:
    """
    Score `egg_id -> priority bonus` for `HomeHatch` and `Shop` egg ranking.
    Includes selectable eggs (`50001001..50001011`) and shop eggs (`502017`, `40003007..12`).
    """
    scores: Dict[int, float] = {}
    for idx, goal in enumerate(goals):
        if goal.remaining <= 0:
            continue
        if goal.route_source in ('boss_only', 'wild_only'):
            continue
        chain_ids = {s.id for s in catalog.family_chain(goal.species_id)} | {goal.species_id}
        weight = max(1.0, float(goal.weight) / (1.0 + 0.25 * idx))
        for hatch in EggHatch.instances.values():
            if not hatch.species:
                continue
            overlap = sum(1 for sid in hatch.species if sid in chain_ids)
            if overlap > 0:
                sure_mul = 1.5 if hatch.sure else 0.8
                bonus = round(weight * sure_mul * (overlap / len(hatch.species)) * 10.0, 2)
                if bonus > 0:
                    scores[hatch.egg] = round(scores.get(hatch.egg, 0.0) + bonus, 2)
    return scores


def _build_catch_queue(goals: List[KiboGoal]) -> List[dict]:
    queue = []
    for goal in goals:
        # 孵蛋 only: nothing to go out for
        if goal.remaining <= 0 or goal.route_source == 'egg_only':
            continue
        queue.append(
            {
                'goal_id': goal.goal_id,
                'kind': goal.kind,
                'species_id': goal.species_id,
                'species_name': goal.species_name,
                'count': goal.remaining,
                'route_source': goal.route_source,
                'card_tier': goal.card_tier,
                'cards_needed': goal.cards_needed,
                'dna_filter': '|'.join(goal.target_dna),
                'routes': [
                    {
                        'kind': r.kind,
                        'species_id': r.species_id,
                        'plane_id': r.plane_id,
                        'position': list(r.position),
                        'boss_id': r.boss_id,
                        'boss_name': r.boss_name,
                        'egg_id': r.egg_id,
                        'shop_id': r.shop_id,
                        'good_id': r.good_id,
                        'reborn_seconds': r.reborn_seconds,
                        'unlocked': r.unlocked,
                    }
                    for r in goal.routes[:5]
                ],
            }
        )
    return queue


def allocate_plan(
    goals: List[KiboGoal],
    stock_pool: Dict[tuple, int],
    card_counts: Optional[Dict[int, int]] = None,
    card_reserve: int = 5,
    player_level: int = 0,
    mode: str = 'auto',
    now: int = 0,
    warnings: Optional[List[str]] = None,
) -> KiboPlan:
    """
    Compute per-goal bills, allocate `stock_pool` in goal priority order,
    and publish `card_floors`, `shop_wants`, `egg_priority`, `catch_queue`, and `farm_hints`.
    """
    remaining_pool = dict(stock_pool)
    raw_cards, net_cards = card_stock_by_tier(card_counts, reserve=card_reserve)

    # First pass: compute bills & allocate stock sequentially
    item_need: Dict[tuple, int] = {}
    item_allocated: Dict[tuple, int] = {}
    for goal in goals:
        needs = goal_bill(goal, player_level=player_level)
        for item_key_t, amount in needs.items():
            item_need[item_key_t] = item_need.get(item_key_t, 0) + amount
            avail = remaining_pool.get(item_key_t, 0)
            used = min(avail, amount)
            remaining_pool[item_key_t] = avail - used
            item_allocated[item_key_t] = item_allocated.get(item_key_t, 0) + used

    rows: List[KiboBillRow] = []
    for item_key_t, need in sorted(item_need.items(), key=lambda kv: (-kv[1], kv[0])):
        have = stock_pool.get(item_key_t, 0)
        alloc = item_allocated.get(item_key_t, 0)
        short = max(need - alloc, 0)
        rows.append(
            KiboBillRow(
                item=item_key_t,
                have=have,
                need=need,
                short=short,
                eta=-1.0 if short > 0 else 0.0,
                sources=catalog.shop_sources_for_item(item_key_t),
            )
        )

    card_floors = _compute_card_floors(goals, card_reserve=card_reserve)
    egg_priority = _compute_egg_priority(goals)

    shop_wants: Dict[int, int] = {}
    for row in rows:
        if row.short > 0 and _is_purchasable_wanted(row.item):
            shop_wants[row.item[1]] = row.short

    # If any goal targets selectable恒光 eggs in shop 504, mark 1600050 wanted too
    select_eggs = set(catalog.selectable_egg_ids())
    for egg_id, bonus in egg_priority.items():
        if egg_id in select_eggs and bonus > 0:
            shop_wants[catalog.SELECT_EGG_ITEM_ID] = max(
                shop_wants.get(catalog.SELECT_EGG_ITEM_ID, 0),
                int(round(bonus)),
            )

    fruit_short = max(item_need.get(FRUIT, 0) - stock_pool.get(FRUIT, 0), 0)
    farm_hints = {
        'fruit_deficit': fruit_short,
        'card_stock_raw': raw_cards,
        'card_stock_net': net_cards,
        'card_reserve': card_reserve,
    }

    return KiboPlan(
        time=now,
        mode=mode,
        player_level=player_level,
        level_cap=catalog.kibo_level_cap(player_level),
        goals=list(goals),
        rows=rows,
        stock=dict(stock_pool),
        card_floors=card_floors,
        shop_wants=shop_wants,
        egg_priority=egg_priority,
        catch_queue=_build_catch_queue(goals),
        farm_hints=farm_hints,
        warnings=list(warnings or ()),
    )
