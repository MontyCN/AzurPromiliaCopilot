from datetime import datetime

import numpy as np
from alasio.testing.screenshot_device import ScreenshotDevice

from module.config.config import Config
from module.config.config_file import ConfigFile
from tasks.kibo.kibo import KiboCatch
from tasks.kibo.target import KiboSpotLog
from tasks.map.keywords import Teleport
from module.base.server_day import SERVER_TZ
from tasks.map.route.record import RouteRecord

WOLF_NODE = '狼嚎平原·星脉节点'


class StubKibo(KiboCatch):
    """
    KiboCatch without the device: teleports arrive, walks give `walks`, catches give `results`, the looks for a
    name plate give `sights` (a bearing, or None for no kibo in sight; then `sight_default`)
    """

    def __init__(self, results=(), walks=(), locked=(), sights=(), sight_default=0.):
        super().__init__(config=Config('template', task='KiboCatch'),
                         device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)))
        self.results = list(results)
        self.walks = list(walks)
        self.locked = set(locked)
        self.sights = list(sights)
        self.sight_default = sight_default
        self.teleported = []
        self.walked = []
        self.approached = []
        self.catches = 0
        self.teleport_locked = set()

    def teleport(self, teleport):
        self.teleported.append(teleport)
        if teleport in self.locked:
            self.teleport_locked.add(teleport)
            return False
        return True

    def teleport_nearest(self, plane, position):
        return None

    def map_init(self, plane, position=None, radius=None):
        pass

    def route_walk(self, via, stop, threshold=None, height=None):
        self.walked.append((via, stop))
        return self.walks.pop(0) if self.walks else 'arrive'

    def camera_set(self, target, threshold=15, trials=5):
        return True

    def catch(self, card='cheapest', reserve=0, throws=8, skip_first_screenshot=True, **kwargs):
        self.catches += 1
        return self.results.pop(0) if self.results else 'none'

    def _kibo_catch_plateless(self, min_idx: int = 0) -> str:
        bearing = self.sights.pop(0) if self.sights else self.sight_default
        if bearing is None:
            return 'none'
        self.approached.append(bearing)
        return self.catch(card=self.config.KiboCatch.Card, reserve=self.config.KiboCatch.CardReserve)

    def kibo_look(self):
        bearing = self.sights.pop(0) if self.sights else self.sight_default
        self.kibo_sighted = {'plate_y': 300, 'bearing': bearing}
        return bearing

    def kibo_approach(self, bearing, far=True, plate_y=None):
        self.approached.append(bearing)
        return 0

    def kibo_follower_away(self):
        pass


def record_at(tmp_path):
    return RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))


def statuses(file):
    return sorted(entry['status'] for entry in RouteRecord(file).entries.values())


class TestKiboMissing:
    def test_default_targets(self, monkeypatch):
        main = StubKibo()
        # The expiry check of a record needs the server time of a real config
        for group in (main.config.KiboCaughtToday, main.config.KiboCaughtWeek):
            monkeypatch.setattr(type(group), 'update', lambda self: None)
        from tasks.kibo import kibo as module
        # Nothing caught yet, on the last day of the week: the battle pass weekly 星结20只 is what is missing
        monkeypatch.setattr(module, 'week_days_left', lambda now=None: 1)
        assert main.kibo_missing() == 20
        main.config.KiboCaughtWeek.set(19)
        main.config.KiboCaughtToday.set(1)
        assert main.kibo_missing() == 1
        main.config.KiboCaughtWeek.set(20)
        assert main.kibo_missing() == 0
        # A day without a catch still needs the daily one once the week is done
        main.config.KiboCaughtToday.set(0)
        assert main.kibo_missing() == 1

    def test_week_spread(self, monkeypatch):
        from tasks.kibo import kibo as module
        days_left = module.week_days_left
        # 2026-12-21 is a Monday: a new week from 04:00
        assert days_left(datetime(2026, 12, 21, 5, tzinfo=SERVER_TZ).timestamp()) == 7
        assert days_left(datetime(2026, 12, 21, 3, tzinfo=SERVER_TZ).timestamp()) == 1
        main = StubKibo()
        for group in (main.config.KiboCaughtToday, main.config.KiboCaughtWeek):
            monkeypatch.setattr(type(group), 'update', lambda self: None)
        # Monday: 20 over 7 days, 3 today
        monkeypatch.setattr(module, 'week_days_left', lambda now=None: 7)
        assert main.kibo_missing() == 3
        main.config.KiboCaughtToday.set(3)
        main.config.KiboCaughtWeek.set(3)
        assert main.kibo_missing() == 0
        # Thursday with 5 caught before today: 15 over 4 days, 4 today
        monkeypatch.setattr(module, 'week_days_left', lambda now=None: 4)
        main.config.KiboCaughtToday.set(0)
        main.config.KiboCaughtWeek.set(5)
        assert main.kibo_missing() == 4

    def test_species(self):
        main = StubKibo()
        assert main.kibo_species() is None
        main.config.KiboCatch.Species = 'KiboSpecies_500024'
        assert [s.cn for s in main.kibo_species()] == ['菜鸡']


class TestKiboPlans:
    def test_plans(self, tmp_path):
        main = StubKibo()
        plans = main.kibo_plans(record_at(tmp_path), need=1)
        assert plans
        # 新芽山谷 first, then the legs with the most likely kibo per second (no visit log yet: placements' spots alike)
        assert [plan.plane for plan in plans] == [100000, 200000, 101000]
        for plan in plans:
            values = [len(leg.targets) / (leg.length / 6 + 20 + len(leg.targets) * 60) for leg in plan.legs]
            assert values == sorted(values, reverse=True)
            assert all(leg.teleport.arrival_plane_id == plan.plane for leg in plan.legs)

    def test_locked_teleport_left_out(self, tmp_path):
        main = StubKibo()
        wolf = Teleport.find(WOLF_NODE)
        main.teleport_locked = {wolf}
        plans = main.kibo_plans(record_at(tmp_path), need=1)
        assert all(leg.teleport != wolf for plan in plans for leg in plan.legs)


class TestKiboHunt:
    def test_catch_until_need(self, tmp_path):
        file = ConfigFile('apc', 'route', folder=str(tmp_path))
        main = StubKibo(results=['caught', 'caught'])
        main.kibo_log = KiboSpotLog(ConfigFile('test', 'kibo', folder=str(tmp_path)))
        assert main.kibo_hunt(need=2, record=RouteRecord(file)) == 2
        assert main.config.KiboCaughtToday.Value == 2
        assert main.config.KiboCaughtWeek.Value == 2
        # Both kibo at the first spot, which is written down and kept out until the refresh
        assert statuses(file) == ['done']
        spot = main.walked[0][1].target
        assert KiboSpotLog(ConfigFile('test', 'kibo', folder=str(tmp_path))).caught(spot) == 2
        # Walks end in the middle of the spot
        assert main.STOP_THRESHOLD == 5

    def test_sights(self, tmp_path):
        file = ConfigFile('apc', 'route', folder=str(tmp_path))
        # Spot 1: no kibo in sight, left without star-link; spot 2: one kibo, missed, then none in sight;
        # spot 3: one kibo, caught
        main = StubKibo(results=['missed', 'caught'], sights=[None, 90., None, 180.])
        main.kibo_log = KiboSpotLog(ConfigFile('test', 'kibo', folder=str(tmp_path)))
        assert main.kibo_hunt(need=1, record=RouteRecord(file)) == 1
        assert main.catches == 2
        assert main.approached == [90., 180.]
        assert statuses(file) == ['done', 'failed', 'failed']

    def test_spot_tries(self, tmp_path):
        # A kibo that is missed again and again: a few tries, then the next spot
        from tasks.kibo.kibo import SPOT_TRIES
        from tasks.map.route.planner import RouteStop
        main = StubKibo(results=['missed'] * 10)
        main.kibo_log = KiboSpotLog(ConfigFile('test', 'kibo', folder=str(tmp_path)))
        main.kibo_need = 1
        main.kibo_record = record_at(tmp_path)
        assert main.kibo_stop(RouteStop(position=(0., 0.), kind='kibo')) == 'failed'
        assert main.catches == SPOT_TRIES

    def test_rerun_skips_visited(self, tmp_path):
        file = ConfigFile('apc', 'route', folder=str(tmp_path))
        main = StubKibo(results=['caught'])
        main.kibo_log = KiboSpotLog(ConfigFile('test', 'kibo', folder=str(tmp_path)))
        assert main.kibo_hunt(need=1, record=RouteRecord(file)) == 1
        caught = next(key for key, entry in RouteRecord(file).entries.items() if entry['status'] == 'done')
        plans = main.kibo_plans(RouteRecord(file), need=1)
        assert caught not in {t.key for plan in plans for leg in plan.legs for t in leg.targets}

    def test_no_card(self, tmp_path):
        main = StubKibo(results=['no_card', 'caught'])
        main.kibo_log = KiboSpotLog(ConfigFile('test', 'kibo', folder=str(tmp_path)))
        assert main.kibo_hunt(need=1, record=record_at(tmp_path)) == 0
        assert main.kibo_no_card
        assert main.results == ['caught']

    def test_empty_spots(self, tmp_path):
        file = ConfigFile('apc', 'route', folder=str(tmp_path))
        # No kibo anywhere: no spot opens star-link, every spot is tried again later
        main = StubKibo(sight_default=None)
        main.kibo_log = KiboSpotLog(ConfigFile('test', 'kibo', folder=str(tmp_path)))
        assert main.kibo_hunt(need=1, record=RouteRecord(file)) == 0
        assert set(statuses(file)) == {'failed'}
        assert main.catches == 0

    def test_refused(self, tmp_path):
        # Star-link does not open at a spot (a fight): the next spot
        main = StubKibo(results=['refused', 'caught'])
        main.kibo_log = KiboSpotLog(ConfigFile('test', 'kibo', folder=str(tmp_path)))
        assert main.kibo_hunt(need=1, record=record_at(tmp_path)) == 1
        assert main.catches == 2

    def test_box_full_stops_hunt(self, tmp_path):
        main = StubKibo(results=['box_full', 'caught'])
        main.kibo_log = KiboSpotLog(ConfigFile('test', 'kibo', folder=str(tmp_path)))
        assert main.kibo_hunt(need=1, record=record_at(tmp_path)) == 0
        assert main.kibo_box_full is True
        assert main.catches == 1

    def test_follower_away_rechecks_after_auto_summon(self):
        main = KiboCatch(
            config=Config('template', task='KiboCatch'),
            device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)),
        )
        main.device.screenshot = lambda: main.device.image
        states = ['away', 'out', 'out']
        set_calls = []
        shots = []
        main.device.screenshot = lambda: shots.append(1) or main.device.image
        main.follower_state = lambda: states.pop(0)
        main.follower_set = lambda state: set_calls.append(state) or True

        # First call sees 'away' -> records initial preference False, does not toggle
        main.kibo_follower_away()
        assert main.kibo_follower_was_out is False
        assert set_calls == []

        # After revive/teleport auto-summons follower -> re-checks and puts it away, keeping initial preference False
        main.kibo_follower_away()
        assert main.kibo_follower_was_out is False
        assert set_calls == [False]

        main.kibo_follower_away()
        assert set_calls == [False, False]
        assert len(shots) == 3

    def test_unreachable(self, tmp_path):
        file = ConfigFile('apc', 'route', folder=str(tmp_path))
        main = StubKibo(results=['caught'], walks=['stuck'])
        main.kibo_log = KiboSpotLog(ConfigFile('test', 'kibo', folder=str(tmp_path)))
        assert main.kibo_hunt(need=1, record=RouteRecord(file)) == 1
        assert statuses(file) == ['done', 'failed']

    def test_locked_map(self, tmp_path):
        # The teleports of the first map are not activated: the hunt goes on with the next map
        main = StubKibo(results=['caught'] * 2)
        main.kibo_log = KiboSpotLog(ConfigFile('test', 'kibo', folder=str(tmp_path)))
        first = main.kibo_plans(record_at(tmp_path), need=1)[0]
        main.locked = {t for t in Teleport.instances.values() if t.arrival_plane_id == first.plane}
        assert main.kibo_hunt(need=1, record=record_at(tmp_path)) == 1
        assert main.teleported[0] in main.locked
        assert main.teleported[-1].arrival_plane_id != first.plane


class TestKiboCodexOrder:
    def test_missing_species_first(self, tmp_path, monkeypatch):
        import json

        from tasks.codex import record as codex_record
        main = StubKibo()
        # The codex was never read: no species counts as missing, the plans as before
        assert main.kibo_plans(record_at(tmp_path), need=4)
        plans = main.kibo_plans(record_at(tmp_path), need=4)
        keep = [t for leg in plans[0].legs for t in leg.targets][-1].ref
        from tasks.kibo.keywords import KiboSpecies
        everything = set(KiboSpecies.instances)
        # A codex with every species but the one of the last spot: its spots lead the first map now
        (tmp_path / 'apc.codex.json').write_text(
            json.dumps({'collected': sorted(everything - {keep}), 'time': 1}), encoding='utf-8')
        file = ConfigFile('apc', 'codex', folder=str(tmp_path))
        monkeypatch.setattr(codex_record.CodexRecord, 'for_config', classmethod(lambda cls, config: cls(file)))
        plans = main.kibo_plans(record_at(tmp_path), need=4)
        assert plans[0].legs[0].targets[0].ref == keep
        # The codex has it as well, but it was hatched: never star-linked, its spots still lead
        (tmp_path / 'apc.codex.json').write_text(
            json.dumps({'collected': sorted(everything), 'time': 1}), encoding='utf-8')
        monkeypatch.setattr(codex_record.CodexRecord, 'for_config',
                            classmethod(lambda cls, config: cls(ConfigFile('apc', 'codex', folder=str(tmp_path)))))
        assert main.kibo_codex_missing() == set()
        main.kibo_catch_record().set(keep, 0)
        assert main.kibo_codex_missing() == {keep}
        plans = main.kibo_plans(record_at(tmp_path), need=4)
        assert plans[0].legs[0].targets[0].ref == keep

    def test_plateless_and_aggroed_kibo_stop_and_approach_camera_align(self, tmp_path):
        from types import SimpleNamespace
        from tasks.kibo.catch import wild_fly_sweep
        from tasks.map.route.planner import RouteStop
        from tasks.map.route.target import RouteTarget

        # 1. `PLATELESS_SPECIES` (`小音浮 500368`, behaviorType=2) sweeps directly via `wild_fly_sweep` + 180 retry
        main = KiboCatch(
            config=Config('template', task='KiboCatch'),
            device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)),
        )
        main.device.screenshot = lambda: main.device.image
        main.kibo_log = KiboSpotLog(ConfigFile('test', 'kibo', folder=str(tmp_path)))
        main.kibo_record = record_at(tmp_path)
        main.kibo_need = 5
        main.kibo_follower_away = lambda: None
        look_calls = []
        turns = []
        catch_calls = []
        main.kibo_look = lambda: (look_calls.append(1) or None)
        main.joystick = SimpleNamespace(camera=0, camera_turn=lambda deg: turns.append(deg),
                                        camera_rest=lambda: None)
        catch_results = ['none', 'caught']

        def _fake_catch(**kw):
            catch_calls.append(kw)
            main.last_card_min_index = 4
            return catch_results.pop(0)

        main.catch = _fake_catch
        main._kibo_card_min_by_plane = {}
        spot_500368 = RouteTarget(
            position=(-13.4, 1176.7), kind='kibo', object_id=101, spawner=51, plane=101000, ref=500368
        )
        assert main.kibo_stop(RouteStop(position=(-13.4, 1176.7), kind='kibo', target=spot_500368)) == 'done'
        assert look_calls == []
        assert turns == [180]
        assert len(catch_calls) == 2
        assert catch_calls[0]['sweep'] is wild_fly_sweep and catch_calls[0]['use_plates'] is False
        assert catch_calls[1]['card_min_index'] == 4
        assert main._kibo_card_min_by_plane[101000] == 4

        # 2. `kibo_approach` aligns camera to the UPDATED bearing after multi-step runs (`303 -> 286` deg)
        cam_targets = []
        app = KiboCatch(
            config=Config('template', task='KiboCatch'),
            device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)),
        )
        app.device.screenshot = lambda: app.device.image
        app.minimap = SimpleNamespace(update=lambda img: SimpleNamespace(camera=303.0))
        app.camera_set = lambda target, threshold=10: (cam_targets.append(round(target)) or True)

        class _FakeJoy:
            camera = 303.0

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def hold(self, brg, sec, run=False):
                pass

            def camera_rest(self):
                pass

        app.joystick = _FakeJoy()
        import tasks.kibo.kibo as kibo_mod
        orig_plates = kibo_mod.kibo_plates_fast
        try:
            # Plate shifted left (`x=452 < 640`, `icon_y=360 >= KIBO_FAR_Y=320` so loop exits after 1 run)
            kibo_mod.kibo_plates_fast = lambda img: [SimpleNamespace(body=(452, 398), icon=(465, 360))]
            steps = app.kibo_approach(303.0, far=True)
        finally:
            kibo_mod.kibo_plates_fast = orig_plates
        assert steps == 1
        assert cam_targets[0] == 303
        assert cam_targets[-1] != 303 and 280 <= cam_targets[-1] <= 290

        # 3. Distance-scaled approach caps prevent 4-run overshoots on mid/near kibos and aggro transitions
        assert app._kibo_approach_cap(306) == 0
        assert app._kibo_approach_cap(292) == 0
        assert app._kibo_approach_cap(241) == 1
        assert app._kibo_approach_cap(208) == 1
        assert app._kibo_approach_cap(180) == 2
        assert app._kibo_approach_cap(96) == 3

        # Aggroed plate -> red HP bar during approach triggers FIGHT_LOCKON + wild_fly_sweep (`use_plates=False`)
        aggro_taps = []
        aggro_catches = []
        aggro = KiboCatch(
            config=Config('template', task='KiboCatch'),
            device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)),
        )
        aggro.device.screenshot = lambda: aggro.device.image
        aggro.kibo_log = KiboSpotLog(ConfigFile('aggro', 'kibo', folder=str(tmp_path)))
        aggro.kibo_record = record_at(tmp_path)
        aggro.kibo_need = 5
        aggro.kibo_follower_away = lambda: None
        aggro.kibo_sighted = {'plate_y': 260, 'bearing': 120}
        aggro.kibo_look = lambda: 120.0
        aggro.kibo_approach = lambda brg, far=True, plate_y=None: 0
        aggro._kibo_spot_has_aggro_bar = lambda: True
        aggro.field_tap = lambda btn: aggro_taps.append(btn.name)
        aggro.catch = lambda **kw: (aggro_catches.append(kw) or 'caught')
        spot_500057 = RouteTarget(
            position=(-327.2, -388.7), kind='kibo', object_id=202, spawner=52, plane=100000, ref=500057
        )
        try:
            aggro.kibo_need = 1
            aggro.kibo_stop(RouteStop(position=(-327.2, -388.7), kind='kibo', target=spot_500057))
        except Exception:
            pass
        assert aggro_taps == ['FIGHT_LOCKON']
        assert aggro_catches[0]['sweep'] is wild_fly_sweep and aggro_catches[0]['use_plates'] is False


class TestKiboOnWay:
    def stub(self, tmp_path, results):
        main = StubKibo(results=results)
        main.kibo_log = KiboSpotLog(ConfigFile('test', 'kibo', folder=str(tmp_path)))
        main.kibo_record = record_at(tmp_path)
        main.kibo_need = 5
        main.minimap.plane = 100000
        main.minimap.position = (-212., -592.)
        main.is_mounted = lambda: False
        main.is_flying = lambda: False
        main.field_special_kibo = lambda: None
        image = main.device.image
        main.device.screenshot = lambda: image
        return main

    def test_catch_on_the_way(self, tmp_path, monkeypatch):
        from tasks.kibo import kibo as module
        from tasks.kibo.plate import KiboPlate
        main = self.stub(tmp_path, results=['caught'])
        monkeypatch.setattr(module, 'kibo_plates_fast', lambda image: [KiboPlate(icon=(700, 300), similarity=.8)])
        monkeypatch.setattr(module, 'has_label', lambda image, plate: True)
        main.kibo_on_way = 'catch'
        assert main.is_kibo_on_way()
        assert main.handle_kibo_on_way()
        assert main.kibo_caught == 1
        # Written down where she stood, a visit with a kibo
        log = KiboSpotLog(ConfigFile('test', 'kibo', folder=str(tmp_path)))
        entry = log.spots['100000:-212,-592']
        assert entry['caught'] == 1 and entry['visits'] == 1 and entry['sighted'] == 1
        # The same place is left alone for a while after a try
        main._kibo_way_state['last'] = 0
        assert not main.is_kibo_on_way()

    def test_observe_and_air(self, tmp_path, monkeypatch):
        from tasks.kibo import kibo as module
        from tasks.kibo.plate import KiboPlate
        main = self.stub(tmp_path, results=[])
        monkeypatch.setattr(module, 'kibo_plates_fast', lambda image: [KiboPlate(icon=(700, 300), similarity=.8)])
        monkeypatch.setattr(module, 'has_label', lambda image, plate: True)
        main.kibo_on_way = 'observe'
        assert not main.is_kibo_on_way()
        assert main._kibo_way_state['seen'] == 1
        main.kibo_on_way = 'catch'
        main.minimap.position = (100., 100.)
        main._kibo_way_state['last'] = 0
        main.is_flying = lambda: True
        assert not main.is_kibo_on_way()

    def test_only_while_hunting(self, tmp_path):
        main = StubKibo()
        assert main.kibo_on_way == ''
        assert all(check.__name__ != 'is_kibo_on_way' for check, _ in main.world_hud_interrupts())
        main.kibo_log = KiboSpotLog(ConfigFile('test', 'kibo', folder=str(tmp_path)))
        main.kibo_hunt(need=0, record=record_at(tmp_path))
        assert main.kibo_on_way == ''
