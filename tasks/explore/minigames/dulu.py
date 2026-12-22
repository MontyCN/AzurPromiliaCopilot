"""Locate a moving Dulu from its world marker and line up a straight drive towards the pen."""
import math
import re
import time

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.explore.asset import MG_HERD_SCORE_PANEL, MG_SUBMAP_CHALLENGE_CHECK
from module.base.lang import game_lang
from module.device.control import TouchBuilder
from module.ocr.ocr import Digit, Ocr
from tasks.chest.indicator import ChestIndicator, arrow_side
from tasks.map.control.joystick import (
    CONTACT_CAMERA, CONTACT_JOYSTICK, JOYSTICK_CENTER, JUMP_BUTTON, RADIUS_RUN, angle_to_point, walk_pulse,
)
from tasks.map.control.waypoint import GotoController, MotionModel
from tasks.map.resource.resource import angle_diff, bearing


_y, _x = np.ogrid[-12:13, -12:13]
_radius = np.hypot(_x, _y)
_RING = (_radius > 8.5) & (_radius < 11.5)
_FILL = (_radius > 3) & (_radius < 8)


def marker_centres(image):
    """The white four-point star in a blue disc with a bright 10 px ring (PL 12039)."""
    region = image[120:570, 180:1100]
    bright = cv2.inRange(region, (145, 202, 223), (255, 255, 255))
    blue = cv2.inRange(cv2.cvtColor(region, cv2.COLOR_RGB2HSV), (94, 127, 141), (115, 255, 255))
    _, _, stats, centres = cv2.connectedComponentsWithStats(bright)
    for (_, _, w, h, area), (cx, cy) in zip(stats[1:], centres[1:]):
        if not (12 <= area <= 60 and 3 <= w <= 9 and 6 <= h <= 14):
            continue
        x, y = round(cx), round(cy)
        if not (12 <= x < bright.shape[1] - 12 and 12 <= y < bright.shape[0] - 12):
            continue
        patch = np.s_[y - 12:y + 13, x - 12:x + 13]
        if np.mean(blue[patch][_FILL]) > 160 and np.mean(bright[patch][_RING]) > 95:
            yield x + 180, y + 120


_LOOKALIKE = str.maketrans({'B': '8', 'O': '0', 'o': '0', 'S': '5', 'l': '1', 'I': '1'})


def _range(image, x, y):
    return Digit((x - 18, y + 16, x + 18, y + 36), name='OCR_T26_RANGE').ocr_single_line(image)


def _ranges(image, centres):
    """Separate the distance labels of two markers drawn over each other.

    Wave 7b: the herded Dulu walks in line with another one beyond the pen.
    20111 11:05:51 read its 9 m label merged with the 47 m one below as 947,
    20112 11:07:27 read the 8 m one half covered by the 24 m disc as 0 ('Bm').
    """
    ranges = [_range(image, x, y) for x, y in centres]
    for i, (x, y) in enumerate(centres):
        others = [ranges[j] for j, (u, v) in enumerate(centres)
                  if j != i and abs(u - x) < 45 and abs(v - y) < 45 and ranges[j] >= 2]
        if not others:
            continue
        text = str(ranges[i])
        for other in others:
            tail = str(other)
            if len(text) > len(tail) and text.endswith(tail):
                ranges[i] = int(text[:-len(tail)])
                break
        else:
            if ranges[i] < 2:
                raw = Ocr((x - 18, y + 16, x + 18, y + 36), name='OCR_T26_RANGE_RAW').ocr_single_line(image)
                match = re.fullmatch(r'(\d{1,2})[mn]?', raw.replace(' ', '').translate(_LOOKALIKE))
                if match and match.group(1).isdigit():
                    ranges[i] = int(match.group(1))
    return ranges


def _markers(image, *, include_distant=False, minimum=25):
    """Distinguish clamped edge hints from markers whose screen X carries a bearing."""
    clipped = []
    visible = False
    centres = list(marker_centres(image))
    ranges = _ranges(image, centres) if len(centres) > 1 else None
    for i, (x, y) in enumerate(centres):
        side = arrow_side(image, (x, y))
        # 12039's 11 m on-screen Dulu is at (371,220), radius .936. Clamped markers
        # were at .99–1.07. Even when their green arrow fades, use them only to turn.
        edge = math.hypot((x - 640) / 420, (y - 360) / 205) >= .97
        if edge and not side:
            if abs(x - 640) < 280:
                # PL20113 10:59:33-41 and 08:33: a Dulu on a ledge above the
                # player showed its 11 m / 24 m marker at (561,132) / (866,162),
                # on screen with no arrow. Only the bottom (behind) is unusable.
                if y >= 360:
                    continue
            else:
                side = 'left' if x < 640 else 'right'
        distance = ranges[i] if ranges else None
        if side:
            clipped.append((x, y, side, distance))
            continue
        if distance is None:
            distance = _range(image, x, y)
        if 2 <= distance <= 15:
            visible = True
            yield ChestIndicator((x, y), distance)
        elif include_distant and minimum <= distance <= 70:
            # Only used to measure the bearing to the remaining spawn.
            # _herd_position still never walks toward a far marker.
            yield ChestIndicator((x, y), distance)
    if not visible:
        for x, y, side, distance in clipped:
            if distance is None:
                distance = _range(image, x, y)
            # Wave 9 20003 13:06:56-59: the spooked second Dulu stood 17 m away at
            # (1006,461) by the right edge. Up to 20 m still gives the turn hint.
            if 2 <= distance <= 20:
                yield ChestIndicator((x, y), distance, side)


def _herd_position(marker, position, camera, reach=15):
    """Intersect the view ray with the measured range from the player, not the camera."""
    if marker.side or not 2 <= marker.distance <= reach:
        return None
    # PL12039: with a 10m rear approach the same Dulu appeared at x=408
    # and x=371 on two runs. A chest's 70 degree projection moved it 4m
    # sideways. The wider herding view fits a 600px focal length and the
    # camera sits about 5.25m behind the player (-4 degrees from the cone).
    ray = math.atan2(marker.point[0] - 640., 600.)
    sine = 5.25 * math.sin(ray) / marker.distance
    if abs(sine) >= 1.:
        return None
    offset = ray + math.asin(sine)
    if abs(offset) >= math.radians(80):
        return None
    heading = math.radians(camera - 4.) + offset
    return (position[0] + marker.distance * math.sin(heading),
            position[1] + marker.distance * math.cos(heading))


def _cone_flip(ui, camera):
    """A cone read more than 120 degrees from the last one within 1.5 s, with no turn asked in between.

    Live 12-19 09:24:12-15 12054 and 09:29:52-58 20115: the cone read flipped by ~180 degrees while the
    player stood still and the view did not change. The minimap holds the cone through such reads (e36b4e90);
    this is the second layer. A turn of our own resets the reference (_turned).
    """
    now = time.monotonic()
    last = getattr(ui, '_dulu_cone', None)
    if isinstance(last, tuple) and now - last[1] <= 1.5 and abs(angle_diff(camera, last[0])) > 120.:
        return True
    ui._dulu_cone = (camera, now)
    return False


def _turned(ui, target=None):
    """Our own turn: the cone guard forgets the old direction; reads right after it are checked against `target`."""
    ui._dulu_cone = None
    ui._dulu_turn = (target, time.monotonic()) if target is not None else None


def _after_turn(ui, camera):
    """
    For 1.5 s after our own turn, a cone read more than 25 degrees off the commanded heading is suspect: use the
    heading until a read agrees.

    Live 12-19 15:06:30-33 20112: turned towards 328, the cone read 3-5 while the marker's move on screen fitted
    about 331; projected through 4 the Dulu stood 10.7 m off its last fix and was dropped (run 17 12:27:39: a
    77 degree misread after a turn to 341).
    """
    turn = getattr(ui, '_dulu_turn', None)
    if not isinstance(turn, tuple):
        return camera
    target, at = turn
    if time.monotonic() - at > 1.5 or abs(angle_diff(camera, target)) <= 25.:
        ui._dulu_turn = None
        return camera
    return target


def _same_dulu(point, position, expected, pen=None):
    """While driving: a fix within 9 m of the last one, or up to 12 m when clearly nearer the pen.

    Live 12-19 12:21:42 20004: the first Dulu bolted 10.4 m from the circle step, 3.7 m nearer the pen, and the
    9 m limit dropped it (any Dulu counts). The direction of the move is no test: pushed Dulu sidestep (20112
    12:27:35, 5.5 m at 105 degrees) and run back past the player (20002 13:55:15-18, 3 -> 8 m, 123-157
    degrees). Backwards cone reads, which projected the marker behind the player (12054, 20115), are left out
    by the minimap's cone hold and by _observe's camera guard.
    """
    gap = math.dist(point, expected[:2])
    if gap <= 9:
        return True
    return gap <= 12 and pen is not None and math.dist(point, pen[:2]) <= math.dist(expected[:2], pen[:2]) - 1.


def _track(markers, position, camera, expected, *, seen=None, pen=None, lost=3):
    """
    Args:
        seen: True while a Dulu is being driven: only the same Dulu counts (`_same_dulu`)
        lost: frames in a row without the driven Dulu, any other Dulu counts from 3
    """
    visible, edges = [], []
    expected_offset = angle_diff(bearing(position, expected), camera + GotoController.CONE_OFFSET)
    # Rank candidates from where the push sends the Dulu, 2 m on from the last fix
    ahead = expected[:2]
    if seen and math.dist(position, expected[:2]) >= .5:
        a = math.radians(bearing(position, expected))
        ahead = expected[0] + 2. * math.sin(a), expected[1] + 2. * math.cos(a)
    for marker in markers:
        if marker.side:
            if marker.side in ('left', 'right'):
                edges.append(marker)
            continue
        point = _herd_position(marker, position, camera)
        if point and (_same_dulu(point, position, expected, pen) if seen else math.dist(point, expected[:2]) <= 9):
            visible.append((math.dist(point, ahead), point))
    if len(visible) == 1:
        return visible[0][1], None
    if len(visible) > 1:
        # A second Dulu crossed the view on the return to the pen. Only accept the old
        # position again when one reading is clearly distinct from all other candidates.
        visible.sort()
        if visible[0][0] <= 2 and visible[1][0] >= 6:
            return visible[0][1], None
        if seen is not None and pen is not None:
            # Wave 9 20004 13:09:19-22: after a circle the herded Dulu stood 3.6 m from
            # the pen and another one 4.8 m from the last fix. Any Dulu counts: take
            # the one clearly nearest the pen.
            # Wave 13b 20112 16:50:32-35: two Dulu at 8 m, 10.6 and 13.3 m from the pen.
            # Both count; push the one nearer the pen instead of losing both.
            nearest = sorted((math.dist(point, pen[:2]), point) for _, point in visible)
            if nearest[1][0] - nearest[0][0] >= 1.5:
                return nearest[0][1], None
            # Live 09:00:02-08 20004: two Dulu 2 m apart, 4.8 and 5.1 m from the last fix and
            # 8.5 / 9.6 m from the pen; neither rule chose and the herd was lost. Both count:
            # keep the one nearest the last fix, the most likely to be the one being pushed.
            return visible[0][1], None
    if not visible and seen and 3 <= math.dist(position, expected[:2]) <= 12:
        # Wave 7b 20112 11:07:37-43: the herded Dulu walked in line with an 18 m one
        # and its marker went behind that disc. A farther marker on the bearing of
        # the last fix keeps that fix, so the drive carries on along the same line.
        reach, aim = math.dist(position, expected[:2]), bearing(position, expected)
        for marker in markers:
            if marker.side or not reach + 3 <= marker.distance <= 70:
                continue
            ray = math.atan2(marker.point[0] - 640., 600.)
            heading = camera - 4. + math.degrees(ray + math.asin(5.25 * math.sin(ray) / marker.distance))
            if abs(angle_diff(heading, aim)) <= 6.:
                return tuple(expected[:2]), None
    if not visible and not edges and seen is not None and (not seen or lost >= 3):
        # Live 12-19 07:48:30 20004: one frame without the 4th Dulu (8 m away by the pen) and
        # the lone 27 m marker of the 5th took over the drive. While driving, only after the
        # driven Dulu has been missing for three frames in a row.
        # Wave 7b 20003 11:03:19-26: the approach route passed 2 m from the second
        # Dulu, it ran 11.6 m off its spawn and stood 18 m away. Any Dulu brought
        # in counts, so take the one clearly nearest marker within 20 m.
        # Live 18:23:20-31 20113: the second Dulu had gone to 26 m (next marker 44 m).
        near = sorted((m for m in markers if not m.side and 2 <= m.distance <= 30), key=lambda m: m.distance)
        if seen:
            # While driving, a marker at about the driven Dulu's own range is that Dulu projected
            # through a flipped cone (12054 09:24:13-15: 4-9 m markers, the Dulu 3.8 m away).
            reach = math.dist(position, expected[:2])
            near = [m for m in near if m.distance >= reach + 9]
        if near and (len(near) == 1 or near[1].distance - near[0].distance >= 4):
            point = _herd_position(near[0], position, camera, reach=30)
            if point:
                return point, None
    if not visible and edges:
        # PL12039: going around the first animal brought the player next to the second.
        # The nearest arrow was on the left but the tracked animal was 59° to the right.
        # Correct the camera toward its last known side, then measure it again on screen.
        if 35 <= abs(expected_offset) < 150:
            return None, 36 if expected_offset > 0 else -36
        # 12039: both the 9 m and 14 m arrows point right after the first sidestep.
        # Turn towards the nearest hint. A clamped coordinate never becomes a walking target.
        edges.sort(key=lambda m: m.distance)
        if all(m.side == edges[0].side or m.distance >= edges[0].distance + 3 for m in edges):
            return None, 36 if edges[0].side == 'right' else -36
    return None, None


def locate_dulu(image, position, camera, expected):
    """Project a nearby on-screen marker, rejecting edge arrows and ambiguous targets."""
    return _track(_markers(image), position, camera, expected)[0]


def herd_locked(ui) -> bool:
    """A target lock only matters with an enemy in view.

    Wave 11 20002 14:48:00-04: the gold start ring on the ground showed through the
    translucent lock button (FIGHT_LOCKON), is_field_locked_on read True on 5 of 6
    frames with no enemy and the first approach was refused.
    """
    from tasks.combat.enemy import enemy_bars

    return ui.is_field_locked_on() and bool(enemy_bars(ui.device.image))


def escort_hud(ui) -> bool:
    """Bright sky and grass behind the heading lower its luma score on 20002, 12039 and 20084."""
    # PL12054 01:35:54-58: white reeds behind 挑战目标 hid the heading on
    # every frame after the first drive, so the Dulu at 9 m was never read.
    # The count panel at the top keeps its brown frame over any scene.
    return ui.appear(MG_SUBMAP_CHALLENGE_CHECK) or ui.match_white(
        MG_SUBMAP_CHALLENGE_CHECK, similarity=.83, threshold=215,
    ) or ui.appear(MG_HERD_SCORE_PANEL)


def retry_herd_dialogue(ui, spec):
    """Make one measured correction at a known missed approach, then verify Guagua's talk row."""
    from tasks.combat.enemy import enemy_bars
    from tasks.explore.minigames.cage_route import _floor, _samples
    from tasks.explore.minigames.camps import _close_plate, _protected
    from tasks.explore.minigames.runner import OCR_MG_INTERACT

    if ((spec.id, spec.plane) not in ((12039, 100000), (12054, 100000), (20003, 101000))
            or spec.type != 26 or game_lang() != 'cn'):
        return False
    npc = spec.objects_by_tag('npc')
    if len(npc) != 1 or npc[0].spawner != 6041161 or not ui._has_nav_context():
        return False
    target = spec.object_world_pos(npc[0])
    if spec.id == 20003:
        # A jump over the props left the player facing 85°, away from
        # Guagua at 233°. The route marker itself is 8.81 m from the NPC.
        landing = (64.88, 580.65)
        distance = math.dist(landing, target[:2])
        if not 2.1 <= distance <= 2.35:
            return False
        stand = tuple(a + .7 * (b - a) / distance for a, b in zip(landing, target[:2]))
        reach = 1.9
    elif spec.id == 12054:
        # 11:09:53: the flyer stopped by the fence facing 29°, away
        # from Guagua at 173°. The clear approach at 20:30:24 had
        # the same dry ground and a single talk row 1.03 m away.
        if target != (-2.343, -495.162, 123.094):
            return False
        landing, stand, reach = (-2.63, -492.88), (-2.51, -494.15), 1.5
    else:
        if target != spec.pos:
            return False
        # PL12039: the 2.6m arrival circle ended in a tree. The 11:51
        # and 02:38 approaches both had 对话 half a metre to the south.
        landing, stand, reach = (423.07, 212.09), (423.14, 211.58), 2.25
    walk = ui.nav_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.vertex_y is None or mesh.tags is None:
        return False
    for stepped in (False, True):
        last = None
        for _ in ui.loop(skip_first=False, timeout=Timer(5., count=2)):
            if (not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui._mg_is_challenge_hud()
                    or ui.is_flying() or ui.is_mounted() or ui.is_field_combat() or ui.is_auto_fighting()
                    or ui.is_combo() or enemy_bars(ui.device.image) or _protected(ui) or _close_plate(ui.device.image)):
                return False
            fix = ui.minimap.update(ui.device.image, rotation=spec.id in (12054, 20003) and not stepped)
            here = fix.position
            if (fix.plane != spec.plane or not fix.local or here is None or fix.camera is None
                    or fix.similarity < .68 or fix.inlier < .42):
                return False
            floor = _floor(mesh, here)
            if floor is None or abs(floor - target[2]) > 1. or ui.nav_gate_at(spec.plane, here):
                return False
            rows = [r for r in OCR_MG_INTERACT.detect_and_ocr(ui.device.image)
                    if 790 <= r.center[0] <= 930 and 300 <= r.center[1] <= 428]
            stable = last and math.dist(last[0], here) <= .25 and abs(angle_diff(last[1], fix.camera)) < 8.
            if stepped:
                if math.dist(here, stand) > .65 or math.dist(here, target[:2]) > reach or not rows:
                    last = None
                    continue
                if (len(rows) != 1 or rows[0].ocr_text.strip() != '对话'
                        or math.dist(rows[0].center, (809, 364)) > 10):
                    return False
                if stable and math.dist(last[2], rows[0].center) <= 6:
                    ui.device.click(rows[0].button)
                    return True
                last = here, fix.camera, rows[0].center
                continue
            gap = math.dist(here, stand)
            low, high = (1.05, 1.45) if spec.id == 12054 else (.35, .75)
            if rows or math.dist(here, landing) > .3 or not low <= gap <= high:
                return False
            if spec.id in (12054, 20003) and (fix.rotation is None
                                              or not abs(angle_diff(fix.rotation, bearing(here, target))) >= 120.):
                return False
            if spec.id == 12054 and (abs(angle_diff(fix.camera, 25.8)) > 12.
                                     or abs(angle_diff(fix.rotation, 29.)) > 12.):
                return False
            if stable:
                line = walk.line(here, stand)
                if (line.is_blocked or line.steep or line.water
                        or not ui.nav_flight_clear_of_gates(spec.plane, here, stand)):
                    return False
                for point in _samples(here, stand, .1):
                    y = _floor(mesh, point)
                    if y is None or abs(y - floor) > .2 or (spec.id == 12054 and ui.nav_gate_at(spec.plane, point)):
                        return False
                logger.info(f'T26 pl={spec.id}: approach the dialogue from {here} towards {stand}')
                heading = bearing(here, stand) - (fix.camera + GotoController.CONE_OFFSET)
                cap = 900 if spec.id == 12054 else 420
                walk_pulse(ui.device, heading, min(cap, round(1000 * (gap - .1) / MotionModel.WALK_SPEED)))
                break
            last = here, fix.camera, None
        else:
            return False
    return False


def _reference_camera(markers, position, reference):
    """Use a distant, not yet approached Dulu as a bearing reference for its nearer neighbour."""
    if len(markers) != 2 or any(m.side for m in markers):
        return None
    near, far = sorted(markers, key=lambda m: m.distance)
    if (not 2 <= near.distance <= 15 or not 25 <= far.distance <= 70
            or abs(math.dist(position, reference[:2]) - far.distance) > 1.25
            or math.dist(near.point, far.point) < 40.
            or any(math.hypot((m.point[0] - 640) / 420, (m.point[1] - 360) / 205) >= .9 for m in markers)):
        return None
    # Invert the same camera offset and projection as _herd_position.
    # PL20115's 56m marker remained at x=494 while the map cone
    # oscillated between 283 and 323 degrees. The reference gives 287.
    ray = math.atan2(far.point[0] - 640., 600.)
    offset = ray + math.asin(5.25 * math.sin(ray) / far.distance)
    return (bearing(position, reference) - math.degrees(offset) + 4.) % 360.


def _observe(ui, expected, reference=None, *, rear_spec=None, seen=None, pen=None, hint=None):
    """Two consistent positions for a walk, two consistent edge hints for a camera correction."""
    last = last_turn = last_camera = last_position = None
    last_reference = None
    last_view = None
    # Frames in a row without the driven Dulu: another Dulu counts only from three (_track)
    lost = 0
    if rear_spec:
        from tasks.combat.enemy import enemy_bars
        from tasks.explore.minigames.camps import _close_plate, _protected

        if getattr(ui.device.image, 'shape', ()) != (720, 1280, 3):
            return None, None
        previous = ui.device.image[60:600:8, 150:1100:8].copy()
    for _ in ui.loop(skip_first=False, timeout=Timer(3.2, count=3)):
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM):
            return None, None
        # PL12039: a single unrecognised heading 270 ms after stopping
        # aborted the entire drive. Wait for a new pair without walking.
        if not escort_hud(ui):
            last = last_turn = last_camera = last_position = last_view = None
            continue
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if rear_spec:
            image = ui.device.image
            if (getattr(image, 'shape', ()) != (720, 1280, 3) or fix.plane != rear_spec.plane or not fix.local
                    or ui.is_mounted() or ui.is_flying() or ui.is_field_combat() or ui.is_auto_fighting()
                    or ui.is_combo() or enemy_bars(image) or _protected(ui) or _close_plate(image)):
                return None, None
            view = image[60:600:8, 150:1100:8]
            if np.count_nonzero(cv2.absdiff(previous, view).max(axis=2) > 20) < 8:
                continue
            previous = view.copy()
        if (fix.position is None or not getattr(fix, 'local', True)
                or fix.similarity < .68 or fix.inlier < .42):
            last = last_turn = last_camera = last_position = last_view = None
            continue
        camera = fix.camera
        if camera is None and hint is not None and rear_spec is None and reference is None:
            # Wave 11 20113 14:54:22-26: after the turn towards the Dulu the cone sank into
            # the faded lower-left of the minimap and read nothing for 4 s while the 9 m
            # marker sat mid-screen. Use the bearing just turned to.
            camera = hint
        paired = reference is not None and game_lang() == 'cn'
        compass = rear_spec is not None and rear_spec.id == 20004
        if camera is None and not paired and not compass:
            last_camera = None
            continue
        if compass:
            from tasks.explore.minigames.dulu_compass import east_bearing

            markers = list(_markers(ui.device.image, include_distant=True, minimum=22))
            measured = east_bearing(markers, fix)
            paired = measured is not None
            if paired:
                camera = measured
            # 20004 11:09:33-37 (wave 7b): the east Dulu had left their spawns, the
            # references never agreed and the 9 m Dulu was never read. The cone
            # reader no longer takes icon glow for the cone (c58cdf0c): keep it.
        elif rear_spec and rear_spec.id == 20111 and paired:
            from tasks.explore.minigames.dulu_meadow import western_pair

            markers = list(_markers(ui.device.image, include_distant=True))
            measured = western_pair(markers, fix)
            paired = measured is not None
            if paired:
                camera = measured
        elif paired:
            markers = list(_markers(ui.device.image, include_distant=True))
            paired = any(m.distance >= 25 for m in markers)
            if paired:
                camera = _reference_camera(markers, fix.position, reference)
                if camera is None:
                    # Wave 9 12054 13:11:29-32: the 8 m Dulu was in view but no single
                    # far reference matched; the cone reader is good enough (c58cdf0c).
                    camera, paired = fix.camera, False
        else:
            markers = list(_markers(ui.device.image, include_distant=True, minimum=16))
        if camera is None:
            # On the second approach a lone far disc can precede both
            # markers. The raw cone may authorise looking toward the
            # spawn, never an early step or a single-marker projection.
            if (rear_spec and fix.camera is not None and last_view and last_view.camera is not None
                    and abs(angle_diff(last_view.camera, fix.camera)) < 8
                    and math.dist(last_view.position, fix.position) <= .55
                    and abs(angle_diff(bearing(fix.position, expected), fix.camera)) > 15.):
                return None, bearing(fix.position, expected)
            last_view = fix
            last_camera = None
            continue
        last_view = None
        if markers:
            ui._dulu_marker_seen = True
        if not paired and not compass:
            camera = _after_turn(ui, camera)
        if not paired and not compass and _cone_flip(ui, camera):
            last = last_turn = last_camera = None
            continue
        point, turn = _track(markers, fix.position, camera, expected,
                             seen=None if paired or rear_spec else seen, pen=pen, lost=lost)
        lost = 0 if point else lost + 1
        # PL12054: the cone disappeared after a turn. Require two complete
        # pairs in the new view. Never combine one pair with one cone.
        if (last_camera is not None and last_reference == paired and abs(angle_diff(last_camera, camera)) < 8
                and math.dist(fix.position, last_position) <= .55):
            ui.map_camera = (camera + GotoController.CONE_OFFSET) % 360
            if point and last and math.dist(point, last) <= 1.6:
                if paired:
                    logger.info(f'T26: confirmed two markers, camera={camera:.1f}° at {fix.position}')
                return point, None
            if turn and turn == last_turn:
                return None, (camera + turn) % 360
            if (rear_spec and not (point or last or turn or last_turn)
                    and abs(angle_diff(bearing(fix.position, expected), camera)) > 15.):
                return None, bearing(fix.position, expected)
        last, last_turn, last_camera, last_position = point, turn, camera, fix.position
        last_reference = paired
    return None, None


def _closer_look(ui, spec, expected):
    """Step to 7 m from the last fix, only on two fresh, safe, local frames of the challenge plane."""
    from tasks.combat.enemy import enemy_bars
    from tasks.explore.minigames.camps import _close_plate, _protected

    previous = None
    for _ in ui.loop(skip_first=False, timeout=Timer(2., count=3)):
        image = ui.device.image
        if (getattr(image, 'shape', ()) != (720, 1280, 3) or not ui.is_in_main() or ui.appear(POPUP_CONFIRM)
                or ui.is_mounted() or ui.is_flying() or ui.is_field_combat() or ui.is_auto_fighting()
                or ui.is_combo() or enemy_bars(image) or _protected(ui) or _close_plate(image)
                or not escort_hud(ui)):
            return False
        fix = ui.minimap.update(image, rotation=False)
        if (fix.plane != spec.plane or not fix.local or fix.position is None or fix.camera is None
                or not (fix.similarity >= .68 and fix.inlier >= .42)):
            return False
        sample = image[60:600:8, 150:1100:8]
        if previous is None or np.count_nonzero(cv2.absdiff(previous, sample).max(axis=2) > 20) < 8:
            previous = sample.copy()
            continue
        here, gap = fix.position, math.dist(fix.position, expected[:2])
        ui.map_camera = (fix.camera + GotoController.CONE_OFFSET) % 360
        if gap > 7.5:
            target = tuple(e + (h - e) * 7. / gap for e, h in zip(expected[:2], here))
            logger.info(f'T26: no pair after the circle, step from {here} to {target} for a closer look')
            _step(ui, here, target)
        else:
            ui.camera_set(bearing(here, expected), threshold=10, trials=0)
            _turned(ui, bearing(here, expected))
        return True
    return False


def _reacquire(ui, expected, budget, reference=None, *, rear_spec=None, seen=None, pen=None, closer=False):
    hint = None
    # Any Dulu marker on screen during the search (drive_dulu pushes on blind only after none at all)
    ui._dulu_marker_seen = False
    for attempt in range(4):
        if budget.reached():
            break
        if rear_spec:
            point, aim = _observe(ui, expected, reference, rear_spec=rear_spec)
            if point is None and aim is None and closer and not attempt and _closer_look(ui, rear_spec, expected):
                # Live 10:55:26-29 12054: after a circle round the second Dulu (10 m from
                # the pen) the strict observation found no pair and the round was dropped.
                # One step back towards the last fix on a safe fresh frame, then the same
                # strict reading again.
                point, aim = _observe(ui, expected, reference, rear_spec=rear_spec)
            if point is None and aim is None:
                return None
        else:
            point, aim = _observe(ui, expected, reference, seen=seen, pen=pen, hint=hint)
        if point:
            here = ui.minimap.position
            # At PL12039 a marker near the edge projected 3.9 m sideways. After centring,
            # it was 0.2 m from the original position. Confirm the location before sidestepping.
            if (not attempt and here and math.dist(point, expected[:2]) > 2.5
                    and abs(math.dist(here, point) - math.dist(here, expected[:2])) < 2
                    and abs(angle_diff(bearing(here, point), ui.map_camera)) >= 12):
                aim = bearing(here, expected)
            else:
                return point
        if attempt == 3 or not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or not escort_hud(ui):
            break
        if aim is None:
            if not ui.minimap.position or attempt:
                break
            aim = bearing(ui.minimap.position, expected)
        elif not point and ui.minimap.position and ui.map_camera is not None:
            # PL20002: the approach ended looking almost directly away from
            # the pen. Spend one turn on the known bearing instead of three
            # 36 degree turns when both arrow readings corroborate its side.
            target = bearing(ui.minimap.position, expected)
            delta = angle_diff(target, ui.map_camera)
            # Live 12-19 07:53:32-38 20003 and 12-16 22:05:57 20004: the rear walk ended with the
            # camera 170-179 degrees off the Dulu. Its marker sat on the bottom edge, the edge hint
            # picked a side and three turns swept away from it. Behind the camera, turn to it.
            if (65 <= abs(delta) < 150 and delta * angle_diff(aim, ui.map_camera) > 0) or abs(delta) >= 150:
                aim = target
        if hint is not None and ui.map_camera is not None:
            # Live 17:01:32-38 20004: the edge arrow said left, the expected spot said right;
            # the camera swung 350 -> 26 -> 351 and never saw the Dulu. Keep sweeping the
            # way the previous turn went instead of undoing it.
            before = angle_diff(hint, ui.map_camera)
            now = angle_diff(aim, ui.map_camera)
            if before * now < 0 and abs(now) > 15.:
                aim = (hint + (36. if before > 0 else -36.)) % 360.
        logger.info(f'T26: looking for the moving Dulu at {aim:.0f}°')
        # camera_set runs trials+1 iterations. Two consecutive 25° commands on delayed
        # video moved the camera from 22° through the target to 313°. Allow one per reading.
        ui.camera_set(aim, threshold=10, trials=0)
        _turned(ui, aim)
        hint = aim
    return None


def _lineup(here, animal, pen, *, tight=False, way=0):
    """Return a point behind the animal, following an arc when a direct move crosses its flight zone.

    Args:
        way: 1 or -1 to go round the animal that way even when the other way is shorter
    """
    dx, dz = animal[0] - pen[0], animal[1] - pen[1]
    length = max(math.hypot(dx, dz), .01)
    ux, uz = dx / length, dz / length
    rx, rz = here[0] - animal[0], here[1] - animal[1]
    behind = rx * ux + rz * uz
    # A 1.7 m miss at 4 m sends the animal 23 degrees off course. In
    # PL12039 it veered left across the entrance on the third push.
    # Live 06:35-06:36 20002: within 8-14 m of the pen the 9 m circles alternated with short
    # drives for 40 s, the Dulu slid round the pen and was lost at 7.9 m. Near the pen, accept
    # a looser line and circle tighter so the push gets made.
    close = tight and length <= 12.
    if behind > 1 and abs(rx * uz - rz * ux) <= (min(2.5, max(1., .30 * behind)) if close
                                                   else min(1.7, max(.8, .20 * behind))):
        return None
    # The 5.5 m rear approach made 12039's first animal flee before the player lined up.
    # Stay about 9 m away and advance in at most 45 degree arcs until directly behind it.
    current = bearing(animal, here)
    delta = angle_diff(bearing(pen, animal), current)
    if way and delta * way < 0:
        delta = 45. * way
    angle = math.radians(current + max(-45., min(delta, 45.)))
    radius = 6.5 if close else 9.
    return animal[0] + math.sin(angle) * radius, animal[1] + math.cos(angle) * radius


def pen_gaps(spec, pen, walk):
    """
    The ways into a pen fenced with rails: the free arcs round its centre, 30 degrees or wider.

    Rails (6040801/6040810, 3.4 m long, world_item aabb) and the board (6040808) within 4.5 m count as tangential
    segments; the navmesh holes 3-5 m out (20004: the covered wagon to the south-east) block the rest. 20004 has an
    east (70-117) and a west (258-291) way in; the player stood inside the ring from both on the recorded rounds.

    Returns:
        list: (centre bearing, half width) of each way in, empty without rails or a navmesh
    """
    mesh = getattr(walk, 'mesh', None)
    rails = [o for o in spec.objects_by_spawner(6040801, 6040810, 6040808)
             if math.dist(spec.object_world_pos(o)[:2], pen[:2]) <= 4.5]
    if mesh is None or not any(o.spawner != 6040808 for o in rails):
        return []
    blocked = [False] * 360
    for o in rails:
        p = spec.object_world_pos(o)
        r = max(math.dist(p[:2], pen[:2]), .5)
        a = bearing(pen[:2], p[:2])
        h = math.degrees(math.atan((.5 if o.spawner == 6040808 else 1.7) / r))
        for d in range(int(a - h), int(a + h) + 1):
            blocked[d % 360] = True
    for d in range(360):
        for r in (3., 4., 5.):
            q = (pen[0] + r * math.sin(math.radians(d)), pen[1] + r * math.cos(math.radians(d)))
            heights = [float(mesh.height(tr, q)) for tr in mesh.candidates(q, radius=.3) if mesh.contains(tr, q)]
            if not any(abs(y - pen[2]) < 1.2 for y in heights):
                blocked[d] = True
    if all(blocked) or not any(blocked):
        return []
    start = blocked.index(True)
    gaps, run = [], None
    for k in range(1, 361):
        d = (start + k) % 360
        if not blocked[d] and run is None:
            run = k
        elif blocked[d] and run is not None:
            width = k - run
            if width >= 30:
                gaps.append((((start + run) + width / 2. - .5) % 360, width / 2.))
            run = None
    return gaps


def _gap_aim(animal, pen, gaps):
    """
    Near a railed pen, slide the Dulu round towards a way in before pushing it at the centre.

    Live 12-19 17:29:59-17:30:31 20004 (4/5 at 150 s): the fifth Dulu, 4.4-5.3 m from the centre, drifted from the
    east way in into the rail on the north-east while the circle behind it ran into the wagon; the clock ran out.
    Inside a way in (or farther than 7 m) the push goes at the centre as before.
    """
    if not gaps:
        return None
    gap = math.dist(animal[:2], pen[:2])
    if gap > 7. or gap < 2.:
        return None
    current = bearing(pen, animal)
    centre, half = min(gaps, key=lambda g: abs(angle_diff(g[0], current)))
    delta = angle_diff(centre, current)
    if abs(delta) <= max(half - 5., 5.):
        return None
    a = math.radians(current + max(-40., min(delta, 40.)))
    radius = max(4.5, gap)
    return pen[0] + radius * math.sin(a), pen[1] + radius * math.cos(a)


def _rear_variants(animal, rear):
    """Rears a little nearer, farther or round the animal from the planned one, nearest first."""
    radius = math.dist(animal, rear)
    angle = bearing(animal, rear)
    for turn in (0., -10., 10., -20., 20.):
        for scale in (1., .85, 1.15):
            if not (turn or scale != 1.):
                continue
            a = math.radians(angle + turn)
            yield animal[0] + math.sin(a) * radius * scale, animal[1] + math.cos(a) * radius * scale


def _drive_target(here, animal, pen):
    """Aim for the line behind the animal before it flees. Running at its side bends the drive away."""
    dx, dz = animal[0] - pen[0], animal[1] - pen[1]
    distance = math.hypot(dx, dz)
    if distance < 1:
        return animal
    ux, uz = dx / distance, dz / distance
    behind = (here[0] - animal[0]) * ux + (here[1] - animal[1]) * uz
    correction = min(3.0, behind * .4) if behind >= 4 else 0
    return animal[0] + ux * correction, animal[1] + uz * correction


def _lane_clearance(animal, aim, props):
    """Closest prop along the open segment. Props beyond the animal or pen do not count."""
    x, z = animal[:2]
    dx, dz = aim[0] - x, aim[1] - z
    length = math.hypot(dx, dz)
    if length < 1:
        return math.inf
    return min((abs((px - x) * dz - (pz - z) * dx) / length for px, pz in props
                if 0 < (px - x) * dx + (pz - z) * dz < length * length), default=math.inf)


def _flank_clearance(start, end, obstacles):
    """Include the endpoints: a prop beside a turn matters even outside the open segment."""
    return min(_lane_clearance(start, end, obstacles),
               min((math.dist(p, q) for p in (start, end) for q in obstacles), default=math.inf))


def _rear_lane(ui, walk, start, end, props, others, radius):
    """Keep the original rear leg or its shortcut on one unobstructed ground segment."""
    from tasks.explore.minigames.cage_route import _floor
    from tasks.explore.minigames.herd_route import _dry_lane

    if (math.dist(start, end) < .5 or _flank_clearance(start, end, props) < 1.65
            or _flank_clearance(start, end, others) < 6.75 or not _dry_lane(ui, walk, start, end)):
        return False
    heights = _floor(walk.mesh, start), _floor(walk.mesh, end)
    plan = walk.plan(start, end, radius=radius, heights=heights)
    return plan.status == 'straight' and plan.points == [end]


def short_rear(ui, spec, spawn, side, rear, props):
    """End the sprint earlier only where the full 3.25m stopping area is dry and clear."""
    from tasks.explore.minigames.cage_route import _floor
    from tasks.explore.minigames.herd_route import _dry_lane

    if (spec.type != 26 or game_lang() != 'cn' or not ui._has_nav_context()
            or ui.minimap.plane != spec.plane or not props):
        return None
    # PL12054's first stop at (-10.9,-520.5) has no floor. The third
    # animal on both maps has no measured approach yet.
    if (spec.plane, spec.id, spawn[:2]) not in (
        (101000, 20115, (728.884, -78.418)), (101000, 20115, (754.306, -111.535)),
        (100000, 12054, (-8.39, -481.398)),
    ):
        return None
    animals = [spec.object_world_pos(o)[:2] for o in spec.objects_by_tag('qibo') if o.spawner == 112]
    walk = ui.nav_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    if (mesh is None or mesh.tags is None or mesh.vertex_y is None or len(animals) != 3 or spawn[:2] not in animals
            or not _rear_lane(ui, walk, side[:2], rear[:2], props, animals, 3.25)):
        return None
    height = _floor(mesh, rear[:2])
    if abs(height - spawn[2]) > 1.25:
        return None
    for i in range(16):
        angle = math.tau * i / 16
        rim = rear[0] + 3.25 * math.sin(angle), rear[1] + 3.25 * math.cos(angle)
        if (not _dry_lane(ui, walk, rear[:2], rim) or abs(_floor(mesh, rim) - height) > 1.
                or _flank_clearance(rear[:2], rim, props) < 1.65
                or _flank_clearance(rear[:2], rim, animals) < 6.75 - 1e-6):
            return None
    # PL20115's first rear stands .89m above the spawn. Store the
    # stopping point's own height so the subsequent check compares like floors.
    return *rear[:2], height


def _early_target(here, animal, aim, *, paired=False):
    """Cross the 6m flight boundary inside the same 20% alignment tolerance as _lineup."""
    length = math.dist(animal, aim[:2])
    if length < 10.:
        return None
    ux, uz = (animal[0] - aim[0]) / length, (animal[1] - aim[1]) / length
    dx, dz = here[0] - animal[0], here[1] - animal[1]
    behind, lateral = dx * ux + dz * uz, abs(dx * uz - dz * ux)
    if not (8.8 if paired else 9.) <= behind <= 12.25 or lateral > (1.6 if paired else 3.):
        return None
    # Aim 4.3m behind the marker. At 6m the residual lateral error
    # scales by (6-4.3)/(behind-4.3). Allow .55m drift and .8m
    # marker uncertainty before committing the ordinary capped pulse.
    if 1.7 * (lateral + .8) / (behind - .55 - 4.3) > 1.2:
        return None
    return animal[0] + 4.3 * ux, animal[1] + 4.3 * uz


def _rear_opening(ui, spec, spawn, animal, aim, rear, props):
    """Use a measured first push or finish the original 1.5m approach and remeasure."""
    from tasks.explore.minigames.cage_route import _floor

    here = ui.minimap.position
    walk = ui.nav_walk(spec.plane)
    height, tracked = _floor(walk.mesh, here), ui.nav_height_here(here)
    if (height is None or math.dist(here, rear[:2]) > 3.25 or ui.nav_gate_at(spec.plane, here)
            or abs(height - rear[2]) > 1.5 or (tracked is not None and abs(height - tracked) > 1.25)):
        return False
    others = [spec.object_world_pos(o)[:2] for o in spec.objects_by_tag('qibo') if spec.object_world_pos(o) != spawn]
    target = _early_target(here, animal, aim)
    if (target is None and spec.id == 20115 and spec.plane == 101000 and game_lang() == 'cn'
            and spawn[:2] == (754.306, -111.535) and aim[:2] == (720.446, -110.24)
            and math.dist(here, (763.93, -110.)) <= .55 and math.dist(animal, spawn[:2]) <= .85
            and (696.8, -115.21) in others and ui.map_camera is not None):
        # 08:11:31–32: after two 9m/67m pairs the longitudinal
        # distance was 8.87m. The additional rear walk merged both
        # discs. Recheck the current projection before moving.
        markers = list(_markers(ui.device.image, include_distant=True))
        camera = _reference_camera(markers, here, (696.8, -115.21))
        if (camera is not None and abs(angle_diff(camera + GotoController.CONE_OFFSET, ui.map_camera)) <= 1.
                and sorted(m.distance for m in markers) == [9, 67]):
            projected, _ = _track(markers, here, camera, spawn)
            if projected and math.dist(projected, animal) <= .20:
                target = _early_target(here, animal, aim, paired=True)
    if (target is not None and math.dist(animal, spawn[:2]) <= 1.6
            and _rear_lane(ui, walk, here, target, props, others, .6)):
        logger.info(f'T26 pl={spec.id}: starting the first push from {here} towards {target}')
        return target
    if not _rear_lane(ui, walk, here, rear[:2], props, [*others, animal], 1.5):
        return False
    logger.info(f'T26 pl={spec.id}: finishing the original rear approach before the first push')
    return ui._mg_move_to(spec.plane, rear, threshold=1.5, allow_fly=False, timeout=14.)


def _flank_batch(ui, spec, here, legs, props, animals=()):
    """Certify the actual ground chords, including every turn the sprint will take."""
    from tasks.explore.minigames.cage_route import _floor, _samples
    from tasks.map.route.walk import load_walk

    # The static walk grid: live 12-20 05:28:15 12040 stood at the talk point with the 对话 row up, and cells
    # learned blocked from earlier stuck walks (Dulu bumps at (0, 509) and (-2, 511)) refused the first leg east,
    # so the talk was dropped. The fences, the Dulu and the closed gates are checked below.
    if ui.nav_walk(spec.plane) is None:
        return None
    walk = load_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.vertex_y is None or mesh.tags is None:
        return None
    floor = _floor(mesh, here)
    if floor is None or abs(floor - spec.pos[2]) > 1.:
        return None
    batch = []
    for point, threshold in legs:
        if (not 1. <= math.dist(here, point) <= 18.
                or not ui.nav_flight_clear_of_gates(spec.plane, here, point)
                or _flank_clearance(here, point, props) < 1.65
                or _flank_clearance(here, point, animals) < 6.75):
            return None
        line = walk.line(here, point)
        if line.is_blocked or line.water or line.steep:
            return None
        last = floor
        for sample in _samples(here, point, .5):
            y = _floor(mesh, sample)
            if y is None or abs(y - last) > .5 or abs(y - spec.pos[2]) > 1.:
                return None
            last = y
        # A mesh or grid detour can cross the animal even though the
        # intended segment was clear. Retain the normal planner instead.
        path = walk.plan(here, point, radius=threshold, heights=(floor, last))
        if path.status != 'straight' or path.points != [point]:
            return None
        batch.append(((*point, last), threshold))
        here, floor = point, last
    return batch


def pen_flank(ui, spec, *, animal=None):
    """PL12040: approach Guagua outside the fence, then skirt the first animal on the east."""
    if (spec.id != 12040 or spec.plane != 100000 or spec.type != 26 or game_lang() != 'cn'
            or not ui._has_nav_context() or getattr(ui.minimap, 'plane', None) != spec.plane):
        return None
    npcs = spec.objects_by_tag('npc')
    pens = spec.objects_by_tag('trigger')
    animals = [spec.object_world_pos(o)[:2] for o in spec.objects_by_tag('qibo') if o.spawner == 112]
    if len(npcs) != 1 or npcs[0].spawner != 6041161 or len(pens) != 1 or len(animals) != 3:
        return None
    npc = spec.object_world_pos(npcs[0])
    pen = spec.object_world_pos(pens[0])
    props = [spec.object_world_pos(o)[:2] for o in spec.objects_by_spawner(6040750, 6021850, 6040808, 6021860)]
    here = ui.minimap.position
    if (here is None or (-9.1, 502.) not in props or (-11.5, 506.162) not in animals
            or math.dist(npc[:2], (-7.744, 502.186)) > .2 or math.dist(pen[:2], (-12.591, 496.007)) > .2):
        return None
    # From the old talk point (-10.13,502.56), the first spawn was
    # only 3.85m away and the line east passed 0.81m from the fence.
    # Go around the southern end before the countdown brings the herd in.
    stand = (-5.83, 501.45)
    if animal is None:
        if (math.dist(here, spec.pos[:2]) > 2.5 or math.dist(stand, npc[:2]) > 2.15
                or min(math.dist(stand, p) for p in animals) < 7.25):
            return None
        return _flank_batch(ui, spec, here, [((-4.65, 483.7), 1.), ((-4.55, 500.1), 1.), (stand, .4)], props)
    if (animal[:2] != (-11.5, 506.162) or math.dist(here, stand) > 1.
            or math.dist(here, npc[:2]) > 2.6):
        return None
    # Y's old second leg was replanned through (-7.52,510.94) and
    # carried us within 2.74m of the spawn. The new last leg stays
    # at least 9m away and still ends on the original 10m rear axis.
    side = (2., 510.)
    rear = tuple(x + 10. * (x - y) / math.dist(animal[:2], pen[:2]) for x, y in zip(animal[:2], pen))
    if (abs(angle_diff(bearing(here, side), bearing(here, animal))) < 86.
            or _flank_clearance(side, rear, animals) < 9.):
        return None
    return _flank_batch(ui, spec, here, [(side, 1.5), (rear, 1.5)], props, animals)


def _entry_aim(animal, pen, props):
    """Bias the next push past a prop and return to the pen axis as soon as the path opens."""
    dx, dz = pen[0] - animal[0], pen[1] - animal[1]
    distance = math.hypot(dx, dz)
    gap = _lane_clearance(animal, pen, props)
    if distance <= 4. or gap >= 1.65:
        return pen
    # Prefer the smallest useful correction. Cap it near 12 degrees, so that
    # an unexpected new position cannot cause a large reversal near the pen.
    best = pen
    # A half-metre step skips the gap between the fence and barrels on
    # PL12039. At 1.25 m the projected line clears both by at least 1.7 m.
    for metres in (.25, .5, .75, 1., 1.25, 1.5, 1.75, 2.):
        scale = metres / distance
        if scale > .21:
            break
        for side in (-scale, scale):
            candidate = (pen[0] + side * dz, pen[1] - side * dx)
            clearance = _lane_clearance(animal, candidate, props)
            if clearance > gap:
                best, gap = candidate, clearance
        if gap >= 1.65:
            break
    return best


def _intended(distance):
    """Metres one _step is meant to cover towards a destination this far away."""
    return max(.15, distance - .25) if distance < 2 else min(6., distance - .65)


def _step(ui, here, dest, hop=False):
    """Release within the same touch sequence. A delayed cloud frame must never extend the drive."""
    heading = bearing(here, dest) - ui.map_camera
    distance = math.dist(here, dest)
    if distance < 2 and not hop:
        walk_pulse(ui.device, heading, round(1000 * _intended(distance) / MotionModel.WALK_SPEED))
    else:
        touch = TouchBuilder(ui.device, contact=CONTACT_JOYSTICK)
        touch.down(*JOYSTICK_CENTER).commit().wait(30)
        for scale in (.35, .7, 1.):
            touch.move(*angle_to_point(heading, scale * RADIUS_RUN)).commit().wait(15)
        if hop:
            # PL20002 14:58: a knee-high rope fence round the wheat field held
            # every circle step. Jump once while the stick is held.
            logger.info('T26: jump over a low fence on the way to the rear')
            touch.down(*JUMP_BUTTON, contact=CONTACT_CAMERA).commit().wait(60).up(contact=CONTACT_CAMERA).commit()
        travel = _intended(max(distance, 2.))
        touch.wait(round(1000 * travel / MotionModel.RUN_SPEED)).up().commit().send()
        ui.device.stuck_record_clear()
    if game_lang() != 'cn':
        ui._mg_settle(.55)
        return
    # PL20115: after release, fresh frames at +.53 and +1.11s
    # were followed by two more waits before reading the pen count.
    # Use the first fresh frame after the coast. _herd_advanced and
    # _observe still independently confirm any delivery or next step.
    coast = Timer(.55).start()
    for _ in ui.loop(skip_first=False, timeout=(3., 1)):
        if coast.reached() or not ui.is_in_main() or ui.appear(POPUP_CONFIRM):
            break


def drive_dulu(ui, spawn, pen, *, budget, delivered, props=(), reference=None, rear_plan=None, meadow=None,
               gaps=()):
    """Reacquire after each sidestep or push. Only the game counter can confirm arrival."""
    from tasks.explore.minigames.dulu_compass import meadow_reference

    compass = meadow_reference(ui, spawn, pen) if not (reference or rear_plan or meadow or props) else None
    expected = spawn[:2]
    last = None
    last_circle = False
    stalls = 0
    blind = 0
    reviewed = 0
    north = None
    circled = None
    hop = jumped = False
    jumps = 0
    way, reversed_arc = 0, False
    # The walk to the rear turned the camera: no reference for the cone guard yet
    _turned(ui)
    plain = not (reference or rear_plan or meadow or north or compass)
    if spawn[:2] == (-8.39, -481.398) and pen[:2] == (2.153, -492.812) and reference is not None:
        from tasks.explore.minigames.dulu_gate import north_aim, north_opening, north_pen, safe_step

        north = north_pen(ui, spawn, pen, reference, props)
    if meadow:
        from tasks.explore.minigames.dulu_meadow import WEST, clear_entry, first_meadow, would_scatter

        if not first_meadow(meadow, spawn, pen, props) or reference is not None or rear_plan:
            return False
        reference = WEST
    # Wave 9 20113 13:04:12: 15 short circle/drive steps ran out while the Dulu still
    # gained on the pen. The game timer (budget) is the real limit.
    for _ in range(25):
        if budget.reached():
            break
        animal = None
        if (last is None and not rear_plan and reference is None and spawn[:2] == (-2.984, -509.985)
                and pen[:2] == (2.153, -492.812) and game_lang() == 'cn'):
            from tasks.explore.minigames.dulu_overlap import review_overlap

            animal = review_overlap(ui, spawn, pen, budget)
            if animal is False:
                return False
        if meadow or rear_plan or north or compass:
            animal = _reacquire(ui, expected, budget, reference, rear_spec=meadow or north or compass or rear_plan[0],
                                **({'closer': True} if last_circle else {}))
            if not animal or budget.reached():
                return False
        elif animal is None:
            animal = _reacquire(ui, expected, budget, reference, seen=last is not None, pen=pen)
            if (not animal and last is not None and not last_circle and reference is None
                    and spawn[:2] == (-2.984, -509.985) and pen[:2] == (2.153, -492.812)):
                from tasks.explore.minigames.dulu_grass import recover_first

                animal = recover_first(ui, spawn, pen, props, expected, last, budget)
            if (not animal and last is not None and not last_circle and reference is None
                    and spawn[:2] == (728.884, -78.418) and pen[:2] == (720.446, -110.24)):
                from tasks.explore.minigames.dulu_ridge import recover_first

                animal = recover_first(ui, spawn, pen, props, expected, last, budget)
        if (not animal and not budget.reached() and last is not None and blind < 2
                and getattr(ui, '_dulu_marker_seen', True) is False
                and ui.minimap.position is not None and math.dist(expected[:2], pen[:2]) <= 15.
                and math.dist(ui.minimap.position, expected[:2]) <= 9. and not delivered()):
            # Live 12-19 15:02:44-52 20003 (2/3 at 65.6 s): the third Dulu, pushed to 11 m from the pen,
            # was 5 m ahead and its marker vanished from the screen for good. It runs on along the
            # push: carry the last fix 2 m towards the pen and push again, twice at most.
            blind += 1
            a = math.radians(bearing(expected, pen))
            animal = (expected[0] + 2. * math.sin(a), expected[1] + 2. * math.cos(a))
            logger.info(f'T26: no Dulu marker after the push, pushing on towards the pen from {animal}')
        if not animal or budget.reached():
            logger.info('T26: no stable Dulu marker, checking the pen counter')
            return delivered()
        here = ui.minimap.position
        if last is not None and math.dist(here, last) < .45:
            stalls += 1
            if stalls >= 2:
                logger.warning('T26: no movement during two successive drives')
                return False
        else:
            stalls = 0
        if circled:
            start, end, kind = circled
            gain = math.dist(start, end) - math.dist(here, end)
            # A drive ends early on the Dulu it pushes (live 19:30:12 20113 gained 1.5 m
            # of 4.4 while the Dulu moved 2 m on). Only a near-zero drive is a wall.
            if gain < (.35 * _intended(math.dist(start, end)) if kind == 'circle' else 1.):
                # 14:58:33-59: eight circle steps bounced along the rope for 26 s.
                # Live 12-19 06:20:48 20004 and 06:35:22 20003: one weak step several steps after a
                # jump that worked ended the round (the Dulu was 17 m from the pen and closing).
                # Only a jump that gained nothing itself, or a fourth jump, means the rear is walled.
                if (jumped or jumps >= 3) and kind == 'circle' and not way and not reversed_arc:
                    # Live 12-19 16:15:44-55 20004 (2/5 at 49.9 s) and 13:38:53: the circle to the third
                    # Dulu's rear stopped at the same fence twice and the jump gained nothing. Go round
                    # the other side once before dropping the round.
                    reversed_arc = True
                    way = 1 if angle_diff(bearing(animal, end), bearing(animal, start)) < 0 else -1
                    logger.info('T26: the rear stays blocked after a jump, going round the other side')
                elif jumped or jumps >= 3:
                    logger.warning('T26: the rear stays blocked after a jump')
                    return False
                else:
                    hop = True
        aim = _gap_aim(animal, pen, gaps) or _entry_aim(animal, pen, props)
        rear = _lineup(here, animal, aim, tight=plain, way=way)
        if (rear and last is not None and not last_circle and reference is None and game_lang() == 'cn'
                and spawn[:2] == (728.884, -78.418) and pen[:2] == (720.446, -110.24)):
            from tasks.explore.minigames.dulu_ridge import east_review, recover_first

            if east_review(here, last, expected, animal, ui.map_camera):
                animal = recover_first(ui, spawn, pen, props, expected, last, budget, east=True)
                if not animal or budget.reached():
                    return False
                here = ui.minimap.position
                aim = pen
                rear = None
        opening = None
        if rear_plan:
            spec, behind = rear_plan
            rear_plan = None
            if math.dist(here, behind[:2]) > 1.5:
                opening = _rear_opening(ui, spec, spawn, animal, aim, behind, props)
                if opening is True:
                    continue
                if not opening:
                    return False
                rear = None
        bend = north_aim(here, animal, props, aim) if north and not opening else None
        if north and opening:
            aligned = north_opening(ui, north, here, animal, props, aim, opening)
            if aligned is False:
                return False
            if aligned:
                bend, opening = aligned
                logger.info(f'T26 pl=12054: align the first push with the northern gap, stop at {opening}')
        if bend:
            aim = bend
            rear = _lineup(here, animal, aim, tight=plain)
        reversing = rear is not None and last_circle and math.dist(rear, last) < 2.0
        if (north or compass) and reversing:
            # The old midpoint pushed inside the flight zone from the side.
            logger.info(f'T26 pl={(north or compass).id}: stopping before reversing the northern flank')
            return False
        if reversing or (meadow and ((rear is not None and would_scatter(here, animal, rear))
                                     or not clear_entry(ui, meadow, here, animal, aim, props))):
            # Opposite sidesteps on successive sightings indicate projection disagreement.
            # Centre the actual marker, then require a fresh double reading before moving.
            if meadow:
                # Wave 9 12:59:04-15: the Dulu went 23 -> 12.7 m from the pen in
                # four pushes, the second review ended a drive that was working.
                if reviewed >= 3 or budget.reached():
                    return False
                reviewed += 1
                logger.info('T26 pl=20111: check the Dulu and the gate again before closing in')
            ui.camera_set(bearing(here, animal), threshold=8, trials=0)
            _turned(ui, bearing(here, animal))
            centred, _ = (_observe(ui, animal, reference, rear_spec=meadow)
                          if meadow else _observe(ui, animal, reference))
            if not centred or budget.reached():
                return False if meadow else delivered()
            here, animal = ui.minimap.position, centred
            aim = _entry_aim(animal, pen, props)
            rear = _lineup(here, animal, aim, tight=plain)
            if meadow:
                # 11:17:04: the fallback arc would have ended only 2.82 m
                # from the animal. Never drive it sideways on an uncertain line.
                if not clear_entry(ui, meadow, here, animal, aim, props):
                    return False
                if rear is not None:
                    # Live 12-20 01:50:45-47 20111 (first round entered): four pushes brought the Dulu from 26 to
                    # 8.3 m off the pen, the player stood 3.7 m behind it and every arc round it crossed its flight
                    # zone, so the drive ended. Back off straight away from it and look again.
                    # 12-20 13:16:04 (run 34): 8.7 m off after the review and the arc still crossed the flight zone:
                    # back off to 10.5 m from anywhere inside 10 m.
                    gap = math.dist(here, animal)
                    if gap >= 10.:
                        return False
                    back = tuple(a + (h - a) * 10.5 / max(gap, .01) for a, h in zip(animal[:2], here[:2]))
                    logger.info(f'T26 pl=20111: back off to {back} before going round the Dulu')
                    _step(ui, here, back)
                    last = None
                    continue
            elif rear is not None and math.dist(rear, last) < 2.0:
                # Do not undo the entire previous sidestep. Use both projections to make
                # a smaller correction and close in on the line behind the animal.
                midpoint = tuple((a + b) / 2 for a, b in zip(expected, animal))
                rear = _drive_target(here, midpoint, aim)
        expected = animal
        last_circle = rear is not None
        if rear is not None:
            destination = rear
            action = 'circle'
        else:
            # Approach along the line through this animal. Recheck before taking another step
            # even if it runs off to one side or the fence blocks the rest of the line.
            destination = opening or _drive_target(here, animal, aim)
            action = 'drive'
        if bend and not safe_step(ui, north, here, animal, bend, destination, props, circle=last_circle):
            # Wave 7b 12054 11:14:24: the 9 m rear for the pushed second Dulu fell
            # on the navmesh hole at (-13.4, -479.5), so the dry-lane check refused
            # the whole drive. Try nearby rears on the same side before giving up.
            destination = next((p for p in _rear_variants(animal, destination) if action == 'circle'
                                and safe_step(ui, north, here, animal, bend, p, props, circle=True)), None)
            if destination is None:
                return False
        if bend and budget.reached():
            return False
        logger.info(f'T26: {action} from {here} towards {destination}, Dulu={animal}, aim={aim[:2]}, '
                    f'pen gap={math.dist(animal, pen[:2]):.1f}m')
        # Wave 11 20112 14:49:53-14:50:04: three drives from (31.7, 1250.7) slid 3.4 m sideways
        # along a ledge and gained under 1 m; drives get the same single jump.
        jump = hop
        if jump:
            _step(ui, here, destination, hop=True)
        else:
            _step(ui, here, destination)
        jumped = jump
        jumps += jump
        hop = False
        circled = (here, destination, action)
        if action == 'drive':
            # A push made: the next circle goes the short way again
            way = 0
        last = here
        if delivered():
            return True
        # PL12054 and PL20115: after the last push from 6.6 and 7.4 m
        # the HUD still showed 0/3 for one frame. It changed on the next
        # one, while searching for the vanished marker cost up to 21 s.
        # Check once more before panning, keeping the two-read rule.
        if (game_lang() == 'cn' and action == 'drive' and math.dist(animal, pen[:2]) <= 8.
                and not budget.reached() and ui.is_in_main() and not ui.appear(POPUP_CONFIRM) and escort_hud(ui)):
            # The counter loop reuses its first screenshot. PL12054's
            # first increase appeared 3.61s after release. Waiting here
            # avoids a 21s search for the vanished animal on the old 0/3.
            for _ in ui.loop(skip_first=False, timeout=Timer(4.5, count=2)):
                if ui.appear(POPUP_CONFIRM) or not ui.is_in_main() or budget.reached():
                    return False
                if delivered():
                    return True
                if not escort_hud(ui):
                    return False
    logger.warning('T26: drive budget exhausted')
    return False
