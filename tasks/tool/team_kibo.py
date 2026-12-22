"""
Kibo for a squad, chosen from the game data like the squad itself: a kibo brings a mark of each of its elements,
so a squad wants the kibo whose elements are the marks its damage dealer spends and nobody in the squad makes.
A squad whose damage dealer spends no mark (源千代 makes 暗印记 and spends none) wants more of the marks it makes:
a held mark has its own effect (held 暗印记 raise the whole team's damage, common_annotation 9).
"""
from __future__ import annotations

from functools import lru_cache
from typing import Dict, Iterable, List, Optional, Sequence, Set

from tasks.combat.keywords import CharacterKit
from tasks.kibo.keywords import KiboSpecies
from tasks.tool.team_plan import profile_of

# Kibo whose signature skill (特技, the kibo button of the member) taunts the enemies around (嘲讽), from the
# skill_level texts of client 3325092, the widest taunt first: 叶冠驼 50003503 all around for 10 s and heals itself
# when hit, 钻山蜥 50005302 everything in range for 8 s and raises the squad's defence, 水岩卫 50009801 / 水岩灵
# 50009701 the enemies its charge hits, 10 s. Cooldown 18-24 s, 100 kibo energy.
TAUNT_KIBO = ('叶冠驼', '钻山蜥', '水岩卫', '水岩灵')

# element id of the game -> the name of its mark icon in the skill texts
ELEMENT_MARK = {1: 'fire', 2: 'wind', 3: 'earth', 4: 'wood', 5: 'ice', 6: 'water', 7: 'thunder', 8: 'light', 9: 'dark'}


@lru_cache(maxsize=1)
def species_table() -> Dict[str, dict]:
    """
    Returns:
        dict[str, dict]: kibo name -> {'marks': set of mark names, 'rarity': int}
    """
    out = {}
    for species in KiboSpecies.instances.values():
        if not species.cn or species.cn in out:
            continue
        marks = {ELEMENT_MARK[e] for e in species.element if e in ELEMENT_MARK}
        out[species.cn] = {'marks': marks, 'rarity': int(species.rarity)}
    return out


def squad_needs(names: Sequence[str]) -> Dict[str, Set[str]]:
    """
    Returns:
        dict: 'spent' the marks its damage dealers spend, 'missing' the part nobody in the squad makes, 'held' the
            marks its damage dealers make when none of them spends a mark (more of them to hold), else empty
    """
    spent, made, dealt = set(), set(), set()
    for n in names:
        kit = CharacterKit.find_or_none(n)
        if kit is None:
            continue
        p = profile_of(kit)
        made |= p.makes
        if p.is_damage:
            spent |= p.spends
            dealt |= p.makes
    return {'spent': spent, 'missing': spent - made, 'held': set() if spent else dealt}


def kibo_score(kibo: str, member: str, squad: Sequence[str]) -> float:
    table = species_table()
    info = table.get(kibo)
    if info is None:
        return -1.0
    needs = squad_needs(squad)
    marks = info['marks']
    score = (4.0 * len(marks & needs['missing']) + 1.5 * len(marks & needs['spent'])
             + 2.0 * len(marks & needs['held']))
    kit = CharacterKit.find_or_none(member)
    if kit is not None:
        # A kibo of the member's own element makes its own marks stronger only a little
        if any(ELEMENT_MARK.get(kit.element) == m for m in marks):
            score += 0.5
    # The rarer kibo is the stronger one when the marks tie
    score += info['rarity'] * 0.1
    return score


def kibo_assign(squad: Sequence[str], owned: Iterable[str], busy: Iterable[str] = ()) -> Dict[str, Optional[str]]:
    """
    One kibo per member, none twice: the damage dealer picks first, then the others.

    Args:
        squad: member names
        owned: kibo names available (one entry per individual kibo, a name twice means two)
        busy: names of kibo working in the homestead, taken last

    Returns:
        dict[str, str | None]: member -> kibo name
    """
    pool = list(owned)
    busy = set(busy)
    order = sorted(
        squad,
        key=lambda n: 0 if (CharacterKit.find_or_none(n) and profile_of(CharacterKit.find_or_none(n)).is_damage) else 1,
    )
    result: Dict[str, Optional[str]] = {}
    for member in order:
        ranked: List = sorted(
            pool,
            key=lambda k: (kibo_score(k, member, squad) - (0.2 if k in busy else 0.0)),
            reverse=True,
        )
        if ranked and kibo_score(ranked[0], member, squad) > 0:
            result[member] = ranked[0]
            pool.remove(ranked[0])
        else:
            result[member] = None
    return result


def prefer_kibo(names: Sequence[str], pool: Sequence, prefer: Sequence[str]) -> Dict[str, object]:
    """
    The wanted species at hand for the members, slot 1 first: `prefer` in its order, the higher level first.

    Args:
        names: members
        pool: kibo at hand (tasks/tool/team_picker.Owned: name, level, key)
        prefer: species names

    Returns:
        dict[str, Owned]: member -> kibo, only the members that get one
    """
    ranked = sorted((k for k in pool if k.name in prefer), key=lambda k: (prefer.index(k.name), -k.level))
    return dict(zip(names, ranked))
