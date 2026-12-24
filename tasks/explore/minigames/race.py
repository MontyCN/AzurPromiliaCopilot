"""T02 ride courses. Guide 3202 requires every seed within the time limit."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.explore.race_result.asset import MG_RACE_CLEARED
from assets.explore.asset import (
    MG_DRAWER_GOLD,
    MG_DRAWER_SILVER,
    MG_DRAWER_START,
    MG_SUBMAP_CHALLENGE_CHECK,
    MG_SUBMAP_RESTART,
)
from module.base.button import get_button
from module.base.lang import game_lang
from module.ocr.ocr import DigitCounter, Ocr
from tasks.base.popup import (
    MINIGAME_START_BUTTON,
    OCR_MINIGAME_REWARD,  # noqa: F401 (the tests patch it here)
    OCR_MINIGAME_START,
    is_minigame_reward_header,
    is_minigame_start_label,
    read_minigame_reward_header,
)
from tasks.explore.minigames.data import MinigameSpec
from tasks.map.control.control import MountMotion
from tasks.map.control.waypoint import FlyMotion, GotoController, Waypoint
from tasks.map.resource.resource import angle_diff, bearing
from tasks.map.world.world import FAILED, SKIP


class RaceMotion(MountMotion):
    """
    The mount on a race: _race() brakes and turns around itself, on the seed counter
    """
    TURN_RATE = None
    STALL_TIME = GotoController.STALL_TIME


class SeedCounter(DigitCounter):
    def format_result(self, result):
        # PL20040: "2/15" became "2715" against the grass. Only repair the
        # separator in a whole numeric token. _score verifies the course total.
        # PL10048 and PL12061 are the two eight-seed courses. The compact
        # fraction 0/8 read as 018 throughout the entire PL10048 start.
        match = re.fullmatch(r'(0|[1-9]\d?)[17／]([1-9]\d|8)', result.replace(' ', ''))
        if match:
            current, total = int(match[1]), int(match[2])
            if current <= total:
                return current, total - current, total
        return super().format_result(result)


OCR_SEEDS = SeedCounter((108, 247, 175, 275), name='OCR_T02_SEEDS')
OCR_SHORT_SEEDS = Ocr((0, 0, 240, 100), name='OCR_T02_SHORT_SEEDS')
OCR_RACE_CLOCK = Ocr((631, 24, 696, 50), name='OCR_T02_CLOCK')
# Returns to a seed the counter did not take, on the ground, while the clock allows
SEED_RETRIES = 3


def _active(ui):
    return (ui._mg_is_challenge_hud() or ui.match_white(MG_SUBMAP_CHALLENGE_CHECK, similarity=.83)
            or ui.appear(MG_SUBMAP_RESTART))


def _score(ui, total):
    current, _, required = OCR_SEEDS.ocr_single_line(ui.device.image)
    if required == total and 0 <= current <= total:
        return current
    if current == 0 and required == 81 and total == 8 and game_lang() == 'cn':
        return _verify_short_start(ui.device.image)
    return None


def _verify_short_start(image):
    """PL12061: the dark tree past the eight was read as an extra digit during the countdown."""
    if getattr(image, 'shape', None) != (720, 1280, 3) or image.dtype != np.uint8:
        return None
    x1, y1, x2, y2 = OCR_SEEDS.area
    gray = cv2.cvtColor(image[y1:y2, x1:x2], cv2.COLOR_RGB2GRAY)
    ink = gray >= 188
    if (not 23 <= ink[:, 8:20].sum() <= 48 or not 8 <= ink[:, 22:32].sum() <= 22
            or not 26 <= ink[:, 34:47].sum() <= 51 or ink[:, 47:].any()
            or ink[:, 8:12].sum() < 5 or ink[:, 15:20].sum() < 5):
        return None
    # Check the slope of the slash, including when OCR appends a vertical stroke.
    ys, xs = np.nonzero(ink[:, 22:32])
    if not (8 <= np.ptp(ys) <= 16 and 2 <= np.ptp(xs) <= 6 and np.corrcoef(ys, xs)[0, 1] < -.75):
        return None
    canvas = np.zeros((100, 240, 3), np.uint8)
    digits = np.clip((gray[:, 5:51].astype(np.int16)-151)*4, 0, 255).astype(np.uint8)
    canvas[8:92, 43:197] = cv2.resize(digits, (154, 84), interpolation=cv2.INTER_CUBIC)[..., None]
    if re.fullmatch(r'0[/／17]8', OCR_SHORT_SEEDS.ocr_single_line(canvas).replace(' ', '')):
        return 0
    return None


@dataclass(frozen=True)
class Obstacle:
    """
    Something across the way that no grid has, and a flyer only gets over: from `a` to `b` (x, z), up to `top`. The
    climb is free at `places`, one on each side of it.
    """
    a: tuple
    b: tuple
    top: float
    places: tuple

    def side(self, point):
        """Which side of it a point is on, 1 or -1"""
        (ax, az), (bx, bz) = self.a, self.b
        return 1 if (bx - ax) * (point[1] - az) - (bz - az) * (point[0] - ax) > 0 else -1

    def between(self, here, target):
        """If it is across the straight way"""
        way = Obstacle(tuple(here[:2]), tuple(target[:2]), 0., ())
        return self.side(here) != self.side(target) and way.side(self.a) != way.side(self.b)

    def place(self, here):
        """Where to climb over it from here"""
        return next(p for p in self.places if self.side(p) == self.side(here))


# 10041: a trunk over the water, 1.2 m behind seed 6. Pressed against it at (-61..-50, -368) the mount came up 1 m in
# 2 s, and eight rounds of 12-15 to 12-24 lost 16-49 s there. From (-55.5, -370.3), +-1.5 m, five of them went up freely
# and passed at 108.5 m and higher. Further south-east, at (-52, -375), a canopy ends the climb at 107.6 m.
OBSTACLES = {10041: (Obstacle((-66., -366.9), (-44., -366.9), 110., ((-55.5, -370.3), (-56., -363.))),)}


# The place of a ring is its foot, the seed in it stands this much higher (130 of the 163 rings of 19 courses)
RING_UP = 1.5


@dataclass(frozen=True)
class Course:
    entrance: tuple
    start: tuple
    seeds: tuple
    kind: int
    gold: int
    limit: int
    boosts: frozenset[int] = frozenset()
    obstacles: tuple[Obstacle, ...] = ()
    # Middle of the rings that speed a flying mount up (x, z, height), most of them round a seed
    rings: tuple = ()

    @classmethod
    def from_spec(cls, spec: MinigameSpec):
        # The entrance starts the dialogue. "start" is the actual race spawn, sometimes
        # 17 m away. Array order is the course order. "acc" is a boost, not a second seed.
        params = spec.parsed_params()
        seeds = tuple(spec.object_world_pos(o) for o in spec.objects_by_tag('point'))
        entrances, starts = spec.objects_by_tag('entrance'), spec.objects_by_tag('start')
        if not seeds or len(entrances) != 1 or len(starts) != 1 or spec.forbid_mount:
            return None
        try:
            kind = int(params.get('MountType', '0'))
            limit = int(params.get('challengeTime', params['tier1']))
            gold = int(params['tier3'])
        except (ValueError, KeyError):
            return None
        if kind not in (0, 1, 2) or (kind == 1 and spec.forbid_fly) or not 0 < gold <= limit:
            return None
        pads = [spec.object_world_pos(o) for o in spec.objects_by_tag('acc')] if kind == 2 else []
        boosts = frozenset(i for i, seed in enumerate(seeds) if any(math.dist(seed, p) <= 2.4 for p in pads))
        return cls(spec.object_world_pos(entrances[0]), spec.object_world_pos(starts[0]),
                   seeds, kind, gold, limit, boosts, OBSTACLES.get(spec.id, ()),
                   tuple((x, z, y + RING_UP) for x, z, y in map(spec.object_world_pos, spec.objects_by_tag('acc'))))


def crossed(previous, here, target, radius=2.4, *, max_span=12.):
    """The mount can cross a seed between two frames. Reject long gaps and side passes."""
    if math.dist(here, target[:2]) <= radius:
        return True
    if previous is None:
        return False
    dx, dz = here[0] - previous[0], here[1] - previous[1]
    length_sq = dx * dx + dz * dz
    if not 0 < length_sq <= max_span ** 2:
        return False
    t = ((target[0] - previous[0]) * dx + (target[1] - previous[1]) * dz) / length_sq
    if not 0 < t < 1:
        return False
    closest = previous[0] + t * dx, previous[1] + t * dz
    return math.dist(closest, target[:2]) <= radius


def _boost_crossing(previous, here, target, interval):
    """A long stride is a reason to read the counter, never a pickup on its own."""
    if previous is None or not .55 <= interval <= 1.25:
        return False
    span = math.dist(previous, here)
    if not 12. < span <= min(18., interval * MountMotion.SPEED_MAX):
        return False
    return crossed(previous, here, target, radius=1.8, max_span=18.)


def _finish_pair(previous, here, course, interval):
    """The HUD can vanish on the last two seeds of a short straight in one frame."""
    penultimate, last = course.seeds[-2:]
    if previous is None or not .1 <= interval <= 1.25 or math.dist(here, last[:2]) > 2.4:
        return False
    span = math.dist(previous, here)
    if not 4.8 < span <= min(18., interval * MountMotion.SPEED_MAX):
        return False
    if (math.dist(previous, penultimate[:2]) >= math.dist(previous, last[:2])
            or math.dist(here, penultimate[:2]) <= 2.4):
        return False
    return crossed(previous, here, penultimate, max_span=18.)


def _late_finish(course, here, score, fix):
    """Stay mounted through a late pickup on the last short straight in PL10039."""
    from tasks.explore.minigames.data import minigame_spec

    return (score == 14 and len(course.seeds) == 15 and course.kind == 0 and game_lang() == 'cn'
            and getattr(fix, 'plane', None) == 100000 and fix.local and fix.similarity >= .85 and fix.inlier >= .5
            and course == Course.from_spec(minigame_spec(10039))
            and min(math.dist(here, q[:2]) for q in course.seeds[-2:]) <= 4.5)


def _close_pair(course, index, here):
    """Two nearby orbs can register before the first crossing is localized."""
    if index + 2 >= len(course.seeds):
        return False
    a, b = course.seeds[index:index + 2]
    return (math.dist(a[:2], b[:2]) <= 12. and math.dist(here, b[:2]) <= 10.
            and math.dist(here, a[:2]) <= 18.)


def _overshot(previous, here, target):
    """The seed is now behind the moving mount. Do not drag a full turn around it."""
    if previous is None or math.dist(previous, here) < 1:
        return False
    remaining = math.dist(here, target[:2])
    return (2.4 < remaining < 18 and remaining > math.dist(previous, target[:2]) + .5
            and abs(angle_diff(bearing(previous, here), bearing(here, target))) > 105)


def _ground_flank(ui, here, seed):
    """Find a short lateral step around a confirmed blockage without dropping a seed."""
    from tasks.map.route.navmesh import WATER_TAG

    plane = ui.minimap.plane
    if plane not in (100000, 101000) or not 8. <= math.dist(here, seed[:2]) <= 18.:
        return None
    walk = ui.nav_walk(plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.tags is None or mesh.vertex_y is None:
        return None
    direct = walk.line(here, seed[:2])
    if not direct.is_blocked or direct.water or direct.steep:
        return None

    def clear(a, b):
        line = walk.line(a, b)
        if line.is_blocked or line.water or line.steep or not ui.nav_flight_clear_of_gates(plane, a, b):
            return False
        n = math.ceil(line.length / .5)
        last = None
        for i in range(n + 1):
            p = tuple(x + (y - x) * i / n for x, y in zip(a, b))
            floors = [t for t in mesh.candidates(p, radius=.4) if mesh.contains(t, p)]
            if not floors or any(mesh.tags[t] == WATER_TAG for t in floors):
                return False
            heights = [float(mesh.height(t, p)) for t in floors]
            if (max(heights) - min(heights) > .75 or abs(heights[0] - seed[2]) > 3.5
                    or (last is not None and abs(heights[0] - last) > .8)):
                return False
            last = heights[0]
        return True

    # PL10039: the straight retry had 2.93m of tree trunk in its
    # path. Both legs on the right are clear. The left leads into water.
    direction = bearing(here, seed)
    for offset in (90, -90, 105, -105, 120, -120, 135, -135):
        turn = math.radians(direction + offset)
        side = here[0] + 3.5 * math.sin(turn), here[1] + 3.5 * math.cos(turn)
        if clear(here, side) and clear(side, seed[:2]):
            return side
    return None


def _tight_bend(course, index):
    """A boost before a short turn can carry us past the entire next leg."""
    water_boost = course.kind == 2 and index in course.boosts
    if (course.kind != 0 and not water_boost) or index + 1 >= len(course.seeds):
        return False
    before = course.seeds[index - 1] if index else course.start
    seed, after = course.seeds[index:index + 2]
    # PL20039: water boost two carries the rider 14.76m in one frame,
    # already past the turn into a 22.34m leg at a 33.7 degree angle.
    if math.dist(seed[:2], after[:2]) > (23. if water_boost else 22.) or math.dist(before[:2], seed[:2]) < 1.:
        return False
    return abs(angle_diff(bearing(seed, after), bearing(before, seed))) >= (32. if water_boost else 45.)


def _coasting_to_seed(previous, here, seed, interval):
    """Pre-release only when the current velocity points through the pickup circle."""
    if previous is None or not 0 < interval <= 1.25:
        return False
    travelled = math.dist(previous, here)
    if not 1. <= travelled <= 12.:
        return False
    speed = travelled / interval
    if not 6 <= speed <= MountMotion.SPEED_MAX:
        return False
    distance = math.dist(here, seed[:2])
    if distance <= 2.4:
        return True
    # Include the observed frame age before the release reaches the mount.
    coast = MountMotion.COAST_RUN + speed * (min(interval / 2, .35) + MountMotion.INPUT_LAG)
    error = angle_diff(bearing(here, seed), bearing(previous, here))
    return (distance <= min(coast, 8.) and abs(error) < 40.
            and abs(distance * math.sin(math.radians(error))) <= 1.8)


def _intercept(previous, here, target, interval):
    """Aim from the estimated position when the steering correction will take effect.

    On PL20040 a 15 m/s boost covered most of a seed radius between reading the
    minimap and moving the stick. Keep the uncorrected bearing near the centre
    and on discontinuities, and never use this estimate as proof of a pickup.
    """
    direct = bearing(here, target)
    if previous is None or not .1 <= interval <= 1.25 or math.dist(here, target[:2]) < 3.:
        return direct
    dx, dz = here[0] - previous[0], here[1] - previous[1]
    speed = math.hypot(dx, dz) / interval
    if not 4. <= speed <= MountMotion.SPEED_MAX:
        return direct
    ahead = min(.25, 3. / speed, .55 * math.dist(here, target[:2]) / speed) / interval
    aim = bearing((here[0] + dx * ahead, here[1] + dz * ahead), target)
    return (direct + max(-20., min(20., angle_diff(aim, direct)))) % 360.


def _medal(image, button):
    """
    A drawer medal, also with the green tick of a tier already won. PL10041 05:41:39-42:14 (silver and
    bronze won): the tick over the silver chest's lower right corner took the full template to .79, its
    best match the gold chest above, and the drawer was never started. The left 60% of the chest stays
    clear of the tick (.93); its mean colour tells silver from gold.
    """
    if getattr(image, 'shape', None) != (720, 1280, 3):
        return False
    x1, y1, x2, y2 = get_button(button).search
    area = image[y1:y2, x1:x2]
    for template in get_button(button).templates:
        tpl = getattr(template, 'image', None)
        if tpl is None or tpl.shape[0] > area.shape[0] or tpl.shape[1] > area.shape[1]:
            continue
        left = np.ascontiguousarray(tpl[:, :int(tpl.shape[1] * .6)])
        result = cv2.matchTemplate(area, left, cv2.TM_CCOEFF_NORMED)
        _, score, _, (x, y) = cv2.minMaxLoc(result)
        if score < .88:
            continue
        patch = area[y:y + left.shape[0], x:x + left.shape[1]]
        if np.abs(patch.reshape(-1, 3).mean(axis=0) - left.reshape(-1, 3).mean(axis=0)).max() <= 25:
            return True
    return False


def _drawer(ui, course):
    if not ui.appear(MG_DRAWER_START):
        return False
    if ((ui.appear(MG_DRAWER_GOLD) or _medal(ui.device.image, MG_DRAWER_GOLD))
            and (ui.appear(MG_DRAWER_SILVER) or _medal(ui.device.image, MG_DRAWER_SILVER))):
        return True
    # PL10077 and PL12061: five paragraphs of flight instructions
    # move both medals down 124px. The Start button stays in place.
    # Search the original icon templates without moving their saved buttons.
    image = ui.device.image
    if course.kind != 1 or getattr(image, 'shape', None) != (720, 1280, 3):
        return False
    return all(any(t.match(image, similarity=.88, search=area) for t in get_button(icon).templates)
               for icon, area in ((MG_DRAWER_GOLD, (804, 427, 859, 478)), (MG_DRAWER_SILVER, (804, 459, 859, 510))))


def _recross(stick, ui, course, index, approach, timer):
    """Release, then retrace a measured approach if still inside a missed pickup.

    PL20040 crossed the nominal circle at 2/15. Reassigning the same seed while
    still in the circle would pass it again without moving. Only back out along
    the observed short segment, never towards an invented detour or an obstacle.
    """
    stick.release()
    seed = course.seeds[index]
    if course.kind == 1 or approach is None:
        return False
    previous = None
    # One short backtrack at most. A stationary or invalid fix cannot prolong it.
    try:
        for _ in ui.loop(skip_first=False, timeout=Timer(3.5)):
            if (timer.reached() or not ui.is_in_main() or not _active(ui)
                    or not ui.is_mounted() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat()):
                return False
            fix = ui.minimap.update(ui.device.image, rotation=False)
            if (fix.position is None or fix.camera is None or not fix.local
                    or fix.similarity < .68 or fix.inlier < .42):
                return False
            here = fix.position
            if previous is not None and math.dist(previous, here) > 12.:
                return False
            if not 2.4 < math.dist(approach, seed[:2]) <= 12. or math.dist(here, approach) > 12.:
                return False
            if math.dist(here, seed[:2]) > 2.4:
                return True
            stick.camera = (fix.camera + GotoController.CONE_OFFSET) % 360
            stick.steer(bearing(here, approach), run=False)
            previous = here
        return False
    finally:
        stick.release()


def _stalled_sign(ui, spec, course):
    """PL12061: the sign blocked a 1.15m approach but showed its row at 1.27m."""
    from tasks.explore.minigames.runner import find_safe_interact_row

    previous = None
    for _ in ui.loop(skip_first=False, timeout=3.):
        if (not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat() or _active(ui)
                or ui.is_flying() or ui.is_mounted()):
            return None
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (fix.position is None or not fix.local or fix.plane != spec.plane or fix.similarity < .68
                or fix.inlier < .42 or math.dist(fix.position, course.entrance[:2]) > 1.5):
            return None
        hit = find_safe_interact_row(ui.device.image, keywords=('坐骑挑战',))
        if not hit or hit[0] != '坐骑挑战':
            previous = None
            continue
        if previous is not None and math.dist(previous, fix.position) <= .3:
            logger.info(f'T02 pl={spec.id}: verified the ride prompt after stopping at {fix.position}')
            ui.device.click(hit[1])
            return hit[0]
        previous = fix.position
    return None


def _sign_retry(ui, spec, course, keywords):
    """
    No row at the sign: step 1 m to each side of it, face it and read again. PL20018 17:59 and PL10107
    22:34 showed no row from 1.3 m and 0.75 m, and both raced normally on other visits.

    Returns:
        str | None: The trigger clicked
    """
    x, z, y = course.entrance
    here = ui.minimap.position
    here = tuple(here)[:2] if isinstance(here, (tuple, list)) and len(here) >= 2 else None
    away = bearing((x, z), here) if here is not None and math.dist(here, (x, z)) > .3 else 0.
    for turn in (90., -90., 180.):
        rad = math.radians(away + turn)
        point = (x + 1.2 * math.sin(rad), z + 1.2 * math.cos(rad), y)
        if not ui._mg_move_to(spec.plane, point, threshold=.5, speed='walk', allow_fly=False, timeout=5.):
            continue
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat():
            return None
        ui._mg_face_nearby(course.entrance)
        trigger = ui._mg_trigger_prompt(spec, keywords=keywords, wait_s=2.)
        if trigger:
            logger.info(f'T02 pl={spec.id}: the row came from {point[:2]}')
            return trigger
    return None


def _mesh(spec):
    """
    The plane's walk mesh, its static layers. Not ui.nav_walk: that one also applies the story's gates
    and needs the config, which the start's layer checks do not.
    """
    from tasks.map.route.walk import load_walk

    return getattr(load_walk(spec.plane), 'mesh', None)


def _sign_layers(ui, spec, course):
    """
    Walk-mesh heights under the sign, lowest first, when the sign stands on the upper of two layers
    at least 8 m apart. Else None.
    """
    mesh = _mesh(spec)
    if mesh is None:
        return None
    point = course.entrance[:2]
    heights = sorted(float(mesh.height(t, point)) for t in mesh.candidates(point, radius=2.0)
                     if mesh.contains(t, point))
    if len(heights) < 2 or abs(heights[-1] - course.entrance[2]) > 1.5 or heights[-1] - heights[0] < 8.:
        return None
    return heights


def _ledge_middle(ui, spec, course, reach=10):
    """The middle of the walk-mesh cells within `reach` metres of the sign whose top is the sign's layer"""
    mesh = _mesh(spec)
    x, z, y = course.entrance
    cells = []
    for dx in range(-reach, reach + 1):
        for dz in range(-reach, reach + 1):
            point = (x + dx, z + dz)
            if mesh is None:
                break
            heights = [float(mesh.height(t, point)) for t in mesh.candidates(point, radius=1.)
                       if mesh.contains(t, point)]
            if heights and abs(max(heights) - y) < 2.:
                cells.append(point)
    if not cells:
        return x, z
    return sum(p[0] for p in cells) / len(cells), sum(p[1] for p in cells) / len(cells)


def _climb_to_sign(ui, spec, course):
    """
    PL10117 05:47:51-48:10: the sign stands on a ledge at 234.6 m over a 188 m floor. The route stop is
    on the floor, the short flight to the sign "drop-landed" at once without climbing, and the rider
    stood under the ledge with no row. Earlier visits met the row up on the ledge. With no row and the
    sign over a lower layer, take off, climb past the ledge, stop over the sign and come down on it.

    Returns:
        bool: If the rider was put back at the sign from above
    """
    if spec.forbid_fly or getattr(ui, '_mg_sign_climbed', None) == spec.id:
        return False
    heights = _sign_layers(ui, spec, course)
    if heights is None:
        return False
    ui._mg_sign_climbed = spec.id
    climb = heights[-1] - heights[0] + 4.
    logger.info(f'T02 pl={spec.id}: no row, the sign is on the {heights[-1]:.1f} m layer over {heights[0]:.1f} m, '
                f'climbing {climb:.0f} m onto it')
    # The buttons climb at about 4.5 m/s in flight (race_pilot.CLIMB)
    if not ui.fly_takeoff(climb_s=climb / 4.5):
        return False
    # The flight drops within about 5 m of its aim (PL10107 4.8, 5.2, 2.4 m; PL10117 07:01 6.9 m off the
    # ledge, 01:39 3.3 m). Aim at the middle of the sign's layer round it, then walk to the sign.
    aim = _ledge_middle(ui, spec, course)
    ui._goto_fly(Waypoint(aim, threshold=2., height=course.entrance[2], precise=True), end=True)
    ui._mg_dismount()
    # Down from above: on the sign's layer, as far as the walk knows (PL10107 18:03:48 took off again from it)
    here = ui.minimap.position
    mesh = _mesh(spec)
    if here is not None and mesh is not None and math.dist(here, course.entrance[:2]) <= 12. and any(
            mesh.contains(t, here) and abs(float(mesh.height(t, here)) - course.entrance[2]) < 3.
            for t in mesh.candidates(here, radius=1.)):
        ui.nav_height_set(course.entrance[2], here)
    return ui._mg_move_to(spec.plane, course.entrance, threshold=1.15, speed='walk', allow_fly=False, timeout=7.)


def _sign_fight(ui, spec):
    """
    PL12061 19:37:59-38:04: ordinary enemies engaged by the sign, the walk to it kept running from them
    and timed out. Answer them with the combat squad, nothing special near and plates as the fight
    handles them, then try the sign again.

    Returns:
        bool: If a fight was on and won
    """
    from alasio.base.exception import GameStuckError, GameTooManyClickError
    from tasks.combat.enemy import enemy_bars

    for _ in ui.loop(skip_first=False, timeout=Timer(2.5, count=4)):
        if (not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or _active(ui)
                or ui.field_special_kibo() is not None):
            return False
        if enemy_bars(ui.device.image) or ui.is_field_combat() or ui.is_auto_fighting() or ui.is_combo():
            break
    else:
        return False
    logger.info(f'T02 pl={spec.id}: enemies fight at the sign, answering them first')
    if ui._mg_combat_squad_enabled() and not getattr(ui, '_mg_team_combat', False):
        # Once per sweep as mg_team_combat; the end of the sweep switches back
        ui._mg_team_combat = True
        try:
            if not (ui._mg_team_ready() and ui._mg_team_set().team_combat(True)):
                logger.warning('combat squad unavailable, fighting with the active squad')
        except (GameTooManyClickError, GameStuckError) as e:
            logger.warning(f'T02 pl={spec.id}: {type(e).__name__} while switching the squad')
            ui.device.click_record_clear()
            ui.ui_goto_main()
    result = ui.field_fight(timeout=90, provoke=False, shiny_action='abort')
    logger.info(f'T02 pl={spec.id}: sign fight {result}')
    return result in ('win', 'none')


def _start(ui, spec, course):
    ui._mg_race_sign = 'unknown'
    # Close to a sign on a ledge, walk the last metres: PL10107 00:32:21 down on the ledge 7.9 m from the
    # sign, the move flew again and dropped off the ledge's edge to the floor
    here = ui.minimap.position
    here = tuple(here)[:2] if isinstance(here, (tuple, list)) and len(here) >= 2 else None
    on_ledge = (here is not None and math.dist(here, course.entrance[:2]) <= 10.
                and _sign_layers(ui, spec, course) is not None)
    if not ui._mg_move_to(spec.plane, course.entrance, threshold=1.8,
                          allow_fly=not spec.forbid_fly and not on_ledge, timeout=20.0):
        if not on_ledge:
            return False
    ui._mg_dismount()
    # PL10048: the sign is beside three gatherables. A camera drag beginning
    # on the interaction list opened the race drawer and the "overlay" return
    # immediately closed it. The preview sets its own camera on the starting line.
    if ui.is_in_main():
        keywords = ('坐骑挑战', '开启挑战', '挑战开始', '开始挑战')
        trigger = ui._mg_trigger_prompt(spec, keywords=keywords, wait_s=3.5)
        if (trigger is None and ui.is_in_main() and not ui.appear(POPUP_CONFIRM)
                and not ui.is_field_combat() and not _active(ui)):
            from tasks.explore.minigames.race_sign_turn import retry_flight_sign

            retry = retry_flight_sign(ui, spec, course) if spec.id == 10077 and game_lang() == 'cn' else None
            if retry is not None:
                if not retry:
                    return False
                trigger = '坐骑挑战'
            elif _climb_to_sign(ui, spec, course):
                ui._mg_face_nearby(course.entrance)
                if ui.is_in_main() and not ui.appear(POPUP_CONFIRM) and not ui.is_field_combat():
                    trigger = ui._mg_trigger_prompt(spec, keywords=keywords, wait_s=2.5)
            else:
                # PL10039: the only visible row was a shrub at 1.76 m. Recheck
                # from the sign itself before leaving, without any camera drags.
                arrived = ui._mg_move_to(spec.plane, course.entrance, threshold=1.15, speed='walk', allow_fly=False,
                                         timeout=7.)
                if not arrived and spec.id == 12061 and game_lang() == 'cn':
                    trigger = _stalled_sign(ui, spec, course)
                elif not arrived and spec.id == 20041 and game_lang() == 'cn':
                    from tasks.explore.minigames.race_water_sign import stalled_water_sign

                    if not stalled_water_sign(ui, spec, course):
                        return False
                    trigger = '坐骑挑战'
                else:
                    if not arrived and ui.is_in_main() and not ui.appear(POPUP_CONFIRM) and not ui.is_field_combat():
                        # PL20017, 05:25: the landing left the rider behind a rock from the sign and the
                        # straight step stalled against it for 7 s. The planned way round is 80 m.
                        arrived = ui._mg_move_to(spec.plane, course.entrance, threshold=1.15, allow_fly=False,
                                                 timeout=30.)
                    if arrived and ui.is_in_main() and not ui.is_field_combat():
                        ui._mg_face_nearby(course.entrance)
                        if ui.is_in_main() and not ui.appear(POPUP_CONFIRM) and not ui.is_field_combat():
                            trigger = ui._mg_trigger_prompt(spec, keywords=keywords, wait_s=2.5)
                        if (not trigger and ui.is_in_main() and not ui.appear(POPUP_CONFIRM)
                                and not ui.is_field_combat() and not ui._mg_is_challenge_hud()):
                            trigger = _sign_retry(ui, spec, course, keywords)
        if not trigger or trigger == 'overlay':
            if not _drawer(ui, course):
                ui._mg_race_sign = trigger
                return False
        else:
            ui._mg_settle(1.4)
    elif not _drawer(ui, course):
        return False
    previous = None
    started = False
    anchored = False
    first_gap = math.dist(course.start[:2], course.seeds[0][:2])
    # PL20018 05:54:08: the click landed as a second row (苦阳果) slid in under 坐骑挑战, and the world stayed.
    # Still in the world with no race HUD a few seconds after the click: find the row and click it again.
    retrigger = Timer(4.)
    retries = 0
    # 10039 showed a 12 s fly-through of the race *after* 开始, followed by 3-2-1.
    # Keep the race clock separate from the preview and check the seed total on two frames.
    for _ in ui.loop(skip_first=False, timeout=Timer(35.0)):
        if ui.appear(POPUP_CONFIRM):
            break
        on_map = ui.is_in_main()
        if started and on_map and _active(ui):
            score = _score(ui, len(course.seeds))
            if not anchored and score in (0, 1):
                # The fly-through can last long enough to lose the old minimap. A full search
                # on PL12061 took 1.94s. The race puts the rider on the starting line.
                ui.minimap.set_plane(spec.plane, position=course.start[:2], radius=40.)
                anchored = True
            # PL10048 and PL10077: the countdown carries the rider through a first seed near the start
            if score == previous and (score == 0 or (score == 1 and first_gap <= 6.)):
                return True
            previous = score
            continue
        previous = None
        if on_map and not started and not _active(ui):
            if not retrigger.started():
                retrigger.start()
            elif retrigger.reached() and retries < 2 and not ui.is_field_combat():
                retries += 1
                logger.info(f'T02 pl={spec.id}: still in the world after the sign, finding its row again')
                ui._mg_trigger_prompt(spec, keywords=('坐骑挑战', '开启挑战', '挑战开始', '开始挑战'), wait_s=2.)
                retrigger.reset()
            continue
        if on_map or ui.handle_guide_card(interval=1.0) or started:
            continue
        if _drawer(ui, course):
            ui.device.click(MG_DRAWER_START)
            started = True
            continue
        header = read_minigame_reward_header(ui.device.image)
        if not is_minigame_reward_header(header):
            continue
        label = OCR_MINIGAME_START.ocr_single_line(ui.device.image).replace(' ', '')
        if is_minigame_start_label(label):
            ui.device.click(MINIGAME_START_BUTTON)
            started = True
    logger.warning(f'T02 pl={spec.id}: race HUD missing after the entrance')
    return False


def _wait_clock(ui, spec, course):
    """
    Control passes to the player when the race clock starts to run after 3-2-1. Before that the
    countdown ignores the stick, and a stick held from it can stay ignored (PL20134, PL10107).
    Two readings with the seconds going down confirm it. An unreadable clock is no reason to give up:
    the pilot presses the stick again when it does not move.

    Returns:
        float | None: Seconds left on the race clock (the course limit if unread), None if the race went
    """
    previous = None
    for _ in ui.loop(skip_first=False, timeout=Timer(12., count=6)):
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat() or not _active(ui):
            return None
        text = OCR_RACE_CLOCK.ocr_single_line(ui.device.image).replace(' ', '')
        if not re.fullmatch(r'\d{2}[:：][0-5]\d', text):
            continue
        left = 60 * int(text[:2]) + int(text[3:])
        if previous is not None and 0 < previous - left <= 3:
            logger.info(f'T02 pl={spec.id}: clock running at {text}')
            # PL20041 and PL20017 show 01:28 and 01:39 against a 70 s course limit: the clock rules
            return float(left + 1)
        previous = left
    logger.info(f'T02 pl={spec.id}: clock not confirmed, starting anyway')
    return float(course.limit)


def _race(ui, course: Course, timer: Timer) -> bool:
    """Hold the mount through the course without routing around seeds or dismounting at each point."""
    flying = course.kind == 1
    if ui.is_mounted() and (not flying or ui.is_flying()):
        # 10039 started on the player's winged mount, even on a 奔腾 course. PL10041, PL12081,
        # PL20018 and PL20040 hand over a flying mount on water and ground courses: fly those
        # too, through the seeds' heights. A swimming or running mount stays on the ground loop.
        ui.nav_riding = True
        ui.nav_flying = ui.is_flying()
        flying = ui.nav_flying
        logger.info(f'T02: already mounted at countdown, flying={flying}')
    elif flying:
        if not ui.fly_takeoff(climb_s=0, heading=bearing(course.start, course.seeds[0])):
            return False
    elif not ui.mount_set(True):
        return False
    motion = FlyMotion if flying else RaceMotion
    ui._nav_sync_speed_max(motion)
    ui.device.screenshot_interval_set(ui.GOTO_SCREENSHOT_INTERVAL)
    previous = None
    index = 0
    controller = None
    lost = Timer(2.5)
    dash = Timer(1.5)
    last_score = confirmed = 0
    pair_seen = None
    flanked = set()
    missed = Timer(1.3)
    # Seed index -> returns for it. PL10039 gave up at 14/15 after one return with 76 s left.
    retried = {}
    approaches = {}
    final = None
    brakes = {}
    braking = None
    ground = course.kind == 0
    first_at_start = math.dist(course.start[:2], course.seeds[0][:2]) <= 2.4
    last_time = timer.current_time()
    try:
        with ui.joystick as stick:
            if flying:
                from tasks.explore.minigames.race_pilot import fly_course

                return fly_course(ui, course, timer, stick)
            for _ in ui.loop(skip_first=False):
                elapsed = timer.current_time()
                if timer.reached():
                    logger.warning(f'T02: timed out at {index}/{len(course.seeds)} after {elapsed:.1f}s')
                    return False
                interval = elapsed - last_time
                last_time = elapsed
                if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat():
                    # The CHALLENGE CLEARED screen comes on the last pickup
                    return index >= len(course.seeds) - 1 and ui.appear(MG_RACE_CLEARED)
                active = _active(ui)
                finish_pair = False
                if not active:
                    if final is not None:
                        return True
                    # The HUD and mount may both disappear on contact with the final seed.
                    # Release immediately and require an independent final position fix.
                    finish_pair = index == len(course.seeds) - 2 and index > 0 and last_score == index
                    if not finish_pair and index != len(course.seeds) - 1:
                        return False
                    stick.release()
                    stick.fly_vertical_release()
                elif not ui.is_mounted():
                    return False
                fix = ui.minimap.update(ui.device.image, rotation=False)
                if fix.position is None or fix.camera is None or fix.similarity < .68 or fix.inlier < .42:
                    if not active:
                        return False
                    stick.release()
                    stick.fly_vertical_release()
                    controller = previous = None
                    pair_seen = None
                    if lost.start().reached():
                        return False
                    continue
                lost.clear()
                here = fix.position
                ui.device.stuck_record_clear()
                if not fix.local:
                    previous = None
                if finish_pair:
                    # PL10039 has a short final straight. This only permits
                    # checking for finish-line rewards after the HUD is gone.
                    # Credit still requires an independent gold chest.
                    return _finish_pair(previous, here, course, interval)
                if final is not None:
                    # The time stamp of the last location is not a score.
                    # Allow for the delayed counter before dismounting or retrying.
                    score = _score(ui, len(course.seeds))
                    stable = score is not None and score == last_score
                    last_score = score
                    if stable and score == len(course.seeds):
                        return True
                    waited = elapsed - final
                    if waited <= 3.5 and (not stable or waited < 1.3):
                        continue
                    if (waited <= 3.5 and index in retried and score == index
                            and _late_finish(course, here, score, fix)):
                        # At 03:58:50 the HUD was still 14/15 after 1.6 s.
                        # When the player stopped by the penultimate orb three
                        # finish indicators appeared. Wait up to 3.5 s for an
                        # actual count or world transition, then return again.
                        continue
                    if score != index or retried.get(index, 0) >= SEED_RETRIES or not fix.local:
                        return False
                    retried[index] = retried.get(index, 0) + 1
                    if (math.dist(here, course.seeds[index][:2]) <= 2.4
                            and not _recross(stick, ui, course, index, approaches.get(index), timer)):
                        return False
                    logger.info(f'T02: HUD {score}/{len(course.seeds)}, retrying the final seed '
                                f'({retried[index]}/{SEED_RETRIES})')
                    final = previous = controller = braking = None
                    confirmed = score
                    missed.clear()
                    continue
                distance = math.dist(here, course.seeds[index][:2])
                if fix.local and 2.4 < distance <= 12.:
                    approaches[index] = here
                drift = math.dist(previous, here) if previous is not None else 0.
                # PL10039: the fifth pickup accelerates into a 49 degree turn,
                # with just 9 m to seed six. Don't hold through a slow OCR call.
                if (active and braking is None and index not in brakes and _tight_bend(course, index)
                        and _coasting_to_seed(previous, here, course.seeds[index], interval)):
                    stick.release()
                    braking = elapsed
                    brakes[index] = 1
                    logger.info(f'T02: coasting into bend at seed {index + 1} from {here}')
                # Only sample around crossings. A cloud frame may miss a 2.4 m seed even on a
                # straight line. Confirm the game count before driving past a missed seed.
                score = None
                boost = (fix.local and active and distance > 2.4
                         and _boost_crossing(previous, here, course.seeds[index], interval))
                if active and (boost or braking is not None or pair_seen is not None
                               or confirmed < index or distance <= 6 or (index == 0 and first_at_start)):
                    score = _score(ui, len(course.seeds))
                    # PL10048: 0/8 became 2/8 between two frames. The first
                    # seed was 9.1m behind, so a retry at the old waypoint
                    # ran back into a rock. Do not extrapolate to the finish.
                    if (fix.local and score == index + 2 and _close_pair(course, index, here)
                            and not crossed(previous, here, course.seeds[index])):
                        if pair_seen is None:
                            pair_seen = elapsed, here
                            stick.release()
                            last_score = score
                            previous = here
                            continue
                        stamp, point = pair_seen
                        dt = elapsed - stamp
                        if (score == last_score and 0. < dt <= 2.
                                and math.dist(point, here) <= dt * motion.SPEED_MAX + 1.):
                            index += 2
                            confirmed = index
                            logger.info(f'T02: two pickups confirmed at {here}, HUD {score}/{len(course.seeds)}')
                            pair_seen = previous = controller = braking = None
                            missed.clear()
                            last_score = score
                            continue
                    pair_seen = None
                    if score is not None and score == last_score and confirmed <= score <= index + 1:
                        confirmed = score
                        if confirmed < index and missed.start().reached():
                            if retried.get(confirmed, 0) >= SEED_RETRIES:
                                logger.warning(f'T02: seed {confirmed + 1} still missing on the HUD')
                                return False
                            logger.info(f'T02: HUD {confirmed}/{len(course.seeds)}, returning for seed {confirmed + 1} '
                                        f'from {here}')
                            retried[confirmed] = retried.get(confirmed, 0) + 1
                            index = confirmed
                            controller = previous = None
                            braking = None
                            missed.clear()
                            if math.dist(here, course.seeds[index][:2]) <= 2.4:
                                if not fix.local or not _recross(
                                        stick, ui, course, index, approaches.get(index), timer):
                                    return False
                                continue
                        elif confirmed >= index:
                            missed.clear()
                    last_score = score
                seed = course.seeds[index]
                passed = crossed(previous, here, seed)
                # PL20117: the first two seeds are only 6.86 m apart. At
                # 13.4 m/s a slow frame can cross the first and finish on
                # the second. Only extend the geometry window with a matching
                # count. Leave confirmation and missed-seed recovery intact.
                if boost and (score == index + 1 or (
                        score == index + 2 and index + 1 < len(course.seeds)
                        and crossed(previous, here, course.seeds[index + 1], max_span=18.))):
                    passed = True
                advanced = passed or confirmed == index + 1
                if advanced:
                    # A HUD increment does not stop the mount. On a tight bend,
                    # keep sampling the drift until the same two-fix stop check passes.
                    if not _tight_bend(course, index):
                        braking = None
                    index += 1
                    logger.info(f'T02: passed seed location {index}/{len(course.seeds)} in {elapsed:.1f}s '
                                f'at {here}, camera={fix.camera:.0f}, counter={score}')
                    if index == len(course.seeds):
                        if not active or score == index:
                            return True
                        # The HUD is still up and the count is incomplete or unreadable.
                        # Stay mounted until the transition or two confirmed readings.
                        stick.release()
                        stick.fly_vertical_release()
                        index -= 1
                        final = elapsed
                        previous = None
                        continue
                    seed = course.seeds[index]
                    controller = None
                    # PL10039's short 14 -> 15 stretch can go from the previous
                    # pickup to inside the final circle in one slow frame.
                    if fix.local and 2.4 < math.dist(here, seed[:2]) <= 12.:
                        approaches[index] = here
                    if math.dist(here, seed[:2]) <= 2.4:
                        # PL10048: the first two seeds are only 7.64 m apart.
                        # One fast frame may cross the first and end inside the
                        # second. A new controller here would immediately return
                        # "arrive" and abort. Read the next frame before steering.
                        stick.release()
                        previous = here
                        continue
                    if ground and confirmed < index and score is not None and score < index:
                        # PL20040: the course passed within 2.4 m of seed three, but
                        # the HUD stayed at 2/15. Limit drift while awaiting confirmation.
                        if braking is None:
                            stick.release()
                            braking = elapsed
                if not active:
                    return False
                if braking is not None:
                    # PL10039: the boost continued 36 m after release. Once the HUD
                    # confirms the pickup, steer out of a sustained glide immediately,
                    # without treating an ordinary 1–2 m coast as a new approach.
                    delay = elapsed - braking
                    boosted = (0 < index <= confirmed and drift >= 3. and .1 <= interval <= 1.25
                               and 6. <= drift / interval <= motion.SPEED_MAX)
                    pending_pickup = last_score == index + 1 and delay < 2.
                    if delay > 3.5:
                        logger.warning(f'T02: unresolved drift at seed {index + 1}, HUD={confirmed}, fix={here}')
                        return False
                    if (pending_pickup or previous is None or delay < .45
                            or (not boosted and drift > .45) or (confirmed < index and delay < 1.3)):
                        previous = here
                        continue
                    if (ground and not boosted and brakes.get(index) == 1 and index not in flanked
                            and fix.local and confirmed == score == index and not advanced):
                        from tasks.map.control.joystick import walk_pulse

                        side = _ground_flank(ui, here, seed)
                        # PL10039: the first counter read at the tree took .94s.
                        # Stay released within the same 3.5s brake window and
                        # recompute both legs on a fresh fix before spending the step.
                        now = timer.current_time()
                        if side is not None and game_lang() == 'cn' and (now - elapsed >= .75 or now - braking > 3.5):
                            previous = here
                            continue
                        if side is not None and not timer.reached() and now - elapsed < .75:
                            stick.release()
                            angle = bearing(here, side) - fix.camera - GotoController.CONE_OFFSET
                            logger.info(f'T02: blocked approach to seed {index + 1}, step towards {side}')
                            walk_pulse(ui.device, angle, 350)
                            flanked.add(index)
                            braking = controller = previous = None
                            continue
                    # Two stable fixes after release. Recompute the heading from the stopped
                    # mount rather than carrying a turn from the previous leg into the retry.
                    braking = controller = previous = None
                    if boosted:
                        logger.info(f'T02: steering into seed {index + 1} during boost from {here}')
                overshot = not advanced and _overshot(previous, here, seed)
                travel = bearing(previous, here) if previous and math.dist(previous, here) > 1 else None
                aim = _intercept(previous, here, seed, interval) if ground and fix.local else None
                previous = here
                if controller is None:
                    waypoint = Waypoint(seed[:2], threshold=2.4, height=seed[2], precise=True, timeout=15.0)
                    controller = GotoController(waypoint, end=False, motion=motion)
                controller.camera_hint(fix.camera)
                command = controller.step(here, elapsed, local=fix.local)
                # PL10039: 6/15 was visible 24.8 m away from the sixth location.
                # A stall outside the 6 m OCR window needs a stationary counter check.
                if (overshot or command.action == 'stuck') and brakes.get(index, 0) < 2:
                    # PL10039 ran 12.7 m past seed 4, then circled 6–14 m to either side.
                    logger.info(f'T02: braking before retrying seed {index + 1} from {math.dist(here, seed[:2]):.1f}m')
                    stick.release()
                    braking = elapsed
                    brakes[index] = brakes.get(index, 0) + 1
                    continue
                if command.action == 'steer':
                    stick.camera = command.camera
                    stick.steer(command.bearing if aim is None else aim, run=command.run)
                    # PL20018 is 432 m in 40 seconds. Save the mount sprint for straight
                    # approaches and retain the standard terrain, food and cooldown checks.
                    if (course.kind == 0 and command.run and travel is not None
                            and math.dist(here, seed[:2]) >= 30 and index not in brakes
                            and controller.start_distance - math.dist(here, seed[:2]) > 2
                            and abs(angle_diff(command.bearing, travel)) < 10
                            and dash.reached() and ui._nav_mount_dash_due(waypoint, here)):
                        stick.dash()
                        dash.reset()
                elif command.action == 'release':
                    stick.release()
                elif command.is_end:
                    logger.warning(f'T02: stopped before seed {index + 1} ({command.action})')
                    return False
    finally:
        ui.device.screenshot_interval_set()
    return False


def mount_race(ui, spec: MinigameSpec) -> str:
    from tasks.explore.minigames.race_finish import (
        claim_finish, pending_finish, remember_finish, resume_finish, wait_finish,
    )

    course = Course.from_spec(spec)
    if not course:
        return SKIP
    pending = pending_finish(ui, spec)
    if pending:
        return resume_finish(ui, spec, pending)
    ui._mg_sign_climbed = None
    started = _start(ui, spec, course)
    if not started and _sign_fight(ui, spec):
        started = _start(ui, spec, course)
    if not started:
        if not ui.is_in_main():
            ui._mg_safe_exit()
        elif getattr(ui, '_mg_race_sign', 'unknown') is None:
            # Missing finish chests say nothing of a finish: only the drawer's medals or the panel do
            # (PL20018 and PL10107 were taken as completed and claimed earlier, neither had finished)
            logger.info(f'T02 pl={spec.id}: no prompt at the sign, the record stays as it is')
        return FAILED
    logger.info(f'T02 pl={spec.id}: {len(course.seeds)} seeds, gold {course.gold}s, course limit {course.limit}s')
    ui._mg_active_race = course
    try:
        left = _wait_clock(ui, spec, course)
        if left is None:
            return FAILED
        # The game's clock runs from now. Fly for seeds until it ends: a finished round can count on the
        # exploration panel below one star (a T05 chick course at 5/19, 2026-12-15).
        timer = Timer(left).start()
        passed = _race(ui, course, timer)
        finish_time = timer.current_time()
    finally:
        if ui.is_in_main():
            ui._mg_dismount()
    if not passed:
        return FAILED
    # Collect only after all the course locations and a natural transition back to the world.
    # Exiting an unfinished race and walking to a random nearby chest is never a completion.
    if not wait_finish(ui, spec):
        return FAILED
    gold = finish_time <= course.gold
    logger.info(f'T02 pl={spec.id}: finished in {finish_time:.1f}s, gold {course.gold}s')
    remember_finish(ui, spec, gold)
    ui._mg_dismount()
    return claim_finish(ui, spec, gold)
