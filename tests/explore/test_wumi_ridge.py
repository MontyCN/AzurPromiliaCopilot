"""Reproduce the forced movement across the northern PL20241 ledge without driving a device."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import numpy as np
import pytest

from tasks.explore.minigames import camps, wumi_shuffle
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.runner import WorldMinigames
from tasks.map.route.navmesh import LinkPoint
from tasks.map.route.walk import load_walk


@pytest.fixture
def ledge(monkeypatch):
    ui = WorldMinigames.__new__(WorldMinigames)
    target = minigame_spec(20241).to_route_target()
    ui.map_mount = False
    ui.nav_walk = load_walk
    old = Mock()
    ui.minimap = SimpleNamespace(plane=target.plane, observer=old)
    ui.device = SimpleNamespace(image=np.zeros((720, 1280, 3), np.uint8))
    ui.joystick = MagicMock()
    ui.is_in_main = ui.is_hp_bar = lambda: True
    ui.is_field_combat = ui.is_combo = ui.is_flying = ui.is_auto_fighting = ui.is_mounted = lambda: False
    ui.appear = lambda a: False
    ui.hp_ratio = lambda: .96
    ui.field_special_kibo = lambda: None
    ui.field_kibo_plates = lambda: []
    ui.field_fight = Mock(side_effect=AssertionError('must not engage on the ridge'))
    ui.nav_link = Mock(side_effect=AssertionError('the link is a separate verified step'))
    monkeypatch.setattr(camps, '_close_plate', lambda _: False)
    return ui, target, old


def _update(ui, point, **kw):
    fix = dict(plane=101000, position=point, local=True, similarity=.98, inlier=.67)
    fix.update(kw)
    ui.minimap.observer(ui.device.image, SimpleNamespace(**fix))


@pytest.mark.usefixtures('slow_looks')
@pytest.mark.parametrize('bad', [
    'damage', 'fall', 'gap', 'ambiguous', 'unknown', 'weak', 'global', 'plane', 'far_side', 'stale_floor',
    'missing_hp', 'low_hp', 'single_drop', None,
])
def test_20241_never_turn_back_up_the_ledge_after_damage_or_fall(ledge, monkeypatch, bad):
    ui, target, old = ledge
    steps = []
    floor = {
        'gap': (872.4, 1075.8), 'ambiguous': (871.5, 1075.25), 'unknown': None,
        'far_side': (866.66, 1073.21), 'stale_floor': (871.7, 1075.8), 'fall': (871.7, 1075.8),
    }.get(bad, (874.19, 1077.43))
    if bad == 'stale_floor':
        monkeypatch.setattr('tasks.explore.minigames.cage_route._floor', lambda *a: 231.23)

    def walk(wp, end):
        assert end and wp.precise and wp.speed == 'walk' and wp.position == (874.14, 1077.43)
        assert wp.expected_end[:2] == [ui.is_world_combat, ui.is_world_dead]
        # Z: 21:50:21.665 to 21:50:22.000 moved 5.28m in .335s.
        for i, point in enumerate([(878.4, 1080.6), (877.4, 1079.9), (876.5, 1079.1), (875.9, 1079.), floor]):
            if i == 2:
                if bad in ('damage', 'single_drop'):
                    ui.hp_ratio = lambda: .91
                elif bad == 'missing_hp':
                    ui.is_hp_bar = lambda: False
                elif bad == 'low_hp':
                    ui.hp_ratio = lambda: .2
            if i == 3 and bad == 'single_drop':
                ui.hp_ratio = lambda: .96
            for check in wp.expected_end:
                if check():
                    return [check.__name__]
            _update(ui, point, local=not (bad == 'global' and i == 4),
                    plane=100000 if bad == 'plane' and i == 4 else 101000,
                    similarity=.54 if bad == 'weak' and i == 4 else .98)
            steps.append(i)
        return ['arrive']

    ui._goto = walk
    expected = {None: 'arrive', 'single_drop': 'arrive', 'damage': 'combat', 'missing_hp': 'combat',
                'low_hp': 'combat'}
    assert wumi_shuffle.ridge_approach(ui, target, []) == expected.get(bad, 'stuck')
    if bad not in (None, 'single_drop'):
        assert 4 not in steps
    assert old.call_count == len(steps) + int(expected.get(bad, 'stuck') == 'stuck')
    assert ui.minimap.observer is old
    ui.joystick.__exit__.assert_called_once()
    ui.field_fight.assert_not_called()
    ui.nav_link.assert_not_called()


@pytest.mark.parametrize('signal', ['combo', 'field', 'auto', 'bars', 'dialog', 'special', 'plate', 'close',
                                    'mounted', 'flying', 'overlay'])
def test_20241_ridge_danger_preempts_the_next_steer(ledge, monkeypatch, signal):
    ui, target, old = ledge

    def walk(wp, end):
        check = wp.expected_end[-1]
        assert not check()
        if signal == 'bars':
            bars.append(object())
        elif signal == 'close':
            close[0] = True
        elif signal == 'dialog':
            ui.appear = lambda a: True
        elif signal == 'special':
            ui.field_special_kibo = lambda: 'special'
        elif signal == 'plate':
            ui.field_kibo_plates = lambda: [object()]
        elif signal == 'overlay':
            ui.is_in_main = lambda: False
        else:
            method = {'field': 'is_field_combat', 'auto': 'is_auto_fighting'}.get(signal, 'is_' + signal)
            setattr(ui, method, lambda: True)
        assert check()
        return [check.__name__]

    close, bars = [False], []
    monkeypatch.setattr(camps, '_close_plate', lambda _: close[0])
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda _: bars)
    ui._goto = walk
    assert wumi_shuffle.ridge_approach(ui, target, []) == 'combat'
    assert ui.minimap.observer is old
    ui.joystick.__exit__.assert_called_once()
    ui.field_fight.assert_not_called()
    ui.nav_link.assert_not_called()


def test_20241_ridge_observer_restored_even_on_interrupt(ledge):
    ui, target, old = ledge
    old.side_effect = RuntimeError('interrupted')
    ui._goto = lambda wp, end: _update(ui, (881.7, 1082.4))
    with pytest.raises(RuntimeError, match='interrupted'):
        wumi_shuffle.ridge_approach(ui, target, [])
    assert ui.minimap.observer is old
    ui.joystick.__exit__.assert_called_once()
    ui.field_fight.assert_not_called()


@pytest.mark.parametrize('other', ['jp', 'other_board', 'other_plane', 'mounted_route', 'drop'])
def test_20241_approach_never_executes_an_unrelated_route(ledge, monkeypatch, other):
    ui, target, old = ledge
    via = []
    if other == 'jp':
        monkeypatch.setattr('module.base.lang.game_lang', lambda: 'jp')
    elif other == 'other_board':
        target = replace(target, ref=20240)
    elif other == 'other_plane':
        target = replace(target, plane=100000)
    elif other == 'mounted_route':
        ui.map_mount = True
    elif other == 'drop':
        via = [LinkPoint(873.58, 1077.32, 'drop', -2.83)]
    ui._goto = Mock()
    assert wumi_shuffle.ridge_approach(ui, target, via) == 'stuck'
    ui._goto.assert_not_called()
    assert ui.minimap.observer is old
