"""
KiboPlanner (`奇波捕捉养成规划`) offline goal synthesizer and bill orchestrator.

Supports two modes:
- `auto`: Three-pillar prioritization across
  1) Active combat team Kibos (`config/<name>.planner.json`)
  2) Missing KiboCodex species (`config/<name>.codex.json`, routed via `hunt_plan`)
  3) Weak homestead labour work types (`config/<name>.labour.json`, preferring small high-floor Kibos)
- `custom`: User-configured `KiboPlannerSlot1..5` (codex, combat_build, labour_build, factor_farm)
"""
import math
import time
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from module.config.config_file import ConfigFile
from tasks.codex.plan import LABOUR_PRIORITY
from tasks.codex.record import CodexRecord
from tasks.kibo.hunt import hunt_plan
from tasks.kibo.keywords import KiboSpecies
from tasks.kibo.stock import CardStockRecord
from tasks.map.world.teleports import TeleportRecord
from tasks.planner.model import Plan, plan_load

from . import bill, catalog
from .model import KIBO_PLANNER_SLOTS, KiboGoal, KiboPlan, KiboRoute

DEFAULT_CODEX_LIMIT = 5
DEFAULT_LABOUR_LIMIT = 4


def _fast_walker(_plane, a, b) -> float:
    """Fast straight-line planar distance for offline codex synthesis (<0.1s)."""
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _load_cards(config) -> Dict[int, int]:
    return dict(CardStockRecord.for_config(config).counts)


def _load_labour(config) -> dict:
    return ConfigFile(config, 'labour').load().get('types', {})


def _to_routes(route_dicts: List[dict]) -> Tuple[KiboRoute, ...]:
    out = []
    for r in route_dicts:
        out.append(
            KiboRoute(
                kind=r['kind'],
                species_id=int(r['species_id']),
                plane_id=int(r.get('plane_id', 0)),
                position=tuple(r.get('position') or ()),
                boss_id=int(r.get('boss_id', 0)),
                boss_name=r.get('boss_name', ''),
                egg_id=int(r.get('egg_id', 0)),
                shop_id=int(r.get('shop_id', 0)),
                good_id=int(r.get('good_id', 0)),
                reborn_seconds=int(r.get('reborn_seconds', 0)),
                unlocked=bool(r.get('unlocked', True)),
                sure=bool(r.get('sure', False)),
            )
        )
    return tuple(out)


def _teleport_context(config) -> Tuple[set, Optional[set]]:
    rec = TeleportRecord.for_config(config)
    locked = rec.teleports()
    activated = rec.activated_teleports()
    unlocked_planes = {t.plane_id for t in activated} if activated else None
    return locked, unlocked_planes


def _primary_card_info(species_id: int, routes: Tuple[KiboRoute, ...], count: int) -> Tuple[str, int]:
    if count <= 0:
        return 'basic', 0
    if not routes:
        tier = catalog.card_tier_for(species_id, 'wild')
        per_catch = catalog.expected_cards_per_catch(species_id, 'wild', tier)
        return tier, per_catch * count

    first_kind = routes[0].kind
    tier = catalog.card_tier_for(routes[0].species_id, first_kind)
    per_catch = catalog.expected_cards_per_catch(routes[0].species_id, first_kind, tier)
    return tier, per_catch * count


def _check_route_warnings(species_name: str, routes: Tuple[KiboRoute, ...], warnings: List[str]):
    if routes and not any(r.unlocked for r in routes):
        warnings.append(f'{species_name}: 路线所在区域传送点尚未激活')


def _team_kibo(config, names: List[str]) -> Dict[str, int]:
    """
    Kibo species of the team's characters, from the squads TeamSet recorded (`config/<name>.team.json`,
    kibo[slot] = {character: kibo name}). The squad holding exactly these characters wins, else the one sharing most.

    Returns:
        dict[str, int]: Character name -> KiboSpecies id, {} if no squad is recorded
    """
    squads = (ConfigFile(config, 'team').load().get('kibo') or {}) if names else {}
    best, best_score = {}, 0
    for slot in sorted(squads, key=str):
        squad = squads[slot] or {}
        score = len(set(squad) & set(names)) + (len(names) if set(squad) == set(names) else 0)
        if score > best_score:
            best, best_score = squad, score
    out = {}
    for name, kibo in best.items():
        species = next((s for s in sorted(KiboSpecies.instances.values(), key=lambda s: s.id) if s.cn == kibo), None)
        if name in names and species is not None:
            out[name] = species.id
    return out


def _queue_goals(config, level_cap: int, seen: set) -> List[KiboGoal]:
    """
    TeamSet's leveling queue (team.json `kibo_targets`, team_guide.guide_targets): the kibo the guide picks for a
    character that still waits below the level of the kibo it carries. Raised to that level, a later TeamSet run
    swaps it in, so it is planned like the team's own kibo (EXP and Uni to that level), a little behind them.
    """
    goals = []
    rows = ConfigFile(config, 'team').load().get('kibo_targets') or []
    for idx, row in enumerate(rows):
        species = next((s for s in sorted(KiboSpecies.instances.values(), key=lambda s: s.id)
                        if s.cn == row.get('kibo') and s.rarity), None)
        if species is None or species.id in seen:
            continue
        seen.add(species.id)
        target = min(max(int(row.get('current_level') or 0), int(row.get('level') or 0) + 1), level_cap)
        goals.append(KiboGoal(
            goal_id=f'pillar1:queue:{species.id}', pillar=1, kind='combat_build', species_id=species.id,
            species_name=species.cn, owner=str(row.get('member') or ''), weight=max(1.0, 1.5 - 0.1 * idx),
            target_count=1, done_count=1, current_species_id=species.id, target_level=target,
            current_level=int(row.get('level') or 1), target_starsoul=0, train_attempts=0, target_potential=0,
            card_tier='basic', cards_needed=0, routes=(),
        ))
    return goals


def _pillar1_combat_goals(
    planner_data,
    codex: CodexRecord,
    level_cap: int,
    unlocked_planes: Optional[Iterable[int]],
    train_attempts: int,
    target_potential: int,
    warnings: List[str],
    team_kibo: Optional[Dict[str, int]] = None,
) -> List[KiboGoal]:
    goals: List[KiboGoal] = []
    seen_targets = set()
    team_kibo = team_kibo or {}

    for idx, state in enumerate(planner_data.characters):
        if not state.kibo:
            continue
        kibo_species = int(getattr(state, 'kibo_species', 0) or 0) or team_kibo.get(state.name, 0)
        if not kibo_species and state.kibo in KiboSpecies.instances:
            kibo_species = int(state.kibo)
        kibo_level = int(state.kibo) if (0 < int(state.kibo) < 1000 and state.kibo not in KiboSpecies.instances) else 1

        if kibo_species:
            raw_sp = KiboSpecies.instances.get(kibo_species)
            target_sp = catalog.final_species(kibo_species)
            if raw_sp is None or target_sp is None or target_sp.id in seen_targets:
                continue
            seen_targets.add(target_sp.id)

            routes = _to_routes(
                catalog.species_routes(target_sp.id, include_family=True, unlocked_planes=unlocked_planes)
            )
            _check_route_warnings(target_sp.cn, routes, warnings)
            # Active equipped team Kibo is already owned; only allocate StarSoul/EXP/Potential & Echo farming
            done = 1 if (not codex.known or not codex.is_missing(target_sp.id)) else 0
            tier, cards_needed = _primary_card_info(target_sp.id, routes, max(1 - done, 0))
            goals.append(
                KiboGoal(
                    goal_id=f'pillar1:{target_sp.id}',
                    pillar=1,
                    kind='combat_build',
                    species_id=target_sp.id,
                    species_name=target_sp.cn,
                    owner=state.name or f'角色{idx + 1}',
                    weight=max(1.0, 2.0 - 0.15 * idx),
                    target_count=1,
                    done_count=done,
                    current_species_id=kibo_species,
                    target_level=level_cap,
                    current_level=kibo_level,
                    target_starsoul=21,
                    train_attempts=train_attempts,
                    target_potential=target_potential,
                    card_tier=tier,
                    cards_needed=cards_needed,
                    routes=routes,
                )
            )
        elif 0 < kibo_level < level_cap:
            # Planner currently records equipped kibo level (`state.kibo`) without species id;
            # still plan exact Kibo EXP + Uni shortfall up to `level_cap`.
            owner = state.name or f'角色{idx + 1}'
            goals.append(
                KiboGoal(
                    goal_id=f'pillar1:team:{idx}',
                    pillar=1,
                    kind='combat_build',
                    species_id=0,
                    species_name='出战奇波',
                    owner=owner,
                    weight=max(1.0, 2.0 - 0.15 * idx),
                    target_count=1,
                    done_count=1,
                    current_species_id=0,
                    target_level=level_cap,
                    current_level=kibo_level,
                    target_starsoul=0,
                    train_attempts=0,
                    target_potential=0,
                    card_tier='basic',
                    cards_needed=0,
                    routes=(),
                )
            )
    return goals


def _pillar2_codex_goals(
    codex: CodexRecord,
    locked_teleports: set,
    unlocked_planes: Optional[Iterable[int]],
    seen_species: set,
    limit: int,
    walker: Optional[Callable],
    warnings: List[str],
) -> List[KiboGoal]:
    if not codex.known or not codex.missing() or limit <= 0:
        return []

    plan_targets = hunt_plan(
        codex.collected,
        locked=locked_teleports,
        walker=walker or _fast_walker,
    )
    goals: List[KiboGoal] = []
    chosen = set(seen_species)

    for target in plan_targets:
        sid = target.species
        if sid in chosen:
            continue
        sp = KiboSpecies.instances.get(sid)
        if sp is None:
            continue
        chosen.add(sid)
        routes = _to_routes(
            catalog.species_routes(sid, include_family=False, unlocked_planes=unlocked_planes)
        )
        _check_route_warnings(sp.cn, routes, warnings)
        tier, cards_needed = _primary_card_info(sid, routes, 1)
        goals.append(
            KiboGoal(
                goal_id=f'pillar2:{sid}',
                pillar=2,
                kind='codex',
                species_id=sid,
                species_name=sp.cn,
                owner='星临图志',
                weight=1.2,
                target_count=1,
                done_count=0,
                current_species_id=0,
                route_source='auto',
                card_tier=tier,
                cards_needed=cards_needed,
                routes=routes,
            )
        )
        if len(goals) >= limit:
            break
    return goals


def _pillar3_labour_goals(
    labour_types: dict,
    unlocked_planes: Optional[Iterable[int]],
    seen_species: set,
    limit: int,
    warnings: List[str],
) -> List[KiboGoal]:
    if not labour_types or limit <= 0:
        return []

    deficits = []
    for key, row in labour_types.items():
        lid = int(key)
        places = int(row.get('places', 0))
        pool = int(row.get('pool', 0))
        gap = places - pool
        if gap > 0:
            priority = LABOUR_PRIORITY.index(lid) if lid in LABOUR_PRIORITY else 99
            deficits.append((-gap, priority, lid, row.get('name') or catalog.labour_name(lid), gap))
    deficits.sort()

    goals: List[KiboGoal] = []
    chosen = set(seen_species)
    for _neg_gap, _prio, lid, lname, gap in deficits:
        cands = catalog.best_labour_candidates(lid, limit=5, unlocked_planes=unlocked_planes)
        pick = next((c for c in cands if c[0].id not in chosen), cands[0] if cands else None)
        if pick is None:
            continue
        sp, _lo, _score = pick
        chosen.add(sp.id)
        routes = _to_routes(
            catalog.species_routes(sp.id, include_family=True, unlocked_planes=unlocked_planes)
        )
        _check_route_warnings(sp.cn, routes, warnings)
        tier, cards_needed = _primary_card_info(sp.id, routes, gap)
        goals.append(
            KiboGoal(
                goal_id=f'pillar3:{lid}:{sp.id}',
                pillar=3,
                kind='labour_build',
                species_id=sp.id,
                species_name=sp.cn,
                owner=lname,
                weight=1.0,
                target_count=gap,
                done_count=0,
                route_source='auto',
                card_tier=tier,
                cards_needed=cards_needed,
                routes=routes,
            )
        )
        if len(goals) >= limit:
            break
    return goals


def _custom_slot_goals(
    config,
    level_cap: int,
    unlocked_planes: Optional[Iterable[int]],
    warnings: List[str],
) -> List[KiboGoal]:
    goals: List[KiboGoal] = []
    for idx, group_name in enumerate(KIBO_PLANNER_SLOTS, start=1):
        group = getattr(config, group_name, None)
        if group is None:
            continue
        sp = catalog.resolve_species(getattr(group, 'Species', '_none'))
        if sp is None:
            continue

        kind = getattr(group, 'GoalKind', 'combat_build')
        target_count = max(1, int(getattr(group, 'TargetCount', 1) or 1))
        done_count = max(0, int(getattr(group, 'DoneCount', 0) or 0))
        req_lv = int(getattr(group, 'TargetLevel', 0) or 0)
        target_level = min(req_lv or level_cap, level_cap) if kind in ('combat_build', 'labour_build') else 0
        target_starsoul = int(getattr(group, 'TargetStarSoul', 21) or 0) if kind == 'combat_build' else 0
        train_attempts = max(0, int(getattr(group, 'TrainAttempts', 0) or 0))
        target_potential = max(0, int(getattr(group, 'TargetPotential', 0) or 0))
        route_source = getattr(group, 'RouteSource', 'auto') or 'auto'
        dna_terms, dna_ids = catalog.resolve_dna_filter(getattr(group, 'TargetDna', ()) or ())

        include_family = kind != 'codex' and route_source != 'boss_only'
        routes = _to_routes(
            catalog.species_routes(
                sp.id,
                include_family=include_family,
                route_source=route_source,
                unlocked_planes=unlocked_planes,
            )
        )
        _check_route_warnings(sp.cn, routes, warnings)
        remaining = max(target_count - done_count, 0)
        tier, cards_needed = _primary_card_info(sp.id, routes, remaining)
        owner = f'自定义{idx}'
        if kind == 'factor_farm':
            owner = '因子刷取'
        elif kind == 'codex':
            owner = '图鉴补齐'

        goals.append(
            KiboGoal(
                goal_id=f'slot{idx}:{sp.id}',
                pillar=0,
                kind=kind,
                species_id=sp.id,
                species_name=sp.cn,
                owner=owner,
                weight=max(1.0, 2.0 - 0.15 * (idx - 1)),
                target_count=target_count,
                done_count=done_count,
                current_species_id=0,
                target_level=target_level,
                current_level=1,
                target_starsoul=target_starsoul,
                train_attempts=train_attempts,
                target_potential=target_potential,
                target_dna=tuple(dna_terms),
                dna_ids=dna_ids,
                route_source=route_source,
                card_tier=tier,
                cards_needed=cards_needed,
                routes=routes,
            )
        )
    return goals


def synthesize_plan(
    config,
    now: Optional[int] = None,
    walker: Optional[Callable] = None,
) -> KiboPlan:
    """
    Pure read-only offline plan synthesizer. Reads `<name>.planner.json`, `.codex.json`,
    `.labour.json`, `.cards.json`, `.teleports.json`, plus `KiboPlanner` / `KiboPlannerSlot1..5`,
    and returns the synthesized `KiboPlan` without writing config or touching a device.
    """
    kp_group = getattr(config, 'KiboPlanner', None)
    mode = getattr(kp_group, 'Mode', 'auto') if kp_group is not None else 'auto'
    # 0 is a choice: no goals of that pillar
    codex_limit = int(getattr(kp_group, 'MaxCodexGoals', DEFAULT_CODEX_LIMIT))
    labour_limit = int(getattr(kp_group, 'MaxLabourGoals', DEFAULT_LABOUR_LIMIT))
    train_attempts = int(getattr(kp_group, 'DefaultTrainAttempts', 0) or 0)
    target_potential = int(getattr(kp_group, 'DefaultPotentialLevel', 5) or 0)

    planner_data = plan_load(config) or Plan()
    player_level = int(planner_data.player_level or 0)
    level_cap = catalog.kibo_level_cap(player_level)
    codex = CodexRecord.for_config(config)
    labour_types = _load_labour(config)
    card_counts = _load_cards(config)
    card_reserve = int(config.cross_get('KiboCatch', 'KiboCatch', 'CardReserve', default=5))
    locked_teleports, unlocked_planes = _teleport_context(config)

    warnings: List[str] = []
    if mode == 'custom':
        goals = _custom_slot_goals(config, level_cap=level_cap, unlocked_planes=unlocked_planes, warnings=warnings)
    else:
        goals = _pillar1_combat_goals(
            planner_data,
            codex=codex,
            level_cap=level_cap,
            unlocked_planes=unlocked_planes,
            train_attempts=train_attempts,
            target_potential=target_potential,
            warnings=warnings,
            team_kibo=_team_kibo(config, [c.name for c in planner_data.characters if c.name]),
        )
        seen = {g.species_id for g in goals}
        goals += _queue_goals(config, level_cap, seen)
        codex_goals = _pillar2_codex_goals(
            codex=codex,
            locked_teleports=locked_teleports,
            unlocked_planes=unlocked_planes,
            seen_species=seen,
            limit=codex_limit,
            walker=walker,
            warnings=warnings,
        )
        goals.extend(codex_goals)
        seen |= {g.species_id for g in codex_goals}
        goals.extend(
            _pillar3_labour_goals(
                labour_types=labour_types,
                unlocked_planes=unlocked_planes,
                seen_species=seen,
                limit=labour_limit,
                warnings=warnings,
            )
        )

    # `planner_data.stock` ALREADY protected Grow.FruitReserve & Grow.UniReserve
    stock_pool = bill.build_stock_pool(planner_stock=planner_data.stock)
    return bill.allocate_plan(
        goals=goals,
        stock_pool=stock_pool,
        card_counts=card_counts,
        card_reserve=card_reserve,
        player_level=player_level,
        mode=mode,
        now=int(time.time()) if now is None else now,
        warnings=warnings,
    )
