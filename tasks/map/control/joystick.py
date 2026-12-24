"""
The virtual joystick of the world HUD, held by its own MaaTouch contact.

A MaaTouch contact stays down between two sends, so the finger is put down once and then only moved:
`steer()` as often as the loop likes, `release()` lifts it. Angles are world bearings in degrees, 0 is
north, clockwise. The joystick pushes relative to the camera: screen angle = bearing - camera, where
`camera` is the bearing the camera looks at (the view cone of the minimap, or learnt from the travel).

    with Joystick(self.device) as joystick:
        joystick.camera = result.camera
        joystick.steer(bearing, run=True)
        ...
    # lifted here, also when an exception is raised
"""
import math
import time

import numpy as np

from alasio.base.timer import Timer
from alasio.logger import logger

from module.device.control import TouchBuilder
from tasks.map.control.camera_drag import TURN_SECONDS, CameraDrag

# Idle knob of the joystick, bottom left of the world HUD
JOYSTICK_CENTER = (200, 533)
# Push radius, screen pixels. The character walks below the run radius and runs from it on
RADIUS_WALK = 40
# On a mount, in the air as well, a stick pushed out to 60 px or more within 50 degrees of the top for 3 s goes on by
# itself after it is let go, at full speed (measured 12-24: 12 of 12; after 2.2 s, at 70 degrees, on foot or at 40 px
# never). A lift, a slide back or a touch in the middle does not end it, a new push of RADIUS_RUN does. A mount goes as
# fast at 40 px (8.7 and 8.9 m/s), so it is never pushed further
RADIUS_RUN = 85
# Contacts: 0 is used by clicks, the joystick, camera/taps and held flight-vertical action have their own
CONTACT_JOYSTICK = 1
CONTACT_CAMERA = 2
CONTACT_ACTION = 3
# Buttons of the world HUD, matched with the client's icons (12-04): the jump is tex_icon_skill_jump, a running figure
# with an arrow up (in the air the button shows tex_parkour_btn_doublejump: a second tap is the double jump); the dash
# is tex_icon_skill_dash (冲刺): a burst the way the joystick points, an afterimage, no height. Until 12-04 the jump
# tapped the dash (link probe 12-03 23:40: 6 of 6 crossings dashed, none went up)
JUMP_BUTTON = (1075, 402)
DASH_BUTTON = (1030, 662)
# Flying mount vertical controls (measured on 1280x720 live flight HUD, 2026-12-05):
# FLY_UP replaces JUMP_BUTTON in flight; FLY_DOWN appears to its right exclusively in active flight
FLY_UP_BUTTON = (1070, 410)
FLY_DOWN_BUTTON = (1148, 483)
# Camera drag: an empty part of the scene right of the character. A drag to the right turns the view clockwise, how far
# is measured: tasks/map/control/camera_drag.py
# Above the list of prompts: from y=300 a drag pressed the first of three and picked it up, the camera stood still
# (20002, 12-22 18:41:43). Seven rows were seen (10101, 12-18), the first one 217 high, eight would begin at 174
CAMERA_DRAG_START = (900, 165)
# Pixels of one drag: the right edge is 380 px away. A longer turn takes several. Below the least the game takes a tap
CAMERA_DRAG_MAX = 360
CAMERA_DRAG_MIN = 5


def angle_to_point(angle, radius, center=JOYSTICK_CENTER):
    """
    Args:
        angle (float): Screen angle in degrees, 0 is up, clockwise
        radius (float): Pixels

    Returns:
        tuple[int, int]: Point on screen
    """
    rad = math.radians(angle)
    return int(round(center[0] + radius * math.sin(rad))), int(round(center[1] - radius * math.cos(rad)))


def walk_pulse(device, heading, duration_ms, *, hop=False):
    """Take a short step at a screen angle. Queue release before waiting for a slow video frame."""
    touch = TouchBuilder(device, contact=CONTACT_JOYSTICK)
    if hop:
        # Start vertically at a raised entrance. A running jump would overshoot several tiles.
        touch.down(*JUMP_BUTTON, contact=CONTACT_CAMERA).commit().wait(45)
        touch.up(contact=CONTACT_CAMERA).commit().wait(150)
    touch.down(*JOYSTICK_CENTER).commit().wait(30)
    for scale in (0.35, 0.7, 1.0):
        touch.move(*angle_to_point(heading, scale * RADIUS_WALK)).commit().wait(15)
    touch.wait(duration_ms).up().commit().send()
    device.stuck_record_clear()


class Joystick:
    def __init__(self, device, mounted=None):
        """
        Args:
            device (module.device.device.Device):
            mounted (callable): () -> bool, if she rides or flies on a mount now
        """
        self.device = device
        self.mounted = mounted or (lambda: False)
        # Pixels per degree of a camera turn, learnt per config and way of control
        way = 'cloud' if getattr(device, 'is_cloud_web', False) else 'touch'
        self.camera_drag = CameraDrag.shared(getattr(device, 'config', None), way)
        # Bearing the camera looks at, `screen angle = bearing - camera`
        self.camera = 0.
        self.point = None
        self.action_point = None
        self.run = False
        self.down_time = 0.

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.fly_vertical_release()
        self.release()

    @property
    def is_down(self):
        return self.point is not None

    def _builder(self, contact):
        return TouchBuilder(self.device, contact=contact)

    def screen_angle(self, bearing):
        return (bearing - self.camera) % 360

    def steer(self, bearing, run=False, radius=None):
        """
        Push the joystick towards a world bearing, put the finger down if it is not.

        Args:
            bearing (float): World bearing, degrees
            run (bool): Push to the run radius, on a mount that is the walk radius
            radius (float): Override the push radius, pixels
        """
        if radius is None:
            radius = RADIUS_RUN if run and not self.mounted() else RADIUS_WALK
        point = angle_to_point(self.screen_angle(bearing), radius)
        # The view follows a walk
        self.camera_drag.moved()
        builder = self._builder(CONTACT_JOYSTICK)
        if self.point is None:
            x, y = JOYSTICK_CENTER
            builder.down(x, y).commit().wait(30)
            # Move out in steps, a jump to the edge is not always taken as a drag
            for step in (0.35, 0.7, 1.0):
                builder.move(int(x + (point[0] - x) * step), int(y + (point[1] - y) * step)).commit().wait(15)
            self.down_time = time.time()
        elif point != self.point:
            # Slide along the rim, a straight line through the centre would stop the character
            prev = np.subtract(self.point, JOYSTICK_CENTER)
            new = np.subtract(point, JOYSTICK_CENTER)
            a0 = math.degrees(math.atan2(prev[0], -prev[1]))
            a1 = math.degrees(math.atan2(new[0], -new[1]))
            r0, r1 = float(np.hypot(*prev)), float(np.hypot(*new))
            diff = (a1 - a0 + 180) % 360 - 180
            steps = max(int(abs(diff) // 30), 1)
            for i in range(1, steps + 1):
                t = i / steps
                builder.move(*angle_to_point(a0 + diff * t, r0 + (r1 - r0) * t)).commit().wait(10)
        else:
            return
        builder.send()
        self.point = point
        self.run = run
        self.device.stuck_record_clear()

    def release(self, after=0.):
        """
        Lift the finger, the character stops

        Args:
            after (float): Seconds it stays down before, part of the touch: finer than a frame
        """
        if self.point is None:
            return
        self.camera_drag.moved()
        builder = self._builder(CONTACT_JOYSTICK)
        if after > 0:
            builder.wait(int(after * 1000))
        builder.up().commit()
        builder.send()
        self.point = None
        self.device.stuck_record_clear()

    def rest(self):
        """
        Lift the finger and end a ride that goes on by itself (RADIUS_RUN) with a short push to the side, where none
        begins: she stood 6 to 9 m further each time (12-24, 11 of 11)
        """
        self.release()
        builder = self._builder(CONTACT_JOYSTICK)
        builder.down(*JOYSTICK_CENTER).commit().wait(30)
        for scale in (.5, 1.):
            builder.move(*angle_to_point(90, RADIUS_RUN * scale)).commit().wait(20)
        builder.wait(150).up().commit()
        builder.send()
        self.device.stuck_record_clear()

    def push(self, bearing, seconds, run=False):
        """
        Push towards a bearing and lift after `seconds`, timed by the touch itself: no frame is waited for in between,
        on a slow host the next one can be seconds away

        Args:
            bearing (float): World bearing, degrees
            seconds (float):
            run (bool):
        """
        logger.info(f'Joystick push {bearing:.0f} for {seconds:.1f}s, run={run}')
        self.steer(bearing, run=run)
        builder = self._builder(CONTACT_JOYSTICK)
        builder.wait(int(seconds * 1000)).up().commit()
        builder.send()
        self.point = None
        self.device.stuck_record_clear()

    def hold(self, bearing, seconds, run=False):
        """
        Walk towards a bearing for some seconds, then stop

        Args:
            bearing (float): World bearing, degrees
            seconds (float):
            run (bool):
        """
        logger.info(f'Joystick hold {bearing:.0f} for {seconds:.1f}s, run={run}')
        self.steer(bearing, run=run)
        # Frames go on while the finger is down, the device sees the game move
        timer = Timer(max(seconds, 0)).start()
        while not timer.reached():
            self.device.screenshot()
        self.release()

    def tap(self, point, contact=CONTACT_CAMERA, wait_ms=40, delay_ms=0):
        """
        Tap with another finger while the joystick is held, e.g. jump or sprint

        Args:
            delay_ms (int): Milliseconds before the finger goes down, part of the touch: finer than a frame
        """
        builder = self._builder(contact)
        if delay_ms > 0:
            builder.wait(int(delay_ms))
        builder.down(*point).commit().wait(wait_ms)
        builder.up().commit()
        builder.send()
        self.device.stuck_record_clear()

    def jump(self):
        logger.info('Jump')
        self.tap(JUMP_BUTTON)

    def double_jump(self, gap=0.24):
        """Two rapid jumps (e.g. hybrid ground/air mount lift-off or higher obstacle hop)."""
        logger.info('Double jump')
        gap_ms = max(int(round(gap * 1000)), 10)
        builder = self._builder(CONTACT_CAMERA)
        builder.down(*JUMP_BUTTON).commit().wait(60).up().commit()
        builder.wait(gap_ms)
        builder.down(*JUMP_BUTTON).commit().wait(60).up().commit()
        builder.send()
        self.device.stuck_record_clear()

    def triple_jump(self, gap=0.28):
        """
        Three rapid jumps from foot: invokes the game's universal auto-flying-mount mechanic
        without touching or assuming any mount roulette slot order.
        """
        logger.info('Triple jump (auto air mount)')
        gap_ms = max(int(round(gap * 1000)), 10)
        builder = self._builder(CONTACT_CAMERA)
        for idx in range(3):
            builder.down(*JUMP_BUTTON).commit().wait(40).up().commit()
            if idx < 2:
                builder.wait(gap_ms)
        builder.send()
        self.device.stuck_record_clear()

    def dash(self):
        logger.info('Dash')
        self.tap(DASH_BUTTON)

    def action_down(self, point):
        """Hold a secondary HUD button on `CONTACT_ACTION` concurrently with joystick steering."""
        if self.action_point == point:
            return
        if self.action_point is not None:
            self.action_up()
        builder = self._builder(CONTACT_ACTION)
        builder.down(*point).commit()
        builder.send()
        self.action_point = point
        self._action_keepalive_tick = 0
        self._action_keepalive_time = time.time()
        self.device.stuck_record_clear()

    def action_keepalive(self, interval=1.5):
        """
        Refresh held `CONTACT_ACTION` (`FLY_UP` / `FLY_DOWN`) with a 1-px `pointermove` every
        `interval` seconds so CloudWeb / Welink WebRTC / Android touch watchdogs never auto-release
        sustained 15-50s vertical sky-arch climbs.
        """
        if self.action_point is None:
            return
        now = time.time()
        if now - getattr(self, '_action_keepalive_time', 0.0) < interval:
            return
        tick = getattr(self, '_action_keepalive_tick', 0) + 1
        self._action_keepalive_tick = tick
        self._action_keepalive_time = now
        px, py = self.action_point
        builder = self._builder(CONTACT_ACTION)
        builder.move(int(px) + (1 if (tick & 1) else 0), int(py)).commit()
        builder.send()
        self.device.stuck_record_clear()

    def action_up(self):
        """Release the held secondary HUD button on `CONTACT_ACTION`."""
        if self.action_point is None:
            return
        builder = self._builder(CONTACT_ACTION)
        builder.up().commit()
        builder.send()
        self.action_point = None
        self.device.stuck_record_clear()

    def fly_up_hold(self, hold=True):
        """Hold or release the flying HUD ascend button (`FLY_UP`)."""
        if hold:
            self.action_down(FLY_UP_BUTTON)
        elif self.action_point == FLY_UP_BUTTON:
            self.action_up()

    def fly_down_hold(self, hold=True):
        """Hold or release the flying HUD descend button (`FLY_DOWN`)."""
        if hold:
            self.action_down(FLY_DOWN_BUTTON)
        elif self.action_point == FLY_DOWN_BUTTON:
            self.action_up()

    def fly_down(self, seconds):
        """Sink for some seconds, timed by the touch itself: no frame is waited for in between."""
        self.fly_down_hold(True)
        builder = self._builder(CONTACT_ACTION)
        builder.wait(int(seconds * 1000)).up().commit()
        builder.send()
        self.action_point = None
        self.device.stuck_record_clear()

    def fly_vertical_release(self):
        """Release any held vertical flight button (`FLY_UP` or `FLY_DOWN`)."""
        self.action_up()

    def camera_turn(self, degree):
        """
        Turn the view by dragging the scene, by the degrees asked: within about 5 degrees, the drag's effect is measured
        (CameraDrag). The view starts .2 s after the drag and turns for about a second, a cone read before that is of
        a view on the way.

        Args:
            degree (float): Positive is clockwise (to the right)

        Returns:
            bool: False if the turn is too small for a drag, nothing was sent
        """
        distance = degree / self.camera_drag.per_px
        if abs(distance) < CAMERA_DRAG_MIN:
            return False
        logger.info(f'Camera turn {degree:.0f}')
        x, y = CAMERA_DRAG_START
        builder = self._builder(CONTACT_CAMERA)
        drags = math.ceil(abs(distance) / CAMERA_DRAG_MAX)
        for drag in range(drags):
            if drag:
                builder.wait(40)
            part = distance / drags
            builder.down(x, y).commit().wait(30)
            steps = max(int(abs(part) // 20), 2)
            for i in range(1, steps + 1):
                builder.move(int(round(x + part * i / steps)), y).commit().wait(15)
            # Hold before lifting, the camera does not fling
            builder.wait(80)
            builder.up().commit()
        builder.send()
        self.camera_drag.dragged(distance)
        if self.point is not None:
            # She walks on, that turns the view as well
            self.camera_drag.moved()
        self.camera = (self.camera + degree) % 360
        self.device.stuck_record_clear()
        return True

    @property
    def turning(self):
        """
        Returns:
            bool: If the view is still on its way after a camera turn: what is on screen moves on, another turn for its
                place would come on top
        """
        return time.time() - self.camera_drag.ended < TURN_SECONDS

    def camera_rest(self):
        """
        Frames until the view stands after a camera turn
        """
        while self.turning:
            self.device.screenshot()
