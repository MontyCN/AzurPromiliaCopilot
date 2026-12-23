"""PL20203: the nearest grass rim can be the inner barrel of a triangle."""
from dataclasses import replace

import cv2
import numpy as np
import pytest

from tasks.explore.minigames import bowling, bowling_pasture as pasture
from tasks.explore.minigames.data import minigame_spec
from tests.explore.test_minigame_bowling import _lane_ui, _night_frame

# Independent rim measurements from the two recorded starting views.
EVENING = [(665, 322), (550, 317), (540, 328)]
AFTERNOON = [(444, 327), (303, 328), (470, 320)]
# Synthetic views on the axes between the front and back barrels.
LEFT = [(635, 329), (760, 324), (645, 315)]
RIGHT = [(634, 315), (523, 324), (646, 328)]


def _frame(rims, tick, **kw):
    image = _night_frame(20203, rims, **kw)
    image[240:260, 530:540] = tick
    return image


@pytest.mark.parametrize('rims,yaw,column', [(EVENING, 2., 547), (AFTERNOON, 25.52, 481)])
def test_pasture_fits_three_rims_in_distinct_rows(rims, yaw, column):
    image = _frame(rims, 1)
    aim = pasture.PastureAim()
    measured, bearings = pasture._pose(aim.layout, bowling._night_hits(image, 20203))
    assert measured == pytest.approx(yaw, abs=.05)
    assert len(bearings) == 3 and min(bearings) < 0 < max(bearings)
    assert aim.observe(image)[0] == pytest.approx(column, abs=1.)
    assert aim.observe(image.copy()) is None


@pytest.mark.parametrize('bad', ['two', 'one_side', 'duplicate', 'weak', 'conflicting', 'height', 'spacing'])
def test_refuse_ambiguous_or_incomplete_projection(bad):
    rims = EVENING
    if bad == 'two':
        rims = EVENING[:2]
    if bad == 'one_side':
        rims = [(542, 330), (581, 322), (549, 316)]
    if bad == 'duplicate':
        rims = [*EVENING[:2], EVENING[1]]
    if bad == 'conflicting':
        rims = EVENING + AFTERNOON
    if bad == 'height':
        rims = [*EVENING[:2], (540, 315)]
    if bad == 'spacing':
        rims = [*EVENING[:2], (558, 328)]
    hits = [(x, y, .79 if bad == 'weak' else .91) for x, y in rims]
    assert pasture._pose(pasture.PastureAim().layout, hits) is None


@pytest.mark.parametrize('first,aligned,turn', [(EVENING, LEFT, -9.8), (AFTERNOON, RIGHT, -16.5)])
def test_pasture_rechecks_the_same_column_after_a_measured_turn(monkeypatch, first, aligned, turn):
    monkeypatch.setattr(bowling, 'read_rolls', lambda *args: (0, 3))
    # Two frames with fresh grass but the old camera angle must not request a second drag.
    frames = [_frame(rims, i) for i, rims in enumerate([first] * 4 + [aligned] * 2)]
    ui = _lane_ui(frames)
    result = bowling.aim_roll(ui, 6, 3, 0, board=20203)
    assert result[:2] == pytest.approx((0, 640), abs=1)
    ui.joystick.camera_turn.assert_called_once_with(pytest.approx(turn, abs=.15))
    ui.device.touch.down.assert_not_called()


@pytest.mark.parametrize('bad', [
    'one', 'frozen', 'lost_column', 'overhead', 'wrong_direction', 'wrong_score', 'new_roll', 'no_turn', 'ambiguous',
])
def test_pasture_no_roll_without_new_pose_and_fresh_hud(monkeypatch, bad):
    frames = [_frame(rims, i) for i, rims in enumerate([EVENING, EVENING, LEFT, LEFT])]
    scores = [(0, 3)] * 4
    if bad == 'one':
        frames.pop()
    if bad == 'frozen':
        frames[-1] = frames[-2].copy()
    if bad == 'lost_column':
        frames[-2:] = [_frame(EVENING[:2], i) for i in (3, 4)]
    if bad == 'overhead':
        frames[-1] = _frame(LEFT, 4, overhead=True)
    if bad == 'wrong_direction':
        frames[-2:] = [_frame(RIGHT, i) for i in (3, 4)]
    if bad == 'wrong_score':
        scores[-1] = (1, 3)
    if bad == 'new_roll':
        scores[-1] = (0, 2)
    if bad == 'no_turn':
        frames[-2:] = [_frame(EVENING, i) for i in (3, 4)]
    if bad == 'ambiguous':
        frames = [_frame(EVENING + AFTERNOON, i) for i in (1, 2)]
    monkeypatch.setattr(bowling, 'read_rolls', lambda *args: scores.pop(0))
    ui = _lane_ui(frames)
    assert bowling.aim_roll(ui, 6, 3, 0, board=20203) is None
    assert ui.joystick.camera_turn.call_count == (0 if bad == 'ambiguous' else 1)
    ui.device.touch.down.assert_not_called()


def test_pasture_layout_requires_the_actual_triangles():
    assert not pasture._layout(minigame_spec(20095))
    spec = minigame_spec(20203)
    changed = tuple(replace(o, dx=0.) if o.idx == 3 else o for o in spec.objects)
    assert not pasture._layout(replace(spec, objects=changed))


@pytest.mark.parametrize('board,lang,remaining', [(20095, 'cn', 3), (20203, 'jp', 3), (20203, 'cn', 2)])
def test_other_boards_languages_and_later_rolls_keep_their_own_aim(monkeypatch, board, lang, remaining):
    monkeypatch.setattr(bowling, 'game_lang', lambda: lang)
    monkeypatch.setattr(pasture, 'PastureAim', lambda: pytest.fail('must not use the six-barrel opening'))
    assert bowling.aim_roll(_lane_ui([]), 6, remaining, 0, board=board) is None


def _edge_frame(tick, *, missing=False, blue=True):
    # F at 07:16:23. The three centre detections belong to one triangle.
    # Perspective broadens the two visible rims of the other group.
    image = _frame([(323, 329), (298, 337), (346, 339)], tick)
    for x, y, w, h in ((116, 345, 42, 10), (175, 347, 40, 11)):
        if missing and x == 175:
            continue
        rim = cv2.resize(bowling._night_rim(20203)[0], (w, h), interpolation=cv2.INTER_CUBIC).astype(float)
        patch = np.stack((rim - 17, rim, rim + (15 if blue else -12)), axis=2)
        image[y-h//2:y-h//2+h, x-w//2:x-w//2+w] = np.clip(patch, 0, 255)
    return image


def test_20203_far_left_group_can_only_suggest_an_off_centre_view():
    image = _edge_frame(20)
    hits = bowling._night_hits(image, 20203)
    aim = pasture.PastureAim()
    assert len(hits) == 3 and pasture._pose(aim.layout, hits) is None
    yaw, bearings = pasture._edge_pose(aim.layout, image, hits)
    assert yaw == pytest.approx(39.18, abs=.05)
    assert sum(a < 0 for a in bearings) == 2 and sum(a > 0 for a in bearings) == 3
    assert aim.observe(image)[0] == pytest.approx(342, abs=1.)
    assert aim.tracking and aim.edge
    assert aim.observe(image.copy()) is None
    assert aim.observe(_edge_frame(23)) is None


@pytest.mark.parametrize('bad', [
    'one_left', 'duplicate', 'weak', 'conflict', 'height', 'wrong_side', 'outside', 'single_right', 'brown',
])
def test_20203_edge_rejects_an_ambiguous_second_triangle(monkeypatch, bad):
    image = _edge_frame(20, missing=bad == 'one_left', blue=bad != 'brown')
    hits = bowling._night_hits(image, 20203)
    if bad == 'single_right':
        hits = [(298, 337, .92), (293, 338, .84)]
    if bad == 'wrong_side':
        hits.append((590, 322, .91))
    if bad in ('duplicate', 'weak', 'conflict', 'height', 'outside'):
        left = [(116, 345, .86), (175, 347, .78)]
        if bad == 'duplicate':
            left[-1] = (111, 345, .84)
        if bad == 'weak':
            hits = [(x, y, .79) for x, y, _ in hits]
            left[0] = (116, 345, .79)
        if bad == 'conflict':
            left[-1] = (201, 347, .92)
        if bad == 'height':
            left[-1] = (175, 358, .92)
        if bad == 'outside':
            left = [(99, 348, .86), (128, 353, .83)]
        monkeypatch.setattr(bowling, '_night_hits', lambda *args, **kw: left)
    assert pasture._edge_pose(pasture.PastureAim().layout, image, hits) is None


@pytest.mark.parametrize('case', [
    'one', 'frozen', 'repeat', 'stale', 'one_new', 'wrong_column', 'unsettled', 'missing', 'other_turn',
    'changed_count', 'overhead', 'blocked', None,
])
def test_20203_edge_turn_requires_two_new_regular_aligned_views(monkeypatch, case):
    frames = [_edge_frame(20), _edge_frame(80), _frame(RIGHT, 140), _frame(RIGHT, 200)]
    if case == 'one':
        frames = frames[:1]
    if case == 'frozen':
        frames = [frames[0], frames[0].copy()]
    if case == 'repeat':
        frames[2:] = [_edge_frame(120), _edge_frame(180), _edge_frame(245)]
    if case == 'stale':
        frames[3] = frames[2].copy()
    if case == 'one_new':
        frames.pop()
    if case == 'wrong_column':
        frames[2:] = [_frame(LEFT, 140), _frame(LEFT, 200)]
    if case == 'unsettled':
        frames[2:] = [_frame(AFTERNOON, 140), _frame(AFTERNOON, 200)]
    if case == 'missing':
        frames[2:] = [_frame(RIGHT[:2], 140), _frame(RIGHT[:2], 200)]
    if case == 'overhead':
        frames[-1] = _frame(RIGHT, 200, overhead=True)
    reads = [(0, 3)] * len(frames)
    if case in ('other_turn', 'changed_count'):
        reads[3] = (0, 2) if case == 'other_turn' else (1, 3)
    monkeypatch.setattr(bowling, 'read_rolls', lambda *a: reads.pop(0))
    ui = _lane_ui(frames)
    if case == 'blocked':
        ui._mg_is_challenge_hud.side_effect = [True, True, True, False]
    result = bowling.aim_roll(ui, 6, 3, 0, board=20203)
    if case is None:
        assert result[:2] == pytest.approx((0, 640), abs=1.)
    else:
        assert result is None
    if case in ('one', 'frozen'):
        ui.joystick.camera_turn.assert_not_called()
    else:
        ui.joystick.camera_turn.assert_called_once_with(pytest.approx(-29.5, abs=.4))
    ui.device.touch.down.assert_not_called()
