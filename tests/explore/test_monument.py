"""T13 遗碑方阵. Only the world HUD and its interaction rows are simulated."""

import math
from dataclasses import replace
from types import SimpleNamespace

import pytest

from tasks.explore.minigames import monument, runner
from tasks.explore.minigames.data import minigame_spec, minigame_specs, solve_t13_monument_square
from tasks.map.world.world import DONE, FAILED, SKIP


def test_monument_plans_leave_completed_tablets_and_clear_the_push_side():
    for spec in minigame_specs(types=[13]):
        goals = {spec.object_world_pos(o)[:2] for o in spec.objects_by_tag('des')}
        assert goals
        raised = {spec.object_world_pos(o) for o in spec.objects_by_spawner(6021500)}
        solved = set()
        for step in solve_t13_monument_square(spec):
            if step['action'] == 'toggle_za':
                raised.symmetric_difference_update({step['pos']})
                continue
            assert step['box_pos'][:2] not in solved
            assert all(math.dist(p[:2], step['stand_pos'][:2]) > 1.5 for p in raised)
            if step['to_pos'][:2] in goals:
                solved.add(step['to_pos'][:2])
        assert solved == goals


def test_monument_direction_from_measured_position():
    step = solve_t13_monument_square(minigame_spec(10182), initially_raised=False)[3]
    # The logged walk timed out, but the actor was on the right side and the push worked.
    assert monument.push_aligned((216.91, 340.41), step)
    assert not monument.push_aligned(None, step)
    assert not monument.push_aligned((216.93, 343.72), step)
    assert not monument.push_aligned((214.63, 342.32), step)
    assert monument.approach_flank((216.93, 343.72), step)
    assert monument.approach_flank((216.91, 340.41), step) is None


class Board:
    """One tablet, three pushes (pl=10166). Its start prompt is by the stone, never by root."""
    CHEST_TAPS = CHEST_ROW_WAIT = CHEST_RETAP = 1

    def __init__(self, monkeypatch, failure=None):
        self.spec = minigame_spec(10166)
        self.plan = [s for s in solve_t13_monument_square(self.spec) if s['action'] == 'push']
        self.pillar = self.spec.object_world_pos(self.spec.objects_by_tag('za')[-1])
        self.up = True
        monkeypatch.setattr(monument, 'pillar_up', lambda _: self.up)
        self.minimap = SimpleNamespace(position=self.spec.pos[:2], update=lambda *a, **k: self.minimap.result)
        self.minimap.result = SimpleNamespace(position=self.spec.pos[:2], camera=None)
        self.device = SimpleNamespace(image=object(), click=self.click)
        self.turns = []
        self.joystick = SimpleNamespace(camera_turn=self.turns.append)
        self.active = False
        self.clicks = []
        self.tablet = self.plan[0]['box_pos']
        self.failure = failure
        self.chest_count = 0
        self.tried_reward = False
        monkeypatch.setattr(runner, 'find_safe_interact_row', self.row)
        monkeypatch.setattr(monument.OCR_MONUMENT_PROGRESS, 'ocr_single_line', lambda _: '0/1')
        monkeypatch.setattr(monument.MonumentSquare, '_step_closer', lambda *args: False)

    def _mg_dismount(self):
        pass

    def _mg_move_to(self, plane, point, **kw):
        assert not kw['allow_fly']
        if self.failure == 'stuck':
            return False
        self.minimap.position = point[:2]
        return True

    def _mg_settle(self, seconds):
        pass

    def loop(self, *, skip_first, timeout):
        assert not skip_first
        return range(4)

    def is_in_main(self):
        return True

    def appear(self, button, **kw):
        return self.active

    def camera_set(self, angle, threshold):
        self.minimap.result = SimpleNamespace(position=self.minimap.position, camera=angle)
        return True

    def row(self, image, keywords):
        if self.active and math.dist(self.minimap.position, self.pillar[:2]) <= 1.8:
            return '按压', '按压'
        if math.dist(self.minimap.position, self.tablet[:2]) > 2.2:
            return None
        if not self.active:
            return ('开启玩法', '开启玩法') if self.failure != 'unknown' else ('开启玩法购买', 'forbidden')
        return '推动', '推动'

    def click(self, action):
        self.clicks.append(action)
        if action == '开启玩法':
            self.active = self.failure != 'inactive'
        elif action == '按压':
            if self.failure != 'ignored_press':
                self.up = not self.up
        elif action == '推动':
            if self.failure == 'ignored':
                return
            self.tablet = self.plan[self.clicks.count('推动') - 1]['to_pos']
            if self.failure == 'sideways':
                self.tablet = self.spec.pos
            if self.clicks.count('推动') == 3 and self.failure != 'counter_still_zero':
                self.active = False

    def interact_until_gone(self, interactions, **kw):
        self.tried_reward = True
        assert self.minimap.position == self.spec.object_world_pos(self.spec.objects_by_tag('chest')[0])[:2]
        return self.failure != 'missing_chest'


def test_monument_activation_and_verified_reward(monkeypatch):
    ui = Board(monkeypatch)
    assert runner.WorldMinigames.solve_t13_monument_square(ui, ui.spec) == DONE
    assert ui.clicks == ['开启玩法', '按压', '推动', '推动', '推动']
    assert ui.tried_reward and ui.chest_count == 1


def test_monument_without_a_destination_does_not_start(monkeypatch):
    ui = Board(monkeypatch)
    spec = minigame_spec(10179)
    broken = replace(spec, objects=tuple(o for o in spec.objects if o.tag != 'des'))
    assert runner.WorldMinigames.solve_t13_monument_square(ui, broken) == SKIP
    assert not ui.clicks and not ui.tried_reward


@pytest.mark.parametrize('failure, clicks', [
    ('unknown', 0), ('stuck', 0), ('inactive', 2), ('ignored_press', 2), ('ignored', 3),
    ('sideways', 3), ('counter_still_zero', 5), ('missing_chest', 5),
])
def test_monument_aborts_on_unconfirmed_step(monkeypatch, failure, clicks):
    ui = Board(monkeypatch, failure)
    assert runner.WorldMinigames.solve_t13_monument_square(ui, ui.spec) == FAILED
    assert len(ui.clicks) == clicks
    assert ui.tried_reward == (failure == 'missing_chest')
    assert ui.chest_count == 0


def test_monument_pillar_keeps_same_action_but_changes_colour(monkeypatch):
    ui = Board(monkeypatch)
    ui.active = True
    board = monument.MonumentSquare(ui, ui.spec)
    assert ui.pillar in board.raised
    assert board._toggle(ui.pillar)
    assert ui.pillar not in board.raised
    assert board._toggle(ui.pillar)
    assert ui.pillar in board.raised and ui.clicks == ['按压', '按压']
    monkeypatch.setattr(monument, 'pillar_up', lambda _: None)
    assert not board._toggle(ui.pillar)
    assert ui.clicks == ['按压', '按压']


def test_monument_pillar_ignores_background_and_distinguishes_raised_from_lowered():
    import numpy as np

    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    frame[:250] = (242, 138, 67)
    assert monument.pillar_up(frame) is None
    frame[419:560, 473:593] = (242, 138, 67)
    assert monument.pillar_up(frame) is True
    frame[419:560, 473:593] = (71, 151, 246)
    assert monument.pillar_up(frame) is False
    frame[500:615, 868:980] = (242, 138, 67)
    assert monument.pillar_up(frame) is True


def test_monument_10166_uses_one_pillar_as_a_stop_and_lowers_the_other():
    spec = minigame_spec(10166)
    toggle, first, second, third = solve_t13_monument_square(spec)
    assert toggle == {'action': 'toggle_za', 'pos': (254.168, -113.41, 132.865)}
    assert first['to_pos'] == second['box_pos'] == (245.943, -115.511, 132.865)
    assert second['to_pos'] == third['box_pos'] == (249.008, -110.333, 132.865)
    assert third['to_pos'] == spec.object_world_pos(spec.objects_by_tag('des')[0])


@pytest.mark.parametrize('cameras, expected', [
    ((24, 78, 30, 31), True),  # pl=10166 second push. Correct after late camera drift.
    ((55, 55, 31, 31), True),  # One measured correction. Do not pan twice on delayed video.
    ((84, 84, 48, 48), True),  # PL10166, against the south wall after lowering the pillar.
    ((70, 70, 70, 70), False),
    ((24, 78, 78, 78), False),
    ((24, 37, 24, 37), False),  # close to target, but still swinging
    ((None, 31, None, 31), False),
])
def test_monument_camera_must_be_stable_on_both_prompt_frames(monkeypatch, cameras, expected):
    ui = Board(monkeypatch)
    board = monument.MonumentSquare(ui, ui.spec)
    ui.active = True
    step = solve_t13_monument_square(ui.spec, initially_raised=False)[1]
    fixes = iter(SimpleNamespace(position=(242.68, -115.72), camera=c, rotation=116) for c in cameras)
    ui.minimap.update = lambda *a, **kw: next(fixes)
    ui.device.click = ui.clicks.append
    assert board._row(monument.PUSH, click=True, push=step) is expected
    assert ui.clicks == (['推动'] if expected else [])
    if cameras[0] == 55:
        assert len(ui.turns) == 1 and -16 < ui.turns[0] < -14


def test_monument_damps_the_next_pan_at_a_wall(monkeypatch):
    ui = Board(monkeypatch)
    ui.active = True
    ui.loop = lambda **kwargs: range(6)
    board = monument.MonumentSquare(ui, ui.spec)
    cameras = iter((65, 65, 350, 350, 31, 31))
    ui.minimap.update = lambda *a, **k: SimpleNamespace(position=(242.68, -115.72), camera=next(cameras))
    ui.device.click = ui.clicks.append
    assert board._row(monument.PUSH, click=True, push=solve_t13_monument_square(ui.spec, initially_raised=False)[1])
    assert ui.clicks == ['推动']
    assert len(ui.turns) == 2 and -22 < ui.turns[0] < -20 and 12 < ui.turns[1] < 15


def test_monument_last_fraction_of_a_metre_releases_before_receiving_the_next_frame(monkeypatch):
    from unittest.mock import MagicMock

    spec = minigame_spec(10166)
    step = solve_t13_monument_square(spec, initially_raised=False)[2]
    fix = SimpleNamespace(position=(244.82, -108.19), camera=121)
    ui = SimpleNamespace(device=MagicMock(), minimap=SimpleNamespace(update=lambda *a, **k: fix),
                         _mg_settle=MagicMock())
    touch = MagicMock()
    for method in ('down', 'commit', 'move', 'wait', 'up'):
        getattr(touch, method).return_value = touch
    monkeypatch.setattr('tasks.map.control.joystick.TouchBuilder', lambda *a, **k: touch)
    assert monument.MonumentSquare(ui, spec)._step_closer(step)
    assert [call[0] for call in touch.method_calls[-4:]] == ['wait', 'up', 'commit', 'send']
    assert 180 <= touch.wait.call_args.args[0] <= 320


def test_pl10173_pillar_approach_cannot_go_through_the_first_tablet():
    spec = minigame_spec(10173)
    toggle, push, *_ = solve_t13_monument_square(spec)
    board = monument.MonumentSquare(None, spec)
    path = monument.pillar_bypass(push['stand_pos'][:2], toggle['pos'], board.tablets, board.floor)
    assert len(path) == 2
    pts = (push['stand_pos'], *path, toggle['pos'])
    for a, b in zip(pts, pts[1:]):
        for i in range(21):
            p = tuple(x + (y - x) * i / 20 for x, y in zip(a, b))
            assert math.dist(p[:2], push['box_pos'][:2]) > 1.5
    assert not monument.pillar_bypass(path[-1][:2], toggle['pos'], board.tablets, board.floor)


def _pl10182_after_push(monkeypatch, *, blocked=False):
    """The third push lands on the north edge. Its next use is five steps later from the north."""
    spec = minigame_spec(10182)
    plan = solve_t13_monument_square(spec)
    target = plan[3]['to_pos']
    ui = Board(monkeypatch)
    ui.active = True
    board = monument.MonumentSquare(ui, spec)
    board.raised.remove(plan[0]['pos'])
    board.tablets[1] = target
    ui.tablet = target
    ui.minimap.position = (225.86, 344.51)
    ui.moves = []

    def walk(point, threshold=.65):
        ui.moves.append(point)
        if point == target:
            # 03:26:46.552. No 推动 from this side, even 1.4 m from the stone.
            ui.minimap.position = (227.4, 350.82)
            return True
        if blocked:
            return False
        ui.minimap.position = point[:2]
        return True

    board._walk = walk
    return board, target, plan[4:]


def test_pl10182_landing_walks_around_the_tablet_for_read_only_verification(monkeypatch):
    board, target, remaining = _pl10182_after_push(monkeypatch)
    ui = board.ui
    last = remaining[-1]
    reads = []

    def row(image, keywords):
        if monument.push_aligned(ui.minimap.position, last):
            reads.append(ui.minimap.position)
            return '推动', '推动'
        return None

    monkeypatch.setattr(runner, 'find_safe_interact_row', row)
    assert board._verify_landing(target, remaining)
    assert len(ui.moves) == 4 and len(reads) == 2
    assert ui.moves[-1] == pytest.approx(last['stand_pos'])
    # Sample the path from the logged front stop through both flanks, not through the stone.
    points = [(227.4, 350.82), *(p[:2] for p in ui.moves[1:])]
    for a, b in zip(points, points[1:]):
        for i in range(31):
            pos = tuple(x + (y - x) * i / 30 for x, y in zip(a, b))
            assert math.dist(target[:2], pos) >= 1.35
    assert not ui.clicks and not ui.tried_reward


def test_pl10182_blocked_landing_never_pushes_or_skips_ahead(monkeypatch):
    board, target, remaining = _pl10182_after_push(monkeypatch, blocked=True)
    monkeypatch.setattr(runner, 'find_safe_interact_row', lambda *a, **k: None)
    assert not board._verify_landing(target, remaining)
    assert len(board.ui.moves) == 2
    assert remaining[-1]['stand_pos'] not in board.ui.moves
    assert not board.ui.clicks


def test_pl10182_no_usable_later_pose_or_missing_prompt_is_not_a_landing(monkeypatch):
    board, target, remaining = _pl10182_after_push(monkeypatch)
    monkeypatch.setattr(runner, 'find_safe_interact_row', lambda *a, **k: None)
    assert not board._verify_landing(target, remaining[:-1])
    assert board.ui.moves == [target]
    assert not board._verify_landing(target, remaining)
    assert not board.ui.clicks


def test_pl20385_start_can_be_read_from_the_steps_without_permitting_a_push(monkeypatch):
    spec = minigame_spec(20385)
    step = solve_t13_monument_square(spec)[0]
    ui = Board(monkeypatch)
    board = monument.MonumentSquare(ui, spec)
    ui.tablet = step['box_pos']
    ui.minimap.position = (111.29, 1223.21)
    assert not monument.push_aligned(ui.minimap.position, step)
    assert board._pose(step, monument.START)
    assert ui.clicks == ['开启玩法']
    ui.minimap.result = SimpleNamespace(position=ui.minimap.position, camera=103)
    assert not board._row(monument.PUSH, click=True, push=step)
    assert ui.clicks == ['开启玩法']


def test_pl20385_start_requires_two_exact_rows_on_the_world_hud(monkeypatch):
    spec = minigame_spec(20385)
    ui = Board(monkeypatch)
    board = monument.MonumentSquare(ui, spec)
    ui.minimap.position = (111.28, 1222.68)
    rows = iter([('开启玩法', 'start'), None, ('开启玩法购买', 'forbidden'), ('开启玩法', 'start')])
    monkeypatch.setattr(runner, 'find_safe_interact_row', lambda *a, **k: next(rows))
    assert not board._start_from_here()
    assert not ui.clicks
    ui.minimap.position = spec.pos[:2]
    assert not board._start_from_here()
    assert not ui.clicks


@pytest.mark.parametrize('outcome', ['confirmed', 'blocked', 'missing', 'inactive'])
def test_pl20385_check_the_first_landing_before_lowering_the_support(monkeypatch, outcome):
    spec = minigame_spec(20385)
    plan = solve_t13_monument_square(spec)
    ui = Board(monkeypatch)
    ui.active = True
    board = monument.MonumentSquare(ui, spec)
    target = plan[0]['to_pos']
    pillar = plan[1]['pos']
    assert math.dist(plan[-1]['stand_pos'][:2], pillar[:2]) == pytest.approx(1.25, abs=.01)
    index = min(range(len(board.tablets)), key=lambda i: math.dist(plan[0]['box_pos'][:2], board.tablets[i][:2]))
    board.tablets[index] = target
    ui.tablet = target
    ui.minimap.position = plan[0]['stand_pos'][:2]
    points = []
    initial = (117.17, 1223.48)

    def walk(point, threshold=.65):
        ui.minimap.position = initial if point == target else point[:2]
        points.append(ui.minimap.position)
        if point != target and outcome == 'inactive':
            ui.active = False
        return point == target or outcome != 'blocked'

    def read(_image, keywords):
        if outcome != 'missing' and math.dist(ui.minimap.position, (118.50, 1221.39)) < .2:
            return '推动', '推动'
        return None

    board._walk = walk
    monkeypatch.setattr(runner, 'find_safe_interact_row', read)
    assert board._verify_landing(target, plan[1:]) == (outcome == 'confirmed')
    assert pillar in board.raised and not ui.clicks and not ui.tried_reward
    assert plan[-1]['stand_pos'][:2] not in points
    if outcome == 'confirmed':
        assert len(points) == 3
        assert points[-1] == pytest.approx((118.50, 1221.39), abs=.02)
        for a, b in zip(points, points[1:]):
            for i in range(21):
                p = tuple(x + (y - x) * i / 20 for x, y in zip(a, b))
                assert min(math.dist(p, q[:2]) for q in [target, pillar]) > 1.65


def test_pl20385_no_guess_when_the_only_valid_side_is_occupied(monkeypatch):
    spec = minigame_spec(20385)
    plan = solve_t13_monument_square(spec)
    board = monument.MonumentSquare(Board(monkeypatch), spec)
    target = plan[0]['to_pos']
    board.tablets.append((118.5, 1221.39, target[2]))
    assert board._landing_side(target, (117.17, 1223.48)) is None


def test_all_monument_gap_stances_clear_the_adjacent_tablet():
    changed = []
    for spec in minigame_specs(types=[13]):
        board = monument.MonumentSquare(None, spec)
        for i, step in enumerate(solve_t13_monument_square(spec), 1):
            if step['action'] != 'push':
                continue
            stance = monument.gap_stance(spec.pos[:2], step, board.tablets)
            box = step['box_pos']
            if stance:
                changed.append((spec.id, i))
                assert monument.push_aligned(stance[:2], step)
                assert math.dist(stance[:2], box[:2]) < 1.6
                assert all(math.dist(stance[:2], p[:2]) > 1.70
                           for p in board.tablets if math.dist(p[:2], box[:2]) > .3)
            moved = min(range(len(board.tablets)), key=lambda j: math.dist(board.tablets[j][:2], box[:2]))
            board.tablets[moved] = step['to_pos']
    assert sorted(changed) == [(20388, 8), (20389, 1), (20389, 6)]


@pytest.mark.parametrize('adjusted, count, expected', [(False, 1, False), (True, 2, False), (True, 1, True)])
def test_pl20389_narrow_gap_refuses_the_wrong_tablet_or_multiple_push_rows(monkeypatch, adjusted, count, expected):
    spec = minigame_spec(20389)
    step = solve_t13_monument_square(spec)[0]
    ui = Board(monkeypatch)
    ui.active = True
    ui.device.click = ui.clicks.append
    board = monument.MonumentSquare(ui, spec)
    pose = monument.gap_stance(spec.pos[:2], step, board.tablets) if adjusted else step['stand_pos']
    ui.minimap.result = SimpleNamespace(position=pose[:2], camera=monument.bearing(step['box_pos'], step['to_pos']))
    rows = [SimpleNamespace(ocr_text='推动', button='推动')] * count
    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', lambda _: rows)
    assert board._row(monument.PUSH, click=True, push=step) is expected
    assert ui.clicks == (['推动'] if expected else [])


@pytest.mark.parametrize('condition', ['safe', 'combat', 'popup', 'gap', 'wall', 'low', 'moving'])
def test_pl20385_blocked_lip_recovery_has_a_checked_floor_and_a_single_release(monkeypatch, condition):
    from unittest.mock import MagicMock

    spec = minigame_spec(20385)
    step = solve_t13_monument_square(spec)[0]
    ui = Board(monkeypatch)
    board = monument.MonumentSquare(ui, spec)
    ui.is_field_combat = lambda: condition == 'combat'
    ui.appear = lambda b, **kwargs: b != monument.POPUP_CONFIRM or condition == 'popup'
    ui.nav_height_here = lambda here: 242.6 if condition == 'low' else 250.8
    mesh = SimpleNamespace(vertex_y=True, tags=[0], contains=lambda t, p: condition != 'gap' or p[1] < 1224.,
                           candidates=lambda *a, **k: [0], height=lambda *a: 250.8)
    ui.nav_walk = lambda plane: SimpleNamespace(mesh=mesh)
    if condition == 'wall':
        board.tablets.append(step['stand_pos'])
    frames = iter([SimpleNamespace(position=(111.28, 1222.68), local=True, similarity=.95, inlier=.72,
                                   camera=camera if condition == 'moving' else 147)
                   for camera in [141, 174, 143, 175]])
    ui.minimap.update = lambda *a, **kw: next(frames)
    pulse = MagicMock()
    monkeypatch.setattr(monument, 'walk_pulse', pulse)
    assert board._step_onto_board(step) == (condition == 'safe')
    if condition == 'safe':
        pulse.assert_called_once()
        assert pulse.call_args.kwargs['hop'] and pulse.call_args.args[-1] <= 320
    else:
        pulse.assert_not_called()
    assert not ui.clicks


def _inspection_board(monkeypatch, pl, positions, action):
    from unittest.mock import Mock

    spec = minigame_spec(pl)
    ui = Board(monkeypatch)
    ui.active = True
    ui.is_field_combat = lambda: False
    ui.appear = lambda button, **kw: button != monument.POPUP_CONFIRM
    ui.minimap.position = positions[0]
    fixes = [SimpleNamespace(position=p, plane=spec.plane, local=True, similarity=.96, inlier=.65, camera=33.)
             for p in positions]
    ui.minimap.update = Mock(side_effect=fixes)
    ui.loop = lambda **kwargs: range(len(positions))
    ui.camera_set = Mock(return_value=False)
    row = SimpleNamespace(ocr_text=action[0], center=(809, 363), button=action[0])
    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', Mock(return_value=[row]))
    return monument.MonumentSquare(ui, spec)


def _night_switch(colour=(255, 156, 80)):
    import cv2
    import numpy as np

    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    image[405:490, 355:967] = (42, 100, 240)  # Nearby glowing tiles (a V 203 dusk floor is not lowered).
    cv2.ellipse(image, (817, 586), (93, 65), 0, 89, 271, colour, 14)
    return image


def _side_switch(colour=(252, 181, 160), fragment=True):
    import cv2
    import numpy as np

    image = np.full((720, 1280, 3), 45, np.uint8)
    image[421:465, 676:814] = (130, 171, 240)  # Glowing blue tile, V >= 235.
    arc = np.array([(784, 482), (818, 491), (846, 489), (852, 503),
                    (862, 519), (874, 528), (901, 535)], np.int32)
    cv2.polylines(image, [arc], False, colour, 7)
    if fragment:
        cv2.ellipse(image, (943, 505), (14, 27), 0, 0, 350, colour, 6)
    return image


@pytest.mark.parametrize('bad', [
    'missing', 'solid', 'mixed', 'skill', 'streak', 'left', 'blank', 'wrong_shape', None,
])
def test_10182_right_ring_needs_the_bent_arc_and_a_second_segment_outside_the_controls(bad):
    import cv2

    frame = _side_switch(fragment=bad != 'missing')
    if bad == 'wrong_shape':
        frame = frame[::2, ::2]
    if bad == 'solid':
        frame[480:540, 780:906] = (252, 181, 160)
    if bad == 'mixed':
        frame[510:538, 764:792] = (20, 98, 251)
    if bad in ('skill', 'blank', 'streak'):
        frame[470:570, 740:1000] = 45
    if bad == 'skill':
        for centre, radius in [((897, 468), 42), ((831, 531), 29), ((1023, 530), 73), ((902, 583), 46)]:
            cv2.circle(frame, centre, radius, (252, 181, 160), -1)
    if bad == 'streak':
        cv2.line(frame, (780, 480), (903, 538), (252, 181, 160), 9)
        cv2.ellipse(frame, (943, 505), (14, 27), 0, 0, 350, (252, 181, 160), 6)
    if bad == 'left':
        frame = frame[:, ::-1].copy()
    assert monument._side_light(frame) is (True if bad is None else None)


@pytest.mark.parametrize('bad', [
    'jp', 'other', 'stale', 'early', 'wrong_plane', 'missing', 'blue_elsewhere', 'one_blue', 'popup', None,
])
def test_pl10182_side_switch_needs_local_frames_and_blue_at_the_same_position(monkeypatch, bad):
    original = monument.pillar_up
    here = (222.55, 350.82)
    board = _inspection_board(monkeypatch, 10182, [here] * 4, monument.PRESS)
    ui = board.ui
    ui.device.image = _side_switch()
    assert original(ui.device.image) is False and monument._night_pillar(ui.device.image) is True
    monkeypatch.setattr(monument, 'pillar_up', original)
    monkeypatch.setattr(monument, 'game_lang', lambda: 'jp' if bad == 'jp' else 'cn')
    monkeypatch.setattr(runner, 'find_safe_interact_row', lambda *a, **k: ('按压', '按压'))
    point = solve_t13_monument_square(board.spec)[0]['pos']
    if bad == 'other':
        assert board._pillar_state((219.18, 341.692, 142.784)) is False
        return
    board._walk = lambda *a, **k: True

    def frames(**kwargs):
        for i in range(2):
            if ui.clicks:
                ui.device.image = _side_switch((20, 98, 251))
                if bad == 'missing' or (bad == 'one_blue' and i):
                    ui.device.image[470:570, 740:1000] = 45
                if bad == 'blue_elsewhere':
                    ui.device.image = _night_switch((20, 98, 251))
                if bad == 'popup':
                    ui.appear = lambda *a, **kw: True
            yield None

    def locate(*args, **kwargs):
        return SimpleNamespace(position=here, local=not (bad == 'early' or (ui.clicks and bad == 'stale')),
                               plane=101000 if bad == 'wrong_plane' else 100000, similarity=.95, inlier=.7)

    ui.loop = frames
    ui.minimap.update = locate
    assert board._toggle(point) == (bad is None)
    assert ui.clicks == ([] if bad in ('jp', 'wrong_plane', 'early') else ['按压'])
    assert (point in board.raised) == (bad is not None)
    assert not ui.tried_reward


@pytest.mark.parametrize('bad', [None, 'unchanged', 'obscured', 'mixed', 'solid', 'other', 'jp',
                                 'far', 'multiple', 'one_blue'])
def test_pl10182_night_switch_requires_stable_row_and_local_colour_change(monkeypatch, bad):
    original = monument.pillar_up
    here = (224., 350.13) if bad == 'far' else (222.51, 350.13)
    board = _inspection_board(monkeypatch, 10182, [here, here], monument.PRESS)
    monkeypatch.setattr(monument, 'pillar_up', original)
    monkeypatch.setattr(monument, 'game_lang', lambda: 'jp' if bad == 'jp' else 'cn')
    ui = board.ui
    point = solve_t13_monument_square(board.spec)[0]['pos']
    image = _night_switch()
    ui.device.image = image
    assert original(image) is False
    assert monument._night_pillar(image) is True
    if bad == 'other':
        assert board._pillar_state((221.053, 353.491, 142.784)) is False
        return
    if bad == 'mixed':
        image[520:630, 866:904] = (20, 98, 251)
    if bad == 'solid':
        image[519:650, 699:837] = (255, 156, 80)
    if bad == 'multiple':
        runner.OCR_MG_INTERACT.detect_and_ocr.return_value *= 2
    board._walk = lambda *a, **k: True
    monkeypatch.setattr(runner, 'find_safe_interact_row', lambda *a, **kw: ('按压', '按压'))

    def frames(**kwargs):
        for i in range(2):
            if ui.clicks and bad != 'unchanged':
                lost = bad == 'obscured' or (bad == 'one_blue' and i)
                ui.device.image = _night_switch((0, 0, 0) if lost else (20, 98, 251))
            yield i

    ui.loop = frames
    assert board._toggle(point) == (bad is None)
    assert ui.clicks == (['按压'] if bad in (None, 'unchanged', 'obscured', 'one_blue') else [])
    assert (point in board.raised) == (bad is not None)
    assert not ui.tried_reward


@pytest.mark.parametrize('bad', [None, 'neighbour', 'stale', 'motion', 'multiple', 'overlay', 'wrong_row'])
def test_pl20386_landing_evidence_is_independent_of_the_next_push_angle(monkeypatch, bad):
    here = [(747.25, -148.80), (747.27, -148.80)]
    if bad == 'motion':
        here[1] = (747.82, -148.80)
    board = _inspection_board(monkeypatch, 20386, here, monument.PUSH)
    plan = solve_t13_monument_square(board.spec)
    target = plan[1]['to_pos']
    board.tablets[1] = target
    ui = board.ui
    if bad == 'neighbour':
        board.tablets[0] = (746., -148., 237.)
    if bad == 'stale':
        ui.minimap.update.side_effect = [SimpleNamespace(local=False)] * 2
    if bad == 'multiple':
        runner.OCR_MG_INTERACT.detect_and_ocr.return_value *= 2
    if bad == 'overlay':
        ui.appear = lambda *a, **k: True
    if bad == 'wrong_row':
        runner.OCR_MG_INTERACT.detect_and_ocr.return_value[0].ocr_text = '按压'
    assert not monument.push_aligned(here[0], plan[3])
    assert board._inspect_object(target, monument.PUSH) == (bad is None)
    assert not ui.clicks and not ui.tried_reward
    ui.camera_set.assert_not_called()


def test_pl20386_read_only_landing_does_not_authorize_an_actual_push(monkeypatch):
    board = _inspection_board(monkeypatch, 20386, [(747.25, -148.80), (747.27, -148.80)], monument.PUSH)
    plan = solve_t13_monument_square(board.spec)
    board.tablets[1] = plan[1]['to_pos']
    board._walk = lambda *a, **kw: False
    ui = board.ui
    assert board._pose(plan[3], monument.PUSH, click=False)
    ui.camera_set.assert_not_called()
    assert not board._pose(plan[3], monument.PUSH, click=True)
    assert not ui.clicks and not ui.tried_reward


@pytest.mark.parametrize('bad', [None, 'colour', 'distance', 'missing', 'combat', 'unchanged'])
def test_pl20385_short_walk_timeout_still_requires_the_exact_pillar_and_transition(monkeypatch, bad):
    point = (122.12, 1224.23) if bad != 'distance' else (122.12, 1225.02)
    board = _inspection_board(monkeypatch, 20385, [point, point], monument.PRESS)
    pillar = solve_t13_monument_square(board.spec)[1]['pos']
    ui = board.ui
    ui.pillar = pillar
    ui.minimap.position = point
    board._walk = lambda *a, **kw: False
    if bad == 'colour':
        ui.up = False
    elif bad == 'missing':
        runner.OCR_MG_INTERACT.detect_and_ocr.return_value = []
    elif bad == 'combat':
        ui.is_field_combat = lambda: True
    elif bad == 'unchanged':
        ui.failure = 'ignored_press'
    monkeypatch.setattr(runner, 'find_safe_interact_row', lambda *a, **kw: ('按压', '按压'))
    assert board._toggle(pillar) == (bad is None)
    assert ui.clicks == (['按压'] if bad in (None, 'unchanged') else [])
    assert (pillar in board.raised) == (bad is not None)
    assert not ui.tried_reward


@pytest.mark.parametrize('bad', [
    None, 'global', 'plane', 'height', 'gate', 'water', 'missing', 'jump', 'occupied', 'overshoot',
    'unchanged', 'hidden', 'wrong_row', 'early', 'combat', 'popup', 'single', 'other_server',
])
def test_20385_switch_walk_around_the_verified_tablet(monkeypatch, bad):
    from tasks.map.route.walk import load_walk

    start = (118.72, 1221.62)
    board = _inspection_board(monkeypatch, 20385, [start] * 3, monument.PRESS)
    ui = board.ui
    plan = solve_t13_monument_square(board.spec)
    point = plan[1]['pos']
    moved = plan[0]['to_pos']
    board.tablets[1] = moved
    via = monument.pillar_bypass(start, point, board.tablets, board.floor)
    assert math.dist(via[0][:2], (117.74, 1225.33)) < .02
    # 03:11:14 the old straight first leg cuts through the moved tablet.
    assert min(math.dist(tuple(a + i / 30 * (b - a) for a, b in zip(start, via[0])), moved[:2])
               for i in range(31)) < .55
    ui.is_flying = ui.is_mounted = lambda: False
    ui.is_field_combat = lambda: bad == 'combat'
    ui.appear = lambda a, **kw: a != monument.POPUP_CONFIRM or bad == 'popup'
    ui.nav_height_here = lambda p: 242.44 if bad == 'height' else 250.53
    ui.nav_flight_clear_of_gates = lambda *a: bad != 'gate'
    walk = load_walk(101000)
    ui.nav_walk = lambda _: walk
    ui.loop = lambda **kwargs: range(1 if bad == 'single' else 3)
    path = []

    def locate(*args, **kw):
        return SimpleNamespace(position=ui.minimap.position, local=bad != 'global', similarity=.95,
                               inlier=.75, plane=100000 if bad == 'plane' else 101000)

    def walk_to(p, threshold):
        assert threshold == .65 and p[2] == point[2] and not ui.clicks
        path.append(p[:2])
        ui.minimap.position = (117.84, 1226.74) if bad == 'overshoot' else p[:2]
        # A timed-out final leg still permits independent local verification.
        return p[:2] != monument._PRESS_STANCE

    ui.minimap.update = locate
    board._walk = walk_to
    if bad == 'other_server':
        monkeypatch.setattr(monument, 'game_lang', lambda: 'jp')
        assert board._west_switch(point) is None
        return
    if bad == 'water':
        monkeypatch.setattr(walk, 'line', lambda *args: SimpleNamespace(water=True))
    if bad == 'missing':
        monkeypatch.setattr(walk.mesh, 'candidates', lambda *a, **k: [])
    if bad == 'jump':
        monkeypatch.setattr(walk.mesh, 'route', lambda *a, **k: SimpleNamespace(status='mesh', points=[object()]))
    if bad == 'occupied':
        board.tablets.append((116.4, 1223., 250.53))
    if bad == 'unchanged':
        ui.failure = 'ignored_press'
    if bad == 'hidden':
        ui.up = False
    if bad == 'wrong_row':
        runner.OCR_MG_INTERACT.detect_and_ocr.return_value[0].ocr_text = '推动'
    if bad == 'early':
        ui.active = False
        ui.appear = lambda *a, **k: False
    monkeypatch.setattr(runner, 'find_safe_interact_row', lambda *a, **kw: ('按压', '按压'))
    assert board._toggle(point) is (bad is None)
    assert ui.clicks == (['按压'] if bad in (None, 'unchanged') else [])
    assert (point in board.raised) == (bad is not None)
    assert not ui.tried_reward
    if bad is None:
        assert path == [*monument._WEST_CORNERS, monument._PRESS_STANCE]
        for a, b in zip([start, *path], path):
            for i in range(31):
                p = tuple(u + (v - u) * i / 30 for u, v in zip(a, b))
                assert min(math.dist(p, q[:2]) for q in board.tablets) >= 1.45
    if bad == 'overshoot':
        assert len(path) == 1
