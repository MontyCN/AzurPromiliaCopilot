"""PL20401's first rescue guards can draw the player over the waterfall."""
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from tasks.explore.minigames import camps, escort
from tasks.explore.minigames.data import minigame_spec
from tasks.map.world.world import FAILED, SKIP


@pytest.fixture
def waterfall(monkeypatch):
    spec = minigame_spec(20401)
    cage = spec.object_world_pos(spec.objects_by_tag('cage')[0])
    image = np.zeros((720, 1280, 3), np.uint8)
    ui = SimpleNamespace(
        minimap=SimpleNamespace(observer=Mock()), device=SimpleNamespace(image=image, screenshot_interval_set=Mock()),
        is_in_main=lambda: True, is_mounted=lambda: False, is_flying=lambda: False, appear=lambda *a: False,
        field_special_kibo=lambda: None, field_kibo_plates=lambda: [], field_fight=Mock(),
        frame=0, stamp=0., guards=True, rescue=True, here=(-123.42, 154.55),
    )
    monkeypatch.setattr(escort, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(escort, 'time', SimpleNamespace(monotonic=lambda: ui.stamp))
    monkeypatch.setattr(escort, '_rescue_frame', lambda image: ui.rescue)
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda image: [object()] if ui.guards else [])

    def update(image, rotation=False):
        fix = SimpleNamespace(plane=spec.plane, position=ui.here, local=True, similarity=.95, inlier=.75)
        if ui.here is not None:
            ui.minimap.observer(image, fix)
        return fix

    def step(position, *, dt=1., guards=False, frozen=False):
        ui.here, ui.guards = position, guards
        ui.stamp += dt
        if not frozen:
            ui.frame += 1
            image[120, 240] = ui.frame
        update(image)

    ui.minimap.update = update
    ui.step = step
    return ui, spec, cage


# 10:00:07: a lost rescue HUD (cut-in) or an unconfident fix no longer ends the fight; see the test below.
@pytest.mark.parametrize('bad', ['chase', 'sparse', 'gorge', 'distant', 'wrong_plane'])
@pytest.mark.parametrize('returning', [False, True])
def test_20401_stops_at_boundary_and_never_restarts_fight(waterfall, bad, returning):
    ui, spec, cage = waterfall
    previous = ui.minimap.observer

    def fight(**kw):
        # 23:16:41: never provoked at the waterfall cage.
        assert kw == {'timeout': 80 if returning else 140, 'provoke': False, 'shiny_action': 'abort'}
        # 14:50:20: stepping towards the cage is the fight; only a lunge carrying on past it stops.
        if bad == 'chase':
            ui.step((-120.89, 155.20))
            ui.step((-120.11, 156.30))
        elif bad == 'sparse':
            ui.step((-119.99, 155.00))
            ui.step((-120.92, 156.10), dt=1.9)
        elif bad == 'gorge':
            ui.step((-124.32, 162.07), guards=True)
        elif bad == 'distant':
            ui.step((-112.57, 173.59))
        elif bad == 'lost_hud':
            ui.rescue = False
            ui.step(ui.here)
        else:
            ui.minimap.observer(ui.device.image, SimpleNamespace(
                plane=100000 if bad == 'wrong_plane' else spec.plane, position=ui.here, local=bad != 'global',
                similarity=.95, inlier=.75))
        pytest.fail('must stop before another input at the waterfall')

    ui.field_fight.side_effect = fight
    assert escort._cage_encounter(ui, spec, cage, engaged=returning, returning=returning) == FAILED
    ui.field_fight.assert_called_once()
    assert ui.minimap.observer is previous and previous.call_count >= 2
    ui.device.screenshot_interval_set.assert_called_once_with()


@pytest.mark.parametrize('result, expected', [
    ('win', None), ('none', None), ('timeout', FAILED), ('retreat', FAILED), ('avoid', SKIP), ('shiny', SKIP),
])
def test_20401_inland_motion_and_visible_guards_keep_normal_result(waterfall, result, expected):
    ui, spec, cage = waterfall
    previous = ui.minimap.observer

    def fight(**kw):
        ui.step((-119.18, 140.41))  # 14 m from the cage, still on safe ground.
        ui.step((-120.89, 151.10), dt=4.)  # No inference from stale positions.
        ui.step((-120.11, 152.06), frozen=True)
        ui.step((-120.86, 153.57), guards=True)
        ui.step((-123.37, 161.21), guards=True)
        ui.step((-122.4, 156.2))
        ui.step((-122.4, 156.2))
        return result

    ui.field_fight.side_effect = fight
    assert escort._cage_encounter(ui, spec, cage, engaged=True) == expected
    assert ui.minimap.observer is previous
    ui.device.screenshot_interval_set.assert_not_called()
    ui.field_fight.assert_called_once_with(timeout=140, provoke=False, shiny_action='abort')


@pytest.mark.parametrize('bad', ['wild', 'large', 'special', 'missing', 'mounted', 'popup', 'already_below'])
def test_20401_never_starts_from_an_unverified_position(waterfall, monkeypatch, bad):
    ui, spec, cage = waterfall
    previous = ui.minimap.observer
    if bad == 'wild':
        ui.field_kibo_plates = lambda: [object()]
    elif bad == 'large':
        monkeypatch.setattr(camps, '_close_plate', lambda _: True)
    elif bad == 'special':
        ui.field_special_kibo = lambda: 'special'
    elif bad == 'missing':
        ui.here = None
    elif bad == 'mounted':
        ui.is_mounted = lambda: True
    elif bad == 'popup':
        ui.appear = lambda *a: True
    elif bad == 'already_below':
        ui.here = (-112.57, 173.59)
    result = escort._cage_encounter(ui, spec, cage, engaged=False)
    assert result == (SKIP if bad in ('special', 'wild', 'large') else FAILED)
    assert ui.minimap.observer is previous
    ui.field_fight.assert_not_called()


@pytest.mark.parametrize('case', ['jp', 'other', 'interrupted'])
def test_20401_observer_is_local_to_this_cn_encounter(waterfall, monkeypatch, case):
    ui, spec, cage = waterfall
    old = ui.minimap.observer
    if case == 'jp':
        monkeypatch.setattr(escort, 'game_lang', lambda: 'jp')
    elif case == 'other':
        spec = minigame_spec(20402)
        cage = spec.object_world_pos(spec.objects_by_tag('cage')[0])

    def fight(**kw):
        if case == 'interrupted':
            assert ui.minimap.observer is not old
            raise RuntimeError('interrupted')
        assert ui.minimap.observer is old
        return 'win'

    ui.field_fight.side_effect = fight
    if case == 'interrupted':
        with pytest.raises(RuntimeError, match='interrupted'):
            escort._cage_encounter(ui, spec, cage, engaged=False)
    else:
        assert escort._cage_encounter(ui, spec, cage, engaged=False) is None
    assert ui.minimap.observer is old


@pytest.mark.parametrize('bad', ['lost_hud', 'global', 'approach'])
def test_20401_cut_in_or_unconfident_fix_keeps_the_fight(waterfall, bad):
    ui, spec, cage = waterfall

    def fight(**kw):
        if bad == 'approach':
            # 14:50:20: stepping towards a guard by the cage, south of it.
            ui.step((-120.89, 151.10))
            ui.step((-120.11, 152.06))
        elif bad == 'lost_hud':
            ui.rescue = False
            ui.step(ui.here)
        else:
            ui.minimap.observer(ui.device.image, SimpleNamespace(
                plane=spec.plane, position=ui.here, local=False, similarity=.95, inlier=.75))
        return 'win'

    ui.field_fight.side_effect = fight
    escort._cage_encounter(ui, spec, cage, engaged=True, returning=True)
    ui.field_fight.assert_called_once()
