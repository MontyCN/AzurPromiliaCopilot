"""
CN 守卫金质宝箱 guarded by passive wild kibo (camp_roster.KIBO): defeat them. No card is ever thrown.

Live 12-15 08:50 / 08:53 (wave cl): the star-link catch of camp_catch.py was no way: PL20288's Lv.66/68 guards and
PL20307's Lv.57 ones showed a 0.7 % / 0.4 % rate with the cheapest card, both throws missed and the chests stayed
sealed. Coordinator's decision (2026-12-15): the guards are defeated, as the game's own guide allows for guarded
treasure (击败或者星结); the owner's rule forbids only 异色 / 星彩 / 珍迹 / special kibo, ordinary wild kibo may be
fought. Before every bout:

1. The tags in view name only the camp's guard species from the tables, on two screenshots (camp_labels), every plate
   with its own tag. Tags too small or blank to read are allowed only where the plate's line of sight crosses the
   camp's spawn corridor (stronghold_provoke.PATROL, SPAWN_M); passive guards are walked up to first for a larger tag.
2. The census and a fresh big-map view: a special or rare kibo marker within 40 m ends the visit and is recorded.
3. The tags again, then the camera faces a guard and FieldCombat provokes the bout (field_fight(provoke=True)).
   During it a special kibo near ends it at once (WorldMinigames.field_special_kibo), and the plate gate keeps the
   plate of any other kibo in every check, so nothing is pressed beside it.

The chest state is logged before and after every bout, as for the catch path.
"""
import math
import time

from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from tasks.chest.chest import CHEST_INTERACTIONS
from tasks.combat.field import FIELD_REFUSED
from tasks.explore.minigames.camp_catch import (
    CATCH_FROM, CLOSE_ENOUGH, CLOSER, COMBAT, chest_state, read_guards, special_near)
from tasks.explore.minigames.camp_labels import CONFIRMED, EMPTY, CampLabels
from tasks.map.resource.resource import bearing
from tasks.map.world.world import DONE, FAILED, SKIP

# Provoked bouts per visit (answering ones last while the guards attack), and seconds of one
BOUTS = 4
BOUT_SECONDS = 90.
# Camera steps of the look for guards out of view, degrees, and how many (one full turn)
LOOK_STEP = 60.
LOOK_STEPS = 6
# Before a provoke the nearest guard's tag must be this tall, px, reached by up to CLOSE_STEPS runs of CLOSE_PULSE s,
# each followed by a reading of up to CLOSE_READ s. PL20288: 14-20 px out of reach, 30-35 px beside the character
PROVOKE_TAG = 24
CLOSE_STEPS = 4
CLOSE_PULSE = .8
CLOSE_READ = 5.
# PL20297 12-16 18:24: the small 啵啵丁's tag stayed 14-16 px a few metres off and each run went past it and lost it.
# Under SMALL_TAG px it is closed in on at walking pace in SMALL_PULSE s steps, up to SMALL_STEPS, and a lost tag is
# looked for once more facing where it was. The bout still starts only on a confirmed tag
SMALL_TAG = 18
SMALL_PULSE = .5
SMALL_STEPS = 8
# Looks from another angle at a view whose tags were not read, before it ends the visit
UNKNOWN_LOOKS = 2
# Points around the guard spawn walked to when a full look finds no guard: the passive members patrol 6 m around it
SEARCH = ((6., 0.), (0., 6.), (-6., 0.), (0., -6.))
# Metres from the chest beyond which an answering bout first goes back to it
FIGHT_FROM = 6.
# Metres from this challenge's chest within which its row is pressed whatever the fix's exact distance
ROW_FROM = 4.
# Metres a patrol search point's floor may be from the spawn's height
FLOOR_M = 1.5
# Walks back to the camp after a bout that carried the character farther than CATCH_FROM, up to this far
RETURNS = 3
RETURN_FROM = 45.
# Seconds a clear special-kibo scan (census and big map) covers the following bouts
SCAN_FRESH = 60.
# Screen px per radian of the camera (tasks/kibo/kibo.py FOCAL_PX)
FOCAL_PX = 623.5


def tag_bearing(camera, tag):
    """World bearing of the kibo under a level tag (x, y, height): its body sits 1.5 tag heights right of the tag."""
    x, _, h = tag
    return (camera + math.degrees(math.atan((x + 1.5 * h - 640) / FOCAL_PX))) % 360


def in_corridor(ui, spec, guard, plate):
    """A plate whose line of sight from the current fix crosses the patrol corridor of the camp's spawn."""
    from tasks.explore.minigames.stronghold_provoke import PATROL, SPAWN_M, ray_gap

    fix = ui.minimap.update(ui.device.image, rotation=False)
    if (fix.position is None or fix.camera is None or not fix.local or fix.plane != spec.plane
            or fix.similarity < .68 or fix.inlier < .42 or math.dist(fix.position, guard[:2]) > SPAWN_M):
        return False
    heading = (fix.camera + math.degrees(math.atan((plate.body[0] - 640) / FOCAL_PX))) % 360
    return ray_gap(fix.position, heading, guard) <= PATROL


def defeat_camp_guards(ui, spec, roster, reward, guard, deadline):
    """
    Args:
        ui (WorldMinigames):
        spec (MinigameSpec): A CN T12 challenge with camp_roster(spec).passive
        roster (CampRoster):
        reward (tuple): The chest, world (x, z, y)
        guard (tuple): The guard object, world (x, z, y)
        deadline (float):

    Returns:
        str | None: DONE, FAILED or SKIP; None when no guard was in view and the chest was not reached, for the
            ordinary approach of camps.clear_camp to go on

    Pages:
        in: page_main, in the camp
        out: page_main
    """
    from tasks.explore.minigames.challenge_plates import challenge_gate

    with challenge_gate(ui, spec) as gate:
        # The corridor picks what may be provoked (read_guards). Inside the fight an untagged "plate" does not block,
        # as in T03 / T29: PL20288 12-15 11:45-11:47 paused four times on .70-.71 hits that were the follower's glow
        # outline, background and HUD edges, and the first bout ran into its 90 s timeout
        corridor = lambda plate: in_corridor(ui, spec, guard, plate)  # noqa: E731
        # The follower kibo is put away for the visit, its glow outline was taken for a plate
        follower = ui.follower_state()
        if follower == 'out':
            ui.follower_set(False)
        try:
            return _defeat(ui, spec, roster, reward, guard, deadline, gate, corridor)
        finally:
            if follower == 'out' and ui.is_in_main():
                ui.follower_set(True)


def _defeat(ui, spec, roster, reward, guard, deadline, gate, corridor):
    from tasks.explore.minigames.camps import _position

    reader = CampLabels(roster)
    if not reader.names:
        return FAILED
    logger.info(f'T12 pl={spec.id}: {roster.members} passive wild kibo guard the chest, defeating them; '
                f'chest {chest_state(ui)}')
    bouts = provoked = turns = closer = returns = searched = unknowns = 0
    # PL20307 12-15 13:57: the deer were seen, then lost during the 35 s big-map look that followed. The scan comes
    # first now and covers SCAN_FRESH seconds of bouts; a stale one is renewed before the next provoke
    reason = special_near(ui, spec, guard)
    if reason:
        logger.warning(f'T12 pl={spec.id}: leaving the camp, {reason}')
        return SKIP
    scanned = time.monotonic()
    while time.monotonic() < deadline - 20.:
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM):
            return FAILED
        # PL20307 12-15 19:13:25: the chest offered its row on arrival (rows=1, no ring) and the visit went looking
        # for guards instead. A row at hand is taken first
        if ui.interact_rows(CHEST_INTERACTIONS):
            if ui.interact_until_gone(CHEST_INTERACTIONS, wait=2., settle=.6):
                logger.info(f'T12 pl={spec.id}: chest opened after {bouts} bouts')
                ui.chest_count += 1
                return DONE
            return FAILED
        # Live 08:51:39: the first fix after the star-link HUD closed was unreadable. Give it three frames
        here = None
        for _ in range(3):
            here = _position(ui)
            if here is not None:
                break
            ui._mg_settle(.5)
            ui.device.screenshot()
        if (here is not None and bouts and returns < RETURNS
                and CATCH_FROM < math.dist(here, guard[:2]) <= RETURN_FROM):
            # PL20307 11:51:32: the bout carried the character 29 m off after a fleeing deer
            returns += 1
            logger.info(f'T12 pl={spec.id}: back to the camp from {here} ({returns}/{RETURNS})')
            ui._mg_move_to(spec.plane, reward, threshold=2., speed='run', allow_fly=False, timeout=25.)
            after = _position(ui)
            if after is not None and math.dist(after, here) < 1. and not spec.forbid_fly:
                # PL20313 12-16 11:30:52: the bout ended 20 m off on a lower layer, 'no way to its layer' three
                # times on foot. The camp's challenge allows flight: fly back
                logger.info(f'T12 pl={spec.id}: no way back on foot from {here}, flying to the chest')
                ui._mg_move_to(spec.plane, reward, threshold=2., allow_fly=True, timeout=40.)
            turns = 0
            continue
        if here is None or math.dist(here, guard[:2]) > CATCH_FROM:
            logger.info(f'T12 pl={spec.id}: no position within {CATCH_FROM:.0f} m of the guards ({here})')
            return FAILED
        # PL20283 12-16 14:00-14:06: four bouts each carried the character off; the three walks back were used up by
        # the third and the last bout ended 36 m away. A walk back that arrived counts for nothing
        returns = 0
        if turns:
            ui.joystick.camera_turn(LOOK_STEP)
        elif math.dist(here, guard[:2]) > 1.:
            ui.camera_set(bearing(here, guard), threshold=20, trials=2)
        reading = read_guards(ui, reader, corridor=corridor)
        if reading.status == COMBAT:
            # PL20288 10:20:31 / 10:20:57: after bout 1 the Lv.68 蓝羽西格尼 ELITE kept attacking (HP 4887 -> 3736),
            # the reading came back unknown, a walk to the spawn ran through the fight and the visit was left.
            # Once a bout started, an attack at the camp is the remaining guards': answer it.
            if not gate.confirmed:
                logger.warning(f'T12 pl={spec.id}: a fight before any bout, not the guards\' doing, leaving')
                return SKIP
            if math.dist(here, reward[:2]) > FIGHT_FROM:
                # PL20288 12-15 21:59-22:01: the answering bouts were fought from the river 10-11 m off while the
                # Lv.66 布鲁达 and the Lv.68 ELITE hovered at the chest; each bout ended 'win' or 'timeout' with
                # both alive. Go back to the chest, where the guards stay, before fighting on
                logger.info(f'T12 pl={spec.id}: fighting {math.dist(here, reward[:2]):.0f} m off, back to the chest')
                ui._mg_move_to(spec.plane, reward, threshold=3., speed='run', allow_fly=False, timeout=12.)
            bouts += 1
            outcome = _bout(ui, spec, bouts, provoke=False, deadline=deadline)
            if outcome is not None:
                return outcome
            # PL20288 11:46-11:47: three answering bouts came back 'win' with the Lv.68 ELITE still fighting at 75 %,
            # and the old limit of four bouts ended the visit at a sealed chest. Answering bouts last while the
            # guards attack and time remains
            continue
        if reading.status == EMPTY:
            if turns >= LOOK_STEPS:
                # PL20307 12-15 16:34 (no deer in six looks from the chest) and PL20288 16:32-16:33 (sealed after two
                # bouts, nobody in view): the guards wander their patrol out of sight behind trees and rocks. Walk
                # around the spawn at PATROL_M before giving up, looking around at each point
                point = None
                while searched < len(SEARCH) and point is None:
                    dx, dz = SEARCH[searched]
                    searched += 1
                    point = _search_point(ui, spec, guard, dx, dz)
                if point is not None:
                    logger.info(f'T12 pl={spec.id}: no guard in view, searching the patrol at {point[:2]} '
                                f'({searched}/{len(SEARCH)})')
                    ui._mg_move_to(spec.plane, point, threshold=1.5, speed='walk', allow_fly=False, timeout=12.)
                    turns = 0
                    continue
                break
            turns += 1
            logger.info(f'T12 pl={spec.id}: no guard tag in view, looking around ({turns}/{LOOK_STEPS})')
            continue
        if reading.status != CONFIRMED:
            if closer < CLOSER and math.dist(here, guard[:2]) > CLOSE_ENOUGH and time.monotonic() < deadline - 60.:
                closer += 1
                logger.info(f'T12 pl={spec.id}: tags not read as guards ({reading.status}), closer to the spawn '
                            f'({closer}/{CLOSER})')
                ui._mg_move_to(spec.plane, guard, threshold=CLOSE_ENOUGH, speed='walk', allow_fly=False, timeout=10.)
                continue
            if unknowns < UNKNOWN_LOOKS:
                # PL10168 12-16 09:35-09:36: the 柔风鹰's tag up in a tree, behind the chest's chains, read as 0v.21;
                # an unread view is looked at again from another angle before it ends the visit
                unknowns += 1
                logger.info(f'T12 pl={spec.id}: tags not read as guards ({reading.status}), another look '
                            f'({unknowns}/{UNKNOWN_LOOKS})')
                ui.joystick.camera_turn(LOOK_STEP)
                continue
            logger.warning(f'T12 pl={spec.id}: a tag in view is not a known guard ({reading.status}), no bout')
            return SKIP
        if scanned is None or time.monotonic() - scanned > SCAN_FRESH:
            reason = special_near(ui, spec, guard)
            if reason:
                logger.warning(f'T12 pl={spec.id}: leaving the camp, {reason}')
                return SKIP
            scanned = time.monotonic()
            # PL20307 10:22:52: the deer stood beside the character after the big map, its tag outside the
            # view. Read again, looking around as needed, while the scan stays fresh
            turns = 0
            continue
        if provoked >= BOUTS:
            break
        turns = 0
        bouts += 1
        provoked += 1
        # The guards' plates are attackers from now on, any other kibo's keeps every check (challenge_plates.py)
        gate.confirmed = True
        reading = _close_in(ui, spec, reader, corridor, reading)
        if reading.status == COMBAT:
            # The approach woke the guards: answer them
            outcome = _bout(ui, spec, bouts, provoke=False, deadline=deadline)
            if outcome is not None:
                return outcome
            continue
        if reading.status != CONFIRMED:
            continue
        fix = ui.minimap.update(ui.device.image, rotation=False)
        target = max(reading.guards, key=lambda tag: tag[4])
        if fix.camera is not None:
            ui.camera_set(tag_bearing(fix.camera, target[2:]), threshold=10, trials=2)
        logger.info(f'T12 pl={spec.id}: guards {[tag[:2] for tag in reading.guards]}, provoked bout {provoked}/{BOUTS}')
        outcome = _bout(ui, spec, bouts, provoke=True, deadline=deadline)
        if outcome is not None:
            return outcome
    if not bouts:
        return None
    return _open_after(ui, spec, reward, bouts, deadline)


def _search_point(ui, spec, guard, dx, dz):
    """
    A patrol point around the spawn on the chest's own floor, None if there is none.

    PL20290 12-16 07:29-07:31: one search point lay off the chest's terrace; back from it the walk to the chest stuck
    at 13 m three times and the visit failed. Only points with a single dry floor within FLOOR_M of the spawn's height
    are walked to.
    """
    from tasks.explore.minigames.stronghold import _dry_height

    point = (guard[0] + dx, guard[1] + dz, guard[2])
    if not ui._has_nav_context():
        return point
    mesh = getattr(ui.nav_walk(spec.plane), 'mesh', None)
    if mesh is None or mesh.vertex_y is None or mesh.tags is None:
        return point
    y = _dry_height(mesh, point[:2])
    if y is None or abs(y - guard[2]) > FLOOR_M:
        logger.info(f'T12 pl={spec.id}: patrol point {point[:2]} is off the camp floor ({y}), not searched')
        return None
    return point[0], point[1], y


def _close_in(ui, spec, reader, corridor, reading):
    """
    PL20288 12-15 13:54-13:55: two provoked bouts at a 布鲁达 and the 蓝羽西格尼 under 14-20 px tags, out of reach:
    the lock-on and attacks hit nothing, FieldCombat's two search walks found nothing ('none') and carried the
    character 15 m off. Run at the nearest guard in short pulses until its tag is PROVOKE_TAG px or more (a tag grows
    only close by: 30-35 px within a few metres), reading the tags again after each pulse.

    Returns:
        Reading: The last reading, CONFIRMED to provoke, COMBAT if the guards fight
    """
    step = 0
    while step < (SMALL_STEPS if max(tag[4] for tag in reading.guards) < SMALL_TAG else CLOSE_STEPS):
        step += 1
        target = max(reading.guards, key=lambda tag: tag[4])
        if target[4] >= PROVOKE_TAG:
            break
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if fix.camera is None:
            break
        heading = tag_bearing(fix.camera, target[2:])
        small = target[4] < SMALL_TAG
        logger.info(f'T12 pl={spec.id}: closing in on {target[:2]} at {heading:.0f}°, tag {target[4]} px '
                    f'({step}{", walking" if small else ""})')
        ui.joystick.camera = fix.camera
        with ui.joystick:
            ui.joystick.hold(heading, SMALL_PULSE if small else CLOSE_PULSE, run=not small)
        reading = read_guards(ui, reader, timeout=CLOSE_READ, corridor=corridor)
        if reading.status != CONFIRMED and reading.status != COMBAT and small:
            # Lost beside the character: face where it was and read again
            logger.info(f'T12 pl={spec.id}: small tag lost, looking at {heading:.0f}° again')
            ui.camera_set(heading, threshold=15, trials=2)
            reading = read_guards(ui, reader, timeout=CLOSE_READ, corridor=corridor)
        if reading.status != CONFIRMED:
            break
    return reading


def _bout(ui, spec, bouts, provoke, deadline):
    """
    One FieldCombat bout, provoked at a verified guard or answering the guards' attack.

    Returns:
        str | None: DONE, SKIP or FAILED to end the visit, None to look again
    """
    from tasks.explore.minigames.camp_boundary import PursuitStopped

    logger.info(f'T12 pl={spec.id}: bout {bouts} ({"provoked" if provoke else "answering"}); '
                f'chest before: {chest_state(ui)}')
    ui._mg_provoked = True
    try:
        result = ui.field_fight(provoke=provoke, timeout=min(BOUT_SECONDS, deadline - time.monotonic()),
                                shiny_action='abort')
    except PursuitStopped as exc:
        ui.device.screenshot_interval_set()
        logger.warning(f'T12 pl={spec.id}: bout stopped, {exc}')
        return SKIP
    finally:
        ui._mg_provoked = False
    ui._mg_settle(1.)
    logger.info(f'T12 pl={spec.id}: bout {bouts} {result}; chest after: {chest_state(ui)}')
    if result in FIELD_REFUSED:
        return SKIP
    if result == 'retreat':
        return FAILED
    if ui.interact_rows(CHEST_INTERACTIONS) and ui.interact_until_gone(CHEST_INTERACTIONS, wait=2., settle=.6):
        logger.info(f'T12 pl={spec.id}: chest opened after {bouts} bouts')
        ui.chest_count += 1
        return DONE
    return None


def _open_after(ui, spec, reward, bouts, deadline):
    """No guard left in view: walk to the chest and open it if it is unsealed."""
    from tasks.explore.minigames.camps import _position

    here = _position(ui)
    if here is not None and math.dist(here, reward[:2]) > 1.4 and time.monotonic() < deadline:
        far = math.dist(here, reward[:2]) > CATCH_FROM
        ui._mg_move_to(spec.plane, reward, threshold=1.4, speed='run' if far else 'walk', allow_fly=False,
                       timeout=25. if far else 15.)
        ui._mg_settle(1.)
        after = _position(ui)
        if after is not None and math.dist(after, reward[:2]) > 1.8 and not spec.forbid_fly:
            ui._mg_move_to(spec.plane, reward, threshold=1.4, allow_fly=True, timeout=40.)
            ui._mg_settle(1.)
            after = _position(ui)
        here = after
    state = chest_state(ui)
    logger.info(f'T12 pl={spec.id}: after {bouts} bouts no guard in view, at '
                f'{None if here is None else round(math.dist(here, reward[:2]), 2)} m from the chest: {state}')
    # 12-16 18:33:07 PL20316: the chest row showed with the fix 1.91 m off and the visit was left. The row is the
    # game's own word that the chest is in reach, taken only at this challenge's chest, never a neighbour's
    if here is None or math.dist(here, reward[:2]) > ROW_FROM:
        return None
    rows = ui.interact_rows(CHEST_INTERACTIONS)
    if not rows and math.dist(here, reward[:2]) > 1.8:
        return None
    if rows:
        if ui.interact_until_gone(CHEST_INTERACTIONS, wait=2., settle=.6):
            logger.info(f'T12 pl={spec.id}: chest opened after {bouts} bouts')
            ui.chest_count += 1
            return DONE
    return FAILED
