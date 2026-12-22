"""
KiboBox Verification & Safe-Release Rule Engine (`奇波小屋` 筛选与安全放生规则引擎).

Evaluates Kibo specimens (`KiboRecord`) against a user policy (`BoxReleasePolicy`) while enforcing
UNBREAKABLE hard-lock invariants that NO user rule or batch operation can override:

1. Special variants (`is_shiny` / `is_starlight` / `is_rare` — 异色 / 星彩 / 珍迹)
2. Crown / exceptional aptitude (`has_crown` — 皇冠 / 极品资质)
3. Already locked by the player (`is_locked` — 玩家已锁定)
4. Currently in combat team or working in homestead (`is_in_team` / `is_working`)
5. Codex-unique last remaining specimen (`species_counts.get(species_id, 0) <= 1` when
   `protect_last_of_species=True`, default True)
6. Any gold-tier gene (`rarity >= 5` in `pet_dna`: `·卓越`, species-signature innate DNA `536xxx`,
   and rare super-gold DNA `5338xx` such as 全能 / 超凡 / 大力士) OR `6SSS` OR `sss_count >= min_sss_count`
   (default >= 3 SSS).

All DNA factor IDs, rarities, grade scores, negative white traits (`type == 4`, `grade_score < 0`),
combat/utility/survival/debuff categories (`pet_dna_type` 1..5), and homestead work talents
(`HomeTalent`) are loaded directly from APC's self-contained packaged keyword modules
(`tasks.kibo.keywords.KiboDna`, `tasks.kibo.keywords.KiboSpecies`, `tasks.home.keywords.HomeTalent`),
so this module works identically in both dev environments and packaged desktop builds without needing
unpacked `/root/AzurPromiliaData`.
"""
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

from tasks.kibo.keywords import KiboDna, KiboSpecies

try:
    from tasks.home.keywords import HomeTalent
except ImportError:  # pragma: no cover - stripped environment fallback
    HomeTalent = None

# pet_dna_type mapping (tables/pet_dna_type.json)
DNA_TYPE_CATEGORY: Dict[int, str] = {
    1: 'combat',    # 伤害提升类
    2: 'utility',   # 特殊效能类
    3: 'survival',  # 生存增强类
    4: 'negative',  # 自身减益类 (white/grey negative traits)
    5: 'debuff',    # 目标削弱类
}

# Stat letter grade rank ordering (tables/pet_grade.json)
STAT_GRADE_RANK: Dict[str, int] = {
    'F': 1,
    'E': 2,
    'D': 3,
    'C': 4,
    'B': 5,
    'A': 6,
    'S': 7,
    'SS': 8,
    'SSS': 9,
}

# Explicit DNA quality suffixes in `pet_dna` (`X·普通` / `X·优良` / `X·卓越`)
DNA_TIER_SUFFIXES: Tuple[str, ...] = ('普通', '优良', '卓越')

# Leading/trailing OCR wrapper noise and level/colour tags
_RE_EDGE_NOISE = re.compile(
    r'^[\s【】\[\]()（）「」『』<>《》★☆◆◇●○•·:：,，;；!！?？"\'~`\-—_|/+*]+'
    r'|[\s【】\[\]()（）「」『』<>《》★☆◆◇●○•·:：,，;；!！?？"\'~`\-—_|/+*]+$'
)
_RE_TRAILING_TAG = re.compile(
    r'(?:\s*(?:lv\.?\s*\d+|\d+\s*级|[+＋]\s*\d+|[ⅢⅡⅠ]|'
    r'[\(\[（【]\s*(?:金|紫|蓝|绿|白|灰|负|稀有|普通|优良|卓越|先天|后天)\s*[\)\]）】])'
    r'|\s+(?:III|II|I))+$',
    re.IGNORECASE,
)
_RE_DOT_SEP = re.compile(r'[\s·・•\.。．\-—_,，、/]+')
_RE_CJK = re.compile(r'[\u4e00-\u9fff]')


@dataclass(frozen=True)
class GeneEntry:
    """Canonicalized Kibo DNA factor or homestead work talent."""
    dna_id: int
    name: str
    raw_text: str
    rarity: int
    grade: str            # 'white' (negative) | 'blue' | 'purple' | 'gold' | 'work' | 'unknown'
    is_negative: bool
    is_gold: bool
    category: str         # 'combat' | 'utility' | 'survival' | 'negative' | 'debuff' | 'work' | 'unknown'
    grade_score: int = 0
    talent_type: int = 0  # 1=innate(先天), 2=acquired(后天), 0=work/unknown
    matched: bool = True


@dataclass
class KiboRecord:
    """Structured snapshot of one Kibo specimen in `奇波小屋` (KiboBox)."""
    species_id: int
    species_name: str = ''
    is_shiny: bool = False
    is_starlight: bool = False
    is_rare: bool = False
    has_crown: bool = False
    is_locked: bool = False
    is_in_team: bool = False
    is_working: bool = False
    stats: Dict[str, str] = field(default_factory=dict)
    genes: List[str] = field(default_factory=list)
    level: int = 1
    slot_index: int = 0
    # A factor chip in gold, known by its colour even when its name was not read
    has_gold_factor: bool = False
    # Parts of the panel that were not read ('name', 'grades', 'factors' ...). A kibo with any is never released:
    # what was not seen may be the best of it
    unread: Tuple[str, ...] = ()


@dataclass
class BoxReleasePolicy:
    """
    User-configurable cleanup policy for KiboBox.

    Unbreakable hard-lock invariants (`is_shiny`, `is_starlight`, `is_rare`, `has_crown`, `is_locked`,
    `is_in_team`, `is_working`, any gold-tier gene, `6SSS`, and `protect_last_of_species` when enabled)
    ALWAYS take precedence over every release rule below. So do an unread panel and `min_purple_genes`, which keep a
    kibo without locking it in the game.
    """
    protect_last_of_species: bool = True
    min_sss_count: int = 3
    cull_negative_traits: bool = True
    min_purple_genes: int = 0
    min_ss_plus_count: int = 0
    min_level_keep: int = 0
    keep_work_traits: bool = False
    keep_gene_names: Tuple[str, ...] = ()
    keep_species_ids: Tuple[int, ...] = ()
    max_copies_per_species: int = 0


@dataclass(frozen=True)
class KeepDecision:
    """Decision for one Kibo specimen: keep it, lock it, and human/machine-readable reasons."""
    keep: bool
    lock: bool
    reasons: Tuple[str, ...] = ()
    # Kept without a lock, but no cap on copies may release it either
    never_release: bool = False


def _dna_grade(rarity: int, dna_type: int, grade_score: int) -> Tuple[str, bool, bool]:
    """
    Map `pet_dna` (`rarity`, `type`, `gradeScore`) to `(grade, is_negative, is_gold)`.

    Verified directly against `tables-3325092/tables/pet_dna.json` + `common_item.json` + `rarity.json`:
    - rarity 1/2 (`type == 4`, `gradeScore < 0`): negative white/grey traits (-42 / -26)
    - rarity 3 (`·普通`, `gradeScore == 257`, fruit rarity=2): blue
    - rarity 4 (`·优良`, `gradeScore == 384`, fruit rarity=3): purple
    - rarity 5 (`·卓越` & 536xxx innate signature DNA, `gradeScore == 512`, fruit rarity=4): gold
    - rarity 6 (24 rare super-gold DNA `5338xx`, `gradeScore == 639`): gold
    """
    if dna_type == 4 or grade_score < 0 or rarity in (1, 2):
        return 'white', True, False
    if rarity >= 5:
        return 'gold', False, True
    if rarity == 4:
        return 'purple', False, False
    if rarity == 3:
        return 'blue', False, False
    return 'unknown', False, False


def _dotless(text: str) -> str:
    return _RE_DOT_SEP.sub('', text)


def _clean_ocr_text(raw: str) -> str:
    text = unicodedata.normalize('NFKC', str(raw or '')).strip()
    if not text:
        return ''
    text = _RE_EDGE_NOISE.sub('', text)
    # Remove trailing Lv / roman numeral / colour tag noise iteratively
    prev = None
    while text != prev:
        prev = text
        text = _RE_TRAILING_TAG.sub('', text).strip()
        text = _RE_EDGE_NOISE.sub('', text)
    return text


def _extract_tier(text: str) -> str:
    for tier in DNA_TIER_SUFFIXES:
        if text.endswith(tier) or f'·{tier}' in text:
            return tier
    return ''


def _levenshtein(a: str, b: str, limit: int = 2) -> int:
    if a == b:
        return 0
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i]
        row_min = i
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            val = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
            curr.append(val)
            if val < row_min:
                row_min = val
        if row_min > limit:
            return limit + 1
        prev = curr
    return prev[-1]


@dataclass(frozen=True)
class _CatalogEntry:
    dna_id: int
    name: str
    rarity: int
    grade: str
    is_negative: bool
    is_gold: bool
    category: str
    grade_score: int
    talent_type: int
    tier: str
    dotless_key: str

    def to_gene(self, raw_text: str) -> GeneEntry:
        return GeneEntry(
            dna_id=self.dna_id,
            name=self.name,
            raw_text=raw_text,
            rarity=self.rarity,
            grade=self.grade,
            is_negative=self.is_negative,
            is_gold=self.is_gold,
            category=self.category,
            grade_score=self.grade_score,
            talent_type=self.talent_type,
            matched=True,
        )


class _GeneCatalog:
    def __init__(self):
        self.by_id: Dict[int, _CatalogEntry] = {}
        self.by_kw_name: Dict[str, _CatalogEntry] = {}
        self.by_exact: Dict[str, _CatalogEntry] = {}
        self.by_dotless: Dict[str, _CatalogEntry] = {}
        self.by_jp: Dict[str, _CatalogEntry] = {}
        self.entries: List[_CatalogEntry] = []

        # 1. Load all 234 KiboDna entries from packaged keywords
        for dna in sorted(KiboDna.instances.values(), key=lambda d: (-d.rarity, -d.grade_score, d.id)):
            grade, is_neg, is_gold = _dna_grade(dna.rarity, dna.type, dna.grade_score)
            category = DNA_TYPE_CATEGORY.get(dna.type, 'unknown')
            name = dna.cn or dna.name
            dkey = _dotless(name)
            entry = _CatalogEntry(
                dna_id=dna.id,
                name=name,
                rarity=dna.rarity,
                grade=grade,
                is_negative=is_neg,
                is_gold=is_gold,
                category=category,
                grade_score=dna.grade_score,
                talent_type=dna.talent_type,
                tier=_extract_tier(name),
                dotless_key=dkey,
            )
            self.by_id[dna.id] = entry
            self.by_kw_name[dna.name.lower()] = entry
            self.by_exact.setdefault(name, entry)
            self.by_dotless.setdefault(dkey, entry)
            if dna.jp:
                self.by_jp.setdefault(dna.jp, entry)
                self.by_jp.setdefault(_dotless(dna.jp), entry)
            self.entries.append(entry)

        # 2. Load all HomeTalent work traits (deduplicated by canonical CN name)
        if HomeTalent is not None:
            seen_work: set = set()
            for talent in sorted(HomeTalent.instances.values(), key=lambda t: (-t.level, t.id)):
                if not talent.cn or talent.cn in seen_work:
                    continue
                seen_work.add(talent.cn)
                dkey = _dotless(talent.cn)
                entry = _CatalogEntry(
                    dna_id=0,
                    name=talent.cn,
                    rarity=0,
                    grade='work',
                    is_negative=False,
                    is_gold=False,
                    category='work',
                    grade_score=0,
                    talent_type=0,
                    tier='',
                    dotless_key=dkey,
                )
                self.by_exact.setdefault(talent.cn, entry)
                self.by_dotless.setdefault(dkey, entry)
                if talent.jp:
                    self.by_jp.setdefault(talent.jp, entry)
                self.entries.append(entry)

        # Unique canonical entries ordered longest dotless key first for substring matching
        unique_by_key = list(self.by_dotless.values())
        self.sorted_by_len: List[_CatalogEntry] = sorted(
            unique_by_key,
            key=lambda e: (-len(e.dotless_key), -e.rarity, e.dna_id),
        )


@lru_cache(maxsize=1)
def _gene_catalog() -> _GeneCatalog:
    return _GeneCatalog()


def dna_catalog() -> Dict[str, GeneEntry]:
    """Return a read-only mapping of canonical gene/work-trait Chinese names to `GeneEntry`."""
    cat = _gene_catalog()
    return {name: entry.to_gene(name) for name, entry in cat.by_exact.items()}


def _match_single_gene(raw: str, cat: _GeneCatalog) -> Optional[GeneEntry]:
    raw_str = str(raw or '')
    cleaned = _clean_ocr_text(raw_str)
    if not cleaned:
        return None

    # 1. Direct ID or KiboDna_<id> keyword reference
    if cleaned.isdigit():
        hit = cat.by_id.get(int(cleaned))
        if hit is not None:
            return hit.to_gene(raw_str)
    kw_hit = cat.by_kw_name.get(cleaned.lower())
    if kw_hit is not None:
        return kw_hit.to_gene(raw_str)

    # 2. Exact match on canonical name, dotless form, or JP text
    if cleaned in cat.by_exact:
        return cat.by_exact[cleaned].to_gene(raw_str)
    compact = _dotless(cleaned)
    if compact in cat.by_dotless:
        return cat.by_dotless[compact].to_gene(raw_str)
    if cleaned in cat.by_jp:
        return cat.by_jp[cleaned].to_gene(raw_str)
    if compact in cat.by_jp:
        return cat.by_jp[compact].to_gene(raw_str)

    tier_hint = _extract_tier(compact)

    # 3. Longest-key substring match (handles prefixes/suffixes like "先天因子:全能" or "★无孔不入(金)")
    for entry in cat.sorted_by_len:
        if len(entry.dotless_key) < 2:
            continue
        if tier_hint and entry.tier and entry.tier != tier_hint:
            continue
        if entry.dotless_key in compact:
            return entry.to_gene(raw_str)

    # 4. Bounded edit-distance-1 fuzzy match for noisy OCR on >= 3-char keys (never crosses tiers)
    if len(compact) >= 3 and _RE_CJK.search(compact):
        best_dist = 2
        best_entries: List[_CatalogEntry] = []
        for entry in cat.sorted_by_len:
            if len(entry.dotless_key) < 3:
                continue
            if tier_hint and entry.tier != tier_hint:
                continue
            if not tier_hint and entry.tier and not any(t in compact for t in DNA_TIER_SUFFIXES):
                # Allow 1-char OCR typo inside the tier suffix itself (e.g. 勇敢卓超 -> 勇敢·卓越)
                if len(compact) != len(entry.dotless_key):
                    continue
            dist = _levenshtein(compact, entry.dotless_key, limit=1)
            if dist < best_dist:
                best_dist = dist
                best_entries = [entry]
            elif dist == best_dist and dist <= 1:
                best_entries.append(entry)
        if best_dist == 1 and best_entries:
            unique_names = {e.name for e in best_entries}
            if len(unique_names) == 1:
                return best_entries[0].to_gene(raw_str)

    return GeneEntry(
        dna_id=0,
        name=cleaned,
        raw_text=raw_str,
        rarity=0,
        grade='unknown',
        is_negative=False,
        is_gold=False,
        category='unknown',
        grade_score=0,
        talent_type=0,
        matched=False,
    )


def parse_kibo_genes(texts: Union[str, Iterable[str]]) -> List[GeneEntry]:
    """
    Normalize noisy OCR strings into canonical `GeneEntry` objects with grade, negative flag,
    gold flag, and category (`combat` / `utility` / `survival` / `negative` / `debuff` / `work`).

    Args:
        texts: Iterable of raw OCR strings (or a single string; multiline strings are split by line)

    Returns:
        list[GeneEntry]: Parsed gene entries (skipping empty / whitespace-only inputs)
    """
    if not texts:
        return []
    if isinstance(texts, str):
        items: List[str] = [line for line in texts.splitlines() if line.strip()]
    else:
        items = []
        for t in texts:
            if t is None:
                continue
            s = str(t)
            if '\n' in s:
                items.extend(line for line in s.splitlines() if line.strip())
            elif s.strip():
                items.append(s)

    cat = _gene_catalog()
    out: List[GeneEntry] = []
    for raw in items:
        entry = _match_single_gene(raw, cat)
        if entry is not None:
            out.append(entry)
    return out


def is_gold_gene(text: str) -> bool:
    """True if `text` resolves to a gold-tier DNA gene (`rarity >= 5`)."""
    parsed = parse_kibo_genes([text])
    return bool(parsed and parsed[0].is_gold)


def is_negative_gene(text: str) -> bool:
    """True if `text` resolves to a negative white DNA trait (`type == 4` / `grade_score < 0`)."""
    parsed = parse_kibo_genes([text])
    return bool(parsed and parsed[0].is_negative)


def normalize_stat_grade(value: str) -> str:
    """Normalize a single stat grade string (e.g. `' sss '` / `'ＳＳ'` -> `'SSS'` / `'SS'`)."""
    cleaned = unicodedata.normalize('NFKC', str(value or '')).strip().upper()
    cleaned = re.sub(r'[^A-Z]', '', cleaned)
    return cleaned if cleaned in STAT_GRADE_RANK else ''


def count_stat_grades(stats: Mapping[str, str]) -> Dict[str, int]:
    """Count normalized stat letter grades across a Kibo's six stats."""
    counts: Dict[str, int] = {}
    for val in (stats or {}).values():
        g = normalize_stat_grade(val)
        if g:
            counts[g] = counts.get(g, 0) + 1
    return counts


def _species_key(kibo: KiboRecord) -> Union[int, str]:
    if kibo.species_id and kibo.species_id > 0:
        return int(kibo.species_id)
    if kibo.species_name:
        sp = KiboSpecies.find_or_none(kibo.species_name)
        if sp is not None:
            return int(sp.id)
        return kibo.species_name.strip()
    return 0


def _lookup_species_count(kibo: KiboRecord, species_counts: Mapping) -> int:
    sid = kibo.species_id
    if sid and sid > 0:
        if sid in species_counts:
            return int(species_counts[sid])
        if str(sid) in species_counts:
            return int(species_counts[str(sid)])
    key = _species_key(kibo)
    if key in species_counts:
        return int(species_counts[key])
    if str(key) in species_counts:
        return int(species_counts[str(key)])
    if kibo.species_name and kibo.species_name in species_counts:
        return int(species_counts[kibo.species_name])
    return 0


def _kibo_quality_key(kibo: KiboRecord, parsed_genes: Sequence[GeneEntry]) -> tuple:
    """
    Deterministic quality ranking key (higher is better) used to choose which specimens
    to preserve when enforcing `reserve_per_species` or `max_copies_per_species`.
    """
    has_negative = any(g.is_negative for g in parsed_genes)
    dna_score = sum(g.grade_score for g in parsed_genes if g.matched)
    stat_counts = count_stat_grades(kibo.stats)
    sss = stat_counts.get('SSS', 0)
    ss = stat_counts.get('SS', 0)
    s_cnt = stat_counts.get('S', 0)
    stat_sum = sum(STAT_GRADE_RANK[g] * c for g, c in stat_counts.items())
    positive_genes = sum(1 for g in parsed_genes if g.matched and not g.is_negative)
    return (
        0 if has_negative else 1,
        dna_score,
        sss,
        ss,
        s_cnt,
        stat_sum,
        positive_genes,
        int(kibo.level),
        -int(kibo.slot_index),
    )


def _hard_lock_reasons(
    kibo: KiboRecord,
    policy: BoxReleasePolicy,
    parsed_genes: Sequence[GeneEntry],
    stat_counts: Mapping[str, int],
    species_counts: Optional[Mapping] = None,
) -> List[str]:
    """
    Evaluate all 6 UNBREAKABLE hard-lock invariants.
    Any non-empty return MUST produce `KeepDecision(keep=True, lock=True, ...)`.
    """
    reasons: List[str] = []

    # Invariant 1: 异色 / 星彩 / 珍迹
    if kibo.is_shiny:
        reasons.append('hard_lock:shiny')
    if kibo.is_starlight:
        reasons.append('hard_lock:starlight')
    if kibo.is_rare:
        reasons.append('hard_lock:rare')

    # Invariant 2: 皇冠 / 极品资质
    if kibo.has_crown:
        reasons.append('hard_lock:crown')

    # Invariant 3: 玩家已锁定
    if kibo.is_locked:
        reasons.append('hard_lock:locked')

    # Invariant 4: 编队中 / 家园工作中
    if kibo.is_in_team:
        reasons.append('hard_lock:in_team')
    if kibo.is_working:
        reasons.append('hard_lock:working')

    # Invariant 5: Codex-unique last specimen
    if policy.protect_last_of_species and species_counts is not None:
        if _lookup_species_count(kibo, species_counts) <= 1:
            reasons.append('hard_lock:last_of_species')

    # Invariant 6: Any gold-tier gene (金色词条) OR 6SSS OR configured min_sss_count
    gold_genes = [g.name for g in parsed_genes if g.is_gold]
    if gold_genes:
        reasons.append(f'hard_lock:gold_gene:{",".join(dict.fromkeys(gold_genes))}')
    elif kibo.has_gold_factor:
        reasons.append('hard_lock:gold_factor')

    sss_count = stat_counts.get('SSS', 0)
    if sss_count >= 6:
        reasons.append('hard_lock:6sss')
    elif policy.min_sss_count > 0 and sss_count >= policy.min_sss_count:
        reasons.append(f'hard_lock:sss_count:{sss_count}>={policy.min_sss_count}')

    return reasons


def evaluate_kibo(
    kibo: KiboRecord,
    policy: Optional[BoxReleasePolicy] = None,
    species_counts: Optional[Mapping] = None,
) -> KeepDecision:
    """
    Evaluate a single Kibo specimen and decide whether to keep and/or lock it.

    All 6 unbreakable hard-lock invariants are checked FIRST and immediately return
    `KeepDecision(keep=True, lock=True, reasons=...)`, regardless of `cull_negative_traits`
    or any other user policy rule.

    Args:
        kibo: Specimen record to evaluate
        policy: Optional cleanup policy (defaults to `BoxReleasePolicy()`)
        species_counts: Optional mapping `species_id -> total specimen count in box`
            used for codex-unique last-specimen protection

    Returns:
        KeepDecision: `(keep, lock, reasons)`
    """
    if policy is None:
        policy = BoxReleasePolicy()

    parsed_genes = parse_kibo_genes(kibo.genes)
    stat_counts = count_stat_grades(kibo.stats)

    # 1. UNBREAKABLE HARD-LOCK INVARIANTS (cannot be overridden by any user rule)
    hard = _hard_lock_reasons(kibo, policy, parsed_genes, stat_counts, species_counts=species_counts)
    if hard:
        return KeepDecision(keep=True, lock=True, reasons=tuple(hard))

    # 2. Nothing is judged by a panel that was not read
    if kibo.unread:
        return KeepDecision(keep=True, lock=False, reasons=(f'unread:{",".join(kibo.unread)}',), never_release=True)

    # 3. Purple factors stay whatever else the kibo carries (KiboBox.KeepPurpleGenes)
    purple_count = sum(1 for g in parsed_genes if g.grade == 'purple')
    if policy.min_purple_genes > 0 and purple_count >= policy.min_purple_genes:
        return KeepDecision(keep=True, lock=False, never_release=True,
                            reasons=(f'policy:purple_genes:{purple_count}>={policy.min_purple_genes}',))

    # 4. Negative white trait culling (only applies to non-hard-locked specimens)
    neg_genes = [g.name for g in parsed_genes if g.is_negative]
    if policy.cull_negative_traits and neg_genes:
        return KeepDecision(
            keep=False,
            lock=False,
            reasons=(f'cull:negative_trait:{",".join(dict.fromkeys(neg_genes))}',),
        )

    # 5. Soft user keep rules (keep=True, lock=False)
    soft_reasons: List[str] = []
    if policy.keep_species_ids and (
        kibo.species_id in policy.keep_species_ids or _species_key(kibo) in policy.keep_species_ids
    ):
        soft_reasons.append(f'policy:keep_species:{_species_key(kibo)}')
    if policy.min_level_keep > 0 and kibo.level >= policy.min_level_keep:
        soft_reasons.append(f'policy:level:{kibo.level}>={policy.min_level_keep}')

    ss_plus = stat_counts.get('SSS', 0) + stat_counts.get('SS', 0)
    if policy.min_ss_plus_count > 0 and ss_plus >= policy.min_ss_plus_count:
        soft_reasons.append(f'policy:ss_plus:{ss_plus}>={policy.min_ss_plus_count}')

    if policy.keep_work_traits:
        work_names = [g.name for g in parsed_genes if g.category == 'work']
        if work_names:
            soft_reasons.append(f'policy:work_trait:{",".join(dict.fromkeys(work_names))}')

    if policy.keep_gene_names:
        wanted = {e.name for e in parse_kibo_genes(policy.keep_gene_names)} | {
            _clean_ocr_text(n) for n in policy.keep_gene_names if _clean_ocr_text(n)
        }
        matched_wanted = [g.name for g in parsed_genes if g.name in wanted]
        if matched_wanted:
            soft_reasons.append(f'policy:keep_gene:{",".join(dict.fromkeys(matched_wanted))}')

    if soft_reasons:
        return KeepDecision(keep=True, lock=False, reasons=tuple(soft_reasons))

    return KeepDecision(keep=False, lock=False, reasons=('release:below_threshold',))


def plan_box_cleanup(
    kibos: Sequence[KiboRecord],
    policy: Optional[BoxReleasePolicy] = None,
    reserve_per_species: int = 1,
) -> Tuple[List[KiboRecord], List[KiboRecord]]:
    """
    Partition a batch of Kibo specimens into `(to_keep, to_release)`.

    Safety guarantees:
    - Every specimen matching any unbreakable hard-lock invariant is ALWAYS in `to_keep`, and so is one whose panel
      was not read or that `never_release` covers.
    - No species is EVER dropped below `effective_reserve = max(reserve_per_species,
      1 if policy.protect_last_of_species else 0)` even when all duplicates fail soft thresholds;
      the highest-quality specimen(s) of that species are automatically promoted into `to_keep`.
    - `len(to_keep) + len(to_release) == len(kibos)` with original relative order preserved.

    Args:
        kibos: Sequence of Kibo specimens currently in the box
        policy: Optional cleanup policy (defaults to `BoxReleasePolicy()`)
        reserve_per_species: Minimum specimens to retain per species (default 1)

    Returns:
        tuple[list[KiboRecord], list[KiboRecord]]: `(to_keep, to_release)`
    """
    if policy is None:
        policy = BoxReleasePolicy()
    if not kibos:
        return [], []

    species_keys = [_species_key(k) for k in kibos]
    counts = Counter(species_keys)
    by_species: Dict[Union[int, str], List[int]] = defaultdict(list)
    for idx, skey in enumerate(species_keys):
        by_species[skey].append(idx)

    decisions: List[KeepDecision] = []
    parsed_all: List[List[GeneEntry]] = []
    kept_set: set = set()
    hard_locked_set: set = set()

    for idx, kibo in enumerate(kibos):
        parsed = parse_kibo_genes(kibo.genes)
        parsed_all.append(parsed)
        dec = evaluate_kibo(kibo, policy, species_counts=counts)
        decisions.append(dec)
        if dec.keep:
            kept_set.add(idx)
        if dec.lock or dec.never_release:
            hard_locked_set.add(idx)

    effective_reserve = max(int(reserve_per_species), 1 if policy.protect_last_of_species else 0)

    # Enforce per-species reserve floor: never drop any species below effective_reserve
    for _skey, indices in by_species.items():
        kept_in_group = [i for i in indices if i in kept_set]
        if len(kept_in_group) < effective_reserve:
            deficit = effective_reserve - len(kept_in_group)
            candidates = [i for i in indices if i not in kept_set]
            candidates.sort(key=lambda i: _kibo_quality_key(kibos[i], parsed_all[i]), reverse=True)
            for promote_idx in candidates[:deficit]:
                kept_set.add(promote_idx)

        # Optional soft cap on non-hard-locked copies per species (never demotes hard-locked or reserve)
        if policy.max_copies_per_species > 0:
            cap = max(int(policy.max_copies_per_species), effective_reserve)
            kept_in_group = [i for i in indices if i in kept_set]
            if len(kept_in_group) > cap:
                soft_kept = [i for i in kept_in_group if i not in hard_locked_set]
                soft_kept.sort(key=lambda i: _kibo_quality_key(kibos[i], parsed_all[i]))
                excess = len(kept_in_group) - cap
                for demote_idx in soft_kept[:excess]:
                    kept_set.discard(demote_idx)

    # Final invariant guard: hard-locked specimens can NEVER enter release
    kept_set |= hard_locked_set

    to_keep = [kibos[i] for i in range(len(kibos)) if i in kept_set]
    to_release = [kibos[i] for i in range(len(kibos)) if i not in kept_set]
    return to_keep, to_release
