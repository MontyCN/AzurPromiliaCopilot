"""
Star-link collection (补图鉴 / 补五只): every species once for the panel 星结奇波 of 探索度, then LIMIT catches of each
for the 星识经验. A job with an end, unlike the farm of tasks/kibo/farm.py.

What is wanted is a number of star-link catches per species (KiboCatchRecord), owning a kibo says nothing about it. The
camps and wild placements of all wanted species are put together into stops: evolution lines share their camps, so one
stop may serve several species. The next stop is the one with the most wanted species per second of travel and look:

- species never caught first; as long as one of them has a stop, only they decide the way;
- at a stop every kibo below its goal is caught, that is where the catches two to five come from without a detour;
- a kibo whose lock panel shows the goal reached gets no card (KiboCatchUI.catch(goal=...)).

    stops = collect_stops({500128, 500468}, locked=locked)
    collect_value(stops[0], first={500128}, more=set(), occupancy=0.3)
"""
import math
import time
from dataclasses import dataclass, field

from alasio.logger import logger

from module.config.config_file import ConfigFile
from module.turns import time_up
from tasks.combat.boss_catch import is_boss_catchable
from tasks.kibo.farm import (
    BOSS_EXCLUSION_METRES, FIGHT_REBORN_SECONDS, FarmSpot, FarmState, PLATELESS_SPECIES, REFILL_SECONDS,
    UNCATCHABLE_STORY_FIGHT_GROUPS, _camp_height, _camp_heights, _region_id, log_plan, select_next_farm_spot)
from tasks.kibo.hunt import HUNT_PLANES, LANDINGS_PER_SPOT, fogged_regions, route_metres, usable_landings
from tasks.kibo.keywords import KiboSource, KiboSpecies
from tasks.kibo.progress import LIMIT
from tasks.kibo.special import RARE_SPECIES
from tasks.kibo.target import SPOT_LINK
from tasks.kibo.walk_limit import DETOUR
from tasks.map.keywords import Teleport
from tasks.map.route.target import RouteTarget
from tasks.world.keywords import WorldBoss

# Share of the placements with a kibo when the player comes by (live 12-17..12-21): 2 of 7 camps nobody had touched,
# 21 % of the wild spots; the random events of enemy_random were not counted, taken as the rarest
OCCUPANCY = {'enemy_fixed': 0.3, 'wild': 0.2}
OCCUPANCY_OTHER = 0.1
# Seconds of a look round
LOOK_SECONDS = 10.
# Seconds of the sweep for a kibo without a plate (PLATELESS_SPECIES), an empty stop takes them too
SWEEP_SECONDS = 45.
# A catch two to five of a species against its first one, when no first one is left to go for
MORE_WORTH = 0.2
# Kibo with the goal reached met in a row at a stop whose plates could not be read
FULL_IN_ROW = 2
# Routes planned at most for one choice of the next stop
ROUTES_PLANNED = 6
# Kibo caught at one stop
STOP_CATCHES = 6
# Seconds before a stop is looked at again: found empty, and a kibo that got away from the throws
EMPTY_RETRY = 2700
MISSED_RETRY = 300
# Visits in a row without a catch of the kibo there: the second one waits as long as an empty stop, after the last one
# the stop is left for the day. Each visit costs up to five cards
MISSED_VISITS = 3


@dataclass
class CollectStop(FarmSpot):
    """A stop of the collection; `species` is the one looked for first, `wants` all that may stand here"""
    # KiboSpecies id -> expected kibo of it here at a full camp (a placement shared by two species counts half)
    wants: dict = field(default_factory=dict)
    occupancy: float = 0.3
    # The landings nearest to it, the first one is `teleport`
    landings: tuple = ()

    @property
    def way_key(self):
        return f'{self.key}@{"/".join(str(t.id) for t in self.landings)}'

    def way_plan(self):
        """
        Returns:
            float: Metres of the route from a landing, -1 if there is none
        """
        for landing in self.landings:
            metres = route_metres(self.plane, tuple(landing.landing[:2]), self.position)
            if math.isfinite(metres):
                return round(metres, 1)
        return -1.


def _placements(species, planes):
    """
    Returns:
        dict: (plane, x, z) -> (kind, set of all species standing there), of the placements of the wanted species
    """
    bosses = [(b.plane_id, tuple(b.position[:2])) for b in WorldBoss.all()]
    out = {}
    for src in KiboSource.instances.values():
        rows = [(w[0], w[1], w[2], 'wild') for w in src.wild]
        for f in src.fights:
            if (len(f) >= 4 and f[3] == 'boss') or (len(f) >= 5 and f[4] in UNCATCHABLE_STORY_FIGHT_GROUPS):
                continue
            if any(p == f[0] and math.dist(f[1:3], pos) <= BOSS_EXCLUSION_METRES for p, pos in bosses):
                continue
            rows.append((f[0], f[1], f[2], f[3] if len(f) >= 4 else 'enemy_fixed'))
        for plane, x, z, kind in rows:
            if plane in planes:
                out.setdefault((plane, x, z), (kind, set()))[1].add(src.id)
    return {k: v for k, v in out.items() if v[1] & species}


def collect_stops(species, locked=(), planes=HUNT_PLANES, teleports=None):
    """
    Args:
        species (iterable[int]): KiboSpecies ids with catches left to do
        locked (iterable[Teleport | int]): Teleports found locked
        planes (tuple[int]):
        teleports (iterable[Teleport]): All of the keywords if None

    Returns:
        list[CollectStop]: Where they stand, out of the fog, on a map with a usable landing
    """
    # 珍迹 has rules of its own (SpecialKibo.Rare), its few spots are no stop for a plain throw
    species = {s for s in species if s in KiboSpecies.instances and KiboSpecies.instances[s].catchable}
    species -= RARE_SPECIES
    teleports = list(Teleport.instances.values()) if teleports is None else list(teleports)
    landings = usable_landings(teleports, locked, planes)
    fog = fogged_regions(teleports, locked)
    heights = _camp_heights([p for p in planes if p in landings])
    groups = []
    for (plane, x, z), (kind, there) in sorted(_placements(species, landings).items()):
        for g in groups:
            if g['plane'] == plane and g['kind'] == kind and math.dist(g['points'][0], (x, z)) <= SPOT_LINK:
                break
        else:
            g = {'plane': plane, 'kind': kind, 'points': [], 'wants': {}}
            groups.append(g)
        g['points'].append((x, z))
        for s in there:
            g['wants'][s] = g['wants'].get(s, 0.) + 1. / len(there)
    out = []
    for g in groups:
        points = g['points']
        middle = (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))
        # A placement, not the middle between two: it can be stood on
        pos = min(points, key=lambda p: math.dist(p, middle))
        pos = (round(pos[0], 1), round(pos[1], 1))
        region = _region_id(g['plane'], *pos)
        if region in fog:
            continue
        near = sorted(landings[g['plane']], key=lambda t: math.dist(t.landing[:2], pos))[:LANDINGS_PER_SPOT]
        first = max(g['wants'], key=lambda s: (s in species, g['wants'][s]))
        kind = 'wild' if g['kind'] == 'wild' else 'fight'
        out.append(CollectStop(
            key=f'{kind}:{g["plane"]}:{pos[0]:.0f},{pos[1]:.0f}',
            kind=kind,
            species=KiboSpecies.instances[first],
            plane=g['plane'],
            position=pos,
            reborn_seconds=FIGHT_REBORN_SECONDS,
            target=RouteTarget(position=pos, kind='kibo' if kind == 'wild' else 'fight', object_id=0, spawner=0,
                               plane=g['plane'], region=region, item_id=len(points), ref=first,
                               height=_camp_height(heights, g['plane'], pos)),
            teleport=near[0],
            metres=round(math.dist(near[0].landing[:2], pos) * DETOUR, 1),
            detail='/'.join(KiboSpecies.instances[s].cn for s in sorted(g['wants'])) + f' ({len(points)})',
            wants=g['wants'],
            occupancy=OCCUPANCY.get(g['kind'], OCCUPANCY_OTHER),
            landings=tuple(near),
        ))
    return out


def collect_value(stop, first, more, occupancy, travel=0.):
    """
    Args:
        stop (CollectStop):
        first (set[int]): Species never caught
        more (set[int]): Species caught, below the goal; only looked at when no stop serves `first`
        occupancy (float): Chance that a placement of the stop has its kibo
        travel (float): Seconds to the stop

    Returns:
        float: Wanted species met per second. The seconds of a catch are not counted, they are what the way is for
    """
    def met(species):
        return sum(1 - (1 - occupancy) ** stop.wants[s] for s in stop.wants if s in species)
    found = met(first) + MORE_WORTH * met(more)
    if (first | more) & PLATELESS_SPECIES & set(stop.wants):
        travel += SWEEP_SECONDS
    return found / (travel + LOOK_SECONDS)


def collect_blockers(species, stops):
    """
    Why a wanted species has no stop, for the report.

    Returns:
        dict[int, str]: KiboSpecies id -> 'uncatchable' (not caught in the wild) | 'rare' (珍迹, see SpecialKibo.Rare) |
            'boss' (a world boss only) |
            'locked' (its map or region is not open yet) | 'evolution' (nowhere in the world)
    """
    served = {s for stop in stops for s in stop.wants}
    out = {}
    for ident in sorted(set(species) - served):
        src = KiboSource.instances.get(ident)
        kibo = KiboSpecies.instances.get(ident)
        if kibo is None or not kibo.catchable:
            out[ident] = 'uncatchable'
        elif ident in RARE_SPECIES:
            out[ident] = 'rare'
        elif any(is_boss_catchable(b) and b.pet == ident for b in WorldBoss.all()):
            out[ident] = 'boss'
        elif src is not None and any(p[0] in HUNT_PLANES for p in tuple(src.wild) + tuple(src.fights)):
            out[ident] = 'locked'
        else:
            out[ident] = 'evolution'
    return out


class KiboCollectMixin:
    """
    The visit loop of the collection, on top of KiboFarmMixin (walk, look, approach, catch).
    """
    # Timer or time.time() after which no new stop is started, None for no limit
    kibo_collect_deadline = None

    def kibo_collect_state(self):
        if getattr(self.config, 'is_template_config', False):
            return FarmState()
        return FarmState(ConfigFile(self.config, 'kibo_collect'))

    def collect_locked(self):
        """
        Returns:
            set[int]: Teleport ids found locked
        """
        from tasks.map.world.teleports import TeleportRecord
        locked = {getattr(t, 'id', t) for t in getattr(self, 'teleport_locked', ())}
        if not getattr(self.config, 'is_template_config', False):
            locked |= {t.id for t in TeleportRecord.for_config(self.config.config_name).teleports()}
        return locked

    def kibo_collect_wanted(self, species, goal):
        """
        Returns:
            tuple[set[int], set[int]]: Species never caught, species caught fewer than `goal` times
        """
        record = self.kibo_catch_record()
        counts = {s: record.count(s) or 0 for s in species}
        return {s for s, n in counts.items() if n == 0}, {s for s, n in counts.items() if 0 < n < goal}

    def collect_species(self, stop, goal):
        """
        Returns:
            KiboSpecies: The species to look for at the stop: below its goal, never caught before others, one without
                a plate before others (only a sweep finds it)
        """
        first, more = self.kibo_collect_wanted(stop.wants, goal)
        ident = max(stop.wants, key=lambda s: (s in first, s in more, s in PLATELESS_SPECIES, stop.wants[s]))
        return KiboSpecies.instances[ident]

    def collect_visit(self, stop, card, reserve, goal, max_throws=5):
        """
        Catch the wanted kibo at a stop, one after the other.

        Returns:
            str: 'caught' | 'none' | 'missed', or a result that ends the run: 'no_card' | 'card_unreadable' | 'box_full'

        Pages:
            in: page_main, at the stop
            out: page_main
        """
        caught = 0
        full = 0
        result = 'none'
        for _ in range(STOP_CATCHES * 2):
            before = time.time()
            self.knocked_out = 0
            stop.species = self.collect_species(stop, goal)
            result = self.farm_wild_spot(stop, card=card, reserve=reserve, max_throws=max_throws, goal=goal)
            logger.info(f'[KiboCollect] {stop.detail}: {result} {self.caught_kibo if result == "caught" else ""} '
                        f'{time.time() - before:.0f}s')
            if result == 'caught':
                caught += 1
                full = 0
                self.kibo_caught_add(stop.target)
                if caught >= STOP_CATCHES:
                    break
                continue
            if result == 'full':
                full += 1
                if full >= FULL_IN_ROW:
                    break
                continue
            break
        if result in ('no_card', 'card_unreadable', 'box_full'):
            return result
        if caught:
            return 'caught'
        # Knocked out before a card flew: a kibo is there, MISSED_VISITS counts it
        return 'none' if result in ('none', 'full') and not self.knocked_out else 'missed'

    def collect_ready(self, stops, planes, state, first, more, done=()):
        """
        Returns:
            list[CollectStop]: Ready ones of the first map that has any, those with a species never caught if any does
        """
        now, unreachable = time.time(), state.unreachable
        wanted = first | more
        ready = [s for s in stops if wanted & set(s.wants) and state.ready.get(s.key, 0.) <= now
                 and s.key not in unreachable and s.key not in done
                 and state.missed.get(s.key, 0) < MISSED_VISITS]
        ready = [s for s in ready if first & set(s.wants)] or ready
        plane = min((planes.index(s.plane) for s in ready), default=0)
        return [s for s in ready if s.plane == planes[plane]]

    @staticmethod
    def collect_chance(stop, state):
        """
        Returns:
            float: Chance that a placement of the stop has its kibo, OCCUPANCY and the visits so far
        """
        visits, found = state.learned.get(stop.key, (0, 0))
        return (found + stop.occupancy * 3) / (visits + 3)

    def collect_worth(self, state, first, more):
        """
        Returns:
            callable: (stop, travel seconds) -> wanted species met per second
        """
        def value(stop, travel):
            serves = bool(first & set(stop.wants))
            return collect_value(stop, first if serves else set(), set() if serves else more,
                                 self.collect_chance(stop, state), travel)
        return value

    def collect_pick(self, stops, planes, state, first, more, plane, here, done=()):
        """
        Returns:
            CollectStop | None: The next stop, None if no one is ready
        """
        ready = self.collect_ready(stops, planes, state, first, more, done)
        value = self.collect_worth(state, first, more)
        for _ in range(ROUTES_PLANNED):
            stop = select_next_farm_spot(ready, {}, 0., current_plane=plane, current_pos=here, value=value,
                                         pace=self.kibo_pace())[0]
            if stop is None or math.isinf(stop.way(plane, here, self.kibo_pace())[0]):
                # Those without a way come last
                return None
            if not stop.landings or stop.way_key in state.ways:
                return stop
            # The length of the walk was a guess from the straight line. A plan takes a second, one for each of the
            # hundreds of stops is too much: only what comes out first, until it stays first
            state.ways[stop.way_key] = stop.way_plan()
            self.collect_way(stop, state)
        return stop

    @staticmethod
    def collect_way(stop, state):
        metres = state.ways.get(stop.way_key)
        if metres is not None:
            stop.metres = math.inf if metres < 0 else metres

    def collect_plan(self, stops, planes, state, first, more):
        for stop in stops:
            self.collect_way(stop, state)
        log_plan(
            lambda done, plane, here: self.collect_pick(stops, planes, state, first, more, plane, here, done),
            self.collect_worth(state, first, more), lambda stop: self.collect_chance(stop, state),
            self.minimap.plane, self.minimap.position, self.kibo_pace())
        state.save()

    def kibo_collect(self, species, goal=LIMIT, card='cheapest', reserve=5, limit=None, planes=HUNT_PLANES):
        """
        Collect star-link catches of `species` until all have `goal`, nothing is ready, or the time is up.

        Args:
            species (iterable[int]): KiboSpecies ids
            goal (int): Catches wanted of each, 1 to LIMIT
            limit (int): Stops with a catch in this run, None for no limit
            planes (tuple[int]): Maps, one after the other: the next one once no stop of a map is ready

        Returns:
            int: Species caught for the first time in this run

        Pages:
            in: Any
            out: page_main
        """
        species = set(species)
        first, more = self.kibo_collect_wanted(species, goal)
        stops = collect_stops(first | more, locked=self.collect_locked(), planes=planes)
        start = len(first)
        logger.hr(f'Kibo collect: {len(species) - start} / {len(species)} caught once, {len(more)} below {goal}, '
                  f'{len(stops)} stops', level=2)
        self.kibo_no_card = self.kibo_card_unreadable = self.kibo_box_full = False
        # On the way too, only what is proven ordinary is fought
        self.farm_cards_only = True
        self._farm_card_min_by_plane = {}
        state = self.kibo_collect_state()
        caught = 0
        unreached = 0
        if first or more:
            self.collect_plan(stops, planes, state, first, more)
        while first or more:
            if time_up(self.kibo_collect_deadline):
                logger.info('Kibo collect: time is up')
                break
            stop = self.collect_pick(stops, planes, state, first, more, self.minimap.plane, self.minimap.position)
            if stop is None:
                logger.info('Kibo collect: no stop ready')
                break
            logger.hr(f'Kibo stop {stop.detail} {stop.position}', level=2)
            if not self.farm_goto_spot(stop):
                state.ready[stop.key] = time.time() + EMPTY_RETRY
                if self.walk_given_up:
                    state.walk_given_up(stop)
                state.save()
                unreached += 1
                if unreached >= self.FAILURES_IN_ROW:
                    logger.warning('Too many stops not reached in a row')
                    break
                continue
            unreached = 0
            result = self.collect_visit(stop, card=card, reserve=reserve, goal=goal)
            near_only = self.farm_near_only and result == 'none'
            if not near_only:
                state.learn(stop, result != 'none', refill=REFILL_SECONDS)
            missed = state.missed[stop.key] = state.missed.get(stop.key, 0) + 1 if result == 'missed' else 0
            state.ready[stop.key] = time.time() + (
                REFILL_SECONDS if result == 'caught' else MISSED_RETRY if missed == 1 else EMPTY_RETRY)
            if near_only:
                state.walk_given_up(stop)
            if missed >= MISSED_VISITS:
                logger.info(f'[KiboCollect] {missed} visits without a catch, no more today')
            state.save()
            before = first
            first, more = self.kibo_collect_wanted(species, goal)
            for s in sorted(before - first):
                logger.info(f'[KiboCollect] first catch of {KiboSpecies.instances[s].cn}, '
                            f'{len(species) - len(first)} / {len(species)}')
            if result in ('no_card', 'card_unreadable', 'box_full'):
                self.kibo_no_card = result == 'no_card'
                self.kibo_card_unreadable = result == 'card_unreadable'
                self.kibo_box_full = result == 'box_full'
                break
            caught += int(result == 'caught')
            if limit is not None and caught >= limit:
                break
        if self.kibo_follower_was_out:
            self.ui_goto_main()
            self.follower_set(True)
        logger.attr('KiboCollect', f'{len(species) - len(first)} / {len(species)} caught once, '
                                   f'{len(more)} below {goal}')
        return start - len(first)

    def collect_plate_wanted(self, plate, goal):
        """
        Returns:
            bool: False if the plate names a species that has its goal; an unreadable name may be a wanted one
        """
        from tasks.kibo.shiny import is_shiny_name, plate_name
        name = plate_name(self.device.image, plate)
        if is_shiny_name(name):
            return True
        kibo = KiboSpecies.find_ocr(name) if name else None
        if kibo is None:
            return True
        return (self.kibo_catch_record().count(kibo) or 0) < goal
