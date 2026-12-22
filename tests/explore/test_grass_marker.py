"""Recheck PL20261 from a measured point without substituting a neighbouring tent."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from assets.explore.marker.asset import MG_MARKER_COMPLETE, MG_MARKER_PENDING
from assets.explore.nest_pin.asset import MG_NEST_DISTANCE_STAR
from module.base.button import get_button
from tasks.explore.minigames import grass_marker as grass
from tasks.explore.minigames import runner
from tasks.explore.minigames.data import minigame_spec
from tasks.map.minimap.minimap import MinimapResult
from tasks.map.resource.const import MINIMAP_CENTER, MINIMAP_CENTER_OFFSET
from tasks.map.resource.resource import load_map
from tasks.map.route.planner import RouteStop
from tasks.map.route.walk import load_walk
from tasks.map.world.world import DONE, FAILED, SKIP


def _session(monkeypatch, states=(True, True), bad=None, prompts=((), ())):
    spec = minigame_spec(20261)
    ui = Mock()
    ui.chest_count = 0
    ui.mg_rest_enabled = ui.is_stop_blocked_by_energy_door.return_value = False
    ui._last_mg_scan_sig = spec.plane, spec.region
    ui._mg_changed_planes = set()
    ui.solver_for_type.return_value = lambda spec: runner.WorldMinigames.solve_t11_pointing_grass(ui, spec)
    ui.nav_walk.side_effect = load_walk
    ui.nav_flight_clear_of_gates.return_value = bad != 'wall'
    ui.nav_gate_at.side_effect = lambda plane, p: bad == 'gate' and p == grass.LOOKOUT
    ui.nav_height_here.side_effect = lambda p: 210. if bad == 'height' else 233.7
    ui.is_in_main.return_value = ui._has_nav_context.return_value = True
    ui.is_auto_fighting.return_value = ui.is_combo.return_value = False
    ui._mg_is_challenge_hud.return_value = bad == 'hud'
    ui.is_flying.return_value = ui.is_mounted.return_value = False
    ui.is_field_combat.return_value = bad == 'combat'
    ui.field_special_kibo.side_effect = lambda: 'rare' if bad == 'special' and ui.away else None
    ui.field_kibo_plates.return_value = []
    ui.match_multi.return_value = []
    ui.appear.side_effect = lambda a, **kw: bad == 'popup' and a == grass.POPUP_CONFIRM
    ui._mg_target_above_ground.return_value = 0.
    ui._mg_sprint_batch.return_value = True
    ui._mg_claim_all_rewards.return_value = FAILED
    ui.away = False
    ui._mg_checked_grass = spec.id  # An old success must not leak into a later call.

    def move(plane, dest, **kw):
        assert plane == spec.plane and not kw['allow_fly']
        ui.away = dest[:2] == grass.LOOKOUT
        return bad != 'stalled' or not ui.away

    ui._mg_move_to.side_effect = move
    mp = load_map(spec.plane)

    def frames(skip_first, **kw):
        assert not skip_first
        for i, state in enumerate(states if ui.away else prompts):
            point = grass.LOOKOUT if ui.away else (544.1, 164.43)
            if ui.away and bad == 'drift' and i:
                point = point[0] + .7, point[1]
            ui.minimap.update.return_value = MinimapResult(
                position=point, plane=100000 if bad == 'plane' else spec.plane,
                similarity=.67 if bad == 'weak' else .94, inlier=.73, local=bad != 'global')
            image = np.full((720, 1280, 3), (82, 124, 98), np.uint8)
            image[220:240, 400:450] = 50 if bad == 'frozen' and ui.away else 50 + i
            ui.texts = (('调查',) if bad == 'other_menu' else ()) if ui.away else state
            if ui.away and state is not None:
                u, v = mp.world_to_image(*spec.pos[:2])
                pu, pv = mp.world_to_image(*point)
                x = round(MINIMAP_CENTER[0] + MINIMAP_CENTER_OFFSET[0] + u - pu)
                y = round(MINIMAP_CENTER[1] + MINIMAP_CENTER_OFFSET[1] + v - pv)
                if bad == 'neighbour':
                    x += 16
                icon = MG_MARKER_COMPLETE if state else MG_MARKER_PENDING
                image[y-10:y+11, x-8:x+9] = get_button(icon).templates[0].image
            ui.device.image = image
            yield None

    ui.loop.side_effect = frames
    monkeypatch.setattr(grass, '_close_plate', lambda _: bad == 'plate')
    monkeypatch.setattr(grass, 'enemy_bars', lambda _: [1] if bad == 'enemy' else [])
    monkeypatch.setattr(grass, 'chest_indicators', lambda _: [1] if bad == 'chest' else [])
    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', lambda _: [
        SimpleNamespace(ocr_text=t, button=t, center=(805, 364)) for t in ui.texts])
    return ui, spec


def _collect(ui, spec):
    stop = RouteStop(spec.pos[:2], 'minigame', target=spec.to_route_target())
    ui._mg_play = lambda spec, solver: solver(spec)
    return runner.WorldMinigames.collect_minigame(ui, stop)


@pytest.mark.parametrize('states, expected', [
    ((True, True), DONE), ((False, False), FAILED), ((None, None), FAILED),
    ((True,), FAILED), ((True, None, True), FAILED), ((True, False), FAILED),
])
def test_20261_no_prompt_requires_two_positive_ticks_at_the_original_marker(monkeypatch, states, expected):
    ui, spec = _session(monkeypatch, states)
    assert _collect(ui, spec) == expected
    assert ui._mg_checked_grass == (spec.id if expected == DONE else None)
    assert ui._mg_changed_planes == ({spec.plane} if expected == DONE else set())
    assert not ui.chest_count and not ui.device.click.called
    assert ui._mg_move_to.call_count == 2 and ui._mg_move_to.call_args.args[1][:2] == grass.LOOKOUT
    ui._mg_trigger_prompt.assert_not_called()
    ui._verify_minimap_icon_cleared.assert_not_called()
    ui._mg_sprint_batch.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()


@pytest.mark.parametrize('bad', [
    'neighbour', 'frozen', 'gate', 'wall', 'height', 'global', 'plane', 'weak', 'hud', 'combat', 'popup',
    'enemy', 'special', 'stalled', 'drift', 'other_menu', 'plate', 'chest', 'nearby', 'cliff',
    'missing_marker', 'other_object', 'shifted_marker',
])
def test_20261_no_completion_on_unverified_evidence(monkeypatch, bad):
    ui, spec = _session(monkeypatch, bad=bad)
    if bad == 'nearby':
        monkeypatch.setattr(grass, 'minigame_specs', lambda _: [spec, replace(spec, id=20262)])
    elif bad in ('missing_marker', 'other_object', 'shifted_marker'):
        x, z, y = spec.pos
        rows = [] if bad == 'missing_marker' else [(x + int(bad == 'shifted_marker'), z, y, spec.wm_id, 6040000)]
        if bad == 'other_object':
            rows.append((x, z + 1., y, 42, 6040000))
        monkeypatch.setattr(grass, 'load_objects', lambda _: SimpleNamespace(objects={'challenge': rows}))
    elif bad == 'cliff':
        monkeypatch.setattr(grass, '_clear_pad', lambda *args: False)
    assert _collect(ui, spec) != DONE
    assert ui._mg_checked_grass is None and not ui.chest_count
    assert not ui.device.click.called and not ui._mg_claim_all_rewards.called
    if bad in ('gate', 'nearby', 'wall', 'cliff', 'combat', 'chest'):
        assert not ui.away


@pytest.mark.parametrize('prompts, started', [
    ((('调查',), ('调查',)), True), ((('调查',), ()), False), ((('调查并购买',), ('调查并购买',)), False),
    ((('调查', '交谈'), ('调查', '交谈')), False),
])
def test_20261_only_exact_investigation_pair_starts_trail_without_claiming_success(monkeypatch, prompts, started):
    ui, spec = _session(monkeypatch, prompts=prompts)
    assert _collect(ui, spec) != DONE
    assert bool(ui._mg_sprint_batch.called) == started
    assert bool(ui._mg_claim_all_rewards.called) == started
    assert not ui.away and ui._mg_checked_grass is None
    assert [c.args for c in ui.device.click.call_args_list] == ([('调查',)] if started else [])


def test_20261_never_override_other_or_scored_or_jp_routes(monkeypatch):
    ui, spec = _session(monkeypatch)
    assert grass.investigate_or_verify(ui, minigame_spec(20262)) == SKIP
    assert grass.investigate_or_verify(ui, replace(spec, scores=(1, 2, 3))) == SKIP
    monkeypatch.setattr(grass, 'game_lang', lambda: 'jp')
    assert grass.investigate_or_verify(ui, spec) == SKIP
    ui.loop.assert_not_called()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('bad', [
    'nearby_action', 'missing_star', 'misaligned', 'distance_only', 'stray_letter', 'weak', 'wrong_size',
    'normal_row', 'changed_distance', 'missing_second_pin', 'no_tick', 'one_tick', 'pending', 'neighbour',
    'frozen', 'reencoded', 'special', 'enemy', 'other_chest', None,
])
def test_lookout_distance_needs_an_aligned_star_and_both_completion_ticks(monkeypatch, bad):
    states = {'no_tick': (None, None), 'one_tick': (True,), 'pending': (False, False)}.get(bad, (True, True))
    ui, spec = _session(monkeypatch, states, bad='chest' if bad == 'other_chest' else bad)
    template = get_button(MG_NEST_DISTANCE_STAR).templates[0].image
    reads = 0

    def detect(image):
        nonlocal reads
        if not ui.away:
            return []
        reads += 1
        if bad not in ('frozen', 'reencoded'):
            image[164:240, 278:347] = reads * 50
        if bad == 'missing_second_pin' and reads == 2:
            return []
        if bad != 'missing_star':
            left = 943 if bad == 'misaligned' else 938
            image[219:251, left:left+32] = template
        label = '927m'
        if bad == 'distance_only':
            label = '927'
        if bad == 'stray_letter':
            label = '927m调查'
        if bad == 'changed_distance' and reads == 2:
            label = '928m'
        pin = SimpleNamespace(ocr_text=label, center=(955, 269), score=.998, box=(933, 258, 977, 280))
        if bad == 'weak':
            pin.score = .8
        if bad == 'normal_row':
            pin.center = (805, 364)
        if bad == 'wrong_size':
            pin.box = (909, 258, 990, 280)
        if bad == 'nearby_action':
            return [pin, SimpleNamespace(center=(805, 364), ocr_text='调查')]
        return [pin]

    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', detect)
    result = _collect(ui, spec)
    assert (result == DONE) == (bad is None)
    assert ui._mg_checked_grass == (spec.id if bad is None else None)
    if bad is None:
        assert reads == 2
    assert not ui.chest_count and not ui.device.click.called
    ui._mg_claim_all_rewards.assert_not_called()
    ui._mg_sprint_batch.assert_not_called()


def test_tracking_pin_cannot_be_ignored_at_the_starting_grass(monkeypatch):
    ui, spec = _session(monkeypatch)
    template = get_button(MG_NEST_DISTANCE_STAR).templates[0].image

    def detect(image):
        image[219:251, 938:970] = template
        return [SimpleNamespace(ocr_text='927m', center=(955, 269), score=.998, box=(933, 258, 977, 280))]

    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', detect)
    assert _collect(ui, spec) != DONE
    assert not ui.away and not ui.device.click.called
    assert ui._mg_checked_grass is None
