"""T05 entry. The 奇波变身 row is only offered while the chick is ahead of the camera."""
import math

from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from tasks.map.control.joystick import walk_pulse
from tasks.map.control.waypoint import GotoController, MotionModel
from tasks.map.resource.resource import angle_diff, bearing

# Recorded entries 1.1-3.5 m from the chick, bearing relative to the camera.
# With the row: PL10105 21:33 -8°, PL10101 21:41 11-25°, PL11027 12:37 23-26°.
# Without: PL20011 09:34 125-141° and PL10104 09:28 131-133°, the chick
# beside or behind the camera; PL20010 09:33 the same, with a 金沙南瓜 row
# instead; PL10101 16:56 -50°, in view but with the player turned away.
# Turn the camera to the chick first, then step at it so the player faces it too.
REACH = 3.6
STOP = 1.6


def _steady(ui, spec, *, camera=True):
    """Two local fixes of a standing character, on an unchanged camera unless camera=False."""
    previous = None
    for _ in ui.loop(skip_first=False, timeout=2.5):
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat() or ui._mg_is_challenge_hud():
            return None
        fix = ui.minimap.update(ui.device.image, rotation=False)
        cone = getattr(fix, 'camera', None)
        if (fix.position is None or getattr(fix, 'plane', spec.plane) != spec.plane
                or not getattr(fix, 'local', True) or (camera and cone is None)
                or fix.similarity < .68 or fix.inlier < .42):
            previous = None
            continue
        if (previous is not None and math.dist(previous.position, fix.position) <= .2
                and (not camera or abs(angle_diff(previous.camera, cone)) <= 8.)):
            return fix
        previous = fix
    return None


def _safe(ui):
    from tasks.combat.enemy import enemy_bars
    from tasks.explore.minigames.camps import _close_plate, _protected

    image = ui.device.image
    return not (ui.is_mounted() or ui.is_flying() or ui.is_auto_fighting() or ui.is_combo()
                or _protected(ui) or _close_plate(image) or enemy_bars(image))


def pulse_ms(distance):
    """Turn towards the chick and stop short of its body, still inside the three-metre range."""
    travel = distance - STOP - MotionModel.COAST_WALK
    return round(1000 * min(.55, max(.12, travel / MotionModel.WALK_SPEED)))


def face_chick(ui, spec, chick):
    """Bring the chick ahead of the camera, then step straight at it, reading the row twice after each."""
    from tasks.combat.enemy import enemy_bars
    from tasks.explore.minigames.camps import _close_plate, _protected
    from tasks.explore.minigames.chick import _tap_transform

    bird = spec.object_world_pos(chick)
    for attempt in range(2):
        fix = _steady(ui, spec)
        if fix is None:
            break
        image = ui.device.image
        if (ui.is_mounted() or ui.is_flying() or ui.is_auto_fighting() or ui.is_combo()
                or _protected(ui) or _close_plate(image) or enemy_bars(image)):
            return False
        distance = math.dist(fix.position, bird[:2])
        if not .6 <= distance <= REACH:
            return False
        aim = bearing(fix.position, bird)
        if not attempt:
            logger.info(f'T05 pl={spec.id}: chick {angle_diff(aim, fix.camera):.0f}° off the camera at '
                        f'{distance:.2f}m, turn the camera to it')
            ui.camera_set(aim, threshold=20, trials=3)
        else:
            heading = aim - fix.camera - GotoController.CONE_OFFSET
            duration = pulse_ms(distance)
            logger.info(f'T05 pl={spec.id}: step at the chick from {fix.position}, {distance:.2f}m, '
                        f'stick={heading:.0f}, duration={duration}ms')
            walk_pulse(ui.device, heading, duration)
        ui._mg_settle(.6)
        if _tap_transform(ui, spec):
            return True
    return sweep(ui, spec, bird)


def sweep(ui, spec, bird):
    """Turn the camera round in 45° steps, each followed by a short step ahead, until the row shows.

    Wave 11 10104 15:04:52-57: beside the 「?」 and lantern icons the cone gave no steady
    camera for 2.5 s, so the turn to the chick never ran; 20010 15:06:12-20: the step after
    the turn still went 56° off. Neither needs the cone: the row only wants the chick ahead.
    """
    from tasks.explore.minigames.chick import _tap_transform

    for _ in range(8):
        # A standing character in reach on a local fix; the cone is not needed.
        fix = _steady(ui, spec, camera=False)
        if fix is None or not _safe(ui) or not .6 <= math.dist(fix.position, bird[:2]) <= REACH:
            return False
        ui.joystick.camera_turn(63.)
        ui._mg_settle(.5)
        if _tap_transform(ui, spec):
            logger.info(f'T05 pl={spec.id}: transformation row after turning the camera')
            return True
        walk_pulse(ui.device, 0., 120)
        ui._mg_settle(.4)
        if _tap_transform(ui, spec):
            logger.info(f'T05 pl={spec.id}: transformation row after a step ahead')
            return True
    return False
