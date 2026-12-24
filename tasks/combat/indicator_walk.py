"""
The walk to a place whose indicator the HUD holds round the view while the place is out of view: the chest of a won
fight (tasks/combat/chest_goal.py), the blue marker of 前往调查 (tasks/combat/marker_walk.py).

    walk = IndicatorWalk(main, 'chest')
    walk.look()                 # at the start of every look
    walk.step(indicator)        # .point, .distance (0 unread), .side ('' without a chevron)

Which way a held one is is not known for the top and the bottom of the ellipse, only its side: 12-22, a marker held at
the top went from 19 m to 59 m while she ran straight ahead. So nothing walks by a held indicator, the view turns until
the place is in view.
"""
import math
import time

from alasio.base.timer import Timer
from alasio.logger import logger

from tasks.kibo.kibo import FOCAL_PX as FOCAL
from tasks.story.marker import SCREEN_CENTRE_X

# Runs from here on, walks nearer
WALK_RUN_METRES = 8
# Degrees the view turns to the side of a held one at first, less after a turn that went past it. One held at the
# very side may be 30 degrees off only (12-22, the chest itself at the edge of the view)
WALK_TURN = 45
WALK_TURN_MIN = 15
# Degrees turned without the chest in view before short steps take over: up on a ledge, below one or under a steep view
# no turn brings it into view. A step ahead or back, the distance tells which of the two
WALK_TURNED = 360
# Within this many metres: the chest in the middle of the view first, then a straight step of its distance (a steer
# held turns the view round the place and circles it, as at the blue marker of tasks/combat/marker_walk.py)
WALK_NEAR = 5
WALK_NEAR_AIM = 15
WALK_SECONDS_PER_METRE = 0.3
WALK_STEP = (0.25, 1.2)
# The view stands still when the indicator moved less than this many pixels between two looks: after a turn or a step
# a frame may still show the way there, and a step by it goes past the chest
WALK_SETTLED = 14
# Looks to wait for that at most, a member breathing moves the view a little for ever, and seconds: on a slow host one
# look is as good as two
WALK_SETTLE_LOOKS = 4
WALK_SETTLE_SECONDS = 1.2
# Seconds after a stop from which a frame counts for that: a run takes 0.35 s to end, and the stream is late as well.
# With looks every 0.3 s two of them could agree while she still runs out
WALK_SETTLE_LEAST = 0.6
# Seconds until a frame shows a turn of the view to its end: 1.2 s measured on frames of 12-22, a frame is late as well.
# 12-23: looks before that turned again and went past the marker
WALK_TURN_SECONDS = 1.5
# Seconds a frame can be old at most: a stream that stands still gives the same one for ever
FRAME_OLD = 5.
# Metres a second of a run. A stick held between two slow looks runs past the chest: then only as long as it is far
WALK_RUN_SPEED = 6
# Seconds of walking without coming nearer before a way round is tried
WALK_BLOCKED = 4
# Degrees off the way to the chest and seconds of the ways round, one after the other: past a rock, then along a wall
WALK_ROUND = ((50, 0.8), (50, 0.8), (-50, 0.8), (-50, 0.8), (90, 0.8), (-90, 1.6), (90, 3), (-90, 5), (90, 7), (-90, 9))


def frame_age(main, looked=0.):
    """
    Args:
        main: With the device the frame is of
        looked (float): When the look before was

    Returns:
        float: Seconds since the frame on hand came from the game. In a fight by hand a thread takes them while the last
            one is looked at: 12-23, on a busy host an input showed 1.6 to 3.2 s later, most of it the frame lying
            about. Where the device does not know its time: half the time since the look before, at most half a second
    """
    now, taken = time.time(), getattr(getattr(main, 'device', None), 'frame_time', None)
    if taken:
        return min(max(now - taken, 0.), FRAME_OLD)
    return min(max(now - looked, 0.) / 2, 0.5) if looked else 0.


def view_bearing(target):
    """
    Args:
        target: Indicator of a place in view

    Returns:
        float: Degrees from the middle of the view to it, positive to the right
    """
    return math.degrees(math.atan2(target.point[0] - SCREEN_CENTRE_X, FOCAL))


class IndicatorWalk:
    # The ellipse a place out of view is held on, centre and half axes, fitted to 94 chest indicators with a chevron on
    # both clients (12-22): each of them is within 0.3 % of it. The one of the quest star (tasks/story/marker.py) is
    # 38 px higher
    centre = (638, 364)
    axes = (416, 234)
    band = 0.012

    def __init__(self, main, name):
        """
        Args:
            main (CombatState):
            name (str): For the log
        """
        self.main = main
        self.name = name
        # Called with the degrees of each turn of the view
        self.on_turn = None
        self.reset()

    @property
    def joystick(self):
        return self.main.joystick

    def reset(self):
        # The nearest it was, since when nothing came nearer, and the ways round tried
        self.nearest = 0
        self.blocked = None
        self.tries = 0
        # Looks left to wait for the view to stand still, and the indicator on the last of them
        self.settling = 0
        self.last = None
        self.still = None
        # While the view is on its way
        self.turning = None
        # The last look, and the seconds between two of them
        self.last_look = None
        self.gap = 0
        # The side the view turned to for a held chest (-1, 1, 0 none) and the degrees of the next turn
        self.side = 0
        self.turn = WALK_TURN
        # The distance on the last look of a walk, looks in a row that were further away
        self.distance = 0
        self.away = 0
        # Degrees turned since the chest was in view, the way of the steps to a held one (0 ahead, 180 back) and the
        # distance before the last of them, steps in a row that did not change it
        self.turned = 0
        self.way = 0
        self.way_distance = 0
        self.way_same = 0
        # Seconds walked without coming nearer, besides those of blocked
        self.walked = 0

    def is_held(self, target):
        """
        Returns:
            bool: If the place is out of view, its indicator held on the ellipse round it. By its place: the chevron
                alone is not enough, the stream of the cloud game washes its green out (12-22: 116 of 171 held ones
                without it, each taken for a chest in view, and the character ran 32 m away from a chest 5 m near)
        """
        (cx, cy), (a, b) = self.centre, self.axes
        x, y = target.point
        return bool(target.side) or abs(math.hypot((x - cx) / a, (y - cy) / b) - 1) <= self.band

    def look(self):
        """
        At the start of every look, with an indicator on screen or without
        """
        if self.last_look is None:
            self.last_look = Timer(0).start()
        elif self.joystick.point is not None:
            self.gap = self.last_look.current_time()
        self.last_look.reset()

    def step(self, target):
        """
        One look of the walk to a place with its indicator on screen
        """
        joystick = self.joystick
        joystick.camera = 0.
        if self.settling:
            self.step_settle(target)
            if self.settling:
                return
        if self.is_held(target):
            self.turn_to(target)
            return

        # In view. It is not known which way a held one is (above the view: ahead or behind), so nothing walks by it
        self.side = 0
        self.turn = WALK_TURN
        self.turned = 0
        self.way_distance = 0
        bearing = view_bearing(target)
        if joystick.point is not None and target.distance and self.distance:
            self.away = self.away + 1 if target.distance > self.distance else 0
        if target.distance:
            self.distance = target.distance
        if self.away >= 2:
            # Two looks in a row further away: stand, the chest into the middle of the view, then on
            logger.info(f'Further from the {self.name}, {target.distance}m: stop and turn to it')
            self.stand()
            return
        near = bool(target.distance) and target.distance <= WALK_NEAR
        if (near or joystick.point is None) and abs(bearing) > WALK_NEAR_AIM:
            if joystick.point is not None:
                self.stand()
                return
            self.turn_view(bearing)
            return

        if self.blocked is None:
            self.blocked = Timer(WALK_BLOCKED).start()
        if target.distance and (not self.nearest or target.distance < self.nearest):
            self.nearest = target.distance
            self.walked = 0
            self.blocked.reset()
        if self.walked + self.blocked.current_time() > WALK_BLOCKED:
            # A rock or a root in the way: over it, then round it, one side after the other
            side, seconds = WALK_ROUND[self.tries % len(WALK_ROUND)]
            self.tries += 1
            logger.info(f'No nearer than {self.nearest}m for {WALK_BLOCKED}s, go round')
            joystick.steer(bearing + side, run=True)
            joystick.jump()
            joystick.hold(bearing + side, seconds, run=True)
            self.unsettle()
            self.nearest = 0
            self.walked = 0
            return
        if near:
            if joystick.point is not None:
                self.stand()
                return
            low, high = WALK_STEP
            joystick.hold(bearing, min(max(target.distance * WALK_SECONDS_PER_METRE, low), high), run=False)
            # Four steps without coming nearer are enough, however short they are
            self.blocked = None
            self.walked += 1
            self.unsettle()
            return
        run = target.distance > WALK_RUN_METRES or not target.distance
        if target.distance and target.distance < WALK_NEAR + 2 * WALK_RUN_SPEED * self.gap:
            # Two looks as slow as the last one would go past it
            speed = WALK_RUN_SPEED if run else WALK_RUN_SPEED / 2
            seconds = max(target.distance - WALK_NEAR / 2, 1) / speed
            if seconds < 2 * self.gap:
                joystick.hold(bearing, seconds, run=run)
                self.unsettle()
                return
        joystick.steer(bearing, run=run)
        return

    def step_settle(self, target):
        """
        Standing after a turn or a step: `settling` is 0 once two looks agree
        """
        age = frame_age(self.main)
        if self.turning is not None and self.turning.current_time() - age < WALK_TURN_SECONDS:
            # A held indicator stands still while the view turns
            return
        if self.still is not None and self.still.current_time() - age < WALK_SETTLE_LEAST:
            # A frame from before the stop, or she runs out on it
            return
        last, self.last = self.last, target.point
        self.settling -= 1
        still = self.still is not None and self.still.current_time() - age > WALK_SETTLE_SECONDS
        if still or last is not None and math.dist(last, target.point) <= WALK_SETTLED:
            self.settling = 0

    def turn_view(self, degree):
        """
        The view turns, by about as many degrees (to the right). The next looks wait for it
        """
        self.joystick.camera = 0.
        self.joystick.camera_turn(degree)
        if self.on_turn is not None:
            self.on_turn(degree)
        self.unsettle()
        self.turning = Timer(WALK_TURN_SECONDS).start()

    def unsettle(self):
        """
        The view or the character moved: the next looks wait until the indicator stands still
        """
        if self.blocked is not None:
            # Standing and turning do not count for a way round
            self.walked += self.blocked.current_time()
            self.blocked = None
        self.settling = WALK_SETTLE_LOOKS
        self.still = Timer(WALK_SETTLE_SECONDS).start()
        self.last = None
        self.away = 0
        self.distance = 0

    def stand(self):
        self.joystick.release()
        self.unsettle()

    def turn_to(self, target):
        """
        The chest is out of view: stand and turn the view to its side, the only thing its place tells for sure. A turn
        that went past it (the side changes) halves the next one.
        """
        if self.joystick.point is not None:
            self.stand()
            return
        right = (target.point[0] - self.centre[0]) / self.axes[0]
        side = 1 if right >= 0 else -1
        if self.turned >= WALK_TURNED and abs(right) < 0.5:
            last = self.way_distance
            if last and target.distance > last:
                self.way = 180 - self.way
            self.way_same = self.way_same + 1 if last and target.distance == last else 0
            self.way_distance = target.distance or last
            logger.info(f'No turn brings the {self.name} into view, a step {"back" if self.way else "ahead"}')
            # A little to the side the chest is on, that is certain for both ways
            bearing = 180 - 60 * right if self.way else 60 * right
            low, high = WALK_STEP
            seconds = min(max(target.distance * WALK_SECONDS_PER_METRE, low), high)
            if self.way_same >= 2:
                # Two steps without a change: something in the way, over it or round it
                bearing += WALK_ROUND[self.tries % len(WALK_ROUND)][0]
                self.tries += 1
                self.way_same = 0
                self.way_distance = 0
                self.joystick.steer(bearing, run=True)
                self.joystick.jump()
            self.joystick.hold(bearing, seconds, run=target.distance > WALK_RUN_METRES)
            self.unsettle()
            return
        if self.side and side != self.side:
            if abs(right) < 0.5:
                # Behind, nearly in the middle: on the way it went, not back and forth
                side = self.side
            else:
                self.turn = max(self.turn / 2, WALK_TURN_MIN)
        self.side = side
        # It was passed or left behind: how near it was then says nothing about something in the way now
        self.nearest = 0
        self.walked = 0
        self.turned += self.turn
        self.turn_view(side * self.turn)
