"""Reacquire PL11024 and PL11025 from the upper bank, not the airborne guard coordinates."""
import math
import time
from dataclasses import replace

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import GET_REWARD, POPUP_CONFIRM
from assets.explore.asset import MG_STRONGHOLD_TREASURE, MG_SUBMAP_CHALLENGE_CHECK
from module.base.lang import game_lang
from tasks.combat.boss_catch import boss_active_layer_ratio, boss_hp_ratio
from tasks.combat.enemy import EnemyBar
from tasks.combat.field import ENEMY_TOP_BAR_Y, FAR_BAR_HEIGHT, FIELD_ENGAGE
from tasks.explore.minigames import stronghold
from tasks.explore.minigames.cage_route import _clear_pad, _samples
from tasks.explore.minigames.camps import _close_plate, _protected
from tasks.explore.minigames.data import minigame_spec
from tasks.map.control.joystick import walk_pulse
from tasks.map.control.waypoint import GotoController, MotionModel
from tasks.map.keywords import WorldInteraction_30, WorldInteraction_120, WorldInteraction_124
from tasks.map.resource.resource import angle_diff, bearing
from tasks.map.route.navmesh import WATER_TAG
from tasks.map.route.target import select_targets
from tasks.map.route.walk import load_walk
from tasks.map.world.world import FAILED, SKIP

ISLAND = (391., -131.)
LOOKOUT = {11024: (390.5, -128.25), 11025: (-72.5, 557.5)}
EAST_BANK = (-71.40, 557.63)
TRUNK = (-89.44, 558.38)
SOUTH = (-89., 557.1)


def _layout(spec):
    if (game_lang() != 'cn' or not spec or spec.id not in LOOKOUT or spec.plane != 100000 or spec.type != 29
            or spec.is_three_star or spec != minigame_spec(spec.id)):
        return False
    guards = spec.objects_by_tag('monster')
    return (len(spec.objects_by_spawner(6040909)) == 1 and [o.expand_id for o in guards] == [5360, 5361]
            and all(o.spawner == 99010 for o in guards))


def _surface(mesh, pid, p):
    if mesh is None or mesh.tags is None or mesh.vertex_y is None:
        return None
    # 11025 has a 101 m cavern and a 246 m shelf below the 267 m bank.
    # The upper bank is reached by the existing checked walk from the marker.
    expected = 267. if pid == 11025 else 160.
    layers = [(mesh.height(t, p), mesh.tags[t]) for t in mesh.candidates(p) if mesh.contains(t, p)]
    if pid == 11025:
        layers = [(h, tag) for h, tag in layers if h > 250.]
    if not layers or any(tag == WATER_TAG or abs(h - expected) > .85 for h, tag in layers):
        return None
    return layers[0][0]


def _bank_path(walk, pid, start):
    end = LOOKOUT[pid]
    if math.dist(start, end) > (5.5 if pid == 11024 else 3.):
        return False
    line = walk.line(start, end)
    if line.water or line.steep or line.is_blocked:
        return False
    heights = []
    for p in (start, *_samples(start, end, .3)):
        # Do not move into fixed group 5140 to the west of PL11024.
        if pid == 11024 and math.dist(p, (385., -128.8)) < 5.:
            return False
        y = _surface(walk.mesh, pid, p)
        if y is None or (heights and abs(y - heights[-1]) > .35):
            return False
        heights.append(y)
    path = walk.mesh.route(start, end, heights=(heights[0], heights[-1]), radius=.55)
    return path.status == 'mesh' and path.points == [end]


def _south_path(ui, spec, walk, start, end):
    line = walk.line(start, end)
    if (line.water or line.steep or line.is_blocked or not ui.nav_flight_clear_of_gates(spec.plane, start, end)
            or math.dist(start, TRUNK) > .25 or math.dist(end, SOUTH) > .55):
        return False
    for pos in (start, *_samples(start, end, .15)):
        y = _surface(walk.mesh, spec.id, pos)
        if y is None or not 266.8 <= y <= 267.4 or ui.nav_gate_at(spec.plane, pos):
            return False
    route = walk.mesh.route(start, end, heights=(267., 267.), radius=.1)
    return route.status == 'mesh' and route.points == [end] and not hasattr(route.points[0], 'kind')


def _trunk_fix(ui, spec, walk, centre, radius, deadline):
    previous = None
    for _ in ui.loop(skip_first=False, timeout=5.):
        image = ui.device.image
        if (time.monotonic() >= deadline or getattr(image, 'shape', None) != (720, 1280, 3)
                or not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.appear(GET_REWARD)
                or ui.is_mounted() or ui.is_flying() or ui.is_auto_fighting() or ui.joystick.is_down
                or stronghold._combat(ui) or ui.is_field_locked_on() or not ui.is_hp_bar() or ui.hp_ratio() != 1.
                or boss_hp_ratio(image) is not None or boss_active_layer_ratio(image) is not None
                or ui._mg_is_challenge_hud() or ui.appear(MG_STRONGHOLD_TREASURE)):
            return None
        fix = ui.minimap.update(image, rotation=False)
        p = fix.position
        if (not fix.local or fix.plane != spec.plane or p is None or not all(map(math.isfinite, p))
                or fix.camera is None or not 241. <= fix.camera <= 262. or math.dist(p, centre) > radius
                or not (fix.similarity >= .9 and fix.inlier >= .6) or ui.nav_gate_at(spec.plane, p)
                or _protected(ui) or _close_plate(image)
                or ui.interact_rows([WorldInteraction_30, WorldInteraction_120, WorldInteraction_124])):
            return None
        y, tracked = _surface(walk.mesh, spec.id, p), ui.nav_height_here(p)
        if (y is None or tracked is None or not min(abs(tracked-spec.pos[2]), abs(tracked-y)) <= 1.25
                or image is not ui.device.image):
            return None
        view = image[60:600:8, 150:1100:8]
        if (previous and math.dist(previous[0], p) <= .2 and abs(angle_diff(previous[1], fix.camera)) < 5.
                and np.count_nonzero(cv2.absdiff(view, previous[2]).max(axis=2) > 20) >= 8):
            return fix
        previous = p, fix.camera, view.copy()
    return None


def clear_trunk(ui, spec, walk, here):
    """03:04:07–13. An eastward walk, retouch and jump never cleared the fallen trunk."""
    if not _layout(spec) or spec.id != 11025 or math.dist(here, TRUNK) > .25:
        return None
    deadline = time.monotonic() + 12.
    start = _trunk_fix(ui, spec, walk, TRUNK, .25, deadline)
    if (not start or math.dist(start.position, here) > .2
            or not _south_path(ui, spec, walk, start.position, SOUTH)):
        return None
    # Keep both ends of this single sidestep on the original 267m bank,
    # before re-running the entire walk validation to the east.
    hazards = select_targets(spec.plane, categories=['enemy_fixed', 'enemy_random', 'boss', 'kibo'])
    if (not hazards or any(math.dist(o.position, SOUTH) < 20. for o in hazards)
            or stronghold._other_interactions(spec, (*SOUTH, 267.)) or time.monotonic() >= deadline):
        return None
    origin = start.position
    logger.info(f'T29 pl=11025: check south of the trunk from {origin}')
    walk_pulse(ui.device, bearing(origin, SOUTH) - start.camera - GotoController.CONE_OFFSET, 880)
    ui._mg_settle(.5)
    end = _trunk_fix(ui, spec, walk, SOUTH, .55, deadline)
    if (not end or time.monotonic() >= deadline or not _south_path(ui, spec, walk, origin, end.position)
            or math.dist(end.position, spec.pos[:2]) > 2.5):
        return None
    return end.position


def island_target(target):
    """The original 173.55m marker has no floor, with a 137.85m bank below and the nest 28m away."""
    spec = minigame_spec(target.ref)
    if (target.ref != 11024 or not _layout(spec) or target != spec.to_route_target()
            or spec.forbid_fly or spec.forbid_mount):
        return target
    walk = load_walk(spec.plane)
    y = _surface(walk.mesh, spec.id, ISLAND)
    if y is None or not _clear_pad(walk, ISLAND, y) or not _bank_path(walk, spec.id, ISLAND):
        return target
    hazards = select_targets(spec.plane, categories=['enemy_fixed', 'enemy_random', 'boss', 'kibo'])
    if any(math.dist(h.position, ISLAND) < 6. for h in hazards):
        return target
    for point in (ISLAND, LOOKOUT[spec.id]):
        if stronghold._other_interactions(spec, (*point, _surface(walk.mesh, spec.id, point))):
            return target
    return replace(target, position=ISLAND, height=y)


def island_bout(ui, spec, timeout, provoke=False):
    """
    PL11024's bout. 12-19 06:45:08: the provoked bout was stopped 0.7 s in by the old island watch (within 2.6 m of
    two points); those limits came from a weaker squad's fights. The plain field fight, with the stronghold loop's
    spawn distance, range and plate checks between bouts.

    Args:
        provoke (bool): Lock on to and attack the hovering guards to start the bout (stronghold_provoke.py)
    """
    from tasks.explore.minigames.stronghold_edge import plain_bout

    if spec.id != 11024 or not timeout > 0.:
        return FAILED
    # A stale combo must not start FieldCombat's idle search after 8 s
    if not provoke and not (ui.is_field_combat() or ui.is_combo()):
        timeout = min(timeout, FIELD_ENGAGE - 1.)
    return plain_bout(ui, spec, timeout, provoke=provoke)


def _blurred_treasure(ui, image):
    """PL11025 at 01:02:11. The slash in 0/1 read as 6. This is only a reason to discard the pair."""
    return (ui.appear(MG_SUBMAP_CHALLENGE_CHECK, similarity=.75)
            and ui.appear(MG_STRONGHOLD_TREASURE) and not stronghold._checked(image, 263)
            and not stronghold._checked(image, 291)
            and stronghold._counter(stronghold.OCR_STRONGHOLD_GROUPS.ocr_single_line(image), 2) == 0
            and stronghold.OCR_STRONGHOLD_TREASURE.ocr_single_line(image).replace(' ', '') == '061'
            and image is ui.device.image)


def _flyby(ui, spec, fix, bars):
    """Capture only the thin locked bar on the PL11024 island. Never pursue it."""
    if (spec.id != 11024 or len(bars) != 1 or not isinstance(bars[0], EnemyBar)
            or not ui.is_field_locked_on() or not ui.is_hp_bar() or ui.hp_ratio() != 1.
            or math.dist(fix.position, ISLAND) > 1.5 or ui.appear(GET_REWARD)):
        return None
    bar = bars[0]
    if not (180 <= bar.center[0] <= 1100 and bar.h <= FAR_BAR_HEIGHT and 40. <= bar.y <= 160.
            and 60 <= bar.w <= 150):
        return None
    return bar, fix.position, fix.camera, ui.device.image[60:600:8, 150:1100:8].copy(), time.monotonic()


def _descending(before, after):
    """02:22:10–12. A single 93x2 bar at y=75 moved to 101x2 at y=112."""
    if not before or not after:
        return False
    a, p, yaw, view, t = before
    b, q, angle, sample, now = after
    return (a.y <= ENEMY_TOP_BAR_Y < b.y and 10 <= b.y - a.y <= 70 and a.h == b.h
            and abs(b.center[0] - a.center[0]) <= 160 and .9 <= b.w/a.w <= 1.2
            and .1 <= now-t <= 2. and math.dist(p, q) <= .2 and abs(angle_diff(yaw, angle)) <= 5.
            and np.count_nonzero(cv2.absdiff(view, sample).max(axis=2) > 20) >= 8)


def _thin_bar(ui, fix, bars):
    """Track only a stationary three-frame descent. An enhanced frame alone grants no action."""
    if (math.dist(fix.position, (390.89, -131.10)) > .3 or not 34. <= fix.camera <= 48.
            or ui.is_field_locked_on() or not ui.is_hp_bar() or ui.hp_ratio() != 1. or ui.appear(GET_REWARD)):
        return None
    image = ui.device.image
    enhanced = stronghold.enemy_bars(cv2.addWeighted(image, 1.5, image, 0., -85.))
    if len(enhanced) != 1 or not isinstance(enhanced[0], EnemyBar):
        return None
    bar = enhanced[0]
    if not (735 <= bar.x <= 920 and 35 <= bar.y <= 115 and 18 <= bar.w <= 65 and 2 <= bar.h <= 4):
        return None
    if bars and (len(bars) != 1 or not isinstance(bars[0], EnemyBar) or bars[0].h > FAR_BAR_HEIGHT
                 or math.dist(bars[0].center, bar.center) > 6.):
        return None
    return bar.y, bool(bars), fix.position, time.monotonic(), image[60:600:8, 150:1100:8].copy()


def _downward(track, sample):
    if not sample:
        track.clear()
        return False
    if track:
        y, _, p, t, view = track[-1]
        if (not .1 <= sample[3] - t <= 1.5 or math.dist(sample[2], p) > .2
                or not 8 <= sample[0] - y <= 40 or np.count_nonzero(cv2.absdiff(view, sample[4]).max(axis=2) > 20) < 8):
            track.clear()
    track.append(sample)
    return (len(track) == 3 and track[0][1] and track[2][1] and track[1][0] <= ENEMY_TOP_BAR_Y < track[2][0])


def _view(ui, spec, walk, expected, *, contact=None, stationary=None, deadline=math.inf):
    """No movement unless two fresh fixes agree on the bank, protection and objective."""
    previous = None
    guarded = spec.id == 11025 and expected == (0, 0)
    hold = None
    flyby = None
    descending = []
    for _ in ui.loop(skip_first=False, timeout=Timer(6., count=3)):
        image = ui.device.image
        if (time.monotonic() >= deadline or getattr(image, 'shape', None) != (720, 1280, 3)
                or not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_mounted() or ui.is_flying()
                or boss_hp_ratio(image) is not None or boss_active_layer_ratio(image) is not None):
            return FAILED
        fix = ui.minimap.update(image, rotation=False)
        here = fix.position
        if (not fix.local or fix.plane != spec.plane or here is None or fix.camera is None or fix.similarity < .68
                or fix.inlier < .42 or ui.nav_gate_at(spec.plane, here)
                or not ui.nav_flight_clear_of_gates(spec.plane, here, LOOKOUT[spec.id])):
            return FAILED
        if _protected(ui) or _close_plate(image):
            return SKIP
        y = _surface(walk.mesh, spec.id, here)
        tracked = ui.nav_height_here(here)
        if (y is None or tracked is None or abs(tracked - y) > 1.25 or not _bank_path(walk, spec.id, here)
                or ui.interact_rows([WorldInteraction_30, WorldInteraction_120, WorldInteraction_124])):
            return FAILED
        engaged = ui.is_field_combat() or ui.is_combo()
        bars = stronghold.enemy_bars(image)
        if ui.is_auto_fighting() or (contact is not None and math.dist(here, contact) > .6):
            return FAILED
        if hold and (math.dist(here, hold[0]) > .6 or abs(angle_diff(fix.camera, hold[1])) >= 8.
                     or engaged or (guarded and bars) or not ui.is_hp_bar() or ui.hp_ratio() != 1.):
            return FAILED
        state = stronghold.progress(ui, 2)
        if expected is not None and state != expected:
            if (guarded and state is None and hold is None and contact is None and previous
                    and previous[0] == (expected, False, False) and not engaged and not bars
                    and ui.is_hp_bar() and ui.hp_ratio() == 1.
                    and math.dist(here, (-73.52, 558.23)) <= .6 and math.dist(here, previous[1]) <= .6
                    and abs(angle_diff(fix.camera, previous[2])) < 8. and _blurred_treasure(ui, image)):
                hold = here, fix.camera
                previous = None
                continue
            return FAILED
        if expected is None and (state not in (None, (0, 0)) or (state is None and ui._mg_is_challenge_hud())):
            return FAILED
        # 15:30:50 PL11024: the bird passed across the top of the
        # camera at y=26 during the second read. Stay on the island
        # until both the bar and any displacement have been rechecked.
        overhead = False
        if (spec.id == 11024 and expected == (0, 0) and contact is None and not engaged
                and stationary is None and hold is None):
            last, flyby = flyby, _flyby(ui, spec, fix, bars)
            # 03:02:14–16: y=46, 75, 90. The normal detector lost
            # only the middle bar against the translucent menu icons.
            if _descending(last, flyby) or _downward(descending, _thin_bar(ui, fix, bars)):
                if time.monotonic() >= deadline or image is not ui.device.image:
                    return FAILED
                logger.info('T29 pl=11024: descending bar, stay on the island and recheck')
                return 'watch'
        if (spec.id == 11024 and expected == (0, 0) and contact is None and not engaged
                and len(bars) == 1 and isinstance(bars[0], EnemyBar)
                and bars[0].y <= ENEMY_TOP_BAR_Y and math.dist(here, ISLAND) <= 1.5):
            if bars[0].h <= FAR_BAR_HEIGHT:
                previous = None
                continue
            # 01:00:17: a locked 91x4 bar at y=70 persisted above the
            # island. Return to the ordinary objective loop without taking
            # a step or starting an encounter, even if it then disappears.
            if (stationary is None and bars[0].h == FAR_BAR_HEIGHT + 1 and 180 <= bars[0].center[0] <= 1100
                    and ui.is_field_locked_on() and ui.is_hp_bar() and ui.hp_ratio() == 1.):
                overhead = True
                if hold is None:
                    hold = here, fix.camera
        if not guarded and not overhead and (engaged or bars):
            return FAILED
        # 05:02:12: one 83x2 bar at (423,146) appeared during the
        # second stationary read. Do not follow it or count it as combat.
        # Once the threat passes we still need two new quiet observations.
        close = bool(engaged and bars and all(
            b.y > ENEMY_TOP_BAR_Y and (b.h > FAR_BAR_HEIGHT or b.y >= 300) for b in bars))
        if not close and not overhead and (contact is not None or engaged or bars):
            previous = None
            continue
        sample = image[60:600:8, 150:1100:8]
        if stationary is not None:
            anchor, camera, prior = stationary
            if (math.dist(here, anchor) > .6 or abs(angle_diff(camera, fix.camera)) >= 8.
                    or math.dist(here, ISLAND) > 1.5):
                return FAILED
            if np.count_nonzero(cv2.absdiff(sample, prior).max(axis=2) > 20) < 8:
                previous = None
                continue
        if (previous and previous[0] == (state, close, overhead) and math.dist(previous[1], here) <= .35
                and abs(angle_diff(previous[2], fix.camera)) < 8.
                and np.count_nonzero(cv2.absdiff(sample, previous[3]).max(axis=2) > 20) >= 8):
            if time.monotonic() >= deadline:
                return FAILED
            if hold and (not guarded or ui.is_field_locked_on()):
                return 'watch'
            if close:
                return 'engaged' if contact is not None else 'watch'
            return fix, state
        previous = (state, close, overhead), here, fix.camera, sample.copy()
    return FAILED


def _island_displacement(ui, spec, walk, start, end):
    """Only consider a second stationary pair on the same small patch of the landing bank."""
    if (spec.id != 11024 or math.dist(start, end) > 1.2 or max(math.dist(p, ISLAND) for p in (start, end)) > 1.5
            or not _bank_path(walk, spec.id, start) or not ui.nav_flight_clear_of_gates(spec.plane, start, end)):
        return False
    line = walk.line(start, end)
    if line.water or line.steep or line.is_blocked:
        return False
    heights = []
    for pos in (start, *_samples(start, end, .2)):
        floor = _surface(walk.mesh, spec.id, pos)
        if floor is None or ui.nav_gate_at(spec.plane, pos) or math.dist(pos, (385., -128.8)) < 5.:
            return False
        heights.append(floor)
    if max(heights) - min(heights) > .35:
        return False
    path = walk.mesh.route(start, end, heights=(heights[0], heights[-1]), radius=.55)
    return path.status == 'mesh' and path.points == [end] and not hasattr(path.points[0], 'kind')


def upper_contact(ui, spec, here, state, deadline):
    """Grant no input here. Recheck the upper bank before the normal protected encounter."""
    if (spec.id != 11025 or not _layout(spec) or state != (0, 0) or not ui._has_nav_context()
            or here is None or math.dist(here, LOOKOUT[11025]) > 3.):
        return FAILED
    walk = ui.nav_walk(spec.plane)
    if walk is None or not _bank_path(walk, spec.id, here):
        return FAILED
    return _view(ui, spec, walk, state, contact=here, deadline=deadline)


def _east_look(ui, spec, walk, here, deadline):
    """Reacquire the upper group after the approach has already coasted past the lookout."""
    # 02:23:55: the walk stopped at (-72.81,558.89). Two frames
    # later the character was 1.1m east of the lookout, still on
    # the 266.65m bank with the guard 160 degrees behind the camera.
    if (spec.id != 11025 or math.dist(here, EAST_BANK) > .3 or not _bank_path(walk, spec.id, here)
            or not ui.is_field_locked_on() or not ui.is_hp_bar() or ui.hp_ratio() != 1.):
        return FAILED
    guard = spec.object_world_pos(spec.objects_by_tag('monster')[1])
    previous = None
    start = None
    turned = None
    for _ in ui.loop(skip_first=False, timeout=9.):
        now = time.monotonic()
        image = ui.device.image
        if (now >= deadline or getattr(image, 'shape', None) != (720, 1280, 3)
                or not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.appear(GET_REWARD)
                or ui.is_mounted() or ui.is_flying() or ui.is_auto_fighting() or ui.joystick.is_down
                or not ui.is_hp_bar() or ui.hp_ratio() != 1. or boss_hp_ratio(image) is not None
                or boss_active_layer_ratio(image) is not None):
            return FAILED
        fix = ui.minimap.update(image, rotation=False)
        p = fix.position
        if (not fix.local or fix.plane != spec.plane or p is None or fix.camera is None
                or not all(map(math.isfinite, (*p, fix.camera))) or not (fix.similarity >= .9 and fix.inlier >= .6)
                or math.dist(p, here) > .35 or math.dist(p, EAST_BANK) > .35 or not _bank_path(walk, spec.id, p)
                or ui.nav_gate_at(spec.plane, p) or not ui.nav_flight_clear_of_gates(spec.plane, p, LOOKOUT[spec.id])
                or not ui.nav_flight_clear_of_gates(spec.plane, p, guard[:2])):
            return FAILED
        if _protected(ui) or _close_plate(image):
            return SKIP
        floor = _surface(walk.mesh, spec.id, p)
        tracked = ui.nav_height_here(p)
        if (floor is None or tracked is None or not abs(floor-tracked) <= 1.25
                or ui.interact_rows([WorldInteraction_30, WorldInteraction_120, WorldInteraction_124])
                or stronghold.progress(ui, 2) != (0, 0) or image is not ui.device.image):
            return FAILED
        sample = image[60:600:8, 150:1100:8]
        error = angle_diff(bearing(p, guard), fix.camera + GotoController.CONE_OFFSET)
        if turned is None:
            if (not ui.is_field_locked_on() or not 148. <= error <= 169. or ui.is_field_combat() or ui.is_combo()
                    or stronghold.enemy_bars(image)):
                return FAILED
        elif (abs(error) > 42. or abs(angle_diff(fix.camera, start)) < 100.
              or np.count_nonzero(cv2.absdiff(sample, turned).max(axis=2) > 20) < 80):
            previous = None
            continue
        if (previous and .1 <= now-previous[0] <= 2. and math.dist(previous[1], p) <= .2
                and abs(angle_diff(previous[2], fix.camera)) <= 6.
                and np.count_nonzero(cv2.absdiff(sample, previous[3]).max(axis=2) > 20) >= 8):
            checked = time.monotonic()
            if checked >= deadline or checked-now > 1.:
                return FAILED
            if turned is not None:
                return 'watch'
            logger.info('T29 pl=11025: check the upper group from the eastern bank without stepping')
            turned, start, previous = sample.copy(), fix.camera, None
            # The guard is 148 to 169 degrees off
            ui.joystick.camera_turn(126.)
            continue
        previous = now, p, fix.camera, sample.copy()
    return FAILED


def _approach(ui, spec, here, expected, deadline):
    if not _layout(spec) or not ui._has_nav_context():
        return FAILED
    walk = ui.nav_walk(spec.plane)
    view = LOOKOUT[spec.id]
    if (walk is None or _surface(walk.mesh, spec.id, here) is None
            or not ui.nav_flight_clear_of_gates(spec.plane, here, view)):
        return FAILED
    if spec.id == 11024:
        if math.dist(here, ISLAND) > 2.6 and math.dist(here, view) > 1.:
            return FAILED
    elif math.dist(here, (-73.43, 559.01)) > 1.2:
        if expected == (0, 0):
            return _east_look(ui, spec, walk, here, deadline)
        return FAILED
    arrived = _view(ui, spec, walk, expected, deadline=deadline)
    if isinstance(arrived, str):
        return arrived
    fix, state = arrived
    if (spec.id == 11024 and expected == (0, 0) and math.dist(here, fix.position) > .6
            and _island_displacement(ui, spec, walk, here, fix.position)):
        # 05:28:05–07: an impact displaced the player .91m before the
        # first pair settled. Stay still and require two more quiet frames.
        here = fix.position
        stationary = here, fix.camera, ui.device.image[60:600:8, 150:1100:8].copy()
        logger.info(f'T29 pl=11024: verify the island again without moving from {here}')
        arrived = _view(ui, spec, walk, expected, stationary=stationary, deadline=deadline)
        if isinstance(arrived, str):
            return arrived
        fix, state = arrived
    if math.dist(here, fix.position) > .6:
        return FAILED
    for _ in range(5):
        if expected is None and state is not None:
            return 'watch'
        start = fix.position
        gap = math.dist(start, view)
        if gap <= .85:
            break
        if deadline - time.monotonic() < 3.:
            return FAILED
        # 11025: the old run toward (-69.74,554.12) replanned through
        # (-66.73,556.93) where only the lower cave is walkable.
        duration = min(850, max(160, round((gap - .45) * 1000 / MotionModel.WALK_SPEED)))
        logger.info(f'T29 pl={spec.id}: observe from the upper bank, step from {start} towards {view}')
        walk_pulse(ui.device, bearing(start, view) - fix.camera - GotoController.CONE_OFFSET, duration)
        ui._mg_settle(.5)
        arrived = _view(ui, spec, walk, expected, deadline=deadline)
        if isinstance(arrived, str):
            return arrived
        fix, state = arrived
        if math.dist(start, fix.position) > 1.8 or math.dist(fix.position, view) >= gap - .1:
            return FAILED
    if math.dist(fix.position, view) > .85 or time.monotonic() >= deadline:
        return FAILED
    guard = spec.object_world_pos(spec.objects_by_tag('monster')[1])
    direction = bearing(fix.position, guard)
    if abs(angle_diff(direction, fix.camera)) > 20. and not ui.camera_set(direction, threshold=15, trials=2):
        return FAILED
    return 'watch'


def island_entry(ui, spec, here):
    """Only request another normal objective read, never an interaction on this island."""
    return spec.id == 11024 and _approach(ui, spec, here, None, time.monotonic() + 30.) == 'watch'


def observe_upper_guard(ui, spec, here, guard, state, deadline):
    """The second group is above this bank. The first is on a different level across the gap."""
    if (not _layout(spec) or state != (0, 0) or guard != spec.object_world_pos(spec.objects_by_tag('monster')[1])):
        return FAILED
    return _approach(ui, spec, here, state, deadline)
