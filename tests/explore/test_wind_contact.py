"""Verify the lower tent independently of PL10194 and recheck PL10191 on the upper ledge."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from assets.explore.marker.asset import MG_MARKER_COMPLETE, MG_MARKER_PENDING
from module.base.button import get_button
from tasks.explore.collectibles import WorldCollectibles
from tasks.explore.minigames import runner, wind_chime as wind, wind_contact as contact
from tasks.explore.minigames.data import minigame_spec
from tasks.map.keywords import Teleport
from tasks.map.resource.const import MINIMAP_CENTER, MINIMAP_CENTER_OFFSET
from tasks.map.resource.resource import load_map
from tasks.map.route.planner import RouteStop
from tasks.map.route.walk import load_walk
from tasks.map.world.world import DONE, FAILED, SKIP


def _session(monkeypatch, pid):
    spec = minigame_spec(pid)
    ui = Mock()
    ui.is_in_main.return_value = ui._has_nav_context.return_value = ui.is_hp_bar.return_value = True
    ui.hp_ratio.return_value = 1.
    ui.appear.return_value = ui.match_white.return_value = False
    ui.is_field_combat.return_value = ui.is_auto_fighting.return_value = ui.is_combo.return_value = False
    ui.is_flying.return_value = ui.is_mounted.return_value = ui.is_field_locked_on.return_value = False
    ui.field_kibo_plates.return_value = []
    ui.field_special_kibo.return_value = None
    ui.nav_flight_clear_of_gates.return_value = True
    ui.nav_gate_at.return_value = ui._mg_is_challenge_hud.return_value = False
    ui.nav_walk.side_effect = load_walk
    ui.nav_height_here.return_value = 144.73 if pid == 10113 else 246.18
    ui.minimap.plane = spec.plane
    ui.minimap.position = Teleport.find(1000002).landing if pid == 10113 else (-92.41, 588.78)
    ui.chest_count = 0
    ui.mg_rest_enabled = ui.is_stop_blocked_by_energy_door.return_value = False
    ui._last_mg_scan_sig = spec.plane, spec.region
    ui._mg_changed_planes = set()
    ui.device.image = np.full((720, 1280, 3), 91, np.uint8)
    ui.fix = SimpleNamespace(plane=spec.plane, position=ui.minimap.position, local=True, similarity=.93, inlier=.8,
                             camera=.5)
    ui.minimap.update.return_value = ui.fix
    monkeypatch.setattr(contact, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(wind, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(runner, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(contact, 'chest_indicators', lambda _: [])
    monkeypatch.setattr(contact, '_close_plate', lambda _: False)
    monkeypatch.setattr(contact, 'enemy_bars', lambda _: [])
    return ui, spec


def _stamp(image, here, spec, asset, dx=0):
    mp = load_map(spec.plane)
    u, v = mp.world_to_image(*spec.pos[:2])
    pu, pv = mp.world_to_image(*here)
    x = round(MINIMAP_CENTER[0] + MINIMAP_CENTER_OFFSET[0] + u - pu) + dx
    y = round(MINIMAP_CENTER[1] + MINIMAP_CENTER_OFFSET[1] + v - pv)
    image[y-10:y+11, x-8:x+9] = get_button(asset).templates[0].image


def _frames(ui, spec, bad=None):
    counter = 0

    def frames(skip_first, **kw):
        nonlocal counter
        assert not skip_first
        for i in range(1 if bad == 'single' else 2):
            counter += 1
            image = np.full((720, 1280, 3), 91, np.uint8)
            image[200:280, 300:460] = 15 if bad == 'frozen' else counter * 50
            asset = MG_MARKER_PENDING if bad == 'pending' or (bad == 'changed' and i) else MG_MARKER_COMPLETE
            if bad not in ('missing', 'upper'):
                _stamp(image, ui.minimap.position, spec, asset, -5 if bad == 'between' else 0)
            if bad in ('upper', 'merged'):
                _stamp(image, ui.minimap.position, minigame_spec(10194), MG_MARKER_COMPLETE)
            ui.device.image = image
            yield None

    return frames


@pytest.mark.parametrize('bad', [
    None, 'single', 'pending', 'missing', 'changed', 'frozen', 'between', 'merged', 'upper', 'upper_floor',
    'other_plane', 'no_nav', 'different_stop', 'wrong_landing', 'lost', 'unknown', 'gate', 'special', 'wild', 'chest',
    'combat', 'mount', 'foreign', 'jp', 'other_object', 'upper_moved',
])
def test_10113_only_the_verified_lower_marker_is_evidence(monkeypatch, bad):
    ui, spec = _session(monkeypatch, 10113)
    target = spec.to_route_target()
    ui.loop.side_effect = _frames(ui, spec, bad)
    if bad == 'upper_floor':
        ui.nav_height_here.return_value = 276.48
    if bad == 'other_plane':
        ui.fix.plane = 101000
    if bad == 'no_nav':
        ui._has_nav_context.return_value = False
    if bad == 'different_stop':
        target = replace(target, height=276.48)
    if bad == 'wrong_landing':
        ui.fix.position = spec.pos[:2]
    if bad == 'lost':
        ui.fix.local = False
    if bad == 'unknown':
        ui.fix.position = None
    if bad == 'gate':
        ui.nav_gate_at.return_value = True
    if bad == 'special':
        ui.field_special_kibo.return_value = ('shiny',)
    if bad == 'wild':
        ui.field_special_kibo.return_value = ('special',)
    if bad == 'chest':
        monkeypatch.setattr(contact, 'chest_indicators', lambda _: [object()])
    if bad == 'combat':
        ui.is_combo.return_value = True
    if bad == 'mount':
        ui.is_mounted.return_value = True
    if bad == 'foreign':
        ui._mg_is_challenge_hud.return_value = True
    if bad == 'jp':
        monkeypatch.setattr(contact, 'game_lang', lambda: 'jp')
    if bad in ('other_object', 'upper_moved'):
        neighbour = minigame_spec(10194)
        rows = [(*spec.pos, spec.wm_id, 6040000), (*neighbour.pos, neighbour.wm_id, 6040000)]
        if bad == 'other_object':
            rows.append((*spec.pos, 9001002, 6040000))
        else:
            rows[1] = (*spec.pos, neighbour.wm_id, 6040000)
        monkeypatch.setattr(contact, 'load_objects', lambda _: SimpleNamespace(rows=lambda kind: rows))
    stop = RouteStop(spec.pos[:2], 'minigame', target=target)
    assert contact.checked_by_node(ui, stop) is (bad is None)
    ui.device.click.assert_not_called()
    ui._mg_move_to.assert_not_called()
    ui.follower_set.assert_not_called()


@pytest.mark.parametrize('bad', [None, 'late_pending', 'expired', 'fallback'])
def test_node_evidence_belongs_to_this_stop_and_must_be_rechecked(monkeypatch, bad):
    ui, spec = _session(monkeypatch, 10113)
    stop = RouteStop(spec.pos[:2], 'minigame', target=spec.to_route_target())
    ui.loop.side_effect = _frames(ui, spec, 'upper' if bad == 'fallback' else None)
    ordinary = Mock(return_value='stuck')
    monkeypatch.setattr(WorldCollectibles, 'route_walk', ordinary)
    if bad == 'fallback':
        ui = runner.WorldMinigames.__new__(runner.WorldMinigames)
        monkeypatch.setattr(contact, 'checked_by_node', lambda *a: False)
    outcome = runner.WorldMinigames.route_walk(ui, [], stop)
    if bad == 'fallback':
        assert outcome == 'stuck'
        ordinary.assert_called_once()
        return
    assert outcome == 'arrive'
    ordinary.assert_not_called()
    if bad == 'late_pending':
        ui.loop.side_effect = _frames(ui, spec, 'pending')
    if bad == 'expired':
        ui._wind_node_review = stop, 0.
    ui._mg_play = lambda spec, solver: solver(spec)
    result = runner.WorldMinigames.collect_minigame(ui, stop)
    assert result == (DONE if bad is None else FAILED)
    assert '_wind_node_review' not in vars(ui)
    assert ui._mg_checked_wind == (spec.id if bad is None else None)
    ui._verify_minimap_icon_cleared.assert_not_called()
    ui._mg_move_to.assert_not_called()
    ui.device.click.assert_not_called()
    assert not ui.chest_count


@pytest.mark.parametrize('pl', [10113, 10191, 10114, 20215, 20219])
@pytest.mark.parametrize('risk', ['plate', 'special', 'enemy', 'late_plate', 'none'])
def test_investigation_never_taps_or_approaches_through_a_plate(monkeypatch, pl, risk):
    ui, spec = _session(monkeypatch, pl)
    starter, = spec.objects_by_spawner(6021220)
    pos = spec.object_world_pos(starter)
    ui.fix.position = pos[:2]
    ui.nav_height_here.return_value = pos[2]
    ui.loop.side_effect = lambda **kw: range(2)
    if risk == 'plate':
        ui.field_kibo_plates.return_value = [object()]
    if risk == 'late_plate':
        ui.field_kibo_plates.side_effect = [[], [object()]]
    if risk == 'special':
        ui.field_special_kibo.return_value = ('special',)
    if risk == 'enemy':
        monkeypatch.setattr(contact, 'enemy_bars', lambda _: [object()])
    monkeypatch.setattr(runner, 'find_safe_interact_row', lambda *a, **k: ('调查', 'investigate'))
    # A blank view on the two-layer island must not turn a generic
    # investigation prompt into a confirmed wind-chime interaction.
    # A passive wild kibo plate does not block the interaction (12-15 06:02 PL10113, 06:07 PL20215).
    accepted = risk in ('none', 'plate', 'late_plate')
    assert wind.start_trail(ui, spec, starter) == (True if accepted else SKIP)
    assert ui.device.click.call_count == int(accepted)
    ui._mg_move_to.assert_not_called()
    ui._mg_face_nearby.assert_not_called()
    ui.follower_set.assert_not_called()


def test_10113_the_two_tent_read_at_the_node_records_the_prior_clear(monkeypatch):
    # 12-16 15:40: 10113's tent is ticked next to 10194's pending one; completed_marker cannot read the overlap.
    ui, spec = _session(monkeypatch, 10113)
    stop = RouteStop(spec.pos[:2], 'minigame', target=spec.to_route_target())
    ui.minimap.position = (293.9, -337.6)
    ordinary = Mock(return_value='stuck')
    monkeypatch.setattr(WorldCollectibles, 'route_walk', ordinary)
    monkeypatch.setattr(contact, 'checked_by_node', lambda *a: False)
    monkeypatch.setattr(contact, 'read_lower_tick', lambda *a: True)
    assert runner.WorldMinigames.route_walk(ui, [], stop) == 'arrive'
    ordinary.assert_not_called()
    ui._mg_play = lambda spec, solver: solver(spec)
    assert runner.WorldMinigames.collect_minigame(ui, stop) == DONE
    ui._mg_move_to.assert_not_called()
    ui.device.click.assert_not_called()
