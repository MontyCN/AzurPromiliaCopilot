"""Surveyed T29 approaches and the observed falls towards separate camps."""
import math
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from assets.base.popup.asset import POPUP_CONFIRM
from tasks.combat.field import FIELD_ENGAGE
from tasks.explore.minigames import stronghold
from tasks.explore.minigames import stronghold_edge as edge
from tasks.explore.minigames.data import minigame_spec
from tasks.map.route.walk import load_walk
from tasks.map.world.world import FAILED, SKIP

ARRIVAL = (677.52, 1317.87)
STEPS = ((677.52, 1317.87), (676.83, 1317.91), (677.69, 1323.82))
UNSAFE = (
    (681.79, 1327.87),  # Overlapping water and shelf
    (685.07, 1322.27),  # Lost floor
    (671.62, 1315.35),  # Edge, before dropping to the second group
    (662.01, 1311.4),   # 245.88m lower trail
    (663.55, 1316.97),  # Water
    (654.47, 1321.99),  # 0.69m from the unrelated fixed group
    (662.74, 1307.01),  # Final observation on the lower trail
    (680.25, 1313.87),  # Dry, but already 8.89m from the upper guard
)


def _session(monkeypatch, start=ARRIVAL, *, pid=20094):
    ui = Mock()
    spec = minigame_spec(pid)
    ui._mg_camp_pursuit = None
    ui.minimap.observer = None
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    ui.appear.side_effect = lambda button, **kw: button != POPUP_CONFIRM
    ui.is_in_main.return_value = ui._has_nav_context.return_value = True
    ui.nav_flight_clear_of_gates.return_value = True
    ui.nav_walk.side_effect = load_walk
    ui.nav_gate_at.return_value = ui.is_flying.return_value = ui.is_mounted.return_value = False
    ui.nav_height_here.return_value = None
    ui.field_special_kibo.return_value = None
    ui.field_kibo_plates.return_value = []
    ui.is_field_combat.return_value = False
    ui.is_combo.return_value = False
    ui.current = SimpleNamespace(plane=spec.plane, position=start, local=True, camera=192.4,
                                 similarity=.96, inlier=.72)

    def frames(**kw):
        for i in range(3):
            ui.device.image[120:240, 240:420] = i * 75
            yield None

    def update(image, rotation):
        if ui.minimap.observer:
            ui.minimap.observer(image, ui.current)
        return ui.current

    ui.loop.side_effect = frames
    ui.minimap.update.side_effect = update
    monkeypatch.setattr(edge, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(stronghold, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(edge, 'boss_hp_ratio', lambda _: None)
    monkeypatch.setattr(edge, 'boss_active_layer_ratio', lambda _: None)
    monkeypatch.setattr(edge, '_close_plate', lambda _: False)
    return ui, spec


@pytest.mark.parametrize('point', UNSAFE)
def test_20094_invalid_arrivals_never_get_an_input(monkeypatch, point):
    ui, spec = _session(monkeypatch, point)
    assert stronghold.clear_stronghold(ui, spec) == SKIP
    ui._mg_dismount.assert_not_called()
    # 12-19: one walk onto the upper shelf, then the arrival is checked once more; nothing else
    _one_shelf_walk(ui, spec)
    ui.field_fight.assert_not_called()
    ui.device.click.assert_not_called()


def _one_shelf_walk(ui, spec):
    ui._mg_move_to.assert_called_once()
    plane, point = ui._mg_move_to.call_args.args
    assert plane == spec.plane and point[:2] == edge.SITES[spec.id][0]
    assert ui._mg_move_to.call_args.kwargs['allow_fly'] is False


def test_20094_two_fresh_fixes_and_only_the_upper_approach(monkeypatch):
    ui, spec = _session(monkeypatch)
    assert edge.upper_arrival(ui, spec)
    lower, upper = [spec.object_world_pos(o) for o in spec.objects_by_tag('monster')]
    assert edge.upper_approach(ui, spec, ui.current, upper)
    assert not edge.upper_approach(ui, spec, ui.current, lower)
    ui.nav_flight_clear_of_gates.return_value = False
    assert not edge.upper_approach(ui, spec, ui.current, upper)
    ui.loop.side_effect = lambda **kw: range(4)
    assert not edge.upper_arrival(ui, spec)


def test_20094_bouts_are_the_plain_fight(monkeypatch):
    # 12-19 08:17:12: stopped 7 s in, 'pursuit would leave the upper road'. As for 20091, the plain fight.
    ui, spec = _session(monkeypatch)
    seen = []
    ui.field_fight.side_effect = lambda **kw: seen.append(ui._mg_camp_pursuit) or 'timeout'
    assert edge.guard_bout(ui, spec, 24.) == 'timeout'
    assert seen == [None]
    ui.field_fight.assert_called_once_with(provoke=False, timeout=24., shiny_action='abort')


@pytest.mark.parametrize('pid', [20090, 20322, 20094])
def test_other_groups_and_jp_keep_the_original_budget(monkeypatch, pid):
    ui, _ = _session(monkeypatch)
    if pid == 20094:
        monkeypatch.setattr(edge, 'game_lang', lambda: 'jp')
    spec = minigame_spec(pid)
    ui.field_fight.return_value = 'timeout'
    assert edge.guard_bout(ui, spec, timeout=24.) == 'timeout'
    ui.field_fight.assert_called_once_with(provoke=False, timeout=24., shiny_action='abort')
    assert edge.upper_approach(ui, spec, ui.current, (0., 0., 0.))
    ui.minimap.update.assert_not_called()


def test_20093_upper_group_only_and_no_grid_jump_to_the_lower_coordinate(monkeypatch):
    ui, spec = _session(monkeypatch, (885.8, 1117.25), pid=20093)
    lower, upper = [spec.object_world_pos(o) for o in spec.objects_by_tag('monster')]
    assert edge.upper_approach(ui, spec, ui.current, upper)
    assert not edge.upper_approach(ui, spec, ui.current, lower)
    assert edge.guard_destination(spec, upper) == (upper, 3.)
    assert edge.guard_destination(spec, lower) == (lower, 3.)
    ui.device.has_cached_screenshot.return_value = False
    ui.field_fight.return_value = 'none'
    assert edge.guard_bout(ui, spec, 24.) == 'none'
    ui.field_fight.assert_called_once_with(provoke=False, timeout=FIELD_ENGAGE - 1., shiny_action='abort')


@pytest.mark.parametrize('start', [(652.03, 1082.42), (653.5, 1084.28), (656.74, 1080.79), (657.686, 1080.645)])
def test_20091_west_stand_uses_the_actual_approach_and_preserves_spawn(monkeypatch, start):
    ui, spec = _session(monkeypatch, start, pid=20091)
    guards = [spec.object_world_pos(o) for o in spec.objects_by_tag('monster')]
    ui.nav_height_here.return_value = edge._floor(ui.nav_walk(spec.plane).mesh, start)
    for guard in guards[:2]:
        assert edge.guard_destination(spec, guard) == (guard, 3.)
        assert edge.upper_approach(ui, spec, ui.current, guard)
    west = guards[-1]
    target, radius = edge.guard_destination(spec, west)
    assert west[:2] == (635.69, 1067.11) and target == edge.WEST_STAND
    assert math.dist(target[:2], west[:2]) + radius < 3.
    assert edge._floor(ui.nav_walk(spec.plane).mesh, target[:2]) == pytest.approx(target[2], abs=.05)
    assert edge.upper_approach(ui, spec, ui.current, west)
    assert not edge.upper_approach(ui, spec, ui.current, target)
    ui.nav_height_here.return_value += 4.
    assert not edge.upper_approach(ui, spec, ui.current, west)
    monkeypatch.setattr(edge, 'game_lang', lambda: 'jp')
    assert edge.guard_destination(spec, west) == (west, 3.)


@pytest.mark.parametrize('bad', ['blocked', 'gap', 'gate', 'stale', 'plate', 'special', 'different_guard'])
def test_20091_no_shortcut_across_an_unverified_west_leg(monkeypatch, bad):
    ui, spec = _session(monkeypatch, (652.77, 1082.53), pid=20091)
    west = spec.object_world_pos(spec.objects_by_tag('monster')[-1])
    assert edge.upper_approach(ui, spec, ui.current, west)
    if bad == 'blocked':
        ui.nav_flight_clear_of_gates.side_effect = lambda _, a, b: b[0] > 643.
    if bad == 'gap':
        floor = edge._floor
        monkeypatch.setattr(edge, '_floor', lambda m, p: None if 642. < p[0] < 643. else floor(m, p))
    if bad == 'gate':
        ui.nav_gate_at.side_effect = lambda plane, p: p == edge.WEST_STAND[:2]
    if bad == 'stale':
        ui.current.local = False
    if bad == 'plate':
        ui.field_kibo_plates.return_value = [1]
    if bad == 'special':
        ui.field_special_kibo.return_value = ('rare',)
    if bad == 'different_guard':
        west = (*west[:2], 285.23)
    assert not edge.upper_approach(ui, spec, ui.current, west)
    ui._mg_move_to.assert_not_called()


def test_20091_uses_the_west_stand_only_for_the_original_west_guard(monkeypatch):
    ui, spec = _session(monkeypatch, (639., 1069.2), pid=20091)
    # The site's checks for when the squad can take its Lv.60 迅狼 (_team_short skips it until then)
    monkeypatch.setattr(stronghold, '_team_short', lambda *a: '')
    monkeypatch.setattr(stronghold, 'progress', lambda *args: (1, 0))
    monkeypatch.setattr(stronghold, 'enemy_bars', lambda _: [])
    ui._mg_move_to.return_value = False
    assert stronghold.clear_stronghold(ui, spec) == FAILED
    ui._mg_move_to.assert_called_once_with(101000, edge.WEST_STAND, threshold=.4, allow_fly=False, timeout=20.)
    ui.field_fight.assert_not_called()
    ui.device.click.assert_not_called()



def test_20091_bouts_are_the_plain_fight(monkeypatch):
    # 12-16 18:18:23: the pack was going down at full HP when the shelf watch stopped it ('guard left the upper
    # shelf'). The visit only runs once the squad matches the guards: no shelf watch during the bout.
    ui, spec = _session(monkeypatch, (654.31, 1083.3), pid=20091)
    seen = []
    ui.field_fight.side_effect = lambda **kw: seen.append(ui._mg_camp_pursuit) or 'timeout'
    assert edge.guard_bout(ui, spec, 24.) == 'timeout'
    assert seen == [None]
    ui.field_fight.assert_called_once_with(provoke=False, timeout=24., shiny_action='abort')


@pytest.mark.parametrize('pid', [20091, 20093, 20094, 11024, 11021])
@pytest.mark.parametrize('bad', ['rare', 'plate', 'large', None])
def test_plain_bout_ends_at_once_on_a_special_kibo_or_a_plate(monkeypatch, pid, bad):
    # Kept from the old shelf watch replays (12-19): 'rare' a special kibo near, 'plate' a wild kibo plate, 'large'
    # a close plate. Each ends the plain bout at once with 'avoid'; the hooks are restored.
    ui, spec = _session(monkeypatch, pid=pid)
    previous = ui.minimap.observer = Mock()
    ui._mg_provoked = False

    def fight(**kw):
        assert ui._mg_provoked
        if bad == 'rare':
            ui.field_special_kibo.return_value = ('special',)
        elif bad == 'plate':
            ui.field_kibo_plates.return_value = [object()]
        elif bad == 'large':
            monkeypatch.setattr(edge, '_close_plate', lambda _: True)
        ui.minimap.update(ui.device.image, rotation=False)
        return 'win'

    ui.field_fight.side_effect = fight
    assert edge.guard_bout(ui, spec, 24.) == ('avoid' if bad else 'win')
    assert ui.minimap.observer is previous and ui._mg_provoked is False
    assert previous.called
    ui.joystick_hold.assert_not_called()
    ui.device.click.assert_not_called()
