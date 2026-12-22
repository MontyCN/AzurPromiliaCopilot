"""
自动放生 as a strategy on top of the 奇波盘点: which kibo may go, pure and offline. Off by default.

A kibo goes only if everything holds; what the settings say comes after what no setting changes (PROTECTED):
- its verdict is 'ordinary' (tasks/kibo/value.py: no special, no combat or training value, not the last ones of its
  species, read completely) and it was read twice with the same result;
- it is not locked, has no crown, is with no character, squad, duel deck or homestead job, is not raised (level) and
  not of a family the growth plan, a codex goal or a five-of-each goal still counts on;
- the player's choices: the best grade it may have, the species kept, the number kept of a species, most a run.

    plan = release_plan(record.kibo, policy, families={500185, ...})
    plan.go                    # the ones that would go, the worst first
    plan.stay                  # slot -> why it stays, for the preview
"""
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Sequence, Tuple

from tasks.kibo.box_record import BoxKibo
from tasks.kibo.value import ORDINARY, STAT_ATTR, grade_rank

OFF, NEARLY_FULL, ALWAYS = 'off', 'nearly_full', 'always'
MODES = (OFF, NEARLY_FULL, ALWAYS)
# Reads with the same result before a kibo may go
READS = 2
# A kibo of this level was raised by somebody
RAISED_LEVEL = 20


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


@dataclass
class ReleasePlan:
    go: List[BoxKibo] = field(default_factory=list)
    stay: Dict[Tuple[int, int, int], str] = field(default_factory=dict)


def release_due(policy: ReleasePolicy, occupied: int, capacity: int) -> bool:
    if policy.mode == ALWAYS:
        return True
    if policy.mode == NEARLY_FULL:
        return capacity > 0 and occupied * 100 >= policy.threshold * capacity
    return False


def protected(kibo: BoxKibo, families: Iterable[int] = ()) -> str:
    """Why a kibo never goes, whatever the settings; '' if nothing protects it"""
    if kibo.locked:
        return '已上锁'
    if kibo.shiny or kibo.starlight or kibo.rare:
        return '特殊奇波'
    if kibo.crown:
        return '带皇冠'
    if kibo.used:
        return '角色携带或编队中'
    if kibo.working:
        return '家园工作中'
    if kibo.verdict != ORDINARY:
        return '，'.join(kibo.reasons) or kibo.verdict
    if kibo.reads < READS:
        return '只读过一次'
    if not kibo.species_id:
        return '种类未识别'
    if kibo.level >= RAISED_LEVEL:
        return f'已培养 Lv.{kibo.level}'
    if kibo.species_id in families:
        return '养成 / 图鉴目标的种类'
    return ''


def release_plan(kibo: Sequence[BoxKibo], policy: ReleasePolicy, families: Iterable[int] = ()) -> ReleasePlan:
    """
    Args:
        kibo: every kibo of the box, the counts of a species rest on all of them
        policy:
        families: species ids (whole evolution lines) that goals still count on

    Returns:
        ReleasePlan: at most policy.per_run kibo, the worst first
    """
    plan = ReleasePlan()
    if policy.mode == OFF:
        return plan
    families = frozenset(families)
    ceiling = grade_rank(policy.grade_ceiling)
    left = Counter(k.species_id for k in kibo)
    able = []
    for k in kibo:
        reason = protected(k, families)
        if not reason and k.species_id in policy.keep_species:
            reason = '保留的种类'
        if not reason and max((grade_rank(k.stats.get(key, '')) for key in STAT_ATTR), default=0) > ceiling:
            reason = f'有高于 {policy.grade_ceiling} 的评级'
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
