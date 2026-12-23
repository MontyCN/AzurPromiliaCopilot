"""Aim around the front rail on PL20095 using the blue launch area as a heading reference."""

import math

import cv2
import numpy as np

from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.explore.asset import MG_BOWLING_ROLL
from module.base.lang import game_lang


def _bank_angles(spec):
    """Reflect the two outside barrels across the rails, allowing for the rolling Kibo's radius."""
    starts = spec.objects_by_tag('start')
    rails = spec.objects_by_tag('Rebound0')
    barrels = spec.objects_by_tag('blq')
    if (spec.id != 20095 or game_lang() != 'cn' or len(starts) != 1
            or len(rails) != 11 or len(barrels) != 10):
        return ()
    start = starts[0]
    points = [(o.dx - start.dx, o.dz - start.dz) for o in rails]
    # The rail across the two central columns is the nearest one.
    x, z = min(points, key=lambda p: math.hypot(*p))
    span = math.hypot(x, z)
    if not 8.1 <= span <= 8.5:
        return ()

    def local(item):
        u, v = item.dx - start.dx, item.dz - start.dz
        return (u * z - v * x) / span, (u * x + v * z) / span

    angles = []
    for side in (1, -1):
        wall = [side * u for u, v in map(local, rails) if 8 < side * u < 9 and 9 < v < 15]
        outer = [(side * u, v) for u, v in map(local, barrels) if 2.5 < side * u < 3.2 and 15 < v < 16]
        if len(wall) != 2 or len(outer) != 1 or abs(wall[0] - wall[1]) > .3:
            return ()
        bx, bz = outer[0]
        bank = sum(wall) / 2 - .75
        slope = (2 * bank - bx) / bz
        if not 9. < bank / slope < 12. or slope * span < 5.:
            return ()
        angles.append(side * math.degrees(math.atan(slope)))
    return tuple(angles)


def _edge(points):
    """Fit the lower edge of the glowing line, ignoring stray particles above the ground."""
    if len(points) < 32:
        return None
    dx, dy, x, y = cv2.fitLine(points, cv2.DIST_L1, 0, .01, .01).ravel().tolist()
    if abs(dx) < .85:
        return None
    slope = dy / dx
    height = y + (640. - x) * slope
    errors = abs(points[:, 1] - height - (points[:, 0] - 640.) * slope)
    if np.count_nonzero(errors <= 4.) < .78 * len(points):
        return None
    return slope, height


def _launch_view(image, side):
    """Measure yaw from the near boundary and verify the far corner before releasing."""
    # The projected line points towards the horizon at y≈222. At the
    # original view its slope is -.016, after a 35° drag it reached -.411.
    view = image if side == 1 else image[:, ::-1]
    red, green, blue = cv2.split(view[365:558, 316:1160].astype(np.int16))
    glow = (blue > 182) & (green > 98) & (blue - red > 78) & (blue - green > 20)
    mask = glow.reshape(len(glow), -1, 4).sum(axis=2) >= 2
    valid = mask.sum(axis=0) >= 5
    xs = 318 + 4 * np.flatnonzero(valid)
    if len(xs) < 50:
        return None
    ys = 557 - np.argmax(mask[::-1, valid], axis=0)
    points = np.column_stack((xs, ys)).astype(np.float32)
    edge = _edge(points[(xs >= 376) & (xs < 680)])
    if edge is None:
        return None
    slope, height = edge
    if not -.46 <= slope <= .10 or not 410. <= height <= 520.:
        return None
    yaw = math.degrees(math.atan2(-640. * slope, height - 222.)) - side
    far = _edge(points[(xs >= 934) & (xs <= 1130)])
    corner = False
    if far and slope < -.17 and .09 <= far[0] <= .36:
        offset = (height - far[1]) / (far[0] - slope)
        corner = 15 <= offset <= 315 and 387. <= height + slope * offset <= 448.
    return side * yaw, corner


def _front(image):
    """Only keep the barrel and fence area of this attempt, never the HUD or an old run."""
    return cv2.cvtColor(image[310:394, 415:865], cv2.COLOR_RGB2GRAY)


def _same_front(reference, current, yaw):
    if reference is None:
        return False
    old, old_yaw = reference
    # Wind-blown grass obscures one rim as the camera resets after a miss.
    # Both sides must still agree on the same shift of the previous view.
    if max(abs(yaw), abs(old_yaw)) > 9.:
        return False
    middle = round(223 - 9 * old_yaw)
    shift = round(9 * (old_yaw - yaw))
    shifts = []
    for x in (middle - 40, middle + 40):
        patch = old[19:62, x-23:x+23]
        # Identical rim textures can tie on either column. Limit each
        # search to the position predicted by the current launch line.
        left = x + shift - 41
        score = cv2.matchTemplate(current[:, left:left + 82], patch, cv2.TM_CCOEFF_NORMED)
        _, best, _, (u, v) = cv2.minMaxLoc(score)
        u += left
        if best < .76 or abs(u + 23 - x) > 85 or abs(v - 19) > 4:
            return False
        shifts.append(u + 23 - x)
    return abs(shifts[0] - shifts[1]) <= 4


class BankAim:
    """Start from the verified pair of columns. A camera drag alone never authorizes a roll."""

    def __init__(self, spec):
        self.spec = spec
        self.angles = _bank_angles(spec)
        self.front = None

    def aim(self, ui, remaining, floor):
        from tasks.explore.minigames.bowling import _rear_view, _visible_lane, read_rolls

        if not self.angles:
            return None
        target = self.angles[1] if remaining == 2 else self.angles[0]
        if remaining == 1:
            target += 2.  # Try the other edge of the outer barrel.
        side = 1 if target > 0 else -1
        previous = sent = last_view = last_state = None
        turns = 0
        for _ in ui.loop(skip_first=False, timeout=(32., 2)):
            if ui.appear(POPUP_CONFIRM) or ui.is_in_main():
                return None
            image = ui.device.image
            if not ui.appear(MG_BOWLING_ROLL) or not ui._mg_is_challenge_hud() or not _rear_view(image):
                previous = last_state = None
                continue
            state = read_rolls(image, 10)
            if not state or state[1] != remaining or state[0] < floor:
                previous = last_state = None
                continue
            sample = image[230:560:5, 40:1160:5].tobytes()
            if sample == last_view:
                continue
            last_view = sample
            if last_state == state and state[0] == 10:
                return 10, None, None
            last_state = state
            view = _launch_view(image, side)
            if view is None:
                previous = None
                continue
            yaw, corner = view
            outer = None
            if sent is None:
                if abs(yaw) > 9.:
                    previous = None
                    continue
                lane = _visible_lane(image, 20095)
                if (not (lane and 565 <= lane[0] <= 712 and 330 <= lane[1] <= 360)
                        and not _same_front(self.front, _front(image), yaw)):
                    if state == (0, 3) and floor == 0:
                        from tasks.explore.minigames.bowling_outer import opening_pair

                        outer = opening_pair(self.spec, image, yaw)
                    if not outer:
                        previous = None
                        continue
            elif not corner:
                previous = None
                continue
            stable = (previous and previous[0] == state and abs(previous[1] - yaw) <= 1.5
                      and bool(previous[2]) == bool(outer)
                      and (not outer or all(math.dist(a, b) <= 3. for a, b in zip(previous[2], outer))))
            previous = state, yaw, outer
            if not stable:
                continue
            gain = 1.
            if sent is not None:
                gain = (yaw - sent[0]) / sent[1]
                if not .35 <= gain <= 1.6:
                    return None
                if abs(target - yaw) <= 2.:
                    logger.info(f'T19 pl=20095: confirmed bank angle {yaw:.1f}° for {target:.1f}°')
                    return state[0], None, None
            elif not outer:
                self.front = _front(image), yaw
            if turns >= 3:
                return None
            delta = (target - yaw) / gain
            if not 2. <= abs(delta) <= 48.:
                return None
            logger.info(f'T19 pl=20095: launch line at {yaw:.1f}°, turning {delta:.1f}° towards side rail')
            ui.joystick.camera_turn(delta)
            ui._mg_settle(.7)
            sent, previous = (yaw, delta), None
            turns += 1
        return None
