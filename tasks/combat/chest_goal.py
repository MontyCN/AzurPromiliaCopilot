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
from functools import cached_property

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.combat.objective.asset import INTERACT_DUNGEON_ROW
from assets.combat.state.asset import COMBAT_CHEST_GOAL
from tasks.chest.indicator import chest_indicators
from tasks.combat.indicator_walk import IndicatorWalk
from tasks.combat.state import WALK_SPIRAL, CombatState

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
# Seconds without an indicator on screen before looking for it
CHEST_SEEK = 2


class CombatChestGoal(CombatState):
    _chest_goal_looks = 0
    _chest_goal_seen = None
    _chest_goal_timer = None
    _chest_seek = None
    _chest_seeks = 0
    # Since the goal line itself was read
    _chest_line = None

    @cached_property
    def _chest_walk(self):
        return IndicatorWalk(self, 'chest')

    def combat_chest_reset(self):
        self._chest_goal_looks = 0
        self._chest_goal_seen = None
        self._chest_goal_timer = None
        self._chest_walk.reset()
        self._chest_seek = None
        self._chest_seeks = 0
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

        self._chest_walk.look()
        chest = next(iter(chest_indicators(self)), None)
        if self.appear(INTERACT_DUNGEON_ROW) and (chest is None or chest.distance <= CHEST_ROW_METRES):
            joystick.release()
            # 12-23: the HUD was still there 2.9 s after the tap. A second one before the popup is up goes to a reward
            # in it and opens its card
            if self.appear_then_click(INTERACT_DUNGEON_ROW, interval=5):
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
                self._chest_walk.unsettle()
                self._chest_seek.reset()
            return 'seek'
        self._chest_seek.reset()
        if self._chest_goal_seen is not None and self._chest_line is not None and not self._chest_line.reached():
            # The indicator tells it as well as the goal line, which a bright scene hides now and then
            self._chest_goal_seen.reset()
        logger.attr('ChestGoal', f'{chest}{" held" if self._chest_walk.is_held(chest) else ""}')
        self._chest_walk.step(chest)
        return 'walk'
