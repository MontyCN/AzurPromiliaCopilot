"""Verify PL11020's eastern ledge and the existing directed nest path on the real map."""
import math
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tasks.explore.minigames import stronghold
from tasks.explore.minigames import stronghold_ledge as ledge
from tasks.explore.minigames.cage_route import _clear_flight
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.runner import WorldMinigames
from tasks.map.keywords import Teleport
from tasks.map.route.navmesh import LinkPoint
from tasks.map.route.walk import load_walk


@pytest.fixture
def ledge_setup(monkeypatch):
    spec = minigame_spec(11020)
    ui = WorldMinigames.__new__(WorldMinigames)
    ui.nav_walk = lambda plane=100000: load_walk(plane)
    ui.nav_gates_closed = lambda _: []
    ui.nav_fly_has_stamina = False
    ui._nav_fly_plane_confirmed = {100000}
    ui._mg_move_to = Mock()
    ui.field_fight = Mock()
    ui.device = Mock()
    monkeypatch.setattr(ledge, 'game_lang', lambda: 'cn')
    return ui, spec


@pytest.mark.parametrize('case', ['approach', 'stricter', 'wrong_height', 'via', 'pin', 'no_flight', 'interrupted'])
def test_11020_stop_boosting_before_the_eastern_landing_only(ledge_setup, monkeypatch, case):
    from tasks.explore.collectibles import WorldCollectibles
    from tasks.map.route.planner import RouteStop

    ui, spec = ledge_setup
    target = ledge.nest_bank_target(ui, spec.to_route_target())
    if case == 'stricter':
        ui.DASH_REMAIN, ui.FLY_DASH_REMAIN = 18., 85.
    if case == 'no_flight':
        ui.nav_fly_has_stamina = True
    if case == 'wrong_height':
        target = replace(target, height=162.11)
    if case == 'pin':
        target = spec.to_route_target()
    before = ui.DASH_REMAIN, ui.FLY_DASH_REMAIN
    stop = RouteStop(target.position, 'target', target=target)
    via = [object()] if case == 'via' else []

    def walk(self, path, goal, threshold=None, height=None):
        assert path is via and goal is stop and threshold is height is None
        expected = (15., 64.) if case in ('approach', 'interrupted') else before
        assert (self.DASH_REMAIN, self.FLY_DASH_REMAIN) == expected
        if case == 'interrupted':
            raise RuntimeError('interrupted')
        return 'stuck'

    monkeypatch.setattr(WorldCollectibles, 'route_walk', walk)
    if case == 'interrupted':
        with pytest.raises(RuntimeError):
            ui.route_walk(via, stop)
    else:
        assert ui.route_walk(via, stop) == 'stuck'
    assert (ui.DASH_REMAIN, ui.FLY_DASH_REMAIN) == before
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('stored,live,ledge_used', [
    (False, None, True), (True, None, False), (None, None, False), ('false', None, False),
    (0, None, False), (False, True, False), (True, False, True),
])
def test_11020_first_route_uses_mount_profile_before_first_teleport(ledge_setup, monkeypatch, stored, live, ledge_used):
    from tasks.explore import region_plan
    from tasks.explore.minigames import runner
    from tasks.explore.minigames.stats import MinigameStats
    from tasks.map.control import control

    ui, spec = ledge_setup
    ui.nav_fly_has_stamina = live
    ui._nav_fly_plane_confirmed = set()
    ui.config = SimpleNamespace(config_name='test', cross_get=lambda task, group, arg, default: False)
    ui._mg_stats = MinigameStats()
    ui._region_options = lambda: ('auto', None, False)
    ui.bigmap_plane_set = Mock(return_value=False)
    rec = Mock()
    rec.filter.side_effect = lambda targets: targets
    profile = Mock()
    profile.return_value.load.return_value = {'fly_has_stamina': stored}
    monkeypatch.setattr(control, 'ConfigFile', profile)
    monkeypatch.setattr(region_plan.ExplorePanelStore, 'for_config', lambda _: None)
    monkeypatch.setattr(runner, 'minigame_targets', lambda *args, **kw: [spec.to_route_target()])
    monkeypatch.setattr(runner, 'game_lang', lambda: 'cn')
    adjust = Mock(wraps=ledge.nest_bank_target)
    monkeypatch.setattr(ledge, 'nest_bank_target', adjust)
    ui.sweep_minigame_types([29], planes=[100000], record=rec)
    assert adjust.called == ledge_used
    assert ui._nav_fly_plane_confirmed == set()
    assert ui.nav_fly_has_stamina is (live if live is not None else stored if type(stored) is bool else None)
    ui.bigmap_plane_set.assert_called_once_with(100000)
    rec.done.assert_not_called()
    ui._mg_move_to.assert_not_called()


def test_11020_rejects_the_low_landing_and_preserves_the_actual_egg_clearance(ledge_setup):
    ui, spec = ledge_setup
    original = spec.to_route_target()
    mesh = ui.nav_walk().mesh
    nest = spec.object_world_pos(spec.objects_by_spawner(6040909)[0])
    obstacles = stronghold._other_interactions(spec, nest)
    point = stronghold.approach_point(nest, obstacles)
    assert obstacles == [((118.8, -357.6), 1.3)]
    assert math.dist(point[:2], obstacles[0][0]) > 2.2
    low = (125.65, -374.2)
    assert stronghold._dry_height(mesh, low) == pytest.approx(162.11, abs=.02)
    assert not stronghold._nest_path(ui, spec, low, point)
    assert stronghold.stronghold_route_target(original) == original
    stage = ledge.nest_bank_target(ui, original)
    assert stage.position == (131., -368.) and stage.height == pytest.approx(173.19, abs=.02)
    assert replace(stage, position=original.position, height=original.height) == original
    assert stage.key == original.key and ledge.nest_bank_target(ui, stage) is stage
    assert stronghold._nest_path(ui, spec, stage.position, point)
    for i in range(24):
        x, z = stage.position
        edge = x + 3.5 * math.sin(i * math.tau / 24), z + 3.5 * math.cos(i * math.tau / 24)
        assert abs(stronghold._dry_height(mesh, edge) - stage.height) <= 1.
        assert stronghold._nest_path(ui, spec, edge, point)
    flight = Teleport.instances[1000013]
    ui.nav_height_here = lambda _: flight.landing_height
    assert _clear_flight(ui, spec.plane, mesh, flight.landing, stage.position, stage.height)
    ui._mg_move_to.assert_not_called()
    ui.field_fight.assert_not_called()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('bad', [
    'other', 'shifted', 'jp', 'glider', 'unknown', 'disabled', 'gate', 'wall', 'hazard', 'no_mesh',
    'water', 'overlap', 'roof', 'missing', 'egg', 'detour', 'drop', 'high_jump', 'reversed', 'walk', 'extra',
])
def test_11020_no_unverified_override_or_new_actions(ledge_setup, monkeypatch, bad):
    ui, spec = ledge_setup
    target = spec.to_route_target()
    walk = ui.nav_walk()
    if bad == 'other':
        target = minigame_spec(11021).to_route_target()
    if bad == 'shifted':
        target = replace(target, position=(125.65, -374.2))
    if bad == 'jp':
        monkeypatch.setattr(ledge, 'game_lang', lambda: 'jp')
    if bad in ('glider', 'unknown'):
        ui.nav_fly_has_stamina = True if bad == 'glider' else None
    if bad == 'disabled':
        ui._collect_aerial_pass = False
    if bad == 'gate':
        ui.nav_gate_at = lambda _, p: p == ledge.LEDGE
    if bad == 'wall':
        ui.nav_flight_clear_of_gates = lambda plane, a, b: b != (120.35, -359.75)
    if bad == 'hazard':
        hazard = SimpleNamespace(position=(132., -368.), kind='kibo')
        monkeypatch.setattr(ledge, 'select_targets', lambda *a, **k: [hazard])
    if bad == 'no_mesh':
        ui.nav_walk = lambda *a: None
    if bad == 'water':
        monkeypatch.setattr(walk, 'line', lambda *a: SimpleNamespace(water=True))
    if bad == 'overlap':
        monkeypatch.setattr(ledge, '_dry_height', lambda mesh, p: None if p[1] > -365. else 173.2)
    if bad == 'roof':
        ui._nav_target_has_roof = lambda *a, **kw: True
    if bad == 'missing':
        monkeypatch.setattr(ledge, '_nest_path', lambda *a: False)
    if bad == 'egg':
        monkeypatch.setattr(ledge, '_other_interactions', lambda spec, point: [(point[:2], 1.3)])
    if bad in ('drop', 'high_jump', 'reversed', 'walk', 'detour', 'extra'):
        real = walk.mesh.route

        def altered(a, b, **kwargs):
            route = real(a, b, **kwargs)
            if len(route.points) != 3:
                return route
            lip, bank, end = route.points
            if bad == 'drop':
                lip = LinkPoint(*lip, 'drop', -1.35)
            if bad == 'high_jump':
                lip = LinkPoint(*lip, 'jump', 2.)
            if bad == 'reversed':
                bank, lip = lip, bank
            if bad == 'walk':
                lip = tuple(lip)
            if bad == 'detour':
                bank = (121., -370.)
            if bad == 'extra':
                bank = LinkPoint(*bank, 'step', .3)
            return SimpleNamespace(status='mesh', points=[lip, bank, end])

        monkeypatch.setattr(walk.mesh, 'route', altered)
    assert ledge.nest_bank_target(ui, target) is target
    ui._mg_move_to.assert_not_called()
    ui.field_fight.assert_not_called()
    ui.device.click.assert_not_called()
