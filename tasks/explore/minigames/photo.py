"""Plan relative drags for a selected 寻觅潜影 camera on the 1280×720 viewfinder."""

import math

import cv2
import numpy as np

from assets.explore.asset import MG_PHOTO_RIVER_CRATE
from module.base.button import get_button
from module.base.lang import game_lang

# Absolute offsets from the selected view. The runner checks the actual framing
# before touching the shutter, including on the opening frame.
_GRID = (
    (0, 0), (-100, 55), (0, 55), (100, 55), (100, 0), (-100, 0),
    (-100, -55), (0, -55), (100, -55),
)
_LOW = ((195, -35), (195, 40), (195, 100), (100, 100), (0, 100), (-100, 100),
        (-195, 100), (-195, 40), (-195, -35))


def camera_order(spec, valid, total):
    """Try a much closer view of a crate at the same elevation angle, retaining the original views."""
    cameras = spec.objects_by_tag('1')
    targets = spec.objects_by_tag('2')
    if (len(cameras) != total or len(valid) != 1 or not 1 <= valid[0] <= total
            or len(targets) != 1 or targets[0].spawner != 30050):
        return valid
    target = spec.object_world_pos(targets[0])

    def geometry(cam):
        pos = spec.object_world_pos(cam)
        tilt = math.degrees(math.atan2(pos[2] - target[2], math.dist(pos[:2], target[:2])))
        return math.dist(pos, target), tilt

    # PL20248 camera 03 points south across the plaza. Camera 02 actually sees
    # the riverside crate, 16.6 m from it at 25°, versus 29.4 m at 25°.
    distance, angle = geometry(cameras[valid[0] - 1])
    alternatives = []
    for i, cam in enumerate(cameras, 1):
        if i not in valid and cam.spawner == 18060:
            length, tilt = geometry(cam)
            if length < 0.65 * distance and abs(tilt - angle) < 3.:
                alternatives.append(i)
    return [*alternatives, *valid] if len(alternatives) == 1 else valid


def _braced_crate(image):
    """A shaded crate with a diagonal brace separating two dark openings (PL20248 view 02)."""
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    _, _, stats, _ = cv2.connectedComponentsWithStats((gray < 40).astype(np.uint8))
    hits = []
    for x, y, w, h, area in stats[1:].tolist():
        if not (32 <= x <= 1000 and 195 <= y <= 645 and 7 <= w <= 13 and 5 <= h <= w and area >= w * h * .30):
            continue
        # The second triangular shadow is smaller and starts just above the lower left notch.
        right = gray[y:y + h, x + round(.8 * w):x + round(1.35 * w)]
        if (right < 40).mean() < .18:
            continue
        cap = image[y - round(.72 * w):y - 1, x - 1:x + round(1.4 * w)]
        sides = gray[y:y + h, [x - 1, x + round(1.4 * w)]]
        r, g, b = cap.mean(axis=(0, 1))
        if min(r, g) < 80 or g - b < 10 or abs(r - g) > 22 or sides.mean() < 65:
            continue
        # A continuous light diagonal, rather than a single black rectangle or foliage.
        diagonal = [gray[y + j, x + round(w * .50) + j] for j in range(min(h - 1, 5))]
        if min(diagonal) >= 65:
            hits.append((x + w * .67, y + h * .12))
    return hits[0] if len(hits) == 1 else None


def _alert(image):
    """The small red exclamation point moves with the hidden crate, below the heading."""
    r, g, b = cv2.split(image[190:630, :1020].astype(np.int16))
    mask = ((r > 169) & (r - g > 80) & (r - b > 75) & (g < 134)).astype(np.uint8)
    # The viewfinder bracket sometimes cuts across the gap above the dot.
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((10, 2), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    hits = []
    for x, y, w, h, area in stats[1:]:
        if 4 <= w <= 15 and 18 <= h <= 46 and 2 <= h / w <= 5 and area > 0.30 * h * w:
            hits.append((x + w / 2, 190 + y + h * 1.65))
    return hits[0] if len(hits) == 1 else None


def _shaded_crate(image):
    """A pale or partly occluded alert is only a clue. Verify the crate under it."""
    r, g, b = cv2.split(image[195:635, :1020].astype(np.int16))
    mask = ((r > 120) & (r - g > 46) & (r - b > 55) & (g < 150)).astype(np.uint8)
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    hits = []
    for x, y, w, h, area in stats[1:].tolist():
        if not (2 <= w <= 11 and 5 <= h <= 25 and 1.15 <= h / w <= 6 and area >= 0.50 * w * h):
            continue
        if not 45 <= x < 975:
            continue
        # PL20245 has a 15 px crate in shade. PL20247 has a 28 px crate with
        # the alert partly obscured by the viewfinder. Check both apparent sizes.
        cx = x + w // 2
        for width, drop in ((15, 15), (28, 35)):
            cy = 195 + round(y + h / 2) + drop
            half = width // 2
            region = gray[cy - half:cy + half, cx - half:cx + half]
            floor = gray[cy + half:cy + width, cx - half:cx + half]
            cap = region[:width // 4]
            face = region[width // 4:3 * width // 4]
            if cap.mean() < 85 or face.mean() > 78 or (face < 40).sum() < 8:
                continue
            if cap.mean() - face.mean() >= 27 and floor.mean() - face.mean() >= 25:
                hits.append((cx, cy, width))
    return hits[0] if len(hits) == 1 else None


def _crate(image):
    """Look for the two dark openings of the small wood-coloured moving target."""
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    _, _, stats, centres = cv2.connectedComponentsWithStats((gray < 64).astype(np.uint8))
    hits = []
    for (_, _, w, h, area), (cx, cy) in zip(stats[1:].tolist(), centres[1:]):
        if not (4 <= w <= 20 and 3 <= h <= w < 2 * h and area >= 0.45 * w * h):
            continue
        x, y = round(cx), round(cy)
        if not (40 <= x < 1010 and 192 < y < 665):
            continue
        # A sunflower centre in the plaza (PL20248) matched the wood colour and
        # the notch but its darkest pixel was 48. True crate openings reach 14–19.
        if gray[y - h:y + h, x - w:x + w].min() >= 40:
            continue
        # A smaller notch diagonally down and left of the largest opening,
        # and a warm wooden surround. Branches or sunflowers alone fail one of these.
        notch = gray[y + 1:y + round(1.1 * w), x - round(1.6 * w):x - round(0.5 * w)]
        if np.mean(notch < 85) < 0.05:
            continue
        patch = image[y - round(1.7 * w):y + w, x - round(1.7 * w):x + round(1.1 * w)]
        r, g, b = cv2.split(patch.astype(np.int16))
        wood = (r - g > 10) & (g - b > 8) & (r > 110) & (g > 75) & (b > 45)
        if wood.mean() >= 0.65:
            hits.append((x - w / 3, y - w / 3))
    return hits[0] if len(hits) == 1 else None


def _chick(image):
    """62053: the rounded lime-green chick can start partly below the controls."""
    hsv = cv2.cvtColor(image, cv2.COLOR_RGB2HSV)
    mask = cv2.inRange(hsv, (31, 104, 161), (46, 225, 249))
    _, _, stats, centres = cv2.connectedComponentsWithStats(mask)
    hits = [(x, y) for (_, _, w, h, area), (x, y) in zip(stats[1:], centres[1:])
            if 40 <= w <= 115 and 27 <= h <= 94 and 1 <= w / h < 2
            and area > 0.52 * w * h and y > 190 and x < 1010]
    return hits[0] if len(hits) == 1 else None


def _river_crate(image):
    """Recheck the dark openings separated by the wooden brace across lighting changes."""
    # PL20248 camera 02 scored .970/.910 at night but only .833/.773 at dawn
    # before/after a drag. A .76 match alone also occurs on unrelated grass.
    hit = get_button(MG_PHOTO_RIVER_CRATE).match(image, similarity=.72)
    if not hit:
        return None
    x1, y1, x2, y2 = hit.area
    face = cv2.cvtColor(image[y1:y2, x1:x2], cv2.COLOR_RGB2GRAY)
    if face.shape != (19, 18):
        return None
    left = face[8:11, 4:7]
    right = face[8:12, 10:14]
    diagonal = face[8:13, 8:13].diagonal()
    if ((left < 32).sum() < 6 or (right < 32).sum() < 4
            or np.median(diagonal) < 38 or face[:4, 3:15].mean() < 50):
        return None
    return (x1 + x2) / 2., (y1 + y2) / 2.


def _offset(spec, image):
    targets = spec.objects_by_tag('2')
    if not targets or getattr(image, 'shape', ()) != (720, 1280, 3):
        return None
    if targets[0].spawner == 30050:
        subject = _alert(image)
        sx, sy = 1.55, 2.55
        if subject is None:
            # PL20248, camera 2: dragging (-100,55) moves the 18px crate
            # from (645,491) to (721,402). The far views have a different zoom.
            subject = _river_crate(image)
            sx, sy = .76, 1.62
        if subject is None:
            subject = _braced_crate(image)
            sx, sy = 1.35, 2.62
        if subject is None:
            # 20245: (-100, 55) moved the crate from (454,575) to (589,431).
            subject = _crate(image)
            sx, sy = 1.35, 2.62
        if subject is None:
            shaded = _shaded_crate(image)
            if shaded:
                subject = shaded[:2]
                if shaded[2] == 28:
                    sx, sy = 1.55, 2.55
    elif targets[0].spawner == 6040020:
        # 62053 camera 4: (419,687) to (556,507) under that same drag.
        subject = _chick(image)
        sx, sy = 1.37, 3.27
    else:
        return None
    if subject:
        x, y = subject
        return round((x - 640) / sx), round((y - 360) / sy)
    return None


def photo_pan_steps(spec, image, *, latest=None, supplemental=False):
    """The exclamation mark can appear mid-pan. Insert bounded corrections, then resume the scan."""
    if supplemental:
        # A second look in the closer camera can recover a missed opening match.
        # Once the subject is visible, correct only a decreasing residual.
        yield (0, 0)
        first = _offset(spec, image)
        dx, dy = first or _GRID[1]
        if max(abs(dx), abs(dy)) < 5 or abs(dx) > 350 or abs(dy) > 180:
            return
        yield dx, dy
        delta = _offset(spec, latest()) if latest else None
        if not delta or max(map(abs, delta)) < 5:
            return
        if first and max(map(abs, delta)) >= max(map(abs, first)):
            return
        if abs(dx + delta[0]) <= 350 and abs(dy + delta[1]) <= 180:
            yield delta
        return
    current = (0, 0)
    visited = set()
    corrections = 0
    for target in (*_GRID, *_LOW):
        if target in visited:
            continue
        yield target[0] - current[0], target[1] - current[1]
        visited.add(target)
        current = target
        if corrections >= 4:
            continue
        if target != (0, 0):
            if latest is None:
                continue
            image = latest()
        delta = _offset(spec, image)
        if not delta or max(map(abs, delta)) < 5:
            continue
        x, y = current[0] + delta[0], current[1] + delta[1]
        if (x, y) in visited or abs(x) > 350 or abs(y) > 180:
            continue
        yield delta
        corrections += 1
        visited.add((x, y))
        current = x, y


def _floors(mesh, point):
    from tasks.map.route.navmesh import WATER_TAG

    return [float(mesh.height(t, point)) for t in mesh.candidates(point, radius=.35)
            if mesh.tags[t] != WATER_TAG and mesh.contains(t, point)]


def _platform_beam(image):
    """Find the bright vertical centre of the blue pillar on the moving flower."""
    if getattr(image, 'shape', ()) != (720, 1280, 3):
        return None
    r, g, b = cv2.split(image[285:565, 440:825].astype(np.int16))
    glow = ((b >= 222) & (b - r >= 55) & (b - g >= 17) & (g - r >= 23) & (g >= 134))
    mask = cv2.morphologyEx(glow.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((7, 3), np.uint8))
    _, _, stats, centres = cv2.connectedComponentsWithStats(mask)
    hits = []
    for (x, y, w, h, area), (cx, _) in zip(stats[1:].tolist(), centres[1:]):
        if not (16 <= w <= 54 and 46 <= h <= 194 and h >= 2.2 * w and .23 <= area / (w * h) <= .74):
            continue
        # PL10148: after three steps the upper plume merged into the shaft,
        # raising its measured height from 105 to 172 pixels.
        if h > 157 and (w > 46 or h < 3.5 * w or area > .5 * w * h):
            continue
        # A floating orb and skill icons lack the thin shaft reaching the ground.
        shaft = glow[y + h // 3:y + h, round(cx) - 6:round(cx) + 7]
        # PL10148 in daylight: the character hides the lower half of the shaft.
        # The remaining 46–70 pixels are narrower and still have a dense centre.
        if h < 75 and (w > 28 or not .42 <= area / (w * h) <= .68):
            continue
        if shaft.size and shaft.mean() > (.70 if h < 75 else .61) and 414 <= y + 285 + h <= 552:
            hits.append((round(cx) + 440, y + 285 + h))
    if hits:
        return hits[0] if len(hits) == 1 else None
    return _occluded_beam(image)


def _occluded_beam(image):
    """Find a narrow strip of blue light between the character and the dark petals."""
    # PL10148 08:52: only 7 px of the shaft were visible. Require a bright
    # centre with dark margins on both sides, not the broad glow above the flower.
    r, g, b = cv2.split(image[345:490, 500:780].astype(np.int16))
    glow = (b >= 201) & (b - r >= 92) & (b - g >= 45) & (g - r >= 31) & (g >= 119)
    mask = cv2.morphologyEx(glow.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((13, 2), np.uint8))
    _, _, stats, centres = cv2.connectedComponentsWithStats(mask)
    hits = []
    for (_, y, w, h, area), (cx, _) in zip(stats[1:].tolist(), centres[1:]):
        x = round(cx)
        if not (12 <= x < 268 and 12 <= w <= 29 and 55 <= h <= 119 and h > 2.4 * w
                and .28 <= area / (w * h) <= .74 and 400 <= 345 + y + h <= 470):
            continue
        centre = np.s_[y:y + h, x - 3:x + 4]
        margins = (np.s_[y:y + h, x - 12:x - 8], np.s_[y:y + h, x + 8:x + 12])
        if (glow[centre].mean() >= .5 and all(glow[side].mean() <= .17
                                              and b[centre].mean() - b[side].mean() >= 24 for side in margins)):
            hits.append((x + 500, y + 345 + h))
    return hits[0] if len(hits) == 1 else None


def _only_layer(mesh, point, height):
    layers = _floors(mesh, point)
    return bool(layers) and all(abs(h - height) < 1. for h in layers)


def on_platform(ui, spec, target, *, radius=1.8):
    """Check dry triangles containing the player, not the lowest one in a 6 m circle."""
    if not ui._has_nav_context():
        return False
    here = ui.minimap.position
    if here is None or math.dist(here, target[:2]) > radius:
        return False
    mesh = getattr(ui.nav_walk(spec.plane), 'mesh', None)
    return (mesh is not None and mesh.vertex_y is not None
            and _only_layer(mesh, here, target[2]) and _only_layer(mesh, target[:2], target[2]))


def _observe_platform_beam(ui, target, radius, *, allow_occluded=False, recovery_plane=None):
    """Wait for a stable pair of ground fixes, including two misses before a camera turn."""
    from assets.base.popup.asset import POPUP_CONFIRM
    from tasks.map.resource.resource import angle_diff

    previous = None
    for _ in ui.loop(skip_first=False, timeout=7. if recovery_plane is not None else 3.):
        if (not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat()
                or ui.is_mounted() or ui.is_flying()):
            break
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if recovery_plane is not None:
            if getattr(fix, 'plane', recovery_plane if fix.local else None) != recovery_plane:
                break
            if not fix.local:
                # PL10148 12:00:25: reading the interaction row took longer
                # than the local search window. The pending map position and
                # its global confirmation may only wait for two fresh local fixes.
                candidate = fix.position if fix.position is not None else getattr(ui.minimap, 'pending', None)
                if candidate is None or math.dist(candidate, target[:2]) > radius:
                    break
                previous = None
                continue
        beam = _platform_beam(ui.device.image)
        if (fix.position is None or fix.camera is None or not fix.local
                or fix.similarity < .68 or fix.inlier < .42 or math.dist(fix.position, target[:2]) > radius):
            break
        if not beam and not allow_occluded:
            previous = None
            continue
        if (previous is None or math.dist(previous[0], fix.position) > .3
                or abs(angle_diff(previous[1], fix.camera)) > 6 or bool(previous[2]) != bool(beam)
                or (beam and math.dist(previous[2], beam) > 16)):
            previous = fix.position, fix.camera, beam
            continue
        return fix, beam
    return None, None


def step_to_platform_beam(ui, spec, target, *, continuing=False):
    """PL10148: the map put us within 0.11 m, but the beam was behind the character."""
    from alasio.logger import logger

    from tasks.map.control.joystick import walk_pulse
    from tasks.map.control.waypoint import GotoController
    from tasks.map.resource.resource import angle_diff

    # The moving flower's visible beam can be several metres from its map
    # anchor. Keep the 1.8m entry gate for initiating a correction, then
    # allow short additional steps only along the verified upper deck.
    following = continuing and spec.pos == target
    radius = 5. if following else 1.8
    if not on_platform(ui, spec, target, radius=radius):
        return False
    mesh = ui.nav_walk(spec.plane).mesh
    recovery_plane = spec.plane if spec.id == 10148 and spec.pos == target and game_lang() == 'cn' else None
    fix, beam = _observe_platform_beam(ui, target, radius, allow_occluded=following, recovery_plane=recovery_plane)
    if fix is None:
        return False
    if beam is None:
        # PL10148 at 182°: after one step the character hid the entire shaft.
        # At 161° it stayed visible on the right throughout three steps.
        if not _only_layer(mesh, fix.position, target[2]):
            return False
        view = (fix.camera - 21.) % 360.
        logger.info(f'T21 pl={spec.id}: look around the character, camera={view:.0f}')
        if recovery_plane is not None:
            # At 10:27 the same stale cone caused two -21° drags
            # before the first turn was visible. The view then went
            # to 139° and the beam was behind the skill buttons.
            ui.joystick.camera_turn(-20.6)
        elif not ui.camera_set(view, threshold=4, trials=3):
            return False
        before = fix.position
        fix, beam = _observe_platform_beam(ui, target, radius, recovery_plane=recovery_plane)
        if fix is None or abs(angle_diff(view, fix.camera)) > 6. or math.dist(before, fix.position) > .35:
            return False
    # Estimate only the direction. Each pulse is shorter than the 1m interaction radius.
    screen = math.degrees(math.atan2(beam[0] - 640, max(65., (570 - beam[1]) * 2.)))
    direction = math.radians(fix.camera + GotoController.CONE_OFFSET + screen)
    for distance in (0., .4, .85, 1.2):
        point = (fix.position[0] + distance * math.sin(direction),
                 fix.position[1] + distance * math.cos(direction))
        if not _only_layer(mesh, point, target[2]):
            return False
    logger.info(f'T21 pl={spec.id}: step towards visible beam {beam}, camera={fix.camera:.0f}')
    walk_pulse(ui.device, screen, 325)
    ui._mg_settle(.55)
    return True


def terrace_approach(mesh, target):
    """Choose a dry takeoff spot and an unobstructed line to the beam on the balcony."""
    x, z, height = target
    if not any(abs(h - height) < 1. for h in _floors(mesh, (x, z))):
        return None
    # A tiny balcony above ground, with roof triangles covering its inner edge. Skip
    # open plateaus and unmeshed targets. PL10149: 219 m balcony, 224 m roof, 101 m water.
    nearby = [float(mesh.vertex_y[mesh.triangles[t]].mean()) for t in mesh.candidates((x, z), radius=3.)]
    if not any(height + 3. < h < height + 12. for h in nearby):
        return None
    candidates = []
    for deg in range(0, 360, 15):
        dx, dz = math.sin(math.radians(deg)), math.cos(math.radians(deg))

        def at(r):
            return x + dx * r, z + dz * r

        # Do not fly across the roof on the way in.
        if any(max(_floors(mesh, at(r)), default=0.) > height + 2. for r in (.4, 1., 2., 4., 6.)):
            continue
        for radius in (8., 10., 12.):
            start = at(radius)
            heights = _floors(mesh, start)
            if not heights or not 4. < height - max(heights) <= 21.:
                continue
            surface = max(heights)
            # Sample in both axes so the takeoff does not sit on a lip or under a second deck.
            if any(not hs or max(hs) - min(hs) > 2. or abs(max(hs) - surface) > 1.5
                   for a, b in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1))
                   for hs in [_floors(mesh, (start[0] + a, start[1] + b))]):
                continue
            if any(max(_floors(mesh, at(r)), default=0.) > height + 2. for r in (7., 8., 9., 10.) if r < radius):
                continue
            candidates.append((radius + .3 * (height - surface), (*start, surface)))
            break
    return min(candidates)[1] if candidates else None


def _terrace_runup(mesh, spec, beam, launch):
    """Leave room for the mount's forward motion during the climb to the narrow balcony."""
    if (game_lang() != 'cn' or spec.id != 10149 or spec.plane != 100000 or spec.forbid_fly
            or beam != (614.737, -248.638, 219.1) or spec.pos != (614.237, -248.998, 219.276)
            or launch is None or math.dist(launch, (618.737, -255.566, 214.568)) > .1):
        return launch
    # 10:47 and 12:02: the 1.8 s ascent advanced 9.07 and 7.82 m
    # before the first steering correction. At 8 m there was no space
    # for the banking turn. Start 1.5 m farther back on the same slab.
    point = tuple(a + (a - b) * (1.5 / 8.) for a, b in zip(launch[:2], beam))
    heights = _floors(mesh, point)
    if not heights or not all(214.9 <= y <= 215.2 for y in heights):
        return launch
    y = max(heights)
    for i in range(16):
        angle = math.tau * i / 16
        for r in (.5, 1., 1.5):
            step = point[0] + r * math.sin(angle), point[1] + r * math.cos(angle)
            if not _only_layer(mesh, step, y):
                return launch
    # The final approach and landing remain the original flight path.
    if _terrace_aim(mesh, point, beam, spec.pos)[:2] != spec.pos[:2]:
        return launch
    return *point, y


def photo_route_target(target):
    """Route to the dry staging area when the roofed beam has a narrow exposed lip."""
    from dataclasses import replace

    from tasks.explore.minigames.data import minigame_spec
    from tasks.map.route.walk import load_walk

    spec = minigame_spec(target.ref)
    if not spec or spec.type != 21 or spec.forbid_fly:
        return target
    beams = spec.objects_by_spawner(30127)
    walk = load_walk(spec.plane)
    mesh = walk.mesh
    if mesh is None or mesh.vertex_y is None or len(beams) != 1:
        return target
    beam = spec.object_world_pos(beams[0])
    if (game_lang() == 'cn' and spec.id == 10148 and target.plane == spec.plane and spec.pos == beam
            and target.position == beam[:2] and target.height == beam[2] and mesh.tags is not None):
        from tasks.explore.minigames.cage_route import _clear_pad, _floor, _samples

        # A 4.1m northward overshoot landed 33m below the flower. The
        # southern half instead has a 2.25m dry circle on just one layer.
        # Keep the actual beam as the solver's interaction target.
        point = beam[0], beam[1] - 2.
        y = _floor(mesh, point)
        line = walk.line(point, beam[:2])
        if (y is not None and abs(y - beam[2]) < 1. and not (line.water or line.steep or line.is_blocked)
                and _clear_pad(walk, point, y)
                and all(_only_layer(mesh, p, beam[2]) for p in _samples(point, beam[:2], .35))):
            route = mesh.route(point, beam[:2], heights=(y, beam[2]))
            if (route.status == 'mesh' and route.points and not any(hasattr(q, 'kind') for q in route.points)
                    and walk.length(point, route.points) <= 2.5):
                return replace(target, position=point, height=y)
        return target
    launch = _terrace_runup(mesh, spec, beam, terrace_approach(mesh, beam))
    return replace(target, position=launch[:2], height=launch[2]) if launch else target


def _terrace_aim(mesh, start, target, anchor):
    """Prefer the challenge anchor just inside a narrow beam if there is clear headroom."""
    # 08:55 on PL10149: 0.62m east of the beam is the 207.6m floor.
    # The anchor is 0.5m farther west on a continuous 219m shelf. Do not
    # divert if the game data moves it, or if the glide would cross a low roof.
    if not .25 <= math.dist(anchor[:2], target[:2]) <= .8 or abs(anchor[2] - target[2]) > .5:
        return target
    distance = math.dist(start[:2], anchor[:2])
    if not 1. <= distance <= 14.:
        return target
    dx, dz = ((a - b) / distance for a, b in zip(start[:2], anchor[:2]))
    for r in (-.4, 0., .4, .8, 1.2, 1.6, 2., 3., 4.):
        if r > distance:
            break
        layers = _floors(mesh, (anchor[0] + r * dx, anchor[1] + r * dz))
        if r <= .4 and not any(abs(h - target[2]) < 1. for h in layers):
            return target
        if any(target[2] + 1. < h < target[2] + 4.6 for h in layers):
            return target
    return anchor[:2] + (target[2],)


def _terrace_glide(mesh, air, aim):
    """Project the mount's forward carry onto the remaining glide."""
    from tasks.map.control.waypoint import GotoController
    from tasks.map.resource.resource import angle_diff, bearing

    distance = math.dist(air.position, aim[:2])
    direction = angle_diff(bearing(air.position, aim), air.camera + GotoController.CONE_OFFSET)
    if distance <= 1.2 and any(abs(h - aim[2]) < 1. for h in _floors(mesh, air.position)):
        return direction, 0
    # At 12:02 a 92° turn still needed 2.40m across the gap. A straight
    # dismount moved 0.64m north, away from the shelf. At 10:47 a 397ms
    # banking pulse moved 2.10m, slower than the straight 7.2m/s glide.
    carry = 2.2 if abs(direction) <= 5. else 2.2 * max(0., math.cos(math.radians(direction)))
    if distance < 3.5:
        carry = min(carry, .65)
    speed = 5.3 if abs(direction) >= 75. else 7.2
    duration = round(1000 * (distance - carry) / speed)
    return direction, min(820, max(80, duration))


def _align_balcony(ui, mesh, plane, here, heading, height):
    """Turn only on two agreeing views of the cone while standing still on the takeoff slab."""
    from alasio.logger import logger

    from assets.base.popup.asset import POPUP_CONFIRM
    from tasks.map.resource.resource import angle_diff

    previous = None
    turns = 0
    # PL10149: 112°, 37°, 10° brought the view close to 326°. A single
    # stale 158° cone prompted a 118° turn back away from the shelf.
    for _ in ui.loop(skip_first=False, timeout=16.):
        if (not ui.is_in_main() or ui.is_field_combat() or ui.appear(POPUP_CONFIRM)
                or ui.is_mounted() or ui.is_flying()):
            break
        fix = ui.minimap.update(ui.device.image, rotation=True)
        if (not fix.local or fix.plane != plane or fix.position is None or fix.camera is None
                or fix.similarity < .68 or fix.inlier < .42):
            previous = None
            continue
        if math.dist(here, fix.position) > .4 or not _only_layer(mesh, fix.position, height):
            break
        if (previous is None or abs(angle_diff(previous.camera, fix.camera)) > 5.
                or math.dist(previous.position, fix.position) > .3):
            previous = fix
            continue
        error = angle_diff(heading, fix.camera)
        if abs(error) <= 5.:
            if fix.rotation is None:
                previous = fix
                continue
            ui.map_camera = fix.camera
            logger.info(f'T21 pl=10149: aligned at {fix.position}, camera={fix.camera:.1f}, facing={fix.rotation}')
            return fix
        if turns >= 5:
            break
        previous = None
        ui.joystick.camera_turn(max(-126., min(126., .98 * error)))
        turns += 1
    logger.warning('T21 pl=10149: could not verify the takeoff bearing on the upper slab')
    return None


def approach_terrace(ui, spec, target, *, from_stage=False):
    """Retry a roofed beam from the exposed side. None means the layout does not apply."""
    from alasio.logger import logger

    from tasks.map.control.joystick import walk_pulse
    from tasks.map.control.waypoint import GotoController
    from tasks.map.resource.resource import angle_diff, bearing

    if not ui._has_nav_context() or ui.nav_fly_has_stamina is not False:
        return None
    mesh = getattr(ui.nav_walk(spec.plane), 'mesh', None)
    if mesh is None or mesh.vertex_y is None:
        return None
    launch = terrace_approach(mesh, target)
    if launch is None:
        return None
    if from_stage:
        launch = _terrace_runup(mesh, spec, target, launch)
    if from_stage and (ui.minimap.position is None or math.dist(ui.minimap.position, launch[:2]) > 4.):
        return None
    if not ui.nav_flight_clear_of_gates(spec.plane, launch[:2], target[:2]):
        return False
    logger.info(f'T21 pl={spec.id}: approach the terrace from {launch[:2]}, floor={launch[2]:.1f}m')
    if not ui._mg_move_to(spec.plane, launch, threshold=.8, allow_fly=False, speed='walk', timeout=12.):
        return False

    def fix(*, rotation=False):
        for _ in ui.loop(skip_first=False, timeout=3.):
            if not ui.is_in_main() or ui.is_field_combat():
                return None
            sample = ui.minimap.update(ui.device.image, rotation=rotation)
            if sample.position is not None and sample.similarity >= .68 and sample.inlier >= .42 and sample.local:
                return sample
        return None

    here = fix(rotation=True)
    if here is None or math.dist(here.position, launch[:2]) > 1.2:
        logger.warning(f'T21 pl={spec.id}: no local fix on the takeoff pad')
        return False
    heights = _floors(mesh, here.position)
    if not heights or any(abs(h - launch[2]) > 1.5 for h in heights):
        return False
    # Match the short low-speed approach used by the collectible perch solver. The
    # normal flyer overshot this 1m-wide landing by 8m in both earlier passes.
    climb = (target[2] - max(heights) + 2.4) / 3.8
    takeoff_aim = _terrace_aim(mesh, here.position, target, spec.pos)
    heading = bearing(here.position, takeoff_aim)
    # PL10149: 1.8 seconds of climb already carried the flyer 9.07m along
    # camera north. The normal 45 degree tolerance missed the balcony by 5m.
    if not 1. <= climb <= 6.5:
        return False
    align = from_stage and spec.id == 10149 and game_lang() == 'cn'
    if align:
        here = _align_balcony(ui, mesh, spec.plane, here.position, heading, launch[2])
        if here is None:
            return False
    elif not ui.camera_set(heading, threshold=5, trials=5):
        return False
    # On two passes the flyer retained the *character's* bearing at mount
    # (1° -> 358°, 337° -> 338°) despite a camera turn towards the shelf.
    # Face it on foot first. The dry lip can end just 0.55m ahead.
    facing = getattr(here, 'rotation', None)
    if facing is not None and abs(angle_diff(heading, facing)) > 6.:
        if not ui.is_in_main() or ui.is_field_combat() or ui.is_mounted() or ui.is_flying():
            return False
        angle = math.radians(heading)
        for r in (.2, .45):
            step = here.position[0] + r * math.sin(angle), here.position[1] + r * math.cos(angle)
            if not _only_layer(mesh, step, launch[2]):
                return False
        logger.info(f'T21 pl={spec.id}: face the shelf on foot, {facing:.0f}° -> {heading:.0f}°')
        correction = angle_diff(heading, here.camera) if align else 0.
        walk_pulse(ui.device, correction - GotoController.CONE_OFFSET, 80)
        ui._mg_settle(.4)
        turned = fix(rotation=True)
        drift = .5
        if align and turned is not None and turned.rotation is None:
            from tasks.explore.minigames.photo_arrow import confirm_facing

            turned = confirm_facing(ui, spec, mesh, launch[2], here, turned, heading)
            # Only the second stationary frame on the verified dry slab
            # can use the additional 5 cm of minimap tolerance.
            drift = .55
        if (turned is None or math.dist(here.position, turned.position) > drift
                or not _only_layer(mesh, turned.position, launch[2])
                or (align and (turned.rotation is None or turned.plane != spec.plane))
                or (turned.rotation is not None and abs(angle_diff(heading, turned.rotation)) > 12.)
                or not ui.nav_flight_clear_of_gates(spec.plane, turned.position, takeoff_aim[:2])):
            return False
    if not ui.is_in_main() or ui.is_field_combat() or not ui.fly_takeoff(climb_s=climb, heading=heading):
        return False
    try:
        air = fix()
        if air is None or air.camera is None or not ui.is_flying():
            logger.warning(f'T21 pl={spec.id}: no verified flight bearing after takeoff')
            return False
        aim = _terrace_aim(mesh, air.position, target, spec.pos)
        distance = math.dist(air.position, aim[:2])
        if distance > 14.:
            return False
        if not ui.nav_flight_clear_of_gates(spec.plane, air.position, aim[:2]):
            return False
        # Queue release with the touch. A 0.7s screenshot delay adds 3.4m to a
        # joystick hold, enough to cross the whole balcony before dismounting.
        direction, duration = _terrace_glide(mesh, air, aim)
        logger.info(f'T21 pl={spec.id}: glide from {air.position} to {aim[:2]}, '
                    f'camera={air.camera:.1f}, stick={direction:.1f}, {duration}ms')
        if duration:
            walk_pulse(ui.device, direction, duration)
        if distance > 9.:
            correction = fix()
            if correction is None or correction.camera is None or not ui.is_flying():
                return False
            left = math.dist(correction.position, aim[:2])
            if left < distance - 1.:
                if not ui.nav_flight_clear_of_gates(spec.plane, correction.position, aim[:2]):
                    return False
                direction, duration = _terrace_glide(mesh, correction, aim)
                if duration:
                    walk_pulse(ui.device, direction, min(740, duration))
    finally:
        ui.fly_land(dismount=True, quick=True, drop_height=2.4)
    landed = fix()
    if landed is None:
        return False
    heights = _floors(mesh, landed.position)
    logger.info(f'T21 pl={spec.id}: landed at {landed.position}, layers={[round(h, 1) for h in heights]}')
    if math.dist(landed.position, target[:2]) > 3. or not any(abs(h - target[2]) < 1. for h in heights):
        return False
    return ui._mg_move_to(spec.plane, target, threshold=.60, allow_fly=False, speed='walk', timeout=6.)
