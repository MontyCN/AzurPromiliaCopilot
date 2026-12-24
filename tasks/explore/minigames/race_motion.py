"""
How a flying mount moves, and which inputs bring it through the next seeds soonest.

Measured in the game on 12-24 (20 tests, 347 looks, within .4-1 m of the track): there is one speed, whatever the push
and whatever the direction, also straight up. The direction eases towards the one of the inputs, a push back against
the travel or off the view is as good as any other. So a turn is no circle at a turning rate, it is .3 s of delay and
.27 s for half of the angle.
"""
from __future__ import annotations

import math

import numpy as np

# Seconds from an input until it shows in the picture
DELAY = .29
# Part of the angle between the travel and the inputs that goes in a second, exponential
EASE = 2.56
# m/s per second with an input, and with none
SPEED_UP = 23.
STOP = 34.
# Speed in the first ten seconds of a flight, m/s. It gets 5 % of that more every ten seconds, three times, and half as
# much again for 6 s after a ring: read it off the HUD
CRUISE = 8.05
RING = 1.5
RING_TIME = 6.
# Climb angle of a flight button with the stick pushed, degrees. With the button alone it is straight up or down
LIFT = 68.
# The view after a drag: it starts so late, and has 1 - 1/e of the turn so many seconds later
VIEW_DELAY = .2
VIEW_EASE = .125

STEP = .08
HORIZON = 4.8
# Seconds the stick is let go first, and the degrees it is pushed beside the way to the seed for OFFSET_TIME
SIDEWAYS = ((0., 0.), (0., -35.), (0., 35.), (0., -80.), (0., 80.), (.3, 0.), (.6, 0.), (1., 0.), (1.6, 0.))
OFFSET_TIME = .5
# When a height is flown: at once, along the straight line, as late as possible
UPWARDS = (0, 1, 2)
# The push goes this many times as far as the turn that is missing
OVERPUSH = 2.
OVERPUSH_MAX = 150.
# Nearer than this to the middle of an obstacle it hits it, metres, and that costs so many seconds
WALL = 1.
WALL_COST = 6.
WAIT_COST = .2
# A height this near is good, metres
LEVEL = .7


def wrap(angle):
    return (angle + 180.) % 360. - 180.


def coast(pitch):
    """Integral of the sine of a climb angle that eases to 0: metres per m/s and EASE that the height still changes"""
    return pitch - pitch ** 3 / 18.


class Motion:
    """
    Place, direction and speed of the mount at the time of the last picture, and the inputs on their way. The model
    carries them on, every fix corrects them.
    """

    def __init__(self):
        self.time = None
        self.place = None
        self.yaw = self.pitch = self.speed = 0.
        # Speed without a ring, and when she went through the last one
        self.pace, self.ringed = CRUISE, -math.inf
        # Speed on the HUD at the last reading
        self.shown = 0.
        # (when it takes effect, angle of the stick on the screen or None, flight button)
        self.inputs = [(-math.inf, None, 0)]
        # Yaw of the view at that time, and its turns: (when, degrees)
        self.view = 0.
        self.turns = []

    @property
    def cruise(self):
        return self.pace * (RING if self.time is not None and self.time - self.ringed < RING_TIME else 1.)

    def clock(self, speed, now):
        """
        The speed on the HUD, m/s. It is behind by some tenths of a second and shows every speed on the way while she
        starts or stops: only one read twice counts.
        """
        last, self.shown = self.shown, speed
        since = now - self.ringed
        if speed < 3. or abs(speed - last) > .02 * speed or since < 1. or RING_TIME - .2 < since < RING_TIME + 1.:
            return
        self.pace = speed / (RING if since < RING_TIME else 1.)

    @property
    def velocity(self):
        level = self.speed * math.cos(math.radians(self.pitch))
        return level * math.sin(math.radians(self.yaw)), level * math.cos(math.radians(self.yaw))

    def send(self, now, *, stick=..., button=...):
        """An input as sent: an angle on the screen or None, 1 / 0 / -1 for the flight buttons"""
        _, was, held = self.inputs[-1]
        stick, button = was if stick is ... else stick, held if button is ... else button
        if (stick, button) != (was, held):
            self.inputs = [*self.inputs[-15:], (now + DELAY, stick, button)]

    def turn_view(self, now, degree):
        self.turns = [*self.turns[-3:], (now, degree)]

    def view_at(self, time):
        """Yaw of the view, some seconds on"""
        left = 0.
        for begun, degree in self.turns:
            left += degree * (self._turned(time - begun) - self._turned(self.time - begun))
        return (self.view + left) % 360.

    def swinging(self, time):
        return bool(self.turns) and time - self.turns[-1][0] < VIEW_DELAY + 5 * VIEW_EASE

    @staticmethod
    def _turned(seconds):
        return 1. - math.exp(-max(0., seconds - VIEW_DELAY) / VIEW_EASE)

    def carry(self, state, begin, end, extra=()):
        """
        Args:
            state: (x, z, height, yaw, pitch, speed)
            begin, end: Seconds
            extra: Inputs beyond those sent

        Returns:
            tuple: The state then
        """
        x, z, height, yaw, pitch, speed = state
        inputs = sorted((*self.inputs, *extra), key=lambda i: i[0])
        k, time = 0, begin
        while time < end - 1e-6:
            step = min(.05, end - time)
            while k + 1 < len(inputs) and inputs[k + 1][0] <= time + 1e-6:
                k += 1
            _, stick, button = inputs[k]
            part = 1. - math.exp(-EASE * step)
            if stick is None and not button:
                speed = max(0., speed - STOP * step)
            else:
                speed += max(-STOP * step, min(SPEED_UP * step, self.cruise - speed))
                goal = 0. if not button else math.copysign(90. if stick is None else LIFT, button)
                pitch = goal if speed < 1.5 else pitch + part * (goal - pitch)
                if stick is not None:
                    yaw = (yaw + part * wrap(self.view_at(time) + stick - yaw)) % 360.
            level = speed * math.cos(math.radians(pitch)) * step
            x, z = x + level * math.sin(math.radians(yaw)), z + level * math.cos(math.radians(yaw))
            height, time = height + speed * math.sin(math.radians(pitch)) * step, time + step
        return x, z, height, yaw, pitch, speed

    def fix(self, here, now, view):
        """
        A place read off the minimap (None: none), and the yaw of the view then

        Returns:
            float: Change of the height since the last one, metres
        """
        begin = self.time
        if begin is None or now - begin > 2.:
            self.time, self.place, self.view, self.speed = now, here or self.place, view, 0.
            return 0.
        state = self.carry((*self.place, 0., self.yaw, self.pitch, self.speed), begin, now)
        x, z, change, self.yaw, self.pitch, self.speed = state
        self.place, self.time, self.view = (x, z), now, view
        if here is None:
            return change
        off, dt = (here[0] - x, here[1] - z), max(.1, now - begin)
        if math.hypot(*off) > 8.:
            self.place = here
            return change
        # A fix is .2 to .3 m off
        self.place = x + .8 * off[0], z + .8 * off[1]
        yaw = math.radians(self.yaw)
        along, aside = off[0] * math.sin(yaw) + off[1] * math.cos(yaw), off[0] * math.cos(yaw) - off[1] * math.sin(yaw)
        level = self.speed * math.cos(math.radians(self.pitch))
        if level > 2.:
            self.yaw = (self.yaw + math.degrees(max(-.3, min(.3, .3 * aside / (level * dt))))) % 360.
            self.speed = max(0., self.speed + .25 * along / dt)
        return change

    def ahead(self, height, seconds, extra=()):
        """The state so many seconds after the picture"""
        state = *self.place, height, self.yaw, self.pitch, self.speed
        return self.carry(state, self.time, self.time + seconds, extra)

    def rest(self, height, now, button=0, seconds=0.):
        """The height she comes to rest at, a flight button pressed now for some seconds and let go then"""
        begin = now + DELAY
        stick = self.inputs[-1][1]
        extra = ((begin, stick, button), (begin + seconds, stick, 0))
        return self.ahead(height, begin + seconds + 1.4 - self.time, extra)[2]

    def press(self, height, now, target):
        """
        Returns:
            tuple[int, float]: The flight button and the seconds, so that she comes to rest at a height
        """
        gap = target - self.rest(height, now)
        button = 1 if gap > 0 else -1
        low, high = 0., .4
        if (self.rest(height, now, button, high) - target) * button < 0:
            return button, high
        for _ in range(5):
            middle = (low + high) / 2
            if (self.rest(height, now, button, middle) - target) * button < 0:
                low = middle
            else:
                high = middle
        return button, high


def best_inputs(state, cruise, targets, walls=()):
    """
    Fly all of SIDEWAYS with all of UPWARDS ahead, and take the one that is through the targets soonest.

    Args:
        state: (x, z, height, yaw, pitch, speed) when the inputs take effect
        cruise: Speed she flies at, m/s
        targets: The next places to pass (x, z, height, how near), up to three
        walls: What is across the way: (x, z) of its two ends, and its top

    Returns:
        tuple[float | None, int, float]: World direction to push, None to let go, the flight button, and the seconds
            it takes
    """
    release, offset, upward = (np.array(a, float) for a in
                               zip(*((r, o, u) for u in UPWARDS for r, o in SIDEWAYS)))
    n = len(release)
    x, z, y, yaw, pitch, speed = (np.full(n, v, float) for v in state)
    points = np.array(targets, float)
    last = len(points)
    index = np.zeros(n, int)
    done = np.full(n, np.inf)
    part = 1. - math.exp(-EASE * STEP)
    first = None
    walls = [(a, math.dist(a, b), ((b[0] - a[0]) / math.dist(a, b), (b[1] - a[1]) / math.dist(a, b)), top)
             for a, b, top in walls]
    hit = np.zeros(n, bool)
    for tick in range(int(HORIZON / STEP)):
        time = tick * STEP
        goal = points[np.minimum(index, last - 1)]
        dx, dz, gap = goal[:, 0] - x, goal[:, 1] - z, goal[:, 2] - y
        planar = np.hypot(dx, dz)
        push = time >= release
        # The stick
        aim = np.degrees(np.arctan2(dx, dz)) + np.where((time < OFFSET_TIME), offset, 0.)
        error = np.clip(OVERPUSH * wrap(aim - yaw), -OVERPUSH_MAX, OVERPUSH_MAX)
        # The buttons: let go when the rest of the climb is enough
        rad = np.radians(pitch)
        short = gap - speed * np.where(push, coast(rad) / EASE, np.sin(rad) * speed / (2 * STOP))
        side = np.sign(short)
        slope = np.arctan2(gap, planar) * side
        press = (np.abs(short) > LEVEL) & ((upward == 0) | (upward == 1) & (slope > rad * side) | (slope > .9))
        button = np.where(press, side, 0.)
        if first is None:
            first = yaw + error, button
        moving = push | press
        climb = button * np.where(push, LIFT, 90.)
        speed = np.where(moving, speed + np.clip(cruise - speed, -STOP * STEP, SPEED_UP * STEP),
                         np.maximum(0., speed - STOP * STEP))
        pitch = np.where(moving, np.where(speed < 2., climb, pitch + part * (climb - pitch)), pitch)
        yaw = np.where(push, yaw + part * error, yaw)
        rad, level = np.radians(yaw), speed * np.cos(np.radians(pitch)) * STEP
        x, z, y = x + level * np.sin(rad), z + level * np.cos(rad), y + speed * np.sin(np.radians(pitch)) * STEP
        for a, length, (ux, uz), top in walls:
            along, aside = (x - a[0]) * ux + (z - a[1]) * uz, (x - a[0]) * uz - (z - a[1]) * ux
            hit |= (index < last) & (along > 0) & (along < length) & (y < top) & (np.abs(aside) < WALL)
        near = np.sqrt((goal[:, 0] - x) ** 2 + (goal[:, 1] - z) ** 2 + (goal[:, 2] - y) ** 2) <= goal[:, 3]
        near &= index < last
        index = index + near
        done = np.where(near & (index == last), time, done)
        if index.min() == last:
            break
    # What is left: straight on through the other targets, and the turns onto each of these ways
    goal = points[np.minimum(index, last - 1)]
    dx, dz, dy = goal[:, 0] - x, goal[:, 1] - z, goal[:, 2] - y
    way = np.degrees(np.arctan2(dx, dz))
    left = np.sqrt(dx ** 2 + dz ** 2 + dy ** 2) / cruise + np.abs(wrap(way - yaw)) / 200.
    for i in range(last - 1):
        step = points[i + 1] - points[i]
        onward = math.degrees(math.atan2(step[0], step[1]))
        left = np.where(index <= i, left + math.hypot(*step[:3]) / cruise + np.abs(wrap(onward - way)) / 200., left)
        way = np.where(index <= i, onward, way)
    cost = np.where(index < last, HORIZON + left, done) + WALL_COST * hit
    # Of equal ones the plainest, they stand first. A wait has to be worth it, or it is put off again on every look
    k = int(np.argmin(cost + 1e-3 * np.arange(n) + WAIT_COST * (release > 0)))
    return None if release[k] > 0 else float(first[0][k]) % 360., int(first[1][k]), float(cost[k])
