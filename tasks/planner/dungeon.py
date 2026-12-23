"""
Dungeon.Stage = auto: the daily commissions farm what the growth plan lacks (tasks/planner/farm.py). The Dungeon task
asks dungeon_auto_next() for the stage and its claims, runs them, and counts its claims into the plan with
dungeon_auto_claimed() so the next pick of the day knows what came in; the Planner reads the account again the next day.
"""
from alasio.ext.cache import cached_property
from alasio.logger import logger

from tasks.dungeon.keywords import DailyDungeon
from tasks.planner.farm import ROMAN, daily_sources, farm_next, need_reason, source_of, stage_opened
from tasks.planner.model import item_text, plan_load, plan_save

AUTO = 'auto'
# The stage when the plan lacks nothing a stage gives, or there is no plan yet (Planner off or not run): 银光闪闪,
# 尤尼 is what every part of the growth spends
AUTO_IDLE = 'DailyDungeon_101'


class DungeonPlanner:
    dungeon_auto_difficulty = None
    # 星识等级 of the growth plan
    dungeon_plan_level = 0

    @cached_property
    def dungeon_auto_skip(self):
        """
        Returns:
            set[tuple[DailyDungeon, int]]: Difficulties to fight that the page never opened in this run
        """
        return set()

    def dungeon_clear_opens(self, stage):
        """
        Returns:
            bool: If a clear of the highest open difficulty of a stage can open the next one
        """
        return self.dungeon_tiers.clear_opens(f'dungeon:{stage.id}')

    def dungeon_open(self, stage):
        """
        Returns:
            int | None: The highest difficulty of a stage its page showed open, None if it has to be looked at
        """
        return stage_opened(self.dungeon_tiers, stage, self.dungeon_plan_level)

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
        self.dungeon_plan_level = plan.player_level
        sources = daily_sources(plan.player_level, self.config.Dungeon.Difficulty, cap=self.dungeon_tier_cap,
                                top=self.dungeon_open, way=self.dungeon_clear_opens)
        sources = [source for source in sources if (source.stage, source.fight) not in self.dungeon_auto_skip]
        found = farm_next(sources, plan.needs, stamina=10 ** 6)
        if found is None:
            self.dungeon_auto_difficulty = None
            short = {item_text(item): n for item, n in plan.shortfall().items()}
            logger.info(f'[DungeonPlan] nothing a stage gives is short ({short}), '
                        f'farm {DailyDungeon.find(AUTO_IDLE).cn}')
            return DailyDungeon.find(AUTO_IDLE), 0
        source, runs, first = found
        self.dungeon_auto_difficulty = ROMAN[source.fight - 1]
        if source.through:
            # One clear opens the next difficulty, then the plan is asked again
            runs = 1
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
