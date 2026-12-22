"""
The codex hunt: for the species a user's codex lacks, where they can be obtained and how far that is, ranked.

The game data is the projection's (KiboSource keywords: kibo_sources); the state is the user's own, passed in: the
species the codex showed (CodexRecord, config/<name>.codex.json that KiboCodex writes) and the teleports found locked
(TeleportRecord, config/<name>.teleports.json of World). Walks come from the route planner on the walk grids.
Nothing of an account is in the data or in this module.

    from tasks.codex.record import CodexRecord
    from tasks.map.world.teleports import TeleportRecord
    from tasks.kibo.hunt import hunt_plan
    plan = hunt_plan(CodexRecord.for_config(name).collected, TeleportRecord.for_config(name).teleports())
    for target in plan:      # HuntTarget, the walkable ones nearest first
        ...
    species = missing_species(CodexRecord.for_config(name))    # KiboSpecies to catch, [] if never read

Kinds of source, in the order the plan lists them after the walkable ones:
- wild: a spot of the species' kibo spawners; fight: a spot of the fights it is in (caught after the fight, if
  catchable); boss: a world boss of the species; egg_wild: a wild egg that hatches it. Each is walked to from the
  nearest usable landing: a landing teleport not found locked, on a map of HUNT_PLANES, whose region is not fogged
  (a region whose 星脉节点 is locked shows fog: the minimap gives no position there). Spots in a fogged region are
  left out.
- egg_shop: a shop egg that hatches it, for the codex track to buy (no walk); egg: an egg that can hatch it (EggHatch,
  from the egg's description), sold nowhere in the data.
- locked: placements on a hunted map, but none with a usable landing out of the fog (detail: the maps and regions;
  activating their 星脉节点 opens them); elsewhere: placements only on other maps (dungeons, interiors).
- hint: no placement in the data, the codex's hint names a region.
- none: nothing in the data.
The tables have no day / night or weather condition for any source. The species at a wild spawner change with the
server's daily refresh (04:00): a wild spot is where it lives by the data, KiboSource.refresh has the raw odds.
"""
import math
from dataclasses import dataclass

# Maps hunted, as tasks/kibo/target.py: 新芽山谷, 夏露露村, 弗利斯城邦
HUNT_PLANES = (100000, 200000, 101000)
# Metres a walking minute, measured: the 60-walk bench of the whole navigation stack (2026-12-03 19:14, 53 of 60
# arrived), 94 m per walking minute
WALK_M_PER_MIN = 94.
# Placements this close to the first one of a spot belong to it, metres
SPOT_M = 30.
# Spots of a source walked to per species (the nearest to a landing in a straight line), and landings tried per spot
SPOTS_PER_SOURCE = 2
LANDINGS_PER_SPOT = 2
WALK_KINDS = ('wild', 'fight', 'boss', 'egg_wild')
OTHER_KINDS = ('egg_shop', 'egg', 'locked', 'hint', 'elsewhere', 'none')


@dataclass
class HuntTarget:
    species: int
    name: str
    kind: str
    plane: int = 0
    # (x, z) of the spot, metres
    position: tuple = ()
    # Teleport id to start from
    teleport: int = 0
    metres: float = 0.
    minutes: float = 0.
    # What it is: the spot's placements, the fight kind, the boss, the egg and shop
    detail: str = ''

    def __str__(self):
        where = f' plane {self.plane} ({self.position[0]:.0f}, {self.position[1]:.0f})' if self.position else ''
        walk = f' from teleport {self.teleport}, {self.metres:.0f} m, {self.minutes:.1f} min' if self.teleport else ''
        return f'{self.name} {self.kind}{where}{walk} {self.detail}'.rstrip()


def spots(points, link=SPOT_M):
    """
    Args:
        points: ((x, z), ...)

    Returns:
        list[tuple]: ((x, z) middle, placements), greedy groups of the points within `link` of a group's first one
    """
    groups = []
    for p in points:
        for g in groups:
            if math.hypot(p[0] - g[0][0], p[1] - g[0][1]) <= link:
                g.append(p)
                break
        else:
            groups.append([p])
    return [((sum(p[0] for p in g) / len(g), sum(p[1] for p in g) / len(g)), len(g)) for g in groups]


def fogged_regions(teleports, locked):
    """
    Returns:
        set[int]: MapRegion ids whose 星脉节点 is locked
    """
    locked = {getattr(t, 'id', t) for t in locked}
    return {t.region_id for t in teleports if t.kind == 'star_node' and t.id in locked and t.region_id}


def usable_landings(teleports, locked, planes=HUNT_PLANES):
    """
    Returns:
        dict[int, list]: plane -> the landing teleports not locked, whose region is not fogged
    """
    locked_ids = {getattr(t, 'id', t) for t in locked}
    fog = fogged_regions(teleports, locked_ids)
    out = {}
    for t in teleports:
        if t.kind == 'gate' or not t.landing or t.id in locked_ids or t.arrival_plane_id not in planes:
            continue
        if t.region_id in fog:
            continue
        out.setdefault(t.arrival_plane_id, []).append(t)
    return out


def route_metres(plane, a, b):
    """Metres of the route planner's way from a to b on the plane's walk grid, the straight line without a grid"""
    from tasks.map.route.walk import load_walk
    walk = load_walk(plane)
    if walk is None:
        return math.hypot(b[0] - a[0], b[1] - a[1])
    found = walk.plan(a, b)
    return walk.length(a, found.points) if found.ok else math.inf


class HuntPlanner:
    def __init__(self, sources, teleports, locked=(), planes=HUNT_PLANES, region_of=None, walker=None,
                 speed=WALK_M_PER_MIN, bosses=None, hatch=None, shop_eggs=None):
        """
        Args:
            sources (iterable[KiboSource]): the codex species
            teleports (iterable[Teleport]):
            locked (iterable[Teleport | int]): teleports found locked (TeleportRecord.teleports())
            planes (tuple): maps hunted
            region_of (callable): (plane, x, z) -> MapRegion id or 0, for the fog
            walker (callable): (plane, a, b) -> metres, route_metres by default
            speed (float): metres a walking minute
            bosses (dict): WorldBoss id -> boss (plane_id, position, landing, cn)
            hatch (dict): species -> egg ids that may hatch it (EggHatch)
            shop_eggs (dict): egg -> (shop good, shop) selling it (CodexShopEgg)
        """
        self.sources = list(sources)
        self.teleports = list(teleports)
        self.locked = {getattr(t, 'id', t) for t in locked}
        self.planes = tuple(planes)
        self.landings = usable_landings(self.teleports, self.locked, self.planes)
        self.fog = fogged_regions(self.teleports, self.locked)
        self.region_of = region_of or (lambda plane, x, z: 0)
        self.walker = walker or route_metres
        self.speed = speed
        self.bosses = bosses or {}
        self.hatch = hatch or {}
        self.shop_eggs = shop_eggs or {}

    def walk_to(self, plane, position):
        """
        Returns:
            tuple: (teleport, metres) of the shortest walk from a usable landing, (None, inf) if none
        """
        landings = sorted(self.landings.get(plane, ()), key=lambda t: math.hypot(
            t.landing[0] - position[0], t.landing[1] - position[1]))[:LANDINGS_PER_SPOT]
        best = (None, math.inf)
        for t in landings:
            metres = self.walker(plane, tuple(t.landing[:2]), tuple(position))
            if metres < best[1]:
                best = (t, metres)
        return best

    def nearest(self, species, kind, places, detail):
        """
        The best walk to the spots of `places` ((plane, x, z), ...).

        Returns:
            HuntTarget: None if no spot is on a hunted map with a usable landing and out of the fog
        """
        by_plane = {}
        for plane, x, z in places:
            if plane in self.landings and self.region_of(plane, x, z) not in self.fog:
                by_plane.setdefault(plane, []).append((x, z))
        best = None
        for plane, points in by_plane.items():
            groups = spots(points)

            def straight(group):
                return min(math.hypot(t.landing[0] - group[0][0], t.landing[1] - group[0][1])
                           for t in self.landings[plane])
            for middle, count in sorted(groups, key=straight)[:SPOTS_PER_SOURCE]:
                teleport, metres = self.walk_to(plane, middle)
                if teleport is None or (best is not None and metres >= best.metres):
                    continue
                best = HuntTarget(species.id, species.cn, kind, plane, (round(middle[0], 1), round(middle[1], 1)),
                                  teleport.id, round(metres), round(metres / self.speed, 1),
                                  f'{detail}, {count} placement{"s" if count > 1 else ""}')
        return best

    def targets(self, species):
        """
        Returns:
            list[HuntTarget]: the best target of each kind of source of a species
        """
        out = []
        found = self.nearest(species, 'wild', species.wild, 'kibo spawners')
        if found:
            out.append(found)
        if species.catchable and species.fights:
            kinds = sorted({f[3] for f in species.fights})
            found = self.nearest(species, 'fight', [f[:3] for f in species.fights], '/'.join(kinds))
            if found:
                out.append(found)
        for ident in species.bosses:
            boss = self.bosses.get(ident)
            if boss is None:
                continue
            position = tuple(boss.landing[:2]) if boss.landing else tuple(boss.position[:2])
            found = self.nearest(species, 'boss', [(boss.plane_id, *position)], f'boss {boss.cn}')
            if found and all(t.kind != 'boss' or found.metres < t.metres for t in out):
                out = [t for t in out if t.kind != 'boss'] + [found]
        if species.egg_wild:
            found = self.nearest(species, 'egg_wild', [w[1:] for w in species.egg_wild],
                                 f'egg {species.egg_wild[0][0]}')
            if found:
                out.append(found)
        for egg, good, shop in species.egg_shops[:1]:
            out.append(HuntTarget(species.id, species.cn, 'egg_shop', detail=f'egg {egg}, shop {shop} good {good}'))
        if not species.egg_shops and self.hatch.get(species.id):
            eggs = self.hatch[species.id]
            sold = [e for e in eggs if e in self.shop_eggs]
            if sold:
                good, shop = self.shop_eggs[sold[0]]
                out.append(HuntTarget(species.id, species.cn, 'egg_shop',
                                      detail=f'egg {sold[0]} (may hatch it), shop {shop} good {good}'))
            else:
                out.append(HuntTarget(species.id, species.cn, 'egg', detail='eggs ' + ', '.join(map(str, eggs[:4]))))
        if not any(t.kind in WALK_KINDS for t in out):
            places = [p[:3] for p in species.wild + species.fights] + [w[1:] for w in species.egg_wild]
            for ident in species.bosses:
                boss = self.bosses.get(ident)
                if boss is not None:
                    places.append((boss.plane_id, *tuple(boss.position[:2])))
            hunted = [p for p in places if p[0] in self.planes]
            if hunted:
                regions = sorted({(p[0], self.region_of(*p)) for p in hunted})
                out.append(HuntTarget(species.id, species.cn, 'locked', hunted[0][0], detail='regions ' + ', '.join(
                    f'{plane}/{region}' for plane, region in regions[:4])))
            elif places:
                out.append(HuntTarget(species.id, species.cn, 'elsewhere', places[0][0],
                                      detail='maps ' + ', '.join(str(p) for p in sorted({p[0] for p in places}))))
        if not out:
            if species.hint_region:
                out.append(HuntTarget(species.id, species.cn, 'hint', species.hint_plane,
                                      detail=f'region {species.hint_region}: {species.hint}'))
            else:
                out.append(HuntTarget(species.id, species.cn, 'none', detail=species.hint))
        return out

    def plan(self, collected):
        """
        Args:
            collected (iterable[int]): KiboSpecies ids the user's codex has

        Returns:
            list[HuntTarget]: of the species missing, the walkable targets nearest first, then the shop eggs, the
                hints and the species without a source
        """
        collected = set(collected)
        out = []
        for species in self.sources:
            if species.id not in collected:
                out += self.targets(species)

        def rank(t):
            if t.kind in WALK_KINDS:
                return 0, t.minutes, t.species
            return 1 + OTHER_KINDS.index(t.kind), 0, t.species
        return sorted(out, key=rank)


def hunt_plan(collected, locked=(), planes=HUNT_PLANES, walker=None):
    """
    The plan from the keywords.

    Args:
        collected (iterable[int]): KiboSpecies ids of the user's codex (CodexRecord.collected)
        locked (iterable[Teleport | int]): teleports found locked (TeleportRecord.teleports())
        planes (tuple):
        walker (callable): (plane, a, b) -> metres, the route planner by default

    Returns:
        list[HuntTarget]:
    """
    from tasks.codex.keywords import EggHatch
    from tasks.kibo.keywords import KiboSource
    from tasks.map.keywords import MapRegion, Teleport
    from tasks.world.keywords import WorldBoss

    def region_of(plane, x, z):
        region = MapRegion.at(plane, x, z)
        return region.id if region else 0

    hatch = {}
    for entry in EggHatch.instances.values():
        for species in entry.species:
            hatch.setdefault(species, []).append(entry.egg)
    planner = HuntPlanner(KiboSource.instances.values(), Teleport.instances.values(), locked, planes,
                          region_of=region_of, walker=walker, bosses=dict(WorldBoss.instances), hatch=hatch,
                          shop_eggs=shop_eggs())
    return planner.plan(collected)


def shop_eggs():
    """
    Returns:
        dict: KiboEgg id -> (shop good id, shop id) of the goods selling it: the shops' goods (tasks/shop) where the
            generated keywords have them, the 特殊兑换 eggs (CodexShopEgg) before
    """
    try:
        from tasks.shop.keywords import ShopGoods
    except ImportError:
        from tasks.codex.keywords import CodexShopEgg
        return {offer.egg: (offer.id, offer.shop) for offer in CodexShopEgg.instances.values()}
    out = {}
    for good in ShopGoods.instances.values():
        item = getattr(good, 'item', ()) or ()
        if len(item) >= 2 and item[0] == 'pet_egg':
            out.setdefault(int(item[1]), (good.id, getattr(good, 'shop', 0)))
    return out


def missing_species(record, catches=None):
    """
    The species a user's codex lacks that can be caught in the wild: catchable, with a wild placement on some map
    (KiboSource.wild), not in the codex. For KiboCatch, kibo_spots(plane, teleports, species=missing_species(record)).
    With `catches` also those the user has, hatched or evolved, that are known to be never star-linked: 星结奇波 of
    探索度 counts a species from its first star-link on, owning it is not enough.

    Args:
        record (CodexRecord): the user's codex (CodexRecord.for_config(name))
        catches (KiboCatchRecord | None): the user's star-links, a species never read counts as before

    Returns:
        list[KiboSpecies]: by id, [] when the codex was never read
    """
    from tasks.kibo.keywords import KiboSource, KiboSpecies
    if not record.known:
        return []
    return [KiboSpecies.instances[s.id] for s in sorted(KiboSource.instances.values(), key=lambda s: s.id)
            if s.catchable and s.wild and s.id in KiboSpecies.instances
            and (s.id not in record.collected or (catches is not None and catches.count(s.id) == 0))]


def missing_bosses(record):
    """
    Catchable WorldBoss species not yet in the user's codex.

    Args:
        record (CodexRecord):

    Returns:
        list[WorldBoss]: By boss id, [] when the codex was never read
    """
    from tasks.combat.boss_catch import is_boss_catchable
    from tasks.world.keywords import WorldBoss
    if not record.known:
        return []
    return [
        boss for boss in sorted(WorldBoss.all(), key=lambda b: b.id)
        if is_boss_catchable(boss) and boss.pet not in record.collected
    ]


def hunt_spots(collected, locked=(), plane=HUNT_PLANES[0]):
    """
    The wild spots of the species a user's codex lacks on one map, as RouteTargets like target.kibo_spots() builds
    them (the middle of the placements, the key of the first): out of the fog, on a map with a usable landing, the
    nearest to a landing first.

    Args:
        collected (iterable[int]): KiboSpecies ids of the user's codex
        locked (iterable[Teleport | int]): teleports found locked
        plane (int):

    Returns:
        list[RouteTarget]:
    """
    from tasks.kibo.keywords import KiboSource
    from tasks.kibo.target import group_spots, landing_distance, spot_target, wild_placements
    from tasks.map.keywords import Teleport
    collected = set(collected)
    missing = [k.id for k in KiboSource.instances.values() if k.id not in collected and k.catchable]
    teleports = list(Teleport.instances.values())
    landings = usable_landings(teleports, locked, (plane,)).get(plane, [])
    if not landings or not missing:
        return []
    fog = fogged_regions(teleports, locked)
    found = [spot_target(group) for group in group_spots(wild_placements(plane, species=missing))]
    return sorted((s for s in found if s.region not in fog), key=lambda s: landing_distance(s, landings))
