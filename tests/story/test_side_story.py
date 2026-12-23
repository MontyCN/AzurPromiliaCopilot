"""The task SideQuest: what ends a quest for today, what it asks for on JP, what it never taps"""
from types import SimpleNamespace

import numpy as np
import pytest
from alasio.base.image.imfile import image_load
from alasio.base.timer import Timer
from alasio.testing.screenshot import image

from module.base.lang import set_game_lang
from module.config.config import Config
from module.exception import GameStuckError, GameTooManyClickError, OtherDeviceError
from tasks.story import side_journal, side_story, story
from tasks.story.keywords import Quest, QuestTarget
from tasks.story.marker import quest_marker
from tasks.story.parking import STEP_TRIES
from tasks.story.side_story import (
    SIDE_QUEST_SLICES,
    SIDE_QUEST_TRIES,
    SideQuest,
    SideQuestSkipStore,
    side_quest_state,
)
from tasks.story.story import StoryQuest, StoryScene
from tasks.story.tracker import QuestState, TimeWindow, TrackerEntry
from tests.sim import SimDevice

ECHO, WAVES = Quest.find(203004), Quest.find(203008)
# Tracked by the player before the run
PLAYER = '米蒂的成人礼'


@pytest.fixture
def project(tmp_path, monkeypatch):
    """config/template.*.json of a test"""
    from module.config.config_file import ConfigFile
    for module in (side_story, side_journal):
        monkeypatch.setattr(module, 'ConfigFile', lambda config, name: ConfigFile(config, name, folder=str(tmp_path)))


@pytest.fixture
def jp():
    set_game_lang('jp')
    yield
    set_game_lang('cn')


class Deadline(Timer):
    """A time limit that is up when the test says so"""
    up = False

    def __init__(self):
        super().__init__(60)

    def reached(self):
        return self.up


class Runner(SideQuest):
    """A journal and quests of a test. `outcomes`: quest id -> outcomes of side_run_quest, an exception is raised"""

    def __init__(self, journal, outcomes):
        super().__init__(Config('template'), device=SimpleNamespace(
            stuck_record_clear=lambda: None, click_record_clear=lambda: None))
        # The side quest tracked in the game
        self.tracked = PLAYER
        self.journal, self.outcomes, self.begun = list(journal), outcomes, []
        self.delays, self.calls = [], []
        # The run of the event quests before the side quests
        self.event = side_story.SideQuestRun(end='done')
        # Whether the world HUD shows, and whether the rescue brings it back
        self.hud, self.rescued, self.rescues = True, True, 0
        self.config.task_call = lambda task, force_call=True: self.calls.append(task)
        self.config.task_delay = lambda minute=None, server_update=None, target=None: self.delays.append(
            minute or ('update' if server_update else 'now'))

    def event_quest_run(self, deadline):
        return self.event

    def journal_side_list(self, skip_first_screenshot=True):
        return list(self.journal)

    def journal_tracked(self):
        return self.tracked

    def track(self, names):
        self.tracked = names if isinstance(names, str) else names[0]
        return True

    def ui_goto_main(self):
        pass

    def is_in_main(self):
        return self.hud

    def ui_rescue_main(self, timeout=15):
        self.rescues += 1
        self.hud = self.rescued
        return self.hud

    def side_run_quest(self, quest, deadline, skip_store, run):
        self.begun.append(quest.id)
        self.tracked = quest.cn
        outcome = self.outcomes[quest.id]
        outcome = outcome.pop(0) if isinstance(outcome, list) else outcome
        if isinstance(outcome, Exception):
            raise outcome
        if outcome == 'finished':
            self.journal.remove(quest)
            return 'retry'
        if outcome == 'scene':
            self.hud = False
            skip_store.mark_skipped(quest, 0, 'scene')
            return 'skipped'
        if outcome == 'advanced':
            run.steps += 1
            skip_store.clear_tries(quest)
            return 'retry'
        if isinstance(outcome, float):
            # Part of the time limit it is in this quest until the time is up
            self.clock.sleep(self.config.SideQuest.TimeLimit * 60 * outcome)
            return 'time'
        return outcome


@pytest.fixture(autouse=True)
def calls(monkeypatch):
    out = []
    monkeypatch.setattr(side_story, 'quests_call', out.append)
    return out


@pytest.mark.usefixtures('project')
class TestDay:
    def test_finished_is_done(self):
        # It left the tracker and the journal: no second look in 30 minutes
        main = Runner([ECHO], {ECHO.id: 'finished'})
        main.run()
        assert main.delays == ['update']
        assert SideQuestSkipStore(main.config).tries == {}

    def test_no_side_quest(self):
        main = Runner([], {})
        main.run()
        assert main.delays == ['update'] and main.calls == []

    def test_unread_tracker_has_a_limit(self):
        main = Runner([ECHO], {ECHO.id: 'retry'})
        for _ in range(SIDE_QUEST_TRIES + 2):
            main.run()
        assert main.begun == [ECHO.id] * SIDE_QUEST_TRIES
        assert main.delays == [30] * (SIDE_QUEST_TRIES - 1) + ['update'] * 3
        assert SideQuestSkipStore(main.config).is_skipped(ECHO.id)

    def test_progress_starts_again(self):
        main = Runner([ECHO], {ECHO.id: ['retry', 'retry', 'advanced', 'retry', 'retry', 'retry']})
        for _ in range(7):
            main.run()
        assert len(main.begun) == 6 and main.delays == [30] * 5 + ['update'] * 2

    def test_game_stuck_on_a_quest(self):
        # The run never comes back to say so: the try is written before it. The next quest has its turn then
        main = Runner([ECHO, WAVES], {ECHO.id: GameStuckError('test'), WAVES.id: 'skipped'})
        first = side_story.sort_side_candidates([ECHO, WAVES])[0]
        other = WAVES if first == ECHO else ECHO
        main.outcomes = {first.id: GameStuckError('test'), other.id: 'skipped'}
        for _ in range(SIDE_QUEST_TRIES):
            with pytest.raises(GameStuckError):
                main.run()
        assert main.begun == [first.id] * SIDE_QUEST_TRIES
        main.run()
        assert main.begun[SIDE_QUEST_TRIES:] == [other.id] and main.delays == ['update']

    def test_game_gone_is_no_try(self):
        # The player logged in on the phone
        main = Runner([ECHO], {ECHO.id: OtherDeviceError('test')})
        for _ in range(SIDE_QUEST_TRIES + 1):
            with pytest.raises(OtherDeviceError):
                main.run()
        assert SideQuestSkipStore(main.config).tries == {}

    def test_time_is_up(self):
        # Not the fault of the quest, it goes on in its next turn
        main = Runner([ECHO], {ECHO.id: 'time'})
        for _ in range(SIDE_QUEST_TRIES + 2):
            main.run()
        assert len(main.begun) == SIDE_QUEST_TRIES + 2 and set(main.delays) == {'now'}

    @pytest.fixture
    def slices(self, clock):
        """
        Returns:
            callable: (parts of the time limit the first quest of the order has in each run) -> the runner, the ids of
                both quests in their order
        """
        def build(parts):
            first, other = side_story.sort_side_candidates([ECHO, WAVES])
            main = Runner([ECHO, WAVES], {first.id: parts, other.id: 'finished'})
            main.clock = clock
            return main, first.id, other.id
        return build

    def test_slow_quest_lets_the_others_go_first(self, slices):
        main, slow, other = slices([1.] * 5)
        for _ in range(5):
            main.run()
        assert main.begun == [slow] * SIDE_QUEST_SLICES + [other] + [slow] * 2
        # It is not given up, the time was too short
        assert set(main.delays) == {'now'} and not SideQuestSkipStore(main.config).is_skipped(slow)

    def test_rest_of_a_run_is_not_counted(self, slices):
        # Begun late, or a stop of the scheduler ended the run
        main, slow, other = slices([.2] * 5)
        for _ in range(5):
            main.run()
        assert main.begun == [slow] * 5 and SideQuestSkipStore(main.config).slow == {}

    def test_two_slow_quests_take_turns(self, slices):
        main, first, other = slices([1.] * 9)
        main.outcomes[other] = [1.] * 9
        for _ in range(9):
            main.run()
        assert main.begun == [first] * 3 + [other] * 3 + [first] * 3

    def test_scene_restarts_once(self):
        # PR #67: the HUD stays away after a skipped quest. The quest is off for today, the restart comes once
        main = Runner([ECHO], {ECHO.id: 'scene'})
        main.rescued = False
        main.run()
        assert main.calls == ['RestartGame'] and main.delays == [side_story.RETRY_MINUTES]
        main.hud = True
        for _ in range(3):
            main.run()
        assert main.begun == [ECHO.id] and main.calls == ['RestartGame'] and main.delays[1:] == ['update'] * 3

    def test_decision_on_screen(self):
        # A dialogue with 秘虹晶 in it raises in the rescue too
        def rescue(timeout=15):
            raise StoryScene('choice')

        main = Runner([ECHO, WAVES], {ECHO.id: 'scene', WAVES.id: 'scene'})
        main.ui_rescue_main = rescue
        main.run()
        assert len(main.begun) == 1 and main.calls == ['RestartGame'] and main.delays == [side_story.RETRY_MINUTES]

    def test_scene_left_without_restart(self):
        main = Runner([ECHO, WAVES], {ECHO.id: 'scene', WAVES.id: 'scene'})
        main.run()
        assert len(main.begun) == 2 and main.rescues == 2 and main.calls == [] and main.delays == ['update']

    def test_new_day(self):
        config = Config('template')
        store = SideQuestSkipStore(config, day='2026-12-22')
        store.add_try(ECHO)
        store.add_slow(ECHO)
        store.mark_skipped(WAVES, 20300807, 'items')
        again = SideQuestSkipStore(config, day='2026-12-22')
        assert again.tries_of(ECHO) == 1 and again.slow == {str(ECHO.id): 1} and again.is_skipped(WAVES.id)
        tomorrow = SideQuestSkipStore(config, day='2026-12-23')
        assert tomorrow.tries_of(ECHO) == 0 and tomorrow.slow == {} and not tomorrow.is_skipped(WAVES.id)

    def test_file_of_the_first_version(self):
        config = Config('template')
        store = SideQuestSkipStore(config, day='2026-12-22')
        store.file.save({'day': '2026-12-22', 'skipped': {str(ECHO.id): {'reason': 'fight'}}})
        store = SideQuestSkipStore(config, day='2026-12-22')
        assert store.is_skipped(ECHO.id) and store.tries == {} and store.slow == {}

    def test_claims_only_what_is_enabled(self, calls):
        # task_call() switched DailyQuest and BattlePass on for a player who has them off
        main = Runner([ECHO], {ECHO.id: ['advanced', 'finished']})
        main.run()
        assert calls == [main.config]


@pytest.mark.usefixtures('project')
class TestTracked:
    """The side quest the player tracks is tracked again after a run"""

    @pytest.mark.parametrize('outcome', ['finished', 'skipped', 'time', 'retry'])
    def test_put_back(self, outcome):
        main = Runner([ECHO, WAVES], {ECHO.id: outcome, WAVES.id: outcome})
        main.run()
        assert main.begun and main.tracked == PLAYER and main.track_note().name is None

    @pytest.mark.parametrize('error', [GameStuckError('test'), OtherDeviceError('test')])
    def test_error(self, error):
        # The page is left for the scheduler, the next run puts it back
        main = Runner([ECHO], {ECHO.id: [error, 'skipped']})
        with pytest.raises(type(error)):
            main.run()
        assert main.tracked == ECHO.cn and main.track_note().name == PLAYER
        main.run()
        assert main.tracked == PLAYER and main.track_note().name is None

    def test_after_the_restart(self):
        # Nothing is tapped on a scene that did not end
        main = Runner([ECHO], {ECHO.id: 'scene'})
        main.rescued = False
        main.run()
        assert main.tracked == ECHO.cn and main.track_note().name == PLAYER
        main.hud = True
        main.run()
        assert main.tracked == PLAYER and main.track_note().name is None

    def test_not_read(self):
        # Read again after the first quest it would be a quest of the run
        main = Runner([ECHO, WAVES], {ECHO.id: 'skipped', WAVES.id: 'skipped'})
        main.tracked = None
        main.run()
        assert len(main.begun) == 2 and main.track_note().name is None

    def test_nothing_to_do(self):
        main = Runner([], {})
        main.journal_tracked = None
        main.run()
        assert main.tracked == PLAYER


@pytest.mark.usefixtures('project')
class TestQuest:
    def quest(self, monkeypatch, step, deadline=None):
        """A run of 导电回声 at 将能源装置送给电锯螳"""
        main = SideQuest(Config('template'), device=SimpleNamespace(click_record_clear=lambda: None))
        target = QuestTarget.find(20300408)
        state = QuestState(quest=ECHO, target=target, text=target.cn)
        main.journal_side_track = lambda quest: True
        main.story_state = lambda: state
        main.is_story_dungeon = lambda: False
        main.captures = []
        main.story_capture = main.captures.append
        main.story_step = lambda state: step(main)
        main.ui_goto_main = lambda: None
        store, run = SideQuestSkipStore(main.config), side_story.SideQuestRun()
        return main, store, main.side_run_quest(ECHO, deadline, store, run), run

    def test_items_missing(self, monkeypatch):
        def step(main):
            main.story_blocker = 'items'

        main, store, outcome, _ = self.quest(monkeypatch, step)
        assert outcome == 'skipped' and store.skipped[str(ECHO.id)]['reason'] == 'items'

    def test_decision(self, monkeypatch):
        def step(main):
            raise StoryScene('choice')

        main, store, outcome, _ = self.quest(monkeypatch, step)
        assert outcome == 'skipped' and store.skipped[str(ECHO.id)]['reason'] == 'choice'

    def test_scene_that_outlasts_the_time(self, monkeypatch):
        # The step is noted as skipped, else the quest is first again after every restart
        def step(main):
            deadline.up = True
            main.story_blocker = 'scene'

        deadline = Deadline()
        main, store, outcome, _ = self.quest(monkeypatch, step, deadline=deadline)
        assert outcome == 'skipped' and store.skipped[str(ECHO.id)]['reason'] == 'scene'
        # Without a blocker it goes on in the next turn
        deadline.up = True
        main, store, outcome, _ = self.quest(monkeypatch, step, deadline=deadline)
        assert outcome == 'time'

    def gems(self, monkeypatch, step, deadline, distance=8):
        """宝石之争 from 跟随小猪包 (20800703) into the fight 击退围攻的野猪 (20800704), then 离开拉加野猪栖息地"""
        main = SideQuest(Config('template'), device=SimpleNamespace(click_record_clear=lambda: None, image=None))
        targets = [QuestTarget.find(i) for i in (20800703, 20800704, 20800705)]
        states = [QuestState(quest=Quest.find(208007), target=t, text=t.cn) for t in targets]
        monkeypatch.setattr(side_story, 'quest_marker', lambda image, quest_type: SimpleNamespace(distance=distance))
        main.at, main.done = 0, []
        main.journal_side_track = lambda quest: True
        main.is_story_dungeon = lambda: False
        main.story_state = lambda: states[main.at]
        main.story_capture = lambda name: None
        main.ui_goto_main = lambda: None

        def story_step(state):
            main.done.append(state.target.id)
            step(main)
        main.story_step = story_step
        store, run = SideQuestSkipStore(main.config), side_story.SideQuestRun()
        return main, store, main.side_run_quest(Quest.find(208007), deadline, store, run)

    @pytest.mark.parametrize('distance, done', [(8, [20800703, 20800704]), (90, [20800703])])
    def test_time_up_in_a_fight(self, monkeypatch, distance, done):
        # The boars are around her: the fight first, no menu opens in it. One far away waits
        deadline = Deadline()

        def step(main):
            deadline.up = True
            main.at += 1
        SideQuestSkipStore(Config('template')).add_slow(Quest.find(208007))
        main, store, outcome = self.gems(monkeypatch, step, deadline, distance)
        assert outcome == 'time' and main.done == done
        assert store.slow == {}, 'a step was done, no slow run'

    def test_time_up_in_a_fight_that_goes_on(self, monkeypatch):
        # Tried once, not until it is won
        deadline = Deadline()

        def step(main):
            deadline.up = True
            main.at = 1
        main, store, outcome = self.gems(monkeypatch, step, deadline)
        assert outcome == 'time' and main.done == [20800703, 20800704]

    def test_click_loop_in_a_scene_that_ended(self, monkeypatch):
        # The scene was over and the step done when the clicks were counted (live 12-23)
        def step(main):
            main.at += 1
            if main.at == 1:
                raise GameTooManyClickError('test')
            deadline.up = main.at == 2
        deadline = Deadline()
        main, store, outcome = self.gems(monkeypatch, step, deadline)
        assert outcome == 'time' and main.done == [20800703, 20800704] and not store.is_skipped(208007)

    def test_a_step_starts_the_count_again(self, monkeypatch):
        def step(main):
            target = QuestTarget.find(20300407)
            main.story_state = lambda: QuestState(quest=ECHO, target=target, text=target.cn)
            deadline.up = True

        deadline = Deadline()
        SideQuestSkipStore(Config('template')).add_slow(ECHO)
        main, store, outcome, run = self.quest(monkeypatch, step, deadline=deadline)
        assert outcome == 'time' and run.steps == 1 and store.slow == {}

    def test_no_progress(self, monkeypatch):
        tries = []
        main, store, outcome, _ = self.quest(monkeypatch, tries.append)
        assert outcome == 'skipped' and len(tries) == STEP_TRIES

    def test_stuck_on_the_way_back(self, monkeypatch):
        # An error of the way back to the world was swallowed and the next tap went to an unknown page
        from module.exception import GameTooManyClickError

        def step(main):
            def stuck():
                raise GameStuckError('test')

            main.ui_goto_main = stuck
            raise GameTooManyClickError('test')

        with pytest.raises(GameStuckError):
            self.quest(monkeypatch, step)

    def test_hand_in_is_done(self):
        # The owner's word 12-23: what the step asks for is handed in
        from tasks.story.side_quests import classify_step
        target = QuestTarget.find(20300807)
        assert classify_step(WAVES, target.step_keyword, target).auto_safe


class Scene(SimDevice):
    """A scene of one brightness for `lines` taps, then the world"""

    def __init__(self, clock, light, lines=2):
        self.light, self.lines = light, lines
        super().__init__(clock)

    def render(self):
        return np.full((720, 1280, 3), self.light, dtype=np.uint8)

    def on_click(self, button):
        self.lines -= 1


class TestScene:
    def scene(self, cls, clock, light, decisions=()):
        main = cls(Config('template'), device=Scene(clock, light))
        decisions = list(decisions)
        main.is_in_main = lambda: main.device.lines <= 0
        main.ui_additional = lambda: False
        main.story_capture = lambda name: None
        main.is_decision = lambda: decisions.pop(0) if decisions else False
        return main

    def test_narration_on_black(self, clock):
        main = self.scene(SideQuest, clock, 0)
        start = clock.now
        assert main.handle_story_scene()
        assert [str(c) for c in main.device.clicks] == ['STORY_SCENE_LINE'] * 2
        # A loading screen first
        assert clock.now - start >= side_story.SIDE_SCENE_DARK_GRACE + story.STORY_SCENE_TAP

    def test_main_story_waits_on_black(self, clock):
        main = self.scene(StoryQuest, clock, 0)
        with pytest.raises(StoryScene):
            main.handle_story_scene()
        assert not main.device.clicks

    @pytest.mark.parametrize('cls', [SideQuest, StoryQuest])
    def test_line(self, cls, clock):
        main = self.scene(cls, clock, 100)
        assert main.handle_story_scene() and len(main.device.clicks) == 2

    @pytest.mark.parametrize('page, reason, button', [
        # A fight lost in a story dungeon: out, no new try. A dungeon that asks for a team and stamina: back
        ('collection/combat/defeat.webp', 'fight', 'DEFEAT_EXIT'),
        ('collection/combat/setup.webp', 'dungeon', 'MENU_BACK')])
    def test_page_that_is_no_scene(self, clock, page, reason, button):
        main = self.scene(StoryQuest, clock, 200, decisions=[True])
        shown = image_load(page)
        main.device.render = lambda: shown
        captures = main.captures = []
        main.story_capture = captures.append
        with pytest.raises(StoryScene) as e:
            main.handle_story_scene()
        assert e.value.args == (reason,) and captures == [f'scene_{reason}']
        assert {str(c) for c in main.device.clicks} == {button}

    @pytest.mark.parametrize('cls', [SideQuest, StoryQuest])
    def test_question_after_a_line(self, cls, clock):
        main = self.scene(cls, clock, 100, decisions=[False, True])
        with pytest.raises(StoryScene, match='choice'):
            main.handle_story_scene()
        assert len(main.device.clicks) == 1

    @image('base/popup_confirm.webp')
    def test_dialog_is_a_decision(self, main: SideQuest):
        assert main.is_decision()

    @image('story/dialogue.webp')
    def test_dialogue_is_none(self, main: SideQuest):
        assert not main.is_decision()


class TestRead:
    @image('story/journal_side.webp')
    def test_journal(self, main: SideQuest):
        read = [side_story.match_side_quest(r.ocr_text) for r in
                side_story.OCR_SIDE_QUESTS.detect_and_ocr(main.device.image)]
        assert [q for q in read if q is not None]
        assert not main.journal_side_empty()

    @image('story/tracker_home.webp')
    def test_tracker(self, main: SideQuest):
        # The main quest in gold above the side quest in blue, whose marker is 2 m ahead
        main.side_active_quest = Quest.find(400001)
        main.device.screenshot = lambda: main.device.image
        state = main.story_tracker()
        assert state.quest.id == 400001 and state.target.id == 40000101
        assert quest_marker(main.device.image, 2).distance == 2
        assert quest_marker(main.device.image) is None

    @image('story/marker_ahead.webp')
    def test_gold_marker_is_not_of_a_side_quest(self, main: SideQuest):
        assert quest_marker(main.device.image).distance == 784
        assert quest_marker(main.device.image, 2) is None

    def entry(self, name, line):
        return TrackerEntry(name=name, colour=-124., lines=[line])

    @pytest.mark.parametrize('noise', ['', 'Lv.77呼姆猴', '赛罗罗'])
    def test_plate_after_the_line(self, noise):
        target = QuestTarget.find(20300807)
        state = side_quest_state(self.entry(WAVES.cn, target.cn + noise))
        assert state.quest == WAVES and state.target == target

    @pytest.mark.parametrize('noise', ['', 'Lv.77フムザル', 'セロロ'])
    def test_plate_after_the_line_jp(self, noise, jp):
        target = QuestTarget.find(20300807)
        state = side_quest_state(self.entry(WAVES.jp, target.jp + noise))
        assert state.quest == WAVES and state.target == target


class TestTime:
    def sim(self, monkeypatch, now=10.5):
        main = SideQuest(Config('template'), device=SimpleNamespace())
        main.ui_ensure = main.ui_goto_main = lambda *args: None
        main.game_time_read = lambda: (now, now + 1, 640)
        main.sets = []
        main.game_time_set = lambda hour, force_advance, window: main.sets.append((hour, force_advance)) or True
        return main

    @pytest.mark.parametrize('text', ['等到第二天', '等到第二天白天', '一天之后', '翌日まで待つ', '翌朝まで待つ',
                                      '翌日'])
    def test_next_day_by_its_line(self, monkeypatch, text):
        # A step that the graph does not know: 10:30 is in the window, but of today
        main = self.sim(monkeypatch)
        main.story_progress = QuestState(quest=WAVES, target=None, text=text)
        assert main.story_time(TimeWindow(8, 18))
        assert main.sets == [(8, True)]

    def test_today(self, monkeypatch):
        main = self.sim(monkeypatch)
        main.story_progress = QuestState(quest=WAVES, target=None, text='寻找可疑的营地')
        assert not main.story_time(TimeWindow(8, 18)) and main.sets == []

    def test_every_waiting_step_of_the_data(self, monkeypatch):
        main = self.sim(monkeypatch)
        for ident in (20300809, 20400403, 20800711, 21600416, 21600505, 21600509, 21600920):
            target = QuestTarget.find(ident)
            main.story_progress = QuestState(quest=target.step_keyword.quest_keyword, target=target)
            main.sets.clear()
            assert main.story_time(TimeWindow(0, 24))
            assert main.sets == [(0, True)], target
