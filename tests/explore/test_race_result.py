"""A race can remain active on the world HUD while the next destination is already known."""
from types import SimpleNamespace
from unittest.mock import Mock, call

import numpy as np
import pytest
from alasio.base.exception import GameStuckError, GameTooManyClickError

from assets.base.popup.asset import GET_REWARD, POPUP_CONFIRM
from assets.explore.race_result.asset import MG_RACE_FAILED, MG_RACE_RESULT_EXIT
from tasks.explore.minigames import race, race_result, runner
from tasks.explore.minigames.data import minigame_spec
from tasks.map.route.planner import RouteStop
from tasks.map.world.world import DONE, FAILED
from tests.explore.test_challenge_progress import record, scored_board


def _session(monkeypatch, frames, initial='race'):
    spec = minigame_spec(10053)
    ui = Mock()
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    ui.frame = initial
    ui.elapsed = 0.
    ui.is_in_main.side_effect = lambda: ui.frame in ('race', 'world', 'masked_score', 'masked_clock', 'world_lost')
    ui._mg_is_challenge_hud.side_effect = lambda: ui.frame in ('race', 'active_lost')
    ui.match_white.return_value = False

    def appear(button):
        if button in (MG_RACE_FAILED, MG_RACE_RESULT_EXIT):
            single = 'partial' if button == MG_RACE_FAILED else 'button'
            return ui.frame in ('lost', single, 'world_lost', 'active_lost')
        return (button == GET_REWARD and ui.frame == 'reward') or (button == POPUP_CONFIRM and ui.frame == 'confirm')

    def loop(**kw):
        assert not kw['skip_first']
        for i, frame in enumerate(frames):
            ui.frame, ui.elapsed = frame.removeprefix('frozen_'), i * .5
            if frame == 'invalid':
                ui.device.image = None
            elif not frame.startswith('frozen_'):
                ui.device.image[190:210, 519:560] = i
            yield

    ui.appear.side_effect = appear
    ui.loop.side_effect = loop
    monkeypatch.setattr(race_result, 'time', SimpleNamespace(monotonic=lambda: ui.elapsed))
    monkeypatch.setattr(race_result, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(race.OCR_RACE_CLOCK, 'ocr_single_line', lambda _: (
        '00:%02d' % (45 - int(ui.elapsed)) if ui.frame in ('race', 'masked_clock') else ''))
    monkeypatch.setattr(race, '_score', lambda ui, total: 3 if ui.frame == 'masked_score' else None)
    course = race.Course.from_spec(spec)
    ui._mg_active_race = course
    return ui, spec, course


@pytest.mark.parametrize('bad', [
    None, 'partial', 'button', 'single', 'split', 'confirm', 'reward', 'stays', 'timeout', 'short',
])
def test_unfinished_race_waits_for_a_verified_failure_screen(monkeypatch, bad):
    result = {
        'partial': ['partial', 'partial'], 'button': ['button', 'button'], 'single': ['lost'],
        'split': ['lost', 'gap', 'lost'], 'confirm': ['lost', 'confirm', 'lost'],
        'reward': ['lost', 'reward', 'lost'], 'stays': ['lost'] * 7,
        'timeout': ['lost'] * 23, 'short': ['lost', 'lost', 'world', 'world'],
    }.get(bad, ['lost'] * 3 + ['world'] * 3)
    ui, spec, course = _session(monkeypatch, ['race'] * 8 + ['gap'] * 2 + result)
    assert race_result.wait_race_result(ui, spec, course) is (bad is None)
    if bad in ('stays', 'timeout'):
        # The page took no touch while it came in: once more after two seconds
        assert ui.device.click.call_args_list == [call(MG_RACE_RESULT_EXIT)] * (2 if bad == 'stays' else 4)
    elif bad in (None, 'short'):
        ui.device.click.assert_called_once_with(MG_RACE_RESULT_EXIT)
    else:
        ui.device.click.assert_not_called()
    ui.device.stuck_record_clear.assert_called_once()
    ui.device.key_back.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()
    ui._mg_move_to.assert_not_called()


@pytest.mark.parametrize('bad', ['world', 'jp', 'other', 'different_race'])
def test_no_takeover_on_other_pages(monkeypatch, bad):
    ui, spec, course = _session(monkeypatch, ['lost', 'lost'], 'world' if bad == 'world' else 'race')
    if bad == 'jp':
        monkeypatch.setattr(race_result, 'game_lang', lambda: 'jp')
    if bad == 'other':
        spec = minigame_spec(20016)
    if bad == 'world':
        ui._mg_active_race = None
    if bad == 'different_race':
        ui._mg_active_race = race.Course.from_spec(spec)
    assert race_result.wait_race_result(ui, spec, course) is None
    ui.loop.assert_not_called()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('frame', ['masked_score', 'masked_clock', 'active_lost', 'world_lost',
                                   'frozen_lost', 'frozen_world', 'invalid', 'gap'])
def test_stale_frames_and_partial_hud_never_release_the_route(monkeypatch, frame):
    ui, spec, course = _session(monkeypatch, ['world', 'world'] + [frame] * 4, 'gap')
    assert race_result.wait_race_result(ui, spec, course) is False
    ui.device.click.assert_not_called()


def test_blank_first_frame_and_natural_end(monkeypatch):
    ui, spec, course = _session(monkeypatch, ['gap', 'masked_score', 'masked_clock'] + ['world'] * 3, 'gap')
    assert race_result.wait_race_result(ui, spec, course) is True
    ui.device.click.assert_not_called()
    assert ui.elapsed == 2.5


def test_three_quick_looks_at_the_world_do_not_end_a_race(monkeypatch):
    # A look takes .12 s: three of them are over before a covered clock shows again
    ui, spec, course = _session(monkeypatch, ['race'] * 2 + ['world'] * 3 + ['race'] * 2, 'race')
    step = iter([0., .1, .2, .32, .44, .56, .68])
    loop = ui.loop.side_effect

    def quick(**kw):
        for _ in loop(**kw):
            ui.elapsed = next(step)
            yield
    ui.loop.side_effect = quick
    assert race_result.wait_race_result(ui, spec, course) is False


def test_unconfirmed_race_prevents_egg_sweep_and_world_handoff(tmp_path, monkeypatch):
    from tasks.explore import region_plan, reset
    from tasks.explore.collectibles import WorldCollectibles
    from tasks.map.route.record import RouteRecord

    rec = record(tmp_path)
    rec.save = Mock()
    monkeypatch.setattr(RouteRecord, 'for_config', lambda _: rec)
    monkeypatch.setattr(region_plan.ExplorePanelStore, 'for_config', lambda _: None)
    monkeypatch.setattr(region_plan, 'update_live_scanning_region', Mock())
    monkeypatch.setattr(reset, 'consume_pending_region_reset', lambda *args, **kw: [])
    games = Mock(_mg_exit_unresolved=True, chest_count=0)
    monkeypatch.setattr(runner, 'WorldMinigames', Mock(return_value=games))
    main = WorldCollectibles.__new__(WorldCollectibles)
    north, other = object(), object()
    main.teleports_activated = {north}
    main.teleport_locked = {other}

    def visit(**kwargs):
        assert games.teleports_activated == {north}
        assert games.teleport_locked == {other}
        games.teleports_activated.remove(north)
        games.teleport_locked.add(north)

    games.sweep_easy_to_hard.side_effect = visit
    main.config, main.device = Mock(config_name='test', turn=None), object()
    main._run_options = lambda: ([100000], ('chest', 'minigame', 'kibo_egg'), 2)
    main._minigame_mode = lambda: 'always'
    main._auto_calibrate_enabled = lambda: False
    main._region_options = lambda: ('auto', None, False)
    main.world_teleports_load = lambda: {}
    main.world_teleports_save = main.update_explore_dashboard = Mock()
    main.bigmap_plane_set = lambda plane: True
    main.explore_progress_summary = lambda *args: 'ready'
    main.ui_goto_main = Mock(side_effect=AssertionError)
    main.collect_plane = Mock()
    main.run()
    games.sweep_easy_to_hard.assert_called_once()
    assert not main.teleports_activated and main.teleport_locked == {north, other}
    rec.save.assert_called_once()
    main.config.task_delay.assert_called_once_with(minute=1)
    main.collect_plane.assert_called_once()
    assert main.collect_plane.call_args.kwargs['categories'] == ('chest',)


@pytest.mark.parametrize('error', [GameStuckError, GameTooManyClickError, None, 'done'])
def test_unresolved_finale_never_falls_through_to_back_or_another_type(tmp_path, monkeypatch, error):
    spec = minigame_spec(10053)
    target = spec.to_route_target()
    ui = scored_board(spec)
    ui._mg_stats = Mock()
    ui._mg_stats.order.return_value = [2, 13]
    ui._mg_stats.score.return_value = .5
    ui._mg_stats.resting.return_value = False
    ui.is_stop_blocked_by_energy_door = lambda stop: False
    ui._mg_stats_record = ui._mg_diag = Mock()
    ui._mg_safe_exit = ui.ui_goto_main = Mock(side_effect=AssertionError)
    ui._refresh_challenge_panels = Mock()
    wait = Mock(return_value=False, side_effect=error if error != 'done' else None)
    monkeypatch.setattr(race_result, 'wait_race_result', wait)
    visited = []

    def play(s):
        ui._mg_active_race = race.Course.from_spec(s)
        if error == 'done':
            ui.chest_count += 1
            return DONE
        ui.is_in_main = lambda: False
        return FAILED

    def sweep(types, **kwargs):
        visited.extend(types)
        if types == [2]:
            val = ui.collect_minigame(RouteStop(target.position, 'minigame', target=target))
            assert val == (DONE if error == 'done' else FAILED)

    ui.solver_for_type = lambda _: play
    ui.sweep_minigame_types = sweep
    ui.sweep_easy_to_hard(record=record(tmp_path))
    assert ui._mg_active_race is None
    assert ui._mg_exit_unresolved == (error != 'done')
    assert visited == ([2, 13] if error == 'done' else [2])
    assert ui._refresh_challenge_panels.called == (error == 'done')
    assert wait.call_count == int(error != 'done')


@pytest.mark.parametrize('error', [GameStuckError, None])
def test_unconfirmed_bowling_exit_cannot_click_through_the_abandon_dialog(monkeypatch, error):
    from tasks.explore.minigames import bowling

    spec = minigame_spec(20009)
    target = spec.to_route_target()
    ui = scored_board(spec)
    ui.is_stop_blocked_by_energy_door = lambda stop: False
    ui.mg_rest_enabled = False
    ui._mg_stats_record = ui._mg_diag = Mock()
    ui.is_in_main = lambda: False
    ui._mg_dismiss_intro = Mock()
    ui.device.click = ui.device.key_back = ui._mg_safe_exit = ui.ui_goto_main = Mock(side_effect=AssertionError)
    ui.solver_for_type = lambda _: lambda s: bowling.play_bowling(ui, s)
    monkeypatch.setattr(bowling, '_enter', lambda *a: True)
    monkeypatch.setattr(bowling, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(bowling, '_play_turns', Mock(return_value=FAILED, side_effect=error))
    monkeypatch.setattr(bowling, '_leave_bowling', Mock(return_value=False))
    assert ui.collect_minigame(RouteStop(target.position, 'minigame', target=target)) == FAILED
    assert ui._mg_exit_unresolved
    assert not hasattr(ui, '_bowling_20009_round')
    ui._mg_safe_exit.assert_not_called()


@pytest.mark.parametrize('text,result', [
    ('00:42', 42), ('00：03', 3), ('00:00', 0), ('01:00', None), ('00:66', None),
    ('0:37', None), ('3/13', None), ('00:45x', None),
])
def test_race_countdown_boundaries(text, result):
    assert race_result._remaining(text, 50) == result
