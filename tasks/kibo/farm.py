"""
Targeted continuous species farm ("杀蝶 / 刷因子") & KiboPlanner catch queue runner.

Supports:
- Resolving a target species by name / ID / keyword and expanding its evolution family (`petGroup`)
  when `FarmFamily=True` (e.g., `森彩灵蝶 500185` -> `小浮蝶 500043 -> 浮蝶 500044 -> 幻蝶 500045 -> 森彩灵蝶 500185`).
- Unifying WorldBoss spawns (`reborn='6|60'`, e.g. `1001004 森彩灵蝶`), wild placements (`KiboSource.wild`),
  and fixed enemy camps (`KiboSource.fights`, `reborn='6|600'`) into `FarmSpot`s ordered by shortest
  travel/respawn wait.
- Continuous single-boss or multi-spot farm loop with respawn cooldown tracking, `CardStockRecord` updates,
  automatic `HomeProduce` trigger when cards dip below reserve, and strict shiny/special boss abort guard.
"""
from dataclasses import dataclass
import math
import time

from alasio.base.timer import Timer
from alasio.logger import logger
from module.base.server_day import server_day
from module.config.config_file import ConfigFile
from module.turns import time_up, turn_stopped

from tasks.combat.boss_catch import boss_card_choice, is_boss_catchable
from tasks.kibo.catch import KNOCK_OUTS
from tasks.kibo.hunt import HUNT_PLANES, fogged_regions, route_metres, spots, usable_landings
from tasks.kibo.keywords import KiboSource, KiboSpecies
from tasks.kibo.special import LEFT_SECONDS
from tasks.kibo.target import SPOT_LINK, group_spots, spot_target
from tasks.kibo.walk_limit import DETOUR, ON_FOOT, TELEPORT_SECONDS, WalkLimitMixin
from tasks.map.keywords import MapPlane, MapRegion, Teleport
from tasks.map.route.target import RouteTarget, select_targets
from tasks.world.keywords import WorldBoss

# Families farmed on one route (FarmRotation): the 雾叶密林 butterflies (森彩灵蝶) and the bat cave next to them
# (怯影之翼), the community's 蝴蝶蝙蝠 route; any member of a family brings in the others
FARM_ROTATION = ((500185, 500360),)


def family_ids(species):
    """
    Returns:
        tuple[int, ...]: KiboSpecies ids of an evolution family (`pet_group`), the species alone if it has none
    """
    group = KiboSpecies.instances[species].pet_group if species in KiboSpecies.instances else 0
    if not group:
        return (species,)
    return tuple(s.id for s in KiboSpecies.instances.values() if s.pet_group == group)


def farm_rotation(spec):
    """
    Returns:
        list: `spec` and the families farmed with it
    """
    sp = resolve_species(spec)
    if sp is None:
        return [spec]
    family = set(family_ids(sp.id))
    out = [spec]
    for route in FARM_ROTATION:
        if any(set(family_ids(r)) & family for r in route):
            out += [r for r in route if not set(family_ids(r)) & family]
    return out

# Seconds of fixed fight camp respawn (`spawnerReborn='6|600'`) and wild spot retry pause
FIGHT_REBORN_SECONDS = 600
WILD_RETRY_SECONDS = 300
# Maximum seconds to wait in-place for a boss respawn before ending the session
MAX_RESPAWN_WAIT = 120.0
# Distance within which we are already standing at a boss spot (skip teleport/long walk)
AT_SPOT_METRES = 18.0
# Tighter arrival tolerance for wild/fight kibo spots so nearby spots (9-15m) are still walked to
AT_WILD_SPOT_METRES = 6.0
# Clears of a WorldBoss a day: its 04:00 spawn and BOSS_RESPAWN_LIMIT = 5 respawns (`tables/game.json`), reset at
# 04:00 UTC+8
BOSS_DAILY_LIMIT = 6
# A boss not there: looked for again after this many seconds, left for the day after BOSS_ABSENT_TRIES such visits
BOSS_ABSENT_RETRY = 180
BOSS_ABSENT_TRIES = 3
# Chance of a kibo at a spot on its first visit after the 04:00 refresh (everything is up then, the odds of a special
# one are 5x: petDailyRefreshProb), and at a boss with clears left
FIRST_SWEEP_CHANCE = {'fight': 0.9, 'wild': 0.4}
BOSS_CHANCE = 0.9
# A boss catch counts as this many camp catches in the order of the spots: the final form of the family, a few clears
# a day only, each one lost if its respawn is not taken
BOSS_WORTH = 6.
# Seconds of a visit after the arrival: a look round and a catch at a camp, a fight and a catch at a boss, and of a
# teleport out and back
VISIT_SECONDS = {'boss': 120., 'fight': 25., 'wild': 25.}
RELOAD_SECONDS = 40.
# Spots of the plan in the log
PLAN_LINES = 5
# A walk given up this close to a camp ends there: a plate shows from farther, the look round costs less than the way
NEAR_METRES = 20.
# Walks given up to a spot until it is left out for the day, and seconds until the second one: in the same run, after
# a few other spots
WALK_TRIES = 2
WALK_RETRY = 300
# A camp fills up again within 27 min to 3 h
REFILL_SECONDS = 10800
# Seconds a respawned spot may wait for others coming due, so that one teleport shows them all
RELOAD_PATIENCE = 90
# Shiny hunt: seconds of basic attacks at a plain kibo before it is left to star-link, and between two attacks
KILL_SECONDS = 15
KILL_ATTACK_INTERVAL = 0.35
# Seconds before the next run when a run found its spots empty in a row
FARM_EMPTY_PAUSE = 1200
# A kibo that got away from the throws at a spot: the spot again after this many seconds
MISSED_RETRY_SECONDS = 45
# Throws at a special kibo (异色 / 闪光 / 星彩): until caught or no card is left
SHINY_THROWS = 30
# Skip wild `fight` spots within this distance of any WorldBoss on the same plane (prevents boss aggro without catch_hp)
BOSS_EXCLUSION_METRES = 25.0
# Prefer waiting out a short boss respawn (<= 65 s) rather than thrashing away to wild spots mid-boss-cap
BOSS_WAIT_PREFER_SECONDS = 65.0
# Merge co-located `fight` camps across evolution stages within this radius (m) into one stop
FIGHT_MERGE_METRES = 12.0
# Story-only / uncatchable (`groupType=1`, `uncatchableType=2`) `world_enemy_group` IDs present in `KiboSource.fights`
# (`476`: 500185 森彩灵蝶 story; `523`: 500185 森彩灵蝶 & 500360 怯影之翼 story)
UNCATCHABLE_STORY_FIGHT_GROUPS = frozenset({476, 523})
# Catchable species with `behaviorType == 2` in `pet.json` (52 species):
# their world nameplates show `[Lv.N]` + name WITHOUT the cyan round card icon (`KIBO_PLATE_ICON`),
# so `kibo_look()` cannot spot them by plate icon and they are caught directly via Star-link sweep.
# 小浮蝶 / 浮蝶 / 幻蝶 (500043-500045) are not among them: their plates carry the icon on the HUD and in star-link
# mode (live 12-20, 23 frames of the 雾叶密林 camps).
PLATELESS_SPECIES = frozenset({
    500002, 500003, 500004, 500005, 500006, 500007, 500023,
    500046, 500047, 500048, 500054, 500079, 500114, 500115, 500116, 500123, 500124,
    500125, 500126, 500127, 500128, 500147, 500148, 500149, 500164, 500165, 500166,
    500173, 500174, 500175, 500220, 500247, 500248, 500249, 500297, 500304, 500305,
    500313, 500319, 500320, 500357, 500365, 500366, 500368, 500371, 500544, 500573,
    500605, 500748, 500764, 500817, 500819,
})
# behaviorType == 2: they hover, a plate high on the screen is a kibo above the character, not a far one (live 12-20:
# butterflies 3-5 m up at the camp centre read as far, the approach ran past them and lost them)
FLYING_SPECIES = PLATELESS_SPECIES | frozenset({500043, 500044, 500045})
# Card a flying kibo gets when the card setting is 'cheapest': it is not stepped up on a low rate (the lock would be
# lost), so it starts with one that catches
FLYING_CARD = 'blue'


class BossDailyRecord:
    """
    Persistent per-config daily WorldBoss clear/catch counter (`config/<name>.boss_daily.json`),
    keyed by CN server date resetting at 04:00 UTC+8 (`BOSS_DAILY_LIMIT`).
    """

    def __init__(self, file, readonly=False, now=None):
        self.file = file
        self.readonly = readonly
        data = file.load() if (not readonly and file.exists()) else {}
        self.date = str(data.get('date') or '')
        self.counts = {}
        for k, v in (data.get('counts') or {}).items():
            try:
                self.counts[int(k)] = max(int(v), 0)
            except (TypeError, ValueError):
                continue
        self._sync_day(now=now)

    @classmethod
    def for_config(cls, config, folder=None, now=None):
        readonly = folder is None and bool(getattr(config, 'is_template_config', False))
        return cls(ConfigFile(config, 'boss_daily', folder=folder), readonly=readonly, now=now)

    def _sync_day(self, now=None):
        today = server_day(now)
        if self.date != today:
            self.date = today
            self.counts = {}

    def count(self, boss_id, now=None):
        self._sync_day(now=now)
        return self.counts.get(int(boss_id), 0)

    def remaining(self, boss_id, limit=BOSS_DAILY_LIMIT, now=None):
        return max(0, int(limit) - self.count(boss_id, now=now))

    def is_exhausted(self, boss_id, limit=BOSS_DAILY_LIMIT, now=None):
        return self.count(boss_id, now=now) >= int(limit)

    def add(self, boss_id, delta=1, now=None):
        self._sync_day(now=now)
        bid = int(boss_id)
        self.counts[bid] = self.counts.get(bid, 0) + max(int(delta), 0)
        return self.counts[bid]

    def mark_exhausted(self, boss_id, limit=BOSS_DAILY_LIMIT, now=None):
        self._sync_day(now=now)
        bid = int(boss_id)
        self.counts[bid] = max(self.counts.get(bid, 0), int(limit))
        return self.counts[bid]

    def save(self):
        if self.readonly:
            return
        self.file.save({
            'date': self.date,
            'counts': {str(k): v for k, v in sorted(self.counts.items())},
        })


def parse_reborn_seconds(reborn):
    """
    Parse `spawnerReborn` rule (e.g. `'6|60'` -> 60, `'1|600'` -> 600). Returns 0 if daily/none.
    """
    parts = [p for p in str(reborn or '').split('|') if p]
    if len(parts) >= 2 and parts[0] in ('1', '6') and parts[1].isdigit():
        return int(parts[1])
    return 0


def resolve_species(spec):
    """
    Resolve a `KiboSpecies` from an instance, integer id, `'KiboSpecies_500185'`, or CN/EN/JP name.
    Returns None if empty or unrecognized.
    """
    if isinstance(spec, KiboSpecies):
        return spec
    if spec is None:
        return None
    text = str(spec).strip()
    if not text or text.lower() in ('none', '_none', 'any'):
        return None
    if text.isdigit():
        found = KiboSpecies.instances.get(int(text))
        if found is not None:
            return found
    found = KiboSpecies.find_or_none(text)
    if found is not None:
        return found
    # Also try WorldBoss name -> pet species (e.g. '幻域兽·柯瑞夏' -> 500537)
    boss = WorldBoss.find_or_none(text)
    if boss is not None and boss.pet:
        return KiboSpecies.instances.get(boss.pet)
    return None


def farm_species_options():
    """
    Catchable Kibo species with at least one boss, wild, or fight farm spot in
    `KiboSource` or catchable `WorldBoss`.

    Returns:
        list[KiboSpecies]: Catchable WorldBoss species first, then by rarity desc, evolution family, id
    """
    boss_pets = {boss.pet for boss in WorldBoss.all() if is_boss_catchable(boss) and boss.pet}
    ids = set()
    for src in KiboSource.instances.values():
        sp = KiboSpecies.instances.get(src.id)
        if not (sp and sp.catchable and sp.cn):
            continue
        has_catchable_boss = any(
            bid in WorldBoss.instances and is_boss_catchable(WorldBoss.instances[bid])
            for bid in src.bosses
        )
        if src.wild or src.fights or has_catchable_boss:
            ids.add(sp.id)
    for sid in boss_pets:
        sp = KiboSpecies.instances.get(sid)
        if sp and sp.catchable and sp.cn:
            ids.add(sp.id)
    return sorted(
        (KiboSpecies.instances[sid] for sid in ids),
        key=lambda s: (0 if s.id in boss_pets else 1, -s.rarity, s.pet_group or 9999, s.id),
    )


def species_family(spec, include_family=True):
    """
    Resolve catchable `KiboSpecies` for `spec`, expanding its full `petGroup` evolution family
    when `include_family=True`.

    Args:
        spec: KiboSpecies, int id, keyword name, or CN/EN/JP name
        include_family (bool): True to resolve the whole evolution line (`petGroup`)

    Returns:
        tuple[KiboSpecies, ...]:
    """
    sp = resolve_species(spec)
    if sp is None:
        return ()
    if not include_family:
        return (sp,) if sp.catchable else ()
    group = family_ids(sp.id)
    out = []
    for sid in group:
        member = KiboSpecies.instances.get(sid)
        if member is not None and member.catchable:
            out.append(member)
    return tuple(out)


@dataclass
class FarmSpot:
    """One catchable spawn spot for targeted species farming."""
    key: str
    kind: str  # 'boss' | 'wild' | 'fight'
    species: KiboSpecies
    plane: int
    position: tuple
    reborn_seconds: int = 0
    boss: WorldBoss = None
    target: RouteTarget = None
    teleport: Teleport = None
    metres: float = 0.
    detail: str = ''

    def way(self, plane=0, here=None, pace=ON_FOOT):
        """
        The way to the spot from where the character is, on foot or by a teleport to the landing.

        Args:
            plane (int): Map the character is on
            here (tuple[float, float]): None if not known
            pace (Pace):

        Returns:
            tuple[float, float]: Seconds of the whole way, and of the walk in it
        """
        straight = math.dist(self.teleport.landing[:2], self.position) if self.teleport is not None else None
        walk = pace.seconds(self.metres, straight)
        way = TELEPORT_SECONDS + walk, walk
        if plane == self.plane and here is not None:
            direct = math.dist(here, self.position)
            # No route from the landing: none from here either, but through the air
            metres = direct * DETOUR if math.isfinite(self.metres) else math.inf
            walk = pace.seconds(metres, direct) if direct > AT_WILD_SPOT_METRES else 0.
            way = min(way, (walk, walk))
        return way


def _region_id(plane, x, z):
    region = MapRegion.at(plane, x, z)
    return region.id if region else 0


def _nearest_landing(plane, position, landings, walker):
    candidates = sorted(
        landings.get(plane, ()),
        key=lambda t: math.hypot(t.landing[0] - position[0], t.landing[1] - position[1]),
    )[:2]
    best_tp, best_m = None, math.inf
    for tp in candidates:
        m = walker(plane, tuple(tp.landing[:2]), tuple(position[:2]))
        if m < best_m:
            best_tp, best_m = tp, m
    return best_tp, best_m


def _camp_heights(planes):
    """
    Returns:
        dict: plane -> list of (x, z, height) of its enemy camps (objects.json enemy_fixed)
    """
    from tasks.map.route.objects import load_objects
    out = {}
    for plane in planes:
        try:
            out[plane] = [(r[0], r[1], r[2]) for r in load_objects(plane).rows('enemy_fixed')]
        except Exception as e:
            logger.warning(f'No enemy camps of {plane}: {e}')
            out[plane] = []
    return out


def _camp_height(heights, plane, pos):
    """
    Height of the camp nearest to `pos` within SPOT_LINK metres, 0 if none. The navigator lands at it: without a
    height it settled on the canopy of the giant leaves above the 雾叶密林 camps (live 12-20), out of sight of
    the kibo below.
    """
    best, best_d = 0., SPOT_LINK
    for x, z, y in heights.get(plane, ()):
        d = math.hypot(x - pos[0], z - pos[1])
        if d <= best_d:
            best, best_d = y, d
    return best


def resolve_farm_spots(
    species_spec,
    include_family=True,
    method='auto',
    teleports=None,
    locked=(),
    planes=HUNT_PLANES,
    walker=None,
    boss_id=0,
):
    """
    Resolve all reachable farm spots for `species_spec`, ordered by shortest travel distance.

    Args:
        species_spec: Target species name, ID, or `KiboSpecies`
        include_family (bool): Expand evolution family (`petGroup`) when True
        method (str): `'auto'` (boss + wild + fight), `'boss_only'`, or `'wild_only'`
        teleports (iterable[Teleport] | None): Defaults to `Teleport.instances.values()`
        locked (iterable[Teleport | int]): Locked teleports (including fogged star nodes)
        planes (tuple[int, ...]): Open-world planes to farm
        walker (callable | None): `(plane, a, b) -> metres` (defaults to `route_metres`)
        boss_id (int): Optional specific `WorldBoss.id` filter

    Returns:
        list[FarmSpot]:
    """
    method = 'auto' if method == 'all' else method
    if method not in ('auto', 'boss_only', 'wild_only'):
        raise ValueError(f'Unknown FarmMethod: {method}')

    specs = species_spec if isinstance(species_spec, (list, tuple)) else [species_spec]
    species_list = tuple(dict.fromkeys(
        sp for spec in specs for sp in species_family(spec, include_family=include_family)))
    if not species_list and not boss_id:
        return []
    species_ids = {sp.id for sp in species_list}

    all_teleports = list(Teleport.instances.values()) if teleports is None else list(teleports)
    landings = usable_landings(all_teleports, locked, planes)
    fog = fogged_regions(all_teleports, locked)
    walker = walker or route_metres

    found = []

    if method in ('auto', 'boss_only'):
        for boss in WorldBoss.all():
            if not is_boss_catchable(boss):
                continue
            if boss_id and boss.id != boss_id:
                continue
            if not boss_id and boss.pet not in species_ids:
                continue
            if boss.plane_id not in landings:
                continue
            if _region_id(boss.plane_id, *boss.position[:2]) in fog:
                continue
            targets = select_targets(boss.plane_id, bosses=[boss.name])
            target = targets[0] if targets else RouteTarget(
                position=tuple(boss.position[:2]),
                kind='boss',
                object_id=0,
                spawner=0,
                plane=boss.plane_id,
                region=boss.region_id,
                ref=boss.enemy_group,
                reborn=boss.reborn,
                appear=boss.appear,
            )
            tp, metres = _nearest_landing(boss.plane_id, target.position, landings, walker)
            if tp is None or not math.isfinite(metres):
                continue
            sp_kw = KiboSpecies.instances.get(boss.pet) or species_list[0]
            reborn_s = parse_reborn_seconds(boss.reborn) or 60
            found.append(FarmSpot(
                key=f'boss:{boss.id}',
                kind='boss',
                species=sp_kw,
                plane=boss.plane_id,
                position=tuple(target.position[:2]),
                reborn_seconds=reborn_s,
                boss=boss,
                target=target,
                teleport=tp,
                metres=round(metres, 1),
                detail=f'WorldBoss {boss.cn} ({boss.id})',
            ))

    if method in ('auto', 'wild_only'):
        for sp in species_list:
            src = KiboSource.instances.get(sp.id)
            if src is None:
                continue
            # Wild placements from objects.json (grouped by 20 m radius), fallback to KiboSource.wild
            by_plane = {}
            for plane in planes:
                if plane not in landings:
                    continue
                objs = [t for t in select_targets(plane, species=[sp]) if _region_id(plane, *t.position) not in fog]
                if objs:
                    by_plane[plane] = [spot_target(g) for g in group_spots(objs, link=SPOT_LINK)]
            if not by_plane and src.wild:
                raw_plane = {}
                for plane, x, z in src.wild:
                    if plane in landings and _region_id(plane, x, z) not in fog:
                        raw_plane.setdefault(plane, []).append((x, z))
                for plane, pts in raw_plane.items():
                    targets = []
                    for mid, cnt in spots(pts, link=SPOT_LINK):
                        pos = (round(mid[0], 1), round(mid[1], 1))
                        targets.append(RouteTarget(
                            position=pos,
                            kind='kibo',
                            object_id=0,
                            spawner=0,
                            plane=plane,
                            region=_region_id(plane, *pos),
                            item_id=cnt,
                            ref=sp.id,
                        ))
                    by_plane[plane] = targets

            for plane, targets in by_plane.items():
                for target in targets:
                    tp, metres = _nearest_landing(plane, target.position, landings, walker)
                    if tp is None or not math.isfinite(metres):
                        continue
                    found.append(FarmSpot(
                        key=f'wild:{sp.id}:{target.key}',
                        kind='wild',
                        species=sp,
                        plane=plane,
                        position=tuple(target.position[:2]),
                        reborn_seconds=WILD_RETRY_SECONDS,
                        target=target,
                        teleport=tp,
                        metres=round(metres, 1),
                        detail=f'Wild {sp.cn}',
                    ))

            # Fixed / enemy camps from KiboSource.fights (e.g. enemy_fixed 10-minute respawn).
            # Exclude WorldBoss duplicates (`f[3] == 'boss'`), story/uncatchable groups, and any camp
            # within `BOSS_EXCLUSION_METRES` of a WorldBoss on the same plane.
            if src.fights:
                boss_positions = [(b.plane_id, tuple(b.position[:2])) for b in WorldBoss.all()]

                def _near_world_boss(plane_id, pt):
                    return any(
                        bp == plane_id and math.hypot(pt[0] - bx, pt[1] - bz) <= BOSS_EXCLUSION_METRES
                        for bp, (bx, bz) in boss_positions
                    )

                f_by_plane = {}
                heights = _camp_heights(planes)
                for f in src.fights:
                    if len(f) >= 4 and f[3] == 'boss':
                        continue
                    if len(f) >= 5 and f[4] in UNCATCHABLE_STORY_FIGHT_GROUPS:
                        continue
                    plane, x, z = f[0], f[1], f[2]
                    if _near_world_boss(plane, (x, z)):
                        continue
                    if plane in landings and _region_id(plane, x, z) not in fog:
                        f_by_plane.setdefault(plane, []).append((x, z))
                for plane, pts in f_by_plane.items():
                    for mid, cnt in spots(pts, link=SPOT_LINK):
                        pos = (round(mid[0], 1), round(mid[1], 1))
                        if _near_world_boss(plane, pos):
                            continue
                        tp, metres = _nearest_landing(plane, pos, landings, walker)
                        if tp is None or not math.isfinite(metres):
                            continue
                        target = RouteTarget(
                            position=pos,
                            kind='fight',
                            object_id=0,
                            spawner=0,
                            plane=plane,
                            region=_region_id(plane, *pos),
                            item_id=cnt,
                            ref=sp.id,
                            reborn=f'6|{FIGHT_REBORN_SECONDS}',
                            height=_camp_height(heights, plane, pos),
                        )
                        found.append(FarmSpot(
                            key=f'fight:{sp.id}:{plane}:{pos[0]:.0f},{pos[1]:.0f}',
                            kind='fight',
                            species=sp,
                            plane=plane,
                            position=pos,
                            reborn_seconds=FIGHT_REBORN_SECONDS,
                            target=target,
                            teleport=tp,
                            metres=round(metres, 1),
                            detail=f'Fight {sp.cn} ({cnt})',
                        ))

    # Merge co-located `fight` spots sharing identical/overlapping camp coords across evolution stages
    # (e.g. mixed camps 5308/5309 spawning 小浮蝶 + 浮蝶 + 幻蝶 at the exact same point) into one stop.
    merged = []
    fight_buckets = []
    for s in found:
        if s.kind != 'fight':
            merged.append(s)
            continue
        matched = None
        for bucket in fight_buckets:
            rep = bucket[0]
            if rep.plane == s.plane and math.hypot(rep.position[0] - s.position[0],
                                                   rep.position[1] - s.position[1]) <= FIGHT_MERGE_METRES:
                matched = bucket
                break
        if matched is None:
            fight_buckets.append([s])
        else:
            matched.append(s)
    for bucket in fight_buckets:
        if len(bucket) == 1:
            merged.append(bucket[0])
            continue
        rep = bucket[0]
        total_cnt = sum(max(int(getattr(b.target, 'item_id', 1) or 1), 1) for b in bucket)
        names = '/'.join(dict.fromkeys(b.species.cn for b in bucket if b.species is not None))
        rep.target = RouteTarget(
            position=rep.position,
            kind='fight',
            object_id=0,
            spawner=0,
            plane=rep.plane,
            region=rep.target.region if rep.target else 0,
            item_id=total_cnt,
            ref=rep.species.id if rep.species else 0,
            reborn=f'6|{FIGHT_REBORN_SECONDS}',
            height=rep.target.height if rep.target else 0.,
        )
        rep.detail = f'Fight {names} ({total_cnt})'
        merged.append(rep)

    # Prefer deterministic spawns first: boss -> enemy_fixed fight camps -> probabilistic wild habitats
    merged.sort(key=lambda s: (0 if s.kind == 'boss' else (1 if s.kind == 'fight' else 2), s.metres, s.key))
    return merged


def select_next_farm_spot(spots_list, cooldowns, now, blocked=(), current_plane=0, current_pos=None, value=None,
                          pace=ON_FOOT):
    """
    Pick the next best `FarmSpot`.

    With `value` (spot, travel seconds -> expected kibo per second of the visit), the ready spots go by it, the
    best first; the order below applies to the rest. A long walk has no rule of its own, it is in the seconds: species
    with far stops only would wait for all the near ones (小夜蝠, 影蝠, 稚牙虎, 羊面悍狼).

    Ordering:
    0. Ready WorldBoss spots (`wait == 0`), preferring `current_plane` and shortest travel.
    1. Unblocked WorldBoss spots respawning soon (`wait <= BOSS_WAIT_PREFER_SECONDS`) so a boss
       with remaining daily quota finishes cleanly without thrashing across maps.
    2. Ready wild/fight spots (`wait == 0`), preferring `current_plane` and shortest effective
       distance from `current_pos` to sweep nearby spots cleanly without map ping-ponging.
    3. Remaining spots on longer cooldown, ordered by `wait + effective_travel`.

    Returns:
        tuple[FarmSpot | None, float]: `(spot, wait_seconds)`
    """
    active = [s for s in spots_list if s.key not in blocked]
    if not active:
        return None, 0.0

    def eff_distance(spot):
        if current_plane and spot.plane == current_plane and current_pos is not None:
            direct = math.hypot(current_pos[0] - spot.position[0], current_pos[1] - spot.position[1])
            # Direct run vs teleport (~20 s ≈ 120 m at 6 m/s) + walk from landing
            return min(direct, spot.metres + 120.0)
        return spot.metres

    def eff_travel(spot):
        return spot.way(current_plane, current_pos, pace)[0]

    def rank(spot):
        wait = max(0.0, cooldowns.get(spot.key, 0.0) - now)
        if value is not None and wait <= 0:
            return (-1, -value(spot, eff_travel(spot)), spot.key)
        plane_pen = 0 if (not current_plane or spot.plane == current_plane) else 1
        # Deterministic enemy_fixed camps (`fight`) precede daily-rotated probabilistic habitats (`wild`)
        kind_bias = 0 if spot.kind == 'boss' else (1 if spot.kind == 'fight' else 2)
        dist = eff_distance(spot)
        if spot.kind == 'boss':
            if wait <= 0:
                return (0, plane_pen, dist, spot.key)
            if wait <= BOSS_WAIT_PREFER_SECONDS:
                return (1, wait + eff_travel(spot), plane_pen, dist, spot.key)
        if wait <= 0:
            return (2, plane_pen, kind_bias, dist, spot.key)
        return (3, wait + eff_travel(spot), kind_bias, dist, spot.key)

    best = min(active, key=rank)
    wait = max(0.0, cooldowns.get(best.key, 0.0) - now)
    return best, wait


def log_plan(pick, value, chance, plane=0, here=None, pace=ON_FOOT):
    """
    The order of the next spots with its numbers, before the first step: a wrong map or a long walk shows here.

    Args:
        pick (callable): (keys left out, plane, position) -> FarmSpot | None, the next one
        value (callable): (spot, travel seconds) -> expected kibo per second
        chance (callable): spot -> chance of a kibo there
    """
    done = set()
    for k in range(PLAN_LINES):
        spot = pick(done, plane, here)
        if spot is None:
            break
        travel, walk = spot.way(plane, here, pace)
        plane_obj = MapPlane.find(spot.plane)
        logger.info(f'Plan {k + 1}: {plane_obj.cn if plane_obj else spot.plane} {spot.detail} '
                    f'({spot.position[0]:.0f}, {spot.position[1]:.0f}), way {travel:.0f} s with {walk:.0f} s of walk, '
                    f'chance {chance(spot):.0%}, {value(spot, travel) * 60:.2f} finds a minute')
        done.add(spot.key)
        plane, here = spot.plane, spot.position


def load_planner_catch_queue(config):
    """
    Load `catch_queue` from `config/<name>.kibo_planner.json` if present and valid.

    Returns:
        list[dict]: Normalized queue entries (`species`, `method`, `count`, `family`, `boss_id`)
    """
    if getattr(config, 'is_template_config', False):
        return []
    name = getattr(config, 'config_name', config)
    file = ConfigFile(name, 'kibo_planner')
    if not file.exists():
        return []
    try:
        data = file.load()
    except Exception as e:
        logger.warning(f'Failed to read kibo_planner state: {e}')
        return []
    raw_queue = data.get('catch_queue') if isinstance(data, dict) else None
    if not isinstance(raw_queue, list):
        return []

    out = []
    for entry in raw_queue:
        if not isinstance(entry, dict):
            continue
        species = entry.get('species') or entry.get('species_id') or entry.get('species_name')
        boss_id = int(entry.get('boss_id') or 0)
        if not boss_id and isinstance(entry.get('routes'), list) and entry['routes']:
            first_route = entry['routes'][0]
            if isinstance(first_route, dict) and first_route.get('kind') == 'boss':
                boss_id = int(first_route.get('boss_id') or 0)
        if (not species and not boss_id) or entry.get('route_source') == 'egg_only':
            continue
        raw_method = str(entry.get('method') or entry.get('route_source') or entry.get('kind') or 'auto')
        if raw_method in ('boss', 'boss_only'):
            method = 'boss_only'
        elif raw_method in ('wild', 'fight', 'wild_only'):
            method = 'wild_only'
        else:
            method = 'auto'
        count = max(1, int(entry.get('count') or entry.get('need') or entry.get('target_count') or 1))
        goal_kind = entry.get('goal_type') or entry.get('kind') or ''
        family = bool(entry.get('family', raw_method != 'boss_only' and goal_kind in ('factor_farm', 'labour_build')))
        out.append({
            'species': species,
            'method': method,
            'count': count,
            'family': family,
            'boss_id': boss_id,
            'goal_id': entry.get('goal_id'),
        })
    return out


def planner_queue_caught(config, goal_id, caught):
    """
    Take what was caught off the `catch_queue`, a second run before the next plan would catch it all again.

    Args:
        config (Config):
        goal_id: Of the entry, None for a queue without ids, which is left as it is
        caught (int):
    """
    if caught <= 0 or goal_id is None or getattr(config, 'is_template_config', False):
        return
    file = ConfigFile(getattr(config, 'config_name', config), 'kibo_planner')
    data = file.load() if file.exists() else {}
    queue = data.get('catch_queue')
    if not isinstance(queue, list):
        return
    for entry in queue:
        if isinstance(entry, dict) and entry.get('goal_id') == goal_id and entry.get('count'):
            entry['count'] = max(int(entry['count']) - caught, 0)
    data['catch_queue'] = [e for e in queue if not isinstance(e, dict) or e.get('count') != 0]
    file.save(data)


@dataclass
class FarmStats:
    """What one farm run did, for the log and the dashboard"""
    start: float
    caught: int = 0
    killed: int = 0
    boss_caught: int = 0
    boss_died: int = 0
    visits: int = 0
    empty: int = 0
    missed: int = 0
    travel_s: float = 0.
    catch_s: float = 0.
    fight_s: float = 0.
    wait_s: float = 0.
    shiny_seen: int = 0
    shiny_caught: int = 0
    _logged: int = 0

    def visit(self, spot, result):
        self.visits += 1
        if result in ('none', 'unreachable'):
            self.empty += 1
        elif result in ('missed', 'escaped', 'died'):
            self.missed += 1
        logger.info(f'[KiboFarmVisit] {spot.detail}: {result}')

    def shiny(self, status, name):
        if status == 'caught':
            self.shiny_caught += 1
        else:
            self.shiny_seen += 1

    def per_hour(self, now):
        hours = max(now - self.start, 1.) / 3600.
        return round(self.caught / hours, 1)

    def log(self, now, final=False):
        if not final and self.visits == self._logged:
            return
        self._logged = self.visits
        minutes = (now - self.start) / 60.
        logger.attr('KiboFarmStats', (
            f'{minutes:.1f} min, {self.visits} visits, caught {self.caught} ({self.per_hour(now)}/h, '
            f'killed {self.killed}, '
            f'boss {self.boss_caught} caught {self.boss_died} died), empty {self.empty}, missed {self.missed}, '
            f'special seen {self.shiny_seen} caught {self.shiny_caught}; seconds travel {self.travel_s:.0f} '
            f'catch {self.catch_s:.0f} boss {self.fight_s:.0f} wait {self.wait_s:.0f}'
        ))

    def dashboard(self, config, now):
        if now - self.start < 300 or self.visits == 0:
            return
        config.KiboFarmRate.set(int(round(self.per_hour(now))))


class FarmState:
    """
    config/<config>.kibo_farm.json: when each farm spot is ready again, kept across runs and restarts.

    A spot cleared by the farm respawns on its clock, but the client shows the respawn only after a teleport made
    after it (live 12-20: four 雾叶密林 camps looked at on foot twice, none with a kibo; after a teleport out and back
    three of them had one; the 森彩灵蝶 boss absent after 60 s in place, there after a teleport). So a spot waiting
    for a respawn is visited only after a teleport later than its clock (`needs_reload`).

    ready: spot key -> time.time() when the spot is worth a visit again
    resync: spot key -> if it waits for a respawn (seen only after a teleport), not for a kibo still there
    cleared: spot key -> when the farm caught a kibo there last (a camp respawns `reborn_seconds` after it is empty)
    absent: boss spot key -> visits in a row that found no boss
    missed: spot key -> visits in a row that caught none of the kibo there (KiboCollect)
    given_up: spot key -> walks given up to it today (WalkLimit), WALK_TRIES of them and it is left out until 04:00
    caught_today: kibo the farm mode caught today, for FarmCount
    learned: spot key -> [visits, visits that found a kibo], kept over the days, for the order of the spots
    ways: CollectStop.way_key -> metres of the route from its landing, -1 if there is none, for a day: a new version
        may have new walk data
    synced: time.time() of the last teleport in this run (not kept: other tasks move the character in between)
    """

    def __init__(self, file=None, now=None):
        self.file = file
        data = file.load() if (file is not None and file.exists()) else {}
        now = time.time() if now is None else now
        # Clocks older than a day are stale
        self.ready = {k: float(v) for k, v in (data.get('ready') or {}).items() if float(v) > now - 86400}
        self.cleared = {k: float(v) for k, v in (data.get('cleared') or {}).items() if float(v) > now - 86400}
        self.resync = {k: bool(v) for k, v in (data.get('resync') or {}).items()}
        self.absent = {k: int(v) for k, v in (data.get('absent') or {}).items()}
        self.missed = {k: int(v) for k, v in (data.get('missed') or {}).items()}
        self.given_up = {k: int(v) for k, v in (data.get('given_up') or {}).items()}
        self.caught_today = int(data.get('caught_today') or 0)
        # Learned over the days: spot key -> [visits that could find a kibo, visits that found one]
        self.learned = {k: [int(v[0]), int(v[1])] for k, v in (data.get('learned') or {}).items()}
        self.ways = {k: float(v) for k, v in (data.get('ways') or {}).items()}
        # spot key -> time.time() of the last visit that counted, for the refill of the camps
        self.looked = {k: float(v) for k, v in (data.get('looked') or {}).items() if float(v) > now - 86400}
        self.synced = 0.
        self.date = str(data.get('date') or '')
        if self.date != server_day(now):
            # The 04:00 reset respawns everything
            self.date = server_day(now)
            self.ready, self.cleared, self.resync, self.absent, self.missed = {}, {}, {}, {}, {}
            self.given_up, self.ways = {}, {}
            self.caught_today = 0

    @property
    def unreachable(self):
        """
        Returns:
            set[str]: Keys of the spots left out until 04:00
        """
        return {k for k, n in self.given_up.items() if n >= WALK_TRIES}

    def walk_given_up(self, spot, now=None):
        """
        One walk that got nowhere may be a slow host or something in the way, the second one is a bad way.
        """
        now = time.time() if now is None else now
        self.given_up[spot.key] = self.given_up.get(spot.key, 0) + 1
        self.ready[spot.key] = now + WALK_RETRY
        self.resync[spot.key] = False
        logger.info(f'{spot.detail}: walk given up, ' + (
            'left out until 04:00' if spot.key in self.unreachable else f'again in {WALK_RETRY // 60} min'))

    def learn(self, spot, found, refill=0., now=None):
        """
        Args:
            refill (float): A visit within so many seconds of the last one that counted does not count, the camp
                may not be full again. The farm goes by the respawn clock of its spots, there each one counts
        """
        now = time.time() if now is None else now
        if now - self.looked.get(spot.key, 0.) < refill:
            return
        self.looked[spot.key] = now
        entry = self.learned.setdefault(spot.key, [0, 0])
        entry[0] += 1
        entry[1] += int(bool(found))

    def chance(self, spot):
        """
        Returns:
            float: The chance of a kibo at a ready spot: high on its first visit after the 04:00 refresh, else its
                share of visits that found one (prior 1 in 3)
        """
        if spot.kind == 'boss':
            return BOSS_CHANCE if not self.absent.get(spot.key) else BOSS_CHANCE / (1 + self.absent[spot.key])
        if spot.key not in self.ready:
            return FIRST_SWEEP_CHANCE.get(spot.kind, 0.5)
        visits, found = self.learned.get(spot.key, (0, 0))
        return (found + 1) / (visits + 3)

    def first_sweep(self, spots_list, blocked=()):
        """
        Returns:
            list[FarmSpot]: Spots not looked at since the 04:00 refresh
        """
        return [s for s in spots_list if s.key not in blocked and s.key not in self.ready]

    def wait_respawn(self, spot, ready):
        self.ready[spot.key] = ready
        self.resync[spot.key] = True

    def wait_kibo(self, spot, ready):
        self.ready[spot.key] = ready
        self.resync[spot.key] = False

    def needs_reload(self, spot):
        """
        Returns:
            bool: If the spot respawned since the last teleport, its kibo show only after another one
        """
        return bool(self.resync.get(spot.key)) and self.ready.get(spot.key, 0.) > self.synced

    def reload_batch(self, spots_list, now, blocked=()):
        """
        Spots worth a teleport now: respawned since the last one, once the first of them has waited RELOAD_PATIENCE
        seconds or no other respawn is due within that time (the next ones join the same teleport).

        Returns:
            list[FarmSpot]: Empty if the teleport can wait
        """
        pending = [s for s in spots_list if s.key not in blocked and self.needs_reload(s)]
        due = [s for s in pending if self.ready.get(s.key, 0.) <= now]
        if not due:
            return []
        oldest = min(self.ready.get(s.key, 0.) for s in due)
        coming = [s for s in pending if now < self.ready.get(s.key, 0.) <= now + RELOAD_PATIENCE]
        if now - oldest >= RELOAD_PATIENCE or not coming:
            return due
        return []

    def boss_cleared(self, spot, now):
        self.wait_respawn(spot, now + (spot.reborn_seconds or 60))
        self.absent.pop(spot.key, None)

    def boss_absent(self, spot, now):
        """
        Returns:
            int: Visits in a row that found no boss
        """
        self.absent[spot.key] = self.absent.get(spot.key, 0) + 1
        self.wait_respawn(spot, now + BOSS_ABSENT_RETRY)
        return self.absent[spot.key]

    def save(self):
        if self.file is None:
            return
        self.file.save({
            'date': self.date,
            'ready': {k: round(v, 1) for k, v in self.ready.items()},
            'resync': self.resync,
            'cleared': {k: round(v, 1) for k, v in self.cleared.items()},
            'absent': self.absent,
            'missed': self.missed,
            'given_up': self.given_up,
            'caught_today': self.caught_today,
            'learned': self.learned,
            'looked': {k: round(v) for k, v in self.looked.items()},
            'ways': self.ways,
        })


class KiboFarmMixin(WalkLimitMixin):
    """
    Continuous targeted species farming loop mixed into `KiboCatch`.
    """
    BOSS_FAILURES_IN_ROW = 4
    _farm_target_spot = None
    _farm_boss_engaged = False
    # The last walk was given up near its spot: nothing found there says little about the spot
    farm_near_only = False
    _boss_daily = None
    _farm_card_min_by_plane = None
    # TurnLimit, the farm starts no new spot once it is reached, None for no limit
    kibo_farm_deadline = None
    # time.time() when the next spot of the last run is ready, None if the run did not end for a respawn
    kibo_farm_next = None
    # The run in progress, and the special kibo name of the target being caught ('' for a plain one)
    _farm_stats = None
    farm_target_shiny = ''
    # time.time() of the last teleport, which makes the client show every respawn around the landing
    _farm_synced_at = 0.
    # time.time() of the last look at the big map for special kibo markers (shiny hunt)
    _farm_special_at = 0.
    # The farm mode uses cards only: what is not proven ordinary is never attacked, whatever SpecialKibo.Unproven says.
    # The boss of the route has to be weakened before it can be caught, for it the setting decides
    farm_cards_only = False

    def field_strict(self, boss=None):
        return (self.farm_cards_only and boss is None) or super().field_strict(boss)

    def teleport(self, *args, **kwargs):
        result = super().teleport(*args, **kwargs)
        if result:
            self._farm_synced_at = time.time()
        return result

    def kibo_farm_state(self):
        if getattr(self.config, 'is_template_config', False):
            return FarmState()
        return FarmState(ConfigFile(self.config, 'kibo_farm'))

    def kibo_boss_daily(self, now=None):
        if self._boss_daily is None:
            self._boss_daily = BossDailyRecord.for_config(self.config, now=now)
        return self._boss_daily

    def is_in_fight(self):
        """
        Returns:
            bool: True if open-world combat indicators show the character is actively under attack
        """
        from tasks.combat.boss_catch import boss_bar
        from tasks.combat.enemy import enemy_bars
        if hasattr(self, 'is_auto_fighting') and self.is_auto_fighting():
            return True
        if hasattr(self, 'is_combo') and self.is_combo():
            return True
        img = getattr(getattr(self, 'device', None), 'image', None)
        if img is not None:
            if boss_bar(img) is not None:
                return True
            if enemy_bars(img):
                return True
        return False

    def _farm_engaged_target_boss(self):
        spot = self._farm_target_spot
        if spot is None:
            return False
        here = getattr(self.minimap, 'position', None)
        plane = getattr(self.minimap, 'plane', 0)
        if spot.kind == 'boss':
            from tasks.combat.boss_catch import boss_bar
            if boss_bar(self.device.image) is not None:
                return True
            return plane == spot.plane and here is not None and math.dist(here, spot.position) <= 45.0
        # For fixed kibo camps (`fight`), do not let FieldWorldGuard kill aggroed target kibos near the camp
        if spot.kind == 'fight':
            return plane == spot.plane and here is not None and math.dist(here, spot.position) <= 22.0
        return False

    def handle_world_combat(self):
        if self._farm_engaged_target_boss():
            logger.info(f'Target {self._farm_target_spot.detail} aggroed during approach, handing off to catch')
            self._farm_boss_engaged = True
            return False
        return super().handle_world_combat()

    def handle_walk_combat(self):
        if self._farm_engaged_target_boss():
            logger.info(f'Target {self._farm_target_spot.detail} aggroed during walk, handing off to catch')
            self._farm_boss_engaged = True
            return False
        return super().handle_walk_combat()

    def farm_is_at_spot(self, spot):
        here = getattr(self.minimap, 'position', None)
        plane = getattr(self.minimap, 'plane', 0)
        tol = AT_SPOT_METRES if spot.kind == 'boss' else AT_WILD_SPOT_METRES
        return plane == spot.plane and here is not None and math.dist(here, spot.position) <= tol

    def farm_reload_spot(self, spot):
        """
        Teleport away to reload the zone around `spot` (e.g. when a WorldBoss did not respawn while waiting
        in place inside its spawn zone).

        Returns:
            bool: True if a reload teleport succeeded
        """
        if not hasattr(self, 'teleport'):
            return False
        tp = spot.teleport
        if tp is not None and math.hypot(
            tp.landing[0] - spot.position[0], tp.landing[1] - spot.position[1]
        ) <= AT_SPOT_METRES:
            tp = None
        if tp is None and hasattr(self, 'world_teleports'):
            candidates = [
                t for t in self.world_teleports(spot.plane)
                if math.hypot(t.landing[0] - spot.position[0], t.landing[1] - spot.position[1]) > AT_SPOT_METRES
            ]
            if candidates:
                tp = min(
                    candidates,
                    key=lambda t: math.hypot(t.landing[0] - spot.position[0], t.landing[1] - spot.position[1]),
                )
        if tp is None:
            tp = spot.teleport
        if tp is None:
            return False
        logger.info(f'Reloading zone for {spot.detail} via teleport {tp.cn}')
        if not self.teleport(tp):
            return False
        if hasattr(self, 'map_init'):
            self.map_init(tp.arrival_plane, tp.landing)
        return True

    def farm_goto_spot(self, spot):
        """
        Navigate to `spot` unless already standing within arrival tolerance on the same map.

        Returns:
            bool: True if arrived at `spot` (or engaged target boss/camp during approach)
        """
        self.farm_near_only = False
        if self.farm_is_at_spot(spot):
            return True
        threshold = 10.0 if spot.kind == 'boss' else self.STOP_THRESHOLD
        height = (
            (getattr(spot.boss, 'height', None) or None)
            if spot.boss is not None
            else (getattr(spot.target, 'height', None) or None)
        )
        self._farm_target_spot = spot if spot.kind in ('boss', 'fight') else None
        self._farm_boss_engaged = False
        try:
            arrived = self.kibo_goto(spot.plane, spot.position, threshold=threshold, height=height)
            if not arrived and self.walk_given_up and spot.kind != 'boss' and self.minimap.plane == spot.plane \
                    and self.minimap.position is not None \
                    and math.dist(self.minimap.position, spot.position) <= NEAR_METRES:
                logger.info(f'Near enough to look for {spot.detail}')
                self.farm_near_only = True
                return True
            return arrived or self._farm_boss_engaged
        finally:
            self._farm_target_spot = None
            self._farm_boss_engaged = False

    def farm_shiny_found(self, status, name, screenshot=''):
        """
        A special kibo met by the farm: recorded (config/<config>.kibo_shiny.json), counted in the run and on the
        dashboard, sent by OnePush when it is set up.

        Args:
            status (str): 'seen' (on its plate or boss bar), 'caught', 'left' (a boss the farm does not attack)
            name (str): Its name as read
            screenshot (str): A UID-masked capture
        """
        from module.notify import notify_shiny
        from tasks.combat.boss_catch import mask_and_save_boss_screenshot
        from tasks.kibo.shiny import ShinyRecord
        if not screenshot and getattr(self.device, 'image', None) is not None:
            screenshot = mask_and_save_boss_screenshot(self.device.image, prefix=f'shiny_{status}')
        plane = getattr(self.minimap, 'plane', 0) or 0
        position = getattr(self.minimap, 'position', None)
        stats = self._farm_stats
        if stats is not None:
            stats.shiny(status, name)
        record = ShinyRecord.for_config(self.config)
        record.add(status, name, plane=plane, position=position, screenshot=screenshot)
        record.save()
        plane_obj = MapPlane.find(plane) if plane else None
        actions = {
            'seen': '星结中，只用星结卡收服，绝不攻击',
            'caught': '已用星结卡收服',
            'left': '头目需要削血才能收服，已零攻击离开，等你上线处理',
        }
        notify_shiny(
            self.config,
            label=name,
            plane=plane_obj.cn if plane_obj is not None else '',
            position=position,
            action=actions.get(status, status),
            screenshot=screenshot,
        )
        if status == 'caught':
            with self.config.batch_set():
                self.config.KiboShinyCaught.add()
        elif status in ('seen', 'left'):
            self.config.KiboShinySeen.add()

    def farm_wild_spot(self, spot, card='cheapest', reserve=5, max_throws=5, goal=None):
        """
        Catch one kibo at a camp or a wild spot. Every kibo here is caught by star-link, nothing is attacked:
        a special one among them is caught like the others, with the throws kept up until it is caught or no card
        is left (SHINY_THROWS).

        The kibo is found by its plate (the butterflies of the 雾叶密林 camps carry the plate icon like the walking
        kibo, live 12-20), approached and aimed at under its plate. Without a plate in sight, an aggroed kibo shows
        an HP bar instead: locked on and swept for. Neither: the spot is empty, left at once (a look around takes
        ~8 s, the old blind sweep of an empty camp 40-130 s).

        Args:
            goal (int): Star-link catches wanted of a species: kibo whose plate names one that has them are passed
                over, and no card goes on one whose lock panel shows them; a special kibo is caught all the same.
                None to catch any

        Returns:
            str: 'caught', 'no_card', 'card_unreadable', 'box_full', 'none', 'missed', 'refused', 'full' (see goal)

        Pages:
            in: page_main, at the spot
            out: page_main
        """
        from tasks.combat.field import FIGHT_LOCKON
        from tasks.kibo.catch import wild_fly_sweep
        from tasks.kibo.kibo import KIBO_FAR_Y
        from tasks.kibo.plate import has_label, kibo_plates
        from tasks.kibo.shiny import is_shiny_name, plate_name

        self.kibo_follower_away()
        min_by_plane = self._farm_card_min_by_plane if isinstance(self._farm_card_min_by_plane, dict) else {}
        extra = {}
        if card == 'cheapest' and min_by_plane.get(spot.plane, 0) > 0:
            extra['card_min_index'] = min_by_plane[spot.plane]

        self.farm_target_shiny = ''
        throws = max_throws
        throw_card = card
        look = {}
        if goal is not None:
            extra['goal'] = goal
            look['wanted'] = lambda p: self.collect_plate_wanted(p, goal)
        bearing = self.kibo_look(**look)
        if bearing is not None:
            plate = self.kibo_sighted_plate
            name = plate_name(self.device.image, plate) if plate is not None else ''
            if name:
                logger.attr('KiboPlateName', name)
            if is_shiny_name(name):
                self.farm_target_shiny = name
                throws = SHINY_THROWS
                extra.pop('goal', None)
                logger.warning(f'Special kibo on the plate: {name}, star-link only until caught')
                self.farm_shiny_found('seen', name)
            plate_y = self.kibo_sighted['plate_y'] if self.kibo_sighted else 0
            seen = KiboSpecies.find_ocr(name) if name and goal is not None else None
            species = seen or spot.species
            flying = species is not None and species.id in FLYING_SPECIES
            if flying:
                # Standing at the spot already: face it, star-link aims at its plate from here. The card it has is
                # thrown: stepping up to a stronger one lets go of the lock, a hovering kibo is gone by the next aim
                # (live 12-20: 小浮蝶 locked at 29 %, cancelled for a better card, not found again)
                extra['sweep'] = wild_fly_sweep
                extra['step_up'] = False
                if card == 'cheapest':
                    # A white / green card locks a camp butterfly at 29-41 %, two hits of 37 / 41 % broke free (live
                    # 12-20); a blue one at 97-100 %
                    throw_card = FLYING_CARD
            far = plate_y < KIBO_FAR_Y and not flying
            steps = self.kibo_approach(bearing, far=far, plate_y=plate_y)
            if self.kibo_sighted is not None:
                self.kibo_sighted['runs'] = steps
            if flying and not [p for p in kibo_plates(self.device.screenshot()) if has_label(self.device.image, p)]:
                # It flew on while the character turned: once more where it is now
                bearing = self.kibo_look(**look)
                if bearing is None:
                    return 'none'
                self.kibo_approach(bearing, far=False)
            if self._kibo_spot_has_aggro_bar():
                # It came at the character: its plate gave way to an HP bar
                self.field_tap(FIGHT_LOCKON)
                extra.update(sweep=wild_fly_sweep, use_plates=False)
            res = self.catch(card=throw_card, reserve=reserve, throws=throws, **extra)
            if res == 'no_card' and throw_card != card:
                logger.info(f'No {throw_card} card above the reserve, the {card} one')
                res = self.catch(card=card, reserve=reserve, throws=throws, **extra)
            if res == 'full' and seen is not None and self.aim_progress is not None:
                # The next look passes it over
                record = self.kibo_catch_record()
                if record.set(seen, self.aim_progress):
                    record.save()
        elif self._kibo_spot_has_aggro_bar() or (spot.species is not None and spot.species.id in PLATELESS_SPECIES):
            self.kibo_sighted = None
            if self._kibo_spot_has_aggro_bar():
                self.field_tap(FIGHT_LOCKON)
            res = self.catch(card=card, reserve=reserve, throws=throws, sweep=wild_fly_sweep, use_plates=False,
                             **extra)
        else:
            return 'none'
        if card == 'cheapest' and isinstance(self._farm_card_min_by_plane, dict):
            self._farm_card_min_by_plane[spot.plane] = max(
                min_by_plane.get(spot.plane, 0), int(getattr(self, 'last_card_min_index', 0) or 0))
        if res == 'caught':
            name = getattr(self, 'caught_name', '') or ''
            if is_shiny_name(name) or self.farm_target_shiny:
                self.farm_shiny_found('caught', name or self.farm_target_shiny)
        return res

    def farm_plain_names(self, spot):
        """
        Returns:
            tuple[str, ...]: CN and JP names of the plain kibo a spot of the farm may hold (its evolution family)
        """
        names = []
        for sp in species_family(spot.species, include_family=True) if spot.species is not None else ():
            names += [n for n in (sp.cn, sp.jp) if n]
        return tuple(names)

    def farm_plates_plain(self, names):
        """
        Every kibo plate on this screenshot reads as a plain kibo of `names` (shiny.name_is_plain: name and glyph
        width), and there is at least one.

        Returns:
            list[KiboPlate] | None: The plates, None if a plate is not surely plain or there is none
        """
        from tasks.kibo.plate import guard_plates, has_label
        from tasks.kibo.shiny import name_is_plain, plate_name, plate_name_width
        image = self.device.image
        plates = [p for p in guard_plates(image) if has_label(image, p)]
        if not plates:
            return None
        for plate in plates:
            name = plate_name(image, plate)
            width = plate_name_width(image, plate)
            if not name_is_plain(name, width, names):
                logger.info(f'Plate {plate} not surely plain: {name!r} {width}px')
                return None
        return plates

    def farm_kill_plain(self, spot):
        """
        Shiny hunt: clear a plain kibo of a camp by attacks, its respawn may be a special one. Two checks, each one
        vetoes: every plate in sight reads plain (name and glyph width), and no special kibo of the big map
        (census, farm_special_look) is within 40 m; both on two screenshots in a row before the first attack and on
        every screenshot of the bout. Basic attacks only (skills and ultimates reach the kibo around); a second kibo
        coming into the fight stops them too. Anything not sure is left to star-link, and so is every species whose
        闪光 variant has no name of its own (shiny.FLASH_NAMED).

        Returns:
            str: 'killed', 'unsure' (nothing attacked, or attacks stopped), 'none' (no kibo in sight)

        Pages:
            in: page_main, facing a kibo of the spot
            out: page_main
        """
        from tasks.combat.enemy import enemy_bars
        from tasks.combat.field import FIGHT_LOCKON

        from tasks.kibo.shiny import PROOF_ORDINARY, enemy_proof

        names = self.farm_plain_names(spot)
        if not names:
            return 'unsure'
        family = [s.id for s in species_family(spot.species)] if spot.species is not None else ()
        if enemy_proof(name=names[0], species=family) != PROOF_ORDINARY:
            # Whatever SpecialKibo.Unproven says: a hunt has the cards for what is not proven. That the plates read
            # one of these names is checked twice below
            return 'unsure'
        self.device.screenshot()
        first = self.farm_plates_plain(names)
        if first is None or self.farm_special_near():
            return 'unsure'
        self.device.screenshot()
        second = self.farm_plates_plain(names)
        if second is None or len(second) != len(first) or self.farm_special_near():
            return 'unsure'
        logger.info(f'Plain kibo confirmed on two frames: {second}, clearing by basic attacks')
        self.field_tap(FIGHT_LOCKON)
        limit = Timer(KILL_SECONDS).start()
        quiet = Timer(2, count=4)
        attack = Timer(KILL_ATTACK_INTERVAL)
        try:
            for _ in self.loop():
                if limit.reached():
                    logger.info('Kibo not cleared in time, left to star-link')
                    return 'unsure'
                if self.farm_special_near():
                    return 'unsure'
                image = self.device.image
                from tasks.kibo.plate import guard_plates, has_label
                plates = [p for p in guard_plates(image) if has_label(image, p)]
                if plates and self.farm_plates_plain(names) is None:
                    logger.warning('A plate not surely plain in the fight, attacks stop')
                    return 'unsure'
                bars = enemy_bars(image)
                if len(bars) > 1:
                    logger.warning('A second kibo joined the fight, attacks stop')
                    return 'unsure'
                if not plates and not bars:
                    quiet.start()
                    if quiet.reached():
                        logger.info('Kibo cleared')
                        return 'killed'
                    continue
                quiet.clear()
                if attack.reached():
                    self.field_attack(taps=1)
                    attack.reset()
        finally:
            self.control_release()

    def farm_special_near(self):
        """
        Returns:
            bool: If a special kibo of the big map (census) is within 40 m: the second veto of the shiny hunt
        """
        special = self.field_special_kibo()
        if special is not None:
            logger.warning(f'Special kibo of the big map near {special}: no attack')
            return True
        return False

    def farm_special_look(self, plane):
        """
        The big map at the farm: the markers the server puts near special kibo (星异 / 星耀 / 星彩闪烁点, 珍迹奇波) in
        view go into the census, each new one recorded. The shiny hunt does this after each teleport, before any
        attack.

        Pages:
            in: Any
            out: page_main
        """
        from tasks.map.keywords import MapPlane
        from tasks.stroll.census import CENSUS_MERGE, KIBO_KINDS, Census
        plane_obj = MapPlane.find(plane)
        if plane_obj is None or not self.bigmap_plane_set(plane_obj):
            self.ui_goto_main()
            return
        census = Census(ConfigFile(self.config, 'census'))
        since = time.time() - 86400
        for marker in self.bigmap_markers():
            kind = KIBO_KINDS.get(marker.kind.id) if marker.kind is not None else None
            if kind is None or marker.position is None:
                continue
            if census.near(plane, marker.position, (kind,), CENSUS_MERGE, since=since) is None:
                self.farm_shiny_found('seen', f'{marker.kind.cn} ({marker.position[0]:.0f}, {marker.position[1]:.0f})')
            census.add(plane, kind, marker.position)
        census.save()
        self.ui_goto_main()

    def farm_hunt_spot(self, spot, card='cheapest', reserve=5, max_throws=5):
        """
        Shiny-hunt visit of a camp: a plain kibo is cleared by attacks (farm_kill_plain), a special one or one not
        surely plain is caught by star-link (farm_wild_spot).

        Returns:
            str: 'killed', or what farm_wild_spot() returns
        """
        from tasks.kibo.kibo import KIBO_FAR_Y
        if not self._farm_special_at or self._farm_synced_at > self._farm_special_at:
            # What the last teleport showed: special kibo markers into the census before any attack
            self.farm_special_look(spot.plane)
            self._farm_special_at = time.time()
        self.kibo_follower_away()
        bearing = self.kibo_look()
        if bearing is None:
            return 'none'
        plate_y = self.kibo_sighted['plate_y'] if self.kibo_sighted else 0
        flying = spot.species is not None and spot.species.id in FLYING_SPECIES
        self.kibo_approach(bearing, far=plate_y < KIBO_FAR_Y and not flying, plate_y=plate_y)
        result = self.farm_kill_plain(spot)
        if result == 'killed':
            return 'killed'
        return self.farm_wild_spot(spot, card=card, reserve=reserve, max_throws=max_throws)

    def farm_marker(self, sight):
        """
        React to a special kibo at a boss of the route (the player's setting, SpecialKibo).

        Args:
            sight (SpecialSight | None):

        Returns:
            bool: If the farm may fight here: none is near, or it is caught or gone
        """
        if sight is None:
            return True
        self.control_release()
        if self.handle_special_marker():
            return True
        logger.warning('A special kibo stays near this boss, no fight here for a while')
        return False

    def farm_boss_spot(self, spot, boss_card, boss_reserve, max_throws, shiny_action):
        """
        Returns:
            BossCatchOutcome:
        """
        def on_shiny(name, screenshot=''):
            status = 'seen' if shiny_action == 'starlink_only' else 'left'
            self.farm_shiny_found(status, name, screenshot=screenshot)

        outcome = self.boss_weaken_and_catch(
            spot.boss, card=boss_card, reserve=boss_reserve, max_throws=max_throws, shiny_action=shiny_action,
            on_shiny=on_shiny,
        )
        if outcome.status == 'caught' and outcome.shiny_name:
            self.farm_shiny_found('caught', outcome.shiny_name, screenshot=outcome.screenshot)
        return outcome

    def _farm_select(self, state, spots_list, now_ts, blocked, cur_plane, cur_pos, spot_value):
        """
        The next spot: the best ready one that shows its kibo without a teleport; a teleport is made for a batch of
        respawns at once, not for each (live 12-20: one per camp, 13 teleports in 30 min).

        Returns:
            tuple[FarmSpot | None, float]: The spot and the seconds until it is ready
        """
        pace = self.kibo_pace()
        batch = state.reload_batch(spots_list, now_ts, blocked)
        unsynced = {s.key for s in spots_list if state.needs_reload(s)}
        spot, wait = select_next_farm_spot(
            spots_list, state.ready, now_ts, blocked=set(blocked) | unsynced, current_plane=cur_plane,
            current_pos=cur_pos, value=spot_value, pace=pace)
        if batch and (spot is None or wait > 0):
            spot, wait = select_next_farm_spot(
                batch, state.ready, now_ts, blocked=blocked, current_plane=cur_plane, current_pos=cur_pos,
                value=spot_value, pace=pace)
        elif spot is None or wait > RELOAD_PATIENCE:
            spot, wait = select_next_farm_spot(
                spots_list, state.ready, now_ts, blocked=blocked, current_plane=cur_plane, current_pos=cur_pos,
                value=spot_value, pace=pace)
        return spot, wait

    def kibo_farm(
        self,
        species_spec,
        count=10,
        method='auto',
        family=True,
        card='cheapest',
        card_reserve=5,
        boss_card='boss',
        boss_reserve=5,
        max_throws=5,
        shiny_action='abort',
        max_wait=MAX_RESPAWN_WAIT,
        now_fn=time.time,
        sleep_fn=None,
        boss_id=0,
        action='catch',
    ):
        """
        Farm a species (or its evolution family) round its spots: the world boss, the camps, the wild spots.

        The spots respawn on their own clocks (boss 60 s after a clear, at most BOSS_DAILY_LIMIT clears a day;
        camps 600 s; wild spots unknown, retried after WILD_RETRY_SECONDS), kept in FarmState so a run that ends
        or restarts goes on with the same clocks. The next spot is the ready one nearest to the character
        (select_next_farm_spot); when none is ready the farm waits for the first one up to `max_wait`, beyond
        that the run ends and `self.kibo_farm_next` says when to come back.

        Returns:
            int: Kibo caught in this call
        """
        logger.hr(f'Kibo farm: {species_spec} ({method}, family={family}, target={count})', level=2)
        self.kibo_card_unreadable = False
        self.kibo_farm_next = None
        if sleep_fn is None:
            def _wait_screenshots(seconds: float):
                from alasio.base.timer import Timer
                wait_timer = Timer(max(float(seconds), 0.0)).start()
                while not wait_timer.reached():
                    self.device.screenshot()

            sleep_fn = _wait_screenshots

        locked = set(getattr(self, 'teleport_locked', ()))
        if not getattr(self.config, 'is_template_config', False):
            from tasks.map.world.teleports import TeleportRecord
            locked |= {t.id for t in TeleportRecord.for_config(self.config.config_name).teleports()}
        spots_list = resolve_farm_spots(
            species_spec,
            include_family=family,
            method=method,
            locked=locked,
            boss_id=boss_id,
        )
        if not spots_list:
            logger.warning(f'No reachable farm spots found for {species_spec!r} (method={method})')
            return 0
        logger.info(f'Farm spots ({len(spots_list)}): {[s.detail for s in spots_list[:8]]}')

        if self.kibo_log is None and not getattr(self.config, 'is_template_config', False):
            from tasks.kibo.target import KiboSpotLog
            self.kibo_log = KiboSpotLog.for_config(self.config)
        self.kibo_no_card = False
        self.kibo_boss_no_card = False
        self.kibo_box_full = False
        self._farm_card_min_by_plane = {}
        state = self.kibo_farm_state()
        stats = self._farm_stats = FarmStats(start=now_fn())

        has_wild = any(s.kind != 'boss' for s in spots_list)
        blocked = set(state.unreachable)
        now_ts = now_fn()
        boss_daily = self.kibo_boss_daily(now=now_ts)

        def block_bosses(reason):
            logger.warning(f'{reason}, boss spots left out')
            for s in spots_list:
                if s.kind == 'boss':
                    blocked.add(s.key)

        for s in spots_list:
            if s.kind == 'boss' and self.field_must_leave(boss=s.boss):
                self.field_unproven_log(f'刷种路线上的头目 {s.boss.cn}', f'Boss {s.boss.cn} of the farm route')
                blocked.add(s.key)
        for s in spots_list:
            if s.kind == 'boss' and s.boss is not None and boss_daily.is_exhausted(s.boss.id, now=now_ts):
                blocked.add(s.key)
                logger.info(f'{s.detail} cleared {boss_daily.count(s.boss.id, now=now_ts)} times today '
                            f'(limit {BOSS_DAILY_LIMIT}), left out')

        def boss_cards_out():
            """
            Returns:
                bool: If the farm has to stop (no other spots to farm)
            """
            self.kibo_boss_no_card = True
            if method == 'auto' and has_wild:
                block_bosses(f'Boss cards down to the reserve {boss_reserve}')
                return False
            logger.warning(f'No {boss_card} cards left above BossCardReserve {boss_reserve}')
            self.kibo_no_card = True
            return True

        stock = self.kibo_card_stock()
        if any(s.kind == 'boss' and s.key not in blocked for s in spots_list):
            if not boss_card_choice(stock_record=stock, reserve=boss_reserve, card=boss_card)[0]:
                if boss_cards_out():
                    return 0

        boss_failures = 0
        wild_failures = 0
        # Per spot, how many times in a row its kibo knocked her out of star-link mode
        knocks = {}
        last_plane = 0
        last_pos = None
        stay = None
        first = state.first_sweep(spots_list, blocked)
        if first:
            # Everything respawned at 04:00 with 5x the odds of a special kibo: each spot once, the best first
            logger.info(f'Kibo farm: first sweep since the 04:00 refresh, {len(first)} spots')

        def spot_value(spot, travel):
            cost = travel + VISIT_SECONDS.get(spot.kind, 25.) + (RELOAD_SECONDS if state.needs_reload(spot) else 0.)
            worth = BOSS_WORTH if spot.kind == 'boss' else 1.
            return state.chance(spot) * worth / max(cost, 1.)

        def plan_pick(done, plane, here):
            ready = [s for s in spots_list if s.key not in blocked | done and state.ready.get(s.key, 0.) <= now_ts]
            return select_next_farm_spot(ready, {}, now_ts, current_plane=plane, current_pos=here, value=spot_value,
                                         pace=self.kibo_pace())[0]

        log_plan(plan_pick, spot_value, state.chance, getattr(self.minimap, 'plane', 0),
                 getattr(self.minimap, 'position', None), self.kibo_pace())

        while stats.caught < count:
            now_ts = now_fn()
            if turn_stopped(self.config):
                break
            if time_up(self.kibo_farm_deadline):
                logger.info('Kibo farm: time is up')
                break
            cur_plane = getattr(self.minimap, 'plane', 0) or last_plane
            cur_pos = getattr(self.minimap, 'position', None)
            if cur_pos is None and cur_plane == last_plane:
                cur_pos = last_pos
            state.synced = max(state.synced, self._farm_synced_at)
            if stay is not None:
                # A camp of several kibo: the next one of it, right here
                spot, wait, stay = stay, 0., None
            else:
                spot, wait = self._farm_select(state, spots_list, now_ts, blocked, cur_plane, cur_pos, spot_value)
            if spot is None:
                logger.warning('No farm spot left today (boss limit, special kibo, no cards)')
                break
            if wait > max_wait:
                self.kibo_farm_next = now_ts + wait
                logger.info(f'Next spot {spot.detail} is ready in {wait:.0f}s, the run ends here')
                break
            if wait > 0:
                logger.info(f'Waiting {wait:.0f}s for {spot.detail}')
                target_ts = now_ts + wait
                while True:
                    rem = target_ts - now_fn()
                    if rem <= 0 or turn_stopped(self.config):
                        break
                    self.device.stuck_record_clear()
                    sleep_fn(min(rem, 10.0))
                stats.wait_s += wait
                if turn_stopped(self.config):
                    break

            if state.needs_reload(spot):
                due = sum(1 for s in spots_list if s.key not in blocked and state.needs_reload(s)
                          and state.ready.get(s.key, 0.) <= now_fn())
                logger.info(f'{due} spots respawned since the last teleport, out and back first')
                t0 = now_fn()
                if self.farm_reload_spot(spot):
                    state.synced = max(now_fn(), self._farm_synced_at)
                stats.travel_s += now_fn() - t0
            t0 = now_fn()
            arrived = self.farm_goto_spot(spot)
            stats.travel_s += now_fn() - t0
            if not arrived:
                state.ready[spot.key] = now_fn() + 300.0
                if self.walk_given_up:
                    state.walk_given_up(spot, now_fn())
                    blocked |= state.unreachable
                    state.save()
                stats.visit(spot, 'unreachable')
                if spot.kind == 'boss':
                    boss_failures += 1
                    if boss_failures >= self.BOSS_FAILURES_IN_ROW:
                        block_bosses('Boss not reached several times in a row')
                else:
                    wild_failures += 1
                    if wild_failures >= self.FAILURES_IN_ROW:
                        logger.warning('Too many spots not reached in a row, wild spots left out')
                        for s in spots_list:
                            if s.kind != 'boss':
                                blocked.add(s.key)
                continue
            last_plane, last_pos = spot.plane, spot.position

            t0 = now_fn()
            if spot.kind == 'boss':
                if not self.farm_marker(self.special_look_now()):
                    state.ready[spot.key] = now_fn() + LEFT_SECONDS
                    stats.visit(spot, 'special')
                    continue
                outcome = self.farm_boss_spot(spot, boss_card, boss_reserve, max_throws, shiny_action)
                # The respawn counts from here, the look falls into the wait for it
                now_ts = now_fn()
                stats.fight_s += now_ts - t0
                # The fight hid the marker of a special kibo near
                safe = self.farm_marker(self.special_after_fight())
                status = outcome.status
                stats.visit(spot, status)
                if status in ('caught', 'died'):
                    boss_failures = 0
                    state.boss_cleared(spot, now_ts)
                    if spot.boss is not None:
                        cleared = boss_daily.add(spot.boss.id, now=now_ts)
                        boss_daily.save()
                        if cleared >= BOSS_DAILY_LIMIT:
                            blocked.add(spot.key)
                            logger.info(f'{spot.detail} cleared {cleared} times today, left out until 04:00')
                    if status == 'caught':
                        stats.caught += 1
                        stats.boss_caught += 1
                        self.kibo_caught_add(spot.target)
                        stock = self.kibo_card_stock()
                        if (stats.caught < count
                                and not boss_card_choice(stock_record=stock, reserve=boss_reserve, card=boss_card)[0]
                                and boss_cards_out()):
                            break
                    else:
                        stats.boss_died += 1
                elif status == 'no_boss_cards':
                    if boss_cards_out():
                        break
                elif status == 'card_unreadable':
                    self.kibo_card_unreadable = True
                    break
                elif status == 'box_full':
                    self.kibo_box_full = True
                    logger.warning('奇波小屋已满，停止星结（不会自动放生）')
                    break
                elif status == 'shiny':
                    # Left alone, never attacked; it stays until the 04:00 reset or the player catches it
                    blocked.add(spot.key)
                elif status == 'retreat':
                    logger.warning('Team HP low at the boss, boss spots left out')
                    block_bosses('Team HP low at the boss')
                elif status == 'none':
                    absent = state.boss_absent(spot, now_ts)
                    if absent >= BOSS_ABSENT_TRIES:
                        logger.info(f'{spot.detail} absent {absent} times in a row, left out until 04:00')
                        if spot.boss is not None:
                            boss_daily.mark_exhausted(spot.boss.id, now=now_ts)
                            boss_daily.save()
                        blocked.add(spot.key)
                    else:
                        logger.info(f'{spot.detail} absent ({absent}/{BOSS_ABSENT_TRIES}), '
                                    f'back in {BOSS_ABSENT_RETRY}s')
                else:
                    # Escaped, missed, refused, timeout: the boss may still be up and aggroed
                    if hasattr(self, 'field_retreat'):
                        self.field_retreat()
                    state.ready[spot.key] = now_ts + 15
                    boss_failures += 1
                    if boss_failures >= self.BOSS_FAILURES_IN_ROW:
                        block_bosses('Boss not caught several times in a row')
                if not safe:
                    state.ready[spot.key] = max(state.ready.get(spot.key, 0.), now_fn() + LEFT_SECONDS)
            else:
                before = self.knocked_out = knocks.get(spot.key, 0)
                if action == 'hunt':
                    res = self.farm_hunt_spot(spot, card=card, reserve=card_reserve, max_throws=max_throws)
                else:
                    res = self.farm_wild_spot(spot, card=card, reserve=card_reserve, max_throws=max_throws)
                stats.catch_s += now_fn() - t0
                stats.visit(spot, res)
                knocks[spot.key] = self.knocked_out
                if res == 'none' and self.knocked_out > before:
                    # Not empty: she was hit before a card flew
                    res = 'missed'
                near_only = self.farm_near_only and res == 'none'
                if res in ('none', 'caught', 'missed', 'killed') and not near_only:
                    state.learn(spot, res != 'none')
                now_ts = now_fn()
                if res == 'killed':
                    # Plain, cleared by attacks: its respawn may hold a special one
                    stats.killed += 1
                    wild_failures = 0
                    state.wait_kibo(spot, now_ts)
                    state.cleared[spot.key] = now_ts
                elif res == 'caught':
                    stats.caught += 1
                    wild_failures = 0
                    self.kibo_caught_add(spot.target)
                    # A camp of several kibo: stay for the next one, the visit after the last finds it empty
                    state.wait_kibo(spot, now_ts)
                    state.cleared[spot.key] = now_ts
                    if spot.kind == 'fight' and int(getattr(spot.target, 'item_id', 1) or 1) > 1:
                        stay = spot
                elif near_only:
                    state.walk_given_up(spot, now_ts)
                    blocked |= state.unreachable
                elif res == 'none':
                    if spot.key in state.cleared and now_ts - state.cleared[spot.key] < spot.reborn_seconds:
                        # Emptied by the farm itself: back when it respawns
                        state.wait_respawn(spot, state.cleared.pop(spot.key) + spot.reborn_seconds)
                    else:
                        # Emptied by someone else at an unknown time, or not up today
                        state.cleared.pop(spot.key, None)
                        # (live 12-20: back after half the clock, 21 of 26 visits found the same camps empty)
                        state.wait_respawn(spot, now_ts + spot.reborn_seconds)
                        wild_failures += 1
                elif res == 'missed':
                    # A kibo is there and got away from the throws: again soon
                    state.wait_kibo(spot, now_ts + MISSED_RETRY_SECONDS)
                    if knocks[spot.key] >= KNOCK_OUTS:
                        logger.warning(f'Knocked out {knocks[spot.key]} times in a row at {spot.detail}, '
                                       f'left until it respawns')
                        state.wait_respawn(spot, now_ts + spot.reborn_seconds)
                        knocks[spot.key] = 0
                elif res == 'no_card':
                    self.kibo_no_card = True
                    break
                elif res == 'card_unreadable':
                    self.kibo_card_unreadable = True
                    break
                elif res == 'box_full':
                    self.kibo_box_full = True
                    logger.warning('奇波小屋已满，停止星结（不会自动放生）')
                    break
                else:
                    state.wait_kibo(spot, now_ts + MISSED_RETRY_SECONDS)
                if wild_failures >= self.FAILURES_IN_ROW:
                    logger.warning('Too many empty spots in a row, wild spots left out')
                    for s in spots_list:
                        if s.kind != 'boss':
                            blocked.add(s.key)
            state.save()
            stats.log(now_fn())

        if wild_failures >= self.FAILURES_IN_ROW and self.kibo_farm_next is None:
            # The spots ran dry for now: back when some had time to respawn
            self.kibo_farm_next = now_fn() + FARM_EMPTY_PAUSE
        state.save()
        stats.log(now_fn(), final=True)
        stats.dashboard(self.config, now_fn())
        if self.kibo_follower_was_out:
            self.ui_goto_main()
            self.follower_set(True)
        return stats.caught
