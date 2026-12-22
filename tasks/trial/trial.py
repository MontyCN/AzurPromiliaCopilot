"""
WorldTrial: 群星的试炼, the side quests (长路余音) that open the map levels (tasks/trial/level.py).

The trials ·一 … ·五 (quests 400201-400205; ·六 has no steps in this client) open at 星识 25, 50, 60, 70, 75, each
after the one before (Quest.level, Quest.condition). A trial is one step, 完成群星的试炼: a dungeon (DungeonClear in the
quest graph, its place in the world: ·一 / ·二 in 新芽山谷, ·三 … ·五 in 弗利斯城邦) entered from the row 进入试炼 at
it. The row of ·二 only showed while its quest was tracked (live 12-18), so the quest is tracked first (quest log,
长路余音, 追踪目标).

Inside (live 12-18, ·一 Lv.50 wolves, ·二 Lv.60, the team of 源千代 74 / 兰香子 70 / 星临者 70 won both without anyone
down in time for the 90 s goal): 前往调查 to the place, 击败敌人波次 0/3 (two waves came), then 使用传送阵，继续前进
with the banner N秒后自动退出 at the top: won. The 传送阵's row 退出副本, or the door at the top left, asks
确定退出副本?. No auto battle, no stamina, no chest: the fight is by hand through ObjectiveFight, step by step.

Finishing a trial puts the maps at the level it opened by itself (·一: 新芽山谷 II, ·二: III). WorldTrial writes the
level each map should be at afterwards before it starts (Level100000 / Level101000: the level it had before, or a
level chosen), and puts it there after the trial, also after a crash (MapLevelRecord, the restart puts it back).
"""
from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.combat.finish.asset import DEFEAT_CHECK
from assets.story.quest.asset import QUEST_TRACK_TARGET
from assets.trial.asset import TRIAL_AUTO_EXIT
from module.base.lang import game_lang
from module.ocr.keyword import normalize
from module.ocr.ocr import Ocr
from module.ui.draggable_list import DragList
from tasks.abyss.abyss import game_day
from tasks.base.page import page_quest
from tasks.combat.combat import Combat
from tasks.combat.objective import ObjectiveFight
from tasks.grow.character import GrowCharacter
from tasks.map.interact import WorldInteract
from tasks.map.keywords import WorldInteraction_136
from tasks.map.world.world import World
from tasks.story.journal import QUEST_TAB
from tasks.story.keywords import Quest, QuestStep
from tasks.story.objective import objective_goal, step_objectives
from tasks.trial.level import MAP_LEVELS, NUMERALS, MapLevel, MapLevelRecord, level_name

# The quests of 群星的试炼 in their order
TRIALS = (400201, 400202, 400203, 400204, 400205, 400206)
# The side quests of 长路余音, names and maps in a column on the left
OCR_SIDE_QUESTS = Ocr((80, 88, 400, 570), name='OCR_SIDE_QUESTS')
SIDE_QUEST_LIST = DragList('SIDE_QUEST_LIST', area=(40, 85, 405, 565))
# Seconds without a new step before a trial is left, a step lasts 20-60 s
TRIAL_STALL = 180
# Metres from the trial's place that bring its row
TRIAL_ARRIVE = 2


def trial_quests():
    """
    Returns:
        list[Quest]: The trials of this client in their order, the ones with a step
    """
    out = []
    for ident in TRIALS:
        quest = Quest.find(ident)
        if quest is None or not quest.steps:
            break
        out.append(quest)
    return out


def trial_goal(quest):
    """
    Returns:
        StoryGoal | None: The place of the trial's dungeon, from its quest graph
    """
    step = QuestStep.find(quest.steps[0])
    objectives = step_objectives(quest, step)
    if not objectives and quest.graph is not None:
        # The graph of ·二 names the step of ·一 (40020101) on its dungeon, the step of its own is in no node
        objectives = [o for node in quest.graph.nodes for o in node.objectives if o.kind == 'DungeonClear']
    for objective in objectives:
        goal = objective_goal(objective)
        if goal is not None:
            return goal
    return None


class TrialFight(ObjectiveFight, Combat):
    # No chest, no auto battle, nothing to claim
    combat_auto_exists = False
    combat_manual_reason = '群星的试炼: fought by hand, step by step'
    combat_stall = TRIAL_STALL

    def combat_manual_reset(self):
        super().combat_manual_reset()
        self.objective_reset()

    def objective_update(self):
        before = self.objective
        objective = super().objective_update()
        if objective is not None and not objective.same(before):
            # A step done is progress, damage or not: the walks deal none
            self.combat_progress_reset()
        return objective

    def combat_execute_end(self):
        """
        Returns:
            bool | None: True once the trial is won (N秒后自动退出, every goal done), False on a lost one
        """
        if self.appear(TRIAL_AUTO_EXIT):
            return True
        if self.appear(DEFEAT_CHECK):
            return False
        return None

    def trial_leave(self, skip_first_screenshot=True):
        """
        Out of a trial won: the door at the top left, 确认 on 确定退出副本? (the 传送阵 asks the same).

        Pages:
            in: the dungeon HUD with N秒后自动退出
            out: page_main
        """
        logger.hr('Trial leave', level=2)
        for _ in self.loop(skip_first=skip_first_screenshot, timeout=90):
            # End
            if self.is_in_main():
                break
            # The only question in a trial won: 确定退出副本?
            if self.appear_then_click(POPUP_CONFIRM, interval=2):
                continue
            if self.appear_then_click(self.combat_exit_button(), interval=4):
                continue
            # The loading out of the dungeon, and the guide of the first trial on the world HUD
            if self.ui_additional():
                continue


class WorldTrial(TrialFight, World, MapLevel, WorldInteract, GrowCharacter):
    def combat_leftover(self, skip_first_screenshot=True):
        """
        A trial left on screen (a crash in it): fought to its end and left.

        Returns:
            bool: If a trial was handled
        """
        if not skip_first_screenshot or not self.device.has_cached_screenshot():
            self.device.screenshot()
        if not self.is_combat_executing() and not self.appear(DEFEAT_CHECK):
            return False
        logger.hr('Trial leftover', level=1)
        if self.combat_execute() is True:
            self.trial_leave()
        else:
            self.combat_defeat_exit()
        return True

    def trial_track(self, quest):
        """
        Track a quest of 长路余音.

        Returns:
            bool: If tracked, False if the quest is not in the list (done, or not open)

        Pages:
            in: Any
            out: page_main
        """
        logger.hr(f'Track {quest.cn}', level=2)
        self.ui_ensure(page_quest)
        QUEST_TAB.set('side', main=self)
        name = normalize(quest.text(game_lang()))

        def find():
            for result in OCR_SIDE_QUESTS.detect_and_ocr(self.device.image):
                if normalize(result.ocr_text) == name:
                    return result.button
            return None

        SIDE_QUEST_LIST.drag_to_start(self)
        row = SIDE_QUEST_LIST.insight(self, find)
        if row is None:
            logger.info(f'{quest.cn} is not in the quest log')
            self.ui_goto_main()
            return False
        self.device.click(row)
        # The quest's panel comes in on the right, then 追踪目标 opens the big map at it; a quest tracked already
        # shows 取消追踪 instead, nothing to tap
        shown = Timer(1.5, count=3).start()
        clicked = False
        for _ in self.loop(timeout=15):
            if clicked and not self.ui_page_appear(page_quest):
                break
            if not shown.reached():
                continue
            if self.appear_then_click(QUEST_TRACK_TARGET, interval=3):
                clicked = True
                continue
            if not clicked:
                logger.info(f'{quest.cn} is tracked already')
                break
        self.ui_goto_main()
        return True

    def trial_enter(self):
        """
        Tap 进入试炼 at the trial's place and wait for the dungeon.

        Returns:
            bool: If in the dungeon

        Pages:
            in: page_main, at the place
            out: the dungeon HUD
        """
        logger.hr('Trial enter', level=2)
        appear = Timer(8, count=10).start()
        for _ in self.loop(timeout=60):
            if self.is_combat_executing():
                return True
            if self.is_in_main():
                row = self.interact_row(WorldInteraction_136)
                if row is not None:
                    self.click_interval(row, interval=5)
                    appear.reset()
                elif appear.reached():
                    logger.warning('No row 进入试炼 here')
                    return False
                continue
            if self.handle_combat_popup():
                continue
        return False

    def trial_play(self, quest):
        """
        Returns:
            str: 'won', 'lost', 'absent' (not in the quest log: done), 'failed' (not reached or not entered)
        """
        logger.hr(f'Trial {quest.cn}', level=1)
        goal = trial_goal(quest)
        if goal is None:
            logger.warning(f'{quest.cn}: no place in the data')
            return 'failed'
        if not self.trial_track(quest):
            return 'absent'
        self.trial_levels_note()
        if not self.world_goto(goal.plane, goal.position, threshold=TRIAL_ARRIVE, height=goal.height):
            logger.warning(f'{quest.cn}: not reached')
            return 'failed'
        if not self.trial_enter():
            return 'failed'
        win = self.combat_execute() is True
        if win:
            self.trial_leave()
            logger.info(f'{quest.cn} won')
            return 'won'
        self.combat_defeat_exit()
        logger.warning(f'{quest.cn} lost')
        return 'lost'

    def trial_levels_note(self):
        """
        Write down the level each map goes back to after the trial: the level of the config, or the one it has now.
        """
        record = MapLevelRecord(self.config)
        for plane in MAP_LEVELS:
            wanted = getattr(self.config.WorldTrial, f'Level{plane}', 'before')
            if wanted == 'before':
                level = self.map_level_get(plane)
                if not level:
                    continue
            elif wanted in NUMERALS:
                level = NUMERALS.index(wanted)
            else:
                continue
            logger.info(f'Map {plane} goes to level {level_name(level)} after the trial')
            record.set(plane, level)

    def trial_absent(self, index):
        """
        A trial the quest log does not list is done, or its row was missed once: believed when a second day agrees.

        Returns:
            bool: If it was not listed on an earlier day either
        """
        known, _, day = self.config.WorldTrial.Absent.partition(':')
        today = game_day()
        if known == str(index) and day != today:
            self.config.WorldTrial.Absent = ''
            return True
        logger.info(f'Trial {index} not in the quest log, looked for again tomorrow')
        self.config.WorldTrial.Absent = f'{index}:{today}'
        return False

    @alasio_task('WorldTrial')
    def run(self):
        self.combat_leftover()
        self.map_level_restore()
        quests = trial_quests()
        done = self.config.WorldTrial.Done
        star = 0
        for index, quest in enumerate(quests, start=1):
            if index <= done:
                continue
            if not star:
                star = self.player_level_get()
            if quest.level > star:
                logger.info(f'{quest.cn} opens at 星识 {quest.level}, now {star}')
                break
            result = self.trial_play(quest)
            self.ui_goto_main()
            self.map_level_restore()
            if result == 'absent' and not self.trial_absent(index):
                break
            if result in ('won', 'absent'):
                done = index
                self.config.WorldTrial.Done = done
                continue
            break
        logger.attr('WorldTrialDone', done)
        self.config.task_delay(server_update=True)
