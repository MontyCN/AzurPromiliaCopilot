"""
CN 守卫金质宝箱 guarded by wild kibo that never fight: take them out of the camp by 星结, never by an attack.

What the CN 1.0.1 tables say about the 14 camps left of this kind (camp_roster.KIBO), and PL20286 (KIBO_CHASER):
- Every guard is a catchable wild kibo (enemy.petId set, petCategory 5) with catchHp 0: no weakening is needed.
- Every member has world_obj_property 2019 or 2020: IsAggressive 0, alertStateType 0, no alert gain, and no chase
  subtree in world_ai. They never start a fight, so the guarded camp stays sealed while the solver waits for one,
  and the plate guard of camps.py left as soon as their plates showed (PL10311, PL20288, PL20289, ...).
- 星结 is refused in a fight ("进入战斗中，无法星结奇波"), and the owner's rule keeps every open-world flow
  from starting one with a kibo. So the guards are caught one by one with the cheapest card above
  KiboCatch.CardReserve.
- groupType 0 (13 of them): a special kibo (异色 / 星彩 / 珍迹) can spawn among the guards. Before every approach the
  census and one big-map view around the camp are checked for its marker; one within PROTECTED_M ends the visit.
  Every level tag in view must name a roster species and every plate icon needs such a tag, or nothing is thrown.
- Whether a caught guard counts for the seal is not in the tables (the 宝箱怪 guide says 击败或者星结 for its own
  chests). The chest is logged before and after every catch; with the whole group caught and the chest still
  sealed the catch path stops for the rest of the run and never falls back to an attack.
- PL20286: one of its three bats has world_obj_property 2001 (weak alert within 10 m, strong within 5 m) and a chase
  tree; the camp lies 14.7 m from a level 70 boss that every fight there pulled in. Its two passive bats and the
  chaser itself are caught from the chest, 7.8 m from their spawn, before anything fights.
"""
import math
import time

from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from tasks.chest.chest import CHEST_INTERACTIONS
from tasks.combat.enemy import enemy_bars
from tasks.explore.minigames.camp_labels import CONFIRMED, DUPLICATE, EMPTY, PENDING, CampLabels, unlabelled_plates
from tasks.explore.minigames.camp_roster import KIBO_CHASER
from tasks.map.resource.resource import bearing
from tasks.map.world.world import DONE, FAILED, SKIP

# The catch path is kept but off: live 12-15 08:50 / 08:53 the cheapest card showed 0.7 % at PL20288's Lv.66/68
# guards and 0.4 % at PL20307's Lv.57, both throws missed. The guards are defeated instead (camp_defeat.py)
CATCH_GUARDS = False
# Throws at one guard before the next look; a miss costs nothing, a hit that breaks free costs the card
THROWS = 3
# Star-link visits per camp: one per guard and one more for each that was not caught
VISITS = 6
# The guards stand around their object; the catch starts from no farther than this, metres
CATCH_FROM = 18.
# Walks towards the spawn of passive guards whose tags were not read, and where they end, metres
CLOSER = 2
CLOSE_ENOUGH = 3.
# Seconds to read the tags on two different screenshots, and turns of the camera to look for the rest
READ_SECONDS = 9.
LOOK_TURNS = 2
LOOK_TURN = 126.
# Where the big map is not covered by its own buttons and panels. It opens at 50 %, centred on the character, where
# PROTECTED_M is 84 px on 新芽山谷 and on 弗利斯城邦
MAP_CLEAR = (200, 120, 1080, 600)
# Reading status of a screenshot with a fight on it
COMBAT = 'combat'
# Results of KiboCatchUI.catch() that end the catch path for the run
STOPS = {'no_card': 'no 星结卡 above KiboCatch.CardReserve', 'card_unreadable': 'star-link card not confirmed',
         'box_full': '奇波小屋已满'}


class ChestState:
    def __init__(self, rows, near, sealed):
        # Rows of the chest interaction at hand, distance of the nearest chest indicator, its ring of gold links
        self.rows = rows
        self.near = near
        self.sealed = sealed

    def __str__(self):
        return f'rows={self.rows} indicator={self.near}m sealed_ring={self.sealed}'


def chest_state(ui):
    """
    Returns:
        ChestState: What the screen shows of the chest: rows of 开启 at hand, the chest indicator and its ring of
            gold links (camp_chest.linked_lid) on a sealed one
    """
    from tasks.chest.indicator import chest_indicators
    from tasks.explore.minigames.camp_chest import linked_lid

    image = ui.device.image
    rows = ui.interact_rows(CHEST_INTERACTIONS)
    icons = chest_indicators(ui)
    lid = any(linked_lid(image, icon) for icon in icons)
    near = min((icon.distance for icon in icons), default=None)
    return ChestState(len(rows), near, lid)


def special_near(ui, spec, guard):
    """
    The owner's rule before every approach: a special or rare kibo seen near the guards.

    Returns:
        str | None: Why the camp is left: a census row within PROTECTED_M, a marker of one on the big map around the
            camp, or a big map that did not show the camp. None if neither is there

    Pages:
        in: page_main
        out: page_main
    """
    from module.config.config_file import ConfigFile
    from tasks.map.keywords import MapPlane
    from tasks.stroll.census import KIBO_KINDS, PROTECTED_M, Census

    if ui.field_special_kibo() is not None:
        return 'special kibo in the census near the camp'
    plane = MapPlane.find(spec.plane)
    if not ui.bigmap_plane_set(plane):
        ui.ui_goto_main()
        return 'big map did not open on the camp plane'
    # All marker types: a marker is named by the icon it matches best, a kibo icon alone names other markers too.
    # The view is the one bigmap_markers() localised now, never one left from an earlier visit of the map.
    ui.view = None
    markers = ui.bigmap_markers()
    view = getattr(ui, 'view', None)
    covered = view is not None and all(
        view.contains(guard[0] + dx, guard[1] + dz, MAP_CLEAR)
        for dx, dz in ((-PROTECTED_M, 0.), (PROTECTED_M, 0.), (0., -PROTECTED_M), (0., PROTECTED_M)))
    ui.ui_goto_main()
    census = Census(ConfigFile(ui.config, 'census'))
    found = None
    for marker in markers:
        kind = KIBO_KINDS.get(marker.kind.id) if marker.kind is not None else None
        if kind is None or marker.position is None:
            continue
        census.add(spec.plane, kind, marker.position)
        if math.dist(marker.position, guard[:2]) <= PROTECTED_M:
            logger.warning(f'T12 pl={spec.id}: {kind} marker at {marker.position} beside the guards, never caught')
            found = kind
    census.save()
    if found:
        return f'{found} marker within {PROTECTED_M:.0f} m'
    if not covered:
        return 'big map view did not cover the camp'
    return None


def _busy(ui):
    image = ui.device.image
    return (not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat() or ui.is_combo()
            or ui.is_auto_fighting() or bool(enemy_bars(image)))


def read_guards(ui, reader, timeout=READ_SECONDS, corridor=None):
    """
    Returns:
        Reading: CONFIRMED (only roster tags, on two different screenshots), EMPTY on two in a row, or the last
            other reading when the time is up. Plates without a tag of their own make a reading unknown
    """
    from tasks.explore.minigames.camp_labels import UNKNOWN, Reading

    reader.reset()
    empty = 0
    last = Reading(UNKNOWN)
    for _ in ui.loop(skip_first=False, timeout=timeout):
        if _busy(ui):
            # A fight on screen is no tag reading (PL20288 10:20:31: the remaining ELITE attacking)
            fighting = ui.is_in_main() and not ui.appear(POPUP_CONFIRM)
            return Reading(COMBAT if fighting else UNKNOWN)
        reading = reader.observe(ui.device.image)
        if reading.status == DUPLICATE:
            continue
        stray = unlabelled_plates(ui.field_kibo_plates(), reading) if reading.status in (PENDING, CONFIRMED) else []
        if corridor is not None:
            # Plates whose tag was not read, standing where the camp's guards patrol (camp_defeat.in_corridor)
            stray = [plate for plate in stray if not corridor(plate)]
        if stray:
            reader.reset()
            reading = Reading(UNKNOWN)
        last = reading
        if reading.status == CONFIRMED:
            return reading
        empty = empty + 1 if reading.status == EMPTY else 0
        if empty >= 2:
            return reading
    return last


def catch_camp_guards(ui, spec, roster, reward, guard, deadline):
    """
    Args:
        ui (WorldMinigames):
        spec (MinigameSpec): A CN T12 challenge with camp_roster(spec).catchable
        roster (CampRoster):
        reward (tuple): The chest, world (x, z, y)
        guard (tuple): The guard object, world (x, z, y)
        deadline (float): time.monotonic() of the end of the visit

    Returns:
        str | None: DONE, FAILED or SKIP; None when no guard is left in view and the chest was not reached, for the
            ordinary approach of camps.clear_camp to go on

    Pages:
        in: page_main, in the camp
        out: page_main
    """
    stop = getattr(ui, '_mg_camp_catch_stop', None)
    if stop:
        logger.info(f'T12 pl={spec.id}: catch path stopped for this run, {stop}')
        return FAILED
    # The follower kibo is put away before the first throw (PL11020, PL20288: a big follower beside the character
    # hides the guards, as in the kibo hunt) and brought back when the camp is left
    ui._mg_camp_follower = None
    try:
        return _catch_guards(ui, spec, roster, reward, guard, deadline)
    finally:
        if ui._mg_camp_follower == 'out' and ui.is_in_main():
            ui.follower_set(True)


def _catch_guards(ui, spec, roster, reward, guard, deadline):
    from tasks.explore.minigames.camps import _position
    from tasks.kibo.catch import wild_fly_sweep

    reserve = int(ui.config.cross_get('KiboCatch', 'KiboCatch', 'CardReserve', default=5))
    extra = {'sweep': wild_fly_sweep, 'use_plates': False} if roster.plateless else {}
    reader = CampLabels(roster)
    if not reader.names:
        return FAILED
    logger.info(f'T12 pl={spec.id}: {roster.members} passive wild kibo guard the chest, catching them '
                f'(reserve {reserve}, {"sweep" if roster.plateless else "plates"}); chest {chest_state(ui)}')
    caught = visits = turns = closer = 0
    while visits < VISITS and time.monotonic() < deadline - 15.:
        if _busy(ui):
            logger.info(f'T12 pl={spec.id}: not on a quiet world HUD, no star-link')
            if not ui.is_in_main() or ui.appear(POPUP_CONFIRM):
                return FAILED
            # PL20286: its chasing bat (world_obj_property 2001, weak alert within 10 m) attacked first. That
            # fight is camps._camp_fight's, bounded away from the neighbouring boss.
            return None if roster.kind == KIBO_CHASER else SKIP
        here = _position(ui)
        if here is None or math.dist(here, guard[:2]) > CATCH_FROM:
            logger.info(f'T12 pl={spec.id}: no position within {CATCH_FROM:.0f} m of the guards ({here})')
            return FAILED
        if turns:
            ui.joystick.camera_turn(LOOK_TURN)
        elif math.dist(here, guard[:2]) > 1.:
            ui.camera_set(bearing(here, guard), threshold=20, trials=2)
        reading = read_guards(ui, reader)
        if reading.status == EMPTY:
            if turns >= LOOK_TURNS:
                break
            turns += 1
            logger.info(f'T12 pl={spec.id}: no guard tag in view, looking around ({turns}/{LOOK_TURNS})')
            continue
        if reading.status != CONFIRMED:
            # PL20313 16:59: 啵啵丁's 11 px name read as 吸版丁 / 吸暖丁 from 20 m. The passive guards let us walk up
            # to their spawn for a larger tag; the chasing bat of PL20286 does not.
            if (closer < CLOSER and roster.passive and math.dist(here, guard[:2]) > CLOSE_ENOUGH
                    and time.monotonic() < deadline - 60.):
                closer += 1
                logger.info(f'T12 pl={spec.id}: tags not read as guards ({reading.status}), closer to the spawn '
                            f'({closer}/{CLOSER})')
                ui._mg_move_to(spec.plane, guard, threshold=CLOSE_ENOUGH, speed='walk', allow_fly=False, timeout=10.)
                continue
            logger.warning(f'T12 pl={spec.id}: a tag in view is not a known guard ({reading.status}), no throw')
            return SKIP
        # Every approach: the census and the big map, then the tags again on the view the throw starts from
        reason = special_near(ui, spec, guard)
        if reason:
            logger.warning(f'T12 pl={spec.id}: leaving the camp, {reason}')
            return SKIP
        reading = read_guards(ui, reader)
        if reading.status != CONFIRMED:
            logger.warning(f'T12 pl={spec.id}: guards not confirmed again after the big map ({reading.status})')
            return SKIP if reading.status != EMPTY else FAILED
        turns = 0
        visits += 1
        logger.info(f'T12 pl={spec.id}: guards {[tag[:2] for tag in reading.guards]}, '
                    f'catch {visits}/{VISITS}; chest before: {chest_state(ui)}')
        if ui._mg_camp_follower is None:
            ui._mg_camp_follower = ui.follower_state()
            if ui._mg_camp_follower == 'out':
                ui.follower_set(False)
        result = ui.catch(card='cheapest', reserve=reserve, throws=THROWS, step_up=False, **extra)
        ui._mg_settle(1.)
        logger.info(f'T12 pl={spec.id}: catch {visits} {result}; chest after: {chest_state(ui)}')
        if result in STOPS:
            ui._mg_camp_catch_stop = STOPS[result]
            logger.warning(f'T12 pl={spec.id}: {STOPS[result]}, stopping the catch path for this run')
            return FAILED
        if result == 'refused':
            return FAILED
        if result == 'caught':
            caught += 1
            if ui.interact_rows(CHEST_INTERACTIONS) and ui.interact_until_gone(CHEST_INTERACTIONS, wait=2., settle=.6):
                logger.info(f'T12 pl={spec.id}: chest opened after {caught} caught')
                ui.chest_count += 1
                return DONE
    if not caught:
        logger.info(f'T12 pl={spec.id}: nothing caught in {visits} star-link visits')
        return FAILED if visits else None
    return _open_after_catch(ui, spec, roster, reward, caught, deadline)


def _open_after_catch(ui, spec, roster, reward, caught, deadline):
    """No guard left in view: the chest decides whether a catch counts."""
    from tasks.explore.minigames.camps import _position

    here = _position(ui)
    if here is not None and math.dist(here, reward[:2]) > 1.4 and time.monotonic() < deadline:
        ui._mg_move_to(spec.plane, reward, threshold=1.4, speed='walk', allow_fly=False, timeout=15.)
        ui._mg_settle(1.)
        here = _position(ui)
    state = chest_state(ui)
    logger.info(f'T12 pl={spec.id}: {caught}/{roster.members} caught, no guard in view, at '
                f'{None if here is None else round(math.dist(here, reward[:2]), 2)} m from the chest: {state}')
    if here is None or math.dist(here, reward[:2]) > 1.8:
        return None
    if ui.interact_rows(CHEST_INTERACTIONS):
        if ui.interact_until_gone(CHEST_INTERACTIONS, wait=2., settle=.6):
            logger.info(f'T12 pl={spec.id}: chest opened after {caught} caught')
            ui.chest_count += 1
            return DONE
        return FAILED
    if caught >= roster.members and state.sealed:
        ui._mg_camp_catch_stop = f'PL{spec.id} still sealed with all {caught} guards caught'
        logger.warning(f'T12 pl={spec.id}: chest still sealed with the whole group caught, a catch does not '
                       f'unseal it; stopping the catch path for this run')
    return FAILED
