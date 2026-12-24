"""PL11010: recover the gold chest after both escort counters have reached 1/1."""
import math
import time
from dataclasses import replace

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import GET_REWARD, POPUP_CONFIRM
from assets.explore.asset import MG_RACE_CRYSTAL
from module.base.lang import game_lang
from module.base.words import variants
from tasks.chest.chest import CHEST_INTERACTIONS
from tasks.chest.indicator import chest_indicators, indicator_position
from tasks.combat.boss_catch import boss_active_layer_ratio, boss_hp_ratio
from tasks.combat.enemy import enemy_bars
from tasks.explore.minigames.cage_route import _clear_pad, _floor, _samples
from tasks.explore.minigames.camp_chest import _saddle_colour, linked_lid
from tasks.explore.minigames.camps import _close_plate, _protected
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.rewards import OCR_RACE_CRYSTALS
from tasks.map.control.joystick import walk_pulse
from tasks.map.control.waypoint import GotoController, MotionModel
from tasks.map.keywords import WorldInteraction_23
from tasks.map.resource.resource import angle_diff, bearing
from tasks.map.route.target import select_targets

PLANE = 100000
PAD = (-193., 356.)
CHEST = (-183.969, 358.503, 177.048)
DELIVERY = (-184.711, 355.169, 177.41)


def _layout(spec, progress):
    if (game_lang() != 'cn' or progress != (1, 1) or not all(type(x) is int for x in progress)
            or not spec or spec != minigame_spec(11010) or spec.plane != PLANE or spec.type != 28
            or spec.reward != '6001502' or spec.is_three_star or spec.forbid_mount or spec.forbid_fly):
        return False
    for tag, spawner, point in (('chest', 50030, CHEST), ('trigger03', 6040030, DELIVERY)):
        rows = spec.objects_by_tag(tag)
        if len(rows) != 1 or rows[0].spawner != spawner or spec.object_world_pos(rows[0]) != point:
            return False
    return True


def _hazards():
    rows = select_targets(PLANE, categories=['enemy_fixed', 'enemy_random', 'boss', 'kibo', 'chest'])
    near = [o for o in rows if math.dist(o.position, CHEST[:2]) <= 35.]
    if (any(o.kind == 'chest' and math.dist(o.position, CHEST[:2]) <= 16. for o in near)
            or not {3035, 5052}.issubset({o.ref for o in near})):
        return ()
    return tuple(o.position for o in near if o.kind != 'chest')


def _lane(ui, walk, hazards, start, end):
    if (not hazards or not ui.nav_flight_clear_of_gates(PLANE, start, end)
            or not ui.nav_flight_clear_of_gates(PLANE, end, start)):
        return False
    mesh = walk.mesh
    low = last = _floor(mesh, start)
    if low is None:
        return False
    for p in (start, *_samples(start, end, .3)):
        y = _floor(mesh, p)
        if (y is None or not 176.35 <= y <= 178.2 or not abs(last-y) <= .3 or ui.nav_gate_at(PLANE, p)
                or any(math.dist(p, h) < 8. for h in hazards)):
            return False
        last = y
    for a, b, levels in ((start, end, (low, last)), (end, start, (last, low))):
        line = walk.line(a, b)
        if line.water or line.steep or line.is_blocked:
            return False
        plan = mesh.route(a, b, heights=levels, radius=.1)
        if plan.status != 'mesh' or plan.points != [b] or hasattr(plan.points[0], 'kind'):
            return False
    return True


def delivery_target(ui, target, progress):
    """Return no destination on an unsafe revisit. Never substitute a second rescue."""
    spec = minigame_spec(11010)
    if (not _layout(spec, progress) or target != spec.to_route_target() or not ui._has_nav_context()
            or ui.nav_fly_has_stamina is not False or PLANE not in ui._fly_plane_confirmed_set()
            or not ui.collectible_flight_enabled(PLANE) or not ui.nav_fly_allowed(PLANE)):
        return None
    walk = ui.nav_walk(PLANE)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or walk.plane != PLANE or mesh.tags is None or mesh.vertex_y is None:
        return None
    y = _floor(mesh, PAD)
    hazards = _hazards()
    if (y is None or not abs(y - 177.3) <= .25 or not _clear_pad(walk, PAD, y)
            or not _lane(ui, walk, hazards, PAD, CHEST[:2]) or ui._nav_target_has_roof(PLANE, PAD, height=y)):
        return None
    # The east bank has an unrelated random patrol at (-176,359.3).
    # Keep even the outer edge of the landing away from its alert radius.
    for i in range(16):
        angle = math.tau*i/16
        point = PAD[0]+2.25*math.cos(angle), PAD[1]+2.25*math.sin(angle)
        h = _floor(mesh, point)
        if (h is None or not abs(h-y) <= 1.25 or ui._nav_target_has_roof(PLANE, point, height=h)
                or any(math.dist(point, o) < 14. for o in hazards)
                or not _lane(ui, walk, hazards, point, CHEST[:2])):
            return None
    return replace(target, position=PAD, height=y)


def _sample(image):
    return cv2.resize(image[120:540, 240:1060], (103, 53), interpolation=cv2.INTER_AREA)


def _fresh(image, previous):
    return np.count_nonzero(cv2.absdiff(image, previous).max(axis=2) > 10) >= 10


def _along(start, point, reach):
    """Keep the short approach inside its measured strip, including after joystick release."""
    dx, dz = CHEST[0]-start[0], CHEST[1]-start[1]
    cross = abs(dx*(point[1]-start[1]) - dz*(point[0]-start[0])) / math.hypot(dx, dz)
    return (math.dist(start, point) <= reach and cross <= .45
            and math.dist(point, CHEST[:2]) <= math.dist(start, CHEST[:2]) + .12)


def _row(ui):
    """Require the single exact action in both the raw interaction strip and the matched chest list."""
    from tasks.explore.minigames.runner import OCR_MG_INTERACT

    raw = [q for q in OCR_MG_INTERACT.detect_and_ocr(ui.device.image) if 292 <= q.center[1] <= 435]
    rows = ui.interact_rows(CHEST_INTERACTIONS)
    if not raw and not rows:
        return None
    if (len(raw) != 1 or len(rows) != 1 or rows[0].matched_keyword != WorldInteraction_23
            or raw[0].ocr_text.strip() not in (WorldInteraction_23.cn, *variants('金质宝箱'), '宝箱')
            or rows[0].ocr_text.strip() not in (raw[0].ocr_text.strip(), WorldInteraction_23.cn)
            or not raw[0].score >= .94 or math.dist(raw[0].center, rows[0].center) > 6.
            or math.dist(rows[0].center, (809, 364)) > 12.):
        return False
    return rows[0]


class _Visit:
    def __init__(self, ui, walk, hazards):
        self.ui, self.walk, self.hazards = ui, walk, hazards
        self.deadline = time.monotonic() + 85.
        self.hp = 0.
        self.view = None

    def _fix(self):
        from tasks.explore.minigames.escort import _rescue_hud

        ui = self.ui
        frame = ui.device.image
        if (time.monotonic() >= self.deadline or getattr(frame, 'shape', None) != (720, 1280, 3)
                or not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.appear(GET_REWARD)
                or _rescue_hud(ui) or ui._mg_is_challenge_hud() or ui.is_world_dead() or ui.nav_interrupted()
                or ui.nav_flying or ui.nav_riding or ui.is_mounted() or ui.is_flying() or ui.is_fly_up_visible()
                or _saddle_colour(frame) != 'white' or ui.joystick.is_down or ui.is_field_locked_on(frame)
                or ui.is_field_combat() or ui.is_combo() or ui.is_auto_fighting() or enemy_bars(frame)
                or boss_hp_ratio(frame) is not None or boss_active_layer_ratio(frame) is not None
                or not ui.is_hp_bar() or _protected(ui) or _close_plate(frame)):
            return None
        hp = ui.hp_ratio()
        if not .45 < hp <= 1. or hp < self.hp:
            return None
        self.hp = hp
        fix = ui.minimap.update(frame, rotation=False)
        p = fix.position
        if (not fix.local or fix.plane != PLANE or p is None or fix.camera is None
                or not all(map(math.isfinite, (*p, fix.camera))) or not (fix.similarity >= .85 and fix.inlier >= .56)
                or not .72 <= math.dist(p, CHEST[:2]) <= 11.7 or _protected(ui) or ui.device.image is not frame):
            return None
        floor = _floor(self.walk.mesh, p)
        tracked = ui.nav_height_here(p)
        if (floor is None or tracked is None or not abs(floor-tracked) <= 1.25
                or not self.hazards or any(math.dist(p, h) < 8. for h in self.hazards)
                or ui.nav_gate_at(PLANE, p)):
            return None
        return fix

    def _reward(self, here):
        """One chest tap. Require a new reward and two fresh empty views at the same spot."""
        ui = self.ui
        last = None
        awarded = False
        for _ in ui.loop(skip_first=False, timeout=Timer(12., count=4)):
            if ui.appear(POPUP_CONFIRM):
                return False
            if ui.appear(GET_REWARD):
                if not awarded:
                    logger.info('T28 pl=11010: reward panel appeared after opening the chest')
                awarded = True
                last = None
                ui.appear_then_click(GET_REWARD, interval=1.5)
                continue
            if not ui.is_in_main():
                last = None
                continue
            fix = self._fix()
            if fix is None or math.dist(fix.position, here) > .35:
                return False
            image = ui.device.image
            if ui.appear(MG_RACE_CRYSTAL):
                # The fixed CN 6001502 drop includes 15 crystals.
                if OCR_RACE_CRYSTALS.ocr_single_line(image).strip() == '15':
                    if not awarded:
                        logger.info('T28 pl=11010: observed the 15-crystal delivery drop')
                    awarded = True
                last = None
                continue
            if (not awarded or _row(ui) is not None or any(icon.distance <= 4 for icon in chest_indicators(ui))
                    or ui.device.image is not image):
                last = None
                continue
            sample = _sample(image)
            if last is not None and _fresh(sample, last):
                return True
            last = sample
        return False

    def claim(self):
        from tasks.explore.minigames.escort import _rescue_hud

        ui = self.ui
        previous = origin = before_turn = None
        turns = steps = 0
        nudged = False
        # Completion labels linger briefly and the gold indicator spawns a moment later.
        for _ in ui.loop(skip_first=False, timeout=Timer(85., count=5)):
            if (time.monotonic() >= self.deadline or not ui.is_in_main() or ui.appear(POPUP_CONFIRM)
                    or ui.appear(GET_REWARD) or ui.appear(MG_RACE_CRYSTAL) or _protected(ui)
                    or _close_plate(ui.device.image)):
                return False
            if not steps and not turns and (_rescue_hud(ui) or ui._mg_is_challenge_hud()):
                previous = None
                continue
            fix = self._fix()
            if fix is None:
                return False
            p, camera = fix.position, fix.camera
            distance = math.dist(p, CHEST[:2])
            if origin is not None:
                start, reach = origin
                if not _along(start, p, reach):
                    return False
                if distance > math.dist(start, CHEST[:2]) - .06:
                    previous = None
                    continue
            error = angle_diff(bearing(p, CHEST), camera + GotoController.CONE_OFFSET)
            if before_turn is not None:
                base, prior, old_error = before_turn
                if math.dist(p, base) > .3:
                    return False
                if abs(angle_diff(camera, prior)) < 8.:
                    previous = None
                    continue
                if abs(error) > old_error + 4.:
                    return False
            image = ui.device.image
            sample = _sample(image)
            if self.view is not None and not _fresh(sample, self.view):
                continue
            icons = chest_indicators(ui)
            if not icons:
                previous = None
                continue
            if len(icons) != 1:
                return False
            icon = icons[0]
            if not icon.distance or abs(distance-icon.distance) > 1.1:
                previous = None
                continue
            if linked_lid(image, icon):
                return False
            row = _row(ui) if distance <= 2.4 else None
            if row is False or ui.device.image is not image:
                return False
            centre = row.center if row else None
            if (previous is None or math.dist(previous[0], p) > .22
                    or abs(angle_diff(previous[1], camera)) > 6. or math.dist(previous[2], icon.point) > 9.
                    or previous[3] != icon.distance or (centre is None) != (previous[4] is None)
                    or (centre is not None and math.dist(previous[4], centre) > 5.)):
                previous = p, camera, icon.point, icon.distance, centre, sample
                continue
            if not _fresh(sample, previous[5]):
                continue
            if (not _lane(ui, self.walk, self.hazards, p, CHEST[:2])
                    or (origin is not None and not _lane(ui, self.walk, self.hazards, origin[0], p))
                    or time.monotonic() >= self.deadline or ui.device.image is not image):
                return False
            self.view = sample
            previous = origin = before_turn = None
            ui.nav_height_track(p)
            if abs(error) > 14.:
                if turns >= 4 or (icon.point[0]-640)*error < 0:
                    return False
                # 21:43:36. The 1m disc was at x=434, but the camera
                # faced 117 degrees away. Keep the player stationary.
                turn = max(-91., min(91., error*.84))
                logger.info(f'T28 pl=11010: face the {icon.distance}m delivery marker from {p}, turn {turn:.1f}°')
                ui.joystick.camera_turn(turn)
                before_turn = p, camera, abs(error)
                turns += 1
                continue
            projected = indicator_position(icon, p, camera + GotoController.CONE_OFFSET)
            if (icon.side or projected is None or math.dist(projected, CHEST[:2]) > max(.95, distance*.25)):
                return False
            if row:
                if (not 1. <= distance <= 2. or icon.distance not in (1, 2)
                        or not 320 <= icon.point[0] <= 960 or not 270 <= icon.point[1] <= 621):
                    return False
                logger.info(f'T28 pl=11010: verified the delivery chest at {distance:.2f}m')
                ui.device.click(row.button)
                return self._reward(p)
            if steps >= 14 or distance < 1.3:
                return False
            if distance <= 1.86:
                if nudged:
                    return False
                nudged = True
                duration = 90
            else:
                duration = max(90, min(620, round(1000*(distance-1.72)/MotionModel.WALK_SPEED)))
            radius = min(1.75, duration*.0025 + .24, distance-.75)
            logger.info(f'T28 pl=11010: chest approach from {p}, {distance:.2f}m remaining, {duration}ms')
            walk_pulse(ui.device, error, duration)
            origin = p, radius
            steps += 1
        return False


def claim_delivery(ui, spec, progress):
    """Only for a confirmed delivery on PL11010. Never start, fight or credit an attempted interaction."""
    if (not _layout(spec, progress) or not ui._has_nav_context() or ui.minimap.plane != PLANE
            or ui.minimap.position is None or not math.dist(ui.minimap.position, CHEST[:2]) <= 11.7):
        return False
    walk = ui.nav_walk(PLANE)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or walk.plane != PLANE or mesh.tags is None or mesh.vertex_y is None:
        return False
    if not _Visit(ui, walk, _hazards()).claim():
        return False
    ui.chest_count += 1
    return True
