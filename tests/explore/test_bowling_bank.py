"""PL20095 front obstruction, mirror shots and the return from an overhead replay."""
import math
from dataclasses import replace

import cv2
import numpy as np
import pytest

from tasks.explore.minigames import bowling, bowling_bank as bank
from tasks.explore.minigames.data import minigame_spec
from tasks.map.world.world import FAILED
from tests.explore.test_minigame_bowling import _camera_frame, _lane_ui, _night_frame


def _view(angle, tick, *, corner=True, barrels=True):
    side = 1 if angle >= 0 else -1
    front = abs(angle) < 10
    image = (_night_frame(20095, [(595, 339), (674, 339)]) if front and barrels else _camera_frame())
    height = 503 if front else 462
    slope = -math.tan(math.radians(abs(angle) + side)) * (height - 222) / 640
    x = 1150 if front else 806
    y = round(height + slope * (x - 640))
    for a in range(310, 1160):
        h = round(y + (a - x) * (.21 if corner and a > x else slope))
        if 28 < h < 570:
            image[h-25:h+1, a] = (60, 158, 238)
    image[240:260, 530:540] = tick
    return image if side == 1 else image[:, ::-1].copy()


@pytest.mark.parametrize('bad', [None, 'other', 'missing_rail', 'no_side_barrel', 'jp'])
def test_20095_reflect_actual_outer_barrels_around_the_front_obstacle(monkeypatch, bad):
    spec = minigame_spec(20095)
    if bad == 'other':
        spec = minigame_spec(12036)
    if bad in ('missing_rail', 'no_side_barrel'):
        index = 15 if bad == 'missing_rail' else 6
        spec = replace(spec, objects=tuple(replace(o, dx=0.) if o.idx == index else o for o in spec.objects))
    if bad == 'jp':
        monkeypatch.setattr(bank, 'game_lang', lambda: 'jp')
    angles = bank._bank_angles(spec)
    if bad:
        assert not angles
        return
    assert angles == pytest.approx((39.2, -40.), abs=.1)
    for angle in angles:
        assert abs(8.29 * math.tan(math.radians(angle))) > 5.


@pytest.mark.parametrize('remaining,angle', [(3, 39.2), (2, -40.), (1, 41.2)])
def test_20095_requires_two_front_and_two_side_readings(monkeypatch, remaining, angle):
    plan = bank.BankAim(minigame_spec(20095))
    monkeypatch.setattr(bowling, 'read_rolls', lambda *args: (0, remaining))
    ui = _lane_ui([_view(.5, 1), _view(.5, 2), _view(angle, 3), _view(angle, 4)])
    assert plan.aim(ui, remaining, 0) == (0, None, None)
    ui.joystick.camera_turn.assert_called_once_with(pytest.approx(angle - .5, abs=.6))
    ui.device.touch.down.assert_not_called()


@pytest.mark.parametrize('bad', ['single', 'frozen', 'wall', 'no_corner', 'no_motion', 'wrong_side',
                                 'replay', 'stale_roll', 'score_regressed', 'overlay', 'wrong_gain'])
def test_20095_no_launch_at_front_fence_or_without_new_evidence(monkeypatch, bad):
    frames = [_view(.5, 1), _view(.5, 2), _view(39., 3), _view(39., 4)]
    if bad == 'single':
        frames.pop()
    elif bad == 'frozen':
        frames[3] = frames[2].copy()
    elif bad == 'wall':
        frames[:2] = [_view(.5, i, barrels=False) for i in (1, 2)]
    elif bad == 'no_corner':
        frames[-1] = _view(39., 4, corner=False)
    elif bad == 'no_motion':
        frames[2:] = [_view(.5, i) for i in (3, 4)]
    elif bad == 'wrong_side':
        frames[2:] = [_view(-39., i) for i in (3, 4)]
    elif bad == 'replay':
        frames[-1] = _camera_frame(overhead=True)
    elif bad == 'wrong_gain':
        frames[2:] = [_view(48., i) for i in (3, 4, 5, 6)]
    ui = _lane_ui(frames)
    if bad == 'overlay':
        ui.appear.side_effect = lambda button: True
    monkeypatch.setattr(bowling, 'read_rolls', lambda *args: (0, 2 if bad == 'stale_roll' else 3))
    spec = minigame_spec(20095)
    if bad == 'score_regressed':
        assert bank.BankAim(spec).aim(ui, 3, 1) is None
    else:
        monkeypatch.setattr(bowling, 'wait_for_roll', lambda *a: (0, 3))
        assert bowling._play_turns(ui, spec, bowling.bowling_lanes(spec)) == FAILED
    ui.device.touch.down.assert_not_called()


def test_20095_reacquire_after_a_miss_requires_both_column_patches(monkeypatch):
    plan = bank.BankAim(minigame_spec(20095))
    front = _view(.5, 1)
    plan.front = bank._front(front), .5
    monkeypatch.setattr(bowling, 'read_rolls', lambda *args: (0, 2))
    monkeypatch.setattr(bowling, '_visible_lane', lambda *args: None)
    side = [_view(-40., i) for i in (3, 4)]
    ui = _lane_ui([front, _view(.5, 2), *side])
    assert plan.aim(ui, 2, 0) == (0, None, None)
    for x in (595, 674):
        partial = front.copy()
        cv2.rectangle(partial, (x - 25, 318), (x + 25, 375), (0, 0, 0), -1)
        assert not bank._same_front(plan.front, bank._front(partial), .5)


@pytest.mark.parametrize('dx,yaw,expected', [(0, .5, True), (-31, 4., True), (-31, .5, False),
                                            (78, .5, False), (0, 10., False)])
def test_20095_twin_rims_need_distinct_locations_predicted_by_the_launch_line(dx, yaw, expected):
    pair = bank._front(_view(.5, 1))
    moved = np.roll(pair, dx, axis=1)
    assert bank._same_front((pair, .5), moved, yaw) is expected


def test_20095_confirm_new_angle_after_an_excessive_camera_turn(monkeypatch):
    plan = bank.BankAim(minigame_spec(20095))
    monkeypatch.setattr(bowling, 'read_rolls', lambda *args: (0, 3))
    ui = _lane_ui([_view(a, i + 1) for i, a in enumerate([.5, .5, 46., 46., 39., 39.])])
    assert plan.aim(ui, 3, 0) == (0, None, None)
    turns = [call.args[0] for call in ui.joystick.camera_turn.call_args_list]
    assert len(turns) == 2 and turns[0] > 0 and turns[1] < 0
