"""Reframe the first PL12054 Dulu after the white grass hides the challenge heading."""
import math
import time

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import GET_REWARD, POPUP_CONFIRM
from assets.explore.mole.asset import MG_MOLE_UNLOCKED
from module.base.button import get_button
from module.base.lang import game_lang
from tasks.chest.indicator import arrow_side
from tasks.combat.enemy import enemy_bars
from tasks.explore.minigames import dulu
from tasks.explore.minigames.cage_route import _floor
from tasks.explore.minigames.camp_chest import _saddle_colour
from tasks.explore.minigames.camps import _close_plate, _protected
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.dulu_flank import FIRST, PEN, SECOND, THIRD, layout
from tasks.explore.minigames.dulu_overlap import _projected_x
from tasks.map.control.waypoint import GotoController
from tasks.map.resource.resource import angle_diff, bearing

STOP = (-4., -513.54)


def _before(image, fix, expected):
    """The untouched 32 m marker checks the cone. The edge arrow cannot locate an animal."""
    if not abs(angle_diff(fix.camera, 22.)) <= 4.:
        return None
    spots = sorted(dulu.marker_centres(image))
    if (len(spots) != 3 or math.dist(spots[0], (367, 231)) > 8.
            or math.dist(spots[1], (707, 248)) > 8. or math.dist(spots[2], (1032, 282)) > 8.
            or arrow_side(image, spots[2]) != 'right'):
        return None
    marks = sorted(dulu._markers(image, include_distant=True), key=lambda m: m.distance)
    if len(marks) != 2 or any(m.side for m in marks):
        return None
    near, far = marks
    if (near.point != spots[1] or far.point != spots[0] or near.distance != 9 or far.distance != 32
            or abs(math.dist(fix.position, SECOND[:2]) - far.distance) > 1.
            or abs(_projected_x(fix.position, fix.camera, SECOND) - far.point[0]) > 43.):
        return None
    animal = dulu._herd_position(near, fix.position, fix.camera)
    if (not animal or not 4.8 <= math.dist(animal, expected) <= 7.3
            or math.dist(expected, PEN[:2]) - math.dist(animal, PEN[:2]) < 4.5):
        return None
    return animal


def _read(ui, walk, expected, turned):
    from tasks.explore.minigames import escort

    image = ui.device.image
    if (getattr(image, 'shape', None) != (720, 1280, 3) or not ui.is_in_main()
            or ui.appear(POPUP_CONFIRM) or ui.appear(GET_REWARD) or ui.is_mounted() or ui.is_flying()
            or ui.is_field_combat() or ui.is_auto_fighting() or ui.is_combo() or ui.joystick.is_down
            or enemy_bars(image) or _saddle_colour(image) != 'white' or not ui.is_hp_bar()
            or not .98 <= ui.hp_ratio() <= 1.):
        return None
    fix = ui.minimap.update(image, rotation=False)
    here = fix.position
    if (not fix.local or fix.plane != 100000 or here is None or fix.camera is None
            or not (fix.similarity >= .9 and fix.inlier >= .7 and math.isfinite(fix.camera))
            or not math.dist(here, STOP) <= .3 or _protected(ui) or _close_plate(image)
            or ui.nav_gate_at(100000, here)):
        return None
    floor = _floor(walk.mesh, here)
    tracked = ui.nav_height_here(here)
    if (floor is None or not abs(floor - 120.94) <= .35
            or (tracked is not None and not abs(floor - tracked) <= 1.25)):
        return None
    if turned is None:
        # 01:35:56: the translucent title is still legible at 225.
        # The white reticle over yellow grass permits a camera check only.
        if (not ui.match_white(dulu.MG_SUBMAP_CHALLENGE_CHECK, threshold=225, similarity=.89)
                or not get_button(MG_MOLE_UNLOCKED).match_template_white(image, threshold=210, similarity=.92)
                or escort.OCR_HERD_SCORE.ocr_single_line(image) != (0, 3, 3)):
            return None
        animal = _before(image, fix, expected)
    else:
        # Do not keep the grass-specific readings for the new scene.
        if (dulu.herd_locked(ui) or not dulu.escort_hud(ui) or not 5. <= angle_diff(fix.camera, turned) <= 17.
                or escort._herd_count(ui, 3) != 0):
            return None
        marks = list(dulu._markers(image))
        if (len(marks) != 1 or marks[0].side or not 8 <= marks[0].distance <= 10
                or not 595 <= marks[0].point[0] <= 681):
            return None
        animal = dulu._herd_position(marks[0], here, fix.camera)
        if not animal or math.dist(animal, expected) > 1.25:
            return None
    return (here, fix.camera, animal) if animal and image is ui.device.image else None


def recover_first(ui, spawn, pen, props, expected, last, budget):
    """Pan once and require a new pair on the regular HUD before returning to the drive loop."""
    spec = minigame_spec(12054)
    if (game_lang() != 'cn' or spawn != FIRST or pen != PEN or not layout(spec, spawn, pen)
            or not math.dist(last, (-6.60, -518.99)) <= .55 or not math.dist(expected, FIRST[:2]) <= 1.25
            or not ui._has_nav_context() or ui.minimap.plane != spec.plane or ui.minimap.position is None
            or not math.dist(ui.minimap.position, STOP) <= .35
            or list(props) != [spec.object_world_pos(o)[:2] for o in spec.objects_by_spawner(6040750, 6021850)]):
        return None
    walk = ui.nav_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.vertex_y is None or mesh.tags is None:
        return None
    prior = turned = previous = None
    for _ in ui.loop(skip_first=False, timeout=Timer(7., count=4)):
        now = time.monotonic()
        if budget.reached():
            return None
        reading = _read(ui, walk, expected, turned)
        if not reading or budget.reached() or time.monotonic() - now > 1.:
            return None
        here, camera, animal = reading
        scene = ui.device.image[120:540:8, 240:1060:8]
        if previous is not None and np.count_nonzero(cv2.absdiff(previous, scene).max(axis=2) > 20) < 8:
            continue
        previous = scene.copy()
        if not prior:
            prior = now, here, camera, animal
            continue
        if (not .1 <= now - prior[0] <= 2. or math.dist(prior[1], here) > .2
                or abs(angle_diff(prior[2], camera)) > 3. or math.dist(prior[3], animal) > .65):
            return None
        if turned is None:
            error = angle_diff(bearing(here, animal) + 4., camera)
            if not 7. <= error <= 13.:
                return None
            logger.info(f'T26 pl=12054: recheck the first marker from {here} after the grass')
            ui.joystick.camera_turn(error * .77)
            ui._mg_settle(.7)
            expected, turned, prior = animal, camera, None
            continue
        aim = dulu._entry_aim(animal, pen, props)
        rear = dulu._lineup(here, animal, aim)
        # In this view the animal shifted east and needs a sidestep.
        # Only return a line outside the flight zones of all three.
        if (not rear or not 1.5 <= math.dist(here, rear) <= 4.5
                or not dulu._rear_lane(ui, walk, here, rear, props, [animal, SECOND[:2], THIRD[:2]], .6)
                or dulu.herd_locked(ui) or budget.reached() or time.monotonic() - now > 1.):
            return None
        ui.map_camera = (camera + GotoController.CONE_OFFSET) % 360.
        return animal
    return None
