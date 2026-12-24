"""The herder of 嘟噜回巢: the ground round a pen, which marker is which Dulu, and rounds played to their end in a
model of the game (dulu_game)."""
import copy
import math
from types import SimpleNamespace

import pytest

from tasks.explore.minigames import dulu, dulu_herd, escort
from tasks.explore.minigames.camera_track import CameraTrack
from tasks.explore.minigames.data import minigame_spec, minigame_specs
from tasks.explore.minigames.dulu_field import Ground
from tasks.explore.minigames.dulu_herd import Dulu, HerdRound, Marker, clock_left, follow, landmark_camera
from tasks.explore.minigames.dulu_pens import PENS
from tasks.explore.minigames.dulu_plan import Driver
from tests.explore.dulu_game import Errors, Game, parts

ROUNDS = [s for s in minigame_specs() if s.type == 26]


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


@pytest.mark.parametrize('look', [.3, .8])
def test_a_cone_read_backwards_for_six_seconds_loses(look):
    # 20115, 12-19: 211, then 25-28 for 6 s at rest. The history is in seconds, faster looks do not shorten it
    track = CameraTrack()
    for k in range(int(8 / look)):
        track.cone(211., k * look)
    for k in range(int(5.9 / look)):
        track.cone(26., 8. + k * look)
        if k * look < 2.:
            assert track.read() == pytest.approx(211.)
    # What was read longer ago than that is gone
    for k in range(int(8 / look)):
        track.cone(26., 14. + k * look)
    assert track.read() == pytest.approx(26.) and 14. - track.samples[0][2] < 10.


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


# ---- the ground and the plan ----
def test_every_pen_is_open_on_one_side_and_reached_from_every_dulu():
    assert set(PENS) == {s.id for s in ROUNDS}
    for spec in ROUNDS:
        pen, animals = parts(spec)
        _, radius, rails = PENS[spec.id]
        ground = Ground(pen, rails, None)
        way = ground.at(ground.to_pen(radius), [a[:2] for a in animals])
        assert all(w < 60 for w in way), (spec.id, way)
        # A fence, not a hole in the ground: some way in is a detour
        straight = [math.dist(a[:2], pen[:2]) for a in animals]
        assert all(w > s - radius - 1. for w, s in zip(way, straight)), (spec.id, way, straight)


def test_the_same_ground_blocked_twice_keeps_its_first_walls():
    pen, _ = parts(minigame_spec(20113))
    ground = Ground(pen, PENS[20113][2], None)
    before = ground.free.copy()
    Ground(pen, PENS[20113][2], None)
    assert (ground.free == before).all()


@pytest.fixture(scope='module')
def driver():
    """12040's plan on a flat ground, some seconds of work"""
    patch = pytest.MonkeyPatch()
    spec = minigame_spec(12040)
    game = Game(spec, 0, patch)
    patch.undo()
    return game.driver


def again(driver):
    """For a round of its own: a driver keeps what it blocked and worked out on the way"""
    drive = copy.copy(driver.drive)
    drive.ground = copy.copy(drive.ground)
    return Driver(drive)


def played(monkeypatch, driver, seed, **kwargs):
    game = Game(minigame_spec(12040), seed, monkeypatch, driver=again(driver), **kwargs)
    return game, game.play()


# A faster screenshot: more looks, and one lost marker is lost for more of them
FAST = dict(period=.3, again=.65, slow=.04)


@pytest.mark.parametrize('errors', [{}, FAST], ids=['look .65 s', 'look .3 s'])
def test_rounds_with_the_measured_errors_are_won(monkeypatch, driver, errors):
    # 19 and 20 of 20 on the ground of 12040, 12-23: a single round can be lost
    wins = 0
    for seed in range(6):
        game, won = played(monkeypatch, driver, seed, errors=Errors(**errors))
        assert not won or not game.birds and game.now < game.duration
        # Played to its end, the stick is up then
        assert won or game.now >= game.duration - 1. or not game.birds
        assert game.orders[-1][1] is None if game.orders else game.stick is None
        wins += won
    assert wins >= 5


@pytest.mark.parametrize('turn', [.7, 1.4])
def test_a_round_with_a_camera_speed_not_learnt_yet(monkeypatch, driver, turn):
    # Nothing is measured while she runs, the view is read after every turn
    game, won = played(monkeypatch, driver, 1, errors=Errors(turn=turn, turn_weak=0.))
    assert won


@pytest.mark.parametrize('period', [.3, .8])
@pytest.mark.parametrize('gap, over', [(1.1, False), (3.5, True)])
def test_a_panel_hidden_for_a_moment_does_not_end_the_round(monkeypatch, driver, period, gap, over):
    game = Game(minigame_spec(12040), 0, monkeypatch, driver=again(driver), errors=Errors(period=period, slow=0.))
    hud = dulu.escort_hud
    monkeypatch.setattr(dulu, 'escort_hud', lambda ui: hud(ui) and not 12. < game.now < 12. + gap)
    game.play()
    assert (game.now < 17.) is over


def test_a_dulu_without_its_marker_is_never_pushed(monkeypatch, driver):
    game = Game(minigame_spec(12040), 0, monkeypatch, driver=again(driver),
                errors=Errors(unseen=1., unseen_rim=1., again=1., ghost=0.))
    pushed = []
    decide = game.driver.decide

    def watched(here, dulu, others, now, push=True):
        out = decide(here, dulu, others, now, push)
        pushed.append((out[1], game.round.target.missed))
        return out

    monkeypatch.setattr(game.driver, 'decide', watched)
    steered = []
    monkeypatch.setattr(game.joystick, 'steer', lambda heading, run=False: (
        steered.append(game.round.target.missed if pushed[-1][0] else 0), game.steer(heading, run)))
    assert not game.play()
    # The round is played to its clock, and a push stops UNSEEN seconds after the last look with the marker
    assert game.now >= game.duration
    assert max(steered) <= dulu_herd.UNSEEN
    assert any(push for push, _ in pushed)


def test_a_ride_on_the_way_does_not_slow_the_herder_down(monkeypatch, driver):
    # On a mount the stick is pushed 40 px, on foot that is a walk
    game = Game(minigame_spec(12040), 0, monkeypatch, driver=again(driver))
    game.nav_riding = game.nav_flying = True
    monkeypatch.setattr(game, 'appear', lambda button, **kwargs: game.now > 5.)
    game.play()
    assert not game.nav_riding and not game.nav_flying


def test_a_dialog_ends_the_round_with_the_stick_up(monkeypatch, driver):
    game = Game(minigame_spec(12040), 0, monkeypatch, driver=again(driver))
    monkeypatch.setattr(game, 'appear', lambda button, **kwargs: game.now > 20.)
    assert not game.play()
    assert game.now < 23. and (game.orders[-1][1] if game.orders else game.stick) is None


@pytest.mark.parametrize('left, metres, won', [(40., 4., True), (40., 25., False), (3., 4., False)])
def test_a_round_whose_hud_left_is_won_only_with_time_and_the_last_dulu_at_the_pen(monkeypatch, driver, left, metres,
                                                                                  won):
    game = Game(minigame_spec(12040), 0, monkeypatch, driver=again(driver))
    pen, animals = parts(game.spec)
    played_round = HerdRound(game, game.spec, pen, animals, game.duration, game.driver)
    played_round.left = left
    played_round.herd = [Dulu((pen[0] + metres, pen[1]))]
    assert played_round.result('hud') is won
    assert not played_round.result('clock') and played_round.result('won')


# ---- the way to Guagua ----
@pytest.mark.parametrize('metres, reached, ok', [(10.1, True, True), (10.1, False, False), (22., True, False)])
def test_the_last_metres_to_guagua_without_a_route(metres, reached, ok):
    # 12-22 21:58:14 20111: 10.08 m off on a piece of the mesh that is cut off
    npc = 100., 200., 5.
    ui = SimpleNamespace(minimap=SimpleNamespace(position=(npc[0] + metres, npc[1])), is_in_main=lambda: True)
    walks = []

    def goto(waypoint, end, motion):
        walks.append(waypoint)
        if reached:
            ui.minimap.position = npc[0] + 2., npc[1]

    ui._goto = goto
    assert escort._straight_to(ui, npc) is ok
    assert len(walks) == (metres < 15)
