"""Reproduce the failed camp returns with measured positions and synthetic HUD changes."""
import time
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from tasks.chest.indicator import ChestIndicator
from tasks.explore.minigames import camp_catch
from tasks.explore.minigames import camp_chest, camps
from tasks.explore.minigames.data import minigame_spec
from tasks.map.control.state import NavState
from tasks.map.keywords import WorldInteraction_23, WorldInteraction_24
from tasks.map.resource.resource import bearing
from tasks.map.route.walk import load_walk
from tasks.map.world.world import DONE, FAILED, SKIP


@pytest.fixture(autouse=True)
def guards_out_of_view(monkeypatch):
    """These camps are passive kibo camps (camp_roster.KIBO). The defeat path found no guard tag in view and did not
    reach the chest, so the ordinary approach goes on (camp_catch.catch_camp_guards returns None)."""
    monkeypatch.setattr(camp_catch, 'catch_camp_guards', lambda *args: None)
    from tasks.explore.minigames import camp_defeat

    monkeypatch.setattr(camp_defeat, 'defeat_camp_guards', lambda *args: None)

RETURNS = {
    20283: ((-86.08, 391.79), 303.2, (912, 505)),
    20313: ((63.23, 851.1), 292.8, (440, 526)),
    20291: ((286.93, 492.17), 317.5, (790, 453)),
    20290: ((-182.28, -161.21), 265.2, (448, 511)),
    20307: ((615.39, 1270.67), 332.1, (559, 551)),
}


def _links(frame, count):
    frame[364:401, 351:647] = (251, 205, 79)
    for i in range(count):
        x = 363 + 20 * i
        frame[377:388, x:x+12] = (0, 0, 0)


@pytest.mark.parametrize('count,side,distance,locked', [
    (0, '', 1, False), (7, '', 1, False), (10, '', 1, True), (12, '', 2, True),
    (12, 'right', 1, False), (12, '', 4, False),
])
def test_bright_chest_or_grass_is_not_enough_to_detect_chains(count, side, distance, locked):
    image = np.zeros((720, 1280, 3), np.uint8)
    _links(image, count)
    assert camp_chest.linked_lid(image, ChestIndicator((540, 430), distance, side)) is locked


def _saddle(ui, *, background, white=277, yellow=10):
    area = ui.device.image[536:596, 38:98]
    area[:] = 0
    core = np.zeros((900, 3), np.uint8)
    core[:white] = 240
    core[white:white+yellow] = (244, 216, 85)
    area[15:45, 15:45] = core.reshape(30, 30, 3)
    if background:
        area[:4, :57] = (255, 215, 83)


def _session(monkeypatch, pid, bad=None):
    spec = minigame_spec(pid)
    reward = spec.object_world_pos(spec.objects_by_spawner(50030)[0])
    start, camera, point = RETURNS[pid]
    ui = Mock()
    ui.chest_count = 0
    ui.step = -1
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    if pid in (20307, 20313):
        _saddle(ui, background=True)
    ui.minimap.position = spec.pos[:2] if pid == 20313 else start
    ui.nav_walk.return_value = load_walk(spec.plane)
    ui.nav_gate_at.return_value = False
    ui.nav_height_here.side_effect = lambda _: reward[2] - 4.65 if bad == 'cliff' else reward[2]
    ui.nav_riding = bad == 'riding'
    ui.mount_dash_ready.return_value = False
    ui.is_fly_up_visible.return_value = False
    ui.mount_satiety.return_value = None
    ui.is_in_main.return_value = ui._has_nav_context.return_value = True
    ui._mg_is_challenge_hud.return_value = ui.is_combo.return_value = False
    ui.is_auto_fighting.return_value = False
    ui.appear.side_effect = lambda *a, **k: bad == 'popup' and ui.step == 3
    ui.is_field_combat.side_effect = lambda: bad == 'combat' and ui.step == 3
    ui.is_mounted.side_effect = lambda: NavState.is_mounted(ui) or (bad == 'mount' and ui.step == 3)
    ui.is_flying.side_effect = lambda: bad == 'flying' and ui.step == 1
    ui.field_kibo_plates.side_effect = lambda: [1] if (bad, ui.step) in [('plate', 1), ('late_plate', 3)] else []
    ui.field_special_kibo.side_effect = lambda: 'rare' if bad == 'rare' and ui.step == 3 else None
    ui.field_fight.return_value = 'avoid'
    ui.interact_until_gone.side_effect = lambda _, **kw: kw.get('taps') == 1 and bad != 'stays'

    def frames(**kw):
        if not kw['skip_first']:  # Ordinary _observe, including combat confirmation after a turn.
            if ui.step >= 0:
                ui.step = 4
            yield from range(2)
            return
        for i in range(3 if bad == 'one' else 4):
            ui.step = i
            if pid in (20307, 20313) and i == 2 and bad != 'yellow':
                _saddle(ui, background=False)
            if not (bad == 'frozen' and i == 3):
                ui.device.image[60:100, 150:190] = 45 * i
            yield None

    def move(plane, target, **kw):
        assert pid != 20283 and target == reward and not kw['allow_fly']
        ui.minimap.position = start
        return True

    def update(*a, **kw):
        last = ui.step == 3
        pos = ui.minimap.position
        if last and bad == 'drift':
            pos = (pos[0] + .4, pos[1])
        return SimpleNamespace(position=pos, local=not (last and bad == 'global'), similarity=.97, inlier=.56,
                               plane=100000 if last and bad == 'plane' else spec.plane,
                               camera=camera if ui.step < 2 or bad == 'delayed' else bearing(start, reward))

    def markers(_):
        if bad == 'lost' and ui.step == 3:
            return []
        disc = ChestIndicator(point if ui.step < 2 else (640, 436), 2 if bad == 'distance' else 1,
                              side='up' if bad == 'up' else '')
        return [disc] * (2 if bad == 'two' else 1)

    def rows(keyword):
        assert keyword == camps.CHEST_INTERACTIONS
        if (ui.step < 2 and bad != 'stuck') or bad in ('quiet', 'delayed'):
            return []
        last = ui.step == 3
        row = SimpleNamespace(ocr_text='开启' if last and bad == 'partial' else '开启宝箱',
                              matched_keyword=WorldInteraction_24 if last and bad == 'changed' else WorldInteraction_23,
                              center=(822, 365) if last and bad == 'shift' else (809, 365))
        return [row] * (2 if last and bad == 'ambiguous' else 1)

    ui.loop.side_effect = frames
    ui._mg_move_to.side_effect = move
    ui.minimap.update.side_effect = update
    ui.interact_rows.side_effect = rows
    monkeypatch.setattr(camps, 'game_lang', lambda: 'jp' if bad == 'jp' else 'cn')
    monkeypatch.setattr(camps, '_close_plate', lambda _: False)
    monkeypatch.setattr(camps, 'enemy_bars', lambda _: [1] if bad == 'bars' and ui.step == 4 else [])
    monkeypatch.setattr(camp_chest, '_close_plate', lambda _: bad == 'close' and ui.step == 3)
    monkeypatch.setattr(camp_chest, 'enemy_bars', lambda _: [1] if bad == 'bars' and ui.step == 3 else [])
    monkeypatch.setattr(camp_chest, 'chest_indicators', markers)
    return ui, spec, reward


@pytest.mark.parametrize('pid', RETURNS)
@pytest.mark.parametrize('bad', [None, 'stays', 'quiet', 'delayed', 'one', 'frozen'])
def test_1m_chest_needs_two_fresh_rows_and_confirmed_disappearance(monkeypatch, pid, bad):
    ui, spec, _ = _session(monkeypatch, pid, bad)
    assert camps.clear_camp(ui, spec) == (DONE if bad is None else FAILED)
    assert ui.chest_count == int(bad is None)
    assert ui._mg_move_to.call_count == int(pid in (20313, 20290, 20291))
    if pid == 20307:
        ui._mg_dismount.assert_not_called()
    ui.field_fight.assert_not_called()
    ui.joystick.camera_turn.assert_called_once()
    angle, = ui.joystick.camera_turn.call_args.args
    assert 28. < abs(angle) <= 91. and (angle < 0) == (pid in (20307, 20313, 20290))
    retries = [c for c in ui.interact_until_gone.call_args_list if c.kwargs.get('taps') == 1]
    assert len(retries) == int(bad in (None, 'stays'))


@pytest.mark.parametrize('bad', [
    'plate', 'late_plate', 'rare', 'close', 'popup', 'combat', 'cliff', 'mount', 'flying', 'drift',
    'global', 'plane', 'lost', 'two', 'distance', 'up', 'partial', 'changed', 'ambiguous', 'shift', 'stuck',
])
def test_20283_on_the_first_quiet_read_never_leaves_the_ledge(monkeypatch, bad):
    ui, spec, _ = _session(monkeypatch, 20283, bad)
    assert camps.clear_camp(ui, spec) in (SKIP, FAILED)
    ui._mg_move_to.assert_not_called()
    ui.field_fight.assert_not_called()
    ui.interact_until_gone.assert_called_once_with(camps.CHEST_INTERACTIONS, wait=3., settle=.6)
    if bad in ('plate', 'cliff', 'flying', 'two', 'distance', 'up', 'stuck'):
        ui.joystick.camera_turn.assert_not_called()
    assert not ui.chest_count


def test_turned_camera_with_bars_rechecks_then_stops_at_non_chasing_kibo(monkeypatch):
    ui, spec, _ = _session(monkeypatch, 20283, 'bars')
    assert camps.clear_camp(ui, spec) == SKIP
    assert ui.step == 4
    # Group 6317 has no pursuing member. A bar exposed while facing
    # the chest is not sufficient evidence to engage on this ledge.
    ui.field_fight.assert_not_called()
    ui.joystick.camera_turn.assert_called_once()
    ui.interact_until_gone.assert_called_once_with(camps.CHEST_INTERACTIONS, wait=3., settle=.6)
    ui._mg_move_to.assert_not_called()
    assert not ui.chest_count


def test_riding_cannot_use_the_20313_yellow_background_recheck(monkeypatch):
    ui, spec, _ = _session(monkeypatch, 20313, 'riding')
    assert camps.clear_camp(ui, spec) == FAILED
    ui.joystick.camera_turn.assert_not_called()
    assert not ui.chest_count


@pytest.mark.parametrize('bad', [
    'unclear', 'riding', 'dash', 'flyup', 'satiety', 'flying', 'plate', 'rare', 'close', 'popup', 'cliff',
])
def test_20307_white_saddle_does_not_authorize_a_tap(monkeypatch, bad):
    ui, spec, _ = _session(monkeypatch, 20307, bad)
    assert not ui.is_mounted() and camp_chest._saddle_colour(ui.device.image) == 'white'
    if bad == 'unclear':
        _saddle(ui, background=True, white=129, yellow=97)
    ui.mount_dash_ready.return_value = bad == 'dash'
    ui.is_fly_up_visible.return_value = bad == 'flyup'
    ui.mount_satiety.return_value = .5 if bad == 'satiety' else None
    assert camps.clear_camp(ui, spec) in (SKIP, FAILED)
    ui._mg_dismount.assert_not_called()
    ui._mg_move_to.assert_not_called()
    ui.interact_until_gone.assert_not_called()
    ui.field_fight.assert_not_called()
    if bad in ('unclear', 'riding', 'dash', 'flyup', 'satiety', 'flying', 'plate', 'cliff'):
        ui.joystick.camera_turn.assert_not_called()
    assert not ui.chest_count


def test_20307_yellow_ground_to_the_end_is_still_on_foot(monkeypatch):
    # Riding is read off the saddle: the ground round the button may stay yellow after the turn of the camera
    ui, spec, _ = _session(monkeypatch, 20307, 'yellow')
    assert camps.clear_camp(ui, spec) == DONE
    ui._mg_dismount.assert_not_called()
    assert ui.chest_count == 1


@pytest.mark.parametrize('landed', [False, True, None])
def test_20307_real_yellow_saddle_still_needs_a_verified_dismount(monkeypatch, landed):
    ui, spec, _ = _session(monkeypatch, 20307)
    _saddle(ui, background=False, white=25, yellow=234)
    assert ui.is_mounted() and camp_chest._saddle_colour(ui.device.image) == 'yellow'
    if landed:
        ui._mg_dismount.side_effect = lambda: _saddle(ui, background=False)
    elif landed is None:
        ui._mg_dismount.side_effect = lambda: _saddle(ui, background=False, white=129, yellow=97)
    ui.interact_until_gone.side_effect = lambda *a, **k: True
    assert camps.clear_camp(ui, spec) == (DONE if landed else FAILED)
    ui._mg_dismount.assert_called_once()
    assert ui.interact_until_gone.call_count == int(landed is True)
    assert ui.chest_count == int(landed is True)
    ui._mg_move_to.assert_not_called()


def test_20281_close_plate_at_the_chest_still_stops_the_return(monkeypatch):
    ui, _, _ = _session(monkeypatch, 20283)
    spec = minigame_spec(20281)
    ui.minimap.position = (108.83, 723.38)

    def move(plane, target, **kw):
        assert plane == spec.plane and target == spec.pos and not kw['allow_fly']
        ui.minimap.position = (108.88, 724.16)
        return False

    ui._mg_move_to.side_effect = move
    monkeypatch.setattr(camps, '_close_plate', lambda _: ui._mg_move_to.called)
    assert camps.clear_camp(ui, spec) == SKIP
    ui._mg_move_to.assert_called_once()
    ui._mg_face_nearby.assert_not_called()
    ui.interact_until_gone.assert_not_called()
    ui.field_fight.assert_not_called()
    assert not ui.chest_count


def test_no_indicator_keeps_the_existing_camp_flow(monkeypatch):
    ui, spec, reward = _session(monkeypatch, 20283)
    monkeypatch.setattr(camp_chest, 'chest_indicators', lambda _: [])
    assert camp_chest.face_camp_chest(ui, spec, ui.minimap.position, reward, time.monotonic() + 10.) is None
    ui.joystick.camera_turn.assert_not_called()
    ui.interact_until_gone.assert_not_called()


def test_jp_skips_the_cn_chest_recheck(monkeypatch):
    ui, spec, _ = _session(monkeypatch, 20283, 'jp')
    ui._mg_move_to.side_effect = lambda *a, **k: False
    ui.field_special_kibo.side_effect = lambda: 'rare' if ui._mg_move_to.called else None
    recheck = Mock(side_effect=AssertionError('CN-only recheck'))
    monkeypatch.setattr(camp_chest, 'face_camp_chest', recheck)
    assert camps.clear_camp(ui, spec) in (SKIP, FAILED)
    recheck.assert_not_called()
