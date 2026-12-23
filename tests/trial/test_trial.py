from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from alasio.testing.screenshot import image

from assets.trial.asset import GUIDE_MAP_LEVEL, LEVEL_CURRENT, LEVEL_ENABLE
from module.config.config import Config
from module.config.config_file import ConfigFile
from module.exception import GameStuckError
from tasks.map.keywords import MapPlane
from tasks.story import side_journal
from tasks.trial.level import MAP_LEVELS, MapLevelRecord, level_name, map_level_species
from tasks.trial.trial import WorldTrial, trial_goal, trial_quests


class TestData:
    def test_trials(self):
        quests = trial_quests()
        # ·六 has no step in this client
        assert [q.id for q in quests] == [400201, 400202, 400203, 400204, 400205]
        assert [q.level for q in quests] == [25, 50, 60, 70, 75]

    def test_goals(self):
        goals = {q.id: trial_goal(q) for q in trial_quests()}
        assert goals[400201].plane == 100000 and goals[400201].position == (-238.87, -447.17)
        # The graph of ·二 names the step of ·一 on its dungeon: found by the dungeon
        assert goals[400202].plane == 100000 and goals[400202].position == (367.02, -292.68)
        assert goals[400202].height == 153.3
        assert all(goals[q].plane == 101000 for q in (400203, 400204, 400205))
        assert MapPlane.find(101000) is not None

    def test_levels(self):
        assert MAP_LEVELS[100000][1][:2] == (1, 50)
        assert MAP_LEVELS[100000][3][:2] == (50, 80)
        # 弗利斯城邦 starts at II
        assert min(MAP_LEVELS[101000]) == 2
        assert level_name(3) == 'III' and level_name(0) == '0'

    def test_species(self):
        assert map_level_species(100000, 1) == set()
        species = map_level_species(100000, 2)
        assert len(species) == 12 and 500004 in species
        assert map_level_species(100000, 3) == species
        assert map_level_species(101000, 3) == set()


class TestRecord:
    def test_roundtrip(self, tmp_path):
        record = MapLevelRecord('apc')
        record.file.file = str(tmp_path / 'apc.map_level.json')
        assert record.pending() == {}
        record.set(100000, 1)
        record.set(101000, 2)
        assert record.pending() == {100000: 1, 101000: 2}
        record.clear(100000)
        assert record.pending() == {101000: 2}


class TestMapLevel:
    @image('trial/bigmap_level_1.webp')
    def test_bigmap_1(self, main: WorldTrial):
        assert main.map_level_button() == 1
        assert not main.is_level_page()

    @image('trial/bigmap_level_3.webp')
    def test_bigmap_3(self, main: WorldTrial):
        assert main.map_level_button() == 3

    @image('trial/page_select_1.webp')
    def test_page_select(self, main: WorldTrial):
        # III is the current level, I selected: 启用该难度
        assert main.is_level_page()
        assert main.map_level_selected() == 1
        assert main.appear(LEVEL_ENABLE) and not main.appear(LEVEL_CURRENT)
        assert main.map_level_button() == 0

    @image('trial/page_current_3.webp')
    def test_page_current(self, main: WorldTrial):
        assert main.is_level_page()
        assert main.map_level_selected() == 3
        assert main.appear(LEVEL_CURRENT) and not main.appear(LEVEL_ENABLE)

    @image('trial/guide_map_level.webp')
    def test_guide(self, main: WorldTrial):
        # The guide of the first trial on the big map, the map at II
        assert main.appear(GUIDE_MAP_LEVEL)
        assert main.map_level_button() == 2


class TestTracked:
    """The side quest the player tracks is tracked again after the trials"""

    def make(self, tmp_path, monkeypatch, results):
        monkeypatch.setattr(side_journal, 'ConfigFile',
                            lambda config, name: ConfigFile(config, name, folder=str(tmp_path)))
        main = WorldTrial(Config('template', task='WorldTrial'), device=SimpleNamespace(
            stuck_record_clear=lambda: None, click_record_clear=lambda: None))
        main.config.override(WorldTrial_Done=0)
        monkeypatch.setattr(type(main.config), 'task_delay', lambda self, **kwargs: None, raising=False)
        main.tracked, main.played = '米蒂的成人礼', []
        main.combat_leftover = main.map_level_restore = main.ui_goto_main = main.trial_levels_note = lambda: None
        main.player_level_get = lambda: 60
        main.journal_tracked = lambda: main.tracked
        main.world_goto = lambda *args, **kwargs: True
        main.trial_enter = lambda: True
        main.trial_leave = main.combat_defeat_exit = lambda: None

        def track(names):
            main.tracked = names
            return True

        def trial_track(quest):
            main.tracked = quest.cn
            return True

        def execute():
            main.played.append(main.tracked)
            result = results.pop(0)
            if isinstance(result, Exception):
                raise result
            return result
        main.track, main.trial_track, main.combat_execute = track, trial_track, execute
        return main

    @pytest.mark.parametrize('results', [[True, True, True], [True, False], [ValueError('own')]])
    def test_put_back(self, tmp_path, monkeypatch, results):
        error = isinstance(results[0], Exception)
        count = len(results)
        main = self.make(tmp_path, monkeypatch, results)
        with pytest.raises(ValueError) if error else nullcontext():
            main.run()
        assert main.played == [quest.cn for quest in trial_quests()[:count]]
        assert main.tracked == '米蒂的成人礼' and main.track_note().name is None

    def test_left_by_a_stuck_game(self, tmp_path, monkeypatch):
        main = self.make(tmp_path, monkeypatch, [GameStuckError('stuck'), False])
        with pytest.raises(GameStuckError):
            main.run()
        assert main.track_note().name == '米蒂的成人礼'
        main.run()
        assert main.tracked == '米蒂的成人礼' and main.track_note().name is None

    def test_all_done(self, tmp_path, monkeypatch):
        # Every day after the last trial: the quest log is not opened for it
        main = self.make(tmp_path, monkeypatch, [])
        main.config.override(WorldTrial_Done=5)
        main.journal_tracked = None
        main.run()
        assert main.played == []


class TestTrialFight:
    @image('trial/trial_start.webp')
    def test_start(self, main: WorldTrial):
        assert main.is_combat_executing()
        assert main.combat_execute_end() is None

    @image('trial/won_auto_exit.webp')
    def test_won(self, main: WorldTrial):
        assert main.is_combat_executing()
        assert main.combat_execute_end() is True


class TestHold:
    def make(self, tmp_path, monkeypatch, level, fail_back=False):
        from tasks.trial import level as level_module
        from tasks.trial.level import MapLevel
        monkeypatch.setattr(level_module, 'ConfigFile', lambda config, name: _File(tmp_path / f'apc.{name}.json'))
        main = MapLevel.__new__(MapLevel)
        main.config = 'apc'
        state = {'level': level, 'sets': []}
        main.map_level_get = lambda plane: state['level']

        def set_level(plane, wanted):
            state['sets'].append(wanted)
            if fail_back and wanted != 2:
                return False
            state['level'] = wanted
            return True

        main.map_level_set = set_level
        return main, state

    def test_hold_and_back(self, tmp_path, monkeypatch):
        main, state = self.make(tmp_path, monkeypatch, 1)
        with main.map_level_hold(100000, 2) as ok:
            assert ok and state['level'] == 2
            # Written down while held: a crash here is put back by the restart
            assert MapLevelRecord('apc').pending() == {100000: 1}
        assert state['level'] == 1 and MapLevelRecord('apc').pending() == {}

    def test_back_fails(self, tmp_path, monkeypatch):
        main, state = self.make(tmp_path, monkeypatch, 1, fail_back=True)
        with main.map_level_hold(100000, 2):
            pass
        # Not back: left for map_level_restore()
        assert MapLevelRecord('apc').pending() == {100000: 1}
        main.map_level_set = lambda plane, wanted: True
        assert main.map_level_restore()
        assert MapLevelRecord('apc').pending() == {}

    def test_a_level_without_templates_is_not_asked_for_again(self, tmp_path, monkeypatch):
        main, state = self.make(tmp_path, monkeypatch, level=3)
        MapLevelRecord('apc').set(100000, 5)
        assert main.map_level_restore()
        assert state['level'] == 3 and MapLevelRecord('apc').pending() == {}


class _File:
    def __init__(self, path):
        self.file = str(path)

    def exists(self):
        import os
        return os.path.exists(self.file)

    def load(self):
        import json
        with open(self.file) as f:
            return json.load(f)

    def save(self, data):
        import json
        with open(self.file, 'w') as f:
            json.dump(data, f)
