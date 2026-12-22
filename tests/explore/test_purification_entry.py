"""Verify the original T03 marker from a safe, surveyed entry. No private captures."""
import math
from dataclasses import replace
from unittest.mock import Mock

import numpy as np
import pytest

from assets.explore.marker.asset import MG_MARKER_COMPLETE, MG_MARKER_PENDING
from module.base.button import get_button
from tasks.explore.minigames import marker, runner
from tasks.explore.minigames import purification_entry as entry
from tasks.explore.minigames.cage_route import _floor
from tasks.explore.minigames.data import minigame_spec
from tasks.map.minimap.minimap import MinimapResult
from tasks.map.minimap.radar import MIN_RADAR_RADIUS_PX, RADAR_SPECS
from tasks.map.resource.const import MINIMAP_CENTER, MINIMAP_CENTER_OFFSET
from tasks.map.resource.resource import load_map
from tasks.map.route.planner import RouteStop
from tasks.map.route.walk import load_walk
from tasks.map.world.world import DONE, FAILED, SKIP


def _session(monkeypatch, pid=10042):
    ui = Mock()
    spec = minigame_spec(pid)
    ui.nav_fly_has_stamina = False
    ui.nav_walk.side_effect = load_walk
    ui.nav_gate_at.return_value = None
    ui.nav_flight_clear_of_gates.return_value = ui._has_nav_context.return_value = True
    ui.nav_height_here.return_value = None
    ui.is_in_main.return_value = True
    ui.appear.return_value = ui.is_field_combat.return_value = ui.is_auto_fighting.return_value = False
    ui.is_combo.return_value = ui.is_mounted.return_value = ui.is_flying.return_value = False
    ui._mg_is_challenge_hud.return_value = False
    ui.field_special_kibo.return_value = None
    ui.field_kibo_plates.return_value = []
    ui.field_fight.return_value = 'none'
    ui.is_stop_blocked_by_energy_door.return_value = ui.mg_rest_enabled = False
    ui._last_mg_scan_sig = spec.plane, spec.region
    ui._mg_changed_planes = set()
    ui.solver_for_type.return_value.return_value = FAILED
    ui._mg_move_to.return_value = True
    ui.chest_count = 0
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    ui.step = 0
    for mod in (runner, entry, marker):
        monkeypatch.setattr(mod, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(entry, 'enemy_bars', lambda _: [])
    monkeypatch.setattr(entry, '_close_plate', lambda _: False)
    return ui, spec


@pytest.mark.parametrize('pid', entry.LOOKOUTS)
def test_surveyed_entrance_keeps_the_route_key_and_twenty_metre_trigger_clear(monkeypatch, pid):
    ui, spec = _session(monkeypatch, pid)
    target = entry.purification_target(ui, spec.to_route_target())
    assert target.position == entry.LOOKOUTS[pid] and target.key == spec.to_route_target().key
    walk = load_walk(spec.plane)
    core = spec.object_world_pos(spec.objects_by_tag('core')[0])
    hazards = entry._hazards(spec)
    assert min(math.dist(target.position, p) for p in hazards) >= 20.
    for i in range(24):
        a = i * math.tau / 24
        edge = target.position[0] + entry.RADIUS * math.sin(a), target.position[1] + entry.RADIUS * math.cos(a)
        floor = _floor(walk.mesh, edge)
        assert floor is not None and abs(floor - target.height) <= 1.25
        pixels = math.dist(edge, spec.pos[:2]) * load_map(spec.plane).px_per_m
        assert MIN_RADAR_RADIUS_PX < pixels < RADAR_SPECS['minigame'][2]
        assert math.dist(edge, core[:2]) > 20.
        end = entry._entry(ui, walk, (*edge, floor), core, hazards)
        assert end is not None and math.dist(end[:2], core[:2]) == pytest.approx(16., abs=.002)


@pytest.mark.parametrize('bad', [
    'other', 'moved', 'gate', 'wall', 'glider', 'unknown', 'no_mesh', 'enemy', 'neighbour', 'jp',
])
def test_unsuitable_lookout_keeps_the_original_route(monkeypatch, bad):
    ui, spec = _session(monkeypatch)
    target = spec.to_route_target()
    if bad == 'other':
        target = minigame_spec(20127).to_route_target()
    if bad == 'moved':
        target = replace(target, position=entry.LOOKOUTS[10043])
    if bad == 'gate':
        ui.nav_gate_at.side_effect = lambda plane, p: p == entry.LOOKOUTS[10042]
    if bad == 'wall':
        ui.nav_flight_clear_of_gates.return_value = False
    if bad in ('glider', 'unknown'):
        ui.nav_fly_has_stamina = True if bad == 'glider' else None
    if bad == 'no_mesh':
        ui.nav_walk.side_effect = None
        ui.nav_walk.return_value = None
    if bad == 'enemy':
        monkeypatch.setattr(entry, '_hazards', lambda s: [entry.LOOKOUTS[s.id]])
    if bad == 'neighbour':
        monkeypatch.setattr(entry, 'minigame_specs', lambda _: [spec, replace(spec, id=10046)])
    if bad == 'jp':
        monkeypatch.setattr(entry, 'game_lang', lambda: 'jp')
    assert entry.purification_target(ui, target) is target


def _frames(ui, spec, target, states, bad):
    mp = load_map(spec.plane)
    for i, state in enumerate(states, 1):
        ui.step = i
        point = target.position
        if i == 2 and bad == 'drift':
            point = (point[0]+.65, point[1])
        ui.minimap.update.return_value = MinimapResult(
            position=point, plane=101000 if bad == 'plane' else spec.plane, local=bad != 'global',
            similarity=.75 if bad == 'weak' else .94, inlier=.8)
        original = mp.world_to_image(*spec.pos[:2])
        player = mp.world_to_image(*point)
        x, y = [round(a+b+c-d) for a, b, c, d in zip(MINIMAP_CENTER, MINIMAP_CENTER_OFFSET, original, player)]
        if bad == 'arrow':
            x, y = MINIMAP_CENTER
        image = np.full((720, 1280, 3), (82, 124, 98), np.uint8)
        image[270:330, 510:600] = 50 if bad in ('frozen', 'noise') else i * 75
        if bad == 'noise' and i > 1:
            image[270:330, 510:600] += 5
            image[276, 518] = 144
        if state is not None:
            template = MG_MARKER_COMPLETE if state else MG_MARKER_PENDING
            if bad == 'shift':
                x += 16
            image[y-10:y+11, x-8:x+9] = get_button(template).templates[0].image
            if bad == 'both':
                image[y-10:y+11, x+11:x+28] = get_button(MG_MARKER_PENDING).templates[0].image
        ui.device.image = image
        yield None


@pytest.mark.parametrize('pid', entry.LOOKOUTS)
@pytest.mark.parametrize('states,expected,walk', [
    ([True, True], DONE, False), ([True], FAILED, False), ([False, False], FAILED, True),
    ([True, None, True], FAILED, False), ([None, None, None], FAILED, True),
])
def test_runner_only_credits_the_pair_on_the_original_tent(monkeypatch, pid, states, expected, walk):
    ui, spec = _session(monkeypatch, pid)
    target = entry.purification_target(ui, spec.to_route_target())
    stop = RouteStop(target.position, 'minigame', target=target)
    ui.loop.side_effect = lambda **kw: _frames(ui, spec, target, states, None)
    ui._mg_play = lambda spec, solver: solver(spec)
    assert runner.WorldMinigames.collect_minigame(ui, stop) == expected
    assert ui._mg_checked_camp == (pid if expected == DONE else None)
    assert ui._mg_changed_planes == ({100000} if expected == DONE else set())
    assert ui._mg_move_to.call_count == ui.solver_for_type.return_value.call_count == int(walk)
    if walk:
        assert not ui._mg_move_to.call_args.kwargs['allow_fly']
        assert ui._mg_move_to.call_args.kwargs['speed'] == 'walk'
        ui.solver_for_type.return_value.assert_called_once_with(spec)
    ui._verify_minimap_icon_cleared.assert_not_called()
    ui.field_fight.assert_not_called()
    ui.interact_until_gone.assert_not_called()
    assert not ui.chest_count


@pytest.mark.parametrize('bad', [
    'plane', 'global', 'weak', 'popup', 'combat', 'wild', 'large', 'special', 'flying', 'mounted', 'wave',
    'bars', 'layer', 'both', 'shift', 'arrow', 'drift', 'frozen', 'noise', 'mismatch', 'move_failure',
])
def test_lookout_never_claims_or_starts_the_waves_from_uncertain_evidence(monkeypatch, bad):
    ui, spec = _session(monkeypatch)
    target = entry.purification_target(ui, spec.to_route_target())
    stop = RouteStop(spec.pos[:2] if bad == 'mismatch' else target.position, 'minigame', target=target)
    states = [False, False] if bad == 'move_failure' else [True, True]
    ui.loop.side_effect = lambda **kw: _frames(ui, spec, target, states, bad)
    ui.is_field_combat.side_effect = lambda: bad == 'combat' and ui.step == 2
    ui.is_flying.return_value = bad == 'flying'
    ui.is_mounted.return_value = bad == 'mounted'
    ui._mg_move_to.return_value = False
    ui.appear.side_effect = lambda button, **kw: (bad == 'popup' and button == entry.POPUP_CONFIRM
                                                or bad == 'wave' and button == entry.MG_SUBMAP_CHALLENGE_CHECK)
    ui.field_special_kibo.side_effect = lambda: 'rare' if bad == 'special' and ui.step == 2 else None
    ui.field_kibo_plates.side_effect = lambda: [1] if bad == 'wild' and ui.step == 2 else []
    if bad == 'layer':
        ui.nav_height_here.return_value = target.height - 4.
    monkeypatch.setattr(entry, '_close_plate', lambda _: bad == 'large' and ui.step == 2)
    monkeypatch.setattr(entry, 'enemy_bars', lambda _: [1] if bad == 'bars' and ui.step == 2 else [])
    ui._mg_play = lambda spec, solver: solver(spec)
    assert runner.WorldMinigames.collect_minigame(ui, stop) in (SKIP, FAILED)
    assert ui._mg_checked_camp is None
    assert ui._mg_move_to.call_count == int(bad == 'move_failure')
    ui.solver_for_type.return_value.assert_not_called()
    ui.device.click.assert_not_called()
    ui.field_fight.assert_not_called()
    assert not ui.chest_count


def test_sweep_keeps_fris_and_the_unmeasured_purification_entries_unchanged(monkeypatch):
    from tasks.explore import region_plan
    from tasks.map.route.record import RouteRecord

    ui, _ = _session(monkeypatch)
    ui._region_options.return_value = (None, None, False)
    ui.nav_fly_plane_allowed.return_value = True
    ui.nav_gates_closed.return_value = []
    ui._mg_playable = lambda targets: targets
    ui.bigmap_plane_set.return_value = True
    ui.world_teleports.return_value = ui.world_open_sky_teleports.return_value = []
    ui._collect_aerial_pass = False
    record = RouteRecord.__new__(RouteRecord)
    record.save = Mock()
    record.entries = {}
    original = [minigame_spec(p).to_route_target() for p in (10042, 10096, 20128)]
    planned = []
    monkeypatch.setattr(runner, 'minigame_targets', lambda *a, **k: original)
    monkeypatch.setattr(region_plan.ExplorePanelStore, 'for_config', lambda _: None)
    monkeypatch.setattr(region_plan, 'build_region_plan', lambda pid, targets, **kw: planned.extend(targets) or [])
    monkeypatch.setattr(region_plan, 'log_region_plan', lambda *a, **kw: None)
    monkeypatch.setattr(region_plan, 'group_targets_by_decisions', lambda *a: [])
    monkeypatch.setattr(region_plan, 'sync_explore_dashboard', lambda *a, **kw: None)
    runner.WorldMinigames.sweep_minigame_types(ui, [3], planes=[100000], record=record)
    assert planned[0].position == entry.LOOKOUTS[10042] and planned[0].key == original[0].key
    assert planned[1:] == original[1:]
