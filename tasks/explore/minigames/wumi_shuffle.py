"""Follow the five crates of 深藏器中·乌咪 through the forced camera sequence."""

from __future__ import annotations

import math

import cv2
import numpy as np

from alasio.base.timer import Timer
from alasio.logger import logger

from module.ocr.ocr import Ocr

OCR_WUMI_COUNT = Ocr((18, 248, 230, 276), name='OCR_WUMI_COUNT')
SLOT_X = (287, 462, 647, 824, 1004)
# PL20241: measured position on the upper bank before crossing to the wooden deck.
RIDGE_STAND = (874.14, 1077.43, 231.33)


def ordered_crates(spec):
    """The data lists slots 4, 5, 3, 2, 1. The Wumi starts left of the line on all five maps."""
    crates = [spec.object_world_pos(o) for o in spec.objects_by_spawner(30050)]
    start = spec.objects_by_spawner(60)
    if len(crates) != 5 or not start:
        return []
    origin = spec.object_world_pos(start[0])
    return sorted(crates, key=lambda p: math.dist(origin[:2], p[:2]))


def sign_approach(spec):
    """Step beside the challenge sign on the side opposite the row of crates."""
    signs = spec.objects_by_spawner(6041162)
    starts = spec.objects_by_spawner(60)
    crates = ordered_crates(spec)
    if len(signs) != 1 or len(starts) != 1 or not crates:
        return None
    x, z, y = spec.object_world_pos(signs[0])
    wumi = spec.object_world_pos(starts[0])
    dx, dz = wumi[0] - x, wumi[1] - z
    gap = math.hypot(dx, dz)
    if not 1.8 <= gap <= 2.4 or abs(y - wumi[2]) > .6:
        return None
    # PL20242: the full prompt was present at (237.37,1111.43) and absent
    # on the Wumi side at (238.95,1112.29). The floating name is not a button.
    sides = [(x - dz * scale / gap, z + dx * scale / gap, y) for scale in (.95, -.95)]
    return max(sides, key=lambda p: min(math.dist(p[:2], c[:2]) for c in crates))


def crate_route_target(target):
    """Keep the landing circle on the deck if the sign is right on its edge."""
    from dataclasses import replace

    from tasks.explore.minigames.data import minigame_spec
    from tasks.map.route.navmesh import WATER_TAG
    from tasks.map.route.walk import load_walk

    spec = minigame_spec(target.ref)
    if (spec is None or spec.type != 31 or spec.forbid_fly or spec.plane != target.plane
            or spec.pos[:2] != target.position or len(spec.objects_by_spawner(6041162)) != 1):
        return target
    crates = ordered_crates(spec)
    mesh = getattr(load_walk(spec.plane), 'mesh', None)
    if not crates or mesh is None or mesh.vertex_y is None or mesh.tags is None:
        return target
    x, z, y = spec.pos

    def deck(p):
        tiles = [t for t in mesh.candidates(p, radius=.4) if mesh.contains(t, p)]
        return bool(tiles) and all(mesh.tags[t] != WATER_TAG and abs(mesh.height(t, p) - y) < 1.6 for t in tiles)

    circle = [(math.cos(i * math.pi / 6), math.sin(i * math.pi / 6)) for i in range(12)]
    if not deck((x, z)) or all(deck((x + .6 * dx, z + .6 * dz)) for dx, dz in circle):
        return target
    # PL20241: a 7.7m overshoot fell off the 228.6m platform. PL20240
    # stopped on the wrong roof. Require a clear, walkable line to the sign.
    best = None
    for radius in (2., 2.5, 3., 3.5, 4., 4.5, 5., 5.5):
        for dx, dz in circle:
            p = x + dx * radius, z + dz * radius
            if any(math.dist(p, crate[:2]) < 1.5 for crate in crates):
                continue
            if not all(deck((x + dx * i * .5, z + dz * i * .5)) for i in range(1, int(2 * radius) + 1)):
                continue
            clearance = 0.
            for gap in (.6, 1.2, 1.8, 2.4, 3., 3.6):
                if not all(deck((p[0] + gap * u, p[1] + gap * v)) for u, v in circle):
                    break
                clearance = gap
            if clearance < 2.4:
                continue
            path = mesh.route(p, target.position, heights=(y, y), radius=.6)
            if path.status != 'mesh' or not path.points or any(hasattr(q, 'kind') for q in path.points):
                continue
            if sum(math.dist(a, b) for a, b in zip([p, *path.points], path.points)) > radius + 1.:
                continue
            if best is None or clearance > best[0]:
                best = clearance, p
    return replace(target, position=best[1]) if best else target


def _ridge_path(ui, walk, target, here, height):
    """Keep the one directed drop onto the north end of the wooden deck."""
    from tasks.explore.minigames.cage_route import _floor

    route = walk.mesh_route(here, target.position, heights=(height, target.height), radius=.6)
    if (not route or route.status != 'mesh' or not route.points or walk.length(here, route.points) > 40.
            or math.dist(route.points[-1], target.position) > .6):
        return None
    links = [i for i, p in enumerate(route.points) if hasattr(p, 'kind')]
    if len(links) != 1 or links[0] + 1 >= len(route.points):
        return None
    takeoff, landing = route.points[links[0]:links[0] + 2]
    # S crossed from (873.58,1077.32) at 231.25 m to (871.22,1075.84)
    # at 228.41 m. A route from the cliff base or across another gap is unsafe.
    if (takeoff.kind != 'drop' or not -3.2 <= takeoff.height <= -2.5
            or math.dist(takeoff, (873.58, 1077.32)) > .5 or math.dist(landing, (871.22, 1075.84)) > .5):
        return None
    prev = here
    for i, point in enumerate(route.points):
        floor = _floor(walk.mesh, point)
        if (floor is None or not ui.nav_flight_clear_of_gates(target.plane, prev, point)
                or (i <= links[0] and not .25 <= floor - target.height <= 3.5)
                or (i > links[0] and abs(floor - target.height) > .8)):
            return None
        prev = point
    return route.points[:-1]


def ridge_landing(ui, stop):
    """PL20241 has no lower floor in the mesh at the sign, even when standing below the boards."""
    from tasks.explore.minigames.cage_route import _clear_flight, _clear_pad, _floor, _stable_position
    from tasks.explore.minigames.data import minigame_spec

    target = stop.target
    plane = target.plane
    if (target.ref != 20241 or plane != 101000 or ui.nav_fly_has_stamina is not False
            or getattr(ui, '_last_fly_lip_target', None) or not ui.collectible_flight_enabled(plane)
            or not ui.nav_fly_allowed(plane) or target != crate_route_target(minigame_spec(20241).to_route_target())):
        return None
    walk = ui.nav_walk(plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.vertex_y is None or mesh.tags is None:
        return None
    here = _stable_position(ui, plane)
    if here is None or math.dist(here, target.position) < 50. or ui.nav_gate_at(plane, here):
        return None
    floor = _floor(mesh, here)
    tracked = ui.nav_height_here(here)
    if floor is None or (tracked is not None and abs(tracked - floor) > 2.):
        return None
    # The upper bank has room for eastward drift. In the direct approach a
    # 9.9 m overshoot landed below the deck even with late dashes disabled.
    pad = (886., 1082.5)
    height = _floor(mesh, pad)
    if (height is None or abs(height - target.height) > 2. or not _clear_pad(walk, pad, height)
            or not _clear_flight(ui, plane, mesh, here, pad, height)
            or not ui._should_fly_shortcut(here, pad, [pad], walk=walk, height=height)
            or not _ridge_path(ui, walk, target, pad, height)):
        return None
    return pad, height


def ridge_walk_in(ui, target, pad, height, *, timed_out=False):
    """Replan from a stationary fix on the bank, preserving the LinkPoint for the foot controller."""
    from module.base.lang import game_lang
    from tasks.explore.minigames.cage_route import _clear_pad, _floor, _samples, _stable_position

    if timed_out:
        # A timeout can be an interrupted flight at the original teleport.
        # Only consider a player already on foot on this particular bank.
        if (target.ref != 20241 or target.plane != 101000 or pad != (886., 1082.5) or game_lang() != 'cn'
                or not ui.is_in_main() or ui.is_mounted() or ui.is_flying()):
            return None
    else:
        ui._mg_dismount()
    here = _stable_position(ui, target.plane)
    if (here is None or math.dist(here, pad) > (4.6 if timed_out else 3.5)
            or ui.is_mounted() or ui.nav_gate_at(target.plane, here)):
        return None
    walk = ui.nav_walk(target.plane)
    if not walk or walk.mesh is None:
        return None
    if timed_out and (walk.mesh.vertex_y is None or walk.mesh.tags is None):
        return None
    floor = _floor(walk.mesh, here)
    if floor is None or abs(floor - height) > (.8 if timed_out else 1.25):
        return None
    if timed_out:
        # Y stopped at (882.44,1082.37), just 0.87m north of the X
        # walk-in. The initial (905.5,1085.7) landing was 4.8m lower.
        stand = RIDGE_STAND[:2]
        if (here[0] >= pad[0] or abs(here[1] - pad[1]) > 1.5 or math.dist(here, stand) > 11.
                or not ui.nav_flight_clear_of_gates(target.plane, here, stand)
                or not _clear_pad(walk, here, floor)):
            return None
        line = walk.line(here, stand)
        if line.is_blocked or line.water or line.steep:
            return None
        last = floor
        for sample in _samples(here, stand, .25):
            y = _floor(walk.mesh, sample)
            if y is None or abs(y - last) > .4 or abs(y - RIDGE_STAND[2]) > 1.6:
                return None
            last = y
        direct = walk.mesh_route(here, stand, heights=(floor, RIDGE_STAND[2]), radius=.4)
        if (not direct or direct.status != 'mesh' or len(direct.points) != 1
                or hasattr(direct.points[0], 'kind') or math.dist(direct.points[0], stand) > .1):
            return None
    via = _ridge_path(ui, walk, target, here, floor)
    if timed_out:
        if not via or getattr(via[0], 'kind', '') != 'drop':
            return None
        logger.info(f'T31 pl=20241: verified a direct walk from the west bank at {here} after timeout')
    if via:
        ui.nav_height_set(floor, here)
    return via


def ridge_approach(ui, target, via):
    """Walk the high bank only. A fall during the approach must not turn into a jump back up."""
    from assets.base.popup.asset import POPUP_CONFIRM
    from module.base.lang import game_lang
    from tasks.combat.enemy import enemy_bars
    from tasks.explore.minigames.cage_route import _floor
    from tasks.explore.minigames.camps import _close_plate, _protected
    from tasks.map.control.waypoint import Waypoint

    if (target.ref != 20241 or target.plane != 101000 or game_lang() != 'cn' or ui.map_mount
            or any(hasattr(point, 'kind') for point in via)):
        return 'stuck'
    mesh = getattr(ui.nav_walk(target.plane), 'mesh', None)
    if mesh is None or mesh.vertex_y is None or mesh.tags is None:
        return 'stuck'
    previous = getattr(ui.minimap, 'observer', None)
    peak_hp = 0.
    hurt = Timer(ui.HURT_SECONDS, count=1)

    def ridge_danger():
        # Ordinary world walks keep running after damage above 40% HP.
        # At 91% on PL20241 the player crossed the lip in one frame.
        nonlocal peak_hp
        if (not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_mounted() or ui.is_flying()
                or ui.is_field_combat() or ui.is_auto_fighting() or ui.is_combo() or enemy_bars(ui.device.image)
                or _protected(ui) or _close_plate(ui.device.image) or not ui.is_hp_bar()):
            return True
        hp = ui.hp_ratio()
        peak_hp = max(peak_hp, hp)
        if hp >= peak_hp - ui.HURT_DROP:
            hurt.clear()
            return hp <= ui.FLEE_HP
        return hurt.start().reached() or hp <= ui.FLEE_HP

    class LeftBank(Exception):
        pass

    def observe(image, fix):
        if previous is not None:
            previous(image, fix)
        if (fix.position is None or not fix.local or fix.plane != target.plane
                or fix.similarity < .68 or fix.inlier < .42):
            raise LeftBank
        here = fix.position
        # At (871.7,1075.8) the character was on the 228.4m board,
        # not at the 231.3m takeoff. Stop before _goto can steer uphill.
        y = _floor(mesh, here)
        along = ((873.58 - here[0]) * 2.36 + (1077.32 - here[1]) * 1.48) / math.hypot(2.36, 1.48)
        if y is None or not .25 <= y - target.height <= 3.5 or along >= 1.:
            logger.warning(f'T31 pl=20241: left the upper bank at {here}, floor={y}')
            raise LeftBank

    checks = [check for check, _ in ui.world_interrupts()] + [ridge_danger]
    ui.minimap.observer = observe
    try:
        with ui.joystick:
            for p in [*via, RIDGE_STAND[:2]]:
                # The last 1.15 m took a full frame to release, then the
                # character coasted another metre into the gap. Brake early.
                wp = Waypoint(p, speed='walk', threshold=1.4 if p == RIDGE_STAND[:2] else .5,
                              precise=True, expected_end=checks)
                outcome = ui._goto(wp, end=True)
                if outcome == ['arrive']:
                    continue
                if outcome in (['is_world_combat'], ['combat'], ['ridge_danger']):
                    return 'combat'
                if outcome == ['is_world_dead']:
                    ui.handle_world_dead()
                return outcome[-1] if outcome and outcome[-1] in ('timeout', 'lost') else 'stuck'
    except LeftBank:
        return 'stuck'
    finally:
        ui.minimap.observer = previous
    return 'arrive'


def _rejoin_deck(ui, target, landing, here, lower, via):
    """Rejoin the first bend on the wooden boards after a longer drop."""
    from tasks.explore.minigames.cage_route import _floor, _samples, _stable_position

    if (target.ref != 20241 or target.plane != 101000 or via is None or hasattr(via, 'kind')
            or math.dist(via, (871.31, 1072.41)) > .15):
        return None
    walk = ui.nav_walk(target.plane)

    def clear(a, b):
        line = walk.line(a, b)
        if line.is_blocked or line.water or line.steep or not ui.nav_flight_clear_of_gates(target.plane, a, b):
            return False
        for point in (a, *_samples(a, b, .15)):
            floor = _floor(walk.mesh, point)
            if floor is None or abs(floor - lower) > .2:
                return False
        return True

    # At (866.66, 1073.21) the direct line to the second bend cuts
    # across a hole. Follow the short directed route towards the first
    # bend, without letting a running via waypoint skip this corner.
    if not clear(landing, here):
        return None
    route = walk.mesh_route(here, via, heights=(lower, lower), radius=.35)
    if (not route or route.status != 'mesh' or not 1 <= len(route.points) <= 2
            or any(hasattr(p, 'kind') for p in route.points)
            or math.dist(route.points[-1], via) > .1 or math.dist(route.points[0], via) > .6
            or walk.length(here, route.points) > math.dist(here, via) + .5):
        return None
    corner = route.points[0]
    if not clear(here, corner) or not clear(corner, via):
        return None
    logger.info(f'T31 pl=20241: on the far side of the deck at {here}, walking to {corner}')
    if not ui._mg_move_to(target.plane, (*corner, lower), threshold=.4, speed='walk', allow_fly=False, timeout=8.):
        return None
    end = _stable_position(ui, target.plane)
    if end is None or ui.is_mounted() or math.dist(end, via) > .85 or not clear(end, via):
        return None
    return end


def ridge_crossing(ui, target, takeoff, landing, *, deck_via=None):
    """Cross from the measured stance, and check where the character actually stopped."""
    from tasks.explore.minigames.cage_route import _floor, _samples, _stable_position
    from tasks.map.control.joystick import walk_pulse
    from tasks.map.control.waypoint import GotoController, MotionModel
    from tasks.map.resource.resource import bearing

    stand = RIDGE_STAND[:2]
    walk = ui.nav_walk(target.plane)
    if (getattr(walk, 'mesh', None) is None or getattr(takeoff, 'kind', '') != 'drop'
            or math.dist(takeoff, (873.58, 1077.32)) > .5 or math.dist(landing, (871.22, 1075.84)) > .5
            or not ui.nav_flight_clear_of_gates(target.plane, stand, landing)):
        return False
    mesh = walk.mesh
    here = _stable_position(ui, target.plane)
    if here is None or ui.is_mounted() or math.dist(here, stand) > 2.:
        return False
    # V stopped at (874.04,1078.29), within the general 1.6m drop
    # tolerance but 0.86m north of the successful start. Correct on
    # the bank only, never from the gap or the lower side.
    for step in range(5):
        for point in (here, *_samples(here, stand, .25)):
            y = _floor(mesh, point)
            if y is None or abs(y - RIDGE_STAND[2]) > .45:
                return False
        gap = math.dist(here, stand)
        if gap <= .5:
            break
        camera = ui.minimap.result.camera
        if step >= 4 or camera is None:
            return False
        line = walk.line(here, stand)
        if line.is_blocked or line.water or line.steep or not ui.nav_flight_clear_of_gates(target.plane, here, stand):
            return False
        # Send the joystick release in the same gesture, before another
        # screenshot can show a position beyond the edge (873.3,1076.8).
        duration = min(320, round(1000 * (gap - .32) / MotionModel.WALK_SPEED))
        heading = bearing(here, stand) - camera - GotoController.CONE_OFFSET
        logger.info(f'T31 pl=20241: stepping up to the edge from {here}, gap={gap:.2f}m, {duration}ms')
        origin = here
        walk_pulse(ui.device, heading, duration)
        ui._mg_settle(.55)
        here = _stable_position(ui, target.plane)
        if (here is None or ui.is_mounted() or math.dist(here, stand) >= gap - .08
                or math.dist(here, origin) > 1.25):
            return False
    upper = _floor(mesh, here)
    lower = _floor(mesh, landing)
    if (upper is None or lower is None or abs(upper - RIDGE_STAND[2]) > .45
            or abs(lower - target.height) > .8 or abs((lower - upper) - takeoff.height) > .45
            or not ui.nav_flight_clear_of_gates(target.plane, here, landing)):
        return False
    ui.nav_height_set(upper, here)
    # The first steering frame on V took .78s out of the usual 1.2s.
    # Leave enough time for a post-jump fix. nav_link still releases
    # immediately on crossing and owns the joystick for just this drop.
    previous = ui.LINK_HOLD
    inherited = 'LINK_HOLD' not in vars(ui)
    try:
        ui.LINK_HOLD = {**previous, 'drop': max(previous['drop'], 1.85)}
        logger.info(f'T31 pl=20241: crossing the north gap from {here} towards {landing}')
        result = ui.nav_link('drop', takeoff, landing)
    finally:
        if inherited:
            del ui.LINK_HOLD
        else:
            ui.LINK_HOLD = previous
    if result not in ('over', 'failed'):
        return False
    # A slow frame may still show the character over the gap when the
    # common settle timer expires. Two fresh fixes on the wooden boards
    # are required even when nav_link itself reports success.
    end = _stable_position(ui, target.plane)
    if end is None or ui.is_mounted():
        return False
    y = _floor(mesh, end)
    dx, dz = (b - a for a, b in zip(takeoff, landing))
    x, z = (b - a for a, b in zip(takeoff, end))
    span = math.hypot(dx, dz)
    along = (dx * x + dz * z) / span
    cross = abs(dx * z - dz * x) / span
    logger.info(f'T31 pl=20241: drop {result}, settled at {end}, y={y}, along={along:.1f}, off={cross:.1f}')
    if (y is None or abs(y - lower) > .5 or along < span - .15 or cross > 1.6
            or not ui.nav_flight_clear_of_gates(target.plane, landing, end)):
        return False
    if along > 7.:
        # PL20241 19:07:18: 8.05m forward, 0.20m lateral. Require
        # both a confirmed crossing and a verified walk back on the deck.
        if result != 'over' or along > 8.5 or cross > .55:
            return False
        end = _rejoin_deck(ui, target, landing, end, lower, deck_via)
        if end is None:
            return False
        y = _floor(mesh, end)
        if y is None or abs(y - lower) > .2:
            return False
    ui.nav_height_set(y, end)
    return True


def crate_approach(spec, crates, index):
    """Stand on the player's side, directly in front of this crate, 1.3 m from either neighbour."""
    x, z, y = crates[index]
    dx = crates[-1][0] - crates[0][0]
    dz = crates[-1][1] - crates[0][1]
    normal = 0.75 / math.hypot(dx, dz)
    if (spec.pos[0] - x) * dz - (spec.pos[1] - z) * dx < 0:
        normal = -normal
    return (x + dz * normal, z - dx * normal, y)


def facing_crate(here, rotation, crates, target):
    """A generic 藏在这里 row can belong to a neighbour, even from the intended stand point."""
    from tasks.map.resource.resource import angle_diff, bearing

    if math.dist(here, target[:2]) < 0.22:
        return True
    if rotation is None:
        return False
    error = abs(angle_diff(bearing(here, target), rotation))
    if error > 35.:
        return False
    return all(abs(angle_diff(bearing(here, other), rotation)) >= error + 8.
               for other in crates if other != target and math.dist(here, other[:2]) < 2.)


def crate_prompt(image):
    """The single centred 藏在这里? action. Two nearby crates have identical labels."""
    from tasks.explore.minigames.runner import OCR_MG_INTERACT

    # PL20240: the two rows at 339 and 389 lasted 10 seconds. Even if OCR
    # loses one row, neither can stand in for the centred 364px action.
    rows = [r for r in OCR_MG_INTERACT.detect_and_ocr(image)
            if 774 <= r.center[0] <= 920 and abs(r.center[1] - 364) <= 68]
    if len(rows) != 1 or abs(rows[0].center[1] - 364) > 10:
        return None
    row = rows[0]
    if row.ocr_text.replace(' ', '').replace('？', '?') != '藏在这里?':
        return None
    return row


def crate_camera_turn(camera, here, target, previous_turn):
    """Bring a side-on crate into view before a precision facing pulse."""
    from tasks.map.resource.resource import angle_diff, bearing

    error = angle_diff(bearing(here, target), camera)
    if previous_turn is None:
        # PL20240 was 132 degrees to the right of the camera. The two
        # verified picks on PL20242/43 were within 51 degrees already.
        if abs(error) < 82.:
            return None
        damping = .67
    else:
        if abs(error) < 23.:
            return None
        before, requested = previous_turn
        gain = abs(angle_diff(camera, before) / requested)
        damping = .8 / max(.93, min(gain, 2.5))
    return max(-100., min(100., error * damping))


def isolated_highlight(image, fix, crates, target):
    """Only an isolated end crate can supply visual evidence for an unreadable arrow."""
    from tasks.map.resource.resource import angle_diff, bearing

    if (getattr(image, 'shape', ()) != (720, 1280, 3) or fix.camera is None or fix.rotation is not None
            or len(crates) != 5 or target not in (crates[0], crates[-1])):
        return False
    dist = math.dist(fix.position, target[:2])
    if dist > 1.25 or any(math.dist(fix.position, p[:2]) <= 2. for p in crates if p != target):
        return False
    angle = angle_diff(bearing(fix.position, target), fix.camera)
    if abs(angle) > 75:
        return False
    # PL20242 at 06:43:59, the arrow was hidden. At 1.03 m, with every other
    # crate over 2.19 m away, the projected lid was (723,457), outline x=689..778.
    forward = dist * math.cos(math.radians(angle))
    x = round(640 + 940 * dist * math.sin(math.radians(angle)) / (4 + forward))
    y = round(500 - 46 * forward)
    crop = image[y - 25:y + 104, x - 85:x + 85]
    white = ((crop.min(axis=2) > 190) & (np.ptp(crop, axis=2) < 30)).astype(np.uint8)
    if not .01 <= white.mean() <= .18:
        return False
    # Require both white sides and the top edge of the same perspective box.
    # A single vertical line also occurs on the character and the combat HUD.
    vertical = cv2.dilate(white, np.ones((1, 5), np.uint8))
    sides = np.flatnonzero(vertical.sum(axis=0) >= 43)
    top = cv2.dilate(white[:51], np.ones((7, 1), np.uint8))
    for left in sides[sides < 66]:
        for right in sides[sides > 104]:
            if not 71 <= right - left <= 121 or abs((left + right) / 2 - 85) > 20:
                continue
            if top[:, left:right].mean(axis=1).max() >= .54:
                return True
    return False


def _raised_face(reference, image, index):
    """A single airborne frame can establish the jump if the same face returns to its slot."""
    if index >= 3:
        # The rightmost two front faces are partly hidden by skill controls.
        return False
    x = SLOT_X[index]
    template = cv2.cvtColor(reference[33:84, 14:72], cv2.COLOR_RGB2GRAY)
    if template.std() < 5:
        return False
    scene = cv2.cvtColor(image[390:546, x - 62:x + 65], cv2.COLOR_RGB2GRAY)
    _, score, _, (dx, dy) = cv2.minMaxLoc(cv2.matchTemplate(scene, template, cv2.TM_CCOEFF_NORMED))
    # PL20242 at 02:28: only one frame of the initial jump. The crate rose 51 px,
    # then landed before the next image. Slot 0 also shifts 22 px left in perspective.
    return score >= 0.68 and abs(dx - 34) <= 27 and 30 <= 102 - dy <= 88


def _patches(image):
    # The scene is fixed during the shuffle. Crop each front face from this round's image.
    # The rightmost crate is mostly covered by the skill controls, so use its shadow edge.
    for x in SLOT_X[:3]:
        yield image[459:553, x - 42:x + 36].copy()
    # The skill icons change with the active character. The last two crates
    # need the exposed left edges rather than the heads-up controls over them.
    yield image[452:510, 780:823].copy()
    yield image[455:545, 956:976].copy()


def _similarity(old, current):
    # Bright yellow dust passes over the other boxes as a pair swaps. Compare only the
    # remaining structure so a stationary box behind the dust is still recognised.
    red, _, blue = cv2.split(current)
    mask = ((red < 140) & (red.astype(np.int16) - blue < 12)).astype(np.uint8)
    if mask.mean() < 0.15:
        # Sunlit wood can be as warm as the dust. PL20243: the first crate's
        # colour mask even rejected its own reference. On full faces, compare
        # the edges of the wood and openings after removing slow lighting changes.
        # The narrow skill-covered patches contain too few edges for this test.
        if current.shape[1] < 60:
            return 0.0

        def detail(patch):
            gray = cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY).astype(np.float32)
            return gray - cv2.GaussianBlur(gray, (11, 11), 3)

        a, b = detail(old), detail(current)
        if min(a.std(), b.std()) < 2:
            return 0.0
        # Replayed high-pass scores: 0.50–0.77 resting, at most 0.07 airborne.
        score = cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED)[0, 0]
        return min(1.0, 1.5 * float(score))
    score = cv2.matchTemplate(current, old, cv2.TM_CCOEFF_NORMED, mask=mask)[0, 0]
    return float(score) if np.isfinite(score) else 0.0


def _sunlit_fourth(reference, lower, image):
    """Verify the exposed fourth lid and the separate strip below the skill overlay."""
    # PL20241: just 3% of the fourth lid passed the cool-pixel mask
    # even against its own reference. Its wood grain still tracked
    # at .83–.99 when at rest and .02–.19 during its exchange.
    if lower is None or reference.shape != (58, 43, 3):
        return False
    red, _, blue = cv2.split(reference)
    if np.mean((red < 140) & (red.astype(np.int16) - blue < 12)) >= .15:
        return False

    def detail(patch):
        gray = cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY).astype(np.float32)
        return gray - cv2.GaussianBlur(gray, (11, 11), 3)

    # Frame 19: the last dust trail veils the lower edge (.78) while the
    # lid stays sharp (.97). The exposed edge alone never proves a slot.
    for old, current, minimum in ((reference, image[452:510, 780:823], .82),
                                   (lower, image[498:545, 770:824], .75)):
        a, b = detail(old), detail(current)
        if min(a.std(), b.std()) < 2. or cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED)[0, 0] < minimum:
            return False
    return True


def _entry_stars(image, index):
    """The occupied crate lands with two large gold stars, before the smaller shuffle dust."""
    x = SLOT_X[index]
    red, green, blue = cv2.split(image[400:570, x - 116:x + 116])
    mask = ((red > 222) & (green > 176) & (blue < 190) & (red.astype(np.int16) - blue > 45))
    _, _, stats, centres = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    stars = [c for c, (_, _, w, h, area) in zip(centres[1:], stats[1:])
             if 21 <= w <= 48 and 21 <= h <= 48 and 180 <= area <= 820]
    return len(stars) == 2 and math.dist(*stars) > 40 and abs((stars[0][0] + stars[1][0]) / 2 - 116) < 40


def _missed_neighbour_swap(reference, image, moved, previous):
    """Recover a brief swap that finished between frames, from both trails left behind.

    PL20242 at 22:49: the last two pairs exchange in 609 ms. When the third and fourth
    crates are airborne the first two have already settled, with dust at both ends and
    all along the gap. A passing cloud, the preceding swap and the skill HUD must not
    count as another exchange.
    """
    if previous is None or len(moved) not in (0, 2):
        return None
    pairs = []
    red, green, blue = cv2.split(image[400:570].astype(np.int16))
    plume = ((red > 114) & (red - blue > 30) & (red - green > 10) & (green - blue > 8)
             & (red - reference > 55))
    # The skill controls occlude the rightmost gap, so never infer that pair from dust.
    for i in range(3):
        pair = i, i + 1
        if pair == previous or i in moved or i + 1 in moved:
            continue
        x, y = SLOT_X[i:i + 2]
        dust = plume[:, x - 47:y + 52]
        # A previous pair sharing an endpoint can leave a residual trail.
        # When all slots are stationary require clean gaps on both sides.
        if not moved and max(plume[:, x - 125:x - 47].sum(), plume[:, y + 52:y + 130].sum()) > 350:
            continue
        if (dust[:, :99].sum() >= 200 and dust[:, 99:-99].sum() >= (1600 if moved else 1000)
                and dust[:, -99:].sum() >= 200):
            pairs.append(pair)
    return pairs[0] if len(pairs) == 1 else None


def _overlap_pair(reference, image, scores, moved, previous, lids=None):
    """Resolve two moving crates when a third retains a trail from the previous exchange."""
    if len(moved) != 3 or previous is None:
        return moved
    # PL20242 at 08:13: the star trail covered slot 3's upper-left edge.
    # Its bottom edge stayed visible below the skill icon. Do not compare the
    # rightmost box in full: the static skill icon would dominate the match.
    if 3 in moved:
        patch = image[498:545, 770:824]
        if reference.std() > 5 and patch.std() > 5:
            similarity = cv2.matchTemplate(patch, reference, cv2.TM_CCOEFF_NORMED)[0, 0]
            if similarity >= .82 or (similarity >= .56 and scores[3] > .48):
                return tuple(i for i in moved if i != 3)
    # The outgoing slot can still contain dust after its neighbour has
    # settled. Only accept two new weak positions when the third is the
    # strongest of the three and the sole overlap with the preceding pair.
    overlap = set(previous).intersection(moved)
    if len(overlap) == 1:
        old = next(iter(overlap))
        pair = tuple(i for i in moved if i != old)
        margin = scores[old] - max(scores[i] for i in pair)
        if scores[old] >= .42 and margin >= .12:
            return pair
        # PL20242 frame 22: JPEG changed the margin from .14 to .11.
        # The old box's lid remained visible above the dust (.87–.90).
        if lids is not None and old < len(lids) and scores[old] >= .48 and margin >= .08:
            x = SLOT_X[old]
            lid = image[450:485, x - 34:x + 34]
            if lids[old].std() > 5 and _similarity(lids[old], lid) >= .82:
                return pair
    return moved


class WumiShuffle:
    """One crate jumps as the Wumi dives in, then two slots at a time exchange occupants."""

    def __init__(self):
        self.started = None
        self.reference = None
        self.background = None
        self.lower_edge = None
        self.lids = None
        self.jump = None
        self.jump_frames = 0
        self.raised = False
        self.landed = False
        self.swaps = []
        self._last_pair = None
        self.settled = False
        self.returned = False

    def observe(self, image, now):
        if self.returned or image is None or image.shape[:2] != (720, 1280):
            return
        if self.started is None:
            self.started = now
        elapsed = now - self.started
        if elapsed < 2.5:
            return
        if self.reference is None:
            # Time from the first challenge frame, independent of start-tap latency.
            # The pan ends by ~2 s, and the first jump can already begin at 3.8 s.
            if elapsed <= 3.75:
                self.reference = list(_patches(image))
                self.background = image[400:570, :, 0].copy()
                self.lower_edge = image[498:545, 770:824].copy()
                self.lids = [image[450:485, x - 34:x + 34].copy() for x in SLOT_X[:3]]
            return
        scores = [_similarity(old, cur) for old, cur in zip(self.reference, _patches(image))]
        if scores[3] == 0. and _sunlit_fourth(self.reference[3], self.lower_edge, image):
            scores[3] = .82
        moved = tuple(i for i, score in enumerate(scores) if score < 0.62)
        if self.settled and self.swaps and len(moved) >= 4:
            # The return pan removes the entire row together. HUD remnants during
            # the pan must not be interpreted as another pair crossing.
            self.returned = True
            return
        if len(moved) == 1 and self.jump_frames < 2:
            self.raised = _raised_face(self.reference[moved[0]], image, moved[0])
        if self.jump_frames == 1 and not moved and (
            (self.raised and scores[self.jump] > .7) or _entry_stars(image, self.jump)
        ):
            # At 1-2 fps the jump may span just one captured frame (pl=20242).
            self.jump_frames += 1
        if len(moved) == 1 and self.jump_frames >= 2:
            # A skill icon can cover the edge of a moving crate. Use the runner-up only
            # when its match is also weak and clearly separated from the other three.
            a, b, c, *_ = sorted(scores)
            if a < 0.55 and b < 0.73 and c - b > 0.13:
                moved = tuple(i for i, score in enumerate(scores) if score <= b)
        if self.landed and len(moved) == 3:
            moved = _overlap_pair(self.lower_edge, image, scores, moved, self._last_pair, self.lids)
        elif moved != self._last_pair:
            hidden = _missed_neighbour_swap(self.background, image, moved, self._last_pair)
            if hidden is not None:
                self.update(hidden)
        self.update(moved)

    def update(self, moved):
        if len(moved) == 1 and self.jump_frames < 2:
            if self.jump != moved[0]:
                self.jump, self.jump_frames = moved[0], 0
            self.jump_frames += 1
        elif len(moved) == 2 and self.landed:
            if moved != self._last_pair:
                self.swaps.append(moved)
                self._last_pair = moved
            self.settled = False
        elif not moved:
            self.landed = self.jump_frames >= 2
            self._last_pair = None
            self.settled = True

    def slot(self):
        if not self.settled or not self.swaps or (self.returned and len(self.swaps) == 1):
            # PL20242 at 21:50: the camera returned after just one visible swap.
            # The gaps swallowed several exchanges. Do not select from this track.
            return None
        slot = self.jump
        for left, right in self.swaps:
            if slot in (left, right):
                slot = right if slot == left else left
        return slot
