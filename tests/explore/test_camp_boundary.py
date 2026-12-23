"""PL20286 group 6418 must not turn into a fight in the neighbouring boss territory."""
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from alasio.base.image.imfile import image_load
from tasks.explore.minigames import camp_catch
from tasks.combat.boss_catch import boss_active_layer_ratio, boss_hp_ratio
from tasks.combat.enemy import EnemyBar
from tasks.combat.field import FieldCombat
from tasks.explore.minigames import camp_boundary, camps
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.runner import WorldMinigames
from tasks.map.world.world import FAILED, SKIP


@pytest.fixture(autouse=True)
def guards_out_of_view(monkeypatch):
    """PL20286's bats are catchable (camp_roster.KIBO_CHASER). The catch path found no guard tag in view or left the
    chaser's fight to the bounded fight, so the ordinary approach goes on (catch_camp_guards returns None)."""
    monkeypatch.setattr(camp_catch, 'catch_camp_guards', lambda *args: None)
    from tasks.explore.minigames import camp_defeat

    monkeypatch.setattr(camp_defeat, 'defeat_camp_guards', lambda *args: None)


def _fix(position):
    return SimpleNamespace(position=position, plane=101000, local=True, similarity=.95, inlier=.75)


@pytest.fixture
def encounter(monkeypatch):
    monkeypatch.setattr(camps, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(camps, '_observe', lambda *a: ('combat', None))
    spec = minigame_spec(20286)
    minimap = SimpleNamespace(observer=Mock(), update=Mock(return_value=_fix((739.1, 1.2))))
    ui = SimpleNamespace(
        minimap=minimap,
        device=SimpleNamespace(image=np.zeros((720, 1280, 3), np.uint8), screenshot_interval_set=Mock()),
        is_in_main=lambda: True, is_mounted=lambda: False, is_flying=lambda: False, appear=lambda *a: False,
        field_special_kibo=lambda: None, field_kibo_plates=lambda: [], field_fight=Mock(),
        _mg_dismount=Mock(), _mg_move_to=Mock(), interact_until_gone=Mock(), chest_count=0,
    )
    return ui, spec


def _boss_frame(layered=False):
    image = image_load('collection/combat/field_elite.webp').copy()
    if layered:
        # The dots of a boss with two bars, an effect over the right one: only the bar shown can be read
        image[24:35, 823:834], image[24:35, 840:851] = (238, 118, 121), 255
        assert boss_hp_ratio(image) is None and boss_active_layer_ratio(image) is not None
    return image


@pytest.mark.parametrize('bad', [
    'drift', 'territory', 'boss', 'layered', 'plane', 'global', 'weak', 'missing',
])
def test_20286_first_boundary_stops_fight_without_retry_or_claim(encounter, bad):
    ui, spec = encounter
    old = ui.minimap.observer

    def fight(**kw):
        assert kw == {'provoke': False, 'timeout': 100, 'shiny_action': 'abort'}
        # 19:32:33 still near the guards. The first territory banner appeared
        # at (727.5, 13.7). The boss then came back to (732.3, -3.5).
        ui.minimap.observer(ui.device.image, _fix((741.2, 10.5)))
        fix = _fix((732.3, -3.5))
        if bad == 'drift':
            fix.position = (741.4, 15.1)
        elif bad == 'territory':
            fix.position = (727.5, 13.7)
        elif bad in ('boss', 'layered'):
            ui.device.image = _boss_frame(bad == 'layered')
        elif bad == 'plane':
            fix.plane = 100000
        elif bad == 'global':
            fix.local = False
        elif bad == 'weak':
            fix.inlier = .3
        elif bad == 'missing':
            fix.position = None
        ui.minimap.observer(ui.device.image, fix)
        pytest.fail('must not issue a command after leaving the guard group')

    ui.field_fight.side_effect = fight
    assert camps.clear_camp(ui, spec) == FAILED
    ui.field_fight.assert_called_once()
    assert ui.minimap.observer is old and old.call_count == 2
    ui.device.screenshot_interval_set.assert_called_once_with()
    ui._mg_move_to.assert_not_called()
    ui.interact_until_gone.assert_not_called()
    assert not ui.chest_count


@pytest.mark.parametrize('case, result', [
    ('boss', FAILED), ('away', FAILED), ('popup', FAILED), ('mounted', FAILED),
    ('special', SKIP), ('wild', SKIP), ('large_plate', SKIP),
])
def test_20286_rechecks_guard_position_and_protection_before_fight(encounter, monkeypatch, case, result):
    ui, spec = encounter
    if case == 'boss':
        ui.device.image = _boss_frame()
    elif case == 'away':
        ui.minimap.update.return_value = _fix((720., 7.6))
    elif case == 'popup':
        ui.appear = lambda *a: True
    elif case == 'mounted':
        ui.is_mounted = lambda: True
    elif case == 'special':
        ui.field_special_kibo = lambda: 'shiny'
    elif case == 'wild':
        ui.field_kibo_plates = lambda: [object()]
    elif case == 'large_plate':
        monkeypatch.setattr(camps, '_close_plate', lambda _: True)
    assert camps.clear_camp(ui, spec) == result
    ui.field_fight.assert_not_called()
    ui.interact_until_gone.assert_not_called()


@pytest.mark.parametrize('case', ['win', 'shiny', 'avoid', 'interrupted', 'jp', 'other'])
def test_20286_scope_and_observer_cleanup(encounter, monkeypatch, case):
    ui, spec = encounter
    old = ui.minimap.observer
    pursuit = ui._mg_camp_pursuit = object()
    if case == 'jp':
        monkeypatch.setattr(camps, 'game_lang', lambda: 'jp')
    elif case == 'other':
        spec = minigame_spec(20300)

    def fight(**kw):
        assert kw == {'provoke': False, 'timeout': 37., 'shiny_action': 'abort'}
        assert (ui.minimap.observer is old) == (case in ('jp', 'other'))
        assert (ui._mg_camp_pursuit is pursuit) == (case in ('jp', 'other'))
        if case == 'interrupted':
            raise RuntimeError('interrupted')
        return case if case in ('shiny', 'avoid') else 'win'

    ui.field_fight.side_effect = fight
    guard = camps._guards(spec)[0]
    if case == 'interrupted':
        with pytest.raises(RuntimeError, match='interrupted'):
            camps._camp_fight(ui, spec, guard, 37.)
    else:
        result = camps._camp_fight(ui, spec, guard, 37.)
        assert result == (case if case in ('shiny', 'avoid') else 'win')
    assert ui.minimap.observer is old
    assert ui._mg_camp_pursuit is pursuit
    ui.device.screenshot_interval_set.assert_not_called()


@pytest.fixture
def pursuit(encounter, monkeypatch):
    base, spec = encounter
    ui = WorldMinigames.__new__(WorldMinigames)
    ui.__dict__.update(vars(base))
    ui.control_release = Mock()
    parent = Mock(return_value=False)
    monkeypatch.setattr(FieldCombat, 'field_far_walk', parent)
    clock = SimpleNamespace(monotonic=Mock(return_value=1.))
    monkeypatch.setattr(camp_boundary, 'time', clock)
    return ui, spec, parent, clock


@pytest.mark.parametrize('point,yaw,bars,blocked', [
    ((742.51, 4.39), 317.8, [EnemyBar(810, 123, 70, 7)], False),
    ((742.87, 4.47), 305.4, [EnemyBar(599, 198, 70, 3), EnemyBar(514, 250, 60, 2)], False),
    ((733.84, 4.7), 308.6, [EnemyBar(872, 153, 70, 3), EnemyBar(656, 298, 60, 2)], True),
    ((733.02, 8.09), 309.5, [EnemyBar(767, 44, 70, 4)], True),
    ((729.84, 10.95), 280.5, [EnemyBar(793, 127, 70, 5)], True),
    ((741.2, 10.51), 310., [], True),
    ((743.9, 2.2), 93., [EnemyBar(605, 202, 70, 3)], True),
    ((743.9, 2.2), 273., [EnemyBar(605, 202, 70, 3)], False),
    ((739.1, 1.2), None, [EnemyBar(605, 202, 70, 3)], True),
    (None, None, [], True),
])
def test_20286_encounter_holds_only_a_risky_frame(pursuit, point, yaw, bars, blocked):
    ui, spec, parent, _ = pursuit

    def fight(**kw):
        fix = _fix(point)
        fix.camera = yaw
        ui.minimap.update.return_value = fix
        assert ui.field_far_walk(bars) is blocked
        assert ui.control_release.call_count == int(blocked)
        assert parent.call_count == int(not blocked)
        return 'win'

    ui.field_fight.side_effect = fight
    assert camps._camp_fight(ui, spec, camps._guards(spec)[0], 37.) == 'win'
    assert ui._mg_camp_pursuit is None
    assert not ui.field_far_walk(bars)
    assert parent.call_count == int(not blocked) + 1


@pytest.mark.parametrize('bad', ['plate', 'special', 'close', 'popup', 'timeout', 'repeated', 'stale', 'cleared'])
def test_20286_pursuit_always_releases_and_is_bounded(pursuit, monkeypatch, bad):
    ui, spec, parent, clock = pursuit
    bars = [EnemyBar(872, 153, 70, 3)]

    def fight(**kw):
        fix = _fix((733.84, 4.7))
        fix.camera = 308.6
        ui.minimap.update.return_value = fix
        if bad == 'plate':
            def plate():
                ui.control_release.assert_called_once()
                return [object()]

            ui.field_kibo_plates = plate
        elif bad == 'special':
            fix.position = (742.87, 4.47)
            ui.field_special_kibo = lambda: 'special'
        elif bad == 'close':
            monkeypatch.setattr(camps, '_close_plate', lambda _: True)
        elif bad == 'popup':
            ui.appear = lambda *a: True
        elif bad == 'stale':
            fix.position = (742.87, 4.47)
            clock.monotonic.side_effect = (1., 1.8, 1.8, 5.)
        assert ui.field_far_walk(bars)
        ui.control_release.assert_called_once()
        if bad == 'timeout':
            clock.monotonic.return_value = 4.1
        if bad == 'cleared':
            fix.position = (742.87, 4.47)
            assert not ui.field_far_walk(bars)
            return 'win'
        for _ in range(5):
            assert ui.field_far_walk(bars)
        pytest.fail('must never keep waiting for a distant guard')

    ui.field_fight.side_effect = fight
    result = camps._camp_fight(ui, spec, camps._guards(spec)[0], 37.)
    if bad == 'cleared':
        assert result == 'win'
        parent.assert_called_once_with(bars)
    else:
        assert result == ('avoid' if bad in ('plate', 'special', 'close') else FAILED)
        parent.assert_not_called()
        ui.device.screenshot_interval_set.assert_called_once_with()
    assert ui._mg_camp_pursuit is None
    assert 1 <= ui.control_release.call_count <= 6
    ui.interact_until_gone.assert_not_called()
