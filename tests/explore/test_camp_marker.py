"""Verify a distant tent without approaching PL10195's guards."""
import math
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from assets.explore.marker.asset import MG_MARKER_COMPLETE, MG_MARKER_PENDING
from module.base.button import get_button
from tasks.explore.minigames import camp_marker
from tasks.explore.minigames.cage_route import _clear_flight, _floor
from tasks.explore.minigames.data import minigame_spec
from tasks.map.keywords import Teleport
from tasks.map.minimap.minimap import MinimapResult
from tasks.map.minimap.radar import MIN_RADAR_RADIUS_PX, RADAR_SPECS
from tasks.map.resource.const import MINIMAP_CENTER, MINIMAP_CENTER_OFFSET
from tasks.map.resource.resource import load_map
from tasks.map.route.walk import load_walk
from tasks.map.world.world import DONE, FAILED, SKIP, World


def test_10195_measured_east_lookout_keeps_identity_and_clear_flight():
    spec = minigame_spec(10195)
    original = spec.to_route_target()
    stage = camp_marker.camp_marker_target(original)
    assert stage.position == (-280., -637.) and stage.height == pytest.approx(152.35, abs=.02)
    assert original == replace(stage, position=spec.pos[:2], height=spec.pos[2]) and stage.key == original.key
    walk = load_walk(spec.plane)
    ui = World.__new__(World)
    ui.nav_walk = lambda _: walk
    ui.nav_gate_at = lambda *a: None
    ui.nav_gates_closed = lambda *a: []
    ui.nav_height_here = lambda p: _floor(walk.mesh, p)
    start = Teleport.instances[1000001].landing
    assert _clear_flight(ui, spec.plane, walk.mesh, start, stage.position, stage.height)
    mp = load_map(spec.plane)
    for angle in range(0, 360, 15):
        x, z = stage.position
        edge = x + 3.6 * math.cos(math.radians(angle)), z + 3.6 * math.sin(math.radians(angle))
        assert abs(_floor(walk.mesh, edge) - stage.height) <= 1.25
        pixels = math.dist(edge, original.position) * mp.px_per_m
        assert MIN_RADAR_RADIUS_PX < pixels < RADAR_SPECS['minigame'][2]
    assert camp_marker.camp_marker_target(stage) is stage
    for pl in (10168, 10311, 20294):
        other = minigame_spec(pl).to_route_target()
        assert camp_marker.camp_marker_target(other) is other


@pytest.mark.parametrize('bad', ['jp', 'nearby', 'missing', 'water', 'unsafe', 'scored', 'moved'])
def test_10195_bad_lookout_keeps_original_target(monkeypatch, bad):
    spec = minigame_spec(10195)
    target = spec.to_route_target()
    if bad == 'jp':
        monkeypatch.setattr(camp_marker, 'game_lang', lambda: 'jp')
    elif bad == 'nearby':
        monkeypatch.setattr(camp_marker, 'select_targets', lambda *a, **k: [SimpleNamespace(position=(-281., -636.))])
    elif bad == 'missing':
        monkeypatch.setattr(camp_marker, 'load_walk', lambda _: None)
    elif bad == 'water':
        monkeypatch.setattr(camp_marker, '_floor', lambda *a: None)
    elif bad == 'unsafe':
        monkeypatch.setattr(camp_marker, '_clear_pad', lambda *a: False)
    elif bad == 'scored':
        monkeypatch.setattr(camp_marker, 'minigame_spec', lambda _: replace(spec, scores=(1, 2, 3)))
    elif bad == 'moved':
        target = replace(target, position=(-300., -645.))
    assert camp_marker.camp_marker_target(target) is target


def _session(monkeypatch, states, bad=None):
    ui = Mock()
    spec = minigame_spec(10195)
    ui.chest_count = 0
    ui.nav_walk.side_effect = load_walk
    ui.nav_height_here.return_value = 144. if bad == 'layer' else 152.35
    ui.nav_gate_at.side_effect = lambda plane, p: (
        (bad == 'gate' and p == spec.pos[:2]) or (bad == 'arrival_gate' and p == camp_marker.CAMP_LOOKOUT))
    ui.is_in_main.return_value = ui._has_nav_context.return_value = True
    ui.is_flying.return_value = bad == 'flying'
    ui.is_mounted.return_value = bad == 'mounted'
    ui._mg_is_challenge_hud.return_value = bad == 'hud'
    ui.appear.return_value = bad == 'popup'
    ui.is_combo.return_value = ui.is_auto_fighting.return_value = False
    ui.is_field_combat.return_value = bad == 'combat'
    ui.field_special_kibo.side_effect = lambda: 'special' if bad == 'special' and ui.index == 2 else None
    ui.field_kibo_plates.side_effect = lambda: [1] if bad == 'wild' and ui.index == 2 else []
    monkeypatch.setattr(camp_marker, '_close_plate', lambda _: bad == 'large' and ui.index == 2)
    monkeypatch.setattr(camp_marker, 'enemy_bars', lambda _: [1] if bad == 'guard' else [])
    mp = load_map(spec.plane)

    def frames(skip_first, **kw):
        assert not skip_first
        for i, state in enumerate(states, 1):
            ui.index = i
            point = camp_marker.CAMP_LOOKOUT
            if i == 2:
                point = {'drift': (-280.7, -637.), 'camp': (-301.87, -647.35)}.get(bad, point)
            ui.minimap.update.return_value = MinimapResult(
                position=point, plane=101000 if bad == 'plane' else spec.plane,
                similarity=.67 if bad == 'weak' else .94, inlier=.73, local=bad != 'global')
            icon = mp.world_to_image(*spec.pos[:2])
            player = mp.world_to_image(*point)
            x, y = [round(a + b + c - d) for a, b, c, d in zip(MINIMAP_CENTER, MINIMAP_CENTER_OFFSET, icon, player)]
            if bad == 'neighbour':
                x += 16
            frame = np.full((720, 1280, 3), (82, 124, 98), np.uint8)
            frame[200:280, 400:475] = 100 if bad == 'frozen' else 60 * i
            if state is not None:
                template = MG_MARKER_COMPLETE if state else MG_MARKER_PENDING
                frame[y - 10:y + 11, x - 8:x + 9] = get_button(template).templates[0].image
            ui.device.image = frame
            yield None

    ui.loop.side_effect = frames
    return ui, spec


@pytest.mark.parametrize('states,expected', [
    ([True, True], DONE), ([False, False], FAILED), ([True], SKIP), ([True, False], SKIP),
    ([None, None], SKIP), ([True, None, True], SKIP), ([None, True, True], DONE),
])
def test_10195_only_a_pair_of_ticks_or_pending_tents_gives_a_verdict(monkeypatch, states, expected):
    ui, spec = _session(monkeypatch, states)
    assert camp_marker.observe_camp_marker(ui, spec) == expected
    assert vars(ui).get('_mg_checked_camp') == (spec.id if expected == DONE else None)
    assert not ui.chest_count
    ui._mg_move_to.assert_not_called()
    ui.field_fight.assert_not_called()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('bad', [
    'other', 'jp', 'gate', 'arrival_gate', 'layer', 'flying', 'mounted', 'hud', 'popup', 'combat',
    'special', 'wild', 'large', 'guard', 'drift', 'camp', 'plane', 'weak', 'global', 'neighbour', 'frozen',
])
def test_10195_unknown_or_protected_observation_cannot_approach_or_claim(monkeypatch, bad):
    ui, spec = _session(monkeypatch, [True, True], bad)
    if bad == 'other':
        spec = minigame_spec(10168)
    if bad == 'jp':
        monkeypatch.setattr(camp_marker, 'game_lang', lambda: 'jp')
    assert camp_marker.observe_camp_marker(ui, spec) == SKIP
    assert '_mg_checked_camp' not in vars(ui) and not ui.chest_count
    ui._mg_move_to.assert_not_called()
    ui.field_fight.assert_not_called()
    ui.interact_until_gone.assert_not_called()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('status,condition,expected', [
    ('skipped', None, 'lookout'), ('failed', None, 'camp'), (None, None, 'camp'),
    ('skipped', 'closed_camp', None), ('skipped', 'closed_lookout', None),
    ('skipped', 'unknown', 'camp'), ('skipped', 'glider', 'camp'), ('skipped', 'ground', 'camp'),
    ('skipped', 'jp', 'camp'), ('skipped', 'unsafe', 'camp'),
])
def test_sweep_only_stages_a_previously_skipped_camp(monkeypatch, status, condition, expected):
    from tasks.explore import region_plan
    from tasks.explore.minigames import runner
    from tasks.map.route.record import RouteRecord

    ui = runner.WorldMinigames.__new__(runner.WorldMinigames)
    original = minigame_spec(10195).to_route_target()
    record = RouteRecord.__new__(RouteRecord)
    record.save = Mock()
    record.entries = {original.key: {'status': status, 'until': 0}} if status else {}
    ui.mg_rest_enabled = False
    ui._region_options = lambda: (None, None, False)
    ui.nav_fly_has_stamina = {'glider': True, 'unknown': None}.get(condition, False)
    ui.nav_fly_plane_allowed = lambda plane: condition != 'ground'
    closed = {'closed_camp': original.position, 'closed_lookout': camp_marker.CAMP_LOOKOUT}.get(condition)
    ui.nav_gates_closed = lambda _: [SimpleNamespace(covers=lambda x, z: (x, z) == closed)]
    ui.bigmap_plane_set = Mock(return_value=True)
    ui._collect_aerial_pass = False
    ui.world_teleports = ui.world_open_sky_teleports = lambda *a: []
    ui.nav_walk = lambda _: None
    ui.route_run = Mock()
    planned = []
    monkeypatch.setattr(runner, 'minigame_targets', lambda *a, **k: [original])
    monkeypatch.setattr(region_plan.ExplorePanelStore, 'for_config', lambda _: None)
    monkeypatch.setattr(region_plan, 'build_region_plan', lambda pid, targets, **kw: planned.extend(targets) or [])
    monkeypatch.setattr(region_plan, 'log_region_plan', lambda *a, **kw: None)
    monkeypatch.setattr(region_plan, 'group_targets_by_decisions', lambda *a: [])
    if condition == 'jp':
        monkeypatch.setattr(runner, 'game_lang', lambda: 'jp')
        monkeypatch.setattr(camp_marker, 'game_lang', lambda: 'jp')
    if condition == 'unsafe':
        monkeypatch.setattr(camp_marker, '_clear_pad', lambda *a: False)
    ui.sweep_minigame_types([12], planes=[100000], record=record)
    if expected is None:
        ui.bigmap_plane_set.assert_not_called()
        ui.route_run.assert_not_called()
        assert not planned
    else:
        assert len(planned) == 1 and planned[0].key == original.key
        assert planned[0].position == (camp_marker.CAMP_LOOKOUT if expected == 'lookout' else original.position)
        ui.route_run.assert_called_once()


@pytest.mark.parametrize('states,bad,expected', [
    ([True, True], None, DONE), ([False, False], None, FAILED), ([True, None], None, SKIP),
    ([True, True], 'wild', SKIP), ([True, True], 'special', SKIP), ([True, True], 'popup', SKIP),
    ([True, True], 'flying', SKIP), ([True, True], 'unknown_point', SKIP), ([True, True], 'mismatch', SKIP),
    ([True, True], 'original', FAILED),
])
def test_collect_10195_does_not_leave_the_lookout_or_interact(monkeypatch, states, bad, expected):
    from tasks.explore.minigames.runner import WorldMinigames
    from tasks.map.route.planner import RouteStop

    ui, spec = _session(monkeypatch, states, bad)
    original = spec.to_route_target()
    target = original if bad == 'original' else camp_marker.camp_marker_target(original)
    if bad == 'unknown_point':
        target = replace(target, position=(-284., -637.))
    stop = RouteStop(original.position if bad == 'mismatch' else target.position, 'minigame', target=target)
    ui.is_stop_blocked_by_energy_door.return_value = ui.mg_rest_enabled = False
    ui._last_mg_scan_sig = target.plane, target.region
    ui._mg_changed_planes = set()
    solver = ui.solver_for_type.return_value
    solver.return_value = FAILED
    ui._mg_play = lambda spec, solver: solver(spec)
    assert WorldMinigames.collect_minigame(ui, stop) == expected
    assert ui._mg_checked_camp == (10195 if expected == DONE else None)
    assert ui._mg_changed_planes == ({100000} if expected == DONE else set())
    assert solver.call_count == int(bad == 'original')
    assert ui._mg_dismount.call_count == int(bad not in ('popup', 'flying', 'unknown_point', 'mismatch', 'original'))
    ui._verify_minimap_icon_cleared.assert_not_called()
    ui._mg_move_to.assert_not_called()
    ui._mg_safe_exit.assert_not_called()
    ui.interact_until_gone.assert_not_called()
    ui.field_fight.assert_not_called()
    ui.device.click.assert_not_called()
    assert not ui.chest_count


@pytest.mark.parametrize('stage', [True, False])
def test_10195_only_brakes_early_for_the_lookout(monkeypatch, stage):
    from tasks.explore.collectibles import WorldCollectibles
    from tasks.explore.minigames.runner import WorldMinigames
    from tasks.map.route.planner import RouteStop

    ui = WorldMinigames.__new__(WorldMinigames)
    target = minigame_spec(10195).to_route_target()
    if stage:
        target = camp_marker.camp_marker_target(target)
    stop = RouteStop(target.position, 'minigame', target=target)
    previous = ui.FLY_DASH_REMAIN

    def walk(self, via, destination, **kwargs):
        assert destination is stop
        assert self.FLY_DASH_REMAIN == (max(40., previous) if stage else previous)
        return 'timeout'

    monkeypatch.setattr(WorldCollectibles, 'route_walk', walk)
    assert ui.route_walk([], stop) == 'timeout'
    assert ui.FLY_DASH_REMAIN == previous and 'FLY_DASH_REMAIN' not in vars(ui)
