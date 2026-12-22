"""苏亚净化 and guarded golden chests. A pause between waves does not unlock the chest."""
import math
import time

import cv2
import numpy as np

from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.explore.asset import MG_SUBMAP_CHALLENGE_CHECK
from assets.kibo.plate.asset import KIBO_PLATE_ICON
from module.base.button import get_button
from module.base.lang import game_lang
from module.ocr.ocr import Ocr
from tasks.chest.chest import CHEST_INTERACTIONS
from tasks.combat.enemy import enemy_bars
from tasks.combat.field import FIELD_REFUSED
from tasks.map.resource.resource import bearing
from tasks.map.world.world import DONE, FAILED, SKIP

# Seconds for camp_defeat / camp_catch at a camp of wild kibo, before the ordinary 180 s
# PL20288 12-15 21:55-22:01: five bouts with the Lv.68 ELITE ran out the old 330 s mid-fight
CATCH_SECONDS = 480
# 清除凶兽波次 2/3. The narrow slash frequently reads as a 1 on the grey screen (PL10096, PL20122).
OCR_WAVE_CURRENT = Ocr((128, 247, 146, 276), name='OCR_WAVE_CURRENT')
OCR_WAVE_TOTAL = Ocr((154, 247, 173, 276), name='OCR_WAVE_TOTAL')


def _protected(ui, labelled=False):
    if ui.field_special_kibo() is not None:
        logger.warning('Camp: special kibo in the protection radius, leaving')
        return True
    plates = ui.field_kibo_plates()
    if labelled and plates:
        from tasks.kibo.plate import has_label

        plates = [p for p in plates if not hasattr(p, 'icon') or has_label(ui.device.image, p)]
    if plates:
        logger.warning('Camp: wild kibo plate visible, leaving')
        return True
    return False


def _close_plate(frame):
    """
    PL10168: a nearby 柔风鹰 had a 34 px cyan ring, twice the usual plate size.

    Inside a running T03 / T29 challenge whose objective is confirmed, a close plate whose tags all name its own
    enemies, or none, does not count (challenge_plates.py).
    """
    if not _close_ring(frame):
        return False
    from tasks.explore.minigames.challenge_plates import active_gate

    gate = active_gate()
    return gate is None or gate.close(frame)


def _close_ring(frame):
    return close_ring_at(frame) is not None


def close_ring_at(frame):
    """
    Returns:
        tuple | None: (x, y, size) of the ring of a kibo plate too near for the icon template
    """
    if getattr(frame, 'shape', None) != (720, 1280, 3):
        return None
    r, g, b = cv2.split(frame[48:600, 148:1110])
    cyan = ((b > 118) & (cv2.subtract(b, r) > 43) & (cv2.subtract(g, r) > 24)
            & (cv2.subtract(b, g) < 80)).astype(np.uint8)
    closed = cv2.morphologyEx(cyan, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(closed)
    for x, y, w, h, area in stats[1:].tolist():
        if not (16 <= w <= 46 and 16 <= h <= 46 and .68 <= w / h <= 1.35 and .10 <= area / (w*h) <= .48):
            continue
        cx, cy = x + w // 2 + 148, y + h // 2 + 48
        if (cx < 245 and cy < 205) or (cx > 800 and cy > 290):
            continue
        patch = cv2.cvtColor(frame[cy-38:cy+38, cx-38:cx+38], cv2.COLOR_RGB2GRAY)
        # A larger or partially occluded plate can blur the white card motif.
        # Accept the weaker match only with the white-on-dark level and card centre.
        level = cv2.cvtColor(frame[cy-h//3:cy+h//3, cx-2*w:cx-w//2], cv2.COLOR_RGB2GRAY)
        core = frame[cy-h//4:cy+h//4, cx-w//4:cx+w//4]
        label = (.045 <= (level > 210).mean() <= .32 and (level < 115).mean() >= .45
                 and (core.min(axis=2) > 200).mean() > .15)
        for template in get_button(KIBO_PLATE_ICON).templates:
            for scale in (1., 1.15, 1.25):
                size = round(scale * max(w, h))
                icon = cv2.resize(template.image_luma, (size, size), interpolation=cv2.INTER_CUBIC)
                _, score, _, (u, v) = cv2.minMaxLoc(cv2.matchTemplate(patch, icon, cv2.TM_CCOEFF_NORMED))
                if score >= (.60 if label else .73) and abs(u + size // 2 - 38) <= 6 and abs(v + size // 2 - 38) <= 10:
                    return cx, cy, max(w, h)
    return None


def _purification_guard(ui, pair_spec=None, landing=None, first=None):
    """Keep inputs off during even weak plate hits in the grey purification effect."""
    if ui.field_special_kibo() is not None:
        logger.warning('T03: special kibo in the protection radius, leaving')
        return SKIP
    plates = ui.field_kibo_plates()
    if not plates:
        return None
    frame = ui.device.image
    if (getattr(frame, 'shape', None) != (720, 1280, 3) or _close_plate(frame) or ui.appear(POPUP_CONFIRM)):
        return SKIP
    if landing is not None:
        from tasks.explore.minigames.purification_mist import landing_flash

        if landing_flash(ui, landing, plates):
            return 'wait_landing'
    if not ui.appear(MG_SUBMAP_CHALLENGE_CHECK, similarity=.75):
        if first is not None or landing is not None:
            from tasks.explore.minigames.purification_mist import descent_mist

            pause = descent_mist(ui, first or landing, plates)
            if pause is not None:
                return pause
        return SKIP
    if first is not None and len(plates) == 3:
        from tasks.explore.minigames.purification_mist import LandingPause, opening_mist

        pose = opening_mist(ui, first, plates)
        if pose is not None:
            return LandingPause(frame, pose)
    if len(plates) != 1:
        if pair_spec is not None and len(plates) == 2:
            from tasks.explore.minigames.purification_glints import wait_for_pair

            if wait_for_pair(ui, pair_spec, plates):
                return 'wait_pair'
        return SKIP
    # PL20127 (262,201), PL20128 (756,145), PL20129 (342,71):
    # a floating speck scored .70–.72 but had neither cyan rim nor white
    # glyph. Never count that frame as safe. Wait without moving for the
    # original, unmodified detector to stop reporting *any* plate.
    plate = plates[0]
    if getattr(plate, 'similarity', 1.) > .73 or not hasattr(plate, 'icon'):
        return SKIP
    x, y = plate.icon
    if not (12 <= x < 1268 and 12 <= y < 708):
        return SKIP
    tile = frame[y-12:y+13, x-12:x+13]
    red, green, blue = cv2.split(tile)
    if np.any(tile.min(axis=2) >= 175):
        return SKIP
    cyan = (cv2.subtract(blue, red) > 40) & (cv2.subtract(green, red) > 24)
    if cyan.any():
        # PL20128 at 2/3: the blue skill wash covered 450 of 625 pixels.
        # Broad, almost uniform tint without a glyph is still a reason
        # to stop and wait for fresh clean frames. A ring is not.
        if not ui.is_combo() or cyan.mean() < .65 or float(cv2.subtract(blue, green)[cyan].std()) > 4.:
            return SKIP
    return 'wait'


def _arrival_bars(ui, spec, reward):
    """Keep the incoming T12 frame only when grounded at this chest with visible health bars."""
    if (spec.type != 12 or getattr(ui.device.image, 'shape', None) != (720, 1280, 3)
            or not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_mounted() or ui.is_flying()
            or not enemy_bars(ui.device.image) or _protected(ui) or _close_plate(ui.device.image)):
        return False
    fix = ui.minimap.update(ui.device.image, rotation=False)
    return (fix.position is not None and fix.local and fix.plane == spec.plane and fix.similarity >= .68
            and fix.inlier >= .42 and math.dist(fix.position, reward[:2]) <= 2.5)


def _observe(ui, waves, opening=False, arrival=False, spec=None):
    """Wait for two agreeing HUD reads. Return the number of waves cleared, or None off the challenge."""
    from tasks.explore.minigames.purification_mist import LandingPause

    previous = None
    started = time.monotonic()
    turns = 0
    blocked = False
    pair_seen = False
    landing_pause = None
    clear_frames = 0
    last_sample = None
    timeout = 18. if opening else (12. if waves else 5.)
    # PL20286: two frames 360ms apart showed the guards on arrival.
    # Discarding the first meant only the following empty frames agreed.
    for _ in ui.loop(skip_first=arrival, timeout=timeout):
        if not ui.is_in_main():
            if pair_seen or landing_pause is not None:
                return SKIP, None
            previous = None
            clear_frames = 0
            continue
        gate = getattr(ui, '_mg_plate_gate', None) if waves else None
        if waves:
            pair_spec = spec if opening and waves == 3 and (pair_seen or previous == ('quiet', 0)) else None
            landing = None
            if (opening and waves == 3 and not turns and not pair_seen and landing_pause is None
                    and spec is not None and spec.id in (20126, 20128) and time.monotonic() - started <= 6.
                    and previous == ('quiet', 0 if spec.id == 20126 else None)):
                landing = spec
            first = (spec if opening and waves == 3 and previous is None and not blocked and not turns
                     and spec is not None and spec.id in (20126, 20128) and time.monotonic() - started <= 2. else None)
            guard = _purification_guard(ui, pair_spec, landing, first)
            if landing_pause is not None and guard is not None:
                return SKIP, None
            if guard == 'wait_landing' or isinstance(guard, LandingPause):
                landing_pause = guard if isinstance(guard, LandingPause) else LandingPause(ui.device.image)
                logger.info(f'T03 pl={spec.id}: waiting for the landing effect to clear')
                previous = None
                blocked = True
                continue
            if (guard == SKIP and gate is not None and not ui.appear(POPUP_CONFIRM)
                    and (ui.is_combo() or ui.is_auto_fighting() or enemy_bars(ui.device.image))):
                # PL20128 06:24:57: 0/3 with Lv.61 凶兽 fighting around, a 0.70 icon match left mid-wave. Once the
                # objective is confirmed, plates of the wave's own enemies are no wild kibo (challenge_plates.py).
                # Quiet glints of the landing (PL20126, PL20128 openings) keep their own checks above.
                if not gate.confirmed:
                    gate.hud(wave_hud(ui, waves) is not None)
                verdict = gate.verdict(ui)
                if verdict == 'clear':
                    guard = None
                elif verdict == 'pause':
                    previous = None
                    blocked = True
                    continue
            if guard == SKIP:
                logger.warning('T03: protected kibo or plate detected, leaving')
                return SKIP, None
            if guard == 'wait_pair':
                pair_seen = True
            elif pair_seen:
                from tasks.explore.minigames.purification_glints import opening_view

                if guard is not None or not opening_view(ui, spec):
                    return SKIP, None
            if guard in ('wait', 'wait_pair'):
                if not blocked:
                    logger.info('T03: weak plate signal in the field effect, waiting for clear frames')
                previous = last_sample = None
                clear_frames = 0
                blocked = True
                continue
        elif _protected(ui):
            return SKIP, None
        if _close_plate(ui.device.image):
            if waves:
                return SKIP, None
            # Do not move or start a fight during a fly-by. Once it passes, require
            # two fresh reads again before resuming the ordinary camp checks.
            previous = None
            blocked = True
            clear_frames = 0
            continue
        if landing_pause is not None:
            check = landing_pause.check(ui, spec)
            if check == SKIP:
                return SKIP, None
            if check == 'wait':
                continue
        elif waves and blocked:
            if ui.appear(POPUP_CONFIRM):
                return SKIP, None
            sample = ui.device.image[60:600:8, 150:1100:8]
            if last_sample is not None and np.array_equal(sample, last_sample):
                continue
            last_sample = sample.copy()
            clear_frames += 1
            # Reacquire the objective and battle state independently afterwards.
            if clear_frames <= 3:
                previous = None
                continue
        combat = bool(ui.is_auto_fighting() or ui.is_combo() or enemy_bars(ui.device.image))
        cleared = None
        if waves and ui.appear(MG_SUBMAP_CHALLENGE_CHECK, similarity=0.75):
            current = OCR_WAVE_CURRENT.ocr_single_line(ui.device.image).strip()
            total = OCR_WAVE_TOTAL.ocr_single_line(ui.device.image).strip()
            if total != str(waves) or not current.isdecimal() or int(current) > waves:
                # Never interpret a lost digit as the end of the challenge.
                if landing_pause is not None:
                    return SKIP, None
                previous = None
                continue
            cleared = int(current)
            if gate is not None:
                # PL20128 12-15 08:56-08:58: snow sparkles matched the plate icon at .70-.71 and FieldCombat stepped
                # away from them five times until the 100 s timeout. Two wave reads confirm the challenge, after
                # which plates without a tag do not block (challenge_plates.py), inside FieldCombat too.
                gate.hud(True)
            if not combat and ui.device.image is not None:
                # The grey purification field compresses the contrast of enemy health bars.
                # Only enhance the detector's input inside a verified wave HUD. The plate
                # guards and FieldCombat always use the untouched screenshot.
                enhanced = cv2.addWeighted(ui.device.image, 1.5, ui.device.image, 0., -85.)
                combat = bool(enemy_bars(enhanced))
        elif waves and combat:
            # A nearby encounter with a red bar is not evidence that the camp has started
            # (PL10044, revisited after opening its chest). Wait for the wave objective.
            previous = None
            continue
        if (pair_seen or landing_pause is not None) and cleared != 0:
            return SKIP, None
        state = ('combat' if combat else 'quiet', cleared)
        if previous == state:
            pair_seen = False
            if landing_pause is not None:
                landing_pause = None
                blocked = False
            elapsed = time.monotonic() - started
            if opening and cleared is None and elapsed < 4.5:
                # The landing and 3D field transition precede the wave objective.
                # A normal quest tracker cannot establish a quiet first wave.
                continue
            if opening and not combat and cleared == 0 and elapsed < 14.:
                # PL20122 still showed 0/3 after 8.27 s. Its first spawn is at the player's
                # feet, so facing the spawn point does not look behind the shield.
                if turns < 2 and elapsed >= 4. + turns * 5.:
                    fix = ui.minimap.update(ui.device.image, rotation=False)
                    if (fix.position is not None and fix.camera is not None
                            and fix.similarity >= 0.68 and fix.inlier >= 0.42):
                        turns += 1
                        logger.info(f'Camp: quiet opening after {elapsed:.1f}s, look around ({turns}/2)')
                        ui.camera_set((fix.camera + 120.) % 360., threshold=20, trials=2)
                        previous = None
                continue
            return state
        previous = state
    return (SKIP if blocked else FAILED), None


def wave_hud(ui, waves):
    """
    Returns:
        int | None: Waves cleared on the 清除凶兽波次 objective, None without a whole reading of it
    """
    if not ui.appear(MG_SUBMAP_CHALLENGE_CHECK, similarity=0.75):
        return None
    current = OCR_WAVE_CURRENT.ocr_single_line(ui.device.image).strip()
    total = OCR_WAVE_TOTAL.ocr_single_line(ui.device.image).strip()
    if total != str(waves) or not current.isdecimal() or int(current) > waves:
        return None
    return int(current)


def _position(ui):
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if fix.position is None or fix.similarity < 0.68 or fix.inlier < 0.42:
        return None
    return fix.position


def _guards(spec):
    if spec.type == 12:
        return [spec.object_world_pos(o) for o in spec.objects_by_spawner(99010, 99016)]
    # PL10044 also has untagged copies of the spawn groups. Use the ordered tags only.
    guards = []
    for tag in spec.parsed_params().get('waveTags', '').split(','):
        group = spec.objects_by_tag(tag)
        if not tag or len(group) != 1 or group[0].spawner not in (99010, 99016):
            return []
        guards.append(spec.object_world_pos(group[0]))
    return guards


def _wave_approach(ui, spec, spawn, reward, here):
    """Some airborne spawn coordinates do not denote the walkable layer underneath."""
    from tasks.map.route.navmesh import WATER_TAG

    if math.dist(here, reward[:2]) >= 20. and ui._has_nav_context():
        # PL20127: snapping a position off the mesh to a triangle 2.54 m
        # away put the route on the upper bank. Water was only 1.26 m away.
        mesh = getattr(ui.nav_walk(spec.plane), 'mesh', None)
        if mesh is None:
            return None
        near = mesh.candidates(here, radius=2.)
        if (any(mesh.tags[t] == WATER_TAG for t in near)
                and not any(mesh.tags[t] != WATER_TAG and mesh.contains(t, here) for t in near)):
            logger.info(f'T03 pl={spec.id}: no verified shore at {here}, stopping before a return walk')
            return None
    if abs(spawn[2] - reward[2]) <= 4.:
        return spawn
    if not ui._has_nav_context():
        return None
    walk = ui.nav_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.vertex_y is None:
        return None
    # PL10096: wave 1 spawns at 114.84 m over the 109.3 m floor. There is
    # also a 130 m roof. Never change floors or fly to the spawn to find it.
    height = ui.nav_height_here(here)
    if height is None or abs(height - reward[2]) > 2.:
        return None
    floors = [float(mesh.height(t, spawn[:2])) for t in mesh.candidates(spawn[:2])
              if mesh.tags[t] != WATER_TAG and mesh.contains(t, spawn[:2])]
    same = [h for h in floors if abs(h - reward[2]) <= 1.25]
    if not same or max(same) - min(same) > .5:
        return None
    layer = same[0]
    route = mesh.route(here, spawn[:2], heights=(height, layer), radius=2.)
    if route.status != 'mesh' or not route.points or any(hasattr(p, 'kind') for p in route.points):
        return None
    length = sum(math.dist(a, b) for a, b in zip([here, *route.points], route.points))
    if length > math.dist(here, spawn[:2]) + 6.:
        return None
    logger.info(f'T03 pl={spec.id}: observe spawn at {spawn[2]:.1f}m from floor {layer:.1f}m')
    return (*spawn[:2], layer)


def _sloped_camp(ui, spec, start, reward):
    """PL20293: the chest is 26.76m uphill from the guard on a continuous slope."""
    from tasks.explore.minigames.cage_route import _floor

    if spec.type != 12 or not ui._has_nav_context():
        return False
    walk = ui.nav_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.vertex_y is None or mesh.tags is None:
        return False
    a, b = start[:2], reward[:2]
    if not 14. <= math.dist(a, b) <= 32. or not ui.nav_flight_clear_of_gates(spec.plane, a, b):
        return False
    line = walk.line(a, b)
    if line.water or line.steep or line.is_blocked:
        return False
    last = _floor(mesh, a)
    if last is None or abs(last - spec.pos[2]) > 2.:
        return False
    n = math.ceil(line.length / .5)
    for i in range(1, n + 1):
        sample = tuple(x + (y - x) * i / n for x, y in zip(a, b))
        floor = _floor(mesh, sample)
        if floor is None or abs(floor - last) > .5:
            return False
        last = floor
    return abs(last - reward[2]) <= 1. and mesh.reaches(a, b, radius=1.4, heights=(spec.pos[2], last))


def _purification_position(ui, spec):
    """Confirm the current fix is still on this challenge before following a wave."""
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if (fix.position is None or not getattr(fix, 'local', True)
            or getattr(fix, 'plane', spec.plane) != spec.plane
            or fix.similarity < .68 or fix.inlier < .42
            or math.dist(fix.position, spec.pos[:2]) > spec.range):
        return None
    return fix.position


def _dry_wave_step(walk, here, heading, core):
    """Can a short approach near the edge stay on dry, connected ground?"""
    from tasks.map.route.navmesh import WATER_TAG

    # PL20127: a 0.6 s run plus carry covered about 4 m. The final
    # metre of margin matters at (-168.84,429.12), where the grid
    # still shows land but the exact floor ends after four metres.
    direction = math.radians(heading)
    dx, dz = math.sin(direction), math.cos(direction)
    end = here[0] + 5. * dx, here[1] + 5. * dz
    # world_interact 1007: a 20 m trigger. Beyond it, moving even
    # tangentially along the boundary can run out of floor.
    if max(math.dist(here, core[:2]), math.dist(end, core[:2])) < 20.:
        return True
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.vertex_y is None:
        return False
    line = walk.line(here, end)
    if line.water or line.is_blocked or line.steep:
        return False
    previous = None
    for i in range(11):
        point = here[0] + .5 * i * dx, here[1] + .5 * i * dz
        floor = [t for t in mesh.candidates(point, radius=.35) if mesh.contains(t, point)]
        if not floor or any(mesh.tags[t] == WATER_TAG for t in floor):
            return False
        heights = [float(mesh.height(t, point)) for t in floor]
        if max(heights) - min(heights) > .8 or (previous is not None and abs(heights[0] - previous) > .75):
            return False
        previous = heights[0]
    return bool(mesh.reaches(end, core[:2], radius=1.6, heights=(previous, core[2])))


def hold_purification_step(ui, spec, bars):
    """Consume only a far-walk frame with no safe approach. Never replace it with an attack."""
    from tasks.combat.field import ENEMY_TOP_BAR_Y, FAR_BAR_HEIGHT
    from tasks.map.control.waypoint import GotoController
    from tasks.map.route.walk import load_walk

    # Match the conditions of FieldCombat.field_far_walk. This hook does not
    # steer, provoke, select enemies or affect close-range combat decisions.
    if not bars or any(b.y <= ENEMY_TOP_BAR_Y or b.h > FAR_BAR_HEIGHT or b.y >= 300 for b in bars):
        return False
    observed = time.monotonic()
    if not ui.is_in_main() or ui.appear(POPUP_CONFIRM):
        return True
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if (fix.position is None or not fix.local or fix.plane != spec.plane or fix.camera is None
            or fix.similarity < .68 or fix.inlier < .42 or math.dist(fix.position, spec.pos[:2]) > spec.range):
        return True
    if _protected(ui) or _close_plate(ui.device.image):
        return True
    cores = spec.objects_by_tag('core')
    if len(cores) != 1 or cores[0].spawner != 6021280:
        return True
    core = spec.object_world_pos(cores[0])
    dx = max(-1., min(1., (bars[0].center[0] - 640) / 320.))
    heading = fix.camera + GotoController.CONE_OFFSET + math.degrees(math.atan(dx))
    if (math.dist(fix.position, core[:2]) >= 15.
            and not _dry_wave_step(load_walk(spec.plane), fix.position, heading, core)):
        logger.info(f'T03 pl={spec.id}: hold pursuit at {fix.position}, no dry return along {heading:.0f}°')
        return True
    # Building the mesh's connectivity index can take over one second
    # on the first frame. Do not send a pursuit from that stale observation.
    return time.monotonic() - observed > .5


def _t12_lid_blocks_view(ui, here, reward, guard):
    """A closed chest can hide its own interact row and the guard directly behind it."""
    from tasks.chest.indicator import chest_indicators

    # PL10168: standing 1.1–1.3 m from the chest and 2.1 m from the guard left
    # the camera inside the lid. Only step away when the guard lies on our side
    # of the chest and the known approach is on this layer.
    chest_gap = math.dist(here, reward[:2])
    guard_gap = math.dist(here, guard[:2])
    separation = math.dist(reward[:2], guard[:2])
    if not (.4 <= chest_gap <= 2.1 and 1.3 < guard_gap <= 3.0 and separation > 2.8
            and abs(reward[2] - guard[2]) < 1.5 and separation > guard_gap):
        return False
    if ui.device.image is None or ui.is_field_combat():
        return False
    near = [marker for marker in chest_indicators(ui) if marker.distance <= 3]
    return len(near) == 1 and near[0].distance in (1, 2) and abs(near[0].distance - chest_gap) <= 1.


def _offset_camp(spec, reward, guard):
    """At PL10257 the map marker is 8.4 m from both the guard and chest on the same plaza."""
    return (spec.type == 12 and 5. <= math.dist(spec.pos[:2], reward[:2]) <= 12.
            and math.dist(guard[:2], reward[:2]) <= 1.
            and max(abs(spec.pos[2] - p[2]) for p in (guard, reward)) < 1.)


def _offset_visit(ui, spec, point):
    """Only a measured local visit counts. A successful move can finish short of the marker."""
    if not ui._has_nav_context():
        return False
    fix = ui.minimap.update(ui.device.image, rotation=False)
    return (getattr(fix, 'plane', None) == spec.plane and fix.local and fix.position is not None
            and fix.similarity >= .68 and fix.inlier >= .42 and math.dist(fix.position, point[:2]) <= 1.4)


def _camp_lookout(walk, spec, here):
    """Choose a dry approach from which the minimap arrow cannot cover the camp."""
    from tasks.map.minimap.radar import MIN_RADAR_RADIUS_PX
    from tasks.map.resource.resource import load_map
    from tasks.map.route.navmesh import WATER_TAG
    from tasks.map.route.target import select_targets

    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.vertex_y is None:
        return None
    # On Fris the map scale is 1.206 px/m, so a standard 11.8m probe
    # remains inside the 16.5px exclusion circle around the player.
    radius = MIN_RADAR_RADIUS_PX / load_map(spec.plane).px_per_m + 4.
    origin = spec.pos[:2]
    hazards = [t.position for t in select_targets(
        spec.plane, categories=['enemy_fixed', 'enemy_random', 'boss', 'kibo'])
        if math.dist(origin, t.position) < radius + 12.]
    for angle in range(0, 360, 15):
        x = origin[0] + radius * math.sin(math.radians(angle))
        z = origin[1] + radius * math.cos(math.radians(angle))
        line = walk.line(here, (x, z))
        if line.is_blocked or line.water or line.steep:
            continue
        last = None
        for u in np.linspace(0., 1., math.ceil(line.length) + 1):
            point = (here[0] + u * (x - here[0]), here[1] + u * (z - here[1]))
            if any(math.dist(point, obj) < 6. for obj in hazards):
                break
            floors = [t for t in mesh.candidates(point) if mesh.contains(t, point)]
            if not floors or any(mesh.tags[t] == WATER_TAG for t in floors):
                break
            heights = [float(mesh.height(t, point)) for t in floors]
            if max(heights) - min(heights) > .8 or abs(heights[0] - spec.pos[2]) > 3.:
                break
            if last is not None and abs(heights[0] - last) > .75:
                break
            last = heights[0]
        else:
            return x, z, last
    return None


def _camp_ground(ui, spec, mesh):
    """Reacquire a stationary player on the camp floor after a walk or a failed flight."""
    from tasks.explore.minigames.cage_route import _floor, _stable_position

    if mesh is None or mesh.vertex_y is None or mesh.tags is None:
        return None
    here = _stable_position(ui, spec.plane)
    if here is None or ui.is_mounted() or ui._mg_is_challenge_hud() or ui.nav_gate_at(spec.plane, here):
        return None
    floor = _floor(mesh, here)
    tracked = ui.nav_height_here(here)
    if (floor is None or abs(floor - spec.pos[2]) > 1.25
            or (tracked is not None and abs(tracked - floor) > 1.25)):
        return None
    return here, floor


def _dry_camp_step(ui, spec, walk, start, dest):
    """A short precision walk cannot detour around water or change floors."""
    from tasks.explore.minigames.cage_route import _floor, _samples

    mesh = walk.mesh
    here, height = start
    end = dest[:2]
    if not ui.nav_flight_clear_of_gates(spec.plane, here, end):
        return False
    line = walk.line(here, end)
    if line.water or line.steep or line.is_blocked:
        return False
    last = height
    for point in _samples(here, end, .5):
        floor = _floor(mesh, point)
        if floor is None or abs(floor - last) > .5 or abs(floor - spec.pos[2]) > 1.25:
            return False
        last = floor
    route = mesh.route(here, end, heights=(height, dest[2]), radius=1.)
    return route.status == 'mesh' and route.points == [end]


def retry_camp_approach(ui, stop):
    """PL20294 coasted through the arrival circle. Allow one short walk back on the same bank."""
    from tasks.explore.minigames.data import minigame_spec

    spec = minigame_spec(20294)
    if (game_lang() != 'cn' or not spec or spec.type != 12 or spec.plane != 101000 or spec.is_three_star
            or stop.target != spec.to_route_target() or stop.position != spec.pos[:2] or not ui._has_nav_context()):
        return False
    walk = ui.nav_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    start = _camp_ground(ui, spec, mesh)
    if not start:
        return False
    here, _ = start
    end = stop.position
    if (not 3.5 < math.dist(here, end) <= 8. or ui.interact_rows(CHEST_INTERACTIONS)
            or not _dry_camp_step(ui, spec, walk, start, spec.pos)):
        return False
    logger.info(f'T12 pl={spec.id}: short walk back to camp after overshooting at {here}')
    if not ui._mg_move_to(spec.plane, spec.pos, threshold=2.5, speed='walk', allow_fly=False, timeout=8.):
        return False
    arrived = _camp_ground(ui, spec, mesh)
    return bool(arrived and math.dist(arrived[0], end) <= 3.5)


def _beside_ledge_guard(here, guard, marker):
    """PL20301: walking to the guard can coast slightly beyond the tent on the same bank."""
    distance = math.dist(here, guard[:2])
    # 02:23:48: the camera-only guard check finished 2.72 m from
    # group 9510. Only this approach has a verified dry route inland.
    if 2. < distance <= 3. and math.dist(here, (801.1, 309.7)) <= .65:
        return (math.dist(guard[:2], (800.5, 307.05)) <= .1
                and math.dist(marker[:2], (799.45, 308.56)) <= .1)
    # At (800.49,306.27) we were only .78 m from the guard, but
    # 2.52 m from the tent. The ordinary return went under the ledge.
    return distance <= 2. and math.dist(here, marker[:2]) <= (2.8 if distance <= 1. else 2.)


def _quiet_reentry(ui, spec, here, reward, *, at_guard=False):
    """Recheck a quiet camp. Only a positive tick can certify a previously cleared site."""
    from tasks.chest.indicator import chest_indicators
    from tasks.explore.minigames.marker import MarkerConfirmation
    from tasks.map.minimap.radar import minimap_check_target_icon

    guards = _guards(spec) if spec.type == 12 else []
    offset = len(guards) == 1 and _offset_camp(spec, reward, guards[0])
    # PL20293's chest is already 30 minimap pixels from the camp.
    # There is no dry lookout at the original marker's height from here.
    at_reward = (spec.id == 20293 and spec.type == 12 and game_lang() == 'cn'
                 and not spec.is_three_star and not at_guard)
    tick_only = offset or at_guard or at_reward

    def safe():
        return (ui.is_in_main() and not ui.appear(POPUP_CONFIRM) and not ui.is_field_combat()
                and (not (spec.type == 3 or tick_only) or not ui._mg_is_challenge_hud())
                and (not at_guard or not (ui.is_mounted() or ui.is_flying()))
                and not ui.is_combo() and not ui.is_auto_fighting() and not enemy_bars(ui.device.image)
                and not _protected(ui) and not _close_plate(ui.device.image))

    if not ui._has_nav_context():
        return FAILED
    northeast = False
    if at_guard:
        # PL20301: the guard and marker are below an isolated ledge. Walking
        # towards the reward twice ended off-mesh at (803.5, 304.0).
        if (spec.id != 20301 or spec.plane != 101000 or len(guards) != 1 or spec.is_three_star or game_lang() != 'cn'
                or not safe() or chest_indicators(ui) or ui.interact_rows(CHEST_INTERACTIONS)):
            return FAILED
        northeast = math.dist(here, guards[0][:2]) > 2.
        origin = here
        mesh = getattr(ui.nav_walk(spec.plane), 'mesh', None)
        start = _camp_ground(ui, spec, mesh)
        if not start:
            return FAILED
        here, height = start
        if (not _beside_ledge_guard(here, guards[0], spec.pos)
                or reward[2] - height < 2. or ui.interact_rows(CHEST_INTERACTIONS)):
            return FAILED
        if northeast or math.dist(here, guards[0][:2]) > 2.:
            northeast = True
            if (math.dist(here, origin) > .45 or math.dist(here, (801.1, 309.7)) > .65
                    or abs(height - 202.46) > .5 or not _dry_camp_step(ui, spec, ui.nav_walk(spec.plane),
                                                                     start, guards[0])):
                return FAILED
        route = mesh.route(here, reward[:2], heights=(height, reward[2]), radius=1.4)
        if route.status != 'no_route' or route.reason != 'graph':
            return FAILED
    elif math.dist(here, reward[:2]) > 1.8:
        return FAILED
    if not safe():
        return SKIP
    if chest_indicators(ui):
        return FAILED
    if (offset or at_reward) and (not _offset_visit(ui, spec, reward) or ui.interact_rows(CHEST_INTERACTIONS)):
        return FAILED
    walk = ui.nav_walk(spec.plane)
    pad = reward if at_reward else _camp_lookout(walk, spec, here)
    if northeast and (not pad or math.dist(pad[:2], (811.953, 321.063)) > .1
                      or math.dist(here, pad[:2]) > 17. or not _dry_camp_step(ui, spec, walk, start, pad)):
        return FAILED
    if at_guard and not pad:
        # PL20301: from (799.53, 308.05) the line to the lookout crosses
        # water. The guard's dry patch 1.4 m inland has a clear path.
        guard = guards[0]
        if (math.dist(here, guard[:2]) < .7 or not _camp_lookout(walk, spec, guard[:2])
                or not _dry_camp_step(ui, spec, walk, start, guard)
                or not ui._mg_move_to(spec.plane, guard, threshold=.45, speed='walk', allow_fly=False, timeout=5.)):
            return FAILED
        arrived = _camp_ground(ui, spec, walk.mesh)
        if (not arrived or math.dist(arrived[0], guard[:2]) > .7 or not safe()
                or chest_indicators(ui) or ui.interact_rows(CHEST_INTERACTIONS)):
            return FAILED
        here = arrived[0]
        pad = _camp_lookout(walk, spec, here)
    if not at_reward:
        if not pad or not ui.nav_flight_clear_of_gates(spec.plane, here, pad[:2]):
            return FAILED
        logger.info(f'T{spec.type:02d} pl={spec.id}: no chest or guard at {here}, checking the marker from {pad[:2]}')
        if not ui._mg_move_to(spec.plane, pad, threshold=1.5, speed='walk', allow_fly=False, timeout=21.):
            return FAILED
    marker = MarkerConfirmation(spec)
    previous = None
    for _ in ui.loop(skip_first=False, timeout=5.):
        if not safe():
            return SKIP
        if tick_only and chest_indicators(ui):
            return FAILED
        if (at_guard or at_reward) and ui.interact_rows(CHEST_INTERACTIONS):
            return FAILED
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (fix.position is None or not fix.local or fix.similarity < .68 or fix.inlier < .42
                or math.dist(fix.position, pad[:2]) > (1.4 if at_reward else 2.5)):
            marker = MarkerConfirmation(spec)
            previous = None
            continue
        if northeast:
            from tasks.explore.minigames.cage_route import _floor

            y = _floor(mesh, fix.position)
            tracked = ui.nav_height_here(fix.position)
            if (getattr(ui.device.image, 'shape', None) != (720, 1280, 3)
                    or fix.plane != spec.plane or y is None or abs(y - pad[2]) > .6
                    or (tracked is not None and abs(tracked - y) > 1.25)
                    or ui.nav_gate_at(spec.plane, fix.position) or not safe()):
                return FAILED
            sample = ui.device.image[60:600:8, 150:1100:8]
            if previous is not None and np.count_nonzero(cv2.absdiff(previous, sample).max(axis=2) > 20) < 8:
                continue
            previous = sample.copy()
        # A completed tent stays on the map with a separate tick. The old
        # tent-only radar reports "present" for both states (PL20066).
        confirmed = marker.observe(ui.device.image, fix)
        if confirmed is True and not spec.is_three_star:
            logger.info(f'T{spec.type:02d} pl={spec.id}: verified prior completion tick at {fix.position}')
            ui._mg_checked_camp = spec.id
            return DONE
        # PL10257 already visited the square and chest. PL20301 has no
        # ground path to the ledge. Neither should retry on a bare tent.
        if tick_only:
            if confirmed is False:
                return FAILED
            continue
        seen = minimap_check_target_icon(ui.device.image, spec.plane, fix.position, spec.pos[:2], 'minigame')
        if seen is not None and previous and previous[0] == seen and math.dist(previous[1], fix.position) <= .4:
            logger.info(f'T{spec.type:02d} pl={spec.id}: marker present={seen} at {fix.position}')
            ui._mg_diag(spec, 'camp_marker')
            if not seen:
                return FAILED
            # Approach along the same surveyed leg, checking for a spawn on
            # return. The ordinary two-frame combat and chest checks still apply.
            if not ui.nav_flight_clear_of_gates(spec.plane, fix.position, here):
                return FAILED
            ui._mg_move_to(spec.plane, (*here, reward[2]), threshold=1., speed='walk', allow_fly=False, timeout=21.)
            return 'reentered'
        previous = seen, fix.position
    logger.info(f'T{spec.type:02d} pl={spec.id}: marker inconclusive')
    return FAILED


def _reward_in_view(ui, spec, reward):
    """Keep the current view of a single reachable chest. This cannot authorize a tap."""
    if ui.is_auto_fighting() or ui.is_combo() or enemy_bars(ui.device.image):
        return False
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if (fix.position is None or not getattr(fix, 'local', False) or fix.plane != spec.plane
            or fix.similarity < .68 or fix.inlier < .42 or math.dist(fix.position, reward[:2]) > 1.8):
        return False
    return len(ui.interact_rows(CHEST_INTERACTIONS)) == 1


def _blank_plate_hit(image, plates):
    """PL20294: a speck at (309,460) scored .722 against the night icon."""
    if len(plates) != 1 or getattr(image, 'shape', ()) != (720, 1280, 3):
        return False
    plate = plates[0]
    if not .70 <= getattr(plate, 'similarity', 1.) <= .73 or not hasattr(plate, 'icon'):
        return False
    x, y = plate.icon
    if not (215 <= x < 800 and 320 <= y < 580):
        return False
    icon = image[y-8:y+8, x-8:x+8]
    level = image[y-10:y+10, x-65:x-9]
    red, green, blue = cv2.split(image[y-12:y+13, x-12:x+13])
    cyan = (cv2.subtract(blue, red) > 40) & (cv2.subtract(green, red) > 24)
    return not cyan.any() and all(p.max() < 175 and p.std(axis=(0, 1)).max() <= 12. for p in (icon, level))


def _recheck_chest(ui, spec, reward, deadline):
    """Wait in place after one weak hit. The flagged frame never authorizes an interaction."""
    from tasks.map.keywords import WorldInteraction_23

    def quiet():
        return (ui.is_in_main() and not ui.appear(POPUP_CONFIRM) and not ui._mg_is_challenge_hud()
                and not ui.is_mounted() and not ui.is_flying() and not ui.is_field_combat()
                and not ui.is_auto_fighting() and not ui.is_combo() and not enemy_bars(ui.device.image)
                and ui.field_special_kibo() is None and not _close_plate(ui.device.image))

    if (time.monotonic() >= deadline or getattr(ui.device.image, 'shape', ()) != (720, 1280, 3)
            or not quiet() or not _blank_plate_hit(ui.device.image, ui.field_kibo_plates())):
        return SKIP
    logger.info(f'T12 pl={spec.id}: weak plate hit after chest row, waiting without input')
    sample = ui.device.image[60:600:8, 150:1100:8].copy()
    previous = None
    for _ in ui.loop(skip_first=False, timeout=(6., 3)):
        if (time.monotonic() >= deadline or getattr(ui.device.image, 'shape', ()) != (720, 1280, 3)
                or not quiet() or ui.field_kibo_plates()):
            return SKIP
        current = ui.device.image[60:600:8, 150:1100:8]
        # Two encodings of the same view at 19:39:35 differed by more
        # than 20 levels at just one sampled pixel. Do not count it twice.
        if np.count_nonzero(cv2.absdiff(sample, current).max(axis=2) > 20) < 8:
            continue
        sample = current.copy()
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (not fix.local or fix.plane != spec.plane or fix.position is None
                or fix.similarity < .68 or fix.inlier < .42 or math.dist(fix.position, reward[:2]) > 1.8
                or ui.field_special_kibo() is not None):
            return SKIP
        rows = ui.interact_rows(CHEST_INTERACTIONS)
        if (len(rows) != 1 or getattr(rows[0], 'matched_keyword', None) != WorldInteraction_23
                or rows[0].ocr_text != WorldInteraction_23.cn):
            return SKIP
        centre = rows[0].center
        if not (775 <= centre[0] <= 915 and abs(centre[1] - 364) <= 10):
            return SKIP
        if previous is not None:
            if (math.dist(previous[0], fix.position) > .35 or math.dist(previous[1], centre) > 6.
                    or time.monotonic() >= deadline):
                return SKIP
            if ui.interact_until_gone(CHEST_INTERACTIONS, wait=1., taps=1, settle=.6):
                ui.chest_count += 1
                return DONE
            return FAILED
        previous = fix.position, centre
    return SKIP


def approach_river_camp(ui, stop, route_walk):
    """PL20300: approach the upper bank from the forest node, leaving room to slow down."""
    from dataclasses import replace

    from tasks.explore.minigames.cage_route import _clear_flight, _clear_pad, _floor, _stable_position
    from tasks.explore.minigames.data import minigame_spec

    spec = minigame_spec(20300)
    if (game_lang() != 'cn' or not spec or spec.type != 12 or spec.plane != 101000 or spec.is_three_star
            or stop.target != spec.to_route_target() or stop.position != spec.pos[:2]
            or spec.forbid_fly or spec.forbid_mount or not ui._has_nav_context()
            or getattr(ui, '_last_fly_lip_target', None) or ui.nav_fly_has_stamina is not False
            or spec.plane not in ui._fly_plane_confirmed_set() or not ui.collectible_flight_enabled(spec.plane)
            or not ui.nav_fly_allowed(spec.plane)):
        return None
    guards, chests = _guards(spec), spec.objects_by_spawner(50030)
    if len(guards) != 1 or len(chests) != 1 or spec.object_world_pos(chests[0])[:2] != stop.position:
        return None
    span = math.dist(guards[0][:2], stop.position)
    if not 3.5 < span < 5.:
        return None
    walk = ui.nav_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.tags is None or mesh.vertex_y is None:
        return None
    here = _stable_position(ui, spec.plane)
    if (here is None or math.dist(here, (87., 316.79)) > 2. or ui.is_mounted()
            or ui.nav_gate_at(spec.plane, here) or _floor(mesh, here) is None):
        return None

    # The northern line scraped the notch at (-48, 288.8). Aim past the
    # chest away from its guard, within the original 3.5 m arrival radius
    # even with the whole 2 m landing tolerance.
    for offset in (1.4, 1., .5):
        pad = tuple(b + (b - a) * offset / span for a, b in zip(guards[0][:2], stop.position))
        y = _floor(mesh, pad)
        if (y is not None and abs(y - spec.pos[2]) <= .8 and _clear_pad(walk, pad, y)
                and _clear_flight(ui, spec.plane, mesh, here, pad, y)
                and ui._should_fly_shortcut(here, pad, [pad], walk=walk, height=y)):
            break
    else:
        return None
    # Dashes at 18 m and 15.6 m left us 11.5 m beyond the target and
    # the return walk crossed straight through the camp under attack.
    inherited = 'FLY_DASH_REMAIN' not in vars(ui)
    previous = ui.FLY_DASH_REMAIN
    try:
        ui.FLY_DASH_REMAIN = max(previous, 24.)
        logger.info(f'T12 pl=20300: approach the upper bank at {pad}, y={y:.1f}')
        result = route_walk([], replace(stop, position=pad), threshold=2., height=y)
    finally:
        if inherited:
            del ui.FLY_DASH_REMAIN
        else:
            ui.FLY_DASH_REMAIN = previous
    if result != 'arrive':
        return result
    if (not ui.is_in_main() or ui.is_flying() or ui.is_mounted() or ui.appear(POPUP_CONFIRM)
            or _protected(ui) or _close_plate(ui.device.image)):
        return 'stuck'
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if (fix.plane != spec.plane or not fix.local or fix.position is None or fix.similarity < .68 or fix.inlier < .42
            or math.dist(fix.position, stop.position) > ui.route_threshold(stop)):
        return 'stuck'
    floor = _floor(mesh, fix.position)
    return 'arrive' if floor is not None and abs(floor - spec.pos[2]) <= 1.25 else 'stuck'


def _river_return(ui, spec, reward, deadline):
    """PL20300: back out of the cliff notch before crossing to the upper bank."""
    from tasks.chest.indicator import chest_indicators
    from tasks.explore.minigames.cage_route import _clear_flight, _clear_pad, _floor, _samples, _stable_position
    from tasks.map.control.waypoint import Waypoint
    from tasks.map.route.navmesh import WATER_TAG

    plane = spec.plane
    if (spec.forbid_fly or spec.forbid_mount or not ui._has_nav_context() or deadline - time.monotonic() < 45.
            or ui.nav_fly_has_stamina is not False or plane not in ui._fly_plane_confirmed_set()
            or not ui.collectible_flight_enabled(plane) or not ui.nav_fly_allowed(plane)):
        return FAILED
    walk = ui.nav_walk(plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.vertex_y is None or mesh.tags is None:
        return FAILED
    here = _stable_position(ui, plane)
    if here is None or math.dist(here, (-47.85, 287.9)) > 1.25 or ui.is_mounted():
        return FAILED
    # The HUD read 18m on six frames. The 15.7m planar route goes
    # straight into the wall, then detours 94m through two water links.
    bank = (-45., 292.)
    y = _floor(mesh, bank)
    pad = (-64., 277.)
    top = _floor(mesh, pad)
    line = walk.line(here, bank)
    if (y is None or top is None or not 5. <= top - y <= 8. or abs(top - reward[2]) > .8
            or line.is_blocked or line.water or line.steep or not ui.nav_flight_clear_of_gates(plane, here, bank)
            or not _clear_pad(walk, bank, y) or not _clear_pad(walk, pad, top)):
        return FAILED
    # The character can be pressed 0.9m into a mesh cutout. Only allow
    # that initial margin, with one nearby dry layer on the way out.
    for point in (here, *_samples(here, bank, .4)):
        radius = 1.25 if math.dist(here, point) < 1.4 else 0.
        layers = mesh._bucket_candidates(point, radius)
        if not layers or any(mesh.tags[t] == WATER_TAG or abs(mesh.height(t, point) - y) > .7 for _, t in layers):
            return FAILED
    markers = chest_indicators(ui)
    if len(markers) != 1 or abs(markers[0].distance - math.dist((*here, y), reward)) > 2.:
        return FAILED

    def interrupted():
        return (time.monotonic() >= deadline or not ui.is_in_main() or ui.appear(POPUP_CONFIRM)
                or ui.is_field_combat() or ui.is_combo() or ui.is_auto_fighting() or enemy_bars(ui.device.image)
                or _protected(ui) or _close_plate(ui.device.image))

    if interrupted():
        return SKIP
    logger.info(f'T12 pl=20300: back away from the cliff at {here} towards the dry bank at {bank}')
    if not ui._mg_move_to(plane, (*bank, y), threshold=.75, speed='walk', allow_fly=False, timeout=8.):
        return FAILED
    here = _stable_position(ui, plane)
    if here is None or math.dist(here, bank) > 1.25 or ui.is_mounted() or not ui.nav_fly_allowed(plane):
        return FAILED
    floor = _floor(mesh, here)
    if (floor is None or abs(floor - y) > .5 or ui.nav_gate_at(plane, here)
            or ui._nav_target_has_roof(plane, here, height=floor)):
        return FAILED
    ui.nav_height_set(floor, here)
    if (not _clear_flight(ui, plane, mesh, here, pad, top)
            or not ui._should_fly_shortcut(here, pad, [pad], walk=walk, height=top)
            or deadline - time.monotonic() < 30. or interrupted()):
        return FAILED
    logger.info(f'T12 pl=20300: returning to the upper bank from {here}, y={floor:.1f} to {pad}, y={top:.1f}')
    wp = Waypoint(pad, threshold=1.8, height=top, precise=True, timeout=23., expected_end=[interrupted])
    if ui._goto_fly(wp, end=True) != ['arrive']:
        return FAILED
    here = _stable_position(ui, plane)
    if here is None or math.dist(here, pad) > 3. or ui.is_mounted():
        return FAILED
    line = walk.line(here, reward[:2])
    if (line.is_blocked or line.water or line.steep or not ui.nav_flight_clear_of_gates(plane, here, reward[:2])
            or not mesh.reaches(here, reward[:2], radius=1.4, heights=(top, reward[2]))):
        return FAILED
    for point in (here, *_samples(here, reward[:2], .5)):
        floor = _floor(mesh, point)
        if floor is None or abs(floor - reward[2]) > 1.25:
            return FAILED
    if interrupted():
        return SKIP
    # Only recover the walk. The normal observation and chest interaction
    # must still verify the reward on the next pass.
    ui._mg_move_to(plane, reward, threshold=1.4, speed='walk', allow_fly=False, timeout=8.)
    here = _stable_position(ui, plane)
    if here is None or math.dist(here, reward[:2]) > 1.8 or ui.is_mounted():
        return FAILED
    return 'reentered'


def _ledge_return(ui, spec, reward, deadline):
    """PL10314: recover only a verified post-fight displacement below the chest plateau."""
    from tasks.chest.indicator import chest_indicators, indicator_position
    from tasks.explore.minigames.cage_route import _clear_flight, _clear_pad, _floor, _stable_position
    from tasks.map.control.waypoint import Waypoint
    from tasks.map.keywords import WorldInteraction_23
    from tasks.map.route.navmesh import WATER_TAG

    plane = spec.plane
    if (spec.id != 10314 or spec.type != 12 or plane != 100000 or game_lang() != 'cn'
            or spec.forbid_mount or spec.forbid_fly or not ui._has_nav_context()
            or ui.nav_fly_has_stamina is not False or plane not in ui._fly_plane_confirmed_set()
            or not ui.collectible_flight_enabled(plane) or not ui.nav_fly_allowed(plane)
            or deadline - time.monotonic() < 45.):
        return FAILED
    walk = ui.nav_walk(plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.vertex_y is None or mesh.tags is None:
        return FAILED

    def interrupted():
        return (time.monotonic() >= deadline or not ui.is_in_main() or ui.appear(POPUP_CONFIRM)
                or ui._mg_is_challenge_hud() or ui.is_field_combat() or ui.is_auto_fighting()
                or ui.is_combo() or enemy_bars(ui.device.image) or _protected(ui) or _close_plate(ui.device.image))

    origin = _stable_position(ui, plane)
    if (origin is None or math.dist(origin, (-210.69, 388.29)) > .65 or ui.is_mounted()
            or ui.nav_gate_at(plane, origin) or interrupted() or ui.interact_rows(CHEST_INTERACTIONS)):
        return FAILED
    # The fight ended 1.57m outside the walk mesh. The usual 4.5m
    # neighbourhood includes a 145m valley and an unrelated 165m slope.
    # Only use a single nearby dry layer, corroborated by the chest range.
    nearby = mesh._bucket_candidates(origin, 2.)
    if not nearby or any(mesh.tags[t] == WATER_TAG for _, t in nearby):
        return FAILED
    heights = [float(mesh.height(t, mesh._nearest_point(t, origin))) for _, t in nearby]
    floor = min(heights)
    if (max(heights) - floor > .5 or abs(floor - 160.85) > .6
            or ui._nav_target_has_roof(plane, origin, height=floor)):
        return FAILED
    pad = spec.pos[:2]
    top = _floor(mesh, pad)
    if (top is None or abs(top - reward[2]) > 1. or not _clear_pad(walk, pad, top)
            or not _dry_camp_step(ui, spec, walk, (pad, top), reward)
            or not ui.nav_flight_clear_of_gates(plane, origin, pad)):
        return FAILED
    # At 21:16:47 the 1057m quest marker obscured part of the 27m
    # chest icon. Turn to separate them, keeping the normal template
    # threshold and rejecting any uncertain range or competing chest.
    if not ui.camera_set(bearing(origin, reward), threshold=12, trials=4):
        return FAILED
    previous = None
    for _ in ui.loop(skip_first=False, timeout=6.):
        if interrupted() or ui.is_mounted() or ui.is_flying():
            return FAILED
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (not fix.local or fix.plane != plane or fix.position is None or fix.camera is None
                or fix.similarity < .68 or fix.inlier < .42 or math.dist(origin, fix.position) > .35):
            return FAILED
        markers = chest_indicators(ui)
        if len(markers) != 1 or markers[0].side:
            return FAILED
        marker = markers[0]
        predicted = indicator_position(marker, fix.position, fix.camera)
        if (not predicted or math.dist(predicted, reward[:2]) > 4.
                or abs(math.dist((*fix.position, floor), reward) - marker.distance) > .65):
            return FAILED
        sample = ui.device.image[120:540:8, 240:1060:8].tobytes()
        if previous is not None and previous[2] == sample:
            continue
        if (previous is not None and math.dist(previous[0], marker.point) <= 8.
                and previous[1] == marker.distance):
            break
        previous = marker.point, marker.distance, sample
    else:
        return FAILED
    here = fix.position
    if interrupted() or deadline - time.monotonic() < 30. or not ui.nav_fly_allowed(plane):
        return FAILED
    ui.nav_height_set(floor, here)
    try:
        if (not _clear_flight(ui, plane, mesh, here, pad, top)
                or not ui._should_fly_shortcut(here, pad, None, walk=walk, height=top)
                or interrupted()):
            return FAILED
        logger.info(f'T12 pl=10314: verified chest {marker.distance}m away, returning via {pad}, y={top:.1f}')
        wp = Waypoint(pad, threshold=1.6, height=top, precise=True, timeout=22., expected_end=[interrupted])
        if ui._goto_fly(wp, end=True) != ['arrive']:
            return FAILED
    finally:
        # A nearby triangle was a takeoff estimate only.
        if ui.nav_height_at == here and ui.nav_height == floor:
            ui.nav_height_set(None, None)
    landed = _camp_ground(ui, spec, mesh)
    if (not landed or math.dist(landed[0], pad) > 2.25 or not _dry_camp_step(ui, spec, walk, landed, reward)
            or interrupted()):
        return FAILED
    ui._mg_move_to(plane, reward, threshold=1.35, speed='walk', allow_fly=False, timeout=8.)
    previous = None
    for _ in ui.loop(skip_first=False, timeout=5.):
        if interrupted() or ui.is_mounted() or ui.is_flying():
            return FAILED
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (not fix.local or fix.plane != plane or fix.position is None or fix.similarity < .68 or fix.inlier < .42
                or math.dist(fix.position, reward[:2]) > 1.8):
            return FAILED
        y = _floor(mesh, fix.position)
        if y is None or abs(y - reward[2]) > 1.:
            return FAILED
        rows = ui.interact_rows(CHEST_INTERACTIONS)
        if (len(rows) != 1 or rows[0].matched_keyword != WorldInteraction_23
                or rows[0].ocr_text != WorldInteraction_23.cn
                or not 775 <= rows[0].center[0] <= 915 or abs(rows[0].center[1] - 364) > 10):
            return FAILED
        sample = ui.device.image[120:540:8, 240:1060:8].tobytes()
        if previous is not None and previous[2] == sample:
            continue
        if (previous is not None and math.dist(previous[0], fix.position) <= .3
                and math.dist(previous[1], rows[0].center) <= 6. and not interrupted()):
            if ui.interact_until_gone(CHEST_INTERACTIONS, wait=1., taps=1, settle=.6):
                ui.chest_count += 1
                return DONE
            return FAILED
        previous = fix.position, rows[0].center, sample
    return FAILED


class _CampBoundary(Exception):
    """Interrupt FieldCombat before another input in the neighbouring territory."""


def _camp_fight(ui, spec, guard, timeout):
    """Keep PL20286's encounter at group 6418, away from the adjacent level 70 boss."""
    from tasks.combat.boss_catch import boss_active_layer_ratio, boss_hp_ratio

    if spec.type == 12 and game_lang() == 'cn':
        from tasks.explore.minigames.camp_roster import camp_roster

        roster = camp_roster(spec)
        if roster is None or not roster.fights:
            # Several species have no card icon on their nameplates.
            # A nearby battle alone cannot identify one of them as a guard.
            logger.info(f'T12 pl={spec.id}: cannot attribute combat to this group, leaving')
            return 'avoid'
    if spec.id != 20286 or spec.type != 12 or game_lang() != 'cn':
        return ui.field_fight(provoke=False, timeout=timeout, shiny_action='abort')
    group = spec.objects_by_spawner(99010, 99016)
    if (spec.plane != 101000 or len(group) != 1 or group[0].expand_id != 6418
            or not ui.is_in_main() or ui.is_mounted() or ui.is_flying() or ui.appear(POPUP_CONFIRM)):
        return FAILED
    if _protected(ui) or _close_plate(ui.device.image):
        return 'avoid'

    def inside(image, fix):
        # The territory message first appeared at (727.5, 13.7), 14.7 m
        # from the guards. The boss later followed back to within 7.2 m.
        return (fix.plane == spec.plane and fix.local and fix.position is not None
                and fix.similarity >= .68 and fix.inlier >= .42 and math.dist(fix.position, guard[:2]) <= 12.
                and boss_hp_ratio(image) is None and boss_active_layer_ratio(image) is None)

    if not inside(ui.device.image, ui.minimap.update(ui.device.image, rotation=False)):
        return FAILED
    previous = getattr(ui.minimap, 'observer', None)

    def observe(image, fix):
        if previous is not None:
            previous(image, fix)
        if not inside(image, fix):
            # 12-16 22:45:29: left 12 s in with the group's Lv.63 elite in view; say which check fired
            distance = None if fix.position is None else round(math.dist(fix.position, guard[:2]), 1)
            raise _CampBoundary(f'{distance} m from the guards, local={fix.local}, boss bar={boss_hp_ratio(image)}, '
                                f'boss layer={boss_active_layer_ratio(image)}')

    # FieldWorldGuard refreshes the minimap before acting. Keep its special
    # kibo census, plate checks and normal field combat cleanup in force.
    from tasks.explore.minigames.camp_boundary import CampPursuit, PursuitStopped

    previous_pursuit = getattr(ui, '_mg_camp_pursuit', None)
    ui._mg_camp_pursuit = CampPursuit(spec, guard)
    ui.minimap.observer = observe
    try:
        return ui.field_fight(provoke=False, timeout=timeout, shiny_action='abort')
    except PursuitStopped as exc:
        ui.device.screenshot_interval_set()
        logger.info(f'T12 pl=20286: leaving the encounter, {exc}')
        return exc.result
    except _CampBoundary as exc:
        ui.device.screenshot_interval_set()
        logger.info(f'T12 pl=20286: lost the guard position or saw a neighbouring boss ({exc}), leaving the encounter')
        return FAILED
    finally:
        ui.minimap.observer = previous
        ui._mg_camp_pursuit = previous_pursuit


def clear_camp(ui, spec):
    if spec.type == 3 and game_lang() == 'cn':
        from tasks.explore.minigames.challenge_plates import challenge_gate

        with challenge_gate(ui, spec):
            return _clear_camp(ui, spec)
    return _clear_camp(ui, spec)


def _clear_camp(ui, spec):
    guards = _guards(spec)
    chests = spec.objects_by_spawner(50030)
    if not guards or len(chests) != 1:
        return FAILED
    reward = spec.object_world_pos(chests[0])
    waves = len(guards) if spec.type == 3 else 0
    interval = float(spec.parsed_params().get('waveIntervals', 0))
    checking_lid = False
    roster = None
    if spec.type == 12 and game_lang() == 'cn':
        from tasks.explore.minigames.camp_roster import camp_roster

        roster = camp_roster(spec)
    if (spec.id == 20307 and spec.type == 12 and spec.plane == 101000 and game_lang() == 'cn'
            and len(guards) == 1 and not spec.is_three_star):
        from tasks.explore.minigames.camp_chest import prepare_camp_arrival

        outcome = prepare_camp_arrival(ui, spec, reward, catchable=roster is not None and roster.catchable)
        if outcome == 'combat':
            checking_lid = True
        elif outcome is not None:
            return outcome
    else:
        ui._mg_dismount()
    # PL10096 and PL20122 were still at 2/3 after 100 s. A nearby
    # elite at PL20323 cannot be attributed to the group by elapsed time.
    deadline = time.monotonic() + (300 if waves else 180)
    if roster is not None and roster.catchable and not checking_lid:
        from tasks.explore.minigames import camp_catch

        outcome = None
        if camp_catch.CATCH_GUARDS:
            # 星结 of the guards (camp_catch.py), off since 12-15 08:50: 0.4-0.7 % rates at Lv.57-68
            outcome = camp_catch.catch_camp_guards(ui, spec, roster, reward, guards[0],
                                                   time.monotonic() + CATCH_SECONDS)
        elif roster.passive:
            # Passive wild kibo guard the chest: defeat them under the special-kibo and tag checks (camp_defeat.py).
            # PL20286's chasing bat keeps the bounded fight below.
            from tasks.explore.minigames.camp_defeat import defeat_camp_guards

            outcome = defeat_camp_guards(ui, spec, roster, reward, guards[0], time.monotonic() + CATCH_SECONDS)
        if outcome is not None:
            return outcome
        deadline = time.monotonic() + 180
    checked = set()
    fights = 0
    last_win = False
    wave_attempts = {}
    missing_fixes = 0
    wave_seen = False
    rescanned = set()
    highest_wave = 0
    visited_core = False
    returned = False
    rechecked = False
    stepped_away = False
    checked_anchor = False
    visited_anchor = False
    probed = False
    offset = _offset_camp(spec, reward, guards[0])
    arrival = _arrival_bars(ui, spec, reward)
    chest_seen = False
    # PL20282 finished its last step onto the unlocked chest just as the
    # 180s expired. Allow one last observation after a return walk, without
    # starting another fight, camera search or approach beyond the deadline.
    while returned or time.monotonic() < deadline:
        opening = bool(waves and not fights and not checked)
        if opening and spec.id in (20126, 20128) and game_lang() == 'cn':
            state, cleared = _observe(ui, waves, opening, arrival, spec)
        else:
            state, cleared = _observe(ui, waves, opening, arrival)
        arrival = False
        if chest_seen and state == SKIP:
            return _recheck_chest(ui, spec, reward, deadline)
        chest_seen = False
        progress = f', waves={cleared}/{waves}' if cleared is not None else ''
        logger.info(f'T{spec.type:02d} pl={spec.id}: {state}{progress}')
        if state in (FAILED, SKIP):
            return state
        if checking_lid and not fights and state != 'combat':
            return FAILED
        if time.monotonic() >= deadline:
            if (not returned or state != 'quiet' or not ui.is_in_main() or ui.appear(POPUP_CONFIRM)
                    or ui.is_field_combat() or _protected(ui) or _close_plate(ui.device.image)
                    or (waves and cleared is not None and cleared < waves)):
                return FAILED
            here = _position(ui)
            if (here is None or math.dist(here, reward[:2]) > 1.8
                    or math.dist(here, spec.pos[:2]) > spec.range
                    or len(ui.interact_rows(CHEST_INTERACTIONS)) != 1):
                return FAILED
            if ui.interact_until_gone(CHEST_INTERACTIONS, wait=1., taps=1, settle=.6):
                ui.chest_count += 1
                return DONE
            return FAILED
        if waves:
            if cleared is not None:
                wave_seen = True
            if not ui.is_in_main() or ui.appear(POPUP_CONFIRM):
                return FAILED
            # PL10096: the previous encounter can displace the player by
            # 30 m. Refresh the position before checking the local kibo
            # census, even if the wave HUD and combat indicator both agree.
            here = _purification_position(ui, spec)
            if _protected(ui) or _close_plate(ui.device.image):
                return SKIP
            if here is None:
                # The first fix after a cut-in can be a global match. Do
                # not act on it. Reacquire the objective as well as the map.
                missing_fixes += 1
                logger.info(f'T03 pl={spec.id}: no local position within the purification area ({missing_fixes}/2)')
                if missing_fixes < 2:
                    continue
                return FAILED
            missing_fixes = 0
            if cleared is not None:
                if cleared < highest_wave:
                    logger.warning(f'T03 pl={spec.id}: wave counter regressed {highest_wave} -> {cleared}')
                    return FAILED
                highest_wave = cleared
        if state == 'combat':
            # PL20122 took two distinct encounters at 0/3 alone. Do not spend
            # later waves' retries on an early wave, or re-enter on stale evidence.
            if waves:
                if cleared is None or cleared >= waves or wave_attempts.get(cleared, 0) >= 2:
                    return FAILED
                # PL20126 reached the last group at 2/3 with 30 s left
                # for its second encounter. Allow that existing attempt
                # to finish, plus a short return to the chest. Require
                # observed progress from an earlier wave in this run.
                if (spec.id == 20126 and game_lang() == 'cn' and waves == 3 and cleared == 2
                        and wave_attempts.get(2) == 1 and (0 in wave_attempts or 1 in wave_attempts)
                        and 1. <= deadline - time.monotonic() < 60.):
                    deadline += 90.
                    logger.info('T03 pl=20126: allowing the final wave and chest return to finish at 2/3')
                wave_attempts[cleared] = wave_attempts.get(cleared, 0) + 1
            elif fights >= 2:
                return FAILED
            remaining = deadline - time.monotonic()
            if remaining < 1:
                return FAILED
            fights += 1
            returned = False
            # No lock-on or speculative attack in an empty camp. FieldCombat rechecks special
            # kibo, plates and boss names during the fight and owns all combat actions.
            if waves:
                # Limit the movement check to this verified T03 fight. World
                # navigation and all other battle types use the default path.
                ui._mg_purification = spec
                try:
                    if spec.id == 20127 and game_lang() == 'cn':
                        from tasks.explore.minigames.purification_bank import fight_on_bank

                        result = fight_on_bank(ui, spec, min(100, remaining),
                                               review=cleared == 0 and wave_attempts[cleared] == 1)
                    else:
                        result = ui.field_fight(provoke=False, timeout=min(100, remaining), shiny_action='abort')
                finally:
                    ui._mg_purification = None
            else:
                result = _camp_fight(ui, spec, guards[0], min(100, remaining))
            if result in FIELD_REFUSED:
                return SKIP
            if result not in ('win', 'none', 'timeout'):
                return FAILED
            last_win = result == 'win'
            # PL20126: field_fight returned win at 1/3. Re-read the goal after the spawn gap.
            if result != 'timeout' and interval:
                ui._mg_settle(interval + 0.5)
            continue

        if not waves:
            here = _position(ui)
        if here is None or math.dist(here, spec.pos[:2]) > spec.range:
            return FAILED
        if spec.id == 20286 and spec.type == 12 and game_lang() == 'cn':
            from tasks.explore.minigames.camp_bank import quiet_bank_visit

            outcome = quiet_bank_visit(ui, spec, here, reward, deadline, after_fight=bool(fights))
            if outcome == 'combat':
                checking_lid = True
                continue
            return outcome
        if offset and not fights and not visited_anchor and math.dist(here, spec.pos[:2]) <= 1.4:
            visited_anchor = _offset_visit(ui, spec, spec.pos)
        if waves and not fights and cleared is None and not visited_core:
            # PL20129's route marker is 11.2 m away from the core of the
            # purification field. Check the actual trigger before visiting guards.
            cores = spec.objects_by_tag('core')
            if len(cores) != 1 or cores[0].spawner != 6021280:
                return FAILED
            core = spec.object_world_pos(cores[0])
            visited_core = True
            if 2.5 < math.dist(here, core[:2]) <= 20. and abs(core[2] - reward[2]) <= 2.:
                logger.info(f'T03 pl={spec.id}: recheck the purification objective at {core[:2]}')
                ui._mg_move_to(spec.plane, core, threshold=1.6, speed='walk', allow_fly=False, timeout=15.)
                continue
        incomplete = cleared is not None and cleared < waves
        if not incomplete and math.dist(here, reward[:2]) <= 1.8:
            if ui.interact_until_gone(CHEST_INTERACTIONS, wait=3., settle=0.6):
                ui.chest_count += 1
                return DONE
            # PL10254: combat began during the final 3s chest-row wait. The chest
            # was still sealed. Return to the ordinary two-frame guarded observation
            # instead of walking away from a fight or forcing a lock.
            if (spec.type == 12 and not rechecked and ui.is_in_main()
                    and (ui.is_field_combat() or ui.is_combo() or ui.is_auto_fighting())):
                rechecked = True
                continue
            # PL20283: a 7m walk to the guard dropped us 4.65m below the
            # chest. PL20313 and PL20291 reached the lid on the return leg.
            if (not fights and spec.type == 12 and spec.plane == 101000 and game_lang() == 'cn'
                    and not spec.is_three_star and len(guards) == 1
                    and ((spec.id == 20283 and not checked)
                         or (spec.id in (20307, 20313, 20290, 20291) and returned))):
                from tasks.explore.minigames.camp_chest import face_camp_chest

                outcome = face_camp_chest(ui, spec, here, reward, deadline)
                if outcome == 'combat':
                    # A bar exposed by the turn needs the ordinary independent
                    # observations. A transient bar must not send us downhill.
                    checking_lid = True
                    continue
                if outcome is not None:
                    return outcome

        # A first turn from 1.88 m did not expose the PL10168 marker. The later
        # return at 1.1 m did, so check the new view before exhausting this stop.
        if (not waves and not fights and not stepped_away and ui.is_in_main()
                and _t12_lid_blocks_view(ui, here, reward, guards[0])):
            if _protected(ui) or _close_plate(ui.device.image):
                return SKIP
            stepped_away = True
            checked.add(0)
            returned = False
            logger.info(f'T12 pl={spec.id}: stepping away from the closed chest towards the guard')
            ui._mg_move_to(spec.plane, guards[0], threshold=.85, speed='walk', allow_fly=False, timeout=5.)
            if not ui.is_in_main() or _protected(ui):
                return SKIP
            ui._mg_settle(1.)
            continue

        if offset and not fights and not checked_anchor and .9 < math.dist(here, spec.pos[:2]) <= 3.:
            # The route can arrive short and then turn straight towards the guard,
            # never crossing the actual map marker. Check it once and face the spawn.
            if not ui.is_in_main() or _protected(ui):
                return SKIP
            checked_anchor = True
            logger.info(f'T12 pl={spec.id}: checking the offset challenge marker from {here}')
            ui._mg_move_to(spec.plane, spec.pos, threshold=.75, speed='walk', allow_fly=False, timeout=6.)
            if not ui.is_in_main() or _protected(ui):
                return SKIP
            fix = _position(ui)
            if fix is None or math.dist(fix, spec.pos[:2]) > 3.:
                return FAILED
            if ui.is_field_combat() or ui.is_combo() or ui.is_auto_fighting() or _close_plate(ui.device.image):
                continue
            # A walk timeout can still leave us on the original approach. Use the
            # measured position for the view, then recheck before going to the guard.
            ui.camera_set(bearing(fix, guards[0]), threshold=20, trials=2)
            ui._mg_settle(1.)
            continue

        if incomplete or (not waves and not fights):
            # Face the actual spawn, then recheck the battle state. If out of range take
            # one short approach per group. No flight into a different layer (PL10047).
            index = cleared if incomplete else 0
            if index not in checked:
                checked.add(index)
                point = _wave_approach(ui, spec, guards[index], reward, here) if waves else guards[index]
                if point is None or (abs(point[2] - reward[2]) > 4. and not _sloped_camp(ui, spec, point, reward)):
                    return FAILED
                if not ui.is_in_main() or _protected(ui):
                    return SKIP
                if math.dist(here, point[:2]) > 3.:
                    # PL10096 at 2/3: the preceding fight left us 30.9m from
                    # wave three. A 12s walk at 1.3m/s covers only half that gap.
                    far = waves and math.dist(here, point[:2]) > 14.
                    ui._mg_move_to(spec.plane, point, threshold=2.5, speed='run' if far else 'walk',
                                   allow_fly=False, timeout=18. if far else 12.)
                elif math.dist(here, point[:2]) > 0.5:
                    ui.camera_set(bearing(here, point), threshold=25, trials=2)
                ui._mg_settle(max(1., interval))
                continue
            if incomplete:
                # The grey field can hide a new group when the camera is inside
                # a wall. A new angle permits observation only, never a blind attack.
                if index not in rescanned:
                    rescanned.add(index)
                    fix = ui.minimap.update(ui.device.image, rotation=False)
                    if (fix.position is not None and getattr(fix, 'camera', None) is not None
                            and fix.similarity >= .68 and fix.inlier >= .42
                            and math.dist(fix.position, guards[index][:2]) <= 5.):
                        logger.info(f'T03 pl={spec.id}: recheck quiet wave {index + 1} from another angle')
                        ui.camera_set((fix.camera + 120.) % 360., threshold=20, trials=2)
                        ui._mg_settle(interval + .5)
                        continue
                return FAILED

        if (spec.id == 20301 and spec.type == 12 and spec.plane == 101000 and game_lang() == 'cn'
                and not returned and not fights and 0 in checked and not stepped_away
                and _beside_ledge_guard(here, guards[0], spec.pos)
                and deadline - time.monotonic() > 35.):
            return _quiet_reentry(ui, spec, here, reward, at_guard=True)
        if returned:
            if (spec.id == 20316 and spec.type == 12 and game_lang() == 'cn'
                    and not fights and 0 in checked and not stepped_away):
                from tasks.chest.indicator import chest_indicators
                from tasks.explore.minigames.camp_perch import ORIGIN, claim_perch

                if math.dist(here, ORIGIN) <= .35 and chest_indicators(ui):
                    return claim_perch(ui, spec, here, reward, deadline)
            # PL20120: no wave objective on either visit to the core and no
            # chest at the reward slot. Only a verified completion tick can
            # close this case. Never reuse the check in a lull between waves.
            quiet_purification = (waves and not wave_seen and not fights and visited_core
                                  and math.dist(here, reward[:2]) <= 1.8
                                  and not ui._mg_is_challenge_hud() and not ui.interact_rows(CHEST_INTERACTIONS))
            # PL10257: even at 0.70 m from the reward the tent only projects
            # 11 px from the arrow. A confirmed visit to the offset anchor
            # and an empty reward site permit a single on-foot tick check.
            if ((not waves or quiet_purification) and not fights and not stepped_away and not probed
                    and (not offset or visited_anchor)
                    and spec.plane in (100000, 101000) and deadline - time.monotonic() > 52.):
                probed = True
                outcome = _quiet_reentry(ui, spec, here, reward)
                if outcome == 'reentered':
                    continue
                return outcome
            return FAILED
        returned = True
        # T03 core 6021280 triggers by proximity (interaction 1007). Return directly to
        # the tagged golden chest. Unrelated 调查/开启 rows and distant loot do not count.
        if not ui.is_in_main() or _protected(ui):
            return SKIP
        if (not waves and abs(guards[0][2] - reward[2]) > 4. and math.dist(here, reward[:2]) > 14.
                and not _sloped_camp(ui, spec, here, reward)):
            return FAILED
        if offset and not fights and math.dist(here, reward[:2]) <= 1.4:
            # PL10257: a goto at 0.70 m would do nothing. Look back at the
            # approach before the last observation, without provoking anything.
            ui.camera_set(bearing(here, spec.pos), threshold=20, trials=2)
            ui._mg_settle(1.)
            continue
        if (spec.id == 10314 and spec.type == 12 and spec.plane == 100000 and last_win and game_lang() == 'cn'
                and math.dist(here, (-210.69, 388.29)) <= .65):
            return _ledge_return(ui, spec, reward, deadline)
        if (spec.id == 20300 and spec.type == 12 and spec.plane == 101000 and last_win and game_lang() == 'cn'
                and math.dist(here, (-47.85, 287.9)) <= 1.25):
            outcome = _river_return(ui, spec, reward, deadline)
            if outcome != 'reentered':
                return outcome
        else:
            ui._mg_move_to(spec.plane, reward, threshold=1.4, allow_fly=False, timeout=20.)
        if ui.is_in_main() and not ui.is_field_combat():
            if ui.appear(POPUP_CONFIRM):
                return FAILED
            if _protected(ui) or _close_plate(ui.device.image):
                return SKIP
            # PL20284: the row was already readable at 1.37m. A turn
            # introduced a sparkling effect that resembled a wild nameplate.
            # Keep the view and recheck all guards on the normal next pass.
            if not waves and fights and _reward_in_view(ui, spec, reward):
                chest_seen = (last_win and spec.type == 12 and spec.id == 20294 and not spec.is_three_star
                              and spec.plane == 101000 and game_lang() == 'cn')
                continue
            ui._mg_face_nearby(reward)
    return FAILED
