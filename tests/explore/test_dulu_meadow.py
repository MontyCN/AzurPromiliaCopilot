"""PL20111: an untouched 59 m marker and a near Dulu whose position changes with a bad cone."""
import math
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, call

import numpy as np
import pytest

from tasks.explore.minigames import camps, dulu, dulu_meadow as field, escort
from tasks.explore.minigames.data import minigame_spec
from tasks.map.route.walk import load_walk
from tasks.map.world.world import FAILED
from tests.explore.test_minigame_escort import _ui

REAR = (880.8, 1294.98)
NEAR_MARK = dulu.ChestIndicator((577, 300), 9)
WEST_MARK = dulu.ChestIndicator((691, 252), 59)
NORTH_MARK = dulu.ChestIndicator((990, 268), 30)


def _fix(here=REAR, camera=241.4):
    return SimpleNamespace(plane=101000, position=here, camera=camera, local=True, similarity=.985, inlier=.575)


@pytest.fixture
def scene(monkeypatch):
    spec = minigame_spec(20111)
    props = [spec.object_world_pos(o)[:2] for o in spec.objects_by_spawner(6040750, 6021850)]
    ui = _ui(spec)
    ui.nav_walk = load_walk
    ui.nav_flight_clear_of_gates = lambda *a: True
    ui.minimap.position = REAR
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    ui.camera_set = Mock()
    ui.is_auto_fighting = ui.is_combo = lambda: False
    ui.field_kibo_plates = lambda: []
    ui.map_camera = None
    monkeypatch.setattr(camps, '_close_plate', lambda _: False)
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda _: [])
    monkeypatch.setattr(dulu, '_step', Mock())
    return spec, props, ui


@pytest.mark.parametrize('bad', [
    None, 'reversed', 'third', 'duplicate', 'near_only', 'far_only', 'no_west', 'third_moved',
    'wrong_side', 'overlap', 'ambiguous', 'edge', 'late', 'global', 'weak', 'wrong_plane',
])
def test_reference_must_be_separate_unmoved_and_distinguishable_from_the_third_animal(bad):
    fix = _fix()
    pair = [NEAR_MARK, WEST_MARK]
    if bad == 'reversed':
        pair.reverse()
    if bad == 'third':
        pair.append(NORTH_MARK)
    if bad == 'duplicate':
        pair.append(WEST_MARK)
    if bad == 'near_only':
        pair.pop()
    if bad == 'far_only':
        pair.pop(0)
    if bad == 'no_west':
        pair[1] = NORTH_MARK
    if bad == 'third_moved':
        pair.append(replace(NORTH_MARK, distance=26))
    if bad == 'wrong_side':
        pair[0] = replace(NEAR_MARK, side='right')
    if bad == 'overlap':
        pair[0] = replace(NEAR_MARK, point=(690, 263))
    if bad == 'ambiguous':
        pair.append(replace(NEAR_MARK, distance=7))
    if bad == 'edge':
        pair[1] = replace(WEST_MARK, point=(1050, 298))
    if bad == 'late':
        fix.position = (854.31, 1289.74)
    if bad == 'global':
        fix.local = False
    if bad == 'weak':
        fix.inlier = .3
    if bad == 'wrong_plane':
        fix.plane = 100000
    angle = field.western_pair(pair, fix)
    if not bad or bad in ('reversed', 'third'):
        assert angle == pytest.approx(282.72, abs=.05)
        assert math.dist(dulu._herd_position(NEAR_MARK, REAR, fix.camera), field.FIRST[:2]) > 8.
        assert math.dist(dulu._herd_position(NEAR_MARK, REAR, angle), field.FIRST[:2]) < 3.
    else:
        assert angle is None


@pytest.mark.parametrize('bad', [
    None, 'frozen', 'stale', 'one', 'missing', 'near_shift', 'far_shift', 'mounted', 'battle',
    'special', 'plate', 'enemy', 'global', 'no_hud',
])
def test_083044_stable_real_discs_despite_the_43_degree_cone_change(scene, monkeypatch, bad):
    spec, _, ui = scene
    ui.minimap.update = Mock(side_effect=[_fix(camera=284.5), _fix(camera=241.4)])
    first = [NEAR_MARK, WEST_MARK]
    second = first.copy()
    if bad == 'missing':
        second.pop()
    if bad == 'near_shift':
        second[0] = replace(NEAR_MARK, point=(735, 302))
    if bad == 'far_shift':
        second[1] = replace(WEST_MARK, point=(829, 250))
    monkeypatch.setattr(dulu, '_markers', Mock(side_effect=[first, second]))
    if bad == 'special':
        ui.field_special_kibo = lambda: 'rare'
    if bad == 'plate':
        ui.field_kibo_plates = lambda: [1]
    if bad == 'enemy':
        monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda _: [1])
    if bad == 'battle':
        ui.is_field_combat = lambda: True
    if bad == 'mounted':
        ui.is_mounted = lambda: True
    if bad == 'global':
        fix = _fix()
        fix.local = False
        ui.minimap.update.side_effect = [fix]
    if bad == 'no_hud':
        monkeypatch.setattr(dulu, 'escort_hud', lambda _: False)

    def frames(**kw):
        for tick in (80, 146):
            ui.device.image[120:280, 260:490] = 80 if bad == 'frozen' else 0 if bad == 'stale' else tick
            yield None
            if bad == 'one':
                break

    ui.loop = frames
    point, turn = dulu._observe(ui, field.FIRST[:2], field.WEST, rear_spec=spec)
    if bad is None:
        assert point == pytest.approx((871.8, 1294.86), abs=.02)
        assert ui.map_camera == pytest.approx(279.72, abs=.05)
    else:
        assert point is None
    assert turn is None
    dulu._step.assert_not_called()
    ui.camera_set.assert_not_called()


@pytest.mark.parametrize('bad', [None, 'other', 'stale', 'jp', 'second', 'third', 'pen', 'props'])
def test_only_the_original_first_animal_can_use_the_western_reference(scene, monkeypatch, bad):
    spec, props, _ = scene
    if bad == 'other':
        spec = minigame_spec(12054)
    if bad == 'stale':
        spec = replace(spec, objects=spec.objects[:-1])
    if bad == 'jp':
        monkeypatch.setattr(field, 'game_lang', lambda: 'jp')
    if bad == 'props':
        props.pop()
    spawn = {'second': field.WEST, 'third': field.NORTH}.get(bad, field.FIRST)
    assert field.first_meadow(spec, spawn, spec.pos if bad == 'pen' else field.PEN, props) is (bad is None)


@pytest.mark.parametrize('here,animal,aim', [
    ((863.231, 1297.155), (854.24, 1297.593), (849.422, 1303.698)),
    ((862.57, 1293.846), (854.282, 1297.357), (849.434, 1303.686)),
    ((849.904, 1288.047), (848.672, 1296.966), (848.223, 1302.987)),
    ((848.512, 1293.168), (843.391, 1300.573), (848.929, 1302.527)),
])
def test_obstructed_entry_only_allows_another_look(scene, here, animal, aim):
    spec, props, ui = scene
    assert not field.clear_entry(ui, spec, here, animal, aim, props)


def test_an_opposite_arc_must_not_turn_into_a_drive():
    here, animal = (862.57, 1293.846), (854.282, 1297.357)
    assert field.would_scatter(here, animal, (856.647, 1295.829))
    assert not field.would_scatter((863.231, 1297.155), (854.24, 1297.593), (860.287, 1290.927))


@pytest.mark.parametrize('bad', [None, 'gate', 'water', 'missing', 'shift'])
def test_an_already_aligned_clear_entrance_still_uses_normal_delivery_confirmation(scene, monkeypatch, bad):
    spec, props, ui = scene
    ui.minimap.position = (844.1, 1292.15)
    animal = (846.309, 1298.03)
    aim = field.PEN
    if bad == 'gate':
        ui.nav_flight_clear_of_gates = lambda *a: False
    if bad == 'water':
        ui.minimap.position = (843.57, 1291.59)
    if bad == 'missing':
        ui.nav_walk = lambda _: None
    if bad == 'shift':
        aim = (845., 1301.)
    assert field.clear_entry(ui, spec, ui.minimap.position, animal, aim, props) is (not bad)
    if bad:
        return
    # This is only an acceptance test of the measured ground corridor.
    # No route is inferred from this constructed rear position.
    monkeypatch.setattr(dulu, '_reacquire', Mock(return_value=animal))
    delivered = Mock(return_value=True)
    assert dulu.drive_dulu(ui, field.FIRST, field.PEN, props=props, budget=SimpleNamespace(reached=lambda: False),
                           delivered=delivered, meadow=spec)
    dulu._step.assert_called_once()
    delivered.assert_called_once()


def test_keep_the_first_three_verified_drives_then_review_without_crossing_the_boxes(scene, monkeypatch):
    spec, props, ui = scene
    seen = iter([
        ((880.888, 1294.807), (871.225, 1297.375)),
        ((874.851, 1297.151), (865.861, 1297.6)),
        ((869.02, 1296.322), (860.155, 1297.873)),
        ((863.231, 1297.155), (854.24, 1297.593)),
    ])

    def acquire(main, expected, budget, reference, rear_spec):
        assert reference == field.WEST and rear_spec == spec
        main.minimap.position, point = next(seen)
        return point

    monkeypatch.setattr(dulu, '_reacquire', acquire)
    monkeypatch.setattr(dulu, '_observe', Mock(return_value=((854.24, 1297.593), None)))
    delivered = Mock(return_value=False)
    assert not dulu.drive_dulu(ui, field.FIRST, field.PEN, budget=SimpleNamespace(reached=lambda: False),
                               props=props, delivered=delivered, meadow=spec)
    assert dulu._step.call_count == delivered.call_count == 3
    targets = [a.args[2] for a in dulu._step.call_args_list]
    for actual, expected in zip(targets, [(874.176, 1296.839), (868.779, 1296.902), (862.983, 1296.871)]):
        assert actual == pytest.approx(expected, abs=.002)
    ui.camera_set.assert_called_once()
    dulu._observe.assert_called_once()


def test_only_the_first_route_passes_its_meadow_spec(scene, monkeypatch):
    spec, _, ui = scene
    ui._mg_move_to = Mock(return_value=True)
    ui._mg_sprint_batch = Mock(return_value=True)
    ui._mg_trigger_prompt = Mock(return_value='对话')
    monkeypatch.setattr(escort, '_start_herd', Mock(return_value=True))
    monkeypatch.setattr(escort, 'drive_dulu', Mock(side_effect=[True, False]))
    assert escort.dulu_herding(ui, spec) == FAILED
    calls = escort.drive_dulu.call_args_list
    assert len(calls) == 2 and calls[0].kwargs['meadow'] == spec and 'meadow' not in calls[1].kwargs
    assert escort._start_herd.call_args_list == [call(ui, spec, 3)]


def test_backs_off_from_the_dulu_instead_of_ending_the_drive(scene, monkeypatch):
    # 12-20 01:50:38-47 20111: the Dulu 8.3 m off the pen, the player 3.7 m behind it, every arc crossed its flight
    # zone and the review ended a working drive
    spec, props, ui = scene
    seen = iter([((864.286, 1298.169), (855.341, 1297.211))])

    def acquire(main, expected, budget, reference, rear_spec):
        point = next(seen, None)
        if point is None:
            return None
        main.minimap.position, animal = point
        return animal

    monkeypatch.setattr(dulu, '_reacquire', acquire)
    here, animal = (859.31, 1295.54), (855.923, 1298.191)

    def observe(*a, **kw):
        ui.minimap.position = here
        return animal, None

    monkeypatch.setattr(dulu, '_observe', observe)
    monkeypatch.setattr(dulu, '_lineup', lambda *a, **kw: (861.5, 1291.0))
    monkeypatch.setattr(field, 'would_scatter', lambda *a: True)
    delivered = Mock(return_value=False)
    dulu.drive_dulu(ui, field.FIRST, field.PEN, budget=SimpleNamespace(reached=lambda: False), props=props,
                    delivered=delivered, meadow=spec)
    backs = [c.args[2] for c in dulu._step.call_args_list]
    assert backs and math.dist(backs[-1], animal) == pytest.approx(10.5, abs=.01)
    # straight away from the Dulu, away from the pen
    assert math.dist(backs[-1], field.PEN[:2]) > math.dist(here, field.PEN[:2])


def test_backs_off_from_8_7_m_as_well(scene, monkeypatch):
    # 12-20 13:16:04 (run 34): the review left the player 8.7 m from the Dulu, the arc still crossed its zone
    spec, props, ui = scene
    seen = iter([((863.428, 1297.246), (855.43, 1297.249))])

    def acquire(main, expected, budget, reference, rear_spec):
        point = next(seen, None)
        if point is None:
            return None
        main.minimap.position, animal = point
        return animal

    monkeypatch.setattr(dulu, '_reacquire', acquire)
    here, animal = (863.41, 1293.0), (856.185, 1297.841)

    def observe(*a, **kw):
        ui.minimap.position = here
        return animal, None

    monkeypatch.setattr(dulu, '_observe', observe)
    monkeypatch.setattr(dulu, '_lineup', lambda *a, **kw: (864.0, 1290.0))
    monkeypatch.setattr(field, 'would_scatter', lambda *a: True)
    dulu.drive_dulu(ui, field.FIRST, field.PEN, budget=SimpleNamespace(reached=lambda: False), props=props,
                    delivered=Mock(return_value=False), meadow=spec)
    backs = [c.args[2] for c in dulu._step.call_args_list]
    assert backs and math.dist(backs[-1], animal) == pytest.approx(10.5, abs=.01)
