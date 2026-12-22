from alasio.testing.screenshot import image

from assets.trial.asset import GUIDE_MAP_LEVEL, LEVEL_CURRENT, LEVEL_ENABLE
from tasks.map.keywords import MapPlane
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


class TestAbsent:
    @image('trial/bigmap_level_1.webp')
    def test_second_day(self, main: WorldTrial, monkeypatch):
        # A row missed once does not close the trial for ever: a second day has to agree
        from tasks.trial import trial
        main.config.WorldTrial.Absent = ''
        monkeypatch.setattr(trial, 'game_day', lambda: '2026-12-22')
        assert not main.trial_absent(3)
        assert not main.trial_absent(3)
        monkeypatch.setattr(trial, 'game_day', lambda: '2026-12-23')
        assert not main.trial_absent(4)
        monkeypatch.setattr(trial, 'game_day', lambda: '2026-12-24')
        assert main.trial_absent(4)
