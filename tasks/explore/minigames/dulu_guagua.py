"""Approach Guagua on the outside of the PL12040 fence before starting the timer."""
import math
from collections import deque
from statistics import median

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from module.base.lang import game_lang
from tasks.combat.enemy import enemy_bars
from tasks.explore.minigames import dulu
from tasks.explore.minigames.cage_route import _floor, _samples
from tasks.explore.minigames.camp_chest import _saddle_colour
from tasks.explore.minigames.camps import _close_plate, _protected
from tasks.explore.minigames.data import minigame_spec
from tasks.map.control.joystick import walk_pulse
from tasks.map.control.waypoint import GotoController, MotionModel
from tasks.map.resource.resource import angle_diff, bearing

NPC = (-7.744, 502.186, 102.137)
FIRST = (-11.5, 506.162, 101.553)
TURNS = ((-4.65, 483.7), (-4.55, 500.1), (-5.83, 501.45))
NORTH_STOP = (-10.2, 485.84)
SOUTH = (-10.2, 484.4)
FENCE = (-7.869, 486.404)


def _lane(ui, walk, a, b, props, height):
    """Recheck the remaining chord and the measured step, including both endpoints."""
    if not ui.nav_flight_clear_of_gates(walk.plane, a, b) or dulu._flank_clearance(a, b, props) < 1.65:
        return False
    line = walk.line(a, b)
    if line.water or line.is_blocked or line.steep:
        return False
    last = height
    for p in (a, *_samples(a, b, .25)):
        y = _floor(walk.mesh, p)
        if y is None or abs(y - height) > 1. or abs(y - last) > .5 or ui.nav_gate_at(walk.plane, p):
            return False
        last = y
    route = walk.plan(a, b, radius=.3, heights=(_floor(walk.mesh, a), last))
    return route.status == 'straight' and route.points == [b]


def _standing(fix):
    # 08:28 reached the stand facing 158 degrees away. 11:12 had a talk row, but
    # had coasted past the turn to (-5.96,502.47), only 6.66 m from the first Dulu.
    p = fix.position
    return (math.dist(p, TURNS[-1]) <= .4 and math.dist(p, NPC[:2]) <= 2.45
            and math.dist(p, FIRST[:2]) >= 6.75 and fix.rotation is not None
            and abs(angle_diff(fix.rotation, bearing(p, NPC))) <= 65.)


def _south_route(view, here):
    """14:44:39: the first chord missed the fence by just 1.36 m. Back up before turning east."""
    ui, spec, walk = view.ui, view.spec, view.walk
    # 19:43:06: the player stopped 68 cm farther east, on the same
    # side of the fence. Both the turn and the coast must increase
    # clearance from the post, even with a small steering error.
    if math.dist(here, NORTH_STOP) > .4:
        if math.dist(here, (-9.52, 485.88)) > .18 or not math.dist(here, FENCE) >= 1.7:
            return False
        angle = math.radians(bearing(here, SOUTH))
        for offset in (-.12, 0., .12):
            dx, dz = math.sin(angle+offset), math.cos(angle+offset)
            end = here[0] + 2.2 * dx, here[1] + 2.2 * dz
            if ((here[0]-FENCE[0])*dx + (here[1]-FENCE[1])*dz <= 0.
                    or not _lane(ui, walk, here, end, view.props, spec.pos[2])):
                return False
    if (not all(map(math.isfinite, here))
            or FENCE not in view.props or not ui.nav_flight_clear_of_gates(spec.plane, here, TURNS[0])
            or not 1. <= dulu._flank_clearance(here, TURNS[0], [FENCE]) < 1.65
            or not _lane(ui, walk, here, SOUTH, view.props, spec.pos[2])):
        return False
    # Preflight the full southward leg and the original three legs before the first input.
    legs = [(SOUTH, .3), (TURNS[0], 1.), (TURNS[1], 1.), (TURNS[2], .4)]
    return bool(dulu._flank_batch(ui, spec, here, legs, view.props))


class _Approach:
    def __init__(self, ui, spec, walk):
        self.ui, self.spec, self.walk = ui, spec, walk
        self.props = [spec.object_world_pos(o)[:2]
                      for o in spec.objects_by_spawner(6040750, 6021850, 6040808, 6021860)]
        self.deadline = Timer(105.).start()
        self.hp = 0.
        self.previous = None
        self.overrun = deque(maxlen=5)

    def _frame(self, talk):
        ui = self.ui
        image = ui.device.image
        if (self.deadline.reached() or getattr(image, 'shape', None) != (720, 1280, 3)
                or not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui._mg_is_challenge_hud()
                or ui.is_mounted() or ui.is_flying() or ui.is_field_combat() or ui.is_auto_fighting()
                or dulu.herd_locked(ui) or ui.is_combo() or ui.joystick.is_down or enemy_bars(image)
                or _saddle_colour(image) != 'white' or not ui.is_hp_bar()):
            return None
        hp = ui.hp_ratio()
        if not .45 < hp <= 1. or hp < self.hp:
            return None
        self.hp = hp
        fix = ui.minimap.update(image, rotation=talk)
        p = fix.position
        if (fix.plane != self.spec.plane or not fix.local or p is None or fix.camera is None
                or not all(map(math.isfinite, (*p, fix.camera))) or not (fix.similarity >= .68 and fix.inlier >= .42)
                or ui.nav_gate_at(self.spec.plane, p) or _protected(ui) or _close_plate(image)
                or any(math.dist(q, p) < 1.65 for q in self.props)):
            return None
        y = _floor(self.walk.mesh, p)
        tracked = ui.nav_height_here(p)
        if y is None or abs(y - self.spec.pos[2]) > 1. or (tracked is not None and not abs(y - tracked) <= 1.25):
            return None
        return fix

    def _fresh(self):
        view = self.ui.device.image[120:540:8, 240:1060:8]
        if self.previous is not None and np.count_nonzero(cv2.absdiff(view, self.previous).max(axis=2) > 20) < 8:
            return False
        self.previous = view.copy()
        return True

    def pair(self, start, end=None, limit=None):
        last = None
        for _ in self.ui.loop(skip_first=False, timeout=Timer(5., count=3)):
            fix = self._frame(False)
            if not fix:
                logger.info(f'T26 pl=12040: no usable frame after the step from {start}')
                return None
            p = fix.position
            if end is None:
                if math.dist(p, start) > .65 or math.dist(p, self.spec.pos[:2]) > 2.5:
                    return None
            else:
                gap = math.dist(start, end)
                side = abs((end[0] - start[0]) * (p[1] - start[1]) - (end[1] - start[1]) * (p[0] - start[0]))
                if math.dist(p, start) > limit or side > .6 * gap or math.dist(p, end) > gap + .15:
                    logger.info(f'T26 pl=12040: step outside checked lane {start} -> {p}, limit={limit:.3f}m')
                    return None
                if math.dist(p, end) > gap - .08:
                    last = None
                    continue
                if not _lane(self.ui, self.walk, start, p, self.props, self.spec.pos[2]):
                    logger.info(f'T26 pl=12040: lane {start} -> {p} refused after the step')
                    return None
            if not self._fresh():
                continue
            if last and math.dist(p, last.position) <= .16 and abs(angle_diff(last.camera, fix.camera)) <= 7.:
                return fix
            last = fix
        logger.info(f'T26 pl=12040: no settled pair after the step from {start}')
        return None

    def leg(self, fix, end):
        # A continuous sprint overshot each turn by 4-5 m. Release the stick
        # in the touch sequence, before looking at another streamed frame.
        for _ in range(20):
            p = fix.position
            gap = math.dist(p, end)
            if gap <= .3:
                return fix
            travel = min(1.45, gap - .1)
            # Live 12-20 01:56:04 12040: the last step to the second turn (0.97 m) carried 1.33 m, 1 cm over the
            # 0.35 m allowance, and the approach was dropped. A final step may end 0.5 m past the turn, lane-checked.
            limit = min(gap + (.5 if gap <= 1. else .35), travel * 1.35 + .25)
            beyond = tuple(a + (b - a) * limit / gap for a, b in zip(p, end))
            if (not _lane(self.ui, self.walk, p, end, self.props, self.spec.pos[2])
                    or not _lane(self.ui, self.walk, p, beyond, self.props, self.spec.pos[2])
                    or self.deadline.reached()):
                logger.info(f'T26 pl=12040: leg {p} -> {end} refused (lane to {beyond} or deadline)')
                return None
            heading = angle_diff(bearing(p, end), fix.camera + GotoController.CONE_OFFSET)
            # 18:54:37–50: three nominal 1.45m steps advanced 1.95–2.06m.
            # From (-4.49,499.31) the final .69m input carried 1.14m.
            # Shorten the hold only after repeated measured overruns.
            # Preserve the original preflight and displacement ceiling.
            hold = travel
            if gap <= 2. and len(self.overrun) >= 3:
                extra = median(self.overrun)
                if extra >= .25:
                    hold = min(travel, max(.18, gap - min(MotionModel.COAST_WALK, extra)))
            elif gap <= 1.:
                # Live 12-20 00:53:29 12040: the first leg's last step (0.54 m asked, no overruns measured yet)
                # coasted past its 0.98 m limit. Allow for the walking coast on short final steps from the start.
                hold = min(travel, max(.18, gap - MotionModel.COAST_WALK))
            duration = round(1000 * hold / MotionModel.WALK_SPEED)
            walk_pulse(self.ui.device, heading, duration)
            fix = self.pair(p, end, limit)
            if not fix:
                return None
            if end == TURNS[1] and travel == 1.45 and hold == travel:
                gain = gap - math.dist(fix.position, end)
                self.overrun.append(gain - duration * MotionModel.WALK_SPEED / 1000)
        logger.info(f'T26 pl=12040: 20 steps without reaching {end}, last at {fix.position}')
        return None

    def talk(self, arrived):
        from tasks.explore.minigames.runner import OCR_MG_INTERACT

        previous = None
        for _ in self.ui.loop(skip_first=False, timeout=Timer(6., count=3)):
            fix = self._frame(True)
            # 12-20 13:21:45 12040 (run 34): all three stops made, the talk refused on its first frame: the stop
            # can coast a little after the step. 0.45 m of drift, and the reason in the log.
            if fix and math.dist(fix.position, arrived.position) <= .6 and not _standing(fix):
                # 12-20 13:54:00 (run 35): 0.36 m on from the stop and still moving: wait for it to stand
                previous = None
                continue
            if not fix or math.dist(fix.position, arrived.position) > .6:
                logger.info(f'T26 pl=12040: no talk from {fix and fix.position} (stopped at {arrived.position})')
                return False
            if not self._fresh():
                continue
            rows = OCR_MG_INTERACT.detect_and_ocr(self.ui.device.image)
            if not rows:
                previous = None
                continue
            if (len(rows) != 1 or rows[0].ocr_text != '对话' or not rows[0].score >= .9
                    or not math.dist(rows[0].center, (809, 364)) <= 9.):
                return False
            if (previous and math.dist(previous[0].position, fix.position) <= .16
                    and abs(angle_diff(previous[0].camera, fix.camera)) <= 7.
                    and abs(angle_diff(previous[0].rotation, fix.rotation)) <= 10.
                    and math.dist(previous[1], rows[0].center) <= 5.):
                if not dulu.pen_flank(self.ui, self.spec, animal=FIRST) or self.deadline.reached():
                    return False
                logger.info(f'T26 pl=12040: confirmed Guagua dialogue on the east side at {fix.position}')
                self.ui.device.click(rows[0].button)
                return True
            previous = fix, rows[0].center
        return False


def approach_guagua(ui, spec, approach):
    """True after one measured talk click. None retains the ordinary approach for unrelated cases."""
    if spec.id != 12040 or game_lang() != 'cn' or not hasattr(ui, 'device'):
        return None
    if (spec != minigame_spec(12040) or not ui._has_nav_context()
            or ui.minimap.plane != spec.plane or ui.minimap.position is None
            or approach != dulu.pen_flank(ui, spec)
            or (approach is not None and tuple(p[:2] for p, _ in approach) != TURNS)
            or [spec.object_world_pos(o) for o in spec.objects_by_tag('npc')] != [NPC]
            or FIRST not in [spec.object_world_pos(o) for o in spec.objects_by_tag('qibo') if o.spawner == 112]):
        return False
    walk = ui.nav_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.vertex_y is None or mesh.tags is None:
        return False
    here = ui.minimap.position
    # The eastern start (-9.52, 485.88) is a stop of its own (_south_route)
    if approach is None and math.dist(here, NORTH_STOP) > .4 and math.dist(here, (-9.52, 485.88)) > .18:
        # Live 12-19 22:50:04 12040: the route flew in and landed 1.91 m off the north stop (0.4 m). Settle on it
        # (dulu_settle), only from the stop's side of the fence line and with the gates clear.
        from tasks.explore.minigames.dulu_settle import settle_at_stop

        if settle_at_stop(ui, spec, NORTH_STOP, tolerance=.35, safe=lambda p: (
                p[1] <= FENCE[1] - .3 and ui.nav_flight_clear_of_gates(spec.plane, p, NORTH_STOP))) is None:
            return False
    view = _Approach(ui, spec, walk)
    if approach is None and not _south_route(view, ui.minimap.position):
        # Live 12-20 07:20:56 12040: landed on the eastern start (-9.59, 485.88), its route refused at once; the
        # north stop's route had worked (runs 29, 30). Settle on the north stop and look again.
        from tasks.explore.minigames.dulu_settle import settle_at_stop

        here = ui.minimap.position
        clear = lambda p: p[1] <= FENCE[1] - .3 and ui.nav_flight_clear_of_gates(spec.plane, p, NORTH_STOP)  # noqa
        if (math.dist(here, (-9.52, 485.88)) > .3
                or settle_at_stop(ui, spec, NORTH_STOP, tolerance=.35, safe=clear) is None
                or not _south_route(view, ui.minimap.position)):
            return False
    with ui.joystick:
        fix = view.pair(ui.minimap.position)
        if not fix or approach != dulu.pen_flank(ui, spec):
            return False
        if approach is None:
            if not _south_route(view, fix.position):
                return False
            fix = view.leg(fix, SOUTH)
            if not fix or math.dist(fix.position, SOUTH) > .3:
                return False
            resumed = dulu.pen_flank(ui, spec)
            if not resumed or tuple(p[:2] for p, _ in resumed) != TURNS:
                return False
            logger.info(f'T26 pl=12040: clear of the southern fence at {fix.position}')
            ui.nav_height_set(_floor(mesh, fix.position), fix.position)
        for end in TURNS:
            fix = view.leg(fix, end)
            if not fix:
                logger.info(f'T26 pl=12040: no verified stop at {end}')
                return False
            logger.info(f'T26 pl=12040: stopped at {fix.position} on approach to Guagua')
            ui.nav_height_set(_floor(mesh, fix.position), fix.position)
        return view.talk(fix)
