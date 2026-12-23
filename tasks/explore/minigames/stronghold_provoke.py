"""
T29 guards that hover in view and never attack: start the bout with the challenge's own group, under strict checks.

PL11024 12-15 01:00 / 02:22 / 03:02 and PL20093 03:45: the guard birds (旋风鹰, 火烈鹰 ELITE) hovered a few metres
from the character with their HP bars up, HP stayed full, and the solver, which never starts a fight, gave up
(stronghold_bank._view, FirstView). T29 counts defeats, so they are not caught. Coordinator's decision
(2026-12-15): `field_fight(provoke=True)` only when all of these hold on the same screenshots:

1. The objective (清理群落内的奇波 n/N with N groups, and the treasure row) is confirmed on two screenshots and reads
   fewer than N groups cleared.
2. The members of these groups carry no name on their bars (enemy.hpBarName 0), so the target is the challenge's own
   by where it is: the line of sight to an enemy bar, from the minimap fix, passes within PATROL of a spawn of the
   challenge's groups no farther than SPAWN_M; where two or more bar levels are readable they are the same.
3. No plate or tag of another kibo in view (PlateGate verdict clear), no special kibo near: the verdict stop wins,
   before and during the fight (FieldCombat checks field_special_kibo() every look, and the gate keeps plates of
   other kibo, 异色 / 星彩 names among them, in every check).

Anything unread or ambiguous: no provoke; the camera turns to the nearest spawn and reads again.
"""
import math
import time

from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from tasks.combat.enemy import enemy_bars
from tasks.combat.field import FIELD_REFUSED
from tasks.map.resource.resource import angle_diff, bearing
from tasks.map.world.world import FAILED, SKIP

# Metres from a group spawn to the line of sight of a bar: world_obj_property 2001 of these members patrols 6 m
# around its spawn, flying a little wider. PL11024 03:02: the 火烈鹰 hovered at 56° while its spawn, 5.5 m away,
# lay at 331°, so a bearing to the spawn itself never matched. And metres to that spawn
PATROL = 8.
SPAWN_M = 20.
# Screen px per radian of the camera, as for the kibo plates (tasks/kibo/kibo.py)
FOCAL_PX = 623.5
# Seconds to look for a target, and turns towards a spawn in that time
LOOK_SECONDS = 9.
TURNS = 2
# Seconds of one provoked bout; the objective loop rereads the HUD after it
BOUT_SECONDS = 30.
# A flying group out of view: camera steps, degrees, and seconds of the sweep before the visit fails
SWEEP_STEP = 84.
SWEEP_SECONDS = 40.


def bar_bearing(camera, bar):
    """World bearing of an enemy bar seen from a camera bearing."""
    return (camera + math.degrees(math.atan((bar.center[0] - 640) / FOCAL_PX))) % 360


def ray_gap(here, heading, point):
    """
    Returns:
        float: Metres between a point and the line of sight from `here` along a bearing, inf behind the viewer
    """
    ahead = bearing(here, point)
    diff = math.radians(abs(angle_diff(heading, ahead)))
    if diff > math.pi / 2:
        return math.inf
    return math.dist(here, point[:2]) * math.sin(diff)


def own_bar(fix, bars, spawns):
    """
    Returns:
        EnemyBar | None: The widest bar whose line of sight crosses the patrol area of a spawn of the challenge's
            groups within SPAWN_M, None if none does
    """
    if fix.position is None or fix.camera is None:
        return None
    near = [spawn for spawn in spawns if math.dist(fix.position, spawn[:2]) <= SPAWN_M]
    for bar in bars:
        heading = bar_bearing(fix.camera, bar)
        if any(ray_gap(fix.position, heading, spawn) <= PATROL for spawn in near):
            return bar
    return None


def same_level(image):
    """
    Returns:
        bool: False when two readable bar levels differ (a stranger among the guards). The bars' tags have no name
    """
    from tasks.explore.minigames.camp_labels import read_labels

    levels = {label.level for label in read_labels(image) if not label.name and label.level is not None}
    return len(levels) <= 1


def provoke_hovering(ui, spec, objectives, deadline):
    """
    Args:
        ui (WorldMinigames):
        spec (MinigameSpec): PL11024 or PL20093 (CN)
        objectives (callable): () -> (cleared, found) | None, the objective HUD of this screenshot
        deadline (float):

    Returns:
        str: 'fought' after a provoked bout, SKIP for a special kibo or another kibo beside the guards,
            FAILED if no bout could start under the checks

    Pages:
        in: page_main
        out: page_main
    """
    # Installed by stronghold.clear_stronghold (challenge_plates.challenge_gate)
    gate = getattr(ui, '_mg_plate_gate', None)
    groups = spec.objects_by_tag('monster')
    spawns = [spec.object_world_pos(o) for o in groups]
    if gate is None or not spawns:
        return FAILED
    turns = 0
    end = min(deadline, time.monotonic() + LOOK_SECONDS)
    for _ in ui.loop(skip_first=False, timeout=LOOK_SECONDS + 3.):
        if time.monotonic() >= end:
            break
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM):
            return FAILED
        state = objectives()
        gate.hud(state is not None)
        verdict = gate.verdict(ui)
        if verdict == 'stop':
            logger.warning(f'T29 pl={spec.id}: special kibo near, no provoke')
            return SKIP
        image = ui.device.image
        fix = ui.minimap.update(image, rotation=False)
        if (not fix.local or fix.plane != spec.plane or fix.position is None or fix.camera is None
                or fix.similarity < .68 or fix.inlier < .42):
            continue
        bars = enemy_bars(image)
        target = own_bar(fix, bars, spawns) if bars else None
        ready = (gate.confirmed and state is not None and state[0] < len(groups) and verdict == 'clear'
                 and target is not None and same_level(image))
        if not ready:
            if verdict == 'pause' or target is not None or turns >= TURNS:
                continue
            # Unread: face the nearest spawn of the groups and read again
            spawn = min(spawns, key=lambda p: math.dist(fix.position, p[:2]))
            turns += 1
            logger.info(f'T29 pl={spec.id}: no own guard bar read, facing the spawn at {spawn[:2]} ({turns}/{TURNS})')
            ui.camera_set(bearing(fix.position, spawn), threshold=20, trials=2)
            continue
        heading = bar_bearing(fix.camera, target)
        logger.info(f'T29 pl={spec.id}: hovering guard at {heading:.0f}°, objective {state}, provoking the bout')
        return _bout(ui, spec, heading, deadline)
    return FAILED


def _bout(ui, spec, heading, deadline):
    """Face a verified guard and provoke one bout. A special kibo near ends it at once."""
    from tasks.explore.minigames.camp_boundary import PursuitStopped
    from tasks.explore.minigames.stronghold_edge import SITES, guard_bout

    ui.camera_set(heading, threshold=15, trials=2)
    timeout = min(BOUT_SECONDS, deadline - time.monotonic())
    # WorldMinigames.field_special_kibo raises PursuitStopped while this is set
    ui._mg_provoked = True
    try:
        if spec.id in SITES or spec.id == 11024:
            result = guard_bout(ui, spec, timeout=timeout, provoke=True)
        else:
            result = ui.field_fight(provoke=True, timeout=timeout, shiny_action='abort')
    except PursuitStopped as exc:
        ui.device.screenshot_interval_set()
        logger.warning(f'T29 pl={spec.id}: provoked bout stopped, {exc}')
        result = exc.result
    finally:
        ui._mg_provoked = False
    logger.info(f'T29 pl={spec.id}: provoked bout {result}')
    if result in FIELD_REFUSED:
        return SKIP
    return 'fought' if result in ('win', 'none', 'timeout') else FAILED


def group_tag(image, gate):
    """
    Returns:
        tuple | None: (x, y, height) of the largest tag naming a species of the challenge's groups, None if none
    """
    from tasks.explore.minigames.camp_labels import name_of, read_labels

    tags = [label for label in read_labels(image)
            if label.level is not None and label.name and name_of(label.name, gate.names, gate.every) is not None]
    if not tags:
        return None
    label = max(tags, key=lambda t: t.h)
    return label.x, label.y, label.h


def sweep_for_group(ui, spec, objectives, deadline):
    """
    PL11020 12-15 09:00: at the nest with 0/1 on the HUD and no bird in view; after the one spawn was looked at the
    visit failed. The group flies: sweep the camera in SWEEP_STEP steps for up to SWEEP_SECONDS, reading bars and tags
    at each step, and provoke a bout only under provoke_hovering's checks: a confirmed unfinished objective, no
    special kibo, no other kibo (gate verdict clear), and either a tag naming one of the groups' species or a bar in
    the 8 m corridor of a group spawn with agreeing levels.

    Returns:
        str: 'fought', 'engaged' when the group attacked first (the objective loop takes it), SKIP, or FAILED once the
            sweep found nothing
    """
    from tasks.explore.minigames.camp_defeat import tag_bearing

    gate = getattr(ui, '_mg_plate_gate', None)
    groups = spec.objects_by_tag('monster')
    spawns = [spec.object_world_pos(o) for o in groups]
    if gate is None or not spawns:
        return FAILED
    logger.info(f'T29 pl={spec.id}: no guard in view, sweeping for the flying group')
    end = min(deadline, time.monotonic() + SWEEP_SECONDS)
    while time.monotonic() < end:
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM):
            return FAILED
        state = objectives()
        gate.hud(state is not None)
        verdict = gate.verdict(ui)
        if verdict == 'stop':
            logger.warning(f'T29 pl={spec.id}: special kibo near, sweep ended')
            return SKIP
        image = ui.device.image
        if ui.is_combo() or ui.is_field_combat():
            return 'engaged'
        fix = ui.minimap.update(image, rotation=False)
        usable = (fix.local and fix.plane == spec.plane and fix.position is not None and fix.camera is not None
                  and fix.similarity >= .68 and fix.inlier >= .42)
        if (usable and gate.confirmed and state is not None and state[0] < len(groups) and verdict == 'clear'):
            tag = group_tag(image, gate)
            if tag is not None:
                logger.info(f'T29 pl={spec.id}: group tag in view, objective {state}')
                return _bout(ui, spec, tag_bearing(fix.camera, tag), deadline)
            bars = enemy_bars(image)
            target = own_bar(fix, bars, spawns) if bars else None
            if target is not None and same_level(image):
                logger.info(f'T29 pl={spec.id}: group bar in the spawn corridor, objective {state}')
                return _bout(ui, spec, bar_bearing(fix.camera, target), deadline)
        ui.joystick.camera_turn(SWEEP_STEP)
        ui._mg_settle(.6)
        ui.device.screenshot()
    logger.info(f'T29 pl={spec.id}: sweep found no guard in {SWEEP_SECONDS:.0f}s')
    return FAILED
