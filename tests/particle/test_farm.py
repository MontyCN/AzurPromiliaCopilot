import time
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from alasio.base.timer import Timer
from alasio.testing.screenshot_device import ScreenshotDevice

from module.config.config import Config
from module.config.config_file import ConfigFile
from tasks.combat.field import FieldCombat
from tasks.map.keywords import MapPlane
from tasks.map.route.record import RouteRecord
from tasks.map.route.target import select_targets
from tasks.map.world.world import DONE, FAILED, SKIP, RouteRun
from tasks.particle import farm
from tasks.particle.farm import ParticleFarm, ParticleFarmOver
from tasks.particle.plan import ParticleGain, target_camp
from tasks.stroll.census import Census


class StubParticleFarm(ParticleFarm):
    """ParticleFarm without the device: `reads` are the amounts the game shows, each fight gives `results`"""

    def __init__(self, reads=(), results=()):
        super().__init__(config=Config('template', task='ParticleFarm'),
                         device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)))
        self.reads = list(reads)
        self.results = list(results)
        self.fights = []
        self.teleport_locked = set()
        self.scans = []
        self.delays = []
        self.squads = []

    def particle_read(self):
        return self.reads.pop(0) if self.reads else ({}, {})

    def particle_kibo_scan(self, plane, areas):
        self.scans.append((plane.id, len(areas)))
        return list(areas)

    @property
    def particle_file(self):
        return self.file

    def particle_protected(self, plane):
        return []

    def particle_team_ok(self):
        return True

    def particle_leave_combat(self):
        return getattr(self, 'out_of_fight', True)

    def particle_squad(self, enable):
        self.squads.append(enable)

    def world_teleports_load(self):
        return None

    def world_teleports_save(self, record):
        pass

    def particle_dashboard(self, gain=0):
        self.dashboard_gain = gain

    def field_fight(self, timeout=240, skip_first_screenshot=True, provoke=False):
        result = self.results.pop(0) if self.results else 'none'
        self.fights.append((result, provoke, self.combat_enemies))
        return result

    def ui_goto_main(self):
        pass


def full(value, **changes):
    amounts = {c: value for c in range(700, 709)}
    amounts.update({int(k): v for k, v in changes.items()})
    return amounts


@pytest.fixture
def stub(monkeypatch, tmp_path):
    main = StubParticleFarm()
    main.file = ConfigFile('apc', 'particle', folder=str(tmp_path))
    delays = main.delays
    monkeypatch.setattr(type(main.config), 'task_delay', lambda self, **kw: delays.append(kw), raising=False)
    monkeypatch.setattr(type(main.config), 'task_call', lambda self, *a, **kw: None, raising=False)
    monkeypatch.setattr(RouteRecord, 'for_config',
                        classmethod(lambda cls, name: cls(ConfigFile('apc', 'route', folder=str(tmp_path)))))
    return main


_STOPS = {}


def stops_of(stub, tmp_path):
    """Stops of the 雷 camps of 新芽山谷, planned once"""
    stub.particle_record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
    stub.particle_weights = {705: 1.}
    if not _STOPS:
        plan = stub.particle_plan(MapPlane.find(100000))
        _STOPS['stops'] = [s for leg in plan.legs for s in leg.stops if s.target is not None]
    return _STOPS['stops']


class TestHooks:
    def test_hooks(self):
        assert ParticleFarm.is_world_combat is FieldCombat.is_world_combat
        assert ParticleFarm.handle_walk_combat is not FieldCombat.handle_walk_combat


class TestStop:
    def test_stop_results(self, stub, tmp_path):
        stops = stops_of(stub, tmp_path)
        stub.particle_gain = ParticleGain()
        stub.results = ['win', 'none', 'avoid']
        assert stub.particle_stop(stops[0]) == DONE
        # Nobody there: respawning, no failure day
        assert stub.particle_stop(stops[1]) == SKIP
        # A kibo stayed next to it
        assert stub.particle_stop(stops[2]) == FAILED
        assert stub.particle_gain.cleared == 1
        # Camps are provoked, with their kibo's elements for the controller, cleared afterwards
        assert all(provoke for _, provoke, _ in stub.fights)
        assert stub.fights[0][2] and stub.combat_enemies == ()

    def test_stop_retreat(self, stub, tmp_path):
        stops = stops_of(stub, tmp_path)
        stub.particle_gain = ParticleGain()
        stub.results = ['retreat']
        with pytest.raises(ParticleFarmOver):
            stub.particle_stop(stops[0])

    def test_beaten_on_way(self, stub, tmp_path):
        stops = stops_of(stub, tmp_path)
        stub.particle_gain = ParticleGain()
        stub.results = ['win', 'none']
        stub.particle_walking = stops[0]
        x, z = stops[0].target.position
        stub.minimap.position = (x + 8., z)
        assert stub.handle_walk_combat()
        assert stub.particle_stop(stops[0]) == DONE
        # Far from the next camp, a fight on the way is not that camp
        stub.results = ['win', 'none']
        stub.particle_walking = stops[1]
        x, z = stops[1].target.position
        stub.minimap.position = (x + 60., z)
        assert stub.handle_walk_combat()
        assert stub.particle_stop(stops[1]) == SKIP


class TestNeighbours:
    @pytest.fixture
    def pair(self, stub, tmp_path, monkeypatch):
        """The camp won and the one 19 m next to it, 12-23 20:49"""
        targets = {t.object_id: t for t in select_targets(101000, categories=['enemy_fixed'])}
        won, other = targets[4500046], targets[4500044]
        stub.particle_record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        stub.particle_leg_targets = (won, other)
        stub.here = won.position
        stub.turned, stub.plates = [], []
        stub.height, stub.drift = other.height, 0.

        def update(image):
            place = stub.here and (stub.here[0] + stub.drift, stub.here[1])
            stub.drift *= -1
            stub.minimap.position = place
            return SimpleNamespace(position=place)

        stub.minimap.update = update
        stub.nav_height_here = lambda here: stub.height
        stub.camera_set = lambda bearing, threshold: stub.turned.append(bearing) or True
        stub.field_kibo_plates = lambda: stub.plates
        monkeypatch.setattr(stub.device, 'screenshot', lambda: stub.device.image)
        # A device that does not know when its picture is from
        monkeypatch.setattr(stub.device, 'frame_time', None, raising=False)
        monkeypatch.setattr(farm, 'NEIGHBOUR_SECONDS', 0)
        monkeypatch.setattr(farm, 'PLACE_SECONDS', 0)
        monkeypatch.setattr(farm, 'PLACE_APART', 0)
        monkeypatch.setattr(farm, 'NEIGHBOUR_SKIP', True)
        return stub, won, other

    def test_nothing_there_is_skipped_until_it_respawns(self, pair):
        stub, won, other = pair
        stub.particle_neighbours(won)
        # South of her, the view is turned once
        assert len(stub.turned) == 1 and abs(abs(stub.turned[0]) - 180) < 10
        assert not stub.particle_record.available(other)
        assert stub.particle_record.available(other, now=time.time() + 601)
        assert not stub._field_starting

    def test_a_plate_there_is_gone_to(self, pair):
        stub, won, other = pair
        stub.plates = [object()]
        stub.particle_neighbours(won)
        assert stub.turned and stub.particle_record.available(other)

    @pytest.mark.parametrize('here,up,drift,turns', [
        # No place, around her, too far off, on a ledge, her height not known, two places in turn, the view stays
        (None, 0, 0, True), ((0, 4), 0, 0, True), ((0, 25), 0, 0, True), ((0, 15), 6, 0, True),
        ((0, 15), None, 0, True), ((0, 15), 0, 3, True), ((0, 15), 0, 0, False)])
    def test_a_look_that_does_not_tell_skips_nothing(self, pair, here, up, drift, turns):
        stub, won, other = pair
        stub.here = here and (other.position[0] + here[0], other.position[1] + here[1])
        stub.height, stub.drift = up if up is None else other.height - up, drift
        stub.camera_set = lambda bearing, threshold: turns
        stub.particle_neighbours(won)
        assert stub.particle_record.available(other)

    @pytest.mark.parametrize('heights,height', [([50., 51.], 50.5), ([50., 53.], None), ([None], None), ([], None)])
    def test_her_height_where_a_fight_took_her(self, pair, heights, height):
        """12-24 00:31: the walk did not know it 14 m from where it had ended"""
        stub, _, _ = pair
        stub.height = None
        mesh = SimpleNamespace(candidates=lambda point, radius: range(len(heights)),
                               height=lambda triangle, point: heights[triangle])
        stub.nav_walk = lambda: SimpleNamespace(mesh=mesh)
        assert stub.particle_height((1., 2.)) == height
        stub.nav_walk = lambda: None
        assert stub.particle_height((1., 2.)) is None

    @pytest.mark.parametrize('apart,looks', [(0.06, 10), (0.3, 3), (0.5, 2)])
    def test_two_readings_of_one_moment_prove_no_place(self, pair, monkeypatch, apart, looks):
        """A picture every 60 ms: the reading beside the first one, 14 m off, is of the same moment"""
        stub, won, _ = pair
        monkeypatch.setattr(farm, 'PLACE_APART', 0.5)
        monkeypatch.setattr(farm, 'PLACE_SECONDS', 60)
        times = []
        monkeypatch.setattr(type(stub.device), 'frame_time', property(lambda _: 1000. + len(times) * apart),
                            raising=False)
        wrong = (won.position[0] + 14, won.position[1])

        def update(image):
            times.append(0)
            return SimpleNamespace(position=wrong if len(times) == 1 else won.position)

        stub.minimap.update = update
        assert stub.particle_place() == won.position
        # The wrong one is dropped when it is 0.5 s old, and the next one needs a second as old
        assert len(times) >= looks + 1

    def test_she_is_elsewhere_after_the_turn(self, pair):
        stub, won, other = pair

        def camera_set(bearing, threshold):
            stub.minimap.position = (stub.here[0] + 6, stub.here[1])
            return True

        stub.camera_set = camera_set
        stub.particle_neighbours(won)
        assert stub.particle_record.available(other)

    def test_a_camp_without_a_respawn_time_is_left_alone(self, pair):
        stub, won, other = pair
        stub.particle_leg_targets = (won, replace(other, reborn=''))
        stub.particle_neighbours(won)
        assert not stub.turned

    def test_the_look_is_only_compared_at_first(self, pair, monkeypatch):
        stub, won, other = pair
        lines = {}
        monkeypatch.setattr(farm, 'NEIGHBOUR_SKIP', False)
        monkeypatch.setattr(farm.logger, 'attr', lambda name, text: lines.update({name: str(text)}))
        monkeypatch.setattr(stub, 'particle_capture', lambda name: '')
        stub.particle_neighbours(won)
        assert stub.particle_record.available(other) and lines['ParticleNeighbour'].endswith('would skip')
        stub.particle_gain = ParticleGain()
        stub.results = ['none']
        stub.particle_stop(SimpleNamespace(target=other))
        assert lines['ParticleNeighbourCheck'] == 'the look said would skip, the visit none, plates {}'


class TestRun:
    def test_reached_at_start(self, stub):
        stub.reads = [(full(6000), {})]
        stub.particle_sweep = lambda deadline: pytest.fail('no sweep when every particle is full')
        stub.run()
        assert stub.delays == [{'server_update': True}]
        assert stub.squads == []

    def test_custom_elements(self, stub):
        stub.config.ParticleFarm.ElementMode = 'custom'
        stub.config.ParticleFarm.Elements = ('fire',)
        # Only fire is wanted: water low does not matter once fire is full
        stub.reads = [(full(6000, **{'701': 10}), {})]
        stub.particle_sweep = lambda deadline: pytest.fail('fire is full')
        stub.run()
        assert stub.delays == [{'server_update': True}]

    def test_run_sweeps_and_measures(self, stub, tmp_path):
        stub.reads = [(full(3000), {}), (full(3000, **{'702': 3040, '703': 3010}), {})]
        swept = []

        def sweep(deadline):
            swept.append(deadline.limit)
            stub.particle_gain.add(target_camp(stops_of(stub, tmp_path)[0].target))
            return 'time'

        stub.particle_sweep = sweep
        stub.run()
        assert swept == [stub.config.ParticleFarm.TimeLimit * 60]
        assert stub.squads == [True, False]
        assert stub.dashboard_gain == 50
        # Not full yet and out of time: still due, the next turn
        assert [set(delay) for delay in stub.delays] == [{'target'}]

    def test_unreadable_farms_once_a_day(self, stub):
        # no 元素石炉 in the homestead: nothing tells when it is enough
        swept = []
        stub.particle_sweep = lambda deadline: swept.append(dict(stub.particle_weights)) or 'camps'
        stub.run()
        assert set(swept[0].values()) == {1.}
        assert stub.delays == [{'server_update': True}]
        # the amounts of the last read still tell what is short
        stub.file.save({'cap': 6000, 'amounts': {str(c): n for c, n in full(6000, **{'702': 1500}).items()}})
        stub.run()
        assert {c: w for c, w in swept[1].items() if w} == {702: 0.75}
        # all of them full then, spent since for all we know
        stub.file.save({'cap': 6000, 'amounts': {str(c): n for c, n in full(6000).items()}})
        stub.run()
        assert set(swept[2].values()) == {1.}
        # one good read: again after the camps are back
        stub.reads = [({}, {}), (full(3000), {})]
        stub.run()
        assert stub.delays[-1] == {'minute': 60, 'server_update': True}

    def test_enough(self, stub):
        stub.particle_amounts = full(5990)
        stub.particle_caps = {}
        stub.particle_gain = ParticleGain()
        assert not stub.particle_enough()
        stub.particle_gain.particles = {c: 10. for c in range(700, 709)}
        assert stub.particle_enough()
        # Unknown amounts: never enough by estimate, the time budget ends the run
        stub.particle_amounts = {}
        assert not stub.particle_enough()

    def test_sweep_legs(self, stub, monkeypatch, tmp_path):
        stub.particle_amounts, stub.particle_caps = full(0), {}
        stub.config.ParticleFarm.ElementMode = 'custom'
        stub.config.ParticleFarm.Elements = ('thunder',)
        stub.particle_weights = {705: 1.}
        stub.particle_record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        stub.particle_gain = ParticleGain()
        legs = []

        def route_run(plan, handler, record=None, deadline=None, enough=None):
            # The budget runs from the first leg on, not from the setup before it
            assert deadline.started()
            legs.append(plan.plane)
            run = RouteRun()
            run.done = 1
            if len(legs) >= 3:
                run.aborted = 'time'
            return run

        monkeypatch.setattr(stub, 'route_run', route_run)
        deadline = Timer(600)
        assert stub.particle_sweep(deadline) == 'time'
        assert len(legs) == 3 and deadline.started()
        # Only the maps of the legs run were looked at, around the landing and the stops
        assert [plane for plane, _ in stub.scans] == legs[:len(stub.scans)]
        assert stub.scans and all(count >= 2 for _, count in stub.scans)

    def test_scan_fresh(self, stub):
        fris, valley = MapPlane.find(101000), MapPlane.find(100000)
        leg = [(0., 0.), (300., 0.)]
        assert stub.particle_scan_fresh(fris, leg, now=10000)
        assert not stub.particle_scan_fresh(fris, leg, now=10000 + 1799)
        # Another leg of the same map: its camps were not looked at, one of them was
        assert stub.particle_scan_fresh(fris, [(300., 0.), (900., 0.)], now=10000 + 600)
        assert not stub.particle_scan_fresh(fris, leg[1:], now=10000 + 1799)
        # Another map, and the first one again when it is time
        assert stub.particle_scan_fresh(valley, leg, now=10000 + 600)
        assert stub.particle_scan_fresh(fris, leg, now=10000 + 1800)
        assert stub.scans == [(101000, 2), (101000, 1), (100000, 2), (101000, 2)]

    def test_scan_keeps_what_the_views_showed(self, stub):
        # The view of one camp covers its neighbour as well
        stub.particle_kibo_scan = lambda plane, areas: [(-283., -154., 283., 154.)]
        plane = MapPlane.find(101000)
        assert stub.particle_scan_fresh(plane, [(0., 0.)], now=10000)
        assert not stub.particle_scan_fresh(plane, [(200., 100.)], now=10100)
        assert stub.particle_scan_fresh(plane, [(250., 100.)], now=10100)

    def test_scan_missed(self, stub, monkeypatch, tmp_path):
        """What no view showed is looked at again before the next leg there"""
        monkeypatch.setattr(stub, 'particle_census', lambda: Census(ConfigFile('apc', 'census', folder=str(tmp_path))))
        near, far = (-50., -50., 50., 50.), (850., -50., 950., 50.)
        view = (-283., -154., 283., 154.)

        def scan(plane, wanted=None, areas=None):
            stub.bigmap_scanned, stub.bigmap_missed = [view], [(800., -154., 1366., 154.)]
            return []

        monkeypatch.setattr(stub, 'bigmap_scan', scan)
        assert ParticleFarm.particle_kibo_scan(stub, MapPlane.find(101000), [near, far]) == [view, near]

    def test_scan_of_the_version_before(self, stub):
        # The time of a whole map scan is no look at these camps
        stub.file.save({'amounts': {'700': 5}, 'scans': {'101000': 10000}})
        assert stub.particle_scan_fresh(MapPlane.find(101000), [(0., 0.)], now=10001)
        data = stub.file.load()
        assert 'scans' not in data and data['amounts'] == {'700': 5}


class TestAfterTheFight:
    def test_still_fighting_skips_menus(self, stub):
        stub.reads = [(full(3000), {}), pytest.fail]
        stub.out_of_fight = False
        stub.particle_sweep = lambda deadline: 'team'
        stub.run()
        # The combat squad went in; going back and the second read wait for the next run
        assert stub.squads == [True]
        assert len(stub.reads) == 1
        assert stub.delays == [{'minute': 60, 'server_update': True}]

    @pytest.mark.usefixtures('slow_looks')
    def test_leave_combat(self, monkeypatch):
        from tasks.combat import enemy
        main = ParticleFarm(config=Config('template', task='ParticleFarm'),
                            device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)))
        bars = iter([['bar'], ['bar'], [], [], [], [], []])
        monkeypatch.setattr(enemy, 'enemy_bars', lambda image: next(bars))
        monkeypatch.setattr(ParticleFarm, 'is_in_main', lambda self: True)
        monkeypatch.setattr(ParticleFarm, 'is_auto_fighting', lambda self: False)
        monkeypatch.setattr(ParticleFarm, 'is_combo', lambda self: False)
        monkeypatch.setattr(ParticleFarm, 'appear', lambda self, *a, **kw: False)
        monkeypatch.setattr(ParticleFarm, 'control_release', lambda self: None)
        runs = []
        monkeypatch.setattr(ParticleFarm, 'field_retreat', lambda self: runs.append(1))
        monkeypatch.setattr(main.device, 'screenshot', lambda: main.device.image, raising=False)
        assert main.particle_leave_combat()
        # Ran back while the bars showed, then three clear screenshots
        assert len(runs) == 2

    def test_restore_is_not_fatal(self, monkeypatch):
        from alasio.base.exception import GameTooManyClickError

        from tasks.tool import team
        main = ParticleFarm(config=Config('template', task='ParticleFarm'),
                            device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)))
        main.config.ParticleFarm.CombatSquad = True
        monkeypatch.setattr(team, 'combat_pending', lambda name: 2)

        def refuse(self, enable):
            raise GameTooManyClickError('Too many click for a button: MENU_GOTO_TEAM')

        monkeypatch.setattr(team.TeamSet, 'team_combat', refuse)
        monkeypatch.setattr(ParticleFarm, 'ui_goto_main', lambda self: None)
        cleared = []
        monkeypatch.setattr(main.device, 'click_record_clear', lambda: cleared.append(1), raising=False)
        main.particle_squad(False)
        assert cleared == [1]
        # Switching in is no less fatal than before
        with pytest.raises(GameTooManyClickError):
            main.particle_squad(True)
