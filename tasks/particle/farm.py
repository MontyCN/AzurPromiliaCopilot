"""
全图锄大地 for 元素微粒 (ParticleFarm, GitHub issue #43): defeat the wild kibo camps of the maps whose kibo drop the
particles the account needs most, on a route from the landings, within a time budget.

One run:
1. The amounts and caps of the nine particles are read from the game (tasks/particle/ui.py) and shown on the
   dashboard; the weights and the camps follow from them (tasks/particle/plan.py).
2. With CombatSquad on, the strongest trio becomes the active squad (TeamSet.team_combat), and goes back at the end.
3. The route planner orders each map's camps into legs, and the legs of both maps go by weighted particles per
   second. Before a leg the big map around its way is looked at for special and rare kibo (异色 / 珍迹, the
   census), again after KIBO_RESCAN seconds (across runs); legs near them are skipped. The time budget starts with
   the first leg.
4. At each camp the field fight provokes the camp (its kibo stand still until attacked) and fights it out; camps
   beaten on the way count for their stop. A cleared camp is back in 600 s (RouteRecord, spawnerReborn 6|600).
   Elites (头目) come first where they are worth more a second: a leg each, up again 60 s after a kill until the kills
   of the day are used (BossDailyRecord, shared with the kibo farm). The game shows a respawn only after a teleport,
   the legs in between bring it.
5. The run ends on the time budget, when the expected amounts reach the targets, when no camp is left, or when the
   team is low. The amounts are read again: the gain of the run goes to the dashboard.

The owner's rule (never attack a 异色 / 星彩 / 珍迹 / special kibo) holds as in every open-world fight: camps within
PROTECTED_CAMP_M of a census sighting are not planned, and a special kibo near a camp ends its fight at once. The
camp's kibo show name plates before they engage: at a planned camp the plate gate of the challenges
(challenge_plates.PlateGate) lets the plates whose tag names the camp's species through, untagged ones only inside
its spawn corridor, any other kibo's plate keeps FieldCombat's guard (no provoke, away from it). No card is thrown,
nothing is bought.

WorldFight (tasks/combat/world_fight.py) is the model: route_run over a RoutePlan, a stop handler that provokes
the field fight, a fight on the way near the stop counting for it.
"""
import math
import time
from collections import Counter
from contextlib import contextmanager

from alasio.base.exception import GameTooManyClickError
from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import Timer
from alasio.logger import logger

from module.base.frames import save_frame, save_sheet
from module.base.private import PrivateSheet
from module.config.config_file import ConfigFile
from module.turns import TurnLimit, turn_delay, turn_stopped
from tasks.chest.indicator import SCREEN_CENTRE_X
from tasks.combat.enemy import enemy_bars
from tasks.combat.field import FIELD_RETREAT_HP, KIBO_QUIET, FieldCombat, FieldWorldGuard
from tasks.combat.keywords import CharacterKit
from tasks.combat.state import JOYSTICK_RADIUS
from tasks.combat.world_fight import elite_boss, elite_options
from tasks.explore.minigames.camp_defeat import in_corridor
from tasks.explore.minigames.challenge_plates import PlateGate
from tasks.home.base import home_coin_guide
from tasks.kibo.farm import BOSS_DAILY_LIMIT, BossDailyRecord, species_family
from tasks.kibo.kibo import FOCAL_PX
from tasks.kibo.plate import plate_scale
from tasks.kibo.shiny import unproven_strict
from tasks.map.bigmap.scan import areas_meet
from tasks.map.control.camera_drag import TURN_SECONDS
from tasks.map.control.lockon import FIGHT_LOCKON, lock_star
from tasks.map.keywords import MapMarkerType, MapPlane
from tasks.map.route.planner import RoutePlan, plan_route
from tasks.map.route.record import RouteRecord, respawn_time
from tasks.map.route.target import select_targets
from tasks.map.world.world import DONE, FAILED, SKIP, World
from tasks.particle.plan import (
    CURRENCY_PARTICLE, PARTICLE_OPTIONS, PARTICLE_PLANES, PROTECTED_CAMP_M, ParticleGain, camp_elements,
    element_particles, elite_targets, is_elite, leg_seconds, leg_value, particle_targets, particle_targets_of,
    particle_weights, particles_reached, sort_legs, target_camp,
)
from tasks.particle.ui import ParticleUI
from tasks.planner.particle import particle_need
from tasks.stroll.census import CENSUS_MERGE, KIBO_KINDS, NOTIFY_KINDS, PROTECTED_KINDS, Census

# A fight on the way this close to the camp the route goes to is that camp's (aggro range of a camp)
CAMP_DOMAIN = 20.
# A camp closer than this to where she stands is around her: one look in its direction does not show all of it
CAMP_AROUND = 8.
# Metres it may stand higher or lower: beyond, a ledge may hide it
CAMP_LEVEL = 4.
# Seconds its place is looked at after the fight next to it
NEIGHBOUR_SECONDS = 1.5
# Her place right after a fight: two readings this close to each other, within so many seconds
PLACE_METRES = 2.
PLACE_SECONDS = 2
# Seconds between the pictures of the two readings: the next one may show the very same moment
PLACE_APART = 0.5
# False: the look is only compared with what the visit finds (ParticleNeighbourCheck), the route goes there all the
# same. How far a plate is seen for sure is not known, True once no "nothing there" was followed by a fight or a plate:
# a visit also ends in 'none' beside kibo whose plates could not be read
NEIGHBOUR_SKIP = False
# Seconds after a kill until an elite stands again (spawnerReborn 6|60) and is planned again
ELITE_RESPAWN = 65
# Seconds between two looks at the big map for special kibo (as the 全图逛街)
KIBO_RESCAN = 1800
# Sightings of special kibo count this long (a 异色 kibo stays up to a day)
KIBO_FRESH = 86400
# Minutes to the next run when the targets are not reached (the camps are back 10 min after their fight)
NEXT_RUN_MINUTES = 60
KIBO_NAMES = {'special_kibo': '异色奇波', 'rare_kibo': '珍迹奇波'}
# Out of a fight before the menus: screenshots in a row without enemy bar, auto battle or combo, and seconds at most
CLEAR_FRAMES = 3
LEAVE_SECONDS = 40
# Sheets with the plates of a camp kept in log/plates, one per camp fought
PLATE_SHEETS = 30
# Other camps within this many metres: their kibo are enemies like those of the camp the route goes to
CAMPS_AROUND = 30.
# Seconds, and px the star of lock-on may move, in which what was read on the plate of the locked kibo still counts: its
# plate flickers, and that of a big one is above the picture from close by
OWN_SECONDS = 5
OWN_STAR_PX = 250
# A plate that was not read is read after all: px to a side its next one is off at most, looks that have to read it, and
# seconds from the first to the last of them: two quick pictures show the same moment
UNSURE_PX = 100
UNSURE_LOOKS = 2
UNSURE_APART = .5
# What was seen this many seconds ago is turned and walked to
SEEN_SECONDS = 8
# Degrees off the middle of the picture from which on the view is turned
FACE_DEGREES = 12
# Size of a plate up to which she walks, and how long
WALK_FAR = ((1.35, 1.4), (2., .8))
# Looks in a row that lock on something without a plate before she moves on: from the same place the next look says the
# same (12-24: 26 and 16 looks at a 重岩蹄 34 m off). A plate that is not sure is read on another look. That was
# measured with looks 1 to 3 s apart: at least so many seconds are from the first to the last
SAME_LOOKS = 2
SAME_APART = 1.
# Walks in a row to something locked on without a plate. In the two rounds of 12-24 the first showed a kibo to fight
# 6 times of 14, the second 3 of 7, a third or later one never (5): its plate is hidden by a tree or the ground, or
# it is far off
STAR_WALKS = 2
# Turns to a kibo of the camp before the lock-on, a visit
LOCK_FACES = 2
# Seconds from the first look after which a camp without a fight is left: nothing of its kibo seen, one seen, one read
# in the last SEEN_SECONDS. After a walk to a star its looks are waited for, and with its kibo in view the end of
# KIBO_QUIET and the attack after it, up to the last one
EMPTY_SECONDS = 25
SEEN_OWN_SECONDS = 40
VIEW_OWN_SECONDS = 55
STAR_LOOK_SECONDS = 6
QUIET_OVER_SECONDS = 5
MOST_SECONDS = 75
# Bursts of attacks after which she steps up to what is locked on: they did not start a fight from there
MISSED_BURSTS = 2
STEP_SECONDS = .8
# Seconds until the star is gone after a lock-on is let go
LET_GO_SECONDS = .5
# Degrees of a turn when nothing was seen, and how many
TURN_AROUND = 120
TURNS_AROUND = 2


def guide_particle_choices(characters):
    """Farm the planned attackers' elements and light/wood used by planned supports."""
    elements = set()
    for character in characters:
        kit = CharacterKit.find_or_none(character.name)
        if kit is None:
            continue
        currencies = element_particles((kit.element,))
        roles = ('爆发', '破坏', '猛攻')
        elements.update(CURRENCY_PARTICLE[currency] for currency in currencies
                        if kit.position_name in roles or CURRENCY_PARTICLE[currency] in ('light', 'wood'))
    return tuple(option for option in PARTICLE_OPTIONS if option in elements)


class ParticleFarmOver(Exception):
    pass


class ParticleSpecialStop(Exception):
    """A special kibo near during a camp fight: no further input, the camp is left"""
    pass


class ParticleFarm(FieldWorldGuard, FieldCombat, World, ParticleUI):
    # Camp kibo start their fight within a few metres, a walk blocked closer than 12 m fights from there
    STOP_THRESHOLD = 3.
    STOP_BLOCKED = 12.

    particle_amounts: dict = None
    particle_caps: dict = None
    particle_weights: dict = None
    # Currency id -> amount the growth plan needs held, None if unknown or not asked for
    particle_plan_goal: dict = None
    particle_gain: ParticleGain = None
    particle_record: RouteRecord = None
    # The stop the route walks to, and the camp a fight on the way near it beat
    particle_walking = None
    particle_beaten_on_way = None
    # Targets of the leg that is run
    particle_leg_targets = ()
    # RouteTarget.key -> what the look at a camp next to one just won gave, until it is visited
    particle_looked: dict = None
    # The plate gate of the camp being fought (challenge_plates.PlateGate), None elsewhere
    _particle_gate: PlateGate = None
    # Every plate that was looked at before the fight of that camp was started, None elsewhere, and the looks
    _particle_sheet: PrivateSheet = None
    _particle_looks = 0
    _particle_seen: Counter = None
    # The first look after a lock-on at that camp, written when the camp is over
    _particle_locked = None
    # (time, star) of the last look that read the plate of the locked kibo as one of the camp
    _particle_own = None
    # x of all plates of the last look with one that was not read, the most plates of such a look, and the looks since
    # that read them all
    _particle_unsure = ()
    _particle_unsure_most = 0
    _particle_cleared = 0
    # _field_kibo_at when the camp began
    _particle_quiet_before = 0.
    # (time, x, size of the plate) of what is to be turned to, and the turns without anything
    _particle_target = None
    _particle_turns = 0
    # field_look_on(): the seconds of the visit are the limit
    FIELD_LOOKS = 1000
    # The first look before the fight, if a kibo of the camp was seen, the last look with a sure one, looks in a row to
    # something locked on without a plate, walks in a row to that and the last one, turns before the lock-on
    _particle_since = 0.
    _particle_seen_own = False
    _particle_own_at = 0.
    _particle_star_at = 0.
    _particle_same = 0
    _particle_same_at = 0.
    _particle_cleared_at = 0.
    _particle_star_walks = 0
    _particle_faces = 0
    # The look after bursts of attacks that did not start a fight, written when the camp is over
    _particle_missed = None
    # What each look before the fight told (ParticleVisit), and the bursts of attacks that were to start it
    _particle_why = None
    _particle_attacks = 0

    """
    Settings
    """

    @property
    def particle_chosen(self):
        if self.config.ParticleFarm.ElementMode == 'custom':
            chosen = tuple(e for e in self.config.ParticleFarm.Elements if e in PARTICLE_OPTIONS)
            if chosen:
                return chosen
            logger.warning('No particle chosen, farming all of them')
        elif home_coin_guide(self.config):
            from tasks.planner.model import plan_load
            plan = plan_load(self.config)
            chosen = guide_particle_choices(plan.characters) if plan is not None else ()
            if chosen:
                return chosen
        return PARTICLE_OPTIONS

    @property
    def particle_target(self):
        """
        Returns:
            int | dict[int, int]: The target of the settings, or with ElementMode 'plan' what the growth plan needs in
                all, per currency id
        """
        if self.config.ParticleFarm.ElementMode == 'plan' and self.particle_plan_goal is not None:
            return self.particle_plan_goal
        return int(self.config.ParticleFarm.Target)

    """
    Amounts
    """

    def particle_update(self):
        """
        Read the particles and update the weights and the dashboard

        Pages:
            in: Any
            out: page_main
        """
        amounts, caps = self.particle_read()
        self.particle_amounts, self.particle_caps = amounts, caps
        self.particle_plan_goal = None
        if self.config.ParticleFarm.ElementMode == 'plan':
            need = particle_need(self.config, amounts=amounts) if amounts else None
            if need is None:
                logger.info('What the growth plan needs is not known, the target of the settings is used')
            else:
                logger.attr('ParticleNeed', {CURRENCY_PARTICLE[c]: n for c, n in need.items()})
                self.particle_plan_goal = {c: amounts.get(c, 0) + need[c] for c in CURRENCY_PARTICLE if c in need}
        self.particle_weights = particle_weights(amounts, caps, self.particle_target, self.particle_chosen)
        if not amounts:
            # What is short is still told by the last read, better than all the same
            last = particle_weights(*self.particle_last(), self.particle_target, self.particle_chosen)
            if any(last.values()):
                self.particle_weights = last
        self.particle_dashboard()
        self.ui_goto_main()

    def particle_dashboard(self, gain=0):
        amounts, caps = self.particle_amounts or {}, self.particle_caps or {}
        if not amounts:
            return
        goals = particle_targets_of(caps, self.particle_target)
        chosen = [c for c in CURRENCY_PARTICLE if CURRENCY_PARTICLE[c] in self.particle_chosen and goals[c]]
        if not chosen:
            return
        done = sum(min(amounts.get(c, 0), goals[c]) for c in chosen)
        total = sum(goals[c] for c in chosen)
        lowest = min(chosen, key=lambda c: amounts.get(c, 0) / max(goals[c], 1))
        eta = f'{self.particle_name(lowest)} {amounts.get(lowest, 0)}/{goals[lowest]}'
        with self.config.batch_set():
            card = self.config.ParticleOverall
            card.Progress = round(100 * done / total) if total else 0
            card.Eta = eta
            card.Value = sum(amounts.values())
            card.Total = sum(goals.values())
            from alasio.base.timer import getnow
            card.Time = getnow()
        if gain:
            self.config.ParticleFarmToday.update()
            self.config.ParticleFarmToday.add(gain)

    """
    Special kibo
    """

    def particle_census(self):
        return Census(ConfigFile(self.config, 'census'))

    def particle_kibo_scan(self, plane, areas):
        """
        Special and rare kibo of the big map into the census (as Stroll.stroll_kibo_scan): each new one is logged
        and sent to the owner, the camps around them are not farmed.

        Args:
            plane (MapPlane):
            areas (list[tuple]): (x1, z1, x2, z2) to look at

        Returns:
            list[tuple]: What was looked at: the views, and those of `areas` with nothing around them missed

        Pages:
            in: Any
            out: page_main
        """
        census = self.particle_census()
        since = time.time() - KIBO_FRESH
        wanted = [kind for kind in MapMarkerType.instances.values() if kind.id in KIBO_KINDS]
        for marker in self.bigmap_scan(plane, wanted=wanted, areas=areas):
            kind = KIBO_KINDS.get(marker.kind.id) if marker.kind is not None else None
            if kind is None or marker.position is None:
                continue
            if census.near(plane.id, marker.position, (kind,), CENSUS_MERGE, since=since) is None:
                x, z = marker.position
                logger.warning(f'发现{KIBO_NAMES[kind]} at ({x:.0f}, {z:.0f}) on {plane.cn}, never attacked')
                from module.notify import notify_special_kibo
                notify_special_kibo(self.config, kind=NOTIFY_KINDS[kind], plane=plane.cn, position=marker.position,
                             action='锄大地已避开它附近的奇波营地，零攻击')
            census.add(plane.id, kind, marker.position)
        census.save()
        self.ui_goto_main()
        # An area can reach past the last view at the edge of the map: it is looked at if no view of it is missing
        return list(self.bigmap_scanned) + [
            area for area in areas if not any(areas_meet(area, missed) for missed in self.bigmap_missed)]

    def particle_scan_fresh(self, plane, points, now=None):
        """
        Look at the big map around the way of a leg for special kibo unless that was done in the last KIBO_RESCAN
        seconds (by this run or the one before). Only where she goes: the whole of 弗利斯城邦 took 9 to 15 min (live
        12-15, 12-22)

        Args:
            plane (MapPlane):
            points (list[tuple]): (x, z) of the landing and the stops of a leg, fights on the way as well keep away
                from what the census has

        Returns:
            bool: If looked at now
        """
        now = time.time() if now is None else now
        file = self.particle_file
        looks = ((file.load() if file.exists() else {}).get('looks') or {}).get(str(plane.id)) or []
        # Rows [x1, z1, x2, z2, time]
        looks = [row for row in looks if 0 <= now - row[4] < KIBO_RESCAN]
        areas = [area for area in map(self._particle_area, points) if not self._particle_looked(looks, area)]
        if not areas:
            logger.info(f'{plane.cn}: big map around this leg looked at within {KIBO_RESCAN // 60} min')
            return False
        seen = self.particle_kibo_scan(plane, areas)
        data = file.load() if file.exists() else {}
        # Whole planes of versions before 0.4.15
        data.pop('scans', None)
        data.setdefault('looks', {})[str(plane.id)] = looks + [
            [round(float(value), 1) for value in area] + [int(now)] for area in seen]
        file.save(data)
        return True

    @staticmethod
    def _particle_area(point):
        """(x1, z1, x2, z2) around a camp in which a special kibo keeps her away"""
        x, z = point
        return x - PROTECTED_CAMP_M, z - PROTECTED_CAMP_M, x + PROTECTED_CAMP_M, z + PROTECTED_CAMP_M

    @staticmethod
    def _particle_looked(looks, area):
        """If the corners of an area lie in areas looked at, all of these are larger"""
        x1, z1, x2, z2 = area
        return all(any(row[0] - 0.1 <= x <= row[2] + 0.1 and row[1] - 0.1 <= z <= row[3] + 0.1 for row in looks)
                   for x in (x1, x2) for z in (z1, z2))

    def particle_protected(self, plane):
        """
        Returns:
            list[tuple]: (x, z) of the special and rare kibo of the census on a plane
        """
        since = time.time() - KIBO_FRESH
        return [(row[1], row[2]) for row in self.particle_census().rows(plane, since=since)
                if row[0] in PROTECTED_KINDS]

    """
    Route
    """

    """
    Plates at a camp (the rule of challenge_plates.py, apc-plate-guard-policy 12-15): the camp's kibo show name plates
    before they engage, FieldCombat would never provoke them. At a planned camp a plate whose tag names one of the
    camp's species is a target; a plate without a readable tag only inside the camp's spawn corridor (8 m); any other
    species' plate pauses (FieldCombat's guard); a special kibo near stops the camp at once, mid-fight too.
    """

    @contextmanager
    def particle_gate(self, target):
        """
        Install the plate gate of a camp while it is fought

        Yields:
            PlateGate | None: None for a target that is no particle camp
        """
        self._particle_sheet = self._particle_locked = self._particle_missed = None
        self._particle_since = self._particle_own_at = self._particle_star_at = 0.
        self._particle_seen_own = False
        self._particle_same = self._particle_star_walks = self._particle_faces = 0
        self._particle_same_at = self._particle_cleared_at = 0.
        self._particle_own = self._particle_target = None
        self._particle_unsure, self._particle_unsure_most = (), 0
        self._particle_quiet_before = self._field_kibo_at
        self._particle_cleared = self._particle_turns = self._particle_attacks = 0
        self._particle_why = Counter()
        camp = target_camp(target) if target is not None else None
        if camp is None:
            yield None
            return
        # Every other camp has kibo of another species within reach of a look (12-23, the spawns of all camps)
        bystanders = not unproven_strict(self.config)
        species = set(camp.species)
        if bystanders:
            species.update(kibo for near in self.particle_camps_around(target) for kibo in near.species)
        gate = PlateGate(None, species=species, label=f'ParticleCamp {camp.id} {camp.cn}')
        # The planned camp is the confirmation, there is no objective HUD
        gate.confirmed = True
        gate.bystanders = bystanders
        gate.corridor = lambda plate: in_corridor(self, target, target.position, plate)
        previous, self._particle_gate = self._particle_gate, gate
        self._particle_sheet, self._particle_looks = PrivateSheet(), 0
        self._particle_seen = Counter()
        try:
            yield gate
        finally:
            self._particle_gate = previous

    @staticmethod
    def particle_camps_around(target):
        """
        Returns:
            list[ParticleCamp]: The camps within CAMPS_AROUND metres, elites are none
        """
        near = (other for other in select_targets(target.plane, categories=('enemy_fixed',))
                if math.dist(other.position, target.position) <= CAMPS_AROUND)
        return [camp for other in near if not is_elite(other) and (camp := target_camp(other)) is not None]

    def particle_sheet_add(self, plates):
        """
        A cut-out of every plate of a look before the fight is started, with what was read. The names are in the log
        line of the gate at that time
        """
        image = self.device.image
        self._particle_looks += 1
        if not plates:
            return
        readings = [self._particle_gate.reading(image, plate) for plate in plates]
        self._particle_seen.update(why or 'read' for _, _, why in readings)
        now = time.strftime('%H:%M:%S')
        self._particle_sheet.add(image, [(plate.icon[0] - 15, plate.icon[1]) for plate in plates],
                                 [f'{now} {species or "? " + why}' for species, _, why in readings])

    def particle_sheet_keep(self, target, write=True):
        """
        Once the camp is over: a picture takes seconds to write on a small host (12-23: 1.7-3.5 s), half of the time a
        fight has to be started in

        Args:
            target (RouteTarget):
            write (bool): False for the line in the log alone
        """
        sheet, self._particle_sheet = self._particle_sheet, None
        locked, self._particle_locked = self._particle_locked, None
        missed, self._particle_missed = self._particle_missed, None
        if sheet is None:
            return
        file = 'not written' if sheet.cells else 'no plate'
        if write:
            name = f'{target.plane}_{target.position[0]:.0f}_{target.position[1]:.0f}'
            if sheet.cells:
                file = save_sheet(sheet, 'plates', name, keep=PLATE_SHEETS)
            if locked is not None:
                save_frame(locked, 'particle', f'{name}_locked')
            if missed is not None:
                save_frame(missed, 'particle', f'{name}_missed')
        logger.attr('ParticlePlates', f'{self._particle_looks} looks, {dict(self._particle_seen)}, '
                                      f'{sheet.left_out} left out, {file}')

    def field_kibo_plates(self):
        seen = super().field_kibo_plates()
        gate = self._particle_gate
        if gate is None:
            return seen
        if not self._field_starting:
            unsure = gate.filter(self, seen) if seen else seen
            self._field_own = bool(seen) and gate.own
            return unsure
        self.particle_sheet_add(seen)
        star = lock_star(self.device.image)
        unsure = gate.filter(self, seen, star=star)
        names = [gate.reading(self.device.image, plate)[1:] for plate in seen]
        special = next((name for name, why in names if why == 'special' and name), None)
        if special is not None:
            self._particle_why['a special name'] += 1
            raise ParticleSpecialStop(('name', special))
        now = time.time()
        self._particle_since = self._particle_since or now
        self._field_own = self.particle_own_look(seen, star)
        if self._field_own:
            self._particle_own_at = now
        self.particle_unsure_look(seen, unsure)
        self.particle_target_look(seen, star)
        why = self.particle_why(seen, unsure, star)
        self._particle_why[why] += 1
        if seen:
            self._particle_star_walks = 0
            self._particle_seen_own |= any(name in gate.names for name, _ in names)
        shown = self.particle_shown_at()
        self._particle_same = self._particle_same + 1 if why == 'locked on, no plate' else 0
        if self._particle_same == 1:
            self._particle_same_at = shown
        if self._particle_same >= SAME_LOOKS and shown - self._particle_same_at >= SAME_APART \
                or self.particle_time_over():
            self._field_idle = True
        if gate.locked and not self._field_own and gate.locked not in gate.names.values():
            # A kibo of no camp is locked on, nothing comes of waiting beside it
            self._field_idle = True
        return unsure

    def particle_shown_at(self):
        """
        Returns:
            float: When the picture came from the game, now if the device does not know it
        """
        return self.device.frame_time or time.time()

    def particle_why(self, seen, unsure, star):
        """
        Returns:
            str: Why this look attacks or not, for the line of the visit in the log
        """
        gate = self._particle_gate
        if unsure or seen and not gate.sure:
            return 'a plate not read'
        if time.time() - self._field_kibo_at < KIBO_QUIET:
            return 'quiet after a plate not read'
        if self._field_own:
            return 'its own' if seen and gate.own else 'its own, read before'
        if not seen:
            return 'no plate' if star is None else 'locked on, no plate'
        return 'another one locked on' if gate.locked else 'no plate at the star' if star is not None else 'not its own'

    def particle_time_over(self):
        """
        Returns:
            bool: If this camp had its seconds without a fight
        """
        if not self._particle_since:
            return False
        now, end = time.time(), self._particle_since + EMPTY_SECONDS
        if self._particle_own_at and now - self._particle_own_at <= SEEN_SECONDS:
            # Its plate flickers, one look without it says nothing
            end = max(self._particle_since + VIEW_OWN_SECONDS, self._field_kibo_at + KIBO_QUIET + QUIET_OVER_SECONDS)
        elif self._particle_seen_own:
            end = self._particle_since + SEEN_OWN_SECONDS
        if self._particle_star_at:
            end = max(end, self._particle_star_at + STAR_LOOK_SECONDS)
        return now >= min(end, self._particle_since + MOST_SECONDS)

    def field_attack(self, taps=3):
        if not self._field_starting:
            super().field_attack(taps)
            return
        self._particle_attacks += 1
        star = lock_star(self.device.image)
        if self._particle_attacks == MISSED_BURSTS:
            self._particle_missed = self.device.image.copy()
        super().field_attack(taps)
        if self._particle_attacks >= MISSED_BURSTS and star is not None:
            # The burst before did not start a fight either: closer for the next one
            self.particle_walk(math.degrees(math.atan((star[0] - SCREEN_CENTRE_X) / FOCAL_PX)), STEP_SECONDS)

    def particle_own_look(self, seen, star):
        """
        Args:
            seen (list[KiboPlate]): Every plate of this look, read by the gate
            star (tuple[int, int] | None): lock_star()

        Returns:
            bool: If what an attack hits is surely an ordinary kibo of a camp: by its plate on this look, or on one
                before with the lock still on it. Never with a plate in the picture that was not read
        """
        gate = self._particle_gate
        if self._field_lock_new or gate.locked and not gate.own:
            # Another one may be locked on now
            self._particle_own = None
        if star is None and self._field_lock_kept:
            # The view did not turn to what is locked: what is next to the crosshair is not it
            return False
        if seen and gate.own:
            if star is not None:
                self._particle_own = time.time(), star
            return True
        if self._particle_own is None or star is None or seen and not gate.sure:
            return False
        since, place = self._particle_own
        return time.time() - since <= OWN_SECONDS and math.dist(place, star) <= OWN_STAR_PX

    def particle_unsure_look(self, seen, unsure):
        """
        No fight is started for KIBO_QUIET s after a plate that was not read, the kibo may stand beside the picture. If
        looks after it read as many plates at the same places, it was one of these. With one plate less, that one may
        be hidden behind another.
        """
        if unsure:
            self._particle_unsure, self._particle_cleared = tuple(plate.icon[0] for plate in seen), 0
            self._particle_unsure_most = max(self._particle_unsure_most, len(seen))
            return
        if not self._particle_unsure or not seen:
            return
        read = [plate.icon[0] for plate in seen] if self._particle_gate.sure else []
        if len(read) < self._particle_unsure_most:
            self._particle_cleared = 0
            return
        for x in sorted(self._particle_unsure):
            near = min(read, key=lambda other: abs(other - x), default=None)
            if near is None or abs(near - x) > UNSURE_PX:
                self._particle_cleared = 0
                return
            read.remove(near)
        shown = self.particle_shown_at()
        self._particle_cleared += 1
        if self._particle_cleared == 1:
            self._particle_cleared_at = shown
        if self._particle_cleared >= UNSURE_LOOKS and shown - self._particle_cleared_at >= UNSURE_APART:
            logger.info('The plates that were not read are read now')
            self._particle_unsure, self._particle_unsure_most, self._particle_cleared = (), 0, 0
            # Not that of a special kibo, nor one from before this camp
            self._field_kibo_at = max(self._field_special_at, self._particle_quiet_before)

    def particle_target_look(self, seen, star):
        """
        What to turn and walk to: a kibo of a camp, else one that was not read, else what is locked on
        """
        gate, image = self._particle_gate, self.device.image
        middle = SCREEN_CENTRE_X
        own = [plate for plate in seen if gate.is_own(image, plate)]
        plates = own or [plate for plate in seen if not gate.species(image, plate)]
        if plates:
            plate = min(plates, key=lambda p: abs(p.icon[0] - middle))
            self._particle_target = time.time(), plate.icon[0], plate_scale(image, plate) or plate.scale
        elif star is not None and not seen:
            self._particle_target = time.time(), star[0], 0.

    def field_look_on(self):
        """
        Turn and walk to what was seen. The plate of a kibo far off, behind the buttons or at the edge is not read, and
        an attack does not reach it. With nothing seen the view is turned.
        """
        if self.particle_time_over():
            logger.info(f'Camp: {time.time() - self._particle_since:.0f} s without a fight')
            return False
        self._particle_same = 0
        if self._field_own:
            if not self.particle_face():
                logger.info('Its own kibo is next to her or locked on, attack on')
            return True
        if lock_star(self.device.image) is not None or not self._field_gold and self.is_field_locked_on():
            # The view stays on what is locked, and the next lock-on is to take what stands in front of her then
            self.field_tap(FIGHT_LOCKON)
            # Its star is gone on the next look, or that would take the lock for one of before
            for _ in self.loop(timeout=Timer(LET_GO_SECONDS)):
                pass
        target, self._particle_target = self._particle_target, None
        # A star without a plate has no size
        unseen = target is not None and not target[2]
        if target is not None and time.time() - target[0] <= SEEN_SECONDS \
                and not (unseen and self._particle_star_walks >= STAR_WALKS):
            self._particle_star_walks += unseen
            self.particle_go(*target[1:])
            if unseen:
                self._particle_star_at = time.time()
            return True
        if self._particle_turns >= TURNS_AROUND:
            return False
        self._particle_turns += 1
        logger.info('Camp: nothing seen here, turn')
        self.particle_turn(TURN_AROUND)
        return True

    def field_lock_face(self):
        """
        With a kibo of the camp in the picture, but aside, the lock-on took another one (12-24 08:46: a kibo
        without a plate, and she walked away from the camp after it)
        """
        if self._particle_gate is None or not self._particle_gate.own or self._particle_faces >= LOCK_FACES:
            return False
        if not self.particle_face():
            return False
        self._particle_faces += 1
        return True

    def particle_face(self):
        """
        Returns:
            bool: If she turned to the kibo of the camp of this look, which stands aside with nothing locked on
        """
        target = self._particle_target
        if target is None or not target[2] or lock_star(self.device.image) is not None:
            return False
        _, x, size = target
        if abs(math.degrees(math.atan((x - SCREEN_CENTRE_X) / FOCAL_PX))) < FACE_DEGREES:
            return False
        self._particle_target = None
        self.particle_go(x, size)
        return True

    def particle_go(self, x, size):
        """
        Args:
            x (int): Of the plate or the star on screen
            size (float): Of the plate, 0 for a star
        """
        degree = math.degrees(math.atan((x - SCREEN_CENTRE_X) / FOCAL_PX))
        seconds = next((seconds for far, seconds in WALK_FAR if size <= far), 0.)
        logger.info(f'Camp: to the plate at {x}, {degree:.0f} degrees, size {size:.1f}, {seconds}s')
        if abs(degree) >= FACE_DEGREES:
            self.particle_turn(degree)
            self._particle_unsure = tuple(int(SCREEN_CENTRE_X + other - x) for other in self._particle_unsure)
            degree = 0.
        self.particle_walk(degree, seconds)

    def particle_walk(self, degree, seconds):
        if seconds:
            push = math.radians(degree)
            self.joystick_hold(dx=math.sin(push) * JOYSTICK_RADIUS, dy=-math.cos(push) * JOYSTICK_RADIUS,
                               duration=seconds)

    def particle_turn(self, degree):
        self.joystick.camera_turn(degree)
        # Where it points is read anew by the walk
        self.map_camera = None
        for _ in self.loop(timeout=Timer(TURN_SECONDS)):
            pass

    def field_locked_look(self):
        gate = self._particle_gate
        if gate is not None:
            name, off = gate.nearest
            star = lock_star(self.device.image)
            logger.attr('ParticleLock', f'{gate.label}, locked on: {star}, its plate or the nearest to the crosshair: '
                                        f'{name or "no plate"}, {off:.0f} px, surely its own: {self._field_own}')
            if self._particle_locked is None:
                self._particle_locked = self.device.image.copy()

    def field_special_kibo(self):
        special = super().field_special_kibo()
        if special is not None and self._particle_gate is not None:
            raise ParticleSpecialStop(special)
        return special

    def particle_camp_fight(self, target, provoke):
        """
        field_fight() with the camp's plate gate and elements

        Returns:
            str: field_fight()'s result, 'special' when a special kibo came near
        """
        self.combat_enemies = camp_elements(target_camp(target)) if target is not None else ()
        # An elite of its own name: its bar is read, one that says 异色 / 星彩 is left
        boss = {'boss': elite_boss(target), 'shiny_action': 'abort'} if target is not None and is_elite(target) else {}
        try:
            with self.particle_gate(target):
                return self.field_fight(provoke=provoke, **boss)
        except ParticleSpecialStop as e:
            logger.warning(f'A special kibo is near {e.args[0]}: the camp is left, nothing pressed')
            self.control_release()
            self.device.screenshot_interval_set()
            if e.args[0][0] == 'marker' and self.field_special_marker():
                logger.info('The special kibo is gone, the camp is fought at its next turn')
                return 'special'
            self.field_kibo_away()
            return 'special'
        finally:
            self.combat_enemies = ()

    def particle_team_ok(self):
        """
        Returns:
            bool: If the team can fight (as WorldFight.world_fight_team_ok, without the swap)

        Pages:
            in: page_main
        """
        self.device.screenshot()
        active = self.hp_ratio() if self.is_hp_bar() else None
        known = [hp for hp in [active] + self.team_side_hp() if hp is not None]
        if known and max(known) < FIELD_RETREAT_HP + 0.1:
            logger.warning('The whole team is low, no fight now')
            return False
        return True

    def route_walk(self, via, stop, threshold=None, height=None):
        self.particle_walking = stop
        try:
            return super().route_walk(via, stop, threshold=threshold, height=height)
        finally:
            self.particle_walking = None

    def handle_walk_combat(self):
        """
        A camp on the way attacked: fought; near the camp the route goes to, it is that camp
        """
        if self.field_must_leave():
            return super().handle_walk_combat()
        stop = self.particle_walking
        here = self.minimap.position
        near = (stop is not None and stop.target is not None and here is not None
                and math.dist(here, stop.target.position) <= CAMP_DOMAIN)
        result = self.particle_camp_fight(stop.target if near else None, provoke=False)
        here = self.minimap.position
        if result == 'win' and stop is not None and stop.target is not None and here is not None:
            if math.dist(here, stop.target.position) <= CAMP_DOMAIN:
                self.particle_beaten_on_way = stop.target
        return result in ('win', 'none', 'avoid', 'shiny', 'special')

    def particle_enough(self):
        """
        Returns:
            bool: If the expected amounts reach the targets
        """
        estimate = self.particle_gain.estimate(self.particle_amounts or {})
        return bool(estimate) and particles_reached(estimate, self.particle_caps or {}, self.particle_target,
                                                    self.particle_chosen)

    def particle_elite_look(self):
        """
        A fight hides the marker of a special kibo: look once more where an elite fell, before the route leads away,
        and react as the player set it (SpecialKibo).

        Returns:
            bool: If none is near, or it is caught or gone

        Pages:
            in: page_main, at the elite
            out: page_main
        """
        if self.special_after_fight() is None:
            return True
        self.control_release()
        if self.handle_special_marker():
            return True
        logger.warning('A special kibo stays near this elite, the route goes on without another fight here')
        return False

    def particle_neighbours(self, target):
        """
        A fight draws in the kibo of a camp next to it (12-23 20:49: 36 s at a camp 19 m from the one just won, nobody
        there). One look at the place of each from where she stands: with nothing there it rests until it respawns
        (NEIGHBOUR_SKIP), with a plate or an enemy, or if the look does not tell, the route goes there.

        Args:
            target (RouteTarget): The camp just won

        Pages:
            in: page_main
            out: page_main
        """
        for other in self.particle_leg_targets:
            if other.key == target.key or is_elite(other) or not other.reborn.startswith('6|') \
                    or not self.particle_record.available(other) \
                    or math.dist(other.position, target.position) > CAMP_DOMAIN:
                continue
            found = self.particle_neighbour_look(other)
            go = 'go' if found else 'skip' if NEIGHBOUR_SKIP else 'would skip'
            logger.attr('ParticleNeighbour', f'{target_camp(other).cn} at {other.position}: '
                                             f'{found or "nothing there"}, {go}')
            self.particle_looked = {**(self.particle_looked or {}), other.key: go}
            if not found and NEIGHBOUR_SKIP:
                now = time.time()
                self.particle_record.skipped(other, now=now, cooldown=respawn_time(other.reborn, now, other.kind) - now)

    def particle_place(self):
        """
        Returns:
            tuple[float, float]: Where she stands, read twice: right after a fight one reading may be metres off
                (12-23 20:48:59: 19.8 m and 14 m to the same camp in one second). None if it is not sure
        """
        timer = Timer(PLACE_SECONDS, count=3).start()
        last = None
        for _ in self.loop(skip_first=False):
            here = self.minimap.update(self.device.image).position
            now = self.particle_shown_at()
            if here is None:
                last = None
            elif last is None:
                last = now, here
            elif now - last[0] >= PLACE_APART:
                if math.dist(here, last[1]) <= PLACE_METRES:
                    return here
                last = now, here
            if timer.reached():
                return None

    def particle_height(self, here):
        """
        Returns:
            float | None: Her height: as the walk knows it. After a fight that took her away from there it is that
                of the ground, if the map has but one there
        """
        height = self.nav_height_here(here)
        if height is not None:
            return height
        walk = self.nav_walk()
        mesh = getattr(walk, 'mesh', None)
        if mesh is None:
            return None
        heights = [mesh.height(triangle, here) for triangle in mesh.candidates(here, radius=1.)]
        heights = [float(height) for height in heights if height is not None]
        return sum(heights) / len(heights) if heights and max(heights) - min(heights) <= CAMP_LEVEL / 2 else None

    def particle_neighbour_look(self, other):
        """
        Returns:
            str: What is seen there or why the look does not tell, '' if nothing is there
        """
        here = self.particle_place()
        if here is None:
            return 'her place is not known'
        height = self.particle_height(here)
        if height is None:
            return 'her height is not known'
        metres = math.dist(here, other.position)
        if not CAMP_AROUND <= metres <= CAMP_DOMAIN or abs(other.height - height) > CAMP_LEVEL:
            return f'not in sight, {metres:.0f} m, {other.height - height:+.0f} m up'
        bearing = math.degrees(math.atan2(other.position[0] - here[0], other.position[1] - here[1]))
        if not self.camera_set(bearing, threshold=8):
            return 'the view did not turn'
        turned = self.minimap.position
        if turned is None or math.dist(turned, here) > PLACE_METRES:
            return 'her place changed with the turn'
        timer = Timer(NEIGHBOUR_SECONDS, count=3).start()
        self._field_starting = True
        try:
            for _ in self.loop(skip_first=False):
                plates, bars = self.field_kibo_plates(), enemy_bars(self.device.image)
                if plates or bars:
                    return f'{len(plates)} plates, {len(bars)} enemies'
                if timer.reached():
                    return ''
        finally:
            self._field_starting = False

    def particle_stop(self, stop):
        """
        Route handler at a camp: provoke it and fight it out.

        Returns:
            str: DONE if cleared, SKIP if nobody is there (cleared lately, by someone else), FAILED otherwise

        Raises:
            ParticleFarmOver: When the team cannot go on

        Pages:
            in: page_main, at the camp
            out: page_main
        """
        target = stop.target
        camp = target_camp(target)
        logger.hr(f'Particle camp {camp.cn if camp else target.ref} at {stop}', level=2)
        if not self.particle_team_ok():
            raise ParticleFarmOver('team low')
        start = time.time()
        result = self.particle_camp_fight(target, provoke=True)
        logger.attr('ParticleVisit', f'{camp.cn if camp else target.ref}, {result}, {time.time() - start:.0f}s, '
                                     f'{self._particle_attacks} attacks to start it, {self._particle_turns} turns, '
                                     f'looks {dict(self._particle_why or {})}')
        # Nothing is written while the team is low and enemies may still be near
        self.particle_sheet_keep(target, write=result != 'retreat')
        looked = (self.particle_looked or {}).pop(target.key, None)
        if looked:
            logger.attr('ParticleNeighbourCheck', f'the look said {looked}, the visit {result}, '
                                                  f'plates {dict(self._particle_seen or {})}')
        if result == 'special':
            # Rests SKIPPED_RETRY: the special kibo may have moved on by then
            return SKIP
        if result == 'none' and self.particle_beaten_on_way is target:
            logger.info('Nothing here, the fight on the way was the camp')
            result = 'win'
        self.particle_beaten_on_way = None
        logger.attr('ParticleCamp', result)
        if result != 'win':
            # Evidence of camps found empty, left or fled from (live 12-15: 4 of 13 stops 'none')
            self.particle_capture(f'{target.plane}_{target.position[0]:.0f}_{target.position[1]:.0f}_{result}')
        if result == 'win':
            if camp is not None:
                self.particle_gain.add(camp)
            if is_elite(target):
                record = BossDailyRecord.for_config(self.config)
                boss = elite_boss(target)
                logger.attr('EliteToday', f'{boss.cn} {record.add(boss.id)}/{BOSS_DAILY_LIMIT}')
                record.save()
                self.particle_elite_look()
            logger.attr('ParticleFarmCleared', f'{self.particle_gain.cleared}, about {self.particle_gain.total} '
                                               f'particles')
            if camp is not None:
                self.particle_neighbours(target)
            return DONE
        if result == 'retreat':
            self.particle_record.failed(target, reached=True)
            raise ParticleFarmOver('retreat')
        if result == 'none':
            # Respawning, or beaten by another task: rests SKIPPED_RETRY, no failure day
            return SKIP
        # 'avoid' / 'shiny': a kibo stayed next to it, 'timeout'
        return FAILED

    def particle_plan(self, plane):
        """
        Returns:
            RoutePlan | None: The camps of a plane worth farming, the best legs first
        """
        targets = self.particle_record.filter(
            particle_targets(plane.id, self.particle_weights, protected=self.particle_protected(plane.id)))
        teleports = self.world_teleports(plane)
        if not targets or not teleports:
            logger.info(f'{plane.cn}: no particle camp to farm')
            return None
        plan = plan_route(targets, teleports, plane=plane)
        sort_legs(plan, self.particle_weights)
        logger.info(f'{plane.cn}: {len(targets)} camps in {len(plan.legs)} legs')
        return plan

    def particle_elites(self):
        """
        Returns:
            list[WorldBoss]: Elites with kills left today, without those the kibo farm is set to catch
        """
        if not self.config.ParticleFarm.Elites:
            return []
        wanted = set()
        if self.config.cross_get('KiboCatch', 'Scheduler', 'Enable', default=False) \
                and self.config.cross_get('KiboCatch', 'KiboCatch', 'Mode', default='codex') == 'farm':
            wanted = {s.id for s in species_family(
                self.config.cross_get('KiboCatch', 'KiboCatch', 'FarmSpecies', default=0),
                include_family=self.config.cross_get('KiboCatch', 'KiboCatch', 'FarmFamily', default=True))}
        record = BossDailyRecord.for_config(self.config)
        return [e for e in elite_options() if e.pet not in wanted and record.remaining(e.id)]

    def particle_elite_legs(self, plane, elites):
        """
        Returns:
            list[RouteLeg]: One for every elite of a plane worth farming
        """
        targets = self.particle_record.filter(elite_targets(
            plane.id, elites, self.particle_weights, protected=self.particle_protected(plane.id)))
        teleports = self.world_teleports(plane)
        if not targets or not teleports:
            return []
        logger.info(f'{plane.cn}: elites {[elite_boss(t).cn for t in targets]}')
        return plan_route(targets, teleports, plane=plane, max_leg_stops=1).legs

    def particle_legs(self):
        """
        The legs of every map, by weighted particles per second across the maps (弗利斯城邦's camps of three gave ~9.7
        a minute against ~6.7 on 新芽山谷 in the plan of 12-15). Planned with the census as it is, each map's big map
        is looked at around the way of a leg before it (particle_sweep).

        Returns:
            list[tuple[MapPlane, RouteLeg]]:
        """
        legs = []
        elites = self.particle_elites()
        for plane_id in PARTICLE_PLANES:
            plane = MapPlane.find(plane_id)
            legs += [(plane, leg) for leg in self.particle_elite_legs(plane, elites)]
            plan = self.particle_plan(plane)
            if plan is not None:
                legs += [(plane, leg) for leg in plan.legs]
        legs.sort(key=lambda p: leg_value(p[1], self.particle_weights) / leg_seconds(p[1]), reverse=True)
        return legs

    def particle_sweep(self, deadline):
        """
        Farm the camps of every map until the deadline or the targets. The deadline starts with the first leg: the
        reading, the squad and the first look at the big map are no farming time (live 12-15: 13 min of them took a
        whole 10 min budget).

        Args:
            deadline (Timer): Not started yet

        Returns:
            str: Why it ended: 'time', 'enough', 'team', 'camps'

        Pages:
            in: Any
            out: page_main
        """
        misses = 0
        legs = self.particle_legs()
        # id of a leg -> time.time() from when its elite stands again
        ready = {}
        try:
            while legs:
                # The best leg of now. Only elites that are not back yet: the one that is first, its teleport and walk
                # take part of the wait
                now = time.time()
                index = next((i for i, (_, leg) in enumerate(legs) if ready.get(id(leg), 0) <= now), None)
                if index is None:
                    index = min(range(len(legs)), key=lambda i: ready[id(legs[i][1])])
                    self.particle_wait(ready[id(legs[index][1])] - now, deadline)
                plane, leg = legs.pop(index)
                if turn_stopped(self.config) or deadline.started() and deadline.reached():
                    return 'time'
                if self.particle_enough():
                    return 'enough'
                # A special kibo may have come since the last look
                self.particle_scan_fresh(
                    plane, [leg.teleport.landing] + [stop.position for stop in leg.stops])
                if turn_stopped(self.config):
                    return 'time'
                protected = self.particle_protected(plane.id)
                if any(math.dist(t.position, p) <= PROTECTED_CAMP_M for t in leg.targets for p in protected):
                    logger.info(f'A special kibo near the leg of {leg.teleport.cn}, it is skipped')
                    continue
                if not deadline.started():
                    logger.info(f'Farming starts, {deadline.limit / 60:.0f} min')
                    deadline.start()
                self.particle_leg_targets, self.particle_looked = leg.targets, {}
                run = self.route_run(RoutePlan(plane=plane.id, legs=[leg], unreachable=[]),
                                     self.particle_stop, record=self.particle_record, deadline=deadline,
                                     enough=self.particle_enough)
                self.ui_goto_main()
                if run.done:
                    misses = 0
                    if self.particle_elite_left(leg):
                        ready[id(leg)] = time.time() + ELITE_RESPAWN
                        legs.insert(index, (plane, leg))
                elif run.failed:
                    misses += 1
                if misses >= self.FAILURES_IN_ROW:
                    logger.warning('Too many legs without a camp cleared in a row')
                    return 'camps'
                if run.aborted in ('time', 'enough'):
                    return run.aborted
        except ParticleFarmOver as e:
            logger.info(f'Particle farm over: {e}')
            return 'team'
        return 'camps'

    def particle_elite_left(self, leg):
        """
        Returns:
            bool: If a leg goes to an elite that comes back today
        """
        return any(is_elite(t) and BossDailyRecord.for_config(self.config).remaining(elite_boss(t).id)
                   for t in leg.targets)

    def particle_wait(self, seconds, deadline):
        """
        Stand until an elite is back, nothing else is left to do meanwhile

        Pages:
            in: page_main
            out: page_main
        """
        wait = Timer(seconds).start()
        logger.info(f'Only elites are left, the next one is back in {seconds:.0f} s')
        for _ in self.loop(timeout=seconds + 5):
            self.device.stuck_record_clear()
            if wait.reached() or turn_stopped(self.config) or deadline.started() and deadline.reached():
                break

    def particle_leave_combat(self):
        """
        Out of the fight before any menu: a retreat at low HP leaves the camp's kibo on the character, and 编队
        does not open in combat (live 12-15 21:46: MENU_GOTO_TEAM tapped until GameTooManyClickError).

        Returns:
            bool: If out of the fight
        """
        return self.field_leave_combat(seconds=LEAVE_SECONDS, clear_frames=CLEAR_FRAMES)

    def particle_squad(self, enable):
        """
        The strongest trio for the camps, and back afterwards (TeamSet.team_combat). Going back is never fatal:
        the squad to go back to stays in the team file, the next run (or any task's combat scope) restores it.
        """
        if not self.config.ParticleFarm.CombatSquad:
            return
        from tasks.tool.team import TeamSet, combat_pending
        if not enable and not combat_pending(self.config.config_name):
            return
        try:
            TeamSet(config=self.config, device=self.device).team_combat(enable)
        except GameTooManyClickError as e:
            if enable:
                raise
            logger.warning(f'The squad could not be switched back ({e}), the next run does it')
            self.device.click_record_clear()
            self.ui_goto_main()

    def particle_capture(self, name):
        """A screenshot for the owner and the next fix, log/particle/<time>_<name>.png, the UID masked"""
        image = self.device.image
        if image is None:
            return ''
        file = save_frame(image, 'particle', name)
        logger.info(f'Saved {file}')
        return file

    @alasio_task('ParticleFarm')
    def run(self):
        # The camps that drop particles are all of groupType 0. Under SpecialKibo.Unproven strict each one is fought
        # only after a mount scan next to it showed no special kibo (field_fight, special_clear_scan)
        self.particle_update()
        before = dict(self.particle_amounts or {})
        if before and particles_reached(before, self.particle_caps, self.particle_target, self.particle_chosen):
            logger.info('Every chosen particle is at its target')
            self.config.task_delay(server_update=True)
            return
        weights = {CURRENCY_PARTICLE[c]: round(w, 2) for c, w in self.particle_weights.items()}
        logger.attr('ParticleWeights', weights)

        self.particle_record = RouteRecord.for_config(self.config.config_name)
        self.particle_gain = ParticleGain()
        # Started by particle_sweep with the first leg
        deadline = TurnLimit(self.config, self.config.ParticleFarm.TimeLimit * 60)
        teleports = self.world_teleports_load()
        ended = 'time'
        if not turn_stopped(self.config):
            self.particle_squad(True)
            ended = self.particle_sweep(deadline)
        self.particle_record.save()
        self.world_teleports_save(teleports)
        logger.attr('ParticleFarmEnd', f'{ended}, {self.particle_gain.cleared} camps')
        gain = 0
        if self.particle_leave_combat():
            self.particle_squad(False)
            if self.particle_gain.cleared or not turn_stopped(self.config):
                # The reading takes a minute, nothing changed if a stop came before the first camp
                self.particle_update()
            if before and self.particle_amounts:
                gain = sum(max(self.particle_amounts.get(c, 0) - before.get(c, 0), 0) for c in CURRENCY_PARTICLE)
                logger.attr('ParticleGain', {CURRENCY_PARTICLE[c]: self.particle_amounts.get(c, 0) - before.get(c, 0)
                                             for c in CURRENCY_PARTICLE})
        else:
            # No menu opens in a fight: the squad goes back and the gain is read on the next run
            logger.warning('Still in a fight: the squad and the particles wait for the next run')
        self.particle_dashboard(gain=gain)
        if self.particle_gain.cleared:
            self.config.task_call('DailyQuest', force_call=False)
            self.config.task_call('BattlePass', force_call=False)
        if self.particle_amounts and particles_reached(self.particle_amounts, self.particle_caps,
                                                       self.particle_target, self.particle_chosen):
            self.config.task_delay(server_update=True)
        elif not before and not self.particle_amounts:
            # Nothing tells when it is enough (no 元素石炉 yet, an unreadable panel): one run a day, not one an hour
            logger.warning('The particles were not readable before and after the run, next run tomorrow')
            self.config.task_delay(server_update=True)
        elif ended == 'time':
            turn_delay(self.config, more=True)
        else:
            self.config.task_delay(minute=NEXT_RUN_MINUTES, server_update=True)
