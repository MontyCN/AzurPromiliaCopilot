"""
自动放生 as a strategy on top of the 奇波盘点: which kibo may go, pure and offline. Off by default.

A kibo goes only if everything holds; what the settings say comes after what no setting changes (PROTECTED):
- its verdict is 'ordinary' (tasks/kibo/value.py: no special, no combat or training value, not the last ones of its
  species, read completely) and it was read twice with the same result;
- it is not locked, has no crown, is with no character, squad, duel deck or homestead job, is not raised (level) and
  not of a family the growth plan, a codex goal or a five-of-each goal still counts on;
- the player's choices: the best grade it may have, purple factors, the species kept, the number kept of a species,
  most a run.

    plan = release_plan(record.kibo, policy, families={500185, ...})
    plan.go                    # the ones that would go, the worst first
    plan.stay                  # slot -> why it stays, for the preview
"""
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, Iterable, List, Optional, Sequence, Tuple

from module.config.config_file import ConfigFile
from tasks.kibo.box_record import RAISED_LEVEL, BoxKibo
from tasks.kibo.box_rules import parse_kibo_genes
from tasks.kibo.keywords import KiboSpecies
from tasks.kibo.value import FACTOR_GOLD, FACTOR_PURPLE, ORDINARY, STAT_ATTR, grade_rank
from tasks.kibo_planner.catalog import family_chain
from tasks.kibo_planner.model import kibo_plan_load

# 'preview' only lists what 'always' would let go
OFF, PREVIEW, NEARLY_FULL, ALWAYS = 'off', 'preview', 'nearly_full', 'always'
MODES = (OFF, PREVIEW, NEARLY_FULL, ALWAYS)
# Reads with the same result before a kibo may go
READS = 2


@dataclass
class ReleasePolicy:
    mode: str = OFF
    # Part of the slots taken before 'nearly_full' starts, %
    threshold: int = 90
    # A kibo with a stat better than this stays
    grade_ceiling: str = 'B'
    # Species ids the player keeps all of
    keep_species: frozenset = frozenset()
    # Kibo of a species that stay in any case
    keep_count: int = 3
    per_run: int = 10
    # A kibo with a purple factor stays
    keep_purple: bool = True

    def key(self) -> str:
        """The settings in one text: a run with others than the last preview only lists"""
        species = ','.join(str(i) for i in sorted(self.keep_species))
        return (f'{self.mode}/{self.threshold}/{self.grade_ceiling}/{self.keep_count}/{self.per_run}/'
                f'{int(self.keep_purple)}/{species}')


@dataclass
class ReleasePlan:
    go: List[BoxKibo] = field(default_factory=list)
    stay: Dict[Tuple[int, int, int], str] = field(default_factory=dict)

    def stay_counts(self) -> Dict[str, int]:
        return dict(Counter(self.stay.values()).most_common())


def needed_families(config) -> Optional[FrozenSet[int]]:
    """
    Species something still counts on, with their whole evolution lines: the goals of KiboPlanner (squad kibo, species
    the codex lacks, labour, custom slots) and the kibo TeamSet recorded with a character or waiting for one.

    Returns:
        frozenset[int] | None: None without a plan, then nobody knows
    """
    plan = kibo_plan_load(config)
    if not plan.goals:
        return None
    ids = {i for goal in plan.goals for i in (goal.species_id, goal.current_species_id) if i}
    team = ConfigFile(config, 'team').load()
    names = {str(name) for squad in (team.get('kibo') or {}).values() for name in (squad or {}).values()}
    names |= {str(row.get('kibo')) for row in team.get('kibo_targets') or []}
    ids |= {s.id for s in KiboSpecies.instances.values() if s.cn in names}
    return frozenset(s.id for i in ids for s in family_chain(i)) | ids


def release_due(policy: ReleasePolicy, occupied: int, capacity: int) -> bool:
    if policy.mode in (ALWAYS, PREVIEW):
        return True
    if policy.mode == NEARLY_FULL:
        return capacity > 0 and occupied * 100 >= policy.threshold * capacity
    return False


def protected(kibo: BoxKibo, families: Iterable[int] = (), reads: int = READS) -> str:
    """Why a kibo never goes, whatever the settings; '' if nothing protects it"""
    if kibo.locked:
        return '已上锁'
    if kibo.shiny or kibo.starlight or kibo.rare:
        return '特殊奇波'
    if kibo.crown:
        return '带皇冠'
    if any(g.rarity >= FACTOR_GOLD for g in parse_kibo_genes(kibo.genes)):
        return '有金色因子'
    if kibo.used:
        return '角色携带或编队中'
    if kibo.working:
        return '家园工作中'
    if kibo.verdict != ORDINARY:
        return '，'.join(kibo.reasons) or kibo.verdict
    if kibo.reads < reads:
        return '两次读数不一致'
    if not kibo.species_id:
        return '种类未识别'
    if kibo.level >= RAISED_LEVEL:
        return f'已培养 Lv.{kibo.level}'
    if kibo.species_id in families:
        return '养成 / 图鉴目标的种类'
    return ''


def release_plan(kibo: Sequence[BoxKibo], policy: ReleasePolicy, families: Iterable[int] = (), reads: int = READS,
                 only: Optional[Iterable[Tuple[int, int, int]]] = None) -> ReleasePlan:
    """
    Args:
        kibo: every kibo of the box, the counts of a species rest on all of them
        policy:
        families: species ids (whole evolution lines) that goals still count on
        reads: reads with the same result a kibo needs; 1 for the list of the ones to read a second time
        only: slots that were looked at again in this run, every other kibo stays

    Returns:
        ReleasePlan: at most policy.per_run kibo, the worst first
    """
    plan = ReleasePlan()
    if policy.mode == OFF:
        return plan
    families = frozenset(families)
    only = None if only is None else frozenset(only)
    ceiling = grade_rank(policy.grade_ceiling)
    left = Counter(k.species_id for k in kibo)
    able = []
    for k in kibo:
        reason = protected(k, families, reads)
        if not reason and only is not None and k.slot not in only:
            reason = '这次没有复核'
        if not reason and k.species_id in policy.keep_species:
            reason = '保留的种类'
        if not reason and max((grade_rank(k.stats.get(key, '')) for key in STAT_ATTR), default=0) > ceiling:
            reason = f'有高于 {policy.grade_ceiling} 的评级'
        if not reason and policy.keep_purple and any(g.rarity >= FACTOR_PURPLE for g in parse_kibo_genes(k.genes)):
            reason = '有紫色因子'
        if reason:
            plan.stay[k.slot] = reason
        else:
            able.append(k)
    able.sort(key=lambda k: (sum(grade_rank(g) for g in k.stats.values()), k.score, k.slot))
    for k in able:
        if left[k.species_id] <= max(policy.keep_count, 1):
            plan.stay[k.slot] = f'该种类保留 {max(policy.keep_count, 1)} 只'
        elif len(plan.go) >= policy.per_run:
            plan.stay[k.slot] = '超过每次上限'
        else:
            plan.go.append(k)
            left[k.species_id] -= 1
    return plan
