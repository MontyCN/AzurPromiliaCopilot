"""First search at the south approach and warm metal rims in PL20203."""
import cv2
import numpy as np
import pytest

from tasks.explore.minigames import bowling, bowling_opening as opening, bowling_pasture as pasture
from tasks.explore.minigames.bowling_twilight import twilight_pose
from tasks.explore.minigames.data import minigame_spec
from tests.explore.test_bowling_opening import _fix, _scene
from tests.explore.test_minigame_bowling import _camera_frame, _lane_ui


@pytest.mark.parametrize('bad', [
    None, 'wrong_position', 'wrong_outer', 'wrong_inner', 'conflict', 'missing', 'wrong_board',
    'frozen', 'lost_sky', 'other_turn', 'popup', 'no_hud', 'wrong_score',
])
def test_south_approach_can_only_request_one_left_search(monkeypatch, bad):
    a = _scene(seed=6 if bad == 'lost_sky' else 9, offset=4)
    b = a.copy()
    if bad != 'frozen':
        b[316:364, 300:490] = 182
    ui = _lane_ui([a, b])
    ui.device.image = _scene()
    fix = _fix(20009)
    fix.position = (99.25 if bad == 'wrong_position' else 99.67, 812.23)
    fix.camera = {'wrong_outer': 31.4, 'wrong_inner': 30., 'conflict': 30.}.get(bad, 27.7)
    inner = {'wrong_outer': 30., 'wrong_inner': 31.5, 'conflict': 25., 'missing': None}.get(bad, 26.61)
    monkeypatch.setattr(opening, '_inner_cone', lambda *_: inner)
    opening.remember_opening(ui, minigame_spec(20203 if bad == 'wrong_board' else 20009), fix)
    ui._mg_is_challenge_hud.return_value = bad != 'no_hud'
    if bad == 'popup':
        ui.appear.side_effect = lambda _: True
    monkeypatch.setattr(bowling, 'read_rolls', lambda *args: (int(bad == 'wrong_score'), 3))
    result = bowling.aim_roll(ui, 6, 2 if bad == 'other_turn' else 3, 0, board=20009)
    assert result is None and '_bowling_opening' not in vars(ui)
    turns = [a.args[0] for a in ui.joystick.camera_turn.call_args_list]
    if bad is None:
        assert turns == pytest.approx([-20.97], abs=.05)
    elif bad in ('frozen', 'popup', 'no_hud', 'other_turn'):
        assert turns == []
    else:
        assert turns == [49.]
    ui.device.touch.down.assert_not_called()


# The six template centres from 19:04:50. Use synthetic warm copies
# of a public crop, with no scene imagery or private HUD.
RIMS = [(444, 331), (610, 328), (571, 324), (485, 326), (450, 320), (600, 317)]


def _warm(tick, offset=0, *, points=RIMS, overhead=False, blue=False):
    frame = _camera_frame(overhead=overhead)
    tile = cv2.resize(bowling._night_rim(20203)[0], (28, 8), interpolation=cv2.INTER_CUBIC)
    val = tile * 1.78
    rgb = np.stack((val + 5, val, val + (35 if blue else -10)), axis=2)
    for x, y in points:
        frame[y-4:y+4, x+offset-14:x+offset+14] = np.clip(rgb, 0, 255)
    frame[240:260, 530:550] = tick
    return frame


@pytest.mark.parametrize('bad', [None, 'five', 'duplicate', 'extra', 'wrong_height', 'wrong_yaw', 'cold', 'lost'])
def test_warm_rims_require_six_distinct_confirmed_measurements(monkeypatch, bad):
    points = list(RIMS)
    if bad == 'five':
        points.pop()
    if bad == 'duplicate':
        points[1] = points[3]
    if bad == 'extra':
        points.append((749, 323))
    if bad == 'wrong_height':
        points[3] = 485, 340
    if bad == 'wrong_yaw':
        points[3] = 510, 326
    image = _warm(0, points=points, blue=bad == 'cold')
    if bad == 'lost':
        monkeypatch.setattr(bowling, '_night_rim', lambda *_: None)
    pose = twilight_pose(pasture.PastureAim().layout, image)
    if bad is None:
        assert not bowling._night_hits(image, 20203)
        assert pose[0] == pytest.approx(12.16, abs=.05)
        assert len(pose[1]) == 6
    else:
        assert pose is None


@pytest.mark.parametrize('bad', [
    None, 'one', 'frozen', 'initially_centred', 'old_angle', 'wrong_direction', 'not_centred', 'one_new',
    'frozen_new', 'no_sixth', 'hud', 'overlay', 'wrong_score', 'other_turn', 'noisy',
])
def test_warm_pose_rechecks_all_six_after_one_camera_pan(monkeypatch, bad):
    frames = [_warm(10), _warm(70), _warm(140, 36), _warm(210, 36)]
    if bad == 'one':
        frames = frames[:1]
    if bad == 'frozen':
        frames = [frames[0], frames[0].copy()]
    if bad == 'initially_centred':
        frames = frames[-2:]
    if bad in ('old_angle', 'wrong_direction', 'not_centred'):
        shift = {'old_angle': 0, 'wrong_direction': -35, 'not_centred': 17}[bad]
        frames[2:] = [_warm(140, shift), _warm(210, shift)]
    if bad == 'one_new':
        frames.pop()
    if bad in ('frozen_new', 'noisy'):
        frames[-1] = frames[-2].copy()
        if bad == 'noisy':
            frames[-1][240, 530] = 0
    if bad == 'no_sixth':
        frames[-1] = _warm(210, 36, points=RIMS[:-1])
    if bad == 'overlay':
        frames[-1] = _warm(210, 36, overhead=True)
    scores = [(0, 3)] * len(frames)
    if bad == 'wrong_score':
        scores[-1] = (1, 3)
    if bad == 'other_turn':
        scores[-1] = (0, 2)
    monkeypatch.setattr(bowling, 'read_rolls', lambda *args: scores.pop(0))
    ui = _lane_ui(frames)
    if bad == 'hud':
        ui._mg_is_challenge_hud.side_effect = [True, True, True, False]
    result = bowling.aim_roll(ui, 6, 3, 0, board=20203)
    if bad is None:
        assert result[:2] == pytest.approx((0, 639), abs=1.)
    else:
        assert result is None
    if bad in ('one', 'frozen', 'initially_centred'):
        ui.joystick.camera_turn.assert_not_called()
    else:
        ui.joystick.camera_turn.assert_called_once_with(pytest.approx(-3.81, abs=.04))
    ui.device.touch.down.assert_not_called()
