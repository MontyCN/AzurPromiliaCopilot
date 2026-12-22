from alasio.testing.screenshot import image

from tasks.chest.chest import CHEST_INTERACTIONS, CHEST_WALK, Chest, chest_walk, cut_plan, node_heights, reachable
from tasks.chest.indicator import chest_indicators
from tasks.map.keywords import Teleport
from tasks.map.route.planner import RouteLeg, RoutePlan, RouteStop
from module.config.config_file import ConfigFile
from tasks.map.route.record import RouteRecord
from tasks.map.route.roads import OFFROAD, load_roads
from tasks.map.route.target import select_targets
from tasks.map.route.walk import load_walk

ACTIVATED = [Teleport.find(i) for i in (1000001, 1000002, 1000004, 1000011, 1000013)]


class TestChestRow:
    @image('chest/row.webp')
    def test_row(self, main: Chest):
        # At the iron chest 401157 of 灰石遗迹: the interaction row 宝箱
        row = main.interact_row(CHEST_INTERACTIONS)
        assert row is not None
        x1, y1, x2, y2 = row.button
        assert 780 <= x1 and x2 <= 840 and 345 <= y1 and y2 <= 385

    @image('chest/opened.webp')
    def test_opened(self, main: Chest):
        # Right after the tap: the row is gone, the items show on the left (精致的贝壳 x2)
        assert main.interact_row(CHEST_INTERACTIONS) is None

    @image('chest/above.webp')
    def test_out_of_reach(self, main: Chest):
        # The gold chest 401152 is 4 m away up on the boathouse: an indicator, no row
        assert main.interact_row(CHEST_INTERACTIONS) is None
        indicator = chest_indicators(main)[0]
        assert indicator.distance == 4
        assert indicator.distance <= main.CHEST_NEAR

    @image('base/world_day.webp')
    def test_no_row(self, main: Chest):
        assert main.interact_row(CHEST_INTERACTIONS) is None

    @image('base/world_day.webp')
    def test_chest_open_ignores_far_horizon_indicator(self, main: Chest, monkeypatch):
        from tasks.chest.indicator import ChestIndicator
        from tasks.map.world.world import DONE, FAILED
        main.interact_until_gone = lambda *a, **kw: False
        main.interact_row = lambda *a, **kw: None
        stop = RouteStop(position=(0., 0.), kind='chest')
        # A 43 m chest indicator on the horizon belongs to a different chest: this chest was opened before
        monkeypatch.setattr('tasks.chest.chest.chest_indicators',
                            lambda _: [ChestIndicator((316, 215), 43)])
        assert main.chest_open(stop) == DONE
        # A 5 m indicator still means this chest is nearby but vertically out of reach
        monkeypatch.setattr('tasks.chest.chest.chest_indicators',
                            lambda _: [ChestIndicator((228, 403), 5, 'left')])
        assert main.chest_open(stop) == FAILED


class TestTargets:
    def test_heights(self):
        heights = node_heights(100000)
        # 狼嚎平原·星脉节点 stands at 137.3 m, 灰石遗迹·简易节点 at 105.6 m
        assert abs(heights[1000001] - 137.3) < 0.5
        assert abs(heights[1000011] - 105.6) < 0.5

    def test_reachable(self):
        heights = node_heights(100000)
        chests = {t.object_id: t for t in select_targets(100000, categories=['chest'])}
        # The iron chest next to 灰石遗迹 is at the height of its node, the gold one on the cliff of 缘岩山地 114 m
        # above the landing is left for later
        assert reachable(chests[401157], ACTIVATED, heights)
        assert not reachable(chests[400359], ACTIVATED, heights)

    def test_cut_plan(self):
        def leg(count, length):
            chest = select_targets(100000, categories=['chest'])[0]
            stops = [RouteStop(position=(i, 0), kind='chest', target=chest) for i in range(count)]
            return RouteLeg(teleport=ACTIVATED[0], stops=stops, length=length)
        plan = RoutePlan(plane=100000, legs=[leg(1, 500), leg(3, 300), leg(2, 100)], unreachable=[])
        cut = cut_plan(plan, 4)
        # The legs with the most chests per metre first: 2 in 100 m, then 3 in 300 m
        assert [len(leg.targets) for leg in cut.legs] == [2, 3]

    def test_chest_walk(self):
        walk = load_walk(100000)
        roads = load_roads(100000)
        chests = {t.object_id: t for t in select_targets(100000, categories=['chest'])}
        limit = OFFROAD * CHEST_WALK
        # The iron chest 401157 is 31 m from the landing of 灰石遗迹, the gold one 401152 on the boathouse 166 m
        assert chest_walk(chests[401157], ACTIVATED, walk, roads) <= limit
        assert chest_walk(chests[401152], ACTIVATED, walk, roads) > limit
        # No landing within reach at all
        assert chest_walk(chests[401157], [], walk, roads) == float('inf')

    @image('base/world_day.webp')
    def test_chest_targets(self, main: Chest, tmp_path):
        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        chests = {t.object_id: t for t in select_targets(100000, categories=['chest'])}
        objects = {t.object_id for t in main.chest_targets(100000, record)}
        assert 401157 in objects
        # Far from every landing, up a cliff
        assert 401152 not in objects and 400359 not in objects
        # Taken before: not planned again
        record.done(chests[401157])
        assert 401157 not in {t.object_id for t in main.chest_targets(100000, record)}

    @image('base/world_day.webp')
    def test_chest_targets_3d_flight(self, main: Chest, tmp_path):
        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        # Confirmed no-stamina flyer unlocks clifftop (400359) and boathouse (401152) chests while still
        # respecting closed WorldGates (40 open-area chests vs ~9 legacy ground chests)
        ground_objects = {t.object_id for t in main.chest_targets(100000, record, allow_flight=False)}
        main.nav_fly_has_stamina = False
        assert main.chest_flight_enabled(100000)
        objects = {t.object_id for t in main.chest_targets(100000, record)}
        assert 401157 in objects and 401152 in objects and 400359 in objects
        assert len(objects) >= 39 and len(objects) > len(ground_objects) * 3

        # Stamina-bound glider keeps the conservative ground filter
        main.nav_fly_has_stamina = True
        assert not main.chest_flight_enabled(100000)
        glider_objects = {t.object_id for t in main.chest_targets(100000, record)}
        assert 401152 not in glider_objects and 400359 not in glider_objects

        # Regionally locked flight keeps the conservative ground filter even when AllOneTime is enabled
        main.nav_fly_has_stamina = False
        main._fly_plane_locked_set().add(100000)
        assert not main.chest_flight_enabled(100000)

    @image('base/world_day.webp')
    def test_chest_plane_promotes_to_aerial_pass(self, main: Chest, tmp_path):
        from alasio.base.timer import Timer
        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        # Mark every ground-reachable chest already opened (Week 2+ state)
        for t in main.chest_targets(100000, record, allow_flight=False):
            record.done(t)
        assert main.chest_targets(100000, record, allow_flight=False) == []

        plans = []
        main.route_run = lambda plan, handler, **kw: plans.append((plan, main._chest_aerial_pass)) or 'ok'
        main.chest_count = 0
        main.chest_plane(100000, record, need=10, limit=Timer(600).start())
        assert len(plans) == 1
        plan, was_aerial = plans[0]
        assert was_aerial is True
        assert len(plan.targets) >= 10
        assert not plan.unreachable

    @image('base/world_day.webp')
    def test_world_chest_skipped_while_flying(self, main: Chest):
        main.nav_flying = True
        main.chest_look_timer.clear()
        assert not main.is_world_chest()
        main.nav_flying = False


class TestWorldChest:
    @image('base/world_day.webp')
    def test_hook(self, main: Chest):
        from tasks.chest.chest import ChestOpen
        # Off in ChestOpen, on in Chest, not while walking to a chest
        assert not ChestOpen.WORLD_CHESTS
        assert main.is_world_chest in main.nav_interrupts()
        main.chest_detour = True
        assert main.is_world_chest not in main.nav_interrupts()
        main.chest_detour = False
        # No indicator on this screen
        main.chest_look_timer.clear()
        assert not main.is_world_chest()

    @image('base/world_day.webp')
    def test_walk_goes_on(self, main: Chest):
        # The walk stops on a chest, the chest is handled, the walk goes on from there and arrives
        results = [['arrive', 'is_world_chest'], ['arrive']]
        gotos, handled = [], []
        main.goto = lambda *waypoints: gotos.append([w.position for w in waypoints]) or results.pop(0)
        main.handle_world_chest = lambda: handled.append(1) or True
        stop = RouteStop(position=(30., 30.), kind='chest')
        assert main.route_walk([(10., 10.), (20., 20.)], stop) == 'arrive'
        assert handled == [1]
        # The second walk starts at the waypoint that was interrupted
        assert gotos[1][0] == (20., 20.)

    @image('base/world_day.webp')
    def test_world_chest_aborts_immediately_on_stuck_detour(self, main: Chest):
        calls = []
        opened = []
        main.world_chest = (100., 100.)
        main.minimap = type('M', (), {'position': (80., 100.)})()
        main.goto = lambda wp: calls.append((wp.position, wp.timeout)) or ['stuck']
        main.chest_open = lambda stop: opened.append(stop) or 'done'
        assert main.handle_world_chest() is True
        # Must NOT loop 3 times on a stuck cliff chest or waste time calling chest_open 20 m away
        assert len(calls) == 1
        assert calls[0][1] == 15.
        assert opened == []
        assert main.CHEST_TRIED >= 20

    @image('base/world_day.webp')
    def test_chest_open_clears_monster_sealed_chest(self, main: Chest, monkeypatch):
        from tasks.chest.indicator import ChestIndicator
        from tasks.combat.field import FieldCombat, FieldWorldGuard
        from tasks.map.world.world import DONE, FAILED

        assert isinstance(main, FieldWorldGuard) and isinstance(main, FieldCombat)
        assert main.LEG_FAILURES_SKIP == 3 and main.FAILURES_IN_ROW == 12

        stop = RouteStop(position=(464.9, -203.2), kind='chest')
        monkeypatch.setattr('tasks.chest.chest.chest_indicators',
                            lambda _: [ChestIndicator((690, 596), 0)])
        main.interact_row = lambda *a, **kw: None
        calls = {'interact': 0, 'fight': [], 'goto': []}

        def fake_interact(*a, **kw):
            calls['interact'] += 1
            return calls['interact'] >= 2

        main.interact_until_gone = fake_interact
        main.field_fight = lambda **kw: calls['fight'].append(kw) or 'win'
        main.minimap = type('M', (), {'position': (470.0, -203.2)})()
        main.goto = lambda wp: calls['goto'].append(wp.position) or ['arrive']
        main.chest_count = 0
        assert main.chest_open(stop) == DONE
        assert main.chest_count == 1
        assert calls['fight'] == [{'provoke': True, 'timeout': 45, 'shiny_action': 'abort'}]
        assert calls['goto'] == [(464.9, -203.2)]

        # Shiny / avoid never retries or opens
        calls['interact'] = 0
        main.interact_until_gone = lambda *a, **kw: False
        main.field_fight = lambda **kw: 'shiny'
        assert main.chest_open(stop) == FAILED

    @image('base/world_day.webp')
    def test_chest_open_steps_off_nearby_perch_before_fighting(self, main: Chest, monkeypatch):
        from tasks.chest.indicator import ChestIndicator
        from tasks.map.world.world import DONE

        stop = RouteStop(position=(-664.4, -225.1), kind='chest')
        monkeypatch.setattr('tasks.chest.chest.chest_indicators',
                            lambda _: [ChestIndicator((832, 555), 1)])
        main.interact_row = lambda *a, **kw: None
        calls = {'interact': 0, 'fight': [], 'goto': []}

        def fake_interact(*a, **kw):
            calls['interact'] += 1
            return calls['interact'] >= 2

        main.interact_until_gone = fake_interact
        main.field_fight = lambda **kw: calls['fight'].append(kw) or 'timeout'
        main.minimap = type('M', (), {'position': (-666.12, -225.23)})()
        main.goto = lambda wp: calls['goto'].append(wp.position) or ['arrive']
        main.chest_count = 0
        assert main.chest_open(stop) == DONE
        assert main.chest_count == 1
        assert calls['goto'] == [(-664.4, -225.1)]
        assert calls['fight'] == []

    @image('base/world_day.webp')
    def test_chest_open_overhang_step_out_climb(self, main: Chest, monkeypatch):
        from tasks.chest.indicator import ChestIndicator
        from tasks.map.world.world import DONE

        class FakeJoy:
            def __init__(self):
                self.holds = []

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def hold(self, bearing, seconds, run=False):
                self.holds.append((bearing, seconds, run))

        stop = RouteStop(position=(-67.0, 855.2), kind='chest')
        monkeypatch.setattr('tasks.chest.chest.chest_indicators',
                            lambda _: [ChestIndicator((638, 130), 9, 'up')])
        main.interact_row = lambda *a, **kw: None
        main.nav_fly_allowed = lambda *a, **kw: True
        takeoffs, flies = [], []
        main.fly_takeoff = lambda climb_s=1.0: takeoffs.append(climb_s) or True
        main.fly_land = lambda **kw: True
        main._goto_fly = lambda wp, end=True: flies.append(wp.position) or ['arrive']
        fake_joy = FakeJoy()
        main.joystick = fake_joy
        main.minimap = type('M', (), {'position': (-67.0, 855.2),
                                      'result': type('R', (), {'camera': 0.0})()})()
        attempts = {'n': 0}

        def fake_interact(*a, **kw):
            attempts['n'] += 1
            return attempts['n'] >= 3

        main.interact_until_gone = fake_interact
        main.chest_count = 0
        assert main.chest_open(stop) == DONE
        assert main.chest_count == 1
        assert len(takeoffs) == 2 and takeoffs[1] > takeoffs[0]
        assert fake_joy.holds == [(180.0, 1.5, True)]
        assert flies == [(-67.0, 855.2)]

    @image('base/world_day.webp')
    def test_chest_full_sweep_default_and_auto_resume(self, main: Chest, monkeypatch, tmp_path):
        from tasks.chest.chest import CHEST_PLANES

        # Out-of-the-box config defaults to unrestricted full-map sweep across all 3 maps
        assert main.config.Chest.AllOneTime is True
        assert 200000 in CHEST_PLANES
        assert 'MapPlane_200000' in main.config.Chest.Planes
        assert main.config.WorldExplore.IncludeChests is True
        assert 'chest' in main.config.WorldExplore.Categories

        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        monkeypatch.setattr(RouteRecord, 'for_config', classmethod(lambda cls, name: record))
        main.world_teleports_load = lambda: {}
        main.world_teleports_save = lambda tp: None
        main.bigmap_plane_set = lambda plane: True
        main.ui_goto_main = lambda: None

        delays = []
        calls = []
        needs = []
        main.config.task_delay = lambda **kw: delays.append(kw)
        main.config.task_call = lambda name: calls.append(name)

        # 1. Default AllOneTime=True + TimeLimit slice reached with unopened chests left -> stays due for its next turn
        main.config.Chest.TimeLimit = 0
        main.has_remaining_onetime_chests = lambda rec: True
        main.chest_plane = lambda plane, rec, need, lim: needs.append((plane, need))
        main.run()
        assert set(delays[-1]) == {'target'}, 'still due, the next turn'

        # 2. Default AllOneTime=True once all one-time chests are exhausted -> daily reset (never Monday 7-day sleep)
        main.config.Chest.TimeLimit = 30
        main.has_remaining_onetime_chests = lambda rec: False
        needs.clear()
        main.run()
        assert all(need > 1000 for _, need in needs)
        assert {plane for plane, _ in needs} == {100000, 101000, 200000}
        assert delays[-1] == {'server_update': True}

        # 3. Custom WeeklyTarget > 10 with AllOneTime=False is never clamped down to 10
        main.config.Chest.AllOneTime = False
        main.config.Chest.WeeklyTarget = 25
        main.chest_weekly_progress = lambda: (10, 10)
        needs.clear()
        main.run()
        assert needs and needs[0][1] == 15

    @image('base/world_day.webp')
    def test_chest_open_spire_climb_and_double_read_guard(self, main: Chest, monkeypatch):
        from tasks.chest.indicator import ChestIndicator
        from tasks.map.route.target import RouteTarget
        from tasks.map.world.world import DONE, FAILED

        # 1. True flyer (`nav_fly_has_stamina = False`) climbs +36m multi-storey spire (`帝那图姆`)
        #    with tight 0.95m drop-landing onto `stop.position` instead of ignoring >15m overhead chest
        tgt = RouteTarget((-530.9, 499.6), 'chest', 3600049, 50000, 100000, region=100005, height=214.4)
        stop = RouteStop(position=(-530.9, 499.6), kind='chest', target=tgt)
        main.nav_fly_has_stamina = False
        main.nav_fly_allowed = lambda *a, **kw: True
        monkeypatch.setattr(
            'tasks.chest.chest.chest_indicators',
            lambda _: [ChestIndicator((662, 597), 36, 'up')],
        )
        main.interact_row = lambda *a, **kw: None
        takeoffs, fly_wps = [], []
        main.fly_takeoff = lambda climb_s=1.0: takeoffs.append(climb_s) or True
        main._goto_fly = lambda wp, end=True: fly_wps.append((wp.position, wp.threshold, wp.height)) or ['arrive']
        tries = {'n': 0}

        def fake_interact(*a, **kw):
            tries['n'] += 1
            return tries['n'] >= 2

        main.interact_until_gone = fake_interact
        main.chest_count = 0
        assert main.chest_open(stop) == DONE
        assert main.chest_count == 1
        assert takeoffs and takeoffs[0] > 9.0
        assert fly_wps == [((-530.9, 499.6), 0.95, 214.4)]

        # 2. Live double-read rejects single-frame `19m -> 1m` OCR truncation before 45s `field_fight`
        frames = [
            [ChestIndicator((662, 597), 1, '')],
            [ChestIndicator((662, 597), 19, 'up')],
        ]
        monkeypatch.setattr('tasks.chest.chest.chest_indicators', lambda _: frames.pop(0) if frames else [])
        main.interact_until_gone = lambda *a, **kw: False
        main.minimap = type('M', (), {'position': (-530.9, 499.6)})()
        monkeypatch.setattr(main.device, 'is_cloud_web', True, raising=False)
        monkeypatch.setattr(main.device, 'screenshot', lambda: main.device.image, raising=False)
        fights = []
        main.field_fight = lambda **kw: fights.append(kw) or 'timeout'
        assert main.chest_open(stop) == FAILED
        assert fights == []

    @image('base/world_day.webp')
    def test_chest_never_stops_early_across_ground_glider_and_guarded_chests(self, main: Chest, monkeypatch, tmp_path):
        import time
        from alasio.base.timer import Timer
        from tasks.map.world.world import RouteRun

        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        monkeypatch.setattr(RouteRecord, 'for_config', classmethod(lambda cls, name: record))

        # 1. full_ground=True unlocks all 8/8 夏露露村 chests (vs 2/8 at 60m) and 35+ 新芽山谷 ground chests
        v_short = main.chest_targets(200000, record, allow_flight=False, include_reborn=False, full_ground=False)
        v_full = main.chest_targets(200000, record, allow_flight=False, include_reborn=False, full_ground=True)
        assert len(v_short) == 2 and len(v_full) == 8
        g_short = main.chest_targets(100000, record, allow_flight=False, include_reborn=False, full_ground=False)
        g_full = main.chest_targets(100000, record, allow_flight=False, include_reborn=False, full_ground=True)
        assert len(g_full) >= 35 and len(g_full) > len(g_short) * 3

        # 2. Confirmed flight on 100000 stays allowed even if 3 local canopy takeoffs fail later
        main._fly_plane_confirmed_set().add(100000)
        main._fly_plane_fails_map()[100000] = 5
        assert main.nav_fly_plane_allowed(plane=100000) is True

        # 3. Intra-session multi-pass: if sub-pass #1 stops mid-leg (leaving untouched chests), sub-pass #2 continues
        sub_calls = []

        def fake_route_run(plan, handler, **kw):
            sub_calls.append(len(plan.targets))
            # Simulate visiting only the first non-via target stop of the plan before a leg skip
            first_stop = next(s for s in plan.legs[0].stops if s.target is not None)
            handler(first_stop)
            r = RouteRun()
            r.done = 1
            return r

        main.route_run = fake_route_run
        main.chest_open = main._daily_stop = lambda stop: 'done'
        main.chest_plane_guarded = lambda *a, **kw: 0
        main.chest_count = 0
        main.chest_plane(200000, record, need=999999, limit=Timer(600).start())
        assert len(sub_calls) == 3 and sub_calls[0] == sub_calls[1] + 1 == sub_calls[2] + 2

        # 4. Guarded field chests (T01/T03/T12/T17/T29 = 102 total, 88 outside closed gates) keep sweep alive
        from tasks.chest.chest import GUARDED_CHEST_CHALLENGE_TYPES
        from tasks.explore.minigames.data import minigame_targets

        total_guarded = len(minigame_targets(100000, types=GUARDED_CHEST_CHALLENGE_TYPES)) + len(
            minigame_targets(101000, types=GUARDED_CHEST_CHALLENGE_TYPES)
        )
        open_guarded = len(main._guarded_chest_candidates(100000)) + len(main._guarded_chest_candidates(101000))
        assert total_guarded == 102 and 85 <= open_guarded <= 102

        # 5. Even when limit.reached() is False, opening >=1 chest with chests left schedules 1-min resume (NOT 04:00!)
        main.world_teleports_load = lambda: {}
        main.world_teleports_save = lambda tp: None
        main.bigmap_plane_set = lambda plane: True
        main.ui_goto_main = lambda: None
        delays = []
        main.config.task_delay = lambda **kw: delays.append(kw)
        main.config.task_call = lambda name: None
        main.config.Chest.AllOneTime = True
        main.config.Chest.TimeLimit = 60

        def open_some(plane, rec, need, lim):
            if plane == 100000:
                main.chest_count += 4

        main.chest_plane = open_some
        main.has_remaining_onetime_chests = lambda rec: True
        main.run()
        assert set(delays[-1]) == {'target'}, 'still due, the next turn'

        # 6. When only cooling-down FAILED_RETRY chests remain, retries in <=30 min instead of sleeping to 04:00
        # Use a deterministic mid-day timestamp (12h before 04:00 reset) so running CI at 03:45-03:59 UTC+8 never
        # crosses `next_daily_reset`, and also verify the pre-reset (<15m before 04:00) `0` fallback explicitly.
        from tasks.map.route.record import next_daily_reset

        reset_ts = next_daily_reset(time.time())
        now_ts = float(reset_ts - 12 * 3600)
        sample_chest = v_full[0]
        record.entries[sample_chest.key] = {'status': 'failed', 'time': int(now_ts), 'until': int(now_ts + 900)}
        main.config.Chest.Regions = ['MapPlane_200000']
        main.config.Chest.RegionMode = 'custom'
        retry_m = main.next_cooldown_chest_minutes(record, now=now_ts)
        assert 14 <= retry_m <= 16

        near_reset_ts = float(reset_ts - 300)
        record.entries[sample_chest.key] = {
            'status': 'failed',
            'time': int(near_reset_ts),
            'until': int(near_reset_ts + 900),
        }
        assert main.next_cooldown_chest_minutes(record, now=near_reset_ts) == 0

    @image('base/world_day.webp')
    def test_sky_arch_and_roofed_alcove_chest_recovery(self, main: Chest, monkeypatch):
        from tasks.chest.indicator import ChestIndicator
        from tasks.explore.collectibles import WorldCollectibles
        from tasks.map.control.joystick import Joystick
        from tasks.map.route.target import RouteTarget
        from tasks.map.world.world import DONE

        # 1. Joystick.action_keepalive emits 1-px move pulses without lifting CONTACT_ACTION
        sent = []

        class FakeDevice:
            def touch_send(self, builder):
                sent.append(list(builder.commands))
                builder.clear()

            def stuck_record_clear(self):
                pass

        joy = Joystick(FakeDevice())
        joy.fly_up_hold(True)
        assert len(sent) == 1 and any(cmd.startswith('d 3 ') for cmd in sent[0])
        joy.action_keepalive(interval=1.5)
        assert len(sent) == 1  # suppressed within interval
        joy._action_keepalive_time -= 2.0
        joy.action_keepalive(interval=1.5)
        assert len(sent) == 2 and any(cmd.startswith('m 3 ') for cmd in sent[1])

        # 2. _climb_to_upper_platform sets chest_detour=True during climb and restores afterwards
        seen_detour = []
        dummy_cls = type(
            'DummyExplore',
            (WorldCollectibles,),
            {
                'chest_detour': False,
                '_climb_to_upper_platform_inner': lambda self, stop, threshold=0.8: (
                    seen_detour.append(self.chest_detour) or True
                ),
            },
        )
        dummy = object.__new__(dummy_cls)
        assert dummy._climb_to_upper_platform(RouteStop(position=(0., 0.), kind='wumi')) is True
        assert seen_detour == [True] and dummy.chest_detour is False

        # 3. Sky-arch chest (+168m, `3600759`) climbs to upper platform before declaring `opened before`
        sky_tgt = RouteTarget((88.8, 464.3), 'chest', 3600759, 50000, 100000, region=100005, height=269.1)
        sky_stop = RouteStop(position=(88.8, 464.3), kind='chest', target=sky_tgt)
        climbs = []
        main._target_has_lower_ground = lambda s: True
        main._target_above_ground = lambda s: 0.0
        main.nav_fly_allowed = lambda *a, **kw: True
        main._climb_to_upper_platform = lambda s, threshold=0.95: climbs.append((s.position, threshold)) or True
        monkeypatch.setattr('tasks.chest.chest.chest_indicators', lambda _: [])
        main.interact_row = lambda *a, **kw: None
        calls = {'n': 0}

        def interact_after_climb(*a, **kw):
            calls['n'] += 1
            return len(climbs) == 1

        main.interact_until_gone = interact_after_climb
        main.chest_count = 0
        assert main.chest_open(sky_stop) == DONE
        assert climbs == [((88.8, 464.3), 1.2)] and main.chest_count == 1

        # 4. Roofed alcove chest (`3600106`, `ind.side == 'down'`) steps onto unroofed terrace pad & walks under roof
        roof_tgt = RouteTarget((-540.3, 507.7), 'chest', 3600106, 50000, 100000, region=100005, height=229.9)
        roof_stop = RouteStop(position=(-540.3, 507.7), kind='chest', target=roof_tgt)
        monkeypatch.setattr(
            'tasks.chest.chest.chest_indicators',
            lambda _: [ChestIndicator((646, 598), 7, 'down')],
        )
        walked = []
        main._find_unroofed_terrace_pad = lambda s: ((-540.3, 510.3), 229.8)
        main.goto_no_chest_detour = lambda wp: walked.append((wp.position, wp.height)) or ['arrive']
        main.minimap = type('M', (), {'position': (-540.3, 507.7)})()
        main.interact_until_gone = lambda *a, **kw: len(walked) >= 2
        main.chest_count = 0
        assert main.chest_open(roof_stop) == DONE
        assert walked == [((-540.3, 510.3), 229.8), ((-540.3, 507.7), 229.9)]
        assert main.chest_count == 1

        # 5. Lid step-back & face-align (`3600759`, `ChestIndicator((638, 529), 0m)`) opens chest without field_fight
        class _FakeJoy:
            def __init__(self):
                self.holds = []

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def hold(self, b, s, run=False):
                self.holds.append((round(b, 1), s, run))

        lid_joy = _FakeJoy()
        main.joystick = lid_joy
        main._target_has_lower_ground = lambda s: False
        main.minimap = type('M', (), {'position': (88.8, 464.89)})()
        monkeypatch.setattr(
            'tasks.chest.chest.chest_indicators',
            lambda _: [ChestIndicator((638, 529), 0, '')],
        )
        main.interact_until_gone = lambda *a, **kw: len(lid_joy.holds) >= 2
        fights = []
        main.field_fight = lambda **kw: fights.append(kw) or 'none'
        main.chest_count = 0
        assert main.chest_open(sky_stop) == DONE
        assert main.chest_count == 1
        assert len(lid_joy.holds) == 2 and lid_joy.holds[0][0] == 0.0 and lid_joy.holds[1][0] == 180.0
        assert fights == []

        # 6. Already-opened target (`5400013`) with a >=3m neighbor chest (`401156` at 4m) harvests neighbor & DONE
        ruin_tgt = RouteTarget((66.2, -696.2), 'chest', 5400013, 50000, 100000, region=100004, height=139.4)
        ruin_stop = RouteStop(position=(66.2, -696.2), kind='chest', target=ruin_tgt)
        main.minimap = type('M', (), {'position': (65.76, -696.16)})()
        monkeypatch.setattr(
            'tasks.chest.chest.chest_indicators',
            lambda _: [ChestIndicator((448, 572), 4, '')],
        )
        main.interact_until_gone = lambda *a, **kw: False
        harvested = []
        main.harvest_nearby_chests = lambda **kw: harvested.append(kw) or 1
        assert main.chest_open(ruin_stop) == DONE
        assert len(harvested) == 1 and harvested[0]['look_around'] is True

        # 7. Chain-locked chest (`4000019`, spawner=50034) visits all 3 nearby `8004014..8004016` chain anchors
        #    (`4000015`, `4000016`, `4000017` in ascending elevation order), returns to `4000019`, and opens it!
        chain_tgt = RouteTarget((590.45, 10.70), 'chest', 4000019, 50034, 100000, region=100003, height=280.75)
        chain_stop = RouteStop(position=(590.45, 10.70), kind='chest', target=chain_tgt)
        main.minimap = type('M', (), {'position': (590.45, 11.20)})()
        monkeypatch.setattr(
            'tasks.chest.chest.chest_indicators',
            lambda _: [ChestIndicator((640, 520), 0, '')],
        )
        visited_Climbs = []
        main._climb_to_upper_platform = lambda s, threshold=1.2: (
            visited_Climbs.append((s.target.object_id, round(s.target.height, 1))) or True
        )
        released_anchors = []

        def fake_chain_interact(kws, *a, **kw):
            from tasks.map.keywords import WorldInteraction_8001
            if WorldInteraction_8001 in (kws if isinstance(kws, list) else [kws]):
                released_anchors.append(visited_Climbs[-1][0])
                return True
            return len(released_anchors) == 3

        main.interact_until_gone = fake_chain_interact
        main.chest_count = 0
        assert main.chest_open(chain_stop) == DONE
        assert main.chest_count == 1
        assert released_anchors == [4000015, 4000016, 4000017]
        assert visited_Climbs[-1] == (4000019, 280.8)



