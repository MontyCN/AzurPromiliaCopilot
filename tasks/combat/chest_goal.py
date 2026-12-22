"""
The end of a fight won by hand: the goal reads 打开宝箱，领取任务奖励, the HUD shows the chest indicator of the world
(tasks/chest/indicator.py: a chest in a dark disc, "21m" below it, held round the view with a green chevron while
the chest is out of view), and the interaction row 宝箱 shows in range of it. Native auto battle walks there by
itself, by hand the walk is this one:

    if self.is_combat_chest_goal():             # the fight is won
        self.combat_chest_step()                # one look of the walk: 'walk', 'interact', 'seek', 'timeout'

Until 12-22 nothing walked there: the hand rotation swung at nobody and the fight was left after 120 s as lost,
11 times in six days with the full HP of the stage dealt (结晶萃取 VI 1,001,646 and 1,001,663).
"""
import math

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.combat.objective.asset import INTERACT_DUNGEON_ROW
from assets.combat.state.asset import COMBAT_CHEST_GOAL
from tasks.chest.indicator import chest_indicators
from tasks.combat.state import WALK_SPIRAL, CombatState
from tasks.story.marker import CAMERA_FOV, SCREEN_CENTRE_X

# Looks in a row that have to show the goal: a fight still going on is not taken for a won one on one bad frame
CHEST_GOAL_LOOKS = 2
# Seconds the goal may be unreadable on the way (a bright scene behind it) before the fight goes on
CHEST_GOAL_LOST = 5
# Seconds for the walk to the chest, the arenas are 20-40 m wide. Past it the stage is left without its chest
CHEST_WALK_SECONDS = 60
# Seconds the indicator alone keeps the goal alive, the goal line unread all the time: another wave or a misread goal
# is taken up again after it
CHEST_LINE_LOST = 20
# The row 宝箱 is tapped this near only, a row further off is a plant or a kibo of the arena
CHEST_ROW_METRES = 6
# Runs from here on, walks nearer
CHEST_RUN_METRES = 8
# The ellipse a chest out of view is held on, centre and half axes, fitted to 94 indicators with a chevron on both
# clients (12-22): each of them is within 0.3 % of it. The one of the quest star (tasks/story/marker.py) is 38 px higher
CHEST_HELD_CENTRE = (638, 364)
CHEST_HELD_AXES = (416, 234)
CHEST_HELD_BAND = 0.012
# Degrees the view turns to the side of a held chest at first, less after a turn that went past it. One held at the
# very side may be 30 degrees off only (12-22, the chest itself at the edge of the view)
CHEST_TURN = 45
CHEST_TURN_MIN = 15
# Degrees turned without the chest in view before short steps take over: up on a ledge, below one or under a steep view
# no turn brings it into view. A step ahead or back, the distance tells which of the two
CHEST_TURNED = 360
# Within this many metres: the chest in the middle of the view first, then a straight step of its distance (a steer
# held turns the view round the place and circles it, as at the blue marker of tasks/combat/marker_walk.py)
CHEST_NEAR = 5
CHEST_NEAR_AIM = 15
CHEST_SECONDS_PER_METRE = 0.3
CHEST_STEP = (0.25, 1.2)
# The view stands still when the indicator moved less than this many pixels between two looks: after a turn or a step
# a frame may still show the way there, and a step by it goes past the chest
CHEST_SETTLED = 14
# Looks to wait for that at most, a member breathing moves the view a little for ever, and seconds: on a slow host one
# look is as good as two
CHEST_SETTLE_LOOKS = 4
CHEST_SETTLE_SECONDS = 1.2
# Metres a second of a run. A stick held between two slow looks runs past the chest: then only as long as it is far
CHEST_RUN_SPEED = 6
# Seconds of walking without coming nearer before a way round is tried
CHEST_BLOCKED = 4
# Degrees off the way to the chest for the ways round, one after the other, each side twice: past a wide wall
CHEST_ROUND = (50, 50, -50, -50, 90, 90, -90, -90)
# Seconds without an indicator on screen before looking for it
CHEST_SEEK = 2


def chest_held(chest):
    """
    Args:
        chest (ChestIndicator):

    Returns:
        bool: If the chest is out of view, its indicator held on the ellipse round it. By its place: the chevron alone
            is not enough, the stream of the cloud game washes its green out (12-22: 116 of 171 held ones without it,
            each taken for a chest in view, and the character ran 32 m away from a chest 5 m near)
    """
    (cx, cy), (a, b) = CHEST_HELD_CENTRE, CHEST_HELD_AXES
    x, y = chest.point
    return bool(chest.side) or abs(math.hypot((x - cx) / a, (y - cy) / b) - 1) <= CHEST_HELD_BAND


def chest_bearing(chest):
    """
    Args:
        chest (ChestIndicator): In view, not chest_held()

    Returns:
        float: Degrees from the middle of the view to the chest, positive to the right
    """
    focal = SCREEN_CENTRE_X / math.tan(math.radians(CAMERA_FOV / 2))
    return math.degrees(math.atan2(chest.point[0] - SCREEN_CENTRE_X, focal))


class CombatChestGoal(CombatState):
    _chest_goal_looks = 0
    _chest_goal_seen = None
    _chest_goal_timer = None
    _chest_nearest = 0
    _chest_blocked = None
    _chest_tries = 0
    _chest_seek = None
    _chest_seeks = 0
    # Looks left to wait for the view to stand still, and the indicator on the last of them
    _chest_settling = 0
    _chest_last = None
    _chest_still = None
    # The last look, and the seconds between two of them
    _chest_look = None
    _chest_gap = 0
    # The side the view turned to for a held chest (-1, 1, 0 none) and the degrees of the next turn
    _chest_side = 0
    _chest_turn = CHEST_TURN
    # The distance on the last look of a walk, looks in a row that were further away
    _chest_distance = 0
    _chest_away = 0
    # Degrees turned since the chest was in view, the way of the steps to a held one (0 ahead, 180 back) and the
    # distance before the last of them, steps in a row that did not change it
    _chest_turned = 0
    _chest_way = 0
    _chest_way_distance = 0
    _chest_way_same = 0
    # Seconds walked without coming nearer, besides those of _chest_blocked
    _chest_walked = 0
    # Since the goal line itself was read
    _chest_line = None

    def combat_chest_reset(self):
        self._chest_goal_looks = 0
        self._chest_goal_seen = None
        self._chest_goal_timer = None
        self._chest_nearest = 0
        self._chest_blocked = None
        self._chest_tries = 0
        self._chest_seek = None
        self._chest_seeks = 0
        self._chest_settling = 0
        self._chest_last = None
        self._chest_still = None
        self._chest_look = None
        self._chest_gap = 0
        self._chest_side = 0
        self._chest_turn = CHEST_TURN
        self._chest_distance = 0
        self._chest_away = 0
        self._chest_turned = 0
        self._chest_way = 0
        self._chest_way_distance = 0
        self._chest_way_same = 0
        self._chest_walked = 0
        self._chest_line = None

    def is_combat_chest_goal(self):
        """
        Returns:
            bool: If the goal of the HUD is the chest, on CHEST_GOAL_LOOKS looks in a row: every wave is beaten. It
                stays so while the goal is unreadable for less than CHEST_GOAL_LOST
        """
        if self.appear(COMBAT_CHEST_GOAL):
            self._chest_goal_looks += 1
            # Known already: back after a look it was unreadable on, no look in between goes to the fight
            if self._chest_goal_looks >= CHEST_GOAL_LOOKS or self._chest_goal_seen is not None:
                self._chest_line = Timer(CHEST_LINE_LOST).start()
                self._chest_goal_seen = Timer(CHEST_GOAL_LOST).start()
                return True
            return False
        self._chest_goal_looks = 0
        if self._chest_goal_seen is None:
            return False
        if self._chest_goal_seen.reached():
            logger.warning('The chest goal is gone from the HUD, the fight goes on')
            self.joystick.release()
            # One walk a fight: a goal that comes and goes starts neither CHEST_WALK_SECONDS over nor the stall
            walk = self._chest_goal_timer
            self.combat_chest_reset()
            if walk is None:
                self.combat_progress_reset()
            self._chest_goal_timer = walk
            return False
        return True

    def combat_chest_step(self):
        """
        One look of the walk to the chest and of opening it.

        Returns:
            str: 'interact' if its row was tapped or is on screen, 'walk' on the way, 'seek' without an indicator on
                screen, 'timeout' once the walk took CHEST_WALK_SECONDS

        Pages:
            in: dungeon HUD, is_combat_chest_goal()
            out: dungeon HUD, or the chest popup (CHEST_CHECK) after the row was tapped
        """
        joystick = self.joystick
        if self._chest_goal_timer is None:
            logger.info('Every wave is beaten: walk to the chest')
            self._chest_goal_timer = Timer(CHEST_WALK_SECONDS).start()
        if self._chest_seek is None:
            self._chest_seek = Timer(CHEST_SEEK).start()
        if self._chest_goal_timer.reached():
            joystick.release()
            return 'timeout'
        self.device.stuck_record_clear()

        if self._chest_look is None:
            self._chest_look = Timer(0).start()
        elif joystick.point is not None:
            self._chest_gap = self._chest_look.current_time()
        self._chest_look.reset()
        chest = next(iter(chest_indicators(self)), None)
        if self.appear(INTERACT_DUNGEON_ROW) and (chest is None or chest.distance <= CHEST_ROW_METRES):
            joystick.release()
            if self.appear_then_click(INTERACT_DUNGEON_ROW, interval=2):
                logger.info('Open the chest')
            return 'interact'

        joystick.camera = 0.
        if chest is None:
            if self._chest_seek.reached():
                # The indicator hides behind the skill buttons now and then: a few steps, another view
                dx, dy, duration = WALK_SPIRAL[self._chest_seeks % len(WALK_SPIRAL)]
                self._chest_seeks += 1
                logger.info('No chest indicator on screen, look around')
                joystick.release()
                joystick.camera_turn(60)
                joystick.camera = 0.
                self.joystick_hold(dx=dx, dy=dy, duration=min(duration, 1.))
                self._chest_unsettle()
                self._chest_seek.reset()
            return 'seek'
        self._chest_seek.reset()
        if self._chest_goal_seen is not None and self._chest_line is not None and not self._chest_line.reached():
            # The indicator tells it as well as the goal line, which a bright scene hides now and then
            self._chest_goal_seen.reset()
        held = chest_held(chest)
        logger.attr('ChestGoal', f'{chest}{" held" if held else ""}')

        if self._chest_settling:
            # Standing after a turn or a step: until two looks agree
            last, self._chest_last = self._chest_last, chest.point
            self._chest_settling -= 1
            still = self._chest_still is not None and self._chest_still.reached()
            if not still and (last is None or math.dist(last, chest.point) > CHEST_SETTLED):
                if self._chest_settling:
                    return 'walk'
            self._chest_settling = 0
        if held:
            self._chest_turn_to(chest)
            return 'walk'

        # In view. It is not known which way a held one is (above the view: ahead or behind), so nothing walks by it
        self._chest_side = 0
        self._chest_turn = CHEST_TURN
        self._chest_turned = 0
        self._chest_way_distance = 0
        bearing = chest_bearing(chest)
        if joystick.point is not None and chest.distance and self._chest_distance:
            self._chest_away = self._chest_away + 1 if chest.distance > self._chest_distance else 0
        if chest.distance:
            self._chest_distance = chest.distance
        if self._chest_away >= 2:
            # Two looks in a row further away: stand, the chest into the middle of the view, then on
            logger.info(f'Further from the chest, {chest.distance}m: stop and turn to it')
            self._chest_stand()
            return 'walk'
        near = bool(chest.distance) and chest.distance <= CHEST_NEAR
        if (near or joystick.point is None) and abs(bearing) > CHEST_NEAR_AIM:
            if joystick.point is not None:
                self._chest_stand()
                return 'walk'
            joystick.camera_turn(bearing * 0.8)
            self._chest_unsettle()
            return 'walk'

        if self._chest_blocked is None:
            self._chest_blocked = Timer(CHEST_BLOCKED).start()
        if chest.distance and (not self._chest_nearest or chest.distance < self._chest_nearest):
            self._chest_nearest = chest.distance
            self._chest_walked = 0
            self._chest_blocked.reset()
        if self._chest_walked + self._chest_blocked.current_time() > CHEST_BLOCKED:
            # A rock or a root in the way: over it, then round it, one side after the other
            side = CHEST_ROUND[self._chest_tries % len(CHEST_ROUND)]
            self._chest_tries += 1
            logger.info(f'No nearer than {self._chest_nearest}m for {CHEST_BLOCKED}s, go round')
            joystick.steer(bearing + side, run=True)
            joystick.jump()
            joystick.hold(bearing + side, 0.8, run=True)
            self._chest_unsettle()
            self._chest_nearest = 0
            self._chest_walked = 0
            return 'walk'
        if near:
            if joystick.point is not None:
                self._chest_stand()
                return 'walk'
            low, high = CHEST_STEP
            joystick.hold(bearing, min(max(chest.distance * CHEST_SECONDS_PER_METRE, low), high), run=False)
            # Four steps without coming nearer are enough, however short they are
            self._chest_blocked = None
            self._chest_walked += 1
            self._chest_unsettle()
            return 'walk'
        run = chest.distance > CHEST_RUN_METRES or not chest.distance
        if chest.distance and chest.distance < CHEST_NEAR + 2 * CHEST_RUN_SPEED * self._chest_gap:
            # Two looks as slow as the last one would go past it
            speed = CHEST_RUN_SPEED if run else CHEST_RUN_SPEED / 2
            seconds = max(chest.distance - CHEST_NEAR / 2, 1) / speed
            if seconds < 2 * self._chest_gap:
                joystick.hold(bearing, seconds, run=run)
                self._chest_unsettle()
                return 'walk'
        joystick.steer(bearing, run=run)
        return 'walk'

    def _chest_unsettle(self):
        """
        The view or the character moved: the next looks wait until the indicator stands still
        """
        if self._chest_blocked is not None:
            # Standing and turning do not count for a way round
            self._chest_walked += self._chest_blocked.current_time()
            self._chest_blocked = None
        self._chest_settling = CHEST_SETTLE_LOOKS
        self._chest_still = Timer(CHEST_SETTLE_SECONDS).start()
        self._chest_last = None
        self._chest_away = 0
        self._chest_distance = 0

    def _chest_stand(self):
        self.joystick.release()
        self._chest_unsettle()

    def _chest_turn_to(self, chest):
        """
        The chest is out of view: stand and turn the view to its side, the only thing its place tells for sure. A turn
        that went past it (the side changes) halves the next one.
        """
        if self.joystick.point is not None:
            self._chest_stand()
            return
        right = (chest.point[0] - CHEST_HELD_CENTRE[0]) / CHEST_HELD_AXES[0]
        side = 1 if right >= 0 else -1
        if self._chest_turned >= CHEST_TURNED and abs(right) < 0.5:
            last = self._chest_way_distance
            if last and chest.distance > last:
                self._chest_way = 180 - self._chest_way
            self._chest_way_same = self._chest_way_same + 1 if last and chest.distance == last else 0
            self._chest_way_distance = chest.distance or last
            logger.info(f'No turn brings the chest into view, a step {"back" if self._chest_way else "ahead"}')
            # A little to the side the chest is on, that is certain for both ways
            bearing = 180 - 60 * right if self._chest_way else 60 * right
            low, high = CHEST_STEP
            seconds = min(max(chest.distance * CHEST_SECONDS_PER_METRE, low), high)
            if self._chest_way_same >= 2:
                # Two steps without a change: something in the way, over it or round it
                bearing += CHEST_ROUND[self._chest_tries % len(CHEST_ROUND)]
                self._chest_tries += 1
                self._chest_way_same = 0
                self._chest_way_distance = 0
                self.joystick.steer(bearing, run=True)
                self.joystick.jump()
            self.joystick.hold(bearing, seconds, run=chest.distance > CHEST_RUN_METRES)
            self._chest_unsettle()
            return
        if self._chest_side and side != self._chest_side:
            if abs(right) < 0.5:
                # Behind, nearly in the middle: on the way it went, not back and forth
                side = self._chest_side
            else:
                self._chest_turn = max(self._chest_turn / 2, CHEST_TURN_MIN)
        self._chest_side = side
        # It was passed or left behind: how near it was then says nothing about something in the way now
        self._chest_nearest = 0
        self._chest_walked = 0
        self._chest_turned += self._chest_turn
        self.joystick.camera_turn(side * self._chest_turn)
        self._chest_unsettle()
