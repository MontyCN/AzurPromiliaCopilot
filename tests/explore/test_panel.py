from unittest.mock import Mock

import numpy as np
import pytest

from module.config.config_file import ConfigFile
from module.exception import GameNotRunningError, GameStuckError
from tasks.explore.panel import (
    RegionExploreStats,
    find_claimable_explore_reward_card,
    match_region_by_name,
    parse_accordion_rows,
    parse_challenge_ratio,
    parse_percent,
    parse_ratio,
    reconcile_route_record,
)
from tasks.map.route.record import RouteRecord
from tasks.map.route.target import select_targets


class TestExplorePanelParsers:
    def test_parse_ratio_and_percent(self):
        assert parse_ratio('奇波解谜 17/28') == (17, 28)
        assert parse_ratio('拍照点【1/2】') == (1, 2)
        assert parse_ratio('星律 11／17') == (11, 17)
        assert parse_ratio('316') == (3, 6)
        assert parse_ratio('919') == (9, 9)
        assert parse_ratio('invalid 20/10') is None
        assert parse_ratio('no numbers') is None
        assert parse_percent('53%') == 53
        assert parse_percent('探索度 100 %') == 100
        assert parse_percent('150%') is None

    def test_challenge_missing_slash_needs_exact_region_and_denominator(self):
        assert parse_challenge_ratio('9133', 101000, 101003) == (9, 33)
        assert parse_challenge_ratio('10126', 100000, 100003) == (10, 26)
        assert parse_challenge_ratio('33133', 101000, 101003) == (33, 33)
        assert parse_challenge_ratio('9／34', 101000, 101003) == (9, 34)
        for invalid in ('9132', '933', '919', '09133', '34133', 'x9133', '9133/1'):
            assert parse_challenge_ratio(invalid, 101000, 101003) is None
        assert parse_challenge_ratio('9133', 101000, 101001) is None
        assert parse_challenge_ratio('9133', 101000, None) is None

    def test_parse_accordion_rows(self):
        rows = [
            '星结奇波【23/33】',
            '星脉激活【3/3】',
            '建造增效设施【0/4】',
            '强敌挑战【3/3】',
            '拍照点【1/2】',
        ]
        parsed = parse_accordion_rows(rows)
        assert parsed == {
            'kibo_catch': (23, 33),
            'teleports': (3, 3),
            'facilities': (0, 4),
            'bosses': (3, 3),
            'scenic': (1, 2),
        }

    def test_match_region_by_name_exact_and_fuzzy(self):
        r1 = match_region_by_name(100000, '狼嚎平原')
        assert r1 is not None and r1.id == 100004
        r2 = match_region_by_name(100000, '狼哓平原')  # 1-char OCR typo
        assert r2 is not None and r2.id == 100004
        r3 = match_region_by_name(101000, '丰饶谷地')
        assert r3 is not None and r3.id == 101001
        assert match_region_by_name(101000, '完全无关') is None

    def test_reconcile_route_record_reopens_only_contradicted_regions(self, tmp_path):
        rec = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        # Mark all 17 丰饶谷地 astraxioms and all 12 狼嚎平原 astraxioms as falsely done
        fris_astr = [t for t in select_targets(101000, categories=['astraxiom']) if t.region == 101001]
        wolf_astr = [t for t in select_targets(100000, categories=['astraxiom']) if t.region == 100004]
        for t in fris_astr + wolf_astr:
            rec.done(t)
        assert not any(rec.available(t) for t in fris_astr)

        # Game says 丰饶谷地 is 11/17 (6 missing!) while 狼嚎平原 is 12/12 (complete!)
        stats = [
            RegionExploreStats(
                plane=101000, region_id=101001, region_cn='丰饶谷地', percent=21,
                astraxiom=(11, 17), scenic=(0, 1), wumi=(12, 12), puzzle=(23, 23),
            ),
            RegionExploreStats(
                plane=100000, region_id=100004, region_cn='狼嚎平原', percent=100,
                astraxiom=(12, 12), scenic=(2, 2), wumi=(11, 11), puzzle=(28, 28),
            ),
        ]
        reopened = reconcile_route_record(rec, stats)
        assert reopened == {'astraxiom': len(fris_astr)}
        # 丰饶谷地 astraxioms reopened; 狼嚎平原 stayed done!
        assert all(rec.available(t) for t in fris_astr)
        assert not any(rec.available(t) for t in wolf_astr)

    def test_find_claimable_explore_reward_card(self):
        blank = np.zeros((720, 1280, 3), dtype=np.uint8)
        assert find_claimable_explore_reward_card(blank) is None
        with_dot = blank.copy()
        with_dot[305:320, 1220:1235] = (230, 40, 40)
        card = find_claimable_explore_reward_card(with_dot)
        assert card is not None and card.name == 'EXPLORE_REWARD_CARD_1'

    def test_audit_and_claim_use_screenshot_loop_without_sleep(self, monkeypatch):
        from tasks.explore import panel as panel_mod

        assert not hasattr(panel_mod, 'time'), 'panel.py must not import time / call time.sleep'

        regions = ['丰饶谷地', '融冬湖', '迷迹森林', '终战之痕']
        state = {'opened': False, 'idx': 0, 'in_modal': False, 'cards': 2, 'popup': False}
        blank = np.zeros((720, 1280, 3), dtype=np.uint8)
        card_img = blank.copy()
        card_img[305:320, 1220:1235] = (230, 40, 40)

        class _FakeDev:
            @property
            def image(self):
                if state['in_modal'] and not state['popup'] and state['cards'] > 0:
                    return card_img
                return blank

            def click(self, btn):
                name = getattr(btn, 'name', '')
                if name == panel_mod.BIGMAP_EXPLORE_BUTTON.name:
                    state['opened'] = True
                elif name == panel_mod.EXPLORE_REGION_NEXT.name:
                    state['idx'] = (state['idx'] + 1) % len(regions)
                elif name == panel_mod.EXPLORE_REWARD_GIFT.name:
                    state['in_modal'] = True
                elif name.startswith('EXPLORE_REWARD_CARD_'):
                    state['cards'] = max(0, state['cards'] - 1)
                    state['popup'] = True
                elif name == panel_mod.EXPLORE_REWARD_BLANK_TAP.name:
                    state['popup'] = False

        class _FakeWC:
            device = _FakeDev()

            def bigmap_plane_set(self, plane):
                state['opened'] = False
                state['in_modal'] = False
                state['idx'] = 0
                return True

            def click_interval(self, btn, interval=0):
                self.device.click(btn)
                return True

            def interval_reset(self, btn):
                pass

            def loop(self, timeout=10):
                return iter(range(12))

            def close_overlay_to_main(self, **kw):
                state['opened'] = False
                state['in_modal'] = False
                return True

            def ui_goto_main(self):
                state['opened'] = False
                state['in_modal'] = False

        monkeypatch.setattr(
            panel_mod.OCR_EXPLORE_REGION_TITLE,
            'ocr_single_line',
            lambda img: regions[state['idx']] if (state['opened'] and not state['in_modal']) else '',
        )
        monkeypatch.setattr(panel_mod.OCR_EXPLORE_PERCENT, 'ocr_single_line', lambda img: '100%')
        monkeypatch.setattr(panel_mod.OCR_EXPLORE_PUZZLE, 'ocr_single_line', lambda img: '10/10')
        monkeypatch.setattr(panel_mod.OCR_EXPLORE_CHALLENGE, 'ocr_single_line', lambda img: '5/10')
        monkeypatch.setattr(panel_mod.OCR_EXPLORE_WUMI, 'ocr_single_line', lambda img: '6/6')
        monkeypatch.setattr(panel_mod.OCR_EXPLORE_ASTRAXIOM, 'ocr_single_line', lambda img: '9/9')
        monkeypatch.setattr(panel_mod.OCR_EXPLORE_ACCORDION, 'detect_and_ocr', lambda img: [])
        monkeypatch.setattr(
            panel_mod.OCR_CLICK_BLANK,
            'ocr_single_line',
            lambda img: '点击空白处继续' if state['popup'] else '',
        )
        monkeypatch.setattr(panel_mod.Timer, 'reached', lambda self: True)

        wc = _FakeWC()
        stats = panel_mod.audit_plane_explore_panel(wc, 101000)
        assert [s.region_cn for s in stats] == regions
        claimed = panel_mod.claim_explore_rewards(wc, 101000)
        assert claimed == 2


class TestWorldFacilities:
    def test_facility_targets_and_materials_complete(self):
        from tasks.explore.collectibles import parse_facility_cost_ratios
        from tasks.map.route.extra import facility_materials, facility_targets

        t100 = facility_targets(100000)
        t101 = facility_targets(101000)
        assert len(t100) == 19
        assert len(t101) == 17
        assert all(t.kind == 'facility' and t.reborn == '' for t in t100 + t101)
        mats = facility_materials(100000, t100[0].object_id)
        assert mats and all(iid > 0 and cnt > 0 for iid, cnt in mats)

        assert parse_facility_cost_ratios(['4.8万/10', '1.5万/10']) == [(48000, 10), (15000, 10)]
        assert parse_facility_cost_ratios(['12/20', '3.2k/50']) == [(12, 20), (3200, 50)]

    def test_collect_facility_builds_and_skips_shortage(self, monkeypatch):
        from types import SimpleNamespace

        from tasks.explore import collectibles as col_mod
        from tasks.map.route.extra import facility_targets
        from tasks.map.route.planner import RouteStop
        from tasks.map.world.world import DONE, FAILED, SKIP

        target = facility_targets(100000)[0]
        stop = RouteStop(position=target.position, kind='facility', target=target)

        def _run_case(title: str, action: str, cost_lines: list[str], row: str = '建造'):
            state = {'in_main': True, 'clicks': []}

            class _FakeDev:
                image = np.zeros((720, 1280, 3), dtype=np.uint8)

                def click(self, btn):
                    name = getattr(btn, 'name', str(btn))
                    state['clicks'].append(name)
                    if name == 'INTERACT_BUILD':
                        state['in_main'] = False
                    elif name == col_mod.FACILITY_BUILD_BUTTON.name:
                        state['in_main'] = True

            wc = col_mod.WorldCollectibles.__new__(col_mod.WorldCollectibles)
            wc.device = _FakeDev()
            wc.nav_riding = False
            wc.collected_counts = {cat: 0 for cat in col_mod.ALL_EXPLORE_CATEGORIES}
            wc.is_in_main = lambda: state['in_main']
            wc.ui_additional = lambda: False
            wc.close_overlay_to_main = lambda **kw: (state.update(in_main=True) or True)
            wc.loop = lambda timeout=10: iter(range(12))

            monkeypatch.setattr(
                col_mod.OCR_EGG_PROMPT,
                'detect_and_ocr',
                lambda img: [SimpleNamespace(ocr_text=row, button=SimpleNamespace(name='INTERACT_BUILD'))]
                if state['in_main']
                else [],
            )
            monkeypatch.setattr(col_mod.OCR_FACILITY_TITLE, 'ocr_single_line', lambda img: title)
            monkeypatch.setattr(col_mod.OCR_FACILITY_ACTION, 'ocr_single_line', lambda img: action)
            monkeypatch.setattr(
                col_mod.OCR_FACILITY_COSTS,
                'detect_and_ocr',
                lambda img: [SimpleNamespace(ocr_text=t) for t in cost_lines],
            )
            res = wc.collect_facility(stop)
            return res, state['clicks'], wc.collected_counts['facility']

        # 1. Sufficient materials -> builds cleanly and counts +1
        res, clicks, cnt = _run_case('建造增效设施', '建造', ['4.8万/10', '1.5万/10'])
        assert res == DONE and cnt == 1
        assert col_mod.FACILITY_BUILD_BUTTON.name in clicks

        # 2. Insufficient materials -> skips safely without clicking build button
        res2, clicks2, cnt2 = _run_case('建造增效设施', '建造', ['5/40', '1.5万/10'])
        assert res2 == SKIP and cnt2 == 0
        assert col_mod.FACILITY_BUILD_BUTTON.name not in clicks2

        # 3. Unexpected premium currency dialog -> aborts FAILED without clicking build button
        res3, clicks3, cnt3 = _run_case('秘虹晶购买', '购买', [])
        assert res3 == FAILED and cnt3 == 0
        assert col_mod.FACILITY_BUILD_BUTTON.name not in clicks3

        # 4. The JP client: built, short of materials, and its purchase dialog refused
        res, clicks, cnt = _run_case('効率アップ設備を建設', '建設', ['4.8万/10'], row='建設')
        assert res == DONE and cnt == 1 and col_mod.FACILITY_BUILD_BUTTON.name in clicks
        res, clicks, cnt = _run_case('効率アップ設備を建設', '建設', ['5/40'], row='建設')
        assert res == SKIP and cnt == 0 and col_mod.FACILITY_BUILD_BUTTON.name not in clicks
        res, clicks, cnt = _run_case('効率アップ設備を建設', '購入', [], row='建設')
        assert res == FAILED and cnt == 0 and col_mod.FACILITY_BUILD_BUTTON.name not in clicks

    @pytest.mark.parametrize('error,raised', [(GameStuckError, True), (GameNotRunningError, True), (ValueError, False)])
    def test_a_dead_game_ends_the_audit(self, monkeypatch, error, raised):
        from tasks.explore import collectibles, reset

        def fail(*args):
            raise error('x')

        wc = Mock()
        monkeypatch.setattr(collectibles, 'WorldCollectibles', lambda **kwargs: wc)
        monkeypatch.setattr(reset, 'audit_plane_explore_panel', lambda ui, plane: ['stats'])
        monkeypatch.setattr(reset, 'claim_explore_rewards', fail)
        task = reset.ExploreReset.__new__(reset.ExploreReset)
        task.config, task.device = None, None
        if raised:
            with pytest.raises(error):
                task._run_online_panel_audit([100000])
        else:
            # A reward that could not be claimed is no reason to stop
            assert task._run_online_panel_audit([100000]) == ['stats']

    def test_reconcile_reopens_stale_facilities(self, tmp_path):
        from tasks.map.route.extra import facility_targets

        rec = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        wolf_facs = [t for t in facility_targets(100000) if t.region == 100004]
        assert len(wolf_facs) == 4
        for t in wolf_facs:
            rec.done(t)
        stats = [
            RegionExploreStats(
                plane=100000, region_id=100004, region_cn='狼嚎平原', percent=80,
                facilities=(1, 4),
            ),
        ]
        reopened = reconcile_route_record(rec, stats)
        assert reopened == {'facility': 4}
        assert all(rec.available(t) for t in wolf_facs)

    def test_facility_signboard_positions_and_shared_group_reconcile(self, tmp_path):
        from tasks.map.route.extra import facility_sign_position, facility_targets

        all_facs = facility_targets(100000) + facility_targets(101000)
        for t in all_facs:
            sign = facility_sign_position(t.plane, t.object_id)
            assert sign is not None and len(sign) == 2

        # 融冬湖 (101002) has 5 facility objects across 4 distinct explore_id groups (1600004 & 2100110 share ref):
        # if 1600004 & 2100110 are both open (1 distinct group) while official=2/4 (2 missing), reconcile MUST
        # still reopen the stale-done groups instead of being fooled by raw object count == 2!
        rec = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        rd_facs = [t for t in facility_targets(101000) if t.region == 101002]
        assert len(rd_facs) == 5
        for t in rd_facs:
            if t.object_id not in (1600004, 2100110):
                rec.done(t)
        stats = [
            RegionExploreStats(
                plane=101000, region_id=101002, region_cn='融冬湖', percent=60,
                facilities=(2, 4),
            ),
        ]
        reopened = reconcile_route_record(rec, stats)
        assert reopened.get('facility', 0) == 3
        assert all(rec.available(t) for t in rd_facs)

    def test_collect_facility_never_false_done_when_build_seen(self, monkeypatch):
        from types import SimpleNamespace

        from tasks.explore import collectibles as col_mod
        from tasks.map.route.extra import facility_targets
        from tasks.map.route.planner import RouteStop
        from tasks.map.world.world import FAILED

        target = facility_targets(101000)[0]
        stop = RouteStop(position=target.position, kind='facility', target=target)
        calls = {'n': 0}

        class _FakeDev:
            image = np.zeros((720, 1280, 3), dtype=np.uint8)

            def click(self, btn):
                pass

        wc = col_mod.WorldCollectibles.__new__(col_mod.WorldCollectibles)
        wc.device = _FakeDev()
        wc.nav_riding = False
        wc.collected_counts = {cat: 0 for cat in col_mod.ALL_EXPLORE_CATEGORIES}
        wc.is_in_main = lambda: True
        wc.loop = lambda timeout=10: iter(range(4))

        def _ocr(_img):
            calls['n'] += 1
            if calls['n'] == 1:
                return [SimpleNamespace(ocr_text='建造', button=SimpleNamespace(name='INTERACT_BUILD'))]
            return []

        monkeypatch.setattr(col_mod.OCR_EGG_PROMPT, 'detect_and_ocr', _ocr)
        monkeypatch.setattr(col_mod.Timer, 'reached', lambda self: calls['n'] >= 2)
        assert wc.collect_facility(stop) == FAILED
        assert wc.collected_counts['facility'] == 0

    def test_airwall_crossing_and_inland_scenic_pads(self):
        from types import SimpleNamespace

        from tasks.explore import collectibles as col_mod
        from tasks.map.keywords.teleport import Teleport
        from tasks.map.route.extra import scenic_targets
        from tasks.map.route.planner import RouteStop, airwall_crossing_mask, plan_route
        from tasks.map.route.walk import load_walk
        from tasks.map.world.world import FAILED

        # 1. Permanent outer airwall bay on 100000 blocks 唤雷遗迹 -> 日渡塔 400341, routing from 风障山坞 instead
        assert bool(airwall_crossing_mask([(123.7, 523.8)], [(436.77, 373.72)], 100000)[0, 0]) is True
        assert bool(airwall_crossing_mask([(354.0, 30.1)], [(436.77, 373.72)], 100000)[0, 0]) is False
        t_400341 = [t for t in scenic_targets(100000) if t.object_id == 400341][0]
        tps = [
            tp for tp in Teleport.instances.values()
            if getattr(tp.plane, 'id', tp.plane) == 100000 and tp.cn in ('唤雷遗迹·简易节点', '风障山坞·简易节点')
        ]
        plan = plan_route([t_400341], teleports=tps, plane=100000, walk=False, roads=False)
        assert len(plan.legs) == 1
        assert plan.legs[0].teleport.cn == '风障山坞·简易节点'

        # 2. Inland pure-upper landing pads exist for cliff-lip scenics 400305 & 400339, None for spire 400341
        walk100 = load_walk(100000)
        wc = col_mod.WorldCollectibles.__new__(col_mod.WorldCollectibles)
        wc.config = SimpleNamespace()
        wc.nav_walk = lambda _p=100000: walk100
        by_id = {t.object_id: t for t in scenic_targets(100000)}
        for oid in (400305, 400339):
            st = RouteStop(position=by_id[oid].position, kind='scenic', target=by_id[oid])
            pad = wc._find_inland_upper_pad(st)
            assert pad is not None
            pad_xy, pad_y = pad
            assert abs(pad_y - by_id[oid].height) <= 4.0
            near_ys = [float(walk100.mesh.height(tr, pad_xy)) for tr in walk100.mesh.candidates(pad_xy, radius=1.9)]
            assert not any(y < by_id[oid].height - 4.0 for y in near_ys)
        assert wc._find_inland_upper_pad(RouteStop(position=t_400341.position, kind='scenic', target=t_400341)) is None

        # 3. Overhang false-DONE guard: 0 shutter taps on cliff-lip 400305 returns FAILED, never DONE
        stop_305 = RouteStop(position=by_id[400305].position, kind='scenic', target=by_id[400305])
        wc.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8), click=lambda _b: None)
        wc.minimap = SimpleNamespace(position=by_id[400305].position, plane=100000)
        wc.collected_counts = {cat: 0 for cat in col_mod.ALL_EXPLORE_CATEGORIES}
        wc.is_in_main = lambda: True
        wc.interact_row = lambda _rows: None
        wc.loop = lambda timeout=10: iter(())
        assert wc.collect_scenic(stop_305) == FAILED

    def test_elevated_wumi_refuses_false_done_on_missed_ledge_and_gate_border_flight(self, tmp_path):
        from types import SimpleNamespace
        from tasks.explore import collectibles as col_mod
        from tasks.explore.panel import RegionExploreStats, reconcile_route_record
        from tasks.map.route.planner import RouteStop
        from tasks.map.route.record import RouteRecord
        from tasks.map.route.target import RouteTarget
        from tasks.map.world.world import FAILED

        wc = col_mod.WorldCollectibles.__new__(col_mod.WorldCollectibles)
        wc.config = SimpleNamespace(config_name='apc')
        wc.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8), screenshot=lambda: None)
        wc.collected_counts = {cat: 0 for cat in col_mod.ALL_EXPLORE_CATEGORIES}
        wc.is_in_main = lambda: True
        wc.ensure_on_foot = lambda: None
        wc.interact_until_gone = lambda *_a, **_kw: False
        wc.interact_row = lambda *_a, **_kw: None
        wc.nav_fly_allowed = lambda: True
        wc.fly_takeoff = lambda **_kw: True

        # 1. 倚风林地 elevated wumi (198.8, -654.3, y=194.3 above y=175.8 ground):
        # if climb lands 3.5m off at (199.55, -658.60) with zero row, MUST return FAILED (never false DONE!)
        t_wumi = RouteTarget((198.8, -654.3), 'wumi', 300999, 6021230, 100000, height=194.3, region=100001)
        stop_wumi = RouteStop(position=t_wumi.position, kind='wumi', target=t_wumi)
        wc.minimap = SimpleNamespace(position=(199.55, -658.60), plane=100000)
        wc._nudge_goto = lambda *_a, **_kw: False
        wc._goto_fly = lambda *_a, **_kw: ['arrive']
        wc._climb_to_upper_platform = lambda *_a, **_kw: True
        assert wc.collect_wumi(stop_wumi) == FAILED

        # 2. If all 5 wumis in 100001 were marked done minutes ago yet official panel still says 4/5 (open_now==0),
        # reconcile_route_record immediately reopens them instead of waiting 4 hours
        rec = RouteRecord(SimpleNamespace(load=lambda: {}, write=lambda _d: None))
        from tasks.explore.panel import _region_targets_for_category
        for wt in _region_targets_for_category(100000, 100001, 'wumi'):
            rec.done(wt)
        st = RegionExploreStats(plane=100000, region_id=100001, region_cn='倚风林地', percent=75, wumi=(4, 5))
        reopened = reconcile_route_record(rec, [st], reopen_done_min_age=4 * 3600.0)
        assert reopened.get('wumi', 0) == 5

        # 3. pl=62061 (215.181, -292.502, y=161.462) right outside WorldGate_1001409 (x<=215.0) is clear for flight
        wc_live = col_mod.WorldCollectibles('apc', device=wc.device)
        assert wc_live.nav_flight_clear_of_gates(100000, (293.54, -338.08), (215.181, -292.502)) is True


def test_village_map_has_no_panel_and_is_not_clicked():
    # 12-22 18:03: the clicks at the place of the 探索度 button put up 创建标注 on the map of 夏露露村
    from unittest.mock import MagicMock

    from tasks.explore.panel import audit_plane_explore_panel, claim_explore_rewards

    wc = MagicMock()
    assert audit_plane_explore_panel(wc, 200000) == []
    assert claim_explore_rewards(wc, 200000) == 0
    wc.bigmap_plane_set.assert_not_called()
    wc.click_interval.assert_not_called()
    wc.appear_then_click.assert_not_called()
