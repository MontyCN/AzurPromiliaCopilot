"""
KiboCatch: the daily 星结1只奇波 and the weekly 星结10只 / battle pass 星结20只, by catching wild kibo in the open
world.

Where: the game data has no spawn table for wild kibo (the scene placements carry no respawn rule or condition, the
server decides what stands where), and most placements are empty on most days (production 12-07..16: a kibo in
sight at 21 % of 348 spot visits; 夏露露村, the densest data, 4 of 49). So the spots are the data's placements grouped
within 200 m of the landings (tasks/kibo/target.py), ranked by APC's own visit log: the share of visits that found
a kibo, a day off after a catch there (KiboSpotLog.value). The route planner orders them in legs, the navigator runs
them; a kibo plate seen on the way while on foot stops the walk and is caught there (is_kibo_on_way).

When: the week's target is spread over the days left (week_days_left), a run lasts at most TimeLimit minutes and
comes back 4 hours later when the day's share is not caught yet.
"""
import math
import time
from contextlib import contextmanager
from datetime import datetime

from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import Timer
from alasio.logger import logger

from module.base.server_day import server_date
from module.turns import TurnLimit, time_up
from tasks.codex.record import CodexRecord
from tasks.combat.boss_catch import BossCatchMixin
from tasks.combat.enemy import enemy_bars
from tasks.combat.field import FIGHT_LOCKON, FieldCombat, FieldWorldGuard
from tasks.daily.calls import quests_call
from tasks.home.cards import needs_card_crafting
from tasks.kibo.catch import CROSSHAIR, KNOCK_OUTS, KiboCatchUI, wild_fly_sweep
from tasks.kibo.collect import KiboCollectMixin
from tasks.kibo.farm import (
    KiboFarmMixin, PLATELESS_SPECIES, farm_rotation, load_planner_catch_queue, planner_queue_caught)
from tasks.kibo.plate import guard_plates, has_label, kibo_level_plates, kibo_plates_fast
from tasks.kibo.hunt import missing_species
from tasks.kibo.keywords import KiboSpecies
from tasks.kibo.shiny import is_kibo_name, plate_name
from tasks.kibo.stock import CardStockRecord
from tasks.kibo.target import KIBO_PLANES, SPOT_PRIOR, KiboSpotLog, kibo_spots, target_species
from tasks.map.resource.resource import angle_diff
from tasks.map.route.planner import plan_route
from tasks.map.route.record import RouteRecord
from tasks.map.route.target import RouteTarget
from tasks.map.world.world import DONE, FAILED, World
from tasks.trial.level import MapLevel, map_level_species

# A leg walks at most this far from its landing point
LEG_LENGTH = 300.
# Seconds of a teleport and of the look around at a spot, to rank the legs by kibo per minute
TELEPORT_SECONDS = 20.
SPOT_SECONDS = 60.
# Kibo caught at one spot before going on, a spot rarely has more in reach
SPOT_CATCHES = 3
# Kibo tried at one spot, caught or not
SPOT_TRIES = 4
# Looks round for a name plate at a spot: a view shows the plates of KIBO_VIEW degrees, five make the circle. More, up
# to KIBO_LOOKS, if the view turned less than asked
KIBO_VIEW = 82
KIBO_LOOK_STEP = 72
KIBO_LOOKS = 7
# Taps on the lock button until the view is free, and seconds each has to show
LOCK_OFF_TAPS = 3
LOCK_OFF_SECONDS = 2
# Steps towards a kibo before star-link, each a run of ~2.5 m while its plate is high on the screen (far), then a
# short walk that turns the character to it
KIBO_APPROACH_STEPS = 4
KIBO_APPROACH_SECONDS = 0.6
KIBO_FACE_SECONDS = 0.15
# A plate whose icon is above this screen y belongs to a kibo still >~9 m away; approach closer before star-link.
# Note: floating plates of ~1.3-1.8 m tall wild kibos (`猪古力`, `红宝虫`, `迅狼`, `霜刃狼`) project at y=250..310
# even at 5-8 m (ideal Star-link throw range); setting this to 320 caused 4 blind runs (~13.5 m) past every kibo.
KIBO_FAR_Y = 250
# Focal length of the camera in px (FOV 60 degrees over 720 px, PetCatchCameraConfig): screen x -> bearing
FOCAL_PX = 623.5
# Hours before the next try when the run's time is up or the kibo near the teleports ran out
RETRY_HOURS = 4
# A spot of a species the codex lacks weighs this many kibo in the order of the legs
MISSING_WEIGHT = 2
# Seconds between two looks for kibo plates on the frames of a walk (the navigator screenshots every ~0.3 s)
WAY_LOOK = 0.6
# A kibo met on the way that was not caught: plates seen within this many metres of where the character stood are
# left alone for WAY_FORGET seconds (it got away, or it is out of reach)
WAY_SKIP_METRES = 30.
WAY_FORGET = 900
# CodexHunt: the map and the level that adds species to it
CODEX_HUNT_LEVEL = (100000, 2)
# Farm mode: seconds a run waits for a respawn before it hands the device back, minutes between runs at the most,
# minutes before a run after the cards ran out (HomeProduce makes more)
FARM_MAX_WAIT = 150.
FARM_RUN_GAP = 10
FARM_NO_CARD_MINUTES = 60


def week_days_left(now=None):
    """
    Returns:
        int: Server days left in the week, today included: 7 on Monday after 04:00, 1 on Sunday (until Monday 04:00)
    """
    return 7 - server_date(now).weekday()


class KiboHuntOver(Exception):
    """Enough kibo caught, or no card left to throw: the route stops"""
    pass


class KiboCatch(
    BossCatchMixin, KiboCollectMixin, KiboFarmMixin, FieldWorldGuard, FieldCombat, World, MapLevel, KiboCatchUI
):
    # Stand in the middle of a spot, star-link reaches 26 m around; blocked on the way this close is close enough
    STOP_THRESHOLD = 5.
    STOP_BLOCKED = 12.
    # A kibo of the data may have been caught by the player, or wander off: many misses in a row are normal
    FAILURES_IN_ROW = 15

    # Kibo to catch in this run, caught so far, and if cards ran out or box filled
    kibo_need = 0
    kibo_caught = 0
    kibo_no_card = False
    kibo_boss_no_card = False
    kibo_card_unreadable = False
    kibo_box_full = False
    kibo_record: RouteRecord = None
    # If the follower kibo was out before the hunt put it away, None before the first spot
    kibo_follower_was_out = None
    kibo_log: KiboSpotLog = None
    # The plate kibo_look() turned to, None if none
    kibo_sighted_plate = None
    _kibo_card_min_by_plane = None
    # Kibo met on the way: 'catch' stops the walk and catches, 'observe' only writes them in the log, '' off.
    # kibo_hunt() turns it to 'catch' while it runs, the farm modes walk to their own targets
    kibo_on_way = ''
    # TurnLimit, no new spot is started once it is reached, None for no limit
    kibo_hunt_deadline = None
    # Spots farther than this from every landing point are left out, metres. 200 (not target.KIBO_RADIUS 80): the
    # navigator flies the legs, the visit log ranks the spots, and the 80 m ring held few spots with kibo
    kibo_radius = 200.

    def kibo_missing(self):
        """
        Returns:
            int: Kibo still to catch for the daily and the weekly target
        """
        self.config.KiboCaughtToday.update()
        self.config.KiboCaughtWeek.update()
        today = self.config.KiboCaughtToday.Value
        week = self.config.KiboCaughtWeek.Value
        weekly = self.config.KiboCatch.WeeklyTarget
        # The week's catches spread over the days left: a few each day instead of hours on one day
        days = week_days_left()
        share = -(-max(weekly - (week - today), 0) // days) - today
        need = max(self.config.KiboCatch.DailyTarget - today, min(share, weekly - week), 0)
        logger.attr('KiboCaught', f'today {today}, week {week}, {days} days left, need {need}')
        return need

    def kibo_species(self):
        """
        Returns:
            list[KiboSpecies] | None: The species to hunt, None for any
        """
        species = self.config.KiboCatch.Species
        if species == 'any':
            return None
        return [KiboSpecies.find(species)]

    def kibo_codex_missing(self):
        """
        Returns:
            set[int]: KiboSpecies ids the codex lacks, or known to be never star-linked
        """
        return {s.id for s in missing_species(CodexRecord.for_config(self.config), self.kibo_catch_record())}

    def kibo_plans(self, record, need):
        """
        Args:
            record (RouteRecord):
            need (int): Kibo to catch, the plan takes a few spots more than that per map

        Returns:
            list[RoutePlan]: One per map in the order of KIBO_PLANES, the legs with the most kibo per minute first
        """
        species = self.kibo_species()
        log = self.kibo_log
        # Any species counts for the quests; one the codex lacks or that was never star-linked also
        # moves the codex, 探索度 and 奇波侦查队, its spots first
        missing = set()
        if species is None:
            missing = self.kibo_codex_missing()

        def value(leg):
            kibo = sum((log.value(t) if log is not None else SPOT_PRIOR) * (MISSING_WEIGHT if t.ref in missing else 1)
                       for t in leg.targets)
            seconds = leg.length / 6 + TELEPORT_SECONDS + len(leg.targets) * SPOT_SECONDS
            return kibo / seconds

        plans = []
        for plane in KIBO_PLANES:
            teleports = self.world_teleports(plane)
            spots = kibo_spots(plane, teleports, species=species, radius=self.kibo_radius, log=log)
            if missing:
                spots.sort(key=lambda t: t.ref not in missing)
            spots = record.filter(spots)
            spots = spots[:max(need * 2, 8)]
            if not spots:
                continue
            plan = plan_route(spots, teleports, plane=plane, max_leg_length=LEG_LENGTH)
            plan.legs.sort(key=value, reverse=True)
            if plan.legs:
                plans.append(plan)
        logger.info(f'Kibo plans: {[(p.plane, p.legs[:3]) for p in plans]}')
        return plans

    @contextmanager
    def kibo_codex_level(self):
        """
        CodexHunt: 新芽山谷 at map level II for a hunt while the codex lacks a species the map only has from II on
        (12 species, world_difficulty_city addPet), the level it had afterwards, also on an error (MapLevel.
        map_level_hold; the restart after a crash puts it back too).

        Pages:
            in: Any
            out: page_bigmap when the level was changed and put back
        """
        if self.config.KiboCatch.CodexHunt is not True or self.kibo_species() is not None:
            yield
            return
        plane, level = CODEX_HUNT_LEVEL
        missing = self.kibo_codex_missing()
        wanted = missing & map_level_species(plane, level)
        if not wanted:
            logger.info('CodexHunt: the codex has every species of the higher map level')
            yield
            return
        logger.info(f'CodexHunt: {sorted(KiboSpecies.find(s).cn for s in wanted)} live from map level II on')
        with self.map_level_hold(plane, level):
            self.ui_goto_main()
            yield

    def kibo_caught_add(self, spot):
        self.kibo_caught += 1
        with self.config.batch_set():
            self.config.KiboCaughtToday.add()
            self.config.KiboCaughtWeek.add()
        if self.kibo_log is not None and spot is not None:
            self.kibo_log.add(spot)
            self.kibo_log.save()

    def kibo_seen_add(self, spot):
        # A kibo locked on and not caught: it lives here, the spot is worth another look
        if self.kibo_log is not None and spot is not None:
            self.kibo_log.add(spot, caught=False)
            self.kibo_log.save()

    def kibo_follower_away(self):
        """
        Put the follower kibo away for the hunt/boss catch: a big follower stands next to the character, hides
        nearby kibo (live 12-04: the 2 m wolf filled a third of the screen), and can finish off a weakened boss.
        Re-checks on every call because revives or teleports can auto-summon the follower back out.

        Pages:
            in: page_main
        """
        if hasattr(self.device, 'screenshot'):
            self.device.screenshot()
        state = self.follower_state()
        if self.kibo_follower_was_out is None:
            self.kibo_follower_was_out = state == 'out'
        if state == 'out':
            self.follower_set(False)

    def world_hud_interrupts(self):
        interrupts = super().world_hud_interrupts()
        if self.kibo_on_way:
            interrupts = interrupts + [(self.is_kibo_on_way, self.handle_kibo_on_way)]
        return interrupts

    @property
    def _kibo_way_state(self):
        state = self.__dict__.get('_kibo_way')
        if state is None:
            state = self.__dict__['_kibo_way'] = {'last': 0., 'skip': [], 'plates': [], 'seen': 0, 'tries': 0}
        return state

    def kibo_way_skip_add(self):
        state = self._kibo_way_state
        here = self.minimap.position
        if here is not None:
            state['skip'].append((self.minimap.plane, here, time.time()))

    def is_kibo_on_way(self):
        """
        A kibo name plate on a frame of the walk, not near a place where one got away lately.

        Returns:
            bool:
        """
        state = self._kibo_way_state
        now = time.time()
        if now - state['last'] < WAY_LOOK:
            return False
        state['last'] = now
        image = self.device.image
        if self.is_flying():
            # From the air the kibo is far below, gone from view by the time she has landed (live 12-17: 3 of 3)
            return False
        plates = [p for p in kibo_plates_fast(image) if has_label(image, p)]
        if not plates:
            return False
        plane, here = self.minimap.plane, self.minimap.position
        state['skip'] = [s for s in state['skip'] if now - s[2] < WAY_FORGET]
        if here is not None and any(s[0] == plane and math.dist(s[1], here) < WAY_SKIP_METRES for s in state['skip']):
            return False
        state['seen'] += 1
        result = getattr(self.minimap, 'result', None)
        camera = getattr(result, 'camera', None)
        state['bearing'] = None
        if camera is not None:
            plate = min(plates, key=lambda p: abs(p.body[0] - CROSSHAIR[0]))
            state['bearing'] = (camera + math.degrees(math.atan((plate.body[0] - CROSSHAIR[0]) / FOCAL_PX))) % 360
        logger.info(f'[KiboWay] {plane} {here} camera {camera} bearing {state["bearing"]}: {plates}')
        if self.kibo_on_way != 'catch':
            # Observed: the walk goes on, the same kibo is not written again for a while
            self.kibo_way_skip_add()
            return False
        state['plates'] = plates
        return True

    def handle_kibo_on_way(self):
        """
        A kibo seen on the way: catch it where the walk stopped, then the walk goes on.

        Returns:
            bool: True, handled
        """
        state = self._kibo_way_state
        state['tries'] += 1
        self.kibo_way_skip_add()
        special = self.field_special_kibo()
        if special is not None and not (special[0] == 'marker' and self.field_special_marker()):
            logger.warning('Kibo on the way next to a special kibo, leaving it')
            return True
        self.device.screenshot()
        if self.is_mounted():
            self.mount_set(False)
        if state.get('bearing') is not None:
            # Landing or stopping turned the view, look where the plate was
            self.camera_set(state['bearing'], threshold=15)
        result = self.kibo_try_here(spot=None)
        logger.info(f'[KiboWay] try: {result}')
        return True

    def kibo_lock_off(self):
        """
        Let go of a locked enemy: the view holds on to it, a look round saw seven times the same (live 12-23).

        Returns:
            bool: If nothing is locked any more
        """
        for _ in range(LOCK_OFF_TAPS):
            if not self.is_field_locked_on():
                return True
            self.field_tap(FIGHT_LOCKON)
            timer = Timer(LOCK_OFF_SECONDS).start()
            while self.is_field_locked_on(self.device.screenshot()) and not timer.reached():
                pass
        if self.is_field_locked_on():
            logger.warning('The lock on an enemy stays, the look round may not turn')
            return False
        return True

    def kibo_plates_wanted(self, wanted=None):
        """
        The name plates on the screen. A species never caught has none of the icons kibo_plates() goes by (live 12-23:
        at four camps of five the kibo stood there and none was seen).

        Args:
            wanted (callable): plate -> bool, None for every kibo

        Returns:
            list[KiboPlate]:
        """
        image = self.device.image
        # Without the 「Lv.N」 box a match is a leaf edge or a glow (live 12-20: 0.74 on a dark leaf at a camp)
        plates = [p for p in kibo_plates_fast(image) if has_label(image, p) and (wanted is None or wanted(p))]
        if plates:
            return plates
        return [p for p in kibo_level_plates(image)
                if is_kibo_name(plate_name(image, p)) and (wanted is None or wanted(p))]

    def kibo_look(self, wanted=None):
        """
        Turn the camera round in steps until the name plate of a kibo shows on the world HUD.

        Args:
            wanted (callable): plate -> bool, plates it refuses are passed over; None to take any

        Returns:
            float | None: World bearing of the kibo nearest to the middle of the screen, None if none in sight

        Pages:
            in: page_main
        """
        self.kibo_lock_off()
        # The first step is not measured yet, a bit less
        turned, last, ask = 0, None, KIBO_LOOK_STEP - 4
        for k in range(KIBO_LOOKS):
            if k:
                self.joystick.camera_rest()
            camera = self.minimap.update(self.device.screenshot()).camera
            if k:
                # What the view really turned: more views if it was less than asked, the next one closer if it was more
                step = max(angle_diff(camera, last), 0) if None not in (camera, last) else KIBO_LOOK_STEP
                turned += step
                ask = min(max(ask * KIBO_LOOK_STEP / max(step, 1), 55), 90)
            last = camera
            more = turned < 360 - KIBO_VIEW and k < KIBO_LOOKS - 1
            if more:
                # The search takes half a second, the view turns on meanwhile. What it finds is on this frame, and
                # kibo_approach() faces the kibo anyway
                self.joystick.camera_turn(ask)
            plates = self.kibo_plates_wanted(wanted)
            if not plates or camera is None:
                if not more:
                    break
                continue
            plate = min(plates, key=lambda p: abs(p.body[0] - CROSSHAIR[0]))
            bearing = (camera + math.degrees(math.atan((plate.body[0] - CROSSHAIR[0]) / FOCAL_PX))) % 360
            logger.info(f'Kibo in sight: {plate}, bearing {bearing:.0f}')
            self.kibo_sighted = {'plate_y': plate.icon[1], 'bearing': round(bearing)}
            self.kibo_sighted_plate = plate
            return bearing
        logger.info('No kibo in sight')
        self.kibo_sighted_plate = None
        return None

    @staticmethod
    def _kibo_approach_cap(plate_y):
        """
        Cap sprint steps (`~3.4 m` each) by initial plate elevation so mid-range kibos (`6-14 m`) are never
        overshot by 4 blind runs when their passive cyan plate vanishes or turns into an aggro HP bar.
        """
        if plate_y is None:
            return KIBO_APPROACH_STEPS
        if plate_y >= KIBO_FAR_Y:
            return 0
        if plate_y >= 205:
            return 1
        if plate_y >= 155:
            return 2
        return 3

    def kibo_approach(self, bearing, far=True, plate_y=None):
        """
        Close in on a kibo to ~5-9 m with it ahead, a few steps at a time: kibo walk about, a single long run ends
        beside or past them. Each step faces the kibo and looks for its plate again: a plate high on the screen is
        far, a run follows; a plate at/below `KIBO_FAR_Y` (`250`) is within ideal throw range, the approach ends.
        Stops immediately if the wild kibo aggros (`enemy_bars` appears) or a mid-range plate (`y >= 185`) vanishes
        so we never sprint past the target.
        The last step is a short walk that turns the character to the kibo, star-link mode opens facing it.

        Args:
            bearing (float): World bearing of the kibo when it was seen
            far (bool): If its plate was high on the screen when it was seen
            plate_y (int | float | None): Initial screen y of the spotted plate icon, used to cap max sprint steps

        Pages:
            in: page_main
            out: page_main
        """
        # The look round turns on while it searches
        self.joystick.camera_rest()
        steps = 0
        max_steps = self._kibo_approach_cap(plate_y) if far else 0
        last_y = plate_y
        for _ in range(max_steps):
            if not far:
                break
            result = self.minimap.update(self.device.screenshot())
            self.joystick.camera = result.camera if result.camera is not None else bearing
            with self.joystick:
                self.joystick.hold(bearing, KIBO_APPROACH_SECONDS, run=True)
            steps += 1
            self.camera_set(bearing, threshold=10)
            result = self.minimap.update(self.device.screenshot())
            if self._kibo_spot_has_aggro_bar():
                break
            level = self.kibo_sighted_plate is not None and self.kibo_sighted_plate.level
            plates = guard_plates(self.device.image) if level else kibo_plates_fast(self.device.image)
            if plates and result.camera is not None:
                plate = min(plates, key=lambda p: abs(p.body[0] - CROSSHAIR[0]))
                bearing = (result.camera + math.degrees(math.atan((plate.body[0] - CROSSHAIR[0]) / FOCAL_PX))) % 360
                last_y = plate.icon[1]
                far = last_y < KIBO_FAR_Y
            elif last_y is not None and last_y >= 185:
                # Plate was already mid-range before this 3.4 m run and disappeared: stop before overshooting
                break
        # Always align camera to the final `bearing` (even when `steps > 0` updated `bearing` on the last look),
        # because Star-link mode aims along the camera direction rather than character facing direction.
        self.camera_set(bearing, threshold=10)
        logger.info(f'Kibo approach: {steps} runs, then a turn to {bearing:.0f}')
        result = self.minimap.update(self.device.screenshot())
        self.joystick.camera = result.camera if result.camera is not None else bearing
        with self.joystick:
            self.joystick.hold(bearing, KIBO_FACE_SECONDS, run=False)
        return steps

    def _kibo_spot_has_aggro_bar(self) -> bool:
        img = getattr(getattr(self, 'device', None), 'image', None)
        return img is not None and bool(enemy_bars(img))

    def _kibo_catch_plateless(self, min_idx: int = 0) -> str:
        """
        Catch a `behaviorType == 2` plate-less wild kibo (55 species lacking `KIBO_PLATE_ICON`) or an
        aggroed wild kibo showing red `enemy_bars` instead of a passive cyan nameplate, using the same
        3-row `wild_fly_sweep` (`use_plates=False`) + 180-deg retry proven in `KiboFarmMixin`.
        """
        if hasattr(self.device, 'screenshot'):
            self.device.screenshot()
        if self._kibo_spot_has_aggro_bar() and hasattr(self, 'field_tap'):
            self.field_tap(FIGHT_LOCKON)
        self.kibo_sighted = None
        card = self.config.KiboCatch.Card
        reserve = self.config.KiboCatch.CardReserve
        extra = {'card_min_index': min_idx} if min_idx > 0 else {}
        res = self.catch(card=card, reserve=reserve, sweep=wild_fly_sweep, use_plates=False, **extra)
        if card == 'cheapest':
            min_idx = max(min_idx, int(getattr(self, 'last_card_min_index', 0) or 0))
        if res == 'none' and hasattr(self, 'joystick'):
            self.joystick.camera_turn(180)
            self.joystick.camera_rest()
            extra = {'card_min_index': min_idx} if min_idx > 0 else {}
            res = self.catch(card=card, reserve=reserve, sweep=wild_fly_sweep, use_plates=False, **extra)
        return res

    def kibo_stop(self, stop):
        """
        Route handler at a spot: find a kibo by its name plate (or via `wild_fly_sweep` for `PLATELESS_SPECIES`
        and aggroed wild kibos whose cyan plate turned into a red HP bar), run towards it, catch it; the next one.

        Returns:
            str: 'done' if a kibo was caught here, 'failed' if not

        Raises:
            KiboHuntOver: When enough kibo are caught, or no card is left above the reserve

        Pages:
            in: page_main, in the middle of the spot
            out: page_main
        """
        spot = stop.target
        kibo = target_species(spot) if spot is not None else None
        logger.hr(f'Kibo spot {kibo.cn if kibo else stop}', level=2)
        caught = self.kibo_try_here(spot)
        return DONE if caught else FAILED

    def kibo_here_target(self):
        """
        Returns:
            RouteTarget | None: Where the character stands as a target of the spot log, for a kibo met on the way
        """
        plane, here = self.minimap.plane, self.minimap.position
        if not plane or here is None:
            return None
        return RouteTarget(position=(round(here[0], 1), round(here[1], 1)), kind='kibo', object_id=0, spawner=0,
                           plane=plane)

    def kibo_try_here(self, spot):
        """
        Catch the kibo around where the character stands, up to SPOT_TRIES tries.

        Args:
            spot (RouteTarget | None): The spot of the route, None for a kibo met on the way

        Returns:
            int: Kibo caught here

        Raises:
            KiboHuntOver: When enough kibo are caught, or no card is left above the reserve
        """
        kibo = target_species(spot) if spot is not None else None
        on_way = spot is None
        if on_way:
            spot = self.kibo_here_target()
        plane = getattr(spot, 'plane', 0) if spot is not None else 0
        special = self.field_special_kibo()
        if special is not None and not (special[0] == 'marker' and self.field_special_marker()):
            # One known from the big map only, or left by the reaction the player set: its 40 m are left alone
            logger.warning('A special kibo is known near this spot, leaving it')
            return 0
        self.kibo_follower_away()
        caught = 0
        self.kibo_seen = False
        plateless = kibo is not None and kibo.id in PLATELESS_SPECIES
        min_by_plane = self._kibo_card_min_by_plane if isinstance(self._kibo_card_min_by_plane, dict) else {}
        min_idx = min_by_plane.get(plane, 0) if (plane == 101000 and self.config.KiboCatch.Card == 'cheapest') else 0

        def _remember_plane_card():
            nonlocal min_idx
            if plane == 101000 and self.config.KiboCatch.Card == 'cheapest':
                min_idx = max(min_idx, int(getattr(self, 'last_card_min_index', 0) or 0))
                if isinstance(self._kibo_card_min_by_plane, dict):
                    self._kibo_card_min_by_plane[plane] = min_idx

        sighted = False
        self.knocked_out = 0
        try:
            aggro_swept = False
            for attempt in range(SPOT_TRIES):
                bearing = self.kibo_look() if not plateless else None
                sighted = sighted or bearing is not None
                if bearing is None:
                    has_aggro = not plateless and not aggro_swept and self._kibo_spot_has_aggro_bar()
                    if (attempt == 0 and plateless) or has_aggro:
                        if has_aggro:
                            aggro_swept = True
                        result = self._kibo_catch_plateless(min_idx=min_idx)
                        _remember_plane_card()
                    else:
                        break
                else:
                    plate_y = self.kibo_sighted['plate_y']
                    steps = self.kibo_approach(bearing, far=plate_y < KIBO_FAR_Y, plate_y=plate_y)
                    self.kibo_sighted['runs'] = steps
                    extra = {'card_min_index': min_idx} if min_idx > 0 else {}
                    if self._kibo_spot_has_aggro_bar():
                        if hasattr(self, 'field_tap'):
                            self.field_tap(FIGHT_LOCKON)
                        extra['sweep'] = wild_fly_sweep
                        extra['use_plates'] = False
                    result = self.catch(
                        card=self.config.KiboCatch.Card, reserve=self.config.KiboCatch.CardReserve, **extra
                    )
                    _remember_plane_card()
                if result == 'caught':
                    caught += 1
                    self.kibo_caught_add(spot)
                    if self.kibo_caught >= self.kibo_need:
                        # The route stops here, the stop is not counted by route_run
                        if not on_way and spot is not None:
                            self.kibo_record.done(spot)
                        raise KiboHuntOver(f'Caught {self.kibo_caught} kibo')
                    if caught >= SPOT_CATCHES:
                        break
                    continue
                if result == 'no_card':
                    self.kibo_no_card = True
                    raise KiboHuntOver('No 星结卡 left above the reserve')
                if result == 'card_unreadable':
                    self.kibo_card_unreadable = True
                    raise KiboHuntOver('Star-link card selection unconfirmed')
                if result == 'box_full':
                    self.kibo_box_full = True
                    logger.warning('奇波小屋已满，停止星结（不会自动放生）')
                    raise KiboHuntOver('奇波小屋已满')
                if self.kibo_seen:
                    self.kibo_seen_add(spot)
                if result == 'refused':
                    # Star-link does not open here, e.g. in a fight
                    break
                if self.knocked_out >= KNOCK_OUTS:
                    logger.warning(f'Knocked out {self.knocked_out} times in a row, on to the next spot')
                    break
        finally:
            if self.kibo_log is not None and spot is not None:
                self.kibo_log.visit(spot, sighted or caught > 0 or self.kibo_seen)
                self.kibo_log.save()
        return caught

    def kibo_hunt(self, need, record=None):
        """
        Args:
            need (int): Kibo to catch
            record (RouteRecord): The route record of the config if None

        Returns:
            int: Kibo caught

        Pages:
            in: Any
            out: page_main
        """
        if record is None:
            record = RouteRecord.for_config(self.config.config_name)
        if self.kibo_log is None:
            self.kibo_log = KiboSpotLog.for_config(self.config)
        self.kibo_need = need
        self.kibo_caught = 0
        self.kibo_no_card = False
        self.kibo_boss_no_card = False
        self.kibo_card_unreadable = False
        self.kibo_box_full = False
        self.kibo_record = record
        self.kibo_follower_was_out = None
        self._kibo_card_min_by_plane = {}
        on_way = self.kibo_on_way
        self.kibo_on_way = on_way or 'catch'
        try:
            for plan in self.kibo_plans(record, need):
                run = self.route_run(plan, self.kibo_stop, record=record, deadline=self.kibo_hunt_deadline)
                if run.aborted == 'time':
                    logger.info('Kibo hunt: time is up')
                    break
                if run.aborted == 'failures':
                    logger.warning('Too many kibo missed in a row, stop for now')
                    break
        except KiboHuntOver as e:
            logger.info(f'Kibo hunt over: {e}')
            record.save()
        else:
            if self.kibo_caught < need:
                logger.warning(f'Kibo left to catch: {need - self.kibo_caught}, try again later')
        finally:
            self.kibo_on_way = on_way
        if self.kibo_follower_was_out:
            # The follower as the player had it
            self.ui_goto_main()
            self.follower_set(True)
        return self.kibo_caught

    def _kibo_post_run(self, caught, need, card_reserve_check=False):
        self.ui_goto_main()
        if caught:
            quests_call(self.config)
        if self.config.cross_get('HomeProduce', 'HomeProduce', 'CraftCards', default=True):
            # A confirmed shortage on an earlier boss still counts if the
            # subsequent wild-card selection was interrupted.
            if self.kibo_no_card or self.kibo_boss_no_card or card_reserve_check or (
                caught and not self.kibo_card_unreadable
                and needs_card_crafting(self.config, stock_record=CardStockRecord.for_config(self.config))
            ):
                self.config.task_call('HomeProduce', force_call=False)
        if self.kibo_box_full:
            # Count the boxes for the dashboard and lock the precious kibo before the player makes room; KiboBox
            # releases nothing unless the player switched AutoRelease on
            self.config.task_call('KiboBox')
        if caught >= need or self.kibo_no_card or self.kibo_box_full:
            self.config.task_delay(server_update=True)
        else:
            # The kibo near the teleports ran out or got away, try again later
            self.config.task_delay(minute=RETRY_HOURS * 60, server_update=True)

    def kibo_farm_run(self):
        """
        Farm mode: a run of at most TimeLimit minutes round the spots of FarmSpecies, FarmCount kibo a day. Between
        runs the scheduler has the device; the next run comes when the next spot respawns (the farm's clocks are
        kept in config/<config>.kibo_farm.json), at the latest FARM_RUN_GAP minutes later.

        Pages:
            in: Any
            out: page_main
        """
        state = self.kibo_farm_state()
        need = self.config.KiboCatch.FarmCount - state.caught_today
        if need <= 0:
            logger.info(f'Kibo farm: {state.caught_today} caught today, FarmCount reached')
            self.config.task_delay(server_update=True)
            return
        self.kibo_caught = 0
        self.kibo_follower_was_out = None
        self.kibo_farm_deadline = TurnLimit(self.config, self.config.KiboCatch.TimeLimit * 60).start()
        self.farm_cards_only = True
        self.ui_goto_main()
        species = self.config.KiboCatch.FarmSpecies
        if self.config.KiboCatch.FarmRotation:
            species = farm_rotation(species)
        caught = self.kibo_farm(
            species,
            count=need,
            method=self.config.KiboCatch.FarmMethod,
            family=self.config.KiboCatch.FarmFamily,
            card=self.config.KiboCatch.Card,
            card_reserve=self.config.KiboCatch.CardReserve,
            boss_card='boss',
            boss_reserve=self.config.KiboCatch.BossCardReserve,
            shiny_action=self.config.KiboCatch.ShinyBossAction,
            max_wait=FARM_MAX_WAIT,
            action=self.config.KiboCatch.FarmAction,
        )
        self.kibo_farm_deadline = None
        state = self.kibo_farm_state()
        state.caught_today += caught
        state.save()
        self.ui_goto_main()
        if caught:
            quests_call(self.config)
        if self.kibo_no_card and self.config.cross_get('HomeProduce', 'HomeProduce', 'CraftCards', default=True):
            # Cards are made at home, the farm goes on with them
            self.config.task_call('HomeProduce', force_call=False)
        if self.kibo_box_full:
            # Count the boxes and lock the precious kibo before the player makes room; nothing is released
            self.config.task_call('KiboBox')
            self.config.task_delay(server_update=True)
        elif state.caught_today >= self.config.KiboCatch.FarmCount:
            logger.info(f'Kibo farm: {state.caught_today} caught today, FarmCount reached')
            self.config.task_delay(server_update=True)
        elif self.kibo_no_card:
            self.config.task_delay(minute=FARM_NO_CARD_MINUTES)
        elif self.kibo_farm_next is not None and self.kibo_farm_next - time.time() < FARM_RUN_GAP * 60:
            self.config.task_delay(target=datetime.fromtimestamp(max(self.kibo_farm_next, time.time() + 30)))
        else:
            self.config.task_delay(minute=FARM_RUN_GAP)

    @alasio_task('KiboCatch')
    def run(self):
        self.kibo_card_unreadable = False
        # A map a crashed run left at a level of its own
        self.map_level_restore()
        mode = getattr(self.config.KiboCatch, 'Mode', 'codex')

        if mode == 'planner':
            queue = load_planner_catch_queue(self.config)
            if queue:
                logger.info(f'KiboCatch planner mode: {len(queue)} queued target(s)')
                self.kibo_caught = 0
                self.kibo_no_card = False
                self.kibo_boss_no_card = False
                self.kibo_box_full = False
                self.kibo_follower_was_out = None
                self.farm_cards_only = True
                # One limit for the whole queue
                self.kibo_farm_deadline = TurnLimit(self.config, self.config.KiboCatch.TimeLimit * 60).start()
                self.ui_goto_main()
                total_need = sum(entry['count'] for entry in queue)
                total_caught = 0
                for entry in queue:
                    if self.kibo_no_card or self.kibo_card_unreadable or self.kibo_box_full \
                            or time_up(self.kibo_farm_deadline):
                        break
                    caught = self.kibo_farm(
                        entry['species'],
                        count=entry['count'],
                        method=entry['method'],
                        family=entry['family'],
                        card=self.config.KiboCatch.Card,
                        card_reserve=self.config.KiboCatch.CardReserve,
                        boss_card='boss',
                        boss_reserve=self.config.KiboCatch.BossCardReserve,
                        shiny_action=self.config.KiboCatch.ShinyBossAction,
                        boss_id=entry['boss_id'],
                    )
                    total_caught += caught
                    planner_queue_caught(self.config, entry.get('goal_id'), caught)
                self.kibo_farm_deadline = None
                self._kibo_post_run(total_caught, total_need)
                return
            logger.info('No catch_queue in kibo_planner state, falling back to codex mode')

        if mode == 'farm':
            self.kibo_farm_run()
            return

        need = self.kibo_missing()
        if need <= 0:
            logger.info('Kibo targets reached')
            self.config.task_delay(server_update=True)
            return

        self.ui_goto_main()
        self.kibo_hunt_deadline = TurnLimit(self.config, self.config.KiboCatch.TimeLimit * 60).start()
        with self.kibo_codex_level():
            caught = self.kibo_hunt(need)
        self._kibo_post_run(caught, need)
