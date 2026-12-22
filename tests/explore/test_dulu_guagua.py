"""Reproduce the two PL12040 overruns and walk each original approach leg on the CN map."""
import math
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from tasks.explore.minigames import dulu, dulu_guagua as guagua, escort, runner
from tasks.explore.minigames.cage_route import _floor
from tasks.explore.minigames.data import minigame_spec
from tasks.map.control.waypoint import GotoController, MotionModel
from tasks.map.resource.resource import bearing
from tasks.map.route.walk import load_walk
from tasks.map.world.world import FAILED


@pytest.fixture
def field(monkeypatch):
    spec = minigame_spec(12040)
    ui = Mock()
    ui._has_nav_context.return_value = ui.nav_flight_clear_of_gates.return_value = True
    ui.is_in_main.return_value = ui.is_hp_bar.return_value = True
    ui.appear.return_value = ui._mg_is_challenge_hud.return_value = ui.is_field_locked_on.return_value = False
    ui.is_mounted.return_value = ui.is_flying.return_value = ui.is_auto_fighting.return_value = False
    ui.is_combo.return_value = ui.is_field_combat.return_value = False
    ui.field_special_kibo.return_value = None
    ui.field_kibo_plates.return_value = []
    ui.hp_ratio.return_value = 1.
    ui.joystick = nullcontext()
    ui.joystick.is_down = False
    ui.nav_gate_at.return_value = None
    walk = load_walk(spec.plane)
    ui.nav_walk.return_value = walk
    ui.nav_height_here.side_effect = lambda p: _floor(walk.mesh, p)
    ui.minimap.plane = spec.plane
    ui.minimap.position = (-11.53, 483.92)
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    ui.camera, ui.heading = 147., 0.
    ui.positions = []
    ui.frames, ui.scale, ui.yaw = 0, 1., 0.

    def frames(skip_first, **kwargs):
        assert not skip_first
        for _ in range(5):
            ui.frames += 1
            ui.device.image[160:260, 440:520] = 45 if ui.frames % 2 else 215
            yield None

    def update(image, rotation):
        return SimpleNamespace(position=ui.minimap.position, plane=ui.minimap.plane, local=True,
                               rotation=ui.heading if rotation else None, camera=ui.camera, similarity=.96, inlier=.8)

    def step(device, direction, duration):
        assert device is ui.device and 0 < duration <= 1120
        ui.heading = (direction + ui.camera + GotoController.CONE_OFFSET + ui.yaw) % 360.
        angle = math.radians(ui.heading)
        distance = duration * MotionModel.WALK_SPEED * ui.scale / 1000.
        x, z = ui.minimap.position
        ui.minimap.position = (x + distance * math.sin(angle), z + distance * math.cos(angle))
        ui.positions.append(ui.minimap.position)

    ui.loop.side_effect = frames
    ui.minimap.update.side_effect = update
    ui.row = SimpleNamespace(ocr_text='对话', score=.995, center=(808, 365), button='talk')
    ui.read = Mock(return_value=[ui.row])
    monkeypatch.setattr(guagua, '_saddle_colour', lambda _: 'white')
    monkeypatch.setattr(guagua, '_close_plate', lambda _: False)
    monkeypatch.setattr(guagua, 'enemy_bars', lambda _: [])
    monkeypatch.setattr(guagua, 'walk_pulse', Mock(side_effect=step))
    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', ui.read)
    return ui, spec


@pytest.mark.parametrize('start,camera', [((-11.53, 483.92), 147.), ((-10.9, 483.6), 107.), ((-10.41, 485.03), 44.)])
@pytest.mark.parametrize('scale,yaw', [(1., 0.), (.81, -6.), (1.12, 4.)])
def test_walk_all_three_legs_before_rereading_the_only_talk_row(field, start, camera, scale, yaw):
    ui, spec = field
    ui.minimap.position, ui.camera, ui.scale, ui.yaw = start, camera, scale, yaw
    props = [spec.object_world_pos(o)[:2] for o in spec.objects_by_spawner(6040750, 6021850, 6040808, 6021860)]
    assert guagua.approach_guagua(ui, spec, dulu.pen_flank(ui, spec))
    stops = [call.args[1] for call in ui.nav_height_set.call_args_list]
    assert len(stops) == 3
    assert all(math.dist(a, b) <= .3 for a, b in zip(stops, guagua.TURNS))
    assert all(dulu._flank_clearance(a, b, props) >= 1.65 for a, b in zip([start, *ui.positions], ui.positions))
    assert dulu.pen_flank(ui, spec, animal=guagua.FIRST)
    assert ui.read.call_count == 2
    ui.device.click.assert_called_once_with('talk')
    ui._mg_trigger_prompt.assert_not_called()
    ui._mg_sprint_batch.assert_not_called()
    ui._mg_move_to.assert_not_called()


NORTH_STEPS = (
    (-4.64, 485.20), (-4.65, 487.24), (-4.55, 488.81), (-4.56, 490.87), (-4.59, 492.86),
    (-4.62, 494.81), (-4.52, 495.70), (-4.57, 497.73), (-4.49, 499.31),
)


@pytest.mark.parametrize('coast', [0., .26, .45, .57])
def test_12040_brake_after_observed_northbound_overruns_before_turning_towards_guagua(field, coast):
    ui, spec = field
    ui.minimap.position = (-4.63, 483.81)
    ui.camera = 72.
    view = guagua._Approach(ui, spec, ui.nav_walk(spec.plane))
    move = guagua.walk_pulse.side_effect
    stops = iter(NORTH_STEPS)

    def replay(device, direction, duration):
        sample = next(stops, None)
        if sample:
            assert duration == round(1450 / MotionModel.WALK_SPEED)
            ui.minimap.position = sample
            return
        ui.scale = 1. + coast / (duration * MotionModel.WALK_SPEED / 1000)
        move(device, direction, duration)

    guagua.walk_pulse.side_effect = replay
    fix = ui.minimap.update(ui.device.image, rotation=False)
    fix = view.leg(fix, guagua.TURNS[1])
    assert fix and math.dist(fix.position, guagua.TURNS[1]) <= .3
    # 18:54:54: the uncorrected 532ms step reached (-4.59,500.45).
    assert guagua.walk_pulse.call_args_list[9].args[2] == 263
    assert math.dist(NORTH_STEPS[-1], ui.positions[0]) <= 1.14
    fix = view.leg(fix, guagua.TURNS[2])
    assert fix and math.dist(fix.position, guagua.TURNS[2]) <= .3
    assert math.dist(fix.position, guagua.FIRST[:2]) >= 6.75
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('bad', ['overrun', 'unsettled', 'wild', 'gate', 'hp_drop', 'stalled'])
def test_12040_measured_coast_never_extends_a_checked_step_or_approves_a_single_stop(field, bad):
    ui, spec = field
    ui.minimap.position = NORTH_STEPS[-1]
    ui.camera = 72.
    view = guagua._Approach(ui, spec, ui.nav_walk(spec.plane))
    view.overrun.extend([.54, .50, -.56, .58, .13])
    fix = ui.minimap.update(ui.device.image, rotation=False)
    guagua.walk_pulse.side_effect = None

    def frames(**kw):
        for i, point in enumerate(((-4.54, 499.85), (-4.59, 500.45))):
            if i and bad == 'unsettled':
                break
            if i and bad == 'wild':
                ui.field_kibo_plates.return_value = [object()]
            if i and bad == 'gate':
                ui.nav_gate_at.return_value = True
            if i and bad == 'hp_drop':
                ui.hp_ratio.return_value = .97
            if bad != 'stalled':
                ui.minimap.position = point if bad == 'overrun' else (-4.54, 499.85)
            ui.device.image[160:260, 440:520] = 45 if i else 215
            yield

    ui.loop.side_effect = frames
    assert not view.leg(fix, guagua.TURNS[1])
    assert guagua.walk_pulse.call_count == 1
    assert guagua.walk_pulse.call_args.args[2] == 263
    ui.device.click.assert_not_called()
    ui.read.assert_not_called()


@pytest.mark.parametrize('p,rotation', [
    ((-5.96, 502.47), 160.), ((-5.89, 501.27), 139.), ((-10.13, 502.56), 42.),
    ((-4.7, 501.2), 145.), (guagua.TURNS[-1], None), (guagua.TURNS[-1], float('nan')),
])
def test_drift_fence_side_or_missing_facing_never_permit_a_talk(p, rotation):
    assert not guagua._standing(SimpleNamespace(position=p, rotation=rotation))


@pytest.mark.parametrize('bad', [
    'other', 'jp', 'changed_board', 'modified_route', 'lost_gate', 'second_leg', 'frozen_frame', 'frozen_position',
    'wrong_plane', 'no_ground', 'low_hp', 'hp_drop', 'lock', 'combat', 'wild', 'rare', 'close', 'enemy', 'saddle',
    'popup', 'challenge', 'wrong_floor', 'wander', 'wrong_heading', 'no_rotation', 'after_dialogue_route',
])
def test_uncertain_ground_or_unsafe_frames_never_tap(field, monkeypatch, bad):
    ui, spec = field
    route = dulu.pen_flank(ui, spec)
    if bad == 'other':
        spec = minigame_spec(12039)
    if bad == 'jp':
        monkeypatch.setattr(guagua, 'game_lang', lambda: 'jp')
    if bad == 'changed_board':
        spec = replace(spec, objects=spec.objects[:-1])
    if bad == 'modified_route':
        route.pop()
    if bad == 'lost_gate':
        ui.nav_flight_clear_of_gates.return_value = False
    if bad == 'second_leg':
        ui.nav_gate_at.side_effect = lambda _, p: 497. <= p[1] <= 498.
    if bad == 'frozen_frame':
        ui.loop.side_effect = lambda **kwargs: range(4)
    if bad == 'frozen_position':
        guagua.walk_pulse.side_effect = None
    if bad == 'wrong_plane':
        ui.minimap.plane = 101000
    if bad == 'no_ground':
        ui.nav_walk.return_value = None
    if bad == 'low_hp':
        ui.hp_ratio.return_value = .35
    if bad == 'hp_drop':
        ui.hp_ratio.side_effect = [1., 1., .99]
    if bad == 'lock':
        ui.is_field_locked_on.return_value = True
    if bad == 'combat':
        ui.is_field_combat.return_value = True
    if bad == 'wild':
        ui.field_kibo_plates.return_value = [1]
    if bad == 'rare':
        ui.field_special_kibo.return_value = 'rare'
    if bad == 'close':
        monkeypatch.setattr(guagua, '_close_plate', lambda _: True)
    if bad == 'enemy':
        monkeypatch.setattr(guagua, 'enemy_bars', lambda _: [1])
    if bad == 'saddle':
        monkeypatch.setattr(guagua, '_saddle_colour', lambda _: None)
    if bad == 'popup':
        ui.appear.return_value = True
    if bad == 'challenge':
        ui._mg_is_challenge_hud.return_value = True
    if bad == 'wrong_floor':
        ui.nav_height_here.side_effect = lambda _: 93.
    if bad == 'wander':
        guagua.walk_pulse.side_effect = lambda *a: setattr(ui.minimap, 'position', (-5.96, 502.47))
    if bad in ('wrong_heading', 'no_rotation'):
        read = ui.minimap.update.side_effect

        def altered(image, rotation):
            fix = read(image, rotation)
            fix.rotation = 139. if bad == 'wrong_heading' else None
            return fix

        ui.minimap.update.side_effect = altered
    if bad == 'after_dialogue_route':
        # A newly blocked path behind the first animal must cancel before the click.
        ui.nav_flight_clear_of_gates.side_effect = lambda plane, a, b: b[1] < 510.
    result = guagua.approach_guagua(ui, spec, route)
    assert result is (None if bad in ('other', 'jp') else False)
    ui.device.click.assert_not_called()
    ui._mg_trigger_prompt.assert_not_called()


@pytest.mark.parametrize('bad', [
    'another', 'shifted', 'ambiguous', 'prefix', 'score', 'missing', 'frozen', 'late_popup', 'late_plate',
])
def test_only_two_fresh_exact_dialogue_rows_authorise_one_tap(field, bad):
    ui, spec = field
    ui.minimap.position = guagua.TURNS[-1]
    ui.heading = bearing(ui.minimap.position, guagua.NPC)
    walk = ui.nav_walk(spec.plane)
    view = guagua._Approach(ui, spec, walk)
    if bad == 'another':
        ui.read.side_effect = [[ui.row], []] + [[]] * 3
    if bad == 'shifted':
        ui.row.center = (810, 315)
    if bad == 'ambiguous':
        ui.read.return_value = [ui.row, ui.row]
    if bad == 'prefix':
        ui.row.ocr_text = '对话记录'
    if bad == 'score':
        ui.row.score = .69
    if bad == 'missing':
        ui.read.return_value = []
    if bad == 'frozen':
        ui.loop.side_effect = lambda **kwargs: range(4)
    if bad == 'late_popup':
        ui.appear.side_effect = [False, True]
    if bad == 'late_plate':
        ui.field_kibo_plates.side_effect = [[], [object()]]
    assert not view.talk(SimpleNamespace(position=ui.minimap.position))
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('confirmed', [True, False])
def test_checked_talk_preserves_the_original_objective_gate(field, monkeypatch, confirmed):
    ui, spec = field
    if not confirmed:
        ui.read.return_value = []
    start = Mock(return_value=False)
    monkeypatch.setattr(escort, '_start_herd', start)
    # The measured approach alone. Going round to the row: test_minigame_prompt
    monkeypatch.setattr(escort, '_talk_round', lambda *a: False)
    assert escort.dulu_herding(ui, spec) == FAILED
    assert ui.device.click.call_count == int(confirmed)
    assert start.call_count == int(confirmed)
    ui._mg_sprint_batch.assert_not_called()
    ui._mg_move_to.assert_not_called()
    ui._mg_trigger_prompt.assert_not_called()


def test_missing_12040_approach_never_walks_through_the_fence_on_device(field, monkeypatch):
    ui, spec = field
    ui.nav_flight_clear_of_gates.return_value = False
    assert dulu.pen_flank(ui, spec) is None
    start = Mock()
    monkeypatch.setattr(escort, '_start_herd', start)
    assert escort.dulu_herding(ui, spec) == FAILED
    guagua.walk_pulse.assert_not_called()
    ui._mg_sprint_batch.assert_not_called()
    ui._mg_move_to.assert_not_called()
    ui._mg_trigger_prompt.assert_not_called()
    ui.device.click.assert_not_called()
    start.assert_not_called()


def test_confirmed_12040_talk_keeps_the_verified_first_herd_route(field, monkeypatch):
    ui, spec = field
    start = Mock(return_value=True)
    monkeypatch.setattr(escort, '_start_herd', start)
    monkeypatch.setattr(escort, 'escort_hud', lambda _: True)
    drive = Mock()
    monkeypatch.setattr(escort, 'drive_dulu', drive)
    ui._mg_sprint_batch.return_value = False
    assert escort.dulu_herding(ui, spec) == FAILED
    ui.device.click.assert_called_once_with('talk')
    start.assert_called_once_with(ui, spec, 3)
    flank = dulu.pen_flank(ui, spec, animal=guagua.FIRST)
    assert flank and flank[0][0][:2] == (2., 510.)
    ui._mg_sprint_batch.assert_called_once_with(spec.plane, flank, timeout=14.)
    ui._mg_trigger_prompt.assert_not_called()
    drive.assert_not_called()


@pytest.mark.parametrize('point,scale,yaw', [
    ((-10.2, 485.84), 1., 0.), ((-10.2, 485.89), .82, -5.), ((-10.13, 485.84), 1.12, 4.),
])
def test_12040_back_up_south_only_when_the_actual_landing_cuts_the_fence(field, point, scale, yaw):
    ui, spec = field
    ui.minimap.position = point
    ui.camera, ui.scale, ui.yaw = 65., scale, yaw
    view = guagua._Approach(ui, spec, ui.nav_walk(spec.plane))
    assert dulu.pen_flank(ui, spec) is None
    assert 1.30 < dulu._flank_clearance(point, guagua.TURNS[0], view.props) < 1.40
    assert dulu._flank_clearance(point, guagua.SOUTH, view.props) > 2.1
    assert dulu._flank_clearance(guagua.SOUTH, guagua.TURNS[0], view.props) > 2.2
    assert guagua.approach_guagua(ui, spec, None)
    stops = [call.args[1] for call in ui.nav_height_set.call_args_list]
    assert len(stops) == 4
    assert all(math.dist(a, b) <= .3 for a, b in zip(stops, (guagua.SOUTH, *guagua.TURNS)))
    assert all(dulu._flank_clearance(a, b, view.props) >= 1.65 for a, b in zip([point, *ui.positions], ui.positions))
    assert ui.positions[0][1] < point[1] - .8
    assert ui.read.call_count == 2
    ui.device.click.assert_called_once_with('talk')
    ui._mg_trigger_prompt.assert_not_called()


@pytest.mark.parametrize('bias', [-5., 0., 5.])
def test_southern_backup_from_eastern_stop_increases_clearance(field, bias):
    ui, spec = field
    here = ui.minimap.position = (-9.52, 485.88)
    ui.camera, ui.yaw = 53., bias
    view = guagua._Approach(ui, spec, ui.nav_walk(spec.plane))
    assert dulu.pen_flank(ui, spec) is None
    assert 1.1 < dulu._flank_clearance(here, guagua.TURNS[0], view.props) < 1.2
    assert guagua.approach_guagua(ui, spec, None)
    assert math.dist(ui.positions[0], guagua.FENCE) > math.dist(here, guagua.FENCE)
    assert all(dulu._flank_clearance(a, b, view.props) >= 1.65 for a, b in zip([here, *ui.positions], ui.positions))
    ui.device.click.assert_called_once_with('talk')


@pytest.mark.parametrize('bad', ['close', 'uncertain', 'coast', 'blocked', 'plate'])
def test_do_not_squeeze_past_the_southern_post(field, bad):
    ui, spec = field
    ui.minimap.position = {'close': (-9.46, 485.88), 'uncertain': (-9.52, 485.59)}.get(bad, (-9.52, 485.88))
    if bad == 'coast':
        ui.nav_gate_at.side_effect = lambda _, p: p[0] < -9.9 and p[1] < 484.1
    if bad == 'blocked':
        ui.nav_flight_clear_of_gates.return_value = False
    if bad == 'plate':
        ui.field_kibo_plates.return_value = ['wild']
    assert not guagua.approach_guagua(ui, spec, None)
    guagua.walk_pulse.assert_not_called()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('bad', [
    'outside', 'gate', 'first_turn', 'second_turn', 'stand', 'frozen', 'stalled', 'late_gate', 'plate', 'fall',
])
def test_12040_missing_direct_route_does_not_permit_an_unchecked_detour(field, monkeypatch, bad):
    ui, spec = field
    ui.minimap.position = (-10.2, 486.4) if bad == 'outside' else guagua.NORTH_STOP
    assert not dulu.pen_flank(ui, spec)
    if bad == 'gate':
        ui.nav_gate_at.side_effect = lambda _, p: math.dist(p, guagua.SOUTH) < .15
    if bad in ('first_turn', 'second_turn', 'stand'):
        turn = guagua.TURNS[('first_turn', 'second_turn', 'stand').index(bad)]
        ui.nav_flight_clear_of_gates.side_effect = lambda plane, a, b: b != turn
    if bad == 'frozen':
        ui.loop.side_effect = lambda **kwargs: range(4)
    if bad == 'stalled':
        guagua.walk_pulse.side_effect = None
    if bad == 'late_gate':
        ui.nav_flight_clear_of_gates.side_effect = lambda plane, a, b: not ui.positions or b != guagua.TURNS[1]
    if bad == 'plate':
        ui.field_kibo_plates.side_effect = lambda: ['wild'] if ui.positions else []
    if bad == 'fall':
        ui.nav_height_here.side_effect = lambda p: 94.
    start = Mock()
    monkeypatch.setattr(escort, '_start_herd', start)
    assert escort.dulu_herding(ui, spec) == FAILED
    assert guagua.walk_pulse.call_count == int(bad in ('stalled', 'late_gate', 'plate'))
    ui.device.click.assert_not_called()
    ui._mg_trigger_prompt.assert_not_called()
    ui._mg_sprint_batch.assert_not_called()
    ui._mg_move_to.assert_not_called()
    start.assert_not_called()


@pytest.fixture(autouse=True)
def _lock_is_a_lock(monkeypatch):
    """These cases model a real lock. herd_locked's enemy check is covered in test_dulu_markers."""
    from tasks.explore.minigames import dulu as herd, dulu_west

    monkeypatch.setattr(herd, 'herd_locked', lambda ui: ui.is_field_locked_on())
    monkeypatch.setattr(dulu_west, 'herd_locked', lambda ui: ui.is_field_locked_on())


def test_12040_walks_onto_the_north_stop_after_a_flight_landing_off_it(field):
    # 12-19 22:50:04: the route flew in and landed at (-8.7, 485.9), 1.5 m from the north stop
    ui, spec = field
    ui.minimap.position = (-8.7, 485.9)
    assert dulu.pen_flank(ui, spec) is None
    guagua.approach_guagua(ui, spec, None)
    assert any(c.args[1] == (*guagua.NORTH_STOP, None) and c.kwargs['speed'] == 'walk'
               for c in ui._mg_move_to.call_args_list)
    # Beyond the fence line: never
    ui._mg_move_to.reset_mock()
    ui.minimap.position = (-9.0, 486.5)
    guagua.approach_guagua(ui, spec, None)
    ui._mg_move_to.assert_not_called()


def test_12040_talk_route_ignores_cells_learned_blocked_by_stuck_walks(field):
    # 12-20 05:28:15: at the talk point with the 对话 row up, cells learned blocked from earlier stuck walks
    # ((0, 509), (-2, 511)) refused the first leg east and the talk was dropped
    from types import SimpleNamespace

    ui, spec = field
    ui.minimap.position = (-5.861, 501.259)
    learned = SimpleNamespace(line=lambda *a: SimpleNamespace(is_blocked=True, water=False, steep=False),
                              plan=lambda *a, **kw: SimpleNamespace(status='blocked', points=[]))
    ui.nav_walk = lambda plane: learned
    assert dulu.pen_flank(ui, spec, animal=guagua.FIRST)


def test_12040_settles_on_the_north_stop_when_the_eastern_start_refuses(field, monkeypatch):
    # 12-20 07:20:56: landed on the eastern start (-9.59, 485.88), its route refused at once
    from tasks.explore.minigames import dulu_settle

    ui, spec = field
    ui.minimap.position = (-9.59, 485.88)
    routes = []

    def south(view, here):
        routes.append(here)
        return math.dist(here, guagua.NORTH_STOP) <= .35

    def settle(ui_, spec_, stop, **kw):
        ui.minimap.position = stop
        return stop

    monkeypatch.setattr(guagua, '_south_route', south)
    monkeypatch.setattr(dulu_settle, 'settle_at_stop', settle)
    guagua.approach_guagua(ui, spec, None)
    assert routes[:2] == [(-9.59, 485.88), guagua.NORTH_STOP]
