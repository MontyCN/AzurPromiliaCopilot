"""PL12054 first drive. A stop on the west bank and a single pan for overlapping edge hints."""
import math
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from tasks.explore.minigames import dulu, dulu_flank as flank, dulu_overlap as overlap, escort
from tasks.explore.minigames.cage_route import _floor
from tasks.explore.minigames.data import minigame_spec
from tasks.map.control.waypoint import GotoController
from tasks.map.route.walk import load_walk


@pytest.fixture
def herd(monkeypatch):
    ui = Mock()
    walk = load_walk(100000)
    ui.nav_walk.return_value = walk
    ui._has_nav_context.return_value = ui.nav_flight_clear_of_gates.return_value = True
    ui.nav_gate_at.return_value = False
    ui.nav_height_here.return_value = 120.28
    ui.joystick = nullcontext()
    ui.joystick.is_down = False
    ui.joystick.camera_turn = Mock()
    ui.is_in_main.return_value = ui.is_hp_bar.return_value = True
    ui.appear.return_value = ui.is_field_combat.return_value = ui.is_auto_fighting.return_value = False
    ui.is_mounted.return_value = ui.is_flying.return_value = ui.is_field_locked_on.return_value = False
    ui.is_combo.return_value = False
    ui.field_special_kibo.return_value = None
    ui.field_kibo_plates.return_value = []
    ui.hp_ratio.return_value = 1.
    ui.minimap.plane = 100000
    ui.minimap.position = (-1.17, -495.39)
    ui.minimap.update.side_effect = lambda *a, **k: SimpleNamespace(
        plane=ui.minimap.plane, position=ui.minimap.position, local=True, camera=ui.camera,
        similarity=.96, inlier=.82)
    ui.camera = 26.
    ui.frames = ui.turns = 0
    ui.positions = []
    ui.budget.reached.return_value = False
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)

    def fresh(**kw):
        assert not kw['skip_first']
        for _ in range(4):
            ui.frames += 1
            ui.device.image[120:280, 280:350] = 45 if ui.frames % 2 else 215
            yield None

    def advance(obj, heading, gap):
        distance = min(3.9, gap - 1.65) + 1.35 if gap >= 2.7 else min(1.235, gap - .85) + .3
        assert obj is ui and 0 < distance < 6.
        angle = math.radians(heading + ui.camera + GotoController.CONE_OFFSET)
        x, z = ui.minimap.position
        ui.minimap.position = (x + distance * math.sin(angle), z + distance * math.cos(angle))
        ui.positions.append(ui.minimap.position)

    ui.loop.side_effect = fresh
    spec = minigame_spec(12054)
    props = [spec.object_world_pos(o)[:2] for o in spec.objects_by_spawner(6040750, 6021850)]
    side, rear = escort.herd_approach(ui.minimap.position, flank.FIRST, flank.PEN, props + list(flank.ANIMALS))
    ui.approach = lambda: flank.approach_first(
        ui, spec, flank.FIRST, flank.PEN, props, side, rear, ui.budget)
    monkeypatch.setattr(escort, '_herd_count', Mock(return_value=0))
    monkeypatch.setattr(dulu, 'escort_hud', lambda _: True)
    monkeypatch.setattr(flank, '_saddle_colour', lambda _: 'white')
    monkeypatch.setattr(flank, '_close_plate', lambda _: False)
    monkeypatch.setattr(flank, 'enemy_bars', lambda _: [])
    monkeypatch.setattr(flank, '_run', Mock(side_effect=advance))
    return ui, spec, props, side, rear


@pytest.mark.parametrize('start', [(-1.17, -495.39), (-1.68, -494.88)])
def test_stop_on_the_west_bank_before_turning_towards_the_rear(herd, start):
    ui, _, props, side, rear = herd
    ui.minimap.position = start
    mesh = ui.nav_walk(100000).mesh
    assert _floor(mesh, (-10.98, -520.65)) is None
    assert math.dist((-3.4, -511.4), flank.FIRST[:2]) < 1.5
    assert ui.approach()
    assert min(math.dist(p, flank.FLANK) for p in ui.positions) < 1.5
    assert math.dist(ui.positions[-1], rear[:2]) < 1.5
    assert len(ui.positions) == 7
    a = start
    for b in ui.positions:
        assert dulu._flank_clearance(a, b, flank.ANIMALS) >= 6.75
        assert dulu._flank_clearance(a, b, props) >= 1.65
        assert _floor(mesh, b) is not None
        a = b
    ui.nav_height_set.assert_called_once_with(_floor(mesh, a), a)
    ui._goto.assert_not_called()
    ui._mg_sprint_batch.assert_not_called()
    ui.field_fight.assert_not_called()


@pytest.mark.parametrize('bad', [
    'jp', 'other', 'outside', 'plane', 'wrong_animal', 'side', 'rear', 'props', 'gate', 'frozen', 'clock',
    'enemy', 'hp', 'combat', 'wild', 'rare', 'close', 'hud', 'saddle', 'mounted', 'flying', 'held',
    'counter', 'no_mesh', 'lower', 'global', 'lock', 'popup', 'lost',
])
def test_unrelated_boards_keep_the_old_route_and_failed_checks_never_sprint(herd, monkeypatch, bad):
    ui, spec, props, side, rear = herd
    first = flank.FIRST
    if bad == 'jp':
        monkeypatch.setattr(flank, 'game_lang', lambda: 'jp')
    if bad == 'other':
        spec = minigame_spec(20115)
    if bad == 'wrong_animal':
        first = flank.SECOND
    if bad == 'outside':
        ui.minimap.position = (0., -520.)
    if bad == 'plane':
        ui.minimap.plane = 101000
    if bad == 'side':
        side = rear
    if bad == 'rear':
        rear = side
    if bad == 'props':
        props.pop()
    if bad == 'gate':
        ui.nav_gate_at.return_value = True
    if bad == 'frozen':
        ui.loop.side_effect = lambda **kw: range(4)
    if bad == 'clock':
        ui.budget.reached.return_value = True
    if bad == 'enemy':
        monkeypatch.setattr(flank, 'enemy_bars', lambda _: [object()])
    if bad == 'hp':
        ui.hp_ratio.side_effect = [1., .99]
    if bad == 'combat':
        ui.is_field_combat.return_value = True
    if bad == 'wild':
        ui.field_kibo_plates.return_value = [object()]
    if bad == 'rare':
        ui.field_special_kibo.return_value = 'rare'
    if bad == 'close':
        monkeypatch.setattr(flank, '_close_plate', lambda _: True)
    if bad == 'hud':
        monkeypatch.setattr(dulu, 'escort_hud', lambda _: False)
    if bad == 'saddle':
        monkeypatch.setattr(flank, '_saddle_colour', lambda _: None)
    if bad == 'mounted':
        ui.is_mounted.return_value = True
    if bad == 'flying':
        ui.is_flying.return_value = True
    if bad == 'held':
        ui.joystick.is_down = True
    if bad == 'counter':
        escort._herd_count.return_value = 1
    if bad == 'no_mesh':
        ui.nav_walk.return_value = None
    if bad in ('global', 'lower', 'lost'):
        ui.minimap.update.side_effect = lambda *a, **kw: SimpleNamespace(
            position=None if bad == 'lost' else (-10.98, -520.65), local=bad != 'global',
            plane=100000, camera=26., similarity=.95, inlier=.82)
    if bad == 'lock':
        ui.is_field_locked_on.return_value = True
    if bad == 'popup':
        ui.appear.return_value = True
    result = flank.approach_first(ui, spec, first, flank.PEN, props, side, rear, ui.budget)
    if bad in ('jp', 'other', 'outside', 'plane', 'wrong_animal', 'side', 'rear'):
        assert result is None
    else:
        assert result is False
    flank._run.assert_not_called()


@pytest.mark.parametrize('position', [(-1.17, -495.39), (-3.4, -511.4), (-10.98, -520.65), (-17., -511.)])
def test_stop_after_drift_towards_water_or_the_first_animal(herd, position):
    ui = herd[0]
    flank._run.side_effect = lambda *_: setattr(ui.minimap, 'position', position)
    assert ui.approach() is False
    flank._run.assert_called_once()
    ui._mg_sprint_batch.assert_not_called()


def test_12054_rejected_overlap_review_never_tries_the_original_reacquisition(herd, monkeypatch):
    ui, _, props, _, _ = herd
    monkeypatch.setattr(overlap, 'review_overlap', Mock(return_value=False))
    monkeypatch.setattr(dulu, '_reacquire', Mock(side_effect=AssertionError('No fallback after overlap')))
    monkeypatch.setattr(dulu, '_step', Mock())
    delivered = Mock()
    assert not dulu.drive_dulu(ui, flank.FIRST, flank.PEN, budget=ui.budget, props=props, delivered=delivered)
    overlap.review_overlap.assert_called_once_with(ui, flank.FIRST, flank.PEN, ui.budget)
    dulu._step.assert_not_called()
    delivered.assert_not_called()


@pytest.mark.parametrize('planned', [True, False])
def test_segment_result_controls_the_original_first_sprint_without_fallback(herd, monkeypatch, planned):
    ui, spec, props, side, rear = herd
    ui._mg_move_to.return_value = True
    ui._mg_trigger_prompt.return_value = '对话'
    monkeypatch.setattr(escort, '_start_herd', lambda *_: True)
    monkeypatch.setattr(escort, 'escort_hud', lambda _: True)
    monkeypatch.setattr(escort, 'drive_dulu', Mock(return_value=False))
    monkeypatch.setattr(flank, 'approach_first', Mock(return_value=planned))
    assert escort.dulu_herding(ui, spec) == escort.FAILED
    args = flank.approach_first.call_args.args
    assert args[:7] == (ui, spec, flank.FIRST, flank.PEN, props, side, rear)
    assert escort.drive_dulu.call_count == 1
    if planned:
        ui._mg_sprint_batch.assert_not_called()
    else:
        # A refused fence exit beside Guagua falls back to the ordinary flank batch once
        ui._mg_sprint_batch.assert_called_once()


def _disc(image, p, *, partial=False):
    x, y = p
    cv2.circle(image, p, 12, (44, 101, 176), -1)
    cv2.circle(image, p, 10, (190, 239, 250), 2)
    cv2.rectangle(image, (x if partial else x-1, y-4), (x+1, y+4), (232, 246, 254), -1)


def _overlap():
    image = np.zeros((720, 1280, 3), np.uint8)
    _disc(image, (392, 219))
    _disc(image, (978, 223), partial=True)
    _disc(image, (994, 237), partial=True)
    return image


@pytest.mark.parametrize('bad', [
    'valid', 'no_first', 'missing_upper', 'missing_lower', 'shift', 'others', 'plain',
])
def test_overlapping_stars_are_edge_hints_only(bad):
    image = _overlap()
    if bad == 'no_first':
        image[200:240, 370:415] = 0
    if bad == 'missing_upper':
        image[205:230, 960:985] = 0
    if bad == 'missing_lower':
        image[230:255, 984:1010] = 0
    if bad == 'shift':
        image = np.roll(image, 6, axis=1)
    if bad == 'others':
        _disc(image, (525, 285))
    if bad == 'plain':
        image[:] = (43, 107, 184)
    result = overlap._hints(image)
    if bad == 'valid':
        assert list(dulu.marker_centres(image)) == [(392, 219)]
        assert result == ((978, 223), (994, 237))
    else:
        assert not result


@pytest.mark.parametrize('case', [
    'valid', 'normal', 'unrelated', 'one', 'same', 'missing', 'wrong_far', 'wrong_upper', 'wrong_lower',
    'delayed', 'one_after', 'frozen_after', 'drift', 'occluded', 'edge', 'cross', 'no_turn', 'no_near',
    'near_only', 'overlap_again', 'saddle', 'changed_score', 'low_hp', 'special', 'stale_height', 'expired',
])
def test_turn_only_once_and_never_drive_from_an_edge(herd, monkeypatch, case):
    ui, spec, props, _, _ = herd
    ui.minimap.position = overlap.STOP
    before = _overlap()
    after = np.zeros_like(before)
    _disc(after, (570, 295))
    _disc(after, (727, 277))
    monkeypatch.setattr(dulu, '_markers', lambda *a, **kw: [dulu.ChestIndicator((392, 219),
                                                                              35 if case == 'wrong_far' else 38)])
    monkeypatch.setattr(overlap.OCR_UPPER, 'ocr_single_line', lambda _: 14 if case == 'wrong_upper' else 17)
    monkeypatch.setattr(overlap.OCR_LOWER, 'ocr_single_line', lambda _: 17 if case == 'wrong_lower' else 13)
    monkeypatch.setattr(overlap, 'Digit', lambda box, **kw: SimpleNamespace(
        ocr_single_line=lambda _: (17 if case == 'no_near' else 13) if box[0] < 640 else 17))
    if case == 'normal':
        before = after
    if case == 'missing':
        before[210:259, 960:1010] = 0
    if case == 'near_only':
        after[245:298, 703:760] = 0
    if case == 'edge':
        _disc(after, (1010, 235))
    if case == 'cross':
        after = np.roll(after, 65, axis=1)
    if case == 'overlap_again':
        after = before
    if case == 'stale_height':
        ui.nav_height_here.return_value = 135.

    def frames(**kw):
        turned = ui.joystick.camera_turn.called
        img = after if turned else before
        if turned:
            ui.camera = 26. if case == 'no_turn' else 49.
            if case == 'drift':
                ui.minimap.position = (-10.98, -520.65)
            if case == 'low_hp':
                ui.hp_ratio.return_value = .38
            if case == 'special':
                ui.field_special_kibo.return_value = 'special'
            if case == 'saddle':
                ui.is_mounted.return_value = True
            if case == 'changed_score':
                escort._herd_count.return_value = 1
            if case == 'expired':
                ui.budget.reached.return_value = True
            if case == 'occluded':
                img[:] = 0
        for i in range(3):
            ui.device.image = img.copy()
            value = 40 if (not turned and case == 'same') or (turned and case == 'frozen_after') else 40 + 60 * i
            ui.device.image[150:198, 250:290] = value
            if case == 'delayed' and not turned and i == 0:
                ui.device.image[215:252, 960:1010] = 0
            yield None
            if (not turned and case == 'one') or (turned and case == 'one_after'):
                break

    ui.loop.side_effect = frames
    spawn = flank.SECOND if case == 'unrelated' else flank.FIRST
    result = overlap.review_overlap(ui, spawn, flank.PEN, ui.budget)
    if case in ('unrelated', 'normal'):
        assert result is None
    elif case in ('valid', 'delayed'):
        assert result == pytest.approx((1.38, -509.29), abs=.02)
    else:
        assert result is False
    if case in ('normal', 'unrelated', 'one', 'same', 'missing', 'wrong_far', 'wrong_upper', 'wrong_lower',
                'stale_height'):
        ui.joystick.camera_turn.assert_not_called()
    else:
        ui.joystick.camera_turn.assert_called_once_with(32.)
    flank._run.assert_not_called()
    ui.field_fight.assert_not_called()
    ui._goto.assert_not_called()
