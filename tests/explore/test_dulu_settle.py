"""Settle on a strict entry's stop wherever the route landed and the camera ended (12-19 runs 15, 24, 25, 26)."""
import math
from types import SimpleNamespace

import pytest

from tasks.explore.minigames import dulu_fris_entry as fris, dulu_guagua as guagua
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames import dulu_settle
from tasks.explore.minigames.dulu_settle import settle_at_stop
from tasks.map.control.waypoint import GotoController


@pytest.fixture(autouse=True)
def steps(monkeypatch):
    """A short step moves the player ~1 m per 130 ms along the stick, relative to the camera."""
    def pulse(device, heading, ms):
        ui = device.ui
        ui.pulses.append(ms)
        if not ui.lands:
            return
        a = math.radians(heading + ui.minimap.camera + GotoController.CONE_OFFSET)
        d = ms / 130.
        x, z = ui.minimap.position
        ui.minimap.position = (x + d * math.sin(a), z + d * math.cos(a))

    monkeypatch.setattr(dulu_settle, 'walk_pulse', pulse)


def _ui(plane, start, camera, *, lands=True):
    ui = SimpleNamespace(moves=[], turns=[], pulses=[], lands=lands)
    ui.device = SimpleNamespace(image=None, ui=ui)
    ui.minimap = SimpleNamespace(position=start, camera=camera)

    def update(image, rotation=True):
        return SimpleNamespace(position=ui.minimap.position, plane=plane, local=True, similarity=.95, inlier=.7,
                               camera=ui.minimap.camera)

    def move(plane_, pos, **kw):
        ui.moves.append(pos[:2])
        if lands:
            # A walk overshoots: (-10.1, 485.9) on arrival, (-10.8, 485.9) 1.5 s later (12-19 23:53:54-55 12040)
            ui.minimap.position = (pos[0] - .7, pos[1])
        # A walk turns the camera towards where it went (12-19 22:48:55: 330)
        ui.minimap.camera = 330.

    def turn(target, **kw):
        ui.turns.append(target)
        ui.minimap.camera = target

    ui.minimap.update = update
    ui._mg_move_to = move
    ui.camera_set = turn
    ui.loop = lambda **kw: iter(range(4))
    return ui


@pytest.mark.parametrize('start, camera', [
    ((848.48, 1299.72), 210.),   # run 24 20:47:04: 2 m off after the walk to Guagua
    ((848.43, 1296.35), 330.),   # run 26 22:48:55: on the stop, the walk had turned the camera to 330
])
def test_20111_arrivals_settle_on_the_stop_facing_its_heading(start, camera):
    spec = minigame_spec(20111)
    stop, heading = fris._STOPS[20111][1], fris._STOPS[20111][3]
    ui = _ui(spec.plane, start, camera)
    settled = settle_at_stop(ui, spec, stop, tolerance=.28, heading=heading)
    assert settled and math.dist(settled, stop) <= .28
    assert ui.minimap.camera == heading and ui.turns[-1] == heading
    assert bool(ui.moves) == (math.dist(start, stop) > 1.)


@pytest.mark.parametrize('start', [
    (-8.7, 485.9),     # run 26 22:50:04: the flight landed 1.91 m off
    (-8.89, 485.11),   # run 24 20:48:27: back from the marker step out 1.2 m off
    (-9.47, 485.2),    # run 25 21:47:03: back from the marker step out 0.6 m off
])
def test_12040_arrivals_settle_on_the_north_stop(start):
    spec = minigame_spec(12040)
    ui = _ui(spec.plane, start, 60.)
    settled = settle_at_stop(ui, spec, guagua.NORTH_STOP, tolerance=.35,
                             safe=lambda p: p[1] <= guagua.FENCE[1] - .3)
    assert settled and math.dist(settled, guagua.NORTH_STOP) <= .35
    assert ui.moves == ([guagua.NORTH_STOP] if math.dist(start, guagua.NORTH_STOP) > 1. else [])
    assert not ui.turns  # the southern route steers from any camera


def test_a_walk_that_never_lands_is_tried_three_times_then_refused():
    spec = minigame_spec(12040)
    ui = _ui(spec.plane, (-8.7, 485.9), 60., lands=False)
    assert settle_at_stop(ui, spec, guagua.NORTH_STOP, tolerance=.35) is None
    assert len(ui.moves) == 3 and len(ui.pulses) == 18


def test_never_walks_from_beyond_the_fence_or_too_far():
    spec = minigame_spec(12040)
    for start in ((-9.0, 486.5), (-20., 470.)):
        ui = _ui(spec.plane, start, 60.)
        assert settle_at_stop(ui, spec, guagua.NORTH_STOP, tolerance=.35,
                              safe=lambda p: p[1] <= guagua.FENCE[1] - .3) is None
        assert not ui.moves
