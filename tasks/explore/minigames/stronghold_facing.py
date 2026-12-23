"""Recheck the first upper guard from a stationary landing before walking into a blind turn."""
import math
import time

import cv2
import numpy as np

from alasio.logger import logger
from assets.base.popup.asset import GET_REWARD, POPUP_CONFIRM
from module.base.lang import game_lang
from tasks.combat.boss_catch import boss_active_layer_ratio, boss_hp_ratio
from tasks.combat.enemy import enemy_bars
from tasks.combat.field import ENEMY_TOP_BAR_Y, FAR_BAR_HEIGHT
from tasks.explore.minigames.cage_route import _floor, _samples
from tasks.explore.minigames.camp_chest import _saddle_colour
from tasks.explore.minigames.camps import _close_plate, _protected
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.stronghold_edge import _clear, _upper
from tasks.map.control.waypoint import GotoController
from tasks.map.resource.resource import angle_diff, bearing
from tasks.map.route.target import select_targets
from tasks.map.world.world import FAILED, SKIP

# These are observed standing positions and the floor height, not
# the elevated object coordinates of the flying group.
_STATIONS = {
    20093: (214.70, ((885.78, 1117.26), (883.10, 1117.25))),
    20094: (268.35, ((678.49, 1317.11), (676.80, 1319.60))),
    20320: (263.56, ((329.35, -108.27), (328.60, -106.90))),
}
CENTRE = (884.96, 1118.03)


def on_plateau(position):
    """The measured 20093 landings straddle one minimap pixel on both axes."""
    return 884.78 <= position[0] <= 885.88 and 1117.10 <= position[1] <= 1118.16


def _ground(ui, spec, position, guard, *, untracked=False):
    """Check both directions on the same dry shelf. This never approves a walk."""
    expected, stations = _STATIONS[spec.id]
    minimum = 0. if untracked and spec.id == 20320 and guard == spec.pos else 1.8
    centre = spec.id == 20093 and on_plateau(position)
    if ((not centre and min(math.dist(position, p) for p in stations) > .65)
            or not minimum <= math.dist(position, guard[:2]) <= 7.):
        return False
    walk = ui.nav_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.tags is None or mesh.vertex_y is None:
        return False
    start, end = position, guard[:2]
    y = _floor(mesh, start)
    tracked = ui.nav_height_here(start)
    # World.goto sets the declared elevation of a reached pin. These
    # three pins float 4.3–6.1m above a unique dry surface. An arbitrary
    # stale estimate cannot substitute for either the pin or the floor.
    pin = (tracked == spec.pos[2] and ui.nav_height == tracked and ui.nav_height_at is not None
           and math.dist(ui.nav_height_at, position) <= 2.25)
    if (y is None or (tracked is None and not untracked)
            or (tracked is not None and not pin and not abs(y-tracked) <= 1.25)
            or not abs(y-expected) <= .3
            or (spec.id != 20320 and not _upper(mesh, start, spec.id))):
        if centre:
            logger.info(f'T29 pl=20093: rejected plateau height at {start}, floor={y}, tracked={tracked}, pin={pin}')
        return False
    last = y
    for point in (start, *_samples(start, end, .3)):
        floor = _floor(mesh, point)
        if (floor is None or not abs(floor-last) <= .3 or not abs(floor-expected) <= .35
                or ui.nav_gate_at(spec.plane, point)):
            return False
        last = floor
    for a, b, levels in ((start, end, (y, last)), (end, start, (last, y))):
        if spec.id != 20320 and not _clear(ui, walk, a, b, spec.id):
            return False
        line = walk.line(a, b)
        if line.water or line.steep or line.is_blocked or not ui.nav_flight_clear_of_gates(spec.plane, a, b):
            return False
        route = mesh.route(a, b, heights=levels, radius=.1)
        if route.status != 'mesh' or route.points != [b] or hasattr(route.points[0], 'kind'):
            return False
    return True


class FirstView:
    """A single camera pan with two quiet observations and two new readings after the pan."""

    @classmethod
    def for_site(cls, spec):
        if (game_lang() != 'cn' or spec.id not in _STATIONS or spec != minigame_spec(spec.id)
                or spec.type != 29 or spec.plane != 101000):
            return None
        guards = spec.objects_by_tag('monster')
        if [o.expand_id for o in guards] != [5362, 5364] or any(o.spawner != 99010 for o in guards):
            return None
        lower, upper = [spec.object_world_pos(o) for o in guards]
        if upper[2]-lower[2] < 9.:
            return None
        return cls(spec, upper)

    def __init__(self, spec, guard):
        self.spec = spec
        self.guard = guard
        self.previous = None
        self.sent = None
        self.flyby = None
        self.finished = False
        self.stationary = False
        self.settle = None

    def observe(self, ui, state, deadline):
        """Only consume the opening 0/2, 0/1 pair. Any uncertain post-turn view suppresses input."""
        if self.finished:
            return None
        now = time.monotonic()
        if state is None and self.sent is None and self.flyby is None:
            self.previous = None
            return None
        self.finished = True
        before = self.sent is None
        opening = before and self.spec.id == 20093 and state == (0, 0)
        stop = None if before and self.previous is None and self.flyby is None else FAILED
        image = ui.device.image
        if (state != (0, 0) or not ui._has_nav_context() or now >= deadline
                or getattr(image, 'shape', None) != (720, 1280, 3) or _saddle_colour(image) != 'white'
                or not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.appear(GET_REWARD)
                or ui.is_mounted() or ui.is_flying() or ui.is_fly_up_visible() or ui.joystick.is_down
                or ui.nav_interrupted() or ui.is_field_locked_on() or ui.is_auto_fighting()
                or ui.is_world_dead() or not ui.is_hp_bar() or boss_hp_ratio(image) is not None
                or boss_active_layer_ratio(image) is not None):
            if opening:
                logger.info('T29 pl=20093: opening view rejected by HUD, controls or field safety checks')
            return stop
        bars = enemy_bars(image)
        high = (self.spec.id == 20094 and before and len(bars) == 1
                and bars[0].y <= ENEMY_TOP_BAR_Y and bars[0].h <= FAR_BAR_HEIGHT)
        if (before and self.flyby is None and not high
                and (ui.is_combo() or ui.is_field_combat() or bars
                     or enemy_bars(cv2.addWeighted(image, 1.5, image, 0., -85.)))):
            if opening:
                logger.info('T29 pl=20093: combat or bar interrupted the opening view')
            return None
        fix = ui.minimap.update(image, rotation=False)
        if _protected(ui) or _close_plate(image):
            return SKIP
        p = fix.position
        hp = ui.hp_ratio()
        displaced = False
        # 02:59:06–10: the landing alternated between adjacent
        # minimap pixels. Discard low-inlier fixes and displaced pairs
        # before the pan. Neither can start a walk or count as a read.
        if (before and self.spec.id == 20093 and p is not None and on_plateau(p)
                and fix.local and fix.plane == 101000 and fix.camera is not None
                and 78. <= fix.camera <= 86. and fix.similarity >= .96 and fix.inlier >= .5 and .8 <= hp <= 1.):
            self.stationary = True
            if self.settle is None:
                self.settle = now
                logger.info(f'T29 pl=20093: plateau at {p}, yaw={fix.camera}, sim={fix.similarity}, in={fix.inlier}')
            if now - self.settle >= 5.:
                logger.info('T29 pl=20093: no stable opening pair in 5s')
                return FAILED
            if fix.inlier < .55:
                self.previous = None
                self.finished = False
                return 'wait'
            if (self.previous is not None and math.dist(p, self.previous[1]) > .25
                    and on_plateau(self.previous[1]) and math.dist(p, self.previous[1]) <= 1.15):
                logger.info(f'T29 pl=20093: position changed {self.previous[1]} to {p}, restarting both checks')
                displaced = True
                self.previous = None
        if (not fix.local or fix.plane != self.spec.plane or p is None or fix.camera is None
                or not all(map(math.isfinite, (*p, fix.camera))) or not (fix.similarity >= .90 and fix.inlier >= .55)
                or not .80 <= hp <= 1.):
            if opening:
                logger.info(f'T29 pl=20093: opening fix rejected at {p}, local={fix.local}, yaw={fix.camera}, '
                            f'sim={fix.similarity}, in={fix.inlier}, hp={hp}')
            return stop
        ground = _ground(ui, self.spec, p, self.guard)
        if not ground or ui.device.image is not image or time.monotonic() >= deadline:
            if opening:
                logger.info(f'T29 pl=20093: rejected view at {p}, ground={ground}, current={ui.device.image is image}')
            return stop
        yaw = fix.camera
        error = angle_diff(bearing(p, self.guard), yaw + GotoController.CONE_OFFSET)
        sample = cv2.resize(image[120:540, 240:1060], (103, 53), interpolation=cv2.INTER_AREA)
        if high or self.flyby is not None:
            # 00:41:51. A single high bar vanished on the second HUD
            # read. Do not convert that first quiet frame into a walk.
            if self.flyby is None:
                self.flyby = now, p, hp
                self.previous = None
                logger.info('T29 pl=20094: holding position after a high flyby')
            started, origin, health = self.flyby
            if now-started >= 4. or math.dist(p, origin) > .35 or hp < health:
                return FAILED
            if (bars or ui.is_combo() or ui.is_field_combat()
                    or enemy_bars(cv2.addWeighted(image, 1.5, image, 0., -85.))):
                self.previous = None
            elif self.previous is None:
                self.previous = p, yaw, sample
            else:
                position, angle, old = self.previous
                if math.dist(p, position) > .2 or abs(angle_diff(yaw, angle)) > 6.:
                    return FAILED
                if np.count_nonzero(cv2.absdiff(sample, old).max(axis=2) > 10) >= 12:
                    # Hand a fresh pair back to the unmodified solver.
                    return 'wait'
            self.finished = False
            return 'wait'
        if before:
            west = self.spec.id == 20093 and math.dist(p, (883.10, 1117.25)) <= .28
            centre = self.spec.id == 20093 and on_plateau(p)
            if west or (centre and math.dist(p, (885.78, 1117.26)) > .25):
                # 00:40:55: the western landing sees the same shelf
                # from 69–71° off axis. Verify a separate inner ring.
                from tasks.explore.minigames.race_fris_cone import _inner_cone

                inner = _inner_cone(ui.minimap, image, fix)
                if centre:
                    # 02:36:25: the guard was 91 degrees left. The old
                    # short approach replanned east to (892.3,1120.6),
                    # inside the neighbouring group. Only pan from here.
                    self.stationary = True
                if (inner is None or not abs(angle_diff(yaw, inner)) <= 3.
                        or not 78. <= yaw <= 86.
                        or (west and not -75. <= error <= -65.)
                        or (centre and not -105. <= error <= -85.)):
                    logger.info(f'T29 pl=20093: cone rejected at {p}, yaw={yaw}, inner={inner}, error={error:.1f}')
                    return stop
            if (not west and not 75. <= abs(error) <= 165.) or deadline-now < 5.:
                if opening:
                    logger.info(f'T29 pl=20093: opening pan outside angle or time limit, error={error:.1f}')
                return None
        else:
            stamp, origin, initial, health, old = self.sent
            if time.monotonic() - stamp >= 4. or math.dist(p, origin) > .45 or hp < health:
                return FAILED
            if (abs(error) > 40. or abs(angle_diff(yaw, initial)) < 45.
                    or np.count_nonzero(cv2.absdiff(sample, old).max(axis=2) > 10) < 100):
                self.previous = None
                self.finished = False
                return 'wait'
        if self.previous is not None:
            stamp, origin, camera, health, old = self.previous
            if (not .1 <= now-stamp <= 2. or math.dist(p, origin) > .25
                    or abs(angle_diff(yaw, camera)) > (10. if before else 6.) or hp < health):
                return stop
            if np.count_nonzero(cv2.absdiff(sample, old).max(axis=2) > 10) < 12:
                self.finished = False
                return 'wait'
            if not before:
                # Discard both post-turn frames. Only the original solver
                # can reacquire combat or approve walking on later frames.
                return 'wait'
            nearby = select_targets(self.spec.plane, categories=['enemy_fixed', 'enemy_random', 'boss', 'kibo'])
            if not nearby or any(math.dist(p, o.position) < 14. for o in nearby):
                return FAILED
            checked = time.monotonic()
            if checked-now > .6 or checked >= deadline or image is not ui.device.image:
                return FAILED
            if ui.nav_height_here(p) == self.spec.pos[2]:
                ui.nav_height_set(_floor(ui.nav_walk(self.spec.plane).mesh, p), p)
            turn = max(-126., min(126., error*.95))
            logger.info(f'T29 pl={self.spec.id}: face the upper guard from {p}, turn {turn:.1f}°')
            ui.joystick.camera_turn(turn)
            self.sent = time.monotonic(), p, yaw, hp, sample
            self.previous = None
            self.finished = False
            return 'wait'
        self.previous = now, p, yaw, hp, sample
        self.finished = False
        # A displaced observation is only the first at the new position.
        # Also discard the outer objective pair, or clear_stronghold will
        # consider the previous location's 0/2, 0/1 confirmation complete.
        return 'wait' if displaced or not before else None
