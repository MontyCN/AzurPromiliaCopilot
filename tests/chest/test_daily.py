"""Issue #28: daily chest routing is independent of one-time exploration progress."""
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from alasio.base.timer import Timer
from alasio.testing.screenshot import image

from module.config.config_file import ConfigFile
from tasks.chest.chest import Chest
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.reset import reset_regions_in_record
from tasks.map.route.extra import boss_targets, chest_fill, chest_group, reborn_chest_targets
from tasks.map.route.planner import RouteStop
from tasks.map.route.record import RouteRecord, next_daily_reset, server_day
from tasks.map.route.target import select_targets
from tasks.map.world.world import DONE, FAILED, SKIP


@pytest.fixture
def record(tmp_path):
    return RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))


def test_daily_points_use_map_regions_instead_of_spawn_group_numbers():
    from collections import Counter

    assert Counter(t.region for t in reborn_chest_targets(100000)) == {
        100001: 10, 100002: 9, 100003: 10, 100004: 10, 100005: 7,
    }
    assert Counter(t.region for t in reborn_chest_targets(101000)) == {
        101001: 19, 101002: 14, 101003: 10, 101004: 5,
    }
    assert [t.region for t in reborn_chest_targets(200000)] == [0, 0, 0]


def test_empty_spot_and_opened_spot_wait_for_same_reset_but_only_opened_counts(record):
    a, b = reborn_chest_targets(100000)[:2]
    reset = next_daily_reset(1797092305)
    record.done(a, now=reset - 2)
    record.skipped(b, now=reset - 2)
    assert record.summary([a, b], now=reset - 1)['known'] == 1
    assert record.filter([a, b], now=reset - 1) == []
    assert record.filter([a, b], now=reset) == [a, b]


def test_ambiguous_prompt_at_a_daily_spot_does_not_make_it_unreachable(record):
    spot = reborn_chest_targets(100000)[1]
    reset = next_daily_reset(1797092305)
    record.failed(spot, now=reset - 86460, reached=False)
    record.failed(spot, now=reset - 60, reached=True)
    assert record.entries[spot.key]['status'] == 'failed'
    assert record.available(spot, now=reset)


def test_explicit_daily_reset_preserves_fixed_chests_and_other_regions(record):
    daily = reborn_chest_targets(100000)
    static = next(t for t in select_targets(100000, categories=['chest']) if t.region == 100004)
    for t in daily + [static]:
        record.done(t)
    reset_regions_in_record(record, ['MapRegion_100004'], scope='daily_chest')
    assert set(record.filter(daily + [static])) == {t for t in daily if t.region == 100004}


@image('base/world_day.webp')
def test_daily_targets_are_exclusive_and_respect_gates_and_filters(main: Chest, record):
    assert not main.config.Chest.DailyOnly
    main.config.Chest.DailyOnly = True
    record.done(boss_targets(100000)[0])
    daily = [t for t in reborn_chest_targets(100000) if t.region == 100004]
    main.nav_gates_closed = lambda _: [SimpleNamespace(covers=lambda x, z: (x, z) == daily[0].position)]
    main.world_teleports = lambda _: []
    record.done(daily[1])
    main._onetime_candidates = Mock(side_effect=AssertionError)
    for mode in ('custom', 'auto'):
        actual = main.chest_targets(100000, record, allow_flight=True, region_mode=mode, regions=['MapRegion_100004'])
        assert actual == daily[2:]
    assert not main.chest_targets(100000, record, allow_flight=True, region_mode='custom', regions=[])
    assert not main.chest_targets(101000, record, allow_flight=True, region_mode='custom', regions=['MapRegion_100004'])


@image('base/world_day.webp')
def test_daily_only_skips_guarded_pass_even_on_full_sweep(main: Chest, record):
    main.config.Chest.DailyOnly = True
    main.chest_plane_guarded = Mock(side_effect=AssertionError)
    main.chest_targets = lambda *a, **kw: []
    main.chest_plane(100000, record, need=999999, limit=Timer(600).start())
    main.chest_plane_guarded.assert_not_called()


@image('base/world_day.webp')
def test_daily_only_run_resumes_despite_weekly_and_panel_progress(main: Chest, record, monkeypatch):
    cfg = main.config.Chest
    cfg.DailyOnly = True
    cfg.AllOneTime = False
    cfg.WeeklyTarget = 1
    cfg.RegionMode = 'custom'
    cfg.Regions = ('MapRegion_100004',)
    fixed = [t for t in select_targets(100000, categories=['chest']) if t.region == 100004]
    for t in fixed:
        record.done(t)
    monkeypatch.setattr(RouteRecord, 'for_config', classmethod(lambda cls, name: record))
    monkeypatch.setattr('tasks.explore.panel.reconcile_from_panel_store', Mock(side_effect=AssertionError))
    main.chest_weekly_progress = main.has_remaining_onetime_chests = Mock(side_effect=AssertionError)
    main.world_teleports_load = lambda: {}
    main.world_teleports_save = main.ui_goto_main = main.config.task_call = Mock()
    main.bigmap_plane_set = Mock(return_value=True)
    main.config.task_delay = Mock()
    main.nav_gates_closed = lambda _: []
    daily = [t for t in reborn_chest_targets(100000) if t.region == 100004]

    def sweep(plane, rec, need, limit):
        assert plane == 100000 and need >= len(daily) and not main.WORLD_CHESTS
        rec.done(daily[0])
        main.chest_count += 1

    main.chest_plane = sweep
    main.run()
    assert main.WORLD_CHESTS
    main.config.task_delay.assert_called_once()
    assert set(main.config.task_delay.call_args.kwargs) == {'target'}, 'still due, the next turn'
    for t in daily[1:]:
        record.skipped(t)
    main.run()
    main.bigmap_plane_set.assert_called_once_with(100000)
    main.config.task_delay.assert_called_with(server_update=True)
    assert not record.filter(fixed)

    # A point checked before 04:00 became available while the last empty spot was checked.
    # No time-limit signal and no opening this run, but it is already a new server day.
    record.entries.pop(daily[0].key)
    monkeypatch.setattr('tasks.chest.chest.next_daily_reset', lambda now: now)
    main.chest_plane = Mock()
    main.run()
    assert main.chest_count == 0
    assert set(main.config.task_delay.call_args.kwargs) == {'target'}


@image('base/world_day.webp')
def test_daily_cooldowns_ignore_fixed_chests(main: Chest, record):
    main.config.Chest.DailyOnly = True
    main.config.Chest.RegionMode = 'custom'
    main.config.Chest.Regions = ('MapRegion_100004',)
    main.nav_gates_closed = lambda _: []
    now = next_daily_reset(1797092305) - 7200
    fixed = next(t for t in select_targets(100000, categories=['chest']) if t.region == 100004)
    record.failed(fixed, now=now)
    assert main.next_cooldown_chest_minutes(record, now=now) == 0
    record.failed(reborn_chest_targets(100000)[0], now=now)
    assert main.next_cooldown_chest_minutes(record, now=now) == 30


@pytest.mark.parametrize('idx,rows,moved,expected', [
    (0, 1, False, DONE), (0, 0, False, SKIP), (0, 2, False, FAILED),
    (1, 1, False, FAILED), (1, 1, True, DONE),
])
def test_daily_stop_requires_an_isolated_prompt(idx, rows, moved, expected, monkeypatch):
    target = reborn_chest_targets(100000)[idx]
    ui = Chest.__new__(Chest)
    ui.ensure_on_foot = ui.is_in_main = lambda: True
    ui.is_field_combat = lambda: False
    ui.is_stop_blocked_by_energy_door = lambda stop: False
    ui.loop = lambda **kw: range(6)
    ui.appear = ui.appear_then_click = lambda *a, **kw: False
    ui.device = SimpleNamespace(image=None, click=Mock())
    fix = SimpleNamespace(local=True, plane=target.plane, position=target.position, similarity=.98, inlier=.8)
    ui.goto_no_chest_detour = Mock(side_effect=lambda wp: moved and setattr(fix, 'position', wp.position))
    ui.minimap = SimpleNamespace(update=lambda *a, **kw: fix)
    row = SimpleNamespace(center=(830, 360), button='box')
    ui.interact_rows = lambda _: [] if ui.device.click.called else [row] * rows
    ui.harvest_nearby_chests = ui.field_fight = Mock(side_effect=AssertionError)
    monkeypatch.setattr(Timer, 'reached', lambda self: True)
    monkeypatch.setattr('tasks.chest.chest.chest_indicators', lambda _: [])
    stop = RouteStop(position=target.position, kind='chest', target=target)
    assert ui._daily_stop(stop) == expected
    assert ui.device.click.call_count == ui.chest_count == int(expected == DONE)
    assert ui.goto_no_chest_detour.call_count == idx


@pytest.mark.parametrize('comes_back,expected', [(True, DONE), (False, FAILED)])
def test_ran_past_a_daily_spot(comes_back, expected, monkeypatch):
    # 12-24 08:09 at (72.8, 796.1): arrived in passing 1.4 m off, she came to rest 3.4 m off and waited there
    target = reborn_chest_targets(100000)[0]
    x, z = target.position
    ui = Chest.__new__(Chest)
    ui.ensure_on_foot = ui.is_in_main = lambda: True
    ui.is_field_combat = lambda: False
    ui.is_stop_blocked_by_energy_door = lambda stop: False
    ui.loop = lambda **kw: range(20)
    ui.appear = ui.appear_then_click = lambda *a, **kw: False
    ui.device = SimpleNamespace(image=None, click=Mock())
    # Still running on the first two looks: no walk back before she stands
    track = [(x, z + 1.4), (x, z + 2.6), (x, z + 3.4)]
    fix = SimpleNamespace(local=True, plane=target.plane, position=track[0], similarity=.98, inlier=.8)

    def update(*a, **kw):
        if track:
            fix.position = track.pop(0)
        return fix

    def back(wp):
        assert not track
        if comes_back:
            fix.position = wp.position

    ui.goto_no_chest_detour = Mock(side_effect=back)
    ui.minimap = SimpleNamespace(update=update)
    row = SimpleNamespace(center=(830, 360), button='box')
    at_spot = lambda: fix.position == target.position  # noqa: E731
    ui.interact_rows = lambda _: [row] if at_spot() and not ui.device.click.called else []
    monkeypatch.setattr(Timer, 'reached', lambda self: ui.device.click.called)
    monkeypatch.setattr('tasks.chest.chest.chest_indicators', lambda _: [])
    assert ui._daily_stop(RouteStop(position=target.position, kind='chest', target=target)) == expected
    assert ui.goto_no_chest_detour.call_count == (1 if comes_back else 2)


def _tapped_stop(monkeypatch, after, frames=8, reward=False):
    """A daily stop whose row is tapped; `after` changes the fix once it is"""
    target = reborn_chest_targets(100000)[0]
    ui = Chest.__new__(Chest)
    ui.ensure_on_foot = ui.is_in_main = lambda: True
    ui.is_field_combat = lambda: False
    ui.is_stop_blocked_by_energy_door = lambda stop: False
    ui.loop = lambda **kw: range(frames)
    ui.appear = lambda *a, **kw: False
    ui.device = SimpleNamespace(image=None, click=Mock())
    fix = SimpleNamespace(local=True, plane=target.plane, position=target.position, similarity=.98, inlier=.8)
    ui.device.click.side_effect = lambda button: [setattr(fix, k, v) for k, v in after.items()]
    rewards = [reward]
    ui.appear_then_click = lambda *a, **kw: bool(rewards and rewards.pop())
    ui.minimap = SimpleNamespace(update=lambda *a, **kw: fix)
    row = SimpleNamespace(center=(830, 360), button='box')
    ui.interact_rows = lambda _: [] if ui.device.click.called else [row]
    monkeypatch.setattr(Timer, 'reached', lambda self: True)
    monkeypatch.setattr('tasks.chest.chest.chest_indicators', lambda _: [])
    return ui._daily_stop(RouteStop(position=target.position, kind='chest', target=target)), ui


@pytest.mark.parametrize('after,reward,expected', [
    # 12-22 13:00 at 9300706: pushed 3.6 m by the opening, or no fix at all, and counted as failed
    ({'position': (-474.3, -361.4)}, False, DONE), ({'local': False}, False, DONE),
    ({'position': None}, False, DONE), ({'similarity': .3}, False, DONE),
    # Slid away from the row: only the reward tells that it was opened
    ({'position': (-480., -365.)}, False, FAILED), ({'position': (-480., -365.)}, True, DONE),
])
def test_row_gone_after_the_tap(after, reward, expected, monkeypatch):
    result, ui = _tapped_stop(monkeypatch, after, reward=reward)
    assert result == expected and ui.device.click.call_count == 1
    assert ui.chest_count == int(expected == DONE)


def test_blocked_next_to_a_daily_spot_is_no_arrival():
    # 12-22 13:09 at 9300803: blocked 3.8 m off counted as arrived, _daily_stop() needs 1.9 m
    ui = Chest.__new__(Chest)
    daily, fixed = reborn_chest_targets(100000)[0], select_targets(100000, categories=['chest'])[0]
    assert ui.route_blocked(RouteStop(position=daily.position, kind='chest', target=daily), 4.4) == ui.DAILY_REACH
    assert ui.route_blocked(RouteStop(position=fixed.position, kind='chest', target=fixed), 4.4) == 4.4


def test_days_a_spot_was_filled(record):
    spot, now = reborn_chest_targets(100000)[0], next_daily_reset(1797092305) + 3600
    record.done(spot, now=now)
    record.skipped(spot, now=now + 86400)
    record.skipped(spot, now=now + 2 * 86400, seen=False)
    record.failed(spot, now=now + 3 * 86400)
    day = server_day(now)
    assert record.entries[spot.key]['seen'] == {str(day): 1, str(day + 1): 0}
    for i in range(40):
        record.skipped(spot, now=now + (4 + i) * 86400)
    assert len(record.entries[spot.key]['seen']) == 30 and str(day) not in record.entries[spot.key]['seen']
    fixed = select_targets(100000, categories=['chest'])[0]
    record.done(fixed, now=now)
    assert 'seen' not in record.entries[fixed.key]


def test_a_closed_chest_on_the_hud_takes_back_a_wrong_done(record):
    # 12-22 13:15 at 9300809: 5 m to the chest of challenge 10307, done in the record
    ui = Chest.__new__(Chest)
    ui._active_route_record = record
    challenge = minigame_spec(10307).to_route_target()
    here = (156.41, -480.18)
    seen = [SimpleNamespace(distance=5)]
    record.done(challenge)
    ui.closed_chest_reopen(100000, here, [SimpleNamespace(distance=9), SimpleNamespace(distance=0)])
    assert not record.available(challenge)
    ui.closed_chest_reopen(100000, here, seen)
    assert record.available(challenge)
    record.failed(challenge)
    ui.closed_chest_reopen(100000, here, seen)
    assert record.entries[challenge.key]['status'] == 'failed', 'its cooldown stays'


def test_group_of_a_daily_spot():
    # Every group: some of its spots are filled a day
    for plane in (100000, 101000, 200000):
        for spot in reborn_chest_targets(plane):
            quantity, spots = chest_group(spot)
            assert spot in spots and 0 < quantity < len(spots) and chest_fill(spot) == quantity / len(spots)
    fixed = select_targets(100000, categories=['chest'])[0]
    assert chest_group(fixed) == (0, []) and chest_fill(fixed) == 1


def test_a_group_closes_with_its_last_chest(record):
    ui = Chest.__new__(Chest)
    quantity, spots = chest_group(reborn_chest_targets(100000)[0])
    others = [t for t in reborn_chest_targets(100000) if t not in spots]
    # Opened yesterday and empty today do not count
    record.done(spots[0], now=next_daily_reset(time.time()) - 86400 - 60)
    record.skipped(spots[1])
    for spot in spots[2:quantity + 1]:
        record.done(spot)
        ui.daily_group_close(spot, record)
    assert len(record.filter(spots)) == len(spots) - quantity
    last = spots[quantity + 1]
    record.done(last)
    ui.daily_group_close(last, record)
    assert record.filter(spots) == [] and record.filter(others) == others
    # Left out, not opened; tomorrow they are back
    reset = next_daily_reset(time.time())
    assert record.entries[spots[-1].key]['status'] == 'skipped' and record.filter(spots, now=reset) == spots


@image('base/world_day.webp')
def test_an_empty_daily_spot_is_not_opened_in_a_full_sweep(main: Chest):
    # chest_open() says done for a chest that is not there, on a daily spot that would count as opened
    assert not main.config.Chest.DailyOnly
    main.chest_open = Mock(return_value=DONE)
    main._daily_stop = Mock(return_value=SKIP)
    daily, fixed = reborn_chest_targets(100000)[0], select_targets(100000, categories=['chest'])[0]
    assert main.chest_stop(RouteStop(position=daily.position, kind='chest', target=daily)) == SKIP
    main.chest_open.assert_not_called()
    assert main.chest_stop(RouteStop(position=fixed.position, kind='chest', target=fixed)) == DONE
