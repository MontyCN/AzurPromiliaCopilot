from alasio.testing.screenshot import image

from tasks.map.keywords import MapRegion, Teleport, WorldGate, closed_gates
from tasks.story.keywords import Quest, QuestStep, QuestTarget
from tasks.story.objective import step_objectives
from tasks.story.progress import main_chain, story_done
from tasks.story.story import StoryQuest
from tasks.story.tracker import QuestState


def state(quest, step):
    step = QuestStep.find(step)
    return QuestState(quest=Quest.find(quest), target=QuestTarget.find(step.targets[0]), text='')


class TestProgress:
    def test_chain(self):
        chain = main_chain()
        assert len(chain) == 26
        assert chain[0] == 106001 and chain[-1] == 102035
        assert chain.index(106016) < chain.index(107016) < chain.index(108016) < chain.index(106017)

    def test_done(self):
        done = story_done(state(106016, 1620))
        assert done('2007#106015') is True
        assert done('2007#106016') is False, 'the quest being done'
        assert done('12045#106016#15') is True, 'an earlier node of the quest'
        assert done('12045#106016#36') is False, 'a later node'
        assert done('12045#106019#4') is False, 'a later quest'
        # What it cannot tell is unknown, not "not met": a gate it decides stays up
        assert done('13044#1') is None
        assert done('2007#206047') is None, 'a side quest'
        assert done('12045#106016#999') is None, 'a node the graph does not have'

    def test_story_part(self):
        # Inside the story dungeon 10067 (于百约前祈愿 500017) the story stands at 曾忘却的真相 step 1821
        done = story_done(state(500017, 10004201))
        assert done('2007#106027') is True
        assert done('2007#106018') is False
        assert done('12045#106019#4') is False

    def test_gate(self):
        # The storm wall before 迹影崖谷 (露米: 那边看起来很不妙) stands until 歧路分途 node 4
        gate = WorldGate.find(200943)
        assert gate.regions == (100005,)
        early = story_done(state(106016, 1601))
        assert gate in closed_gates(100000, early)
        late = story_done(state(106020, 2001))
        assert gate not in closed_gates(100000, late)
        # 迹影崖谷·星脉节点 is behind it, 倚风林地·星脉节点 is not
        assert MapRegion.at(100000, *Teleport.find(1000005).position).id == 100005
        assert gate.covers(*Teleport.find(1000005).position)
        assert not gate.covers(*Teleport.find(1000002).position)


class TestFollowPath:
    def test_miti(self):
        # 跟随米蒂: 米蒂's tree walks path 100100 from the tracked point
        quest = Quest.find(106016)
        objective = step_objectives(quest, QuestStep.find(1621))[0]
        assert objective.path == 100100
        assert len(objective.path_points) >= 2
        assert objective.path_points[0][0] == 601.85


class TestRecord:
    def test_save_load(self, tmp_path, monkeypatch):
        from module.config import config_file
        from tasks.story.progress import story_condition, story_load, story_save
        real = config_file.ConfigFile

        def config_file_tmp(config, name, version=1, folder=None):
            return real(config, name, version=version, folder=str(tmp_path))

        monkeypatch.setattr(config_file, 'ConfigFile', config_file_tmp)
        assert story_load('test') is None
        assert story_condition('test')('12045#106019#4') is None, 'never read: unknown'
        story_save('test', state(106016, 1620))
        loaded = story_load('test')
        assert loaded.quest == Quest.find(106016)
        assert loaded.target == QuestTarget.find(1620)
        done = story_condition('test')
        assert done('12045#106019#4') is False
        assert done('2007#106015') is True

    @image('base/world_day.webp')
    def test_nav_condition(self, main: StoryQuest, tmp_path, monkeypatch):
        # The walks' world gates answer from the saved story (MapControl.nav_condition), the new step once saved
        from module.config import config_file
        from tasks.story.progress import story_save
        real = config_file.ConfigFile

        def config_file_tmp(config, name, version=1, folder=None):
            return real(config, name, version=version, folder=str(tmp_path))

        monkeypatch.setattr(config_file, 'ConfigFile', config_file_tmp)
        storm = WorldGate.instances[200943]
        assert main.nav_condition('12045#106019#4') is None, 'never read: unknown'
        assert storm in main.nav_gates_closed(100000)
        story_save(main.config, state(106016, 1620))
        main.story_tracker = lambda: state(102015, 10201503)
        main.journal_main = lambda: None
        assert main.story_state().quest.id == 102015
        assert main.nav_condition('12045#106019#4') is True
        assert storm not in main.nav_gates_closed(100000)


class TestResolve:
    @image('base/world_day.webp')
    def test_scene_goto_done(self, main: StoryQuest):
        # 跟随小麦穗游览弗利斯城 is 10201514 (go to 弗利斯城邦: the quest moves her out of the manor), 10201515 (the
        # follow) and 10201516: on 弗利斯城邦 already, the go-to is done (live 12-04: taken for the go-to, the follow
        # was walked at as a fixed marker)
        from tasks.map.keywords import MapPlane
        from tasks.story.story import scene_goto
        from tasks.story.tracker import same_text
        quest = Quest.find(102015)
        target = QuestTarget.find(10201514)
        assert scene_goto(quest, target) == 101000
        assert scene_goto(quest, QuestTarget.find(10201515)) == 0
        read = QuestState(quest=quest, target=target, text='跟随小麦穗游览弗利斯城',
                          candidates=same_text(quest, target))
        main.story_progress = QuestState(quest=quest, target=QuestTarget.find(10201513))
        main.world_position = lambda: (MapPlane.find(101000), (180., 625.))
        assert main.story_resolve(read).target.id == 10201515
        # Still inside the manor: the go-to is the open step
        main.world_position = lambda: None
        assert main.story_resolve(read).target.id == 10201514

    @image('base/world_day.webp')
    def test_after_progress(self, main: StoryQuest, tmp_path, monkeypatch):
        # 前往庄园 is the line of 10201026 and 10201027; StoryQuest did 10201027 last: not back to 10201026
        from tasks.story.tracker import same_text
        quest = Quest.find(102010)
        target = QuestTarget.find(10201026)
        candidates = same_text(quest, target)
        assert [t.id for t in candidates] == [10201026, 10201027]
        read = QuestState(quest=quest, target=target, text='前往庄园', candidates=candidates)
        main.story_progress = QuestState(quest=quest, target=QuestTarget.find(10201027))
        assert main.story_resolve(read).target.id == 10201027
        # Before them: the first of the two
        main.story_progress = QuestState(quest=quest, target=QuestTarget.find(10201024))
        assert main.story_resolve(read).target.id == 10201026


class TestRunEnd:
    @image('base/world_day.webp')
    def test_left_indoors(self, main: StoryQuest, monkeypatch):
        # A run blocked inside 弗利斯领主家 says where it left her: the next World task takes her out
        # (coordinator 12-04)
        import time
        from tasks.map.keywords import MapPlane
        from tasks.story import story
        main.story_state = lambda: state(102015, 10201513)

        def step(st):
            main.story_indoors = MapPlane.find(263000)
            main.story_blocker = 'scene'

        main.story_step = step
        main.story_capture = lambda name: None
        main.world_locate = lambda timeout=None: None
        main.story_yields = lambda: False
        monkeypatch.setattr(story, 'parked_load', lambda config: None)
        monkeypatch.setattr(story, 'parked_save', lambda config, parked: None)
        run = main.story_run(time.time() + 60)
        assert run.end == 'parked'
        assert run.indoors == '弗利斯领主家'
        assert 'indoors=弗利斯领主家' in str(run)

    @image('base/world_day.webp')
    def test_inside_from_outside(self, main: StoryQuest):
        # 回到大厅与伙伴们讨论一下 with 前往弗利斯领主家 under it: the target is inside, she is outside
        # (production 12-04)
        st = state(102015, 10201513)
        st.goto = '弗利斯领主家'
        walked, entered = [], []
        main.story_walk_marker = lambda *args, **kwargs: walked.append(1)
        # The quest panel's teleport did not take her in
        main.story_enter = lambda s: entered.append(s) or False
        main.story_step(st)
        assert entered and main.story_blocker == 'outside'
        assert not walked
        # It did: the marker inside (the HUD of the test stays as it is)
        main.device.screenshot = lambda: main.device.image
        main.story_blocker = ''
        main.story_enter = lambda s: True
        main.story_act = lambda *args, **kwargs: False
        main.story_step(st)
        assert walked and not main.story_blocker


class TestEnter:
    @image('story/quest_panel.webp')
    def test_panel(self, main: StoryQuest):
        # A tap on the quest in the HUD tracker: the big map on its target, the quest's panel with 前往 (live 12-04)
        from assets.story.quest.asset import QUEST_PANEL_GOTO
        assert main.appear(QUEST_PANEL_GOTO)

    @image('story/quest_teleport_dialog.webp')
    def test_teleport_dialog(self, main: StoryQuest):
        # 当前并未身处「弗利斯领主家」，是否传送至附近? : the game's free teleport, confirmed
        assert main.handle_quest_popup()
        assert [str(c) for c in main.device.clicks] == ['POPUP_CONFIRM']
