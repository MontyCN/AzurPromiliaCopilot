"""A remote tent check cannot start the camera or award a missing check."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tasks.explore import region_plan
from tasks.explore.minigames import photo_marker, runner
from tasks.explore.minigames.data import minigame_spec
from tasks.map.route.planner import RouteStop
from tasks.map.route.record import RouteRecord
from tasks.map.world.world import DONE, FAILED, SKIP
from tests.explore.test_photo_marker import _session


@pytest.mark.parametrize('pl', [10148, 10149])
@pytest.mark.parametrize('bad,states,expected', [
    (None, [True, True], DONE), (None, [False, False], FAILED), ('wild', [True, True], SKIP),
    (None, [True, None], SKIP), ('gate', [True, True], SKIP), ('popup', [True, True], SKIP),
    ('mismatch', [True, True], SKIP), ('original_target', [True, True], FAILED),
])
def test_observation_stop_requires_the_original_tent(pl, bad, states, expected):
    ui, spec = _session(pl, states, bad=bad)
    original = spec.to_route_target()
    target = original if bad == 'original_target' else photo_marker.photo_marker_target(original)
    stop = RouteStop(original.position if bad == 'mismatch' else target.position, 'minigame', target=target)
    ui.is_stop_blocked_by_energy_door.return_value = ui.mg_rest_enabled = False
    ui.chest_count = 0
    ui._last_mg_scan_sig = target.plane, target.region
    ui._mg_changed_planes = set()
    solver = ui.solver_for_type.return_value
    solver.return_value = FAILED
    ui._mg_play = lambda spec, solver: solver(spec)
    assert runner.WorldMinigames.collect_minigame(ui, stop) == expected
    assert ui._mg_changed_planes == ({100000} if expected == DONE else set())
    assert solver.call_count == int(bad == 'original_target')
    ui._mg_move_to.assert_not_called()
    ui._verify_minimap_icon_cleared.assert_not_called()
    ui.field_fight.assert_not_called()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('pl', [10148, 10149])
@pytest.mark.parametrize('case', ['new', 'blocked_before', 'pending', 'skip', 'original_gate', 'closed_pad', 'jp'])
def test_photo_retry_preserves_original_key_and_both_gate_checks(monkeypatch, pl, case):
    ui = runner.WorldMinigames.__new__(runner.WorldMinigames)
    original = minigame_spec(pl).to_route_target()
    record = RouteRecord.__new__(RouteRecord)
    record.save = Mock()
    entry = {'status': 'skipped' if case == 'skip' else 'failed', 'until': 0}
    if case == 'blocked_before':
        entry['days'] = [20799]
    record.entries = {} if case in ('new', 'original_gate', 'closed_pad') else {original.key: entry}
    ui._region_options = lambda: (None, None, False)
    ui.mg_rest_enabled = False
    ui.nav_fly_has_stamina = False
    ui.nav_fly_plane_allowed = lambda plane: True
    closed = {'original_gate': original.position, 'closed_pad': photo_marker.PHOTO_LOOKOUTS[pl]}.get(case)
    ui.nav_gate_at = lambda _, p: p == closed
    ui.nav_gates_closed = lambda _: [SimpleNamespace(covers=lambda x, z: (x, z) == closed)]
    ui.bigmap_plane_set = Mock(return_value=True)
    ui._collect_aerial_pass = False
    ui.world_teleports = ui.world_open_sky_teleports = lambda *a: []
    ui.route_run = Mock()
    planned = []
    if case == 'jp':
        monkeypatch.setattr(runner, 'game_lang', lambda: 'jp')
    monkeypatch.setattr(runner, 'minigame_targets', lambda *a, **k: [original])
    monkeypatch.setattr(region_plan.ExplorePanelStore, 'for_config', lambda _: None)
    monkeypatch.setattr(region_plan, 'build_region_plan', lambda pid, targets, **kw: planned.extend(targets) or [])
    monkeypatch.setattr(region_plan, 'log_region_plan', lambda *a, **kw: None)
    monkeypatch.setattr(region_plan, 'group_targets_by_decisions', lambda *a: [])
    ui.sweep_minigame_types([21], planes=[100000], record=record)
    if closed:
        assert not planned
        ui.route_run.assert_not_called()
    else:
        assert len(planned) == 1 and planned[0].key == original.key
        assert (planned[0].position == photo_marker.PHOTO_LOOKOUTS[pl]) == (case not in ('pending', 'jp'))
