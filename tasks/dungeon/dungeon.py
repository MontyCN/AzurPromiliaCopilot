from alasio.base.scheduler.task_entry import alasio_task
from alasio.ext.cache import cached_property
from alasio.logger import logger

from assets.combat.prepare.asset import DIFFICULTY_LOCK
from assets.dungeon.page.asset import (
    DUNGEON_TAB_BOSS,
    DUNGEON_TAB_MATERIAL,
    DUNGEON_TAB_WEAPON,
)
from module.ocr.keyword import normalize
from module.ocr.ocr import Ocr
from module.ui.draggable_list import DragList
from module.ui.switch import Switch
from tasks.base.page import page_dungeon_daily, page_main, page_main_quest
from tasks.base.account import player_level_load
from tasks.battle_pass.keywords import BattlePassTask
from tasks.battle_pass.progress import BATTLE_PASS_LEVEL_MAX, BattlePassProgress
from tasks.combat.difficulty import DIFFICULTY_NAMES, CombatDifficulty, DifficultyBar
from tasks.combat.potion import StaminaPotion
from tasks.combat.stamina import CHEST_MULTI_MAX, STAMINA_MINUTES, STAMINA_TOTAL
from tasks.combat.team import CombatTeam
from tasks.combat.tiers import TierMemory
from tasks.dungeon.double_drop import (
    DEFAULT_DOUBLE_DROP_DAILY_CAP,
    detect_double_drop_badge,
    pick_double_drop_stage,
)
from tasks.dungeon.keywords import DailyDungeon, MainQuestStage
from tasks.dungeon.main_quest import MainQuest
from tasks.event.stage import EventStageRun
from tasks.grow.feed import grow_wanted, stage_drops
from tasks.planner.dungeon import DungeonPlanner
from tasks.weekly.keywords import WeeklyBoss

DUNGEON_TAB = Switch('DungeonTab', is_selector=True)
DUNGEON_TAB.add_state('DailyDungeonTab_1', DUNGEON_TAB_MATERIAL)
DUNGEON_TAB.add_state('DailyDungeonTab_2', DUNGEON_TAB_BOSS)
DUNGEON_TAB.add_state('DailyDungeonTab_3', DUNGEON_TAB_WEAPON)

# Difficulty bar of the detail panel, I of a 6-difficulty stage is at x=893, the bar
# is shorter for stages with fewer difficulties
DIFFICULTY_AREA = (850, 215, 1235, 258)
DIFFICULTY_PITCH = 55.6
DIFFICULTY_Y = 235
# Stage names on the capsule cards, the card list scrolls horizontally
OCR_DUNGEON_CARDS = (40, 385, 710, 525)
DUNGEON_CARD_LIST = DragList('DUNGEON_CARD_LIST', area=(40, 160, 710, 560), direction='right')
# Detail panel on the right of the catalog
OCR_DUNGEON_TITLE = (930, 150, 1140, 198)


# Weekly tasks of 游记 the weekly runs are for, and the counters of APC that stand in for an unreadable card
WEEKLY_TASK_COUNTERS = {
    'BattlePassTask_1001203': 'DungeonWeekWeapon',
    'BattlePassTask_1001204': 'DungeonWeekMaterial',
    'BattlePassTask_1001205': 'MainQuestWeek',
}


class Dungeon(EventStageRun, MainQuest, CombatDifficulty, CombatTeam, StaminaPotion, BattlePassProgress,
              DungeonPlanner):
    # Max chest claim multiplier for normal daily commission runs (weekly/main quest always keep 1x)
    dungeon_max_multiplier = CHEST_MULTI_MAX
    # Active double-drop event group IDs (from event_staminachestup.json). Nothing sets them yet: the tables have no
    # dates of the event, and dungeon_double_drop_detect() waits for a capture of its badge
    dungeon_double_drop_groups = ()
    dungeon_double_drop_cap = DEFAULT_DOUBLE_DROP_DAILY_CAP
    dungeon_double_drop_used = 0
    # False once a run gave what the data does not list (a main quest stage)
    dungeon_drops_known = True
    # The catalog showed the difficulty the growth plan wants locked
    _dungeon_locked = False
    # The commission selected last and its difficulty (1 is I), for combat_reopen()
    _dungeon_selected = None
    # Stamina of the claim of an event stage the next visit is for, 0 for none
    dungeon_event_cost = 0

    @cached_property
    def dungeon_drops(self):
        """
        set[str]: What the claims of this task gave that Grow spends, kinds of tasks/grow/feed.py KINDS
        """
        return set()

    def dungeon_chest_multiplier(self):
        """
        Returns:
            int: Desired max chest claim multiplier (1..3) for normal daily commission runs
        """
        value = getattr(self.config.Dungeon, 'ChestMultiplier', None)
        if value is None:
            value = self.dungeon_max_multiplier
        return max(1, min(int(value), CHEST_MULTI_MAX))

    def dungeon_double_drop_detect(self):
        """
        Scan the current dungeon catalog screenshot for a double-drop badge ('双倍' / '剩余次数').

        Pages:
            in: page_dungeon_daily

        Returns:
            DoubleDropBadge:
        """
        return detect_double_drop_badge(self.device.image)

    def dungeon_double_drop_pick(self, preferred_stage, available_stages=None):
        """
        Pick a double-drop priority stage if an event group is active and daily bonus attempts remain.
        Places `preferred_stage` first so the user's configured/planned stage wins when covered.

        Returns:
            DoubleDropPick | None:
        """
        if not self.dungeon_double_drop_groups:
            return None
        if available_stages is None:
            available_stages = [preferred_stage] + [
                d for d in DailyDungeon.all() if d != preferred_stage
            ]
        return pick_double_drop_stage(
            self.dungeon_double_drop_groups,
            available_stages,
            daily_used=self.dungeon_double_drop_used,
            daily_cap=self.dungeon_double_drop_cap,
        )

    def dungeon_double_drop_run(self, preferred_stage, reserve):
        """
        Prioritize an active double-drop stage up to its remaining daily bonus cap before normal farming.

        Returns:
            str | None: None when no double-drop run was needed or quota was met and normal farming continues;
                'stamina' / 'max' / 'lost' when the task should stop
        """
        pick = self.dungeon_double_drop_pick(preferred_stage)
        if pick is None:
            return None
        logger.hr(f'Dungeon double drop {pick.stage.cn}', level=1)
        logger.info(f'Double-drop event group {pick.group_id}: {pick.stage.cn}, {pick.remaining} bonus claims left')
        runs_before = self.config.DungeonRunsToday.Value
        result = self.dungeon_run(pick.stage, reserve, limit=pick.remaining)
        used = max(self.config.DungeonRunsToday.Value - runs_before, 0)
        self.dungeon_double_drop_used += used
        if result == 'limit':
            return None
        return result

    def dungeon_title(self):
        text = Ocr(OCR_DUNGEON_TITLE, name='DungeonTitle').ocr_single_line(self.device.image)
        return text.replace(' ', '')

    def dungeon_cards(self, dungeon):
        """
        Returns:
            dict[DailyDungeon, OcrResultButton]: Visible cards of the tab of `dungeon`
        """
        candidates = [d for d in DailyDungeon.all() if d.tab == dungeon.tab]
        results = Ocr(OCR_DUNGEON_CARDS, name='DungeonCards').matched_ocr(
            self.device.image, DailyDungeon, candidates=candidates)
        return {result.matched_keyword: result for result in results}

    def dungeon_stage_set(self, dungeon, skip_first_screenshot=True):
        """
        Args:
            dungeon (DailyDungeon):

        Pages:
            in: page_dungeon_daily
            out: page_dungeon_daily, stage selected
        """
        logger.hr('Dungeon stage set', level=2)
        DUNGEON_TAB.set(dungeon.tab_keyword.name, main=self)
        order = sorted([d for d in DailyDungeon.all() if d.tab == dungeon.tab], key=lambda d: d.sort)
        dragged = False
        # Stages on screen before the last drag: the same after it is the end of the list
        before = None
        for _ in self.loop(skip_first=skip_first_screenshot, timeout=40):
            if normalize(self.dungeon_title()) in dungeon.keywords():
                logger.info(f'Stage selected: {dungeon.cn}')
                if dragged:
                    # Drags that repeat on purpose, out of the record of clicks
                    self.device.click_record_clear()
                return True
            cards = self.dungeon_cards(dungeon)
            if dungeon in cards:
                self.click_interval(cards[dungeon].button, interval=2)
                continue
            if cards:
                if before is not None and set(cards) == before:
                    break
                before = set(cards)
                # Toward the target, the cards are in the order of the data
                visible = [order.index(d) for d in cards]
                dragged = True
                DUNGEON_CARD_LIST.drag(self, forward=order.index(dungeon) > max(visible))
        logger.warning(f'Stage {dungeon.cn} not selected')
        return False

    def dungeon_difficulty_bar(self, dungeon):
        """
        The bar has one slot per difficulty of the stage, the locked ones are at its right end
        """
        count = len(dungeon.difficulties)
        locks = [(lock.area[0] + lock.area[2]) / 2
                 for lock in self.match_multi(DIFFICULTY_LOCK, search=DIFFICULTY_AREA)]
        if locks:
            first = max(locks) - (count - 1) * DIFFICULTY_PITCH
        else:
            first = 893 + (6 - count) * 22
        return DifficultyBar('DungeonDifficulty', first=(int(round(first)), DIFFICULTY_Y),
                             pitch=DIFFICULTY_PITCH, count=count)

    @cached_property
    def dungeon_tiers(self):
        """
        Returns:
            TierMemory: Difficulties lost, see tasks/combat/tiers.py
        """
        return TierMemory(self.config)

    def dungeon_tier_cap(self, dungeon):
        """
        A difficulty the player chose (Dungeon.Difficulty) is tried again every day, 'highest' waits for a
        stronger team.

        Args:
            dungeon (DailyDungeon):

        Returns:
            int | None: The highest difficulty to try after the losses, 1 is I, 0 for none; None without one
        """
        conf = self.config.Dungeon
        if not conf.Fallback:
            return None
        return self.dungeon_tiers.cap(
            f'dungeon:{dungeon.id}', losses=conf.FallbackLosses, today=conf.Difficulty != 'highest')

    def dungeon_tier_result(self, dungeon, difficulty):
        """
        Remember how the last combat() of a stage ended. A difficulty is open once the one below was cleared.
        """
        key = f'dungeon:{dungeon.id}'
        self.dungeon_tiers.mark(key, difficulty - 1)
        self.dungeon_tiers.result(key, difficulty, self)

    def dungeon_difficulty_top(self, dungeon, difficulty):
        """
        Args:
            dungeon (DailyDungeon):
            difficulty (str): The configured one, 'highest' or I, II ... VI

        Returns:
            tuple[DifficultyBar, int]: The difficulty bar, and the slot of the configured difficulty on it,
                0 is the first slot, capped to the unlocked ones
        """
        bar, unlocked = self.difficulty_wait(lambda: self.dungeon_difficulty_bar(dungeon))
        if self.difficulty_stood:
            # The level the plan asks with: a newer one read elsewhere would hide that the lock may be gone since
            self.dungeon_tiers.mark_open(f'dungeon:{dungeon.id}', dungeon.difficulties[unlocked - 1],
                                         self.dungeon_plan_level or player_level_load(self.config))
        if difficulty == 'highest':
            index = unlocked - 1
        else:
            # Slot index of the bar, some stages start at II or IV
            wanted = DIFFICULTY_NAMES.index(difficulty) + 1
            available = [i for i, d in enumerate(dungeon.difficulties) if d <= wanted]
            if not available:
                logger.warning(f'{dungeon.cn} has no difficulty {difficulty}, '
                               f'use {DIFFICULTY_NAMES[dungeon.difficulties[0] - 1]}')
                available = [0]
            index = min(available[-1], unlocked - 1)
        return bar, max(index, 0)

    def dungeon_difficulty_set(self, dungeon, difficulty):
        """
        Args:
            dungeon (DailyDungeon):
            difficulty (str): 'highest' or I, II ... VI

        Returns:
            int: Difficulty selected, 1 is I
        """
        bar, index = self.dungeon_difficulty_top(dungeon, difficulty)
        selected = self.difficulty_set(bar, DIFFICULTY_NAMES[index])
        return dungeon.difficulties[DIFFICULTY_NAMES.index(selected)]

    def dungeon_fallback_stage(self, dungeon):
        """
        Returns:
            DailyDungeon | None: The stage to use once `dungeon` was lost on every difficulty today
        """
        conf = self.config.Dungeon
        if not conf.Fallback or conf.FallbackStage == 'none':
            return None
        if conf.FallbackStage == 'next':
            order = sorted([d for d in DailyDungeon.all() if d.tab == dungeon.tab], key=lambda d: d.sort)
            stage = order[(order.index(dungeon) + 1) % len(order)]
        else:
            stage = DailyDungeon.find(conf.FallbackStage)
        return None if stage == dungeon else stage

    def dungeon_stage_open(self, dungeon, difficulty):
        """
        Args:
            dungeon (DailyDungeon):
            difficulty (int): 1 is I

        Returns:
            bool: If the stage is selected on the catalog with that difficulty, not another one

        Pages:
            in: Any
            out: page_dungeon_daily
        """
        self.ui_ensure(page_dungeon_daily)
        return self.dungeon_stage_set(dungeon) and (
            self.dungeon_difficulty_set(dungeon, DIFFICULTY_NAMES[difficulty - 1]) == difficulty)

    def main_quest_reopen(self):
        return self.main_quest_stage_set(self.config.Dungeon.WeeklyMainQuest)

    def combat_reopen(self):
        if self.event_stage_running or self.main_quest_running:
            return super().combat_reopen()
        return self._dungeon_selected is not None and self.dungeon_stage_open(*self._dungeon_selected)

    def dungeon_select(self, dungeon):
        """
        Select the stage and the difficulty to fight: the configured ones, a lower difficulty where the team lost
        (dungeon_tier_cap), the fallback stage once every difficulty was lost.

        Args:
            dungeon (DailyDungeon): The configured stage

        Returns:
            tuple[DailyDungeon, int] | None: Stage and difficulty (1 is I) selected,
                None if nothing is left to try today, or the difficulty the growth plan wants is locked
                (_dungeon_locked)

        Pages:
            in: page_dungeon_daily
            out: page_dungeon_daily, stage and difficulty selected
        """
        conf = self.config.Dungeon
        for stage in (dungeon, self.dungeon_fallback_stage(dungeon)):
            if stage is None:
                break
            if not self.dungeon_stage_set(stage):
                logger.error(f'Stage {stage.cn} is not available, please choose another one')
                return None
            if stage != dungeon:
                logger.warning(f'{dungeon.cn} was lost on every difficulty, use {stage.cn}')
            # The growth plan may ask for a lower difficulty than the highest one, for what only that drops
            planned = getattr(self, '_dungeon_target_difficulty', None) if stage == dungeon else None
            bar, index = self.dungeon_difficulty_top(stage, planned or conf.Difficulty)
            if planned and stage.difficulties[index] < DIFFICULTY_NAMES.index(planned) + 1:
                # What the plan wants drops only there (12-23: 凋零的挽歌 IV asked, I open, a claim went to I)
                logger.info(f'{stage.cn} {planned} is locked, {DIFFICULTY_NAMES[stage.difficulties[index] - 1]} is '
                            f'the highest open one: ask the plan again')
                self._dungeon_locked = True
                return None
            cap = self.dungeon_tier_cap(stage)
            if cap is not None and stage.difficulties[index] > cap:
                logger.info(f'{stage.cn} {DIFFICULTY_NAMES[cap]} was lost and the team is not stronger yet')
                index = len([d for d in stage.difficulties if d <= cap]) - 1
            if index >= 0:
                selected = self.difficulty_set(bar, DIFFICULTY_NAMES[index])
                # The bar tells the slot: some stages start at II or IV
                selected = stage.difficulties[DIFFICULTY_NAMES.index(selected)]
                self._dungeon_selected = stage, selected
                return stage, selected
        logger.error(f'Lost the fights of {dungeon.cn} on every difficulty, try again tomorrow')
        return None

    def dungeon_prepare(self, dungeon, reserve):
        """
        Select the stage and difficulty to fight on the catalog. When a run is affordable, put the
        configured member on the field first: a commission starts with the character on the field
        in the world.

        Args:
            dungeon (DailyDungeon): The configured stage
            reserve (int): Stamina to keep

        Returns:
            tuple[DailyDungeon, int, int] | None: Stage, difficulty (1 is I) and the stamina of one claim,
                None if nothing is left to try today

        Pages:
            in: Any
            out: page_dungeon_daily, stage and difficulty selected
        """
        self.ui_ensure(page_dungeon_daily)
        selected = self.dungeon_select(dungeon)
        if selected is None:
            return None
        stage, difficulty = selected
        cost = self.dungeon_get_cost(stage, difficulty)
        self.combat_enemies = stage.stage(difficulty).enemy_elements
        slot = self.config.Dungeon.ActiveSlot
        if not slot:
            return stage, difficulty, cost
        stamina = self.stamina_get()
        if stamina is None or stamina < cost + reserve:
            return stage, difficulty, cost
        self.ui_ensure(page_main)
        self.team_active_set(slot)
        # The catalog keeps its selection, this only checks it again
        self.ui_ensure(page_dungeon_daily)
        selected = self.dungeon_select(dungeon)
        if selected is None:
            return None
        stage, difficulty = selected
        self.combat_enemies = stage.stage(difficulty).enemy_elements
        return stage, difficulty, cost

    def dungeon_week_counter(self, stage):
        """
        Returns:
            The weekly counter of the tab of a stage (DungeonWeekWeapon, DungeonWeekMaterial),
                None for 首领挑战 that no weekly task asks for
        """
        if stage.tab == 3:
            return self.config.DungeonWeekWeapon
        if stage.tab == 1:
            return self.config.DungeonWeekMaterial
        return None

    def dungeon_pass_full(self):
        """
        Returns:
            bool: If 游记 is at its last level: its weekly tasks give nothing but its experience
        """
        # Without the BattlePass task the level is not read again, it may be of a season that ended
        if not self.config.is_task_enabled('BattlePass') or self.config.BattlePassLevel.Value < BATTLE_PASS_LEVEL_MAX:
            return False
        logger.info(f'游记 is at level {BATTLE_PASS_LEVEL_MAX}, no runs for its weekly tasks')
        return True

    def dungeon_weekly_plan(self, dungeon):
        """
        Runs the weekly tasks of the battle pass still ask for (完成5次日常委托-武备获取 / -基础材料).
        The tab of the configured stage gets its runs from that stage.

        Args:
            dungeon (DailyDungeon): The configured stage

        Returns:
            list[tuple[DailyDungeon, int]]: Stage and runs to do this week, before the configured stage
        """
        conf = self.config.Dungeon
        plan = []
        if not conf.WeeklyRuns or self.dungeon_pass_full():
            return plan
        self.config.DungeonWeeklyLosses.update()
        if self.config.DungeonWeeklyLosses.Value:
            logger.info('A weekly run was lost today, the weekly runs wait for tomorrow')
            return plan
        for name in (conf.WeeklyWeapon, conf.WeeklyMaterial):
            if name == 'none':
                continue
            stage = DailyDungeon.find(name)
            if stage.tab == dungeon.tab:
                continue
            counter = self.dungeon_week_counter(stage)
            counter.update()
            need = conf.WeeklyRuns - counter.Value
            if need > 0:
                plan.append((stage, need))
        return plan

    def dungeon_weekly_run(self, stage, need, reserve):
        """
        Runs of a stage for the weekly tasks, at its highest difficulty the team wins. A lost fight goes on a difficulty
        lower; without Dungeon.Fallback, or with nothing lower left, the weekly runs wait for the next day
        (DungeonWeeklyLosses), the task runs several times a day.

        Returns:
            tuple[int, bool]: Runs claimed, and False if the stamina ran out before the runs were done
        """
        logger.hr(f'Dungeon weekly {stage.cn}', level=1)
        logger.info(f'{stage.cn}: {need} runs of the week left')
        cost = max(stage.stage(d).stamina for d in stage.difficulties)
        self.potion_run(need=cost + reserve)
        wanted, claimed = stage, 0
        while self.dungeon_tiers.fights_left('dungeon'):
            prepared = self.dungeon_prepare(wanted, reserve)
            if prepared is None:
                break
            stage, difficulty, cost = prepared
            if stage.tab != wanted.tab:
                # The fallback stage of another tab does not count for this weekly task
                break
            # Weekly battle pass tasks (BattlePassTask_1001203/1001204, condition 15010 DungeonMaterialDifNum):
            # keep multiplier=1 until live-verified whether multi-claim counts as N clears
            self.combat_chest_multiplier = 1
            self.combat(cost=cost, limit=need - claimed, reserve=reserve)
            self.dungeon_claimed_add(stage, difficulty)
            self.dungeon_tier_result(stage, difficulty)
            claimed += self.combat_claimed
            if not self.combat_defeated:
                return claimed, claimed >= need
            logger.warning(f'Lost the fight of {stage.cn} {DIFFICULTY_NAMES[difficulty - 1]}')
            if not self.config.Dungeon.Fallback:
                break
        logger.warning(f'{wanted.cn}: nothing left to try, the weekly runs wait for tomorrow')
        self.config.DungeonWeeklyLosses.add()
        return claimed, True

    def dungeon_main_quest_need(self):
        """
        Returns:
            int: Runs of the main quest the weekly task 完成5次主线委托 still asks for
        """
        conf = self.config.Dungeon
        if not conf.WeeklyRuns or conf.WeeklyMainQuest == 'none' or self.dungeon_pass_full():
            return 0
        self.config.DungeonWeeklyLosses.update()
        if self.config.DungeonWeeklyLosses.Value:
            return 0
        self.config.MainQuestWeek.update()
        return max(conf.WeeklyRuns - self.config.MainQuestWeek.Value, 0)

    def dungeon_main_quest_run(self, need, reserve):
        """
        Runs of the configured main quest stage, a stage the player cleared already.

        Returns:
            tuple[int, bool]: Runs claimed, and False if the stamina ran out before the runs were done

        Pages:
            in: Any
            out: page_main_quest
        """
        code = self.config.Dungeon.WeeklyMainQuest
        cost = MainQuestStage.find_code(code).stamina
        logger.hr(f'Main quest {code}', level=1)
        logger.info(f'Main quest {code}: {need} runs of the week left')
        self.potion_run(need=cost + reserve)
        if self.config.Dungeon.ActiveSlot:
            self.ui_ensure(page_main)
            self.team_active_set(self.config.Dungeon.ActiveSlot)
        self.ui_ensure(page_main_quest)
        stamina = self.stamina_get()
        if stamina is None or stamina < cost + reserve:
            logger.info(f'Stamina {stamina}, not enough for the main quest')
            return 0, False
        if not self.main_quest_stage_set(code):
            logger.error(f'Main quest {code} not found, please choose a stage you cleared')
            return 0, True
        self.main_quest_running = True
        self.combat_chest_multiplier = 1
        try:
            self.combat(cost=cost, limit=need, reserve=reserve)
        finally:
            self.main_quest_running = False
        if self.combat_claimed:
            # what a main quest stage gives again is not in the data: Grow is not ruled out for it
            self.dungeon_drops_known = False
            self.config.DungeonRunsToday.add(self.combat_claimed)
            self.config.MainQuestWeek.update()
            self.config.MainQuestWeek.add(self.combat_claimed)
        self.main_quest_leave()
        if self.combat_defeated:
            logger.warning(f'Lost the fight of main quest {code}, the weekly runs wait for tomorrow')
            self.config.DungeonWeeklyLosses.add()
            return self.combat_claimed, True
        return self.combat_claimed, self.combat_claimed >= need

    def dungeon_runs_left(self):
        """
        Returns:
            int | None: Runs left today under MaxRuns, None without a limit
        """
        if not self.config.Dungeon.MaxRuns:
            return None
        return self.config.Dungeon.MaxRuns - self.config.DungeonRunsToday.Value

    def dungeon_weekly_sync(self, dungeon):
        """
        Take the progress of the weekly tasks from 游记 when the counters say runs are left: the game counts the
        runs done by hand too (a coverage audit found 主线委托 4/5 there and 3 in APC). A card that cannot be read
        leaves its counter as it is.

        Pages:
            in: Any
            out: page_battle_pass if read
        """
        if not self.dungeon_main_quest_need() and not self.dungeon_weekly_plan(dungeon):
            return
        cards = self.battle_pass_progress('weekly')
        for name, counter_name in WEEKLY_TASK_COUNTERS.items():
            card = cards.get(BattlePassTask.find(name))
            if card is None:
                logger.warning(f'Battle pass card {name} not read, keep the counter {counter_name}')
                continue
            counter = getattr(self.config, counter_name)
            counter.update()
            value = card.total if card.done else card.current
            if counter.Value != value:
                logger.info(f'{counter_name}: {counter.Value} -> {value}, from 游记 ({card})')
                counter.set(value)

    def dungeon_weekly(self, dungeon, reserve):
        """
        The runs the weekly tasks of the battle pass still ask for, before the configured stage: the main quest
        first (the easiest), then the tabs of the daily commissions.

        Returns:
            bool: If the configured stage may run after them, False when the stamina or the max runs are used up
        """
        need = self.dungeon_main_quest_need()
        if need:
            left = self.dungeon_runs_left()
            claimed, enough = self.dungeon_main_quest_run(need if left is None else min(need, left), reserve)
            if not enough or left is not None and self.dungeon_runs_left() <= 0:
                return False
        for stage, need in self.dungeon_weekly_plan(dungeon):
            left = self.dungeon_runs_left()
            claimed, enough = self.dungeon_weekly_run(stage, need if left is None else min(need, left), reserve)
            if not enough or left is not None and self.dungeon_runs_left() <= 0:
                return False
        return True

    def dungeon_run(self, dungeon, reserve, limit=0):
        """
        Run the configured stage while the stamina and the potions last: a lower difficulty after FallbackLosses
        lost fights at one, the fallback stage once every difficulty was lost (dungeon_select).

        Args:
            dungeon (DailyDungeon):
            reserve (int): Stamina to keep
            limit (int): Claims of this stage to make at most, 0 for no limit

        Returns:
            str: 'stamina' when the stamina ran out, 'max' at the max runs of the day,
                'lost' when nothing is left to try today, 'limit' when the claims of `limit` are made,
                'locked' when the difficulty the growth plan wants is not open

        Pages:
            in: Any
            out: page_dungeon_daily
        """
        cost = max(dungeon.stage(d).stamina for d in dungeon.difficulties)
        claimed = 0
        # A lost fight spends nothing, the next try needs no look into the bag
        potion = True
        while 1:
            if not self.dungeon_tiers.fights_left('dungeon'):
                return 'lost'
            if potion:
                self.potion_run(need=cost + reserve)
            left = self.dungeon_runs_left()
            if left is not None and left <= 0:
                return 'max'
            if limit:
                left = limit - claimed if left is None else min(left, limit - claimed)
            prepared = self.dungeon_prepare(dungeon, reserve)
            if prepared is None:
                return 'locked' if self._dungeon_locked else 'lost'
            stage, difficulty, cost = prepared
            name = f'{stage.cn} {DIFFICULTY_NAMES[difficulty - 1]}'
            self.combat_chest_multiplier = self.dungeon_chest_multiplier()
            try:
                self.combat(cost=cost, limit=left or 0, reserve=reserve)
            finally:
                self.combat_chest_multiplier = 1
            self.dungeon_claimed_add(stage, difficulty)
            self.dungeon_tier_result(stage, difficulty)
            claimed += self.combat_claimed
            if self.combat_defeated:
                self.config.DungeonLossesToday.add()
                logger.warning(f'Lost the fight of {name}, {self.config.DungeonLossesToday.Value} lost today')
                if not self.config.Dungeon.Fallback:
                    logger.error(f'Lost the fight of {name}, the team is not strong enough, '
                                 f'please choose a lower difficulty')
                    return 'lost'
                potion = False
                continue
            potion = True
            if limit and claimed >= limit:
                return 'limit'
            if not self.combat_claimed or not self.dungeon_potion_left():
                return 'stamina'

    def dungeon_auto_run(self, reserve):
        """
        Dungeon.Stage = auto: the stage the growth plan lacks most, for the claims it stays that, then the next one,
        while the stamina lasts.

        Returns:
            str: As dungeon_run()
        """
        stage, runs = self.dungeon_auto_next()
        locked = set()
        while 1:
            self._dungeon_target_difficulty = getattr(self, 'dungeon_auto_difficulty', None)
            try:
                result = self.dungeon_run(stage, reserve, limit=runs)
            finally:
                target, self._dungeon_target_difficulty = self._dungeon_target_difficulty, None
                self._dungeon_locked = False
            if result == 'locked':
                # The page is known now, the plan does not ask for that difficulty again
                if (stage, target) in locked:
                    logger.warning(f'{stage.cn} {target} is asked again but locked, left out in this run')
                    self.dungeon_auto_skip.add((stage, DIFFICULTY_NAMES.index(target) + 1))
                locked.add((stage, target))
                stage, runs = self.dungeon_auto_next()
                continue
            if result != 'limit':
                return result
            # The claims of that stage are made, another one is worth a look only with the stamina for it
            self.ui_ensure(page_dungeon_daily)
            stamina = self.stamina_get()
            stage, runs = self.dungeon_auto_next()
            cost = min(stage.stage(d).stamina for d in stage.difficulties)
            if stamina is not None and stamina < cost + reserve and not self.dungeon_potion_left():
                return 'stamina'

    def dungeon_claimed_add(self, stage, difficulty):
        """
        Count the claims of the last combat(), in the growth plan too
        """
        if not self.combat_claimed:
            return
        self.dungeon_drops |= stage_drops(stage.stage(difficulty))
        self.dungeon_auto_claimed(stage, difficulty, self.combat_claimed)
        self.config.DungeonRunsToday.add(self.combat_claimed)
        counter = self.dungeon_week_counter(stage)
        if counter is not None:
            counter.update()
            counter.add(self.combat_claimed)

    def dungeon_get_cost(self, dungeon, difficulty):
        """
        Returns:
            int: Stamina of one claim, from the game data
        """
        cost = dungeon.stage(difficulty).stamina
        logger.attr('DungeonCost', cost)
        return cost

    def dungeon_weekly_reserve(self):
        """
        Keep the stamina of the weekly remnant while it still has claims this week,
        Weekly runs before Dungeon when both are due.

        Returns:
            int:
        """
        if not self.config.is_task_enabled('Weekly'):
            return 0
        self.config.WeeklyRemnant.update()
        if self.config.WeeklyRemnant.Value <= 0:
            return 0
        # Every boss costs the same
        boss = self.config.cross_get('Weekly', 'Weekly', 'Boss', default='auto')
        boss = WeeklyBoss.find('WeeklyBoss_1' if boss == 'auto' else boss)
        difficulty = self.config.cross_get('Weekly', 'Weekly', 'Difficulty', default='highest')
        # Weekly selects the highest unlocked stage up to the configured cap.
        # The unlocked bar is unavailable here. Reserve at most one claim.
        cap = len(DIFFICULTY_NAMES) if difficulty == 'highest' else DIFFICULTY_NAMES.index(difficulty) + 1
        return max((sum(amount for table, ident, amount in stage.cost if (table, ident) == ('currency', 3))
                    for stage in boss.stages if stage.difficulty <= cap), default=0)

    def dungeon_potion_left(self):
        """
        Returns:
            bool: If the settings may use another potion when the stamina ran out,
                from the counts of the last look into the bag
        """
        conf = self.config.StaminaPotion
        self.config.PotionUsedToday.update()
        if conf.DailyLimit > 0 and self.config.PotionUsedToday.Value >= conf.DailyLimit:
            return False
        if conf.Expiring == 'when_short' and self.config.PotionExpiring.Value > 0:
            return True
        if conf.Normal == 'when_short' and self.config.Potion.Value > conf.NormalReserve:
            return True
        return False

    def dungeon_batch_cost(self, cost):
        """
        Args:
            cost (int): Stamina of one claim

        Returns:
            int: Stamina worth the next visit: one chest claims up to Dungeon.ChestMultiplier times, so one fight for
                that many claims
        """
        if self.dungeon_event_cost:
            # The bonus claims of an event are per claim and end with the day
            return cost
        times = self.dungeon_chest_multiplier()
        left = self.dungeon_runs_left()
        if left is not None:
            times = max(min(times, left), 1)
        return cost * times

    def dungeon_stamina_delay(self, stamina, cost, reserve):
        """
        Wait until the next visit is affordable, or the daily reset if sooner.
        """
        if stamina is None:
            stamina = 0
        # Never more than the stamina that regenerates
        batch = max(min(self.dungeon_batch_cost(cost), STAMINA_TOTAL - reserve), cost)
        need = cost + reserve - stamina
        if need > 0:
            need = batch + reserve - stamina
        if need <= 0:
            # Enough stamina but no run, the counter or the chest was misread, retry soon
            logger.warning(f'Stamina {stamina} is enough for a run but none was done, retry later')
            self.config.task_delay(minute=30)
            return
        minute = need * STAMINA_MINUTES
        logger.info(f'Stamina {stamina}, next run needs {batch + reserve}, wait {minute} min')
        self.config.task_delay(minute=minute, server_update=True)

    def dungeon_stage_run(self, dungeon, reserve):
        """
        What is left of the stamina after the bonus claims and the weekly runs.

        Args:
            dungeon (DailyDungeon): The configured stage

        Returns:
            str: As dungeon_run()
        """
        if self.config.Dungeon.EventStage == 'all':
            self.dungeon_event_cost = self.event_stage_run(reserve, every=True)
            if self.dungeon_event_cost:
                return 'stamina'
        result = self.dungeon_double_drop_run(dungeon, reserve)
        if result is not None:
            return result
        if self.dungeon_is_auto():
            return self.dungeon_auto_run(reserve)
        return self.dungeon_run(dungeon, reserve)

    @alasio_task('Dungeon')
    def run(self):
        self.config.DungeonRunsToday.update()
        self.config.DungeonLossesToday.update()
        if self.dungeon_is_auto():
            # The stage the growth plan lacks most now; the weekly runs of its tab and the wait are counted with it
            dungeon, _ = self.dungeon_auto_next()
        else:
            dungeon = DailyDungeon.find(self.config.Dungeon.Stage)
        logger.attr('DungeonStage', dungeon.cn)
        left = self.dungeon_runs_left()
        if left is not None and left <= 0:
            logger.info('Reached the max runs of today')
            self.config.task_delay(server_update=True)
            return

        self.combat_leftover()
        reserve = self.config.Dungeon.StaminaReserve + self.dungeon_weekly_reserve()
        runs = self.config.DungeonRunsToday.Value
        result = 'stamina'
        # The bonus claims of an event end with the day, the weekly runs have the whole week
        self.dungeon_event_cost = self.event_stage_run(reserve)
        if not self.dungeon_event_cost:
            self.dungeon_weekly_sync(dungeon)
            if self.dungeon_weekly(dungeon, reserve):
                result = self.dungeon_stage_run(dungeon, reserve)
        if self.event_claimed or self.config.DungeonRunsToday.Value > runs:
            self.combat_call_quests()
            # Grow only for what it ran short of, not after every run (12-22: four 6-min runs in two hours)
            if grow_wanted(self.config, self.dungeon_drops if self.dungeon_drops_known else None):
                self.config.task_call('Grow', force_call=False)
        left = self.dungeon_runs_left()
        if result == 'lost' or left is not None and left <= 0:
            self.config.task_delay(server_update=True)
            return
        self.ui_ensure(page_dungeon_daily)
        stamina = self.stamina_get()
        cost = self.dungeon_event_cost or max(dungeon.stage(d).stamina for d in dungeon.difficulties)
        self.dungeon_stamina_delay(stamina, cost=cost, reserve=reserve)
