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
from tasks.story.marker import CAMERA_FOV, HELD_AXES, HELD_CENTRE, SCREEN_CENTRE_X

# Looks in a row that have to show the goal: a fight still going on is not taken for a won one on one bad frame
CHEST_GOAL_LOOKS = 2
# Seconds the goal may be unreadable on the way (a bright scene behind it) before the fight goes on
CHEST_GOAL_LOST = 5
# Seconds for the walk to the chest, the arenas are 20-40 m wide. Past it the stage is left without its chest
CHEST_WALK_SECONDS = 60
# The row 宝箱 is tapped this near only, a row further off is a plant or a kibo of the arena
CHEST_ROW_METRES = 6
# Runs from here on, walks nearer
CHEST_RUN_METRES = 8
# Within this many metres: the view turns to the chest first, then a straight step of its distance (a steer held turns
# the view round the place and circles it, as at the blue marker of tasks/combat/marker_walk.py)
CHEST_NEAR = 5
CHEST_NEAR_AIM = 15
CHEST_SECONDS_PER_METRE = 0.3
CHEST_STEP = (0.25, 1.2)
# Seconds without coming nearer before a way round is tried
CHEST_BLOCKED = 4
# Seconds without an indicator on screen before looking for it
CHEST_SEEK = 2


def chest_bearing(chest):
    """
    Args:
        chest (ChestIndicator):

    Returns:
        float: Degrees from the view to the chest, positive to the right: where it is held on the ellipse round the
            view while its chevron shows (-90 on the left, 180 behind), else its place on the screen. The chevron tells
            the two apart, not the place: a chest in view may stand near the ellipse ("4m" at (1013, 386), JP 12-17)
    """
    x, y = chest.point
    if chest.side:
        (cx, cy), (a, b) = HELD_CENTRE, HELD_AXES
        return math.degrees(math.atan2((x - cx) / a, (cy - y) / b))
    focal = SCREEN_CENTRE_X / math.tan(math.radians(CAMERA_FOV / 2))
    return math.degrees(math.atan2(x - SCREEN_CENTRE_X, focal))


class CombatChestGoal(CombatState):
    _chest_goal_looks = 0
    _chest_goal_seen = None
    _chest_goal_timer = None
    _chest_nearest = 0
    _chest_blocked = None
    _chest_tries = 0
    _chest_seek = None
    _chest_seeks = 0

    def combat_chest_reset(self):
        self._chest_goal_looks = 0
        self._chest_goal_seen = None
        self._chest_goal_timer = None
        self._chest_nearest = 0
        self._chest_blocked = None
        self._chest_tries = 0
        self._chest_seek = None
        self._chest_seeks = 0

    def is_combat_chest_goal(self):
        """
        Returns:
            bool: If the goal of the HUD is the chest, on CHEST_GOAL_LOOKS looks in a row: every wave is beaten. It
                stays so while the goal is unreadable for less than CHEST_GOAL_LOST
        """
        if self.appear(COMBAT_CHEST_GOAL):
            self._chest_goal_looks += 1
            if self._chest_goal_looks >= CHEST_GOAL_LOOKS:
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
        if self._chest_blocked is None:
            self._chest_blocked = Timer(CHEST_BLOCKED).start()
            self._chest_seek = Timer(CHEST_SEEK).start()
        if self._chest_goal_timer.reached():
            joystick.release()
            return 'timeout'
        self.device.stuck_record_clear()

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
                self._chest_seek.reset()
            return 'seek'
        self._chest_seek.reset()
        logger.attr('ChestGoal', chest)

        if chest.distance and (not self._chest_nearest or chest.distance < self._chest_nearest):
            self._chest_nearest = chest.distance
            self._chest_blocked.reset()
        bearing = chest_bearing(chest)
        if self._chest_blocked.reached():
            # A rock or a root in the way: over it, then round it, one side after the other
            self._chest_tries += 1
            side = 50 if self._chest_tries % 2 else -50
            logger.info(f'No nearer than {self._chest_nearest}m for {CHEST_BLOCKED}s, go round')
            joystick.steer(bearing + side, run=True)
            joystick.jump()
            joystick.hold(bearing + side, 0.8, run=True)
            self._chest_nearest = 0
            self._chest_blocked.reset()
            return 'walk'
        if chest.distance and chest.distance <= CHEST_NEAR:
            joystick.release()
            if abs(bearing) > CHEST_NEAR_AIM:
                joystick.camera_turn(bearing * 0.7)
                return 'walk'
            low, high = CHEST_STEP
            joystick.hold(bearing, min(max(chest.distance * CHEST_SECONDS_PER_METRE, low), high), run=False)
            return 'walk'
        joystick.steer(bearing, run=chest.distance > CHEST_RUN_METRES or not chest.distance)
        return 'walk'
