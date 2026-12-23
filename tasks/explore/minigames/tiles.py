"""One-stroke tiles. A single cell is only about 1.5 m, less than one jump."""
import math
import re
from collections import Counter
from dataclasses import replace

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CANCEL, POPUP_CONFIRM
from assets.explore.asset import (
    MG_BOWLING_LEAVE,
    MG_SUBMAP_CHALLENGE_CHECK,
    MG_SUBMAP_RESTART,
    MG_TILE_RESET_BODY,
    MG_TILE_RESET_CHECK,
)
from module.base.button import get_button
from module.base.lang import game_lang
from module.base.words import variants
from module.ocr.ocr import DigitCounter
from tasks.map.control.joystick import walk_pulse
from tasks.map.control.waypoint import GotoController, MotionModel
from tasks.map.resource.resource import angle_diff, bearing
from tasks.map.route.navmesh import WATER_TAG
from tasks.map.route.walk import load_walk


class TileCounter(DigitCounter):
    """Only repair a lost slash between a valid numerator and a two-digit board size."""

    def format_result(self, result):
        # PL20208: all 18 reads of 7/10 over the white grass were 7110.
        # _count also checks this denominator against the board, and
        # _progress requires the same expected count on another frame.
        match = re.fullmatch(r'([1-9][0-9]?)[1／]([1-9][0-9])', result.replace(' ', ''))
        if match:
            count, total = map(int, match.groups())
            if count <= total:
                return count, total - count, total
        return super().format_result(result)


OCR_TILE_COUNT = TileCounter((187, 249, 266, 274), name='OCR_TILE_COUNT')
OCR_TILE_COUNT_TIGHT = TileCounter((184, 248, 255, 276), name='OCR_TILE_COUNT_TIGHT')


def _tile_hud_on_bright_ground(image):
    """Confirm both HUD anchors against bright grass and crystals without permitting a click."""
    if getattr(image, 'shape', None) != (720, 1280, 3):
        return False

    def edges(gray):
        return cv2.addWeighted(gray, 1.75, cv2.GaussianBlur(gray, (0, 0), 1.5), -.95, 0.)

    # PL20208: 1/10 over the white grass. PL10193: 2/28 on a sunlit
    # crystal. Both labels slide in from the left with the same offset.
    offsets = []
    for asset, threshold in ((MG_SUBMAP_CHALLENGE_CHECK, .68), (MG_SUBMAP_RESTART, .60)):
        template = get_button(asset).templates[0]
        x, y, right, bottom = template.search
        gray = cv2.cvtColor(image[y:bottom, x:right], cv2.COLOR_RGB2GRAY)
        match = cv2.matchTemplate(edges(gray), edges(template.image_luma), cv2.TM_CCOEFF_NORMED)
        _, score, _, (u, v) = cv2.minMaxLoc(match)
        dx, dy = x + u - template.area[0], y + v - template.area[1]
        if score < threshold or not -6 <= dx <= 1 or abs(dy) > 1:
            return False
        offsets.append((dx, dy))
    return math.dist(*offsets) <= 1.


def _tile_reset_dialog(image):
    """The button is shared with bowling. The title and question must both be specific to this action."""
    from tasks.explore.minigames.runner import OCR_MG_DIALOG

    rows = (''.join(str(r.ocr_text or '').split()) for r in OCR_MG_DIALOG.detect_and_ocr(image))
    texts = [s.rstrip('?？') for s in rows if s not in ('X', 'x', '×')]
    # JP 挑戦放棄 / 現在の挑戦を諦めますか？ / キャンセル / 挑戦放棄
    expected = ('放弃挑战', '是否要放弃当前挑战', '取消', '放弃挑战')
    return len(texts) == len(expected) and all(
        text in [word.rstrip('?？') for word in variants(cn)] for text, cn in zip(texts, expected))


def entry_approach(path, plane=None):
    """Choose an exposed side with floor under both the staging point and the route endpoint."""
    if len(path) < 2:
        return None
    x, z, y = path[0]
    dx, dz = x - path[1][0], z - path[1][1]
    walk = load_walk(plane) if plane else None
    mesh = walk.mesh if walk is not None else None
    fallback = None
    for ax, az in ((dx, dz), (dz, -dx), (-dz, dx)):
        if any(math.hypot(x + ax - a, z + az - b) < 1.15 for a, b, _ in path[1:]):
            continue
        stage = x + ax * 1.5, z + az * 1.5, y
        if mesh is not None:
            # PL10172: the southern point is in a hole. Snapping it to the mesh costs a detour
            # around a wall. The west side is open, below a second layer 199 m higher.
            outside = _outside(path[0], stage)
            if any(not any(mesh.contains(tr, p) for tr in mesh.candidates(p, height=y))
                   for p in (stage[:2], outside)):
                continue
            if min(math.dist(outside, p[:2]) for p in path) < 2.5:
                continue
            # PL20208: the exposed western approach is in a pond and stops 1.76 m
            # from the starter. Its northern approach has ground at every sample.
            if mesh.tags is not None and any(
                not any(mesh.contains(tr, p) and mesh.tags[tr] != WATER_TAG
                        for tr in mesh.candidates(p, height=y))
                for p in (stage[:2], outside, (x + ax, z + az))
            ):
                if fallback is None:
                    fallback = stage
                continue
        return stage
    return fallback


def _outside(entry, stage):
    return tuple(round(a + 1.65 * (b - a), 3) for a, b in zip(entry[:2], stage[:2]))


def tile_route_target(target):
    """Route to the outside edge, before approaching the raised starter on foot."""
    from tasks.explore.minigames.data import minigame_spec, solve_t08_tile_walk

    spec = minigame_spec(target.ref)
    if spec is None or spec.type != 8:
        return target
    path = solve_t08_tile_walk(spec)
    stage = entry_approach(path or [], spec.plane)
    if stage is None:
        return target
    # Leave room for the route's stopping radius. Crossing the entry to get to the
    # staging point can already light two tiles on the route in (PL10172, 22:47:56).
    return replace(target, position=_outside(path[0], stage), height=stage[2])


def tile_portals(spec):
    """The solver emits the entrance, then the neighbour of the exit. Never walk across the gap."""
    pairs = {}
    for tile in spec.objects:
        if tile.tag.startswith('transmit'):
            pairs.setdefault(tile.tag, []).append(spec.object_world_pos(tile))
    return {start: end for pair in pairs.values() if len(pair) == 2 for start, end in (pair, pair[::-1])}


def _toward_next(here, tile, following, *, margin=.55):
    """Already past this centre but still following the next segment, before the next centre."""
    dx, dz = following[0] - tile[0], following[1] - tile[1]
    length = math.hypot(dx, dz)
    if not 1.2 <= length <= 1.8:
        return False
    px, pz = here[0] - tile[0], here[1] - tile[1]
    along = (px * dx + pz * dz) / length
    lateral = abs(px * dz - pz * dx) / length
    return 0.1 <= along <= length * 0.70 and lateral <= margin


def _at_portal_exit(pos, exit_tile, following):
    """A short coast is admissible only on the segment leaving the paired pad."""
    return (math.dist(pos, exit_tile[:2]) <= .70
            or (following is not None and _toward_next(pos, exit_tile, following, margin=.35)))


def _corner_aim(here, incoming, previous, target):
    """Rejoin a right-angle turn after sliding straight beyond its vertex."""
    if not (1.2 <= math.dist(incoming[:2], previous[:2]) <= 1.8
            and 1.2 <= math.dist(previous[:2], target[:2]) <= 1.8
            and .72 < math.dist(here, previous[:2]) <= 1.02):
        return None
    along = bearing(incoming, previous)
    if (abs(angle_diff(bearing(previous, here), along)) > 15.
            or not 80. <= abs(angle_diff(bearing(previous, target), along)) <= 100.):
        return None
    return tuple(a + .2 * (b - a) for a, b in zip(previous[:2], target[:2]))


def _tile_view(image):
    """Keep only the distant scenery above the board, clear of the HUD and player."""
    if getattr(image, 'shape', None) != (720, 1280, 3):
        return None
    gray = cv2.cvtColor(image[92:254, 254:994], cv2.COLOR_RGB2GRAY)
    return cv2.resize(gray, (370, 81), interpolation=cv2.INTER_AREA)


def _centre_matches(before, view):
    """Compare the distant centre when a nearby tree slides past the side of the frame."""
    patch = before[8:-8, 141:229]
    if patch.std() < 18.:
        return False
    _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(view[:, 125:245], patch, cv2.TM_CCOEFF_NORMED))
    return score >= .81 and abs(x - 16) <= 3 and abs(y - 8) <= 2


def _stride_camera(reference, previous, here, camera, view, older=None):
    """Reject a false turn only when the last measured stride and scenery agree."""
    if reference is None or view is None:
        return camera
    target, origin, direction, yaw, before = reference
    if (previous != target or before is None or abs(angle_diff(camera, yaw)) < 35.
            or not .9 <= math.dist(origin, here) <= 2.3 or math.dist(here, previous[:2]) > .8
            or abs(angle_diff(bearing(origin, here), direction)) > 15.):
        return camera
    # PL10176: facing 79 degrees, the cone flickered to 19 degrees for
    # several frames on tile 14. The same treeline moved by under 2 px.
    patch = before[8:-8, 16:-16]
    if patch.std() < 18.:
        return camera
    _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(view, patch, cv2.TM_CCOEFF_NORMED))
    if score >= .80 and abs(x - 16) <= 6 and abs(y - 8) <= 4:
        return yaw
    # PL10176 17:17:57: the left tree shifted by 12 px. The distant
    # centre stayed within 1 px of both prior views (.833 and .876).
    # Require two confirmed, aligned strides to use this narrower view.
    if older is not None and score >= .70 and abs(x - 16) <= 3 and abs(y - 8) <= 2:
        first, start, heading, prior_yaw, earlier = older
        if (earlier is not None and 1.2 <= math.dist(first[:2], target[:2]) <= 1.8
                and math.dist(first[:2], origin) <= .8 and .9 <= math.dist(start, origin) <= 2.3
                and abs(angle_diff(bearing(start, origin), heading)) <= 15.
                and abs(angle_diff(heading, direction)) <= 15.
                and abs(angle_diff(yaw, prior_yaw)) <= 5.
                and _centre_matches(before, view) and _centre_matches(earlier, view)):
            return yaw
    return camera


def _lit_entry_pair(image, fix, entry, incoming, neighbours):
    """Compare the two lit pads with the other visible pads on this same board."""
    if getattr(image, 'shape', None) != (720, 1280, 3) or fix.camera is None:
        return False
    # PL10193: the near side of the board extends past the screen. A side-on
    # view of the approach leaves both flanks and the far pad in frame.
    direction = fix.camera + GotoController.CONE_OFFSET
    if not 62. <= abs(angle_diff(bearing(entry, incoming), direction)) <= 115.:
        return False
    samples = {}
    blue = {}
    for tile in [entry, *neighbours]:
        distance = math.dist(fix.position, tile[:2])
        angle = math.radians(bearing(fix.position, tile) - direction)
        # 1280x720 walk camera, projected floor near the character's feet.
        x = round(640 + 145 * distance * math.sin(angle))
        y = round(592 - 56 * distance * math.cos(angle))
        if 388 <= y <= 660 and 340 <= x <= 925:
            samples[tile] = float(np.median(image[y - 13:y + 14, x - 17:x + 18]))
            crop = image[y - 24:y + 25, x - 28:x + 29]
            blue[tile] = float(np.median(cv2.subtract(crop[:, :, 2], crop[:, :, 0])))
    if incoming not in samples or entry not in samples:
        return False
    a, b = samples.pop(entry), samples.pop(incoming)
    # The counter proves two pads are lit. Reject an equally bright rival,
    # occlusion, or a scene change instead of assuming a fixed light colour.
    if len(samples) < 2 or abs(a - b) > 35.:
        return False
    if min(a, b) >= max(samples.values()) + 15.:
        return True
    # PL10193 at noon: unlit stone was as bright as a lit tile. Both
    # lit pads instead carried a blue glow (B-R 31..53 versus 15..20).
    first, second = blue.pop(entry), blue.pop(incoming)
    return (min(a, b) >= 150 and abs(first - second) <= 15
            and min(first, second) >= max(30., max(blue.values()) + 12.))


def claim_tile_chest(ui, spec, *, resume=False):
    """A late chest can survive a teleport. Never replay a cleared board just to open it."""
    from tasks.chest.chest import CHEST_INTERACTIONS
    from tasks.chest.indicator import chest_indicators

    chests = spec.objects_by_spawner(50030)
    if len(chests) != 1 or not ui.is_in_main() or ui._mg_is_challenge_hud() or ui.is_field_combat():
        return False
    pos = spec.object_world_pos(chests[0])
    if resume:
        # Only detour from the entrance for a visible reward close to the actual chest slot.
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if fix.position is None or fix.similarity < 0.68 or fix.inlier < 0.42:
            return False
        distance = math.dist(fix.position, pos[:2])
        if distance > 14 or not any(abs((i.distance or 0) - distance) < 2 for i in chest_indicators(ui)):
            return False
    for attempt in range(3):
        if not ui.is_in_main() or ui.is_field_combat() or ui._mg_is_challenge_hud():
            return False
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if fix.position is None or fix.similarity < 0.68 or fix.inlier < 0.42:
            return False
        distance = math.dist(fix.position, pos[:2])
        # PL10172: the row was legible at 2 m. At 1 m the world's black chest
        # indicator covered the first character. Turn to separate it from the row.
        if distance <= 2.45 and ui.interact_until_gone(CHEST_INTERACTIONS, wait=2.0, settle=0.6):
            ui.chest_count += 1
            return True
        if attempt == 2:
            break
        if distance <= 1.8 and fix.camera is not None:
            ui.joystick.camera_turn(91.)
            ui._mg_settle(0.7)
            ui._mg_face_nearby(pos)
        else:
            ui._mg_move_to(spec.plane, pos, threshold=1.5, allow_fly=False, speed='walk', timeout=15.)
    return False


class TileWalk:
    def __init__(self, ui, spec):
        self.ui = ui
        self.spec = spec
        self.portals = tile_portals(spec)
        # PL20208 shows 1/10. The two teleport pads move the player but neither counts.
        self.total = sum(o.spawner in (6040720, 8001520) and not o.tag.startswith('transmit')
                         for o in spec.objects)
        self.speed = MotionModel.WALK_SPEED
        self._hud = False
        self._last_fix = None
        self._last_heading = None
        self._stride = self._older_stride = None
        self._following = None
        self._retry_starter = False
        self._corner = None
        self._expected = None
        self._edge = None

    def _pulse(self, heading, seconds, *, hop=False):
        walk_pulse(self.ui.device, heading, round(seconds * 1000), hop=hop)

    def _step(self, target, previous):
        ui = self.ui
        portal = self.portals.get(target)
        # Reuse the last counter frame as the first of two fixes. The new frame must
        # still agree before the next pulse. No extra screenshots just for a turn.
        last, self._last_fix = self._last_fix, None
        stride, self._stride = self._stride, None
        older, self._older_stride = self._older_stride, None
        if last is None:
            stride = older = None
        corner, self._corner = self._corner, None
        edge, self._edge = self._edge, None
        origin = None
        seconds = 0.
        pulses = 0
        hopped = False
        settling = None
        entered = False
        for _ in ui.loop(skip_first=False, timeout=18.0 if previous is None else 10.0):
            if not ui.is_in_main():
                return False
            if settling is not None and not settling.reached():
                continue
            fix = ui.minimap.update(ui.device.image, rotation=False)
            here = fix.position
            if here is None or fix.similarity < 0.68 or fix.inlier < 0.42 or not getattr(fix, 'local', True):
                last = None
                continue
            # Do not steer off a single frame of coasting, a frozen global fix or an occluded minimap.
            prior, last = last, fix
            if prior is None or math.dist(prior.position, here) > 0.45:
                continue
            dist = math.dist(here, target[:2])
            if portal:
                # PL20208: entrance and exit are 5.25m apart. The counter
                # stays at 3/10 through the transfer and the following double
                # tile. Only two positions at the exit prove the transfer.
                if _at_portal_exit(here, portal, self._following):
                    if _at_portal_exit(prior.position, portal, self._following):
                        logger.info(f'T08 pl={self.spec.id}: portal exit at {here}, expected {portal[:2]}')
                        return True
                    continue
                # A stale image of the approach during the warp must not
                # prompt a second push or a walk back across the board.
                if dist <= .58:
                    entered = True
                if entered:
                    continue
            elif dist <= 0.58:
                return True
            elif pulses and self._expected and dist <= .80 and self._count() == self._expected:
                # The minimap rounds to ~0.8m. PL10176 lit 1/29 at .61m
                # and a centring push triggered tile two. PL20208 lit 5/10
                # at .78m on the return to a double tile. Require a real
                # increment and exclude any competing pad beside the segment.
                rivals = (self.spec.object_world_pos(o) for o in self.spec.objects
                          if o.spawner in (6040720, 8001520))
                if all(math.dist(here, p[:2]) > .85 for p in rivals if p not in (previous, target)):
                    logger.info(f'T08 pl={self.spec.id}: lit at {dist:.2f}m from centre, checking {self._expected}')
                    self._edge = target, self._expected
                    return True
            # PL20082: 8/18 was lit and the player had already travelled 0.90 m
            # towards tile 9. Backtracking to the centre would risk a second touch.
            # _progress still requires the correct count on this and another frame.
            if (not portal and pulses and self._following and dist <= 1.10
                    and _toward_next(here, target, self._following)):
                logger.info(f'T08 pl={self.spec.id}: coasted towards next tile, checking counter at {here}')
                return True
            if previous is not None and (dist > 2.4 or math.dist(here, previous[:2]) > 2.25):
                logger.warning(f'T08 pl={self.spec.id}: off path at {here}, expected {target[:2]}')
                return False
            correction = None
            if previous is not None:
                # The player must stay on the one-cell segment. PL20082 slid onto tile 9
                # during turn 11 -> 12. Both endpoint distances alone still looked legal.
                dx, dz = target[0] - previous[0], target[1] - previous[1]
                lateral = abs(dx * (here[1] - previous[1]) - dz * (here[0] - previous[0]))
                # PL20082: 8/18 appeared at (116.38,1155.39), .74m
                # outside the centre line. Only allow the *start* of the
                # next stride from that edge, while the same count is shown.
                margin = .72
                if (edge and not pulses and previous == edge[0] and math.dist(here, previous[:2]) <= .80
                        and self._count() == edge[1]):
                    margin = .80
                if lateral > margin * math.hypot(dx, dz):
                    # PL20082: 9/18 was confirmed at (114.56,1155.40), then
                    # the player coasted another 0.64m before turning. Never
                    # recover a sideways slip during a pulse or a changed count.
                    if corner and not pulses:
                        correction = _corner_aim(here, corner[0], previous, target)
                    if not correction or self._count() != corner[1]:
                        logger.warning(f'T08 pl={self.spec.id}: left tile segment at {here}, expected {target[:2]}')
                        return False
            # PL10172: the hop uses the third pulse but ends 0.60 m from the centre with
            # 1/14 lit. Spend one short step centring on the starter before the first turn.
            if pulses >= 3:
                count = self._count() if hopped else None
                if not hopped or count != (1, self.total) or dist > 1.35 or pulses >= 4:
                    logger.info(f'T08 pl={self.spec.id}: stopped at {here}, {dist:.2f}m off, count={count}')
                    return False
            if fix.camera is None or prior.camera is None or abs(angle_diff(fix.camera, prior.camera)) > 15.:
                continue
            if correction:
                heading = bearing(here, correction) - (fix.camera + GotoController.CONE_OFFSET)
                logger.info(f'T08 pl={self.spec.id}: rejoin corner from {here}, stick={heading:.0f}')
                self._pulse(heading, .40)
                settling = Timer(.55).start()
                last = None
                pulses += 1
                continue
            hop = False
            if origin is not None:
                moved = math.dist(here, origin)
                # The raised starter of PL10172 stopped two approaches 1.2 m away. A hop
                # is allowed only at its blocked edge. The first tile can light on the way
                # to the approach point, leaving 1/14 even while standing below the rim.
                # PL20208: sliding 0.81 m sideways along the bank closed only 0.10 m of the
                # gap. Check forward progress, with the wider water-to-tile hop gated by the HUD.
                gain = math.dist(origin, target[:2]) - dist
                if previous is None and pulses == 2 and abs(gain) < 0.25 and 0.8 <= dist <= 1.9:
                    count = self._count()
                    # At a dry starter the HUD can remain hidden until the hop. PL10172
                    # slid 0.52 m along the edge without getting closer, at 1.40 m range.
                    if (count or dist > 1.6 or self._hud) and count != (1, self.total):
                        return False
                    if ui.is_mounted() or ui.is_flying():
                        return False
                    hop = True
                if gain > 0.45 and not hopped:
                    observed = max(0.9, min(moved / seconds, 2.0))
                    self.speed = (self.speed + observed) / 2
            direction = bearing(here, target)
            camera = fix.camera
            if self.spec.id == 10176 and game_lang() == 'cn' and not hop and not pulses and not self.portals:
                view = _tile_view(ui.device.image)
                camera = _stride_camera(stride, previous, here, camera, view, older)
                if camera != fix.camera:
                    logger.info(f'T08 pl={self.spec.id}: unchanged view and stride, ignoring cone jump '
                                f'{camera:.0f}° to {fix.camera:.0f}°')
                self._stride = target, here, direction, camera, view
                self._older_stride = stride
            else:
                self._stride = self._older_stride = None
            heading = direction - (camera + GotoController.CONE_OFFSET)
            seconds = min(max((dist - 0.12) / self.speed, 0.2), 1.3)
            # On sharp turns one bad long pulse can cross an already lit diagonal. Cut
            # the first stride and let fresh fixes decide if a correction is still needed.
            if (previous is not None and not pulses and self._last_heading is not None
                    and abs(angle_diff(direction, self._last_heading)) >= 60.):
                seconds = min(seconds, 0.95)
            if (previous is not None and not pulses and self._following is not None
                    and 1.2 <= math.dist(target[:2], self._following[:2]) <= 1.8
                    and abs(angle_diff(direction, bearing(target, self._following))) >= 60.):
                # PL20082: 8 -> 9 was straight, but a 1.30s stride carried the
                # player 0.96m past the corner before the turn towards tile 10.
                # Leave room to remeasure. The normal segment and counter checks
                # still decide whether the player may turn.
                seconds = min(seconds, .95, max(.20, (dist - .08) / 1.55))
            if previous is not None and pulses and dist < 1.:
                # The last half-step is affected by minimap pixel rounding. At 0.83 m
                # remaining, another 0.72 s push passed the centre by a full metre.
                seconds = min(seconds, max(0.20, (dist - 0.28) / MotionModel.WALK_SPEED))
            self._last_heading = direction
            logger.info(f'T08 pl={self.spec.id}: {here} -> {target[:2]}, camera={camera:.0f}, '
                        f'stick={heading:.0f}, walk {seconds:.2f}s')
            if hop:
                logger.info(f'T08 pl={self.spec.id}: stepping up onto the raised starter')
                self._pulse(heading, min(dist / MotionModel.RUN_SPEED, 0.42), hop=True)
                hopped = True
            else:
                self._pulse(heading, seconds)
            settling = Timer(0.55).start()
            origin, last = here, None
            pulses += 1
        return False

    def _count(self):
        ui = self.ui
        self._hud = (ui.appear(MG_SUBMAP_CHALLENGE_CHECK, similarity=0.78)
                     or ui.appear(MG_SUBMAP_RESTART, similarity=0.78)
                     or _tile_hud_on_bright_ground(ui.device.image))
        if not self._hud:
            return None
        count, _, total = OCR_TILE_COUNT.ocr_single_line(ui.device.image)
        if total != self.total or not 0 < count <= total:
            # PL20208: a bright bank behind the counter turns the slash into a V in the wider crop.
            count, _, total = OCR_TILE_COUNT_TIGHT.ocr_single_line(ui.device.image)
        return (count, total) if total == self.total and 0 < count <= total else None

    def _progress(self, visited, path, final):
        """Positions alone can look perfect after an early reset. Check the actual number lit."""
        # PL20205 displays 11 cells for 12 visits. Only the second pass completes a double tile.
        required = Counter(p for p in path if p not in self.portals)
        passed = Counter(visited)
        completed = sum(passed[p] == n for p, n in required.items())
        previous = None
        absent = 0
        # _step has just captured the second stationary frame. Read its counter and
        # one subsequent screenshot instead of spending two more frames on each cell.
        for _ in self.ui.loop(timeout=4.0):
            count = self._count()
            absent = absent + 1 if not self._hud and count is None else 0
            if count == previous == (completed, self.total):
                if not final and hasattr(self.ui, 'minimap'):
                    fix = self.ui.minimap.update(self.ui.device.image, rotation=False)
                    if (fix.position is not None and fix.similarity >= 0.68 and fix.inlier >= 0.42
                            and getattr(fix, 'local', True)):
                        self._last_fix = fix
                        if (len(visited) >= 2 and visited[-1] not in self.portals
                                and visited[-2] not in self.portals and required[visited[-1]] == 1
                                and math.dist(fix.position, visited[-1][:2]) <= 1.02):
                            self._corner = visited[-2], count
                return True
            previous = count
        # Completion can dismiss the goal before the last read. A chest at its own position
        # must still be opened before the challenge can be credited.
        return final and absent >= 2

    def _restart_entry(self):
        """Recover one contaminated start without walking back across already lit tiles."""
        ui = self.ui
        if not self.spec.can_restart or not ui.is_in_main():
            return False
        before = self._count()
        if not before or before[1] != self.total or not 1 < before[0] < before[1]:
            return False
        for _ in ui.loop(skip_first=False, timeout=3.):
            if not ui.is_in_main() or self._count() != before:
                return False
            if ui.appear_then_click(MG_SUBMAP_RESTART, similarity=0.78):
                logger.info(f'T08 pl={self.spec.id}: restart after entering at {before[0]}/{before[1]}')
                break
        else:
            return False
        # PL20082: 重新挑战 first opens 放弃挑战. Only accept that exact
        # question immediately after our own restart of an unfinished board.
        # The exchange alone never establishes a reset or a completion.
        previous = None
        matching = 0
        accepted = False
        for _ in ui.loop(skip_first=False, timeout=10.):
            if not ui.is_in_main():
                previous = None
                if accepted or ui.device.image is None:
                    continue
                if ui.appear(POPUP_CONFIRM):
                    return False
                if not all(ui.appear(a) for a in (
                        MG_TILE_RESET_CHECK, MG_TILE_RESET_BODY, POPUP_CANCEL, MG_BOWLING_LEAVE)):
                    matching = 0
                    continue
                matching += 1
                if matching >= 2:
                    if not _tile_reset_dialog(ui.device.image):
                        return False
                    ui.device.click(MG_BOWLING_LEAVE)
                    accepted = True
                continue
            matching = 0
            count = self._count()
            if count and count != before and count != (1, before[1]):
                return False
            reset = not self._hud or count == (1, before[1])
            fix = ui.minimap.update(ui.device.image, rotation=False)
            if (not reset or fix.position is None or fix.similarity < 0.68 or fix.inlier < 0.42
                    or not getattr(fix, 'local', True)):
                previous = None
                continue
            if previous is not None and math.dist(previous, fix.position) <= 0.45:
                return True
            previous = fix.position
        return False

    def walk(self, path):
        ui = self.ui
        ui._mg_dismount()
        ui.joystick.release()
        if ui.is_mounted() or ui.is_flying():
            return False
        # At most one restart. The character can arrive over the board before the new tiles
        # appear, triggering both the starter and its neighbour (PL10172, 21:42:50).
        if self._walk(path):
            return True
        return (self._retry_starter or self._restart_entry()) and self._walk(path)

    def _entered_pair(self, path):
        """Recover an enclosed starter approached through one previously unlit neighbour."""
        from tasks.explore.minigames.data import solve_tile_hamiltonian_path

        ui = self.ui
        entry = path[0]
        neighbours = [p for p in path[1:] if 1.2 <= math.dist(p[:2], entry[:2]) <= 1.8]
        if (len(neighbours) != 4 or self.portals or self.total != len(path) or len(set(path)) != self.total
                or not ui.is_in_main() or ui.is_mounted() or ui.is_flying()):
            return None

        def located(fix, pad):
            if (fix.position is None or not fix.local or fix.plane != self.spec.plane
                    or fix.similarity < .68 or fix.inlier < .42 or fix.camera is None):
                return False
            height = ui.nav_height_here(fix.position)
            return height is not None and abs(height - pad[2]) <= .8

        # PL10193: the route stopped 0.66m from tile 6, then coasted to
        # 0.34m from the starter. Never infer the lit neighbour from 2/28
        # alone, or from standing on the starter after restarting.
        before = ui.minimap.update(ui.device.image, rotation=False)
        if before.position is None or not 1. <= math.dist(before.position, entry[:2]) <= 1.85:
            return None
        candidates = [p for p in neighbours if math.dist(before.position, p[:2]) <= .70]
        if len(candidates) != 1:
            return None
        incoming = candidates[0]
        if (not located(before, incoming) or abs(incoming[2] - entry[2]) > .5
                or abs(angle_diff(bearing(before.position, entry), bearing(incoming, entry))) > 26.):
            return None
        last = None
        for _ in ui.loop(skip_first=False, timeout=4.):
            if not ui.is_in_main() or ui.is_mounted() or ui.is_flying():
                return None
            fix = ui.minimap.update(ui.device.image, rotation=False)
            if (not located(fix, entry) or math.dist(fix.position, entry[:2]) > .65
                    or any(math.dist(fix.position, p[:2]) <= .85 for p in neighbours)
                    or abs(angle_diff(fix.camera, before.camera)) > 8.
                    or self._count() != (2, self.total)
                    or not _lit_entry_pair(ui.device.image, fix, entry, incoming, neighbours)):
                last = None
                continue
            if last is None or math.dist(last.position, fix.position) > .25:
                last = fix
                continue
            remaining = [p for p in path if p != incoming]
            order = solve_tile_hamiltonian_path([p[:2] for p in remaining], start_idx=0)
            if not order:
                return None
            route = [incoming, *(remaining[i] for i in order)]
            if (route[1] != entry or Counter(route) != Counter(path)
                    or any(not 1.2 <= math.dist(a[:2], b[:2]) <= 1.8 for a, b in zip(route, route[1:]))):
                return None
            self._last_fix = fix
            logger.info(f'T08 pl={self.spec.id}: confirmed {incoming[:2]} and starter, '
                        f'walking the remaining {self.total - 2} tiles')
            return route
        return None

    def _walk(self, path):
        ui = self.ui
        self._last_fix = self._last_heading = None
        self._stride = self._older_stride = None
        self._corner = None
        self._edge = None
        self._retry_starter = False
        here = ui.minimap.position
        entry = path[0]
        approach = entry_approach(path, self.spec.plane)
        on_start = here is not None and math.dist(here, entry[:2]) <= 0.6
        started = self._count() == (1, self.total)
        pair = None
        if approach and not (on_start and started):
            # PL10172: entering from a neighbouring cell lit 2/14 on the first step, then
            # cancelled the run as soon as the path came back across that neighbour.
            if not ui._mg_move_to(self.spec.plane, approach, threshold=0.75, allow_fly=False, speed='walk', timeout=12):
                return False
            started = started and self._count() == (1, self.total)
        elif here is None or math.dist(here, entry[:2]) > 2.4:
            if not ui._mg_move_to(self.spec.plane, entry, threshold=1.5, allow_fly=False, speed='walk', timeout=12):
                return False
            if not approach and not started and not self._hud:
                pair = self._entered_pair(path)
        if pair:
            path = pair
        visited = path[:2] if pair else []
        previous = entry if pair else None
        completed = len(visited)
        for index, tile in enumerate(path[completed:], completed + 1):
            self._expected = None
            if tile not in self.portals and tile not in path[index:]:
                completed += 1
                if index > 1 or not started:
                    self._expected = completed, self.total
            self._following = path[index] if 1 < index < len(path) and path.count(tile) == 1 else None
            if not self._step(tile, previous):
                logger.warning(f'T08 pl={self.spec.id}: stopped at step {index}/{len(path)}')
                return False
            previous = self.portals.get(tile, tile)
            visited.append(tile)
            if previous != tile:
                visited.append(previous)
            if not self._progress(visited, path, index == len(path)):
                # PL20208: flying over the board triggered 1/10 before approaching
                # from shore. Returning to the lit starter reset the whole board.
                # Once the HUD is gone, leave the starter and re-enter from dry land.
                if index == 1 and approach and started and not self._hud and ui.is_in_main():
                    self._retry_starter = True
                logger.warning(f'T08 pl={self.spec.id}: unconfirmed tile {index}/{len(path)}')
                return False
            logger.info(f'T08 pl={self.spec.id}: reached tile {index}/{len(path)}')
        return True
