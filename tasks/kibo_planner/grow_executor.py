"""
KiboGrow Execution Planner & Safe DNA Mutation Stop-Guard.

Builds ordered, reserve-safe upgrade plans (`evolve_rank`, `upgrade_starsoul`,
`upgrade_talent`, `train_potential`) backed strictly by extracted game tables
(`pet_rank`, `pet_starsoul`, `pet_train`, `pet_talent_upgrade` via `tasks.kibo.keywords`),
and enforces an ironclad DNA mutation guard (`evaluate_mutation_result`) that:
- Strictly blocks auto-confirming any mutation that would overwrite a gold gene or target gene.
- Immediately sends a OnePush reminder (`module.notify.send`) when a desired target gene rolls.
"""
import math
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple, Union


import module.notify as apc_notify
from tasks.kibo.keywords import (
    KiboDna,
    KiboPotential,
    KiboSpecies,
    KiboStarSoul,
    KiboTrainCost,
)
from tasks.planner.model import FRUIT, UNI, item_amount, item_key

from . import catalog

# Default KiboDna rarity threshold for auto-detected gold genes (5 = 卓越, 6 = 传说特殊因子)
DEFAULT_GOLD_DNA_MIN_RARITY = 5
# Safety ban: items never consumed by automatic growth execution
BANNED_CONSUME_ITEMS = frozenset({catalog.FIXED_RAINBOW_CARD_ID})

GeneInput = Union[int, str, KiboDna]


@dataclass
class CraftingReserves:
    """
    Core crafting & account resource reserves that automatic Kibo growth MUST NEVER breach.

    Keys in `item_reserves` may be `(table, item_id)` tuples (e.g. `('common_item', 499002)`,
    `('currency', 2)`) or bare integer `common_item` IDs.
    """
    uni_reserve: int = 100_000
    fruit_reserve: int = 0
    item_reserves: Dict[Union[tuple, int], int] = field(default_factory=dict)
    banned_items: Set[int] = field(default_factory=lambda: set(BANNED_CONSUME_ITEMS))

    def normalized_floor(self) -> Dict[tuple, int]:
        floor: Dict[tuple, int] = {}
        if self.uni_reserve > 0:
            floor[UNI] = int(self.uni_reserve)
        if self.fruit_reserve > 0:
            floor[FRUIT] = int(self.fruit_reserve)
        for key, amount in self.item_reserves.items():
            amt = max(int(amount), 0)
            if amt <= 0:
                continue
            norm = _normalize_item_key(key)
            floor[norm] = max(floor.get(norm, 0), amt)
        return floor


@dataclass
class KiboState:
    """Current progression snapshot and upgrade targets for one Kibo."""
    species_id: int
    level: int = 1
    starsoul_node: int = 0  # Number of StarSoul nodes already unlocked (0..21)
    potential_level: int = 1  # Current sparring/potential tier for `pet_train` (1..8)
    talent_levels: Dict[int, int] = field(default_factory=dict)  # attr_id or KiboPotential.id -> level (1..9)
    genes: Tuple[GeneInput, ...] = ()
    target_species_id: int = 0
    target_starsoul_node: int = 21
    target_talent_level: int = 5
    train_attempts: int = 0
    recommend_train: bool = True
    name: str = ''


@dataclass(frozen=True)
class GrowAction:
    """One atomic, reserve-checked upgrade step in an execution plan."""
    kind: str  # 'evolve_rank' | 'upgrade_starsoul' | 'upgrade_talent' | 'train_potential'
    priority: int
    species_id: int
    target_id: int
    description: str
    cost: Dict[tuple, int]
    expected_gain: Dict[str, Any] = field(default_factory=dict)
    executable: bool = True
    blocked_reason: str = ''


@dataclass
class GrowExecutionPlan:
    """Ordered KiboGrow execution plan guaranteed to respect all core crafting reserves."""
    species_id: int
    final_species_id: int
    actions: List[GrowAction] = field(default_factory=list)
    blocked_actions: List[GrowAction] = field(default_factory=list)
    remaining_inventory: Dict[tuple, int] = field(default_factory=dict)
    reserved_floor: Dict[tuple, int] = field(default_factory=dict)
    total_cost: Dict[tuple, int] = field(default_factory=dict)

    @property
    def action_kinds(self) -> List[str]:
        return [a.kind for a in self.actions]


@dataclass(frozen=True)
class MutationGuardResult:
    """Decision emitted by the Safe DNA Mutation Stop-Guard."""
    decision: str  # 'block_overwrite' | 'target_rolled' | 'allow_confirm' | 'no_change'
    allow_auto_confirm: bool
    stop_mutation_loop: bool
    blocked: bool
    target_hit: bool
    notified: bool
    overwritten_gold_genes: Tuple[str, ...] = ()
    overwritten_target_genes: Tuple[str, ...] = ()
    rolled_target_genes: Tuple[str, ...] = ()
    lost_genes: Tuple[str, ...] = ()
    gained_genes: Tuple[str, ...] = ()
    grade_delta: int = 0
    reason: str = ''


def _normalize_item_key(key: Union[tuple, int, str]) -> tuple:
    if isinstance(key, tuple):
        if len(key) >= 2:
            return (str(key[0]), int(key[1]))
        raise ValueError(f'Invalid item key tuple: {key!r}')
    if isinstance(key, int):
        return ('common_item', int(key))
    if isinstance(key, str) and ':' in key:
        table, ident = key.split(':', 1)
        return (table, int(ident))
    raise ValueError(f'Unsupported item key: {key!r}')


def _normalize_inventory(inventory: Optional[Dict[Any, int]]) -> Dict[tuple, int]:
    out: Dict[tuple, int] = {}
    if not inventory:
        return out
    for key, val in inventory.items():
        amt = int(val)
        if amt <= 0:
            continue
        norm = _normalize_item_key(key)
        out[norm] = out.get(norm, 0) + amt
    return out


def _check_cost_affordable(
    cost: Dict[tuple, int],
    raw_inv: Dict[tuple, int],
    floor: Dict[tuple, int],
    banned_items: Set[int],
) -> Tuple[bool, str]:
    """
    Verify that spending `cost` leaves every item at or above its reserve `floor`
    and never consumes any banned item (`1000091`).
    """
    for key, amt in cost.items():
        if amt <= 0:
            continue
        table, ident = key
        if table == 'common_item' and ident in banned_items:
            return False, f'banned_item:{ident}'
        have = raw_inv.get(key, 0)
        reserve = floor.get(key, 0)
        spendable = max(have - reserve, 0)
        if spendable < amt:
            name = catalog.item_display_name(key)
            if have >= amt and reserve > 0:
                return False, f'reserve_protected:{name}(have={have},need={amt},reserve={reserve})'
            return False, f'insufficient:{name}(spendable={spendable},need={amt})'
    return True, ''


def _deduct_cost(cost: Dict[tuple, int], raw_inv: Dict[tuple, int], total_cost: Dict[tuple, int]):
    for key, amt in cost.items():
        if amt <= 0:
            continue
        raw_inv[key] = raw_inv.get(key, 0) - amt
        total_cost[key] = total_cost.get(key, 0) + amt


def _train_upgrade_probability(rarity: int, current_level: int) -> float:
    """
    Exact upgrade probability from `pet_train.json` (`KiboTrainCost.levels`) for rolling
    strictly above `current_level` (1-indexed potential tier).
    """
    row = KiboTrainCost.instances.get(int(rarity))
    if row is None:
        return 0.0
    level_row = next((lv for lv in row.levels if lv.level == int(current_level)), None)
    if level_row is None or not level_row.weights:
        return 0.0
    total = sum(level_row.weights)
    if total <= 0:
        return 0.0
    # weights[i] corresponds to rolling tier (i + 1); strictly higher tiers start at index `current_level`
    higher = sum(level_row.weights[max(0, int(current_level)):])
    return round(higher / total, 4)


def _resolve_potential_dims(species: KiboSpecies, talent_levels: Dict[int, int]) -> List[KiboPotential]:
    """Order `KiboPotential` dimensions with the species' recommended attributes first."""
    all_pots = sorted(KiboPotential.instances.values(), key=lambda p: (p.order, p.id))
    recommended_attrs = set(species.attr_recommend or ())
    if not recommended_attrs and talent_levels:
        return [p for p in all_pots if p.attribute in talent_levels or p.id in talent_levels] or all_pots[:2]
    rec = [p for p in all_pots if p.attribute in recommended_attrs]
    return rec if rec else all_pots[:2]


def _current_talent_level(pot: KiboPotential, talent_levels: Dict[int, int]) -> int:
    if pot.attribute in talent_levels:
        return max(1, int(talent_levels[pot.attribute]))
    if pot.id in talent_levels:
        return max(1, int(talent_levels[pot.id]))
    return 1


def plan_kibo_grow_actions(
    state: KiboState,
    inventory: Optional[Dict[Any, int]],
    reserves: Optional[CraftingReserves] = None,
    *,
    player_level: int = 0,
    include_blocked: bool = True,
) -> GrowExecutionPlan:
    """
    Compute ordered upgrade actions (`evolve_rank`, `upgrade_starsoul`, `upgrade_talent`,
    `train_potential`) for `state` against `inventory`, strictly protecting `reserves`.

    Execution priority order:
    1. `evolve_rank` (pet_rank): rank/species evolution when level & breakthrough items suffice.
    2. `upgrade_starsoul` (pet_starsoul): sequential StarSoul nodes unlocked at current level.
    3. `upgrade_talent` (pet_talent_upgrade): recommended potential dimensions via 潜能果实.
    4. `train_potential` (pet_train / pet_train_cost): sparring supply budget (`1760000`) ONLY;
       never schedules kibo fodder/release.
    """
    res = reserves if reserves is not None else CraftingReserves()
    floor = res.normalized_floor()
    raw_inv = _normalize_inventory(inventory)
    total_cost: Dict[tuple, int] = {}
    actions: List[GrowAction] = []
    blocked: List[GrowAction] = []

    species = KiboSpecies.instances.get(int(state.species_id))
    if species is None:
        return GrowExecutionPlan(
            species_id=int(state.species_id),
            final_species_id=int(state.species_id),
            remaining_inventory=raw_inv,
            reserved_floor=floor,
        )

    effective_level = int(state.level)
    if player_level > 0:
        effective_level = min(effective_level, catalog.kibo_level_cap(player_level))

    cur_species = species

    # ------------------------------------------------------------------
    # 1. evolve_rank (pet_rank)
    # ------------------------------------------------------------------
    chain = catalog.family_chain(cur_species.id)
    if chain:
        chain_ids = [s.id for s in chain]
        start_idx = chain_ids.index(cur_species.id)
        if state.target_species_id and state.target_species_id in chain_ids:
            end_idx = chain_ids.index(state.target_species_id)
        else:
            end_idx = len(chain) - 1

        for idx in range(start_idx, end_idx):
            stage = chain[idx]
            nxt = chain[idx + 1]
            cost: Dict[tuple, int] = {}
            for ref in stage.evo_items:
                k = item_key(ref)
                amt = item_amount(ref)
                if amt > 0:
                    cost[k] = cost.get(k, 0) + amt

            if effective_level < stage.evo_level_need:
                if include_blocked:
                    blocked.append(
                        GrowAction(
                            kind='evolve_rank',
                            priority=10,
                            species_id=stage.id,
                            target_id=nxt.id,
                            description=f'进化 {stage.cn} -> {nxt.cn} (需 Lv.{stage.evo_level_need})',
                            cost=cost,
                            expected_gain={'next_species': nxt.id, 'level_need': stage.evo_level_need},
                            executable=False,
                            blocked_reason=f'level_required:{effective_level}<{stage.evo_level_need}',
                        )
                    )
                break

            ok, reason = _check_cost_affordable(cost, raw_inv, floor, res.banned_items)
            if not ok:
                if include_blocked:
                    blocked.append(
                        GrowAction(
                            kind='evolve_rank',
                            priority=10,
                            species_id=stage.id,
                            target_id=nxt.id,
                            description=f'进化 {stage.cn} -> {nxt.cn}',
                            cost=cost,
                            expected_gain={'next_species': nxt.id, 'level_need': stage.evo_level_need},
                            executable=False,
                            blocked_reason=reason,
                        )
                    )
                break

            _deduct_cost(cost, raw_inv, total_cost)
            actions.append(
                GrowAction(
                    kind='evolve_rank',
                    priority=10,
                    species_id=stage.id,
                    target_id=nxt.id,
                    description=f'进化 {stage.cn} -> {nxt.cn}',
                    cost=cost,
                    expected_gain={'next_species': nxt.id, 'next_name': nxt.cn, 'level_need': stage.evo_level_need},
                    executable=True,
                )
            )
            cur_species = nxt

    # ------------------------------------------------------------------
    # 2. upgrade_starsoul (pet_starsoul)
    # ------------------------------------------------------------------
    track = KiboStarSoul.instances.get(cur_species.starsoul_id) if cur_species.starsoul_id else None
    if track is not None and state.target_starsoul_node > state.starsoul_node:
        start_node = max(0, int(state.starsoul_node))
        end_node = min(int(state.target_starsoul_node), len(track.nodes))
        for node_idx in range(start_node, end_node):
            node = track.nodes[node_idx]
            cost = {}
            for ref in node.cost:
                k = item_key(ref)
                amt = item_amount(ref)
                if amt > 0:
                    cost[k] = cost.get(k, 0) + amt
            if node.echo_count > 0 and cur_species.starsoul_item:
                echo_key = ('common_item', cur_species.starsoul_item)
                cost[echo_key] = cost.get(echo_key, 0) + int(node.echo_count)

            if effective_level < node.unlock_level:
                if include_blocked:
                    blocked.append(
                        GrowAction(
                            kind='upgrade_starsoul',
                            priority=20,
                            species_id=cur_species.id,
                            target_id=node.id,
                            description=f'星魂阶段{node.group}节点{node.node} (需 Lv.{node.unlock_level})',
                            cost=cost,
                            expected_gain={
                                'group': node.group,
                                'node': node.node,
                                'skill_gain': node.skill_gain,
                                'unlock_level': node.unlock_level,
                            },
                            executable=False,
                            blocked_reason=f'level_required:{effective_level}<{node.unlock_level}',
                        )
                    )
                break

            ok, reason = _check_cost_affordable(cost, raw_inv, floor, res.banned_items)
            if not ok:
                if include_blocked:
                    blocked.append(
                        GrowAction(
                            kind='upgrade_starsoul',
                            priority=20,
                            species_id=cur_species.id,
                            target_id=node.id,
                            description=f'星魂阶段{node.group}节点{node.node}',
                            cost=cost,
                            expected_gain={
                                'group': node.group,
                                'node': node.node,
                                'skill_gain': node.skill_gain,
                                'attributes': node.attributes,
                            },
                            executable=False,
                            blocked_reason=reason,
                        )
                    )
                break

            _deduct_cost(cost, raw_inv, total_cost)
            actions.append(
                GrowAction(
                    kind='upgrade_starsoul',
                    priority=20,
                    species_id=cur_species.id,
                    target_id=node.id,
                    description=f'星魂阶段{node.group}节点{node.node}',
                    cost=cost,
                    expected_gain={
                        'group': node.group,
                        'node': node.node,
                        'skill_gain': node.skill_gain,
                        'attributes': node.attributes,
                    },
                    executable=True,
                )
            )

    # ------------------------------------------------------------------
    # 3. upgrade_talent (pet_talent_upgrade / KiboPotential)
    # ------------------------------------------------------------------
    if state.target_talent_level > 1:
        pots = _resolve_potential_dims(cur_species, state.talent_levels)
        for pot in pots:
            if not pot.fruit_item or pot.fruit_exp <= 0:
                continue
            cur_lv = _current_talent_level(pot, state.talent_levels)
            max_lv = max((lv.level for lv in pot.levels), default=9)
            target_lv = min(int(state.target_talent_level), max_lv)
            by_level = {lv.level: lv for lv in pot.levels}
            while cur_lv < target_lv:
                lv_row = by_level.get(cur_lv)
                if lv_row is None or lv_row.next_exp <= 0:
                    break
                fruits_needed = int(math.ceil(lv_row.next_exp / pot.fruit_exp))
                cost = {('common_item', pot.fruit_item): fruits_needed}
                ok, reason = _check_cost_affordable(cost, raw_inv, floor, res.banned_items)
                if not ok:
                    if include_blocked:
                        blocked.append(
                            GrowAction(
                                kind='upgrade_talent',
                                priority=30,
                                species_id=cur_species.id,
                                target_id=pot.attribute,
                                description=f'天赋潜能 {pot.cn} Lv.{cur_lv}->{cur_lv + 1}',
                                cost=cost,
                                expected_gain={
                                    'attr_id': pot.attribute,
                                    'attr_name': pot.cn,
                                    'from_level': cur_lv,
                                    'to_level': cur_lv + 1,
                                    'next_attr_val': lv_row.next_value,
                                },
                                executable=False,
                                blocked_reason=reason,
                            )
                        )
                    break

                _deduct_cost(cost, raw_inv, total_cost)
                actions.append(
                    GrowAction(
                        kind='upgrade_talent',
                        priority=30,
                        species_id=cur_species.id,
                        target_id=pot.attribute,
                        description=f'天赋潜能 {pot.cn} Lv.{cur_lv}->{cur_lv + 1}',
                        cost=cost,
                        expected_gain={
                            'attr_id': pot.attribute,
                            'attr_name': pot.cn,
                            'from_level': cur_lv,
                            'to_level': cur_lv + 1,
                            'next_attr_val': lv_row.next_value,
                        },
                        executable=True,
                    )
                )
                cur_lv += 1

    # ------------------------------------------------------------------
    # 4. train_potential (pet_train / pet_train_cost)
    # ------------------------------------------------------------------
    if state.train_attempts > 0 and cur_species.rarity > 0:
        per_attempt_cost = catalog.train_supply_cost(
            cur_species.id, attempts=1, recommend=state.recommend_train
        )
        prob = _train_upgrade_probability(cur_species.rarity, state.potential_level)
        if per_attempt_cost and prob > 0:
            for attempt in range(1, int(state.train_attempts) + 1):
                ok, reason = _check_cost_affordable(per_attempt_cost, raw_inv, floor, res.banned_items)
                if not ok:
                    if include_blocked:
                        blocked.append(
                            GrowAction(
                                kind='train_potential',
                                priority=40,
                                species_id=cur_species.id,
                                target_id=int(state.potential_level),
                                description=f'潜能特训 #{attempt} (当前Lv.{state.potential_level})',
                                cost=dict(per_attempt_cost),
                                expected_gain={'upgrade_prob': prob, 'attempt': attempt},
                                executable=False,
                                blocked_reason=reason,
                            )
                        )
                    break

                _deduct_cost(per_attempt_cost, raw_inv, total_cost)
                actions.append(
                    GrowAction(
                        kind='train_potential',
                        priority=40,
                        species_id=cur_species.id,
                        target_id=int(state.potential_level),
                        description=f'潜能特训 #{attempt} (当前Lv.{state.potential_level})',
                        cost=dict(per_attempt_cost),
                        expected_gain={'upgrade_prob': prob, 'attempt': attempt},
                        executable=True,
                    )
                )
        elif state.train_attempts > 0 and prob <= 0 and include_blocked:
            blocked.append(
                GrowAction(
                    kind='train_potential',
                    priority=40,
                    species_id=cur_species.id,
                    target_id=int(state.potential_level),
                    description=f'潜能特训 (当前Lv.{state.potential_level}已满级)',
                    cost={},
                    expected_gain={'upgrade_prob': 0.0},
                    executable=False,
                    blocked_reason='already_max_potential_tier',
                )
            )

    return GrowExecutionPlan(
        species_id=int(state.species_id),
        final_species_id=cur_species.id,
        actions=actions,
        blocked_actions=blocked,
        remaining_inventory=raw_inv,
        reserved_floor=floor,
        total_cost=total_cost,
    )


# ---------------------------------------------------------------------------
# Safe DNA Mutation Stop-Guard
# ---------------------------------------------------------------------------

def default_gold_genes(min_rarity: int = DEFAULT_GOLD_DNA_MIN_RARITY) -> Set[int]:
    """Return all `KiboDna` IDs with `rarity >= min_rarity` (5 = 卓越, 6 = 传说金词条)."""
    return {d.id for d in KiboDna.instances.values() if d.rarity >= int(min_rarity)}


def _canonicalize_gene(gene: GeneInput) -> Tuple[Union[int, str], str, int]:
    """
    Normalize a DNA gene reference (`int` id, `KiboDna`, `KiboDna_*` name, or Chinese text)
    into `(canonical_key, display_name, grade_score)`.
    """
    if isinstance(gene, KiboDna):
        return gene.id, gene.cn or gene.name, int(gene.grade_score)
    if isinstance(gene, int):
        dna = KiboDna.instances.get(gene)
        if dna is not None:
            return dna.id, dna.cn or dna.name, int(dna.grade_score)
        return gene, str(gene), 0
    text = str(gene).strip()
    if text.isdigit():
        gid = int(text)
        dna = KiboDna.instances.get(gid)
        if dna is not None:
            return dna.id, dna.cn or dna.name, int(dna.grade_score)
        return gid, text, 0
    if text.startswith('KiboDna_'):
        dna = KiboDna.find_or_none(text)
        if dna is not None:
            return dna.id, dna.cn or dna.name, int(dna.grade_score)
    for dna in KiboDna.instances.values():
        if dna.cn == text:
            return dna.id, dna.cn, int(dna.grade_score)
    return text, text, 0


def _gene_set_keys(genes: Optional[Iterable[GeneInput]]) -> Set[Union[int, str]]:
    if genes is None:
        return set()
    return {_canonicalize_gene(g)[0] for g in genes}


def evaluate_mutation_result(
    before_genes: Sequence[GeneInput],
    after_genes: Sequence[GeneInput],
    target_genes: Iterable[GeneInput] = (),
    gold_genes: Optional[Iterable[GeneInput]] = None,
    *,
    notify_config: Any = None,
    kibo_name: str = '',
) -> MutationGuardResult:
    """
    Safe DNA Mutation Stop-Guard.

    Invariants:
    1. NEVER auto-confirms a mutation that would overwrite ANY gold gene or target gene
       (`allow_auto_confirm=False`, `blocked=True`, `decision='block_overwrite'`).
    2. When a desired target gene rolls into `after_genes`, triggers an immediate OnePush
       reminder via `module.notify.send(...)` and sets `stop_mutation_loop=True`
       so the player is notified at once and further blind rolling halts.
    3. When `gold_genes` is `None`, automatically protects all `KiboDna` factors with
       `rarity >= 5` (`卓越` / `传说`). Pass an explicit collection to override the gold set.
    """
    before_norm = [_canonicalize_gene(g) for g in before_genes]
    after_norm = [_canonicalize_gene(g) for g in after_genes]

    before_counts = Counter(k for k, _, _ in before_norm)
    after_counts = Counter(k for k, _, _ in after_norm)

    display_map: Dict[Union[int, str], str] = {}
    for k, disp, _ in before_norm + after_norm:
        display_map.setdefault(k, disp)

    lost_keys: List[Union[int, str]] = []
    for k, cnt in before_counts.items():
        diff = cnt - after_counts.get(k, 0)
        if diff > 0:
            lost_keys.extend([k] * diff)

    gained_keys: List[Union[int, str]] = []
    for k, cnt in after_counts.items():
        diff = cnt - before_counts.get(k, 0)
        if diff > 0:
            gained_keys.extend([k] * diff)

    target_set = _gene_set_keys(target_genes)
    if gold_genes is None:
        gold_set: Set[Union[int, str]] = set(default_gold_genes())
    else:
        gold_set = _gene_set_keys(gold_genes)

    overwritten_gold = tuple(display_map[k] for k in lost_keys if k in gold_set)
    overwritten_target = tuple(display_map[k] for k in lost_keys if k in target_set)
    rolled_targets = tuple(display_map[k] for k in gained_keys if k in target_set)

    lost_names = tuple(display_map[k] for k in lost_keys)
    gained_names = tuple(display_map[k] for k in gained_keys)
    grade_delta = sum(s for _, _, s in after_norm) - sum(s for _, _, s in before_norm)

    blocked = bool(overwritten_gold or overwritten_target)
    target_hit = bool(rolled_targets)
    notified = False

    if target_hit:
        if notify_config:
            who = kibo_name or '奇波'
            hit_str = '、'.join(rolled_targets)
            title = f'APC 基因突变命中目标：{who} 出现 {hit_str}'
            lines = [f'目标奇波：{who}']
            lines.append(f'命中目标基因：{hit_str}')
            lines.append(f'突变前：{", ".join(d for _, d, _ in before_norm) or "无"}')
            lines.append(f'突变后：{", ".join(d for _, d, _ in after_norm) or "无"}')
            if blocked:
                lost_warn = '、'.join(dict.fromkeys(overwritten_gold + overwritten_target))
                lines.append(f'安全拦截：本次结果将覆盖珍稀/目标基因（{lost_warn}），已禁止自动确认，请人工决定！')
            else:
                lines.append('安全守护：已停止继续洗练，请尽快确认保留该目标基因。')
            notified = apc_notify.send(notify_config, 'need_you', title, lines)

    if blocked:
        parts = []
        if overwritten_gold:
            parts.append(f'gold={list(overwritten_gold)}')
        if overwritten_target:
            parts.append(f'target={list(overwritten_target)}')
        reason = 'blocked_overwrite:' + ','.join(parts)
        return MutationGuardResult(
            decision='block_overwrite',
            allow_auto_confirm=False,
            stop_mutation_loop=True,
            blocked=True,
            target_hit=target_hit,
            notified=notified,
            overwritten_gold_genes=overwritten_gold,
            overwritten_target_genes=overwritten_target,
            rolled_target_genes=rolled_targets,
            lost_genes=lost_names,
            gained_genes=gained_names,
            grade_delta=grade_delta,
            reason=reason,
        )

    if target_hit:
        return MutationGuardResult(
            decision='target_rolled',
            allow_auto_confirm=True,
            stop_mutation_loop=True,
            blocked=False,
            target_hit=True,
            notified=notified,
            rolled_target_genes=rolled_targets,
            lost_genes=lost_names,
            gained_genes=gained_names,
            grade_delta=grade_delta,
            reason=f'target_rolled:{list(rolled_targets)}',
        )

    if not lost_keys and not gained_keys:
        return MutationGuardResult(
            decision='no_change',
            allow_auto_confirm=False,
            stop_mutation_loop=False,
            blocked=False,
            target_hit=False,
            notified=False,
            grade_delta=0,
            reason='no_gene_change',
        )

    return MutationGuardResult(
        decision='allow_confirm',
        allow_auto_confirm=True,
        stop_mutation_loop=False,
        blocked=False,
        target_hit=False,
        notified=False,
        lost_genes=lost_names,
        gained_genes=gained_names,
        grade_delta=grade_delta,
        reason='safe_mutation_no_precious_loss',
    )
