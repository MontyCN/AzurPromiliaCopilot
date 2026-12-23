"""Reproduce the two daylight views using only the public rim crops and synthetic scenery."""
import math
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from tasks.explore.minigames import (
    bowling,
    bowling_daylight as day,
    bowling_opening as opening,
    bowling_pasture as pasture,
)
from tasks.explore.minigames.data import minigame_spec
from tests.explore.test_bowling_opening import _scene
from tests.explore.test_minigame_bowling import _camera_frame, _lane_ui


def _pasture(tick=40, offset=0, *, bad=None):
    a = _camera_frame(overhead=bad == 'overhead')
    a[220:255, 560:615] = tick
    wheat = a[332:399, 365+offset:927+offset]
    wheat[:] = (184, 145, 86)
    wheat[:, ::4] = (133, 119, 108)
    if bad == 'no_wheat':
        wheat[:] = (47, 134, 101)
    if bad != 'no_posts':
        for x in (408, 447):
            a[351:388, x+offset:x+offset+8] = (52, 48, 36)
    if bad != 'no_rail':
        a[321:326, 800+offset:846+offset] = (54, 51, 45)
    # Exact template locations from 21:53:36–37, without the scene.
    for i, (x, y, w, h, _) in enumerate(day.RIMS):
        if bad == f'missing{i}':
            continue
        x += offset
        if i == 2 and bad == 'other_yaw':
            x += 5
        if i == 4 and bad == 'other_depth':
            y -= 6
        source = bowling._night_rim(20095 if i in (2, 3) else 20203)[0]
        tone = cv2.resize(source, (w, h), interpolation=cv2.INTER_LINEAR).astype(float)
        patch = np.stack((tone + 19, tone + 3, tone - 11), axis=2)
        a[y-h//2:y-h//2+h, x-w//2:x-w//2+w] = np.clip(patch, 0, 255)
        if i == 3 and bad == 'ambiguous':
            a[y-h//2:y-h//2+h, x-34:x-34+w] = np.clip(patch, 0, 255)
    return a


@pytest.mark.parametrize('bad', [
    None, 'no_rail', 'no_posts', 'no_wheat', 'other_yaw', 'other_depth',
    'missing0', 'missing1', 'missing2', 'missing3', 'missing4', 'missing5',
    'shape', 'dtype', 'other', 'missing_crop', 'wrong_turn',
])
def test_20203_requires_both_fences_and_the_complete_six_rim_fit(monkeypatch, bad):
    frame = _pasture(bad=bad)
    layout = pasture._layout(minigame_spec(20009 if bad == 'other' else 20203))
    if bad == 'shape':
        frame = frame[:540]
    if bad == 'dtype':
        frame = frame.astype(np.float32)
    if bad == 'missing_crop':
        monkeypatch.setattr(bowling, '_night_rim', lambda *args: None)
    pose = day.daylight_pose(layout, frame, after_turn=bad == 'wrong_turn')
    if not bad:
        assert pose is not None and len(pose[1]) == 6 and math.isclose(pose[0], -1.45, abs_tol=.1)
    else:
        assert pose is None


@pytest.mark.parametrize('bad', [
    None, 'single', 'frozen', 'lost', 'missing_rim', 'no_post', 'old', 'wrong', 'one_new', 'stationary',
    'wrong_hud', 'lost_hud', 'popup', 'ambiguous', 'initially_centred',
])
def test_20203_first_scene_cannot_launch_and_a_new_column_requires_a_fresh_pair(monkeypatch, bad):
    offset = {'old': 0, 'wrong': -62}.get(bad, 62)
    follow = {'missing_rim': 'missing2', 'no_post': 'no_posts', 'lost': 'overhead'}.get(bad, bad)
    frames = [_pasture(15), _pasture(80), _pasture(140, offset), _pasture(206, offset, bad=follow)]
    if bad == 'single':
        frames = frames[:1]
    if bad == 'frozen':
        frames = [frames[0], frames[0].copy()]
    if bad == 'one_new':
        frames.pop()
    if bad == 'stationary':
        frames[-1] = frames[-2].copy()
    if bad == 'initially_centred':
        frames = frames[2:]
    scores = [(0, 3)] * len(frames)
    if bad == 'wrong_hud':
        scores[-1] = (1, 3)
    monkeypatch.setattr(bowling, 'read_rolls', lambda *args: scores.pop(0))
    ui = _lane_ui(frames)
    if bad == 'lost_hud':
        ui._mg_is_challenge_hud.side_effect = [True, True, True, False]
    if bad == 'popup':
        ui.appear.side_effect = lambda button: True
    result = bowling.aim_roll(ui, 6, 3, 0, board=20203)
    if bad:
        assert result is None
    else:
        assert result[:2] == pytest.approx((0, 640), abs=2.)
    if bad in ('single', 'frozen', 'popup'):
        ui.joystick.camera_turn.assert_not_called()
    elif bad != 'initially_centred':
        assert ui.joystick.camera_turn.call_count == 1
        assert -8.4 <= ui.joystick.camera_turn.call_args.args[0] <= -4.2
    ui.device.touch.down.assert_not_called()


@pytest.mark.parametrize('bad', [
    None, 'wrong_board', 'other_pos', 'other_outer', 'other_inner', 'wrong_count', 'different_scene', 'one', 'frozen',
])
def test_20009_east_facing_hay_view_can_only_start_a_left_search(monkeypatch, bad):
    fix = SimpleNamespace(plane=101000, position=(98.22, 813.69), local=True, similarity=.977,
                          inlier=.566, camera=85. if bad == 'other_outer' else 81.6)
    if bad == 'other_pos':
        fix.position = (98.62, 813.69)
    a = _scene(seed=6 if bad == 'different_scene' else 9, offset=4)
    b = a.copy()
    if bad != 'frozen':
        b[316:364, 300:490] = 182
    ui = _lane_ui([a] if bad == 'one' else [a, b])
    ui.device.image = _scene()
    monkeypatch.setattr(opening, '_inner_cone', lambda *args: 77. if bad == 'other_inner' else 81.04)
    monkeypatch.setattr(bowling, 'read_rolls', lambda *args: (int(bad == 'wrong_count'), 3))
    opening.remember_opening(ui, minigame_spec(20203 if bad == 'wrong_board' else 20009), fix)
    assert bowling.aim_roll(ui, 6, 3, 0, board=20009) is None
    turns = [a.args[0] for a in ui.joystick.camera_turn.call_args_list]
    if not bad:
        assert turns == pytest.approx([-75.4], abs=.2)
    elif bad in ('one', 'frozen'):
        assert not turns
    else:
        assert turns == [49.]
    ui.device.touch.down.assert_not_called()
