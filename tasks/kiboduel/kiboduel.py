import math

from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import Timer, getnow
from alasio.logger import logger

from assets.kiboduel.asset import (
    DUEL_DEFEAT, DUEL_EDIT, DUEL_FORFEIT_CHECK, DUEL_PAUSE,
    DUEL_ROW, DUEL_VICTORY)
from module.base.lang import game_lang
from module.exception import SCHEDULER_ERRORS
from tasks.base.page import page_duel_editor, page_duel_prep
from tasks.daily.calls import quests_call
from tasks.kiboduel.duel import CHASE_WAIT, MAP_AREAS, ROW_OPEN
from tasks.kiboduel.keywords import DuelArea, DuelStage, DuelStage_1001
from tasks.kiboduel.master import MASTER_AFTER_DUEL, MASTER_ROWS, DuelMaster, master_of, quest_names
from tasks.kiboduel.plan import (
    blocked_duelists, choose_stage, gate_final, gate_quests, gates_opened, stage_of, walker_points, walker_round)
from tasks.kiboduel.record import DuelRecord
from tasks.login.login import Login
from tasks.map.control.waypoint import Waypoint
from tasks.map.keywords import MapPlane
from tasks.story.side_journal import quests_listed

# 燎焰, a duelist of 新芽山谷 a short walk from the landing 狼嚎平原·星脉节点: his first challenge (kibo_duel 1001)
# can always be taken again, the duel the quotas are taken part in when no challenge is left
FORFEIT_DUELIST = DuelStage_1001
# Taking part is what the quests count, a given up duel counts (seen live): 参与1次 (daily), 参与3次 (weekly,
# activity and battle pass)
WEEKLY_RESET = 'weekday1-04:00'
# A duelist is walked up to until his row shows, it reaches 3 m (world_interact 34) and wants the character to face
# him: the walk to his place ends short of it, facing it (standing inside him shows no row, 拉拉卡 live 12-17)
TALK_THRESHOLD = 1.6


def ring(radius):
    return tuple((round(radius * math.cos(a * math.pi / 4), 1), round(radius * math.sin(a * math.pi / 4), 1))
                 for a in range(8))


# Where to look on from when he is not there, (dx, dz) metres from his place: the position read from the minimap can
# be a metre or two off (赤牙 in 夏露露村)
TALK_SPOTS = ((-1.2, -1.2), (1.2, 1.2)) + ring(2.5)
# Where the duel map shows a duelist is tried first when it is more than the first off all of his places in the data
# (his mark lies up to 3 m off them) and less than the second (a misread glow lands far off)
LOCATE_OFF = 5.
LOCATE_RANGE = 30.
# Seconds to look for him at a spot
SPOT_LOOK = 3
# Seconds to look for him where his row was seen
SEEN_LOOK = 10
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
# spots around each of her places for 16 minutes (12-23), she stood at none of them
SEARCH_SECONDS = 300
# Duels against one duelist in a visit
DUELS_PER_VISIT = 3
# Duelists of a region missed one after the other before the run leaves the region: the next one may stand in better
# places (弗利斯 Ⅰ starts with one who walks, those of 新芽山谷 Ⅳ stand still)
MISSED_PER_AREA = 2
# Seconds a duel lesson may take (its guide holds the duel for minutes)
LESSON_TIMEOUT = 600
# Why a duelist is not challenged now (plan.blocked_duelists)
BLOCKED_TEXT = {
    'lost': 'lost to with this deck, tried again with a stronger one or after a week, or beat him by hand',
    'away': 'not reached, looked for again on a later day, or beat him by hand',
    'unknown': 'no place known for him, beat him by hand',
}
# Why a side quest is left to the player (DuelRecord.left)
LEFT_TEXT = {
    'unstarted': 'not in the quest log, it is not started yet',
    'other': 'an earlier quest with the same row is still open, that one first',
    'stage': 'his row opens another duel of his, the one of the quest is to be played by hand',
    'choice': 'its dialogue has a choice for the player, play it by hand',
    'unknown': 'a page came up that is not known, play it by hand',
    'over': 'not in the quest log, no duelists come after this level: played already, or not started yet',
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


class KiboDuel(DuelMaster):
    # The duelist walked to, whose row ends the walk, if it did, where the character was then (None if not known), and
    # the pause after the row of another one was read
    duel_target = None
    duel_seen = False
    duel_seen_at = None
    # If his row showed at the last place visited, on the way there or while standing there
    duel_spotted = False
    duel_other = Timer(1)
    # Started at the first spot reached
    duel_search = Timer(SEARCH_SECONDS)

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
        if self.is_duel_guide():
            # A duel lesson held by its guide takes no pause (JP 12-18: the pause tapped until too many clicks):
            # its guide is followed and the lesson played to its end
            logger.info('Duel lesson left running: play it')
            result = self.duel_play(timeout=LESSON_TIMEOUT, lesson=True)
            self.duel_lesson_leave(result)
            # One left by a restart is no duel taken part in
            return result in ('victory', 'defeat')
        if not (self.appear(DUEL_DEFEAT) or self.appear(DUEL_VICTORY)):
            self.duel_forfeit()
        self.duel_exit()
        return True

    def nav_interrupts(self):
        return super().nav_interrupts() + ([self.is_duelist_near] if self.duel_target is not None else [])

    def is_duelist_near(self):
        """
        Ends the walk to a duelist as soon as his row shows, checked on every frame: a look is a few ms unless the row
        of a duelist is there, another one's is read once a second.

        Returns:
            bool:
        """
        if not self.duel_other.reached() or not self.match_multi(DUEL_ROW, search=None):
            return False
        if self.duel_rows(self.duel_target):
            self.duel_seen, self.duel_seen_at = True, self.minimap.position
            return True
        self.duel_other.reset()
        return False

    def duel_walk(self, stage, position, height, threshold):
        """
        Args:
            stage (DuelStage):
            position (tuple[float, float]):
            height (float): None if not known
            threshold (float):

        Returns:
            bool: If the character stands there, or his row showed on the way (`duel_seen`)
        """
        self.duel_target, self.duel_other = stage, Timer(1)
        self.duel_seen, self.duel_seen_at = False, None
        try:
            arrived = self.world_goto(stage.plane, position, threshold=threshold, height=height)
        finally:
            self.duel_target = None
        return arrived or self.duel_seen

    def duel_visit(self, stage, position, height, threshold=TALK_THRESHOLD, timeout=SPOT_LOOK):
        """
        Look for a duelist at a place, and longer where his row was seen if the character ran on past it.

        Returns:
            bool | None: If the prep page is open, None if the place was not reached
        """
        self.duel_spotted = self.duel_row_seen = False
        walked = self.duel_walk(stage, position, height, threshold)
        self.duel_spotted = self.duel_seen
        if not walked:
            return None
        if not self.duel_search.started():
            self.duel_search.start()
        if self.duel_talk(stage, timeout=timeout, gait=stage.gait, limit=self.duel_search_left()):
            return True
        self.duel_spotted = self.duel_seen or self.duel_row_seen
        # Seen while standing there and gone: he walked away, to one of his other places
        if self.duel_seen_at is None or self.duel_row_seen:
            return False
        logger.info(f'Duelist {stage.cn}: back to where his row was seen')
        return self.duel_walk(stage, self.duel_seen_at, None, 1.) and self.duel_talk(
            stage, timeout=max(timeout, SEEN_LOOK), gait=stage.gait, limit=self.duel_search_left())

    def duel_search_over(self, stage):
        if self.duel_search.started() and self.duel_search.reached():
            logger.warning(f'Duelist {stage.cn} not found in {SEARCH_SECONDS}s')
            return True
        return False

    def duel_search_left(self):
        """
        Returns:
            float: Seconds the talk at a place reached may take: what is left of the search, a tap on his row has the
                time to open the prep page
        """
        return max(SEARCH_SECONDS - self.duel_search.current_time(), ROW_OPEN)

    def duel_reach(self, stage, located=None):
        """
        Walk to a duelist and open his prep page.

        Args:
            stage (DuelStage):
            located (tuple[float, float]): Where the duel map shows him, for one who stands still: tried first if it
                is none of his places in the data

        Returns:
            bool: If the prep page is open

        Pages:
            in: Any
            out: page_duel_prep
        """
        if self.ui_page_appear(page_duel_prep) or self.ui_page_appear(page_duel_editor):
            return True
        self.duel_search = Timer(SEARCH_SECONDS)
        if stage.gait == 'walk':
            found = self.duel_reach_walker(stage)
        elif stage.gait == 'run':
            found = self.duel_reach_runner(stage)
        else:
            found = self.duel_reach_standing(stage, located)
        if not found:
            logger.warning(f'Duelist {stage.cn} not found')
        return found

    def duel_reach_walker(self, stage):
        """
        One who goes from point to point (莱拉伊, 蒂莫, 巴纳比, 奥利弗): wait at one of them until he comes by, the way
        between two of them may take longer than his round (莱拉伊 12-23).
        """
        points = walker_points(stage, self.nav_walk(stage.plane))
        again = []
        for position, height in points:
            if self.duel_search_over(stage):
                return False
            if self.duel_visit(stage, position, height, timeout=walker_round(stage)):
                return True
            if self.duel_spotted:
                again.append((position, height))
        # Where his row was seen he comes by again: 巴纳比 was gone after one tap at the first point and not at the
        # second in 90 s, 3 min of the search were left (CN 12-24)
        for position, height in again:
            if self.duel_search_over(stage):
                return False
            logger.info(f'Duelist {stage.cn}: back to the point where his row was seen')
            if self.duel_visit(stage, position, height, timeout=walker_round(stage)):
                return True
        return False

    def duel_reach_runner(self, stage):
        """
        One who runs along a path (阿拿): stand on it and wait for him to come by, on the far side after that.
        """
        for index in dict.fromkeys((0, len(stage.positions) // 2)):
            if self.duel_search_over(stage):
                break
            if self.duel_visit(stage, stage.positions[index], stage.heights[index], timeout=CHASE_WAIT):
                return True
        return False

    def duel_reach_standing(self, stage, located=None):
        places = list(zip(stage.positions, stage.heights))
        offsets, first, others = ((0., 0.), *TALK_SPOTS), TALK_THRESHOLD, 1.
        if stage.id in APPROACH:
            # The map shows him metres off, over other ground
            if not self.duel_approach(stage):
                logger.warning(f'Duelist {stage.cn}: the way up was not walked')
                return False
            offsets, first, others = TALK_SPOTS, 0.6, 0.6
        elif located is not None:
            places.sort(key=lambda place: math.dist(place[0], located))
            if LOCATE_OFF < math.dist(places[0][0], located) < LOCATE_RANGE:
                places.insert(0, (located, None))
        for (x, z), height in places:
            missed = 0
            for dx, dz in self.duel_spots(stage, (x, z), offsets):
                if self.duel_search_over(stage):
                    return False
                # A spot in a wall or on a ledge is not reached, the next one may be
                found = self.duel_visit(stage, (x + dx, z + dz), height,
                                        first if (dx, dz) == offsets[0] else others)
                if found:
                    return True
                missed += found is None
                if missed >= 3:
                    logger.warning(f'Duelist {stage.cn}: no spot reached around ({x}, {z})')
                    break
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
        result, joined = self.duel_fight(stage, record)
        logger.attr('DuelChallenge', f'{stage.cn}: {result} after {joined} duels')
        self.duel_exit()
        return result, joined

    def duel_fight(self, stage, record):
        """
        Play a duel that has started, and on a defeat the same one again until its stage is parked.

        Args:
            stage (DuelStage | int):
            record (DuelRecord):

        Returns:
            tuple[str, int]: 'victory', 'defeat' or 'failed' (no result in time), and the duels taken part in

        Pages:
            in: DUEL_FIRST, or the duel
            out: DUEL_VICTORY or DUEL_DEFEAT
        """
        joined = 0
        result = 'failed'
        for _ in range(DUELS_PER_VISIT):
            result = self.duel_play()
            joined += 1
            self.duel_joined()
            record.deck(sum(self.duel_deck))
            if result == 'victory':
                record.won(stage)
                break
            record.lost(stage, sum(self.duel_deck))
            # Not parked for ever with a deck that was not read, its power is 0
            if not result or record.parked(stage) or joined >= DUELS_PER_VISIT or not self.duel_retry():
                result = result or 'failed'
                break
        return result, joined

    def duel_master(self, master, record):
        """
        Play the side quest that opens the next region level: the row the master shows tells how far it is.

        Args:
            master (Master):
            record (DuelRecord):

        Returns:
            tuple[bool, int]: If the quest is done (talked to him to the end, and the quest is gone from the log), and
                the duels taken part in

        Pages:
            in: Any
            out: page_main
        """
        logger.hr(f'Duel master {master.cn}', level=1)
        # Of the visit before
        self.track_end()
        if self.track_note().name is not None:
            logger.warning(f'{master.cn}: not visited, the side quest tracked before is still to be put back')
            return False, 0
        tracked = self.journal_tracked()
        # Another quest with the same row has to be ruled out, too: the whole list
        listed = self.journal_read(() if master.others else master.names)
        if listed is None:
            self.ui_goto_main()
            return False, 0
        reason = 'other' if quests_listed(listed, master.others) else '' if quests_listed(listed, master.names) \
            else 'over' if master.final else 'unstarted'
        if reason:
            logger.warning(f'{master.cn}: {LEFT_TEXT[reason]}')
            record.left_to_player(master.stage, reason)
            self.ui_goto_main()
            return False, 0
        if record.left.get(master.stage, [0, ''])[1] in ('unstarted', 'other', 'over'):
            # It is there now
            record.reached(master.stage)
        if tracked is None:
            logger.warning(f'{master.cn}: not visited, the side quest tracked now could not be put back after it')
            self.ui_goto_main()
            return False, 0
        try:
            if not self.track_begin(tracked, master.names):
                logger.warning(f'{master.cn}: not visited, it was not tracked')
                self.track_end()
                self.ui_goto_main()
                return False, 0
            result = self.duel_master_visit(master, record)
        except SCHEDULER_ERRORS:
            # The page is what the scheduler looks at and saves: nothing is touched, the next run puts the quest back
            raise
        except Exception:
            self.track_end_after_error()
            raise
        self.track_end()
        return result

    def duel_master_visit(self, master, record):
        """
        duel_master() once his quest is known to be open and is tracked.

        Pages:
            in: Any
            out: page_main
        """
        before = record.left.get(master.stage)
        joined = 0
        talked = won = pending = again = False
        self.master_skipped = self.master_won = False
        kind = self.duel_master_reach(master)
        if self.master_skip_take():
            self.master_skip_log(master)
        if kind:
            record.reached(master.stage)
        elif not self.master_left:
            logger.warning(f'{master.cn}: no row of the quest at ({master.position[0]:.0f}, {master.position[1]:.0f})')
            record.absent(master.stage)
        for _ in range(MASTER_ROWS):
            if not kind:
                break
            talked = False
            page = self.master_tap(master, kind)
            if self.master_skip_take():
                if kind != 'talk':
                    self.master_skip_log(master)
                elif won or page == 'prep':
                    self.master_skip_log(master, master.last if won else master.first)
                else:
                    # The next row tells which talk it was
                    pending = True
            if page == 'prep':
                if self.master_other_stage(master):
                    logger.warning(f'{master.cn}: {LEFT_TEXT["stage"]}')
                    record.left_to_player(master.stage, 'stage', before=before)
                    break
                if not self.duel_start():
                    break
                result, count = self.duel_fight(master.stage, record)
                joined += count
                if result != 'victory':
                    self.duel_exit()
                    break
                won = self.master_won = True
                kind = self.master_row_wait(master, MASTER_AFTER_DUEL)
                if self.master_skip_take():
                    self.master_skip_log(master)
            elif page:
                talked = True
                # A talk of two dialogues may show the world between them
                own = len(master.last if won else master.first) > 1
                kind = self.master_row_wait(master, own=own)
                if self.master_skip_take():
                    if own:
                        pending = pending or not won
                    else:
                        self.master_skip_log(master)
                if pending and kind == 'duel':
                    self.master_skip_log(master, master.first)
                    pending = False
            elif not again and not self.master_left:
                # The row went at the tap and nothing opened (live 12-23, a minute later it did): up to him once more
                again = True
                kind = self.duel_master_reach(master)
            else:
                break
        if self.master_left:
            if pending:
                self.master_skip_log(master, master.first, master.last)
            # Going back to the world HUD would press SKIP or answer the page: a restart leaves the step as it was
            logger.warning(f'{master.cn}: {LEFT_TEXT[self.master_left]}')
            record.left_to_player(master.stage, self.master_left, before=before)
            Login(self.config, device=self.device).app_restart()
            return False, joined
        done = False
        if talked:
            listed = self.journal_read()
            done = listed is not None and not quests_listed(listed, master.names)
        if done and master.final:
            # The duel map does not go on: it would name him again
            record.left_to_player(master.stage, 'over')
        if pending:
            self.master_skip_log(master, *([master.last] if done else [master.first, master.last]))
        logger.attr('DuelMaster', f'{master.cn}: {"done" if done else "not done"} after {joined} duels')
        self.ui_goto_main()
        return done, joined

    def duel_master_reach(self, master):
        """
        Returns:
            str: 'talk' or 'duel', the row of the quest he shows, '' if he was not found or the visit ends
        """
        self.master_left = ''
        self.duel_search = Timer(SEARCH_SECONDS)
        x, z = master.position
        missed = 0
        for dx, dz in ((0., 0.), *TALK_SPOTS):
            if missed >= 3 or self.duel_search_over(master):
                break
            if not self.world_goto(master.plane, (x + dx, z + dz), threshold=1. if dx or dz else TALK_THRESHOLD,
                                   height=master.height):
                missed += 1
                continue
            if not self.duel_search.started():
                self.duel_search.start()
            kind = self.master_row_wait(master)
            if kind or self.master_left:
                return kind
        return ''

    def duel_master_next(self, looked, record, skip=()):
        """
        Args:
            looked (list[tuple[int, list[tuple[str, bool]]]]): (tier, rows) of each duel map list
            record (DuelRecord):
            skip (Iterable[int]): kibo_duel ids left out

        Returns:
            Master | None: The master whose quest opens a level and who is not waiting for a stronger deck
        """
        for gate in gate_quests(looked):
            master = master_of(gate)
            if master is not None and master.stage not in skip and not record.parked(master.stage) \
                    and not record.away(master.stage):
                return master
        return None

    def duel_challenges(self):
        """
        Beat the duelists of the region levels one after the other, the easiest of an area first
        (tasks/kiboduel/plan.py). The area is the player's choice (KiboDuel.Area) or the one the duel map opens on,
        the other ones are looked at when it has nobody left to beat and no quest to play that opens its next level, or
        when MISSED_PER_AREA of its duelists in a row were not challenged.

        Returns:
            int: Duels taken part in

        Pages:
            in: Any
            out: page_main
        """
        record = DuelRecord.for_config(self.config)
        joined = 0
        # Duelists not found or whose duel did not start, left for the next run, and the masters visited
        skip = set()
        missed = {}
        for _ in range(CHALLENGES_PER_RUN):
            if not self.duel_map_open():
                break
            if not self.duel_map_panel_close() and not self.duel_map_open():
                break
            stage, located, looked = self.duel_pick(record, skip)
            self.duel_map_leave()
            if stage is None:
                master = self.duel_master_next(looked, record, skip)
                if master is not None:
                    # Once a run; the duel map tells after it if the level opened
                    skip.add(master.stage)
                    joined += self.duel_master(master, record)[1]
                    continue
                logger.info('No duel challenge left to win now')
                self.duel_final_look(looked, record)
                self.duel_blocked_report(looked, record)
                break
            result, count = self.duel_challenge(stage, record, located)
            joined += count
            if result != 'failed':
                missed[stage.area] = 0
                continue
            skip.add(stage.id)
            missed[stage.area] = missed.get(stage.area, 0) + 1
            if missed[stage.area] >= MISSED_PER_AREA:
                level = DuelArea.find(stage.area * 100 + stage.tier)
                logger.info(f'{missed[stage.area]} duelists in a row not challenged, the other ones of {level.cn} wait '
                            f'for the next run')
                skip.update(s.id for s in DuelStage.instances.values() if s.kind == 'region' and s.area == stage.area)
        return joined

    def duel_pick(self, record, skip=()):
        """
        The next duelist to challenge, looked for area by area; the region rewards of an area looked at are claimed.

        Args:
            record (DuelRecord):
            skip (Iterable[int]): Stage ids left out

        Returns:
            tuple[DuelStage | None, tuple[float, float] | None, list]: The stage, where the map shows the duelist,
                and (tier, rows) of the areas looked at. No stage if nobody is left to beat, or an area waits for the
                quest of duel_master_next()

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
            if self.duel_master_next(looked, record, skip) is not None:
                # The quest opens the next level of this area, before the duelists of the next area
                break
        return None, None, looked

    def duel_final_look(self, looked, record):
        """
        Look in the quest log if the player has done the quest of the last level (弗利斯 Ⅸ, no visit to a master): the
        duel map would name it for ever.

        Args:
            looked (list[tuple[int, list[tuple[str, bool]]]]): (tier, rows) of each duel map list
            record (DuelRecord):

        Pages:
            in: Any
            out: Any
        """
        from tasks.story.keywords import Quest
        for gate in gate_quests(looked):
            if master_of(gate) is not None or not gate_final(gate) or record.away(gate.quest):
                continue
            names = quest_names(Quest.find(gate.quest))
            listed = self.journal_read(names)
            if listed is None:
                continue
            if quests_listed(listed, names):
                record.reached(gate.quest)
            else:
                logger.info(f'{gate.quest_cn}: {LEFT_TEXT["over"]}')
                record.left_to_player(gate.quest, 'over')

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
                if not reason:
                    # Left for the next run (duel_challenges), nothing the player has to do
                    logger.info(f'Duelist {name} not challenged in this run')
                    continue
                names.append(name)
                stage = stage_of(name, tier)
                place = '?'
                if stage is not None and stage.plane:
                    place = f'{stage.position[0]:.0f}, {stage.position[1]:.0f}'
                logger.warning(f'Duelist {name} ({place}) holds the region level up: {BLOCKED_TEXT[reason]}')
        for gate in gate_quests(looked):
            master = master_of(gate)
            if record.left.get(master.stage if master is not None else gate.quest, [0, ''])[1] == 'over':
                continue
            quest = gate.quest_jp if game_lang() == 'jp' else gate.quest_cn
            quests.append(quest)
            logger.warning(f'{gate.cn}: every duelist is beaten, the next level opens with the side quest {quest}')
        opened = [master.stage for master in map(master_of, gates_opened(looked)) if master is not None]
        record.blocked_set(names, quests, opened)

    def duel_lesson_leave(self, result):
        """
        Args:
            result (str): Of duel_play()

        Pages:
            in: DUEL_VICTORY or DUEL_DEFEAT, or a lesson that was given up
            out: page_training, or page_main
        """
        if result in ('victory', 'defeat'):
            self.duel_exit()
            return
        # The guide takes no other touch, not even the pause. DuelRecord waits days before the lesson is tried again
        logger.info('The duel lesson has no way out, restart the game')
        Login(self.config, device=self.device).app_restart()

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
            self.duel_lesson_leave(result)
        self.ui_goto_main()

    @alasio_task('KiboDuel')
    def run(self):
        done = 0
        if self.duel_leftover():
            done += 1
            self.duel_joined()
        # Left by a run that ended with a quest of its own tracked
        self.track_end(later=True)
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
        logger.attr('KiboDuelDone', done)
        self.ui_goto_main()
        if done:
            quests_call(self.config)
        if forfeits >= need:
            self.config.task_delay(server_update=True)
        else:
            # The duelist was not reached or the duel did not start, try again later today
            self.config.task_delay(minute=60, server_update=True)
        if self.config.KiboDuel.Challenge:
            # After the duels of the day and the next run is set: a lesson may crash the game, the way to the duelists
            # is not made again for it (12-24)
            record = DuelRecord.for_config(self.config)
            if not record.lessons:
                self.duel_lessons(record)
