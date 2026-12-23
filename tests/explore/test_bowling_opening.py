"""Use the two recorded Fris viewpoints only to choose the first search pan."""
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from tasks.explore.minigames import bowling, bowling_opening as opening
from tasks.explore.minigames.data import minigame_spec
from tests.explore.test_minigame_bowling import _camera_frame, _lane_ui


def _scene(seed=9, offset=0):
    image = _camera_frame()
    rng = np.random.default_rng(seed)
    image[145:315, 175+offset:1080+offset] = rng.integers(10, 123, (170, 905, 1), dtype=np.uint8)
    return image


def _fix(pid):
    p, heading = {20009: ((98.24, 813.79), 280.), 20203: ((393.2, 289.85), 49.3)}[pid]
    return SimpleNamespace(plane=101000, position=p, local=True, camera=heading, similarity=.98, inlier=.56)


@pytest.mark.parametrize('bad', [
    None, 'angle', 'origin', 'jp', 'other_board', 'expired', 'frozen', 'one_missing', 'no_parallax', 'old_wall',
])
def test_20009_near_hedge_and_far_arch_must_both_match(monkeypatch, bad):
    rng = np.random.default_rng(411)
    ui = _lane_ui([])
    before = ui.device.image = _camera_frame()
    after = _camera_frame()
    for x, y, dx, dy in ((84, 44, 24, 32), (144, 80, 54, 54), (564, 8, -18, 3),
                         (804, 8, -2, 1), (804, 44, -2, 1), (804, 116, -18, 7)):
        x, y = x+160, y+120
        tile = rng.integers(10, 125, (34, 45, 1), dtype=np.uint8)
        before[y:y+34, x:x+45] = tile
        if bad == 'one_missing' and y == 236:
            continue
        if bad == 'old_wall' and dx == 24:
            dx = 12
        if bad == 'no_parallax':
            dx = dy = 0
        after[y+dy:y+dy+34, x+dx:x+dx+45] = tile
    fix = _fix(20009)
    fix.position = (98., 812.8) if bad == 'origin' else (99.68, 812.86)
    fix.camera = 344.4
    monkeypatch.setattr(opening, '_inner_cone', lambda *_: 329. if bad == 'angle' else 344.17)
    monkeypatch.setattr(opening, 'game_lang', lambda: 'jp' if bad == 'jp' else 'cn')
    monkeypatch.setattr(bowling, '_rear_view', lambda _: True)
    opening.remember_opening(ui, minigame_spec(20009), fix)
    pan = opening.take_opening(ui, 20203 if bad == 'other_board' else 20009, 6, 3, 0)
    if bad in ('angle', 'origin', 'jp', 'other_board'):
        assert pan is None
        return
    assert pan.hedge and pan.requested == pytest.approx(21.46, abs=.11)
    pan.stamp -= 25. if bad == 'expired' else 4.
    assert pan.observe(after) is None
    second = after.copy()
    if bad != 'frozen':
        second[400:460, 750:820] = 252
    assert pan.observe(second) == (None if bad else pan.requested)
    ui.device.touch.down.assert_not_called()
    ui.joystick.camera_turn.assert_not_called()


@pytest.mark.parametrize('bad', [
    None, 'angle', 'unknown', 'outside', 'global', 'weak', 'missing', 'plane', 'nan', 'jp', 'other', 'stale',
    'changed_barrel', 'other_turn', 'floor', 'total', 'other_round',
])
@pytest.mark.parametrize('pid', [20009, 20203])
def test_two_minimap_rings_the_layout_and_start_must_agree(monkeypatch, pid, bad):
    spec, fix = minigame_spec(pid), _fix(pid)
    ui = _lane_ui([])
    ui.device.image = _scene()
    inner = 281.65 if pid == 20009 else 52.42
    if bad == 'angle':
        inner += 20.
    if bad == 'outside':
        fix.position = (fix.position[0] + .7, fix.position[1])
    if bad == 'global':
        fix.local = False
    if bad == 'weak':
        fix.inlier = .48
    if bad == 'missing':
        fix.position = None
    if bad == 'plane':
        fix.plane = 100000
    if bad == 'nan':
        fix.camera = float('nan')
    if bad == 'jp':
        monkeypatch.setattr(opening, 'game_lang', lambda: 'jp')
    if bad == 'other':
        spec = minigame_spec(12036)
    if bad == 'stale':
        spec = replace(spec, pos=(0., 0., 0.))
    if bad == 'changed_barrel':
        spec = replace(spec, objects=tuple(o for o in spec.objects if o.tag != 'blq'))
    monkeypatch.setattr(opening, '_inner_cone', lambda *_: None if bad == 'unknown' else inner)
    opening.remember_opening(ui, spec, fix)
    first = opening.take_opening(ui, 12035 if bad == 'other_round' else pid,
                                 10 if bad == 'total' else 6, 2 if bad == 'other_turn' else 3, int(bad == 'floor'))
    if bad is None:
        assert first.requested == pytest.approx(83.98 if pid == 20009 else 69.3, abs=.3)
    else:
        assert first is None
    assert opening.take_opening(ui, pid, 6, 3, 0) is None
    ui.joystick.camera_turn.assert_not_called()
    ui.device.touch.down.assert_not_called()


@pytest.mark.parametrize('pid', [20009, 20203])
@pytest.mark.parametrize('bad', [
    None, 'one', 'same', 'other_scene', 'rotated', 'expired', 'partial', 'no_hud', 'overlay',
    'no_roll', 'popup', 'counter', 'already_visible', 'later', 'no_recheck', 'stable_lane',
])
def test_an_opening_pan_never_licenses_a_roll_even_with_a_known_marker(monkeypatch, pid, bad):
    spec, fix = minigame_spec(pid), _fix(pid)
    a = _scene(seed=6 if bad == 'other_scene' else 9, offset=20 if bad == 'rotated' else 4)
    if bad == 'partial':
        a[184:322, 160:1110] = 50
    if bad == 'overlay':
        a[596:682, 490:790] = 0
    b = a.copy()
    if bad != 'same':
        b[316:364, 300:490] = 182
    frames = [a] if bad == 'one' else [a, b]
    if bad in ('no_recheck', 'stable_lane'):
        frames.append(_camera_frame(643))
    if bad == 'stable_lane':
        frames.append(_camera_frame(646))
    if bad == 'already_visible':
        frames = [_camera_frame(643), _camera_frame(646)]
    ui = _lane_ui(frames)
    ui.device.image = _scene()
    ui._mg_is_challenge_hud.return_value = bad != 'no_hud'
    if bad == 'no_roll':
        ui.appear.side_effect = lambda _: False
    if bad == 'popup':
        ui.appear.side_effect = lambda _: True
    monkeypatch.setattr(opening, '_inner_cone', lambda *_: 281.65 if pid == 20009 else 52.42)
    now = SimpleNamespace(stamp=2.)
    monkeypatch.setattr(opening, 'time', SimpleNamespace(monotonic=lambda: now.stamp))
    opening.remember_opening(ui, spec, fix)
    now.stamp += 23. if bad == 'expired' else 8.
    remaining = 2 if bad == 'later' else 3
    monkeypatch.setattr(bowling, 'read_rolls', lambda *args: (0, 2 if bad == 'counter' else remaining))
    result = bowling.aim_roll(ui, 6, remaining, 0, board=pid)
    assert bool(result) is (bad in ('already_visible', 'stable_lane'))
    turns = [a.args[0] for a in ui.joystick.camera_turn.call_args_list]
    if bad in ('one', 'same', 'no_hud', 'overlay', 'no_roll', 'popup', 'counter', 'already_visible'):
        assert turns == []
    elif bad in ('other_scene', 'rotated', 'expired', 'partial', 'later'):
        assert turns == [49.]
    else:
        assert turns == pytest.approx([83.98 if pid == 20009 else 69.3], abs=.3)
    ui.device.touch.down.assert_not_called()
    assert '_bowling_opening' not in vars(ui)
