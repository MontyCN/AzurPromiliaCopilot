"""T24: where to stand and look while the moles pop up, and how to get to one before it digs back in.

Blueprint ast_level_puzzle_whack_mole: a mole pops up every 2-3 s (phase1_Interval) for the first half of the round
and up to every second after it (phase2_IntervalMax, phase2_TriggerByElapsedRatio .5); one of the three pop-up
entities is the decoy. PL12055 05:16 showed a raised mole with its question mark for 2.1-2.6 s, so from the second
sighting about 1.5 s are left for the run and the strike. The sign is 4-15 m from the holes and runs at 4.25 m/s
(MotionModel.RUN_SPEED) cover 6 m in that time only from a standstill close to the holes: stand among them first.
"""
import math
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from module.device.control import TouchBuilder
from tasks.combat.field import FIGHT_ATTACK
from tasks.explore.minigames.cage_route import _floor
from tasks.explore.minigames.mole_sight import FOCAL, MOUND_FROM_QUESTION, PLAYER_BOX, mound_y
from tasks.map.control.joystick import CONTACT_JOYSTICK, DASH_BUTTON, JOYSTICK_CENTER, RADIUS_RUN, angle_to_point
from tasks.map.control.waypoint import MotionModel

# A hole to watch from the stance: inside the view, with its question mark clear of the character, out to FAR or
# out to the reach a round can learn (REACH - STOP_SHORT + STOP_MAX). Out to 6 m the stances watched 2-3 holes
# (12056 3 of 8); out to 7.3 m 12055 and 12056 watch 4. The longer one is only taken when it watches more holes:
# 22:23 its 20015 stance, as many holes at another bearing, looked into crates the navmesh does not have (0 strikes)
# where the 6 m one had scored 2 of 2 at 20:19.
NEAR, FAR, FAR_LEARNT = 1.8, 6., 7.3
# A strike leaves after the first reading and runs 4.25 m/s with a dash; a 2 s mole 7.2 m off was gone
# (12055 10:05:40, MISS). 20505 09:09: the stance watched two holes at 5.9 and 6.2 m, their moles showed four times
# in 25 s and were never run at under the 5.5 m used then; the strikes from 4.5-5.3 m scored at 20267.
REACH = 6.3
# 12055 09:14 stood 0.6 m from the stance: the 2 m hole it watched moved from 31 to 43 deg off the camera, out of
# view. Watch holes from 2.5 m on, where 0.45 m moves a hole by 10 deg at most.
WATCH = 2.5
HALF_VIEW = 36.
# Two watched mounds closer than this on the screen could be read for each other
APART_X, APART_Y = 70., 35.
# Where a run starts stopping before the mole; the round then learns it from its own strikes (mole._Reach), as the
# lead may be any character. 20267 09:16 (a whip lead): strikes scored from 2.9, 3.0 and 4.0 m. 16:44 (a spear
# lead): three runs ended 1.2-1.3 m off with the mole beside the character and the thrust went straight past.
# 0.8 m suits any melee lead, a hit from farther lets the next runs stop up to 2 m short.
STOP_SHORT = .8
STOP_MAX = 2.
# Below this a short walk faces and closes on the mole; 12056 07:02: walks to 2.4 m holes took 0.9 s and ended
# 1.6 m short three times, so from 1.8 m on it runs
SLOW = 1.8
# 12055 19:21-19:22: five strikes at 5.5-6.3 m all came after the mole had dug in (MISS), the one at 4.5 m scored.
# From 3.5 m on a dash opens the run (tex_icon_skill_dash, a burst the way the joystick points): race starts went
# 3.6 m in 0.46 s with it. Count it as 1.5 m of the run (2 m left the strikes 0.6-0.9 m short).
DASH_FROM = 3.5
# The camera hangs about this far behind the character (the projection's +4 m)
CAMERA_BACK = 4.
DASH_GAIN = 1.5


@dataclass(frozen=True)
class Stance:
    point: tuple
    camera: float
    floor: float
    watched: tuple


def _worth(dist):
    """
    A hole within 5 m can be reached after its first sighting, a farther one less and less often.

    Every hole counts alike otherwise: the blueprint draws the hole of each pop from a shuffled list of all of them
    (PlayableRandomList holeRandomList), and the recordings only saw the holes the stances watched, so counting
    their pops would keep the stance where it was.
    """
    return np.where(dist <= 5., 1., np.maximum(.2, 1. - (dist - 5.) * .25))


def _views(here, floor, holes, far=FAR):
    """
    Every camera bearing (4 degree steps) from `here`: the watched holes and their worth.

    Returns:
        list[tuple[float, float, np.ndarray]]: (worth, camera, indexes of the watched holes)
    """
    holes = np.asarray(holes, dtype=np.float64)
    dx, dz = holes[:, 0] - here[0], holes[:, 1] - here[1]
    dist = np.hypot(dx, dz)
    cameras = np.arange(0., 360., 4.)
    angle = (np.degrees(np.arctan2(dx, dz))[None, :] - cameras[:, None] + 180.) % 360. - 180.
    rad = np.radians(angle)
    with np.errstate(divide='ignore', invalid='ignore'):
        # A hole 4 m straight behind has no column, it is outside the view anyway
        x = 640. + FOCAL * dist * np.sin(rad) / (dist * np.cos(rad) + 4.)
    y = np.broadcast_to(mound_y(dist, holes[:, 2] - floor), x.shape)
    # Its question floats 24 px right of the mole and must stay clear of the character
    question = x - MOUND_FROM_QUESTION[0]
    beside = (question <= PLAYER_BOX[0] - 10.) | (question >= PLAYER_BOX[2] + 10.)
    seen = ((WATCH <= dist) & (dist <= far) & (np.abs(angle) <= HALF_VIEW) & beside
            & (y >= 280.) & (y <= 520.))
    worth = (seen * _worth(dist)).sum(axis=1)
    out = []
    for row in np.flatnonzero(seen.sum(axis=1) >= 2):
        index = np.flatnonzero(seen[row])
        u, v = x[row, index], y[row, index]
        close = (np.abs(u[:, None] - u[None, :]) <= APART_X) & (np.abs(v[:, None] - v[None, :]) <= APART_Y)
        if np.count_nonzero(close) > len(index):
            continue
        out.append((float(worth[row]), float(cameras[row]), index))
    return out


def plan_stance(walk, start, holes, step=.5, reach=10., far=FAR):
    """
    The standing point and camera from which most holes can be watched and reached on foot.

    Args:
        walk: WalkGrid of the plane, with its navmesh
        start: (x, z) of the sign, where the round starts
        holes: (x, z, y) of the catalogue holes

    Returns:
        Stance: or None without a level point that watches two holes
    """
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.vertex_y is None or len(holes) < 2:
        return None
    level = float(np.mean([h[2] for h in holes]))
    cx = float(np.mean([h[0] for h in holes]))
    cz = float(np.mean([h[1] for h in holes]))
    options = []
    for gx in np.arange(cx - reach, cx + reach + 1e-6, step):
        for gz in np.arange(cz - reach, cz + reach + 1e-6, step):
            here = (float(gx), float(gz))
            if min(math.dist(here, h[:2]) for h in holes) < NEAR:
                continue
            # The ground under a stance is checked below, rank on the mean level of the holes first
            # 12055 10:04 walked 12.6 m to its stance and arrived 15 s into an 80 s round
            approach = math.dist(start[:2], here)
            for worth, camera, seen in _views(here, level, holes, far):
                options.append((worth - .05 * approach, -approach, here, camera))
    options.sort(reverse=True)
    rejected = set()
    for _, _, here, camera in options:
        if here in rejected:
            continue
        floor = _floor(mesh, here)
        line = walk.line(start[:2], here)
        if floor is None or line.is_blocked or line.water or line.steep:
            rejected.add(here)
            continue
        for worth, cam, seen in _views(here, floor, holes, far):
            if cam != camera:
                continue
            watched = tuple(tuple(holes[i]) for i in seen)
            if any(walk.line(here, h[:2]).is_blocked or walk.line(here, h[:2]).water for h in watched):
                break
            # 20015 07:04: crates stood behind the stance, the camera was pushed up and forward, the character
            # showed mid-screen and no hole fell where the projection put it. Keep the camera's place clear.
            # The walk grid did not have the crates, the navmesh had no floor under them 3-4 m behind.
            rad = math.radians(camera)
            clear = True
            for back in range(1, int(CAMERA_BACK) + 1):
                behind = (here[0] - back * math.sin(rad), here[1] - back * math.cos(rad))
                ground = _floor(mesh, behind)
                if ground is None or abs(ground - floor) > 1.5 or walk.line(here, behind).is_blocked:
                    clear = False
                    break
            if not clear:
                break
            return Stance(point=(round(here[0], 2), round(here[1], 2)), camera=camera, floor=floor, watched=watched)
    return None


@lru_cache(maxsize=8)
def stance_options(plane, start, holes):
    """
    The stances worth playing from, planned once per challenge (the navmesh and the catalogue do not change), the
    one the plan prefers first: the 7.3 m plan where it watches more holes than the 6 m one.
    """
    from tasks.map.route.walk import load_walk

    walk = load_walk(plane)
    near = plan_stance(walk, start, list(holes))
    longer = plan_stance(walk, start, list(holes), far=FAR_LEARNT)
    options = [s for s in (near, longer) if s is not None]
    if near is not None and longer is not None:
        if stance_key(longer) == stance_key(near):
            options = [longer if len(longer.watched) > len(near.watched) else near]
        elif len(longer.watched) > len(near.watched):
            options = [longer, near]
    return tuple(options)


def stance_key(stance):
    return f'{stance.point[0]:.1f},{stance.point[1]:.1f},{stance.camera:.0f}'


def stance_for(plane, start, holes, scores=None):
    """
    The stance to play from: the one that scored best live (`scores`: best score by stance_key). The plan's
    preference gets one round first, then the best score decides. 22:23 the 7.3 m stance at 20015 looked into
    crates the navmesh does not have and scored 0 where the 6 m one had scored 2.
    """
    options = stance_options(plane, start, holes)
    if not options:
        return None
    scores = scores or {}
    best = options[0]
    if stance_key(best) not in scores:
        return best
    for option in options[1:]:
        if scores.get(stance_key(option), -1) > scores.get(stance_key(best), -1):
            best = option
    return best


def run_press(dist, stop=STOP_SHORT):
    """Seconds of a full joystick push that end `stop` metres before a mole `dist` metres away, 0 to walk."""
    if dist <= SLOW:
        return 0.
    gain = DASH_GAIN if dist >= DASH_FROM else 0.
    return max(0., (dist - stop - MotionModel.COAST_RUN - gain) / MotionModel.RUN_SPEED)


def run_and_strike(device, heading, dist, taps=1, stop=STOP_SHORT):
    """
    One touch sequence: run (or turn with a short step) towards the mole, then the normal attack.

    One tap: 12055 16:11 swung at a mole that had just dug in (MISS) and the second tap landed on the decoy
    sapling beside the stance (-2).

    Args:
        device:
        heading: Screen angle of the joystick, degrees
        dist: Metres to the mole
        taps: 0 to stop after the run, for a look before `strike_tap`
        stop: Metres short of the mole to end the run
    """
    touch = TouchBuilder(device, contact=CONTACT_JOYSTICK)
    press = run_press(dist, stop)
    touch.down(*JOYSTICK_CENTER).commit().wait(30)
    if dist > SLOW:
        for scale in (.5, 1.):
            touch.move(*angle_to_point(heading, scale * RADIUS_RUN)).commit().wait(15)
        if dist >= DASH_FROM:
            touch.down(*DASH_BUTTON, contact=0).commit().wait(40)
            touch.up(contact=0).commit()
        touch.wait(round(max(press, .05) * 1000)).up().commit().wait(120)
    else:
        # Face the mole and close a step at walking pace
        touch.move(*angle_to_point(heading, .5 * RADIUS_RUN)).commit().wait(15)
        walk = max(.12, (dist - stop - MotionModel.COAST_WALK) / MotionModel.WALK_SPEED)
        touch.wait(round(min(walk, .9) * 1000)).up().commit().wait(60)
    for _ in range(taps):
        touch.down(*FIGHT_ATTACK, contact=0).commit().wait(40)
        touch.up(contact=0).commit().wait(160)
    touch.send()
    device.stuck_record_clear()


def strike_tap(device, heading=None):
    """
    The normal attack, once.

    Args:
        device:
        heading: Joystick angle to face while it lands, None for the way the character faces
    """
    touch = TouchBuilder(device, contact=CONTACT_JOYSTICK)
    if heading is not None:
        touch.down(*JOYSTICK_CENTER).commit().wait(20)
        touch.move(*angle_to_point(heading, .5 * RADIUS_RUN)).commit().wait(60)
    touch.down(*FIGHT_ATTACK, contact=0).commit().wait(40)
    touch.up(contact=0).commit().wait(160)
    if heading is not None:
        touch.up().commit()
    touch.send()


def run_pulse(device, heading, dist):
    """Close `dist` metres to the stance: a run for longer distances, a walk for the last metres."""
    touch = TouchBuilder(device, contact=CONTACT_JOYSTICK)
    touch.down(*JOYSTICK_CENTER).commit().wait(30)
    if dist > SLOW:
        press = max(.15, (dist - MotionModel.COAST_RUN) / MotionModel.RUN_SPEED)
        for scale in (.5, 1.):
            touch.move(*angle_to_point(heading, scale * RADIUS_RUN)).commit().wait(15)
    else:
        press = max(.12, (dist - MotionModel.COAST_WALK) / MotionModel.WALK_SPEED)
        touch.move(*angle_to_point(heading, .45 * RADIUS_RUN)).commit().wait(15)
    touch.wait(round(min(press, 3.) * 1000)).up().commit()
    touch.send()
    device.stuck_record_clear()
