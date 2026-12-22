"""
Dungeon.Stage = auto: the daily commissions farm what the growth plan lacks (tasks/planner/farm.py). The Dungeon task
asks dungeon_auto_next() for the stage and its claims, runs them, and counts its claims into the plan with
dungeon_auto_claimed() so the next pick of the day knows what came in; the Planner reads the account again the next day.
"""
from alasio.logger import logger

from tasks.dungeon.keywords import DailyDungeon
from tasks.planner.farm import ROMAN, daily_sources, farm_next, need_reason, source_of
from tasks.planner.model import item_text, plan_load, plan_save

AUTO = 'auto'
# The stage when the plan lacks nothing a stage gives, or there is no plan yet (Planner off or not run): 银光闪闪,
# 尤尼 is what every part of the growth spends
AUTO_IDLE = 'DailyDungeon_101'


class DungeonPlanner:
    dungeon_auto_difficulty = None

    def dungeon_is_auto(self):
        return self.config.Dungeon.Stage == AUTO

    def dungeon_auto_next(self):
        """
        Returns:
            tuple[DailyDungeon, int]: The stage the plan lacks most and how many claims it stays that, 0 for as many
                as the stamina allows (the stage of AUTO_IDLE when the plan lacks nothing)
        """
        plan = plan_load(self.config)
        if plan is None:
            self.dungeon_auto_difficulty = None
            logger.warning('No growth plan yet (task Planner), farm the stage of no plan')
            return DailyDungeon.find(AUTO_IDLE), 0
        sources = daily_sources(plan.player_level, self.config.Dungeon.Difficulty, cap=self.dungeon_tier_cap)
        found = farm_next(sources, plan.needs, stamina=10 ** 6)
        if found is None:
            self.dungeon_auto_difficulty = None
            short = {item_text(item): n for item, n in plan.shortfall().items()}
            logger.info(f'[DungeonPlan] nothing a stage gives is short ({short}), '
                        f'farm {DailyDungeon.find(AUTO_IDLE).cn}')
            return DailyDungeon.find(AUTO_IDLE), 0
        source, runs, first = found
        self.dungeon_auto_difficulty = ROMAN[source.difficulty - 1]
        logger.info(f'[DungeonPlan] {need_reason(source, first)}; {runs} claims')
        return source.stage, runs

    def dungeon_auto_claimed(self, stage, difficulty, claims):
        """
        Count claims of a stage into the plan.

        Args:
            stage (DailyDungeon):
            difficulty (int): 1 is I
            claims (int):
        """
        if not claims:
            return
        plan = plan_load(self.config)
        if plan is None:
            return
        source = source_of(stage, difficulty)
        for item, amount in source.drops:
            plan.take(item, amount * claims)
        plan_save(self.config, plan)
        logger.info(f'[DungeonPlan] {claims} claims of {source.text} counted into the plan')
