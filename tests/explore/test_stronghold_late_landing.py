"""Reproduce the W upper-shelf arrivals on both sides of the plateau and at the rock."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from tasks.combat.enemy import EnemyBar
from tasks.explore.collectibles import WorldCollectibles
from tasks.explore.minigames import camp_chest, camps, race_fris_cone, runner, stronghold
from tasks.explore.minigames import stronghold_facing as facing
from tasks.explore.minigames.data import minigame_spec
from tasks.map.keywords import Teleport
from tasks.map.route.planner import RouteStop
from tasks.map.route.walk import load_walk
from tasks.map.world.world import FAILED, SKIP
from tests.explore.test_stronghold_facing import _frame, _session

ROCK = (328.6, -106.9)
WEST = (883.09, 1117.26)
FLYBY = (678.51, 1317.18)


@pytest.mark.parametrize('bad', [
    None, 'old', 'unknown', 'moved', 'gate', 'lost', 'no_ground', 'no_view', 'glider', 'other', 'missing',
    'one', 'frozen', 'moving', 'low', 'boss', 'bar', 'hp', 'wrong_layer', 'plate', 'wild', 'near', 'error',
    'no_hud', 'nonzero', 'combat', 'stuck', 'arrive', 'locked', 'overlay', 'dead', 'held',
])
def test_004438_rock_timeout_cannot_bypass_landing_and_both_hud_checks(monkeypatch, bad):
    ui = runner.WorldMinigames.__new__(runner.WorldMinigames)
    spec = minigame_spec(20320)
    target = spec.to_route_target()
    stop = RouteStop(target.position, 'minigame', target=target)
    tp = Teleport.find(1010012)
    ui.minimap = SimpleNamespace(plane=101000, position=tp.landing)
    ui.nav_walk = lambda *a: load_walk(101000)
    ui.nav_gates_closed = lambda _: []
    ui.nav_gate_at = lambda p, q: bad == 'gate' and q == ROCK
    ui.nav_fly_has_stamina = bad == 'glider'
    ui.nav_flying, ui.nav_riding = False, False
    ui._fly_plane_confirmed_set = lambda: set() if bad == 'unknown' else {101000}
    ui.nav_fly_allowed = ui.collectible_flight_enabled = lambda _: True
    ui.nav_height_here = lambda p: 247.56 if bad == 'wrong_layer' else 267.84 if bad == 'old' else None
    ui.nav_height_set = Mock()
    ui.device = Mock()
    ui.joystick = Mock(is_down=bad == 'held')
    ui.nav_interrupted = lambda: ''
    ui.is_in_main = lambda: True
    ui.is_flying = ui.is_mounted = ui.is_combo = ui.is_field_combat = ui.is_auto_fighting = lambda: False
    ui.is_field_locked_on = lambda: bad == 'locked'
    ui.is_world_dead = lambda: bad == 'dead'
    ui.is_fly_up_visible = lambda: False
    ui.is_hp_bar = lambda: bad != 'low'
    ui.hp_ratio = lambda: .85 if bad == 'hp' and ui.index == 1 else 1.
    ui.field_special_kibo = lambda: 'rare' if bad == 'wild' else None
    ui.field_kibo_plates = lambda: [1] if bad == 'plate' else []
    ui.appear = lambda *a, **k: bad == 'overlay'
    ui.field_fight = ui._mg_move_to = Mock(side_effect=AssertionError('No movement or encounter on timeout'))
    monkeypatch.setattr(camp_chest, '_saddle_colour', lambda _: 'yellow' if bad == 'no_view' else 'white')
    monkeypatch.setattr(camps, '_close_plate', lambda _: bad == 'near')
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda _: [1] if bad == 'bar' else [])
    monkeypatch.setattr('tasks.combat.boss_catch.boss_hp_ratio', lambda _: .8 if bad == 'boss' else None)
    monkeypatch.setattr('tasks.combat.boss_catch.boss_active_layer_ratio', lambda _: None)
    monkeypatch.setattr(stronghold, 'progress', lambda *args: (
        None if bad == 'no_hud' else (1, 0) if bad == 'nonzero' else (0, 0)))
    if bad == 'no_ground':
        monkeypatch.setattr(facing, '_floor', lambda *args: None)
    if bad == 'other':
        stop.target = replace(stop.target, height=266.)
    if bad == 'moved':
        ui.minimap.position = (362., -150.)

    def frames(**kw):
        assert not kw['skip_first']
        for i in range(1 if bad == 'one' else 2):
            ui.index = i
            image = np.full((720, 1280, 3), 34, np.uint8)
            image[174:355, 410:577] = 45 if bad == 'frozen' else 30+i*125
            ui.device.image = image
            yield

    def update(image, rotation):
        assert not rotation
        p = (328.86, -106.9) if bad == 'moving' and ui.index else ROCK
        return SimpleNamespace(plane=101000, local=bad != 'lost', position=None if bad == 'missing' else p,
                               similarity=.94, inlier=.73)

    def follow(self, via, current, **kw):
        assert self is ui and not via and current is stop
        ui.minimap.position = (322., -115.) if bad == 'error' else ROCK
        return bad if bad in ('combat', 'stuck', 'arrive') else 'timeout'

    ui.loop = frames
    ui.minimap.update = update
    monkeypatch.setattr(WorldCollectibles, 'route_walk', follow)
    assert ui.route_walk([], stop) == ('arrive' if bad is None else (
        bad if bad in ('combat', 'stuck', 'arrive') else 'timeout'))
    if bad is None:
        ui.nav_height_set.assert_called_once_with(pytest.approx(263.47, abs=.02), ROCK)
    else:
        ui.nav_height_set.assert_not_called()
    ui.joystick.steer.assert_not_called()
    ui.device.click.assert_not_called()
    ui.field_fight.assert_not_called()


@pytest.mark.parametrize('bad', [None, 'unrelated', 'stale', 'no_inner', 'conflict', 'moved', 'rare', 'falling'])
def test_west_station_pin_needs_independent_heading_and_true_terrain(monkeypatch, bad):
    ui, spec = _session(monkeypatch, 20093)
    ui.current.position = WEST
    ui.nav_height = spec.pos[2]
    ui.nav_height_at = (883.23, 1118.04) if bad != 'stale' else (885.78, 1117.26)
    ui.nav_height_here.side_effect = lambda _: 219.6 if bad == 'unrelated' else ui.nav_height
    monkeypatch.setattr(race_fris_cone, '_inner_cone', lambda *a: (
        None if bad == 'no_inner' else 23. if bad == 'conflict' else 81.))
    review = facing.FirstView.for_site(spec)
    _frame(ui, 70, 82.8)
    review.observe(ui, (0, 0), 100.)
    if bad == 'moved':
        ui.current.position = (883.5, 1117.26)
    if bad == 'rare':
        ui.field_special_kibo.return_value = 'rare'
    if bad == 'falling':
        ui.hp_ratio.return_value = .9
    _frame(ui, 130, 80.7)
    review.observe(ui, (0, 0), 100.)
    if bad:
        ui.joystick.camera_turn.assert_not_called()
        ui.nav_height_set.assert_not_called()
    else:
        ui.joystick.camera_turn.assert_called_once_with(pytest.approx(-65.8, abs=1.4))
        ui.nav_height_set.assert_called_once_with(pytest.approx(214.66, abs=.02), WEST)
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('bad', [None, 'drift', 'hp', 'unknown', 'wild', 'stale', 'bar', 'locked', 'expired'])
def test_004151_flyby_cannot_send_the_mount_downhill(monkeypatch, bad):
    ui, spec = _session(monkeypatch, 20094)
    ui.current.position = FLYBY
    review = facing.FirstView.for_site(spec)
    monkeypatch.setattr(facing, 'enemy_bars', lambda _: [EnemyBar(483, 57, 105, 3)])
    _frame(ui, 30, 1.8)
    assert review.observe(ui, (0, 0), 100.) == 'wait'
    monkeypatch.setattr(facing, 'enemy_bars', lambda _: [])
    _frame(ui, 80, 2.9)
    assert review.observe(ui, (0, 0), 100.) == 'wait'
    assert not review.finished
    if bad == 'drift':
        ui.current.position = (679.38, 1316.45)
    if bad == 'hp':
        ui.hp_ratio.return_value = .88
    if bad == 'locked':
        ui.is_field_locked_on.return_value = True
    if bad == 'wild':
        ui.field_kibo_plates.return_value = [1]
    if bad == 'bar':
        monkeypatch.setattr(facing, 'enemy_bars', lambda _: [EnemyBar(392, 137, 109, 3)])
    if bad == 'expired':
        ui.now += 4.
    _frame(ui, 80 if bad == 'stale' else 172, 2.7)
    result = review.observe(ui, None if bad == 'unknown' else (0, 0), 100.)
    assert result == (SKIP if bad == 'wild' else 'wait' if bad in (None, 'stale', 'bar') else FAILED)
    if bad in (None, 'stale', 'bar'):
        assert review.finished is (bad is None)
    ui.joystick.camera_turn.assert_not_called()
    ui._mg_move_to.assert_not_called()
    ui.field_fight.assert_not_called()
