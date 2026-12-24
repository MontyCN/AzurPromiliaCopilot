"""Reproduce the two-metre PL11004 marker below the player on the delivery screen."""
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from assets.explore.asset import MG_SUBMAP_CHALLENGE_CHECK
from tasks.chest.indicator import ChestIndicator, indicator_position
from tasks.explore.minigames import camps, escort
from tasks.explore.minigames.data import minigame_spec
from tasks.map.keywords import WorldInteraction_23, WorldInteraction_24
from tasks.map.route.walk import load_walk
from tasks.map.world.world import DONE, FAILED


def _session(monkeypatch, bad=None, *, left=False):
    spec = minigame_spec(11004 if bad != 'other' else 11008)
    ui = Mock()
    ui.chest_count = 0
    ui.minimap.position = (-443.37, -118.57) if left else (-443.42, -118.71)
    ui.nav_walk.side_effect = load_walk
    ui._has_nav_context.return_value = ui.is_in_main.return_value = True
    ui.is_field_combat.return_value = ui.is_auto_fighting.return_value = ui.is_combo.return_value = False
    ui.is_flying.return_value = ui.is_mounted.return_value = False
    ui._mg_is_challenge_hud.return_value = ui.match_white.return_value = False
    ui.interact_until_gone.return_value = bad != 'stays'
    index = 0

    def frames(skip_first, **kw):
        nonlocal index
        assert not skip_first
        for index in range(1, 2 if bad == 'single' else 3):
            image = np.full((720, 1280, 3), 70, np.uint8)
            image[270:302, 492:532] = 100 if bad == 'frozen' else index * 75
            if left:
                if bad != 'no_glow':
                    image[494:533, 287:350] = (242, 188, 80)
                if bad != 'left_edge':
                    image[556:558, 371:411] = (255, 247, 232)
                if bad != 'right_edge':
                    image[511:513, 456:496] = (255, 247, 232)
                if bad != 'corner':
                    image[518:520, 506:546] = (255, 247, 232)
            elif bad != 'no_glow':
                image[524:555, 544:618] = (242, 188, 80)
            if not left and bad != 'left_edge':
                image[573:575, 644:677] = (255, 247, 232)
            if not left and bad != 'right_edge':
                image[545:547, 718:758] = (255, 247, 232)
            ui.device.image = image
            yield None

    def fix(*a, **k):
        pos = ui.minimap.position
        if index == 2:
            pos = {'drift': (-443.27, -118.98), 'far': (-444.1, -119.25)}.get(bad, pos)
        yaw = {'camera': 210., 'wrong_side': 256., 'off_axis': 222.}.get(bad, 228.4 if left else 260.)
        return SimpleNamespace(position=pos, local=bad != 'global', camera=yaw,
                               plane=101000 if bad == 'plane' else 100000, similarity=.935, inlier=.85)

    def markers(_):
        x, y = (426, 565) if left else (698, 595)
        marker = ChestIndicator((x, 310 if bad == 'high' else y), 3 if bad == 'distance' else 2,
                                'right' if bad == 'edge_arrow' else '')
        return [marker] * (2 if bad == 'two_markers' else 0 if bad == 'missing' else 1)

    def rows(_):
        row = SimpleNamespace(ocr_text='打开' if bad == 'text' else '开启宝箱',
                              matched_keyword=WorldInteraction_24 if bad == 'keyword' else WorldInteraction_23,
                              center=(809, 400) if bad == 'offset' else (809, 364))
        return [row] * (2 if bad == 'rows' else 0 if bad == 'empty' else 1)

    ui.loop.side_effect = frames
    ui.minimap.update.side_effect = fix
    ui.appear.side_effect = lambda button: index == 2 and (
        (bad == 'popup' and button == escort.POPUP_CONFIRM)
        or (bad == 'objective' and button == MG_SUBMAP_CHALLENGE_CHECK))
    ui.field_special_kibo.side_effect = lambda: 'special' if bad == 'special' and index == 2 else None
    ui.field_kibo_plates.side_effect = lambda: [object()] if bad == 'wild' and index == 2 else []
    ui.nav_flight_clear_of_gates.return_value = bad != 'gate'
    ui.interact_rows.side_effect = rows
    monkeypatch.setattr(escort, 'game_lang', lambda: 'jp' if bad == 'jp' else 'cn')
    monkeypatch.setattr(escort, 'chest_indicators', markers)
    monkeypatch.setattr(camps, '_close_plate', lambda _: bad == 'large' and index == 2)
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda _: [1] if bad == 'bars' and index == 2 else [])
    if bad == 'layer':
        monkeypatch.setattr('tasks.explore.minigames.cage_route._floor', lambda *a: 137.)
    return ui, spec


def test_11004_delivery_stops_on_a_solid_lid_facing_away(monkeypatch):
    import math

    ui, spec = _session(monkeypatch)
    target = spec.object_world_pos(spec.objects_by_tag('chest')[0])[:2]
    here = ui.minimap.position
    marker = ChestIndicator((698, 595), 2)
    assert math.dist(target, here) == pytest.approx(1.905, abs=.01)
    # Held at the bottom of the view: between the camera and her
    assert math.dist(target, indicator_position(marker, here, 257.)) < .15
    ui._mg_move_to.return_value = False
    assert escort.claim_escort_chest(ui, spec)
    ui._mg_move_to.assert_called_once()
    ui.interact_until_gone.assert_called_once_with(escort.CHEST_INTERACTIONS, wait=2., taps=1, settle=.6)
    assert ui.chest_count == 1


@pytest.mark.parametrize('bad', [
    None, 'left_edge', 'right_edge', 'corner', 'no_glow', 'single', 'frozen', 'empty', 'keyword', 'rows',
    'missing', 'high', 'edge_arrow', 'two_markers', 'off_axis', 'wrong_side', 'drift', 'stays', 'popup', 'wild',
])
def test_11004_delivery_left_marker_at_181cm(monkeypatch, bad):
    import math

    ui, spec = _session(monkeypatch, bad, left=True)
    target = spec.object_world_pos(spec.objects_by_tag('chest')[0])[:2]
    here = ui.minimap.position
    marker = ChestIndicator((426, 565), 2)
    assert math.dist(target, here) == pytest.approx(1.812, abs=.01)
    assert math.dist(target, indicator_position(marker, here, 225.4)) < .3
    assert escort._delivery_ray_matches(marker, here, 228.4, target)
    assert escort.claim_delivery_chest_here(ui, spec) is (bad is None)
    assert ui.chest_count == int(bad is None)
    assert ui.interact_until_gone.call_count == int(bad in ('stays', None))
    ui._mg_move_to.assert_not_called()
    ui.camera_set.assert_not_called()
    ui.field_fight.assert_not_called()


@pytest.mark.parametrize('bad', [
    'other', 'jp', 'single', 'frozen', 'plane', 'global', 'camera', 'drift', 'far', 'gate', 'layer',
    'no_glow', 'left_edge', 'right_edge', 'high', 'distance', 'edge_arrow', 'two_markers', 'missing',
    'text', 'keyword', 'rows', 'empty', 'offset', 'popup', 'objective', 'special', 'wild', 'large', 'bars',
    'stays', None,
])
def test_11004_in_place_recovery_needs_current_reward_evidence(monkeypatch, bad):
    ui, spec = _session(monkeypatch, bad)
    assert escort.claim_delivery_chest_here(ui, spec) is (bad is None)
    assert ui.chest_count == int(bad is None)
    assert ui.interact_until_gone.call_count == int(bad in ('stays', None))
    ui._mg_move_to.assert_not_called()
    ui.camera_set.assert_not_called()
    ui.field_fight.assert_not_called()


@pytest.mark.parametrize('bad', ['missing', 'objective', 'wild', None])
def test_11004_at_the_delivery_site_does_not_restart_the_rescue(monkeypatch, bad):
    ui, spec = _session(monkeypatch, bad)
    assert escort.chick_escort(ui, spec) == (FAILED if bad else DONE)
    ui._mg_move_to.assert_not_called()
    ui.field_fight.assert_not_called()
    assert ui.chest_count == int(bad is None)
