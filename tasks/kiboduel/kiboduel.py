import math

from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import getnow
from alasio.logger import logger

from assets.kiboduel.asset import (
    DUEL_DEFEAT, DUEL_EDIT, DUEL_FORFEIT_CHECK, DUEL_GUIDE_DRAG, DUEL_GUIDE_NEXT, DUEL_GUIDE_REPLACE, DUEL_PAUSE,
    DUEL_VICTORY)
from tasks.base.page import page_duel_editor, page_duel_prep
from tasks.daily.calls import quests_call
from tasks.kiboduel.duel import KiboDuelUI
from tasks.kiboduel.keywords import DuelStage_1001
from tasks.kiboduel.plan import blocked_duelists, choose_stage, stage_of
from tasks.kiboduel.record import DuelRecord
from tasks.map.world.world import World

# 燎焰, a duelist of 新芽山谷 a short walk from the landing 狼嚎平原·星脉节点: his first challenge (kibo_duel 1001)
# can always be taken again, the duel the quotas are taken part in when no challenge is left
FORFEIT_DUELIST = DuelStage_1001
# Taking part is what the quests count, a given up duel counts (seen live): 参与1次 (daily), 参与3次 (weekly,
# activity and battle pass)
WEEKLY_RESET = 'weekday1-04:00'
# Where to stand to talk to a duelist, (dx, dz) metres from his place: standing inside him shows no row
# (拉拉卡, live 12-17), 1.7 m off him does; the position read from the minimap can be a metre or two off
# (赤牙 in 夏露露村): a ring of 2.5 m around him, and of 4.5 m for one who strolls about (尼多 around his boat)
def ring(radius):
    return tuple((round(radius * math.cos(a * math.pi / 4), 1), round(radius * math.sin(a * math.pi / 4), 1))
                 for a in range(8))


TALK_SPOTS = ((-1.2, -1.2), (1.2, 1.2)) + ring(2.5)
WANDER_SPOTS = ring(4.5)
# Where the duel map shows a duelist is trusted when it is this close to one of his places in the data
# (阿拿 stands 12 m from his nearest one; a misread glow lands far off)
LOCATE_RANGE = 30.
# Seconds a duel lesson may take (its guide holds the duel for minutes)
LESSON_TIMEOUT = 600
# Why a duelist is not challenged now (plan.blocked_duelists)
BLOCKED_TEXT = {
    'lost': 'lost to with this deck, tried again with a stronger one or after a week, or beat him by hand',
    'away': 'not reached, looked for again on a later day, or beat him by hand',
    'unknown': 'no place known for him, beat him by hand',
    '': 'not challenged in this run',
}
# Challenges at most in one run, each is a walk and a duel of up to 5 minutes
CHALLENGES_PER_RUN = 8


def duels_needed(daily, weekly, days_left):
    """
    Args:
        daily (int): Duels the daily target still misses
        weekly (int): Duels the weekly target still misses
        days_left (int): Daily runs left in the week after today's

    Returns:
        int: Duels to take part in today: one a day reaches the weekly target on the days left,
            more only when the week is short of days
    """
    return max(daily, weekly - days_left, 0)


class KiboDuel(KiboDuelUI, World):
    def duel_need(self):
        """
        Returns:
            int: Duels to take part in now
        """
        self.config.KiboDuelToday.update()
        self.config.KiboDuelWeek.update()
        today = self.config.KiboDuelToday.Value
        week = self.config.KiboDuelWeek.Value
        daily = max(self.config.KiboDuel.DailyTarget - today, 0)
        weekly = max(self.config.KiboDuel.WeeklyTarget - week, 0)
        # Daily runs left in the week after today's
        left = (self.config.servertime.get_next_update(WEEKLY_RESET) - getnow()).days
        need = duels_needed(daily, weekly, left)
        logger.attr('KiboDuel', f'today {today}, week {week}, days left {left}, need {need}')
        return need

    def duel_joined(self):
        with self.config.batch_set():
            self.config.KiboDuelToday.add()
            self.config.KiboDuelWeek.add()

    def duel_leftover(self):
        """
        A duel, its dialog or its result left on screen by an interrupted run: give it up and leave,
        like combat_leftover(). Other tasks leave it through the popup handling and the page graph.

        Returns:
            bool: If a duel was left over, it was taken part in
        """
        self.device.screenshot()
        if not (self.appear(DUEL_PAUSE) or self.appear(DUEL_FORFEIT_CHECK) or self.appear(DUEL_DEFEAT)
                or self.appear(DUEL_VICTORY)):
            return False
        logger.hr('Duel leftover', level=2)
        if self.appear(DUEL_GUIDE_DRAG) or self.appear(DUEL_GUIDE_NEXT) or self.appear(DUEL_GUIDE_REPLACE):
            # A duel lesson held by its guide takes no pause (JP 12-18: the pause tapped until too many clicks):
            # its guide is followed and the lesson played to its end
            logger.info('Duel lesson left running: play it')
            self.duel_play(timeout=LESSON_TIMEOUT, lesson=True)
        elif not (self.appear(DUEL_DEFEAT) or self.appear(DUEL_VICTORY)):
            self.duel_forfeit()
        self.duel_exit()
        return True

    def duel_reach(self, stage, located=None):
        """
        Walk to a duelist and open his prep page.

        Args:
            stage (DuelStage):
            located (tuple[float, float]): Where the duel map shows him, tried before his places in the data

        Returns:
            bool: If the prep page is open

        Pages:
            in: Any
            out: page_duel_prep
        """
        if self.ui_page_appear(page_duel_prep) or self.ui_page_appear(page_duel_editor):
            return True
        places = [(p, stage.wanders) for p in stage.positions]
        if located is not None and min(math.dist(located, p) for p in stage.positions) < LOCATE_RANGE:
            # Read off the map a few metres off at times (the player's glow next to his): the wide ring too
            places.insert(0, (located, True))
        for (x, z), wide in places:
            missed = 0
            for dx, dz in TALK_SPOTS + (WANDER_SPOTS if wide else ()):
                # A spot in a wall or on a ledge is not reached, the next one may be
                if not self.world_goto(stage.plane, (x + dx, z + dz), threshold=0.6, height=stage.height):
                    missed += 1
                    if missed >= 3:
                        logger.warning(f'Duelist {stage.cn}: no spot reached around ({x}, {z})')
                        break
                    continue
                if self.duel_talk(stage, timeout=5, chase=wide and (dx, dz) == TALK_SPOTS[0]):
                    return True
        logger.warning(f'Duelist {stage.cn} not found')
        return False

    def duel_once(self):
        """
        Go to the duelist, take part in one duel and give it up.

        Returns:
            bool: If a duel was taken part in

        Pages:
            in: Any
            out: page_main
        """
        if not self.duel_reach(FORFEIT_DUELIST):
            return False
        if not self.duel_start():
            return False
        if not self.duel_forfeit():
            return False
        self.duel_exit()
        return True

    def duel_challenge(self, stage, record, located=None):
        """
        Duel a duelist to win: on a defeat the same duel again right away from the defeat page, until the stage
        is parked (DuelRecord: lost twice with this deck).

        Args:
            stage (DuelStage):
            record (DuelRecord):
            located (tuple[float, float]): Where the duel map shows him

        Returns:
            tuple[str, int]: 'victory', 'defeat' or 'failed' (not reached, not started), and the duels taken part in

        Pages:
            in: Any
            out: page_main
        """
        logger.hr(f'Duel challenge {stage.cn} {stage.difficulty} Lv.{stage.recommend_level}', level=1)
        if not self.duel_reach(stage, located):
            record.absent(stage)
            self.ui_goto_main()
            return 'failed', 0
        record.reached(stage)
        if not self.duel_start():
            self.ui_goto_main()
            return 'failed', 0
        joined = 0
        while 1:
            result = self.duel_play()
            joined += 1
            self.duel_joined()
            record.deck(sum(self.duel_deck))
            if result == 'victory':
                record.won(stage)
                break
            record.lost(stage, sum(self.duel_deck))
            if not result or record.parked(stage) or not self.duel_retry():
                result = result or 'failed'
                break
        logger.attr('DuelChallenge', f'{stage.cn}: {result} after {joined} duels')
        self.duel_exit()
        return result, joined

    def duel_challenges(self):
        """
        Beat the duelists of the region levels one after the other, the easiest first (tasks/kiboduel/plan.py).

        Returns:
            int: Duels taken part in

        Pages:
            in: Any
            out: page_main
        """
        record = DuelRecord.for_config(self.config)
        joined = 0
        # Duelists not found or whose duel did not start, left for the next run
        skip = set()
        for _ in range(CHALLENGES_PER_RUN):
            if not self.duel_map_open():
                break
            tier, rows = self.duel_map_read()
            if self.duel_map_panel_close():
                self.duel_region_claim()
            elif not self.duel_map_open():
                break
            stage = choose_stage(rows, tier, record, skip=skip)
            located = None
            if stage is not None:
                index = [stage_of(name, tier) for name, _ in rows].index(stage)
                located = self.duel_map_locate(index)
            self.duel_map_leave()
            if stage is None:
                logger.info('No duel challenge left to win now')
                self.duel_blocked_report(rows, tier, record)
                break
            result, count = self.duel_challenge(stage, record, located)
            joined += count
            if result == 'failed':
                skip.add(stage.id)
        return joined

    def duel_blocked_report(self, rows, tier, record):
        """
        Name the duelists who hold the region level up: the next level opens with the wins over all of them, the
        player can beat one by hand.

        Args:
            rows (list[tuple[str, bool]]): (name, beaten) of the duel map list
            tier (int): Region level of the list
            record (DuelRecord):
        """
        blocked = blocked_duelists(rows, tier, record)
        record.blocked_set([name for name, _ in blocked])
        for name, reason in blocked:
            stage = stage_of(name, tier)
            place = f'{stage.position[0]:.0f}, {stage.position[1]:.0f}' if stage is not None and stage.plane else '?'
            logger.warning(f'Duelist {name} ({place}) holds the region level up: {BLOCKED_TEXT[reason]}')

    def duel_lessons(self, record):
        """
        Play the 4 duel lessons of 入门训练 (奇波对决训练): the guide takes the duel through its first minute, then it
        is a duel against a weak opponent with a full trial deck. The chest of the tab is claimed after (5 秘虹晶 a
        lesson). Which lesson is started, and when one that was not cleared is tried again, is up to
        DuelRecord.lesson_next(): two of them crashed the cloud game at the same step each time (12-17). Once every
        lesson is cleared and claimed it is noted and the tab never looked at again.

        Args:
            record (DuelRecord):

        Pages:
            in: Any
            out: page_main
        """
        logger.hr('Duel lessons', level=1)
        while 1:
            if not self.lesson_tab():
                logger.warning('Duel lessons not found')
                break
            left = self.lesson_read()
            name = record.lesson_next([card.name for card in left])
            if name is None:
                self.lesson_claim()
                if not left:
                    logger.info('Duel lessons all cleared')
                    record.lessons_done()
                else:
                    for card in left:
                        days = math.ceil(record.lesson_wait(card.name) / 86400)
                        logger.info(f'Duel lesson {card.name} not cleared after {record.lesson_tries[card.name]} '
                                    f'starts, tried again {f"in {days} days" if days else "on a later day"}')
                break
            card = next(card for card in left if card.name == name)
            record.lesson_start(card.name)
            logger.info(f'Duel lesson {card.name}, try {record.lesson_tries[card.name]}')
            # Each lesson is minutes of one page
            self.device.stuck_record_clear()
            for _ in self.loop(timeout=20):
                if self.appear(DUEL_EDIT):
                    break
                if self.click_interval(card, interval=3):
                    continue
            if not self.duel_start():
                break
            result = self.duel_play(timeout=LESSON_TIMEOUT, lesson=True)
            logger.attr('DuelLesson', f'{card.name}: {result}')
            self.duel_exit()
        self.ui_goto_main()

    @alasio_task('KiboDuel')
    def run(self):
        done = 0
        if self.duel_leftover():
            done += 1
            self.duel_joined()
        if self.config.KiboDuel.Challenge:
            done += self.duel_challenges()
        need = self.duel_need()
        forfeits = 0
        while forfeits < need:
            if self.duel_leftover():
                pass
            elif not self.duel_once():
                break
            forfeits += 1
            self.duel_joined()
        done += forfeits
        if self.config.KiboDuel.Challenge:
            # After the duels of the day: a lesson may crash the game
            record = DuelRecord.for_config(self.config)
            if not record.lessons:
                self.duel_lessons(record)
        logger.attr('KiboDuelDone', done)
        self.ui_goto_main()
        if done:
            quests_call(self.config)
        if forfeits >= need:
            self.config.task_delay(server_update=True)
        else:
            # The duelist was not reached or the duel did not start, try again later today
            self.config.task_delay(minute=60, server_update=True)
