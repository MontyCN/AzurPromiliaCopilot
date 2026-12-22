"""
What a kibo is worth to the player: one judgement for the 奇波盘点 (KiboBox) and for a kibo just caught or hatched.
Pure, no device: it takes what was read (box_rules.KiboRecord) and says a verdict with its reasons.

How players judge (guides of 12-03, 12-15, 12-20) and what the data says:
- What cannot be changed later decides: the look (异色 / 闪光 / 星彩), a 闪光因子 (rarity 6, one a kibo), the grades.
  Levels, 源脉 and most factors come with time.
- Single stats the game recommends for the species (pet.attrRecommend), not the total and not the crown (the crown
  mixes in the value of the species). In the wild a stat is S about once in 23, SS once in 100, SSS less.
- A training (潜能训练) raises a stat with a partner of the same form that has a better grade in it: a plain kibo with
  one good stat is worth keeping for the kibo of that form the player uses.

    value = judge(record)                  # only what the kibo itself shows
    value = judge(record, context)         # and what the account has: training partners, the last of a species
    value.verdict, value.reasons, value.lock

A kibo not read well enough is 'unknown', never 'ordinary': nothing may be decided on it. Right after a catch only its
name shows, or its name and factors: 'special' if one of them says so, else 'unknown' with the good factors in the
reasons, the box tells the rest.
"""
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple

from tasks.kibo.box_rules import STAT_GRADE_RANK, KiboRecord, normalize_stat_grade, parse_kibo_genes
from tasks.kibo.keywords import KiboSpecies

# Verdicts, the first that holds wins
SPECIAL = 'special'
COMBAT = 'combat'
PARTNER = 'partner'
LAST = 'last'
ORDINARY = 'ordinary'
UNKNOWN = 'unknown'
VERDICTS = (SPECIAL, COMBAT, PARTNER, LAST, ORDINARY, UNKNOWN)
# Verdicts whose kibo KiboBox locks, 一键放生 of the game passes a locked kibo
LOCKED_VERDICTS = frozenset({SPECIAL, COMBAT, PARTNER})

# Key of the box reader (OCR_KIBO_RADAR_AREAS) -> attribute id of the data (pet.attrRecommend), name.
# The reader calls the lower left stat 'mdef' and the upper left one 'spd': they are 破韧值 and 超限强度
STAT_ATTR = {'hp': 5, 'atk': 1, 'def': 3, 'mdef': 230, 'crit': 7, 'spd': 229}
ATTR_NAME = {5: '生命', 1: '攻击', 3: '防御', 230: '破韧值', 7: '暴击率', 229: '超限强度'}
STATS = len(STAT_ATTR)

# A recommended stat of this grade alone makes a combat kibo, this many of the lower grade with a good factor too
GRADE_ALONE = 'SS'
GRADE_PAIR = 'S'
PAIR = 2
# A training partner is locked if the grade it offers is this good: D over F is a partner, but not one to keep forever
GRADE_PARTNER = 'A'
# Rarity of a factor: 6 is a 闪光因子, 5 gold (卓越 and the innate ones of a species), 4 purple (优良)
FACTOR_SHINY = 6
FACTOR_GOLD = 5
FACTOR_PURPLE = 4


@dataclass(frozen=True)
class KiboValue:
    verdict: str
    # In words, for the report: 攻击 SS
    reasons: Tuple[str, ...] = ()
    # Best grade a training partner offers
    offers: str = ''

    @property
    def lock(self) -> bool:
        if self.verdict == PARTNER:
            return grade_rank(self.offers) >= STAT_GRADE_RANK[GRADE_PARTNER]
        return self.verdict in LOCKED_VERDICTS


@dataclass
class ValueContext:
    """What the account has besides the kibo judged."""
    # Species id -> kibo of it owned, the one judged included
    counts: Dict[int, int] = field(default_factory=dict)
    # Species id -> [(who, stat key -> grade)] of the kibo the player uses: in a team or on the growth plan
    mains: Dict[int, List[Tuple[str, Dict[str, str]]]] = field(default_factory=dict)
    # Kibo of a species that are kept whatever they are
    keep: int = 1

    @classmethod
    def of(cls, records: Iterable[KiboRecord], used: Iterable[KiboRecord] = (), keep: int = 1) -> 'ValueContext':
        """
        Args:
            records: every kibo of the box
            used: those of them the player fights with
            keep: kibo of a species kept whatever they are
        """
        counts = Counter(s.id for s in map(species_of, records) if s is not None)
        mains = {}
        for record in used:
            species = species_of(record)
            if species is not None:
                mains.setdefault(species.id, []).append((record.species_name, dict(record.stats or {})))
        return cls(counts=dict(counts), mains=mains, keep=keep)


def species_of(record: KiboRecord) -> Optional[KiboSpecies]:
    """The species of a record; None for a name that is no species (misread, or a name the player gave)"""
    if record.species_id:
        return KiboSpecies.instances.get(int(record.species_id))
    name = (record.species_name or '').strip()
    return KiboSpecies.find_or_none(name) if name else None


def grade_rank(grade: str) -> int:
    return STAT_GRADE_RANK.get(normalize_stat_grade(grade), 0)


def _grade(record: KiboRecord, key: str) -> str:
    """A grade of a kibo, '' if it was not read (a kibo just caught has no stats at all)"""
    return normalize_stat_grade((record.stats or {}).get(key, ''))


def _special(record, genes) -> List[str]:
    reasons = [text for flag, text in ((record.is_shiny, '异色/闪光'), (record.is_starlight, '星彩'),
                                       (record.is_rare, '特殊奇波')) if flag]
    reasons += [f'闪光因子 {g.name}' for g in genes if g.matched and g.rarity >= FACTOR_SHINY]
    return reasons


def _good_factors(species, genes) -> List[str]:
    """Gold factors, and purple ones the game recommends for the species"""
    return [f'因子 {g.name}' for g in genes if g.matched and not g.is_negative and (
        g.rarity >= FACTOR_GOLD
        or species is not None and g.rarity >= FACTOR_PURPLE and g.dna_id in species.dna_recommend)]


def _combat(record, species, genes) -> List[str]:
    recommended = [(key, attr) for key, attr in STAT_ATTR.items() if attr in species.attr_recommend]
    top, good = [], []
    for key, attr in recommended:
        rank = STAT_GRADE_RANK.get(_grade(record, key), 0)
        text = f'{ATTR_NAME[attr]} {_grade(record, key)}'
        if rank >= STAT_GRADE_RANK[GRADE_ALONE]:
            top.append(text)
        elif rank >= STAT_GRADE_RANK[GRADE_PAIR]:
            good.append(text)
    factors = _good_factors(species, genes)
    if top:
        return top + good + factors
    # A species with one recommended stat has no pair to show: its one S is the pair
    if len(good) >= min(PAIR, max(len(recommended), 1)) and factors:
        return good + factors
    return []


def _partner(record, species, context) -> Tuple[List[str], str]:
    """In words what a training with it would raise, and the best grade among them"""
    reasons, offers = [], ''
    for who, stats in context.mains.get(species.id, ()):
        for key, attr in STAT_ATTR.items():
            if attr not in species.attr_recommend:
                continue
            mine, theirs = STAT_GRADE_RANK.get(_grade(record, key), 0), grade_rank(stats.get(key, ''))
            if theirs and mine > theirs:
                reasons.append(f'可陪练 {who}: {ATTR_NAME[attr]} {_grade(record, key)} > '
                               f'{normalize_stat_grade(stats[key])}')
                offers = max(offers, _grade(record, key), key=grade_rank)
    return reasons, offers


def judge(record: KiboRecord, context: Optional[ValueContext] = None) -> KiboValue:
    """
    Args:
        record: what was read of the kibo, a name alone will do
        context: what else the account has; without it only what the kibo itself shows is judged

    Returns:
        KiboValue: 'ordinary' only if the species, all six grades and every factor were read, and the reader missed
            nothing (record.unread)
    """
    genes = parse_kibo_genes(record.genes)
    special = _special(record, genes)
    if special:
        # Told by the name or the factor alone
        return KiboValue(SPECIAL, tuple(special))
    species = species_of(record)
    missing = []
    if species is None:
        missing.append(f'名字未识别 {record.species_name!r}')
    if 'panel' in record.unread:
        missing.append('面板未显示')
    if sum(1 for key in STAT_ATTR if STAT_GRADE_RANK.get(_grade(record, key), 0)) < STATS:
        missing.append('六维评级未读全')
    if not genes or any(not g.matched for g in genes) or 'factors' in record.unread:
        missing.append('因子未读全')
    if species is not None:
        combat = _combat(record, species, genes)
        if combat:
            # Good enough by what was read, whatever is missing
            return KiboValue(COMBAT, tuple(combat))
    if record.unread and not missing:
        missing.append('面板未读全')
    if missing:
        return KiboValue(UNKNOWN, tuple(_good_factors(species, genes) + missing))
    if context is not None:
        if not any(stats == record.stats and who == record.species_name
                   for who, stats in context.mains.get(species.id, ())):
            partner, offers = _partner(record, species, context)
            if partner:
                return KiboValue(PARTNER, tuple(partner), offers)
        count = context.counts.get(species.id, 0)
        if count <= context.keep:
            return KiboValue(LAST, (f'{species.cn} 仅 {count} 只',))
    return KiboValue(ORDINARY)
