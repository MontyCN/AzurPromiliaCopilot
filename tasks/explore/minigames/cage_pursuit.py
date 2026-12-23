"""Refresh the first rescue encounter before a manual field action can carry the rider out of it."""
import math
from contextlib import contextmanager

import cv2
import numpy as np
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from module.base.lang import game_lang
from tasks.combat.boss_catch import boss_active_layer_ratio, boss_hp_ratio
from tasks.combat.enemy import enemy_bars
from tasks.combat.field import ENEMY_TOP_BAR_Y, FAR_BAR_HEIGHT
from tasks.explore.minigames.camps import _close_plate, _protected
from tasks.explore.minigames.data import minigame_spec
from tasks.map.control.waypoint import GotoController
from tasks.map.resource.resource import angle_diff, bearing
from tasks.map.world.world import FAILED, SKIP


def engaged_after_walk(ui):
    """A live combo or a bar may suppress a new provocation, never authorize one."""
    image = ui.device.image
    if getattr(image, 'shape', None) != (720, 1280, 3) or not hasattr(ui, 'is_combo'):
        return False
    # PL20398 and PL20401 both gained a combo during the approach.
    # PL20399 showed bars before the combo counter became visible.
    return bool(ui.is_combo() or ui.is_field_combat() or ui.is_auto_fighting() or enemy_bars(image))


def _guard_view(ui, spec, walk, fix, trigger, guard, cage):
    """Keep the original arrival tolerances and require dry ground on the same level."""
    from tasks.explore.minigames.cage_route import _floor, _samples

    p = fix.position
    if (not fix.local or fix.plane != spec.plane or p is None or not all(map(math.isfinite, p))
            or not (fix.similarity >= .68 and fix.inlier >= .42) or fix.camera is None
            or not math.isfinite(fix.camera) or math.dist(p, trigger[:2]) > 3.6
            or math.dist(p, guard[:2]) > 3.5 or math.dist(p, cage[:2]) > (5. if spec.id == 20398 else 8.5)
            or ui.nav_gate_at(spec.plane, p) or not ui.nav_flight_clear_of_gates(spec.plane, p, guard[:2])):
        return False
    y = _floor(walk.mesh, p)
    tracked = ui.nav_height_here(p)
    if (y is None or abs(y - guard[2]) > 1.25 or (tracked is not None and abs(tracked - y) > 1.25)):
        return False
    line = walk.line(p, guard[:2])
    if line.water or line.steep or line.is_blocked:
        return False
    for point in _samples(p, guard[:2], .4):
        floor = _floor(walk.mesh, point)
        if floor is None or not abs(floor - y) <= 1.25:
            return False
    return True


def _settled_west(ui, walk, anchor, fix):
    """The PL20399 west approach can finish coasting before the first camera movement."""
    from tasks.explore.minigames.cage_fris import WEST
    from tasks.explore.minigames.cage_route import _floor

    p = fix.position
    # 21:47:23: after reading both 0/1 labels, the player stopped at
    # (904.74,1082.48). Both fixes stayed on the checked 1.65m pad.
    tracked = ui.nav_height_here(p)
    if (math.dist(anchor, (903.30, 1081.61)) > .32 or math.dist(p, (904.74, 1082.48)) > .32
            or max(math.dist(q, WEST) for q in (anchor, p)) > 1.65
            or not 1.2 <= math.dist(anchor, p) <= 1.95
            or not (fix.similarity >= .92 and fix.inlier >= .58 and abs(angle_diff(fix.camera, 52.)) <= 6.)
            or tracked is None or ui.joystick.is_down or ui.nav_interrupted()):
        return False
    levels = _floor(walk.mesh, anchor), _floor(walk.mesh, p)
    if None in levels or not abs(levels[0]-levels[1]) <= .55 or not abs(levels[1]-tracked) <= 1.25:
        return False
    for a, b, heights in ((anchor, p, levels), (p, anchor, levels[::-1])):
        line = walk.line(a, b)
        if (line.water or line.steep or line.is_blocked or ui.nav_gate_at(101000, a)
                or not ui.nav_flight_clear_of_gates(101000, a, b)):
            return False
        path = walk.mesh.route(a, b, heights=heights, radius=.1)
        if path.status != 'mesh' or path.points != [b] or hasattr(path.points[0], 'kind'):
            return False
    return True


def review_first_contact(ui, spec, cage, deadline):
    """Only turn toward the first group from two quiet views. Never provoke, walk or claim here."""
    from tasks.explore.minigames import escort

    if (game_lang() != 'cn' or spec.id not in (20398, 20399) or spec != minigame_spec(spec.id)
            or cage != spec.pos or not ui._has_nav_context()):
        return FAILED
    groups, triggers = spec.objects_by_tag('group01'), spec.objects_by_tag('trigger02')
    if (len(groups) != 1 or groups[0].spawner != 99010 or groups[0].expand_id != (9511 if spec.id == 20398 else 9510)
            or len(triggers) != 1 or triggers[0].spawner != 6040030):
        return FAILED
    guard, trigger = spec.object_world_pos(groups[0]), spec.object_world_pos(triggers[0])
    walk = ui.nav_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.tags is None or mesh.vertex_y is None:
        return FAILED
    until = min(deadline, escort.time.monotonic() + 8.)
    previous = turned = anchor = None
    unreadable = None
    resampled = False
    arrival_hp = None
    for _ in ui.loop(skip_first=False, timeout=(8., 2)):
        image = ui.device.image
        if (escort.time.monotonic() >= until or getattr(image, 'shape', None) != (720, 1280, 3)
                or not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_mounted() or ui.is_flying()
                or not escort._rescue_frame(image) or not ui.is_hp_bar() or not .45 < ui.hp_ratio() <= 1.
                or boss_hp_ratio(image) is not None or boss_active_layer_ratio(image) is not None):
            return FAILED
        fix = ui.minimap.update(image, rotation=False)
        if _protected(ui) or _close_plate(image):
            return SKIP
        if not _guard_view(ui, spec, walk, fix, trigger, guard, cage):
            return FAILED
        if anchor is None:
            anchor = fix.position
            arrival_hp = ui.hp_ratio()
        error = angle_diff(bearing(fix.position, guard), fix.camera)
        bars = enemy_bars(image)
        if any(b.y <= ENEMY_TOP_BAR_Y for b in bars):
            return FAILED
        fighting = ui.is_field_combat() or ui.is_combo()
        if math.dist(anchor, fix.position) > .35:
            if (spec.id != 20399 or turned is not None or resampled or not previous or previous[1]
                    or fighting or bars or ui.is_auto_fighting() or ui.is_field_locked_on()
                    or not arrival_hp <= ui.hp_ratio() <= 1.
                    or abs(angle_diff(previous[2], fix.camera)) > 6.
                    or not _settled_west(ui, walk, anchor, fix)):
                return FAILED
            # Discard both the pre-coast fix and its counter evidence.
            # Require two new quiet observations before looking at the guards.
            resampled, anchor, previous = True, fix.position, None
        if (resampled and turned is None
                and (fighting or bars or ui.is_auto_fighting() or ui.is_field_locked_on()
                     or ui.joystick.is_down or ui.nav_interrupted() or not arrival_hp <= ui.hp_ratio() <= 1.)):
            return FAILED
        close = any(b.h > FAR_BAR_HEIGHT or b.y >= 300 for b in bars)
        active = fighting and close
        if unreadable is not None and (not active or ui.is_field_locked_on()
                                       or math.dist(anchor, fix.position) > .2
                                       or abs(angle_diff(fix.camera, unreadable[1])) > 6.):
            return FAILED
        if (not active and (fighting or bars or ui.is_auto_fighting() or ui.is_field_locked_on())
                or turned is not None and (abs(angle_diff(fix.camera, turned)) < 15. or abs(error) > 30.)):
            previous = None
            continue
        sample = image[120:540:8, 240:1060:8]
        if previous and np.count_nonzero(cv2.absdiff(sample, previous[0]).max(axis=2) > 20) < 8:
            continue
        if unreadable is not None and np.count_nonzero(cv2.absdiff(sample, unreadable[0]).max(axis=2) > 20) < 8:
            continue
        if escort.OCR_RESCUED.ocr_single_line(image) != (0, 1, 1):
            return FAILED
        escorted = escort.OCR_ESCORTED.ocr_single_line(image)
        if escort.time.monotonic() >= until or image is not ui.device.image:
            return FAILED
        if escorted != (0, 1, 1):
            # 00:47:40: foliage under the second slash read "071" after
            # two clean 0/1 pairs at this stop. Never interpret the text
            # as a count. Only wait once for two new, independent pairs.
            if (escorted == (0, 0, 0) and unreadable is None and spec.id == 20399
                    and active and not resampled and turned is None and not ui.is_field_locked_on()
                    and math.dist(fix.position, (904.01, 1081.67)) <= .25
                    and abs(angle_diff(fix.camera, 61.)) <= 6.
                    and fix.similarity >= .92 and fix.inlier >= .55):
                unreadable = sample.copy(), fix.camera
                previous = None
                continue
            return FAILED
        if previous and previous[1] == active and abs(angle_diff(previous[2], fix.camera)) <= 7.:
            if active:
                return 'active'
            # At 06:28 and 06:29 the camera faced 139° and 136° away
            # from the first group. A lock from there took the rider past the cage.
            if turned is None and 30. < abs(error) <= 165. and math.dist(fix.position, guard[:2]) >= 1.:
                ui.joystick.camera_turn(max(-126., min(126., .98 * error)))
                turned, previous = fix.camera, None
                continue
        previous = sample.copy(), active, fix.camera
    return FAILED


class _CagePursuit:
    def __init__(self, spec, cage, deadline, now):
        self.spec = spec
        self.cage = cage[:2]
        self.deadline = deadline
        self.now = now
        self.since = None

    def _outward(self, fix, bars):
        """PL20401 only: never chase a guard towards the waterfall lip. Elsewhere the fight follows the guards."""
        if self.spec.id != 20401:
            return False
        here = fix.position
        if not bars:
            # 17:03:25 and 14:50:20: by the cage, a guard too hurt for a readable bar held the character for 2.5 s
            # and ended the rescue at the cage itself. Only a walk on past the cage, towards the gorge, is held.
            return here[1] >= self.cage[1] + 1.5 and abs(here[0] - self.cage[0]) <= 3.
        if any(b.y <= ENEMY_TOP_BAR_Y or b.h > FAR_BAR_HEIGHT or b.y >= 300 for b in bars):
            return False
        if fix.camera is None or not math.isfinite(fix.camera):
            return True
        # Match the field controller's next .6 s joystick hold plus coast.
        dx = max(-1., min(1., (bars[0].center[0] - 640) / 320.))
        angle = math.radians(fix.camera + GotoController.CONE_OFFSET) + math.atan(dx)
        end = here[0] + 5. * math.sin(angle), here[1] + 5. * math.cos(angle)
        guard = self.spec.object_world_pos(self.spec.objects_by_tag('group01')[0])
        return math.dist(end, guard[:2]) > 14. or end[1] > self.cage[1] + 7.5

    def hold(self, ui, bars):
        """
        Veto a far walk only for real danger: a popup, a mount or flight, a special kibo, a wild kibo plate
        close by, or (PL20401) the waterfall. 12:02:44 and 10:16:20: a lost rescue header during a cut-in, an
        unread fix in the skill effects or a guard's elite bar ended fights the character was winning.
        """
        from tasks.explore.minigames.escort import _CageBoundary

        image = ui.device.image
        stamp = self.now()
        if self.since is not None and stamp - self.since >= 2.5:
            # PL20401: a guard that keeps pulling towards the waterfall is left there.
            logger.info(f'T28 pl={self.spec.id}: cage fight held towards the waterfall for 2.5 s')
            ui.control_release()
            raise _CageBoundary
        if not ui.is_in_main():
            # 14:12:20 (frames 20399_141143_cl watch_5861387826/88473) and 14:09:18: an ultimate's full-screen
            # cut-in hides the HUD for a second. It is part of the fight, not a reason to leave it.
            return False
        # 21:05:45 (frames 20398_210523_cl, a plain fight on foot): is_mounted read a skill effect as the saddle
        # and ended the rescue. A fight is never on a mount; only a flight is a reason here.
        reason = ('deadline' if stamp >= self.deadline else 'popup' if ui.appear(POPUP_CONFIRM)
                  else 'flying' if ui.is_flying()
                  else 'special kibo' if _protected(ui) else 'close wild kibo plate' if _close_plate(image) else None)
        if reason:
            logger.info(f'T28 pl={self.spec.id}: cage fight vetoed: {reason}')
            ui.control_release()
            raise _CageBoundary
        fix = ui.minimap.update(image, rotation=False)
        if (not fix.local or fix.plane != self.spec.plane or fix.position is None
                or not all(map(math.isfinite, fix.position)) or not (fix.similarity >= .68 and fix.inlier >= .42)):
            return False
        if self._outward(fix, bars):
            ui.control_release()
            if self.since is None:
                self.since = stamp
            return True
        self.since = None
        return False


@contextmanager
def watch_cage(ui, spec, cage, deadline, now):
    previous = getattr(ui, '_mg_camp_pursuit', None)
    ui._mg_camp_pursuit = _CagePursuit(spec, cage, deadline, now)
    try:
        yield
    finally:
        ui._mg_camp_pursuit = previous
