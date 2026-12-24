"""
EventSim: the training sims of an event, 花会缘结之约 (60001) and 刃鸣！狩猎盛典！ (60002), run after run.

    events page, tab of the sim -> its own page -> a run in progress goes on, or the next direction starts one
    -> the run (tasks/event/sim/run.py) -> 灵子奖励, 修行任务 (reward.py), 试炼 (endless.py) and
    邂逅 (growth.py) -> the next run, until the goal of the settings is reached

What a sim is comes from assets/event/sim/<id>.json, a new one needs its data and the templates of its skin.
Config record of an event (tasks/event/record.py), field `sim`: {"end": 202, "best": 9818, "tried": 9818, "more": 0}:
the ending the run in progress is for, the best final score seen, the one the endless trial was last fought with, and
runs played after the last ending. "left": "2026-12-23" is the game day the event was left out on: its page had another
name, or it got stuck too often, the last time on "left_at": "run". "stuck": {"2026-12-23": [["run", 2]]} are the stops
of a game day: page and day of the run.
"""
import re
from difflib import SequenceMatcher

from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import Timer, getnow
from alasio.logger import logger

from assets.base.page.asset import MENU_CLOSE
from assets.base.popup.asset import POPUP_CONFIRM
from assets.event.sim.asset import SIM_EARLY_CHECK, SIM_HUB_CHECK, SIM_HUB_RUNNING
from assets.freebies.asset import EVENT_CHECK
from module.base.button import ClickButton
from module.base.frames import save_frame
from module.base.server_day import server_day
from module.exception import GameStuckError, GameTooManyClickError, GuideWaitsError
from module.ocr.ocr import Ocr
from module.turns import TurnLimit, turn_delay
from tasks.base.guide import read_guide
from tasks.event.keywords import GameEvent
from tasks.event.record import event_record_set, event_records, event_window
from tasks.event.sim.data import SimData
from tasks.event.sim.endless import SIM_ENDLESS_CLOSE, SimEndless
from tasks.event.sim.growth import SimGrowth
from tasks.event.sim.run import SimRun
from tasks.event.sim.start import SIM_HUB_START, SimStart
from tasks.explore.region_plan import ExplorePanelStore

# 确认 of the tab of a sim, it stands a little lower on one of them. On the page of the sim the X that gives a run up is
# left of it, at 946,604 with a radius of 18: a tap that comes late must not reach it
SIM_EVENT_GO = ClickButton((990, 614, 1060, 622), name='SIM_EVENT_GO')
# Name of the event on its own page, beside the icon
OCR_SIM_TITLE = Ocr((70, 18, 330, 60), name='OCR_SIM_TITLE')
# 第3天 / 3日目 on the button of a run in progress, 50 px lower for 刃鸣 on JP
OCR_SIM_HUB_DAY = Ocr((900, 300, 996, 396), name='OCR_SIM_HUB_DAY')
# Times another name is read before it counts
SIM_TITLE_LOOKS = 3
# 提前体验: what it says on the left, 取消 and 确认
OCR_SIM_EARLY = Ocr((90, 185, 712, 610), name='OCR_SIM_EARLY')
# The two pictures of a line with a quest, each read as one character
SIM_EARLY_ICONS = (97, 684)
SIM_EARLY_CANCEL = ClickButton((800, 630, 860, 652), name='SIM_EARLY_CANCEL')
SIM_EARLY_CONFIRM = ClickButton((1050, 630, 1110, 652), name='SIM_EARLY_CONFIRM')
# All it says on the CN client, 12-23: two lines and the quest. It asks for nothing. JP was not seen, so it is left
SIM_EARLY_LINES = ('前置任务未完成是否要提前体验内容', '推荐完成前置任务获得完整体验')
SIM_EARLY_QUEST = re.compile(r'^完成任务[「【『].+[」】』]$')
# A dialog that costs something has one of these
SIM_EARLY_COSTS = re.compile(r'\d|消耗|花费|支付|扣除|秘虹晶|体力|[xX×]')
# The whole question of the way out of a run, words 3488340665653242936. Only that the progress is saved may follow
SIM_LEAVE = re.compile(r'^(?:是否离开[「【『]([^「【『」】』]+)[」】』]|'
                       r'[「【『]([^「【『」】』]+)[」】』]から退出しますか)[?？]?'
                       r'(.*)$')
SIM_LEAVE_SAVED = ('当前进度将自动保存', '現在の進捗は自動保存されます')
# After 提前体验 the event still wants a quest of its own, words gameevents_cul_task_unlock_tips: event, quest
SIM_QUEST_NEEDED = re.compile(r'^解锁活动「(?P<event>.+)」需要完成任务「(?P<quest>[^「」]+)」是否立即前往$|'
                              r'^イベント「(?P<event_jp>.+)」を解放するにはクエスト「(?P<quest_jp>[^「」]+)」を完了する必要があります'
                              r'今すぐ向かいますか$')
# Runs for the missions that ask for a number of trainings or a score, after all endings were reached. Five runs are
# enough for the numbers, a score that these do not reach is out of reach
SIM_MORE_RUNS = 3
# Seconds without a guide until they count as through, the longest pause between two steps was 5.6
SIM_GUIDE_QUIET = 8
# Pages closed on the way back, 益友 and the two of 试炼 are three
SIM_GUIDE_PAGES = 4
# Times a run falls back to the page of the sim before it counts as stuck
SIM_OPENED = 3
# Stops of a game day after which the sim is left out, wherever they were
SIM_STOPS = 3
# Pages of a run whose X asks to leave it, the one of the trainings leads to the first
SIM_LEAVE_PAGES = ('run', 'trial', 'train')


class SimOtherPageError(Exception):
    """
    All of a sim goes by the data of its event. On the page of another one that would be blind clicks
    """


class SimQuestError(Exception):
    """
    The event opens after a quest. The message is the name of the quest
    """

    def __init__(self, quest, entered=False):
        """
        Args:
            quest (str): Its name as read
            entered (bool): If its question was confirmed, the story dungeon of the quest loads then
        """
        super().__init__(quest)
        self.entered = entered


class EventSim(SimStart, SimEndless, SimGrowth, SimRun):
    # Events whose quest was played in this run
    sim_quests_played = frozenset()

    def sim_enter(self):
        """
        Returns:
            bool: False if the events page has no tab of this sim, or it did not open

        Raises:
            SimOtherPageError: If the page does not have the name of the event. It is left as it is
            SimQuestError: If the event wants a quest first. Its question is answered with no unless sim_quest_wanted()

        Pages:
            in: Any
            out: page of the sim
        """
        event = GameEvent.find(self.sim.id)
        logger.hr(f'Sim enter {event.cn}', level=2)
        if not self.sim_page_shown(event) and not self.event_tab_enter(event):
            return False
        settled = Timer(1.5, count=3).start()
        shown = Timer(1.5, count=3).start()
        hidden = Timer(2, count=2)
        asked = Timer(1, count=2)
        confirmed = Timer(5, count=5)
        names = 0
        quest, entered = '', False
        for _ in self.loop(timeout=50):
            if self.appear(SIM_EARLY_CHECK):
                if not self.sim_early_wanted():
                    # For the daily report
                    self.sim_record_set(early=server_day())
                    self.click_interval(SIM_EARLY_CANCEL, interval=3)
                    return False
                self.click_interval(SIM_EARLY_CONFIRM, interval=5)
                continue
            if self.appear(POPUP_CONFIRM):
                if entered and not confirmed.reached():
                    # Still going away: read half faded it would be another question, and cancelled
                    continue
                # 提前体验 has the same button and is told by its title a moment later
                if asked.start().reached():
                    quest = self.sim_quest_needed(self.sim_question())
                    entered = bool(quest) and self.sim_quest_wanted(quest)
                    if entered:
                        self.handle_popup_confirm()
                        confirmed.reset()
                    else:
                        self.handle_popup_cancel()
                continue
            asked.clear()
            if quest:
                raise SimQuestError(quest, entered=entered)
            if self.appear(SIM_HUB_CHECK):
                hidden.clear()
                # The forced guide of the first visit starts the first run, see sim_start()
                if self.handle_guide_bubble():
                    settled.reset()
                    continue
                if settled.reached() and not self.sim_first_run() and self.handle_sim_guide():
                    if self.sim_read_endings():
                        self.sim_hub_guides()
                    settled.reset()
                    continue
                if settled.reached():
                    text = OCR_SIM_TITLE.ocr_single_line(self.device.image)
                    if GameEvent.find_ocr(text) == event:
                        return True
                    names += 1
                    if names >= SIM_TITLE_LOOKS:
                        raise SimOtherPageError(f'The page that opened is not {event.cn}, its name reads "{text}"')
                    settled.reset()
                continue
            settled.reset()
            if self.handle_reward():
                continue
            if self.appear(EVENT_CHECK):
                tab = self.event_tab_find(event)
                if tab is None:
                    if hidden.start().reached():
                        hidden.clear()
                        shown.reset()
                        if self.event_tab_gone(event):
                            return False
                    continue
                hidden.clear()
                button, selected = tab
                if not selected:
                    self.click_interval(button, interval=2)
                    shown.reset()
                elif shown.reached():
                    self.click_interval(SIM_EVENT_GO, interval=5)
                continue
            shown.reset()
            hidden.clear()
        logger.warning(f'The page of {event.cn} did not open')
        return False

    def sim_page_shown(self, event):
        """
        The page opens by itself after the quest of its event, and the forced guide of the first visit locks its X: the
        way over the events page tapped it until the click limit (CN live 12-23).

        Args:
            event (GameEvent):

        Returns:
            bool: If the page of this event is on screen already
        """
        self.device.screenshot()
        if not self.appear(SIM_HUB_CHECK):
            return False
        others = 0
        for _ in self.loop(timeout=4):
            found = GameEvent.find_ocr(OCR_SIM_TITLE.ocr_single_line(self.device.image))
            if found == event:
                return True
            others += found is not None
            if others >= SIM_TITLE_LOOKS:
                break
        return False

    def sim_hub_guides(self):
        """
        After a run guides show 益友 and 试炼, and lock the page of the sim until they are through. Every step is in the
        data and opens a page or talks. The pages they lead to are closed, 试炼 has two on top of each other.

        Raises:
            GuideWaitsError: If a guide is not in the data
            GameStuckError: If they do not end, or if the way out led to the events page

        Pages:
            in: page of the sim, with an ending
            out: page of the sim
        """
        quiet = Timer(SIM_GUIDE_QUIET, count=6).start()
        closed = 0
        for _ in self.loop(timeout=180):
            if quiet.reached():
                # The last look for a guide may be seconds old
                self.sim_guide_timer.clear()
            if self.handle_sim_guide():
                quiet.reset()
                continue
            if self.appear(EVENT_CHECK):
                raise GameStuckError('The guides on the page of the sim led out of it')
            if not quiet.reached():
                continue
            if self.appear(SIM_HUB_CHECK):
                return
            # The page of the sim has its X in the same place, paler: 0.84 at most, 0.96 and more on the pages to close
            if closed < SIM_GUIDE_PAGES and self.appear(MENU_CLOSE, similarity=0.9) \
                    and self.click_interval(SIM_ENDLESS_CLOSE, interval=SIM_GUIDE_QUIET):
                closed += 1
                quiet.reset()
        raise GameStuckError('The guides on the page of the sim do not end')

    def sim_first_run(self):
        """
        Returns:
            bool: If no ending was reached and no run is in progress

        Pages:
            in: page of the sim
        """
        return not self.appear(SIM_HUB_RUNNING) and self.sim_read_endings() == 0

    def sim_locked(self):
        """
        Returns:
            bool: If a forced guide wants the first run started, there is no way off the page before that

        Pages:
            in: page of the sim
        """
        return self.sim_first_run() and read_guide(self.device.image) is not None

    def sim_quest_needed(self, text):
        """
        Args:
            text (str): What a dialog says

        Returns:
            str: Name of the quest this sim opens after, '' if the dialog says anything else
        """
        # The names keep their punctuation, the sentence loses it: it is read as , or ， and may be cut
        text = re.sub(r'\s', '', text)
        text = re.sub(r'(?<=[」す])[,，。.]|[?？]$', '', text)
        found = SIM_QUEST_NEEDED.match(text)
        if found is None or GameEvent.find_ocr(found['event'] or found['event_jp']) != GameEvent.find(self.sim.id):
            return ''
        return found['quest'] or found['quest_jp']

    def sim_quest_wanted(self, quest):
        """
        Args:
            quest (str): Name of the quest the sim opens after

        Returns:
            bool: If it is to be played now: the player allows it, its steps are in the data, once a run and no more
                after SIDE_QUEST_TRIES of a day
        """
        from tasks.story.event_story import event_opening_part, match_event_quest
        from tasks.story.side_story import SIDE_QUEST_TRIES, SideQuestSkipStore
        if not self.config.EventSim.OpeningQuest or self.sim.id in self.sim_quests_played:
            return False
        found = match_event_quest(quest)
        if event_opening_part(found) is None:
            logger.warning(f'The quest {quest} is not in the data')
            return False
        store = SideQuestSkipStore(self.config)
        return not store.is_skipped(found.id) and store.tries_of(found) < SIDE_QUEST_TRIES

    def sim_open(self, limit):
        """
        sim_enter(), through the quest the event opens after.

        Args:
            limit (TurnLimit): Of the run

        Returns:
            bool: See sim_enter()

        Raises:
            SimQuestError: If the event still wants its quest

        Pages:
            in: Any
            out: page of the sim
        """
        try:
            return self.sim_enter()
        except SimQuestError as e:
            if not e.entered:
                raise
            quest = str(e)
        from tasks.story.event_story import EventQuest, match_event_quest
        from tasks.story.side_story import SideQuestSkipStore
        self.sim_quests_played.add(self.sim.id)
        found = match_event_quest(quest)
        SideQuestSkipStore(self.config).add_try(found)
        done = EventQuest(self.config, self.device).event_opening_run(found, limit)
        logger.attr('EventOpeningDone', done)
        # The event itself tells if it is open: its question comes again, or its page
        return self.sim_enter()

    def sim_map_open(self):
        """
        Returns:
            bool: If the account explored the map of the event, by the panel the exploration tasks keep
        """
        store = ExplorePanelStore.for_config(self.config)
        regions = store.planes.get(str(self.sim.map * 1000), {}).get('regions', {}) if store and self.sim.map else {}
        return any(region.get('percent') for region in regions.values())

    def sim_early_wanted(self):
        """
        提前体验 takes the quest of the event before the story got there. It costs nothing but the order of the story. A
        map the story did not open yet would be open for the event only, and other tasks would take it for open.

        Returns:
            bool: If the player allows it and the dialog says what is known of it
        """
        if not self.config.EventSim.EarlyUnlock:
            logger.info('The quests before this event are not done, and the settings do not open it early')
            return False
        if not self.sim_map_open():
            logger.warning(f'No 探索度 was read of map {self.sim.map} yet, where the event takes place: do not open it '
                           f'early. It opens with the story, or once an exploration task looked at that map')
            return False
        rows = [row.ocr_text for row in OCR_SIM_EARLY.detect_and_ocr(self.device.image)
                if len(row.ocr_text) > 1 or not any(abs(row.center[0] - x) < 20 for x in SIM_EARLY_ICONS)]
        if self.sim_early_known(rows):
            return True
        logger.warning(f'提前体验 says something new, leave it: {rows}')
        return False

    @staticmethod
    def sim_early_known(rows):
        """
        Args:
            rows (list[str]): Lines of 提前体验

        Returns:
            bool: If they are the two known ones and one quest, nothing more and nothing less
        """
        if len(rows) != len(SIM_EARLY_LINES) + 1 or SIM_EARLY_COSTS.search(''.join(rows)):
            return False
        *lines, quest = [re.sub(r'\s', '', row) for row in rows]
        return SIM_EARLY_QUEST.match(quest) is not None and all(
            SequenceMatcher(None, re.sub(r'\W', '', line), known, autojunk=False).ratio() >= 0.93
            for line, known in zip(lines, SIM_EARLY_LINES))

    def sim_resume(self):
        """
        Pages:
            in: page of the sim with a run in progress
            out: any page of the run

        Raises:
            GameStuckError: If the run does not open. It stays in progress and is tried again
        """
        self.sim_day_next = self.sim_read_hub_day()
        logger.info(f'A run is in progress, go on with it. Days before today: {self.sim_day_next}')
        for _ in self.loop(timeout=50):
            if self.sim_page() not in ('', 'hub'):
                return
            if self.appear(SIM_HUB_RUNNING):
                self.click_interval(self.sim_layout(SIM_HUB_START), interval=5)
            elif self.appear(POPUP_CONFIRM):
                self.sim_question()
                self.handle_popup_cancel()
        raise GameStuckError('The run in progress does not open')

    def sim_read_hub_day(self):
        """
        Returns:
            int | None: Days of the run in progress before today

        Pages:
            in: page of the sim with a run in progress
        """
        for row in OCR_SIM_HUB_DAY.detect_and_ocr(self.device.image):
            m = re.match(r'第?(\d{1,2})[天日]', row.ocr_text)
            if m and 1 <= int(m[1]) <= sum(self.sim.days):
                return int(m[1]) - 1
        return None

    def sim_run_over(self):
        """
        Returns:
            bool: If the page of the sim has no run in progress, its sign comes in after the page
        """
        settled = Timer(2, count=4).start()
        for _ in self.loop():
            if self.appear(SIM_HUB_RUNNING):
                return False
            if settled.reached():
                return True

    def sim_is_leave(self, text):
        """
        刃鸣！狩猎盛典！ says that the progress is saved, 花会缘结之约 only asks. To give a run up is another question,
        it names 修习进度 / 修行の進捗.

        Args:
            text (str): What a dialog says

        Returns:
            bool: If it asks to leave this sim and nothing else. The run stays
        """
        found = SIM_LEAVE.match(re.sub(r'\s', '', text))
        if found is None or GameEvent.find_ocr(found[1] or found[2]) != GameEvent.find(self.sim.id):
            return False
        rest = re.sub(r'\W', '', found[3])
        # Read as 進渉 for 進捗 now and then
        return not rest or not re.search('不|未|ません|ない', rest) and any(
            SequenceMatcher(None, rest, known, autojunk=False).ratio() >= 0.9 for known in SIM_LEAVE_SAVED)

    def sim_leave(self):
        """
        Leaves the run, which the game keeps.

        Pages:
            in: run page, the day of a trial or the trainings
            out: page of the sim
        """
        logger.info('Leave the run, it goes on in the next turn')
        # The way back loads the world, up to a minute on a slow device
        for _ in self.loop(timeout=150):
            if self.appear(POPUP_CONFIRM):
                if self.sim_is_leave(self.sim_question()):
                    self.appear_then_click(POPUP_CONFIRM, interval=2)
                else:
                    self.handle_popup_cancel()
                self.device.stuck_record_clear()
                continue
            page = self.sim_page()
            if page == 'hub':
                return
            if page in SIM_LEAVE_PAGES:
                self.appear_then_click(MENU_CLOSE, interval=5)

    """
    What to play
    """

    def sim_record(self):
        return event_records(self.config).get(str(self.sim.id), {}).get('sim', {})

    def sim_record_set(self, **values):
        event_record_set(self.config, self.sim.id, sim={**self.sim_record(), **values})

    def sim_next_end(self, done, missions, runs, extra=True):
        """
        Args:
            done (set[int]): Endings reached
            missions (list[SimQuest]): Missions a run can still do something for
            runs (int): Runs already played after the last ending
            extra (bool): If runs after the last ending are wanted

        Returns:
            int | None: Ending of the next run, None if the goal is reached or nothing of it is open yet
        """
        goal = self.config.EventSim.Goal
        ends = sorted(self.sim.ends)

        def is_open(end):
            return len(done) >= self.sim.ends[end]['needs'].get('endings', 0)

        missing = [end for end in ends if end not in done and is_open(end)]
        if goal.startswith('ending_'):
            wanted = ends[int(goal[-1]) - 1]
            if wanted in done:
                return None
            return wanted if is_open(wanted) else next(iter(missing), None)
        if missing:
            return missing[0]
        if extra and goal == 'rewards' and len(done) == len(ends) and missions and runs < SIM_MORE_RUNS:
            # Any ending does, those with an attribute to go for score the most
            return ends[1]
        return None

    def sim_claim_early(self):
        """
        Missions that count trainings or events are done in the middle of a run as well.

        Pages:
            in: page of the sim with a run in progress
            out: page of the sim
        """
        count = None
        for _ in self.loop(timeout=5):
            count = self.sim_read_endings()
            if count is not None:
                break
        # Locked before the first ending
        if count:
            self.sim_claim()

    def sim_play(self, limit, extra=True):
        """
        Plays the sim that is loaded until its goal is reached.

        Args:
            limit (TurnLimit):
            extra (bool): If runs after the last ending are wanted

        Returns:
            bool: False if the time was up, True if the goal is reached or nothing goes on today

        Pages:
            in: page of the sim
            out: page of the sim
        """
        opened = 0
        while True:
            record = self.sim_record()
            running = self.appear(SIM_HUB_RUNNING)
            count = None if running else self.sim_read_endings()
            # For every goal and also when the time is up: it spends nothing and leaves nothing to choose.
            # Before the first ending the other pages are locked and have nothing to give
            missions = [] if running or count == 0 else self.sim_claim()
            if limit.reached() and not self.sim_locked():
                return False
            if running:
                self.state.end = record.get('end', 0)
                self.sim_resume()
            else:
                if count != 0 and self.config.EventSim.Goal == 'rewards' and self.sim_endless(missions):
                    missions = self.sim_claim()
                done = self.sim_read_memories(count)
                end = self.sim_next_end(done, missions, record.get('more', 0), extra)
                if end is None:
                    return True
                if count:
                    self.sim_grow(end)
                self.sim_record_set(end=end, more=record.get('more', 0) + (end in done))
                if not self.sim_start(end):
                    logger.warning('This direction is not open yet, look again tomorrow')
                    return True
                self.sim_load(self.sim.id)
                self.state.end, self.sim_day_next = end, 0
            result = self.sim_run(until=limit)
            if result != 'hub':
                self.sim_leave()
                self.sim_claim_early()
                return result == 'lost'
            if not self.sim_run_over():
                # The page came up in between, the run goes on
                opened += 1
                if opened >= SIM_OPENED:
                    raise GameStuckError('The run in progress does not stay open')
                continue
            opened = 0
            self.sim_record_set(end=0, best=max(self.sim_score, record.get('best', 0)))
            self.sim_hub_guides()

    def sim_events(self):
        """
        Returns:
            list[int]: Event ids of the sims to play now
        """
        chosen = self.config.EventSim.Event
        out = []
        for ident in SimData.all_ids():
            if chosen != 'all' and chosen != str(ident):
                continue
            start, end = event_window(self.config, ident)
            now = getnow()
            if end is not None and now > end or start is not None and now < start:
                logger.info(f'{GameEvent.find(ident).cn} is not running')
                continue
            out.append(ident)
        return out

    def sim_left_out(self, ident):
        """
        Returns:
            bool: If the event is left out for the rest of the day
        """
        return event_records(self.config).get(str(ident), {}).get('sim', {}).get('left') == server_day()

    def sim_stuck_again(self, error):
        """
        After a stop the game is restarted and the run goes on. The second one on the same page of the same day of the
        run would only repeat, and the third one of a game day is enough in any case: the sim is left out until the
        reset, and the run left without another restart where its page has a way out. The game keeps it.

        Args:
            error (GameStuckError | GameTooManyClickError):

        Returns:
            bool: If the run was left, the error is to be raised otherwise
        """
        day = server_day()
        stops = self.sim_record().get('stuck', {}).get(day, [])
        # The same before and after a restart: the day is known from the page of the sim until the run page is read
        stop = [self.sim_at, self.state.day if self.sim_day_read else self.sim_day_next]
        self.sim_record_set(stuck={day: [*stops, stop]})
        if stop not in stops and len(stops) + 1 < SIM_STOPS:
            return False
        self.sim_leave_out(f'Stuck again, page and day of the run: {[*stops, stop]}: {error}', at=self.sim_at)
        if self.sim_at not in SIM_LEAVE_PAGES:
            return False
        self.device.stuck_record_clear()
        self.device.click_record_clear()
        self.sim_leave()
        return True

    def sim_leave_out(self, error, at=''):
        """
        Leaves the sim that is loaded out until the reset and tells the player.

        Args:
            error (SimOtherPageError | str):
            at (str): Page it got stuck on, '' if the page of the sim had another name
        """
        from module.main import privacy_mask
        from module.notify import notify_lang, send, text
        event = GameEvent.find(self.sim.id)
        logger.error(f'{error}. It is left out for today')
        self.sim_record_set(left=server_day(), left_at=at)
        file = save_frame(privacy_mask(self.device.image), 'event', 'sim_stuck' if at else 'sim_other_page', keep=10)
        lang = notify_lang(self.config)
        if at:
            why = text(lang, '今天在这个活动里反复卡住。打到一半的进度游戏会保留，明天接着打；其他任务照常',
                       'It got stuck in this event again and again today. The game keeps a run in progress, it goes on '
                       'tomorrow. The other tasks go on')
        else:
            why = text(lang, '打开的页面不是这个活动，或者读不出活动名。没有点击页面上的任何内容，明天再试',
                       'The page that opened is not the one of this event, or its name was not readable. Nothing on '
                       'it was clicked, the next try is tomorrow')
        send(self.config, 'need_you', text(lang, f'今天不打{event.cn}', f'{event.cn} is left out today'), [
            why, text(lang, f'截图：{file}', f'Screenshot: {file}') if file else ''])

    def sim_quest_tell(self, quest):
        """
        Tells the player, once, which quest the sim that is loaded opens after. Every turn looks again whether it is
        done.

        Args:
            quest (str):
        """
        from module.notify import notify_lang, send, text
        event = GameEvent.find(self.sim.id)
        logger.warning(f'{event.cn} opens after the quest {quest}, which is left to the player')
        if self.sim_record().get('quest') == quest:
            return
        self.sim_record_set(quest=quest)
        lang = notify_lang(self.config)
        send(self.config, 'need_you', text(lang, f'{event.cn}：先完成任务', f'{event.cn} opens after a quest'), [
            text(lang, f'请在游戏里完成任务「{quest}」，活动才会开放。完成后，养成活动任务下次运行时会自动开始',
                 f'Please finish the quest 「{quest}」 in the game. The next run of the event sims after that starts '
                 f'the event by itself')])

    @alasio_task('EventSim')
    def run(self):
        limit = TurnLimit(self.config, self.config.EventSim.TimeLimit * 60).start()
        self.sim_quests_played = set()
        more = False
        events = self.sim_events()
        # An ending pays more than a run after the last one, so the endings of all events come first
        turns = [(ident, False) for ident in events] if len(events) > 1 else []
        turns += [(ident, True) for ident in events]
        lost = {ident for ident in events if self.sim_left_out(ident)}
        for ident, extra in turns:
            if ident in lost:
                continue
            self.sim_load(ident)
            try:
                if not self.sim_open(limit):
                    continue
                played = self.sim_play(limit, extra=extra)
            except SimOtherPageError as e:
                # Only this one is left out. The way to the other, or to the main screen, begins with the X of the page
                self.sim_leave_out(e)
                lost.add(ident)
                continue
            except SimQuestError as e:
                self.sim_quest_tell(str(e))
                lost.add(ident)
                continue
            except GuideWaitsError:
                # The player has to answer it, the scheduler tells them
                raise
            except (GameStuckError, GameTooManyClickError) as e:
                if not self.sim_stuck_again(e):
                    raise
                lost.add(ident)
                continue
            if not played:
                more = True
                break
            if self.sim_lost:
                lost.add(ident)
        self.ui_goto_main()
        if not more:
            logger.info('Nothing left to play in the training sims for today')
        turn_delay(self.config, more=more)
