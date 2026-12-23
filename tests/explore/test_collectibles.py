from unittest.mock import MagicMock

import numpy as np
import pytest
from alasio.base.image.imfile import image_load
from alasio.base.timer import Timer
from alasio.testing.screenshot import image

from module.base.button import ClickButton
from module.config.config import Config
from module.config.config_file import ConfigFile
from tasks.explore.collectibles import (
    ASTRAXIOM_INTERACTIONS,
    ASTRAXIOM_THRESHOLD,
    COLLECTIBLE_EXPLORE_EXP,
    DEFAULT_CATEGORIES,
    EGG_THRESHOLD,
    FLIGHT_UNLOCK_EXP,
    KIBO_PUZZLE_BUTTON,
    PUZZLE_THRESHOLD,
    READABLE_CLOSE,
    READABLE_INTERACTIONS,
    READABLE_THRESHOLD,
    SCENIC_THRESHOLD,
    WUMI_INTERACTIONS,
    WUMI_THRESHOLD,
    WorldCollectibles,
    WorldExplore,
    collectible_leg_value,
    estimate_explore_level,
    estimate_oculus_level,
    explore_progress_summary,
    is_book_reader_close_button,
    is_puzzle_button_ready,
    normalize_categories,
    parse_explore_level,
)
from tasks.map.interact import interact_ocr
from tasks.map.keywords import Teleport
from tasks.map.route.planner import RouteLeg, RouteStop, plan_route
from tasks.map.route.record import RouteRecord
from tasks.map.route.target import RouteTarget, select_targets
from tasks.map.world.world import DONE, FAILED, SKIP, RouteRun
from tests.sim import SimDevice

WORLD_DAY = image_load('collection/base/world_day.webp')
POPUP_REWARD = image_load('collection/base/popup_get_reward.webp')
MENU_SCREEN = image_load('collection/base/menu.webp')
# Synthetic dark fullscreen book reader overlay (no MENU_CLOSE/MENU_BACK -> tests BACK/ESC dismissal)
BOOK_OVERLAY = np.full((720, 1280, 3), 24, dtype=np.uint8)


class OverlaySimDevice(SimDevice):
    """SimDevice whose screen transitions between world HUD, reward popup, menu close, and book overlay."""

    def __init__(self, clock, states, close_on_click=(), close_on_back=()):
        self.states = list(states)
        self.close_on_click = set(close_on_click)
        self.close_on_back = set(close_on_back)
        super().__init__(clock)

    @property
    def state(self):
        return self.states[0]

    def _advance(self):
        if len(self.states) > 1:
            self.states.pop(0)

    def render(self):
        return {
            'main': WORLD_DAY,
            'reward': POPUP_REWARD,
            'menu_book': MENU_SCREEN,
            'esc_book': BOOK_OVERLAY,
        }[self.state]

    def on_click(self, button):
        if self.state in self.close_on_click:
            self._advance()

    def on_key_back(self):
        if self.state in self.close_on_back:
            self._advance()


def make_collectibles(device):
    return WorldCollectibles(Config('template'), device=device)


class TestCollectibleTargets:
    def test_alias_and_categories(self):
        assert WorldExplore is WorldCollectibles
        assert normalize_categories(['astraxiom', 'wumi', 'astraxiom', 'readable']) == (
            'astraxiom', 'wumi', 'readable')
        assert normalize_categories(['chest', 'astraxiom']) == ('chest', 'astraxiom')
        with pytest.raises(ValueError):
            normalize_categories(['nonexistent'])

    def test_exact_counts_across_planes(self):
        # Plane 100000 (新芽山谷): 59 星律, 28 乌咪, 12 书籍, 67 宝箱
        c100 = {cat: select_targets(100000, categories=[cat]) for cat in ('astraxiom', 'wumi', 'readable', 'chest')}
        assert len(c100['astraxiom']) == 59
        assert len(c100['wumi']) == 28
        assert len(c100['readable']) == 12
        assert len(c100['chest']) == 67

        # Plane 101000 (弗利斯城邦): 46 星律, 33 乌咪, 31 书籍, 9 宝箱
        c101 = {cat: select_targets(101000, categories=[cat]) for cat in ('astraxiom', 'wumi', 'readable', 'chest')}
        assert len(c101['astraxiom']) == 46
        assert len(c101['wumi']) == 33
        assert len(c101['readable']) == 31
        assert len(c101['chest']) == 9

        # Combined across main open-world planes (100000 + 101000): 105 星律, 61 乌咪, 43 书籍
        assert len(c100['astraxiom']) + len(c101['astraxiom']) == 105
        assert len(c100['wumi']) + len(c101['wumi']) == 61
        assert len(c100['readable']) + len(c101['readable']) == 43

        # Including 200000 (夏露露村: 1 乌咪, 2 书籍): 105 星律, 62 乌咪, 45 书籍
        c200_wumi = select_targets(200000, categories=['wumi'])
        c200_read = select_targets(200000, categories=['readable'])
        assert len(c100['wumi']) + len(c101['wumi']) + len(c200_wumi) == 62
        assert len(c100['readable']) + len(c101['readable']) + len(c200_read) == 45

    @image('base/world_day.webp')
    def test_gate_and_record_filtering(self, main: WorldCollectibles, tmp_path):
        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        main.nav_fly_has_stamina = False

        # Plane 100000 default closed gates exclude 15 astraxiom and 2 non-story wumi (plus 5 isstory=1 props)
        t100_astr = main.collectible_targets(100000, record, categories=['astraxiom'])
        t100_wumi = main.collectible_targets(100000, record, categories=['wumi'])
        t100_read = main.collectible_targets(100000, record, categories=['readable'])
        assert len(t100_astr) == 44
        assert len(t100_wumi) == 21
        assert len(t100_read) == 12

        # None of the selected targets lie inside any closed WorldGate polygon
        gates_100 = main.nav_gates_closed(100000)
        assert gates_100
        for target in t100_astr + t100_wumi + t100_read:
            assert not any(g.covers(*target.position) for g in gates_100)

        # Plane 101000 default closed gate excludes 1 readable
        t101_astr = main.collectible_targets(101000, record, categories=['astraxiom'])
        t101_wumi = main.collectible_targets(101000, record, categories=['wumi'])
        t101_read = main.collectible_targets(101000, record, categories=['readable'])
        assert len(t101_astr) == 46
        assert len(t101_wumi) == 33
        assert len(t101_read) == 30

        # Marking targets done in RouteRecord permanently filters them out (reborn == '')
        first_astr = t100_astr[0]
        record.done(first_astr)
        after = {t.object_id for t in main.collectible_targets(100000, record, categories=['astraxiom'])}
        assert first_astr.object_id not in after
        assert len(after) == 43

        # Opening all story-gated WorldGates unlocks the gated collectibles
        main.nav_condition = lambda _cond: True
        unlocked_astr = main.collectible_targets(100000, record, categories=['astraxiom'])
        # 59 total - 1 collected - any permanent gate without opens_at
        assert len(unlocked_astr) > 43

    @image('base/world_day.webp')
    def test_flight_vs_ground_filtering_and_aerial_planning(self, main: WorldCollectibles, tmp_path):
        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))

        # Ground-only filter keeps conservative near-landing targets
        ground_100 = main.collectible_targets(100000, record, categories=DEFAULT_CATEGORIES, allow_flight=False)
        ground_101 = main.collectible_targets(101000, record, categories=DEFAULT_CATEGORIES, allow_flight=False)
        assert 0 < len(ground_100) < 20
        assert 0 < len(ground_101) < 25
        assert {t.kind for t in ground_100} == {'astraxiom', 'wumi', 'readable'}
        assert {t.kind for t in ground_101} == {'astraxiom', 'wumi', 'readable'}

        # Confirmed no-stamina 3D flight unlocks all open high-altitude & clifftop collectibles
        main.nav_fly_has_stamina = False
        assert main.collectible_flight_enabled(100000)
        flight_100 = main.collectible_targets(100000, record, categories=DEFAULT_CATEGORIES)
        flight_101 = main.collectible_targets(101000, record, categories=DEFAULT_CATEGORIES)
        assert len(flight_100) == 44 + 21 + 12 == 77
        assert len(flight_101) == 46 + 33 + 30 == 109
        assert len(flight_100) > len(ground_100) * 4
        assert len(flight_101) > len(ground_101) * 4

        # Fast 3D aerial route planning has zero unreachable stops on both planes
        for plane, targets in ((100000, flight_100), (101000, flight_101)):
            teleports = main.world_teleports(plane)
            plan = plan_route(targets, teleports, plane=plane, walk=False, roads=False)
            assert plan.unreachable == []
            assert len(plan.targets) == len(targets)
            assert plan.legs

        # Stamina-bound glider disables 3D flight harvesting -> conservative ground targets
        main.nav_fly_has_stamina = True
        assert not main.collectible_flight_enabled(100000)
        assert len(main.collectible_targets(100000, record, categories=DEFAULT_CATEGORIES)) == len(ground_100)

        # Regionally locked flight disables 3D flight harvesting even with no-stamina mount
        main.nav_fly_has_stamina = False
        main._fly_plane_locked_set().add(100000)
        assert not main.collectible_flight_enabled(100000)
        assert main.collectible_flight_enabled(101000)

    @image('base/world_day.webp')
    def test_collect_plane_aerial_and_ground_downgrade(self, main: WorldCollectibles, tmp_path):
        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        main.nav_fly_has_stamina = None
        seen = []

        def fake_route_run(plan, handler, **kwargs):
            seen.append((plan, main._collect_aerial_pass, kwargs.get('enough')))
            if main._collect_aerial_pass:
                # Simulate mid-run detection of stamina-bound glider -> enough() stops aerial pass
                main.nav_fly_has_stamina = True
                assert kwargs['enough']() is True
                return RouteRun(aborted='enough')
            return RouteRun(done=len(plan.targets))

        main.route_run = fake_route_run
        run = main.collect_plane(100000, record, categories=DEFAULT_CATEGORIES, limit=Timer(600).start())
        assert len(seen) == 2
        aerial_plan, was_aerial_1, _ = seen[0]
        ground_plan, was_aerial_2, _ = seen[1]
        assert was_aerial_1 is True and was_aerial_2 is False
        assert aerial_plan.unreachable == []
        assert len(aerial_plan.targets) == 77
        assert 0 < len(ground_plan.targets) < len(aerial_plan.targets)
        assert run.done == len(ground_plan.targets)

    @image('base/world_day.webp')
    def test_route_thresholds_and_leg_value(self, main: WorldCollectibles):
        assert main.route_threshold(RouteStop(position=(0, 0), kind='astraxiom')) == ASTRAXIOM_THRESHOLD
        assert main.route_threshold(RouteStop(position=(0, 0), kind='readable')) == READABLE_THRESHOLD
        assert main.route_threshold(RouteStop(position=(0, 0), kind='wumi')) == WUMI_THRESHOLD
        assert main.route_threshold(RouteStop(position=(0, 0), kind='chest')) == main.STOP_THRESHOLD

        # A leg with astraxiom (15 exp) scores higher than an equal-length leg with readable (0 exp -> 5 tie-break)
        tp = Teleport.find(1000001)
        astr_stop = RouteStop(position=(0, 0), kind='astraxiom',
                              target=RouteTarget((0, 0), 'astraxiom', 1, 8001700, 100000))
        read_stop = RouteStop(position=(0, 0), kind='readable',
                              target=RouteTarget((0, 0), 'readable', 2, 171041, 100000))
        leg_astr = RouteLeg(teleport=tp, stops=[astr_stop], length=100.)
        leg_read = RouteLeg(teleport=tp, stops=[read_stop], length=100.)
        assert collectible_leg_value(leg_astr) > collectible_leg_value(leg_read)


class TestAerialFallback:
    @image('base/world_day.webp')
    def test_aerial_fallback_clear_and_distance_and_gates(self, main: WorldCollectibles):
        main.nav_fly_has_stamina = False
        locked = Teleport.find(1000012)  # 残迹深涧
        nearby = Teleport.find(1000001)  # 狼嚎平原
        target_pos = (nearby.landing[0] + 25., nearby.landing[1] + 25.)
        main.teleport_locked.add(locked)

        # Nearby target within FLY_MAX_DIST and clear of gates -> teleports to nearest unlocked landing
        teleported = []
        main.teleport = lambda tp: teleported.append(tp) or True
        main.nav_flight_clear_of_gates = lambda plane_id, a, b: True
        chosen = main.route_fallback(locked, target_pos)
        assert chosen == nearby
        assert teleported == [nearby]

        # If nearest candidate crosses a closed gate, skip it and pick the next unobstructed landing
        teleported.clear()
        main.nav_flight_clear_of_gates = lambda plane_id, a, b: a != nearby.landing
        chosen2 = main.route_fallback(locked, target_pos)
        assert chosen2 is not None and chosen2 is not False and chosen2 != nearby

        # If every candidate crosses a closed gate -> return False (skip leg), NOT None (do not abort whole map)
        main.nav_flight_clear_of_gates = lambda plane_id, a, b: False
        assert main.route_fallback(locked, target_pos) is False

        # Target farther than FLY_MAX_DIST from every landing -> False
        main.nav_flight_clear_of_gates = lambda plane_id, a, b: True
        assert main.route_fallback(locked, (99999., 99999.)) is False

        # Ground-only mode skips locked leg cleanly (FALLBACK_METRES = 0.)
        main.nav_fly_has_stamina = True
        assert main.route_fallback(locked, target_pos) is False


class TestStopHandlers:
    def test_wumi_and_readable_interaction_patterns(self):
        # Verify exact WorldInteraction keywords match expected HUD texts
        wumi_ocr = interact_ocr(WUMI_INTERACTIONS)
        assert wumi_ocr.after_process('与乌咪互动') == '与{0}互动'
        assert any(k.cn == '调查' for k in WUMI_INTERACTIONS)
        assert any(k.cn == '抚摸' for k in WUMI_INTERACTIONS)
        assert any(k.cn == '查看' for k in WUMI_INTERACTIONS)

        assert any(k.id == 4150 and k.cn == '阅读' for k in READABLE_INTERACTIONS)
        assert any(k.id == 10030 and k.cn == '阅读' for k in READABLE_INTERACTIONS)
        assert any(k.id == 10031 and k.cn == '织补星律' for k in ASTRAXIOM_INTERACTIONS)

    def test_astraxiom_auto_collect_and_popup_and_prompt(self, clock):
        stop = RouteStop(position=(-443.5, -362.5), kind='astraxiom',
                         target=RouteTarget((-443.5, -362.5), 'astraxiom', 400271, 8001700, 100000))

        # 1) Proximity auto-collect on approach (no prompt row, stays on page_main)
        dev = OverlaySimDevice(clock, ['main'])
        main = make_collectibles(dev)
        main.interact_row = lambda kw: None
        assert main.collect_stop(stop) == DONE
        assert main.collected_counts['astraxiom'] == 1

        # 2) Proximity pickup triggers brief reward popup -> handled via ui_additional() back to page_main
        dev = OverlaySimDevice(clock, ['reward', 'main'], close_on_click={'reward'})
        main = make_collectibles(dev)
        ui_calls = []
        orig_ui_add = main.ui_additional

        def spy_ui_add():
            res = orig_ui_add()
            ui_calls.append(res)
            return res

        main.ui_additional = spy_ui_add
        assert main.collect_stop(stop) == DONE
        assert True in ui_calls
        assert dev.state == 'main'
        assert main.collected_counts['astraxiom'] == 1

        # 3) Explicit prompt row shown -> tapped via interact_until_gone
        dev = OverlaySimDevice(clock, ['main'])
        main = make_collectibles(dev)
        fake_btn = ClickButton((780, 350, 840, 380), name='ASTRAXIOM_ROW')
        main.interact_row = lambda kw: fake_btn
        mock_until = MagicMock(return_value=True)
        main.interact_until_gone = mock_until
        assert main.collect_stop(stop) == DONE
        mock_until.assert_called_once()
        assert mock_until.call_args.args[0] == ASTRAXIOM_INTERACTIONS

    def test_wumi_interact_and_popup_and_stuck(self, clock):
        stop = RouteStop(position=(-120.2, -894.9), kind='wumi',
                         target=RouteTarget((-120.2, -894.9), 'wumi', 300044, 6021230, 100000))

        # 1) Row tapped until gone + follow-up reward popup dismissed via ui_additional()
        dev = OverlaySimDevice(clock, ['main', 'reward', 'main'], close_on_click={'reward'})
        main = make_collectibles(dev)

        def fake_until_gone(kw, **kwargs):
            assert kw == WUMI_INTERACTIONS
            dev._advance()  # tapping wumi opens a follow-up reward popup
            return True

        main.interact_until_gone = fake_until_gone
        assert main.collect_stop(stop) == DONE
        assert dev.state == 'main'
        assert main.collected_counts['wumi'] == 1

        # 2) Row stays stuck -> FAILED
        dev = OverlaySimDevice(clock, ['main'])
        main = make_collectibles(dev)
        fake_btn = ClickButton((780, 350, 840, 380), name='WUMI_ROW')
        main.interact_until_gone = lambda kw, **kwargs: False
        main.interact_row = lambda kw: fake_btn
        assert main.collect_stop(stop) == FAILED
        assert main.collected_counts['wumi'] == 0

        # 3) Proximity-triggered / already collected (no row) -> DONE
        dev = OverlaySimDevice(clock, ['main'])
        main = make_collectibles(dev)
        main.interact_until_gone = lambda kw, **kwargs: False
        main.interact_row = lambda kw: None
        assert main.collect_stop(stop) == DONE
        assert main.collected_counts['wumi'] == 1

    def test_readable_menu_close_and_back_esc_and_missing(self, clock):
        stop = RouteStop(position=(56.5, -343.1), kind='readable',
                         target=RouteTarget((56.5, -343.1), 'readable', 903211, 171041, 100000))
        read_btn = ClickButton((780, 350, 840, 380), name='READ_ROW')

        # 1) Taps 阅读 -> opens overlay with MENU_CLOSE X -> closes -> reward popup -> back to page_main -> DONE
        dev = OverlaySimDevice(clock, ['main', 'menu_book', 'reward', 'main'],
                               close_on_click={'main', 'menu_book', 'reward'})
        main = make_collectibles(dev)
        main.interact_row = lambda kw: read_btn if dev.state == 'main' else None
        assert main.collect_stop(stop) == DONE
        assert dev.state == 'main'
        assert main.collected_counts['readable'] == 1

        # 2) Taps 阅读 -> opens custom fullscreen book overlay -> closed cleanly with key_back() (ESC/BACK) -> DONE
        dev = OverlaySimDevice(clock, ['main', 'esc_book', 'main'],
                               close_on_click={'main'}, close_on_back={'esc_book'})
        main = make_collectibles(dev)
        main.interact_row = lambda kw: read_btn if dev.state == 'main' else None
        assert main.collect_stop(stop) == DONE
        assert dev.state == 'main'
        assert 'BACK' in dev.keys
        assert main.collected_counts['readable'] == 1

        # 3) No 阅读 row shown -> FAILED
        dev = OverlaySimDevice(clock, ['main'])
        main = make_collectibles(dev)
        main.interact_row = lambda kw: None
        assert main.collect_stop(stop) == FAILED
        assert main.collected_counts['readable'] == 0

        # 4) Overlay refuses to close -> bounded timeout returns FAILED (never hangs)
        dev = OverlaySimDevice(clock, ['main', 'esc_book'], close_on_click={'main'})
        main = make_collectibles(dev)
        main.BOOK_CLOSE_TIMEOUT = 2.5
        main.interact_row = lambda kw: read_btn if dev.state == 'main' else None
        assert main.collect_stop(stop) == FAILED

    def test_chest_delegation_and_record_integration(self, clock, tmp_path):
        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        dev = OverlaySimDevice(clock, ['main'])
        main = make_collectibles(dev)

        chest_target = select_targets(100000, categories=['chest'])[0]
        stop = RouteStop(position=chest_target.position, kind='chest', target=chest_target)
        main.chest_open = MagicMock(return_value=DONE)

        assert main.collect_stop(stop) == DONE
        main.chest_open.assert_called_once_with(stop)
        assert main.collected_counts['chest'] == 1

        # Unknown stop kind skips cleanly
        assert main.collect_stop(RouteStop(position=(0, 0), kind='unknown_kind')) == SKIP

        # RouteRecord marks completed collectibles permanently done
        astr_target = select_targets(100000, categories=['astraxiom'])[0]
        record.done(astr_target)
        assert not record.available(astr_target)
        assert record.entries[astr_target.key]['until'] is None


class TestExploreProgressSummary:
    def test_progress_math_100000_and_101000(self, tmp_path):
        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))

        # Fresh plane 100000 (新芽山谷)
        p100 = explore_progress_summary(100000, record)
        assert p100.plane == 100000
        assert p100.categories['astraxiom'].total == 59
        assert p100.categories['astraxiom'].collected == 0
        assert p100.categories['astraxiom'].remaining == 59
        assert p100.categories['astraxiom'].open_remaining == 44
        assert p100.categories['astraxiom'].gated_remaining == 15
        assert p100.categories['wumi'].total == 28
        assert p100.categories['wumi'].open_remaining == 26
        assert p100.categories['wumi'].gated_remaining == 2
        assert p100.categories['readable'].total == 12
        assert p100.categories['chest'].total == 67
        assert p100.collected_exp == 0
        assert p100.remaining_exp == 59 * COLLECTIBLE_EXPLORE_EXP['astraxiom'] + 28 * COLLECTIBLE_EXPLORE_EXP['wumi']
        assert p100.remaining_exp == 1305
        assert p100.open_remaining_exp == 44 * 15 + 26 * 15 == 1050
        assert p100.flight_unlock_exp == FLIGHT_UNLOCK_EXP[100000] == 1100
        assert p100.flight_unlock_ratio == 0.0
        assert not p100.flight_unlocked_estimate
        assert p100.estimated_level == 0
        assert p100.oculus_required == 56
        assert p100.oculus_level == 0

        # Collect 20 astraxiom, 10 wumi, 5 readable, 3 chest; fail 1 astraxiom (must NOT count as collected)
        astr_list = select_targets(100000, categories=['astraxiom'])
        wumi_list = select_targets(100000, categories=['wumi'])
        read_list = select_targets(100000, categories=['readable'])
        chest_list = select_targets(100000, categories=['chest'])
        for t in astr_list[:20]:
            record.done(t)
        record.failed(astr_list[20])
        for t in wumi_list[:10]:
            record.done(t)
        for t in read_list[:5]:
            record.done(t)
        for t in chest_list[:3]:
            record.done(t)

        mid = explore_progress_summary(100000, record)
        assert mid.categories['astraxiom'].collected == 20
        assert mid.categories['astraxiom'].remaining == 39
        assert mid.categories['wumi'].collected == 10
        assert mid.categories['wumi'].remaining == 18
        assert mid.categories['readable'].collected == 5
        assert mid.categories['readable'].remaining == 7
        assert mid.categories['chest'].collected == 3
        assert mid.categories['chest'].remaining == 64
        assert mid.collected_exp == 20 * 15 + 10 * 15 == 450
        assert mid.remaining_exp == 1305 - 450 == 855
        assert abs(mid.flight_unlock_ratio - 450 / 1100) < 1e-9
        # 3+3+4+5+5 = 20 -> oculus lv 5
        assert mid.oculus_level == 5
        assert not mid.flight_unlocked_estimate

        # With base_exp from activated teleports (e.g. 650 -> 1100 total), Lv 2 flight unlock reached
        with_nodes = explore_progress_summary(100000, record, base_exp=650)
        assert with_nodes.estimated_exp == 1100
        assert with_nodes.flight_unlock_ratio == 1.0
        assert with_nodes.flight_unlocked_estimate is True
        assert with_nodes.estimated_level == 2

        # Plane 101000 (弗利斯城邦): collecting all 46 astraxiom + 33 wumi exceeds 1040 flight threshold & maxes oculus
        rec101 = RouteRecord(ConfigFile('apc', 'route101', folder=str(tmp_path)))
        for t in select_targets(101000, categories=['astraxiom', 'wumi']):
            rec101.done(t)
        p101 = explore_progress_summary(101000, rec101)
        assert p101.collected_exp == 46 * 15 + 33 * 15 == 1185
        assert p101.flight_unlock_exp == 1040
        assert p101.flight_unlocked_estimate is True
        assert p101.flight_unlock_ratio == 1.0
        assert p101.estimated_level == 2
        assert p101.oculus_required == 32
        assert p101.oculus_level == 7
        assert 'ExploreProgress(' in str(p101)

    def test_level_and_oculus_estimators(self):
        assert estimate_explore_level(100000, 0) == 0
        assert estimate_explore_level(100000, 549) == 0
        assert estimate_explore_level(100000, 550) == 1
        assert estimate_explore_level(100000, 1100) == 2
        assert estimate_explore_level(100000, 6820) == 10
        assert estimate_explore_level(101000, 1040) == 2
        assert estimate_explore_level(101000, 6440) == 10

        assert estimate_oculus_level(100000, 2) == 0
        assert estimate_oculus_level(100000, 3) == 1
        assert estimate_oculus_level(100000, 56) == 10
        assert estimate_oculus_level(101000, 32) == 7

        assert parse_explore_level('探索度lv2') == 2
        assert parse_explore_level('探索度 lv 1') == 1
        assert parse_explore_level('等级10') == 10
        assert parse_explore_level('采集物') is None

    @image('map/bigmap/open.webp')
    def test_bigmap_explore_level_100000(self, main: WorldCollectibles):
        assert main.bigmap_explore_level() == 2

    @image('map/bigmap/fris_zoom15.webp')
    def test_bigmap_explore_level_101000(self, main: WorldCollectibles):
        assert main.bigmap_explore_level() == 1


class TestLiveCalibratedUpgrades:
    def test_astraxiom_threshold_single_waypoint_and_climb_priority(self):
        # ASTRAXIOM_THRESHOLD >= STOP_THRESHOLD (2.0) keeps route_walk on a single flying waypoint
        assert ASTRAXIOM_THRESHOLD >= 2.0

        # Extreme vertical climb (e.g. 日渡塔 +183 m spire) is deprioritized behind normal flat/hilltop legs
        tp = Teleport.find(1000001)
        base_h = tp.landing_height or 20.0
        flat_stop = RouteStop(
            position=(0, 0), kind='astraxiom',
            target=RouteTarget((0, 0), 'astraxiom', 1, 8001700, 100000, height=base_h + 5.0),
        )
        spire_stop = RouteStop(
            position=(10, 0), kind='astraxiom',
            target=RouteTarget((10, 0), 'astraxiom', 2, 8001700, 100000, height=base_h + 183.0),
        )
        leg_flat = RouteLeg(teleport=tp, stops=[flat_stop], length=120.)
        leg_spire = RouteLeg(teleport=tp, stops=[spire_stop], length=25.)
        assert collectible_leg_value(leg_flat) > collectible_leg_value(leg_spire)

    def test_book_reader_close_button_detection_and_one_tap_close(self, clock):
        # Plain dark screen & world screen must NOT trigger book close button detector
        assert not is_book_reader_close_button(WORLD_DAY)
        assert not is_book_reader_close_button(BOOK_OVERLAY)

        # Paint the live-verified dark circular disc + white 4-point star X at READABLE_CLOSE
        book_img = np.full((720, 1280, 3), 235, dtype=np.uint8)
        x1, y1, x2, y2 = READABLE_CLOSE.area
        book_img[y1:y2, x1:x2] = (55, 55, 60)
        # White 4-point star inside (8..30, 7..29) ~81 white pixels
        book_img[y1 + 14:y1 + 22, x1 + 14:x1 + 24] = (245, 245, 245)
        assert is_book_reader_close_button(book_img)

        # Simulate a live book reader that IGNORES Android KEY_BACK and only closes when READABLE_CLOSE is clicked
        class BookSimDevice(SimDevice):
            def __init__(self, clk):
                self.open = True
                self.clicked_close = False
                super().__init__(clk)

            def render(self):
                return book_img if self.open else WORLD_DAY

            def on_click(self, button):
                if button == READABLE_CLOSE or getattr(button, 'name', '') == 'READABLE_CLOSE':
                    self.clicked_close = True
                    self.open = False

            def on_key_back(self):
                # Android BACK is ignored on live book reader overlays
                pass

        dev = BookSimDevice(clock)
        main = make_collectibles(dev)
        assert main.close_overlay_to_main(timeout=6.0, settle=0.5, prefer_readable_close=True) is True
        assert dev.clicked_close is True
        assert 'BACK' not in dev.keys

    @image('base/world_day.webp')
    def test_expanded_categories_scenic_puzzle_and_kibo_egg(self, main: WorldCollectibles, tmp_path):
        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        main.nav_fly_has_stamina = False

        assert normalize_categories(['astraxiom', 'scenic', 'puzzle', 'kibo_egg']) == (
            'astraxiom', 'scenic', 'puzzle', 'kibo_egg'
        )
        assert main.route_threshold(RouteStop(position=(0, 0), kind='scenic')) == SCENIC_THRESHOLD
        assert main.route_threshold(RouteStop(position=(0, 0), kind='kibo_egg')) == EGG_THRESHOLD
        assert main.route_threshold(RouteStop(position=(0, 0), kind='kibo_puzzle')) == PUZZLE_THRESHOLD

        scenic_100 = main.collectible_targets(100000, record, categories=['scenic'])
        puzzles_100 = main.collectible_targets(100000, record, categories=['puzzle'])
        eggs_100 = main.collectible_targets(100000, record, categories=['kibo_egg'])
        # Default closed WorldGates + story-prop filter exclude gated/story items on plane 100000
        assert len(scenic_100) == 7
        assert len(puzzles_100) == 68
        assert len(eggs_100) == 35

        # Golden ring detector on KIBO_PUZZLE_BUTTON: 0 on normal world HUD, True with 4-quadrant golden halo
        assert not is_puzzle_button_ready(WORLD_DAY)
        halo = WORLD_DAY.copy()
        yy, xx = np.ogrid[:720, :1280]
        ring = ((xx - 970) ** 2 + (yy - 404) ** 2 >= 33 ** 2) & ((xx - 970) ** 2 + (yy - 404) ** 2 <= 43 ** 2)
        halo[ring] = (250, 230, 120)
        assert is_puzzle_button_ready(halo)

    def test_collect_puzzle_clicks_golden_halo_and_opens_spawned_chest(self, clock):
        halo_img = WORLD_DAY.copy()
        yy, xx = np.ogrid[:720, :1280]
        ring = ((xx - 970) ** 2 + (yy - 404) ** 2 >= 33 ** 2) & ((xx - 970) ** 2 + (yy - 404) ** 2 <= 43 ** 2)
        halo_img[ring] = (250, 230, 120)

        class PuzzleSim(SimDevice):
            def __init__(self, clk):
                self.solved = False
                self.taps = 0
                super().__init__(clk)

            def render(self):
                return WORLD_DAY if self.solved else halo_img

            def on_click(self, button):
                if button == KIBO_PUZZLE_BUTTON or getattr(button, 'name', '') == 'KIBO_PUZZLE_BUTTON':
                    self.taps += 1
                    self.solved = True

        dev = PuzzleSim(clock)
        main = make_collectibles(dev)
        chest_opened = []
        main.interact_row = lambda kw: ClickButton((780, 350, 840, 380), name='CHEST') if (
            dev.solved and any(k.id == 23 for k in kw)
        ) else None
        main.chest_open = lambda stop: chest_opened.append(stop) or DONE

        stop = RouteStop(
            position=(-205.6, -618.1),
            kind='kibo_puzzle',
            target=RouteTarget((-205.6, -618.1), 'kibo_puzzle', 400257, 6021110, 100000),
        )
        assert main.collect_stop(stop) == DONE
        assert dev.taps == 1
        assert len(chest_opened) == 1
        assert main.collected_counts['puzzle'] == 1

    def test_collect_astraxiom_nudges_into_1_5m_pickup_radius(self, clock):
        class WorldSim(SimDevice):
            def render(self):
                return WORLD_DAY

        dev = WorldSim(clock)
        main = make_collectibles(dev)
        main.device.screenshot()
        main.minimap = type('M', (), {'position': (0.0, 0.0)})()
        nudges = []
        main.goto = lambda wp: nudges.append((wp.position, wp.threshold, wp.speed)) or ['arrive']
        # Landed 1.8 m away (outside 1.5 m proximity interact 10040): nudges to 1.0 m
        stop = RouteStop(position=(1.8, 0.0), kind='astraxiom')
        assert main.collect_astraxiom(stop) == DONE
        assert len(nudges) == 1
        assert nudges[0][1] == 1.0 and nudges[0][2] == 'walk'
        # Already within 1.3 m: zero extra walk
        nudges.clear()
        stop_close = RouteStop(position=(0.8, 0.0), kind='astraxiom')
        assert main.collect_astraxiom(stop_close) == DONE
        assert nudges == []

    def test_collect_kibo_egg_empty_reborn_nest_returns_skip(self, clock):
        class WorldSim(SimDevice):
            def render(self):
                return WORLD_DAY

        dev = WorldSim(clock)
        main = make_collectibles(dev)
        main.device.screenshot()
        main.interact_row = lambda kw: None
        faced = []
        main.world_face_spot = lambda position, step_off, height: faced.append((position, step_off)) or True
        reborn_stop = RouteStop(
            position=(10., 20.),
            kind='kibo_egg',
            target=RouteTarget((10., 20.), 'kibo_egg', 990001, 1501, 100000, reborn='1|252000'),
        )
        assert main.collect_kibo_egg(reborn_stop) == SKIP
        # Looked for twice more, facing it: its row shows ahead of her only
        assert faced == [((10., 20.), False), ((10., 20.), True)]
        assert main.collected_counts['kibo_egg'] == 0
        static_stop = RouteStop(
            position=(10., 20.),
            kind='kibo_egg',
            target=RouteTarget((10., 20.), 'kibo_egg', 600540, 0, 100000, reborn=''),
        )
        assert main.collect_kibo_egg(static_stop) == DONE
        assert main.collected_counts['kibo_egg'] == 0

    @pytest.mark.parametrize('splash, result, eggs', [(True, DONE, 1), (False, SKIP, 0)])
    def test_collect_kibo_egg_counts_the_splash_only(self, clock, splash, result, eggs):
        class WorldSim(SimDevice):
            def render(self):
                return WORLD_DAY

        dev = WorldSim(clock)
        main = make_collectibles(dev)
        main.device.screenshot()
        main.interact_row = lambda kw: None if dev.clicks else ClickButton((786, 352, 882, 378), name='EGG_ROW')
        # The splash comes 5 s after the tap
        main.is_in_main = lambda: not (splash and dev.clicks and clock.now - tapped[0] > 5)
        tapped = []
        click = dev.click
        dev.click = lambda button, *a, **kw: (tapped.append(clock.now), click(button, *a, **kw))
        main.close_overlay_to_main = lambda **kw: True
        stop = RouteStop(position=(10., 20.), kind='kibo_egg',
                         target=RouteTarget((10., 20.), 'kibo_egg', 990001, 1501, 100000, reborn='1|252000'))
        assert main.collect_kibo_egg(stop) == result
        assert main.collected_counts['kibo_egg'] == eggs and len(tapped) == 1

    def test_update_explore_dashboard_syncs_all_four_cards(self, clock, tmp_path):
        class _Card:
            def __init__(self):
                self.value = None
                self.total = None

            def set(self, v, t):
                self.value, self.total = v, t

        dev = SimDevice(clock)
        main = make_collectibles(dev)
        main.config.ExploreAstraxiom = _Card()
        main.config.ExploreWumi = _Card()
        main.config.ExploreScenic = _Card()
        main.config.ExplorePuzzle = _Card()

        from tasks.map.route.extra import scenic_targets
        rec = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        rec.done(select_targets(100000, categories=['astraxiom'])[0])
        rec.done(select_targets(200000, categories=['wumi'])[0])
        rec.done(scenic_targets(100000)[0])
        rec.done(select_targets(100000, categories=['kibo_puzzle'])[0])

        summary = main.update_explore_dashboard(rec)
        assert summary['astraxiom'] == (1, 105)
        assert summary['wumi'] == (1, 57)
        assert summary['scenic'] == (1, 18)
        assert summary['puzzle'] == (1, 174)
        assert (main.config.ExploreAstraxiom.value, main.config.ExploreAstraxiom.total) == (1, 105)
        assert (main.config.ExploreWumi.value, main.config.ExploreWumi.total) == (1, 57)
        assert (main.config.ExploreScenic.value, main.config.ExploreScenic.total) == (1, 18)
        assert (main.config.ExplorePuzzle.value, main.config.ExplorePuzzle.total) == (1, 174)

    def test_puzzle_grid_populated_slots_distinguishes_empty_from_filled(self):
        from tasks.explore.collectibles import PUZZLE_GRID_SLOTS, puzzle_grid_populated_slots
        # Dimmed empty 9-slot grid (matches live rgb_std ~8, val ~54) -> 0 populated
        empty = np.full((720, 1280, 3), 52, dtype=np.uint8)
        assert puzzle_grid_populated_slots(empty) == []
        # Populate slot #2 and slot #5 with vivid colored Kibo portraits, and slot #8 with a low-saturation
        # high-contrast white/pale-gold 光 Kibo portrait over bright sky washout
        filled = empty.copy()
        for idx in (1, 4):
            x1, y1, x2, y2 = PUZZLE_GRID_SLOTS[idx].area
            filled[y1:y2, x1:(x1 + x2) // 2] = (230, 160, 40)
            filled[y1:y2, (x1 + x2) // 2:x2] = (50, 210, 120)
        lx1, ly1, lx2, ly2 = PUZZLE_GRID_SLOTS[7].area
        filled[ly1:ly2, lx1:(lx1 + lx2) // 2] = (238, 236, 228)
        filled[ly1:ly2, (lx1 + lx2) // 2:lx2] = (145, 144, 140)
        got = puzzle_grid_populated_slots(filled)
        assert [b.name for b in got] == ['PUZZLE_GRID_SLOT_2', 'PUZZLE_GRID_SLOT_5', 'PUZZLE_GRID_SLOT_8']

    def test_collect_puzzle_swaps_teammate_when_hint_shows_without_initial_halo(self, monkeypatch):
        from tasks.explore import collectibles as col
        from tasks.map.route.planner import RouteStop
        from tasks.map.route.target import RouteTarget

        class _FakeDev:
            def __init__(self):
                self.image = np.zeros((720, 1280, 3), dtype=np.uint8)
                self.clicks = []
                self.swapped = False
                self.solved = False

            def screenshot(self):
                return self.image

            def click(self, btn):
                self.clicks.append(getattr(btn, 'name', str(btn)))
                if getattr(btn, 'name', '') == 'TEAM_SIDE_TOP':
                    self.swapped = True
                elif getattr(btn, 'name', '') == 'KIBO_PUZZLE_BUTTON':
                    self.solved = True

        dev = _FakeDev()
        wc = WorldCollectibles.__new__(WorldCollectibles)
        wc.device = dev
        wc.collected_counts = {'puzzle': 0}
        wc.is_in_main = lambda: True
        wc.interact_row = lambda *a, **kw: None
        wc.chest_open = lambda stop: 'done'
        wc._try_puzzle_grid_slots = lambda desc, element='': False
        wc._open_puzzle_reward_chest = lambda stop, desc: False
        wc.click_interval = lambda btn, interval=0: (dev.click(btn), True)[1]
        wc.loop = lambda timeout=20: iter(range(12))

        monkeypatch.setattr(col, 'is_puzzle_button_ready', lambda img: dev.swapped and not dev.solved)
        monkeypatch.setattr(col.OCR_PUZZLE_HINT, 'ocr_single_line', lambda img: '打开奇波轮盘使用更多奇波技能进行解谜')
        monkeypatch.setattr(col.Timer, 'reached', lambda self: True)

        target = RouteTarget(position=(10.0, 20.0), kind='kibo_puzzle', object_id=1, spawner=6021242, plane=100000)
        stop = RouteStop(kind='kibo_puzzle', position=(10.0, 20.0), target=target)
        assert wc.collect_puzzle(stop) == 'done'
        assert 'TEAM_SIDE_TOP' in dev.clicks
        assert 'KIBO_PUZZLE_BUTTON' in dev.clicks
        assert wc.collected_counts['puzzle'] == 1

    def test_puzzle_grid_element_mapping_and_direct_1tap_dispatch(self, monkeypatch):
        from types import SimpleNamespace
        from tasks.explore import collectibles as col
        from tasks.map.route.planner import RouteStop
        from tasks.map.route.target import RouteTarget

        # Default canonical 一键装配 order: 火,风,地,木,冰,水,雷,光,暗
        assert col.puzzle_grid_slot_for_element('火').name == 'PUZZLE_GRID_SLOT_1'
        assert col.puzzle_grid_slot_for_element('木').name == 'PUZZLE_GRID_SLOT_4'
        assert col.puzzle_grid_slot_for_element('冰').name == 'PUZZLE_GRID_SLOT_5'
        assert col.puzzle_grid_slot_for_element('光').name == 'PUZZLE_GRID_SLOT_8'
        assert col.puzzle_grid_slot_for_element('暗').name == 'PUZZLE_GRID_SLOT_9'

        # Custom user order works identically
        custom = col.parse_puzzle_grid_order('光，暗，木，火')
        assert col.puzzle_grid_slot_for_element('光', custom).name == 'PUZZLE_GRID_SLOT_1'
        assert col.puzzle_grid_slot_for_element('木', custom).name == 'PUZZLE_GRID_SLOT_3'

        # Direct 1-tap element dispatch via 9-slot grid solves a 木 puzzle without touching combat teammates
        clicks = []
        solved = [False]

        class _GridDev:
            image = np.zeros((720, 1280, 3), dtype=np.uint8)

            def screenshot(self):
                return self.image

            def click(self, btn):
                name = getattr(btn, 'name', str(btn))
                clicks.append(name)
                if name == 'PUZZLE_GRID_SLOT_4':
                    solved[0] = True

        wc = WorldCollectibles.__new__(WorldCollectibles)
        wc.device = _GridDev()
        wc.config = SimpleNamespace(
            WorldExplore=SimpleNamespace(PuzzleGrid='auto_setup', PuzzleGridOrder='火,风,地,木,冰,水,雷,光,暗')
        )
        wc._puzzle_grid_ready = True
        wc.collected_counts = {'puzzle': 0}
        wc.is_in_main = lambda: True
        wc.interact_row = lambda *a, **kw: None
        wc._open_puzzle_grid = lambda hold_s=1.3: True
        wc._close_puzzle_grid = lambda: True
        wc._open_puzzle_reward_chest = lambda stop, desc: False
        wc.loop = lambda timeout=20: iter(range(8))

        monkeypatch.setattr(col, 'puzzle_grid_populated_slots', lambda img: list(col.PUZZLE_GRID_SLOTS))
        monkeypatch.setattr(col, 'is_puzzle_button_ready', lambda img: False)
        monkeypatch.setattr(col, 'puzzle_spawner_meta', lambda sp: {'name': '石壶嫩苗', 'element': '木'})
        monkeypatch.setattr(
            col.OCR_PUZZLE_HINT,
            'ocr_single_line',
            lambda img: '' if solved[0] else '打开奇波轮盘使用更多奇波技能进行解谜',
        )
        monkeypatch.setattr(col.Timer, 'reached', lambda self: True)

        target = RouteTarget(position=(10.0, 20.0), kind='kibo_puzzle', object_id=1, spawner=6021242, plane=100000)
        stop = RouteStop(kind='kibo_puzzle', position=(10.0, 20.0), target=target)
        assert wc.collect_puzzle(stop) == 'done'
        assert clicks == ['PUZZLE_GRID_SLOT_4']
        assert wc.collected_counts['puzzle'] == 1

    def test_collect_puzzle_prefers_grid_before_tapping_wrong_halo_and_retries_busy_toast(self, monkeypatch):
        from types import SimpleNamespace
        from tasks.explore import collectibles as col
        from tasks.map.route.planner import RouteStop
        from tasks.map.route.target import RouteTarget

        # 1) Halo is lit on a 光 puzzle -> dispatches PUZZLE_GRID_SLOT_8 directly without tapping KIBO_PUZZLE_BUTTON
        clicks = []
        solved = [False]

        class _HaloDev:
            image = np.zeros((720, 1280, 3), dtype=np.uint8)

            def screenshot(self):
                return self.image

            def click(self, btn):
                name = getattr(btn, 'name', str(btn))
                clicks.append(name)
                if name == 'PUZZLE_GRID_SLOT_8':
                    solved[0] = True

        wc = WorldCollectibles.__new__(WorldCollectibles)
        wc.device = _HaloDev()
        wc.config = SimpleNamespace(
            WorldExplore=SimpleNamespace(PuzzleGrid='auto_setup', PuzzleGridOrder='火,风,地,木,冰,水,雷,光,暗')
        )
        wc._puzzle_grid_ready = True
        wc.collected_counts = {'puzzle': 0}
        wc.is_in_main = lambda: True
        wc.interact_row = lambda *a, **kw: None
        wc._open_puzzle_grid = lambda hold_s=1.3: True
        wc._close_puzzle_grid = lambda: True
        wc._open_puzzle_reward_chest = lambda stop, desc: False
        wc.click_interval = lambda btn, interval=0: (clicks.append(getattr(btn, 'name', str(btn))), True)[1]
        wc.loop = lambda timeout=20: iter(range(8))

        monkeypatch.setattr(col, 'puzzle_grid_populated_slots', lambda img: list(col.PUZZLE_GRID_SLOTS))
        monkeypatch.setattr(col, 'is_puzzle_button_ready', lambda img: not solved[0])
        monkeypatch.setattr(col, 'puzzle_spawner_meta', lambda sp: {'name': '烛台景观', 'element': '光'})
        monkeypatch.setattr(col.OCR_PUZZLE_HINT, 'ocr_single_line', lambda img: '')
        monkeypatch.setattr(col.Timer, 'reached', lambda self: True)

        target = RouteTarget(position=(10.0, 20.0), kind='kibo_puzzle', object_id=1, spawner=6021242, plane=101000)
        stop = RouteStop(kind='kibo_puzzle', position=(10.0, 20.0), target=target)
        assert wc.collect_puzzle(stop) == 'done'
        assert clicks == ['PUZZLE_GRID_SLOT_8']

        # 2) _open_puzzle_grid retries cleanly after '已经唤出奇波啦,请稍等一会' toast
        monkeypatch.undo()
        long_clicks = []
        ocr_seq = iter(['', '已经唤出奇波啦,请稍等一会', '', '点击直接释放奇波解谜技能'])

        class _RetryDev:
            image = np.zeros((720, 1280, 3), dtype=np.uint8)

            def screenshot(self):
                return self.image

            def long_click(self, btn, duration=(1.3, 1.4)):
                long_clicks.append(getattr(btn, 'name', str(btn)))

        wc2 = WorldCollectibles.__new__(WorldCollectibles)
        wc2.device = _RetryDev()
        wc2.loop = lambda timeout=10: iter(range(4))
        monkeypatch.setattr(col.OCR_PUZZLE_GRID_TITLE, 'ocr_single_line', lambda img: next(ocr_seq, ''))
        assert wc2._open_puzzle_grid(hold_s=1.3, retries=2) is True
        assert len(long_clicks) == 2

    def test_hybrid_covered_target_routing_and_true_flyer_range(self, monkeypatch):
        from tasks.explore import collectibles as col
        from tasks.map.control.control import MapControl
        from tasks.map.route.planner import RoutePlan
        from tasks.map.route.target import RouteTarget

        mc = MapControl.__new__(MapControl)
        mc.nav_fly_has_stamina = None
        assert mc._fly_max_dist() == mc.FLY_MAX_DIST
        mc.nav_fly_has_stamina = False
        assert mc._fly_max_dist() == mc.FLY_MAX_DIST_TRUE == 1000.0

        # collect_plane splits open-air vs roof=True targets into flight vs NavMesh planning
        calls = []

        def fake_plan_route(targets, teleports, plane=None, walk=None, roads=True):
            calls.append((len(targets), walk))
            return RoutePlan(plane=plane or 100000, legs=[], unreachable=[])

        t_open = RouteTarget((10.0, 20.0), 'astraxiom', 1, 8001700, 100000, height=200.0)
        t_cave = RouteTarget((30.0, 40.0), 'astraxiom', 2, 8001700, 100000, height=110.0)

        wc = WorldCollectibles.__new__(WorldCollectibles)
        wc.world_teleports = lambda pid: ['tp']
        wc.collectible_targets = lambda pid, rec, categories=None, allow_flight=True: [t_open, t_cave]
        wc.nav_has_roof_above = lambda pid, pos, h: h == 110.0
        wc.nav_walk = lambda pid: 'NAVMESH_WALK'
        wc.route_run = lambda plan, cb, **kw: None
        wc.update_explore_dashboard = lambda rec: None
        wc._collect_aerial_pass = False

        monkeypatch.setattr(col, 'plan_route', fake_plan_route)
        wc.collect_plane(100000, record=object(), categories=('astraxiom',), allow_flight=True)
        assert calls == [(1, False), (1, 'NAVMESH_WALK')]

    def test_floating_astraxiom_vertical_sweep_and_blind_grid_puzzle_cast(self, monkeypatch):
        from types import SimpleNamespace
        from tasks.explore import collectibles as col
        from tasks.map.route.planner import RouteStop
        from tasks.map.route.target import RouteTarget

        # 1) Floating astraxiom (+10.1 m above ground) executes vertical fly_takeoff + fly_land sweep
        actions = []

        class _Dev:
            image = np.zeros((720, 1280, 3), dtype=np.uint8)

            def screenshot(self):
                return self.image

            def click(self, btn):
                actions.append(('click', getattr(btn, 'name', str(btn))))

        wc = WorldCollectibles.__new__(WorldCollectibles)
        wc.device = _Dev()
        wc.collected_counts = {'astraxiom': 0, 'puzzle': 0}
        wc.is_in_main = lambda: True
        wc.interact_row = lambda *a, **kw: None
        wc.nav_fly_allowed = lambda *a, **kw: True
        wc._target_above_ground = lambda stop: 10.1
        wc.fly_takeoff = lambda climb_s=1.0: actions.append(('takeoff', round(climb_s, 1))) or True
        wc.fly_land = lambda **kw: actions.append(('land', round(kw.get('drop_height', 0.0), 1))) or True
        wc.loop = lambda timeout=10: iter(range(2))
        monkeypatch.setattr(col.Timer, 'reached', lambda self: True)

        t_orb = RouteTarget((10.0, 20.0), 'astraxiom', 400271, 8001700, 100000, height=114.9)
        assert wc.collect_astraxiom(RouteStop((10.0, 20.0), 'astraxiom', target=t_orb)) == 'done'
        assert ('takeoff', 3.4) in actions and ('land', 11.6) in actions

        # 2) Puzzle with halo OFF & missed bright-grass OCR still blind-casts mapped 冰 slot (SLOT_5)
        actions.clear()
        wc.config = SimpleNamespace(
            WorldExplore=SimpleNamespace(PuzzleGrid='auto_setup', PuzzleGridOrder='火,风,地,木,冰,水,雷,光,暗')
        )
        wc._puzzle_grid_ready = True
        wc._open_puzzle_grid = lambda hold_s=1.3: True
        wc._close_puzzle_grid = lambda: True
        wc._open_puzzle_reward_chest = lambda stop, desc: False
        monkeypatch.setattr(col, 'puzzle_grid_populated_slots', lambda img: list(col.PUZZLE_GRID_SLOTS))
        monkeypatch.setattr(col, 'is_puzzle_button_ready', lambda img: False)
        monkeypatch.setattr(col.OCR_PUZZLE_HINT, 'ocr_single_line', lambda img: '')
        monkeypatch.setattr(col, 'puzzle_spawner_meta', lambda sp: {'name': '菜鸡喷泉', 'element': '冰'})

        t_puz = RouteTarget((421.5, 702.5), 'kibo_puzzle', 2500158, 6021110, 101000, height=234.5)
        assert wc.collect_puzzle(RouteStop((421.5, 702.5), 'kibo_puzzle', target=t_puz)) == 'done'
        assert actions == [('click', 'PUZZLE_GRID_SLOT_5')]

    def test_collect_scenic_presses_camera_shutter_before_exiting(self, monkeypatch):
        from tasks.explore import collectibles as col
        from tasks.map.route.planner import RouteStop
        from tasks.map.route.target import RouteTarget

        # Synthetic 1280x720 camera viewfinder with glowing cream-yellow shutter disc at (1150..1190, 340..380)
        cam_img = np.zeros((720, 1280, 3), dtype=np.uint8)
        cam_img[340:380, 1150:1190] = (248, 232, 172)
        assert col.is_scenic_camera_shutter(cam_img) is True
        assert col.is_scenic_camera_shutter(np.zeros((720, 1280, 3), dtype=np.uint8)) is False

        clicks = []
        state = {'in_main': True, 'shutter_pressed': False}

        class _CamDev:
            @property
            def image(self):
                return np.zeros((720, 1280, 3), dtype=np.uint8) if state['in_main'] else (
                    np.zeros((720, 1280, 3), dtype=np.uint8) if state['shutter_pressed'] else cam_img
                )

            def screenshot(self):
                return self.image

            def click(self, btn):
                name = getattr(btn, 'name', str(btn))
                clicks.append(name)
                if name == 'ROW_SCENIC':
                    state['in_main'] = False
                elif name == 'SCENIC_SHUTTER':
                    state['shutter_pressed'] = True

        wc = WorldCollectibles.__new__(WorldCollectibles)
        wc.device = _CamDev()
        wc.collected_counts = {'scenic': 0}
        wc.is_in_main = lambda: state['in_main']
        wc.interact_row = lambda *a, **kw: type('Row', (), {'name': 'ROW_SCENIC'})() if state['in_main'] else None
        wc.close_overlay_to_main = lambda **kw: (state.__setitem__('in_main', True), True)[1]
        wc.loop = lambda timeout=15: iter(range(4))
        monkeypatch.setattr(col.OCR_SCENIC_VIEW, 'ocr_single_line', lambda img: '')

        t_sc = RouteTarget((640.2, 555.5), 'scenic', 400294, 6040000, 101000, height=210.1)
        assert wc.collect_scenic(RouteStop((640.2, 555.5), 'scenic', target=t_sc)) == 'done'
        assert clicks == ['ROW_SCENIC', 'SCENIC_SHUTTER']
        assert wc.collected_counts['scenic'] == 1

    def test_inland_upper_pad_walk_plan_and_upper_plateau_guard(self):
        from types import SimpleNamespace
        from tasks.map.route.walk import load_walk

        wc = WorldCollectibles.__new__(WorldCollectibles)
        wc.config = object()
        wc.minimap = SimpleNamespace(plane=100000, position=(-250.59, 301.37))
        walk = load_walk(100000)
        wc.nav_walk = lambda plane=100000: walk

        # 迹影崖谷 400339 sits at (-258.397, 309.199, y=196.919) above a 143.8m canyon lip with a c7 rock nearby
        t_400339 = RouteTarget((-258.397, 309.199), 'scenic', 400339, 6040000, 100000, height=196.919)
        stop = RouteStop((-258.397, 309.199), 'scenic', target=t_400339)

        pad = wc._find_inland_upper_pad(stop)
        assert pad is not None
        pad_xy, pad_y = pad
        ci, cj = walk.cell_of(*pad_xy)
        assert int(walk.classes[cj, ci]) not in (0, 2, 7)
        assert walk.plan(pad_xy, stop.position, radius=0.72, heights=(pad_y, 196.919)).ok

        # (-250.59, 301.37) is pure upper plateau (y=196.2m) and must NOT be misclassified as lower canyon floor
        assert wc._is_already_on_upper_plateau(stop, here=(-250.59, 301.37)) is True
        assert wc._is_already_on_upper_plateau(stop, here=(-258.397, 309.199)) is False

        # Overhanging 3D cliff shelves (3600012, 3600776) & +168m sky island (3600759) find true upper pads,
        # while un-meshed boulders (wumi 300062) return None so _climb_to_upper_platform drops directly on target.
        for oid, pos, h in (
            (3600012, (154.28, 562.04), 120.94),
            (3600776, (-503.26, 464.79), 157.48),
            (3600759, (88.84, 464.33), 269.10),
        ):
            s = RouteStop(pos, 'chest', target=RouteTarget(pos, 'chest', oid, 50000, 100000, height=h))
            res = wc._find_inland_upper_pad(s)
            assert res is not None and abs(res[1] - h) <= 2.5

        boulder_wumi = RouteStop(
            (-265.06, -160.55),
            'wumi',
            target=RouteTarget((-265.06, -160.55), 'wumi', 300062, 6021230, 100000, height=110.43),
        )
        assert wc._find_inland_upper_pad(boulder_wumi) is None

    def test_collect_puzzle_checks_monument_distance_and_blind_casts_before_reward_chest_walk(self, monkeypatch):
        import math
        from types import SimpleNamespace
        from tasks.explore import collectibles as col
        from tasks.map.route.planner import RouteStop
        from tasks.map.route.target import RouteTarget

        class _FakeDev:
            image = np.zeros((720, 1280, 3), dtype=np.uint8)

            def screenshot(self):
                return self.image

        wc = WorldCollectibles.__new__(WorldCollectibles)
        wc.device = _FakeDev()
        wc.config = SimpleNamespace(WorldExplore_PuzzleGrid='use_existing', WorldExplore_PuzzleGridOrder='')
        wc.collected_counts = {'puzzle': 0}
        wc.minimap = SimpleNamespace(plane=100000, position=(173.7, 605.8))
        wc.is_in_main = lambda: True
        wc.interact_row = lambda *a, **kw: None
        wc.loop = lambda timeout=20: iter(range(3))
        wc._should_blind_cast_puzzle = lambda stop: True

        events = []

        def _fake_cast(desc, element='', single_shot=False):
            # Must still be standing at the monument (0.6m away), NOT 14.7m away at an unrelated chest!
            assert math.dist(wc.minimap.position, (173.7, 606.4)) <= 1.0
            events.append(('blind_cast', element, single_shot))
            return True

        def _fake_reward_chest(stop, desc):
            # Simulate harvest_nearby_chests walking 14.7m away to a nearby chest indicator at (187.6, 601.5)
            wc.minimap.position = (187.6, 601.5)
            events.append(('reward_chest', wc.minimap.position))
            return False

        wc._try_puzzle_grid_slots = _fake_cast
        wc._open_puzzle_reward_chest = _fake_reward_chest

        monkeypatch.setattr(col, 'is_puzzle_button_ready', lambda img: False)
        monkeypatch.setattr(col.OCR_PUZZLE_HINT, 'ocr_single_line', lambda img: '')
        monkeypatch.setattr(col.Timer, 'reached', lambda self: True)

        target = RouteTarget(
            position=(173.7, 606.4), kind='creature_puzzle', object_id=3600774, spawner=999008, plane=100000
        )
        stop = RouteStop(kind='creature_puzzle', position=(173.7, 606.4), target=target)
        assert wc.collect_puzzle(stop) == 'done'
        assert events[0] == ('blind_cast', '地', True)
        assert events[1][0] == 'reward_chest'
        assert wc.collected_counts['puzzle'] == 1

    def test_wumi_post_tap_settle_and_balcony_cave_parapet_geometry(self, monkeypatch):
        from types import SimpleNamespace
        import numpy as np
        from tasks.explore import collectibles as col
        from tasks.map.route.planner import RouteStop
        from tasks.map.route.target import RouteTarget
        from tasks.map.route.walk import load_walk
        from tasks.map.world.world import World

        # 1. Live `collect_wumi` waits out `WUMI_POST_TAP_SETTLE` (5.2s >= 4.5s `ast_level_puzzle_umi` upload delay)
        wc = col.WorldCollectibles.__new__(col.WorldCollectibles)
        wc.config = SimpleNamespace(config_name='apc')
        wc.device = SimpleNamespace(
            image=np.zeros((720, 1280, 3), dtype=np.uint8),
            screenshot=lambda: np.zeros((720, 1280, 3), dtype=np.uint8),
            stuck_record_add=lambda *a, **kw: None,
        )
        wc.minimap = SimpleNamespace(plane=100000, position=(275.4, -317.8))
        wc.ensure_on_foot = lambda: None
        wc.is_in_main = lambda: True
        wc.interact_until_gone = lambda *a, **kw: True
        wc.ui_additional = lambda: False
        wc.handle_popup_cancel = lambda: False
        loop_frames = []

        def _fake_loop():
            for idx in range(4):
                loop_frames.append(idx)
                yield idx

        wc.loop = _fake_loop
        timers_started = []
        orig_init = col.Timer.__init__

        def _spy_timer_init(self, limit, count=0):
            timers_started.append(float(limit))
            orig_init(self, limit, count=count)

        monkeypatch.setattr(col.Timer, '__init__', _spy_timer_init)
        monkeypatch.setattr(col.Timer, 'reached', lambda self: len(loop_frames) >= 2 or self.limit < 1.0)
        stop_300078 = RouteStop(
            (275.4, -317.8), 'wumi', target=RouteTarget((275.4, -317.8), 'wumi', 300078, 6021230, 100000, height=144.2)
        )
        assert wc.collect_wumi(stop_300078) == 'done'
        assert wc.WUMI_POST_TAP_SETTLE >= 5.0
        assert any(lim >= 4.5 for lim in timers_started)

        # 2. `迹影崖谷` wumi 300104 (194.15, 595.16, y=116.46) rejects BOTH disconnected South wall (`z < 593.5`)
        #    AND roof-pillar hole `(198.9, 599.9)` (`z > 597.5` under y=127m roof), selecting true open-sky ledge
        walk100 = load_walk(100000)
        wc.nav_walk = lambda plane=100000: walk100
        stop_300104 = RouteStop(
            (194.15, 595.16),
            'wumi',
            target=RouteTarget((194.15, 595.16), 'wumi', 300104, 6021230, 100000, height=116.46),
        )
        assert wc._find_inland_upper_pad(stop_300104) is None
        terrace = wc._find_unroofed_terrace_pad(stop_300104)
        assert terrace is not None
        t_xy, t_y = terrace
        assert abs(t_y - 116.46) <= 1.0
        assert 595.4 <= t_xy[1] <= 596.6
        mr_300104 = walk100.mesh_route(t_xy, stop_300104.position, radius=1.35, heights=(t_y, 116.46))
        assert mr_300104.status == 'mesh' and len(mr_300104.points) >= 1

        # 3. `迹影崖谷` astraxiom 3600772 (-54.0, 336.0, y=177.3) under a y=198.6m cavern roof preserves +11.9m float
        #    AND snaps ground walk target height to the y=165.4m cavern floor so 3D `mesh.route` enters the cavern!
        stop_3600772 = RouteStop(
            (-54.0, 336.0),
            'astraxiom',
            target=RouteTarget((-54.0, 336.0), 'astraxiom', 3600772, 8001700, 100000, height=177.3),
        )
        above_3600772 = wc._target_above_ground(stop_3600772)
        assert 10.5 <= above_3600772 <= 13.5

        # 4. `nav_flight_profile` clears the 175.0m tower parapet around `狼嚎平原` astraxiom (-277.0, -597.2, y=169.4)
        w = World.__new__(World)
        w.nav_walk = lambda plane=100000: load_walk(plane)
        w.nav_height_here = lambda pt: 136.0
        w.nav_gate_at = lambda plane, pt: None
        _, end_y, peak_y = w.nav_flight_profile(100000, (-220.0, -611.9), (-277.0, -597.2), target_y=169.4)
        assert end_y == 169.4
        assert peak_y >= 176.5
        floor_3600772 = w.world_walk_floor_height(100000, (-54.0, 336.0), 177.3)
        assert 164.5 <= floor_3600772 <= 166.5
        cavern_plan = walk100.plan((-77.51, 448.35), (-54.0, 336.0), radius=2.0, heights=(None, floor_3600772))
        assert cavern_plan.status == 'mesh'

        # 5. `world_open_air_lip` resolves the SE cave mouth for un-meshed cave `圣树晶途` wumi 2500154 (-60.8, 947.6)
        lip = w.world_open_air_lip(101000, (-60.8, 947.6), 259.6, radius=3.0)
        assert lip is not None
        lip_xy, lip_y, lip_pts = lip
        assert abs(lip_y - 259.6) <= 3.5
        assert lip_pts == [(-60.8, 947.6)]

    def test_creature_puzzle_double_chest_open_and_mount_anti_orbit(self, monkeypatch):
        from types import SimpleNamespace
        import numpy as np
        from tasks.explore import collectibles as col
        from tasks.map.control.waypoint import GotoController, MotionModel, Waypoint
        from tasks.map.keywords import WorldInteraction_123
        from tasks.map.route.planner import RouteStop
        from tasks.map.route.target import RouteTarget

        # 1. Already-unsealed `creature_puzzle` (`CurrentStep == 1`, showing `'开启'` `WorldInteraction_123`)
        #    taps `PUZZLE_REWARD_CHEST_INTERACTIONS` directly for `Node 122 ResultRewardUpload`.
        assert WorldInteraction_123 in col.PUZZLE_REWARD_CHEST_INTERACTIONS
        wc = col.WorldCollectibles.__new__(col.WorldCollectibles)
        wc.device = SimpleNamespace(
            image=np.zeros((720, 1280, 3), dtype=np.uint8),
            screenshot=lambda: np.zeros((720, 1280, 3), dtype=np.uint8),
        )
        wc.config = SimpleNamespace(WorldExplore_PuzzleGrid='use_existing', WorldExplore_PuzzleGridOrder='')
        wc.collected_counts = {'puzzle': 0}
        wc.minimap = SimpleNamespace(plane=100000, position=(173.7, 606.2))
        wc.is_in_main = lambda: True
        wc.ensure_on_foot = lambda: None
        wc.loop = lambda timeout=20: iter(range(3))
        tapped_keywords = []

        def _fake_row(kws):
            if WorldInteraction_123 in (kws if isinstance(kws, (list, tuple)) else [kws]):
                return SimpleNamespace(name='OPEN_123')
            return None

        def _fake_until_gone(kws, **kw):
            tapped_keywords.append(list(kws))
            return True

        wc.interact_row = _fake_row
        wc.interact_until_gone = _fake_until_gone
        monkeypatch.setattr(col, 'is_puzzle_button_ready', lambda img: False)
        monkeypatch.setattr(col.OCR_PUZZLE_HINT, 'ocr_single_line', lambda img: '')

        stop_3600774 = RouteStop(
            (173.7, 606.4),
            'creature_puzzle',
            target=RouteTarget((173.7, 606.4), 'creature_puzzle', 3600774, 999008, 100000),
        )
        assert wc.collect_puzzle(stop_3600774) == 'done'
        assert len(tapped_keywords) == 1
        assert WorldInteraction_123 in tapped_keywords[0]
        assert wc.collected_counts['puzzle'] == 1

        # 2. Mounted `GotoController` throttles `run=False` during tangential circular orbit around an intermediate via
        class _MountMotion(MotionModel):
            RUN_SPEED = 8.2
            WALK_SPEED = 2.0
            SPEED_MAX = 14.0
            TRAVEL_SPEED_MAX = 12.0
            INPUT_LAG = 0.12
            COAST_RUN = 1.6
            COAST_WALK = 0.3
            JUMP = True

        ctrl = GotoController(Waypoint((-482.4, -151.9), threshold=3.5, speed='run'), end=False, motion=_MountMotion)
        ctrl.camera = 188.0
        # Frame 1 at (-484.0, -147.1), Frame 2 tangential Eastward at (-481.8, -146.5) (~5.4m from via)
        c1 = ctrl.step((-484.0, -147.1), now=1.0, age=0.1)
        assert c1.action == 'steer'
        c2 = ctrl.step((-481.8, -146.5), now=1.3, age=0.1)
        assert c2.action == 'steer' and c2.run is False

        # 3. `spawner=999006` (`creature_puzzle` 风): tapping `'调查'` (`WorldInteraction_2`) casts `风` via 9-slot grid
        #    even without a golden halo and then taps the spawned `'开启'` chest!
        from tasks.map.keywords import WorldInteraction_2

        stage = {'step': 'investigate', 'casts': []}
        wc2 = col.WorldCollectibles.__new__(col.WorldCollectibles)
        wc2.device = SimpleNamespace(
            image=np.zeros((720, 1280, 3), dtype=np.uint8),
            screenshot=lambda: np.zeros((720, 1280, 3), dtype=np.uint8),
        )
        wc2.config = SimpleNamespace(WorldExplore_PuzzleGrid='use_existing', WorldExplore_PuzzleGridOrder='')
        wc2.collected_counts = {'puzzle': 0}
        wc2.minimap = SimpleNamespace(plane=100000, position=(398.4, -358.9))
        wc2.is_in_main = lambda: True
        wc2.ensure_on_foot = lambda: None
        wc2.loop = lambda timeout=20: iter(range(4))

        def _click_int(btn, interval=2.0):
            stage['step'] = 'revealed'
            return True

        def _row_999006(kws):
            kw_list = kws if isinstance(kws, (list, tuple)) else [kws]
            if stage['step'] == 'investigate' and WorldInteraction_2 in kw_list:
                return SimpleNamespace(name='INVESTIGATE_2')
            if stage['step'] == 'unsealed' and WorldInteraction_123 in kw_list:
                return SimpleNamespace(name='OPEN_123')
            return None

        def _cast_999006(desc, element='', single_shot=False):
            stage['casts'].append((element, single_shot))
            stage['step'] = 'unsealed'
            return True

        wc2.click_interval = _click_int
        wc2.interact_row = _row_999006
        wc2._try_puzzle_grid_slots = _cast_999006
        wc2.interact_until_gone = lambda kws, **kw: stage['step'] == 'unsealed'
        monkeypatch.setattr(col.Timer, 'reached', lambda self: True)

        stop_999006 = RouteStop(
            (398.6, -358.9),
            'creature_puzzle',
            target=RouteTarget((398.6, -358.9), 'creature_puzzle', 1300845, 999006, 100000),
        )
        assert wc2.collect_puzzle(stop_999006) == 'done'
        assert stage['casts'] == [('风', True)]
        assert wc2.collected_counts['puzzle'] == 1

    def test_low_ceiling_pocket_terrace_wide_sky_and_creature_nudge(self):
        from types import SimpleNamespace
        from tasks.explore.collectibles import WorldCollectibles
        from tasks.map.control.control import MapControl
        from tasks.map.control.waypoint import Waypoint
        from tasks.map.route.planner import RouteStop
        from tasks.map.route.target import RouteTarget
        from tasks.map.route.walk import load_walk

        walk100 = load_walk(100000)

        # 1. `_find_unroofed_terrace_pad` selects wide open-sky terrace pad (>= 2.8m clear of y=126m roof)
        wc = WorldCollectibles.__new__(WorldCollectibles)
        wc.config = SimpleNamespace(config_name='apc')
        wc.minimap = SimpleNamespace(plane=100000, position=(194.7, 595.3))
        wc.nav_walk = lambda plane=100000: walk100
        stop_300104 = RouteStop(
            (194.15, 595.16),
            'wumi',
            target=RouteTarget((194.15, 595.16), 'wumi', 300104, 6021230, 100000, height=116.46),
        )
        pad = wc._find_unroofed_terrace_pad(stop_300104)
        assert pad is not None
        pad_xy, pad_y = pad
        assert abs(pad_y - 116.46) <= 2.5
        for tr in walk100.mesh.candidates(pad_xy, radius=1.3):
            hy = float(walk100.mesh.height(tr, pad_xy))
            vy = walk100.mesh.vertex_y[walk100.mesh.triangles[tr]]
            hy = min(max(hy, float(vy.min())), float(vy.max()))
            assert hy <= pad_y + 3.5

        # 2. `_climb_to_upper_platform_inner` walks out the doorway via 3D `mesh_route` instead of blind wall-hold
        walked_takeoff = []
        wc.ensure_on_foot = lambda: None
        wc.nav_height = 109.2
        wc.nav_height_at = (194.7, 595.3)

        def _fake_goto(wp, end=True):
            walked_takeoff.append(wp.position)
            wc.minimap.position = wp.position
            return ['arrive']

        def _fake_goto_fly(wp, end=True):
            wc.minimap.position = stop_300104.position
            return ['arrive']

        wc._goto = _fake_goto
        wc._goto_fly = _fake_goto_fly
        assert wc._climb_to_upper_platform(stop_300104, threshold=0.95) is True
        assert len(walked_takeoff) >= 1

        # 3. `_is_low_ceiling_pocket` distinguishes +5.3m under-bridge hollow from +33m mountain cavern
        mc = MapControl.__new__(MapControl)
        mc.minimap = SimpleNamespace(plane=100000, position=(-700.0, -37.0))
        mc.nav_walk = lambda plane=100000: walk100
        assert mc._is_low_ceiling_pocket(Waypoint((-697.1, -34.9), height=126.2)) is True
        assert mc._is_low_ceiling_pocket(Waypoint((-54.0, 336.0), height=165.4)) is False

        # 4. `nav_height_here` refreshes unambiguous single-layer ground height within NAV_HEIGHT_NEAR after a drop
        mc.nav_height = 156.0
        mc.nav_height_at = (-83.99, 406.5)
        h_chest = mc.nav_height_here((-83.99, 400.83))
        assert h_chest is not None and 137.0 <= h_chest <= 142.0

        # 5. Wall-mounted murals (`缺损壁画` 400298 / 400253) stay on floor instead of flying onto +13..+31m roof,
        #    while true upper-cliff puzzles (`1300842`, `400288`) keep `_has_upper_platform_surface == True`.
        from tasks.map.route.target import select_targets

        puzzles100 = {t.object_id: t for t in select_targets(100000, categories=('kibo_puzzle',))}
        for mural_id in (400298, 400253):
            m_t = puzzles100[mural_id]
            m_stop = RouteStop(position=m_t.position, kind='kibo_puzzle', target=m_t)
            assert wc._has_upper_platform_surface(m_stop) is False
        for cliff_id in (1300842, 400288):
            c_t = puzzles100[cliff_id]
            c_stop = RouteStop(position=c_t.position, kind='kibo_puzzle', target=c_t)
            assert wc._has_upper_platform_surface(c_stop) is True

        # 6. Narrow diagonal cliff/trunk (`倚风林地` wumi 5400010 at y=194.3m over y=174m) picks a close `<= 2.2m`
        #    upper pad (`threshold=0.75`) instead of stepping `5.5m` down the narrow `(196.05, -659.06)` lip.
        import math
        wumis100 = {t.object_id: t for t in select_targets(100000, categories=('wumi',))}
        w_5400010 = wumis100[5400010]
        pad_5400010 = wc._find_inland_upper_pad(RouteStop(position=w_5400010.position, kind='wumi', target=w_5400010))
        assert pad_5400010 is not None
        p_xy, p_y = pad_5400010
        assert abs(p_y - 194.3) <= 2.5
        assert math.dist(p_xy, w_5400010.position) <= 2.2

        # 7. Sealed `探索挑战` pedestal chests (`(423.3, 20.0)` / `(-11.4, -611.3)`) are skipped by `world_chest_seen`.
        assert wc._is_sealed_challenge_chest_spot((423.3, 20.0)) is True
        assert wc._is_sealed_challenge_chest_spot((-11.4, -611.3)) is True
        chests100 = select_targets(100000, categories=('chest',))
        assert wc._is_sealed_challenge_chest_spot(chests100[0].position) is False

        # 8. Narrow 2m pergola plank (`弗利斯城` wumi 400254 at `(336.1, 802.4, y=265.8)`) picks a close `<= 2.2m`
        #    pad on the center plank instead of stepping `5.5m` out near skylight holes.
        walk101 = load_walk(101000)
        wc.minimap.plane = 101000
        wc.nav_walk = lambda plane=101000: walk101
        wumis101 = {t.object_id: t for t in select_targets(101000, categories=('wumi',))}
        w_400254 = wumis101[400254]
        pad_400254 = wc._find_inland_upper_pad(RouteStop(position=w_400254.position, kind='wumi', target=w_400254))
        assert pad_400254 is not None
        assert math.dist(pad_400254[0], w_400254.position) <= 2.2

        # 9. Belltower spire astraxiom (`丰饶谷地` 2500054 at y=354.5m, +1.6m above y=352.9m spire over y=239m street)
        #    has `_has_upper_platform_surface == True` so `collect_astraxiom` climbs onto the spire before sweeping.
        astras101 = {t.object_id: t for t in select_targets(101000, categories=('astraxiom',))}
        a_2500054 = astras101[2500054]
        s_2500054 = RouteStop(position=a_2500054.position, kind='astraxiom', target=a_2500054)
        assert wc._has_upper_platform_surface(s_2500054) is True
        wc.nav_height = 239.0
        wc.nav_height_at = a_2500054.position
        assert wc._is_already_on_upper_plateau(s_2500054) is False

        # 10. `collect_boss` marks FAILED (never false DONE) when post-combat revive leaves player >25m from arena
        #     with 0 chests opened.
        from tasks.explore.collectibles import FAILED
        from tasks.map.route.extra import boss_targets
        boss_t = boss_targets(101000)[0]
        boss_stop = RouteStop(position=boss_t.position, kind=boss_t.kind, target=boss_t)
        wc_boss = WorldCollectibles.__new__(WorldCollectibles)
        wc_boss.config = SimpleNamespace(
            WorldExplore_CatchWorldBoss=False,
            WorldExplore_WorldBossReserve=5,
        )
        wc_boss.device = SimpleNamespace(image=None)
        wc_boss.minimap = SimpleNamespace(
            plane=101000,
            position=(boss_t.position[0] + 60.0, boss_t.position[1]),
        )
        wc_boss._active_route_record = None
        wc_boss._kibo_box_full = True
        wc_boss.field_special_kibo = lambda: None
        wc_boss.ensure_on_foot = lambda: None
        wc_boss.is_in_main = lambda: False
        wc_boss.loop = lambda **_kw: ()
        wc_boss.field_fight = lambda **_kw: 'win'
        wc_boss.harvest_nearby_chests = lambda **_kw: 0
        assert wc_boss.collect_boss(boss_stop) == FAILED

        # 11. `_climb_to_upper_platform` on `迹影崖谷` wumi 300104 (`(194.15, 595.16, y=116.46m)`):
        #     when `_goto_fly` onto the 2nd-floor terrace pad `(194.4, 596.0, y=116.4m)` drop-lands onto the
        #     adjacent `y=125.1m` 3rd-floor roof at `(195.38, 600.08)` (`['stuck']`), steps south off the roof eave
        #     onto the `116.4m` terrace and walks onto `300104`.
        w_300104 = wumis100[300104]
        s_300104 = RouteStop(position=w_300104.position, kind='wumi', target=w_300104)
        wc_terrace = WorldCollectibles.__new__(WorldCollectibles)
        wc_terrace.config = 'apc'
        wc_terrace.device = SimpleNamespace(screenshot=lambda: None)
        wc_terrace.joystick = type('J', (), {
            '__enter__': lambda self: self,
            '__exit__': lambda self, *_a: False,
            'hold': lambda self, *_a, **_kw: None,
        })()
        wc_terrace.minimap = SimpleNamespace(
            plane=100000,
            position=(194.7, 595.3),
            update=lambda *_a, **_kw: None,
            result=SimpleNamespace(camera=0.0),
        )
        wc_terrace._has_nav_context = lambda: True
        wc_terrace.nav_walk = lambda plane=100000: walk100
        wc_terrace.nav_height = 109.2
        wc_terrace.nav_height_at = (194.7, 595.3)
        wc_terrace.ensure_on_foot = lambda: None
        walk_targets = []

        def _roof_land_fly(wp, end=True):
            wc_terrace.minimap.position = (195.38, 600.08)
            wc_terrace.nav_height = 125.1
            wc_terrace.nav_height_at = (195.38, 600.08)
            return ['stuck']

        def _terrace_goto(wp, end=True):
            walk_targets.append(wp.position)
            wc_terrace.minimap.position = tuple(wp.position)
            return ['arrive']

        wc_terrace._goto_fly = _roof_land_fly
        wc_terrace._goto = _terrace_goto
        assert wc_terrace._climb_to_upper_platform(s_300104, threshold=0.85) is True
        assert len(walk_targets) >= 2
        assert math.dist(wc_terrace.minimap.position, w_300104.position) <= 0.1
        assert abs(wc_terrace.nav_height - 116.4) <= 1.0

        # 12. Overhung wall mural `2610099` (`(103.8, 285.1, y=198.5)` under `y=228.6m` overhang) snaps walk floor
        #     to `~187.9m`, hollow tree `2610144` (`(-697.1, -34.9, y=126.2)`) resolves SE open tunnel mouth
        #     `(-693.1, -45.9, y=128.1)`, and `_is_standing_on_overhead_roof` blocks false `DONE` from cliff roofs.
        wc_roof = WorldCollectibles.__new__(WorldCollectibles)
        wc_roof.config = 'apc'
        wc_roof.minimap = SimpleNamespace(plane=100000, position=(-696.24, -35.01))
        wc_roof._has_nav_context = lambda: True
        wc_roof.nav_walk = lambda plane=100000: walk100
        assert wc_roof.world_walk_floor_height(100000, (103.8, 285.1), 198.5) == pytest.approx(187.91, abs=0.5)
        ent_2610144 = wc_roof.world_pocket_entrance(100000, (-697.07, -34.89), 126.2)
        assert ent_2610144 is not None
        ent_xy, ent_y = ent_2610144
        assert ent_xy == (-693.1, -45.9)
        assert abs(ent_y - 128.1) <= 0.5
        w_2610144 = wumis100[2610144]
        s_2610144 = RouteStop(position=w_2610144.position, kind='wumi', target=w_2610144)
        wc_roof.nav_height = None
        assert wc_roof._is_standing_on_overhead_roof(s_2610144, here=(-696.24, -35.01)) is True
        assert wc_roof._is_standing_on_overhead_roof(s_2610144, here=ent_xy) is False
        m_2610099 = puzzles100[2610099]
        s_2610099 = RouteStop(position=m_2610099.position, kind='kibo_puzzle', target=m_2610099)
        wc_roof.nav_height = 228.6
        wc_roof.nav_height_at = (102.88, 285.34)
        assert wc_roof._is_standing_on_overhead_roof(s_2610099, here=(102.88, 285.34)) is True

        # 13. Wall mural `2610099` (`(103.8, 285.1, y=198.5)`) locates its open-air `y~192.5m` viewing ledge
        #     `(105.6, 281.7)` when standing on the `y=187.9m` tunnel floor (`10.6m > 7.5m` out of range).
        wc_roof.minimap.position = (104.0, 285.2)
        wc_roof.nav_height = 187.91
        wc_roof.nav_height_at = (104.0, 285.2)
        ledge_2610099 = wc_roof._find_wall_mural_viewing_ledge(s_2610099)
        assert ledge_2610099 is not None
        ledge_xy, ledge_y = ledge_2610099
        assert math.dist(ledge_xy, (105.6, 281.7)) <= 1.2
        assert abs(ledge_y - 192.54) <= 0.8

        # 14. `collect_astraxiom` refuses false-DONE when standing in the `y=140.2m` ravine beneath
        #     `迹影崖谷 3600772` (`y=177.3m` above `y=165.4m` bridge), and scales `climb_s` from `stop_h - cur_h`
        #     + refuses false-DONE if aerial sweep misses `狼嚎平原 3600017` (`(-198.0, -872.0, y=235.3)`).
        orbs100 = {
            t.object_id: t for t in select_targets(100000, categories=('astraxiom',))
        }
        s_3600772 = RouteStop(position=orbs100[3600772].position, kind='astraxiom', target=orbs100[3600772])
        wc_orb = WorldCollectibles.__new__(WorldCollectibles)
        wc_orb.config = 'apc'
        wc_orb.collected_counts = {'astraxiom': 0}
        wc_orb.device = SimpleNamespace(screenshot=lambda: None)
        wc_orb.minimap = SimpleNamespace(plane=100000, position=(-54.7, 336.7))
        wc_orb._has_nav_context = lambda: True
        wc_orb.nav_walk = lambda plane=100000: walk100
        wc_orb.nav_fly_allowed = lambda: True
        wc_orb.is_in_main = lambda: True
        wc_orb.fly_takeoff = lambda climb_s=1.5: True
        wc_orb._goto_fly = lambda wp, end=True: ['stuck']
        wc_orb._climb_to_upper_platform = lambda stop, threshold=1.2: False
        wc_orb.nav_height = 140.2
        assert wc_orb.collect_astraxiom(s_3600772) == FAILED

        s_3600017 = RouteStop(position=orbs100[3600017].position, kind='astraxiom', target=orbs100[3600017])
        wc_orb.minimap.position = (-195.4, -871.5)
        wc_orb.nav_height = 226.8
        wc_orb.goto_no_chest_detour = lambda wp: ['arrive']
        wc_orb.fly_land = lambda **_kw: None
        seen_climbs = []
        wc_orb.fly_takeoff = lambda climb_s=1.5: (seen_climbs.append(climb_s) or True)
        assert wc_orb.collect_astraxiom(s_3600017) == FAILED
        assert seen_climbs and seen_climbs[0] >= 3.0

    def test_minimap_radar_eliminates_blind_cast_and_prevents_false_done(self, monkeypatch):
        from types import SimpleNamespace
        from tasks.explore import collectibles as col
        from tasks.map.minimap.radar import (
            ICON_TINT,
            MinimapTargetObservation,
            RADAR_SPECS,
            _load_radar_template,
            minimap_check_target_icon,
        )
        from tasks.map.resource.const import MINIMAP_CENTER, MINIMAP_CENTER_OFFSET
        from tasks.map.resource.resource import load_map
        from tasks.map.route.planner import RouteStop
        from tasks.map.route.target import RouteTarget

        # 1. Verify synthetic HUD minimap detection against real plane 100000 map texture + MapMarkerType templates
        mp = load_map(100000)
        player_pos = (-223.2, -614.6)
        target_pos = (-195.8, -618.8)  # ~27.7m east (~26 px on minimap, squarely in 16.5..52 px annulus)
        u0, v0 = mp.world_to_image(*player_pos)
        iu0, iv0 = int(round(u0)), int(round(v0))
        cx, cy = MINIMAP_CENTER
        hud = np.zeros((720, 1280, 3), dtype=np.uint8)
        rad = 70
        hud[cy - rad:cy + rad + 1, cx - rad:cx + rad + 1] = mp.image[iv0 - rad:iv0 + rad + 1, iu0 - rad:iu0 + rad + 1]

        # Without icon -> False (confirmed solved/collected) for puzzle, wumi, minigame; None for astraxiom
        for kind in ('kibo_puzzle', 'spirit_puzzle', 'creature_puzzle', 'wumi', 'minigame'):
            assert minimap_check_target_icon(hud, 100000, player_pos, target_pos, kind) is False
        assert minimap_check_target_icon(hud, 100000, player_pos, target_pos, 'astraxiom') is None

        # Composite each category's exact MapMarkerType icon at target_pos -> True (confirmed unfinished)
        u, v = mp.world_to_image(*target_pos)
        sx = int(round(cx + MINIMAP_CENTER_OFFSET[0] + (u - u0)))
        sy = int(round(cy + MINIMAP_CENTER_OFFSET[1] + (v - v0)))
        for kind in ('kibo_puzzle', 'wumi', 'minigame', 'astraxiom'):
            mt, scale, _ = RADAR_SPECS[kind]
            trgb, ta = _load_radar_template(mt.icon_files[0], scale)
            th, tw = ta.shape
            hh, hw = th // 2, tw // 2
            frame = hud.copy()
            patch = frame[sy - hh:sy - hh + th, sx - hw:sx - hw + tw].astype(np.float32)
            a3 = ta[:, :, None]
            frame[sy - hh:sy - hh + th, sx - hw:sx - hw + tw] = np.clip(
                trgb * ICON_TINT * a3 + patch * (1.0 - a3), 0, 255
            ).astype(np.uint8)
            assert minimap_check_target_icon(frame, 100000, player_pos, target_pos, kind) is True

        # Inside centre player arrow (< 16.5 px) -> None (inconclusive, never false-absent)
        assert minimap_check_target_icon(hud, 100000, player_pos, (-221.0, -614.6), 'kibo_puzzle') is None

        # Forward camera view cone (+38 RGB translucent white tint over empty terrain) still resolves to False!
        cone_hud = hud.copy()
        cone_hud[sy - 14:sy + 15, sx - 14:sx + 15] = np.clip(
            cone_hud[sy - 14:sy + 15, sx - 14:sx + 15].astype(np.int16) + 38, 0, 255
        ).astype(np.uint8)
        assert minimap_check_target_icon(cone_hud, 100000, player_pos, target_pos, 'kibo_puzzle') is False
        assert minimap_check_target_icon(cone_hud, 100000, player_pos, target_pos, 'wumi') is False

        # 2. `collect_puzzle` skips blind-casting immediately when minimap radar confirmed `state is False`
        blind_casts = []
        target = RouteTarget(
            position=target_pos, kind='kibo_puzzle', object_id=400257, spawner=6021110, plane=100000, region=100001
        )
        stop = RouteStop(kind='kibo_puzzle', position=target_pos, target=target)

        wc = WorldCollectibles.__new__(WorldCollectibles)
        wc.device = SimpleNamespace(image=hud, screenshot=lambda: hud)
        wc.config = SimpleNamespace(
            WorldExplore=SimpleNamespace(PuzzleGrid='auto_setup', PuzzleGridOrder='火,风,地,木,冰,水,雷,光,暗')
        )
        wc.minimap = SimpleNamespace(plane=100000, position=target_pos)
        wc.collected_counts = {'puzzle': 0}
        wc.is_in_main = lambda: True
        wc.interact_row = lambda *a, **kw: None
        wc._try_puzzle_grid_slots = lambda *a, **kw: (blind_casts.append((a, kw)) or True)
        wc._open_puzzle_reward_chest = lambda *a, **kw: False
        wc.loop = lambda timeout=20: iter(range(4))
        monkeypatch.setattr(col, 'is_puzzle_button_ready', lambda img: False)
        monkeypatch.setattr(col.OCR_PUZZLE_HINT, 'ocr_single_line', lambda img: '')
        monkeypatch.setattr(col, 'puzzle_spawner_meta', lambda sp: {'name': '菜鸡喷泉', 'element': '水'})
        monkeypatch.setattr(col.Timer, 'reached', lambda self: True)

        wc._minimap_target_obs = MinimapTargetObservation(
            target_key=target.key, kind='kibo_puzzle', plane=100000, target_pos=target_pos, present=0, absent=2
        )
        assert wc._should_blind_cast_puzzle(stop) is False
        assert wc.collect_puzzle(stop) == 'done'
        assert blind_casts == []
        assert wc.collected_counts['puzzle'] == 1

        # 3. Conversely, when minimap radar confirmed `state is True` (unfinished icon WAS visible on approach)
        #    and neither puzzle trigger nor reward chest ever activated, `collect_puzzle` refuses false-DONE -> FAILED!
        wc._minimap_target_obs = MinimapTargetObservation(
            target_key=target.key, kind='kibo_puzzle', plane=100000, target_pos=target_pos, present=2, absent=0
        )
        wc._try_puzzle_grid_slots = lambda *a, **kw: (blind_casts.append((a, kw)) or False)
        assert wc.collect_puzzle(stop) == 'failed'
        assert len(blind_casts) == 1

        # 4. Walking into hollow pocket `2610144` (`(-697.1, -34.9, y=126.2)`) from SW mouth `(-700.4, -40.1, y=124.7)`
        #    is NOT misflagged as standing on the `y=131.5m` NE overhead cliff, and multi-layer canyon `300103`
        #    (`(-63.0, 361.9, y=140.6)` under `162m`/`193m` bridges) uses 3D `mesh` routing instead of 2D `'straight'`.
        from tasks.map.route.walk import load_walk
        walk100 = load_walk(100000)
        plan_300103 = walk100.plan((-88.8, 385.0), (-63.0, 361.9), radius=1.8, heights=(139.6, 140.6))
        assert plan_300103.status == 'mesh'
        assert len(plan_300103.points) >= 3

        wumi_2610144 = RouteTarget(
            position=(-697.1, -34.9), kind='wumi', object_id=2610144, spawner=6021230, plane=100000, height=126.2
        )
        stop_2610144 = RouteStop(kind='wumi', position=(-697.1, -34.9), target=wumi_2610144)
        wc_hollow = WorldCollectibles.__new__(WorldCollectibles)
        wc_hollow.config = 'apc'
        wc_hollow.minimap = SimpleNamespace(plane=100000, position=(-697.0, -35.0))
        wc_hollow._has_nav_context = lambda: True
        wc_hollow.nav_walk = lambda plane=100000: walk100
        wc_hollow.nav_height = 124.7
        wc_hollow.nav_height_at = (-700.4, -40.1)
        assert wc_hollow._is_standing_on_overhead_roof(stop_2610144) is False
        wc_hollow.nav_height = 131.5
        assert wc_hollow._is_standing_on_overhead_roof(stop_2610144) is True

    def test_puzzle_grid_visual_element_badge_shift_and_post_dissolve_resweep(self, monkeypatch):
        import math
        from types import SimpleNamespace
        from tasks.explore import collectibles as col
        from tasks.explore.collectibles import (
            PUZZLE_GRID_CENTERS,
            PUZZLE_GRID_SLOTS,
            _load_petelem_templates,
            puzzle_grid_detect_slot_elements,
        )
        from tasks.map.route.planner import RouteStop
        from tasks.map.route.target import RouteTarget

        tpls = {cn: (rgb, mask) for cn, rgb, mask, _denom in _load_petelem_templates()}
        assert set(tpls) == {'火', '风', '地', '木', '冰', '水', '雷', '光', '暗'}

        # Build a 1280x720 RGB puzzle-grid frame simulating `一键装配` HomeLabour shift:
        # slot 1 = 火, slot 2 = 风, slot 3 = 木 (shifted because 地 Kibo was busy at Home!), slot 8 = 地
        grid_img = np.full((720, 1280, 3), 58, dtype=np.uint8)
        shifted_map = {
            0: '火',
            1: '风',
            2: '木',
            7: '地',
        }
        for idx, cn in shifted_map.items():
            cx, cy = PUZZLE_GRID_CENTERS[idx]
            # Draw high-contrast portrait noise so puzzle_grid_populated_slots detects the slot
            rng = np.random.default_rng(100 + idx)
            grid_img[cy - 22:cy + 22, cx - 26:cx + 26] = rng.integers(70, 235, size=(44, 52, 3), dtype=np.uint8)
            trgb, tmask = tpls[cn]
            bx, by = cx + 1 - 14, cy + 6 - 14
            m3 = (tmask[:, :, None] > 0)
            roi = grid_img[by:by + 29, bx:bx + 29]
            grid_img[by:by + 29, bx:bx + 29] = np.where(m3, trgb, roi)

        detected = puzzle_grid_detect_slot_elements(grid_img)
        assert detected[PUZZLE_GRID_SLOTS[0]] == ['火']
        assert detected[PUZZLE_GRID_SLOTS[1]] == ['风']
        assert detected[PUZZLE_GRID_SLOTS[2]] == ['木']
        assert detected[PUZZLE_GRID_SLOTS[7]] == ['地']

        # `_try_puzzle_grid_slots` must click SLOT_8 (`地`) instead of default SLOT_3 (`木`),
        # and must require >= 2 consecutive clear frames when a puzzle trigger was active before opening the grid!
        clicked_slots = []
        wc = WorldCollectibles.__new__(WorldCollectibles)
        wc.device = SimpleNamespace(
            image=grid_img,
            screenshot=lambda: grid_img,
            click=lambda btn: clicked_slots.append(btn.name),
        )
        wc.config = SimpleNamespace(
            WorldExplore=SimpleNamespace(PuzzleGrid='auto_setup', PuzzleGridOrder='火,风,地,木,冰,水,雷,光,暗')
        )
        wc._puzzle_grid_ready = True
        wc._puzzle_grid_empty = False
        wc.is_in_main = lambda: True
        wc._open_puzzle_grid = lambda hold_s=1.3: True
        wc._close_puzzle_grid = lambda: True
        wc._puzzle_grid_is_open = lambda img=None: False
        wc.interact_row = lambda *a, **kw: None
        # First verify a 1-frame transient blink followed by trigger still present does NOT falsely claim solved
        wc.loop = lambda timeout=8.5: iter(range(3))
        blink_only_seq = iter([True, False, True, True])
        wc._puzzle_trigger_still_present = lambda: next(blink_only_seq, True)
        monkeypatch.setattr(col.Timer, 'reached', lambda self: True)
        assert wc._try_puzzle_grid_slots('石壶嫩苗(地)', element='地', single_shot=True) is False
        assert clicked_slots == ['PUZZLE_GRID_SLOT_8']

        # Now verify 2 consecutive clear frames after an active pre-cast trigger returns True via SLOT_8
        clicked_slots.clear()
        wc.loop = lambda timeout=8.5: iter(range(4))
        clear_seq = iter([True, False, False, False])
        wc._puzzle_trigger_still_present = lambda: next(clear_seq, False)
        assert wc._try_puzzle_grid_slots('石壶嫩苗(地)', element='地', single_shot=True) is True
        assert clicked_slots == ['PUZZLE_GRID_SLOT_8']

        # `_open_puzzle_reward_chest`: when `late_casted` fires mid-ring at `(0.0, 1.5)`, it must re-sweep
        # from `(0.0, 0.0)` post-dissolve so the unsealed `'开启'` chest at `(0.0, 0.0)` is claimed!
        stop_400242 = RouteStop(
            position=(-184.3, -854.8),
            kind='creature_puzzle',
            target=RouteTarget((-184.3, -854.8), 'creature_puzzle', 400242, 999008, 100000, height=233.7),
        )
        visited_pts = []
        unsealed = {'ok': False}
        wc2 = WorldCollectibles.__new__(WorldCollectibles)
        wc2.device = SimpleNamespace(image=grid_img, screenshot=lambda: grid_img)
        wc2.minimap = SimpleNamespace(plane=100000, position=(-184.3, -854.8))
        wc2.is_in_main = lambda: True
        wc2.loop = lambda timeout=10.0: iter(range(2))
        wc2._is_puzzle_in_battle = lambda: False

        def _fake_nudge(wp, stop=None):
            visited_pts.append((round(wp.position[0], 1), round(wp.position[1], 1)))
            wc2.minimap.position = wp.position
            return ['arrive']

        wc2._nudge_goto = _fake_nudge
        wc2._try_puzzle_grid_slots = lambda desc, element='', single_shot=False: (
            unsealed.__setitem__('ok', True) or True
        )
        wc2.interact_row = lambda ints: (
            'ROW_OPEN'
            if (unsealed['ok'] and math.dist(wc2.minimap.position, (-184.3, -854.8)) < 0.4)
            else None
        )
        wc2.interact_until_gone = lambda *a, **kw: True
        monkeypatch.setattr(col, 'is_puzzle_button_ready', lambda img: False)
        monkeypatch.setattr(
            col.OCR_PUZZLE_HINT,
            'ocr_single_line',
            lambda img: '打开奇波轮盘进行解谜' if math.dist(wc2.minimap.position, (-184.3, -853.3)) < 0.4 else '',
        )
        assert wc2._open_puzzle_reward_chest(stop_400242, '石壶嫩苗(地)', wait_spawn=6.5) is True
        assert (-184.3, -853.3) in visited_pts
        assert visited_pts[-1] == (-184.3, -854.8)

    def test_unmeshed_wumi_perch_climb_hollow_rim_and_energy_doors(self, monkeypatch):
        import math
        from types import SimpleNamespace
        from tasks.chest.chest import (
            ChestOpen,
            ENERGY_DOOR_GRAPHS,
            energy_door_graph_for_target,
            is_energy_door_graph_unlocked,
        )
        from tasks.explore import collectibles as col
        from tasks.map.minimap.radar import MinimapTargetObservation
        from tasks.map.route.planner import RouteStop
        from tasks.map.route.target import RouteTarget
        from tasks.map.route.walk import load_walk

        walk100 = load_walk(100000)

        # 1. Un-meshed perch wumi `400262 (-291.0, -611.9, y=161.7)` must NOT be redirected to ground-floor y=156.5m
        t_400262 = RouteTarget((-291.0, -611.9), 'wumi', 400262, 6021230, 100000, height=161.7, region=100004)
        s_400262 = RouteStop(position=(-291.0, -611.9), kind='wumi', target=t_400262)
        wc = WorldCollectibles.__new__(WorldCollectibles)
        wc.config = 'apc'
        wc.minimap = SimpleNamespace(
            plane=100000, position=(-290.5, -611.5), update=lambda img: SimpleNamespace(camera=0.0)
        )
        wc.device = SimpleNamespace(
            image=np.zeros((720, 1280, 3), dtype=np.uint8),
            screenshot=lambda: None,
            touch_send=lambda builder=None: None,
            stuck_record_clear=lambda: None,
        )
        class _DummyJoy:
            camera = 0.0

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def hold(self, *a, **kw):
                return None

        wc.joystick = _DummyJoy()
        wc._has_nav_context = lambda: True
        wc.nav_walk = lambda plane=100000: walk100
        wc.nav_height = 156.5
        wc.nav_height_set = lambda h, pos=None: setattr(wc, 'nav_height', h)
        wc.world_open_air_lip = lambda plane, pos, h, radius=2.5: ((-285.0, -598.7), 156.5, (0.0, 1.0))
        wc.fly_takeoff = lambda climb_s=2.0: True
        wc.ensure_on_foot = lambda: None
        wc._goto = lambda wp, end=True: ['arrive']
        fly_aims = []

        def _fake_fly(wp, end=True):
            fly_aims.append((wp.position, wp.height))
            wc.minimap.position = wp.position
            wc.nav_height = wp.height
            return ['arrive']

        wc._goto_fly = _fake_fly
        assert wc._has_upper_platform_surface(s_400262) is False
        assert wc._climb_to_upper_platform(s_400262, threshold=0.65) is True
        assert fly_aims and fly_aims[-1] == ((-291.0, -611.9), 161.7)

        # 1b. When `_goto_fly` orbits and lands 4.8m away from un-meshed perch `400262`, precision slow hover-glide
        #     recovers directly onto `(-291.0, -611.9)`
        def _orbit_miss_fly(wp, end=True):
            wc.minimap.position = (-287.6, -608.5)
            wc.nav_height = 155.3
            return ['timeout']

        class _GlideJoy(_DummyJoy):
            def hold(self, brg, dur, run=False):
                if not run and dur >= 0.30:
                    wc.minimap.position = (-291.0, -611.9)

        wc._goto_fly = _orbit_miss_fly
        wc.joystick = _GlideJoy()
        wc.fly_land = lambda dismount=True, quick=True, drop_height=1.5: None
        assert wc._climb_to_upper_platform(s_400262, threshold=0.65) is True
        assert wc.nav_height == 161.7

        # 1c. Un-meshed canopy astraxiom `400271` (`-443.53, -362.51, y=114.87`): skips `_climb_to_upper_platform`
        #     and sweeps straight up through the orb from 0.90m underneath
        t_400271 = RouteTarget((-443.53, -362.51), 'astraxiom', 400271, 8001700, 100000, height=114.87, region=100004)
        s_400271 = RouteStop(position=(-443.53, -362.51), kind='astraxiom', target=t_400271)
        wc_a = WorldCollectibles.__new__(WorldCollectibles)
        wc_a.config = 'apc'
        wc_a.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8), screenshot=lambda: None)
        wc_a.minimap = SimpleNamespace(plane=100000, position=(-442.73, -362.97))
        wc_a.collected_counts = {'astraxiom': 0}
        wc_a._has_nav_context = lambda: True
        wc_a.nav_walk = lambda plane=100000: walk100
        wc_a.nav_fly_allowed = lambda: True
        wc_a.nav_height = 104.75
        wc_a.is_in_main = lambda: True
        wc_a.fly_takeoff = lambda climb_s=2.0: True
        wc_a.fly_land = lambda **kw: None
        climbed_calls = []
        takeoff_climbs = []
        wc_a.fly_takeoff = lambda climb_s=2.0: takeoff_climbs.append(round(float(climb_s), 2)) or True
        wc_a._goto_fly = lambda wp, end=True: ['arrive']
        wc_a._climb_to_upper_platform = lambda *a, **kw: climbed_calls.append(1) or False
        assert wc_a.collect_astraxiom(s_400271) == DONE
        assert climbed_calls == []
        assert takeoff_climbs and takeoff_climbs[0] >= 3.3

        # 2. Hollow wumi `2610144`: probes 72% South root-rim shelf, turns forward into `0#225` hero cone,
        #    and refuses false DONE when MinimapRadar saw unfinished icon (`state is True`) and 0 rows were tapped
        t_2610144 = RouteTarget((-697.1, -34.9), 'wumi', 2610144, 6021230, 100000, height=126.2, region=100002)
        s_2610144 = RouteStop(position=(-697.1, -34.9), kind='wumi', target=t_2610144)
        wc_w = WorldCollectibles.__new__(WorldCollectibles)
        wc_w.config = 'apc'
        wc_w.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8), screenshot=lambda: None)
        wc_w.minimap = SimpleNamespace(plane=100000, position=(-697.1, -34.9))
        wc_w.collected_counts = {'wumi': 0}
        faced_angles = []

        class _HollowJoy(_DummyJoy):
            def hold(self, brg, dur, run=False):
                faced_angles.append((round(float(brg), 1), round(float(dur), 2), bool(run)))

        wc_w.joystick = _HollowJoy()
        wc_w._has_nav_context = lambda: True
        wc_w.nav_walk = lambda plane=100000: walk100
        wc_w.nav_fly_allowed = lambda: False
        wc_w.nav_height = 124.7
        wc_w.nav_height_at = (-700.4, -40.1)
        wc_w.nav_height_set = lambda h, pos=None: setattr(wc_w, 'nav_height', h)
        wc_w.ensure_on_foot = lambda: None
        wc_w.is_in_main = lambda: True
        wc_w.interact_row = lambda ints: None
        wc_w._minimap_target_obs = MinimapTargetObservation(
            target_key=t_2610144.key, kind='wumi', plane=100000, target_pos=(-697.1, -34.9), present=2, absent=0
        )
        walked_hollow = []

        def _hollow_goto(wp, end=True):
            walked_hollow.append((round(wp.position[0], 2), round(wp.position[1], 2)))
            wc_w.minimap.position = wp.position
            return ['arrive']

        wc_w._goto = _hollow_goto
        wc_w.interact_until_gone = lambda *a, **kw: False
        monkeypatch.setattr(col.Timer, 'reached', lambda self: True)
        assert wc_w.collect_wumi(s_2610144) == FAILED
        assert faced_angles and faced_angles[0][1] == 0.18 and faced_angles[0][2] is False

        # Verify raycasted SE hollow-log mouth `(-693.1, -45.9)` + NNW walk-in corridor for `2610144`,
        # plus strict open-sky underground cavern mouth `(-24.0, 930.0)` + <=7.5m tunnel hops for `101000:2500154`
        mouth_xy, mouth_y = wc_w.world_pocket_entrance(100000, (-697.1, -34.9), 126.2)
        assert mouth_xy == (-693.1, -45.9) and mouth_y == 128.1
        assert wc_w.world_pocket_entrance(101000, (-60.81, 947.62), 259.6) == ((-24.0, 930.0), 258.74)
        c_mouth, c_my, c_pts = wc_w.world_pocket_corridor(101000, (-60.81, 947.62), 259.6)
        chain = [c_mouth, *c_pts, (-60.81, 947.62)]
        assert all(math.dist(chain[i], chain[i + 1]) <= 8.0 for i in range(len(chain) - 1))
        assert (-694.9, -43.0) in walked_hollow and (-696.4, -36.2) in walked_hollow
        walked_hollow.clear()
        wc_w.interact_until_gone = lambda *a, **kw: (
            len(walked_hollow) >= 4 and math.dist(wc_w.minimap.position, (-697.1, -34.9)) < 0.25
        )
        assert wc_w.collect_wumi(s_2610144) == DONE
        assert (-694.9, -43.0) in walked_hollow and walked_hollow[-1] == (-697.1, -34.9)

        # 3. `ENERGY_DOOR_GRAPHS`: unlocks `Graph 3600761` switches in exact order
        #    (3600762 -> 3600763 -> 3600764 -> 3600761), suppresses 10m angular-scatter sealed chest detours,
        #    and refuses marking console `3600761` done if chain pillars were tapped but console showed no row
        g_761 = energy_door_graph_for_target(100000, 300103)
        assert g_761 is not None and g_761['graph_id'] == 3600761
        assert energy_door_graph_for_target(100000, 9462056)['graph_id'] == 3600761
        assert len(ENERGY_DOOR_GRAPHS[100000]) == 5

        fake_rec = SimpleNamespace(
            entries={},
            done=lambda t: fake_rec.entries.__setitem__(t.key, {'status': 'done'}),
            save=lambda: None,
        )
        co = ChestOpen.__new__(ChestOpen)
        co.minimap = SimpleNamespace(plane=100000, position=(-78.0, 432.0))
        co.device = SimpleNamespace(screenshot=lambda: None)
        co._active_route_record = fake_rec
        co.is_in_main = lambda: True
        co.nav_fly_allowed = lambda: False
        co.ensure_on_foot = lambda: None
        assert co._is_sealed_challenge_chest_spot((-64.5, 375.4)) is True
        assert co._is_sealed_challenge_chest_spot((-54.9, 378.2)) is True

        visited_switches = []

        def _fake_world_goto(pid, pos, threshold=1.5, height=None):
            visited_switches.append((round(pos[0], 2), round(pos[1], 2), round(float(height), 2)))
            co.minimap.position = pos
            co.nav_height = height
            return True

        co.world_goto = _fake_world_goto
        s_300103 = RouteStop(
            position=(-63.0, 361.9),
            kind='wumi',
            target=RouteTarget((-63.0, 361.9), 'wumi', 300103, 6021230, 100000, height=140.6, region=100005),
        )
        # First pass: 3 chain pillars tap 开启, but console 3600761 returns False -> must NOT mark 3600761 done!
        co.interact_until_gone = lambda *a, **kw: math.dist(co.minimap.position, (-63.28, 406.41)) > 2.0
        co.on_route_stop_begin(s_300103, record=fake_rec, plane=100000)
        assert '100000:3600761' not in fake_rec.entries
        assert is_energy_door_graph_unlocked(100000, g_761, record=fake_rec) is False

        # Second pass after cooldown clears: console taps 开启 -> unlocked!
        co._energy_doors_failed_until.clear()
        co.interact_until_gone = lambda *a, **kw: True
        co.on_route_stop_begin(s_300103, record=fake_rec, plane=100000)
        assert visited_switches[:4] == [
            (-78.33, 432.13, 137.45),
            (-53.51, 421.91, 157.38),
            (-88.15, 398.94, 165.36),
            (-63.28, 406.41, 140.0),
        ]
        assert is_energy_door_graph_unlocked(100000, g_761, record=fake_rec) is True
        assert co._is_sealed_challenge_chest_spot((-64.5, 375.4)) is False

        # When console `3600761` was explicitly tapped `'开启'` in this session, walk stuck clears blocked cells
        # without wiping the confirmed unlock; when loaded from a stale cache (`_energy_doors_console_tapped` empty),
        # walk stuck self-heals the stale unlocked state & re-verifies stale pillar 3600762!
        co.on_route_stop_walk_failed(s_300103, 'stuck', record=fake_rec, plane=100000)
        assert is_energy_door_graph_unlocked(100000, g_761, record=fake_rec) is True
        co._energy_doors_console_tapped.clear()
        co.on_route_stop_walk_failed(s_300103, 'stuck', record=fake_rec, plane=100000)
        assert is_energy_door_graph_unlocked(100000, g_761, record=fake_rec) is False
        assert '100000:3600761' not in fake_rec.entries
        # Simulate stale cached 'done' on 3600762/763/764 where 3600762 wasn't actually tapped yet:
        for stale_k in ('100000:3600762', '100000:3600763', '100000:3600764'):
            fake_rec.entries[stale_k] = {'status': 'done'}
        real_3600762_tapped = {'ok': False}

        def _self_heal_interact(*a, **kw):
            if math.dist(co.minimap.position, (-78.33, 432.13)) <= 1.5:
                real_3600762_tapped['ok'] = True
                return True
            if math.dist(co.minimap.position, (-63.28, 406.41)) <= 1.5:
                return real_3600762_tapped['ok']
            return False

        co.interact_until_gone = _self_heal_interact
        co.on_route_stop_begin(s_300103, record=fake_rec, plane=100000)
        assert real_3600762_tapped['ok'] is True
        assert is_energy_door_graph_unlocked(100000, g_761, record=fake_rec) is True

    def test_rail_astraxiom_disguised_creature_puzzle_and_ridge_waypoint(self, monkeypatch):
        """
        1. Rail-moving Astraxiom `5400022` (`ast_astraxiom_rail_move`, `180043;0,2,5`) chases all 3 rail stops
           locally with `allow_teleport=False` and increments `collected_counts['astraxiom']` exactly once.
        2. Disguised direct-reward `creature_puzzle` (`477.4, -198.5`) uses `_puzzle_trigger_still_present()`
           and returns `DONE` without `AttributeError: puzzle_hint_present`.
        3. `WaypointController.step` does not freeze on `Command('wait')` when a global relocalisation confirms
           the same position (`not local` with `jump <= 3.5m`).
        """
        from types import SimpleNamespace
        import numpy as np
        from tasks.explore import collectibles as col
        from tasks.map.control.waypoint import GotoController, Waypoint
        from tasks.map.route.planner import RouteStop

        DONE = col.DONE
        from tasks.map.route.target import RouteTarget

        # 1. Rail-moving Astraxiom 5400022 local chase
        wc = WorldCollectibles.__new__(WorldCollectibles)
        wc.config = SimpleNamespace(config_name='apc')
        wc.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8), screenshot=lambda: wc.device.image)
        wc.minimap = SimpleNamespace(plane=100000, position=(63.21, -759.33))
        wc.nav_height = 158.85
        wc.collected_counts = {'astraxiom': 0, 'puzzle': 0}
        wc.is_in_main = lambda: True
        wc.nav_fly_allowed = lambda: False
        wc.interact_row = lambda *a, **kw: None
        wc._target_above_ground = lambda s: 1.0
        wc._target_has_lower_ground = lambda s: False
        wc.loop = lambda timeout=20: iter(range(3))
        monkeypatch.setattr(col.Timer, 'reached', lambda self: True)

        hop_calls = []

        def _fake_local_goto(plane_id, pos, threshold=None, height=None, allow_teleport=True):
            hop_calls.append((plane_id, round(pos[0], 2), round(pos[1], 2), round(float(height), 2), allow_teleport))
            wc.minimap.position = pos
            wc.nav_height = height
            return True

        wc.world_goto = _fake_local_goto
        t_5400022 = RouteTarget((63.21, -759.33), 'astraxiom', 5400022, 8001700, 100000, height=162.08, region=100004)
        s_5400022 = RouteStop(position=(63.21, -759.33), kind='astraxiom', target=t_5400022)
        assert wc.collect_astraxiom(s_5400022) == DONE
        assert wc.collected_counts['astraxiom'] == 1
        assert hop_calls == [
            (100000, 85.78, -753.6, 170.41, False),
            (100000, 105.05, -740.36, 185.9, False),
        ]

        # 2. Disguised direct-reward creature_puzzle (`999006`, e.g. `迷迹森林 (477.4, -198.5)`)
        wc_p = WorldCollectibles.__new__(WorldCollectibles)
        wc_p.config = SimpleNamespace(
            WorldExplore_PuzzleGrid='auto_setup',
            WorldExplore_PuzzleGridOrder='火,风,地,木,冰,水,雷,光,暗',
        )
        wc_p.device = SimpleNamespace(
            image=np.zeros((720, 1280, 3), dtype=np.uint8),
            screenshot=lambda: wc_p.device.image,
            stuck_record_add=lambda *a: None,
        )
        wc_p.minimap = SimpleNamespace(plane=101000, position=(477.4, -198.5))
        wc_p.collected_counts = {'puzzle': 0}
        wc_p.is_in_main = lambda: True
        wc_p.ui_additional = lambda: False
        wc_p._is_puzzle_in_battle = lambda: False
        wc_p._nudge_goto = lambda *a, **kw: ['arrive']
        wc_p._open_puzzle_reward_chest = lambda *a, **kw: False
        wc_p._try_puzzle_grid_slots = lambda *a, **kw: True
        wc_p.loop = lambda timeout=20: iter(range(4))
        wc_p.interact_row = lambda *a, **kw: None
        wc_p.interact_until_gone = lambda *a, **kw: True
        hint_calls = {'n': 0}

        def _fake_hint(_img):
            hint_calls['n'] += 1
            return '奇波解谜' if hint_calls['n'] == 1 else ''

        monkeypatch.setattr(col, 'is_puzzle_button_ready', lambda img: False)
        monkeypatch.setattr(col.OCR_PUZZLE_HINT, 'ocr_single_line', _fake_hint)
        monkeypatch.setattr(col, 'puzzle_spawner_meta', lambda sp: {'name': '拟态风灵', 'element': '风'})
        s_cr = RouteStop(
            position=(477.4, -198.5),
            kind='creature_puzzle',
            target=RouteTarget((477.4, -198.5), 'creature_puzzle', 400791, 999006, 101000, region=101003),
        )
        assert wc_p.collect_puzzle(s_cr) == DONE
        assert wc_p.collected_counts['puzzle'] == 1
        assert hint_calls['n'] >= 2

        # 3. GotoController: stationary global relocalisation (`down=False, jump=0.0m, local=False`) steers out
        ctrl = GotoController(Waypoint((-225.2, -289.2), speed='run'), end=True, camera=0.0)
        c1 = ctrl.step((-405.2, -425.9), 10.0, local=True)
        assert c1.action == 'steer'
        ctrl.down = False
        c2 = ctrl.step((-405.2, -425.9), 11.8, local=False)
        assert c2.action == 'steer'

    def test_rail_intermediate_hop_sweep_and_3d_doorway_wall_protection(self):
        from types import SimpleNamespace
        from tasks.chest.chest import ChestOpen
        from tasks.map.control.control import MapControl
        from tasks.map.route.planner import RouteStop
        from tasks.map.route.target import RouteTarget
        from tasks.map.route.walk import load_walk

        # 1. `5400022` intermediate hop `(85.78, -753.60, y=170.41)` measures true +1.70m containing-terrace gap
        wc = WorldCollectibles.__new__(WorldCollectibles)
        wc.config = object()
        wc.minimap = SimpleNamespace(plane=100000, position=(86.02, -753.31))
        walk_100 = load_walk(100000)
        wc.nav_walk = lambda plane=100000: walk_100
        hop_5400022 = RouteStop(
            position=(85.78, -753.60),
            kind='astraxiom',
            target=RouteTarget((85.78, -753.60), 'astraxiom', 5400022, 8001700, 100000, height=170.41, region=100004),
        )
        assert wc._target_above_ground(hop_5400022) > 1.55

        # Even a +1.20m rail trigger (`is_rail_point=True`, > 0.65m gate) executes vertical fly-sweep
        sweeps = []
        wc2 = WorldCollectibles.__new__(WorldCollectibles)
        wc2.device = SimpleNamespace(
            image=np.zeros((720, 1280, 3), dtype=np.uint8),
            screenshot=lambda: np.zeros((720, 1280, 3), dtype=np.uint8),
        )
        wc2.minimap = SimpleNamespace(plane=101000, position=(-195.40, 1002.89))
        wc2.collected_counts = {'astraxiom': 0}
        wc2.is_in_main = lambda: True
        wc2.nav_fly_allowed = lambda *a, **kw: True
        wc2._target_above_ground = lambda s: 1.20
        wc2._target_has_lower_ground = lambda s: False
        wc2.fly_takeoff = lambda climb_s=1.0: sweeps.append(round(climb_s, 2)) or True
        wc2.fly_land = lambda **kw: True
        hop_low = RouteStop(
            position=(-195.40, 1002.89),
            kind='astraxiom',
            target=RouteTarget((-195.40, 1002.89), 'astraxiom', 2500144, 8001700, 101000, height=356.38, region=101001),
        )
        assert wc2._collect_single_astraxiom_point(hop_low, count_collect=False, is_rail_point=True) == 'done'
        assert len(sweeps) == 1

        # 2. 3D doorway wall check refuses to skip via across `(-65.8, 399.5) -> (-64.4, 396.0)` beneath y=161.9m roof
        mc = MapControl.__new__(MapControl)
        mc.minimap = SimpleNamespace(plane=100000, position=(-65.8, 399.5))
        mc.nav_height = 139.0
        mc.nav_height_at = (-65.8, 399.5)
        mc.nav_walk = lambda plane=100000: walk_100
        assert mc._should_skip_via((-65.5, 397.0), (-64.4, 396.0)) is False
        mc.minimap.position = (-67.8, 401.0)
        mc.nav_height_at = (-67.8, 401.0)
        assert mc._chord_clear_on_layer((-67.8, 401.0), (-67.8, 396.0)) is True

        # 3. Unlocked energy door `3600761` stages straight down the `x=-68.2` doorway corridor into the chamber
        co = ChestOpen.__new__(ChestOpen)
        co.device = SimpleNamespace(stuck_record_add=lambda *a: None)
        co.minimap = SimpleNamespace(plane=100000, position=(-77.5, 448.3))
        co._energy_doors_unlocked = {(100000, 3600761)}
        staged = []
        co.nav_clear_blocked_near = lambda pid, c, radius=30.0: staged.append(('clear', pid, round(c[0], 1)))
        co.world_goto = lambda pid, pos, **kw: staged.append(('world_goto', pos)) or True
        co.ensure_on_foot = lambda: None
        co.goto_no_chest_detour = lambda wp, **kw: staged.append(('corridor_walk', wp.position)) or ['arrive']
        s_300103 = RouteStop(
            position=(-63.0, 361.9),
            kind='wumi',
            target=RouteTarget((-63.0, 361.9), 'wumi', 300103, 6021230, 100000, height=140.6, region=100005),
        )
        assert co._stage_unlocked_energy_door_entry(s_300103, plane=100000) is True
        assert ('world_goto', (-68.2, 403.0)) in staged
        assert ('corridor_walk', (-68.2, 394.5)) in staged

        # 4. Story-gated world bosses (`1011001`, `1011002`) filter cleanly when `nav_condition` is False
        from tasks.map.route.extra import boss_targets

        b_map = {b.ref: b for b in boss_targets(101000)}
        assert b_map[1011001].appear == '12045#102030#37'
        assert b_map[1011002].appear == '12045#102035#24'
        wc_b = WorldCollectibles.__new__(WorldCollectibles)
        wc_b.config = object()
        wc_b.nav_gates_closed = lambda pid: []
        wc_b.nav_condition = lambda cond: False if cond.startswith('12045#10203') else None
        open_refs = {
            t.ref
            for t in wc_b.collectible_targets(101000, record=None, categories=('boss',), allow_flight=True)
        }
        assert 1011001 not in open_refs and 1011002 not in open_refs
        assert 1011003 in open_refs and 1011004 in open_refs

    def test_archway_astraxiom_strict_open_lips_and_boss_combat_guards(self, monkeypatch):
        from collections import defaultdict
        from types import SimpleNamespace
        from tasks.explore import collectibles as col
        from tasks.map.route.planner import RouteStop
        from tasks.map.route.target import RouteTarget
        from tasks.map.world.world import World

        monkeypatch.setattr(col.Timer, 'reached', lambda self: True)

        # 1. `world_open_air_lip` resolves a strict `_nav_target_has_roof == False` lip + 3D mesh walk-in
        #    for `2500144 (-195.4, 1002.9, y=356.4)` (`max_tris=900`)
        w = World.__new__(World)
        w.config = '__nonexistent_test__'
        lip_144 = w.world_open_air_lip(101000, (-195.4, 1002.9), 356.4, radius=3.0)
        assert lip_144 is not None
        lip_xy_144, lip_y_144, pts_144 = lip_144
        assert not w._nav_target_has_roof(101000, lip_xy_144, height=lip_y_144)
        assert len(pts_144) >= 2

        # 2. `ARCHWAY_FLY_ASTRAXIOMS` stages `(101000, 400774)` on open-sky bridge roof `(285.2, 224.0, y=300.44)`
        #    and flies level Westbound through `(285.3, 218.4, y=286.1)`
        assert not w._nav_target_has_roof(101000, (285.2, 224.0), height=300.44)
        wc = WorldCollectibles.__new__(WorldCollectibles)
        wc.config = '__nonexistent_test__'
        wc.collected_counts = defaultdict(int)
        wc.device = SimpleNamespace(image=object(), stuck_record_add=lambda *a: None)
        wc.minimap = SimpleNamespace(
            plane=101000,
            position=(285.2, 224.0),
            update=lambda img, now=0.0, rotation=False: SimpleNamespace(
                position=(285.3, 218.4), local=True, camera=270.0
            ),
        )
        wc.is_in_main = lambda: True
        wc._has_nav_context = lambda: True
        wc.nav_fly_allowed = lambda: True
        wc.is_flying = lambda: True
        wc.fly_takeoff = lambda climb_s=0.3: True
        wc._goto_fly = lambda wp, climb_s=0.0, end=True: ['arrive']
        down_calls = []
        wc.joystick = SimpleNamespace(
            camera=None,
            release=lambda: None,
            fly_vertical_release=lambda: down_calls.append('rel'),
            fly_down_hold=lambda v: down_calls.append(('down', v)),
            fly_up_hold=lambda v: down_calls.append(('up', v)),
            steer=lambda b, run=False: down_calls.append(('steer', run)),
            action_keepalive=lambda: None,
        )
        wc.fly_land = lambda dismount=True: down_calls.append(('land', dismount))
        wc.loop = lambda **kw: range(2)
        s_400774 = RouteStop(
            position=(285.3, 218.4),
            kind='astraxiom',
            target=RouteTarget((285.3, 218.4), 'astraxiom', 400774, 8001700, 101000, height=286.1, region=101003),
        )
        staged = wc._archway_stage_stop(s_400774)
        assert staged is not None and staged[0].position == (285.2, 224.0) and staged[0].target.height == 300.44
        assert wc.collect_astraxiom(s_400774) == DONE
        assert ('down', True) in down_calls and ('land', True) in down_calls
        assert wc.collected_counts['astraxiom'] == 1

        # 3. `collect_boss` post-drift (>16m) arena re-engagement prevents false `DONE` when `opened == 0`
        import tasks.explore.minigames.runner as mg_runner

        monkeypatch.setattr(mg_runner, 'find_safe_interact_row', lambda img, keywords=(): None)
        wc_b = WorldCollectibles.__new__(WorldCollectibles)
        wc_b.config = SimpleNamespace(
            config_name='__nonexistent_test__',
            WorldExplore_CatchWorldBoss=False,
            WorldExplore_BossCardReserve=5,
        )
        wc_b._should_catch_explore_boss = lambda boss: (False, 5)
        wc_b.collected_counts = defaultdict(int)
        wc_b._active_route_record = None
        wc_b.device = SimpleNamespace(image=None)
        wc_b.minimap = SimpleNamespace(plane=101000, position=(1365.0, 1394.2))
        wc_b.is_in_main = lambda: True
        wc_b.loop = lambda **kw: range(1)
        wc_b.field_special_kibo = lambda: None
        fights = []

        def _fake_fight(**kw):
            fights.append(wc_b.minimap.position)
            return 'win' if len(fights) == 1 else 'win'

        wc_b.field_fight = _fake_fight

        def _fake_harvest(anchor_pos=None, **kw):
            wc_b.minimap.position = (1344.3, 1415.0)
            return 0 if len(fights) == 1 else 1

        wc_b.harvest_nearby_chests = _fake_harvest
        s_boss = RouteStop(
            position=(1344.2, 1415.5),
            kind='boss',
            target=RouteTarget(
                (1344.2, 1415.5), 'boss', 10311003, 400072, 101000, height=171.6, region=101002, ref=1011003
            ),
        )
        assert wc_b.collect_boss(s_boss) == DONE
        assert len(fights) == 2
        assert wc_b.collected_counts['boss'] == 1

        # 4. Aimed blind-cast (`_aim_at_puzzle_target`) + direct-reward minimap radar verification
        #    (`_verify_minimap_icon_cleared` for `ast_level_pet_puzzle_area` `花苞(木)` `2500164`)
        import tasks.map.minimap.radar as radar_mod

        wc_p = WorldCollectibles.__new__(WorldCollectibles)
        wc_p.config = '__nonexistent_test__'
        wc_p.device = SimpleNamespace(image=object(), stuck_record_add=lambda *a: None)
        wc_p.minimap = SimpleNamespace(
            plane=101000,
            position=(328.52, 1004.56),
            update=lambda img: SimpleNamespace(position=(339.0, 1005.5)),
        )
        wc_p.is_in_main = lambda: True
        wc_p._has_nav_context = lambda: False
        wc_p.loop = lambda **kw: range(3)
        cam_set = []
        steered = []
        wc_p.camera_set = lambda b, threshold=18, trials=4: cam_set.append(round(b, 1)) or True
        wc_p.joystick = SimpleNamespace(
            steer=lambda b, run=False: steered.append(round(b, 1)),
            release=lambda: steered.append('rel'),
        )
        wc_p.goto_no_chest_detour = lambda wp: ['arrive']
        s_2500164 = RouteStop(
            position=(327.424, 1004.43),
            kind='kibo_puzzle',
            target=RouteTarget(
                (327.424, 1004.43), 'kibo_puzzle', 2500164, 6020290, 101000, height=285.924, region=101001
            ),
        )
        wc_p._aim_at_puzzle_target(s_2500164)
        assert cam_set and 260.0 <= cam_set[0] <= 266.0
        assert 'rel' in steered
        monkeypatch.setattr(radar_mod, 'minimap_check_target_icon', lambda *a, **kw: False)
        assert wc_p._verify_minimap_icon_cleared(s_2500164) is True


def test_puzzle_hint_in_both_languages():
    from tasks.explore.collectibles import is_puzzle_hint
    assert is_puzzle_hint('打开奇波轮盘使用技能解谜')
    assert is_puzzle_hint('キボの謎解きスキル')
    assert not is_puzzle_hint('调查')


def test_explore_level_badge():
    from tasks.explore.collectibles import parse_explore_level
    assert parse_explore_level('探索度lv2') == 2
    # collection/map/jp_bigmap_100000.webp
    assert parse_explore_level('探索度Iv9') == 9
    assert parse_explore_level('探索度') is None
