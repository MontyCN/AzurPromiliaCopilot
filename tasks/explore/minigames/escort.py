"""On-foot exploration challenges with separate start, objective and reward locations."""
from __future__ import annotations

import math
import time
from contextlib import contextmanager
from typing import TYPE_CHECKING

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.explore.asset import MG_RESCUE_ESCORT, MG_RESCUE_GOAL, MG_STRONGHOLD_TREASURE
from assets.story.asset import STORY_AUTO, STORY_HIDE, STORY_SKIP
from module.base.button import get_button
from module.base.lang import game_lang
from module.base.words import variants
from module.ocr.ocr import DigitCounter, Ocr
from tasks.chest.chest import CHEST_INTERACTIONS
from tasks.chest.indicator import SCREEN_CENTRE_X, ChestIndicator, chest_indicators, indicator_position
from tasks.combat.field import FIELD_REFUSED
from tasks.explore.minigames.data import MinigameSpec
from tasks.explore.minigames.dulu import _lane_clearance, drive_dulu, escort_hud, pen_flank, pen_gaps, short_rear
from tasks.explore.minigames.rewards import open_reward as _open_reward
from tasks.map.control.waypoint import GotoController
from tasks.map.keywords import WorldInteraction_120
from tasks.map.resource.resource import angle_diff, bearing
from tasks.map.world.world import DONE, FAILED, SKIP

if TYPE_CHECKING:
    from tasks.explore.minigames.runner import WorldMinigames


class RescueCounter(DigitCounter):
    """The rescue objectives are binary. Recover only the witnessed 0/1 slash substitution."""

    def format_result(self, result):
        if ''.join(result.split()) == '011':
            return 0, 1, 1
        return super().format_result(result)


# Both goals are under the minimap on the normal world HUD. Only read their counters.
OCR_RESCUED = RescueCounter((111, 252, 149, 274), name='OCR_T28_RESCUED')
OCR_ESCORTED = RescueCounter((151, 282, 190, 303), name='OCR_T28_ESCORTED')
# With the task line included, the slash stays legible at night (narrow crop read 0/3 as 013).
OCR_HERD = DigitCounter((23, 248, 147, 274), name='OCR_T26_HERD')
OCR_HERD_SCORE = DigitCounter((555, 94, 720, 159), name='OCR_T26_HERD_SCORE')
# JP: the label ドゥルを連れ戻す is longer, the counter sits further right
OCR_HERD_JP = DigitCounter((23, 248, 230, 274), name='OCR_T26_HERD_JP')
# The round is played by dulu_herd.HerdRound. The fixed order with its measured starts goes once that won live
HERD_PLAN = True
OCR_REPLIES = Ocr((490, 180, 1250, 558), name='OCR_T26_REPLIES')


@contextmanager
def on_foot(ui: WorldMinigames):
    # NAV_FLY=False alone still allows automatic ground mounting on longer escort legs.
    mount = ui.map_mount
    try:
        ui.map_mount = False
        ui._mg_dismount()
        yield
    finally:
        ui.map_mount = mount


def _rescue_hud(ui):
    # PL11004: a bright crystal behind the header dropped the normal
    # similarity to .69. Both objective labels remain on dark strips.
    return escort_hud(ui) or (ui.appear(MG_RESCUE_GOAL) and ui.appear(MG_RESCUE_ESCORT))


def escort_route_target(target):
    """PL20399: use the rescue trigger on the open side of the cage."""
    from dataclasses import replace

    from tasks.explore.minigames.cage_route import _clear_pad, _floor, _samples
    from tasks.explore.minigames.data import minigame_spec
    from tasks.map.route.planner import airwall_crossing_mask
    from tasks.map.route.target import select_targets
    from tasks.map.route.walk import load_walk

    if target.ref != 20399 or target.plane != 101000 or game_lang() != 'cn':
        return target
    spec = minigame_spec(target.ref)
    if not spec or spec.type != 28 or spec.forbid_fly or spec.forbid_mount or target != spec.to_route_target():
        return target
    # 19:25:21: arriving east of the solid cage left a 7.3m walk
    # straight through it under lock. The route never reached trigger02.
    points = []
    for tag, spawner in (('trigger02', 6040030), ('outCagePoint', 6021400), ('cage', 6021880)):
        objects = spec.objects_by_tag(tag)
        if len(objects) != 1 or objects[0].spawner != spawner:
            return target
        points.append(spec.object_world_pos(objects[0]))
    trigger, out, cage = points
    a, b = trigger[:2], out[:2]
    if (cage != spec.pos or not 5. <= math.dist(a, cage[:2]) <= 6. or math.dist(a, b) > 5.
            or airwall_crossing_mask([a], [b, cage[:2]], spec.plane).any()):
        return target
    walk = load_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.vertex_y is None or mesh.tags is None:
        return target
    height = _floor(mesh, a)
    if height is None or abs(height - trigger[2]) > .5 or not _clear_pad(walk, a, height):
        return target
    hazards = select_targets(spec.plane, categories=['enemy_fixed', 'enemy_random', 'boss', 'kibo'])
    if any(math.dist(a, obj.position) < 8. for obj in hazards):
        return target
    line = walk.line(a, b)
    if line.water or line.steep or line.is_blocked:
        return target
    for p in _samples(a, b, .4):
        y = _floor(mesh, p)
        if y is None or abs(y - height) > 1.:
            return target
    path = mesh.route(a, b, heights=(height, out[2]), radius=.6)
    if path.status != 'mesh' or path.points != [b]:
        return target
    return replace(target, position=a, height=height)


def _escort_progress(ui: WorldMinigames, wait_s=3.0, wait_rescue=False) -> tuple[int, int] | None:
    """Require two matching frames. Unknown, awaiting rescue, following and delivered are distinct."""
    previous = None
    for _ in ui.loop(skip_first=False, timeout=Timer(wait_s, count=2)):
        if not ui.is_in_main() or not _rescue_hud(ui):
            previous = None
            continue
        rescued, _, total = OCR_RESCUED.ocr_single_line(ui.device.image)
        escorted, _, needed = OCR_ESCORTED.ocr_single_line(ui.device.image)
        if total != 1 or needed != 1 or not 0 <= escorted <= rescued <= 1:
            previous = None
            continue
        if previous == (rescued, escorted) and (rescued or not wait_rescue):
            return previous
        previous = rescued, escorted
    return None


def _land_at_trigger(ui, spec, trigger):
    """PL20402: a dash after the approach left both flight controls up throughout the fight."""
    if not ui.is_flying():
        return True
    logger.info(f'T28 pl={spec.id}: still flying at the trigger, landing before checking objectives')
    if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.field_special_kibo() is not None:
        return False
    if not ui.ensure_on_foot():
        return False
    previous = None
    for _ in ui.loop(skip_first=False, timeout=Timer(5., count=2)):
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.field_special_kibo() is not None:
            return False
        if ui.is_flying() or ui.is_mounted():
            previous = None
            continue
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (not fix.local or fix.plane != spec.plane or fix.position is None
                or fix.similarity < .68 or fix.inlier < .42 or math.dist(fix.position, trigger[:2]) > 4.):
            previous = None
            continue
        if previous is not None and math.dist(previous, fix.position) <= .35:
            return True
        previous = fix.position
    return False


def _escort_ambush(spec: MinigameSpec):
    # trigger02 is the cage encounter. trigger01 is the ambush, even on routes that turn back.
    # PL 11005 puts trigger01 405 m away, outside its 100 m range. Use its actual group02 instead.
    trigger = spec.objects_by_tag('trigger01')[0]
    group = spec.objects_by_tag('group02')
    if math.hypot(trigger.dx, trigger.dz) > spec.range:
        trigger = group[0]
    return spec.object_world_pos(trigger)


def _escort_fight(ui: WorldMinigames, *, timeout=80, provoke=True) -> str | None:
    if ui.field_special_kibo() is not None:
        return SKIP
    fight = ui.field_fight(provoke=provoke, timeout=timeout, shiny_action='abort')
    if fight in FIELD_REFUSED:
        return SKIP
    if fight not in ('win', 'none'):
        return FAILED
    return None


class _CageBoundary(Exception):
    """Leave a field encounter when it moves out of the verified rescue area."""


class _CageDrift(_CageBoundary):
    """A brief displacement that can be rechecked without moving or provoking."""


def _rescue_frame(image):
    # The generic challenge header also remains visible after changing to T29.
    return bool(not get_button(MG_STRONGHOLD_TREASURE).match(image)
                and get_button(MG_RESCUE_GOAL).match(image) and get_button(MG_RESCUE_ESCORT).match(image))


def _cage_view(image):
    """Compare the play area rather than a changing HUD clock on a frozen video frame."""
    if getattr(image, 'shape', None) == (720, 1280, 3):
        return image[120:540:8, 240:1060:8].tobytes()
    return None


def _guard_check(ui, spec, cage, *, arrival=None, interrupted_frame=None):
    """Only continue an active encounter on fresh evidence of the original guards."""
    from tasks.combat.field import FIELD_RETREAT_HP
    from tasks.explore.minigames.camps import _close_plate

    previous = last_frame = None
    for _ in ui.loop(skip_first=False, timeout=Timer(4., count=2)):
        if (not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_flying()
                or not _rescue_frame(ui.device.image) or ui.field_special_kibo() is not None
                or ui.field_kibo_plates() or _close_plate(ui.device.image)):
            return False
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (not fix.local or fix.plane != spec.plane or fix.position is None
                or fix.similarity < .68 or fix.inlier < .42 or math.dist(fix.position, cage[:2]) > 12.
                or not ui.is_hp_bar() or ui.hp_ratio() < FIELD_RETREAT_HP or not _guard_signal(ui)):
            return False
        if arrival is not None:
            marker, group = arrival
            if (ui.is_mounted() or math.dist(fix.position, marker[:2]) > 3.6
                    or math.dist(fix.position, group[:2]) > 3.5):
                return False
        if arrival is not None or spec.id == 20398:
            # PL11004 and PL20398 both repeated the previous scene.
            frame = _cage_view(ui.device.image)
            if frame is None and (arrival is not None or interrupted_frame is not None):
                return False
            if frame is not None and frame in (interrupted_frame, last_frame):
                continue
            last_frame = frame
        if (OCR_RESCUED.ocr_single_line(ui.device.image) != (0, 1, 1)
                or OCR_ESCORTED.ocr_single_line(ui.device.image) != (0, 1, 1)):
            return False
        if previous is not None and math.dist(previous, fix.position) <= (.35 if arrival is not None else .75):
            return True
        previous = fix.position
    return False


def _waterfall_guards(ui, spec, cage, engaged, timeout):
    """PL20401: stop chasing through the cage towards the waterfall."""
    from tasks.combat.enemy import enemy_bars
    from tasks.explore.minigames.cage_pursuit import watch_cage
    from tasks.explore.minigames.camps import _close_plate, _protected

    guards = spec.objects_by_tag('group01')
    if (spec.type != 28 or spec.plane != 101000 or len(guards) != 1
            or guards[0].spawner != 99010 or guards[0].expand_id != 9510 or ui.device.image is None
            or not ui.is_in_main() or ui.is_flying() or ui.is_mounted() or ui.appear(POPUP_CONFIRM)):
        return FAILED
    if _protected(ui) or _close_plate(ui.device.image):
        return SKIP
    guard = spec.object_world_pos(guards[0])
    previous = getattr(ui.minimap, 'observer', None)
    last = None

    def observe(image, fix):
        nonlocal last
        if previous is not None:
            previous(image, fix)
        if fix.plane != spec.plane:
            raise _CageBoundary
        # 10:00:07: the cage fight stopped as 'near the waterfall or rescue lost' at the cage itself. A cut-in hides
        # the rescue HUD and skill effects spoil single fixes; only a confident fix can end the fight.
        if (not fix.local or fix.position is None or fix.similarity < .68 or fix.inlier < .42
                or not _rescue_frame(image)):
            return
        x, z = fix.position
        # The dry approach reaches 14 m south of the cage. On its north
        # side the same distance is already in the gorge below the fall.
        if math.dist(fix.position, guard[:2]) > 14. or z > cage[1] + 7.5:
            logger.info(f'T28 pl=20401: cage fight at {fix.position}: '
                        f'{math.dist(fix.position, guard[:2]):.1f}m from the guards, past the gorge line '
                        f'{z > cage[1] + 7.5}')
            raise _CageBoundary
        if enemy_bars(image):
            last = None
            return
        # With only the combo counter left, a single lunge took the player
        # from (-121.78,155.36) to (-124.32,162.07). Brake on the approach
        # through the narrow lane, before reaching the cage itself.
        now, frame = time.monotonic(), _cage_view(image)
        if last is not None:
            stamp, prior_z, prior_frame = last
            if frame == prior_frame:
                return
            # 14:50:20: the remaining guard stood by the cage, the fight stepped towards it and this ended the
            # rescue at the cage itself. Only a lunge carrying on past the cage, towards the gorge, stops it.
            if (now - stamp <= 3.5 and prior_z < cage[1] + 1.5 <= z and z - prior_z >= .8
                    and abs(x - cage[0]) <= 3.):
                logger.info(f'T28 pl=20401: cage fight lunge past the cage, {prior_z:.2f} -> {z:.2f}')
                raise _CageBoundary
        last = now, z, frame

    deadline = time.monotonic() + timeout
    ui.minimap.observer = observe
    try:
        # A return to the cage after a fight needs a fresh guard-side fix as well.
        if ui.minimap.update(ui.device.image, rotation=False).position is None:
            return FAILED
        with watch_cage(ui, spec, cage, deadline, time.monotonic):
            # 23:16:41: with the bank guards beaten, the provoked lock-on at the cage carried the character off the
            # bank to (-109.3, 156.2), off the walk mesh by the waterfall. Fight only what attacks here; with nothing
            # left the cage is approached and opened.
            return _escort_fight(ui, timeout=timeout, provoke=False)
    except _CageBoundary:
        ui.device.screenshot_interval_set()
        logger.info('T28 pl=20401: guard chase near the waterfall or rescue lost, stopping')
        return FAILED
    finally:
        ui.minimap.observer = previous


def _cage_encounter(ui, spec, cage, engaged, *, returning=False):
    """Use one encounter budget, including any time spent rechecking a dash away from the cage."""
    timeout = 80 if returning else 140
    if spec.id == 20401 and game_lang() == 'cn':
        return _waterfall_guards(ui, spec, cage, engaged, timeout)
    if spec.id not in (20398, 20399) or game_lang() != 'cn':
        return _escort_fight(ui, timeout=timeout, provoke=not engaged)
    from tasks.explore.minigames.cage_pursuit import review_first_contact, watch_cage

    # PL20398 ended 20.44 m from the cage and 4.91 m from PL20092, fighting
    # its nest instead. PL20399 still showed the rescue at 24.68 m. The
    # minimap observer runs during FieldWorldGuard's normal position refresh.
    previous = getattr(ui.minimap, 'observer', None)
    deadline = time.monotonic() + timeout

    def observe(image, fix):
        if previous is not None:
            previous(image, fix)
        if fix.plane != spec.plane or time.monotonic() >= deadline:
            raise _CageBoundary
        # 12:02:44: four guards and a Lv68 beast, the character at full HP, and the outward-speed check
        # ended the fight 10 m from the cage. Let the fight follow the guards. Only far out (past 20 m,
        # where PL20398 once reached the PL20092 nest) or into a nest's HUD, walk back and fight on there.
        if get_button(MG_STRONGHOLD_TREASURE).match(image):
            raise _CageDrift
        if fix.local and fix.position is not None and fix.similarity >= .68 and fix.inlier >= .42:
            gap = math.dist(fix.position, cage[:2])
            # 05:39 and 07:53 (PL20398): three drifts just past 20 m used up the whole budget walking back; at 28 m
            # (11:56) the guards still ran to 28-29 m, towards the ambush group 32 m out. The PL20092 nest is caught
            # by its own HUD above; follow the fight to 45 m and walk back to the cage after it.
            if gap > 45.:
                logger.info(f'T28 pl={spec.id}: fight drifted {gap:.1f}m from the cage')
                raise _CageDrift

    for attempt in range(3):
        remaining = timeout if not attempt else deadline - time.monotonic()
        if remaining <= 1:
            return FAILED
        ui.minimap.observer = observe
        try:
            with watch_cage(ui, spec, cage, deadline, time.monotonic):
                if not (attempt or returning or engaged):
                    status = review_first_contact(ui, spec, cage, deadline)
                    if status == FAILED and _fight_started(ui):
                        # 08:06:59 (20398) and 08:08:33 (20399): the guards were already attacking
                        # (bars, hits on the character) beside the trigger. The quiet first-contact
                        # review refused that view; the fight is the rescue.
                        logger.info(f'T28 pl={spec.id}: guards already fighting at {ui.minimap.position}')
                        status = 'active'
                    if status != 'active':
                        return status
                    remaining = deadline - time.monotonic()
                    if remaining <= 1.:
                        return FAILED
                # Back at the cage, a guard may be too hurt for its bar to read: lock on to it.
                return _escort_fight(ui, timeout=remaining, provoke=bool(attempt) or (returning and not engaged))
        except _CageBoundary as interrupted:
            # FieldCombat releases its controller in finally. The ordinary
            # interval restoration is after that block, so do it here too.
            ui.device.screenshot_interval_set()
            if not isinstance(interrupted, _CageDrift):
                logger.info(f'T28 pl={spec.id}: no longer at the active rescue, stopping the encounter')
                return FAILED
        finally:
            ui.minimap.observer = previous
        logger.info(f'T28 pl={spec.id}: back to the cage after the drift')
        if hasattr(ui, 'control_release'):
            ui.control_release()
        ui._mg_move_to(spec.plane, cage, threshold=4., allow_fly=False, timeout=12.)
    return FAILED


def _fight_started(ui):
    """The rescue objectives are up and an enemy fights on one of a few frames: bars, a combo or the banner."""
    from tasks.explore.minigames.cage_pursuit import engaged_after_walk

    for _ in ui.loop(skip_first=False, timeout=Timer(3., count=3)):
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.field_special_kibo() is not None:
            return False
        if _rescue_frame(ui.device.image) and engaged_after_walk(ui):
            return True
    return False


def _guard_signal(ui):
    """The auto-combat banner is absent during manual play. A lock alone is never sufficient."""
    from tasks.combat.enemy import enemy_bars

    return bool((ui.is_field_combat() or (ui.device.image is not None and ui.is_combo()))
                and enemy_bars(ui.device.image))


def _guards_returned(ui, anchor):
    """Recheck a guard that went off screen while walking back to the cage or the delivery area."""
    from tasks.explore.minigames.camps import _close_plate

    seen = 0
    for _ in ui.loop(skip_first=True, timeout=Timer(3., count=2)):
        if (not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_flying() or not _rescue_hud(ui)
                or ui.field_special_kibo() is not None or ui.field_kibo_plates() or _close_plate(ui.device.image)):
            return False
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (not fix.local or fix.position is None or fix.similarity < .68 or fix.inlier < .42
                or math.dist(fix.position, anchor[:2]) > 5.):
            return False
        seen = seen + 1 if _guard_signal(ui) else 0
        if seen == 2:
            return True
    return False


def _cage_position(ui: WorldMinigames):
    """A first in-range screenshot can be mid-stride. Wait for the minimap to stop drifting."""
    previous = None
    last_camera = None
    for _ in ui.loop(skip_first=False, timeout=Timer(5.0)):
        if not ui.is_in_main() or not _rescue_hud(ui):
            # The first frame after combat (20087) may still show the last skill effect.
            previous = last_camera = None
            continue
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if fix.position is None or fix.similarity < 0.68 or fix.inlier < 0.42:
            previous = last_camera = None
            continue
        camera = getattr(fix, 'camera', None)
        if previous is not None and math.dist(previous, fix.position) <= 0.35:
            # Lock-on can rotate the camera during the fight. PL11006 ended at 179 degrees
            # with a 21 degree pre-fight heading, so the first walk ran away from the cage.
            if camera is not None and last_camera is not None and abs(angle_diff(camera, last_camera)) < 8:
                ui.map_camera = camera + GotoController.CONE_OFFSET
            return fix.position
        previous = fix.position
        last_camera = camera
    return None


def _cage_rows(ui):
    return [r for r in ui.interact_rows(WorldInteraction_120)
            if r.ocr_text.strip() in (WorldInteraction_120.cn, WorldInteraction_120.jp)]


def _at_cage_exit(here, points):
    if here is None:
        return False
    cage, out = points['cage'][:2], points['outCagePoint'][:2]
    gap, offset = math.dist(here, cage), math.dist(here, out)
    if gap <= 3.5 and offset <= (1.5 if gap <= 2. else 1.25):
        return True
    # PL20085: the last stride brought the player 1.02m from the cage,
    # directly on the exit segment, but 1.52m from the nominal exit.
    return gap <= 1.4 and offset <= 1.75 and gap + offset <= math.dist(cage, out) + .20


def _approach_cage(ui: WorldMinigames, spec: MinigameSpec, points) -> bool:
    """Reacquire after combat, walk the last metres and face the cage, including after a run overshoot."""
    out, cage = points['outCagePoint'], points['cage']
    arrived = True
    for attempt in range(4):
        here = _cage_position(ui)
        if here is None:
            return False
        # PL20402: on returning to 2.5 m from the cage there were two guards
        # in view. A further walk under target lock moved us 9.4 m away.
        if math.dist(here, cage[:2]) <= 5. and ui.device.image is not None and _guard_signal(ui):
            return False
        distance = math.dist(here, out[:2])
        if _at_cage_exit(here, points):
            if ui.appear(POPUP_CONFIRM) or ui.is_field_combat() or ui.is_auto_fighting():
                return False
            # PL20085 stood 0.81 m from the chick's exit but 3.13 m from the
            # cage. Waiting for a prompt after a failed turn strands us there.
            if math.dist(here, cage[:2]) > 2. and not _cage_rows(ui):
                logger.info(f'T28 pl={spec.id}: at the exit but outside cage range, closing the gap')
                return _escort_progress(ui) == (0, 0) and _close_cage_gap(ui, spec, points)
            if ui.camera_set(bearing(here, cage), threshold=16, trials=3):
                return True
            # PL11011: after combat the measured yaw oscillated by 35 degrees.
            # The exact 打开 prompt remained at the cage, 0.26 m from the exit.
            # Reacquire the position. _open_cage still needs two new matching rows.
            here = _cage_position(ui)
            return (_at_cage_exit(here, points) and not ui.appear(POPUP_CONFIRM)
                    and not ui.is_field_combat() and len(_cage_rows(ui)) == 1)
        if attempt == 3:
            break
        if distance > 8 or (not arrived and distance > 4):
            arrived = ui._mg_move_to(spec.plane, out, threshold=3.0, allow_fly=False, timeout=15.0)
        else:
            arrived = ui._mg_move_to(spec.plane, out, threshold=0.8, allow_fly=False, speed='walk', timeout=9.0)
        if not arrived and (attempt or not ui.is_in_main() or ui.is_field_combat()):
            return False
    return False


def _open_cage(ui: WorldMinigames, points) -> bool:
    """The T28 cage offers exactly 打开 after the guards fall. Never match a prefix or a nearby row."""
    here = ui.minimap.position
    if not _at_cage_exit(here, points):
        return False
    previous = None
    for _ in ui.loop(skip_first=False, timeout=Timer(5.0)):
        if not ui.is_in_main() or ui.is_auto_fighting() or ui.is_field_combat() or ui.appear(POPUP_CONFIRM):
            return False
        if not _rescue_hud(ui):
            previous = None
            continue
        rows = _cage_rows(ui)
        if len(rows) != 1:
            previous = None
            continue
        row = rows[0]
        if previous is not None and math.dist(previous, row.center) < 8:
            logger.info('T28: opening the rescue cage')
            ui.device.click(row.button)
            return True
        previous = row.center
    return False


def _late_cage_row(ui, spec, points, here):
    """PL20401: the last stride finished after the walk timeout. Keep the 2 m interaction limit."""
    from tasks.explore.minigames.camps import _close_plate

    cage, out = points['cage'][:2], points['outCagePoint'][:2]
    axis = bearing(cage, out)
    if (not 2.75 <= math.dist(cage, out) <= 3.1 or not 2. < math.dist(here, cage) <= 2.35
            or abs(angle_diff(bearing(cage, here), axis)) > 10 or math.dist(here, out) > 1.05):
        return False
    previous = None
    for _ in ui.loop(skip_first=False, timeout=Timer(5., count=3)):
        if (not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_flying() or ui.is_mounted()
                or not ui.appear(MG_RESCUE_GOAL) or not ui.appear(MG_RESCUE_ESCORT)
                or ui.is_field_combat() or ui.is_auto_fighting() or ui.is_combo()
                or ui.field_special_kibo() is not None or ui.field_kibo_plates() or _close_plate(ui.device.image)):
            return False
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (not fix.local or fix.plane != spec.plane or fix.position is None or fix.camera is None
                or fix.similarity < .68 or fix.inlier < .42 or math.dist(fix.position, here) > .9
                or abs(angle_diff(bearing(cage, fix.position), axis)) > 20.
                or abs(angle_diff(bearing(fix.position, cage), fix.camera)) > 55.):
            return False
        if not _at_cage_exit(fix.position, points) or math.dist(fix.position, cage) > 2.:
            previous = None
            continue
        rows = _cage_rows(ui)
        if len(rows) != 1:
            previous = None
            continue
        if (previous and math.dist(previous[0], fix.position) <= .35
                and math.dist(previous[1], rows[0].center) < 8):
            logger.info(f'T28 pl={spec.id}: cage prompt settled after the final step at {fix.position}')
            return _escort_progress(ui) == (0, 0)
        previous = fix.position, rows[0].center
    return False


def _close_cage_gap(ui: WorldMinigames, spec: MinigameSpec, points) -> bool:
    """outCagePoint is the chick's exit. On five maps it sits outside interaction 120's 2 m range."""
    out, cage = points['outCagePoint'], points['cage']
    here = _cage_position(ui)
    if here is None or math.dist(here, out[:2]) > 1.25 or math.dist(here, cage[:2]) <= 2.0:
        return False
    if ui.is_auto_fighting() or ui.is_field_combat() or ui.appear(POPUP_CONFIRM) or ui.field_special_kibo() is not None:
        return False
    ratio = 1.65 / max(1.65, math.dist(out[:2], cage[:2]))
    point = tuple(a + (b - a) * ratio for a, b in zip(cage, out))
    arrived = ui._mg_move_to(spec.plane, point, threshold=0.35, speed='walk', allow_fly=False, timeout=6.)
    here = _cage_position(ui)
    if not _at_cage_exit(here, points):
        return False
    if math.dist(here, cage[:2]) > 2.0:
        return not arrived and _late_cage_row(ui, spec, points, here)
    if ui.is_auto_fighting() or ui.is_field_combat() or ui.appear(POPUP_CONFIRM) or ui.field_special_kibo() is not None:
        return False
    if len(_cage_rows(ui)) != 1 and not ui.camera_set(bearing(here, cage), threshold=15):
        return False
    return _escort_progress(ui) == (0, 0)


def _delivery_lid(image, icon):
    """PL11004: white outline above a dark lid, with the gold glow to its left."""
    x, y = map(round, icon)
    if 675 <= x <= 720 and 580 <= y <= 610:
        edges = ((-55, -35, -20, -7), (20, -58, 60, -40))
    elif 405 <= x <= 447 and 550 <= y <= 580:
        # At yaw 228° the near edge slopes below the disc and the far corner is visible.
        edges = ((-55, -26, -15, 6), (30, -62, 70, -40), (80, -60, 120, -38))
    else:
        return False
    for left, top, right, bottom in edges:
        edge = image[y+top:y+bottom, x+left:x+right]
        lid = image[y+top+10:y+bottom+10, x+left:x+right]
        white = (edge.min(axis=2) > 195) & (edge.max(axis=2) - edge.min(axis=2) <= 36)
        if (white & (lid.max(axis=2) < 140)).any(axis=0).sum() < 24:
            return False
    r, g, b = image[y-92:y-20, x-168:x-54].astype('int16').transpose(2, 0, 1)
    return ((r > 210) & (g > 145) & (g < 231) & (r - g > 20) & (g - b > 20)).sum() >= 800


def _delivery_ray_matches(marker, here, camera, target):
    """The chest is between the camera and the player. Reversing the view also swaps left and right."""
    x, y = marker.point
    reverse = camera + GotoController.CONE_OFFSET + 180.
    direction = bearing(here, target)
    skew = angle_diff(reverse, direction)
    # The left marker is much farther from centre at 228° than the
    # right marker at 260°. Keep each side within its observed sector.
    if (x - SCREEN_CENTRE_X) * skew <= 0 or not -29. <= skew <= 15.:
        return False
    mirrored = ChestIndicator((2 * SCREEN_CENTRE_X - x, y), marker.distance, marker.side)
    projected = indicator_position(mirrored, here, reverse)
    return (projected is not None and abs(angle_diff(bearing(here, projected), direction)) <= 15.
            and math.dist(projected, target[:2]) <= .6)


def _at_delivery_chest(ui, spec):
    if (spec.id != 11004 or spec.type != 28 or spec.plane != 100000 or spec.is_three_star
            or game_lang() != 'cn' or ui.minimap.position is None):
        return False
    chests = spec.objects_by_tag('chest')
    return (len(chests) == 1 and chests[0].spawner == 50030
            and math.dist(ui.minimap.position, spec.object_world_pos(chests[0])[:2]) <= 2.1)


def claim_delivery_chest_here(ui, spec):
    """Verify the unclaimed PL11004 chest in place, including after the delivery HUD has gone."""
    from tasks.combat.enemy import enemy_bars
    from tasks.explore.minigames.cage_route import _floor
    from tasks.explore.minigames.camps import _close_plate, _protected
    from tasks.map.keywords import WorldInteraction_23

    if not _at_delivery_chest(ui, spec) or not ui._has_nav_context():
        return False
    target = spec.object_world_pos(spec.objects_by_tag('chest')[0])
    mesh = getattr(ui.nav_walk(spec.plane), 'mesh', None)
    if mesh is None or mesh.tags is None or mesh.vertex_y is None:
        return False
    previous = None
    for _ in ui.loop(skip_first=False, timeout=Timer(7., count=2)):
        image = ui.device.image
        if (getattr(image, 'shape', ()) != (720, 1280, 3) or not ui.is_in_main() or ui.appear(POPUP_CONFIRM)
                or _rescue_hud(ui) or ui._mg_is_challenge_hud() or ui.is_mounted() or ui.is_flying()
                or ui.is_field_combat() or ui.is_auto_fighting() or ui.is_combo() or enemy_bars(image)):
            return False
        fix = ui.minimap.update(image, rotation=False)
        here = fix.position
        if (here is None or not fix.local or fix.plane != spec.plane or fix.camera is None
                or fix.similarity < .68 or fix.inlier < .42 or _protected(ui) or _close_plate(image)
                or not 1.8 < math.dist(here, target[:2]) <= 2. or not ui.nav_flight_clear_of_gates(
                    spec.plane, here, target[:2])):
            return False
        floor = _floor(mesh, here)
        if floor is None or abs(floor - target[2]) > .6:
            return False
        near = [i for i in chest_indicators(ui) if i.distance <= 3]
        if len(near) != 1 or near[0].distance != 2 or near[0].side or not _delivery_lid(image, near[0].point):
            return False
        if not _delivery_ray_matches(near[0], here, fix.camera, target):
            return False
        rows = ui.interact_rows(CHEST_INTERACTIONS)
        if (len(rows) != 1 or rows[0].matched_keyword != WorldInteraction_23
                or rows[0].ocr_text != WorldInteraction_23.cn or math.dist(rows[0].center, (809, 364)) > 8):
            return False
        view = _cage_view(image)
        if previous is not None:
            if (math.dist(here, previous[0]) > .25 or math.dist(rows[0].center, previous[1]) > 6.
                    or math.dist(near[0].point, previous[2]) > 5.):
                return False
            if view == previous[3]:
                continue
            logger.info(f'T28 pl={spec.id}: verified gold chest behind the player at {here}')
            if not ui.interact_until_gone(CHEST_INTERACTIONS, wait=2., taps=1, settle=.6):
                return False
            ui.chest_count += 1
            return True
        previous = here, rows[0].center, near[0].point, view
    return False


def claim_escort_chest(ui: WorldMinigames, spec: MinigameSpec) -> bool:
    """Claim the single gold chest at an already delivered T28 stop, including a solid chest rim."""
    chests = spec.objects_by_tag('chest')
    if spec.type != 28 or len(chests) != 1 or chests[0].spawner != 50030:
        return False
    if _open_reward(ui, spec, 'chest'):
        return True
    # PL11008 stopped against the chest at 2.43 m. The 2 m indicator projected to within
    # 0.75 m of its known reward position. A single active 宝箱 row was already available.
    target = spec.object_world_pos(chests[0])[:2]
    previous = None
    for _ in ui.loop(skip_first=False, timeout=Timer(5.0)):
        if not ui.is_in_main() or ui.is_field_combat() or _rescue_hud(ui):
            return False
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (fix.position is None or fix.similarity < .68 or fix.inlier < .42
                or math.dist(fix.position, target) > 3.0):
            return False
        if fix.camera is None:
            previous = None
            continue
        near = [i for i in chest_indicators(ui) if i.distance <= 3]
        if len(near) != 1 or not near[0].distance or near[0].side:
            return False
        projected = indicator_position(near[0], fix.position, fix.camera + GotoController.CONE_OFFSET)
        if not projected or math.dist(projected, target) > 1.0:
            return claim_delivery_chest_here(ui, spec)
        rows = ui.interact_rows(CHEST_INTERACTIONS)
        if len(rows) != 1:
            return False
        if previous is not None:
            here, centre = previous
            if math.dist(here, fix.position) <= .35 and math.dist(centre, rows[0].center) < 8:
                logger.info(f'T28 pl={spec.id}: confirmed gold chest at {near[0].distance} m')
                if not ui.interact_until_gone(CHEST_INTERACTIONS, wait=2.0, settle=.6):
                    return False
                ui.chest_count += 1
                return True
        previous = fix.position, rows[0].center
    return False


def chest_stances(mesh, chest, end, radius=1.7):
    """Stances around the gold chest, the delivery side first, then alternately left and right of it."""
    from tasks.explore.minigames.cage_route import _floor

    first = math.atan2(end[0] - chest[0], end[1] - chest[1])
    stances = []
    for step in (0, 1, -1, 2, -2, 3):
        angle = first + step * math.pi / 3
        point = chest[0] + radius * math.sin(angle), chest[1] + radius * math.cos(angle)
        if mesh is not None:
            y = _floor(mesh, point)
            if y is None or abs(y - chest[2]) > 1.2:
                continue
        stances.append((*point, chest[2]))
    return stances


def _left_chest_row(ui):
    """One chest within 3 m by its indicator, and one chest row to tap."""
    if not ui.is_in_main() or ui.is_field_combat() or ui.appear(POPUP_CONFIRM) or _rescue_hud(ui):
        return False
    near = [i for i in chest_indicators(ui) if i.distance <= 3]
    if len(near) != 1 or near[0].side:
        return False
    return len(ui.interact_rows(CHEST_INTERACTIONS)) == 1


def claim_left_chest(ui: WorldMinigames, spec: MinigameSpec) -> bool:
    """
    Open the gold chest at its slot, left there by a delivery that already counted.

    PL11004 (12-13 20:22) and PL11010 (12-14 21:43) both read rescued 1/1 and escorted 1/1, then the claim stopped:
    1.9 m from the solid chest with its single 开启宝箱 row and a 2 m indicator on screen (11004), or on its rim at
    0 m facing away, without a row (11010). Later visits found the cage open and empty, no rescue objectives.
    """
    from tasks.map.control.joystick import walk_pulse

    chests, ends = spec.objects_by_tag('chest'), spec.objects_by_tag('trigger03')
    if spec.type != 28 or len(chests) != 1 or chests[0].spawner != 50030 or len(ends) != 1:
        return False
    chest, end = spec.object_world_pos(chests[0]), spec.object_world_pos(ends[0])
    here = ui.minimap.position
    if here is None or math.dist(here, chest[:2]) > 6.:
        logger.info(f'T28 pl={spec.id}: checking the delivery chest at {chest[:2]}')
        if not ui._mg_move_to(spec.plane, end, threshold=2.5, allow_fly=False, timeout=60.):
            return False
        ui._mg_dismount()
    walk = ui.nav_walk(spec.plane) if ui._has_nav_context() else None
    for stance in chest_stances(getattr(walk, 'mesh', None), chest, end):
        if not ui.is_in_main() or ui.is_field_combat() or ui.field_special_kibo() is not None:
            return False
        # The solid chest can stop the walk 1.9 m out. The row is still there.
        ui._mg_move_to(spec.plane, stance, threshold=.6, speed='walk', allow_fly=False, timeout=8.)
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if getattr(fix, 'position', None) is None or math.dist(fix.position, chest[:2]) > 2.8:
            continue
        if not _left_chest_row(ui) and getattr(fix, 'camera', None) is not None:
            # On the rim the character can face away from the lid. Turn towards it in place.
            heading = bearing(fix.position, chest) - fix.camera - GotoController.CONE_OFFSET
            walk_pulse(ui.device, heading, 120)
            ui._mg_settle(.6)
        if _left_chest_row(ui) and ui.interact_until_gone(CHEST_INTERACTIONS, wait=2.5, settle=.6):
            logger.info(f'T28 pl={spec.id}: opened the gold chest left at the delivery from {fix.position}')
            ui.chest_count += 1
            return True
    return False


def _quiet_escort_fix(ui, spec):
    """A missing objective alone cannot distinguish a finished rescue from a late spawn."""
    from tasks.combat.enemy import enemy_bars
    from tasks.explore.minigames.camps import _close_plate, _protected

    if (not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or _rescue_hud(ui)
            or ui.is_field_combat() or ui.is_auto_fighting() or ui.is_combo() or enemy_bars(ui.device.image)
            or _close_plate(ui.device.image) or _protected(ui) or chest_indicators(ui)
            or ui.interact_rows([WorldInteraction_120, *CHEST_INTERACTIONS])):
        return None
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if (fix.plane != spec.plane or not fix.local or fix.position is None
            or fix.similarity < .68 or fix.inlier < .42):
        return None
    return fix


def _quiet_exit_in_reach(ui, spec, here, trigger, out):
    """A long exit segment must be walkable straight across on the current layer."""
    distance = math.dist(here, out[:2])
    if distance <= 5.:
        return True
    # PL11003: after stopping within 0.24m of the trigger the quiet cage
    # exit was still 5.62m away. Never extend the walk for an overshoot.
    if (distance > 9. or distance > math.dist(trigger[:2], out[:2]) + .6
            or math.dist(here, trigger[:2]) > 1. or abs(trigger[2] - out[2]) > 1.5):
        return False
    walk = ui.nav_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.tags is None or mesh.vertex_y is None:
        return False
    line = walk.line(here, out[:2])
    if line.is_blocked or line.water or line.steep:
        return False
    path = mesh.route(here, out[:2], heights=(trigger[2], out[2]), radius=.5)
    return (path.status == 'mesh' and len(path.points) == 1
            and not hasattr(path.points[0], 'kind') and math.dist(path.points[0], out[:2]) <= .5)


def _quiet_escort(ui: WorldMinigames, spec: MinigameSpec, points) -> str:
    """PL11007: two visits without a HUD, the arrow hid the tent at both stopping positions."""
    from module.base.lang import game_lang
    from tasks.explore.minigames.camps import _camp_lookout
    from tasks.explore.minigames.marker import MarkerConfirmation

    if spec.type != 28 or spec.is_three_star or game_lang() != 'cn' or not ui._has_nav_context():
        return FAILED
    out = points['outCagePoint']
    fix = _quiet_escort_fix(ui, spec)
    if fix is None or math.dist(fix.position, points['trigger02'][:2]) > 4.:
        return FAILED
    if not _at_cage_exit(fix.position, points):
        if (not _quiet_exit_in_reach(ui, spec, fix.position, points['trigger02'], out)
                or not ui.nav_flight_clear_of_gates(spec.plane, fix.position, out[:2])):
            return FAILED
        if not ui._mg_move_to(spec.plane, out, speed='walk', threshold=.8, allow_fly=False, timeout=9.):
            return FAILED

    previous = None
    for _ in ui.loop(skip_first=False, timeout=Timer(5., count=2)):
        fix = _quiet_escort_fix(ui, spec)
        if fix is None or not _at_cage_exit(fix.position, points):
            return FAILED
        if previous is not None and math.dist(previous, fix.position) <= .35:
            break
        previous = fix.position
    else:
        return FAILED
    pad = _camp_lookout(ui.nav_walk(spec.plane), spec, fix.position)
    if not pad or not ui.nav_flight_clear_of_gates(spec.plane, fix.position, pad[:2]):
        return FAILED
    logger.info(f'T28 pl={spec.id}: quiet cage, checking the tent from {pad[:2]}')
    if not ui._mg_move_to(spec.plane, pad, speed='walk', threshold=1.5, allow_fly=False, timeout=21.):
        return FAILED
    marker = MarkerConfirmation(spec)
    for _ in ui.loop(skip_first=False, timeout=Timer(6., count=2)):
        fix = _quiet_escort_fix(ui, spec)
        if fix is None or math.dist(fix.position, pad[:2]) > 2.5:
            return FAILED
        confirmed = marker.observe(ui.device.image, fix)
        if confirmed is True:
            logger.info(f'T28 pl={spec.id}: confirmed prior completion at {fix.position}')
            ui._mg_checked_escort = spec.id
            return DONE
        if confirmed is False:
            return FAILED
    return FAILED


def _delivery_progress(ui):
    for _ in ui.loop(timeout=Timer(10.0)):
        progress = _escort_progress(ui, wait_s=2.0)
        if progress != (1, 0):
            return progress
    return 1, 0


def _engaged(ui):
    """The rescue objectives are up and its guards are already fighting."""
    return (ui.device.image is not None and ui.is_in_main() and not ui.is_flying()
            and not ui.is_mounted() and ui.appear(MG_RESCUE_GOAL) and ui.appear(MG_RESCUE_ESCORT)
            and _guard_signal(ui))


def chick_escort(ui: WorldMinigames, spec: MinigameSpec) -> str:
    """T28. Defeat the guards, return to release the chick, then escort it to the adult."""
    points = {o.tag: spec.object_world_pos(o) for o in spec.objects if o.tag}
    if not {'trigger02', 'cage', 'outCagePoint', 'trigger01', 'group02', 'trigger03', 'chest'} <= points.keys():
        return SKIP
    if ui.field_special_kibo() is not None:
        return SKIP
    if _at_delivery_chest(ui, spec):
        return DONE if claim_delivery_chest_here(ui, spec) else FAILED
    # PL20402: a walk from the cage under combat lock crossed the
    # trigger, then kept drifting until timeout. A live rescue with
    # visible guards can be verified at the cage before the first move.
    engaged = _engaged(ui)
    north = None
    if spec.id == 20398 and game_lang() == 'cn' and ui._has_nav_context():
        from tasks.explore.minigames.cage_north import approach_north

        north = approach_north(ui, spec)
        if north is False:
            # 06:19: the measured northern steps stop on any contact, while the
            # guards are already at the rescue. Continue with the ordinary arrival.
            logger.info(f'T28 pl=20398: northern approach stopped at {ui.minimap.position}, continuing')
            engaged = _engaged(ui)
    if north:
        # Always repeat the original HUD and contact checks from the measured stance.
        engaged = False
        progress = _escort_progress(ui, wait_s=6.0)
        if progress != (0, 0):
            return FAILED
    elif engaged:
        # PL11004 met the guards 9.48 m from the cage, PL20399 (06:22:21) in a fight
        # with several guards and wild kibo around the trigger. Any engaged guard at an
        # active rescue is fought here, the encounter keeps its own boundary.
        progress = _escort_progress(ui)
        if progress != (0, 0):
            return FAILED
        logger.info(f'T28 pl={spec.id}: guards engaged on arrival at {ui.minimap.position}')
    else:
        if not ui._mg_move_to(spec.plane, points['trigger02'], threshold=3.6, allow_fly=False, timeout=15.0):
            return FAILED
        if not _land_at_trigger(ui, spec, points['trigger02']):
            return FAILED
        progress = _escort_progress(ui, wait_s=6.0)
    if progress is None and ui.minimap.position and math.dist(ui.minimap.position, points['trigger02'][:2]) > 2.0:
        if ui._mg_move_to(spec.plane, points['trigger02'], threshold=2.0, speed='walk', allow_fly=False, timeout=7.0):
            progress = _escort_progress(ui)
    if progress is None:
        logger.info(f'T28 pl={spec.id}: rescue objectives not visible at the cage')
        result = _quiet_escort(ui, spec, points)
        if result == DONE or not ui.is_in_main():
            return result
        # An open, empty cage without objectives: the delivery may have counted on an
        # earlier visit, with its gold chest still waiting at the slot (PL11004, PL11010).
        return DONE if claim_left_chest(ui, spec) else result
    # 18:59:44 (PL20401): the guards had all fallen in the bank fight; at the cage the encounter locked on to
    # nothing, lunged past the cage and stopped the rescue. A cage that already offers 打开 is opened first.
    opened = (progress == (0, 0) and not engaged and not ui.is_field_combat() and not _guard_signal(ui)
              and _open_cage(ui, points))
    if opened:
        progress = _escort_progress(ui, wait_s=8.0, wait_rescue=True)
        if not progress or not progress[0]:
            logger.warning(f'T28 pl={spec.id}: rescue unconfirmed after opening the cage')
            return FAILED
    if progress == (0, 0):
        # PL20398 has just one group but several Lv66 guards still fighting
        # after 80 s. Use a single bounded encounter with FieldCombat's guards.
        result = _cage_encounter(ui, spec, points['cage'], engaged)
        if result:
            return result
        if not _approach_cage(ui, spec, points):
            # The cage opens only after every guard fell. 10:14:29 (20398): back at the cage a Lv66 guard
            # at ~5% HP still hit the character; its bar was too short for enemy_bars. With the rescue
            # still 0/1 the guards are up: fight again, locking on to them.
            if (_escort_progress(ui) != (0, 0) or not ui.is_in_main() or ui.is_flying()
                    or ui.appear(POPUP_CONFIRM)):
                return FAILED
            logger.info(f'T28 pl={spec.id}: cage still shut, fighting the remaining guards')
            # The same drift into a neighbouring nest can happen on the way back.
            result = _cage_encounter(ui, spec, points['cage'], engaged=False, returning=True)
            if result:
                return result
            if not _approach_cage(ui, spec, points):
                return FAILED
        progress = _escort_progress(ui)
        if progress == (0, 0):
            if not _open_cage(ui, points) and not (_close_cage_gap(ui, spec, points) and _open_cage(ui, points)):
                return FAILED
            progress = _escort_progress(ui, wait_s=8.0, wait_rescue=True)
        if not progress or not progress[0]:
            logger.warning(f'T28 pl={spec.id}: rescue unconfirmed after the cage encounter')
            return FAILED

    if progress == (1, 0):
        logger.info(f'T28 pl={spec.id}: chick rescued, escorting on foot')
        ambush = _escort_ambush(spec)
        if not ui._mg_move_to(spec.plane, ambush, threshold=2.3, allow_fly=False, timeout=36.0):
            return FAILED
        if not _land_at_trigger(ui, spec, ambush) or _escort_progress(ui) != (1, 0):
            return FAILED
        # PL20401's single group 9511 still had an elite and a second guard at 80 s, and 09:57:41 (PL20398,
        # group 9510) was still going at 80 s at full HP: every ambush gets the longer fight, never a second
        # provoke after a timeout.
        result = _escort_fight(ui, timeout=140)
        if result:
            return result
        if not ui._mg_move_to(spec.plane, points['trigger03'], threshold=1.8, allow_fly=False, timeout=40.0):
            return FAILED
        progress = _delivery_progress(ui)
        # PL20085 arrived within 1.1m. The counter stayed at 1/1,
        # 0/1 while an enemy was still engaged. Never start a new
        # encounter while waiting for the chick to reach its parent.
        if progress == (1, 0) and ui.device.image is not None and _guard_signal(ui):
            if not _guards_returned(ui, points['trigger03']) or _escort_progress(ui) != (1, 0):
                return FAILED
            logger.info(f'T28 pl={spec.id}: still in combat at delivery, checking the remaining guards')
            result = _escort_fight(ui, provoke=False)
            if result:
                return result
            if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.field_special_kibo() is not None:
                return FAILED
            if not ui._mg_move_to(spec.plane, points['trigger03'], threshold=1.8, allow_fly=False, timeout=20.):
                return FAILED
            progress = _delivery_progress(ui)
        # The panel may disappear on completion. A still-open objective blocks credit, and
        # disappearance alone cannot earn credit without the specific golden chest.
        if progress not in (None, (1, 1)) or (progress is None and _rescue_hud(ui)):
            return FAILED
    if spec.id == 11010 and game_lang() == 'cn' and progress == (1, 1):
        from tasks.explore.minigames.cage_delivery import claim_delivery

        return DONE if claim_delivery(ui, spec, progress) or claim_left_chest(ui, spec) else FAILED
    return DONE if claim_escort_chest(ui, spec) or claim_left_chest(ui, spec) else FAILED


def _herd_count(ui: WorldMinigames, total: int) -> int | None:
    if not ui.is_in_main() or not escort_hud(ui):
        return None
    counters = (OCR_HERD, OCR_HERD_JP, OCR_HERD_SCORE) if game_lang() == 'jp' else (OCR_HERD, OCR_HERD_SCORE)
    for counter in counters:
        found, _, expected = counter.ocr_single_line(ui.device.image)
        if expected == total and 0 <= found <= total:
            return found
    return None


def _face_guagua(ui: WorldMinigames, spec: MinigameSpec, npc) -> bool:
    """Turn to Guagua with a short step and tap a 对话 row that appears.

    Wave 9 20112 12:59-13:00 and wave 7b 20115 11:12: the player stood 1-1.4 m from
    Guagua facing away (or inside a tree) and no talk row came up in 4 s.
    """
    from tasks.explore.minigames.runner import OCR_MG_INTERACT
    from tasks.map.control.joystick import walk_pulse
    from tasks.map.control.waypoint import GotoController
    from tasks.map.resource.resource import bearing

    if game_lang() != 'cn':
        return False
    for attempt in range(2):
        if (not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_mounted() or ui.is_flying()
                or ui.is_field_combat() or ui.is_auto_fighting()):
            return False
        fix = ui.minimap.update(ui.device.image, rotation=False)
        here = fix.position
        if (here is None or fix.camera is None or not fix.local or fix.plane != spec.plane
                or not .3 <= math.dist(here, npc[:2]) <= 3.):
            return False
        logger.info(f'T26 pl={spec.id}: no talk row at {here}, step towards Guagua at {npc[:2]}')
        heading = bearing(here, npc) - (fix.camera + GotoController.CONE_OFFSET)
        walk_pulse(ui.device, heading, 160 + 120 * attempt)
        for _ in ui.loop(skip_first=False, timeout=Timer(2.5, count=4)):
            if not ui.is_in_main():
                return False
            row = next((r for r in OCR_MG_INTERACT.detect_and_ocr(ui.device.image) if r.ocr_text == '对话'), None)
            if row:
                logger.info(f'T26 pl={spec.id}: talk row after facing Guagua')
                ui.device.click(row.button)
                return True
    return False


def _straight_to(ui, npc, metres=15.) -> bool:
    """
    The last metres on foot without the nav mesh. 12-22 21:58:14 20111: landed 10.08 m from Guagua on a piece of the
    mesh that is cut off by a prop, the route was refused and the round never started; 3 h earlier she walked it.
    """
    from tasks.map.control.waypoint import MotionModel, Waypoint

    here = ui.minimap.position
    if here is None or math.dist(here, npc[:2]) > metres or not ui.is_in_main():
        return False
    logger.info(f'T26: straight to Guagua, {math.dist(here, npc[:2]):.1f} m')
    ui._goto(Waypoint(tuple(npc[:2]), threshold=2.6, speed='run', timeout=8., precise=True), end=True,
             motion=MotionModel)
    here = ui.minimap.position
    return here is not None and math.dist(here, npc[:2]) <= 6.


def _talk_round(ui: WorldMinigames, spec: MinigameSpec, npc) -> bool:
    """
    Walk round Guagua until 对话 is offered (prompt.open_prompt).

    12-21 18:42:26 12039: two stones (6021850) 1.1 and 1.9 m from Guagua stood in front of the player, both steps
    towards Guagua gained 0.06 m and the round never started.
    """
    from tasks.explore.minigames.prompt import open_prompt

    if not ui.is_in_main():
        return False
    props = [spec.object_world_pos(o) for o in spec.objects_by_spawner(6040750, 6021850, 6040801, 6040810, 6040808)]
    return open_prompt(ui, spec, npc, ('对话',), obstacles=props)


def _start_herd(ui: WorldMinigames, spec: MinigameSpec, total: int) -> bool:
    """Wait for the actual goals, including Guagua's delayed dialogue (story 805703)."""
    from tasks.story.story import STORY_SCENE_LINE

    from tasks.explore.minigames.runner import OCR_MG_INTERACT

    response_seen = False
    previous = None
    story = False
    retry = Timer(4.0).start()
    for _ in ui.loop(skip_first=False, timeout=Timer(30.0)):
        count = _herd_count(ui, total)
        if count is not None and count == previous:
            return count == 0
        previous = count
        if count is None and not story and retry.reached() and ui.is_in_main() and not ui.appear(POPUP_CONFIRM):
            # Wave 7b 20002 11:11:08: a third row appeared under the tap and the
            # list moved up 25 px, the tap landed between rows and nothing opened.
            row = next((r for r in OCR_MG_INTERACT.detect_and_ocr(ui.device.image) if r.ocr_text == '对话'), None)
            if row:
                logger.info(f'T26 pl={spec.id}: no dialogue yet, tap 对话 again')
                ui.device.click(row.button)
            retry.reset()
            continue
        if count is not None or ui.is_in_main() or ui.appear(POPUP_CONFIRM):
            response_seen = False
            continue
        story = story or ui.appear(STORY_HIDE) or ui.appear(STORY_AUTO)
        if ui.appear(STORY_HIDE) or ui.appear(STORY_AUTO):
            # Skipping the conversation bypasses the offer to help. Read the dynamic reply list
            # and only accept story_text 80570302 Option0, never the default or the other branch.
            rows = OCR_REPLIES.detect_and_ocr(ui.device.image)
            reply = next((r for r in rows if r.ocr_text.replace(' ', '').rstrip('。.') in variants('帮助呱呱')), None)
            if reply:
                if response_seen:
                    ui.click_interval(reply.button, interval=2.0)
                response_seen = True
            else:
                response_seen = False
                if ui.appear(STORY_SKIP):
                    ui.click_interval(STORY_SCENE_LINE, interval=1.8)
            continue
        response_seen = False
        if ui.handle_guide_card(interval=1.0):
            continue
        if ui._mg_try_start_intro_drawer():
            ui._mg_settle(2.0)
    logger.warning(f'T26 pl={spec.id}: no confirmed 0/{total} herd objective after dialogue')
    return False


def herd_approach(here, animal, pen, obstacles):
    """Choose a flank that keeps the player away from the animal until directly behind it."""
    x, z, y = animal
    dx, dz = x - pen[0], z - pen[1]
    length = math.hypot(dx, dz)
    if length < 1:
        return ()
    ux, uz = dx / length, dz / length
    # 12039's first animal was already moving away by the time the player stopped 6 m behind it.
    behind = (x + 10 * ux, z + 10 * uz, y)
    sides = [(x - sign * 10 * uz, z + sign * 10 * ux, y) for sign in (-1, 1)]

    def cost(side):
        # Prefer the short, clear approach. Avoid cutting through other starting animals or barrels.
        penalty = 0.0
        for start, end in ((here, side), (side, behind)):
            vx, vz = end[0] - start[0], end[1] - start[1]
            for ox, oz in obstacles:
                rx, rz = ox - start[0], oz - start[1]
                along = (rx * vx + rz * vz) / max(vx * vx + vz * vz, 0.01)
                if along <= 0:
                    continue
                t = min(1.0, along)
                gap = math.hypot(rx - t * vx, rz - t * vz)
                # Twice on 12039, the exit line passed within 0.23 m of the same prop
                # and cost 12 s of stall recovery. Penalise a direct collision over
                # several glancing passes, and don't penalise an obstacle left behind.
                penalty += max(0.0, 3.5 - gap) + 8 * max(0.0, .8 - gap)
        return math.dist(here[:2], side[:2]) + 4 * penalty

    return min(sides, key=cost), behind


def _herd_order(animals, pen, props):
    """Prefer a direct run through an open lane before attempting obstructed approaches."""
    def priority(animal):
        # PL12039: the nearest Dulu's straight line passes 1.03 m from
        # the fence at 428.31,206.52. The eastern one has 3.18 m clearance.
        return _lane_clearance(animal, pen, props) < 1.65, math.dist(animal[:2], pen[:2])

    return sorted(animals, key=priority)


def _herd_advanced(ui, goal, total):
    """A stable increase ends the drive. The final HUD may vanish before the gold chest appears."""
    previous = None
    world = 0
    for _ in ui.loop(timeout=Timer(2.5, count=2)):
        if ui.appear(POPUP_CONFIRM):
            return False
        count = _herd_count(ui, total)
        if count is not None:
            if count < goal:
                return False
            if count == previous:
                return count == goal
        # A fading header just after arriving behind an animal is not the
        # final transition. Only proceed to the separate gold chest check
        # from a stable world HUD with no challenge left.
        world = world + 1 if count is None and ui.is_in_main() and not escort_hud(ui) else 0
        previous = count
    return goal == total and world >= 2


def dulu_herding(ui: WorldMinigames, spec: MinigameSpec) -> str:
    """T26. The 1/2/3 scores are time tiers. All qibo must reach the trigger for each tier."""
    animals = [spec.object_world_pos(o) for o in spec.objects_by_tag('qibo') if o.spawner == 112]
    points = {o.tag: spec.object_world_pos(o) for o in spec.objects if o.tag}
    params = spec.parsed_params()
    if not all(params.get(k, '').isdigit() for k in ('gameDuration', 'tier3')):
        return SKIP
    if not animals or not {'npc', 'trigger', 'chest_2', 'chest_1', 'chest_0'} <= points.keys():
        return SKIP
    if _real_minimap(ui):
        from tasks.explore.minigames.marker import log_marker_tick

        # Live 12-19 21:46:47-47:03 12040: the walk back from the step out stopped 0.6 m off the arrival and the
        # Guagua approach (0.18-0.4 m) refused. The tick before is only logged: the entries that need the exact
        # arrival pose (12040's Guagua approach, the 20111 / 20112 stops) read it in place, never walk for it.
        log_marker_tick(ui, spec, 'before', back=True, walk=spec.id not in (12040, 20111, 20112))
    driver = None
    if HERD_PLAN:
        from tasks.explore.minigames.dulu_herd import prepare

        # Some seconds of planning, before the clock runs
        driver = prepare(ui, spec, points['trigger'], animals)
    approach = pen_flank(ui, spec)
    entered = None
    if spec.id == 12040 and game_lang() == 'cn' and ui._has_nav_context():
        from tasks.explore.minigames.dulu_guagua import approach_guagua

        entered = approach_guagua(ui, spec, approach)
    if entered is False:
        # Runs 24-36 (12-19/20) lost 12040 to this measured approach alone. The row is offered wherever Guagua is in
        # reach: go round to it before giving the visit up.
        entered = _talk_round(ui, spec, points['npc']) or False
    if entered is False:
        return FAILED
    if entered is None:
        if approach:
            if not ui._mg_sprint_batch(spec.plane, approach, timeout=14.):
                return FAILED
        elif (not ui._mg_move_to(spec.plane, points['npc'], threshold=2.6, allow_fly=False, timeout=15.0)
                and not _straight_to(ui, points['npc'])):
            return FAILED
        if spec.id in (20111, 20112) and game_lang() == 'cn':
            from tasks.explore.minigames.dulu_fris_entry import fris_dialogue

            entered = fris_dialogue(ui, spec)
            if entered is False and not _talk_round(ui, spec, points['npc']):
                return FAILED
    if entered is None:
        trigger = ui._mg_trigger_prompt(spec, keywords=('嘟噜回巢', '挑战开始', '对话'), wait_s=3.5)
        if trigger is None:
            from tasks.explore.minigames.dulu import retry_herd_dialogue

            # Wave 11 20003 14:55:20-26: landed 1 m from Guagua but 1.8 m off the measured
            # landing, so the dedicated retry refused. Facing Guagua covers that too.
            if (not retry_herd_dialogue(ui, spec) and not _face_guagua(ui, spec, points['npc'])
                    and not _talk_round(ui, spec, points['npc'])):
                return FAILED
        elif not trigger or trigger == 'overlay':
            return FAILED
    total = len(animals)
    if not _start_herd(ui, spec, total):
        return FAILED
    if spec.id != 12054:
        # Wave 9 20002 13:13:45-47: the 3-2-1 countdown still ran when the first
        # approach checked the HUD. The count panel only shows after START and
        # the heading sat on a bright cloth, so the approach gave up at once.
        # Frames: 20003 13:05:38-40.6 and 20113 13:01:31-34 show the panel only
        # from the last countdown frame on.
        from assets.explore.asset import MG_HERD_SCORE_PANEL
        from tasks.explore.minigames.dulu_flank import _start_banner

        for _ in ui.loop(skip_first=False, timeout=Timer(6., count=8)):
            image = getattr(getattr(ui, 'device', None), 'image', None)
            if ui.appear(MG_HERD_SCORE_PANEL) and not _start_banner(image):
                break
    result = _herd_round(ui, spec, points, animals, params, total, driver)
    if result == FAILED and _round_running(ui):
        # Live 18:30 (10104, T05): a round left to run out its clock counted on the
        # 探索度 panel (201 -> 202) even below 1★. Never abandon a running round.
        result = _herd_wait_out(ui, spec, float(params['gameDuration']))
    if _real_minimap(ui):
        from tasks.explore.minigames.marker import log_marker_tick

        log_marker_tick(ui, spec, 'after')
    return result


def _round_running(ui):
    """Any of a few fresh frames with the herd HUD. Live 13:22:11 12054: the round was running
    but the first frame missed the heading, so it was abandoned and the wave restarted."""
    for _ in ui.loop(skip_first=False, timeout=Timer(3., count=4)):
        if ui.is_in_main() and escort_hud(ui):
            return True
    return False


def _real_minimap(ui):
    from tasks.map.minimap.minimap import MinimapTracker

    return isinstance(getattr(ui, 'minimap', None), MinimapTracker)


def _herd_wait_out(ui, spec, duration):
    """Stand still until the clock ends the round, then open whatever chests it gave."""
    logger.info(f'T26 pl={spec.id}: plan broke, idle until the round ends')
    over = 0
    for _ in ui.loop(skip_first=False, timeout=Timer(duration + 15.)):
        # Live 19:31:18 20113: a minute without input raised GameStuckError and the
        # wave restarted the game mid-round. Standing still is the plan here.
        device = getattr(ui, 'device', None)
        if hasattr(device, 'stuck_record_clear'):
            device.stuck_record_clear()
        if ui.is_in_main() and not escort_hud(ui):
            over += 1
            if over >= 3:
                logger.info(f'T26 pl={spec.id}: round over, claiming its rewards')
                _herd_rewards(ui, spec, False)
                return FAILED
        else:
            over = 0
    logger.warning(f'T26 pl={spec.id}: round still running after {duration + 15.:.0f}s')
    return FAILED


def _herd_round(ui, spec, points, animals, params, total, driver=None):
    here = ui.minimap.position
    if (here is not None and getattr(ui.minimap, 'plane', None) == spec.plane
            and math.dist(here, points['npc'][:2]) <= 6.):
        # PL20003 14:56: Guagua's 25 s dialogue outlasted the local search, the
        # whole-plane search found nothing on the night minimap and the first
        # approach was lost after 13 s. The player stood still beside Guagua.
        ui.minimap.reckon(here, 6.)
    pen = points['trigger']
    if HERD_PLAN:
        from tasks.explore.minigames.dulu_herd import HerdRound, prepare

        duration = float(params['gameDuration'])
        play = HerdRound(ui, spec, pen, animals, duration, driver or prepare(ui, spec, pen, animals))
        if not play.play():
            return FAILED
        elapsed = duration - play.left
        stars = sum(elapsed <= float(params[t]) for t in ('tier1', 'tier2', 'tier3'))
        logger.info(f'T26 pl={spec.id}: round won, {total}/{total} in {elapsed:.1f}s ({stars}★)')
        ui._mg_stars = stars
        if not ui.is_in_main() and not ui._mg_safe_exit():
            return FAILED
        return _herd_rewards(ui, spec, elapsed <= float(params['tier3']), won=True)
    props = [spec.object_world_pos(o)[:2] for o in spec.objects_by_spawner(6040750, 6021850)]
    obstacles = props + [a[:2] for a in animals]
    # Railed pens (20004): the ways in through the rails and the wagon (dulu.pen_gaps)
    gaps = pen_gaps(spec, pen, ui.nav_walk(spec.plane)) if ui._has_nav_context() else []
    if gaps:
        logger.info(f'T26 pl={spec.id}: ways into the pen {[(round(c), round(2 * h)) for c, h in gaps]}')
    budget = Timer(float(params['gameDuration'])).start()
    ordered = _herd_order(animals, pen, props)
    first = None
    if spec.id == 20004 and game_lang() == 'cn' and ui._has_nav_context():
        from tasks.explore.minigames.camps import _close_plate, _protected
        from tasks.explore.minigames.herd_route import first_herd_approach
        from tasks.combat.enemy import enemy_bars

        first = first_herd_approach(ui, spec, ordered, pen)
        if (not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_mounted() or ui.is_flying()
                or ui.is_field_combat() or ui.is_auto_fighting() or ui.is_combo() or enemy_bars(ui.device.image)):
            return FAILED
        if _protected(ui) or _close_plate(ui.device.image):
            return SKIP
        if first:
            ordered.remove(first[0])
            ordered.insert(0, first[0])
    for i, animal in enumerate(ordered):
        route = first[1:] if i == 0 and first else herd_approach(ui.minimap.position or pen, animal, pen, obstacles)
        if not route:
            return FAILED
        if budget.reached() or not ui.is_in_main() or not escort_hud(ui):
            return FAILED
        # Braking at the flank and starting a second walk cost 38 s on 12039. Keep the
        # flank as a via point and stop only behind the animal, before measuring its marker.
        side, behind = route
        flank = pen_flank(ui, spec, animal=animal) if i == 0 else None
        early = None
        if spec.id in (12054, 20115) and i < 2 and total == 3:
            early = short_rear(ui, spec, animal, side, behind, props)
        batch = flank or [(side, 2.0), (early, 3.25) if early else (behind, 1.5)]
        if i == 0 and spec.id == 20002 and game_lang() == 'cn' and ui._has_nav_context():
            from tasks.explore.minigames.dulu_west import west_approach

            batch = west_approach(ui, spec, ordered, pen, budget)
            if not batch:
                return FAILED
        logger.info(f'T26 pl={spec.id}: approach {i + 1}/{total} at {animal[:2]} via {batch[0][0][:2]}, '
                    f'rear {batch[-1][0][:2]}')
        segmented = None
        if i == 0 and spec.id == 12054 and game_lang() == 'cn' and total == 3 and ui._has_nav_context():
            from tasks.explore.minigames.dulu_flank import approach_first

            segmented = approach_first(ui, spec, animal, pen, props, side, behind, budget)
            here = ui.minimap.position
            if (segmented is False and here is not None and math.dist(here, points['npc'][:2]) <= 1.5
                    and ui.is_in_main() and escort_hud(ui) and not budget.reached()):
                # Waves 11 / 13b: the measured fence exit refused at Guagua's fence (camera
                # tolerance, then a 0.9 m lane check) and the round was given up standing
                # still. Wave 9 reached 1/3 in 23 s. Take the ordinary flank batch instead.
                logger.info(f'T26 pl={spec.id}: fence exit refused at {here}, ordinary approach')
                segmented = None
        if segmented is False:
            return FAILED
        if segmented is None and not ui._mg_sprint_batch(spec.plane, batch, timeout=14.0):
            # Wave 13b 20113 16:56:06: the third rear stuck 1.9 m short of its 1.5 m
            # threshold at 2/3; the drive reacquires the Dulu from wherever we stand.
            here = ui.minimap.position
            if here is None or math.dist(here, batch[-1][0][:2]) > 3.5 or not escort_hud(ui):
                return FAILED
            logger.info(f'T26 pl={spec.id}: rear approach stopped at {here}, drive from there')
        delivered = lambda goal=i + 1: _herd_advanced(ui, goal, total)
        use_reference = i == 1 and total == 3 and spec.id in (12054, 20115) and game_lang() == 'cn'
        options = {'rear_plan': (spec, early)} if early else {}
        if gaps:
            options['gaps'] = gaps
        if i == 0 and spec.id == 20111 and total == 3 and game_lang() == 'cn' and ui._has_nav_context():
            options['meadow'] = spec
        if not drive_dulu(ui, animal, pen, budget=budget, delivered=delivered, props=props,
                          reference=ordered[2] if use_reference else None, **options):
            logger.warning(f'T26 pl={spec.id}: missing progress after animal {i + 1}/{total}')
            return FAILED
        logger.info(f'T26 pl={spec.id}: checking delivery {i + 1}/{total} after {budget.current_time():.1f}s')
        if i + 1 == total and budget.current_time() > float(params['gameDuration']) + 1.:
            # Live 22:38:13-17 20003: the HUD read 2/3, then left at the time limit and
            # the tent showed again. A vanished HUD after the clock is a timeout.
            logger.warning(f'T26 pl={spec.id}: the round timed out at {i}/{total}')
            return FAILED
    elapsed = budget.current_time()
    within_tier = elapsed <= float(params['tier3'])
    stars = sum(elapsed <= float(params[t]) for t in ('tier1', 'tier2', 'tier3'))
    logger.info(f'T26 pl={spec.id}: round won, {total}/{total} in {elapsed:.1f}s ({stars}★)')
    ui._mg_stars = stars
    if not ui.is_in_main() and not ui._mg_safe_exit():
        return FAILED
    return _herd_rewards(ui, spec, within_tier, won=True)


def _herd_rewards(ui, spec, within_tier, won=False):
    """A pair of rows at the last lid may include an earlier missed reward.

    Args:
        within_tier: All delivered within tier3, the gold chest is there
        won: All delivered within the round: the result is DONE whatever the chests did (live 12-19 12054 and
            20115 cleared, the panel rose by two, a chest walk timed out and both were recorded failed)
    """
    from tasks.explore.minigames.data import minigame_spec

    tags = ('chest_2', 'chest_1', 'chest_0')
    cluster = ()
    if (game_lang() == 'cn' and spec.id in (12039, 20114) and spec == minigame_spec(spec.id)
            and all(len(spec.objects_by_tag(tag)) == 1 for tag in tags)):
        # PL20114: approached gold from 2.8m away, opened iron alone,
        # then two separate rows beside wood. Require real 2 -> 1 -> 0
        # transitions at that position, not merely two taps on one row.
        cluster = tuple(spec.object_world_pos(spec.objects_by_tag(tag)[0]) for tag in tags)
    before = ui.chest_count if cluster else None
    gold = False
    for tag in tags:
        if cluster:
            if not ui.is_in_main() or ui.is_field_combat() or ui.appear(POPUP_CONFIRM):
                break
            opened = _open_reward(ui, spec, tag, cluster=cluster)
        else:
            opened = _open_reward(ui, spec, tag)
        if tag == 'chest_2':
            gold = opened
        if cluster and ui.chest_count - before >= 3:
            break
    if not cluster:
        if won and within_tier and not gold and ui.is_in_main() and not ui.appear(POPUP_CONFIRM):
            # 12054 10:52:48-53:01: the walk to the gold chest stopped 1.06 m short of its stand
            # ("the character does not move") and the gold row was never verified. Once more.
            logger.warning(f'T26 pl={spec.id}: gold chest not verified, one more try')
            gold = _open_reward(ui, spec, 'chest_2')
        if won:
            if within_tier and not gold:
                logger.warning(f'T26 pl={spec.id}: round won, the gold chest was not verified opened')
            return DONE
        return DONE if within_tier and gold else FAILED
    total = ui.chest_count - before
    logger.info(f'T26 pl={spec.id}: verified {total}/3 opened chests, isolated gold={gold}')
    if won:
        if within_tier and not (gold or total == 3):
            logger.warning(f'T26 pl={spec.id}: round won, {total}/3 chests verified opened')
        return DONE
    return DONE if within_tier and (gold or total == 3) else FAILED
