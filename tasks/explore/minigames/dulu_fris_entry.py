"""Recheck Guagua after coasting past the stool or stopping behind the Fris fence."""
import math
import time

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.story.asset import STORY_AUTO, STORY_HIDE
from module.base.lang import game_lang
from module.ocr.ocr import Ocr
from tasks.explore.minigames.cage_route import _floor, _samples
from tasks.explore.minigames.camp_chest import _saddle_colour
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.dulu import _flank_clearance, herd_locked
from tasks.explore.minigames.purification_entry import _quiet
from tasks.explore.minigames.race_fris_cone import _inner_cone
from tasks.map.control.joystick import walk_pulse
from tasks.map.control.waypoint import GotoController
from tasks.map.resource.resource import angle_diff, bearing

# NPC, measured stop facing away, end of the checked turn lane,
# camera, facing before the correction, maximum pulse in milliseconds.
_STOPS = {
    20111: ((848.777, 1297.66, 172.73), (848.45, 1296.4), (848.66, 1297.21), 35., 226., 110),
    20112: ((6.81, 1232.17, 245.065), (4.38, 1232.49), (5.34, 1232.73), 344., 304., 190),
}
_COAST = (849.37, 1298.01)
# _pose: all right but the heading, turn the camera to it
_TURN = 'turn'
# Keep the three interaction rows, excluding the "26" at (984,479)
# that remained on screen after Guagua's row disappeared at 15:03:21.
OCR_GUAGUA_ROWS = Ocr((735, 260, 982, 462), name='OCR_T26_GUAGUA_ROWS')


def _lane(ui, spec, walk, start, end):
    """Stay on a single dry segment, outside both the boxes and the animals' flight zone."""
    props = [spec.object_world_pos(o)[:2] for o in spec.objects_by_spawner(6040750, 6021850, 6040808)]
    animals = [spec.object_world_pos(o)[:2] for o in spec.objects_by_tag('qibo') if o.spawner == 112]
    if (len(props) != 7 or len(animals) != 3 or math.dist(start, end) > 1.3
            or _flank_clearance(start, end, props) < 1.65 or _flank_clearance(start, end, animals) < 6.75
            or not ui.nav_flight_clear_of_gates(spec.plane, start, end)):
        return False
    line = walk.line(start, end)
    if line.water or line.steep or line.is_blocked:
        return False
    floor = _floor(walk.mesh, start)
    if floor is None or not math.isfinite(floor):
        return False
    for p in (start, *_samples(start, end, .1)):
        height = _floor(walk.mesh, p)
        if height is None or not abs(height - floor) <= .25 or ui.nav_gate_at(spec.plane, p):
            return False
    route = walk.mesh.route(start, end, heights=(floor, height), radius=.15)
    return route.status == 'mesh' and route.points == [end]


def _refused(spec, why, value):
    """Log which check of the strict entry refused (12-20: 20111/20112 refused with nothing in the log)."""
    logger.info(f'T26 pl={spec.id}: fris entry refused at {why}')
    return value


def _pose(ui, spec, walk, image):
    if (getattr(image, 'shape', None) != (720, 1280, 3) or not ui.is_in_main() or ui.is_mounted()
            or ui.joystick.is_down or herd_locked(ui) or not ui.is_hp_bar()
            or _saddle_colour(image) != 'white'):
        return _refused(spec, 'pose 64', None)
    fix = ui.minimap.update(image, rotation=True)
    here = fix.position
    # Live 12-19 09:34:51-55 20111: at the stop by Guagua the minimap arrow gave no rotation on any frame (camera
    # 33.5, inner cone 34.1, 对话 row at (809, 365)) and the entry failed. The rotation may be missing: the facing
    # checks then rely on the row (fris_dialogue).
    if (not fix.local or fix.plane != spec.plane or here is None or fix.camera is None
            or not all(map(math.isfinite, (*here, fix.camera)))
            or (fix.rotation is not None and not math.isfinite(fix.rotation))
            or not (fix.similarity >= .9 and fix.inlier >= .48) or not _quiet(ui)):
        return _refused(spec, 'pose 74', None)
    npc, _, _, expected, _, _ = _STOPS[spec.id]
    y = _floor(walk.mesh, here)
    tracked = ui.nav_height_here(here)
    if (y is None or not abs(y - npc[2]) <= 1.05 or (tracked is not None and not abs(tracked - y) <= 1.25)
            or ui.nav_gate_at(spec.plane, here) or ui.nav_gate_at(spec.plane, npc[:2])
            or not ui.nav_flight_clear_of_gates(spec.plane, here, npc[:2])):
        return _refused(spec, 'pose 81', None)
    # 15:01:56–58: the full cone alternated between 125° and 345°
    # while the two disjoint inner rings both stayed near 344°.
    inner = _inner_cone(ui.minimap, image, fix)
    if inner is None and abs(angle_diff(fix.camera, expected)) <= 6.:
        # Live 12-19 21:45:34-38 20111: on the coast by Guagua the inner rings gave nothing (no rotation either)
        # while the full cone read 38.6 for the expected 35. The minimap holds the full cone through the backwards
        # reads the inner rings were taken for (e36b4e90); it counts when it agrees with the heading.
        inner = fix.camera
    if (inner is not None and 6. < abs(angle_diff(inner, expected)) <= 30.
            and abs(angle_diff(inner, fix.camera)) <= 6.):
        # Live 12-20 05:26:35-39 20111 (replayed): on the coast, everything right but the camera at 42 for the
        # expected 35. Ask the loop to turn to the heading instead of refusing (_TURN).
        return _TURN
    if (inner is None or not abs(angle_diff(inner, expected)) <= 6.
            or (abs(angle_diff(inner, fix.camera)) > 6.
                and not (spec.id == 20112 and 120. <= fix.camera <= 140.))):
        return _refused(spec, 'pose 98', None)
    return here, inner, fix.rotation


def _story_started(ui):
    # The two verified 08:30 and 08:31 transitions took 6.98 and
    # 6.87 seconds. Do not retry the click or wait out an empty HUD.
    for _ in ui.loop(skip_first=False, timeout=Timer(9., count=3)):
        if ui.appear(POPUP_CONFIRM) or ui.is_field_combat():
            return False
        if not ui.is_in_main() and (ui.appear(STORY_AUTO) or ui.appear(STORY_HIDE)):
            return True
        if ui.is_in_main() and ui._mg_is_challenge_hud():
            return True
    return False


def fris_dialogue(ui, spec):
    """None retains the usual entry at other poses. True only hands off to the existing story checks."""
    if spec.id not in _STOPS or game_lang() != 'cn' or not ui._has_nav_context():
        return None
    npc, stop, end, heading_at, facing, duration = _STOPS[spec.id]
    origin = ui.minimap.position
    # Settle on the stop (place, heading, two stable reads) wherever the route landed and the camera ended
    # (dulu_settle; 12-19 runs 24-26: 2 m off the stop, on it facing 330 for 35).
    coast = spec.id == 20111 and origin is not None and math.dist(origin, _COAST) <= .3
    if origin is not None and math.dist(origin, stop) <= 4. and not coast:
        if math.dist(origin, stop) > .3:
            from tasks.explore.minigames.dulu_settle import settle_at_stop

            settled = settle_at_stop(ui, spec, stop, tolerance=.28, heading=heading_at,
                                     safe=lambda here: ui.nav_flight_clear_of_gates(spec.plane, here, stop))
            if settled is None:
                return None
            origin = settled
    if origin is None or (math.dist(origin, stop) > .3
                          and not (spec.id == 20111 and math.dist(origin, _COAST) <= .3)):
        return None
    if (spec.type != 26 or spec.plane != 101000 or spec != minigame_spec(spec.id)
            or [spec.object_world_pos(o) for o in spec.objects_by_tag('npc') if o.spawner == 6041161] != [npc]):
        return False
    walk = ui.nav_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.tags is None or mesh.vertex_y is None:
        return False
    last = stepped = None
    turns = 0
    hp = 0.
    deadline = Timer(9., count=4).start()
    for _ in ui.loop(skip_first=False, timeout=deadline):
        stamp = time.monotonic()
        frame = ui.device.image
        pose = _pose(ui, spec, walk, frame)
        if pose == _TURN and turns < 2:
            turns += 1
            ui.camera_set(heading_at, threshold=4, trials=2)
            last = None
            continue
        if pose is None or pose == _TURN:
            return _refused(spec, 'entry 157', False)
        here, camera, rotation = pose
        health = ui.hp_ratio()
        if not .45 < health <= 1. or health < hp:
            return _refused(spec, 'entry 161', False)
        hp = health
        near = math.dist(here, stop) <= .28
        if stepped is not None:
            if math.dist(here, stepped) > 1.3 or math.dist(here, end) > 1.15:
                logger.info(f'T26 pl={spec.id}: after the step at {here}, {math.dist(here, stepped):.2f} m from '
                            f'{stepped}, {math.dist(here, end):.2f} m from {end}')
                return _refused(spec, 'entry 168', False)
        elif not near and not (spec.id == 20111 and math.dist(here, _COAST) <= .28):
            return _refused(spec, 'entry 170', False)
        sample = frame[120:540:8, 240:1060:8]
        if last and np.count_nonzero(cv2.absdiff(last[4], sample).max(axis=2) > 20) < 8:
            continue
        rows = OCR_GUAGUA_ROWS.detect_and_ocr(frame)
        if rows and (len(rows) != 1 or rows[0].ocr_text.strip() != '对话' or not rows[0].score >= .9
                     or not math.dist(rows[0].center, (809, 364)) <= 9.):
            return _refused(spec, 'entry 177', False)
        if ui.device.image is not frame or deadline.reached():
            return _refused(spec, 'entry 179', False)
        if time.monotonic() - stamp > .65:
            last = None
            continue
        previous, last = last, (stamp, here, camera, rotation, sample.copy(), rows[0].center if rows else None)
        if (not previous or not 0. < stamp - previous[0] <= 1.6 or math.dist(here, previous[1]) > .2
                or abs(angle_diff(camera, previous[2])) > 5. or (rotation is None) != (previous[3] is None)
                or (rotation is not None and abs(angle_diff(rotation, previous[3])) > 9.)
                or bool(rows) != bool(previous[5])):
            continue
        gap = math.dist(here, npc[:2])
        error = abs(angle_diff(rotation, bearing(here, npc))) if rotation is not None else None
        if rows:
            # Without the arrow the exact 对话 row, twice at the same place, 0.35-2.25 m from Guagua is the evidence
            logger.info(f'T26 pl={spec.id}: row at {rows[0].center} (before {previous[5]}), {gap:.2f} m from '
                        f'Guagua, facing error {error}, step {stepped} -> {here}')
            # 12-20 13:23:00 20112: the game showed the row 2.49 m from Guagua (facing error 6.6), refused at 2.25
            # 12-20 13:55:59 20111: the row twice at (809, 365) 1.29 m from Guagua with a facing error of 117 was
            # refused; the exact row is the game's own word that Guagua is in reach: the facing is only logged.
            # 12-20 14:23:04 20111 (run 36): the pull only turned the character round (0.07 m) and the row stood
            # 1.36 m from Guagua with a facing error of 8; a turn to face Guagua is the step's evidence as well.
            turned = error is not None and error <= 30.
            if (not .35 <= gap <= 2.6
                    or math.dist(previous[5], rows[0].center) > 5.
                    or (stepped is not None and ((math.dist(here, stepped) < .15 and not turned)
                                                 or not _lane(ui, spec, walk, stepped, here)))):
                return _refused(spec, 'entry 199', False)
            if time.monotonic() - stamp > .65 or deadline.reached():
                return _refused(spec, 'entry 201', False)
            ui.device.click(rows[0].button)
            return _story_started(ui)
        if stepped is not None or not near:
            continue
        # The step to `end` is the same whichever way the character faces: after the settle it faced Guagua (12-20
        # 01:57:07 20112: rotation 112, 14 degrees off) or gave no rotation (12-19 00:54 20112), and the recorded
        # facing-away pose refused or waited until the deadline. The lane check stays; the row still has to appear.
        if time.monotonic() - stamp > .65 and not deadline.reached():
            # 12-20 13:52:03 20112: a slow frame refused the step; wait for a fresh one instead
            last = None
            continue
        if not _lane(ui, spec, walk, here, end) or deadline.reached():
            return _refused(spec, 'turn back lane or deadline', False)
        logger.info(f'T26 pl={spec.id}: turn back towards Guagua from {here}')
        # The step was timed from the recorded pose facing away (part of the pull turns the character round).
        # Facing Guagua already, or unknown, the same pull carries farther (12-20 07:22:04 20112: the row came up
        # and the stop check then refused): 60 percent of it.
        recorded = rotation is not None and abs(angle_diff(rotation, facing)) <= 10.
        walk_pulse(ui.device, angle_diff(bearing(here, end), camera + GotoController.CONE_OFFSET),
                   duration if recorded else round(duration * .6))
        stepped, last = here, None
    return _refused(spec, 'entry 220', False)
