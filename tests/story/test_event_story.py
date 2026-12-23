"""The quests of tab 活动任务: the tab, the marker, the part inside the story dungeon, their place in SideQuest"""
import cv2
import pytest
from alasio.base.image.imfile import image_load
from alasio.ext import env
from alasio.testing.screenshot import image
from alasio.testing.screenshot_device import ScreenshotDevice

from module.base.lang import set_game_lang
from module.config.config import Config
from module.ui.draggable_list import DragList
from tasks.story import side_story
from tasks.story.event_story import EventQuest, event_opening_part, event_quest_state, match_event_quest
from tasks.story.journal import QUEST_TAB, QUEST_TAB_SIDE_LEFT, QuestJournal
from tasks.story.keywords import Quest, QuestType
from tasks.story.marker import quest_marker, tracker_image
from tasks.story.side_story import SideQuest, SideQuestRun, SideQuestSkipStore
from tasks.story.story import StoryQuest
from tasks.story.tracker import OCR_TRACKER, QuestState, TrackerEntry, tracker_entries
from tests.sim import SimDevice

# 开幕，狩猎盛典！ in the world, and its part of the same name in dungeon 10082
OPENING, INSIDE = Quest.find(900001), Quest.find(900002)
# 「星冕杯」 大赛, a side quest by type
CUP = Quest.find(403002)


def entry(quest, text):
    return TrackerEntry(name=quest.cn, colour=0, lines=[text])


class TestTab:
    @image('story/journal_event.webp')
    def test_event(self, main: SideQuest):
        assert QUEST_TAB.get(main) == 'event'
        assert main.journal_side_empty()

    @image('story/journal_side.webp')
    def test_side(self, main: QuestJournal):
        assert QUEST_TAB.get(main) == 'side'

    @image('story/journal_main.webp')
    def test_main(self, main: QuestJournal):
        assert QUEST_TAB.get(main) == 'main'

    @image('story/journal_event.webp')
    def test_click_side(self, main: QuestJournal):
        # Its icon stands where the pill of the selected tab is not
        clicks = []
        main.device.click = clicks.append
        QUEST_TAB.click('side', main)
        assert clicks == [QUEST_TAB_SIDE_LEFT] and QUEST_TAB_SIDE_LEFT.area[2] < 734

    @image('story/journal_main.webp')
    def test_click_side_from_main(self, main: QuestJournal):
        clicks = []
        main.device.click = clicks.append
        QUEST_TAB.click('side', main)
        assert clicks and clicks != [QUEST_TAB_SIDE_LEFT]


class TestMarker:
    @image('base/world_day.webp')
    def test_event_marker(self, main: StoryQuest):
        # The game's icon drawn on a view of the CN client. On the JP client: TestScene
        assert quest_marker(main.device.image, 4) is None
        icon = cv2.imread(f'{env.PROJECT_ROOT}/{QuestType.find(4).map_icon_file}', cv2.IMREAD_UNCHANGED)
        icon = cv2.resize(icon, None, fx=0.6, fy=0.6, interpolation=cv2.INTER_AREA)
        height, width = icon.shape[:2]
        x, y = 700, 300
        view = main.device.image = main.device.image.copy()
        part = view[y:y + height, x:x + width]
        alpha = icon[:, :, 3:] / 255
        view[y:y + height, x:x + width] = icon[:, :, 2::-1] * alpha + part * (1 - alpha)
        marker = quest_marker(view, 4)
        assert marker.point == pytest.approx((x + width / 2, y + height / 2), abs=4)
        assert quest_marker(view, 1) is None and quest_marker(view, 2) is None


class TestState:
    def test_match(self):
        assert match_event_quest(OPENING.cn) == OPENING
        assert match_event_quest(OPENING.cn, inside=True) == INSIDE
        assert match_event_quest('美食更胜言语') is None

    def test_same_line_in_and_out(self):
        # 前往冒险公会 is the line of both
        for quest, inside in ((OPENING, False), (INSIDE, True)):
            state = event_quest_state(entry(quest, '前往冒险公会'), inside=inside)
            assert state.quest == quest and state.target.quest == quest.id

    def test_second_step(self):
        state = event_quest_state(entry(INSIDE, '查看源千代的情况'), inside=True)
        assert state.quest == INSIDE and state.target.id == 90000202

    def test_no_event_quest(self):
        assert event_quest_state(entry(Quest.find(203004), '前往冒险公会')) is None


@pytest.fixture
def project(tmp_path, monkeypatch):
    from module.config.config_file import ConfigFile
    monkeypatch.setattr(side_story, 'ConfigFile', lambda config, name: ConfigFile(config, name, folder=str(tmp_path)))


class TestScene:
    """The story dungeon of 开幕，狩猎盛典！ on the JP client: the first marker ahead, the second one behind her"""

    @pytest.mark.parametrize('frame, target, distance, behind', [
        ('jp_event_scene', 90000201, 23, False), ('jp_event_behind', 90000202, 23, True)])
    def test_step_and_marker(self, frame, target, distance, behind):
        set_game_lang('jp')
        try:
            picture = image_load(f'{env.PROJECT_ROOT}/collection/story/{frame}.webp')
            main = EventQuest(Config('template'), device=ScreenshotDevice(picture))
            main.side_begin(OPENING)
            assert main.is_story_dungeon() and not main.is_story_over()
            box = tracker_image(picture, 4)
            state, = [main.side_state(e) for e in tracker_entries(box, OCR_TRACKER.detect_and_ocr(box))]
            assert state.quest == INSIDE and state.target.id == target and main.side_is_active(state.quest)
            marker = quest_marker(picture, 4)
            assert marker.distance == distance and (abs(marker.bearing) > 150) is behind
        finally:
            set_game_lang('cn')

    @image('event/sim/sim_hub_60001.webp')
    def test_page_of_the_event_is_no_scene(self, main: EventQuest, clock):
        # Its buttons start a run: no tap on it, whatever loop sees it first
        assert main.is_story_over() and main.story_state() is None
        assert main.handle_story_scene()
        state = QuestState(quest=INSIDE, target=INSIDE.target_keywords[1], text='')
        assert not main.story_act(state)
        assert not main.device.clicks


@pytest.mark.usefixtures('project')
class TestOpening:
    """From the question of the event's page to the end of its quest"""

    def play(self, monkeypatch, clock, loads=True, blocker='', over=True):
        main = EventQuest(Config('template'), device=SimDevice(clock))
        steps = [QuestState(quest=INSIDE, target=t, text=t.cn) for t in INSIDE.target_keywords]
        begun = clock.perf_counter()
        main.at, main.left = 0, 0
        inside = lambda: loads and clock.perf_counter() - begun > 40 and main.at < len(steps) and not main.left
        main.is_story_dungeon = inside
        main.is_story_over = lambda: over and main.at == len(steps)
        main.ui_additional = lambda: False
        main.story_state = lambda: steps[main.at] if inside() else None
        main.story_capture = lambda name: None

        def step(state):
            if blocker:
                main.story_blocker = blocker
            else:
                main.at += 1

        def leave():
            main.left += 1
        main.story_step, main.story_leave = step, leave
        return main, main.event_opening_run(OPENING, None)

    def test_to_the_end(self, monkeypatch, clock):
        main, done = self.play(monkeypatch, clock)
        assert done and main.at == 2 and not main.left

    def test_page_does_not_come(self, monkeypatch, clock):
        # The next look at the event tells
        assert self.play(monkeypatch, clock, over=False)[1]

    def test_does_not_load(self, monkeypatch, clock):
        main, done = self.play(monkeypatch, clock, loads=False)
        assert not done and not main.at

    def test_step_not_done(self, monkeypatch, clock):
        main, done = self.play(monkeypatch, clock, blocker='no_marker')
        assert not done and main.left == 1
        assert SideQuestSkipStore(main.config).is_skipped(OPENING.id)

    def test_part_in_the_data(self):
        assert event_opening_part(OPENING) == INSIDE
        assert event_opening_part(Quest.find(404002)) == Quest.find(404001)
        assert event_opening_part(Quest.find(401002)) is None and event_opening_part(None) is None


@pytest.mark.usefixtures('project')
class TestPlayerQuest:
    """「星冕杯」 大赛 opens duels against other players"""

    @image('story/journal_event_cup.webp')
    def test_told_once(self, main: EventQuest, monkeypatch):
        sent = []
        monkeypatch.setattr('module.notify.send', lambda config, event, title, lines: sent.append(title))
        monkeypatch.setattr(main, 'ui_ensure', lambda page: None)
        monkeypatch.setattr(QUEST_TAB, 'set', lambda state, main: True)
        monkeypatch.setattr(DragList, 'insight', lambda self, main, find, **_: find())
        for _ in range(2):
            assert main.journal_side_list() == []
        assert len(sent) == 1 and CUP.cn in sent[0]

    def test_kept_over_the_days(self):
        config = Config('template')
        store = SideQuestSkipStore(config, day='2026-12-23')
        store.told.append(CUP.id)
        store.save()
        assert SideQuestSkipStore(config, day='2026-12-24').told == [CUP.id]
        assert SideQuestSkipStore(config, day='2026-12-24').told == [CUP.id]


class TestRun:
    def test_after(self):
        first = SideQuestRun(steps=2, quests=['a'], skipped={'b': 'fight'}, end='retry')
        run = SideQuestRun(steps=1, quests=['c'], end='done').after(first)
        assert (run.steps, run.quests, run.skipped, run.end) == (3, ['a', 'c'], {'b': 'fight'}, 'retry')
        assert SideQuestRun(end='time').after(first).end == 'time'
        assert SideQuestRun(end='done').after(None).end == 'done'
