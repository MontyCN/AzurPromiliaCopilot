"""Recheck the fire challenge tent without toggling any bowls at the lookout."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from tasks.explore import region_plan
from tasks.explore.minigames import photo_marker as marker, runner
from tasks.explore.minigames.data import minigame_spec
from tasks.map.route.planner import RouteStop
from tasks.map.route.record import RouteRecord
from tasks.map.world.world import DONE, FAILED, SKIP
from tests.explore.test_photo_marker import _session


@pytest.mark.parametrize('bad', [
    None, 'hidden', 'pending', 'off', 'early', 'wrong', 'one', 'drift', 'global', 'known_hud', 'neutral', 'jp',
])
def test_white_down_arrow_is_not_a_completion_tick(monkeypatch, bad):
    from assets.explore.marker.asset import MG_MARKER_PENDING
    from assets.explore.marker_lower.asset import MG_MARKER_LOWER_TICK
    from module.base.button import get_button
    from tasks.explore.minigames import marker as tents
    from tasks.map.minimap.minimap import MinimapResult
    from tasks.map.resource.const import MINIMAP_CENTER, MINIMAP_CENTER_OFFSET
    from tasks.map.resource.resource import load_map

    spec = minigame_spec(10164 if bad != 'wrong' else 10162)
    loc = (382.67, -322.2) if bad != 'wrong' else (635., -269.)
    if bad == 'early':
        loc = (377., -322.)
    if bad == 'jp':
        monkeypatch.setattr(tents, 'game_lang', lambda: 'jp')
    stamp = get_button(MG_MARKER_LOWER_TICK).templates[0].image.copy()
    if bad == 'pending':
        stamp[12:21, 9:] = get_button(MG_MARKER_PENDING).templates[0].image[12:21, 9:]
    if bad == 'hidden':
        stamp[12:21, 9:] = (51, 82, 43)
    if bad == 'neutral':
        stamp[:, :, 1] = stamp[:, :, 0]
    panel = tents.MarkerConfirmation(spec)
    mp = load_map(spec.plane)
    for i in range(2):
        if bad == 'drift' and i:
            loc = (383.44, -322.42)
        p, q = mp.world_to_image(*loc), mp.world_to_image(*spec.pos[:2])
        x, y = [round(a + b + c - d) for a, b, c, d in zip(MINIMAP_CENTER, MINIMAP_CENTER_OFFSET, q, p)]
        if bad == 'off':
            x += 5
        image = np.full((720, 1280, 3), (82, 124, 98), np.uint8)
        image[y-10:y+11, x-8:x+9] = stamp
        fix = MinimapResult(position=loc, plane=spec.plane, local=bad != 'global',
                            similarity=.97, inlier=.3 if bad == 'known_hud' else .74)
        result = panel.observe(image, fix)
        if not i or bad:
            assert result is not True
        else:
            assert result is True
        if bad == 'one':
            break


@pytest.mark.parametrize('pl', [10162, 10164])
@pytest.mark.parametrize('case', [
    None, 'changed', 'jp', 'other', 'missing', 'unsafe', 'neighbour', 'wild', 'height', 'wrong_plane',
])
def test_fire_lookout_keeps_key_and_requires_unambiguous_ground(monkeypatch, pl, case):
    spec = minigame_spec(pl)
    target = spec.to_route_target()
    if case == 'changed':
        target = replace(target, height=138.)
    if case == 'jp':
        monkeypatch.setattr(marker, 'game_lang', lambda: 'jp')
    if case == 'other':
        target = minigame_spec(20237).to_route_target()
    if case == 'missing':
        monkeypatch.setattr(marker, 'minigame_spec', lambda _: replace(spec, objects=()))
    if case == 'unsafe':
        monkeypatch.setattr(marker, '_clear_pad', lambda *args: False)
    if case == 'neighbour':
        monkeypatch.setattr(marker, 'minigame_specs', lambda _: [replace(spec, id=10001)])
    if case == 'wild':
        monkeypatch.setattr(marker, '_hazards', lambda _: [marker.FIRE_LOOKOUTS[pl]])
    if case == 'height':
        monkeypatch.setattr(marker, '_floor', lambda *args: None)
    if case == 'wrong_plane':
        target = replace(target, plane=101000)
    adjusted = marker.fire_marker_target(target)
    if case:
        assert adjusted is target
    else:
        assert adjusted.position == marker.FIRE_LOOKOUTS[pl] != target.position
        assert adjusted.height == pytest.approx({10162: 213.38, 10164: 153.339}[pl], abs=.02)
        assert replace(adjusted, position=target.position, height=target.height) == target


@pytest.mark.parametrize('pl', [10162, 10164])
@pytest.mark.parametrize('case', [
    None, 'ordinary', 'failed_once', 'blocked_before', 'pending', 'jp', 'glider', 'closed_pad', 'closed_origin',
])
def test_only_repeated_failures_can_select_a_fire_lookout(monkeypatch, pl, case):
    ui = runner.WorldMinigames.__new__(runner.WorldMinigames)
    original = minigame_spec(pl).to_route_target()
    rec = RouteRecord.__new__(RouteRecord)
    rec.save = Mock()
    entry = {'status': 'failed', 'fails': {'failed_once': 1, 'pending': 3}.get(case, 2), 'until': 0}
    if case == 'blocked_before':
        entry.update(days=[20799], fails=5)
    rec.entries = {} if case == 'ordinary' else {original.key: entry}
    ui._region_options = lambda: (None, None, False)
    ui.mg_rest_enabled = False
    ui.nav_fly_has_stamina = case == 'glider'
    ui.nav_fly_plane_allowed = lambda plane: True
    closed = {'closed_origin': original.position, 'closed_pad': marker.FIRE_LOOKOUTS[pl]}.get(case)
    ui.nav_gate_at = lambda _, p: p == closed
    ui.nav_gates_closed = lambda _: [SimpleNamespace(covers=lambda x, z: (x, z) == closed)] if closed else []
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
    ui.sweep_minigame_types([9], planes=[100000], record=rec)
    if closed:
        assert not planned
    else:
        assert planned == [marker.fire_marker_target(original) if case in (None, 'blocked_before') else original]


@pytest.mark.parametrize('pl', [10162, 10164])
@pytest.mark.parametrize('states,bad,want', [
    ([True, True], None, DONE), ([False, False], None, FAILED), ([True, None], None, SKIP),
    ([True, True], 'special', SKIP), ([True, True], 'wild', SKIP), ([True, True], 'hud', SKIP),
    ([True, True], 'neighbour', SKIP), ([True, True], 'drift', SKIP), ([True, True], 'frozen', SKIP),
    ([True, True], 'gate', SKIP), ([True, True], 'arrival_gate', SKIP),
])
def test_dual_marker_only_at_original_fire(pl, states, bad, want):
    ui, spec = _session(pl, states, bad)
    target = marker.fire_marker_target(spec.to_route_target())
    stop = RouteStop(target.position, 'minigame', target=target)
    ui.is_stop_blocked_by_energy_door.return_value = ui.mg_rest_enabled = False
    ui.chest_count = 0
    ui._last_mg_scan_sig = target.plane, target.region
    ui._mg_changed_planes = set()
    ui._mg_play = lambda spec, solver: solver(spec)
    assert runner.WorldMinigames.collect_minigame(ui, stop) == want
    assert ui._mg_changed_planes == ({100000} if want == DONE else set())
    ui.solver_for_type.return_value.assert_not_called()
    ui._verify_minimap_icon_cleared.assert_not_called()
    ui.field_fight.assert_not_called()
    ui.device.click.assert_not_called()
    ui._mg_move_to.assert_not_called()
