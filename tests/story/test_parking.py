import time
from types import SimpleNamespace

import pytest
from alasio.base.exception import GameNotRunningError, GameStuckError
from alasio.testing.screenshot import image

from module.config.config import Config
from tasks.story import parking, progress, story
from tasks.story.keywords import Quest, QuestTarget
from tasks.story.parking import ParkedStep, parked_reason, parked_text, step_key, step_place
from tasks.story.story import StoryQuest
from tasks.story.tracker import QuestState
from tests.sim import SimDevice


def at(target, text=''):
    target = QuestTarget.find(target)
    return QuestState(quest=Quest.find(target.quest), target=target, text=text)


class TestParkedStep:
    def test_key(self):
        assert step_key(at(10203027)) == (102030, 10203027, '')
        assert step_key(at(102015113, '在客厅中四处走走 1/4')) == (102015, 102015113, '1/4')
        # Inside the dungeon of 阻止苏亚化的雷冠牦: the step that enters it, what the tracker shows from outside
        assert step_key(at(10203101)) == (102030, 10203028, '')

    def test_is_at(self):
        parked = ParkedStep(102030, 10203028, form='dungeon', reason='dungeon')
        assert parked.is_at(at(10203028))
        assert parked.is_at(at(10203101))
        assert not parked.is_at(at(10203029))

    def test_outdated(self, monkeypatch):
        parked = ParkedStep(102030, 10203028, form='dungeon', reason='dungeon')
        assert not parked.is_outdated()
        monkeypatch.setitem(parking.STEP_REVISION, 'dungeon', 1)
        assert parked.is_outdated()

    def test_reason(self):
        assert parked_reason('', 'minigame') == 'puzzle'
        assert parked_reason('', 'talk') == 'no progress'
        assert parked_reason('', 'talk', dungeon=True) == 'dungeon'
        assert parked_reason('fight', 'dungeon') == 'fight'
        assert parked_reason('not a reason', 'talk') == 'no progress'
        assert set(parking.REASONS_AT_ONCE) | set(parking.FORM_REASONS.values()) <= set(parking.REASONS)

    def test_text(self):
        quest, number = step_place(Quest.find(102030), QuestTarget.find(10203028))
        assert quest.id == 102030 and quest.steps[number - 1] == 10203028
        cn, en = parked_text(ParkedStep(102030, 10203028, reason='dungeon'))
        assert cn == f'主线停在《风起前夕》第 {number} 步「阻止苏亚化的雷冠牦」：剧情副本，需要手动完成'
        assert f'step {number}' in en and 'by hand' in en

    def test_file(self, monkeypatch, tmp_path):
        # The position and the parked step share a file, one write keeps the other
        from module.config import config_file
        monkeypatch.setattr(config_file.env, 'PROJECT_ROOT', tmp_path)
        assert progress.parked_load('t') is None
        progress.story_save('t', at(10203028))
        parked = ParkedStep(102030, 10203028, reason='fight', form='dungeon', tries=2)
        progress.parked_save('t', parked)
        progress.story_save('t', at(10203028))
        assert progress.parked_load('t') == parked
        progress.parked_save('t', None)
        assert progress.parked_load('t') is None
        assert progress.story_load('t').target.id == 10203028


class Story(StoryQuest):
    """The run loop with a story of its own: play(state) is what a try of the step leads to"""
    dungeon = False
    due = False
    left = 0

    def __init__(self, states, play):
        super().__init__(Config('template'), device=SimDevice())
        self.state, self.play, self.tries = states, play, []
        self.device.click_record_clear = self.device.stuck_record_clear = lambda: None
        self.config.single_task = False
        self.config.task_switched = lambda: self.due

    def story_state(self):
        return self.state

    def story_step(self, state):
        self.tries.append(state.target.id)
        out = self.play(self, state)
        if out is not None:
            self.state = out

    def is_story_dungeon(self):
        return self.dungeon

    def story_leave(self, skip_first_screenshot=True):
        self.left += self.dungeon
        self.dungeon = False
        return True

    def ui_goto_main(self):
        return True

    def story_capture(self, name):
        pass


@pytest.fixture
def record(monkeypatch):
    kept = SimpleNamespace(parked=None)
    monkeypatch.setattr(story, 'parked_load', lambda config: kept.parked)
    monkeypatch.setattr(story, 'parked_save', lambda config, parked: setattr(kept, 'parked', parked))
    monkeypatch.setattr(story, 'other_task_due', lambda config: '')
    return kept


def later():
    return time.time() + 1000


class TestStoryRun:
    def test_advance_then_park(self, record):
        # 10203026 is done, 10203027 does not move: tried twice, parked, not tried again
        main = Story(at(10203026), lambda m, s: at(10203027) if s.target.id == 10203026 else None)
        run = main.story_run(later())
        assert main.tries == [10203026, 10203027, 10203027]
        assert (run.steps, run.end) == (1, 'parked')
        assert record.parked.reason == 'no progress' and record.parked.is_at(at(10203027))
        assert '主线停在《风起前夕》' in run.status[0]
        again = Story(at(10203027), lambda m, s: None)
        assert again.story_run(later()).end == 'parked'
        assert again.tries == []

    def test_done_by_hand(self, record):
        record.parked = ParkedStep(102030, 10203028, reason='dungeon', tries=2)
        main = Story(at(10203029), lambda m, s: setattr(m, 'due', True))
        assert main.story_run(later()).end == 'yield'
        assert main.tries == [10203029]

    def test_try_again(self, record):
        record.parked = ParkedStep(102030, 10203028, reason='dungeon', tries=2)
        main = Story(at(10203028), lambda m, s: at(10203029) if s.target.id == 10203028 else None)
        main.config.StoryQuest.TryAgain = True
        run = main.story_run(later())
        assert main.tries[0] == 10203028 and run.steps == 1
        assert main.config.StoryQuest.TryAgain is False

    def test_items_at_once(self, record):
        def play(main, state):
            main.story_blocker = 'items'

        main = Story(at(10203027), play)
        assert main.story_run(later()).end == 'parked'
        assert len(main.tries) == 1 and record.parked.reason == 'items'

    def test_stuck_counts(self, record):
        def play(main, state):
            raise GameStuckError('Wait too long')

        main = Story(at(10203027), play)
        assert main.story_run(later()).end == 'parked', 'back in the world by itself: no restart, no task failure'
        assert len(main.tries) == 2 and record.parked.reason == 'stuck'

    def test_crash_counts(self, record):
        # Each run dies in the step (a restart): the third one does not start it
        def play(main, state):
            raise ZeroDivisionError

        for _ in range(2):
            with pytest.raises(ZeroDivisionError):
                Story(at(10203027), play).story_run(later())
        main = Story(at(10203027), play)
        assert main.story_run(later()).end == 'parked' and main.tries == []

    def test_game_gone_is_no_try(self, record):
        def play(main, state):
            raise GameNotRunningError

        with pytest.raises(GameNotRunningError):
            Story(at(10203027), play).story_run(later())
        assert record.parked.tries == 0

    def test_lost_in_dungeon(self, record):
        # Into the dungeon, lost, out at its entrance: one try, and she ends in the world
        def play(main, state):
            main.dungeon = not main.dungeon
            if main.dungeon:
                return at(10203101)
            main.story_blocker = 'fight'
            return at(10203028)

        main = Story(at(10203028), play)
        run = main.story_run(later())
        assert run.end == 'parked' and record.parked.reason == 'fight'
        assert main.tries == [10203028, 10203101]

    def test_dungeon_is_left(self, record):
        def play(main, state):
            main.dungeon = True
            return at(10203101) if state.target.id == 10203028 else None

        main = Story(at(10203028), play)
        assert main.story_run(later()).end == 'parked'
        assert main.left == 1 and not main.dungeon
        assert record.parked.is_at(at(10203028)), 'what the tracker shows outside'

    def test_yield(self, record):
        main = Story(at(10203027), lambda m, s: None)
        main.due = True
        assert main.story_run(later()).end == 'yield' and main.tries == []
        # In the middle of a dungeon it goes on until its step is over
        main = Story(at(10203101), lambda m, s: (setattr(m, 'dungeon', False), at(10203029))[1])
        main.due = main.dungeon = True
        assert main.story_run(later()).end == 'yield' and main.tries == [10203101]

    def test_stop_in_a_dungeon(self, record, monkeypatch):
        # The player stops in the middle of it: out at once, and the step keeps its one try
        monkeypatch.setattr(story, 'turn_stopped', lambda config: main.stopped)
        monkeypatch.setattr(story, 'time_up', lambda deadline: main.stopped)

        def play(main, state):
            main.dungeon = main.stopped = True
            return at(10203101)

        main = Story(at(10203028), play)
        main.stopped = False
        assert main.story_run(later()).end == 'time'
        assert main.tries == [10203028] and main.left == 1
        assert record.parked.tries == 0 and not record.parked.reason

    def test_time_in_a_dungeon(self, record, clock):
        # The time is over in the middle of it: on for STORY_DUNGEON_GRACE, not for ever
        steps = [10202103, 10202104]

        def play(main, state):
            clock.tick(story.STORY_DUNGEON_GRACE * .6)
            return at(steps[len(main.tries) % 2])

        main = Story(at(10202103), play)
        main.dungeon = True
        assert main.story_run(time.time() - 1).end == 'time'
        assert len(main.tries) == 2 and main.left == 1


class TestDungeonHud:
    @image('story/dungeon_mine.webp')
    def test_mine(self, main: StoryQuest):
        # Inside 灯炭矿场: a door instead of the menu, the tracker and the marker of the world
        assert main.is_story_dungeon() and main.is_story_hud() and not main.is_in_main()
        main.device.screenshot = lambda: main.device.image
        assert main.story_tracker().target == QuestTarget.find(10202103)

    @image('base/world_day.webp')
    def test_world(self, main: StoryQuest):
        assert not main.is_story_dungeon() and main.is_story_hud()
        assert main.story_leave() and not main.device.clicks

    @image('story/quest_teleport_dialog.webp')
    def test_dialogs(self, main: StoryQuest):
        assert not main.handle_dialog(story.LEAVE_DIALOGS)
        assert main.handle_quest_popup()

    def test_dialog_words(self):
        assert story.is_dialog('确定退出副本?', story.LEAVE_DIALOGS)
        assert story.is_dialog('ダンジョンから退出しますか？', story.LEAVE_DIALOGS)
        assert story.is_dialog('目的地付近にワープしますか', story.QUEST_DIALOGS)
        assert not story.is_dialog('是否要离开家园？', story.LEAVE_DIALOGS)


class TestDecision:
    @image('story/quest_teleport_dialog.webp')
    def test_dialog(self, main: StoryQuest):
        assert main.is_decision(), 'a 确认 button is never tapped blindly'

    @image('story/dialogue.webp')
    def test_dialogue(self, main: StoryQuest):
        assert not main.is_decision()


class TestChoice:
    @image('story/dialogue_choice.webp')
    def test_first(self, main: StoryQuest, monkeypatch):
        # 看她干点别的 / 等会再见 next to SKIP: SKIP first, the first answer once SKIP does not go past it
        monkeypatch.setattr(main, 'story_capture', lambda name: None)
        assert main.handle_story_skip(interval=0)
        assert [str(c) for c in main.device.clicks] == ['STORY_SKIP']
        main._choice_timer = SimpleNamespace(started=lambda: True, reached=lambda: True, clear=lambda: None)
        main._choice_skips = story.STORY_CHOICE_SKIPS
        assert main.handle_story_skip(interval=0)
        x1, y1, x2, y2 = main.device.clicks[-1].button
        assert y1 < 363 < y2 and y2 < 390, 'the row 看她干点别的'

    @image('story/dialogue.webp')
    def test_none(self, main: StoryQuest):
        assert not main.handle_story_choice()

    @image('base/world_day.webp')
    def test_world(self, main: StoryQuest):
        assert not main.handle_story_choice()


class TestDungeonFight:
    def test_kill(self):
        from tasks.story.objective import step_objectives
        boss = at(10203101)
        assert story.is_kill(step_objectives(boss.quest, boss.step, boss.target)[0])
        talk = at(10203027)
        assert not story.is_kill(step_objectives(talk.quest, talk.step, talk.target)[0])

    def test_name(self):
        # The boss of the quest is no special kibo by its prefix, a 异色 one still is
        from tasks.combat.boss_catch import boss_name_is_special
        boss = story.QuestBoss(cn=QuestTarget.find(10203101).cn)
        assert not boss_name_is_special('苏亚化的雷冠牦', boss=boss)
        assert boss_name_is_special('异色雷冠牦', boss=boss)

    @image('story/dungeon_mine.webp')
    def test_quiet(self, main: StoryQuest):
        assert not main.is_dungeon_fight()
