"""PL11021: do not leave the 159 m ridge or treat a field win as a verified group."""
from types import SimpleNamespace

import pytest

from tasks.combat.enemy import EnemyBar
from tasks.explore.minigames import runner, stronghold
from tasks.explore.minigames import stronghold_edge as edge
from tasks.map.world.world import DONE, FAILED, SKIP
from tests.explore.test_stronghold_edge import _session

START = (-491.40, 129.37)
CENTRE = (-486.62, 130.09)
RIM = (-482.29, 127.85)
LOW = (-480.23, 124.92)
LOST = (-479.71, 124.44)
WALL = (-482.41, 126.52)


@pytest.mark.parametrize('bad', [None, 'stayed', 'one', 'lost', 'plate', 'layer'])
def test_11021_thin_high_flier_never_enables_a_skill_at_the_north_edge(monkeypatch, bad):
    ui, spec = _ridge(monkeypatch, (-486.64, 132.65))
    clock = SimpleNamespace(now=0.)
    monkeypatch.setattr(edge, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    guard = edge._Edge(ui.nav_walk(100000), spec.id)
    bars = [EnemyBar(417, 249, 96, 2), EnemyBar(1109, 70, 31, 3)]
    assert guard.hold(ui, bars)
    ui.control_release.assert_called_once()
    clock.now = 2.6 if bad == 'stayed' else .818
    ui.current.position = LOST if bad == 'lost' else (-487.16, 132.68)
    if bad == 'plate':
        ui.field_kibo_plates.return_value = [1]
    if bad == 'layer':
        ui.nav_height_here.return_value = 139.42
    if bad in ('stayed', 'lost', 'layer', 'plate'):
        with pytest.raises(edge.PursuitStopped):
            guard.hold(ui, bars)
    else:
        assert guard.hold(ui, [EnemyBar(1094, 29, 46, 3)] if bad == 'one'
                          else [EnemyBar(443, 261, 100, 3), EnemyBar(1094, 29, 46, 3)])
        assert not guard.hold(ui, [EnemyBar(443, 323, 100, 4)])
    ui.joystick_hold.assert_not_called()
    ui.control_step.assert_not_called()
    ui.device.click.assert_not_called()


def _ridge(monkeypatch, point=START):
    ui, spec = _session(monkeypatch, point, pid=11021)
    ui.nav_height_here.return_value = 159.19
    ui.current.camera = 104.2
    ui.__class__ = runner.WorldMinigames
    return ui, spec


def test_11021_eastern_wall_separates_the_lower_step_from_the_upper_terrace(monkeypatch):
    ui, spec = _ridge(monkeypatch)
    guard = spec.object_world_pos(spec.objects_by_tag('monster')[0])
    walk = ui.nav_walk(spec.plane)
    assert edge._floor(walk.mesh, START) == pytest.approx(159.19, abs=.05)
    assert edge._floor(walk.mesh, CENTRE) == pytest.approx(159.24, abs=.05)
    assert edge._floor(walk.mesh, LOW) == pytest.approx(156.67, abs=.05)
    assert edge._floor(walk.mesh, LOST) is None and edge._floor(walk.mesh, WALL) is None
    assert edge.upper_approach(ui, spec, ui.current, guard)
    assert edge._clear(ui, walk, START, (-485.49, 130.41), spec.id)
    assert not edge._clear(ui, walk, CENTRE, (-483.35, 125.06), spec.id)
    assert not edge._clear(ui, walk, CENTRE, (-482.84, 125.43), spec.id)
    assert {call.args[0] for call in ui.nav_flight_clear_of_gates.call_args_list} == {100000}


@pytest.mark.parametrize('point', [RIM, LOW, LOST, WALL, (-485.54, 127.5), (-489.162, 139.346)])
def test_11021_no_second_encounter_or_return_walk_from_a_lost_layer(monkeypatch, point):
    ui, spec = _ridge(monkeypatch, point)
    monkeypatch.setattr(stronghold, '_objectives', lambda *args: (0, 0))
    monkeypatch.setattr(stronghold, 'enemy_bars', lambda _: [])
    assert stronghold.clear_stronghold(ui, spec) == FAILED
    ui._mg_move_to.assert_not_called()
    ui.field_fight.assert_not_called()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('state,expected', [('advanced', DONE), ('still_zero', FAILED), ('wild', SKIP)])
def test_11021_keep_both_original_objectives_and_the_outer_reward_stance(monkeypatch, state, expected):
    ui, spec = _ridge(monkeypatch)
    ui.chest_count = 0
    ui.loop.side_effect = lambda **kwargs: range(8)
    ui._mg_move_to.return_value = True
    ui.is_combo.side_effect = lambda: not ui.field_fight.called
    ui.nav_height_here.side_effect = lambda p: 160.37 if p[1] > 137. else 159.19
    ui.field_kibo_plates.side_effect = lambda: [1] if state == 'wild' and ui.field_fight.called else []
    ui.device.has_cached_screenshot.return_value = True
    monkeypatch.setattr(stronghold, 'enemy_bars', lambda _: [])
    monkeypatch.setattr(stronghold, '_treasure_row', lambda _: (124, 'treasure'))

    def field(**kwargs):
        ui.current.position = LOST if state == 'still_zero' else CENTRE
        return 'win'

    def move(*a, **kw):
        assert state == 'advanced'
        ui.current.position = (-490.04, 140.48)
        return True

    def goals(*args):
        return (int(state == 'advanced' and ui.field_fight.called), int(ui.device.click.called))

    ui.field_fight.side_effect = field
    ui._mg_move_to.side_effect = move
    monkeypatch.setattr(stronghold, '_objectives', goals)
    monkeypatch.setattr(stronghold, 'progress', goals)
    assert stronghold.clear_stronghold(ui, spec) == expected
    ui.field_fight.assert_called_once()
    if expected == DONE:
        ui.device.click.assert_called_once_with('treasure')
    else:
        ui.device.click.assert_not_called()
        ui._mg_move_to.assert_not_called()
