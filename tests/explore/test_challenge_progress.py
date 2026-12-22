"""Exploration panel and reward tiers answer different questions."""
import time
from types import SimpleNamespace

import pytest

from module.config.config_file import ConfigFile
from module.ocr.ocr import BoxedResult
from tasks.explore.minigames.data import exploration_challenge_targets, minigame_spec, minigame_specs
from tasks.explore.minigames.runner import WorldMinigames
from tasks.explore.minigames.stats import MinigameStats
from tasks.explore.panel import RegionExploreStats, reconcile_route_record
from tasks.explore.region_plan import ExplorePanelStore
from tasks.map.route.record import RouteRecord
from tasks.map.world.world import DONE, FAILED, SKIP


def record(tmp_path):
    return RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))


def test_full_panel_does_not_invent_three_star_claims_or_extra_rewards(tmp_path):
    rec = record(tmp_path)
    for count in (21, 23):
        stats = RegionExploreStats(100000, 100001, '倚风林地', challenge=(count, count))
        reconcile_route_record(rec, [stats])
        assert not rec.entries
    stats = RegionExploreStats(100000, 100001, '倚风林地', challenge=(22, 22))
    reconcile_route_record(rec, [stats])
    for spec in minigame_specs(100000):
        if spec.region == 100001:
            assert rec.available(spec.to_route_target()) == (not spec.counts_for_exploration or spec.is_three_star)


def test_partial_challenge_scan_cannot_shrink_a_plane(tmp_path):
    panel = ExplorePanelStore(ConfigFile('apc', 'explore_panel', folder=str(tmp_path)))
    totals = (22, 20, 26, 25, 34)
    stats = [RegionExploreStats(100000, 100001 + i, str(i), challenge=(total, total))
             for i, total in enumerate(totals)]
    panel.save_plane_stats(100000, stats[:2] + [RegionExploreStats(100000, 100003, '缘岩山地')] + stats[3:])
    assert 'challenge' not in panel.plane_official_totals(100000)
    panel.save_plane_stats(100000, stats)
    assert panel.plane_official_totals(100000)['challenge'] == (127, 127)
    panel.planes['100000']['updated_at'] = 123.0
    panel.save()
    panel.save_plane_stats(100000, [RegionExploreStats(100000, 100003, '缘岩山地', puzzle=(2, 19))])
    assert panel.plane_official_totals(100000)['challenge'] == (127, 127)
    assert panel.plane_updated_at(100000) == 123.0
    assert panel.region_stats(100000, 100003).puzzle == (2, 19)


def test_optional_activities_stay_available_after_panel_types(tmp_path):
    ui = WorldMinigames.__new__(WorldMinigames)
    ui._mg_stats = MinigameStats()
    for _ in range(10):
        ui._mg_stats.record(4, True, time.time())
    calls = []
    ui.sweep_minigame_types = lambda types, **kw: calls.extend(types)
    ui.sweep_easy_to_hard(record=record(tmp_path))
    candidates = {t.spawner for plane in (100000, 101000) for t in exploration_challenge_targets(plane)}
    assert set(calls[:len(candidates)]) == candidates
    assert 4 in calls[len(candidates):]


def _regional_runner(enabled=True):
    ui = WorldMinigames.__new__(WorldMinigames)
    ui.config = SimpleNamespace(config_name='test', WorldExplore=SimpleNamespace(
        ChallengeOnly=enabled, MinigameMode='always',
    ))
    ui._mg_stats = MinigameStats()
    ui.nav_gates_closed = lambda _: []
    ui.nav_condition = lambda _: True
    ui.collectible_flight_enabled = lambda _: True
    return ui


@pytest.mark.parametrize('enabled', [True, False, None])
def test_minigame_scope_filters_targets_and_type_order_together(tmp_path, enabled):
    ui = _regional_runner(enabled)
    rec = record(tmp_path)
    if enabled is None:
        del ui.config.WorldExplore.ChallengeOnly
    expected = [s for s in minigame_specs() if (s.counts_for_exploration if enabled else not s.is_story)]
    calls = []
    ui.sweep_minigame_types = lambda types, **kw: calls.extend(types)
    ui.sweep_easy_to_hard(record=rec)
    ids = {s.id for s in expected}
    if enabled:
        assert len(ids) == 292
        assert len([s for s in expected if s.is_three_star]) == 83
        assert 4 not in calls
    else:
        assert 4 in calls
    actual = [t for pid in (100000, 101000) for t in ui.collectible_targets(
        pid, rec, categories=['minigame'], allow_flight=True)]
    assert {t.ref for t in actual} == ids
    assert {t.spawner for t in actual}.issubset(calls)


def test_regional_scope_filters_a_mixed_request_before_planning(tmp_path):
    ui = _regional_runner()
    ui.nav_fly_has_stamina = True
    rec = record(tmp_path)
    captured = []
    rec.filter = lambda targets: captured.extend(targets) or []
    ui.sweep_minigame_types([4, 17, 41], planes=[101000], record=rec, region_mode='auto')
    assert {t.ref for t in captured} == {20403, 20404, 20405, 20406}
    assert not rec.entries


def test_bonus_and_resting_types_cannot_keep_a_regional_run_alive(tmp_path, monkeypatch):
    ui = _regional_runner()
    rec = record(tmp_path)
    for spec in minigame_specs(101000):
        if spec.counts_for_exploration and spec.id != 20403:
            rec.done(spec.to_route_target())
    stats = MinigameStats()
    monkeypatch.setattr(MinigameStats, 'for_config', lambda _: stats)
    assert ui.has_remaining_targets(rec, [101000], ())
    for _ in range(6):
        stats.record(41, False, time.time())
    assert not ui.has_remaining_targets(rec, [101000], ())
    assert ui.has_remaining_targets(rec, [101000], ('astraxiom',))
    rec.done(minigame_spec(20403).to_route_target())
    assert not ui.has_remaining_targets(rec, [101000], ())
    ui.config.WorldExplore.ChallengeOnly = False
    assert ui.has_remaining_targets(rec, [101000], ())


def scored_board(spec):
    ui = WorldMinigames.__new__(WorldMinigames)
    ui.minimap = SimpleNamespace(position=spec.pos[:2])
    ui.minimap.update = lambda *a, **k: SimpleNamespace(position=ui.minimap.position, similarity=.98, inlier=.8)
    ui.device = SimpleNamespace(image=None)
    ui.loop = lambda **kwargs: range(4)
    ui.interact_rows = lambda _: []
    ui.is_in_main = lambda: True
    ui.appear = lambda *a, **k: False
    ui._mg_is_challenge_hud = ui.is_field_combat = lambda: False
    ui._mg_settle = lambda *_: None
    ui._mg_dismount = lambda: None
    ui.harvest_nearby_chests = lambda **kw: pytest.fail('must not credit an arbitrary field chest')
    ui.chest_count = 0

    def go(_pid, pos, **kw):
        ui.minimap.position = pos[:2]
        return True

    ui._mg_move_to = go
    return ui


@pytest.mark.parametrize('result,opened,expected', [
    (FAILED, 0, []), (SKIP, 0, []), (FAILED, 1, [101000]), (DONE, 1, [101000]),
])
def test_sweep_rechecks_changed_planes_once_even_on_a_partial_reward(tmp_path, monkeypatch, result, opened, expected):
    from tasks.explore import panel
    from tasks.map.route.planner import RouteStop

    spec = minigame_spec(20405)
    target = spec.to_route_target()
    stop = RouteStop(target.position, 'minigame', target=target)
    rec = record(tmp_path)
    ui = scored_board(spec)
    ui.device.screenshot = lambda: None
    ui.is_combo = lambda: False
    ui.is_stop_blocked_by_energy_door = lambda stop: False
    ui._mg_stats = MinigameStats()
    ui._mg_stats_record = ui._mg_diag = lambda *a: None
    reads = []
    monkeypatch.setattr(panel, 'audit_plane_explore_panel', lambda _, plane: reads.append(plane) or [])

    def play(s):
        ui.chest_count += opened
        return result

    def sweep(types, **kwargs):
        if types != [41]:
            return
        assert ui.collect_minigame(stop) == result
        assert ui.collect_minigame(stop) == result
        assert not reads

    ui.solver_for_type = lambda _: play
    ui.sweep_minigame_types = sweep
    ui.sweep_easy_to_hard(record=rec)
    assert reads == expected
    ui.sweep_minigame_types = lambda *a, **k: None
    ui.sweep_easy_to_hard(record=rec)
    assert reads == expected


@pytest.mark.parametrize('result,another_stop,leave,blocked', [
    (FAILED, False, True, False), (SKIP, False, True, False), (DONE, False, False, False),
    (FAILED, True, False, False), (FAILED, False, True, True),
])
def test_sweep_only_leaves_the_last_incomplete_stronghold_before_handoff(tmp_path, monkeypatch, result,
                                                                         another_stop, leave, blocked):
    from assets.explore.asset import MG_STRONGHOLD_TREASURE
    from tasks.explore.minigames import stronghold
    from tasks.map.route.planner import RouteStop

    spec = minigame_spec(20320)
    ui = scored_board(spec)
    ui.field_special_kibo = lambda: None
    ui.is_stop_blocked_by_energy_door = lambda stop: False
    ui._mg_stats = MinigameStats()
    ui._mg_stats_record = ui._mg_diag = lambda *a: None
    ui.solver_for_type = lambda ptype: lambda s: result if ptype == 29 else FAILED
    events = []
    ui.appear = lambda a, **kw: blocked and a == MG_STRONGHOLD_TREASURE
    monkeypatch.setattr(stronghold, 'leave_unfinished', lambda _, s: events.append(s.id) or not blocked)
    ui._refresh_challenge_panels = lambda *a: events.append('panel')

    def sweep(types, **kwargs):
        if types != [29]:
            return
        for s in ([spec, minigame_spec(20405)] if another_stop else [spec]):
            target = s.to_route_target()
            ui.collect_minigame(RouteStop(target.position, 'minigame', target=target))
        assert not events

    ui.sweep_minigame_types = sweep
    rec = record(tmp_path)
    ui.sweep_easy_to_hard(record=rec)
    ui.sweep_minigame_types = lambda *a, **k: None
    ui.sweep_easy_to_hard(record=rec)
    assert events == ([20320] if leave else []) + ['panel'] * (1 if blocked else 2)
    assert not rec.entries


@pytest.mark.parametrize('blocked', ['off', 'overlay', 'combat', 'challenge', 'combo', 'popup', None])
def test_post_sweep_panel_only_reconciles_real_challenge_rows_without_granting_stars(tmp_path, monkeypatch, blocked):
    from tasks.explore import panel

    rec = record(tmp_path)
    ui = scored_board(minigame_spec(20405))
    ui._auto_calibrate_enabled = lambda: blocked != 'off'
    ui.device.screenshot = lambda: None
    ui.is_combo = lambda: blocked == 'combo'
    ui.is_in_main = lambda: blocked != 'overlay'
    ui.is_field_combat = lambda: blocked == 'combat'
    ui._mg_is_challenge_hud = lambda: blocked == 'challenge'
    ui.appear = lambda a: blocked == 'popup'
    calls = []

    def read(_, plane):
        calls.append(plane)
        return [RegionExploreStats(100000, 100001, '倚风林地', challenge=(22, 22), puzzle=(12, 12)),
                RegionExploreStats(100000, 100002, '雾叶密林', challenge=None),
                RegionExploreStats(101000, 101001, '丰饶谷地', challenge=(84, 84))]

    monkeypatch.setattr(panel, 'audit_plane_explore_panel', read)
    ui._refresh_challenge_panels(rec, {100000, 200000})
    assert calls == ([100000] if blocked is None else [])
    persisted = record(tmp_path)
    expected = {s.to_route_target().key for s in minigame_specs(100000)
                if s.region == 100001 and s.counts_for_exploration and not s.is_three_star}
    assert expected
    assert set(persisted.entries) == (expected if blocked is None else set())


@pytest.mark.parametrize('received, expected', [
    ((False, True, True), FAILED), ((True, False, False), DONE), ((True, True, True), DONE),
])
def test_three_star_credit_needs_gold_not_any_reward(received, expected):
    spec = minigame_spec(20275)
    ui = scored_board(spec)
    results = iter(received)
    ui.interact_until_gone = lambda *a, **k: next(results)
    assert ui._mg_claim_all_rewards(spec, require_chest=True) == expected
    assert ui.chest_count == sum(received)


def test_stacked_rows_only_count_distinct_stable_nearby_chests():
    from tasks.explore.minigames.rewards import _cluster_size

    ui = scored_board(minigame_spec(20357))
    positions = [(0., 0.), (2.3, 0.), (4.4, 0.)]
    ui.interact_rows = lambda _: [SimpleNamespace(center=(825, y)) for y in (344, 397)]
    assert _cluster_size(ui, positions, (0., 0.)) == 2
    assert _cluster_size(ui, positions, (-1.5, 0.)) == 1
    ui.interact_rows = lambda _: [SimpleNamespace(center=(825, y)) for y in (344, 347)]
    assert _cluster_size(ui, positions, (0., 0.)) == 1


def test_music_gold_uses_start_of_third_interval_and_a_settled_position():
    from tasks.explore.minigames.rewards import open_reward

    spec = minigame_spec(20357)
    assert spec.target_3star_score == 5000
    ui = scored_board(spec)
    ui.interact_until_gone = lambda *a, **kw: pytest.fail('lower chest still in interaction range')
    ui.minimap.update = lambda *a, **k: SimpleNamespace(position=(378.26, -166.37), similarity=.98, inlier=.8)
    assert not open_reward(ui, spec, 'chest_2')


def test_scored_rejects_missing_reward_data_and_unreached_finish():
    spec = minigame_spec(10039)
    ui = scored_board(spec)
    ui.interact_until_gone = lambda *a, **k: pytest.fail('no confirmed finish')
    assert ui._mg_claim_all_rewards(spec) == FAILED
    assert ui._mg_claim_all_rewards(minigame_spec(62071)) == SKIP
    ui._mg_is_challenge_hud = lambda: True
    assert ui._mg_claim_all_rewards(minigame_spec(20275)) == FAILED


def test_music_exit_requires_both_pause_controls_and_never_blindly_confirms():
    from tasks.explore.minigames import runner

    ui = WorldMinigames.__new__(WorldMinigames)
    visible = {runner.MG_MUSIC_BLUE, runner.MG_MUSIC_PINK}
    tapped = []

    def pause():
        visible.clear()
        visible.update([runner.MG_MUSIC_RESUME, runner.MG_MUSIC_END])

    ui.device = SimpleNamespace(key_back=pause)
    ui.appear = lambda a: a in visible
    ui.appear_then_click = lambda a: a in visible and (tapped.append(a) or True)
    ui._mg_settle = lambda *_: None
    ui.is_in_main = lambda: False
    assert ui._mg_music_end()
    visible.add(runner.POPUP_CONFIRM)
    assert not ui._mg_music_end()
    visible.clear()
    visible.add(runner.MG_MUSIC_END)
    assert not ui._mg_music_end()
    assert tapped == [runner.MG_MUSIC_END]


def test_pl20275_requires_both_medals_and_start_button_before_entering(monkeypatch):
    import numpy as np
    from tasks.explore.minigames import runner

    ui = WorldMinigames.__new__(WorldMinigames)
    ui.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8))
    ui.is_in_main = lambda: False
    matches = {runner.MG_DRAWER_GOLD, runner.MG_DRAWER_START}
    ui.appear = lambda a: a in matches
    clicked = []
    ui.appear_then_click = lambda a, **kw: clicked.append(a) or True
    monkeypatch.setattr(runner.OCR_MINIGAME_REWARD, 'ocr_single_line', lambda _: '奖国条件')
    monkeypatch.setattr(runner.OCR_MINIGAME_START, 'ocr_single_line', lambda _: '开始')
    assert not ui._mg_try_start_intro_drawer()
    matches.add(runner.MG_DRAWER_SILVER)
    assert ui._mg_try_start_intro_drawer()
    matches.add(runner.POPUP_CONFIRM)
    assert not ui._mg_try_start_intro_drawer()
    assert clicked == [runner.MG_DRAWER_START]


def test_slow_panel_ocr_never_double_advances_from_a_stale_frame(monkeypatch):
    from tasks.explore import panel

    names = ('倚风林地', '雾叶密林', '缘岩山地', '狼嚎平原', '迹影崖谷')
    pairs = ((15, 22), (9, 20), (10, 26), (14, 25), (9, 34))
    titles = iter([name for name in names for _ in range(3)])
    clicks = []
    readings = []
    ui = SimpleNamespace(
        device=SimpleNamespace(image=object(), click=clicks.append),
        loop=lambda **kw: range(14), interval_reset=lambda *_: None,
        click_interval=lambda *a, **k: pytest.fail('must not retap a frame captured before the retry timer'),
        close_overlay_to_main=lambda **kw: True, ui_goto_main=lambda: None,
    )

    def read(_image, pid, *, title):
        readings.append(title)
        i = names.index(title)
        return RegionExploreStats(pid, 100001 + i, title, challenge=pairs[i], wumi=(1, 1),
                                  puzzle=(3, 3), astraxiom=(4, 4), facilities=(2, 2))

    monkeypatch.setattr(panel, '_open_explore_panel_from_bigmap', lambda *args: True)
    monkeypatch.setattr(panel.OCR_EXPLORE_REGION_TITLE, 'ocr_single_line', lambda _: next(titles))
    monkeypatch.setattr(panel, 'read_explore_region_panel', read)
    monkeypatch.setattr(panel.Timer, 'reached', lambda self: False)
    result = panel.audit_plane_explore_panel(ui, 100000)
    assert [st.challenge for st in result] == list(pairs)
    assert readings == [name for name in names for _ in range(2)]
    assert clicks == [panel.EXPLORE_REGION_NEXT] * 4


def test_partial_challenge_panel_never_clears_the_retry_delay(tmp_path):
    rec = record(tmp_path)
    targets = [t for t in exploration_challenge_targets(100000) if t.region == 100001]
    rec.done(targets[0])
    rec.failed(targets[1], reached=True)
    rec.skipped(targets[2])
    before = dict(rec.entries)
    stats = RegionExploreStats(100000, 100001, '倚风林地', challenge=(1, 22))
    assert not reconcile_route_record(rec, [stats])
    assert rec.entries == before
    # In a genuine contradiction, only stale completions can account for the difference.
    contradicted = RegionExploreStats(100000, 100001, '倚风林地', challenge=(0, 22))
    assert reconcile_route_record(rec, [contradicted]) == {'minigame': 1}
    assert rec.available(targets[0])
    assert not rec.available(targets[1]) and not rec.available(targets[2])


def test_scenic_prompt_vanishing_in_world_is_not_a_viewfinder(monkeypatch):
    from tasks.explore.minigames import runner

    ui = WorldMinigames.__new__(WorldMinigames)
    taps = []
    ui.device = SimpleNamespace(image=None, click=taps.append, stuck_record_add=lambda *a: None)
    ui.loop = lambda **kwargs: range(5)
    ui.is_in_main = lambda: True
    ui._t21_is_viewfinder_open = lambda: False
    ui.interact_row = lambda *_: None
    monkeypatch.setattr(runner, 'find_safe_interact_row', lambda *a, **k: None if taps else ('寻觅潜影', 'start'))
    monkeypatch.setattr(runner.Timer, 'reached', lambda self: True)
    assert ui._t21_wait_and_trigger(minigame_spec(20247), ('寻觅潜影',)) is None
    assert taps == ['start']


def test_standing_tower_cannot_match_the_build_action(monkeypatch):
    from tasks.explore.minigames import runner

    def read(labels):
        rows = [SimpleNamespace(ocr_text=name, button=name) for name in labels]
        monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', lambda image: rows)
        return runner.find_safe_interact_row(None, keywords=('祖赞卡',))

    assert read(['拆除祖赞卡之梯']) is None
    assert read(['拆除祖赞卡之梯', '搭建祖赞卡之梯']) == ('搭建祖赞卡之梯', '搭建祖赞卡之梯')


def test_pl20278_three_visible_chests_allow_a_swallowed_second_tap(monkeypatch):
    spec = minigame_spec(20278)
    ui = scored_board(spec)
    ui.minimap.update = lambda *a, **k: SimpleNamespace(position=(50.01, 793.02), similarity=.97, inlier=.60)
    counts = iter([3, 3, 3, 3, 2, 2, 2, 2, 1, 1, 0, 0])
    ui.loop = lambda **kwargs: range(20)
    ui.interact_rows = lambda _: [
        SimpleNamespace(center=(810, y), button='chest') for y in (315, 364, 412)[:next(counts)]
    ]
    clicks = []
    ui.device.click = clicks.append
    ui.interact_until_gone = lambda *a, **kw: pytest.fail('must verify each stacked reward separately')
    from tasks.explore.minigames import rewards

    monkeypatch.setattr(rewards.Timer, 'reached', lambda self: True)
    assert ui._mg_claim_all_rewards(spec, require_chest=True) == DONE
    assert clicks == ['chest'] * 4
    assert ui.chest_count == 3


def test_pl20278_losing_all_three_rows_after_one_tap_cannot_credit_gold():
    from tasks.explore.minigames.rewards import _collect_cluster

    ui = scored_board(minigame_spec(20278))
    counts = iter([3, 3, 0, 0])
    ui.interact_rows = lambda _: [
        SimpleNamespace(center=(810, y), button='chest') for y in (315, 364, 412)[:next(counts)]
    ]
    clicks = []
    ui.device.click = clicks.append
    assert not _collect_cluster(ui, 3, ui.minimap.position)
    assert clicks == ['chest'] and ui.chest_count == 0


@pytest.mark.parametrize('labels, success', [
    (['搭建祖赞卡之梯', '搭建祖赞卡之梯'], True),
    (['拆除祖赞卡之梯', '拆除祖赞卡之梯'], False),
    (['搭建祖赞卡之梯', '', '搭建祖赞卡之梯'], False),
    (['确认搭建祖赞卡之梯', '确认搭建祖赞卡之梯'], False),
])
def test_pl10220_matches_build_twice_before_clicking(monkeypatch, labels, success):
    from tasks.explore.minigames import runner

    spec = minigame_spec(10220)
    ui = scored_board(spec)
    clicks = []
    ui.device.click = clicks.append
    ui.appear = lambda *a: False
    ui.loop = lambda **kwargs: range(len(labels))
    fix = SimpleNamespace(position=spec.pos[:2], plane=spec.plane, local=True)
    ui.minimap = SimpleNamespace(position=spec.pos[:2], plane=spec.plane, update=lambda *a, **k: fix)
    ui.is_flying = ui.is_mounted = ui.is_field_combat = ui.is_auto_fighting = ui.is_combo = lambda: False
    ui.field_special_kibo = lambda: None
    ui._has_nav_context = lambda: False
    ui.nav_gate_at = lambda *a: None
    ui.nav_flight_clear_of_gates = lambda *a: False
    ui._mg_face_nearby = lambda *a: None
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda image: [])
    text = iter(labels)
    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', lambda image: [
        BoxedResult((789, 351, 960, 377), next(text, ''), .97)])
    assert ui._t16_start(spec, spec.pos) is success
    assert len(clicks) == int(success)


def test_misty_forest_one_discrepancy_keeps_confirmed_music_and_other_clears(tmp_path):
    rec = record(tmp_path)
    ids = [20220, 20205, 20261, 20262, 20265, 20410, 20357, 20245, 20259, 20320, 20083]
    targets = [minigame_spec(i).to_route_target() for i in ids]
    for i, t in enumerate(targets):
        rec.done(t, now=1000 + i)
    stats = RegionExploreStats(101000, 101003, '迷迹森林', challenge=(10, 33))
    assert not reconcile_route_record(rec, [stats], panel_updated_at={101000: 1002})
    assert len(rec.entries) == 11
    assert reconcile_route_record(rec, [stats], panel_updated_at={101000: 1050}) == {'minigame': 1}
    assert [t.ref for t in targets if rec.available(t)] == [20259]
    assert not reconcile_route_record(rec, [stats])


def test_pl20275_claim_modal_cannot_hide_the_final_row(monkeypatch):
    from tasks.explore.minigames import rewards

    ui = scored_board(minigame_spec(20275))
    clicks = []
    ui.device.click = clicks.append
    ui.appear = lambda asset: asset == rewards.GET_REWARD and ui.device.image == 'reward'
    ui.appear_then_click = lambda *a, **k: clicks.append('dismiss')
    ui.is_in_main = lambda: ui.device.image != 'reward'
    ui.interact_rows = lambda _: [
        SimpleNamespace(center=(810, y), button='open') for y in (320, 365, 415)[:ui.device.image]
    ]

    def loop(**kwargs):
        for frame in [3, 3, 2, 2, 1, 1, 0, 'reward', 1, 1, 0, 0]:
            ui.device.image = frame
            yield None

    ui.loop = loop
    monkeypatch.setattr(rewards.Timer, 'reached', lambda self: True)
    assert rewards._collect_cluster(ui, 3, ui.minimap.position)
    assert clicks == ['open', 'open', 'open', 'dismiss', 'open']
    assert ui.chest_count == 3


def test_pl20213_two_rows_at_lid_are_collected_without_inventing_gold():
    from tasks.explore.minigames.rewards import open_reward

    spec = minigame_spec(20213)
    ui = scored_board(spec)
    ui._mg_move_to = lambda *a, **k: False
    ui.minimap.position = (156.15, 717.49)
    counts = iter([2, 2, 2, 2, 1, 1, 0, 0])
    ui.loop = lambda **kwargs: range(12)
    ui.interact_rows = lambda _: [
        SimpleNamespace(center=(810, y), button='open') for y in (335, 385)[:next(counts)]
    ]
    clicks = []
    ui.device.click = clicks.append
    positions = [spec.object_world_pos(o) for o in spec.objects_by_tag('chest_0', 'chest_1', 'chest_2')]
    assert not open_reward(ui, spec, 'chest_2', cluster=positions)
    assert clicks == ['open', 'open']
    assert ui.chest_count == 2


def test_pl20404_waits_out_transition_before_reward_popup(monkeypatch):
    from tasks.explore.minigames import rewards

    ui = scored_board(minigame_spec(20404))
    clicks = []
    ui.device.click = clicks.append
    ui.appear = lambda a: a == rewards.GET_REWARD and ui.device.image == 'reward'
    ui.appear_then_click = lambda *a, **k: clicks.append('dismiss')
    ui.is_in_main = lambda: isinstance(ui.device.image, int)
    ui.interact_rows = lambda _: [
        SimpleNamespace(center=(810, y), button='open') for y in (335, 385)[:ui.device.image]
    ]

    def loop(**kwargs):
        for frame in [2, 2, 1, 1, 'fading', 'reward', 'closing', 1, 1, 0, 0]:
            ui.device.image = frame
            yield None

    ui.loop = loop
    monkeypatch.setattr(rewards.Timer, 'reached', lambda self: True)
    assert rewards._collect_cluster(ui, 2, ui.minimap.position)
    assert clicks == ['open', 'open', 'dismiss', 'open']
    assert ui.chest_count == 2


@pytest.mark.parametrize('positions, expected', [
    ([(-156.71, 658.66), (-156.72, 658.65)], (-156.72, 658.65)),
    ([None, None], None),
    ([(-156.71, 658.66), (-147.0, 658.65)], None),
    ([(-90., 650.), (-90., 650.)], None),
])
def test_pl20102_stage_is_only_a_prior_after_song(positions, expected):
    from unittest.mock import Mock
    from tasks.explore.minigames.rewards import _music_finish_position

    spec = minigame_spec(20102)
    ui = scored_board(spec)
    ui.loop = lambda **kwargs: range(len(positions))
    ui.minimap.set_plane = Mock()
    ui.minimap.update = Mock(side_effect=[
        SimpleNamespace(position=p, local=True, similarity=.969, inlier=.47) for p in positions])
    assert _music_finish_position(ui, spec) == expected
    assert ui.minimap.set_plane.call_args_list[0].kwargs['position'] == (-157.54, 658.394)
    assert ui.minimap.set_plane.call_count == (1 if expected else 2)


@pytest.mark.parametrize('point, local, rows, expected', [
    ((-140.98, 663.3), True, 1, True),
    ((-140.98, 661.2), True, 1, False),
    ((-140.98, 663.3), False, 1, False),
    ((-140.98, 663.3), True, 2, False),
])
def test_pl20102_turns_back_to_a_single_gold_row(point, local, rows, expected):
    from unittest.mock import Mock
    from tasks.explore.minigames.rewards import _face_isolated_chest

    spec = minigame_spec(20102)
    ui = scored_board(spec)
    ui.minimap.update = lambda *a, **k: SimpleNamespace(position=point, similarity=.95, inlier=.8, local=local)
    ui.camera_set = Mock()
    ui._mg_face_nearby = Mock()
    ui.interact_rows = lambda _: [object()] * rows
    ui.interact_until_gone = Mock(return_value=True)
    pos = spec.object_world_pos(spec.objects_by_tag('chest_2')[0])
    others = [spec.object_world_pos(o)[:2] for o in spec.objects_by_tag('chest_1', 'chest_0')]
    assert _face_isolated_chest(ui, pos, others) is expected
    assert ui.interact_until_gone.call_count == int(expected)


def test_pl62067_gold_recovery_rechecks_after_short_step(monkeypatch):
    from unittest.mock import Mock
    from tasks.explore.minigames.rewards import _face_isolated_chest
    from tasks.map.control import joystick

    spec = minigame_spec(62067)
    ui = scored_board(spec)
    positions = iter([(163.5, 1355.2)] * 2 + [(162.9, 1355.25)] * 2)
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=next(positions), similarity=.95, inlier=.8, local=True, camera=262)
    ui.camera_set = Mock()
    ui.interact_rows = lambda _: [object()]
    ui.interact_until_gone = Mock(return_value=True)
    pulse = Mock()
    monkeypatch.setattr(joystick, 'walk_pulse', pulse)
    pos = spec.object_world_pos(spec.objects_by_tag('chest_2')[0])
    others = [spec.object_world_pos(o)[:2] for o in spec.objects_by_tag('chest_1', 'chest_0')]
    assert _face_isolated_chest(ui, pos, others)
    pulse.assert_called_once()
    assert pulse.call_args.args[2] == 280
    ui.interact_until_gone.assert_called_once()


def test_pl62072_revisit_silver_from_the_stage_side(monkeypatch):
    import math

    from tasks.explore.minigames import rewards

    spec = minigame_spec(62072)
    ui = scored_board(spec)
    side = rewards.music_chest_side(spec, 'chest_1')
    pos = spec.object_world_pos(spec.objects_by_tag('chest_1')[0])
    assert math.dist(side[:2], pos[:2]) == pytest.approx(1.35)
    assert math.dist(side[:2], spec.pos[:2]) < math.dist(pos[:2], spec.pos[:2])
    seen = []

    def face(ui, at, others):
        assert at == pos and ui.minimap.position == side[:2]
        assert len(others) == 2 and all(math.dist(side[:2], other) >= 2.8 for other in others)
        seen.append(at)
        return True

    monkeypatch.setattr(rewards, '_face_isolated_chest', face)
    assert not rewards.open_music_remainder(ui, spec, 'chest_2')
    assert not rewards.open_music_remainder(ui, minigame_spec(20275), 'chest_1')
    assert rewards.open_music_remainder(ui, spec, 'chest_1')
    ui.is_field_combat = lambda: True
    assert not rewards.open_music_remainder(ui, spec, 'chest_1')
    assert ui.chest_count == 1 and seen == [pos]


@pytest.mark.parametrize('pl,kind,checked,expected', [
    (11007, 'escort', 11007, DONE), (11007, 'escort', 11011, FAILED), (11007, 'escort', None, FAILED),
    (10039, 'escort', 10039, FAILED), (20120, 'camp', 20120, DONE), (20120, 'camp', None, FAILED),
    (20120, 'escort', 20120, FAILED), (11007, 'camp', 11007, FAILED), (20066, 'camp', 20066, DONE),
])
def test_tent_tick_only_certifies_the_current_unscored_camp_or_rescue(pl, kind, checked, expected):
    from tasks.map.route.planner import RouteStop

    spec = minigame_spec(pl)
    target = spec.to_route_target()
    stop = RouteStop(position=target.position, kind='minigame', target=target)
    ui = scored_board(spec)
    ui._mg_checked_escort = pl
    ui._mg_checked_camp = pl
    ui.mg_rest_enabled = False
    ui.field_special_kibo = lambda: None
    ui.is_stop_blocked_by_energy_door = lambda stop: False
    ui._mg_stats_record = ui._mg_diag = lambda *a: None
    ui._verify_minimap_icon_cleared = lambda stop: False

    def run(_):
        assert ui._mg_checked_escort is None and ui._mg_checked_camp is None
        setattr(ui, '_mg_checked_' + kind, checked)
        return DONE

    ui.solver_for_type = lambda _: run
    assert ui.collect_minigame(stop) == expected


@pytest.mark.parametrize('pl', [10200, 10219, 62067, 20278, 20404, 10101, 12036, 20268])
def test_three_star_result_survives_reload_without_replaying_or_inventing_a_chest(tmp_path, pl):
    from tasks.explore.minigames.rewards import collect_result, has_pending_gold
    from tasks.map.route.planner import RouteStop

    spec = minigame_spec(pl)
    target = spec.to_route_target()
    stop = RouteStop(position=target.position, kind='minigame', target=target)
    ui = scored_board(spec)
    ui._active_route_record = rec = record(tmp_path)
    ui._mg_claim_all_rewards = lambda *a, **k: FAILED
    if spec.type == 14:
        from tasks.explore.minigames.rewards import remember_gold

        # A T14 altar records gold only once the parent's 获取 finished the challenge (altar() passes finished=True);
        # a flag without that mark is from before the finish and may be dropped (test_t14_stale_gold_flag_*).
        remember_gold(ui, spec, finished=True)
    assert collect_result(ui, spec, gold=True) == FAILED
    assert has_pending_gold(ui, spec)
    assert not has_pending_gold(ui, minigame_spec(12038))
    rec.failed(target, reached=True)
    rec.skipped(target)
    rec.save()
    ui._active_route_record = rec = record(tmp_path)
    ui.mg_rest_enabled = False
    ui.field_special_kibo = lambda: None
    ui._mg_stats_record = lambda *a: None
    ui.solver_for_type = lambda _: lambda s: pytest.fail('must resume at reward site')
    ui.is_stop_blocked_by_energy_door = lambda stop: False
    assert ui.collect_minigame(stop) == FAILED

    def open_gold(spec, require_chest):
        ui.chest_count += 1
        return DONE

    ui._mg_claim_all_rewards = open_gold
    assert ui.collect_minigame(stop) == DONE
    rec.done(target)
    assert 'rewards' not in rec.entries[target.key]
    assert not has_pending_gold(ui, spec)


def test_t14_stale_gold_flag_without_the_finish_mark_is_dropped_and_replayed(tmp_path):
    """12-16 12:09 PL12062: an older order wrote gold before the parent's 获取; the challenge was abandoned."""
    from tasks.explore.minigames.rewards import collect_result, has_pending_gold
    from tasks.map.route.planner import RouteStop

    spec = minigame_spec(10200)
    target = spec.to_route_target()
    stop = RouteStop(position=target.position, kind='minigame', target=target)
    ui = scored_board(spec)
    ui._active_route_record = rec = record(tmp_path)
    ui._mg_claim_all_rewards = lambda *a, **k: FAILED
    assert collect_result(ui, spec, gold=True) == FAILED
    assert has_pending_gold(ui, spec)
    rec.failed(target, reached=True)
    rec.save()
    ui._active_route_record = record(tmp_path)
    ui.mg_rest_enabled = False
    ui.field_special_kibo = lambda: None
    ui._mg_stats_record = lambda *a: None
    replayed = []
    ui.solver_for_type = lambda _: lambda s: replayed.append(s.id) or FAILED
    ui.is_stop_blocked_by_energy_door = lambda stop: False
    assert ui.collect_minigame(stop) == FAILED
    assert replayed == [10200]
    assert not has_pending_gold(ui, spec)


@pytest.mark.parametrize('pl', [10106, 20011, 10039, 10107])
def test_distant_finish_does_not_skip_the_course_on_reentry(tmp_path, pl):
    from tasks.explore.minigames.rewards import collect_result, has_pending_gold

    spec = minigame_spec(pl)
    ui = scored_board(spec)
    ui._active_route_record = rec = record(tmp_path)
    ui._mg_claim_all_rewards = lambda *a, **k: FAILED
    assert collect_result(ui, spec, gold=True) == FAILED
    assert not has_pending_gold(ui, spec)
    assert not rec.entries


def test_one_bronze_then_two_remaining_rows_need_a_verified_high_score(tmp_path):
    from tasks.explore.minigames.rewards import collect_result, has_pending_gold

    spec = minigame_spec(20213)
    ui = scored_board(spec)
    ui._active_route_record = rec = record(tmp_path)
    visits = iter([(1, DONE), (0, FAILED), (2, FAILED)])

    def claim(spec, require_chest):
        opened, result = next(visits)
        ui.chest_count += opened
        return result

    ui._mg_claim_all_rewards = claim
    assert collect_result(ui, spec, gold=False) == FAILED
    assert not has_pending_gold(ui, spec)
    rec.failed(spec.to_route_target(), reached=True)
    assert collect_result(ui, spec, gold=True) == FAILED
    assert has_pending_gold(ui, spec)
    assert collect_result(ui, spec, gold=True) == DONE
    assert ui.chest_count == 3


def test_unreadable_score_does_not_create_pending_rewards(tmp_path):
    from tasks.explore.minigames.rewards import collect_result

    spec = minigame_spec(62072)
    ui = scored_board(spec)
    ui._active_route_record = rec = record(tmp_path)
    ui._mg_claim_all_rewards = lambda *a, **k: DONE
    assert collect_result(ui, spec, gold=False, verified=False) == FAILED
    assert rec.entries == {}


def test_full_altar_repairs_survive_a_failed_walk_back_from_the_final_pillar(tmp_path):
    from tasks.explore.minigames.rewards import has_pending_gold, remember_gold

    spec = minigame_spec(10200)
    ui = scored_board(spec)
    ui._active_route_record = rec = record(tmp_path)
    remember_gold(ui, spec)
    assert has_pending_gold(ui, spec)
    rec.failed(spec.to_route_target(), reached=True)
    rec.save()
    ui._active_route_record = record(tmp_path)
    assert has_pending_gold(ui, spec)
    assert rec.entries[spec.to_route_target().key]['status'] == 'failed'
    assert not has_pending_gold(ui, minigame_spec(10199))
    assert ui.chest_count == 0
