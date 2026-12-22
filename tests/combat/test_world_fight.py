import numpy as np
import pytest
from alasio.testing.screenshot_device import ScreenshotDevice

from module.config.config import Config
from tasks.combat.field import FieldCombat
from tasks.combat.world_fight import WorldFight, WorldFightOver, elite_options
from tasks.daily.activity import QuestRow
from tasks.daily.keywords import ActivityQuest
from tasks.map.route.record import RouteRecord
from tasks.map.world.world import DONE, FAILED, World
from module.config.config_file import ConfigFile

pytestmark = pytest.mark.usefixtures('activity_unread')


class TestWorldFight:
    def test_elites(self):
        names = {b.name: b.cn for b in elite_options()}
        assert names['WorldBoss_1001017'] == '钻山蜥'
        assert names['WorldBoss_1001010'] == '菜鸡'
        assert all(b.kind == 'elite' for b in elite_options())

    def test_hooks(self):
        # The field fight answers the interruptions of the world navigation
        assert WorldFight.is_world_combat is FieldCombat.is_world_combat
        assert WorldFight.handle_world_combat is FieldCombat.handle_world_combat
        # WorldFight remembers a fight on the way near the elite
        assert WorldFight.handle_walk_combat is not FieldCombat.handle_walk_combat
        assert World.is_world_combat is not FieldCombat.is_world_combat


class StubWorldFight(WorldFight):
    """WorldFight without the device: the activity page gives `quests`, each fight gives `results`"""

    def __init__(self, quests=None, results=()):
        super().__init__(config=Config('template', task='WorldFight'),
                         device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)))
        self.quests = quests or {}
        self.results = list(results)
        self.fights = []
        self.provokes = []
        self.delays = []
        self.teleport_locked = set()

    def activity_tab_set(self, tab):
        pass

    def activity_sweep(self, tab):
        return self.quests.get(tab, [])

    def world_fight_team_ok(self):
        return True

    def field_fight(self, timeout=240, skip_first_screenshot=True, provoke=False):
        result = self.results.pop(0) if self.results else 'none'
        self.fights.append(result)
        self.provokes.append(provoke)
        return result

    def ui_goto_main(self):
        pass


def row(name, current, state):
    quest = ActivityQuest.find(name)
    return QuestRow(title=quest.cn, current=current, total=quest.target, state=state, button=None, quest=quest)


@pytest.fixture
def stub(monkeypatch):
    main = StubWorldFight()
    monkeypatch.setattr(type(main.config.WorldFightToday), 'update', lambda self: None)
    return main


class TestWorldFightNeed:
    def test_quests_left(self, stub):
        # Nothing done yet today, one elite this week: the weekly asks for two more
        stub.quests = {'daily': [row('ActivityQuest_11', 0, 'goto')],
                       'weekly': [row('ActivityQuest_1009', 1, 'goto')]}
        assert stub.world_fight_quests_left() == 2
        # The daily done (a 危机讨伐 boss), the weekly claimed
        stub.quests = {'daily': [row('ActivityQuest_11', 1, 'claimable')],
                       'weekly': [row('ActivityQuest_1009', 3, 'claimed')]}
        assert stub.world_fight_quests_left() == 0
        # A quest not found on the page: one elite to be sure
        stub.quests = {'daily': [], 'weekly': [row('ActivityQuest_1009', 3, 'claimed')]}
        assert stub.world_fight_quests_left() == 1

    def test_run_nothing_left(self, stub):
        stub.quests = {'daily': [row('ActivityQuest_11', 1, 'claimed')],
                       'weekly': [row('ActivityQuest_1009', 3, 'claimed')]}
        stub.world_fight_hunt = lambda need, record=None: pytest.fail('no hunt when nothing is left')
        stub.run()
        assert stub.fights == []

    def test_run_extra(self, stub):
        # Quests done, two more a day for the drops, one beaten today already
        stub.quests = {'daily': [row('ActivityQuest_11', 1, 'claimed')],
                       'weekly': [row('ActivityQuest_1009', 3, 'claimed')]}
        stub.config.WorldFight.Count = 2
        stub.config.WorldFightToday.set(1)
        wanted = []
        stub.world_fight_hunt = lambda need, record=None: wanted.append(need) or need
        stub.run()
        assert wanted == [1]


class TestWorldFightRoute:
    def test_plans(self, stub, tmp_path):
        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        plans = stub.world_fight_plans(record)
        assert [p.plane for p in plans] == [100000]
        targets = [t for leg in plans[0].legs for t in leg.targets]
        # The ten elites of 新芽山谷, at their spawners
        assert len(targets) == 10
        assert all(t.reborn == '6|60' for t in targets)

    def test_stop(self, stub, tmp_path):
        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        plans = stub.world_fight_plans(record)
        stops = [s for leg in plans[0].legs for s in leg.stops if s.target is not None]
        stub.world_fight_record = record
        stub.world_fight_need = 2
        stub.world_fight_wins = 0
        stub.results = ['none', 'win', 'win']
        # Not there (respawning, or walked to the wrong place): the route goes on
        assert stub.world_fight_stop(stops[0]) == FAILED
        assert stub.world_fight_stop(stops[1]) == DONE
        # Enough: the route stops
        with pytest.raises(WorldFightOver):
            stub.world_fight_stop(stops[2])
        assert stub.world_fight_wins == 2
        assert stub.config.WorldFightToday.Value == 2
        # At its spot an elite is provoked (field_fight's own kibo guard still applies)
        assert stub.provokes == [True, True, True]

    def test_stop_retreat(self, stub, tmp_path):
        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        stops = [s for leg in stub.world_fight_plans(record)[0].legs for s in leg.stops if s.target is not None]
        stub.world_fight_record = record
        stub.world_fight_need = 1
        stub.results = ['retreat']
        with pytest.raises(WorldFightOver):
            stub.world_fight_stop(stops[0])

    def test_beaten_on_way(self, stub, tmp_path):
        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        stops = [s for leg in stub.world_fight_plans(record)[0].legs for s in leg.stops if s.target is not None]
        stub.world_fight_record = record
        stub.world_fight_need = 2
        stub.world_fight_wins = 0
        # The elite met the character 8 m before its spawner, nothing left there
        stub.results = ['win', 'none']
        stub.world_fight_walking = stops[0]
        x, z = stops[0].target.position
        stub.minimap.position = (x + 8., z)
        assert stub.handle_walk_combat()
        assert stub.world_fight_stop(stops[0]) == DONE
        assert stub.world_fight_wins == 1
        # A fight far from the next elite is not counted
        stub.results = ['win', 'none']
        stub.world_fight_walking = stops[1]
        x, z = stops[1].target.position
        stub.minimap.position = (x + 60., z)
        assert stub.handle_walk_combat()
        assert stub.world_fight_stop(stops[1]) == FAILED

    def test_elite_elements_set_and_cleared(self, stub, tmp_path):
        # Known elites pass their game-data element ids to CombatController, cleared afterwards
        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        stops = [s for leg in stub.world_fight_plans(record)[0].legs for s in leg.stops if s.target is not None]
        by_group = {s.target.ref: s for s in stops}
        seen = []

        def capture_fight(timeout=240, skip_first_screenshot=True, provoke=False):
            seen.append(stub.combat_enemy_elements())
            return 'win'

        stub.field_fight = capture_fight
        stub.world_fight_record = record
        stub.world_fight_need = 5
        stub.world_fight_wins = 0

        # 钻山蜥 (9002) = 地 (3,), 音霸蛙 (9009) = 风+雷 (2, 7)
        assert stub.world_fight_stop(by_group[9002]) == DONE
        assert stub.world_fight_stop(by_group[9009]) == DONE
        assert stub.combat_enemy_elements() == ()

        # Walk combat near 音霸蛙 sets its elements, far from the elite keeps ()
        stub.world_fight_walking = by_group[9009]
        x, z = by_group[9009].target.position
        stub.minimap.position = (x + 5., z)
        stub.handle_walk_combat()
        stub.minimap.position = (x + 80., z)
        stub.handle_walk_combat()
        assert seen == [(3,), (2, 7), (2, 7), ()]
        assert stub.combat_enemy_elements() == ()


class TestWorldFightConfirm:
    def test_unconfirmed_win(self, stub):
        # The fight ended with nothing on screen, but the daily quest still asks for its elite: again in an hour
        left = iter([1, 1])
        stub.world_fight_quests_left = lambda: next(left)
        stub.world_fight_hunt = lambda need, record=None: need
        delays = []
        stub.config.task_delay = lambda **kwargs: delays.append(kwargs)
        stub.config.task_call = lambda *args, **kwargs: None
        stub.run()
        assert delays == [{'minute': 60, 'server_update': True}]

    def test_confirmed_win(self, stub):
        left = iter([1, 0])
        stub.world_fight_quests_left = lambda: next(left)
        stub.world_fight_hunt = lambda need, record=None: need
        delays = []
        stub.config.task_delay = lambda **kwargs: delays.append(kwargs)
        stub.config.task_call = lambda *args, **kwargs: None
        stub.run()
        assert delays == [{'server_update': True}]
