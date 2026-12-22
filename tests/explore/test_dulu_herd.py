"""The herder of 嘟噜回巢: how a Dulu flees, which marker is which Dulu, and rounds played to their end in a model of
the game (fleeing, marker and cone errors measured on our recordings)."""
import math
import random
from types import SimpleNamespace

import pytest

from tasks.explore.minigames import dulu, dulu_herd, escort
from tasks.explore.minigames.data import minigame_spec, minigame_specs
from tasks.explore.minigames.camera_track import CameraTrack
from tasks.explore.minigames.dulu_herd import (Dulu, HerdRound, Marker, RoundOver, clock_left, follow, landmark_camera,
                                               place)
from tasks.explore.minigames.dulu_plan import FLEE_AT, FLEE_TO, PEN_RADIUS, flight, plan_step
from tasks.map.control.waypoint import GotoController

ROUNDS = [s for s in minigame_specs() if s.type == 26]


def _parts(spec):
    pen = spec.object_world_pos(spec.objects_by_tag('trigger')[0])
    animals = [spec.object_world_pos(o) for o in spec.objects_by_tag('qibo')]
    props = [spec.object_world_pos(o)[:2] for o in spec.objects_by_spawner(6040750, 6021850)]
    return pen, animals, props


def test_a_dulu_ends_eight_and_a_half_metres_ahead_and_keeps_still_beyond():
    moved, near = flight((0, 0), [(0, 6.), (0, -4.)], (0, 9.), (0, 14.))
    assert FLEE_TO <= math.dist(moved[0], (0, 6.)) <= FLEE_TO + .6
    assert tuple(moved[1]) == (0, 9.)
    assert near[0] < PEN_RADIUS and near[1] == pytest.approx(5.)


def test_the_plan_pushes_when_in_line_and_never_walks_into_the_flight_zone_from_the_side():
    end, after, near = plan_step((0, 0), (0, 9.), (0, 15.))
    assert abs(end[0]) <= end[1] / 1.7 and math.dist(after, (0, 15.)) < 6.
    # Between the Dulu and the pen: go round it, it must not run away from the pen
    end, after, near = plan_step((0, 9.), (0, 0.), (0, 14.))
    assert math.dist(after, (0, 14.)) <= 14.5


def test_a_forbidden_run_is_replaced_by_the_next_best_one():
    first = plan_step((0, 0), (0, 9.), (0, 15.))[0]
    other = plan_step((0, 0), (0, 9.), (0, 15.), lambda end, before, after: math.dist(end, first) > 2.)[0]
    assert math.dist(other, first) > 2.
    assert plan_step((0, 0), (0, 9.), (0, 15.), lambda *a: False) is None


@pytest.mark.parametrize('text, seconds', [
    ('02:16:63', 136), ('02:41', 161), ('00:04', 4), ('0O:12', 12), ('2:05', 125), ('大业', None), ('', None),
    ('4', None),
])
def test_clock(text, seconds):
    assert clock_left(text) == seconds


def test_markers_of_a_recorded_look_find_their_dulu():
    # 20113, 12-21 22:20, 50 s into the recording: two on screen, one held at the right rim
    herd = [Dulu((609.75, 191.13)), Dulu((613.49, 156.8)), Dulu((628., 181.))]
    markers = [Marker(835, 300, 28), Marker(729, 380, 5), Marker(1048, 401, 20, 'right')]
    shown = follow(herd, markers, (628., 181.), 191.)
    assert {id(d) for d in shown} == {id(herd[1]), id(herd[2])}
    assert math.dist(herd[1].position, (613.5, 156.8)) < 3.
    assert math.dist(herd[2].position, (626., 176.5)) < 2.
    assert abs(math.dist(herd[0].position, (628., 181.)) - 20.) < .1


def view(here, places, camera=0.):
    markers = []
    for p in places:
        r = math.dist(here, p)
        rel = math.atan2(p[0] - here[0], p[1] - here[1]) + math.radians(4. - camera)
        markers.append(Marker(640 + 600 * r * math.sin(rel) / (r * math.cos(rel) + 5.25), 360, round(r)))
    return markers


def test_two_dulu_at_their_places_show_the_camera():
    herd = [Dulu(p, spawn=p) for p in ((0., 10.), (8., 25.))]
    markers = view((0., 0.), [d.spawn for d in herd])
    assert abs((landmark_camera(markers, (0., 0.), herd) + 180) % 360 - 180) < 4
    assert landmark_camera(markers[:1], (0., 0.), herd) is None
    # One that was driven is no landmark
    herd[0].spawn = None
    assert landmark_camera(markers, (0., 0.), herd) is None


def test_a_read_while_the_camera_turns_does_not_stay():
    # 20111, 12-22 18:24:57: 67.5 read once after the drag, 103 from then on, 68 was used for the next 50 s
    track = CameraTrack()
    track.turned(98.)
    for cone in (67.5, 103., 66.9, 102.6, 102.5, 103.5, 68.1, 103.1):
        track.cone(cone)
    assert abs(track.read() - 103.) < 1.


def test_the_way_two_runs_went_outweighs_a_steady_misread():
    track = CameraTrack()
    for _ in range(4):
        track.cone(200.)
    assert track.read() == pytest.approx(200.)
    track.witness(100.)
    track.witness(104.)
    assert track.read() == pytest.approx(102.)
    track.turned(30.)
    assert not track.settled and track.read() == 30.


def test_a_run_shows_the_camera(monkeypatch):
    game = Game(minigame_spec(20113), 1, monkeypatch)
    pen, animals, props = _parts(game.spec)
    play = HerdRound(game, game.spec, pen, animals, props, game.duration)
    # 20111, 12-22 18:25:20: aimed at 66 with 65 taken for the camera, went to 101
    play.expected = (837.7, 1298.9), (839.5, 1299.7), 66. - 65.
    play.check_run((839.4, 1298.8), 101.)
    assert play.track.read() == pytest.approx(100. - GotoController.CONE_OFFSET)


class Game:
    """Dulu that flee like the recorded ones, markers and cone with their errors."""

    def __init__(self, spec, seed, monkeypatch, flips=.05, unseen=.06):
        self.spec, self.rng = spec, random.Random(seed)
        self.pen, animals, _ = _parts(spec)
        self.dulu = [tuple(a[:2]) for a in animals]
        self.total = len(self.dulu)
        self.here = tuple(spec.object_world_pos(spec.objects_by_tag('npc')[0])[:2])
        self.view = self.rng.uniform(0, 360)
        self.now, self.duration = 0., float(spec.parsed_params()['gameDuration'])
        self.flips, self.unseen = flips, unseen
        self.map_camera = None
        self.device = SimpleNamespace(image=None)
        self.minimap = SimpleNamespace(update=self.fix)
        self.steps = []
        self.before, self.turned, self.facing = self.view, -9., None
        game = self

        class Clock:
            def __init__(self, limit, count=0):
                self.limit, self.started = limit, None

            def start(self):
                self.started = game.now
                return self

            def reached(self):
                return game.now - self.started >= self.limit

        monkeypatch.setattr(dulu_herd, 'Timer', Clock)
        monkeypatch.setattr(dulu_herd, 'read_markers', lambda image: self.markers())
        monkeypatch.setattr(dulu, 'escort_hud', lambda ui: self.left > 0 and bool(self.dulu))
        monkeypatch.setattr(dulu, '_step', lambda ui, here, end, hop=False: self.stick(end))
        monkeypatch.setattr(escort, '_herd_count', lambda ui, total: total - len(self.dulu))
        monkeypatch.setattr(dulu_herd, 'OCR_HERD_CLOCK', SimpleNamespace(
            ocr_single_line=lambda image: f'{int(self.left) // 60:02d}:{int(self.left) % 60:02d}:00'))

    @property
    def left(self):
        return max(0., self.duration - self.now)

    def loop(self, **kwargs):
        for _ in range(12):
            self.now += .35
            yield

    def appear(self, *args):
        return False

    def is_in_main(self):
        return True

    def _has_nav_context(self):
        return False

    def fix(self, *args, **kwargs):
        # The minimap follows a drag late
        view = self.before if self.now < self.turned + 1.1 else self.view
        cone = view + self.rng.gauss(0, 3) + (self.rng.uniform(40, 180) if self.rng.random() < self.flips else 0)
        return SimpleNamespace(position=self.here, camera=cone % 360, similarity=.97, local=True,
                               rotation=self.facing)

    def camera_set(self, target, **kwargs):
        self.before, self.turned = self.view, self.now
        self.view = (target - GotoController.CONE_OFFSET + self.rng.gauss(0, 6)) % 360
        self.now += .7

    def _mg_sprint_batch(self, plane, batch, timeout):
        for point, _ in batch:
            self.run(point[:2])
        self.view = self.rng.uniform(0, 360)
        return True

    def markers(self):
        read = []
        for d in self.dulu:
            if self.rng.random() < self.unseen:
                continue
            r = math.dist(self.here, d)
            rel = math.radians(math.degrees(math.atan2(d[0] - self.here[0], d[1] - self.here[1])) - self.view + 4)
            ahead, side = r * math.cos(rel) + 5.25, r * math.sin(rel)
            if ahead > .5 and abs(side / ahead * 600) < 405:
                read.append(Marker(640 + side / ahead * 600 + self.rng.gauss(0, 6), 360, round(r)))
            else:
                read.append(Marker(1055 if side > 0 else 225, 360, round(r), 'right' if side > 0 else 'left'))
        return read

    def stick(self, end):
        """The run goes where the stick points seen from the real camera, not from the one we believe in."""
        off = math.radians(self.view + GotoController.CONE_OFFSET - self.map_camera)
        x, z = end[0] - self.here[0], end[1] - self.here[1]
        self.run((self.here[0] + x * math.cos(off) + z * math.sin(off),
                  self.here[1] - x * math.sin(off) + z * math.cos(off)))

    def run(self, end):
        self.steps.append((self.here, end))
        length = math.dist(self.here, end)
        heading = math.atan2(end[0] - self.here[0], end[1] - self.here[1]) + self.rng.gauss(0, .05)
        length = max(.3, length * self.rng.gauss(1, .07))
        at, gone = list(self.here), 0.
        dulu_at = [list(d) for d in self.dulu]
        bends = [self.rng.gauss(0, .17) for _ in dulu_at]
        inside = set()
        for _ in range(int((length / 4.25 + 1.8) / .05)):
            s = min(4.25 * .05, length - gone)
            gone += s
            at[0] += math.sin(heading) * s
            at[1] += math.cos(heading) * s
            for i, d in enumerate(dulu_at):
                r = math.dist(at, d)
                if r < FLEE_AT or (r < FLEE_TO and length > gone):
                    way = math.atan2(d[0] - at[0], d[1] - at[1]) + bends[i]
                    d[0] += math.sin(way) * 5.5 * .05
                    d[1] += math.cos(way) * 5.5 * .05
                if math.dist(d, self.pen[:2]) < 2.:
                    inside.add(i)
        self.here, self.facing = tuple(at), math.degrees(heading) % 360
        self.dulu = [tuple(d) for i, d in enumerate(dulu_at) if i not in inside]
        self.now += length / 4.25 + .9

    def play(self):
        pen, animals, props = _parts(self.spec)
        self.round = HerdRound(self, self.spec, pen, animals, props, self.duration)
        return self.round.play()


@pytest.mark.parametrize('spec', ROUNDS, ids=lambda s: str(s.id))
def test_every_round_brings_the_dulu_in(monkeypatch, spec):
    won = 0
    for seed in range(2):
        game = Game(spec, seed, monkeypatch)
        result = game.play()
        assert result == (not game.dulu)
        won += result
    assert won >= 1


def test_a_dulu_out_of_sight_does_not_end_the_round(monkeypatch):
    # Every second marker unread: the round goes on until the clock is out or all are in
    game = Game(minigame_spec(20113), 1, monkeypatch, unseen=.5)
    result = game.play()
    assert result or game.left <= 0


def test_the_clock_running_out_is_no_win(monkeypatch):
    # 20113, 12-21 22:20: the HUD left at 2/3 with the clock at 00:00 and was logged as 3/3
    game = Game(minigame_spec(20113), 1, monkeypatch)
    pen, animals, props = _parts(game.spec)
    play = HerdRound(game, game.spec, pen, animals, props, game.duration)
    play.herd = [Dulu(pen[:2])]
    play.count, play.left = 2, 2.
    assert play.result('hud') is False
    play.left = 40.
    assert play.result('hud') is True
    play.herd = [Dulu((pen[0] + 20., pen[1]))]
    assert play.result('hud') is False


def test_a_blocked_run_is_jumped_once_then_avoided(monkeypatch):
    game = Game(minigame_spec(20113), 1, monkeypatch)
    pen, animals, props = _parts(game.spec)
    play = HerdRound(game, game.spec, pen, animals, props, game.duration)
    play.expected = (0., 0.), (0., 6.), 0.
    play.check_run((0., .5))
    assert play.hopped == 'next' and not play.walls
    play.hopped, play.expected = 'done', ((0., 0.), (0., 6.), 0.)
    play.check_run((0., .5))
    assert len(play.walls) == 1
    assert not play.allowed((0., .5))((0., 6.), (0., 20.), (0., 20.))
    assert play.allowed((0., .5))((0., -6.), (0., 20.), (0., 20.))
    # Next to it the first blocked run counts
    play.expected = (0., .5), (6., .5), 0.
    play.check_run((.3, .5))
    assert len(play.walls) == 2 and play.hopped is None


def test_place_is_the_inverse_of_the_view():
    x, z = place(Marker(640, 360, 10), (0., 0.), 4.)
    assert math.dist((x, z), (0., 10.)) < .01


def test_dialog_ends_the_round(monkeypatch):
    game = Game(minigame_spec(20113), 1, monkeypatch)
    game.appear = lambda *a: True
    pen, animals, props = _parts(game.spec)
    play = HerdRound(game, game.spec, pen, animals, props, game.duration)
    with pytest.raises(RoundOver):
        play.look()
    assert game.play() is False


@pytest.mark.parametrize('brought', [True, False])
def test_the_solver_plays_the_round_and_claims_what_it_won(monkeypatch, brought):
    spec = minigame_spec(20113)
    game = Game(spec, 0, monkeypatch, unseen=.06 if brought else 1.)
    game.minimap.position = None
    claimed = []
    monkeypatch.setattr(escort, '_herd_rewards', lambda ui, s, tier, won: claimed.append((tier, won)) or 'done')
    points = {o.tag: spec.object_world_pos(o) for o in spec.objects if o.tag}
    result = escort._herd_round(game, spec, points, _parts(spec)[1], spec.parsed_params(), 3)
    if brought:
        assert result == 'done' and claimed[0][1] is True and game._mg_stars >= 1
    else:
        assert result == escort.FAILED and not claimed and game.left <= 0


@pytest.mark.parametrize('centre, arrow, side', [
    ((229, 330), '', 'left'), ((1032, 300), '', 'right'), ((561, 132), '', ''), ((866, 162), 'up', 'right'),
    ((640, 566), '', 'right'), ((500, 300), 'left', ''),
])
def test_a_marker_at_the_rim_has_no_place(monkeypatch, centre, arrow, side):
    monkeypatch.setattr(dulu, 'marker_centres', lambda image: [centre])
    monkeypatch.setattr(dulu, '_range', lambda image, x, y: 20)
    monkeypatch.setattr(dulu_herd, 'arrow_side', lambda image, point: arrow)
    assert [m.side for m in dulu_herd.read_markers(None)] == [side]
