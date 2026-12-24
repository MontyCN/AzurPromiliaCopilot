"""
T19 滚地飞犰 aimed from the game data instead of finding barrels on screen.

Seen on the recorded rolls (12-13..12-15):
- The rear view keeps the camera yaw the character had when 奇波变身 was tapped (20203 21:53: the same skyline before
  and after the tap), so the yaw is known from the minimap cone at the tap.
- The armadillo rolls straight along the view. After a roll the view comes back to the yaw of that roll: 20095
  22:36 rolled after a 3.4° correction and its next view was the corrected one (0.0° apart); 12036 02:35 turned
  +32 then -17 and its third view was +18° from the first.
- A drag in the rear view turns more than asked: 35° sweeps measured 43-50° (20009, 20203), 2.5° gave 3.4°.
- Barrel faces are mostly hidden by fences and wheat: barrel_centres found nothing on 20009/20203 recordings, and
  the 35° sweeps that searched for them ended in 'no stable aligned lane' on almost every attempt.

Seen on the first planned rolls (wave cl, 12-15 07:18-07:22):
- Rebound0 rails are 4.0-4.8 m fences (pre_puzzle_fence). Their positions and yaws come from the client playable
  assets (bowling_rails). On 20095 fence 21 runs across both inner columns 8.3 m out: all three wave cl rolls
  aimed at those columns came back.
- The tutorial says the release power follows the charge (长按进行蓄力，松开蓄力，就可以对应的力度开始翻滚). Fixed
  1.2-1.6 s holds released at about a third to half of the gauge: every 12036 roll lost speed on the slope up to the
  pen and rolled off to the left.
"""
import math

import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.explore.asset import MG_BOWLING_ROLL
from module.device.control import TouchBuilder
from tasks.explore.minigames.look_time import older_by
from tasks.map.control.joystick import CONTACT_ACTION
from tasks.map.control.waypoint import GotoController
from tasks.map.resource.resource import angle_diff

# A barrel falls when the armadillo passes within this distance of its centre (body + barrel radius), metres
HIT_RADIUS = .9
# The armadillo touches a fence when its centre comes within this distance of the fence line: the rolling body
# (barrel radius 0.49 in world_item 602164, about the same) plus the half width of the fence box
BODY_RADIUS = .5
# Roll 1 aims through the arrow (spawner 6040830) nearest the first planned lane. Every recorded roll so far was
# stopped about 3.2 m out by the launch air wall (pre_puzzle_dulu_airwall, see bowling_rails): 12036 slid along it
# at 4 m (wave 5), 20095 bounced off it back to the plaza (wave cl). The arrows sit on that wall line, at its front
# corners on 12035 / 12036 / 20095 and across its middle on 20009 / 20202 / 20203. Whether they let the armadillo
# out is not in any decoded table (the playable blueprint holds the rule), so roll 1 tests it. Flip per board.
# Wave 7a (12-15 10:28, 10:30): the arrow probes did not leave by the arrows. 12036 met the right front corner and
# rolled off to the left, 20095 rolled out of the challenge. The bowling blueprint (ast_playable_transform_into_
# kibo_main) hides the AirWall when the roll starts (技能开始 -> SetPlayableObjectEntityShowState AirWall), so the
# wall is not what stops a roll. Off on every board.
PROBE_ARROWS = {12035: False, 12036: False, 20009: False, 20095: False, 20202: False, 20203: False}
# Roll 1 along these bearings stayed inside the challenge on the live boards, where the planned first lane left it
# (12036 21.0° at 09:04 / 17:43 / 18:58 / 21:12, 20095 249-268° at 09:05 / 10:30 / 17:57 / 21:08). A round that
# leaves after roll 1 never counts; 20203's three-roll round at 21:09 moved 丰饶谷地 50 -> 51/84 at 0/6.
#   12036 71.4°: 10:28, all three rolls played.  20095 225.5°: 07:18 (wave cl), all three rolls played.
FIRST_LANE = {12036: 71.4, 20095: 225.5}
# 20095 23:43: roll 1 aimed at the central column (barrel seen at x=665 before the press) met fence 21 and its
# rebound at a 0.51 release crossed the launch area onto the plaza, out of the challenge. The wave cl rolls on the
# same lanes at 0.37-0.44 stopped on the plaza inside the challenge and all three rolls were played.
# 12-16 08:36 (run 7): at 0.37 / 0.44 both rolls along 225.5° met fence 21 and bounced straight back over the launch
# area onto the plaza; roll 1 stopped there, roll 2 rolled on and the challenge ended before roll 3. A weak roll that
# stops short of the fence (8.3 m) keeps the round alive.
CHARGE_BY_BOARD = {20095: .2}
# Boards where every roll repeats the first lane. 20095 06:28: roll 1 along 225.5° at 0.32 stayed in, roll 2 along
# the planned 177.5° left the challenge before roll 3 and the round did not count.
SAME_LANE = {20095}
# The charge gauge: an arc right of the roll button, filled from the bottom (blue under 115) over a pale track
# (blue about 150). Rows of the arc and its left edge on 720p.
GAUGE_TOP, GAUGE_BOTTOM = 405, 690
# (row, left edge, right edge) of the arc, measured on the 20095 and 12036 holds (the same on both)
GAUGE_EDGES = (
    (405, 1002, 1054), (425, 1010, 1059), (445, 1017, 1063), (465, 1022, 1066), (485, 1026, 1067),
    (505, 1028, 1066), (525, 1028, 1064), (545, 1027, 1061), (565, 1025, 1056), (585, 1021, 1050),
    (605, 1016, 1042), (625, 1008, 1032), (645, 999, 1020), (665, 989, 1006), (685, 976, 989),
)
# Release the charge at this part of the gauge. 0.37-0.44 (fixed holds, wave cl) reached the 9 m front fence of
# 20095 and stayed in the challenge. 1.0 (wave 5, 09:04 and 09:05) carried 12036 into the trees and 20095 across
# the plaza, out of the challenge after the first roll. Bracket between the two.
# Rounds that ended after roll 1 (the armadillo left the area): releases read 0.72-1.0 (12036 17:43 / 18:58,
# 20095 17:57, 20203 17:52, 09:04-09:05). Rounds that played all three rolls: 0.37-0.44 (wave cl 07:18, 07:20)
# and 0.51-0.72 (12035 17:46, 20009 17:49). Only finished rounds have moved the panel (雾叶密林 62 -> 63).
CHARGE = .45
ROLL_BUTTON = (1156, 610)
# The aim preview of PlayableBowlingNode (same blueprint): trajectoryInitialLength 20, trajectoryTotalLength 24,
# trajectoryReboundCount 1. Plan within what the game itself shows: one rebound, 24 m.
BOUNCES = 1
TRAVEL = 24.
# Degrees below which a drag is no more than a tap
SMALLEST_TURN = 1.8
# Lanes are searched at this step, degrees
STEP = .25
# Expected aiming error of a roll, degrees: the direction read from the barrels and the rear-view drag
AIM_ERROR = 1.5


def _along(origin, theta, point):
    """Distance along the lane and distance off the lane of a point, metres."""
    dx, dz = point[0] - origin[0], point[1] - origin[1]
    s, c = math.sin(math.radians(theta)), math.cos(math.radians(theta))
    return dx * s + dz * c, abs(dx * c - dz * s)


def _capsule(p, u, a, b, r):
    """
    First contact of a circle of radius r moving from p along unit u with segment ab.

    Returns:
        tuple[float, tuple] | None: (distance travelled, unit normal to reflect about)
    """
    ex, ez = b[0] - a[0], b[1] - a[1]
    length = math.hypot(ex, ez)
    ex, ez = ex / length, ez / length
    nx, nz = -ez, ex
    best = None
    dn = u[0] * nx + u[1] * nz
    if abs(dn) > 1e-9:
        for side in (r, -r):
            t = ((a[0] + nx * side - p[0]) * nx + (a[1] + nz * side - p[1]) * nz) / dn
            if t > 1e-6:
                hx, hz = p[0] + u[0] * t, p[1] + u[1] * t
                along = (hx - a[0]) * ex + (hz - a[1]) * ez
                if 0 <= along <= length and (best is None or t < best[0]):
                    best = t, (nx, nz)
    for c in (a, b):
        fx, fz = p[0] - c[0], p[1] - c[1]
        k = fx * u[0] + fz * u[1]
        disc = k * k - (fx * fx + fz * fz - r * r)
        if disc >= 0:
            t = -k - math.sqrt(disc)
            if t > 1e-6 and (best is None or t < best[0]):
                hx, hz = p[0] + u[0] * t - c[0], p[1] + u[1] * t - c[1]
                best = t, (hx / r, hz / r)
    return best


def _rail_ends(rail):
    """A rail is ((x, z) centre, fence bearing, half length, half width)."""
    (cx, cz), direction, half, _ = rail
    ux, uz = math.sin(math.radians(direction)), math.cos(math.radians(direction))
    return (cx - ux * half, cz - uz * half), (cx + ux * half, cz + uz * half)


def _ray(origin, theta, barrels, rails, bounces=BOUNCES, travel=TRAVEL):
    """Barrels the roll passes, rebounding off the rails like a ball."""
    ends = [(*_rail_ends(rail), BODY_RADIUS + rail[3]) for rail in rails]
    p = origin
    u = math.sin(math.radians(theta)), math.cos(math.radians(theta))
    hits = []
    left = travel
    for _ in range(bounces + 1):
        contact = None
        for a, b, r in ends:
            found = _capsule(p, u, a, b, r)
            if found is not None and (contact is None or found[0] < contact[0]):
                contact = found
        leg = min(left, contact[0]) if contact else left
        for i, (x, z) in enumerate(barrels):
            forward = (x - p[0]) * u[0] + (z - p[1]) * u[1]
            side = abs((x - p[0]) * u[1] - (z - p[1]) * u[0])
            if 0 < forward < leg and side < HIT_RADIUS and i not in hits:
                hits.append(i)
        left -= leg
        if contact is None or left <= 0:
            break
        p = p[0] + u[0] * leg, p[1] + u[1] * leg
        nx, nz = contact[1]
        dot = u[0] * nx + u[1] * nz
        u = u[0] - 2 * dot * nx, u[1] - 2 * dot * nz
    return hits


def spec_rails(spec, origin=None):
    """Rebound0 fences of a board from the client playable asset (bowling_rails.RAILS)."""
    from tasks.explore.minigames.bowling_rails import FENCE_HALF_LENGTH, FENCE_HALF_WIDTH, RAILS

    rails = []
    for _, dx, dz, yaw, scale in RAILS.get(spec.id, ()):
        centre = (spec.pos[0] + dx, spec.pos[1] + dz)
        rails.append((centre, (yaw + 90.) % 360., FENCE_HALF_LENGTH * scale, FENCE_HALF_WIDTH * scale))
    return rails


def _middle(best, good, reach=20):
    """
    The middle of the run of good bearings round the best one. 20202 12-24 14:25: the first lane had 1.5° to spare
    beside the front fence and 2° on the other side, the roll 3° beside it met the fence end and left the challenge.
    """
    low = high = best
    while best - low < reach and good(low - 1):
        low -= 1
    while high - best < reach and good(high + 1):
        high += 1
    return (low + high) // 2


def plan_lanes(origin, barrels, rails, shots=3):
    """
    Greedy straight rolls, each at the bearing with the most standing barrels expected under the aiming error.

    Returns:
        list[tuple[float, int, float, float]]: (bearing, barrels hit at that bearing, expected barrels within
            ±AIM_ERROR, farthest barrel distance)
    """
    standing = set(range(len(barrels)))
    count = round(360 / STEP)
    angles = [i * STEP for i in range(count)]
    reach = round(AIM_ERROR / STEP)
    lanes = []
    for _ in range(shots):
        scores = [len(standing.intersection(_ray(origin, a, barrels, rails))) for a in angles]
        if not any(scores):
            break
        expected = [sum(scores[(i + k) % count] for k in range(-reach, reach + 1)) / (2 * reach + 1)
                    for i in range(count)]
        best = max(range(count), key=lambda i: (expected[i], scores[i]))
        hits = standing.intersection(_ray(origin, angles[best], barrels, rails))
        if not hits:
            break
        best = _middle(best, lambda i: hits.issubset(_ray(origin, angles[i % count], barrels, rails))) % count
        angle = angles[best]
        hits = standing.intersection(_ray(origin, angle, barrels, rails))
        standing -= hits
        far = max(_along(origin, angle, barrels[i])[0] for i in hits)
        lanes.append((angle, len(hits), round(expected[best], 2), far))
    return lanes


def spec_plan(spec):
    """
    Planned rolls of a T19 board, rebounds included. A board whose rails leave no lane to a barrel gets one roll
    at the middle of the barrels: its overhead replay shows the rails for the next plan.
    """
    from tasks.explore.minigames.bowling import _barrels

    starts = spec.objects_by_tag('start')
    barrels = _barrels(spec)
    if len(starts) != 1 or not barrels or not spec.target_3star_score:
        return []
    origin = spec.object_world_pos(starts[0])[:2]
    points = [spec.object_world_pos(o)[:2] for o in barrels]
    lanes = plan_lanes(origin, points, spec_rails(spec, origin))
    if lanes:
        return lanes
    x = sum(p[0] for p in points) / len(points)
    z = sum(p[1] for p in points) / len(points)
    centre = (math.degrees(math.atan2(x - origin[0], z - origin[1])) + 360.) % 360.
    return [(centre, 0, 0., math.dist((x, z), origin))]


def arrow_lane(spec, lane):
    """Bearing from the start to the arrow nearest a planned lane, None without arrows."""
    starts = spec.objects_by_tag('start')
    if len(starts) != 1:
        return None
    x0, z0 = spec.object_world_pos(starts[0])[:2]
    bearings = []
    for o in spec.objects_by_tag('arrow'):
        x, z = spec.object_world_pos(o)[:2]
        bearings.append((math.degrees(math.atan2(x - x0, z - z0)) + 360.) % 360.)
    return min(bearings, key=lambda b: abs(angle_diff(b, lane)), default=None)


def view_yaw(fix):
    """The view direction from a minimap fix, None if the fix cannot tell it."""
    numbers = [getattr(fix, name, None) for name in ('camera', 'similarity', 'inlier')]
    if (getattr(fix, 'position', None) is None or not getattr(fix, 'local', False)
            or not all(isinstance(n, (int, float)) and math.isfinite(n) for n in numbers)
            or fix.similarity < .68 or fix.inlier < .42):
        return None
    return (fix.camera + GotoController.CONE_OFFSET) % 360.


def remember_yaw(ui, fix):
    """Call on the fix taken right before tapping 奇波变身."""
    yaw = view_yaw(fix)
    ui._bowling_yaw = yaw
    if yaw is not None:
        logger.info(f'T19: rear view yaw at the transformation {yaw:.1f}°')


def cone_target(lane):
    """The minimap cone reading that puts the view on a lane bearing."""
    return (lane - GotoController.CONE_OFFSET) % 360.


def hold_ms(far):
    return min(1650, max(650, round(far * 95)))


def gauge_fill(image):
    """
    Part of the charge gauge filled, None when the gauge is not shown.
    The 20095 and 12036 holds (1.1-1.6 s) were caught at 0.26-0.48. The arc is fixed UI: every sampled row must
    match its edges, wheat and pink flowers at the same place gave 0.5-1.0 without them.
    """
    if getattr(image, 'shape', None) != (720, 1280, 3):
        return None
    top = None
    for y, left, right in GAUGE_EDGES:
        row = image[y, left - 6:right + 7].astype(int)
        r, b = row[:, 0], row[:, 2]
        orange = (r > 200) & (r - b > 60)
        xs = np.flatnonzero(orange)
        if not len(xs) or abs(xs[0] - 6 - 0) > 3:
            return None
        gaps = np.flatnonzero(np.diff(xs) > 2)
        end = xs[gaps[0]] if len(gaps) else xs[-1]
        if abs(end - 6 - (right - left)) > 3:
            return None
        inner = row[8:right - left + 5]
        blue = inner[:, 2].mean()
        if 135 <= blue <= 170 and 175 <= inner[:, 1].mean() <= 205:
            continue
        if blue < 115 and inner[:, 0].mean() > 220:
            if top is None:
                top = y
            continue
        return None
    if top is None:
        return 0.
    return (GAUGE_BOTTOM - top) / (GAUGE_BOTTOM - GAUGE_TOP)


# How the gauge fills near the release, parts per second: 0.37 -> 0.72 in 0.65 s and 0.16 -> 0.37 in 0.56 s
# (20202 12-24 01:16), 0.44 -> 0.58 between two looks of 0.3 s on 12-21
GAUGE_RATE = .47
# The reading at the release of the rounds played to their end, above the charge asked: CHARGE .45 was released at 0.58
# (all ten rolls of 12-21), the first look at or over it
OVER_CHARGE = .13


def _release_in(device, fill, charge):
    """
    Returns:
        float: Seconds from now until the gauge is where the release belongs, below 0 when it is past it
    """
    return (charge + OVER_CHARGE - fill) / GAUGE_RATE + older_by(device)


def charged_roll(ui, timeout=6., charge=None):
    """
    Hold the roll button until the gauge is where the charge belongs, or turns back down, then release.

    The release is timed from the last look before it. 20202 12-24 01:16: with a look every 0.65 s the gauge read 0.37,
    then 0.72, the roll came back off the barrels and left the challenge after the first of three.
    """
    builder = TouchBuilder(ui.device, contact=CONTACT_ACTION)
    builder.down(*ROLL_BUTTON).commit()
    builder.send()
    target = CHARGE if charge is None else charge
    peak = 0.
    fill = None
    wait = 0.
    clock = Timer(timeout).start()
    last = None
    look = 0.
    try:
        for _ in ui.loop(skip_first=False, timeout=timeout):
            now = clock.current_time()
            look = 0. if last is None else now - last
            last = now
            fill = gauge_fill(ui.device.image)
            if fill is None:
                continue
            if peak >= target - .1 and fill < peak - .1:
                break
            peak = max(peak, fill)
            if not fill:
                continue
            left = _release_in(ui.device, fill, target)
            # The next look would come too late, a little slower than the last one counts too
            if left <= 1.3 * look:
                wait = max(0., left)
                break
    finally:
        builder = TouchBuilder(ui.device, contact=CONTACT_ACTION)
        if wait:
            builder.wait(int(wait * 1000))
        builder.up().commit()
        builder.send()
        ui.device.stuck_record_clear()
    logger.info(f'T19: released the roll {wait:.2f}s after gauge {fill if fill is None else round(fill, 2)}, '
                f'peak {peak:.2f}, a look every {look:.2f}s')
    return fill


def _scene(image):
    return image[150:400:6, 200:1080:6].astype(int)


def _difference(a, b):
    return float(abs(a - b).mean())


# Mean difference of two still rear views at the same yaw and place. 20095 22:36: the view that came back after
# the roll was 7.5-8.4 from the view the roll left from, the armadillo stopped on the plaza 28, and the same
# place 3.4° earlier 19.9.
SAME_VIEW = 12.
# Mean difference of consecutive frames of a still view (1.6-4.4 on 20095), the follow camera moves 8-33
STILL_VIEW = 6.
# Seconds of still views without a clear reading of the barrels until the view counts as the one of the previous roll.
# 20202 12-24 14:25:12: the view that came back was .8° beside it, 16.9 by _difference, and was waited for to the end
BACK_AFTER = 8.
# Degrees off the lane a roll may start with where the barrels show the direction, and turns until it starts anyway
AIMED = .8
TURNS = 4
# A turn below SMALLEST_TURN is no drag: turn this far past the lane, the next turn comes back onto it
PAST = 6.


def _next_turn(delta, measured):
    """Degrees to turn for a view that is delta beside the lane, None if it can roll."""
    if abs(delta) < (AIMED if measured else SMALLEST_TURN):
        return None
    return delta if abs(delta) >= SMALLEST_TURN else delta + math.copysign(PAST, delta)


def aim_planned(ui, yaw, lane, total, remaining, floor, reference=None, spec=None):
    """
    Turn the rear view from the yaw it came back to onto the next planned lane.

    The barrels on screen tell the direction (bowling_view), before and after each turn. Where they do not, the yaw kept
    since the transformation counts and one turn is made from it.

    Args:
        yaw (float): The yaw of the view now, or of the previous roll
        lane (float): Bearing to roll along
        reference: Scene of the view the previous roll left from: the view must come back to it first
        spec: The board, None to go by the yaw alone

    Returns:
        tuple[int, float, object] | None: (knocked, the yaw aimed, its scene), None if the view never came back
    """
    from tasks.explore.minigames.bowling import _rear_view, read_rolls
    from tasks.explore.minigames.bowling_view import barrel_yaw

    turns = 0
    unread = Timer(BACK_AFTER)
    previous = None
    for _ in ui.loop(skip_first=False, timeout=(25., 2)):
        if ui.appear(POPUP_CONFIRM) or ui.is_in_main():
            return None
        image = ui.device.image
        if not ui.appear(MG_BOWLING_ROLL) or not ui._mg_is_challenge_hud() or not _rear_view(image):
            previous = None
            continue
        state = read_rolls(image, total)
        if state is None or state[1] != remaining or state[0] < floor:
            previous = None
            continue
        if state[0] == total:
            return total, yaw, None
        scene = _scene(image)
        # The follow camera of the last roll also shows the armadillo's back
        still = previous is not None and previous[0] == state and _difference(scene, previous[1]) < STILL_VIEW
        previous = state, scene
        if not still:
            continue
        seen = None if spec is None else barrel_yaw(image, spec, yaw)
        if seen is not None:
            yaw = seen
        elif not turns and reference is not None and _difference(scene, reference) >= SAME_VIEW:
            if spec is None or not unread.started():
                unread.start()
                continue
            if not unread.reached():
                continue
            logger.info(f'T19: no clear barrels for {BACK_AFTER:.0f}s, the view counts as the one of the last roll')
        delta = angle_diff(lane, yaw)
        turn = _next_turn(delta, seen is not None)
        if turn is None or turns >= TURNS:
            return state[0], yaw, scene
        logger.info(f'T19: view {yaw:.1f}°, lane {lane:.1f}°, turning {turn:+.1f}°')
        if ui.joystick.camera_turn(turn) is False:
            return state[0], yaw, scene
        ui._mg_settle(.65)
        yaw = (yaw + turn) % 360.
        turns += 1
        previous = None
    logger.warning(f'T19: the rear view did not settle for the roll along {lane:.1f}°')
    return None
