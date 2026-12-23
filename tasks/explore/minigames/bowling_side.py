"""Use the side rails of PL12035. The middle of its fan is blocked by a fence."""
import math
import time

import cv2
import numpy as np
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.explore.asset import MG_BOWLING_ROLL
from module.base.lang import game_lang
from tasks.explore.minigames.bowling_opening import SWEEP
from tasks.explore.minigames.data import minigame_spec


def _side_angles(spec):
    """Estimate a path from the outer barrel to the next three after a bank."""
    if game_lang() != 'cn' or spec.id != 12035 or spec != minigame_spec(12035):
        return ()
    start, = spec.objects_by_tag('start')
    rails = spec.objects_by_spawner(6040750)
    barrels = spec.objects_by_spawner(6021640)
    if len(rails) != 11 or len(barrels) != 10 or spec.target_3star_score != 6:
        return ()
    # 10:15: all three rolls at x=642 scored zero. The nearest
    # Rebound0 at 8.29 m occludes both barrels on that centre line.
    cross = min(rails, key=lambda a: math.hypot(a.dx - start.dx, a.dz - start.dz))
    x, z = cross.dx - start.dx, cross.dz - start.dz
    span = math.hypot(x, z)
    if not 8.2 <= span <= 8.4:
        return ()

    def local(o):
        dx, dz = o.dx - start.dx, o.dz - start.dz
        return (dx * z - dz * x) / span, (dx * x + dz * z) / span

    angles = []
    for sign in (-1, 1):
        edges = [sign * u for u, v in map(local, rails) if 8. < sign * u < 9. and 9. < v < 15.]
        group = sorted((v, sign * u) for u, v in map(local, barrels) if sign * u > 2.5)
        if len(edges) != 2 or abs(edges[0] - edges[1]) > .3 or len(group) != 4:
            return ()
        # As in PL20095, subtract the approximate rolling radius. Reflect
        # the barrels beyond the first one about this contact line.
        bank = sum(edges) / 2. - .75
        bearings = [math.degrees(math.atan2(u if not i else 2 * bank - u, v))
                    for i, (v, u) in enumerate(group)]
        angle = sum(bearings) / len(bearings)
        slope = math.tan(math.radians(angle))
        if (not 37. <= angle <= 42. or not group[0][0] < bank / slope < group[1][0]
                or max(abs(v - angle) for v in bearings) > 3. or span * slope < 5.):
            return ()
        angles.append(sign * angle)
    return tuple(angles)


class FanAim:
    """Only turn from a measured view and release after another stable pair on the required side."""

    def __init__(self, spec):
        self.spec = spec
        self.angles = _side_angles(spec)
        self.first = self.second = None

    def _target(self, remaining, floor, yaw):
        if remaining == 3:
            if self.first is None:
                self.first = int(yaw >= 0)
            return self.angles[self.first]
        if self.first is None:
            return None
        if remaining == 2:
            self.second = floor
            return self.angles[1 - self.first]
        if remaining != 1 or self.second is None:
            return None
        # Revisit the side with fewer confirmed hits, one degree closer
        # to its outer barrel. No increase is inferred from this choice.
        side = self.first if self.second <= floor - self.second else 1 - self.first
        return self.angles[side] + (1. if side else -1.)

    def aim(self, ui, remaining, floor):
        from tasks.explore.minigames.bowling import _rear_view, read_rolls
        from tasks.explore.minigames.bowling_fan import fan_yaw, opening_view

        if not self.angles:
            return None
        previous = sent = sample = None
        turns = 0
        # A first turn can start facing entirely away from the board.
        # Never resume this search after seeing the fan or aiming a shot.
        seeking = self.first is None and remaining == 3 and floor == 0
        stage, seen = 0, False
        for _ in ui.loop(skip_first=False, timeout=(32., 2)):
            if ui.appear(POPUP_CONFIRM) or ui.is_in_main():
                return None
            image = ui.device.image
            if not (ui.appear(MG_BOWLING_ROLL) and ui._mg_is_challenge_hud() and _rear_view(image)):
                previous = sample = None
                seen = False
                continue
            view = image[230:560:4, 100:1170:4]
            if sample is not None and np.count_nonzero(cv2.absdiff(view, sample).max(axis=2) > 15) < 10:
                continue
            sample = view.copy()
            started = time.monotonic()
            state = read_rolls(image, 10)
            if not state or state[1] != remaining or not floor <= state[0] <= 10:
                previous = None
                seen = False
                continue
            yaw = fan_yaw(self.spec, image)
            if seeking and yaw is None and state == (0, 3):
                # Only a new pair of the next measured launch-line
                # shape can request another pan. No heading is inferred.
                visible = opening_view(self.spec, image)
                previous = None
                if visible != stage or time.monotonic() - started > 1.5:
                    seen = False
                    continue
                if not seen:
                    seen = True
                    continue
                logger.info(f'T19 pl=12035: reacquire the fan from opening view {stage + 1}')
                ui.joystick.camera_turn(SWEEP)
                ui._mg_settle(.7)
                stage += 1
                seen = False
                seeking = stage < 3
                continue
            seeking = False
            if yaw is None or not math.isfinite(yaw) or abs(yaw) > 65. or time.monotonic() - started > 1.5:
                previous = None
                continue
            pair, previous = previous, (state, yaw)
            if not pair or pair[0] != state or abs(pair[1] - yaw) > 1.5:
                continue
            if state[0] == 10:
                return 10, None, None
            target = self._target(remaining, state[0], yaw)
            if target is None:
                return None
            gain = 1.
            if sent is not None:
                gain = (yaw - sent[0]) / sent[1]
                if not .35 <= gain <= 1.6:
                    return None
            if max(abs(yaw - target), abs(pair[1] - target)) <= 2.:
                logger.info(f'T19 pl=12035: side rail at {yaw:.1f}°, target {target:.1f}°')
                return state[0], None, None
            if turns >= 4:
                return None
            delta = max(-44., min(44., (target - yaw) / gain))
            if abs(delta) < 1.4:
                return None
            logger.info(f'T19 pl=12035: measured {yaw:.1f}°, turning {delta:.1f}° towards side rail')
            ui.joystick.camera_turn(delta)
            ui._mg_settle(.7)
            turns += 1
            sent, previous = (yaw, delta), None
        return None
