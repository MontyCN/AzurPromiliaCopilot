"""
Field chests (野外宝箱) for the weekly quest 开启10个野外随机宝箱: every chest opened in the open world counts
(condition 12072 BigWorldOpenBox, measured: a one-time iron chest took it from 0/10 to 1/10).

The chests come from the game data, the one-time chests of assets/map/<plane>/objects.json: they do not come
back once opened, the route record keeps the ones taken. The server picks a subset of world_reborn_pos
locations at reset. Daily-only runs check those locations without following unrelated chest indicators.

At a chest the interaction list right of the character shows the row 宝箱: a tap opens it, the items it held show
as a card and toasts on the left. A chest already opened is just not there: no row, no indicator; the record takes
it as done, it does not count for this run.

Only chests a short walk from an activated landing are planned (CHEST_WALK), a leg whose teleport turns out locked
is skipped: measured live, the walks of 150-200 m across country to the chests of a locked area got stuck on cliffs
and an air wall for half an hour without one chest.
"""
import math
import time
from functools import lru_cache

from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import Timer
from alasio.ext.cache import cached_property
from alasio.logger import logger

from assets.base.popup.asset import GET_REWARD, POPUP_CONFIRM
from module.turns import TurnLimit, turn_delay
from tasks.chest.indicator import chest_indicators, indicator_position
from tasks.combat.field import FieldCombat, FieldWorldGuard
from tasks.daily.activity import ActivityUI
from tasks.explore.minigames.data import GUARDED_CHEST_CHALLENGE_TYPES
from tasks.map.control.waypoint import GotoController, Waypoint
from tasks.map.interact import WorldInteract
from tasks.map.keywords import (
    MapPlane,
    WorldInteraction_2,
    WorldInteraction_23,
    WorldInteraction_24,
    WorldInteraction_25,
    WorldInteraction_29,
    WorldInteraction_39,
    WorldInteraction_120,
    WorldInteraction_123,
    WorldInteraction_8001,
)
from tasks.map.route.extra import (boss_chest_targets, boss_targets, chest_fill, chest_group, reborn_chest_targets,
                                   story_object_ids)
from tasks.map.route.objects import load_objects
from tasks.map.route.planner import RoutePlan, RouteStop, _Reach, plan_route, route_points, usable_teleports
from tasks.map.route.record import RouteRecord, next_daily_reset
from tasks.map.route.roads import OFFROAD, load_roads
from tasks.map.route.target import select_targets
from tasks.map.route.walk import load_walk
from tasks.map.world.world import DONE, FAILED, SKIP, RouteRun, World

# Chain-locked tower/ruin chests (`spawnerId=50034`, `switchTarget#graph_...:On:Lock`) and their 3 nearby
# chain-anchor mechanisms (`spawnerId in (8004014, 8004015, 8004016)`, `aoiRange=75m`, `WorldInteraction_8001` `开启`)
CHAIN_LOCKED_CHEST_SPAWNER = 50034
CHAIN_ANCHOR_SPAWNERS = (8004014, 8004015, 8004016)
CHAIN_ANCHOR_RADIUS = 75.0
CHAIN_ANCHOR_INTERACTIONS = [WorldInteraction_8001, WorldInteraction_2, WorldInteraction_39]
ENERGY_DOOR_INTERACTIONS = [
    WorldInteraction_8001,
    WorldInteraction_123,
    WorldInteraction_120,
    WorldInteraction_2,
    WorldInteraction_39,
]

# `spawnerId=8004011` (`注视能量门`, `netSyncVirtualState#1`) sealed chambers on `新芽山谷 (100000)`:
# Each chamber's barriers dissolve permanently once its ordered chain-pillars (`8004014..8004016`)
# and console (`8004012` / `8004013`) are tapped (`WorldInteraction_8001` `'开启'`, range `2.0 m`).
ENERGY_DOOR_GRAPHS = {
    100000: (
        {
            'graph_id': 3600761,
            'gated_ids': (300103, 1500129, 9462056, 3600770, 3600771),
            'sealed_chests': ((-64.53, 375.39), (-71.94, 375.32)),
            'door_centers': ((-67.84, 398.86), (-88.31, 389.19), (-46.27, 373.38)),
            'entry_corridor': ((-68.2, 403.0, 139.0), (-68.2, 394.5, 139.1)),
            'switches': (
                (3600762, 8004014, -78.33, 432.13, 137.45, 100005),
                (3600763, 8004015, -53.51, 421.91, 157.38, 100005),
                (3600764, 8004016, -88.15, 398.94, 165.36, 100005),
                (3600761, 8004013, -63.28, 406.41, 140.00, 100005),
            ),
        },
        {
            'graph_id': 3600024,
            'gated_ids': (1500128, 9462055),
            'sealed_chests': (),
            'switches': (
                (3600028, 8004014, 190.36, 598.35, 119.41, 100005),
                (3600029, 8004015, 154.25, 555.76, 122.22, 100005),
                (3600034, 8004016, 182.81, 503.97, 110.75, 100005),
                (3600027, 8004013, 212.48, 548.00, 126.17, 100005),
            ),
        },
        {
            'graph_id': 3600021,
            'gated_ids': (1500127, 9462054),
            'sealed_chests': (),
            'switches': (
                (3600023, 8004012, -190.02, -886.42, 229.17, 100004),
            ),
        },
        {
            'graph_id': 3600013,
            'gated_ids': (3600002, 3600015),
            'sealed_chests': ((-164.62, -908.81), (-171.33, -907.71)),
            'switches': (
                (3600014, 8004012, -150.63, -912.56, 218.48, 100004),
            ),
        },
        {
            'graph_id': 3600039,
            'gated_ids': (3600042, 3600047),
            'sealed_chests': ((187.99, 607.79), (183.25, 599.97)),
            'switches': (
                (3600038, 8004012, 173.45, 606.34, 108.26, 100005),
            ),
        },
    ),
}


def energy_door_graph_for_target(plane_id: int, object_id: int):
    """Return the `ENERGY_DOOR_GRAPHS` spec gating `(plane_id, object_id)`, or None."""
    if not plane_id or not object_id:
        return None
    for graph in ENERGY_DOOR_GRAPHS.get(int(plane_id), ()):
        if int(object_id) in graph['gated_ids']:
            return graph
    return None


def is_energy_door_graph_unlocked(plane_id: int, graph: dict, record=None, unlocked_mem=()) -> bool:
    """True when every switch of `graph` is recorded `done` in `record` (or unlocked in memory)."""
    gid = (int(plane_id), int(graph['graph_id']))
    if gid in unlocked_mem:
        return True
    if record is None or not hasattr(record, 'entries'):
        return False
    return all(
        record.entries.get(f'{int(plane_id)}:{int(sw[0])}', {}).get('status') == 'done'
        for sw in graph['switches']
    )

# The weekly quest 开启10个野外随机宝箱
WEEKLY_QUEST = 1007
# Maps with one-time chests, minimap images and walk grids
CHEST_PLANES = (100000, 101000, 200000)
# The interactions 开启宝箱 of the chests (world_interact), the row on the HUD reads 宝箱 (WorldInteract HUD_TEXTS)
CHEST_INTERACTIONS = [WorldInteraction_23, WorldInteraction_24, WorldInteraction_25, WorldInteraction_29]
# Metres a chest may be above or below the landing it is reached from, the walk does not climb cliffs yet
CHEST_HEIGHT_LIMIT = 25.
CHEST_HEIGHT_LIMIT_FULL = 120.
# Chests planned beyond the ones the quest still needs, some are opened already or out of reach
CHEST_SPARE = 4
# Only chests a short walk from an activated landing for the quick 10/week quest (`AllOneTime=False`);
# full-map chest sweep (`AllOneTime=True`) unlocks `CHEST_WALK_FULL` across the 3D Recast NavMesh & roads.
CHEST_WALK = 60.
CHEST_WALK_FULL = 800.
CHEST_FALLBACK_FULL = 600.


def node_heights(plane):
    """
    Returns:
        dict[int, float]: Teleport id to the height of its node object, objects.json star_node / simple_node
    """
    heights = {}
    for target in select_targets(plane, categories=['star_node', 'simple_node']):
        if target.ref:
            heights[target.ref] = target.height
    return heights


def reachable(target, teleports, heights, limit=CHEST_HEIGHT_LIMIT):
    """
    If a chest is about as high as the node of the nearest landing: a chest on a cliff or a tower is left for
    later, the walk does not climb yet

    Args:
        target (RouteTarget):
        teleports (list[Teleport]): Usable teleports of the plane
        heights (dict[int, float]): node_heights()
    """
    if not teleports:
        return True
    nearest = min(teleports, key=lambda t: math.hypot(t.landing[0] - target.position[0],
                                                      t.landing[1] - target.position[1]))
    height = heights.get(nearest.id)
    if height is None:
        return True
    return abs(target.height - height) <= limit


def chest_walk(target, teleports, walk, roads, limit=CHEST_WALK):
    """
    Args:
        target (RouteTarget):
        teleports (list[Teleport]): Usable teleports of the plane
        walk (WalkGrid | None):
        roads (RoadNetwork | None):
        limit (float): Maximum off-road equivalent metres from a landing

    Returns:
        float: The way from the nearest landing in road metres, an off-road metre counts OFFROAD, inf if none is
            within reach
    """
    best = math.inf
    max_cost = OFFROAD * limit
    for teleport in teleports:
        if math.dist(teleport.landing, target.position) > max_cost:
            continue
        route = route_points(walk, roads, teleport.landing, target.position)
        best = min(best, route.road + OFFROAD * route.offroad)
    return best


# What a leg costs, measured in the lap of 12-22 12:52: the teleport to its landing, metres per second on the way with
# take-offs and detours, and landing, last metres and looking for the row at a stop
LEG_SECONDS = 18.
LEG_SPEED = 5.
STOP_SECONDS = 25.


def _leg_density(leg):
    """
    Chests to expect per second (a daily spot is empty on most days), penalizing extreme vertical-climb spire legs
    (>60 m climb) so plains run first. A group of daily spots is done with its last chest, so the cheap ones go first.
    """
    seconds = LEG_SECONDS + leg.length / LEG_SPEED + STOP_SECONDS * len(leg.targets)
    base = sum(chest_fill(target) for target in leg.targets) / seconds
    start_h = getattr(getattr(leg, 'teleport', None), 'landing_height', 0.) or 0.
    max_climb = 0.
    prev_h = float(start_h)
    for target in leg.targets:
        th = float(getattr(target, 'height', 0.) or 0.)
        if prev_h and th:
            max_climb = max(max_climb, th - prev_h)
        if th:
            prev_h = th
    return base * 0.15 if max_climb > 60.0 else base


def cut_plan(plan, count):
    """
    The legs of a plan that hold the first `count` chests, the legs with the most chests per metre first
    (with extreme vertical-climb spire legs deprioritized so flat/hilltop legs harvest cleanly first).

    Returns:
        RoutePlan:
    """
    legs = sorted(plan.legs, key=lambda leg: -_leg_density(leg))
    kept, total = [], 0
    for leg in legs:
        if total >= count:
            break
        kept.append(leg)
        total += len(leg.targets)
    return RoutePlan(plane=plan.plane, legs=kept, unreachable=plan.unreachable)


class ChestOpen(WorldInteract, World):
    # Chests opened by this run, the ones found opened before do not count
    chest_count = 0
    # Random field chests met on the way: a chest indicator of the world HUD this close is opened before the walk
    # goes on (world_hud_interrupts, checked by the walk on the world HUD). Off here, the tasks that want it turn it on
    WORLD_CHESTS = False
    CHEST_DETOUR = 30
    # Seconds between two looks for the indicator during a walk, a look takes about 40 ms
    CHEST_LOOK = 2
    # Metres within which a chest counts as the one tried already (matches census CENSUS_MERGE = 20 m
    # so angle-estimate scatter of 10-15 m never re-triggers detours to the same unreachable chest)
    CHEST_TRIED = 20
    # Metres of the indicator that count as at the chest, its row 宝箱 shows within 2 m
    CHEST_AT = 2
    # Seconds to wait for the row 宝箱 at a chest, the list fills in a moment after arriving
    CHEST_ROW_WAIT = 3
    # Daily spots: metres from the spot where its row counts, and from the tap where a row gone may be another one
    DAILY_REACH = 1.9
    DAILY_LEFT = 6.
    # A closed chest shown this near is told apart from its neighbours by its distance, whole metres on the HUD
    CLOSED_CHEST_RANGE = 15
    CLOSED_CHEST_MARGIN = 1.
    # A row still there this long after a tap is tapped again, CHEST_TAPS times at most
    CHEST_RETAP = 2.5
    CHEST_TAPS = 3
    # An indicator this close without a row: the chest is right there but above or below, out of reach
    CHEST_NEAR = 6

    def goto_no_chest_detour(self, *waypoints, **kwargs):
        """
        Execute `self.goto(*waypoints, **kwargs)` with `chest_detour=True` so `is_world_chest`
        never interrupts a direct walk toward a boss chest, puzzle chest, or minigame target.
        """
        prev = self.chest_detour
        self.chest_detour = True
        try:
            if len(waypoints) == 1 and isinstance(waypoints[0], list):
                return self.goto(*waypoints[0], **kwargs)
            return self.goto(*waypoints, **kwargs)
        finally:
            self.chest_detour = prev

    def harvest_nearby_chests(
        self,
        anchor_pos=None,
        max_chests: int = 3,
        radius: float = 25.0,
        look_around: bool = True,
    ) -> int:
        """
        Reliably collect up to `max_chests` spawned reward chests around the player / `anchor_pos`
        (boss `50103` first-kill golden chests, puzzle reward chests, and 1★/2★/3★ minigame chests):
        1. Holds `chest_detour=True` so `is_world_chest` cannot abort approach walks 12–25 m out.
        2. Steps within `1.2 m` (`interactRange=1.5 m`) of `anchor_pos` when given.
        3. Opens any chest at our feet via `interact_until_gone`, then scans `ChestIndicator`s
           within `radius` (including a 180° camera check when `look_around=True` and none seen yet),
           walks to each indicator within `1.2 m`, and opens all of them.
        """
        prev = self.chest_detour
        self.chest_detour = True
        opened = 0
        turned_180 = False
        try:
            if hasattr(self, 'ensure_on_foot'):
                self.ensure_on_foot()
            if anchor_pos is not None and hasattr(self, 'goto'):
                if hasattr(self, 'minimap') and getattr(self.device, 'image', None) is not None:
                    self.minimap.update(self.device.image)
                here = getattr(getattr(self, 'minimap', None), 'position', None)
                if here is not None and math.dist(here, anchor_pos) > 1.25:
                    self.goto(Waypoint(tuple(anchor_pos), threshold=1.15, timeout=16.0))
                    if hasattr(self, 'ensure_on_foot'):
                        self.ensure_on_foot()

            for _ in range(max(int(max_chests), 1)):
                if not self.is_in_main() and hasattr(self, 'close_overlay_to_main'):
                    self.close_overlay_to_main(timeout=8.0, settle=0.8)
                if self.interact_until_gone(
                    CHEST_INTERACTIONS,
                    wait=self.CHEST_ROW_WAIT,
                    taps=self.CHEST_TAPS,
                    retap=self.CHEST_RETAP,
                ):
                    opened += 1
                    self.chest_count += 1
                    logger.info(f'Reward chest opened (#{opened})')
                    if not self.is_in_main() and hasattr(self, 'close_overlay_to_main'):
                        self.close_overlay_to_main(timeout=8.0, settle=0.8)
                    continue

                if hasattr(self.device, 'screenshot'):
                    self.device.screenshot()
                inds = [
                    i for i in chest_indicators(self)
                    if i.side != 'down' and 0 <= (i.distance or 0) <= radius
                ]
                can_turn = hasattr(self, 'joystick') and (
                    hasattr(self.device, 'touch_send') or hasattr(self.device, 'maatouch_send')
                )
                if not inds and opened == 0 and look_around and not turned_180 and can_turn:
                    turned_180 = True
                    self.joystick.camera_turn(180)
                    self.joystick.camera_rest()
                    inds = [
                        i for i in chest_indicators(self)
                        if i.side != 'down' and 0 <= (i.distance or 0) <= radius
                    ]
                if not inds:
                    break

                ind = min(inds, key=lambda item: item.distance or 0)
                if hasattr(self, 'minimap') and getattr(self.device, 'image', None) is not None:
                    self.minimap.update(self.device.image)
                pos = getattr(getattr(self, 'minimap', None), 'position', None)
                cam = getattr(getattr(getattr(self, 'minimap', None), 'result', None), 'camera', None)
                if pos is None or cam is None or not hasattr(self, 'goto'):
                    break
                est = indicator_position(ind, pos, cam + GotoController.CONE_OFFSET)
                if est is None:
                    break
                logger.info(f'Reward chest indicator at {ind.distance:.1f}m -> walking to ({est[0]:.1f}, {est[1]:.1f})')
                cur_h = self.nav_height_here(pos) if hasattr(self, 'nav_height_here') else None
                for _step in range(2):
                    wp_kw = {'threshold': 1.15, 'timeout': 16.0}
                    if cur_h is not None:
                        wp_kw['height'] = cur_h
                    self.goto(Waypoint(est, **wp_kw))
                    if hasattr(self, 'ensure_on_foot'):
                        self.ensure_on_foot()
                    if self.interact_row(CHEST_INTERACTIONS) is not None:
                        break
                    if hasattr(self.device, 'screenshot'):
                        self.device.screenshot()
                    pos2 = getattr(getattr(self, 'minimap', None), 'position', None)
                    cam2 = getattr(getattr(getattr(self, 'minimap', None), 'result', None), 'camera', None)
                    inds2 = [i for i in chest_indicators(self) if 0 <= (i.distance or 0) <= 10.0]
                    if not inds2 or pos2 is None or cam2 is None:
                        break
                    est2 = indicator_position(inds2[0], pos2, cam2 + GotoController.CONE_OFFSET)
                    if est2 is None or math.dist(pos2, est2) <= 1.2:
                        break
                    est = est2

                if self.interact_until_gone(
                    CHEST_INTERACTIONS,
                    wait=self.CHEST_ROW_WAIT,
                    taps=self.CHEST_TAPS,
                    retap=self.CHEST_RETAP,
                ):
                    opened += 1
                    self.chest_count += 1
                    logger.info(f'Reward chest opened via indicator (#{opened})')
                    if not self.is_in_main() and hasattr(self, 'close_overlay_to_main'):
                        self.close_overlay_to_main(timeout=8.0, settle=0.8)
                    continue
                break
        finally:
            self.chest_detour = prev
        return opened

    def chest_open(self, stop):
        """
        Open the chest at a stop.

        Returns:
            str: 'done' if opened or not there any more (opened before), 'failed' if it shows but cannot be opened

        Pages:
            in: page_main, at the chest
            out: page_main
        """
        logger.info(f'Chest at {stop}')
        if self.is_stop_blocked_by_energy_door(stop):
            logger.warning(f'Chest at {stop}: gated energy door is still locked, returning FAILED')
            return FAILED
        if hasattr(self, 'ensure_on_foot'):
            self.ensure_on_foot()
        if self.interact_until_gone(CHEST_INTERACTIONS, wait=self.CHEST_ROW_WAIT, taps=self.CHEST_TAPS,
                                    retap=self.CHEST_RETAP):
            logger.info(f'Chest opened at {stop}')
            self.chest_count += 1
            return DONE
        if self.interact_row(CHEST_INTERACTIONS) is not None:
            logger.warning(f'Chest at {stop}: the row stays')
            return FAILED
        if stop.target is not None and stop.target.spawner == 50103:
            if self.harvest_nearby_chests(anchor_pos=None, max_chests=2, radius=25.0, look_around=True) > 0:
                logger.info(f'Boss first-kill chest opened near {stop}')
                return DONE
        indicators = chest_indicators(self)
        sky_arch_climbable = (
            stop.target is not None
            and hasattr(self, '_climb_to_upper_platform')
            and hasattr(self, '_target_has_lower_ground')
            and hasattr(self, 'nav_fly_allowed')
            and (self._target_has_lower_ground(stop) or self._target_above_ground(stop) > 2.5)
            and self.nav_fly_allowed()
        )
        climbed_sky_arch = False
        if not indicators:
            if sky_arch_climbable:
                climbed_sky_arch = True
                logger.info(
                    f'Chest at {stop}: no indicator at lower layer, verifying upper platform '
                    f'(y={stop.target.height:.1f}m) before marking opened'
                )
                self._climb_to_upper_platform(stop, threshold=1.20)
                if hasattr(self, 'ensure_on_foot'):
                    self.ensure_on_foot()
                if self.interact_until_gone(
                    CHEST_INTERACTIONS,
                    wait=self.CHEST_ROW_WAIT,
                    taps=self.CHEST_TAPS,
                    retap=self.CHEST_RETAP,
                ):
                    logger.info(f'Chest opened at {stop} on upper sky platform')
                    self.chest_count += 1
                    return DONE
                indicators = chest_indicators(self)
            if not indicators:
                logger.info(f'Chest at {stop}: not there, opened before')
                return DONE
        max_up_dist = 220 if getattr(self, 'nav_fly_has_stamina', None) is False else 15
        nearby = [
            i for i in indicators
            if not i.distance or i.distance <= (max_up_dist if i.side == 'up' else 15)
        ]
        if not nearby:
            if sky_arch_climbable and not climbed_sky_arch:
                climbed_sky_arch = True
                logger.info(
                    f'Chest at {stop}: only far indicator ({indicators[0]}) at lower layer, climbing to '
                    f'upper platform (y={stop.target.height:.1f}m)'
                )
                self._climb_to_upper_platform(stop, threshold=1.20)
                if hasattr(self, 'ensure_on_foot'):
                    self.ensure_on_foot()
                if self.interact_until_gone(
                    CHEST_INTERACTIONS,
                    wait=self.CHEST_ROW_WAIT,
                    taps=self.CHEST_TAPS,
                    retap=self.CHEST_RETAP,
                ):
                    logger.info(f'Chest opened at {stop} after sky-arch climb')
                    self.chest_count += 1
                    return DONE
                indicators = chest_indicators(self)
                nearby = [
                    i for i in indicators
                    if not i.distance or i.distance <= (max_up_dist if i.side == 'up' else 15)
                ]
            if not nearby:
                logger.info(f'Chest at {stop}: nearest indicator is far ({indicators[0]}), opened before')
                return DONE
        ind = nearby[0]
        here_now = getattr(getattr(self, 'minimap', None), 'position', None)
        if (
            ind.side == ''
            and ind.point[1] < 550
            and 1.8 < (ind.distance or 0) <= 15.0
            and (here_now is None or math.dist(here_now, stop.position) > 3.2)
        ):
            if self.harvest_nearby_chests(anchor_pos=None, max_chests=1, radius=18.0, look_around=False) > 0:
                logger.info(f'Chest opened at {stop} after walking to offset indicator')
                return DONE
        if (
            ind.side == 'up'
            and 0 < ind.distance <= max_up_dist
            and hasattr(self, 'nav_fly_allowed')
            and self.nav_fly_allowed()
            and hasattr(self, 'fly_takeoff')
        ):
            climb_rate = 3.8 if ind.distance > 15 else 5.5
            climb_cap = 55.0 if ind.distance > 15 else 6.0
            climb_s = min(max((ind.distance + 3.0) / climb_rate, 1.5), climb_cap)
            logger.info(
                f'Chest at {stop}: {ind} overhead, taking off and hover-climbing {climb_s:.1f}s to rooftop'
            )
            if self.fly_takeoff(climb_s=climb_s):
                if ind.distance > 15 and hasattr(self, '_goto_fly'):
                    stop_h = (stop.target.height or None) if stop.target is not None else None
                    self._goto_fly(Waypoint(tuple(stop.position), threshold=0.95, height=stop_h), end=True)
                else:
                    self.fly_land(dismount=True, quick=True, drop_height=1.0)
                if self.interact_until_gone(
                    CHEST_INTERACTIONS,
                    wait=self.CHEST_ROW_WAIT,
                    taps=self.CHEST_TAPS,
                    retap=self.CHEST_RETAP,
                ):
                    logger.info(f'Chest opened at {stop} after vertical climb')
                    self.chest_count += 1
                    return DONE
            # If the chest STILL shows overhead, a balcony/awning roof directly above blocked vertical ascent:
            # step ~8 m outward into clear sky, climb higher, then fly horizontally onto the rooftop.
            after_inds = [i for i in chest_indicators(self) if i.side == 'up' and 0 < i.distance <= max_up_dist]
            if after_inds and hasattr(self, '_goto_fly') and hasattr(self, 'joystick'):
                here = getattr(getattr(self, 'minimap', None), 'position', None)
                cam = getattr(getattr(getattr(self, 'minimap', None), 'result', None), 'camera', None)
                if here is not None and math.dist(here, stop.position) > 0.5:
                    away = math.degrees(math.atan2(here[0] - stop.position[0], here[1] - stop.position[1])) % 360.
                elif cam is not None:
                    away = (float(cam) + 180.) % 360.
                else:
                    away = 180.
                logger.info(
                    f'Chest at {stop}: still overhead ({after_inds[0]}), stepping out bearing {away:.0f}° '
                    f'to clear roof overhang and flying onto rooftop'
                )
                with self.joystick:
                    self.joystick.hold(away, 1.5, run=True)
                stop_h = (stop.target.height or None) if stop.target is not None else None
                step_climb = min(climb_s + 1.5, 58.0 if max_up_dist > 15 else 6.5)
                land_thresh = 0.95 if after_inds[0].distance > 15 else 2.0
                if self.fly_takeoff(climb_s=step_climb):
                    self._goto_fly(Waypoint(tuple(stop.position), threshold=land_thresh, height=stop_h), end=True)
                    if self.interact_until_gone(
                        CHEST_INTERACTIONS,
                        wait=self.CHEST_ROW_WAIT,
                        taps=self.CHEST_TAPS,
                        retap=self.CHEST_RETAP,
                    ):
                        logger.info(f'Chest opened at {stop} after overhang step-out climb')
                        self.chest_count += 1
                        return DONE
        if (
            ind.side in ('', 'down')
            and 0 <= (ind.distance or 0) <= max(self.CHEST_NEAR, 14)
            and hasattr(self, 'goto_no_chest_detour')
        ):
            here = getattr(getattr(self, 'minimap', None), 'position', None)
            if here is not None and 0.95 < math.dist(here, stop.position) <= 3.5:
                logger.info(
                    f'Chest at {stop}: {ind} visible from {math.dist(here, stop.position):.1f}m '
                    f'(perch/tree/ledge), stepping onto {stop.position}'
                )
                self.goto_no_chest_detour(Waypoint(tuple(stop.position), threshold=0.80, speed='walk', timeout=7.))
                if self.interact_until_gone(
                    CHEST_INTERACTIONS,
                    wait=self.CHEST_ROW_WAIT,
                    taps=self.CHEST_TAPS,
                    retap=self.CHEST_RETAP,
                ):
                    logger.info(f'Chest opened at {stop} after stepping off perch')
                    self.chest_count += 1
                    return DONE
            if (
                ind.side == 'down'
                and stop.target is not None
                and hasattr(self, '_find_unroofed_terrace_pad')
            ):
                terrace = self._find_unroofed_terrace_pad(stop)
                if terrace is not None:
                    pad_xy, pad_y = terrace
                    logger.info(
                        f'Chest at {stop}: {ind} below roof, stepping off onto unroofed terrace '
                        f'({pad_xy[0]:.1f}, {pad_xy[1]:.1f}, y={pad_y:.1f}m) and walking under roof'
                    )
                    self.goto_no_chest_detour(
                        Waypoint(pad_xy, threshold=0.95, height=pad_y, speed='walk', timeout=8.)
                    )
                    if hasattr(self, '_walk_upper_plateau'):
                        self._walk_upper_plateau(stop, threshold=0.80, timeout=9.0)
                    else:
                        self.goto_no_chest_detour(
                            Waypoint(tuple(stop.position), threshold=0.80, height=stop.target.height,
                                     speed='walk', timeout=8.)
                        )
                    if self.interact_until_gone(
                        CHEST_INTERACTIONS,
                        wait=self.CHEST_ROW_WAIT,
                        taps=self.CHEST_TAPS,
                        retap=self.CHEST_RETAP,
                    ):
                        logger.info(f'Chest opened at {stop} after stepping under roof overhang')
                        self.chest_count += 1
                        return DONE
        already_at_target_y = (
            getattr(self, 'nav_height', None) is not None
            and getattr(stop.target, 'height', None)
            and abs(float(self.nav_height) - float(stop.target.height)) <= 2.8
            and ind.side == ''
            and ind.distance is not None
            and 0 <= ind.distance <= 3
        )
        if sky_arch_climbable and not climbed_sky_arch and not already_at_target_y:
            climbed_sky_arch = True
            logger.info(
                f'Chest at {stop}: {ind} with no row on multi-layer stop, climbing to upper platform '
                f'(y={stop.target.height:.1f}m)'
            )
            if self._climb_to_upper_platform(stop, threshold=1.20):
                if hasattr(self, 'ensure_on_foot'):
                    self.ensure_on_foot()
                if self.interact_until_gone(
                    CHEST_INTERACTIONS,
                    wait=self.CHEST_ROW_WAIT,
                    taps=self.CHEST_TAPS,
                    retap=self.CHEST_RETAP,
                ):
                    logger.info(f'Chest opened at {stop} after multi-layer platform climb')
                    self.chest_count += 1
                    return DONE
            fresh_inds = [
                i for i in chest_indicators(self)
                if not i.distance or i.distance <= (max_up_dist if i.side == 'up' else 15)
            ]
            if not fresh_inds and not chest_indicators(self):
                logger.info(f'Chest at {stop}: no indicator on upper platform, opened before')
                return DONE
            if fresh_inds:
                ind = fresh_inds[0]
        here_post = getattr(getattr(self, 'minimap', None), 'position', None)
        if (
            (not sky_arch_climbable or climbed_sky_arch)
            and here_post is not None
            and math.dist(here_post, stop.position) <= 1.4
            and 3 <= (ind.distance or 0) <= 15
            and ind.side != 'up'
        ):
            logger.info(
                f'Chest at {stop}: standing {math.dist(here_post, stop.position):.2f}m from target '
                f'while nearest indicator is {ind} (>=3m neighbor chest); harvesting neighbor and marking target DONE'
            )
            self.harvest_nearby_chests(anchor_pos=here_post, max_chests=1, radius=16.0, look_around=True)
            return DONE
        if (
            ind.side == ''
            and 0 <= ind.distance <= self.CHEST_NEAR
            and (hasattr(self, 'field_fight') or hasattr(self, 'joystick'))
        ):
            # Stable double-read (`Read It Right`): confirm `0 <= distance <= CHEST_NEAR` on a fresh frame
            # so a single-frame OCR truncation on a multi-storey tower (e.g. `19m` glitched to `1m`)
            # never triggers a lid step-back or a wasted 45 s field_fight.
            confirmed_near = True
            if getattr(getattr(self, 'device', None), 'is_cloud_web', False) or getattr(
                getattr(self, 'device', None), 'serial', ''
            ):
                if hasattr(self.device, 'screenshot'):
                    self.device.screenshot()
                recheck = [
                    i for i in chest_indicators(self)
                    if i.side == '' and 0 <= (i.distance or 0) <= self.CHEST_NEAR
                ]
                confirmed_near = bool(recheck)
                if recheck:
                    ind = recheck[0]
            if confirmed_near:
                can_steer = 'joystick' in self.__dict__ or hasattr(getattr(self, 'device', None), 'stuck_record_add')
                if (
                    0 <= (ind.distance or 0) <= 3
                    and ind.point[1] < 570
                    and can_steer
                    and hasattr(self, 'joystick')
                    and here_post is not None
                    and math.dist(here_post, stop.position) <= 1.6
                ):
                    # If the character vaulted onto the chest lid or ended facing 180° away (e.g. 迹影崖谷 3600759
                    # ChestIndicator((638, 529), 0m) after Jump), step 0.55s back and 0.30s toward the chest to align
                    # the character forward interaction cone before falling back to field_fight.
                    if math.dist(here_post, stop.position) > 0.15:
                        toward_b = math.degrees(
                            math.atan2(stop.position[0] - here_post[0], stop.position[1] - here_post[1])
                        ) % 360.
                    else:
                        cam = getattr(getattr(getattr(self, 'minimap', None), 'result', None), 'camera', None)
                        toward_b = float(cam) % 360. if cam is not None else 0.
                    away_b = (toward_b + 180.) % 360.
                    logger.info(
                        f'Chest at {stop}: {ind} right at feet ({math.dist(here_post, stop.position):.2f}m) with no '
                        f'row, stepping off lid & facing {toward_b:.0f}°'
                    )
                    with self.joystick:
                        self.joystick.hold(away_b, 0.55, run=False)
                        self.joystick.hold(toward_b, 0.30, run=False)
                    if self.interact_until_gone(
                        CHEST_INTERACTIONS,
                        wait=max(self.CHEST_ROW_WAIT, 2.2),
                        taps=self.CHEST_TAPS,
                        retap=self.CHEST_RETAP,
                    ):
                        logger.info(f'Chest opened at {stop} after lid step-back & face-align')
                        self.chest_count += 1
                        return DONE
                if (
                    stop.target is not None
                    and stop.target.spawner == CHAIN_LOCKED_CHEST_SPAWNER
                    and self._unlock_chain_chest_anchors(stop)
                ):
                    logger.info(f'Chain-locked chest opened at {stop} after releasing nearby chain anchors')
                    self.chest_count += 1
                    return DONE
                if hasattr(self, 'field_fight'):
                    # Visible chest right at our level with no interaction row is commonly red-sealed by a
                    # nearby monster camp: clear guarding enemies safely (FieldWorldGuard protects all shinies/kibos),
                    # walk back to the chest coordinate, and retry opening it.
                    logger.info(
                        f'Chest at {stop}: {ind} visible with no row (likely monster-sealed), clearing nearby camp'
                    )
                    fight_res = self.field_fight(provoke=True, timeout=45, shiny_action='abort')
                    if fight_res == 'win':
                        here = getattr(getattr(self, 'minimap', None), 'position', None)
                        if here is not None and math.dist(here, stop.position) > 1.3 and hasattr(self, 'goto'):
                            self.goto_no_chest_detour(Waypoint(tuple(stop.position), threshold=1.15, timeout=15.))
                        if self.interact_until_gone(
                            CHEST_INTERACTIONS,
                            wait=self.CHEST_ROW_WAIT,
                            taps=self.CHEST_TAPS,
                            retap=self.CHEST_RETAP,
                        ):
                            logger.info(f'Chest opened at {stop} after clearing guarding monsters')
                            self.chest_count += 1
                            return DONE
        logger.warning(f'Chest at {stop}: {ind} but no row, out of reach')
        return FAILED

    def _unlock_chain_chest_anchors(self, stop) -> bool:
        """
        Unlock a chain-sealed chest (`spawnerId == 50034`, e.g. `缘岩山地 4000019` locked by `4000015..4000017`)
        by visiting all nearby `8004014 / 8004015 / 8004016` chain-anchor mechanisms within `75m` (sorted from
        lowest to highest elevation), tapping `开启` (`WorldInteraction_8001`), returning to `stop`, and opening
        the unsealed chest.
        """
        from tasks.map.route.target import RouteTarget

        tgt = getattr(stop, 'target', None)
        if tgt is None or not getattr(tgt, 'plane', None):
            return False
        objs = load_objects(tgt.plane)
        anchors = []
        for x, z, y, ident, sp, reg, ref in objs.rows('mechanism'):
            if sp not in CHAIN_ANCHOR_SPAWNERS:
                continue
            if tgt.region and reg and reg != tgt.region:
                continue
            d2 = math.hypot(float(x) - stop.position[0], float(z) - stop.position[1])
            if d2 <= CHAIN_ANCHOR_RADIUS:
                anchors.append((float(y), d2, float(x), float(z), int(ident), int(sp), int(reg)))
        if not anchors:
            return False
        anchors.sort(key=lambda item: (item[0], item[1]))
        logger.info(
            f'Chest at {stop}: chain-locked (spawner=50034), visiting {len(anchors)} chain anchor(s) '
            f'{[a[4] for a in anchors]} to break seal'
        )
        can_climb = (
            hasattr(self, '_climb_to_upper_platform')
            and hasattr(self, 'nav_fly_allowed')
            and self.nav_fly_allowed()
        )
        unlocked_any = 0
        for ay, _, ax, az, a_id, a_sp, a_reg in anchors:
            a_tgt = RouteTarget((ax, az), 'mechanism', a_id, a_sp, tgt.plane, height=ay, region=a_reg)
            a_stop = RouteStop(position=(ax, az), kind='mechanism', target=a_tgt)
            if can_climb:
                self._climb_to_upper_platform(a_stop, threshold=1.20)
            elif hasattr(self, 'goto_no_chest_detour'):
                self.goto_no_chest_detour(Waypoint((ax, az), threshold=1.20, height=ay, timeout=22.))
            if hasattr(self, 'ensure_on_foot'):
                self.ensure_on_foot()
            if self.interact_until_gone(
                CHAIN_ANCHOR_INTERACTIONS,
                wait=max(self.CHEST_ROW_WAIT, 3.0),
                taps=self.CHEST_TAPS,
                retap=self.CHEST_RETAP,
            ):
                logger.info(f'Chain anchor {a_id} ({ax:.1f}, {az:.1f}, y={ay:.1f}m) released')
                unlocked_any += 1
        if not unlocked_any:
            logger.info(f'Chest at {stop}: no active chain-anchor prompts found across {len(anchors)} anchor(s)')
            return False
        if can_climb:
            self._climb_to_upper_platform(stop, threshold=1.20)
        elif hasattr(self, 'goto_no_chest_detour'):
            self.goto_no_chest_detour(Waypoint(tuple(stop.position), threshold=1.20, height=tgt.height, timeout=25.))
        if hasattr(self, 'ensure_on_foot'):
            self.ensure_on_foot()
        return bool(
            self.interact_until_gone(
                CHEST_INTERACTIONS,
                wait=max(self.CHEST_ROW_WAIT, 3.2),
                taps=self.CHEST_TAPS,
                retap=self.CHEST_RETAP,
            )
        )

    """
    Random chests on the way, a hook of the walk
    """

    @cached_property
    def world_chests_tried(self):
        # Positions of the chests met on the way in this run
        return []

    @cached_property
    def chest_look_timer(self):
        return Timer(self.CHEST_LOOK)

    def world_hud_interrupts(self):
        interrupts = super().world_hud_interrupts()
        if self.WORLD_CHESTS and not self.chest_detour:
            interrupts = interrupts + [(self.is_world_chest, self.handle_world_chest)]
        return interrupts

    # Set while walking to a chest met on the way, no look for others then
    chest_detour = False
    # The chest is_world_chest() saw, world (x, z)
    world_chest = None

    @cached_property
    def world_chests_failed(self):
        return []

    @cached_property
    def _energy_doors_unlocked(self):
        return set()

    @cached_property
    def _energy_doors_failed_until(self):
        return {}

    @cached_property
    def _energy_doors_reverified(self):
        return set()

    @cached_property
    def _energy_doors_console_tapped(self):
        return set()

    def is_stop_blocked_by_energy_door(self, stop, record=None, plane=None) -> bool:
        """True when `stop` lies inside an `8004011` energy-door chamber whose unlock attempt failed."""
        if stop is None:
            return False
        tgt = getattr(stop, 'target', None)
        obj_id = int(getattr(tgt, 'object_id', 0) or 0) if tgt is not None else 0
        if not obj_id:
            return False
        pid = int(getattr(tgt, 'plane', 0) or (MapPlane.find(plane).id if plane is not None else 0))
        graph = energy_door_graph_for_target(pid, obj_id)
        if graph is None:
            return False
        rec = record if record is not None else getattr(self, '_active_route_record', None)
        if is_energy_door_graph_unlocked(pid, graph, record=rec, unlocked_mem=self._energy_doors_unlocked):
            return False
        gid = (pid, int(graph['graph_id']))
        return gid in self._energy_doors_failed_until

    def on_route_stop_begin(self, stop, record=None, plane=None):
        super().on_route_stop_begin(stop, record=record, plane=plane)
        self._ensure_energy_door_unlocked(stop, record=record, plane=plane)
        if self.is_stop_blocked_by_energy_door(stop, record=record, plane=plane):
            logger.warning(f'Energy door still locked for {stop}; skipping sealed target navigation')
            return False
        self._stage_unlocked_energy_door_entry(stop, record=record, plane=plane)
        return True

    def _clear_energy_door_blocked_cells(self, pid: int, graph: dict):
        if not hasattr(self, 'nav_clear_blocked_near'):
            return
        for dc in graph.get('door_centers', ()):
            self.nav_clear_blocked_near(pid, dc, radius=18.0)
        for sc in graph.get('sealed_chests', ()):
            self.nav_clear_blocked_near(pid, sc, radius=32.0)
        switches = graph.get('switches', ())
        if switches:
            self.nav_clear_blocked_near(pid, (switches[-1][2], switches[-1][3]), radius=24.0)

    def _stage_unlocked_energy_door_entry(self, stop, record=None, plane=None) -> bool:
        """
        When entering an unlocked `spawner 8004011` chamber with an explicit doorway center corridor
        (e.g. `迹影崖谷 3600768` at `x=-67.84, z=398.86`, whose east stone jamb at `x=-65.5` otherwise gets clipped by
        diagonal NavMesh funnel corners), align straight down the `x=-68.2` doorway axis into the chamber first.
        """
        if getattr(self, '_unlocking_energy_door', False) or stop is None:
            return False
        if not hasattr(getattr(self, 'device', None), 'stuck_record_add'):
            return False
        tgt = getattr(stop, 'target', None)
        obj_id = int(getattr(tgt, 'object_id', 0) or 0) if tgt is not None else 0
        if not obj_id:
            return False
        pid = int(getattr(tgt, 'plane', 0) or (MapPlane.find(plane).id if plane is not None else 0))
        graph = energy_door_graph_for_target(pid, obj_id)
        if graph is None or not graph.get('entry_corridor'):
            return False
        rec = record if record is not None else getattr(self, '_active_route_record', None)
        if not is_energy_door_graph_unlocked(pid, graph, record=rec, unlocked_mem=self._energy_doors_unlocked):
            return False
        if not hasattr(self, 'world_goto') or not hasattr(self, 'goto_no_chest_detour'):
            return False
        self._clear_energy_door_blocked_cells(pid, graph)
        (ox, oz, oy), (ix, iz, iy) = graph['entry_corridor']
        here = getattr(getattr(self, 'minimap', None), 'position', None)
        cur_p = getattr(getattr(self, 'minimap', None), 'plane', None)
        # Skip staging if already inside the chamber south of the doorway (`z <= 397.5` within `32m` of `stop`).
        if (
            cur_p == pid
            and here is not None
            and here[1] <= min(oz, iz) + 3.0
            and math.dist(here, stop.position) <= 34.0
        ):
            return False
        prev_detour = getattr(self, 'chest_detour', False)
        self.chest_detour = True
        try:
            logger.info(
                f'Energy door {graph["graph_id"]}: aligning through doorway corridor '
                f'({ox:.1f}, {oz:.1f}) -> ({ix:.1f}, {iz:.1f}) for {stop}'
            )
            if self.world_goto(pid, (ox, oz), threshold=1.25, height=oy):
                if hasattr(self, 'ensure_on_foot'):
                    self.ensure_on_foot()
                self.goto_no_chest_detour(
                    Waypoint((ix, iz), threshold=1.15, speed='walk', height=iy, timeout=12.0)
                )
                return True
        finally:
            self.chest_detour = prev_detour
        return False

    def on_route_stop_walk_failed(self, stop, walk_result, record=None, plane=None):
        super().on_route_stop_walk_failed(stop, walk_result, record=record, plane=plane)
        if walk_result != 'stuck' or stop is None:
            return
        tgt = getattr(stop, 'target', None)
        obj_id = int(getattr(tgt, 'object_id', 0) or 0) if tgt is not None else 0
        if not obj_id:
            return
        pid = int(getattr(tgt, 'plane', 0) or (MapPlane.find(plane).id if plane is not None else 0))
        graph = energy_door_graph_for_target(pid, obj_id)
        if graph is None:
            return
        gid = (pid, int(graph['graph_id']))
        if gid in self._energy_doors_console_tapped:
            self._clear_energy_door_blocked_cells(pid, graph)
            return
        rec = record if record is not None else getattr(self, '_active_route_record', None)
        if gid in self._energy_doors_unlocked or (
            rec is not None and is_energy_door_graph_unlocked(pid, graph, record=rec)
        ):
            self._energy_doors_unlocked.discard(gid)
            self._energy_doors_failed_until.pop(gid, None)
            if rec is not None:
                for sw_id, _sw_sp, _sx, _sz, _sy, _sr in graph['switches']:
                    rec.entries.pop(f'{pid}:{int(sw_id)}', None)
            logger.warning(
                f'Energy door {graph["graph_id"]}: walk to gated {stop} stuck at barrier -> '
                f'invalidating cached switch state for full re-verification'
            )

    def _ensure_energy_door_unlocked(self, stop, record=None, plane=None) -> bool:
        """
        Before navigating into a chamber sealed by `spawner 8004011` (`注视能量门`, e.g. `迹影崖谷`
        wumi `300103`, challenge `1500129/1500128/1500127`, or chests `3600770/3600771`), visit and
        activate its ordered chain-pillars & console (`WorldInteraction_8001` `'开启'`).
        """
        if getattr(self, '_unlocking_energy_door', False) or stop is None:
            return False
        tgt = getattr(stop, 'target', None)
        obj_id = int(getattr(tgt, 'object_id', 0) or 0) if tgt is not None else 0
        if not obj_id:
            return False
        pid = int(getattr(tgt, 'plane', 0) or (MapPlane.find(plane).id if plane is not None else 0))
        graph = energy_door_graph_for_target(pid, obj_id)
        if graph is None:
            return False
        rec = record if record is not None else getattr(self, '_active_route_record', None)
        if is_energy_door_graph_unlocked(pid, graph, record=rec, unlocked_mem=self._energy_doors_unlocked):
            return False
        gid = (pid, int(graph['graph_id']))
        if time.time() < float(self._energy_doors_failed_until.get(gid, 0.0)):
            return False
        if not hasattr(self, 'world_goto') or not hasattr(self, 'interact_until_gone'):
            return False

        from tasks.map.route.target import RouteTarget

        logger.hr(f'Unlock energy door {graph["graph_id"]} for {stop}', level=2)
        prev_detour = getattr(self, 'chest_detour', False)
        self._unlocking_energy_door = True
        self.chest_detour = True
        is_live = hasattr(getattr(self, 'device', None), 'stuck_record_add')
        try:
            can_fly = hasattr(self, 'nav_fly_allowed') and self.nav_fly_allowed()
            walk_ed = self.nav_walk(pid) if (hasattr(self, 'config') and hasattr(self, 'nav_walk')) else None
            mesh_ed = getattr(walk_ed, 'mesh', None) if walk_ed is not None else None
            tapped_any_pillar = False
            skipped_cached_pillars = False
            reverified_this_call = False
            sw_idx = 0
            switches = list(graph['switches'])
            while sw_idx < len(switches):
                sw_id, sw_sp, sw_x, sw_z, sw_y, sw_reg = switches[sw_idx]
                sw_idx += 1
                sw_pos = (float(sw_x), float(sw_z))
                raw_sw_y = float(sw_y)
                sw_h = raw_sw_y
                # Chain-pillar spawners (`8004014..8004016`) place `position.y` ~1.3-3.4m above the walkable terrace;
                # only snap `sw_h` when an upper NavMesh terrace actually exists within `WorldInteraction_8001` range
                # (`radius=2.4m`), so isolated un-meshed spires (`3600764` at `(-88.15, 398.94, y=165.36m)`, 6.4m off
                # the y=162.0m roof) drop directly onto the spire crown instead of falling off the adjacent roof!
                has_sw_mesh = True
                if mesh_ed is not None and int(sw_sp) in (8004014, 8004015, 8004016):
                    terrace_ys = [
                        float(mesh_ed.height(tr, sw_pos))
                        for tr in mesh_ed.candidates(sw_pos, radius=2.4)
                        if (raw_sw_y - 4.0) <= float(mesh_ed.height(tr, sw_pos)) <= (raw_sw_y + 1.2)
                    ]
                    if terrace_ys:
                        sw_h = max(terrace_ys)
                    else:
                        has_sw_mesh = False
                sw_tgt = RouteTarget(
                    sw_pos, 'mechanism', int(sw_id), int(sw_sp), pid,
                    height=sw_h, region=int(sw_reg),
                )
                if rec is not None and rec.entries.get(sw_tgt.key, {}).get('status') == 'done':
                    if int(sw_sp) != 8004013:
                        skipped_cached_pillars = True
                    continue
                sw_stop = RouteStop(position=sw_pos, kind='mechanism', target=sw_tgt)
                logger.info(
                    f'Energy door {graph["graph_id"]}: visiting switch {sw_id} '
                    f'at ({sw_x:.1f}, {sw_z:.1f}, y={sw_y:.1f}m)'
                )
                has_roof = hasattr(self, 'nav_has_roof_above') and self.nav_has_roof_above(pid, sw_pos, sw_h)
                above_sw = (
                    float(self._target_above_ground(sw_stop))
                    if hasattr(self, '_target_above_ground')
                    else 0.0
                )
                sw_has_lower_floor = False
                if mesh_ed is not None:
                    sw_has_lower_floor = any(
                        float(mesh_ed.height(tr, sw_pos)) < sw_h - 3.0
                        for tr in mesh_ed.candidates(sw_pos, radius=4.0)
                    )
                elevated_perch_sw = can_fly and not has_roof and (sw_has_lower_floor or above_sw > 2.2)
                # Approach elevated cliff-top switches with a 10m horizontal Staging radius first so ground
                # `world_goto(..., height=sw_h)` blocked at the cliff base never falsely stamps `nav_height = sw_h`!
                goto_th = 10.0 if elevated_perch_sw else 1.5
                goto_h = None if elevated_perch_sw else sw_h
                arrived = self.world_goto(pid, sw_pos, threshold=goto_th, height=goto_h)
                here_sw = getattr(getattr(self, 'minimap', None), 'position', None)
                cur_h = getattr(self, 'nav_height', None)
                need_climb = elevated_perch_sw or (
                    can_fly
                    and not has_roof
                    and (
                        not arrived
                        or (here_sw is not None and math.dist(here_sw, sw_pos) > 2.2)
                        or (cur_h is not None and float(cur_h) < sw_h - 2.6)
                    )
                )
                climbed_sw_ok = not elevated_perch_sw
                if need_climb:
                    logger.info(
                        f'Energy switch {sw_id}: climbing onto elevated perch '
                        f'({sw_x:.1f}, {sw_z:.1f}, y={sw_y:.1f}m)'
                    )
                    if hasattr(self, '_climb_to_upper_platform'):
                        climb_th = 1.35 if has_sw_mesh else 0.65
                        climbed_sw_ok = bool(self._climb_to_upper_platform(sw_stop, threshold=climb_th))
                    elif hasattr(self, 'fly_takeoff') and hasattr(self, '_goto_fly'):
                        base_h = float(cur_h) if cur_h is not None else (sw_h - max(above_sw, 6.0))
                        climb_s = min(max((max(sw_h - base_h, 4.0) + 3.0) / 3.8, 1.8), 16.0)
                        if self.fly_takeoff(climb_s=climb_s):
                            climbed_sw_ok = (
                                self._goto_fly(Waypoint(sw_pos, threshold=0.90, height=sw_h), end=True) == ['arrive']
                            )
                if hasattr(self, 'ensure_on_foot'):
                    self.ensure_on_foot()
                if (
                    is_live
                    and hasattr(self, '_is_puzzle_in_battle')
                    and hasattr(self, 'field_fight')
                    and self.is_in_main()
                    and self._is_puzzle_in_battle()
                ):
                    if hasattr(self, 'field_special_kibo') and self.field_special_kibo() is not None:
                        logger.warning(f'Energy switch {sw_id}: special/shiny kibo nearby, zero-attack abort')
                        return False
                    logger.info(f'Energy switch {sw_id}: clearing aggroed mob suppressing 开启 prompt')
                    if self.field_fight(timeout=45, provoke=False, shiny_action='abort') == 'unproven':
                        return False
                    if hasattr(self, 'ensure_on_foot'):
                        self.ensure_on_foot()
                tapped_sw = self.interact_until_gone(
                    ENERGY_DOOR_INTERACTIONS,
                    wait=max(self.CHEST_ROW_WAIT, 3.2),
                    taps=self.CHEST_TAPS,
                    retap=self.CHEST_RETAP,
                )
                if tapped_sw:
                    if is_live:
                        pan_deadline = Timer(7.5, count=6).start()
                        main_settle = Timer(1.5, count=2)
                        for _ in self.loop(timeout=9.5):
                            if self.is_in_main():
                                main_settle.start()
                                if main_settle.reached():
                                    break
                                continue
                            main_settle.clear()
                            if pan_deadline.reached():
                                if hasattr(self, 'close_overlay_to_main'):
                                    self.close_overlay_to_main(timeout=6.0, settle=0.8)
                                break
                            if self.ui_additional():
                                continue
                            self.handle_popup_cancel()
                    elif hasattr(self.device, 'screenshot'):
                        self.device.screenshot()
                    # Clicking `'开启'` on a still-locked `8004013` multi-switch console (`switchTarget#...:On:Lock`)
                    # plays a 3.5s camera pan showing remaining locked pillars, after which `'开启'` reappears!
                    console_still_locked = (
                        is_live
                        and int(sw_sp) == 8004013
                        and len(switches) > 1
                        and hasattr(self, 'interact_row')
                        and self.interact_row(ENERGY_DOOR_INTERACTIONS) is not None
                    )
                    if console_still_locked:
                        logger.warning(
                            f'Energy console {sw_id}: 开启 row reappeared after camera pan -> '
                            f'console is still locked by an unactivated chain pillar!'
                        )
                    else:
                        logger.info(f'Energy switch {sw_id} ({sw_x:.1f}, {sw_z:.1f}, y={sw_y:.1f}m) activated')
                        if int(sw_sp) == 8004013:
                            self._energy_doors_console_tapped.add(gid)
                        else:
                            tapped_any_pillar = True
                        if rec is not None:
                            rec.done(sw_tgt)
                        continue

                here_after = getattr(getattr(self, 'minimap', None), 'position', None)
                h_after = getattr(self, 'nav_height', None)
                at_xy = here_after is None or math.dist(here_after, sw_pos) <= 2.4
                at_y = h_after is None or abs(float(h_after) - sw_h) <= 3.5
                # `WorldInteraction_8001` (`'开启'`, range 2.0m) has `interactHeroAngle = '0#225'`: overshooting
                # 0.5-1.2m past `sw_pos` places the switch behind the hero's back (>112.5 deg) and hides `'开启'`.
                if (
                    is_live
                    and at_xy
                    and at_y
                    and here_after is not None
                    and 0.30 <= math.dist(here_after, sw_pos) <= 2.4
                    and hasattr(self, 'joystick')
                ):
                    if hasattr(self.minimap, 'update') and hasattr(self.device, 'screenshot'):
                        mm_sw = self.minimap.update(self.device.screenshot())
                        if getattr(mm_sw, 'position', None) is not None:
                            here_after = mm_sw.position
                        if getattr(mm_sw, 'camera', None) is not None:
                            self.joystick.camera = mm_sw.camera
                    brg_sw = math.degrees(
                        math.atan2(float(sw_pos[0] - here_after[0]), float(sw_pos[1] - here_after[1]))
                    ) % 360.0
                    with self.joystick:
                        self.joystick.hold(brg_sw, 0.24, run=False)
                    if self.interact_until_gone(
                        ENERGY_DOOR_INTERACTIONS,
                        wait=2.8,
                        taps=self.CHEST_TAPS,
                        retap=self.CHEST_RETAP,
                    ):
                        logger.info(
                            f'Energy switch {sw_id} ({sw_x:.1f}, {sw_z:.1f}, y={sw_y:.1f}m) activated after facing'
                        )
                        if int(sw_sp) == 8004013:
                            self._energy_doors_console_tapped.add(gid)
                        else:
                            tapped_any_pillar = True
                        if rec is not None:
                            rec.done(sw_tgt)
                        continue
                is_multi_console = int(sw_sp) == 8004013 and len(switches) > 1
                if (
                    is_multi_console
                    and skipped_cached_pillars
                    and not reverified_this_call
                    and gid not in self._energy_doors_reverified
                    and rec is not None
                ):
                    # `8004013` console (`switchTarget#...:On:Lock`) hides `'开启'` whenever ANY `8004014..8004016`
                    # chain pillar is still locked in-game (e.g. a stale cached `'done'` on `3600762`). Self-heal by
                    # clearing cached pillar `'done'` entries once and re-verifying all pillars in this same pass.
                    self._energy_doors_reverified.add(gid)
                    reverified_this_call = True
                    skipped_cached_pillars = False
                    for p_id, p_sp, _px, _pz, _py, _pr in switches:
                        if int(p_sp) != 8004013:
                            rec.entries.pop(f'{pid}:{int(p_id)}', None)
                    logger.info(
                        f'Energy console {sw_id}: no 开启 row while pillars were cached done -> '
                        f're-verifying all chain pillars of door {graph["graph_id"]}'
                    )
                    sw_idx = 0
                    continue
                console_needs_tap = is_multi_console and tapped_any_pillar
                if is_live and console_needs_tap and at_xy and hasattr(self, 'goto_no_chest_detour'):
                    self.goto_no_chest_detour(
                        Waypoint(sw_pos, threshold=0.85, speed='walk', blocked_threshold=1.5, timeout=5.0)
                    )
                    if self.interact_until_gone(
                        ENERGY_DOOR_INTERACTIONS, wait=3.5 if is_live else 0.5,
                        taps=self.CHEST_TAPS, retap=self.CHEST_RETAP,
                    ):
                        logger.info(f'Energy console {sw_id} ({sw_x:.1f}, {sw_z:.1f}, y={sw_y:.1f}m) activated')
                        self._energy_doors_console_tapped.add(gid)
                        if rec is not None:
                            rec.done(sw_tgt)
                        continue
                if (
                    is_live
                    and not console_needs_tap
                    and int(sw_sp) != 8004013
                    and at_y
                    and here_after is not None
                    and 1.35 < math.dist(here_after, sw_pos) <= 3.6
                    and hasattr(self, 'goto_no_chest_detour')
                ):
                    self.goto_no_chest_detour(
                        Waypoint(sw_pos, threshold=1.05, speed='walk', blocked_threshold=1.45, timeout=5.0)
                    )
                    if self.interact_until_gone(
                        ENERGY_DOOR_INTERACTIONS,
                        wait=2.4,
                        taps=self.CHEST_TAPS,
                        retap=self.CHEST_RETAP,
                    ):
                        logger.info(f'Energy switch {sw_id} ({sw_x:.1f}, {sw_z:.1f}, y={sw_y:.1f}m) activated on step')
                        tapped_any_pillar = True
                        if rec is not None:
                            rec.done(sw_tgt)
                        continue
                    here_after = getattr(getattr(self, 'minimap', None), 'position', None)
                crown_tol = 1.55 if has_sw_mesh else 0.85
                at_xy_strict = here_after is None or math.dist(here_after, sw_pos) <= (1.55 if has_sw_mesh else 0.85)
                perch_reached_after_climb = (
                    need_climb
                    and here_after is not None
                    and math.dist(here_after, sw_pos) <= crown_tol
                    and (here_sw is None or math.dist(here_sw, sw_pos) > 4.0)
                )
                if (
                    self.is_in_main()
                    and (climbed_sw_ok or perch_reached_after_climb)
                    and not console_needs_tap
                    and (int(sw_sp) != 8004013 or not skipped_cached_pillars)
                    and at_xy_strict
                    and at_y
                ):
                    logger.info(
                        f'Energy switch {sw_id} ({sw_x:.1f}, {sw_z:.1f}, y={sw_y:.1f}m): '
                        f'no 开启 row at switch (already activated)'
                    )
                    if rec is not None:
                        rec.done(sw_tgt)
                    continue

                logger.warning(
                    f'Energy switch {sw_id}: could not reach ({sw_x:.1f}, {sw_z:.1f}, y={sw_y:.1f}m) '
                    f'(here={here_after}, y={h_after}), deferring energy door {graph["graph_id"]}'
                )
                self._energy_doors_failed_until[gid] = time.time() + 180.0
                if rec is not None:
                    rec.save()
                return False

            self._energy_doors_unlocked.add(gid)
            self._energy_doors_failed_until.pop(gid, None)
            self._clear_energy_door_blocked_cells(pid, graph)
            if rec is not None:
                rec.save()
            logger.info(f'Energy door {graph["graph_id"]}: all {len(graph["switches"])} switch(es) unlocked!')
            return True
        finally:
            self._unlocking_energy_door = False
            self.chest_detour = prev_detour

    @staticmethod
    def _plane_challenge_vs_chest_spots(plane_id: int):
        cache = getattr(ChestOpen, '_challenge_chest_spot_cache', None)
        if cache is None:
            cache = {}
            ChestOpen._challenge_chest_spot_cache = cache
        if plane_id in cache:
            return cache[plane_id]
        from tasks.map.route.target import select_targets
        challenges = [t.position for t in select_targets(plane_id, categories=('challenge',))]
        openable = [
            t.position
            for t in select_targets(
                plane_id,
                categories=('chest', 'kibo_puzzle', 'mechanism', 'creature_puzzle', 'spirit_puzzle'),
            )
        ]
        cache[plane_id] = (challenges, openable)
        return challenges, openable

    def _is_sealed_challenge_chest_spot(self, spot) -> bool:
        """
        True when `spot` estimates either:
        1. A chest inside a still-locked `spawner 8004011` (`注视能量门`) chamber (`ENERGY_DOOR_GRAPHS`), OR
        2. A locked `探索挑战` (`challenge`, spawner 6040000) reward chest sitting next to an uncompleted
           challenge pedestal rather than an openable wild/puzzle chest.
        """
        plane = getattr(getattr(self, 'minimap', None), 'plane', None)
        if not plane:
            return False
        pid = int(plane)
        rec = getattr(self, '_active_route_record', None)
        for graph in ENERGY_DOOR_GRAPHS.get(pid, ()):
            if not graph['sealed_chests']:
                continue
            if is_energy_door_graph_unlocked(pid, graph, record=rec, unlocked_mem=self._energy_doors_unlocked):
                continue
            if any(math.dist(spot, sc) <= 32.0 for sc in graph['sealed_chests']):
                return True
        try:
            challenges, openable = self._plane_challenge_vs_chest_spots(pid)
        except Exception:
            return False
        near_ch = [c for c in challenges if math.dist(spot, c) <= 11.0]
        if not near_ch:
            return False
        if any(math.dist(spot, o) <= 11.5 for o in openable):
            return False
        for c in near_ch:
            if all(math.dist(c, prev) >= 4.0 for prev in self.world_chests_failed):
                self.world_chests_failed.append(c)
        return True

    def world_chest_seen(self, tried=True):
        """
        Args:
            tried (bool): Leave out the chests tried in this run

        Returns:
            tuple[float, float] | None: World (x, z) of the nearest chest indicator within CHEST_DETOUR metres,
                None if none
        """
        position = self.minimap.position
        camera = self.minimap.result.camera
        if position is None or camera is None:
            return None
        for indicator in chest_indicators(self):
            if not indicator.distance or indicator.distance > self.CHEST_DETOUR:
                continue
            chest = indicator_position(indicator, position, camera + GotoController.CONE_OFFSET)
            if chest is None:
                continue
            if tried:
                if any(math.dist(chest, spot) < self.CHEST_TRIED for spot in self.world_chests_tried):
                    continue
                if any(math.dist(chest, spot) < 36.0 for spot in self.world_chests_failed):
                    continue
                if self._is_sealed_challenge_chest_spot(chest):
                    continue
            return chest
        return None

    def is_world_chest(self):
        """
        Returns:
            bool: If a chest not tried yet shows within CHEST_DETOUR metres, a check of the walk
        """
        if self.nav_flying:
            return False
        if not self.chest_look_timer.reached():
            return False
        self.chest_look_timer.reset()
        self.world_chest = self.world_chest_seen()
        return self.world_chest is not None

    def handle_world_chest(self):
        """
        Walk to the chest is_world_chest() saw and open it, the walk then goes on from there. The bearing from the
        screen is rough: on arrival the indicator is read again and the walk corrected, twice at most.

        Returns:
            bool: True, the walk goes on
        """
        chest = self.world_chest
        self.world_chests_tried.append(chest)
        logger.info(f'Chest on the way at ({chest[0]:.1f}, {chest[1]:.1f})')
        self.chest_detour = True
        try:
            reached = False
            for _ in range(3):
                here_c = getattr(getattr(self, 'minimap', None), 'position', None)
                chest_h = (
                    self.nav_height_here(here_c)
                    if (here_c is not None and hasattr(self, 'nav_height_here'))
                    else None
                )
                res = self.goto(Waypoint(chest, threshold=1.5, timeout=15., height=chest_h))
                if res != ['arrive']:
                    here = self.minimap.position
                    reached = here is not None and math.dist(here, chest) <= 4.0
                    break
                reached = True
                self.device.screenshot()
                seen = self.world_chest_seen(tried=False)
                here = self.minimap.position
                if seen is None or here is None or math.dist(seen, here) <= self.CHEST_AT:
                    break
                # Each estimate of this chest counts as tried, the next look must not take it for another one
                chest = seen
                self.world_chests_tried.append(chest)
            result = self.chest_open(RouteStop(position=chest, kind='chest')) if reached else FAILED
            if result == FAILED:
                self.world_chests_failed.append(chest)
                here_end = self.minimap.position
                if here_end is not None:
                    self.world_chests_failed.append(here_end)
        finally:
            self.chest_detour = False
        logger.attr('WorldChest', f'({chest[0]:.1f}, {chest[1]:.1f}) {result}')
        return True

    def chest_weekly_progress(self):
        """
        Returns:
            tuple[int, int]: (current, total) of 开启10个野外随机宝箱, (0, 0) if the row is not found

        Pages:
            in: Any
            out: page_activity, 周常活跃
        """
        self.activity_tab_set('weekly')
        self.activity_list_top()
        for _ in range(8):
            self.device.screenshot()
            for row in self.activity_rows(tab='weekly'):
                if row.quest is not None and row.quest.id == WEEKLY_QUEST:
                    logger.attr('ChestWeekly', f'{row.current}/{row.total}')
                    return row.current, row.total
            if self.is_list_bottom():
                break
            self.activity_list_scroll('down')
        logger.warning('Weekly quest of the chests not found')
        return 0, 0


@lru_cache(maxsize=3)
def _fixed_chest_positions(plane):
    """Include rewards that can share the generic 宝箱 prompt at a daily spawn."""
    from tasks.explore.minigames.data import minigame_specs

    positions = [t.position for t in select_targets(plane, categories=['chest'])]
    positions.extend(t.position for t in boss_chest_targets(plane))
    for spec in minigame_specs(plane):
        positions.extend(spec.object_world_pos(o)[:2] for o in spec.objects if 50000 <= o.spawner <= 50103)
    return tuple(positions)


def _once_chests(plane):
    """
    Returns:
        list[tuple[str, tuple[float, float]]]: Record key and position of every chest that opens once: field chests,
            and the one of a challenge without stars (the chests of a scored one stay after a round below 3 stars)
    """
    from tasks.explore.minigames.data import minigame_specs

    out = [(t.key, t.position) for t in select_targets(plane, categories=['chest']) + boss_chest_targets(plane)]
    for spec in minigame_specs(plane):
        chests = [o for o in spec.objects if 50000 <= o.spawner <= 50103]
        if len(chests) == 1 and not spec.is_three_star:
            out.append((spec.to_route_target().key, spec.object_world_pos(chests[0])[:2]))
    return out


class Chest(FieldWorldGuard, FieldCombat, ChestOpen, ActivityUI):
    # Random chests met on the way to the one-time ones count too
    WORLD_CHESTS = True
    # Skip one stubborn tower/dungeon leg after 3 failures instead of aborting the whole map run
    LEG_FAILURES_SKIP = 3
    FAILURES_IN_ROW = 12
    # A leg whose teleport turns out locked is skipped on foot, not walked from another landing: the ground chests
    # are planned near their landing; 3D flight overrides route_fallback() to allow direct aerial legs
    FALLBACK_METRES = 0.
    _chest_aerial_pass = False
    _chest_full_ground = False

    @property
    def daily_only(self):
        cfg = getattr(getattr(self, 'config', None), 'Chest', None)
        return getattr(cfg, 'DailyOnly', False)

    def route_threshold(self, stop):
        if stop.target is not None and chest_group(stop.target)[0]:
            return 1.4
        return super().route_threshold(stop)

    def route_blocked(self, stop, blocked):
        # Blocked further off than _daily_stop() looks is no arrival: go around or fly, not wait there for a row
        # (12-22 13:09 at 9300803: 'blocked at 3.8m, close enough', then failed)
        if stop.target is not None and chest_group(stop.target)[0]:
            return min(blocked, self.DAILY_REACH)
        return super().route_blocked(stop, blocked)

    def _daily_stop(self, stop):
        """Only tap a unique row at a verified daily spot. Empty points rest until 04:00."""
        target = stop.target
        if target is None or target not in reborn_chest_targets(target.plane):
            return FAILED
        if self.is_stop_blocked_by_energy_door(stop) or not self.ensure_on_foot():
            return FAILED
        previous = tapped = None
        adjusted = False
        rewarded = False
        # Where she was seen beyond DAILY_REACH, and the walks back
        beyond = None
        returned = 0
        empty = Timer(self.CHEST_ROW_WAIT, count=3)
        # 9300702 and fixed chest 401157 are only 2.45m apart. Their rows are identical.
        neighbours = [p for p in _fixed_chest_positions(target.plane) if math.dist(p, target.position) <= 5.5]
        for _ in self.loop(skip_first=False, timeout=18. if neighbours else 10.):
            if self.appear(POPUP_CONFIRM):
                return FAILED
            if tapped is not None and self.appear_then_click(GET_REWARD, interval=1.5):
                rewarded = True
                empty.clear()
                continue
            if not self.is_in_main() or self.is_field_combat():
                if rewarded:
                    return self._daily_opened(target)
                return FAILED
            fix = self.minimap.update(self.device.image, rotation=False)
            if tapped is not None:
                # The row is gone after the tap: opened, unless a good fix says that she left the spot, where a row
                # goes too. No fix is no objection: the opening moves the camera and pushes her a few metres (12-22
                # 13:00 at 9300706, opened and counted as failed). No second tap, whatever row shows
                left = (fix.local and fix.plane == target.plane and fix.position is not None
                        and fix.similarity >= .68 and fix.inlier >= .42
                        and math.dist(tapped, fix.position) > self.DAILY_LEFT)
                if left and not rewarded:
                    return FAILED
                if self.interact_rows(CHEST_INTERACTIONS):
                    empty.clear()
                elif empty.start().reached():
                    return self._daily_opened(target)
                continue
            if (not fix.local or fix.plane != target.plane or fix.position is None
                    or fix.similarity < .68 or fix.inlier < .42):
                previous = beyond = None
                empty.clear()
                continue
            if math.dist(fix.position, target.position) > self.DAILY_REACH:
                # The walk arrives in passing and she runs on 2 to 4 m: five spots of 12-24 were waited at from there
                # for 10 s and failed. Back once she stands
                previous = None
                empty.clear()
                if beyond is None or math.dist(beyond, fix.position) > .3:
                    beyond = fix.position
                elif returned < 2:
                    logger.info(f'Daily chest {target.key}: she stands '
                                f'{math.dist(fix.position, target.position):.1f} m off, back')
                    self.goto_no_chest_detour(Waypoint(target.position, height=target.height, threshold=1.4,
                                                       speed='walk', timeout=6.))
                    beyond = None
                    returned += 1
                continue
            rows = self.interact_rows(CHEST_INTERACTIONS)
            if not rows:
                previous = None
                empty.start()
                if empty.reached():
                    indicators = chest_indicators(self)
                    if any(i.distance is not None and i.distance <= 2 for i in indicators):
                        return FAILED
                    self.closed_chest_reopen(target.plane, fix.position, indicators)
                    logger.info(f'Daily chest {target.key}: empty until reset')
                    return SKIP
                continue
            empty.clear()
            if any(math.dist(fix.position, p) <= 3.5 for p in neighbours):
                if adjusted:
                    return FAILED
                # Step to the far side of the daily spot once. Re-read everything after walking.
                x, z = target.position
                ring = [(x + 1.5 * math.cos(i * math.pi / 12), z + 1.5 * math.sin(i * math.pi / 12))
                        for i in range(24)]
                side = max(ring, key=lambda pt: min(math.dist(pt, p) for p in neighbours))
                if any(math.dist(side, p) < 3.8 for p in neighbours):
                    return FAILED
                adjusted = True
                previous = None
                self.goto_no_chest_detour(Waypoint(side, height=target.height, threshold=.35, speed='walk', timeout=6.))
                continue
            if len(rows) != 1:
                return FAILED
            row = rows[0]
            if (previous and math.dist(previous[0], fix.position) <= .3
                    and math.dist(previous[1], row.center) <= 6):
                tapped = fix.position
                self.device.click(row.button)
                empty = Timer(.65, count=3)
            previous = (fix.position, row.center)
        return self._daily_opened(target) if rewarded else FAILED

    def closed_chest_reopen(self, plane, position, indicators):
        """
        The HUD shows a closed chest close by that the record says is taken: only a chest never opened shows one, so
        the entry is wrong (12-22 13:15: the chest of challenge 10307, done in the record, 5 m from a daily spot).
        Take it back, the task of the chest goes there again.
        """
        record = getattr(self, '_active_route_record', None)
        if record is None:
            return
        for indicator in indicators:
            metres = indicator.distance
            if not metres or metres > self.CLOSED_CHEST_RANGE:
                continue
            near = {key: spot for key, spot in _once_chests(plane)
                    if abs(math.dist(position, spot) - metres) <= self.CLOSED_CHEST_MARGIN}
            if len(near) != 1:
                continue
            key = next(iter(near))
            if record.entries.get(key, {}).get('status') == 'done':
                logger.warning(f'Closed chest {metres}m away belongs to {key}, done in the record: open again')
                record.entries.pop(key)

    def _daily_opened(self, target):
        self.chest_count += 1
        logger.info(f'Daily chest {target.key}: opened')
        return DONE

    def is_world_combat(self):
        # Keep sprinting/flying past road mobs during chest travel; guarded chests fight explicitly upon arrival.
        return False

    def handle_walk_combat(self):
        from tasks.map.control.state import NavState

        return NavState.handle_walk_combat(self)

    def chest_stop(self, stop):
        tgt = getattr(stop, 'target', None)
        if tgt is not None and getattr(tgt, 'plane', 0):
            sig = (int(tgt.plane), int(getattr(tgt, 'region', 0) or 0))
            if getattr(self, '_last_chest_scan_sig', None) != sig:
                self._last_chest_scan_sig = sig
                try:
                    from tasks.explore.region_plan import update_live_scanning_region

                    update_live_scanning_region(
                        getattr(self, 'config', None),
                        getattr(self, '_active_chest_record', None),
                        plane=sig[0],
                        region_id=sig[1],
                        category='chest',
                    )
                except Exception:
                    pass
        # An empty daily spot is no opened chest: chest_open() would take it for one opened before
        if self.daily_only or (tgt is not None and chest_group(tgt)[0]):
            return self._daily_stop(stop)
        return self.chest_open(stop)

    def on_route_stop_done(self, stop, record=None):
        super().on_route_stop_done(stop, record=record)
        if record is not None and stop.target is not None:
            self.daily_group_close(stop.target, record)

    def daily_group_close(self, target, record):
        """
        The server fills a fixed number of the spots of a group each day: once that many are opened, the others are
        empty until the reset and not worth the walk.
        """
        quantity, spots = chest_group(target)
        if not quantity:
            return
        now = time.time()
        today = next_daily_reset(now) - 86400
        entries = [record.entries.get(spot.key, {}) for spot in spots]
        opened = sum(entry.get('status') == 'done' and entry['time'] >= today for entry in entries)
        if opened < quantity:
            return
        left = record.filter(spots, now)
        for spot in left:
            record.skipped(spot, now, seen=False)
        if left:
            logger.info(f'Daily chests: {opened} of {quantity} opened in this group, {len(left)} spots left out')

    def chest_flight_enabled(self, plane):
        """
        Whether 3D aerial chest harvesting should unlock high-altitude / cross-terrain one-time chests on `plane`.
        Requires regional flight allowed and not a stamina-bound glider; active once no-stamina flight is confirmed
        (`nav_fly_has_stamina is False`) or during an explicit aerial pass (`_chest_aerial_pass`).
        """
        if not self.nav_fly_plane_allowed(plane=plane):
            return False
        if self.nav_fly_has_stamina is True:
            return False
        return self.nav_fly_has_stamina is False or self._chest_aerial_pass

    def _chest_region_options(self):
        cfg = getattr(getattr(self, 'config', None), 'Chest', None)
        if cfg is None:
            return 'auto', None
        return getattr(cfg, 'RegionMode', 'auto') or 'auto', getattr(cfg, 'Regions', None)

    def _onetime_candidates(self, plane, record, region_mode, regions):
        from tasks.explore.region_plan import filter_targets_by_regions

        gates = self.nav_gates_closed(plane)
        story_ids = story_object_ids(plane)
        raw_chests = [t for t in select_targets(plane, categories=['chest']) if t.object_id not in story_ids]
        if regions is not None or region_mode is not None:
            raw_chests = filter_targets_by_regions(
                plane, raw_chests, region_mode=region_mode or 'auto', configured_regions=regions
            )
        candidates = [t for t in record.filter(raw_chests)
                      if not any(g.covers(*t.position) for g in gates)]
        # Also sweep any unopened first-kill Golden Chests (`spawner=50103`) belonging to bosses
        # ALREADY defeated (`status == 'done'`), recovering any missed boss chests without visiting
        # undefeated bosses that are merely cooling down from `failed`/`skipped`!
        defeated_boss_ids = {
            bt.ref for bt in boss_targets(plane)
            if record.entries.get(bt.key, {}).get('status') == 'done'
        }
        if defeated_boss_ids:
            missed_boss_chests = [
                ct for ct in record.filter(boss_chest_targets(plane))
                if ct.ref in defeated_boss_ids and not any(g.covers(*ct.position) for g in gates)
            ]
            if regions is not None or region_mode is not None:
                missed_boss_chests = filter_targets_by_regions(
                    plane, missed_boss_chests, region_mode=region_mode or 'auto', configured_regions=regions
                )
            candidates = missed_boss_chests + candidates
        return candidates

    def _daily_candidates(self, plane, region_mode, regions):
        from tasks.explore.region_plan import filter_targets_by_regions

        daily = filter_targets_by_regions(
            plane, reborn_chest_targets(plane), region_mode=region_mode or 'auto', configured_regions=regions
        )
        gates = self.nav_gates_closed(plane)
        return [t for t in daily if not any(g.covers(*t.position) for g in gates)]

    def chest_targets(
        self,
        plane,
        record,
        allow_flight=None,
        include_reborn=None,
        region_mode=None,
        regions=None,
        full_ground=False,
    ):
        """
        Returns:
            list[RouteTarget]: With DailyOnly, check daily spawns regardless of weekly or one-time progress.
                Otherwise, add daily spots to one-time chests on full sweeps or as a weekly fallback.
                Both modes honour closed gates, selected regions, and flight restrictions.
        """
        if allow_flight is None:
            allow_flight = self.chest_flight_enabled(plane)
        teleports = self.world_teleports(plane)
        candidates = [] if self.daily_only else self._onetime_candidates(plane, record, region_mode, regions)
        if self.daily_only or include_reborn is True or (include_reborn is None and not candidates):
            candidates.extend(record.filter(self._daily_candidates(plane, region_mode, regions)))
        if allow_flight:
            targets = candidates
        elif full_ground:
            # O(1) 3D NavMesh / WalkGrid connected-component reachability (<20 ms vs O(N*M) A* grid walks)
            heights = node_heights(plane)
            walk = load_walk(plane)
            u_tps = usable_teleports(plane, teleports)
            if not u_tps:
                targets = []
            elif walk is None:
                targets = [
                    t for t in candidates
                    if reachable(t, u_tps, heights, limit=CHEST_HEIGHT_LIMIT_FULL)
                    and min(math.dist(tp.landing, t.position) for tp in u_tps) <= CHEST_WALK_FULL
                ]
            else:
                pts = [tp.landing for tp in u_tps] + [t.position for t in candidates]
                reach = _Reach(walk, pts)
                n_tp = len(u_tps)
                targets = [
                    t for idx, t in enumerate(candidates)
                    if reachable(t, u_tps, heights, limit=CHEST_HEIGHT_LIMIT_FULL)
                    and any(
                        math.dist(u_tps[ti].landing, t.position) <= CHEST_WALK_FULL
                        and reach.joined_pair(ti, n_tp + idx)
                        for ti in range(n_tp)
                    )
                ]
        else:
            heights = node_heights(plane)
            walk = load_walk(plane)
            roads = load_roads(plane) if walk is not None else None
            targets = [
                t for t in candidates
                if reachable(t, teleports, heights)
                and chest_walk(t, teleports, walk, roads) <= OFFROAD * CHEST_WALK
            ]
        mode = '3d-flight' if allow_flight else ('ground-full' if full_ground else 'ground')
        logger.attr('ChestTargets', f'{MapPlane.find(plane).cn} ({mode}): {len(targets)}')
        return targets

    def route_fallback(self, teleport, position):
        """
        When a leg's teleport turns out locked: in quick 10/week mode keep `FALLBACK_METRES = 0`; in full-ground
        sweep mode allow NavMesh fallback up to `CHEST_FALLBACK_FULL`; when 3D flight is active on the plane,
        fall back to the nearest unlocked landing within `FLY_MAX_DIST` clear of closed world gates.
        """
        plane = teleport.arrival_plane
        if not self.chest_flight_enabled(plane):
            if self._chest_full_ground:
                prev_m, prev_o = self.FALLBACK_METRES, getattr(self, 'FALLBACK_OFFROAD', 200.)
                self.FALLBACK_METRES = CHEST_FALLBACK_FULL
                self.FALLBACK_OFFROAD = max(prev_o, 350.)
                try:
                    return super().route_fallback(teleport, position)
                finally:
                    self.FALLBACK_METRES = prev_m
                    self.FALLBACK_OFFROAD = prev_o
            return super().route_fallback(teleport, position)
        from tasks.map.bigmap.bigmap import nearest_teleport
        tried = set()
        while 1:
            candidate = nearest_teleport(plane, position, exclude=self.teleport_locked | tried)
            if candidate is None:
                logger.warning(f'No activated teleport on {MapPlane.find(plane).cn}')
                return None
            dist = math.dist(candidate.landing, position)
            max_dist = self._fly_max_dist() if hasattr(self, '_fly_max_dist') else self.FLY_MAX_DIST
            if dist > max_dist:
                logger.info(f'Leg of {teleport.cn} skipped: nearest landing {candidate.cn} is {dist:.0f} m away')
                return False
            if not self.nav_flight_clear_of_gates(plane.id, candidate.landing, position):
                logger.info(f'Leg of {teleport.cn} skipped: aerial path from {candidate.cn} crosses a closed gate')
                tried.add(candidate)
                continue
            if self.teleport(candidate):
                return candidate
            tried.add(candidate)

    def chest_plane_guarded(self, plane, record, limit, region_mode='auto', regions=None) -> int:
        """
        Sweep open-world monster-guarded, enemy-camp, cage, wind, and sacred field chests
        (`GUARDED_CHEST_CHALLENGE_TYPES`: 102 field chests across `新芽山谷` & `弗利斯城邦`).
        """
        pid = MapPlane.find(plane).id
        if pid not in (100000, 101000) or (limit is not None and limit.reached()):
            return 0
        from tasks.explore.minigames.runner import WorldMinigames

        mg = WorldMinigames(config=self.config, device=self.device)
        mg.teleports_activated = set(self.teleports_activated)
        mg.teleport_locked = set(self.teleport_locked)
        mg.nav_fly_has_stamina = self.nav_fly_has_stamina
        mg._nav_fly_plane_locked = set(self._fly_plane_locked_set())
        mg._nav_fly_plane_confirmed = set(self._fly_plane_confirmed_set())
        mg.sweep_minigame_types(
            GUARDED_CHEST_CHALLENGE_TYPES,
            planes=(pid,),
            record=record,
            limit=limit,
            region_mode=region_mode,
            regions=regions,
        )
        self.teleports_activated |= mg.teleports_activated
        self.teleport_locked |= mg.teleport_locked
        self.teleport_locked -= self.teleports_activated
        if mg.chest_count > 0:
            self.chest_count += mg.chest_count
        return mg.chest_count

    def chest_plane(self, plane, record, need, limit, region_mode=None, regions=None):
        """
        Open chests on a plane until this run has opened `need`, ordered by intelligent sub-region priority
        (`RegionMode='auto'`) or explicit user sub-region selection (`RegionMode='custom'`).
        """
        from tasks.explore.region_plan import (
            ExplorePanelStore,
            active_focus_text,
            build_region_plan,
            group_targets_by_decisions,
            log_region_plan,
            sync_explore_dashboard,
        )

        pid = MapPlane.find(plane).id
        teleports = self.world_teleports(plane)
        if not teleports:
            return
        cfg_mode, cfg_regions = self._chest_region_options()
        eff_mode = cfg_mode if region_mode is None else region_mode
        eff_regions = cfg_regions if regions is None else regions
        panel_store = ExplorePanelStore.for_config(getattr(self, 'config', None))
        open_all_mode = need > 100
        inc_reborn = True if open_all_mode else None
        attempted_keys = set()

        def _tracked_stop(stop):
            if getattr(stop, 'target', None) is not None:
                attempted_keys.add(stop.target.key)
            return self.chest_stop(stop)

        def _run_pass(allow_flight, full_ground=False):
            last_run = None
            max_subpasses = 3 if open_all_mode else 1
            for _sub in range(max_subpasses):
                if self.chest_count >= need or limit.reached():
                    break
                all_targets = self.chest_targets(
                    plane,
                    record,
                    allow_flight=allow_flight,
                    include_reborn=inc_reborn,
                    region_mode=eff_mode,
                    regions=eff_regions,
                    full_ground=full_ground,
                )
                targets = [t for t in all_targets if t.key not in attempted_keys]
                decisions = build_region_plan(
                    plane, targets, panel_store=panel_store, region_mode=eff_mode, configured_regions=eff_regions
                )
                log_region_plan('Chest', plane, decisions, region_mode=eff_mode)
                if not targets:
                    break
                sync_explore_dashboard(
                    getattr(self, 'config', None), record, panel_store=panel_store,
                    focus_text=active_focus_text(plane, decisions),
                )
                ordered_legs = []
                unreachable = []
                buckets = group_targets_by_decisions(plane, targets, decisions)
                if allow_flight:
                    aerial_tps = self.world_open_sky_teleports(plane, teleports)
                    walk_mesh = None
                    for _dec, reg_targets in buckets:
                        open_air = [t for t in reg_targets if not self.nav_has_roof_above(plane, t.position, t.height)]
                        covered = [t for t in reg_targets if self.nav_has_roof_above(plane, t.position, t.height)]
                        if open_air:
                            p_open = plan_route(open_air, aerial_tps, plane=plane, walk=False, roads=False)
                            ordered_legs.extend(sorted(p_open.legs, key=_leg_density, reverse=True))
                            unreachable.extend(p_open.unreachable)
                        if covered:
                            if walk_mesh is None:
                                walk_mesh = self.nav_walk(plane)
                            p_cov = plan_route(covered, teleports, plane=plane, walk=walk_mesh)
                            ordered_legs.extend(sorted(p_cov.legs, key=_leg_density, reverse=True))
                            unreachable.extend(p_cov.unreachable)
                else:
                    for _dec, reg_targets in buckets:
                        p_reg = plan_route(reg_targets, teleports, plane=plane)
                        ordered_legs.extend(sorted(p_reg.legs, key=_leg_density, reverse=True))
                        unreachable.extend(p_reg.unreachable)
                kept, total_t = [], 0
                max_keep = need - self.chest_count + CHEST_SPARE
                for leg in ordered_legs:
                    if total_t >= max_keep:
                        break
                    kept.append(leg)
                    total_t += len(leg.targets)
                plan = RoutePlan(plane=plane, legs=kept, unreachable=unreachable)
                if not plan.legs:
                    break
                prev_aerial = self._chest_aerial_pass
                prev_full_g = self._chest_full_ground
                self._chest_aerial_pass = allow_flight
                self._chest_full_ground = bool(full_ground and not allow_flight)
                before_tried = len(attempted_keys)
                try:
                    def _enough():
                        if self.chest_count >= need:
                            return True
                        if allow_flight and (not self.nav_fly_plane_allowed(plane=plane)
                                             or self.nav_fly_has_stamina is True):
                            logger.info(
                                f'Chest aerial pass on {MapPlane.find(plane).cn}: flight unavailable, stopping'
                            )
                            return True
                        return False

                    last_run = self.route_run(plan, _tracked_stop, record=record, deadline=limit, enough=_enough)
                finally:
                    self._chest_aerial_pass = prev_aerial
                    self._chest_full_ground = prev_full_g
                if not isinstance(last_run, RouteRun):
                    break
                if len(attempted_keys) <= before_tried:
                    break
                if getattr(last_run, 'aborted', None) in ('enough', 'time', 'teleports', 'failures'):
                    break
            return last_run

        prefer_flight = pid != 200000 and (
            self.chest_flight_enabled(plane)
            or (
                (bool(self.config.Chest.AllOneTime) or int(self.config.Chest.WeeklyTarget) <= 0 or need > 10)
                and self.nav_fly_plane_allowed(plane=plane)
                and self.nav_fly_has_stamina is not True
            )
        )
        if prefer_flight:
            run = _run_pass(allow_flight=True)
            if run is not None:
                logger.info(f'Chests on {MapPlane.find(plane).cn}: {run}')
            if (
                self.chest_count < need
                and not limit.reached()
                and (getattr(run, 'aborted', None) == 'enough' or not self.chest_flight_enabled(plane))
            ):
                run_g = _run_pass(allow_flight=False, full_ground=open_all_mode)
                if run_g is not None:
                    logger.info(f'Chests on {MapPlane.find(plane).cn} (ground fallback): {run_g}')
        else:
            run = _run_pass(allow_flight=False, full_ground=open_all_mode)
            if run is not None:
                logger.info(f'Chests on {MapPlane.find(plane).cn} (ground): {run}')
            if (
                pid != 200000
                and self.chest_count < need
                and not limit.reached()
                and self.nav_fly_plane_allowed(plane=plane)
                and self.nav_fly_has_stamina is not True
            ):
                run2 = _run_pass(allow_flight=True)
                if run2 is not None:
                    logger.info(f'Chests on {MapPlane.find(plane).cn} (3d-flight): {run2}')

        if (open_all_mode and not self.daily_only and self.chest_count < need and not limit.reached()
                and pid in (100000, 101000)):
            self.chest_plane_guarded(plane, record, limit, region_mode=eff_mode, regions=eff_regions)

    def _guarded_chest_candidates(self, plane, region_mode='auto', regions=None):
        pid = MapPlane.find(plane).id
        if pid not in (100000, 101000):
            return []
        from tasks.explore.minigames.data import minigame_targets
        from tasks.explore.region_plan import filter_targets_by_regions

        raw = minigame_targets(pid, types=GUARDED_CHEST_CHALLENGE_TYPES)
        if regions is not None or region_mode is not None:
            raw = filter_targets_by_regions(pid, raw, region_mode=region_mode or 'auto', configured_regions=regions)
        gates = self.nav_gates_closed(pid)
        return [t for t in raw if not any(g.covers(*t.position) for g in gates)]

    def has_remaining_onetime_chests(self, record) -> bool:
        """
        Whether any active plane/sub-region still has available (non-cooldown) one-time field chests,
        unopened golden chests from defeated world bosses, or guarded/camp/sacred field chests.
        """
        from tasks.explore.region_plan import resolve_active_planes

        region_mode, regions = self._chest_region_options()
        active_planes = resolve_active_planes(
            self.config.Chest.Planes,
            region_mode=region_mode,
            configured_regions=regions,
            allowed_planes=CHEST_PLANES,
        )
        for plane in active_planes:
            if plane not in CHEST_PLANES:
                continue
            allow_fly = (
                plane != 200000
                and self.nav_fly_plane_allowed(plane=plane)
                and self.nav_fly_has_stamina is not True
            )
            if self.chest_targets(
                plane,
                record,
                allow_flight=allow_fly,
                include_reborn=False,
                region_mode=region_mode,
                regions=regions,
                full_ground=not allow_fly,
            ):
                return True
            if plane in (100000, 101000):
                guarded = record.filter(
                    self._guarded_chest_candidates(plane, region_mode=region_mode, regions=regions)
                )
                if guarded:
                    return True
        return False

    def next_cooldown_chest_minutes(self, record, now=None) -> int:
        """
        When all remaining one-time / guarded chests are temporarily cooling down (`FAILED_RETRY = 30 min`),
        return minutes until the earliest retry before the next 04:00 daily reset (`0` if none).
        """
        from tasks.explore.region_plan import filter_targets_by_regions, resolve_active_planes

        now_ts = time.time() if now is None else float(now)
        reset_ts = next_daily_reset(now_ts)
        region_mode, regions = self._chest_region_options()
        active_planes = resolve_active_planes(
            self.config.Chest.Planes,
            region_mode=region_mode,
            configured_regions=regions,
            allowed_planes=CHEST_PLANES,
        )
        earliest = None
        for plane in active_planes:
            if plane not in CHEST_PLANES:
                continue
            if self.daily_only:
                pool = self._daily_candidates(plane, region_mode, regions)
            else:
                story_ids = story_object_ids(plane)
                raw = [t for t in select_targets(plane, categories=['chest']) if t.object_id not in story_ids]
                if regions is not None or region_mode is not None:
                    raw = filter_targets_by_regions(
                        plane, raw, region_mode=region_mode or 'auto', configured_regions=regions
                    )
                pool = list(raw) + self._guarded_chest_candidates(plane, region_mode=region_mode, regions=regions)
            for t in pool:
                ent = record.entries.get(t.key)
                if not isinstance(ent, dict) or ent.get('status') not in ('failed', 'skipped'):
                    continue
                until = ent.get('until')
                if isinstance(until, (int, float)) and now_ts < float(until) < reset_ts:
                    earliest = float(until) if earliest is None else min(earliest, float(until))
        if earliest is None:
            return 0
        return max(1, min(int(math.ceil((earliest - now_ts) / 60.0)), 60))

    @alasio_task('Chest')
    def run(self):
        from tasks.explore.panel import reconcile_from_panel_store
        from tasks.explore.region_plan import (
            ExplorePanelStore,
            resolve_active_planes,
            sync_explore_dashboard,
            update_live_scanning_region,
        )
        from tasks.explore.reset import consume_pending_region_reset

        weekly_cfg = int(self.config.Chest.WeeklyTarget)
        daily = self.daily_only
        reset_at = next_daily_reset(time.time()) if daily else None
        open_all = daily or bool(self.config.Chest.AllOneTime) or weekly_cfg <= 0
        region_mode, regions = self._chest_region_options()
        active_planes = resolve_active_planes(
            self.config.Chest.Planes,
            region_mode=region_mode,
            configured_regions=regions,
            allowed_planes=CHEST_PLANES,
            panel_store=ExplorePanelStore.for_config(self.config),
        )
        current, total = 0, 0
        target = weekly_cfg
        if not open_all:
            current, total = self.chest_weekly_progress()
            logger.attr('ChestWeekly', f'{current}/{target}')
            if total > 0 and target <= total and current >= target:
                logger.info('Chests of the week done')
                self.ui_goto_main()
                self.config.task_delay(server_update='weekday1-04:00')
                return

        if open_all:
            need = 999999
        elif total > 0 and target <= total:
            need = max(target - current, 0)
        else:
            need = max(target - min(current, total or current), 1)
        record = RouteRecord.for_config(self.config.config_name)
        panel_store = ExplorePanelStore.for_config(self.config)
        consume_pending_region_reset(self.config, record, task_name='Chest', scope='daily_chest' if daily else 'chest')
        if not daily and panel_store is not None:
            reconcile_from_panel_store(record, panel_store, planes=active_planes, reopen_chest_on_sub100=True)
        teleports = self.world_teleports_load()
        limit = TurnLimit(self.config, self.config.Chest.TimeLimit * 60).start()
        self.chest_count = 0
        self._active_chest_record = record
        previous_detours = self.WORLD_CHESTS
        if daily:
            self.WORLD_CHESTS = False
            logger.info('Chest: daily respawns only')
        try:
            for plane in active_planes:
                if self.chest_count >= need or limit.reached():
                    break
                if plane not in CHEST_PLANES:
                    continue
                if daily and not record.filter(self._daily_candidates(plane, region_mode, regions)):
                    continue
                if not self.bigmap_plane_set(plane):
                    logger.warning(f'Chest: {MapPlane.find(plane).cn} is not reachable yet')
                    continue
                self.chest_plane(plane, record, need, limit)
        finally:
            self.WORLD_CHESTS = previous_detours
            self._active_chest_record = None
            record.save()
            self.world_teleports_save(teleports)
            update_live_scanning_region(getattr(self, 'config', None), record, panel_store=panel_store, idle=True)
            sync_explore_dashboard(getattr(self, 'config', None), record, panel_store=panel_store)
        logger.attr('ChestOpened', self.chest_count)

        if not open_all:
            current, total = self.chest_weekly_progress()
        self.ui_goto_main()
        self.config.task_call('DailyQuest')
        self.config.task_call('BattlePass')
        if open_all:
            if daily:
                # Empty locations checked before 04:00 may have respawned during this sweep.
                resume = (limit.reached() or self.chest_count > 0 or time.time() >= reset_at) and any(
                    record.filter(self._daily_candidates(plane, region_mode, regions)) for plane in active_planes
                )
            else:
                # The daily spots are part of a full sweep, out of time is not done with them
                resume = (limit.reached() or self.chest_count > 0) and (
                    self.has_remaining_onetime_chests(record) or any(
                        record.filter(self._daily_candidates(plane, region_mode, regions)) for plane in active_planes)
                )
            if resume:
                logger.info('Chest: unchecked field chests remain, they are opened in the next turn')
                turn_delay(self.config, more=True)
            else:
                retry_min = self.next_cooldown_chest_minutes(record)
                if retry_min > 0:
                    logger.info(f'Chest: remaining chests cooling down, retrying in {retry_min} min')
                    self.config.task_delay(minute=retry_min)
                else:
                    self.config.task_delay(server_update=True)
        elif (total > 0 and target <= total and current >= target) or self.chest_count >= need:
            self.config.task_delay(server_update='weekday1-04:00')
        else:
            # Out of chests or time for today, try again tomorrow
            self.config.task_delay(server_update=True)
