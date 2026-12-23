"""PL20095 at 07:10:32. The only visible full faces are beyond the front rail."""
from dataclasses import replace
from pathlib import Path

import cv2
import pytest

from tasks.explore.minigames import bowling, bowling_bank as bank, bowling_outer as outer
from tasks.explore.minigames.data import minigame_spec
from tests.explore.test_bowling_bank import _view
from tests.explore.test_minigame_bowling import _lane_ui


def _opening(tick, *, left=593, right=790, right_y=322, yaw=-6.):
    image = _view(yaw, tick, barrels=False)
    path = Path(__file__).resolve().parents[2] / 'assets' / 'explore' / 'MG_BOWLING_BARREL.webp'
    face = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
    rotation = cv2.getRotationMatrix2D((34, 30), 10, 1)
    face = cv2.warpAffine(face, rotation, (68, 60), borderMode=cv2.BORDER_REPLICATE)
    for x, y, scale in ((left, 322, .55), (right, right_y, .54)):
        if x is None:
            continue
        tile = cv2.resize(face, None, fx=scale / 2, fy=scale / 2, interpolation=cv2.INTER_AREA)
        h, w = tile.shape[:2]
        image[y-h:y+h, x-w:x+w] = cv2.resize(tile, None, fx=2, fy=2, interpolation=cv2.INTER_NEAREST)
    return image


def test_only_the_two_outer_barrels_project_to_the_measured_positions():
    spec = minigame_spec(20095)
    image = _opening(1)
    yaw, corner = bank._launch_view(image, 1)
    assert not corner and yaw == pytest.approx(-6., abs=.1)
    assert outer._outer_pixels(spec, yaw) == pytest.approx((595, 795), abs=1.)
    assert outer.opening_pair(spec, image, yaw) == ((593, 322), (790, 322))
    # Do not expand the central opening window of the existing matcher.
    assert bowling._visible_lane(image, 20095)[1] < 330


@pytest.mark.parametrize('bad', [
    'jp', 'other', 'stale_board', 'left', 'right', 'separation', 'height', 'shift', 'body', 'mirror', 'nan',
])
def test_opening_requires_two_current_full_faces_in_the_blue_line_projection(monkeypatch, bad):
    spec = minigame_spec(20095)
    kwargs = {
        'left': dict(left=None), 'right': dict(right=None), 'separation': dict(left=587, right=802),
        'height': dict(right_y=326), 'shift': dict(left=621, right=818),
    }.get(bad, {})
    image = _opening(1, **kwargs)
    if bad == 'jp':
        monkeypatch.setattr(outer, 'game_lang', lambda: 'jp')
    if bad == 'other':
        spec = minigame_spec(20203)
    if bad == 'stale_board':
        spec = replace(spec, objects=tuple(obj for obj in spec.objects if obj.idx != 6))
    if bad == 'body':
        image[322:334, 779:802] = (240, 40, 40)
    yaw = 6. if bad == 'mirror' else float('nan') if bad == 'nan' else -6.
    assert outer.opening_pair(spec, image, yaw) is None


@pytest.mark.parametrize('case', [
    'ok', 'one', 'frozen', 'lost_left', 'moved', 'mixed', 'overhead', 'no_line', 'hud', 'overlay',
    'main', 'stale_turn', 'second', 'score', 'first_only', 'side_single', 'side_frozen', 'not_corner', 'wrong_side',
])
def test_outer_pair_only_allows_a_camera_turn_until_both_bank_views_are_verified(monkeypatch, case):
    front = [_opening(1), _opening(2)]
    side = [_view(39.2, 3), _view(39.2, 4)]
    if case == 'one':
        front.pop()
    if case == 'frozen':
        front[1] = front[0].copy()
    if case == 'lost_left':
        front[1] = _opening(2, left=None)
    if case == 'moved':
        front[1] = _opening(2, left=599, right=796)
    if case == 'mixed':
        front[1] = _view(.5, 2)
    if case == 'overhead':
        front[1][596:682, 490:790] = 0
    if case == 'no_line':
        front[1][365:558, 316:1160] = 0
    if case == 'first_only':
        side = []
    if case == 'side_single':
        side.pop()
    if case == 'side_frozen':
        side[1] = side[0].copy()
    if case == 'not_corner':
        side = [_view(39.2, i, corner=False) for i in (3, 4)]
    if case == 'wrong_side':
        side = [_view(-39.2, i) for i in (3, 4)]
    ui = _lane_ui(front + side)
    if case == 'overlay':
        ui.appear.side_effect = lambda _: True
    if case == 'hud':
        ui._mg_is_challenge_hud.return_value = False
    if case == 'main':
        ui.is_in_main.return_value = True
    state = (int(case == 'score'), 2 if case in ('stale_turn', 'second') else 3)
    monkeypatch.setattr(bowling, 'read_rolls', lambda *args: state)
    plan = bank.BankAim(minigame_spec(20095))
    result = plan.aim(ui, 2 if case == 'second' else 3, 0)
    if case in ('ok', 'first_only', 'side_single', 'side_frozen', 'not_corner', 'wrong_side'):
        ui.joystick.camera_turn.assert_called_once_with(pytest.approx(45.2, abs=.3))
    else:
        ui.joystick.camera_turn.assert_not_called()
    if case == 'ok':
        assert result == (0, None, None)
    else:
        assert result is None
    assert plan.front is None
    ui.device.touch.down.assert_not_called()
