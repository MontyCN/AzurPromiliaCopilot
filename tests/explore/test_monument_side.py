"""T13 遗碑方阵: raising a lowered pillar, walking round a moved tablet, and the elite by the PL20389 board."""

import math
from types import SimpleNamespace

import numpy as np
import pytest

from tasks.explore.minigames import monument, runner
from tasks.explore.minigames.data import minigame_spec, solve_t13_monument_square
from tasks.map.world.world import FAILED, SKIP

PILLAR = (895.854, -18.089, 245.22)


class Ui:
    """World HUD of a started board: 按压 is offered beside the pillar, not on top of it (PL20388 06:00:36)."""

    def __init__(self, monkeypatch, position):
        self.minimap = SimpleNamespace(position=position, update=lambda *a, **k: self.minimap.result)
        self.minimap.result = SimpleNamespace(position=position)
        self.device = SimpleNamespace(image=np.zeros((720, 1280, 3), np.uint8), click=self.clicks_append)
        self.clicks = []
        self.walks = []
        self.cameras = []
        self.up = False
        monkeypatch.setattr(monument, 'pillar_up', lambda _: self.up)
        monkeypatch.setattr(runner, 'find_safe_interact_row', self.row)

    def clicks_append(self, action):
        self.clicks.append(action)
        self.up = not self.up

    def row(self, image, keywords):
        gap = math.dist(self.minimap.position, PILLAR[:2])
        return ('按压', '按压') if 1.2 <= gap <= 2.0 else None

    def _mg_move_to(self, plane, point, **kw):
        self.walks.append(point)
        self.minimap.position = point[:2]
        return True

    def _mg_settle(self, seconds):
        pass

    def camera_set(self, angle, threshold):
        self.cameras.append(round(angle))
        return True

    def loop(self, *, skip_first=False, timeout=None):
        return range(4)

    def is_in_main(self):
        return True

    def appear(self, button, **kw):
        return True

    def is_field_combat(self):
        return False


def _after_second_step(monkeypatch):
    spec = minigame_spec(20388)
    plan = solve_t13_monument_square(spec)
    ui = Ui(monkeypatch, (890.8, -10.43))
    board = monument.MonumentSquare(ui, spec)
    board.tablets[0] = plan[1]['to_pos']
    board.raised.discard(PILLAR)
    return ui, board, plan


def test_pl20388_lowered_pillar_is_raised_from_the_adjacent_tile(monkeypatch):
    ui, board, plan = _after_second_step(monkeypatch)
    assert plan[2] == {'action': 'toggle_za', 'pos': PILLAR}
    stance = board._side_stance(PILLAR)
    # The verified 02:28:36 press was at (895.49, -16.39), on the northern tile.
    assert math.dist(stance[:2], (895.49, -16.39)) < .4
    assert abs(math.dist(stance[:2], PILLAR[:2]) - 1.7) < 1e-9
    assert all(math.dist(stance[:2], p[:2]) > 2. for p in [*board.tablets, *board.raised])
    assert board._toggle(PILLAR)
    assert ui.walks and all(math.dist(w[:2], PILLAR[:2]) > 1.5 for w in ui.walks)
    # The raise is read at once, so the camera is not turned (07:49:48: turning first lost a plain raise).
    assert ui.cameras == []
    assert ui.clicks == ['按压'] and PILLAR in board.raised


def test_raised_pillar_is_still_approached_directly(monkeypatch):
    spec = minigame_spec(20388)
    ui = Ui(monkeypatch, (897.4, -22.1))
    board = monument.MonumentSquare(ui, spec)
    ui.up = True
    assert PILLAR in board.raised
    walks = []
    board._walk = lambda point, threshold=.65: walks.append((point, threshold)) or False
    board._inspect_object = lambda *a, **k: False
    ui._has_nav_context = lambda: False
    board._toggle(PILLAR)
    assert walks[0] == (PILLAR, 1.5)


def test_pl20388_verification_walks_round_the_tablet_corner():
    step = solve_t13_monument_square(minigame_spec(20388))[7]
    here = (903.97, -14.02)  # 02:30:03, beside the moved tablet
    corner = monument.approach_flank(here, step)
    assert corner is not None
    box, stand = step['box_pos'][:2], step['stand_pos'][:2]
    for a, b in ((here, corner[:2]), (corner[:2], stand)):
        for i in range(51):
            p = tuple(x + (y - x) * i / 50 for x, y in zip(a, b))
            assert math.dist(p, box) >= 1.07
    assert math.dist(corner[:2], (905.338, -17.86)) > 3.
    # The straight walk cut the corner within 0.93 m of the centre.
    ex, ez = stand[0] - here[0], stand[1] - here[1]
    t = ((box[0] - here[0]) * ex + (box[1] - here[1]) * ez) / (ex * ex + ez * ez)
    assert math.dist(box, (here[0] + t * ex, here[1] + t * ez)) < 1.
    # Aligned, or approaching from behind the stance: no detour.
    assert monument.approach_flank(stand, step) is None
    behind = (2 * stand[0] - box[0], 2 * stand[1] - box[1])
    assert monument.approach_flank(behind, step) is None


def test_pl20389_beats_the_elite_by_the_board_before_the_start(monkeypatch):
    spec = minigame_spec(20389)
    events = []
    pad = (987.0, 1378.12)
    ui = SimpleNamespace(minimap=SimpleNamespace(position=pad), _mg_dismount=lambda: None,
                         field_special_kibo=lambda: None, nav_height_here=lambda _: None)

    def move(plane, point, **kw):
        # _mg_move_to unpacks (x, z, y): the walk back to the pad crashed live with a 2-D point (12-15 wave 6).
        assert len(point) == 3
        events.append(('move', tuple(round(c, 1) for c in point[:2]), kw['allow_fly']))
        ui.minimap.position = point[:2]
        return True

    def fight(**kw):
        events.append(('fight', kw['provoke']))
        return 'win'

    ui._mg_move_to = move
    ui.field_fight = fight
    board = monument.MonumentSquare(ui, spec)
    assert [g.position for g in board.guard_groups()] == [(988.9, 1364)]
    board._pose = lambda step, actions, **kw: events.append(('start', ui.minimap.position)) and False
    assert board.run(solve_t13_monument_square(spec)) == FAILED
    assert events[:2] == [('move', (988.9, 1364.0), False), ('fight', True)]
    # 11:57:34: no more hand pulses from the pad. The navigator walks to the free tile beside the first tablet.
    stance = events[-1][1]
    assert events[-1][0] == 'start' and stance != pad
    assert abs(math.dist(stance, (990.123, 1370.417)) - 1.7) < 1e-6
    assert all(math.dist(stance, t[:2]) > 4. for t in board.tablets[1:])


@pytest.mark.parametrize('result, expected', [('retreat', FAILED), ('unproven', SKIP), ('avoid', SKIP)])
def test_pl20389_never_starts_when_the_guard_fight_is_left(result, expected):
    spec = minigame_spec(20389)
    starts = []
    ui = SimpleNamespace(minimap=SimpleNamespace(position=(987.0, 1378.12)), _mg_dismount=lambda: None,
                         field_special_kibo=lambda: None, _mg_move_to=lambda *a, **k: True,
                         field_fight=lambda **kw: result, nav_height_here=lambda _: 171.)
    board = monument.MonumentSquare(ui, spec)
    board._pose = lambda *a, **k: starts.append(a) or True
    assert board.run(solve_t13_monument_square(spec)) == expected
    assert not starts


def test_pl20388_has_no_guard_group():
    board = monument.MonumentSquare(None, minigame_spec(20388))
    assert board.guard_groups() == []


def test_raised_pillar_on_a_blue_dusk_floor():
    """PL20388 08:04: the dusk floor is blue at V 180-240, the lowered pillar glows at V 250+."""
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    frame[385:650, 280:1000] = (118, 150, 205)  # bluish floor, S 108, V 205
    frame[560:575, 470:900] = (242, 138, 67)  # orange trim of the raised pillar
    assert monument.pillar_up(frame) is True
    frame[430:600, 470:900] = (60, 150, 252)  # the glowing lowered pillar
    assert monument.pillar_up(frame) is False


def test_pl20388_step_three_walks_round_the_moved_tablet(monkeypatch):
    """10:11:04: after verifying the slide from (891.53, -9.66), 1.25 m west of the tablet."""
    ui, board, plan = _after_second_step(monkeypatch)
    ui.minimap.position = (891.53, -9.66)
    ui._has_nav_context = lambda: False
    assert board._toggle(PILLAR)
    box = plan[1]['to_pos'][:2]
    points = [(891.53, -9.66), *(w[:2] for w in ui.walks)]
    assert len(ui.walks) == 2
    for a, b in zip(points[1:], points[2:]):
        for i in range(41):
            assert math.dist(box, tuple(x + (y - x) * i / 40 for x, y in zip(a, b))) >= 1.5
    assert ui.clicks == ['按压'] and PILLAR in board.raised


def test_around_keeps_a_clear_line():
    assert monument.around((890.8, -10.43), (895.28, -16.49, 245.22), [(892.802, -9.623, 245.22)]) == ()


def test_pl20389_starts_where_the_stance_walk_stuck():
    """14:04:16: stuck 2.61 m from the first tablet, two 开启玩法 rows on screen."""
    spec = minigame_spec(20389)
    ui = SimpleNamespace(minimap=SimpleNamespace(position=(992.7, 1370.83)))
    board = monument.MonumentSquare(ui, spec)
    rows = []
    board._row = lambda actions, click=False, push=None: rows.append((actions, click)) or True
    assert board._start_from_here()
    assert rows == [(monument.START, True)]
    ui.minimap.position = (994.5, 1371.)
    assert not board._start_from_here()
