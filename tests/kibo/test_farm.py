from datetime import datetime
import math

import numpy as np
import pytest

from module.config.config import Config
from module.config.config_file import ConfigFile
from tasks.combat.boss_catch import BossCatchOutcome
from tasks.kibo.farm import (
    BOSS_ABSENT_TRIES,
    BOSS_DAILY_LIMIT,
    BOSS_EXCLUSION_METRES,
    BossDailyRecord,
    FarmSpot,
    farm_species_options,
    load_planner_catch_queue,
    parse_reborn_seconds,
    resolve_farm_spots,
    resolve_species,
    select_next_farm_spot,
    species_family,
)
from tasks.kibo.kibo import KiboCatch
from tasks.kibo.keywords import KiboSpecies
from tasks.kibo.stock import CardStockRecord
from module.base.server_day import SERVER_TZ, server_day
from tasks.world.keywords import WorldBoss

pytestmark = pytest.mark.usefixtures('activity_unread')


class TestSpeciesResolution:
    def test_parse_reborn_seconds(self):
        assert parse_reborn_seconds('6|60') == 60
        assert parse_reborn_seconds('6|600') == 600
        assert parse_reborn_seconds('60') == 0
        assert parse_reborn_seconds('') == 0
        assert parse_reborn_seconds(0) == 0

    def test_resolve_butterfly_family(self):
        for spec in ('森彩灵蝶', 500185, 'KiboSpecies_500185', '小浮蝶'):
            assert resolve_species(spec) is not None
        fam = species_family('森彩灵蝶', include_family=True)
        assert [s.id for s in fam] == [500043, 500044, 500045, 500185]
        # Resolving from the base stage yields the exact same 4-stage butterfly evolution chain
        assert [s.id for s in species_family('小浮蝶', include_family=True)] == [500043, 500044, 500045, 500185]
        # Exact single species mode excludes sibling evolution stages
        single = species_family('森彩灵蝶', include_family=False)
        assert [s.id for s in single] == [500185]
        # String ID and sentinel values
        assert resolve_species('500185') == KiboSpecies.find(500185)
        assert resolve_species('KiboSpecies_500185') == KiboSpecies.find(500185)
        assert resolve_species('_none') is None
        assert resolve_species('any') is None

    def test_farm_species_options_and_default(self):
        options = farm_species_options()
        assert len(options) >= 100
        assert all(s.catchable and s.cn for s in options)
        butterfly = KiboSpecies.find('KiboSpecies_500185')
        assert butterfly in options
        # Catchable WorldBosses appear near the top
        assert options.index(butterfly) < 10
        # Generated config default is the keyword name and resolves to 500185
        cfg = Config('template', task='KiboCatch')
        assert cfg.KiboCatch.FarmSpecies == 'KiboSpecies_500185'
        assert resolve_species(cfg.KiboCatch.FarmSpecies) == butterfly


class TestResolveFarmSpots:
    def test_butterfly_boss_only_wild_only_auto(self):
        boss_spots = resolve_farm_spots('森彩灵蝶', include_family=True, method='boss_only')
        assert len(boss_spots) == 1
        b = boss_spots[0]
        assert b.kind == 'boss'
        assert b.boss == WorldBoss.find('WorldBoss_1001004')
        assert b.reborn_seconds == 60

        wild_spots = resolve_farm_spots('森彩灵蝶', include_family=True, method='wild_only')
        assert wild_spots and all(s.kind in ('wild', 'fight') for s in wild_spots)
        assert any(s.species.id == 500043 for s in wild_spots)  # 小浮蝶 wild spawns

        auto_spots = resolve_farm_spots('森彩灵蝶', include_family=True, method='auto')
        assert auto_spots[0].kind == 'boss'
        assert len(auto_spots) == len(boss_spots) + len(wild_spots)

    def test_butterfly_filters_boss_duplicate_story_and_near_boss_fight_spots(self):
        auto_spots = resolve_farm_spots('森彩灵蝶', include_family=True, method='auto')
        fight_spots = [s for s in auto_spots if s.kind == 'fight']
        # No boss-duplicate or uncatchable story fight spots (group 103/476/523) for 500185 森彩灵蝶
        assert all(s.species.id != 500185 for s in fight_spots)
        # No fight spot within BOSS_EXCLUSION_METRES (25m) of any WorldBoss on the same plane
        all_bosses = WorldBoss.all()
        for spot in fight_spots:
            for boss in all_bosses:
                if boss.plane_id == spot.plane:
                    dist = math.hypot(spot.position[0] - boss.position[0], spot.position[1] - boss.position[1])
                    assert dist > BOSS_EXCLUSION_METRES
        # Legitimate sibling fight spots (小浮蝶/浮蝶/幻蝶) are preserved
        assert {s.species.id for s in fight_spots} >= {500043, 500044, 500045}

        # 500360 怯影之翼 story fight (group 523) is also filtered out
        wing_wild = resolve_farm_spots('怯影之翼', include_family=False, method='wild_only')
        assert wing_wild == []

    def test_uncatchable_world_boss_excluded(self):
        bird = WorldBoss.find('WorldBoss_1001001')  # 巨刺凶鸟
        assert resolve_farm_spots(bird.cn, include_family=False, method='boss_only', boss_id=bird.id) == []

    def test_select_next_farm_spot_prefers_ready_then_shortest_wait(self):
        sp = KiboSpecies.find(500185)
        s1 = FarmSpot(key='a', kind='boss', species=sp, plane=100000, position=(0, 0), reborn_seconds=60, metres=90)
        s2 = FarmSpot(key='b', kind='boss', species=sp, plane=100000, position=(10, 0), reborn_seconds=60, metres=180)
        spot, wait = select_next_farm_spot([s1, s2], cooldowns={'a': 140.0, 'b': 110.0}, now=100.0)
        assert spot is s2 and wait == pytest.approx(10.0)

        # Unready spot 'a' waits 40s, 'b' ready now
        spot, wait = select_next_farm_spot([s1, s2], cooldowns={'a': 140.0, 'b': 95.0}, now=100.0)
        assert spot is s2 and wait == 0.0

        # Blocked spot ignored
        spot, wait = select_next_farm_spot([s1, s2], cooldowns={'a': 140.0, 'b': 95.0}, now=100.0, blocked={'b'})
        assert spot is s1 and wait == pytest.approx(40.0)

        spot, wait = select_next_farm_spot([s1, s2], cooldowns={}, now=100.0, blocked={'a', 'b'})
        assert spot is None

    def test_select_next_farm_spot_plane_locality_and_boss_wait(self):
        sp_boss = KiboSpecies.find(500185)
        sp_wild = KiboSpecies.find(500044)
        boss = FarmSpot(key='boss:1001004', kind='boss', species=sp_boss, plane=100000,
                        position=(-301.5, 167.3), reborn_seconds=60, metres=276.0)
        w_other_plane = FarmSpot(key='w:200000', kind='wild', species=sp_wild, plane=200000,
                                 position=(-3.6, 52.0), reborn_seconds=300, metres=129.0)
        w_same_far = FarmSpot(key='w:100000:far', kind='wild', species=sp_wild, plane=100000,
                              position=(-199.8, -345.1), reborn_seconds=300, metres=155.0)
        w_same_near = FarmSpot(key='w:100000:near', kind='wild', species=sp_wild, plane=100000,
                               position=(-113.3, -747.5), reborn_seconds=300, metres=175.0)

        # Unblocked boss with wait <= 65s finishes cleanly instead of thrashing away to wild spots
        spot, wait = select_next_farm_spot(
            [boss, w_other_plane, w_same_near],
            cooldowns={'boss:1001004': 160.0},
            now=100.0,
            current_plane=100000,
            current_pos=(-301.5, 167.3),
        )
        assert spot is boss and wait == pytest.approx(60.0)

        # Boss with wait > 65s yields to ready wild spots on the current plane
        spot, wait = select_next_farm_spot(
            [boss, w_other_plane, w_same_far, w_same_near],
            cooldowns={'boss:1001004': 200.0},
            now=100.0,
            current_plane=100000,
            current_pos=(-122.5, -689.6),
        )
        # Nearby spot on plane=100000 (~59m away) beats farther spot on 100000 AND smaller-metres spot on plane=200000
        assert spot is w_same_near and wait == 0.0

        # Next ready spot on plane=100000 STILL precedes plane=200000 (no map ping-pong)
        spot2, _ = select_next_farm_spot(
            [boss, w_other_plane, w_same_far, w_same_near],
            cooldowns={'boss:1001004': 200.0, 'w:100000:near': 400.0},
            now=100.0,
            current_plane=100000,
            current_pos=(-113.3, -747.5),
        )
        assert spot2 is w_same_far


class _FakeDev:
    def __init__(self):
        self.image = np.zeros((720, 1280, 3), dtype=np.uint8)

    def sleep(self, t):
        pass

    def screenshot(self):
        return self.image

    def stuck_record_clear(self):
        pass


class StubFarmKibo(KiboCatch):
    # No screen to look at, the tests of the marker give what is seen
    SPECIAL_WATCH = False

    def __init__(self, tmp_path, clock_now=None, outcomes=(), wild_results=()):
        super().__init__(
            config=Config('template', task='KiboCatch'),
            device=_FakeDev(),
        )
        self.now = [clock_now or 1000.0]
        self.stock = CardStockRecord(ConfigFile('apc', 'cards', folder=str(tmp_path)))
        self.stock.set_card(1000004, 20)  # 闪耀紫
        self.stock.set_card(1000002, 30)  # 奇特绿
        self.boss_daily = BossDailyRecord(ConfigFile('apc', 'boss_daily', folder=str(tmp_path)), now=self.now[0])
        self.teleport_locked = set()
        self.slept = []
        self.outcomes = list(outcomes)
        self.wild_results = list(wild_results)
        self.boss_calls = []
        self.wild_calls = []
        self.gotos = []
        self.reloads = []
        self.follower_states = []
        self.caught_log = []

    def kibo_card_stock(self):
        return self.stock

    def kibo_boss_daily(self, now=None):
        return self.boss_daily

    def kibo_follower_away(self):
        pass

    def ui_goto_main(self):
        pass

    def follower_set(self, state):
        self.follower_states.append(state)

    def farm_reload_spot(self, spot):
        self.reloads.append(spot.key)
        self.minimap.position = (0.0, 0.0)
        return True

    def farm_goto_spot(self, spot):
        self.gotos.append(spot.key)
        self.minimap.plane = spot.plane
        self.minimap.position = spot.position
        return True

    def boss_weaken_and_catch(self, boss, card='boss', reserve=5, max_throws=5, shiny_action='abort', on_shiny=None):
        self.boss_calls.append((boss.id, card, reserve, shiny_action))
        out = self.outcomes.pop(0)
        if out.status == 'caught':
            # Simulate spending one purple card
            self.stock.consume(1000004, 1)
        return out

    def farm_wild_spot(self, spot, card='cheapest', reserve=5, max_throws=5):
        self.wild_calls.append(spot.key)
        return self.wild_results.pop(0) if self.wild_results else 'none'

    def kibo_caught_add(self, spot):
        self.kibo_caught += 1
        self.caught_log.append(spot.key)


class TestKiboFarmLoop:
    def test_single_boss_shadie_loop_waits_respawn_and_hits_count(self, tmp_path):
        main = StubFarmKibo(
            tmp_path,
            outcomes=[
                BossCatchOutcome(status='caught', throws=1, cards_spent=1),
                BossCatchOutcome(status='caught', throws=1, cards_spent=1),
                BossCatchOutcome(status='caught', throws=1, cards_spent=1),
            ],
        )

        def fake_sleep(sec):
            main.slept.append(sec)
            main.now[0] += sec

        caught = main.kibo_farm(
            '森彩灵蝶',
            count=3,
            method='boss_only',
            boss_reserve=5,
            now_fn=lambda: main.now[0],
            sleep_fn=fake_sleep,
        )
        assert caught == 3
        assert len(main.boss_calls) == 3
        assert all(call[0] == 1001004 for call in main.boss_calls)
        # Waited 60s reborn twice between the 3 kills of 森彩灵蝶
        assert sum(main.slept) == pytest.approx(120.0)
        assert main.stock.count(1000004) == 17
        assert not main.kibo_no_card

    @pytest.mark.parametrize('reaction, fights', [(True, 2), (False, 1)])
    def test_special_kibo_after_a_boss(self, tmp_path, monkeypatch, reaction, fights):
        # Seen after the first kill: caught or gone, the farm goes on; left, no second fight next to it
        main = StubFarmKibo(tmp_path, outcomes=[BossCatchOutcome(status='died')] * fights
                            + [BossCatchOutcome(status='caught', throws=1, cards_spent=1)])
        sights = ['sight', None, None]
        reacted = []
        monkeypatch.setattr(main, 'special_after_fight', lambda: sights.pop(0))
        monkeypatch.setattr(main, 'control_release', lambda: None)
        monkeypatch.setattr(main, 'handle_special_marker', lambda: reacted.append(1) or reaction)
        main.kibo_farm('森彩灵蝶', count=1, method='boss_only', boss_reserve=5, max_wait=600,
                       now_fn=lambda: main.now[0], sleep_fn=lambda s: main.now.__setitem__(0, main.now[0] + s))
        assert reacted == [1]
        assert len(main.boss_calls) == (3 if reaction else 1)

    def test_boss_card_reserve_stops_farm_and_triggers_no_card(self, tmp_path):
        main = StubFarmKibo(
            tmp_path,
            outcomes=[
                BossCatchOutcome(status='caught', throws=1, cards_spent=1),
                BossCatchOutcome(status='caught', throws=1, cards_spent=1),
            ],
        )
        main.stock.set_card(1000004, 6)  # Reserve=5 -> allows 1 catch then hits reserve=5!

        caught = main.kibo_farm(
            '森彩灵蝶',
            count=5,
            method='boss_only',
            boss_reserve=5,
            now_fn=lambda: main.now[0],
            sleep_fn=lambda s: main.now.__setitem__(0, main.now[0] + s),
        )
        assert caught == 1
        assert main.kibo_no_card
        assert main.stock.count(1000004) == 5

    def test_shiny_boss_blocks_spot_and_does_not_retry(self, tmp_path):
        main = StubFarmKibo(
            tmp_path,
            outcomes=[BossCatchOutcome(status='shiny', shiny_name='异色森彩灵蝶')],
        )
        caught = main.kibo_farm(
            '森彩灵蝶',
            count=3,
            method='boss_only',
            now_fn=lambda: main.now[0],
            sleep_fn=lambda s: main.now.__setitem__(0, main.now[0] + s),
        )
        assert caught == 0
        assert len(main.boss_calls) == 1

    def test_boss_daily_record_0400_reset_and_persistence(self, tmp_path):
        before_reset = datetime(2026, 12, 5, 3, 59, 59, tzinfo=SERVER_TZ).timestamp()
        at_reset = datetime(2026, 12, 5, 4, 0, 0, tzinfo=SERVER_TZ).timestamp()
        assert server_day(before_reset) == '2026-12-04'
        assert server_day(at_reset) == '2026-12-05'

        rec = BossDailyRecord.for_config('daily_test', folder=str(tmp_path), now=before_reset)
        for _ in range(BOSS_DAILY_LIMIT):
            rec.add(1001004, now=before_reset)
        rec.save()

        reloaded = BossDailyRecord.for_config('daily_test', folder=str(tmp_path), now=before_reset)
        assert reloaded.count(1001004, now=before_reset) == BOSS_DAILY_LIMIT
        assert reloaded.is_exhausted(1001004, now=before_reset)
        assert reloaded.remaining(1001004, now=before_reset) == 0

        # Across 04:00 CN reset, counter resets to 0
        assert reloaded.count(1001004, now=at_reset) == 0
        assert not reloaded.is_exhausted(1001004, now=at_reset)
        assert reloaded.remaining(1001004, now=at_reset) == BOSS_DAILY_LIMIT

    def test_boss_daily_limit_switches_seamlessly_to_wild_spots(self, tmp_path):
        main = StubFarmKibo(
            tmp_path,
            outcomes=[BossCatchOutcome(status='caught', throws=1, cards_spent=1)] * (BOSS_DAILY_LIMIT + 1),
            wild_results=['caught', 'caught', 'caught'],
        )
        caught = main.kibo_farm(
            '森彩灵蝶',
            count=BOSS_DAILY_LIMIT + 3,
            method='auto',
            family=True,
            boss_reserve=5,
            now_fn=lambda: main.now[0],
            sleep_fn=lambda s: main.now.__setitem__(0, main.now[0] + s),
        )
        assert caught == BOSS_DAILY_LIMIT + 3
        # The boss up to its daily clears (04:00 spawn + 5 respawns), the camps while it respawns and after
        assert len(main.boss_calls) == BOSS_DAILY_LIMIT
        assert len(main.wild_calls) >= 3
        assert main.boss_daily.is_exhausted(1001004, now=main.now[0])

        # Second session same day skips boss completely and farms wild spots directly
        main.boss_calls.clear()
        main.wild_calls.clear()
        main.wild_results = ['caught']
        caught2 = main.kibo_farm(
            '森彩灵蝶',
            count=1,
            method='auto',
            family=True,
            boss_reserve=5,
            max_wait=1200.,
            now_fn=lambda: main.now[0],
            sleep_fn=lambda s: main.now.__setitem__(0, main.now[0] + s),
        )
        assert caught2 == 1
        assert main.boss_calls == []
        assert len(main.wild_calls) == 1

    def test_boss_reload_after_clear_absent_retry_and_exhaust(self, tmp_path):
        # A: caught -> out and back -> none -> 180 s later, out and back -> caught
        main = StubFarmKibo(
            tmp_path,
            outcomes=[
                BossCatchOutcome(status='caught', throws=1, cards_spent=1),
                BossCatchOutcome(status='none'),
                BossCatchOutcome(status='caught', throws=1, cards_spent=1),
            ],
        )
        caught = main.kibo_farm(
            '森彩灵蝶',
            count=2,
            method='boss_only',
            max_wait=600.,
            now_fn=lambda: main.now[0],
            sleep_fn=lambda s: main.now.__setitem__(0, main.now[0] + s),
        )
        assert caught == 2
        assert main.reloads == ['boss:1001004', 'boss:1001004']
        assert len(main.boss_calls) == 3

        # B: absent BOSS_ABSENT_TRIES times in a row -> left out for the day
        main2 = StubFarmKibo(
            tmp_path / 'b',
            outcomes=[BossCatchOutcome(status='caught', throws=1, cards_spent=1)]
            + [BossCatchOutcome(status='none')] * BOSS_ABSENT_TRIES,
        )
        caught2 = main2.kibo_farm(
            '森彩灵蝶',
            count=3,
            method='boss_only',
            max_wait=600.,
            now_fn=lambda: main2.now[0],
            sleep_fn=lambda s: main2.now.__setitem__(0, main2.now[0] + s),
        )
        assert caught2 == 1
        assert len(main2.boss_calls) == 1 + BOSS_ABSENT_TRIES
        assert main2.boss_daily.is_exhausted(1001004, now=main2.now[0])

    def test_separate_boss_and_wild_failure_counters(self, tmp_path):
        # Boss fails BOSS_FAILURES_IN_ROW (4) times -> only boss is blocked; wild farming continues and succeeds
        main = StubFarmKibo(
            tmp_path,
            outcomes=[BossCatchOutcome(status='missed')] * 4,
            wild_results=['caught', 'caught'],
        )
        main.field_retreat = lambda: None
        caught = main.kibo_farm(
            '森彩灵蝶',
            count=2,
            method='auto',
            family=True,
            now_fn=lambda: main.now[0],
            sleep_fn=lambda s: main.now.__setitem__(0, main.now[0] + s),
        )
        # The camps are farmed while the boss cools down after a failed catch; boss failures never block them
        assert caught == 2
        assert len(main.boss_calls) >= 1
        assert len(main.wild_calls) >= 2

    def test_auto_mode_boss_card_exhaustion_continues_wild_and_schedules_produce(self, tmp_path, monkeypatch):
        main = StubFarmKibo(
            tmp_path,
            outcomes=[BossCatchOutcome(status='caught', throws=1, cards_spent=1)],
            wild_results=['caught', 'caught'],
        )
        main.stock.set_card(1000004, 6)  # Reserve=5: hits reserve after 1 boss catch
        caught = main.kibo_farm(
            '森彩灵蝶',
            count=3,
            method='auto',
            family=True,
            boss_reserve=5,
            now_fn=lambda: main.now[0],
            sleep_fn=lambda s: main.now.__setitem__(0, main.now[0] + s),
        )
        # Seamlessly continued to wild spots instead of aborting at 1/3!
        assert caught == 3
        assert len(main.boss_calls) == 1
        assert len(main.wild_calls) == 2
        assert main.kibo_boss_no_card is True
        assert main.kibo_no_card is False

        # _kibo_post_run still calls HomeProduce when kibo_boss_no_card is True
        called = []
        monkeypatch.setattr(main.config, 'task_call', lambda name, force_call=False: called.append(name))
        monkeypatch.setattr(main.config, 'task_delay', lambda **kw: None)
        monkeypatch.setattr(main.config, 'cross_get', lambda *a, **kw: True)
        monkeypatch.setattr('tasks.kibo.kibo.CardStockRecord.for_config', lambda cfg: main.stock)
        monkeypatch.setattr('tasks.kibo.kibo.needs_card_crafting', lambda cfg, stock_record=None: False)
        main._kibo_post_run(caught, 3)
        assert 'HomeProduce' in called

    def test_box_full_aborts_farm_cleanly_on_boss_and_wild(self, tmp_path):
        main_boss = StubFarmKibo(tmp_path / 'boss', outcomes=[BossCatchOutcome(status='box_full')])
        caught_boss = main_boss.kibo_farm(
            '森彩灵蝶',
            count=5,
            method='auto',
            family=True,
            now_fn=lambda: main_boss.now[0],
            sleep_fn=lambda s: main_boss.now.__setitem__(0, main_boss.now[0] + s),
        )
        assert caught_boss == 0
        assert main_boss.kibo_box_full is True
        assert len(main_boss.boss_calls) == 1 and main_boss.wild_calls == []

        main_wild = StubFarmKibo(tmp_path / 'wild', wild_results=['box_full'])
        caught_wild = main_wild.kibo_farm(
            '森彩灵蝶',
            count=5,
            method='wild_only',
            family=True,
            now_fn=lambda: main_wild.now[0],
            sleep_fn=lambda s: main_wild.now.__setitem__(0, main_wild.now[0] + s),
        )
        assert caught_wild == 0
        assert main_wild.kibo_box_full is True
        assert len(main_wild.wild_calls) == 1

    def test_farm_goto_spot_exits_immediately_when_target_boss_aggros(self, tmp_path):
        main = KiboCatch(config=Config('template', task='KiboCatch'), device=_FakeDev())
        butterfly = WorldBoss.find('WorldBoss_1001004')
        spot = FarmSpot(
            key='boss:1001004',
            kind='boss',
            species=KiboSpecies.find(500185),
            plane=butterfly.plane_id,
            position=tuple(butterfly.position[:2]),
            reborn_seconds=60,
            boss=butterfly,
            detail='WorldBoss 森彩灵蝶 (1001004)',
        )
        main.minimap.plane = butterfly.plane_id
        main.minimap.position = (butterfly.position[0] + 30.0, butterfly.position[1])
        goto_calls = []
        main.world_position = lambda toward=None: (butterfly.plane, main.minimap.position)
        main.world_start = lambda *a, **kw: None
        main.WALK_LIMIT = 100.0
        main.nav_walk = lambda plane: None

        def fake_goto(*waypoints):
            goto_calls.append(len(waypoints))
            return ['is_world_combat']

        main.goto = fake_goto
        assert main.farm_goto_spot(spot) is True
        # Must NOT loop back into goto() after handle_world_combat() returns False!
        assert len(goto_calls) == 1


class TestPlannerQueueAndModeDispatch:
    def test_load_planner_catch_queue(self, tmp_path, monkeypatch):
        from tasks.kibo import farm as kf
        monkeypatch.setattr(kf, 'ConfigFile', lambda name, kind: ConfigFile(name, kind, folder=str(tmp_path)))

        cfg = type('Cfg', (), {'config_name': 'apc', 'is_template_config': False})()
        assert load_planner_catch_queue(cfg) == []

        f = ConfigFile('apc', 'kibo_planner', folder=str(tmp_path))
        f.save({
            'catch_queue': [
                {'species': '森彩灵蝶', 'method': 'boss', 'count': 4, 'boss_id': 1001004},
                {'species': '小浮蝶', 'route_source': 'wild', 'count': 6, 'goal_type': 'factor_farm'},
            ]
        })
        q = load_planner_catch_queue(cfg)
        assert len(q) == 2
        assert q[0] == {'species': '森彩灵蝶', 'method': 'boss_only', 'count': 4, 'family': False, 'boss_id': 1001004,
                        'goal_id': None}
        assert q[1] == {'species': '小浮蝶', 'method': 'wild_only', 'count': 6, 'family': True, 'boss_id': 0,
                        'goal_id': None}

    def test_what_was_caught_leaves_the_queue(self, tmp_path, monkeypatch):
        from tasks.kibo import farm as kf
        monkeypatch.setattr(kf, 'ConfigFile', lambda name, kind: ConfigFile(name, kind, folder=str(tmp_path)))
        cfg = type('Cfg', (), {'config_name': 'apc', 'is_template_config': False})()
        ConfigFile('apc', 'kibo_planner', folder=str(tmp_path)).save({'slots': [1], 'catch_queue': [
            {'goal_id': 'a', 'species': '森彩灵蝶', 'route_source': 'boss', 'count': 4},
            {'goal_id': 'b', 'species': '小浮蝶', 'route_source': 'wild', 'count': 2},
            # Hatched only, from a plan of an older version
            {'goal_id': 'c', 'species': '小浮蝶', 'route_source': 'egg_only', 'count': 2},
        ]})
        assert [(e['goal_id'], e['count']) for e in load_planner_catch_queue(cfg)] == [('a', 4), ('b', 2)]
        kf.planner_queue_caught(cfg, 'a', 3)
        kf.planner_queue_caught(cfg, 'b', 2)
        assert [(e['goal_id'], e['count']) for e in load_planner_catch_queue(cfg)] == [('a', 1)]
        assert ConfigFile('apc', 'kibo_planner', folder=str(tmp_path)).load()['slots'] == [1]

    def test_one_time_limit_for_the_queue(self, monkeypatch):
        kibo = KiboCatch(
            config=Config('template', task='KiboCatch'),
            device=type('Dev', (), {'image': np.zeros((720, 1280, 3), dtype=np.uint8)})(),
        )
        limits, post = [], []
        monkeypatch.setattr(kibo, 'ui_goto_main', lambda: None)
        monkeypatch.setattr(kibo, 'map_level_restore', lambda: None)

        def farm(species, **kwargs):
            limits.append(kibo.kibo_farm_deadline)
            limits[-1].limit = 0
            return kwargs['count']

        monkeypatch.setattr(kibo, 'kibo_farm', farm)
        monkeypatch.setattr(kibo, '_kibo_post_run', lambda caught, need, **kw: post.append((caught, need)))
        entry = {'species': '小浮蝶', 'method': 'wild_only', 'count': 3, 'family': True, 'boss_id': 0}
        monkeypatch.setattr('tasks.kibo.kibo.load_planner_catch_queue', lambda config: [entry, entry])
        kibo.config.KiboCatch.Mode = 'planner'
        kibo.run()
        # Time was up after the first: the second is still to do
        assert len(limits) == 1 and post == [(3, 6)] and kibo.farm_cards_only

    def test_run_mode_planner_fallback_and_farm(self, monkeypatch):
        kibo = KiboCatch(
            config=Config('template', task='KiboCatch'),
            device=type('Dev', (), {'image': np.zeros((720, 1280, 3), dtype=np.uint8)})(),
        )
        called = []
        monkeypatch.setattr(kibo, 'ui_goto_main', lambda: None)
        monkeypatch.setattr(kibo, 'kibo_missing', lambda: 2)
        monkeypatch.setattr(kibo, 'kibo_hunt', lambda need: called.append(('hunt', need)) or 2)
        monkeypatch.setattr(
            kibo,
            'kibo_farm',
            lambda sp, **kw: called.append(('farm', sp, kw['count'], kw['method'])) or kw['count'],
        )
        monkeypatch.setattr(kibo, '_kibo_post_run', lambda caught, need, **kw: called.append(('post', caught, need)))

        # Mode='planner' with no queue falls back gracefully to codex hunt
        kibo.config.KiboCatch.Mode = 'planner'
        kibo.run()
        assert called == [('hunt', 2), ('post', 2, 2)]

        # Mode='planner' with catch_queue runs kibo_farm per queue item
        called.clear()
        monkeypatch.setattr(
            'tasks.kibo.kibo.load_planner_catch_queue',
            lambda cfg: [
                {'species': '森彩灵蝶', 'method': 'boss_only', 'count': 3, 'family': True, 'boss_id': 1001004},
            ],
        )
        kibo.run()
        assert called == [('farm', '森彩灵蝶', 3, 'boss_only'), ('post', 3, 3)]

        # Mode='farm' runs targeted farm with keyword name, numeric ID string, and legacy CN name
        delays = []
        monkeypatch.setattr(kibo.config, 'task_delay', lambda **kw: delays.append(kw))
        monkeypatch.setattr(kibo.config, 'task_call', lambda *a, **kw: None)
        for raw_species in ('KiboSpecies_500185', '500185', '森彩灵蝶'):
            called.clear()
            delays.clear()
            kibo.config.KiboCatch.Mode = 'farm'
            kibo.config.KiboCatch.FarmSpecies = raw_species
            kibo.config.KiboCatch.FarmMethod = 'boss_only'
            kibo.config.KiboCatch.FarmCount = 5
            kibo.run()
            from tasks.kibo.farm import farm_rotation
            assert called == [('farm', farm_rotation(raw_species), 5, 'boss_only')]
            # FarmCount caught in the run: done for the day
            assert delays == [{'server_update': True}]

    def test_farm_wild_spot_never_provokes_fight_when_no_kibo_seen(self, monkeypatch):
        from tasks.kibo.farm import FarmSpot

        kibo = KiboCatch(
            config=Config('template', task='KiboCatch'),
            device=type('Dev', (), {'image': np.zeros((720, 1280, 3), dtype=np.uint8)})(),
        )
        fight_called = []
        monkeypatch.setattr(kibo, 'kibo_follower_away', lambda: None)
        monkeypatch.setattr(kibo, 'kibo_look', lambda: None)
        monkeypatch.setattr(kibo, 'field_fight', lambda **kw: fight_called.append(kw) or 'clear')

        spot = FarmSpot(
            key='fight:500138:100000:503,-140',
            kind='fight',
            species=None,
            plane=100000,
            position=(503.2, -140.3),
            reborn_seconds=600,
            detail='Fight 红宝虫 (1)',
        )
        assert kibo.farm_wild_spot(spot) == 'none'
        assert fight_called == []

    def test_farm_wild_spot_box_full_and_refused_never_fights(self, monkeypatch):
        kibo = KiboCatch(
            config=Config('template', task='KiboCatch'),
            device=type('Dev', (), {'image': np.zeros((720, 1280, 3), dtype=np.uint8)})(),
        )
        fight_called = []
        monkeypatch.setattr(kibo, 'kibo_follower_away', lambda: None)
        monkeypatch.setattr(kibo, 'kibo_look', lambda: 90.0)
        monkeypatch.setattr(kibo, 'kibo_approach', lambda bearing, far=True, plate_y=None: 1)
        monkeypatch.setattr(kibo, 'field_fight', lambda **kw: fight_called.append(kw) or 'win')
        kibo.kibo_sighted = {'plate_y': 350, 'bearing': 90}
        kibo.kibo_sighted_plate = None

        spot = FarmSpot(
            key='fight:500043:100000:-301,24',
            kind='fight',
            species=None,
            plane=100000,
            position=(-300.6, 23.9),
            reborn_seconds=600,
            detail='Fight 小浮蝶 (1)',
        )

        # 'box_full' must propagate cleanly with zero attacks
        monkeypatch.setattr(kibo, 'catch', lambda **kw: 'box_full')
        assert kibo.farm_wild_spot(spot) == 'box_full'
        assert fight_called == []

        # 'refused' never starts a fight, even under attack: a special kibo may be among the attackers
        monkeypatch.setattr(kibo, 'catch', lambda **kw: 'refused')
        monkeypatch.setattr(kibo, 'is_in_fight', lambda: True)
        assert kibo.farm_wild_spot(spot) == 'refused'
        assert fight_called == []

    def test_fight_spots_prioritized_before_wild_and_colocated_merged(self):
        auto_spots = resolve_farm_spots('森彩灵蝶', include_family=True, method='auto')
        fight_spots = [s for s in auto_spots if s.kind == 'fight']
        wild_spots = [s for s in auto_spots if s.kind == 'wild']
        # Co-located multi-species butterfly camps (e.g. (-352.6, 58.4), (-652.7, -44.1)) are merged
        for i, a in enumerate(fight_spots):
            for b in fight_spots[i + 1:]:
                if a.plane == b.plane:
                    assert math.hypot(a.position[0] - b.position[0], a.position[1] - b.position[1]) > 12.0
        # Multi-spawn triple camp (-652.7, -44.1) has merged item_id >= 3
        triple = [s for s in fight_spots if abs(s.position[0] - (-652.7)) < 5 and abs(s.position[1] - (-44.1)) < 5]
        assert len(triple) == 1 and triple[0].target.item_id >= 3
        # Deterministic fight camp beats probabilistic wild habitat on the same plane
        picked, wait = select_next_farm_spot(
            wild_spots[:2] + fight_spots[:2], cooldowns={}, now=100.0, current_plane=100000
        )
        assert picked.kind == 'fight' and wait == 0.0

    def test_butterflies_by_plate_plateless_by_sweep_and_tight_at_spot(self, monkeypatch):
        from tasks.kibo.farm import PLATELESS_SPECIES

        # The camp butterflies carry the plate icon (live 12-20)
        assert not {500043, 500044, 500045} & PLATELESS_SPECIES
        kibo = KiboCatch(
            config=Config('template', task='KiboCatch'),
            device=_FakeDev(),
        )
        catch_calls = []
        monkeypatch.setattr(kibo, 'kibo_follower_away', lambda: None)
        monkeypatch.setattr(kibo, '_kibo_spot_has_aggro_bar', lambda: False)
        monkeypatch.setattr(kibo, 'kibo_approach', lambda bearing, far=True, plate_y=None: 0)
        monkeypatch.setattr(kibo, 'catch', lambda **kw: catch_calls.append(kw) or 'caught')
        butterfly = FarmSpot(
            key='fight:500043:100000:-353,58',
            kind='fight',
            species=KiboSpecies.find(500043),
            plane=100000,
            position=(-352.6, 58.4),
            reborn_seconds=600,
            detail='Fight 小浮蝶/幻蝶 (2)',
        )
        # Tight 6m tolerance for wild/fight spots (14m is NOT at-spot, unlike 18m for boss)
        kibo.minimap.plane = 100000
        kibo.minimap.position = (-352.6, 72.4)  # 14.0m away
        assert kibo.farm_is_at_spot(butterfly) is False
        kibo.minimap.position = (-352.6, 62.0)  # 3.6m away
        assert kibo.farm_is_at_spot(butterfly) is True

        # Butterfly with a plate in sight: aimed by its plate
        kibo.kibo_sighted = {'plate_y': 300, 'bearing': 10}
        kibo.kibo_sighted_plate = None
        monkeypatch.setattr(kibo, 'kibo_look', lambda: 10.0)
        assert kibo.farm_wild_spot(butterfly) == 'caught'
        assert 'use_plates' not in catch_calls[-1]

        # No plate in sight at a butterfly camp: empty, left at once without a blind sweep
        catch_calls.clear()
        monkeypatch.setattr(kibo, 'kibo_look', lambda: None)
        assert kibo.farm_wild_spot(butterfly) == 'none'
        assert catch_calls == []

        # A species without plate icons: one sweep
        plateless = FarmSpot(
            key='wild:500368:x', kind='wild', species=KiboSpecies.find(500368), plane=100000,
            position=(0., 0.), reborn_seconds=300, detail='Wild 小音浮',
        )
        assert kibo.farm_wild_spot(plateless) == 'caught'
        assert len(catch_calls) == 1 and catch_calls[0]['use_plates'] is False


class TestFarmClocksAndShiny:
    def test_first_sweep_before_second_looks(self, tmp_path):
        main = StubFarmKibo(tmp_path, wild_results=['caught', 'none', 'caught'])
        caught = main.kibo_farm(
            '小浮蝶', count=2, method='wild_only', family=False, max_wait=1200.,
            now_fn=lambda: main.now[0], sleep_fn=lambda s: main.now.__setitem__(0, main.now[0] + s),
        )
        assert caught == 2
        # Every camp not looked at since 04:00 comes before a second look at one (single-kibo camps here)
        assert len(set(main.wild_calls)) == len(main.wild_calls)

    def test_farm_state_reload_and_daily_reset(self, tmp_path):
        from tasks.kibo.farm import FarmState
        spot = FarmSpot(key='boss:1', kind='boss', species=None, plane=100000, position=(0., 0.), reborn_seconds=60)
        camp = FarmSpot(key='fight:1', kind='fight', species=None, plane=100000, position=(9., 0.),
                        reborn_seconds=600)
        now = datetime(2026, 12, 5, 12, 0, 0, tzinfo=SERVER_TZ).timestamp()
        file = ConfigFile('apc', 'kibo_farm', folder=str(tmp_path))
        state = FarmState(file, now=now)
        # Never visited today: no teleport needed
        assert not state.needs_reload(spot) and not state.needs_reload(camp)
        state.boss_cleared(spot, now)
        assert state.ready['boss:1'] == now + 60
        # Its respawn comes after the last teleport: out and back first
        assert state.needs_reload(spot)
        state.synced = now + 61
        assert not state.needs_reload(spot)
        # A kibo still there (missed) waits for no teleport
        state.wait_kibo(camp, now + 45)
        assert not state.needs_reload(camp)
        state.wait_respawn(camp, now + 600)
        assert state.needs_reload(camp)
        state.caught_today = 7
        state.save()
        again = FarmState(file, now=now + 60)
        assert again.caught_today == 7
        # The teleports of an earlier run are not known
        assert again.synced == 0. and again.needs_reload(spot)
        # 04:00 the next day clears every clock
        tomorrow = datetime(2026, 12, 6, 4, 0, 1, tzinfo=SERVER_TZ).timestamp()
        fresh = FarmState(file, now=tomorrow)
        assert fresh.ready == {} and fresh.caught_today == 0

    def test_shiny_names_cn_jp(self):
        from tasks.kibo.shiny import is_shiny_name
        assert is_shiny_name('异色小浮蝶')
        assert is_shiny_name('星彩森彩灵蝶')
        assert is_shiny_name('異彩のハルウ')
        assert is_shiny_name('星彩のモルフォーレ')
        assert not is_shiny_name('小浮蝶')
        assert not is_shiny_name('Lv.28 浮蝶')
        assert not is_shiny_name('')

    def test_farm_stats_rate(self):
        from tasks.kibo.farm import FarmStats
        stats = FarmStats(start=0.)
        stats.caught = 12
        assert stats.per_hour(1800.) == 24.0

    def test_name_is_plain_strict(self):
        from tasks.kibo.shiny import name_is_plain
        names = ('小浮蝶', '浮蝶', '幻蝶', '森彩灵蝶', 'ハルウ')
        assert name_is_plain('小浮蝶', 22, names)
        # one glyph misread, same length and width: still the plain name
        assert name_is_plain('小浮碟', 18, names)
        # a special name: longer text, or wider glyphs, or the word itself
        assert not name_is_plain('异色小浮蝶', 40, names)
        assert not name_is_plain('色小浮蝶', 34, names)
        assert not name_is_plain('小浮蝶', 40, names)
        assert not name_is_plain('異彩のハルウ', 48, names)
        # not sure: a part read, no glyphs measured
        assert not name_is_plain('幻', 8, names)
        assert not name_is_plain('小浮蝶', 1, names)
        assert not name_is_plain('', 20, names)

    def test_reload_batch_waits_for_spots_coming_due(self, tmp_path):
        from tasks.kibo.farm import RELOAD_PATIENCE, FarmState
        a = FarmSpot(key='fight:a', kind='fight', species=None, plane=100000, position=(0., 0.), reborn_seconds=600)
        b = FarmSpot(key='fight:b', kind='fight', species=None, plane=100000, position=(9., 0.), reborn_seconds=600)
        state = FarmState(now=1000.)
        state.wait_respawn(a, 1000.)
        state.wait_respawn(b, 1030.)
        # a is due, b comes due within the patience: one teleport for both, later
        assert state.reload_batch([a, b], 1000.) == []
        assert {s.key for s in state.reload_batch([a, b], 1030.)} == {'fight:a', 'fight:b'}
        # nothing else coming: at once
        state.wait_respawn(b, 1000. + RELOAD_PATIENCE + 60)
        assert [s.key for s in state.reload_batch([a, b], 1000.)] == ['fight:a']
        # the first waited long enough
        state.wait_respawn(b, 1000. + RELOAD_PATIENCE + 1)
        assert [s.key for s in state.reload_batch([a, b], 1000. + RELOAD_PATIENCE)] == ['fight:a']

    def test_farm_rotation_butterflies_and_bats(self):
        from tasks.kibo.farm import farm_rotation
        assert farm_rotation('森彩灵蝶') == ['森彩灵蝶', 500360]
        assert farm_rotation(500043) == [500043, 500360]
        assert farm_rotation('怯影之翼') == ['怯影之翼', 500185]
        assert farm_rotation('菜鸡') == ['菜鸡']
        spots = resolve_farm_spots(farm_rotation('森彩灵蝶'), method='wild_only')
        names = {s.species.id for s in spots if s.species is not None}
        assert {500043, 500573} <= names

    def test_value_order_first_sweep_and_learned(self):
        from tasks.kibo.farm import FarmState
        a = FarmSpot(key='fight:a', kind='fight', species=None, plane=100000, position=(0., 0.), reborn_seconds=600)
        b = FarmSpot(key='fight:b', kind='fight', species=None, plane=100000, position=(50., 0.), reborn_seconds=600)
        state = FarmState(now=1000.)
        # a looked at today and empty on most visits, b not looked at since 04:00: b first, farther as it is
        state.wait_respawn(a, 900.)
        state.learned['fight:a'] = [10, 1]
        state.synced = 1000.

        def value(spot, travel):
            return state.chance(spot) / (travel + 25.)
        spot, wait = select_next_farm_spot([a, b], state.ready, 1000., current_plane=100000, current_pos=(0., 0.),
                                           value=value)
        assert spot.key == 'fight:b' and wait == 0.
        assert state.chance(b) > state.chance(a)

    def test_kill_guard_never_attacks_unsure(self, monkeypatch):
        kibo = KiboCatch(config=Config('template', task='KiboCatch'), device=_FakeDev())
        attacks = []
        monkeypatch.setattr(kibo, 'field_attack', lambda taps=3: attacks.append(taps))
        monkeypatch.setattr(kibo, 'field_tap', lambda button: attacks.append(button))
        spot = FarmSpot(key='fight:x', kind='fight', species=KiboSpecies.find(500043), plane=100000,
                        position=(0., 0.), reborn_seconds=600)
        # Not surely plain on the first frame: nothing pressed
        monkeypatch.setattr(kibo, 'farm_plates_plain', lambda names: None)
        assert kibo.farm_kill_plain(spot) == 'unsure'
        # Plain on one frame only: nothing pressed
        frames = [['p'], None]
        monkeypatch.setattr(kibo, 'farm_plates_plain', lambda names: frames.pop(0))
        assert kibo.farm_kill_plain(spot) == 'unsure'
        assert attacks == []
        assert {'小浮蝶', '浮蝶', '幻蝶', '森彩灵蝶'} <= set(kibo.farm_plain_names(spot))

    def test_kill_only_species_whose_flash_variant_has_a_name(self, monkeypatch):
        kibo = KiboCatch(config=Config('template', task='KiboCatch'), device=_FakeDev())
        attacks = []
        monkeypatch.setattr(kibo, 'field_attack', lambda taps=3: attacks.append(taps))
        monkeypatch.setattr(kibo, 'field_tap', lambda button: attacks.append(button))
        monkeypatch.setattr(kibo, 'farm_plates_plain', lambda names: ['p'])
        monkeypatch.setattr(kibo, 'field_special_kibo', lambda: None)
        # 小岩蹄: its 闪光 variant has no name of its own, two plain reads mean nothing
        spot = FarmSpot(key='fight:x', kind='fight', species=KiboSpecies.find(500467), plane=101000,
                        position=(0., 0.), reborn_seconds=600)
        assert kibo.farm_kill_plain(spot) == 'unsure'
        assert attacks == []

    def test_stay_at_a_camp_of_several_kibo(self, tmp_path):
        main = StubFarmKibo(tmp_path, wild_results=['caught', 'caught', 'none'])
        caught = main.kibo_farm(
            '森彩灵蝶', count=2, method='wild_only', family=True, max_wait=1200.,
            now_fn=lambda: main.now[0], sleep_fn=lambda s: main.now.__setitem__(0, main.now[0] + s),
        )
        assert caught == 2
        assert main.wild_calls[0] == main.wild_calls[1]

    def test_kill_vetoed_by_special_of_the_big_map(self, monkeypatch):
        kibo = KiboCatch(config=Config('template', task='KiboCatch'), device=_FakeDev())
        attacks = []
        monkeypatch.setattr(kibo, 'field_attack', lambda taps=3: attacks.append(taps))
        monkeypatch.setattr(kibo, 'field_tap', lambda button: attacks.append(button))
        spot = FarmSpot(key='fight:x', kind='fight', species=KiboSpecies.find(500043), plane=100000,
                        position=(0., 0.), reborn_seconds=600)
        # Every plate reads plain, but a special kibo of the census is near: nothing pressed
        monkeypatch.setattr(kibo, 'farm_plates_plain', lambda names: ['p'])
        monkeypatch.setattr(kibo, 'field_special_kibo', lambda: ('special_kibo', 1., 2., 0))
        assert kibo.farm_kill_plain(spot) == 'unsure'
        assert attacks == []
