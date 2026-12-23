"""
Gathering in the open world (采集): the nodes of the chosen items on the chosen maps, along routes from the
teleport landings, once a day after the 04:00 respawn.

The nodes come from the game data (tasks/gather/keywords GatherItem, assets/map/<plane>/objects.json), the
route from tasks/map/route, the walk and the teleports from tasks/map/world. At a node the HUD shows the
interaction 采集; using it takes the node (hand-picked plants at once, ore, stone and wood after a few swings).

Two more kinds of targets:
- 野外的奇波蛋 (OPTION_EGG): the wild eggs of the game data, plus the eggs the server places on the big map
  (bigmap_egg_markers()), first and within their own time limit; the nests are filled anew every three days.
- 订单所需 (OPTION_NEEDS): what the orders of the home board are short of (tasks/gather/needs.py, written by the
  production planner), item by item until the toasts add up to the amount.
"""
import itertools
import math
from dataclasses import dataclass, field, replace

from alasio.base.scheduler.task_entry import alasio_task
from alasio.ext.cache import cached_property
from alasio.logger import logger

from module.turns import TurnLimit, time_up
from tasks.gather.interact import SPAWNER_ITEMS, GatherInteract, name_match, toast_amount, toast_name
from tasks.gather.keywords import GatherCategory, GatherItem
from tasks.gather.needs import load_needs
from tasks.home.base import home_coin_guide
from tasks.map.keywords import MapMarkerType, MapPlane
from tasks.map.route.extra import reborn_egg_targets, reborn_fill, snap_egg_height
from tasks.map.route.planner import plan_route
from tasks.map.route.roads import OFFROAD
from tasks.map.route.record import RouteRecord
from tasks.map.route.target import RouteTarget, select_targets
from tasks.map.world.world import World

# Maps with nodes, minimap images and walk grids
GATHER_PLANES = (100000, 101000)
GUIDE_PAI_PAI = 4011  # GatherItem for 普通派派
FRIS_PLANE = 101000
# English names of the 采集物 tabs, the client has no English texts
CATEGORY_EN = {1: 'Berries', 2: 'Herbs', 3: 'Flowers', 4: 'Ingredients', 5: 'Building materials'}
# Options of Gather.Targets besides the tabs and items: wild kibo eggs, what the orders need
OPTION_EGG = 'GatherEgg'
OPTION_NEEDS = 'GatherNeeds'
# An egg the server placed and the big map showed is gone once taken (the server places others)
EGG_DYNAMIC_MERGE = 8.
# Minimum bigmap icon similarity for dynamic egg markers: filters featureless-oval false positives (0.72-0.84)
EGG_MARKER_SIMILARITY = 0.88
# Metres from an egg that count as arrived, its row shows within 1 m
EGG_THRESHOLD = 0.8
# Metres from it to stand at for another look: the row of an egg shows within 1 m and 112 degrees of where she
# faces, the one of a stone or a tree within 2 m and 135 degrees (world_interact 30 and 67)
EGG_CLOSE = 0.3
NODE_CLOSE = 0.9
# MapMarkerType of the eggs on the big map
EGG_MARKER_TYPE = 91


def gather_options():
    """
    Options of Gather.Targets: the five tabs of 采集物, then the items tab by tab

    Returns:
        list[GatherCategory | GatherItem]:
    """
    categories = sorted(GatherCategory.instances.values(), key=lambda c: c.id)
    items = sorted(GatherItem.instances.values(), key=lambda i: (i.category, i.id))
    return categories + items


@dataclass
class GatherSelection:
    items: list = field(default_factory=list)
    categories: list = field(default_factory=list)
    eggs: bool = False
    needs: bool = False

    def __bool__(self):
        return bool(self.items or self.categories or self.eggs or self.needs)


def gather_selection(names):
    """
    Args:
        names (iterable[str]): Options of Gather.Targets, e.g. 'GatherCategory_5', 'GatherItem_5006', 'GatherEgg'

    Returns:
        GatherSelection:
    """
    chosen = GatherSelection()
    for name in names:
        if name.startswith('GatherCategory_'):
            chosen.categories.append(GatherCategory.find(name))
        elif name.startswith('GatherItem_'):
            chosen.items.append(GatherItem.find(name))
        elif name == OPTION_EGG:
            chosen.eggs = True
        elif name == OPTION_NEEDS:
            chosen.needs = True
    return chosen


def gather_groups(names, listed=False):
    """
    Args:
        names (iterable[str]): Options of Gather.Targets
        listed (bool): Gather.Order 'listed'

    Returns:
        list[GatherSelection]: What is gathered one after the other. All in one lets the route choose, the best legs
            first; listed takes one option after the other, as the player has them
    """
    if listed:
        return [gather_selection([name]) for name in names]
    return [gather_selection(names)]


def egg_worth(target, record=None):
    """
    Eggs to expect at a target: only a share of the respawning nests holds one, any other egg is there until it is
    taken. The filled nests are drawn anew, one that had an egg before is no better than the others.
    """
    weight = min(record.weight(target), 1.) if record is not None else 1.
    return reborn_fill().get(target.region, 1.) * weight if target.reborn else weight


def leg_value(leg, record=None, worth=None):
    """
    Targets per minute of a leg, a run with a time limit starts with the best ones. An off-road metre counts
    OFFROAD road metres: the legs along the roads, which the walk gets through, come first; a node taken before
    counts more than an unknown one, one that failed on a day less (RouteRecord.weight). `worth(target, record)`
    counts the targets another way (egg_worth).
    """
    minutes = ((leg.road + OFFROAD * leg.offroad) / 6 + len(leg.targets) * 6 + 10) / 60
    if worth is not None:
        total = sum(worth(t, record) for t in leg.targets)
    elif record is not None:
        total = sum(record.weight(t) for t in leg.targets)
    else:
        total = len(leg.targets)
    return total / max(minutes, 1e-6)


class Gather(World, GatherInteract):
    # 13 % of the visits to a node find nothing (72 of 572 in the logs to 12-22)
    EMPTY_IN_ROW = 8

    @cached_property
    def gather_amounts(self) -> dict:
        """Amounts gathered this run, from the toasts: GatherItem -> amount."""
        return {}

    @cached_property
    def gather_unreachable(self) -> set:
        """Maps the world map does not have yet, found during this run."""
        return set()

    def gather_stop(self, stop):
        """
        At a node: use its 采集 interaction, count what the toast says.

        Returns:
            str: 'done', 'failed' if nothing to gather showed up, 'skip'
        """
        # 'skip' for an empty nest (20/51 or 30/47 are filled per 3-day cycle) or a node somebody took: no failure in
        # a row and no unreachable target, it rests until it can be back (RouteRecord.skipped)
        result = self.gather_interact(stop)
        if result == 'done' and stop.target is not None and self.gather_toast_text:
            text = self.gather_toast_text
            for item in SPAWNER_ITEMS.get(stop.target.spawner, []):
                if name_match(toast_name(text), [item.cn, item.jp]):
                    self.gather_amounts[item] = self.gather_amounts.get(item, 0) + toast_amount(text)
        return result

    def gather_look_again(self, stop, look):
        target = stop.target
        return self.world_face_spot(
            stop.position, close=EGG_CLOSE if target is not None and target.kind == 'kibo_egg' else NODE_CLOSE,
            step_off=look > 1, height=target.height if target is not None else 0.)

    def route_threshold(self, stop):
        # The row of a wild egg shows within 1 m (world_interact 30)
        if stop.target is not None and stop.target.kind == 'kibo_egg':
            return EGG_THRESHOLD
        return super().route_threshold(stop)

    def bigmap_egg_markers(self, plane):
        """
        Eggs the server placed, from the markers of the big map (type 91 奇波蛋: MapMarker 9601 / 9602 / 9912).

        Returns:
            list[tuple[float, float]]: (x, z)
        """
        kind = MapMarkerType.find(EGG_MARKER_TYPE)
        markers = self.bigmap_scan(MapPlane.find(plane), kinds=[kind])
        eggs = [
            m.position for m in markers
            if m.kind is kind and not m.static and m.position is not None and m.similarity >= EGG_MARKER_SIMILARITY
        ]
        logger.attr('GatherEggMarkers', len(eggs))
        return eggs

    def gather_egg_targets(self, plane, include_reborn=True, scan_bigmap=True):
        """
        Wild Kibo Eggs on `plane`, combining authoritative sources:
        1. Static permanent `kibo_egg` placements from `objects.json` (11 across both open-world planes)
        2. Optional live server-placed egg markers detected on the big map (`bigmap_egg_markers(plane)`), snapped to
           known 3D nest heights via `snap_egg_height()`
        3. All 98 respawning `world_reborn_pos` Group 1501 / 1502 egg nests (`reborn_egg_targets(plane)`,
           51 in 新芽山谷 + 47 in 弗利斯城邦, filled anew every three days) when `include_reborn=True`

        Returns:
            list[RouteTarget]: Deduplicated wild Kibo Egg targets with 3D heights
        """
        targets = list(select_targets(plane, categories=['kibo_egg']))
        known = [t.position for t in targets]
        if scan_bigmap:
            for position in self.bigmap_egg_markers(plane):
                if all(math.dist(position, p) > EGG_DYNAMIC_MERGE for p in known):
                    targets.append(RouteTarget(
                        position=tuple(position),
                        kind='kibo_egg',
                        object_id=0,
                        spawner=0,
                        plane=plane,
                        height=snap_egg_height(plane, position),
                    ))
                    known.append(tuple(position))
        if include_reborn:
            for egg in reborn_egg_targets(plane):
                if all(math.dist(egg.position, p) > EGG_DYNAMIC_MERGE for p in known):
                    targets.append(egg)
                    known.append(egg.position)
        return targets

    def gather_plan(self, plane, targets, record, label='', worth=None):
        """
        Plan the targets of one map that the record has not, the best legs first (leg_value).
        Uses 3D aerial route planning for eggs and confirmed stamina-free flyers when flight is allowed on `plane`,
        falling back to the walk grid otherwise.

        Returns:
            RoutePlan | None: None if there is nothing to do
        """
        available = record.filter(targets)
        logger.attr('GatherTargets', f'{label} {MapPlane.find(plane).cn}: {record.summary(targets)}')
        if not available or plane in self.gather_unreachable:
            return None
        if not self.bigmap_plane_set(plane):
            logger.warning(f'Gather: {MapPlane.find(plane).cn} is not reachable yet')
            self.gather_unreachable.add(plane)
            return None
        gates = self.nav_gates_closed(plane)
        if gates:
            available = [t for t in available if not any(g.covers(*t.position) for g in gates)]
            if not available:
                return None
        use_flight = self.nav_fly_plane_allowed(plane=plane) and (
            self.nav_fly_has_stamina is False or (label == 'eggs' and self.nav_fly_has_stamina is not True)
        )
        if use_flight:
            plan = plan_route(available, self.world_teleports(plane), walk=False, roads=False, plane=plane)
        else:
            # The walk grid with the obstacles stuck walks found: plans keep clear of the known traps
            plan = plan_route(available, self.world_teleports(plane), walk=self.nav_walk(plane), plane=plane)
        plan.legs.sort(key=lambda leg: leg_value(leg, record, worth), reverse=True)
        return plan

    def gather_targets(self, plane, targets, record, deadline, enough=None, label=''):
        """
        Plan and run the targets of one map that the record has not.

        Returns:
            RouteRun | None: None if there was nothing to do
        """
        if time_up(deadline):
            return None
        plan = self.gather_plan(plane, targets, record, label=label)
        if plan is None:
            return None
        return self.route_run(plan, self.gather_stop, record=record, deadline=deadline, enough=enough)

    def gather_eggs(self, planes, record, deadline, guide=False):
        """
        The wild eggs of the chosen maps in one order, the legs with the most eggs to expect per minute first
        whatever map they are on: map by map, the first one used up the whole time.

        Args:
            guide (bool): 家园币攻略模式 goes map by map in the order of Gather.Planes, as its guide has it

        Returns:
            int: Eggs taken
        """
        if time_up(deadline):
            return 0
        if guide:
            eggs = 0
            for plane in planes:
                # Known planes already have all 98 3D reborn nests; skip multi-minute bigmap scan there
                targets = self.gather_egg_targets(plane, scan_bigmap=not reborn_egg_targets(plane))
                run = self.gather_targets(plane, targets, record, deadline, label='eggs')
                eggs += run.done if run is not None else 0
            return eggs
        legs = []
        for plane in planes:
            # Known planes already have all 98 3D reborn nests; skip multi-minute bigmap scan there
            targets = self.gather_egg_targets(plane, scan_bigmap=not reborn_egg_targets(plane))
            plan = self.gather_plan(plane, targets, record, label='eggs', worth=egg_worth)
            if plan is not None:
                legs += [(plan, leg) for leg in plan.legs]
        legs.sort(key=lambda pair: leg_value(pair[1], record, egg_worth), reverse=True)
        logger.attr('GatherEggLegs', [f'{MapPlane.find(plan.plane).cn} {leg.teleport.cn} x{len(leg.targets)}'
                                      for plan, leg in legs[:5]])
        eggs = 0
        over = set()
        for _, group in itertools.groupby(legs, key=lambda pair: pair[0].plane):
            group = list(group)
            plan = group[0][0]
            if plan.plane in over:
                continue
            run = self.route_run(replace(plan, legs=[leg for _, leg in group]), self.gather_stop, record=record,
                                 deadline=deadline)
            eggs += run.done
            if run.aborted == 'time':
                break
            if run.aborted:
                # No activated teleport, or failures in a row: that map is over, the other one is not
                over.add(plan.plane)
        return eggs

    def gather_needs(self, needs, planes, record, deadline):
        """
        What the orders are short of, item by item until the toasts add up to the amount.
        """
        for item, amount in needs.items():
            def enough(item=item, amount=amount):
                return self.gather_amounts.get(item, 0) >= amount

            logger.info(f'Gather for the orders: {item.cn} x{amount}')
            for plane in planes:
                if enough() or time_up(deadline):
                    break
                self.gather_targets(plane, select_targets(plane, items=[item]), record, deadline, enough=enough,
                                    label=item.cn)

    @alasio_task('Gather')
    def run(self):
        names = list(self.config.Gather.Targets)
        chosen = gather_selection(names)
        needs = load_needs(self.config.config_name) if chosen.needs else {}
        if not chosen:
            logger.warning('Gather: nothing chosen')
            self.config.task_delay(server_update=True)
            return
        self.gather_amounts = {}
        self.gather_unreachable = set()
        record = RouteRecord.for_config(self.config.config_name)
        teleports = self.world_teleports_load()
        deadline = TurnLimit(self.config, self.config.Gather.TimeLimit * 60).start()
        planes = [MapPlane.find(name).id for name in self.config.Gather.Planes]
        planes = [plane for plane in planes if plane in GATHER_PLANES]
        guide = home_coin_guide(self.config)
        pai_pai = GatherItem.find_or_none(GUIDE_PAI_PAI)
        if guide and FRIS_PLANE in planes and pai_pai in chosen.items:
            self.gather_targets(FRIS_PLANE, select_targets(FRIS_PLANE, items=[pai_pai]), record, deadline,
                                label=pai_pai.cn)
            names = [name for name in names if name != f'GatherItem_{GUIDE_PAI_PAI}']
        eggs = 0
        for group in gather_groups(names, listed=self.config.Gather.Order == 'listed'):
            if group.eggs:
                # The eggs have their own budget, after the guide's priority gathering and within the task limit
                egg_deadline = deadline.part(self.config.Gather.EggTimeLimit * 60)
                eggs += self.gather_eggs(planes, record, egg_deadline, guide=guide)
            if group.needs and needs:
                logger.attr('GatherNeeds', {item.cn: amount for item, amount in needs.items()})
                self.gather_needs(needs, planes, record, deadline)
            if group.items or group.categories:
                for plane in planes:
                    targets = select_targets(plane, items=group.items, item_categories=group.categories)
                    run = self.gather_targets(plane, targets, record, deadline)
                    if run is not None and run.aborted == 'time':
                        break
        self.world_teleports_save(teleports)
        if self.gather_amounts:
            logger.attr('GatherAmounts', {item.cn: amount for item, amount in self.gather_amounts.items()})
        self.ui_goto_main()
        if eggs:
            # New eggs for the hatchery (HomeHatch)
            logger.attr('GatherEggs', eggs)
            self.config.task_call('Home')
        self.config.task_delay(server_update=True)
