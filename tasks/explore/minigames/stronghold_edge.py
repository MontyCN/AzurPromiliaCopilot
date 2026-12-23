"""Keep pursuit inside measured T29 guard areas, away from cliffs and adjacent groups."""
import math
import time

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import GET_REWARD, POPUP_CONFIRM
from assets.explore.asset import MG_STRONGHOLD_TREASURE
from module.base.lang import game_lang
from tasks.combat.boss_catch import boss_active_layer_ratio, boss_hp_ratio
from tasks.combat.field import ENEMY_TOP_BAR_Y, FAR_BAR_HEIGHT, FIELD_ENGAGE
from tasks.explore.minigames.cage_route import _floor, _samples
from tasks.explore.minigames.camp_boundary import PursuitStopped
from tasks.explore.minigames.camps import _close_plate, _protected
from tasks.explore.minigames.data import minigame_spec
from tasks.map.control.waypoint import GotoController
from tasks.map.route.navmesh import WATER_TAG
from tasks.map.resource.resource import angle_diff, bearing
from tasks.map.world.world import FAILED

UPPER = (675.79, 1321.56)
RIVER = (655.1, 1321.7)  # unrelated fixed group 6034
PLATEAU = (884., 1123.23)
WOLVES = ((657.686, 1080.645), (669.57, 1095.55), (635.69, 1067.11))
WEST_STAND = (637.56, 1068.75, 273.24)
RIDGE = (-487.69, 130.3)
NEST_11021 = (-489.2, 139.3)
SITES = {20094: (UPPER,), 20093: (PLATEAU,), 20091: WOLVES, 11021: (RIDGE,)}


def _plane(pid):
    return 100000 if pid == 11021 else 101000


def _walk(ui, spec):
    if (spec.id not in SITES or spec != minigame_spec(spec.id) or spec.plane != _plane(spec.id) or spec.type != 29
            or not ui._has_nav_context()):
        return None
    if spec.id == 11021:
        guards = spec.objects_by_tag('monster')
        if (len(guards) != 1 or guards[0].spawner != 99010 or guards[0].expand_id != 5359
                or spec.object_world_pos(guards[0]) != (*RIDGE, 159.454)):
            return None
    walk = ui.nav_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.vertex_y is None or mesh.tags is None:
        return None
    return walk


# Floor of each fenced shelf, metres, and how far a layer may be from it
SHELF = {11021: (159.2, .65), 20093: (214.66, 1.25), 20094: (268.47, 1.25)}
# Samples around a fix, metres apart, how many must show the shelf where the mesh has a hole, and how far their
# layers may be from the shelf floor: the 11021 nest ledge slopes from 158.4 to 160.7 m, its floor below is 139 m
RING = 1.5
RING_SHELF = 4
RING_TOLERANCE = 1.6


def _layers(mesh, point):
    layers = [t for t in mesh.candidates(point) if mesh.contains(t, point)]
    if any(mesh.tags[t] == WATER_TAG for t in layers):
        return None
    return [float(mesh.height(t, point)) for t in layers]


def _shelf(mesh, point, pid):
    """
    The shelf floor under a fix, None if the fix is not on the shelf.

    PL11021 00:59: at (-490.83, 133.47) the 159.36 m shelf overhangs a 139.33 m floor, and a single floor of the
    point was required. 20:21, beside the nest at (-485.82, 137.16), the mesh has only the 139.42 m floor; five of
    the nine samples 1.5 m around it are on the shelf. PL20093 02:59: (884.96, 1126.32) on visible grass has only
    186.95 m, six of nine samples around it are on the 214.66 m plateau. A real step off a shelf (PL11021 15:25:38,
    (-480.23, 124.92), only 156.67 m) has no shelf layer at the point nor around it.
    """
    expected, tolerance = SHELF[pid]
    heights = _layers(mesh, point)
    if heights is None:
        return None
    near = [y for y in heights if abs(y - expected) <= tolerance]
    if near:
        return min(near, key=lambda y: abs(y - expected))
    ring = 0
    for dx in (-RING, 0., RING):
        for dz in (-RING, 0., RING):
            around = _layers(mesh, (point[0] + dx, point[1] + dz)) or []
            ring += any(abs(y - expected) <= max(tolerance, RING_TOLERANCE) for y in around)
    return expected if ring >= RING_SHELF else None


def _upper(mesh, point, pid):
    if point is None or not all(map(math.isfinite, point)):
        return False
    if pid in SHELF:
        y = _shelf(mesh, point, pid)
    else:
        y = _floor(mesh, point)
    if y is None:
        return False
    if pid == 11021:
        # 15:25:38: the southeast step left the 159.2 m shelf. At
        # (-480.23,124.92) the only floor is 156.67 m. The intervening
        # wall has no mesh, even at the final fix (-482.41,126.52).
        # 20:21 the guards fought at the nest, 7.1 m from the ridge spawn and 3.9 m from the nest.
        return math.dist(point, RIDGE) <= 5.5 or math.dist(point, NEST_11021) <= 4.5
    if pid == 20091:
        # 05:16:49: the HUD still showed the nest at 31m from the
        # closest guard but only 3m from group 6030. Its patrol and
        # alert radii are 6m and 8m. Never steer through that group.
        near = min(math.dist(point, spawn) for spawn in WOLVES)
        return (near <= 14. and 271.9 <= y <= 277.6
                and math.dist(point, (681.9, 1065.8)) >= max(14., near + 5.))
    if pid == 20093:
        # The first encounter crossed the east rim from 214.59m to
        # 186.56m, 4.14m from group 6029 (6m patrol + 4m alert).
        return (math.dist(point, PLATEAU) <= 8. and abs(y - 214.66) <= 1.25
                and math.dist(point, (900.2, 1121.9)) >= 10.)
    # PL20094: the nearest spawn was only 3m away but its floor
    # was 245.88m. The following encounter reached water at 241.96m.
    return (pid == 20094 and math.dist(point, UPPER) <= 8. and math.dist(point, RIVER) >= 14.
            and abs(y - 268.47) <= 1.25)


def _local(ui, walk, fix, pid):
    if (not fix.local or fix.plane != _plane(pid) or not (fix.similarity >= .68 and fix.inlier >= .42)
            or not _upper(walk.mesh, fix.position, pid) or ui.nav_gate_at(fix.plane, fix.position)):
        return False
    if pid == 11021:
        # The minimap cannot tell the shelf from the floor 20 m under it: the tracked height must be the shelf's
        tracked = ui.nav_height_here(fix.position)
        if tracked is None or not abs(tracked - SHELF[pid][0]) <= 1.25:
            return False
    return True


def _check(ui, walk, pid):
    image = ui.device.image
    if (getattr(image, 'shape', ()) != (720, 1280, 3) or not ui.is_in_main() or ui.appear(POPUP_CONFIRM)
            or ui.is_mounted() or ui.is_flying() or boss_hp_ratio(image) is not None
            or boss_active_layer_ratio(image) is not None):
        raise PursuitStopped('unverified upper shelf HUD')
    fix = ui.minimap.update(image, rotation=False)
    if _protected(ui) or _close_plate(image):
        raise PursuitStopped('protected kibo or plate', 'avoid')
    if not _local(ui, walk, fix, pid):
        raise PursuitStopped('outside the upper shelf')
    return fix


def upper_arrival(ui, spec):
    """Reacquire the actual upper layer before the first movement, even when the objective is hidden."""
    walk = _walk(ui, spec)
    if walk is None or game_lang() != 'cn':
        return False
    last = view = None
    for _ in ui.loop(skip_first=False, timeout=Timer(5., count=3)):
        try:
            fix = _check(ui, walk, spec.id)
        except PursuitStopped:
            return False
        sample = ui.device.image[60:600:8, 150:1100:8]
        if view is not None and np.count_nonzero(cv2.absdiff(view, sample).max(axis=2) > 20) < 8:
            continue
        if last is not None and math.dist(fix.position, last) <= .45:
            return True
        last, view = fix.position, sample.copy()
    return False


def _clear(ui, walk, start, end, pid):
    if not ui.nav_flight_clear_of_gates(_plane(pid), start, end):
        return False
    line = walk.line(start, end)
    if line.water or line.steep or line.is_blocked:
        return False
    last = _floor(walk.mesh, start)
    for point in _samples(start, end, .35):
        if not _upper(walk.mesh, point, pid) or (pid == 11021 and ui.nav_gate_at(100000, point)):
            return False
        # A lane needs one floor at every step: _upper() lets a fight stand over an overhang or a hole of the mesh,
        # never walk across one
        y = _floor(walk.mesh, point)
        if y is None or last is None or abs(y - last) > .5:
            return False
        last = y
    return True


def guard_destination(spec, guard):
    """Keep the original group as the objective. Only its walking destination changes."""
    if (spec.id == 20091 and game_lang() == 'cn' and spec == minigame_spec(20091)
            and guard == (*WOLVES[2], 274.077)):
        return WEST_STAND, .4
    return guard, 3.


def _wolf_path(ui, walk, here, goal, radius):
    # The west spawn projects onto a 285.23m roof. At WEST_STAND the
    # ground is 273.24m, 2.49m horizontally from the original guard.
    start = _floor(walk.mesh, here)
    end = _floor(walk.mesh, goal[:2])
    tracked = ui.nav_height_here(here)
    if (start is None or end is None or abs(end - goal[2]) > 1.
            or (tracked is not None and not abs(start - tracked) <= 1.25)
            or ui.nav_gate_at(101000, goal[:2]) or not _upper(walk.mesh, goal[:2], 20091)):
        return False
    if goal == WEST_STAND:
        # A .55m stopping circle at (637.49,1068.61) touched the
        # roof cutout at seven of 24 points. Require a clear rim too.
        for i in range(24):
            theta = math.tau * i / 24
            rim = goal[0] + radius * math.sin(theta), goal[1] + radius * math.cos(theta)
            y = _floor(walk.mesh, rim)
            if (y is None or abs(y - end) > .25 or ui.nav_gate_at(101000, rim)
                    or not _clear(ui, walk, goal[:2], rim, 20091)):
                return False
    if math.dist(here, goal[:2]) <= radius:
        return _clear(ui, walk, here, goal[:2], 20091)
    plan = walk.plan(here, goal[:2], radius=radius, heights=(start, end))
    if (plan.status not in ('straight', 'mesh') or not plan.points or plan.points[-1] != goal[:2]
            or walk.length(here, plan.points) > math.dist(here, goal[:2]) + 6.):
        return False
    for point in plan.points:
        if hasattr(point, 'kind') or not _clear(ui, walk, here, point, 20091):
            return False
        here = point
    return True


def upper_approach(ui, spec, fix, guard):
    if spec.id not in SITES or game_lang() != 'cn':
        return True
    walk = _walk(ui, spec)
    if (walk is None or guard is None or guard[:2] not in SITES[spec.id] or not _local(ui, walk, fix, spec.id)
            or guard not in [spec.object_world_pos(o) for o in spec.objects_by_tag('monster')]
            or _protected(ui) or _close_plate(ui.device.image)):
        return False
    if spec.id == 20091:
        return _wolf_path(ui, walk, fix.position, *guard_destination(spec, guard))
    return _clear(ui, walk, fix.position, guard[:2], spec.id)


class _Edge:
    def __init__(self, walk, pid):
        self.walk = walk
        self.pid = pid
        self.missing = None
        self.held = None
        self.plateau_view = None
        self.plateau_guard = None
        self.turned = False

    def _look_at_plateau(self, ui, fix, now):
        """Only change the camera during the existing barless hold. Never restart its clock."""
        from tasks.combat.enemy import enemy_bars
        from tasks.explore.minigames.camp_chest import _saddle_colour
        from tasks.explore.minigames.stronghold import progress

        image = ui.device.image
        previous, self.plateau_view = self.plateau_view, None
        here = fix.position
        # 15:34:23–24. The 0/2 and 0/1 objectives remained visible,
        # but the only upper spawn was 94 degrees to the left.
        if (game_lang() != 'cn' or self.turned or not ui.is_combo() or ui.is_auto_fighting()
                or ui.is_field_locked_on() or ui.joystick.is_down or ui.appear(GET_REWARD)
                or not ui.is_hp_bar() or _saddle_colour(image) != 'white' or fix.camera is None
                or not abs(angle_diff(fix.camera, 84.)) <= 6. or math.dist(here, (884.89, 1118.2)) > .35
                or not (fix.similarity >= .9 and fix.inlier >= .5) or enemy_bars(image)
                or enemy_bars(cv2.addWeighted(image, 1.5, image, 0., -85.))):
            return
        error = angle_diff(bearing(here, PLATEAU), fix.camera + GotoController.CONE_OFFSET)
        hp = ui.hp_ratio()
        if not (-103. <= error <= -80. and .8 <= hp <= 1.) or not _clear(ui, self.walk, here, PLATEAU, 20093):
            return
        if progress(ui, 2) != (0, 0) or image is not ui.device.image:
            return
        view = image[120:540:8, 240:1060:8]
        if (previous and .1 <= now - previous[0] <= 1.4 and math.dist(here, previous[1]) <= .2
                and abs(angle_diff(fix.camera, previous[2])) <= 5. and hp >= previous[3]
                and np.count_nonzero(cv2.absdiff(view, previous[4]).max(axis=2) > 20) >= 8):
            stamp = time.monotonic()
            if stamp - now >= .5 or stamp - self.missing >= 2.:
                return
            logger.info('T29 pl=20093: check the upper guard from the same spot')
            self.turned = True
            ui.joystick.camera_turn(max(-126., min(126., .91 * error)))
            self.plateau_view = stamp, here, fix.camera, hp, view.copy()
            return
        self.plateau_view = now, here, fix.camera, hp, view.copy()

    def _turned_view(self, ui, fix, now):
        """A pre-turn frame or a missing heading cannot authorise the next controller step."""
        from tasks.explore.minigames.stronghold import progress

        stamp, here, camera, _, before = self.plateau_view
        image = ui.device.image
        if (now - self.missing >= 2.5 or math.dist(fix.position, here) > .45 or ui.appear(GET_REWARD)
                or ui.is_auto_fighting() or ui.is_field_locked_on() or ui.joystick.is_down):
            raise PursuitStopped('no verified view of the upper guard after turning')
        view = image[120:540:8, 240:1060:8]
        previous, self.plateau_guard = self.plateau_guard, None
        if (now <= stamp or fix.camera is None or not -145. <= angle_diff(fix.camera, camera) <= -40.
                or not abs(angle_diff(bearing(fix.position, PLATEAU), fix.camera)) <= 40.
                or np.count_nonzero(cv2.absdiff(view, before).max(axis=2) > 20) < 80
                or progress(ui, 2) != (0, 0) or image is not ui.device.image):
            return False
        checked = time.monotonic()
        if checked - self.missing >= 2.5:
            raise PursuitStopped('upper guard review expired')
        if (not previous or not .1 <= now - previous[0] <= 1. or math.dist(fix.position, previous[1]) > .2
                or abs(angle_diff(previous[2], fix.camera)) > 6.
                or np.count_nonzero(cv2.absdiff(view, previous[3]).max(axis=2) > 20) < 8):
            self.plateau_guard = now, fix.position, fix.camera, view.copy()
            return False
        if checked - now >= .5:
            return False
        return True

    def hold(self, ui, bars):
        """Consume a fading combo. Never let a missing enemy bar authorise a skill or a search walk."""
        now = time.monotonic()
        fix = _check(ui, self.walk, self.pid)
        if self.pid == 20093 and fix.position[1] >= 1123.8:
            # At (884.78,1124.71) the next displacement carried the
            # player 1.6m north onto the 186.95m floor. Stop before a
            # lock-on or a follow-up when there is no such reserve.
            north = fix.position[0], fix.position[1] + 1.8
            if not _clear(ui, self.walk, fix.position, north, self.pid):
                ui.control_release()
                raise PursuitStopped('no room below the north rim')
        # 20:21:18: two thin bars, one clipping the top of the
        # screen, made the ordinary far-walk check fall through to
        # a skill. The second displacement crossed the 20 m drop.
        # Wait for the flier to descend or for an actual close bar.
        high_fliers = (self.pid == 11021 and any(b.y <= ENEMY_TOP_BAR_Y for b in bars)
                       and all(b.h <= FAR_BAR_HEIGHT and b.y < 300 for b in bars))
        if not bars or high_fliers or not ui.appear(MG_STRONGHOLD_TREASURE):
            ui.control_release()
            self.plateau_guard = None
            if self.missing is None:
                self.missing = now
            elif now - self.missing >= 2.5:
                raise PursuitStopped('no fresh upper guard or objective')
            if self.pid == 20093 and not self.turned:
                if not bars and ui.appear(MG_STRONGHOLD_TREASURE):
                    self._look_at_plateau(ui, fix, now)
                else:
                    self.plateau_view = None
            return True
        if self.pid == 20093 and self.turned and self.plateau_view is not None:
            ui.control_release()
            if not self._turned_view(ui, fix, now):
                return True
        reviewing = self.pid == 20093 and self.turned and self.plateau_view is not None
        if not reviewing:
            self.plateau_view = None
            self.missing = None
        room = min(math.dist(fix.position, p) for p in SITES[self.pid]) <= (10. if self.pid == 20091 else 6.)
        # Match the existing 0.6s field_far_walk heading. Authorise no
        # extra movement and reserve room for the release and coast.
        if all(ENEMY_TOP_BAR_Y < b.y < 300 and b.h <= FAR_BAR_HEIGHT for b in bars):
            if not room:
                raise PursuitStopped('insufficient room for the next displacement')
            if fix.camera is None or not math.isfinite(fix.camera):
                raise PursuitStopped('unknown pursuit heading')
            dx = max(-1., min(1., (bars[0].center[0] - 640) / 320.))
            yaw = math.radians(fix.camera + GotoController.CONE_OFFSET) + math.atan(dx)
            if self.pid == 11021:
                # The first move from (-491.4,129.37) towards the centre
                # was clear. The next 0.6s move, from (-486.62,130.09),
                # went past the lip before the minimap could observe it.
                # Stay still, and let the existing encounter re-read the
                # moving guard. Never turn a blocked step into another input.
                for offset in (0., -.12, .12):
                    end = (fix.position[0] + 6. * math.sin(yaw + offset),
                           fix.position[1] + 6. * math.cos(yaw + offset))
                    if not _clear(ui, self.walk, fix.position, end, self.pid):
                        ui.control_release()
                        if self.held is None:
                            logger.info('T29 pl=11021: hold on the upper ledge, no clear pursuit lane')
                            self.held = now
                        elif now - self.held >= 2.5:
                            raise PursuitStopped('no safe approach on the upper ledge')
                        return True
                self.held = None
            end = fix.position[0] + 5. * math.sin(yaw), fix.position[1] + 5. * math.cos(yaw)
            if not _clear(ui, self.walk, fix.position, end, self.pid):
                raise PursuitStopped('pursuit would leave the upper road')
        if time.monotonic() - now >= .5:
            ui.control_release()
            return True
        if reviewing:
            if time.monotonic() - self.missing >= 2.5:
                raise PursuitStopped('upper guard review expired')
            self.plateau_view = self.missing = None
        return False


class _NestGuard:
    """Keep PL11015's fading combo from sending another skill toward the north wall."""

    def hold(self, ui, bars):
        # 18:52:01: after the bird left the picture, COMBO remained
        # visible through a 29 m displacement and the entire cut-in.
        # Only the existing field controller can act on a visible guard.
        if not bars or not ui.is_in_main() or not ui.appear(MG_STRONGHOLD_TREASURE):
            ui.control_release()
            return True
        now = time.monotonic()
        if ui.appear(POPUP_CONFIRM) or ui.is_mounted() or ui.is_flying():
            raise PursuitStopped('unexpected nest HUD')
        image = ui.device.image
        if _protected(ui) or _close_plate(image):
            raise PursuitStopped('protected kibo or plate', 'avoid')
        fix = ui.minimap.update(image, rotation=False)
        if (not fix.local or fix.plane != 100000 or fix.position is None
                or not (fix.similarity >= .68 and fix.inlier >= .42)
                or not math.dist(fix.position, (-274.274, -117.709)) <= 12.
                or ui.nav_gate_at(fix.plane, fix.position)):
            raise PursuitStopped('outside the nest')
        if ui.device.image is not image or time.monotonic() - now >= .5:
            ui.control_release()
            return True
        return False


def plain_bout(ui, spec, timeout, provoke=False):
    """
    The plain field fight of a stronghold bout. A special kibo near ends it at once, not after FieldCombat's steps
    away (runner.field_special_kibo while _mg_provoked); a protected kibo or a close plate seen on any minimap
    update ends it too.

    Returns:
        str: field_fight's result, 'avoid' on a special kibo
    """
    from tasks.explore.minigames.camp_boundary import PursuitStopped

    previous = getattr(ui, '_mg_provoked', False)
    observer = getattr(ui.minimap, 'observer', None)

    def observe(image, fix):
        if observer is not None:
            observer(image, fix)
        # As the old shelf watches did: a protected kibo or a close plate ends the bout at once
        if _protected(ui) or _close_plate(image):
            raise PursuitStopped('protected kibo or plate', 'avoid')

    ui._mg_provoked = True
    ui.minimap.observer = observe
    try:
        return ui.field_fight(provoke=provoke, timeout=timeout, shiny_action='abort')
    except PursuitStopped as exc:
        ui.control_release()
        ui.device.screenshot_interval_set()
        logger.info(f'T29 pl={spec.id}: stopping the bout, {exc}')
        return exc.result
    finally:
        ui._mg_provoked = previous
        ui.minimap.observer = observer


def guard_bout(ui, spec, timeout, provoke=False):
    """
    Leave other sites unchanged. The normal field controller retains all of its own protections.

    Args:
        provoke (bool): Start the fight with the challenge's own hovering guards (stronghold_provoke.py), PL11024
            and the fenced sites only
    """
    if spec.id == 11024 and game_lang() == 'cn':
        from tasks.explore.minigames.stronghold_bank import island_bout

        return island_bout(ui, spec, timeout, provoke=provoke)
    if provoke and (spec.id not in SITES or game_lang() != 'cn'):
        return FAILED
    if spec.id == 11015 and game_lang() == 'cn':
        if spec != minigame_spec(11015) or getattr(ui, '_mg_camp_pursuit', None) is not None:
            return FAILED
        ui._mg_camp_pursuit = _NestGuard()
        try:
            if not ui.device.has_cached_screenshot() or not (ui.is_field_combat() or ui.is_combo()):
                timeout = min(timeout, FIELD_ENGAGE - 1.)
            return ui.field_fight(provoke=False, timeout=timeout, shiny_action='abort')
        except PursuitStopped as exc:
            ui.control_release()
            ui.device.screenshot_interval_set()
            logger.info(f'T29 pl=11015: stopping the encounter, {exc}')
            return exc.result
        finally:
            ui._mg_camp_pursuit = None
    if spec.id not in SITES or game_lang() != 'cn':
        return ui.field_fight(provoke=False, timeout=timeout, shiny_action='abort')
    # PL20094 12-19 08:17:12: stopped 7 s in, 'pursuit would leave the upper road'. PL20093 23:14:03: 'guard left
    # the upper shelf' at 0/2. The plain fight, provoked or not
    if spec.id in (20093, 11021):
        # PL11021 12-20 09:49:37: 'outside the upper shelf' 6 s into the visit. The plain fight
        # A stale combo must not start FieldCombat's idle search after 8 s
        if not provoke and not (ui.is_field_combat() or ui.is_combo()):
            timeout = min(timeout, FIELD_ENGAGE - 1.)
        return plain_bout(ui, spec, timeout, provoke=provoke)
    if spec.id in (20091, 20094) and not provoke:
        # 12-16 16:32:51 and 18:18:23: the Lv.60 pack was going down under the squad at full HP when the shelf
        # watch stopped the encounter ('insufficient room', 'guard left the upper shelf'). Those limits came from a
        # weaker squad's lost fights; the visit only runs once the squad matches the guards (stronghold._team_short).
        # The plain fight, with the stronghold loop's spawn distance, range and plate checks between bouts
        return plain_bout(ui, spec, timeout)
    walk = _walk(ui, spec)
    if walk is None or getattr(ui, '_mg_camp_pursuit', None) is not None:
        return FAILED
    observer = getattr(ui.minimap, 'observer', None)

    def observe(image, fix):
        if observer is not None:
            observer(image, fix)
        if not _local(ui, walk, fix, spec.id):
            raise PursuitStopped('guard left the upper shelf')

    ui.minimap.observer = observe
    ui._mg_camp_pursuit = _Edge(walk, spec.id)
    try:
        _check(ui, walk, spec.id)
        # A stale combo must not start FieldCombat's idle search after 8s.
        # On PL20091 and PL20093 a live encounter on the current cached
        # screenshot can keep its existing time allowance under the guard.
        if (spec.id == 20094 or not ui.device.has_cached_screenshot()
                or not (ui.is_field_combat() or ui.is_combo())) and not provoke:
            timeout = min(timeout, FIELD_ENGAGE - 1.)
        return ui.field_fight(provoke=provoke, timeout=timeout, shiny_action='abort')
    except PursuitStopped as exc:
        ui.control_release()
        ui.device.screenshot_interval_set()
        logger.info(f'T29 pl={spec.id}: stopping the encounter, {exc}')
        return exc.result
    finally:
        ui.minimap.observer = observer
        ui._mg_camp_pursuit = None
