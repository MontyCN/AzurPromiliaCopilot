"""
Official in-game 探索度 (Explore Progress) panel OCR auditor and closed-loop RouteRecord reconciler.

Reads the real per-subregion counts directly from the game's Adventure Map (`冒险地图 -> 探索度`)
across all 5 sub-regions of 新芽山谷 (100000) and all 4 sub-regions of 弗利斯城邦 (101000):
- Top counters: 奇波解谜 (puzzle), 探索挑战 (challenge), 乌咪 (wumi), 星律 (astraxiom)
- Accordion rows: 星结奇波 (kibo_catch), 星脉激活 (teleports), 建造增效设施 (facilities),
  强敌挑战 (bosses), 拍照点 (scenic)

When the official game panel reports `done < total` for a collectible category in a sub-region while
local `RouteRecord` already marked every target of that `(region_id, category)` done (e.g. a floating
星律 missed from the ground or a puzzle skipped before 9-slot grid setup), `reconcile_route_record()`
automatically reopens that sub-region's category so `WorldCollectibles` closes the gap to true 100%.
"""
import re
from time import time as _unix_time
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.explore.asset import EXPLORE_PANEL_CHECK
from assets.map.bigmap.asset import BIGMAP_EXPLORE
from module.base.button import ClickButton
from module.base.words import has_any_word
from module.ocr.ocr import Ocr
from tasks.base.popup import EXPLORE_SECRET_CLOSE, OCR_CLICK_BLANK
from tasks.explore.collectibles import (
    BIGMAP_EXPLORE_BUTTON,
    PUZZLE_OBJECT_KINDS,
)
from tasks.explore.minigames.data import (
    GUARDED_CHEST_CHALLENGE_TYPES, exploration_challenge_targets, minigame_spec, minigame_targets,
)
from tasks.map.keywords import MapPlane, MapRegion
from tasks.map.route.extra import boss_chest_targets, boss_targets, facility_targets, scenic_targets, story_object_ids
from tasks.map.route.target import select_targets

# 1280x720 Adventure Map / 探索度 panel controls (live-calibrated 2026-12-06)
EXPLORE_REGION_PREV = ClickButton((778, 72, 824, 110), name='EXPLORE_REGION_PREV')
EXPLORE_REGION_NEXT = ClickButton((1205, 72, 1252, 110), name='EXPLORE_REGION_NEXT')
EXPLORE_REWARD_GIFT = ClickButton((635, 450, 715, 525), name='EXPLORE_REWARD_GIFT')

OCR_EXPLORE_REGION_TITLE = Ocr((850, 62, 1170, 118), name='OCR_EXPLORE_REGION_TITLE')
OCR_EXPLORE_PERCENT = Ocr((925, 126, 1095, 170), name='OCR_EXPLORE_PERCENT')
# Tight single-line ratio boxes below the 4 category labels (y=234..268 avoids icon/label bleed)
OCR_EXPLORE_PUZZLE = Ocr((782, 234, 882, 268), name='OCR_EXPLORE_PUZZLE')
OCR_EXPLORE_CHALLENGE = Ocr((902, 234, 1002, 268), name='OCR_EXPLORE_CHALLENGE')
OCR_EXPLORE_WUMI = Ocr((1022, 234, 1122, 268), name='OCR_EXPLORE_WUMI')
OCR_EXPLORE_ASTRAXIOM = Ocr((1140, 234, 1244, 268), name='OCR_EXPLORE_ASTRAXIOM')
OCR_EXPLORE_ACCORDION = Ocr((770, 270, 1255, 715), name='OCR_EXPLORE_ACCORDION')
OCR_EXPLORE_PLANE_LV = Ocr((545, 615, 705, 695), name='OCR_EXPLORE_PLANE_LV')
# Regional exploration reward dialog (`城邦秘藏` / `山谷秘藏`, live-calibrated 2026-12-06):
# Gold-bordered claimable reward cards sit in the right column (x=795..1235, y=300..590) with a red
# notification dot near x=1224..1238 along each claimable card's upper-right edge.
EXPLORE_REWARD_CARD_ROWS = (
    ClickButton((860, 355, 1120, 420), name='EXPLORE_REWARD_CARD_1'),
    ClickButton((860, 490, 1120, 555), name='EXPLORE_REWARD_CARD_2'),
    ClickButton((860, 210, 1120, 275), name='EXPLORE_REWARD_CARD_0'),
)
EXPLORE_REWARD_BLANK_TAP = ClickButton((560, 620, 680, 665), name='EXPLORE_REWARD_BLANK_TAP')

_RATIO_RE = re.compile(r'(\d+)\s*[/／]\s*(\d+)')
_PERCENT_RE = re.compile(r'(\d{1,3})\s*%')
_LV_RE = re.compile(r'lv\.?\s*(\d+)', re.IGNORECASE)

# The label in CN, then in JP (キボとスターリンクする【12/13】, 星脈の活性化【2/2】, ...)
ACCORDION_LABELS = (
    ('kibo_catch', ('星结奇波', '星结', 'スターリンク')),
    ('teleports', ('星脉激活', '星脉', '星脈の活性', '星脈')),
    ('facilities', ('建造增效设施', '增效设施', '建造增效', '効率アップ設備', '設備を建設')),
    ('bosses', ('强敌挑战', '强敌', 'エリート挑戦', 'エリート')),
    ('scenic', ('拍照点', '景观点', '撮影スポット', '撮影')),
)


def parse_ratio(text: str) -> Optional[Tuple[int, int]]:
    """
    Extract `(done, total)` from OCR text like `'17/28'` or `'拍照点【1/2】'`.
    Also recovers thin-slash OCR misreads where `'/'` is read as `'1'` between two single digits
    (e.g. `'316'` -> `(3, 6)`, `'919'` -> `(9, 9)`, `'019'` -> `(0, 9)`).
    """
    raw = str(text or '').strip()
    m = _RATIO_RE.search(raw)
    if m:
        done, total = int(m.group(1)), int(m.group(2))
        if total > 0 and done <= total:
            return done, total
        return None
    digits = re.sub(r'\D', '', raw)
    if len(digits) == 3 and digits[1] == '1':
        done, total = int(digits[0]), int(digits[2])
        if total > 0 and done <= total:
            return done, total
    return None


def parse_challenge_ratio(text: str, plane: int, region_id: Optional[int]) -> Optional[Tuple[int, int]]:
    """Recover a '/' read as '1' only with an independently known regional denominator."""
    raw = str(text or '').strip()
    if _RATIO_RE.search(raw):
        # A visible slash is authoritative even when a patch changes the catalogue.
        return parse_ratio(raw)
    if not region_id or not raw.isascii() or not raw.isdigit():
        return None
    expected = sum(t.region == region_id for t in exploration_challenge_targets(plane))
    if expected <= 0:
        return None
    prefix = raw.removesuffix(f'1{expected}')
    if not prefix or prefix == raw or len(prefix) > len(str(expected)):
        return None
    done = int(prefix)
    if str(done) == prefix and done <= expected:
        return done, expected
    return None


def parse_percent(text: str) -> Optional[int]:
    """Extract integer percentage `0..100` from OCR text like `'53%'`."""
    m = _PERCENT_RE.search(str(text or ''))
    if not m:
        return None
    val = int(m.group(1))
    return val if 0 <= val <= 100 else None


def parse_accordion_rows(lines: Iterable[str]) -> Dict[str, Tuple[int, int]]:
    """Parse right-side accordion headers (`星结奇波【23/33】`, `拍照点【1/2】`, etc.)."""
    out: Dict[str, Tuple[int, int]] = {}
    for raw in lines:
        cleaned = str(raw or '').replace(' ', '')
        ratio = parse_ratio(cleaned)
        if ratio is None:
            continue
        for key, keywords in ACCORDION_LABELS:
            if key not in out and any(kw in cleaned for kw in keywords):
                out[key] = ratio
                break
    return out


def match_region_by_name(plane: int, title: str) -> Optional[MapRegion]:
    """Match an OCR'd region header (e.g. `'狼嚎平原'`) to its `MapRegion` keyword on `plane`."""
    pid = MapPlane.find(plane).id
    cleaned = re.sub(r'\s+', '', str(title or ''))
    if not cleaned:
        return None
    regions = [r for r in MapRegion.instances.values() if r.plane_id == pid]
    # The header is in the language of the game, the region has its name in every language
    for r in regions:
        for name in (r.cn, r.jp):
            if name and (name == cleaned or name in cleaned):
                return r
    # 1-char OCR tolerance (e.g. '狼哓平原' -> '狼嚎平原')
    best, best_score = None, 0
    for r in regions:
        for name in (r.cn, r.jp):
            if not name:
                continue
            overlap = sum(1 for ch in name if ch in cleaned)
            if overlap > best_score and overlap >= max(len(name) - 1, 2):
                best, best_score = r, overlap
    return best


@dataclass(frozen=True)
class RegionExploreStats:
    """Official in-game 探索度 counts read from one sub-region tab."""
    plane: int
    region_id: Optional[int]
    region_cn: str
    percent: Optional[int] = None
    puzzle: Optional[Tuple[int, int]] = None
    challenge: Optional[Tuple[int, int]] = None
    wumi: Optional[Tuple[int, int]] = None
    astraxiom: Optional[Tuple[int, int]] = None
    kibo_catch: Optional[Tuple[int, int]] = None
    teleports: Optional[Tuple[int, int]] = None
    facilities: Optional[Tuple[int, int]] = None
    bosses: Optional[Tuple[int, int]] = None
    scenic: Optional[Tuple[int, int]] = None

    def incomplete_collectible_categories(self) -> List[str]:
        """Collectible categories handled by WorldCollectibles that are still `< 100%` in-game."""
        out = []
        for cat, field in (
            ('scenic', 'scenic'),
            ('astraxiom', 'astraxiom'),
            ('wumi', 'wumi'),
            ('puzzle', 'puzzle'),
            ('facility', 'facilities'),
            ('boss', 'bosses'),
        ):
            pair = getattr(self, field)
            if pair is not None and pair[0] < pair[1]:
                out.append(cat)
        return out

    def format_line(self) -> str:
        def _fmt(pair):
            return f'{pair[0]}/{pair[1]}' if pair is not None else '?'

        pct = f'{self.percent}%' if self.percent is not None else '?%'
        return (
            f'{self.region_cn} ({pct}): '
            f'星律={_fmt(self.astraxiom)}, 乌咪={_fmt(self.wumi)}, '
            f'解谜={_fmt(self.puzzle)}, 拍照={_fmt(self.scenic)}, '
            f'设施={_fmt(self.facilities)}, 强敌={_fmt(self.bosses)}, '
            f'星结={_fmt(self.kibo_catch)}, 挑战={_fmt(self.challenge)}'
        )


def _region_targets_for_category(plane: int, region_id: int, category: str) -> list:
    pid = MapPlane.find(plane).id
    story_ids = story_object_ids(pid)
    if category == 'scenic':
        return [t for t in scenic_targets(pid) if t.region == region_id]
    if category == 'facility':
        return [t for t in facility_targets(pid) if t.region == region_id]
    if category == 'boss':
        return [t for t in boss_targets(pid) if t.region == region_id]
    if category == 'minigame':
        return [t for t in exploration_challenge_targets(pid) if t.region == region_id]
    if category == 'puzzle':
        return [
            t for t in select_targets(pid, categories=list(PUZZLE_OBJECT_KINDS))
            if t.region == region_id and t.object_id not in story_ids
        ]
    if category == 'chest':
        chests = [
            t for t in select_targets(pid, categories=['chest'])
            if t.region == region_id and t.object_id not in story_ids
        ]
        guarded_types = set(GUARDED_CHEST_CHALLENGE_TYPES)
        guarded = [
            t for t in minigame_targets(pid)
            if t.region == region_id and int(getattr(t, 'sub_kind', 0) or 0) in guarded_types
        ]
        b_chests = [t for t in boss_chest_targets(pid) if t.region == region_id]
        return chests + guarded + b_chests
    return [
        t for t in select_targets(pid, categories=[category])
        if t.region == region_id and t.object_id not in story_ids
    ]


_RECONCILE_CATEGORY_FIELDS = (
    ('scenic', 'scenic'),
    ('astraxiom', 'astraxiom'),
    ('wumi', 'wumi'),
    ('puzzle', 'puzzle'),
    ('facility', 'facilities'),
    ('boss', 'bosses'),
    ('minigame', 'challenge'),
)


def _open_explore_group_count(targets, record, category: str) -> int:
    """
    Count open explore targets, deduplicating shared `explore_id` (`ref`) groups for `facility`
    (e.g. 融冬湖 has 5 facility objects across 4 distinct `explore.json` rows).
    """
    avail = [t for t in targets if record.available(t)]
    if category == 'facility':
        return len({t.ref if getattr(t, 'ref', 0) else t.key for t in avail})
    return len(avail)


def _post_snapshot_done_count(targets, record, category: str, snap_ts: Optional[float]) -> int:
    """
    Count targets marked `'done'` strictly after `snap_ts + 1.5s` (`RouteRecord` stores integer seconds),
    deduplicating shared `explore_id` (`ref`) groups for `facility`.
    """
    if record is None or snap_ts is None or snap_ts <= 0:
        return 0
    post = []
    for t in targets:
        entry = record.entries.get(t.key)
        if not entry or not (entry.get('status') == 'done' or entry.get('taken')):
            continue
        if float(entry.get('time', 0.0) or 0.0) > float(snap_ts) + 1.5:
            post.append(t)
    if category == 'facility':
        return len({t.ref if getattr(t, 'ref', 0) else t.key for t in post})
    return len(post)


def _reconcile_bosses(record, targets, official_done, missing, snap_ts=None, done_min_age=0.0, failed_min_age=0.0):
    """
    Bosses of a region whose panel still misses some. An opened first-kill chest proves a boss beaten; a fight that
    only ended (the boss walked home, the squad was revived) may have been taken for a win.

    Args:
        record (RouteRecord):
        targets (list[RouteTarget]): Bosses of the region
        official_done (int): Beaten ones on the panel
        missing (int): The others
        snap_ts (float | None): When the panel was read, None for now
        done_min_age (float): Seconds a 'done' stays before the panel takes it back
        failed_min_age (float): The same for a failure

    Returns:
        int: Entries reopened
    """
    now = _unix_time()
    chests = {chest.ref: chest for plane in {t.plane for t in targets} for chest in boss_chest_targets(plane)}

    def entry_age(target):
        return now - float(record.entries[target.key].get('time', 0) or 0)

    proven, unproven = [], []
    for target in targets:
        chest = chests.get(target.ref)
        done = record.entries.get(target.key, {}).get('status') == 'done'
        if chest is not None and record.entries.get(chest.key, {}).get('status') == 'done':
            proven.append(target)
            if not done:
                logger.info(f'ExplorePanel: boss {target.ref} is beaten, its first-kill chest was opened')
                record.done(target)
        elif done and (snap_ts is None or now - entry_age(target) <= snap_ts + 1.5):
            unproven.append(target)

    reopened = 0
    if len(proven) + len(unproven) > official_done:
        # Which of them the panel does not count is not known: all of the unproven are looked at again
        for target in unproven:
            if entry_age(target) >= done_min_age:
                record.entries.pop(target.key)
                reopened += 1
    if sum(record.available(t) for t in targets) < missing:
        for target in targets:
            if record.entries.get(target.key, {}).get('status') in ('failed', 'skipped', 'unreachable') \
                    and entry_age(target) >= failed_min_age:
                record.entries.pop(target.key)
                reopened += 1
    return reopened


def reconcile_route_record(
    record,
    stats_list: Iterable[RegionExploreStats],
    reopen_chest_on_sub100: bool = True,
    region_ids: Optional[Iterable[int]] = None,
    sync_done_only: bool = False,
    reopen_done_min_age: float = 0.0,
    reopen_when_zero_open: bool = True,
    panel_updated_at: Optional[Dict[int, float]] = None,
    reopen_failed_min_age: float = 0.0,
) -> Dict[str, int]:
    """
    Bidirectional closed-loop reconciliation between official in-game `探索度` counts and `RouteRecord`.

    1. When `done >= total > 0` for `(region_id, category)`, mark any remaining targets in that
       `(region_id, category)` as `done` so `WorldCollectibles` skips already-100% sub-regions.
    2. When `done < total` yet `RouteRecord` has fewer remaining targets than `total - done`, reopen
       stale `'done'` entries of that `(region_id, category)` so `WorldCollectibles` closes the gap.
    3. When `reopen_chest_on_sub100` is True and a sub-region's `percent < 100` even though all of its
       explicit official counters (`puzzle`, `challenge`, `wumi`, `astraxiom`, `kibo_catch`, `teleports`,
       `facilities`, `bosses`, `scenic`) are `100%` (`done >= total`), any missing `%` must come from
       field chests or readable lore books — automatically reopen `chest` & `readable` in that sub-region
       if `RouteRecord` currently has `0` open chests/readables there!

    Returns:
        dict[str, int]: Number of reopened targets per category.
    """
    reopened: Dict[str, int] = {}
    allowed_rids = {int(r) for r in region_ids} if region_ids is not None else None
    for st in stats_list:
        if st.region_id is None:
            continue
        if allowed_rids is not None and int(st.region_id) not in allowed_rids:
            continue
        for cat, field in _RECONCILE_CATEGORY_FIELDS:
            pair = getattr(st, field)
            if pair is None:
                continue
            official_done, official_total = pair
            if official_total <= 0:
                continue
            targets = _region_targets_for_category(st.plane, st.region_id, cat)
            if not targets:
                continue
            if cat == 'minigame' and (len(targets) != official_total or not 0 <= official_done <= official_total):
                # A partial list or an OCR error must not mass-complete a different-sized catalogue.
                continue
            if official_done >= official_total:
                synced = 0
                for t in targets:
                    if cat == 'minigame' and minigame_spec(t.ref).is_three_star:
                        # The regional total does not identify a player's best tier on each board.
                        continue
                    if record.available(t):
                        record.done(t)
                        synced += 1
                if synced:
                    logger.info(
                        f'ExplorePanel sync-done: {st.region_cn} {cat} official={official_done}/{official_total} '
                        f'-> marked {synced} targets done'
                    )
                continue
            if sync_done_only:
                continue
            missing_in_game = official_total - official_done
            if cat == 'boss':
                count = _reconcile_bosses(
                    record, targets, official_done, missing_in_game,
                    snap_ts=panel_updated_at.get(int(st.plane)) if panel_updated_at else None,
                    done_min_age=reopen_done_min_age, failed_min_age=reopen_failed_min_age,
                )
                if count:
                    reopened[cat] = reopened.get(cat, 0) + count
                    logger.info(
                        f'ExplorePanel reconcile: {st.region_cn} boss official={official_done}/{official_total} '
                        f'-> reopened {count} entries'
                    )
                continue
            if cat == 'minigame':
                # A failed or skipped challenge is outstanding even during its cooldown.
                # Comparing only *available* targets cleared all cooldowns and made whole
                # regions replay old failures on every panel refresh.
                unfinished = sum(record.entries.get(t.key, {}).get('status') != 'done' for t in targets)
                if unfinished >= missing_in_game:
                    continue
            already_open = _open_explore_group_count(targets, record, cat)
            if already_open >= missing_in_game:
                continue
            snap_ts = panel_updated_at.get(int(st.plane)) if panel_updated_at else None
            post_snap_done = _post_snapshot_done_count(targets, record, cat, snap_ts)
            if cat == 'minigame' and post_snap_done:
                # The panel may have been captured before both the last success and
                # several retries. Wait for a new scan, even if those retries are cooling.
                continue
            if post_snap_done > 0 and (already_open + post_snap_done) >= missing_in_game:
                # Items were newly collected after this cached panel snapshot was captured; do not wipe
                # fresh `done` records from an older snapshot — `plane_needs_live_calibration` will re-audit live.
                continue
            cleared = 0
            cooling_failed = 0
            now_ts = _unix_time()
            # Step 1: reopen cooling-down failed/skipped/unreachable entries FIRST before touching confirmed `done`s!
            for t in targets:
                entry = record.entries.get(t.key)
                if entry and entry.get('status') in ('failed', 'skipped', 'unreachable'):
                    if cat == 'minigame':
                        cooling_failed += int(not record.available(t))
                        continue
                    ent_age = now_ts - float(entry.get('time', 0.0) or 0.0)
                    if reopen_failed_min_age > 0.0 and ent_age < reopen_failed_min_age:
                        cooling_failed += 1
                        continue
                    record.entries.pop(t.key, None)
                    cleared += 1
            already_open = _open_explore_group_count(targets, record, cat)
            # Step 2: only if open + reopened-failed < official missing count, reopen stale false-positive `done`s.
            # When `already_open == 0` while `missing_in_game > 0`, 100% of targets in this sub-region+category are
            # marked `done` even though the official in-game panel still reports missing items — bypass the age floor
            # when `reopen_when_zero_open` is True so one immediate catch-up pass can recover a fresh false `done`.
            if already_open + cooling_failed < missing_in_game:
                eff_min_age = (
                    0.0 if (reopen_when_zero_open and already_open + cooling_failed == 0) else reopen_done_min_age
                )
                if cat == 'minigame':
                    # PL101003: 11 local vs 10 in-game. Reopen just the discrepancy.
                    # Older stronghold runs could count an egg instead of the treasure.
                    # Check scored challenges last, only if no other entry can explain the gap.
                    targets = sorted(targets, key=lambda t: (
                        minigame_spec(t.ref).is_three_star,
                        t.spawner != 29,
                        record.entries.get(t.key, {}).get('time', 0),
                    ))
                for t in targets:
                    entry = record.entries.get(t.key)
                    if cat == 'minigame':
                        if already_open + cooling_failed + cleared >= missing_in_game:
                            break
                        if not entry or entry.get('status') != 'done':
                            continue
                    if entry and (entry.get('status') == 'done' or entry.get('taken')):
                        ent_age = now_ts - float(entry.get('time', 0.0) or 0.0)
                        if eff_min_age > 0.0 and ent_age < eff_min_age:
                            continue
                        record.entries.pop(t.key, None)
                        cleared += 1
            if cleared:
                reopened[cat] = reopened.get(cat, 0) + cleared
                logger.info(
                    f'ExplorePanel reconcile: {st.region_cn} {cat} official={official_done}/{official_total} '
                    f'(missing={missing_in_game}, open_now={sum(1 for t in targets if record.available(t))}) '
                    f'-> reopened {cleared} entries'
                )

        if not sync_done_only and reopen_chest_on_sub100 and st.percent is not None and st.percent < 100:
            explicit_pairs = [
                getattr(st, f)
                for f in (
                    'puzzle', 'challenge', 'wumi', 'astraxiom',
                    'kibo_catch', 'teleports', 'facilities', 'bosses', 'scenic',
                )
                if getattr(st, f) is not None and getattr(st, f)[1] > 0
            ]
            if len(explicit_pairs) >= 4 and all(d >= tot for d, tot in explicit_pairs):
                chest_ts = _region_targets_for_category(st.plane, st.region_id, 'chest')
                book_ts = _region_targets_for_category(st.plane, st.region_id, 'readable')
                open_untracked = sum(1 for t in (chest_ts + book_ts) if record.available(t))
                if open_untracked == 0 and (chest_ts or book_ts):
                    for cat_name, cat_targets in (('chest', chest_ts), ('readable', book_ts)):
                        c_cleared = 0
                        for t in cat_targets:
                            if t.key in record.entries:
                                record.entries.pop(t.key, None)
                                c_cleared += 1
                        if c_cleared:
                            reopened[cat_name] = reopened.get(cat_name, 0) + c_cleared
                    logger.info(
                        f'ExplorePanel reconcile-sub100: {st.region_cn} official={st.percent}% (<100% while '
                        f'explicit counters are full) -> reopened chests/books for rescan'
                    )
    return reopened


def reconcile_from_panel_store(
    record,
    panel_store,
    planes: Iterable[int] = (100000, 101000),
    reopen_chest_on_sub100: bool = True,
    region_ids: Optional[Iterable[int]] = None,
    sync_done_only: bool = False,
    reopen_done_min_age: float = 0.0,
) -> Dict[str, int]:
    """
    Offline reconciliation of `record` against cached `ExplorePanelStore` snapshots (`< 5 ms`).
    """
    if record is None or panel_store is None:
        return {}
    all_stats: List[RegionExploreStats] = []
    snap_times: Dict[int, float] = {}
    for p in planes:
        pid = MapPlane.find(p).id
        if pid in (100000, 101000):
            all_stats.extend(panel_store.plane_stats(pid))
            ts = panel_store.plane_updated_at(pid) if hasattr(panel_store, 'plane_updated_at') else None
            if ts is not None:
                snap_times[pid] = ts
    if not all_stats:
        return {}
    return reconcile_route_record(
        record,
        all_stats,
        reopen_chest_on_sub100=reopen_chest_on_sub100,
        region_ids=region_ids,
        sync_done_only=sync_done_only,
        reopen_done_min_age=reopen_done_min_age,
        panel_updated_at=snap_times or None,
    )


def plane_needs_live_calibration(
    record,
    panel_store,
    plane: int,
    max_age_seconds: float = 2 * 3600.0,
    open_target_count: Optional[int] = None,
) -> bool:
    """
    Decide whether `WorldExplore` should read the live in-game `探索度` panel on `plane` before
    planning routes:
    - True when `panel_store` has no snapshot for `plane` or is older than `max_age_seconds` (2h);
    - True when any `(region_id, category)` collected items AFTER the cached snapshot (`post_snap_done > 0`)
      and now has `already_open < official_missing` (so the cached snapshot predates sub-region completion);
    - True when `open_target_count == 0` in `RouteRecord` yet `panel_store` still shows ANY sub-region
      on `plane` with `< 100%` completion (catches stale snapshots or mid-run false-positive `done`s!).
    """
    pid = MapPlane.find(plane).id
    if pid not in (100000, 101000):
        return False
    if panel_store is None or not panel_store.has_plane(pid):
        return True
    age = panel_store.plane_age(pid)
    if age is None or age > max_age_seconds:
        return True
    snap_ts = panel_store.plane_updated_at(pid) if hasattr(panel_store, 'plane_updated_at') else None
    if record is not None and snap_ts is not None:
        for st in panel_store.plane_stats(pid):
            if st.region_id is None:
                continue
            for cat, field in _RECONCILE_CATEGORY_FIELDS:
                pair = getattr(st, field)
                if pair is None or pair[1] <= 0 or pair[0] >= pair[1]:
                    continue
                targets = _region_targets_for_category(pid, st.region_id, cat)
                if not targets:
                    continue
                if (
                    _post_snapshot_done_count(targets, record, cat, snap_ts) > 0
                    and _open_explore_group_count(targets, record, cat) < (pair[1] - pair[0])
                ):
                    return True
    if open_target_count == 0:
        for st in panel_store.plane_stats(pid):
            if st.incomplete_collectible_categories():
                return True
            if st.percent is not None and st.percent < 100:
                return True
    return False


def read_explore_region_panel(image, plane: int, *, title: Optional[str] = None) -> RegionExploreStats:
    """OCR a single 1280x720 screenshot of the official 探索度 sub-region panel."""
    if title is None:
        title = OCR_EXPLORE_REGION_TITLE.ocr_single_line(image).strip()
    region = match_region_by_name(plane, title)
    region_id = region.id if region is not None else None
    region_cn = region.cn if region is not None else (title or f'plane_{plane}')

    percent = parse_percent(OCR_EXPLORE_PERCENT.ocr_single_line(image))
    puzzle = parse_ratio(OCR_EXPLORE_PUZZLE.ocr_single_line(image))
    challenge = parse_challenge_ratio(OCR_EXPLORE_CHALLENGE.ocr_single_line(image), plane, region_id)
    wumi = parse_ratio(OCR_EXPLORE_WUMI.ocr_single_line(image))
    astraxiom = parse_ratio(OCR_EXPLORE_ASTRAXIOM.ocr_single_line(image))

    acc_lines = [r.ocr_text for r in OCR_EXPLORE_ACCORDION.detect_and_ocr(image)]
    acc = parse_accordion_rows(acc_lines)

    return RegionExploreStats(
        plane=MapPlane.find(plane).id,
        region_id=region_id,
        region_cn=region_cn,
        percent=percent,
        puzzle=puzzle,
        challenge=challenge,
        wumi=wumi,
        astraxiom=astraxiom,
        kibo_catch=acc.get('kibo_catch'),
        teleports=acc.get('teleports'),
        facilities=acc.get('facilities'),
        bosses=acc.get('bosses'),
        scenic=acc.get('scenic'),
    )


def find_claimable_explore_reward_card(image) -> Optional[ClickButton]:
    """
    Detect a claimable regional exploration level card in `城邦秘藏` / `山谷秘藏` by checking for
    the bright golden card border (R >= 220, G >= 165, B <= 90) & red notification dot along the
    right column `(x=790..1240, y=180..620)`. Returns the card ClickButton, or None if none claimable.
    """
    if image is None or getattr(image, 'ndim', 0) < 3:
        return None
    if image.shape[0] < 620 or image.shape[1] < 1245:
        return None
    for card in EXPLORE_REWARD_CARD_ROWS:
        y1 = max(0, card.area[1] - 58)
        y2 = min(image.shape[0], card.area[1] - 18)
        # Red exclamation dot sits at top-right corner of each claimable card (x=1215..1240)
        dot = image[y1:y2, 1212:1242]
        red_px = int(((dot[:, :, 0] > 195) & (dot[:, :, 1] < 95) & (dot[:, :, 2] < 95)).sum())
        # Bright golden horizontal top border across x=820..1180
        border = image[y1 + 8:y2 + 8, 820:1180]
        gold_px = int(((border[:, :, 0] > 220) & (border[:, :, 1] > 165) & (border[:, :, 2] < 95)).sum())
        if red_px >= 12 or gold_px >= 180:
            return card
    return None


def _open_explore_panel_from_bigmap(wc, plane: int) -> bool:
    """
    Open the official 探索度 panel from `page_bigmap` via screenshot-driven loop (no sleep).
    Returns True once `EXPLORE_PANEL_CHECK` or any sub-region header of `plane` appears on screen.
    A map without sub-regions (夏露露村) has no 探索度 button: a click at its place puts up 创建标注.
    """
    plane_obj = MapPlane.find(plane)
    pid = plane_obj.id
    if not any(region.plane_id == pid for region in MapRegion.instances.values()):
        logger.info(f'{plane_obj.cn} has no 探索度 panel')
        return False
    if not wc.bigmap_plane_set(plane_obj):
        return False
    for _ in wc.loop(timeout=12):
        if hasattr(wc, 'appear') and wc.appear(EXPLORE_PANEL_CHECK):
            return True
        title = OCR_EXPLORE_REGION_TITLE.ocr_single_line(wc.device.image).strip()
        if match_region_by_name(pid, title) is not None:
            return True
        if hasattr(wc, 'appear_then_click') and wc.appear_then_click(BIGMAP_EXPLORE, interval=2.0):
            continue
        if wc.click_interval(BIGMAP_EXPLORE_BUTTON, interval=2.0):
            continue
    return False


def claim_explore_rewards(wc, plane: int, max_claims: int = 8) -> int:
    """
    Claim all ready regional exploration level rewards (`城邦秘藏` / `山谷秘藏`, explore_map_reward.json)
    on `plane` (100% safe gold, EXP books, Star-Link cards, and regional flight/exploration unlocks;
    zero selector boxes). Uses screenshot-driven state checks with zero fixed sleeps.
    """
    plane_obj = MapPlane.find(plane)
    pid = plane_obj.id
    if not _open_explore_panel_from_bigmap(wc, pid):
        wc.ui_goto_main()
        return 0

    # Open the reward modal (`城邦秘藏` / `山谷秘藏`) and wait until region header leaves screen
    modal_open = False
    for _ in wc.loop(timeout=10):
        title = OCR_EXPLORE_REGION_TITLE.ocr_single_line(wc.device.image).strip()
        if match_region_by_name(pid, title) is None:
            modal_open = True
            break
        if wc.click_interval(EXPLORE_REWARD_GIFT, interval=2.0):
            continue

    claimed = 0
    if modal_open:
        if hasattr(wc.device, 'stuck_record_clear'):
            wc.device.stuck_record_clear()
        settle_timer = Timer(1.8, count=3).start()
        for _ in wc.loop(timeout=35):
            # Dismiss reward-obtained / milestone-unlock celebration cards (e.g. 弗利斯飞行解锁)
            blank_txt = OCR_CLICK_BLANK.ocr_single_line(wc.device.image).replace(' ', '')
            # JP 任意の場所をタップして閉じる
            if has_any_word(blank_txt, '空白', '继续', '关闭', '解锁', 'タップ'):
                if wc.click_interval(EXPLORE_REWARD_BLANK_TAP, interval=1.0):
                    settle_timer.reset()
                continue
            card = find_claimable_explore_reward_card(wc.device.image)
            if card is not None and claimed < max_claims:
                if wc.click_interval(card, interval=1.8):
                    logger.info(f'ExploreReward: claiming {plane_obj.cn} tier via {card.name}')
                    claimed += 1
                    settle_timer.reset()
                continue
            if claimed and wc.click_interval(EXPLORE_REWARD_BLANK_TAP, interval=1.5):
                # Absorb milestone cards without bottom '点击空白' text once before settling
                continue
            if settle_timer.reached():
                break

        # Explicitly close the 山谷秘藏 / 城邦秘藏 modal X before returning to page_main
        for _ in wc.loop(timeout=4):
            title = OCR_EXPLORE_REGION_TITLE.ocr_single_line(wc.device.image).strip()
            if match_region_by_name(pid, title) is not None or (
                hasattr(wc, 'appear') and wc.appear(EXPLORE_PANEL_CHECK)
            ):
                break
            wc.click_interval(EXPLORE_SECRET_CLOSE, interval=1.2)

    if claimed:
        logger.info(f'ExploreReward: claimed {claimed} tier(s) on {plane_obj.cn}')
    if hasattr(wc, 'close_overlay_to_main'):
        wc.close_overlay_to_main(timeout=12.0, settle=0.8)
    wc.ui_goto_main()
    return claimed


def audit_plane_explore_panel(wc, plane: int) -> List[RegionExploreStats]:
    """
    Open the official 探索度 panel on `plane`, cycle through every sub-region tab via
    screenshot-driven state transitions (no fixed sleeps), OCR official completion ratios for
    all sub-regions, and return cleanly to `page_main`.
    """
    plane_obj = MapPlane.find(plane)
    pid = plane_obj.id
    expected_regions = [r for r in MapRegion.instances.values() if r.plane_id == pid]
    max_tabs = max(len(expected_regions), 1)

    if not _open_explore_panel_from_bigmap(wc, pid):
        wc.ui_goto_main()
        return []

    seen_keys = set()
    results: List[RegionExploreStats] = []
    pending_key = None
    pending_stats: Optional[RegionExploreStats] = None
    stall_timer = Timer(14.0, count=10).start()
    next_retry = Timer(2.8, count=2).start()
    for _ in wc.loop(timeout=90):
        # A previous-tab image captured immediately after a click may cost 3 s to OCR.
        # Check its title *before* processing the counters. Never use OCR elapsed time as
        # evidence that a click was lost (PL100003 was skipped twice on a slow stream).
        can_retry = next_retry.reached()
        title = OCR_EXPLORE_REGION_TITLE.ocr_single_line(wc.device.image).strip()
        region = match_region_by_name(pid, title)
        if region is not None and region.id not in seen_keys:
            st = read_explore_region_panel(wc.device.image, pid, title=title)
            key = region.id
            # Wait for the sub-region ratio counters & accordion to finish fading in AND stabilize across
            # two consecutive reads so tab transitions never record half-rendered `?` fields.
            panel_ready = (
                st.astraxiom is not None
                and st.wumi is not None
                and st.puzzle is not None
                and st.challenge is not None
                and st.facilities is not None
            )
            sig = (st.astraxiom, st.wumi, st.puzzle, st.challenge, st.facilities, st.bosses, st.scenic)
            prev_sig = (
                (
                    pending_stats.astraxiom,
                    pending_stats.wumi,
                    pending_stats.puzzle,
                    pending_stats.challenge,
                    pending_stats.facilities,
                    pending_stats.bosses,
                    pending_stats.scenic,
                )
                if pending_stats is not None
                else None
            )
            consistent = pending_key == key and sig == prev_sig
            if not consistent or not panel_ready:
                pending_key = key
                pending_stats = st
                if not stall_timer.reached() or not consistent:
                    continue
                if st.astraxiom is None and st.challenge is None:
                    break
            seen_keys.add(key)
            pending_key = None
            pending_stats = None
            results.append(st)
            logger.info(f'[OfficialExplore] {plane_obj.cn} | {st.format_line()}')
            if hasattr(wc.device, 'stuck_record_clear'):
                wc.device.stuck_record_clear()
            if hasattr(wc.device, 'click_record_clear'):
                wc.device.click_record_clear()
            stall_timer.reset()
            if len(results) >= max_tabs:
                break
            wc.device.click(EXPLORE_REGION_NEXT)
            wc.interval_reset(EXPLORE_REGION_NEXT)
            next_retry.reset()
            continue

        pending_key = pending_stats = None
        if region is not None and can_retry and len(results) < max_tabs:
            if wc.click_interval(EXPLORE_REGION_NEXT, interval=2.8):
                next_retry.reset()
        if stall_timer.reached():
            break

    if results:
        try:
            from tasks.explore.region_plan import ExplorePanelStore
            store = ExplorePanelStore.for_config(getattr(wc, 'config', None))
            if store is not None:
                store.save_plane_stats(pid, results)
        except Exception as e:
            logger.warning(f'ExplorePanel: failed to persist panel snapshot: {e}')

    if hasattr(wc, 'close_overlay_to_main'):
        wc.close_overlay_to_main(timeout=12.0, settle=0.8)
    wc.ui_goto_main()
    return results
