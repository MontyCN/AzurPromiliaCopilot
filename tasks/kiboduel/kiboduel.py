import math

from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import Timer, getnow
from alasio.logger import logger

from assets.kiboduel.asset import (
    DUEL_DEFEAT, DUEL_EDIT, DUEL_FORFEIT_CHECK, DUEL_GUIDE_DRAG, DUEL_GUIDE_NEXT, DUEL_GUIDE_REPLACE, DUEL_PAUSE,
    DUEL_VICTORY)
from module.base.lang import game_lang
from tasks.base.page import page_duel_editor, page_duel_prep
from tasks.daily.calls import quests_call
from tasks.kiboduel.duel import MAP_AREAS, KiboDuelUI
from tasks.kiboduel.keywords import DuelStage_1001
from tasks.kiboduel.plan import blocked_duelists, choose_stage, gate_quests, stage_of
from tasks.kiboduel.record import DuelRecord
from tasks.map.control.waypoint import Waypoint
from tasks.map.keywords import MapPlane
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
# Stage id -> (x, y, z) on the way up to a duelist who stands above other ground, walked one by one. 赫露娅 stands on
# the plaza of a wooden bridge at y 161.8, the ground below it is at 157.5: the plan cuts the corner of the ramp, which
# is 3 m wide at its foot, and the walk goes on underneath (12-17 and 12-22). These are the middle of the ramp
APPROACH = {
    1019: ((302.0, 151.3, -462.0), (303.6, 154.0, -470.5), (305.4, 156.8, -479.0), (307.8, 159.0, -486.0),
           (309.8, 161.2, -492.0), (311.0, 162.0, -496.5)),
}
APPROACH_THRESHOLD = 0.9
# A spot belongs to the level of a duelist if there is ground this close to his height, metres
LEVEL_RANGE = 2.
# Seconds to look for a duelist from the first spot reached on, the ride to him not counted. 莱拉伊 was looked for on 18
# spots around each of her places for 16 minutes (12-23)
SEARCH_SECONDS = 300
# Duelists missed one after the other before the challenges of a run end
MISSED_PER_RUN = 2
# Seconds a duel lesson may take (its guide holds the duel for minutes)
LESSON_TIMEOUT = 600
# Why a duelist is not challenged now (plan.blocked_duelists)
BLOCKED_TEXT = {
    'lost': 'lost to with this deck, tried again with a stronger one or after a week, or beat him by hand',
    'away': 'not reached, looked for again on a later day, or beat him by hand',
    'unknown': 'no place known for him, beat him by hand',
    '': 'not challenged in this run',
}
# KiboDuel.Area -> the areas of the duel map challenged first. 夏露露村 has duelists of 新芽山谷 on a map of its own
AREA_FIRST = {'floris': ('floris',), 'sprout': ('sprout', 'village')}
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


def area_order(first, shown):
    """
    Args:
        first (str): KiboDuel.Area
        shown (str): Area the duel map opened on, '' if not known

    Returns:
        list[str]: Areas to look for a duelist in, one after the other: only the one shown if it is not known
    """
    if not shown:
        return ['']
    return list(dict.fromkeys((*AREA_FIRST.get(first, ()), shown, *MAP_AREAS)))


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
        if stage.id in APPROACH:
            # The map shows him metres off, over other ground
            if not self.duel_approach(stage):
                logger.warning(f'Duelist {stage.cn}: the way up was not walked')
                return False
        elif located is not None and min(math.dist(located, p) for p in stage.positions) < LOCATE_RANGE:
            # Read off the map a few metres off at times (the player's glow next to his): the wide ring too
            places.insert(0, (located, True))
        search = Timer(SEARCH_SECONDS)
        for (x, z), wide in places:
            missed = 0
            for dx, dz in self.duel_spots(stage, (x, z), TALK_SPOTS + (WANDER_SPOTS if wide else ())):
                if search.started() and search.reached():
                    logger.warning(f'Duelist {stage.cn} not found in {SEARCH_SECONDS}s')
                    return False
                # A spot in a wall or on a ledge is not reached, the next one may be
                if not self.world_goto(stage.plane, (x + dx, z + dz), threshold=0.6, height=stage.height):
                    missed += 1
                    if missed >= 3:
                        logger.warning(f'Duelist {stage.cn}: no spot reached around ({x}, {z})')
                        break
                    continue
                if not search.started():
                    search.start()
                if self.duel_talk(stage, timeout=5, chase=wide and (dx, dz) == TALK_SPOTS[0]):
                    return True
        logger.warning(f'Duelist {stage.cn} not found')
        return False

    def duel_approach(self, stage):
        """
        Walk the last way to a duelist above other ground on foot, along points in its middle. From a landing: which
        level she stands on is not known close by, from below the plans run her against the posts of the bridge.

        Returns:
            bool: If every point was reached
        """
        (x, y, z), *way = APPROACH[stage.id]
        landing = self.teleport_nearest(MapPlane.find(stage.plane), (x, z))
        if landing is None or not self.teleport(landing):
            return False
        # The way to the foot is a few minutes long: a walk that was held up goes on from where it stopped, once
        for _ in range(2):
            if self.world_goto(stage.plane, (x, z), threshold=APPROACH_THRESHOLD, height=y):
                break
        else:
            return False
        results = self.goto(*[Waypoint((x, z), threshold=APPROACH_THRESHOLD, height=y).walk() for x, y, z in way])
        return results == ['arrive'] * len(way)

    def duel_spots(self, stage, place, offsets):
        """
        The offsets around a place without the spots that only have ground at another height than the duelist's: beside
        a bridge a spot lies on the ground below it, nobody is to be talked to there. All of them if none is left.

        Returns:
            list[tuple[float, float]]:
        """
        mesh = getattr(self.nav_walk(stage.plane), 'mesh', None)
        if mesh is None or stage.id not in APPROACH:
            return list(offsets)
        spots = []
        for dx, dz in offsets:
            spot = (place[0] + dx, place[1] + dz)
            levels = [float(mesh.height(tri, spot)) for tri in mesh.candidates(spot) if mesh.contains(tri, spot)]
            if not levels or min(abs(y - stage.height) for y in levels) <= LEVEL_RANGE:
                spots.append((dx, dz))
        return spots or list(offsets)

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
        Beat the duelists of the region levels one after the other, the easiest of an area first
        (tasks/kiboduel/plan.py). The area is the player's choice (KiboDuel.Area) or the one the duel map opens on,
        the other ones are looked at when it has nobody left to beat.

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
        missed = 0
        for _ in range(CHALLENGES_PER_RUN):
            if not self.duel_map_open():
                break
            if not self.duel_map_panel_close() and not self.duel_map_open():
                break
            stage, located, looked = self.duel_pick(record, skip)
            self.duel_map_leave()
            if stage is None:
                logger.info('No duel challenge left to win now')
                self.duel_blocked_report(looked, record)
                break
            result, count = self.duel_challenge(stage, record, located)
            joined += count
            if result != 'failed':
                missed = 0
                continue
            skip.add(stage.id)
            missed += 1
            if missed >= MISSED_PER_RUN:
                logger.info(f'{missed} duelists in a row not challenged, the next ones wait for the next run')
                break
        return joined

    def duel_pick(self, record, skip=()):
        """
        The next duelist to challenge, looked for area by area; the region rewards of an area looked at are claimed.

        Args:
            record (DuelRecord):
            skip (Iterable[int]): Stage ids left out

        Returns:
            tuple[DuelStage | None, tuple[float, float] | None, list]: The stage, where the map shows the duelist,
                and (tier, rows) of the areas looked at

        Pages:
            in: page_duel_map
            out: page_duel_map
        """
        looked = []
        shown = ''
        # The emblem comes in after the panel of a duelist is closed
        for _ in self.loop(timeout=3):
            shown = self.duel_map_area()
            if shown:
                break
        for area in area_order(self.config.KiboDuel.Area, shown):
            if area and area != self.duel_map_area() and not self.duel_map_area_goto(area):
                continue
            tier, rows = self.duel_map_read(area)
            looked.append((tier, rows))
            self.duel_region_claim()
            stage = choose_stage(rows, tier, record, skip=skip)
            if stage is not None:
                index = [stage_of(name, tier) for name, _ in rows].index(stage)
                return stage, self.duel_map_locate(index), looked
        return None, None, looked

    def duel_blocked_report(self, looked, record):
        """
        Name what holds the region levels up: the next level opens with the wins over all duelists of the one before,
        the player can beat one by hand; after some levels it also takes a side quest.

        Args:
            looked (list[tuple[int, list[tuple[str, bool]]]]): (tier, rows) of each duel map list
            record (DuelRecord):
        """
        names = []
        quests = []
        for tier, rows in looked:
            for name, reason in blocked_duelists(rows, tier, record):
                names.append(name)
                stage = stage_of(name, tier)
                place = '?'
                if stage is not None and stage.plane:
                    place = f'{stage.position[0]:.0f}, {stage.position[1]:.0f}'
                logger.warning(f'Duelist {name} ({place}) holds the region level up: {BLOCKED_TEXT[reason]}')
        for gate in gate_quests(looked):
            quest = gate.quest_jp if game_lang() == 'jp' else gate.quest_cn
            quests.append(quest)
            logger.warning(f'{gate.cn}: every duelist is beaten, the next level opens with the side quest {quest}')
        record.blocked_set(names, quests)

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
