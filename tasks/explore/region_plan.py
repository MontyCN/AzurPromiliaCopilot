"""
Intelligent, observable, and user-specifiable sub-region decision engine for open-world exploration & chests.

Responsibilities:
1. User-Specifiable Scope (`RegionMode = 'auto' | 'custom'`, `Regions` filter-order):
   - Supports all 9 open-world sub-regions (`倚风林地`, `雾叶密林`, `缘岩山地`, `狼嚎平原`, `迹影崖谷`,
     `丰饶谷地`, `融冬湖`, `迷迹森林`, `终战之痕`) plus `夏露露村` (`MapPlane_200000`).
2. Intelligent Prioritization (`RegionMode = 'auto'`):
   - Persists authoritative per-subregion counts read from the in-game `探索度` panel (`explore_panel.json`).
   - Automatically skips 100%-completed sub-regions & categories before flying a single metre.
   - Ranks incomplete sub-regions by fewest remaining items & highest official completion % ("收口优先") so
     regional `山谷秘藏 / 城邦秘藏` reward tiers unlock as early as possible, sorting route legs by sub-region.
3. Full Observability:
   - Emits structured `[ExploreRegionPlan]` / `[ChestRegionPlan]` decision logs explaining why each sub-region
     was prioritized or skipped.
   - Synchronizes all 8 Overview Dashboard cards (`ExploreOverall`, `ExploreChest`, `ExploreFacility`,
     `ExploreBoss`, `ExploreAstraxiom`, `ExploreWumi`, `ExploreScenic`, `ExplorePuzzle`) using authoritative
     in-game `探索度` totals whenever available.
"""
from __future__ import annotations

import time
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from alasio.base.timer import getnow
from alasio.logger import logger

from module.config.config_file import ConfigFile
from tasks.map.keywords import MapPlane, MapRegion
from tasks.map.route.extra import (
    boss_chest_targets,
    boss_targets,
    facility_targets,
    scenic_targets,
    story_object_ids,
)
from tasks.map.route.target import select_targets
from tasks.story.keywords import Quest
from tasks.story.progress import story_condition

PUZZLE_KINDS = ('kibo_puzzle', 'spirit_puzzle', 'creature_puzzle')

ALL_REGION_TOKENS: Tuple[str, ...] = (
    'MapRegion_100001',
    'MapRegion_100002',
    'MapRegion_100003',
    'MapRegion_100004',
    'MapRegion_100005',
    'MapRegion_101001',
    'MapRegion_101002',
    'MapRegion_101003',
    'MapRegion_101004',
    'MapPlane_200000',
)

CATEGORY_CN: Dict[str, str] = {
    'astraxiom': '星律',
    'wumi': '乌咪',
    'readable': '书籍',
    'scenic': '拍照',
    'facility': '设施',
    'boss': '强敌',
    'puzzle': '解谜',
    'kibo_egg': '奇波蛋',
    'chest': '宝箱',
    'minigame': '挑战',
}


def canonical_category(kind: str) -> str:
    if kind in PUZZLE_KINDS:
        return 'puzzle'
    return kind


def plane_subregions(plane: int) -> List[Tuple[int, str]]:
    """Return ordered `(region_id, region_cn)` pairs belonging to `plane` (`region_id=0` for `200000`)."""
    pid = MapPlane.find(plane).id
    if pid == 200000:
        return [(0, MapPlane.find(200000).cn)]
    regs = sorted(
        (r for r in MapRegion.instances.values() if r.plane_id == pid),
        key=lambda r: r.id,
    )
    return [(r.id, r.cn) for r in regs]


def parse_region_tokens(tokens: Optional[Iterable]) -> List[Tuple[int, int, str]]:
    """
    Parse user-configured region tokens (e.g. `'MapRegion_100001'`, `'MapPlane_200000'`, `'倚风林地'`, `100001`)
    into deduplicated `(plane_id, region_id, display_cn)` tuples preserving caller order.
    """
    if tokens is None:
        return []
    if isinstance(tokens, str):
        raw_items = [t.strip() for t in tokens.replace('>', ',').split(',') if t.strip()]
    else:
        raw_items = list(tokens)

    out: List[Tuple[int, int, str]] = []
    seen: set[Tuple[int, int]] = set()
    for item in raw_items:
        if item is None:
            continue
        if isinstance(item, MapRegion):
            entry = (item.plane_id, item.id, item.cn)
        elif isinstance(item, MapPlane):
            if item.id == 200000:
                entry = (200000, 0, item.cn)
            else:
                for rid, rcn in plane_subregions(item.id):
                    if (item.id, rid) not in seen:
                        seen.add((item.id, rid))
                        out.append((item.id, rid, rcn))
                continue
        else:
            s = str(item).strip()
            if not s:
                continue
            entry = None
            if s == 'MapPlane_200000' or s == '200000' or s == '夏露露村':
                entry = (200000, 0, '夏露露村')
            elif s.startswith('MapRegion_') and s[10:].isdigit():
                reg = MapRegion.instances.get(int(s[10:]))
                if reg is not None:
                    entry = (reg.plane_id, reg.id, reg.cn)
            elif s.isdigit():
                val = int(s)
                reg = MapRegion.instances.get(val)
                if reg is not None:
                    entry = (reg.plane_id, reg.id, reg.cn)
            else:
                for reg in MapRegion.instances.values():
                    if s == reg.cn or reg.cn in s:
                        entry = (reg.plane_id, reg.id, reg.cn)
                        break
            if entry is None:
                logger.warning(f'ExploreRegionPlan: ignoring unknown region token {item!r}')
                continue
        key = (entry[0], entry[1])
        if key not in seen:
            seen.add(key)
            out.append(entry)
    return out


def resolve_active_planes(
    configured_planes: Iterable,
    region_mode: str = 'auto',
    configured_regions: Optional[Iterable] = None,
    allowed_planes: Sequence[int] = (100000, 101000, 200000),
    panel_store: Optional[ExplorePanelStore] = None,
) -> List[int]:
    """
    Determine ordered `plane_id`s to visit:
    - In `'custom'` mode (when `configured_regions` is non-empty): derives plane order directly from the
      user's specified sub-regions so selecting `弗利斯城邦 · 融冬湖` goes straight to `101000` without
      detouring through `100000`.
    - In `'auto'` mode: follows `configured_planes`, skipping any plane whose sub-regions were all unchecked
      in `configured_regions`.
    - In `'lowest'` mode: the same planes, the one with the least explored of these sub-regions first.
    """
    parsed_regs = parse_region_tokens(configured_regions)
    reg_planes: List[int] = []
    for pid, _rid, _cn in parsed_regs:
        if pid in allowed_planes and pid not in reg_planes:
            reg_planes.append(pid)

    if str(region_mode or 'auto').lower() == 'custom' and reg_planes:
        return reg_planes

    out: List[int] = []
    for p in configured_planes or allowed_planes:
        pid = MapPlane.find(p).id
        if pid not in allowed_planes or pid in out:
            continue
        if parsed_regs and pid not in reg_planes:
            continue
        out.append(pid)
    if str(region_mode or 'auto').lower() == 'lowest' and panel_store is not None:
        rids = {rid for _pid, rid, _cn in parsed_regs}

        def lowest(pid):
            return min((_percent(panel_store, rid) for rid, _cn in plane_subregions(pid) if not rids or rid in rids),
                       default=PERCENT_UNKNOWN)

        out.sort(key=lowest)
    return out


# In the order of 'lowest': a sub-region whose 探索度 was never read comes after the ones known, 夏露露村 has none
PERCENT_UNKNOWN = 101


def _percent(panel_store, rid):
    """
    Returns:
        int: 探索度 of a sub-region as the panel showed it last, PERCENT_UNKNOWN if it was never read
    """
    row = panel_store.region_dict(rid) if panel_store is not None and rid > 0 else None
    percent = row.get('percent') if row else None
    return int(percent) if isinstance(percent, (int, float)) else PERCENT_UNKNOWN


def filter_targets_by_regions(
    plane: int,
    targets: Iterable,
    region_mode: str = 'auto',
    configured_regions: Optional[Iterable] = None,
) -> list:
    """
    Filter `targets` on `plane` according to `region_mode` and `configured_regions`.
    When all sub-regions of `plane` are enabled in `'auto'` mode, keeps all targets on `plane`
    (including any boundary target with `region == 0`); when narrowed or in `'custom'` mode,
    keeps strictly targets belonging to the selected sub-regions.
    """
    items = list(targets)
    if configured_regions is None:
        return items
    parsed = parse_region_tokens(configured_regions)
    if not parsed:
        return [] if str(region_mode or 'auto').lower() == 'custom' else items

    pid = MapPlane.find(plane).id
    allowed_rids = {rid for p, rid, _cn in parsed if p == pid}
    if not allowed_rids:
        return []
    if pid == 200000:
        return items if 0 in allowed_rids else []

    all_plane_rids = {rid for rid, _cn in plane_subregions(pid)}
    is_custom = str(region_mode or 'auto').lower() == 'custom'
    if not is_custom and all_plane_rids.issubset(allowed_rids):
        return items
    return [t for t in items if int(getattr(t, 'region', 0) or 0) in allowed_rids]


class ExplorePanelStore:
    """
    Persistent store (`config/<name>.explore_panel.json`) for official in-game `探索度` sub-region snapshots.
    """

    def __init__(self, file: ConfigFile):
        self.file = file
        self._reload()

    def _reload(self) -> None:
        # A sweep, its per-map audits and the outer scheduler use separate
        # handles. Always merge a partial write into the latest snapshot.
        data = self.file.load()
        self.planes: Dict[str, dict] = data.get('planes', {}) if isinstance(data, dict) else {}
        raw_scan = data.get('active_scan') if isinstance(data, dict) else None
        self.active_scan: Optional[dict] = raw_scan if isinstance(raw_scan, dict) else None

    @classmethod
    def for_config(cls, config_or_name) -> Optional['ExplorePanelStore']:
        if config_or_name is None:
            return None
        if isinstance(config_or_name, str):
            name = config_or_name
        else:
            if getattr(config_or_name, 'is_template_config', False):
                return None
            name = getattr(config_or_name, 'config_name', None)
        if not name:
            return None
        return cls(ConfigFile(name, 'explore_panel'))

    def save(self) -> None:
        payload: Dict[str, object] = {'planes': self.planes}
        if self.active_scan is not None:
            payload['active_scan'] = self.active_scan
        self.file.save(payload)

    def set_active_scan(
        self,
        plane: Optional[int],
        region_id: Optional[int],
        region_cn: str = '',
        category: str = '',
        active: bool = True,
    ) -> None:
        self._reload()
        self.active_scan = {
            'active': bool(active),
            'plane': int(plane) if plane is not None else None,
            'region_id': int(region_id) if region_id is not None else None,
            'region_cn': str(region_cn or ''),
            'category': str(category or ''),
            'updated_at': round(time.time(), 1),
        }
        self.save()

    def get_active_scan(self, max_age: float = 7200.0) -> Optional[dict]:
        if not isinstance(self.active_scan, dict):
            return None
        ts = self.active_scan.get('updated_at')
        if isinstance(ts, (int, float)) and max_age > 0 and (time.time() - float(ts)) > max_age:
            return None
        return dict(self.active_scan)

    def region_stats(self, plane: int, region_id: int):
        """Reconstruct a `RegionExploreStats` object from persisted JSON (`None` if not audited)."""
        from tasks.explore.panel import RegionExploreStats

        pid = MapPlane.find(plane).id
        rdict = self.planes.get(str(pid), {}).get('regions', {}).get(str(int(region_id)))
        if not isinstance(rdict, dict):
            return None

        def _pair(k):
            v = rdict.get(k)
            if isinstance(v, (list, tuple)) and len(v) == 2 and int(v[1]) > 0:
                return (int(v[0]), int(v[1]))
            return None

        rcn = str(rdict.get('region_cn') or '')
        if not rcn and int(region_id) in MapRegion.instances:
            rcn = MapRegion.instances[int(region_id)].cn
        pct = int(rdict['percent']) if isinstance(rdict.get('percent'), (int, float)) else None
        return RegionExploreStats(
            plane=pid,
            region_id=int(region_id),
            region_cn=rcn,
            percent=pct,
            puzzle=_pair('puzzle'),
            challenge=_pair('challenge'),
            wumi=_pair('wumi'),
            astraxiom=_pair('astraxiom'),
            kibo_catch=_pair('kibo_catch'),
            teleports=_pair('teleports'),
            facilities=_pair('facilities'),
            bosses=_pair('bosses'),
            scenic=_pair('scenic'),
        )

    def plane_stats(self, plane: int) -> list:
        pid = MapPlane.find(plane).id
        out = []
        for rid, _cn in plane_subregions(pid):
            if rid <= 0:
                continue
            st = self.region_stats(pid, rid)
            if st is not None:
                out.append(st)
        return out

    def save_plane_stats(self, plane: int, stats_list: Iterable, explore_lv: Optional[int] = None) -> None:
        self._reload()
        pid = str(MapPlane.find(plane).id)
        reg_map: Dict[str, dict] = {}
        prev_regs = self.planes.get(pid, {}).get('regions', {})
        if isinstance(prev_regs, dict):
            reg_map.update(prev_regs)
        refreshed_challenges = set()
        for st in stats_list or ():
            rid = getattr(st, 'region_id', None)
            if rid is None:
                continue
            previous = reg_map.get(str(int(rid)), {})
            entry = {
                'region_id': int(rid),
                'region_cn': str(getattr(st, 'region_cn', '') or ''),
                'percent': getattr(st, 'percent', None),
            }
            for key in (
                'puzzle', 'challenge', 'wumi', 'astraxiom',
                'kibo_catch', 'teleports', 'facilities', 'bosses', 'scenic',
            ):
                pair = getattr(st, key, None)
                if pair is None or not 0 <= pair[0] <= pair[1] or pair[1] <= 0:
                    entry[key] = previous.get(key)
                    continue
                entry[key] = [int(pair[0]), int(pair[1])]
                if key == 'challenge':
                    refreshed_challenges.add(str(int(rid)))
            reg_map[str(int(rid))] = entry
        if not reg_map:
            return
        # A partial scan may retain older counters. Do not advance the reconciliation
        # cutoff past route successes that those counters have not observed yet.
        stale = any(reg.get('challenge') and rid not in refreshed_challenges for rid, reg in reg_map.items())
        previous_time = self.planes.get(pid, {}).get('updated_at')
        self.planes[pid] = {
            'updated_at': previous_time if stale and previous_time else round(time.time(), 1),
            'explore_lv': explore_lv if explore_lv is not None else self.planes.get(pid, {}).get('explore_lv'),
            'regions': reg_map,
        }
        self.save()

    def plane_updated_at(self, plane: int) -> Optional[float]:
        pid = str(MapPlane.find(plane).id)
        ts = self.planes.get(pid, {}).get('updated_at')
        if not isinstance(ts, (int, float)) or ts <= 0:
            return None
        return float(ts)

    def plane_age(self, plane: int) -> Optional[float]:
        ts = self.plane_updated_at(plane)
        if ts is None:
            return None
        return max(0.0, time.time() - ts)

    def has_plane(self, plane: int) -> bool:
        pid = str(MapPlane.find(plane).id)
        regs = self.planes.get(pid, {}).get('regions')
        return bool(isinstance(regs, dict) and regs)

    def region_dict(self, region_id: int) -> Optional[dict]:
        key = str(int(region_id))
        for pdata in self.planes.values():
            regs = pdata.get('regions', {})
            if isinstance(regs, dict) and key in regs:
                return regs[key]
        return None

    def plane_official_totals(self, plane: int) -> Dict[str, Tuple[int, int]]:
        """
        Sum authoritative `(done, total)` per category across all audited sub-regions of `plane`.
        Only returns categories where every expected sub-region of `plane` reported a valid ratio.
        """
        pid = MapPlane.find(plane).id
        expected = [rid for rid, _cn in plane_subregions(pid) if rid > 0]
        if not expected:
            return {}
        regs = self.planes.get(str(pid), {}).get('regions', {})
        if not isinstance(regs, dict) or any(str(rid) not in regs for rid in expected):
            return {}

        mapping = (
            ('astraxiom', 'astraxiom'),
            ('wumi', 'wumi'),
            ('scenic', 'scenic'),
            ('puzzle', 'puzzle'),
            ('facility', 'facilities'),
            ('boss', 'bosses'),
            ('challenge', 'challenge'),
        )
        out: Dict[str, Tuple[int, int]] = {}
        for cat, field_name in mapping:
            d_sum = 0
            t_sum = 0
            valid_any = False
            for rid in expected:
                pair = regs[str(rid)].get(field_name)
                if isinstance(pair, (list, tuple)) and len(pair) == 2 and int(pair[1]) > 0:
                    d_sum += int(pair[0])
                    t_sum += int(pair[1])
                    valid_any = True
            if cat == 'challenge' and any(not regs[str(rid)].get(field_name) for rid in expected):
                # A partial scan is not a smaller map. Use the complete candidate list below.
                continue
            if valid_any and t_sum > 0:
                out[cat] = (d_sum, t_sum)
        return out

    def plane_average_percent(self, plane: int) -> Optional[int]:
        pid = MapPlane.find(plane).id
        regs = self.planes.get(str(pid), {}).get('regions', {})
        if not isinstance(regs, dict) or not regs:
            return None
        pcts = [int(r['percent']) for r in regs.values() if isinstance(r.get('percent'), (int, float))]
        return round(sum(pcts) / len(pcts)) if pcts else None


@dataclass(frozen=True)
class RegionDecision:
    plane: int
    region_id: int
    region_cn: str
    status: str  # 'selected' | 'done_100' | 'excluded'
    open_count: int = 0
    official_pct: Optional[int] = None
    by_category: Dict[str, int] = field(default_factory=dict)
    reason: str = ''

    def format_breakdown(self) -> str:
        if not self.by_category:
            return '0项'
        parts = [f'{CATEGORY_CN.get(k, k)}{v}' for k, v in self.by_category.items() if v > 0]
        return ' / '.join(parts) if parts else '0项'


def _distinct_open_count(targets: list) -> Tuple[int, Dict[str, int]]:
    by_cat: Dict[str, int] = {}
    fac_groups: set = set()
    for t in targets:
        cat = canonical_category(getattr(t, 'kind', ''))
        if cat == 'facility':
            gkey = getattr(t, 'ref', 0) or getattr(t, 'key', id(t))
            if gkey not in fac_groups:
                fac_groups.add(gkey)
                by_cat[cat] = by_cat.get(cat, 0) + 1
        else:
            by_cat[cat] = by_cat.get(cat, 0) + 1
    return sum(by_cat.values()), by_cat


def build_region_plan(
    plane: int,
    targets: Iterable,
    panel_store: Optional[ExplorePanelStore] = None,
    region_mode: str = 'auto',
    configured_regions: Optional[Iterable] = None,
) -> List[RegionDecision]:
    """
    Build an ordered, explainable sub-region execution plan for `plane`:
    - `'custom'` mode: strictly follows the user's configured `Regions` order.
    - `'auto'` mode: skips 100%-done sub-regions and ranks active sub-regions by
      `(open_count ASC, -(official_pct or 0), region_id ASC)` ("收口优先") so nearly-complete
      sub-regions reach 100% and unlock regional treasury chests first.
    - `'lowest'` mode: the same, but the sub-region with the lowest 探索度 first.
    """
    pid = MapPlane.find(plane).id
    all_items = list(targets)
    mode = str(region_mode or 'auto').lower()
    parsed = parse_region_tokens(configured_regions)
    subregs = plane_subregions(pid)
    all_rids = {rid for rid, _cn in subregs}

    if configured_regions is None:
        ordered_allowed = [rid for rid, _cn in subregs]
    else:
        ordered_allowed = [rid for p, rid, _cn in parsed if p == pid]
        if not ordered_allowed and mode != 'custom' and not parsed:
            ordered_allowed = [rid for rid, _cn in subregs]
    allowed_set = set(ordered_allowed)

    grouped: Dict[int, list] = {rid: [] for rid, _cn in subregs}
    unassigned: list = []
    for t in all_items:
        rid = int(getattr(t, 'region', 0) or 0)
        if pid == 200000:
            grouped[0].append(t)
        elif rid in grouped:
            grouped[rid].append(t)
        else:
            unassigned.append(t)

    # Attach any border target with region==0 to the first allowed sub-region when full-plane auto is active
    if unassigned and mode != 'custom' and all_rids.issubset(allowed_set) and subregs:
        grouped[subregs[0][0]].extend(unassigned)

    selected: List[RegionDecision] = []
    skipped: List[RegionDecision] = []
    cn_map = dict(subregs)

    for rid, rcn in subregs:
        rdict = panel_store.region_dict(rid) if (panel_store is not None and rid > 0) else None
        pct = int(rdict['percent']) if (rdict and isinstance(rdict.get('percent'), (int, float))) else None
        if rid not in allowed_set:
            skipped.append(RegionDecision(
                plane=pid,
                region_id=rid,
                region_cn=rcn,
                status='excluded',
                open_count=0,
                official_pct=pct,
                reason='未在指定区域列表中',
            ))
            continue
        open_n, by_cat = _distinct_open_count(grouped.get(rid, []))
        if open_n <= 0:
            skipped.append(RegionDecision(
                plane=pid,
                region_id=rid,
                region_cn=rcn,
                status='done_100',
                open_count=0,
                official_pct=pct,
                reason='所选类别已全部完成',
            ))
            continue
        selected.append(RegionDecision(
            plane=pid,
            region_id=rid,
            region_cn=rcn,
            status='selected',
            open_count=open_n,
            official_pct=pct,
            by_category=by_cat,
        ))

    if mode == 'custom':
        rank_map = {rid: idx for idx, rid in enumerate(ordered_allowed)}
        selected.sort(key=lambda d: rank_map.get(d.region_id, 999))
        selected = [
            RegionDecision(
                plane=d.plane,
                region_id=d.region_id,
                region_cn=d.region_cn or cn_map.get(d.region_id, ''),
                status='selected',
                open_count=d.open_count,
                official_pct=d.official_pct,
                by_category=d.by_category,
                reason=f'用户指定顺位 #{i + 1}',
            )
            for i, d in enumerate(selected)
        ]
    elif mode == 'lowest':
        selected.sort(key=lambda d: (
            d.official_pct if d.official_pct is not None else PERCENT_UNKNOWN, d.open_count, d.region_id))
        selected = [
            replace(d, reason='探索度最低优先' + (f' ({d.official_pct}%)' if d.official_pct is not None else ''))
            for d in selected
        ]
    else:
        selected.sort(
            key=lambda d: (d.open_count, -(d.official_pct if d.official_pct is not None else -1), d.region_id)
        )
        selected = [
            RegionDecision(
                plane=d.plane,
                region_id=d.region_id,
                region_cn=d.region_cn,
                status='selected',
                open_count=d.open_count,
                official_pct=d.official_pct,
                by_category=d.by_category,
                reason=(
                    f'智能收口优先 (探索度{d.official_pct}% · 待收最少)'
                    if i == 0 and d.official_pct is not None
                    else ('智能收口优先 (待收最少)' if i == 0 else '按缺口梯度推进')
                ),
            )
            for i, d in enumerate(selected)
        ]

    return selected + skipped


def log_region_plan(
    task_label: str,
    plane: int,
    decisions: Sequence[RegionDecision],
    region_mode: str = 'auto',
) -> None:
    """Emit a concise, player-readable sub-region decision summary to the task log."""
    plane_cn = MapPlane.find(plane).cn
    active = [d for d in decisions if d.status == 'selected']
    done_regs = [d.region_cn for d in decisions if d.status == 'done_100']
    excl_regs = [d.region_cn for d in decisions if d.status == 'excluded']
    mode_cn = {'custom': '指定子区域', 'lowest': '探索度最低优先'}.get(str(region_mode or 'auto').lower(), '智能规划')

    if active:
        chain = ' -> '.join(
            f'{d.region_cn}({d.official_pct}% 剩{d.open_count})' if d.official_pct is not None
            else f'{d.region_cn}(剩{d.open_count})'
            for d in active
        )
    else:
        chain = '无待收项'
    logger.attr(f'{task_label}Plan', f'{plane_cn} [{mode_cn}]: {chain}')
    for idx, d in enumerate(active, 1):
        pct_str = f'{d.official_pct}%' if d.official_pct is not None else '未读面板'
        logger.info(
            f'  #{idx} {plane_cn}·{d.region_cn} ({pct_str}): 待收 {d.open_count} 项 '
            f'[{d.format_breakdown()}] — {d.reason}'
        )
    if done_regs:
        logger.info(f'  跳过已完成/无待收项子区域: {", ".join(done_regs)}')
    if excl_regs:
        logger.info(f'  跳过未勾选子区域: {", ".join(excl_regs)}')


def group_targets_by_decisions(
    plane: int,
    targets: Iterable,
    decisions: Sequence[RegionDecision],
) -> List[Tuple[Optional[RegionDecision], list]]:
    """
    Partition `targets` into ordered `(decision, bucket_targets)` pairs strictly following
    selected `RegionDecision`s (`#1 -> #2 -> ...`).

    Planning routes per sub-region bucket prevents greedy TSP chaining from crossing sub-region
    borders (e.g. wandering from an 8-item收口 region into an adjacent 46-item region mid-leg).
    Any unassigned boundary/synthetic target (`region == 0` on multi-region planes) attaches to
    the first selected sub-region bucket so zero targets are dropped.
    """
    items = list(targets)
    if not items:
        return []
    pid = MapPlane.find(plane).id
    selected = [d for d in decisions if d.status == 'selected']
    if not selected:
        return [(None, items)]
    if pid == 200000:
        return [(selected[0], items)]

    buckets: Dict[int, list] = {d.region_id: [] for d in selected}
    unassigned: list = []
    for t in items:
        rid = int(getattr(t, 'region', 0) or 0)
        if rid in buckets:
            buckets[rid].append(t)
        else:
            unassigned.append(t)
    if unassigned:
        buckets[selected[0].region_id].extend(unassigned)

    return [(d, buckets[d.region_id]) for d in selected if buckets.get(d.region_id)]


def active_focus_text(plane: int, decisions: Sequence[RegionDecision]) -> str:
    """Build live Overview Dashboard subtitle for the currently executing plane & top sub-region."""
    plane_cn = MapPlane.find(plane).cn
    active = [d for d in decisions if d.status == 'selected']
    if not active:
        return f'{plane_cn}: 所选探索项已完成'
    top = active[0]
    pct = f'{top.official_pct}% ' if top.official_pct is not None else ''
    if len(active) > 1:
        return f'进行中: {top.region_cn}({pct}剩{top.open_count}项) → {active[1].region_cn}'
    return f'进行中: {top.region_cn}({pct}剩{top.open_count}项)'


def sync_explore_dashboard(
    config,
    record,
    panel_store: Optional[ExplorePanelStore] = None,
    focus_text: str = '',
) -> Dict[str, Tuple[int, int]]:
    """
    Synchronize all 8 Overview Dashboard exploration cards (`ExploreOverall`, `ExploreChest`,
    `ExploreFacility`, `ExploreBoss`, `ExploreAstraxiom`, `ExploreWumi`, `ExploreScenic`, `ExplorePuzzle`).
    Uses authoritative official `探索度` sums from `panel_store` on audited planes (`100000`, `101000`)
    and non-story `RouteRecord` progress elsewhere so Dashboard metrics match the game 1-for-1.
    """
    if panel_store is None and config is not None:
        panel_store = ExplorePanelStore.for_config(config)

    totals: Dict[str, List[int]] = {
        'astraxiom': [0, 0],
        'wumi': [0, 0],
        'scenic': [0, 0],
        'puzzle': [0, 0],
        'facility': [0, 0],
        'boss': [0, 0],
        'chest': [0, 0],
        'challenge': [0, 0],
    }

    for pid in (100000, 101000, 200000):
        story_ids = story_object_ids(pid)
        official = (
            panel_store.plane_official_totals(pid)
            if (panel_store is not None and pid in (100000, 101000))
            else {}
        )

        # 1. One-time non-story field chests + defeated-boss golden chests (83 + 27 = 110 total, or 83 field chests)
        field_chests = [t for t in select_targets(pid, categories=['chest']) if t.object_id not in story_ids]
        if field_chests:
            totals['chest'][0] += record.summary(field_chests)['known'] if record is not None else 0
            totals['chest'][1] += len(field_chests)

        # 2. Categories tracked by official 探索度 on 100000 & 101000 (plus village 200000 via RouteRecord)
        for cat in ('astraxiom', 'wumi'):
            if cat in official:
                totals[cat][0] += official[cat][0]
                totals[cat][1] += official[cat][1]
            else:
                ts = [t for t in select_targets(pid, categories=[cat]) if t.object_id not in story_ids]
                if ts:
                    totals[cat][0] += record.summary(ts)['known'] if record is not None else 0
                    totals[cat][1] += len(ts)

        if 'scenic' in official:
            totals['scenic'][0] += official['scenic'][0]
            totals['scenic'][1] += official['scenic'][1]
        else:
            sc = scenic_targets(pid)
            if sc:
                totals['scenic'][0] += record.summary(sc)['known'] if record is not None else 0
                totals['scenic'][1] += len(sc)

        if 'puzzle' in official:
            totals['puzzle'][0] += official['puzzle'][0]
            totals['puzzle'][1] += official['puzzle'][1]
        else:
            pz = [t for t in select_targets(pid, categories=list(PUZZLE_KINDS)) if t.object_id not in story_ids]
            if pz:
                totals['puzzle'][0] += record.summary(pz)['known'] if record is not None else 0
                totals['puzzle'][1] += len(pz)

        if 'facility' in official:
            totals['facility'][0] += official['facility'][0]
            totals['facility'][1] += official['facility'][1]
        elif pid in (100000, 101000):
            facs = facility_targets(pid)
            if facs:
                groups = {t.ref or t.key for t in facs}
                done_groups = {
                    (t.ref or t.key) for t in facs
                    if record is not None and not record.available(t)
                }
                totals['facility'][0] += min(len(done_groups), len(groups))
                totals['facility'][1] += len(groups)

        if 'boss' in official:
            totals['boss'][0] += official['boss'][0]
            totals['boss'][1] += official['boss'][1]
        elif pid in (100000, 101000):
            bs = boss_targets(pid)
            if bs:
                totals['boss'][0] += record.summary(bs)['known'] if record is not None else 0
                totals['boss'][1] += len(bs)

        if 'challenge' in official:
            totals['challenge'][0] += official['challenge'][0]
            totals['challenge'][1] += official['challenge'][1]
        elif pid in (100000, 101000):
            from tasks.explore.minigames.data import exploration_challenge_targets
            mgs = exploration_challenge_targets(pid)
            if mgs:
                totals['challenge'][0] += record.summary(mgs)['known'] if record is not None else 0
                totals['challenge'][1] += len(mgs)

        # Include any opened boss first-kill golden chests into chest visibility only when tracked separately
        _ = boss_chest_targets

    if config is not None:
        for cat, attr in (
            ('astraxiom', 'ExploreAstraxiom'),
            ('wumi', 'ExploreWumi'),
            ('scenic', 'ExploreScenic'),
            ('puzzle', 'ExplorePuzzle'),
            ('facility', 'ExploreFacility'),
            ('boss', 'ExploreBoss'),
            ('chest', 'ExploreChest'),
            ('challenge', 'ExploreChallenge'),
        ):
            card = getattr(config, attr, None)
            if card is not None and hasattr(card, 'set'):
                card.set(totals[cat][0], totals[cat][1])

        overall_card = getattr(config, 'ExploreOverall', None)
        if overall_card is not None:
            sum_done = sum(v[0] for v in totals.values())
            sum_tot = sum(v[1] for v in totals.values())
            prog = round(100 * sum_done / sum_tot) if sum_tot > 0 else 0
            eta = focus_text
            if not eta:
                p100 = panel_store.plane_average_percent(100000) if panel_store is not None else None
                p101 = panel_store.plane_average_percent(101000) if panel_store is not None else None
                if p100 is not None and p101 is not None:
                    eta = f'新芽均 {p100}% · 弗利斯均 {p101}%'
                elif p100 is not None:
                    eta = f'新芽山谷均 {p100}%'
                elif sum_done >= sum_tot > 0:
                    eta = '核心探索项与宝箱已全清'
                else:
                    eta = f'已收 {sum_done}/{sum_tot} 项'
            ctx = config.multi_set() if hasattr(config, 'multi_set') else nullcontext()
            with ctx:
                for field_name, val in (
                    ('Progress', prog),
                    ('Eta', eta),
                    ('Value', sum_done),
                    ('Total', sum_tot),
                ):
                    if hasattr(overall_card, field_name):
                        setattr(overall_card, field_name, val)
                if hasattr(overall_card, 'Time'):
                    try:
                        overall_card.Time = getnow()
                    except Exception:
                        pass

        sync_explore_region_cards(config, record, panel_store=panel_store)

    return {k: (v[0], v[1]) for k, v in totals.items()}


REGION_CARD_GROUPS: Tuple[Tuple[int, int, str], ...] = (
    (100000, 100001, 'ExploreRegion100001'),
    (100000, 100002, 'ExploreRegion100002'),
    (100000, 100003, 'ExploreRegion100003'),
    (100000, 100004, 'ExploreRegion100004'),
    (100000, 100005, 'ExploreRegion100005'),
    (101000, 101001, 'ExploreRegion101001'),
    (101000, 101002, 'ExploreRegion101002'),
    (101000, 101003, 'ExploreRegion101003'),
    (101000, 101004, 'ExploreRegion101004'),
    (200000, 0, 'ExploreRegion200000'),
)


@dataclass(frozen=True)
class SubregionSummary:
    plane_id: int
    plane_cn: str
    region_id: int
    region_cn: str
    card_group: str
    official_pct: Optional[int]
    tracked_done: int
    tracked_total: int
    open_remaining: int
    categories: Dict[str, Tuple[int, int]]
    mismatched_categories: Tuple[str, ...]
    detail_text: str
    eta_text: str


def _set_planner_card_fields(config, task_name: str, group_name: str, progress: int, value: int, total: int, eta: str):
    """Write `DashboardPlanner` fields (`Progress`, `Value`, `Total`, `Eta`, `Time`) across task boundaries."""
    if config is None:
        return
    now_dt = getnow()
    grp = getattr(config, group_name, None) if getattr(config, 'task', '') == task_name else None
    if grp is not None and hasattr(grp, 'Progress'):
        grp.Progress = max(0, min(100, int(progress)))
        grp.Value = max(0, int(value))
        grp.Total = max(0, int(total))
        grp.Eta = str(eta)
        try:
            grp.Time = now_dt
        except Exception:
            pass
        return
    if hasattr(config, 'cross_set'):
        try:
            config.cross_set(task_name, group_name, 'Progress', max(0, min(100, int(progress))))
            config.cross_set(task_name, group_name, 'Value', max(0, int(value)))
            config.cross_set(task_name, group_name, 'Total', max(0, int(total)))
            config.cross_set(task_name, group_name, 'Eta', str(eta))
            config.cross_set(task_name, group_name, 'Time', now_dt)
        except Exception:
            pass


def compute_all_region_summaries(
    record,
    panel_store: Optional[ExplorePanelStore] = None,
    active_scan: Optional[dict] = None,
    story=None,
) -> List[SubregionSummary]:
    """
    `story` is story_condition(config): which bosses wait for the main story, None if not asked.

    Compute player-readable exploration progress, per-category ratios, and official `探索度`
    discrepancy diagnostics across all 10 open-world sub-regions (`新芽山谷` × 5, `弗利斯城邦` × 4, `夏露露村`).
    """
    from tasks.explore.minigames.data import (
        GUARDED_CHEST_CHALLENGE_TYPES, exploration_challenge_targets, minigame_targets,
    )

    if active_scan is None and panel_store is not None:
        active_scan = panel_store.get_active_scan()

    story_cache = {pid: story_object_ids(pid) for pid in (100000, 101000, 200000)}
    guarded_set = set(GUARDED_CHEST_CHALLENGE_TYPES)
    out: List[SubregionSummary] = []

    for pid, rid, card_group in REGION_CARD_GROUPS:
        plane_cn = MapPlane.find(pid).cn
        region_cn = plane_cn if pid == 200000 else MapRegion.instances[rid].cn
        story_ids = story_cache[pid]
        rdict = panel_store.region_dict(rid) if (panel_store is not None and rid > 0) else None
        official_pct = (
            int(rdict['percent'])
            if (isinstance(rdict, dict) and isinstance(rdict.get('percent'), (int, float)))
            else None
        )

        def _in_reg(items):
            if pid == 200000:
                return list(items)
            return [t for t in items if int(getattr(t, 'region', 0) or 0) == rid]

        def _off_pair(field_name: str) -> Optional[Tuple[int, int]]:
            if not isinstance(rdict, dict):
                return None
            v = rdict.get(field_name)
            if isinstance(v, (list, tuple)) and len(v) == 2 and int(v[1]) > 0:
                return (int(v[0]), int(v[1]))
            return None

        cats: Dict[str, Tuple[int, int]] = {}
        mismatches: List[str] = []
        open_remaining = 0

        # 1. Astraxiom & Wumi
        for cat in ('astraxiom', 'wumi'):
            ts = [t for t in _in_reg(select_targets(pid, categories=[cat])) if t.object_id not in story_ids]
            open_n = sum(1 for t in ts if record is None or record.available(t))
            open_remaining += open_n
            off = _off_pair(cat)
            if off is not None:
                cats[cat] = off
                if off[0] < off[1] and record is not None and open_n < (off[1] - off[0]):
                    mismatches.append(cat)
            elif ts:
                known = record.summary(ts)['known'] if record is not None else 0
                cats[cat] = (known, len(ts))

        # 2. Puzzles
        pz = [t for t in _in_reg(select_targets(pid, categories=list(PUZZLE_KINDS))) if t.object_id not in story_ids]
        pz_open = sum(1 for t in pz if record is None or record.available(t))
        open_remaining += pz_open
        off_pz = _off_pair('puzzle')
        if off_pz is not None:
            cats['puzzle'] = off_pz
            if off_pz[0] < off_pz[1] and record is not None and pz_open < (off_pz[1] - off_pz[0]):
                mismatches.append('puzzle')
        elif pz:
            cats['puzzle'] = (record.summary(pz)['known'] if record is not None else 0, len(pz))

        # 3. Scenic
        sc = _in_reg(scenic_targets(pid))
        sc_open = sum(1 for t in sc if record is None or record.available(t))
        open_remaining += sc_open
        off_sc = _off_pair('scenic')
        if off_sc is not None:
            cats['scenic'] = off_sc
            if off_sc[0] < off_sc[1] and record is not None and sc_open < (off_sc[1] - off_sc[0]):
                mismatches.append('scenic')
        elif sc:
            cats['scenic'] = (record.summary(sc)['known'] if record is not None else 0, len(sc))

        # 4. Facilities (deduped by shared ref)
        if pid in (100000, 101000):
            facs = _in_reg(facility_targets(pid))
            fac_open = len({(t.ref or t.key) for t in facs if record is None or record.available(t)})
            open_remaining += fac_open
            off_fac = _off_pair('facilities')
            if off_fac is not None:
                cats['facility'] = off_fac
                if off_fac[0] < off_fac[1] and record is not None and fac_open < (off_fac[1] - off_fac[0]):
                    mismatches.append('facility')
            elif facs:
                tot_g = len({(t.ref or t.key) for t in facs})
                done_g = min(
                    tot_g,
                    len({(t.ref or t.key) for t in facs if record is not None and not record.available(t)}),
                )
                cats['facility'] = (done_g, tot_g)

        # 5. Bosses
        boss_waiting = {}
        if pid in (100000, 101000):
            bs = _in_reg(boss_targets(pid))
            for t in bs:
                if t.appear and story is not None and (record is None or record.available(t)) \
                        and story(t.appear) is False:
                    quest = Quest.instances[int(t.appear.split('#')[1])].cn
                    boss_waiting[quest] = boss_waiting.get(quest, 0) + 1
            bs_open = sum(1 for t in bs if record is None or record.available(t))
            open_remaining += bs_open
            off_bs = _off_pair('bosses')
            if off_bs is not None:
                cats['boss'] = off_bs
                if off_bs[0] < off_bs[1] and record is not None and bs_open < (off_bs[1] - off_bs[0]):
                    mismatches.append('boss')
            elif bs:
                cats['boss'] = (record.summary(bs)['known'] if record is not None else 0, len(bs))

        # 6. Field Chests + Readables
        chests = [t for t in _in_reg(select_targets(pid, categories=['chest'])) if t.object_id not in story_ids]
        guarded = [
            t for t in (_in_reg(minigame_targets(pid)) if pid in (100000, 101000) else ())
            if int(getattr(t, 'sub_kind', 0) or 0) in guarded_set
        ]
        books = [t for t in _in_reg(select_targets(pid, categories=['readable'])) if t.object_id not in story_ids]
        chest_open = sum(1 for t in chests if record is None or record.available(t))
        guarded_open = sum(1 for t in guarded if record is None or record.available(t))
        book_open = sum(1 for t in books if record is None or record.available(t))
        open_remaining += chest_open + book_open
        if chests:
            cats['chest'] = (record.summary(chests)['known'] if record is not None else 0, len(chests))
        if books:
            cats['readable'] = (record.summary(books)['known'] if record is not None else 0, len(books))

        # 7. Exploration Challenges & Minigames
        mg_waiting = 0
        if pid in (100000, 101000):
            mgs = _in_reg(exploration_challenge_targets(pid))
            mg_open = sum(1 for t in mgs if record is None or record.available(t))
            mg_waiting = sum(1 for t in mgs if record is not None and record.waits_for_solver(t))
            open_remaining += mg_open
            off_mg = _off_pair('challenge')
            if off_mg is not None:
                cats['minigame'] = off_mg
                if off_mg[0] < off_mg[1] and record is not None \
                        and mg_open + mg_waiting < (off_mg[1] - off_mg[0]):
                    mismatches.append('minigame')
            elif mgs:
                cats['minigame'] = (record.summary(mgs)['known'] if record is not None else 0, len(mgs))

        # Implicit sub-100% check: if all audited explicit counters on this sub-region are 100%,
        # yet official_pct < 100 and 0 chests/books remain open in RouteRecord, chests/books were missed!
        if (
            official_pct is not None
            and official_pct < 100
            and isinstance(rdict, dict)
            and record is not None
            and (chest_open + guarded_open + book_open) == 0
        ):
            explicit_keys = (
                'puzzle', 'challenge', 'wumi', 'astraxiom',
                'kibo_catch', 'teleports', 'facilities', 'bosses', 'scenic',
            )
            present_pairs = [
                rdict.get(k) for k in explicit_keys
                if isinstance(rdict.get(k), (list, tuple)) and len(rdict.get(k)) == 2 and int(rdict[k][1]) > 0
            ]
            if len(present_pairs) >= 4 and all(int(p[0]) >= int(p[1]) for p in present_pairs):
                mismatches.append('chest')

        tracked_done = sum(d for d, _t in cats.values())
        tracked_total = sum(t for _d, t in cats.values())
        if pid == 200000 and official_pct is None and tracked_total > 0:
            official_pct = round(100 * tracked_done / tracked_total)

        short_parts = []
        full_parts = []
        for cat_key, short_lbl in (
            ('astraxiom', '星律'),
            ('wumi', '乌咪'),
            ('puzzle', '解谜'),
            ('scenic', '拍照'),
            ('facility', '设施'),
            ('boss', '强敌'),
            ('chest', '宝箱'),
            ('minigame', '挑战'),
        ):
            pair = cats.get(cat_key)
            if pair is None or pair[1] <= 0:
                continue
            token_str = f'{short_lbl}{pair[0]}/{pair[1]}'
            full_parts.append(token_str)
            if pair[0] < pair[1]:
                short_parts.append(token_str)

        # Not missing: the game may have counted the spot, it is this program that cannot win it yet
        waiting_text = f' · {mg_waiting}处挑战等待更好的解法' if mg_waiting else ''
        waiting_text += ''.join(f' · {n}个强敌要等主线「{quest}」' for quest, n in boss_waiting.items())
        detail_text = ' '.join(full_parts) if full_parts else '无点位'
        compact_body = ' '.join((short_parts or full_parts)[:4])

        is_scanning_here = bool(
            isinstance(active_scan, dict)
            and active_scan.get('active')
            and active_scan.get('plane') == pid
            and (pid == 200000 or active_scan.get('region_id') == rid)
        )
        if is_scanning_here:
            scan_cat = str(active_scan.get('category') or '')
            cat_lbl = CATEGORY_CN.get(scan_cat, scan_cat)
            prefix = f'正在扫描({cat_lbl})' if cat_lbl else '正在扫描'
            eta_text = f'{prefix} · {compact_body}' if compact_body else prefix
        elif mismatches:
            mm_lbl = '/'.join(CATEGORY_CN.get(c, c) for c in mismatches)
            eta_text = f'待校正({mm_lbl}) · {compact_body}{waiting_text}'
        elif official_pct == 100 or (official_pct is None and tracked_done >= tracked_total > 0):
            eta_text = f'已满 100% · {compact_body}'
        else:
            eta_text = f'{compact_body or detail_text}{waiting_text}'

        out.append(SubregionSummary(
            plane_id=pid,
            plane_cn=plane_cn,
            region_id=rid,
            region_cn=region_cn,
            card_group=card_group,
            official_pct=official_pct,
            tracked_done=tracked_done,
            tracked_total=tracked_total,
            open_remaining=open_remaining,
            categories=cats,
            mismatched_categories=tuple(mismatches),
            detail_text=detail_text,
            eta_text=eta_text,
        ))
    return out


def sync_explore_region_cards(
    config,
    record,
    panel_store: Optional[ExplorePanelStore] = None,
    active_scan: Optional[dict] = None,
) -> List[SubregionSummary]:
    """
    Push per-subregion official `探索度 %`, `done / total`, and live status subtitles onto all
    10 `WorldExplore.ExploreRegion*` cards and `WorldExplore.ExploreCurrentScan`.
    """
    if panel_store is None and config is not None:
        panel_store = ExplorePanelStore.for_config(config)
    if active_scan is None and panel_store is not None:
        active_scan = panel_store.get_active_scan()

    story = story_condition(config) if hasattr(config, 'config_name') else None
    summaries = compute_all_region_summaries(record, panel_store=panel_store, active_scan=active_scan, story=story)
    if config is None:
        return summaries

    batch_fn = getattr(config, 'batch_set', None) or getattr(config, 'multi_set', None)
    ctx = batch_fn() if callable(batch_fn) else nullcontext()
    with ctx:
        active_summary: Optional[SubregionSummary] = None
        for s in summaries:
            prog = s.official_pct
            if prog is None:
                prog = round(100 * s.tracked_done / s.tracked_total) if s.tracked_total > 0 else 0
            _set_planner_card_fields(
                config,
                'WorldExplore',
                s.card_group,
                progress=prog,
                value=s.tracked_done,
                total=s.tracked_total,
                eta=s.eta_text,
            )
            if (
                isinstance(active_scan, dict)
                and active_scan.get('plane') == s.plane_id
                and (s.plane_id == 200000 or active_scan.get('region_id') == s.region_id)
            ):
                active_summary = s

        # Sync ExploreCurrentScan card
        if isinstance(active_scan, dict) and active_scan.get('active') and active_summary is not None:
            cat_raw = str(active_scan.get('category') or '')
            cat_cn = CATEGORY_CN.get(cat_raw, cat_raw)
            region_title = (
                active_summary.region_cn
                if active_summary.plane_id == 200000
                else f'{active_summary.plane_cn}·{active_summary.region_cn}'
            )
            pct_part = f' ({active_summary.official_pct}%)' if active_summary.official_pct is not None else ''
            cat_part = f' · 当前:{cat_cn}' if cat_cn else ''
            scan_eta = f'正在扫描: {region_title}{pct_part}{cat_part} · 本区待收 {active_summary.open_remaining} 项'
            prog = (
                active_summary.official_pct
                if active_summary.official_pct is not None
                else (
                    round(100 * active_summary.tracked_done / active_summary.tracked_total)
                    if active_summary.tracked_total > 0 else 0
                )
            )
            _set_planner_card_fields(
                config,
                'WorldExplore',
                'ExploreCurrentScan',
                progress=prog,
                value=active_summary.tracked_done,
                total=active_summary.tracked_total,
                eta=scan_eta,
            )
        else:
            sum_done = sum(s.tracked_done for s in summaries)
            sum_tot = sum(s.tracked_total for s in summaries)
            prog = round(100 * sum_done / sum_tot) if sum_tot > 0 else 0
            last_reg = ''
            if isinstance(active_scan, dict) and active_scan.get('region_cn'):
                lp = active_scan.get('plane')
                lcn = active_scan.get('region_cn')
                last_reg = f'最近: {MapPlane.find(lp).cn}·{lcn} · ' if lp in (100000, 101000) else f'最近: {lcn} · '
            pending_regs = sum(1 for s in summaries if s.open_remaining > 0 or s.mismatched_categories)
            idle_eta = (
                f'空闲 · {last_reg}剩余 {pending_regs} 个子区域待推进'
                if pending_regs > 0
                else '空闲 · 全图 10 个子区域已全部收齐'
            )
            _set_planner_card_fields(
                config,
                'WorldExplore',
                'ExploreCurrentScan',
                progress=prog,
                value=sum_done,
                total=sum_tot,
                eta=idle_eta,
            )
    return summaries


_REGION_CENTROID_CACHE: Dict[int, Dict[int, Tuple[float, float]]] = {}


def _nearest_plane_subregion(plane: int, position: Optional[Tuple[float, float]]) -> int:
    pid = MapPlane.find(plane).id
    subregs = plane_subregions(pid)
    if not subregs:
        return 0
    if position is None:
        return subregs[0][0]
    centroids = _REGION_CENTROID_CACHE.get(pid)
    if centroids is None:
        pts: Dict[int, List[Tuple[float, float]]] = {}
        for t in select_targets(pid, categories=['astraxiom', 'wumi', 'chest']):
            tr = int(getattr(t, 'region', 0) or 0)
            if tr in MapRegion.instances:
                pts.setdefault(tr, []).append(t.position)
        centroids = {
            r: (sum(p[0] for p in arr) / len(arr), sum(p[1] for p in arr) / len(arr))
            for r, arr in pts.items() if arr
        }
        _REGION_CENTROID_CACHE[pid] = centroids
    if not centroids:
        return subregs[0][0]
    px, pz = float(position[0]), float(position[1])
    return min(centroids, key=lambda r: (centroids[r][0] - px) ** 2 + (centroids[r][1] - pz) ** 2)


def update_live_scanning_region(
    config,
    record,
    panel_store: Optional[ExplorePanelStore] = None,
    plane: Optional[int] = None,
    region_id: Optional[int] = None,
    category: str = '',
    position: Optional[Tuple[float, float]] = None,
    idle: bool = False,
) -> Optional[SubregionSummary]:
    """
    Update live "Currently Scanning Which Region" state whenever `WorldExplore`, `Chest`,
    `WorldMinigames`, or `ExploreReset` enters a sub-region or finishes a run.
    """
    if panel_store is None and config is not None:
        panel_store = ExplorePanelStore.for_config(config)

    if idle or plane is None:
        prev = panel_store.get_active_scan(max_age=0) if panel_store is not None else None
        if panel_store is not None:
            panel_store.set_active_scan(
                plane=prev.get('plane') if prev else None,
                region_id=prev.get('region_id') if prev else None,
                region_cn=str(prev.get('region_cn') or '') if prev else '',
                category='',
                active=False,
            )
        sync_explore_region_cards(config, record, panel_store=panel_store)
        return None

    pid = MapPlane.find(plane).id
    if pid == 200000:
        rid = 0
        rcn = MapPlane.find(200000).cn
    else:
        rid = int(region_id or 0)
        if rid not in MapRegion.instances or MapRegion.instances[rid].plane_id != pid:
            rid = _nearest_plane_subregion(pid, position)
        rcn = MapRegion.instances[rid].cn if rid in MapRegion.instances else MapPlane.find(pid).cn

    cat_key = canonical_category(str(category or ''))
    prev_scan = panel_store.get_active_scan(max_age=0) if panel_store is not None else None
    region_changed = (
        prev_scan is None
        or not prev_scan.get('active')
        or prev_scan.get('plane') != pid
        or prev_scan.get('region_id') != rid
    )

    active_dict = {
        'active': True,
        'plane': pid,
        'region_id': rid,
        'region_cn': rcn,
        'category': cat_key,
        'updated_at': round(time.time(), 1),
    }
    if panel_store is not None:
        panel_store.set_active_scan(pid, rid, region_cn=rcn, category=cat_key, active=True)

    summaries = sync_explore_region_cards(config, record, panel_store=panel_store, active_scan=active_dict)
    matched = next(
        (s for s in summaries if s.plane_id == pid and (pid == 200000 or s.region_id == rid)),
        None,
    )
    if matched is not None:
        cat_cn = CATEGORY_CN.get(cat_key, cat_key)
        reg_label = matched.region_cn if pid == 200000 else f'{matched.plane_cn}·{matched.region_cn}'
        pct_str = f'{matched.official_pct}%' if matched.official_pct is not None else '未读面板'
        overall_card = getattr(config, 'ExploreOverall', None) if config is not None else None
        if overall_card is not None and hasattr(overall_card, 'Eta'):
            cat_part = f' · {cat_cn}' if cat_cn else ''
            try:
                overall_card.Eta = f'正在扫描: {reg_label} ({pct_str}{cat_part} · 剩{matched.open_remaining}项)'
            except Exception:
                pass
        if region_changed:
            logger.attr(
                'ScanningRegion',
                f'{reg_label} (官方探索度 {pct_str} | 进度 {matched.tracked_done}/{matched.tracked_total} | '
                f'本区待收 {matched.open_remaining} 项'
                + (f' | 当前: {cat_cn}' if cat_cn else '')
                + ')',
            )
    return matched
