"""Stationary checks at three T29 landing positions from the 02:22 and 02:36 passes."""
import math
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from assets.base.popup.asset import GET_REWARD, POPUP_CONFIRM
from tasks.combat.enemy import EnemyBar
from tasks.explore.minigames import race_fris_cone, stronghold as sh, stronghold_bank as bank
from tasks.explore.minigames import stronghold_facing as facing
from tasks.map.resource.resource import bearing
from tasks.map.route.walk import load_walk
from tasks.map.world.world import FAILED, SKIP
from tests.explore.test_stronghold_bank import _session as _bank
from tests.explore.test_stronghold_facing import _frame, _session as _plateau


@pytest.mark.parametrize('bad', [
    None, 'single', 'flat', 'low', 'second', 'different', 'behind', 'width', 'unlock', 'weak', 'hp', 'auto',
    'combo', 'plate', 'wild', 'height', 'gate', 'stale', 'shift', 'camera', 'freeze', 'reward', 'progress', 'late',
])
def test_11024_locked_flyby_across_top_boundary_can_only_return_to_observation(monkeypatch, bad):
    ui, spec, fix = _bank(monkeypatch, 11024)
    fix.position = (390.52, -131.19)
    fix.camera = 245.4
    ui.hp_ratio.return_value = 1.
    ui.is_hp_bar.return_value = ui.is_field_locked_on.return_value = True
    ui.bars = [EnemyBar(977, 75, 93, 2)]
    ui.now = .5
    monkeypatch.setattr(bank, 'time', SimpleNamespace(monotonic=lambda: ui.now))
    monkeypatch.setattr(sh, 'enemy_bars', lambda _: ui.bars)

    def frames(**kw):
        ui.device.image[120:240, 240:420] = 50
        yield
        if bad == 'single':
            return
        ui.now += 2.3 if bad == 'late' else 1.3
        fix.position = (390.52, -131.20)
        fix.camera = 245.7
        ui.bars = [EnemyBar(852, 112, 101, 2)]
        if bad != 'freeze':
            ui.device.image[120:240, 240:420] = 120
        if bad == 'flat':
            ui.bars = [EnemyBar(852, 82, 101, 2)]
        if bad == 'low':
            ui.bars = [EnemyBar(852, 201, 101, 2)]
        if bad == 'second':
            ui.bars *= 2
        if bad == 'different':
            ui.bars = [EnemyBar(852, 112, 101, 5)]
        if bad == 'behind':
            ui.bars = [EnemyBar(240, 112, 101, 2)]
        if bad == 'width':
            ui.bars = [EnemyBar(852, 112, 65, 2)]
        if bad == 'unlock':
            ui.is_field_locked_on.return_value = False
        if bad == 'weak':
            fix.inlier = .3
        if bad == 'hp':
            ui.hp_ratio.return_value = .95
        if bad == 'auto':
            ui.is_auto_fighting.return_value = True
        if bad == 'combo':
            ui.is_combo.return_value = True
        if bad == 'plate':
            ui.field_kibo_plates.return_value = [1]
        if bad == 'wild':
            ui.field_special_kibo.return_value = 'rare'
        if bad == 'height':
            ui.nav_height_here.return_value = 137.
        if bad == 'gate':
            ui.nav_gate_at.return_value = True
        if bad == 'stale':
            fix.local = False
        if bad == 'shift':
            fix.position = (390.9, -131.19)
        if bad == 'camera':
            fix.camera = 236.
        if bad == 'reward':
            ui.appear.side_effect = lambda button: button == GET_REWARD
        if bad == 'progress':
            monkeypatch.setattr(sh, 'progress', lambda *a: (1, 0))
        yield

    ui.loop.side_effect = frames
    guard = spec.object_world_pos(spec.objects_by_tag('monster')[1])
    result = bank.observe_upper_guard(ui, spec, fix.position, guard, (0, 0), 8.)
    assert result == ('watch' if bad is None else SKIP if bad in ('plate', 'wild') else FAILED)
    ui.camera_set.assert_not_called()
    ui.joystick.camera_turn.assert_not_called()
    bank.walk_pulse.assert_not_called()
    ui.field_fight.assert_not_called()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('bad', [
    None, 'one', 'post_one', 'pre_frozen', 'post_frozen', 'lost', 'weak', 'height', 'gate', 'dry', 'wall',
    'off_bank', 'wrong_state', 'bar', 'combo', 'auto', 'unlock', 'hp', 'no_hp', 'held', 'egg', 'popup', 'flight',
    'miss', 'late', 'late_check', 'stale', 'moved', 'post_hp', 'post_wild', 'plate', 'close', 'new_count', 'boss',
])
def test_11025_eastern_coast_only_turns_and_discards_the_first_two_new_views(monkeypatch, bad):
    ui, spec, fix = _bank(monkeypatch, 11025)
    fix.position = (-71.40, 557.63) if bad != 'off_bank' else (-70.57, 557.55)
    fix.camera = 357.8
    ui.hp_ratio.return_value = 1.
    ui.is_hp_bar.return_value = ui.is_field_locked_on.return_value = True
    ui.joystick.is_down = False
    ui.nav_height_here.return_value = 266.82
    ui.now = 0.
    monkeypatch.setattr(bank, 'time', SimpleNamespace(monotonic=lambda: ui.now))
    if bad == 'dry':
        monkeypatch.setattr(bank, '_bank_path', lambda *a: False)

    def frames(**kw):
        for i in range(4):
            ui.now += .55
            if (i == 1 and bad == 'one') or (i == 3 and bad == 'post_one'):
                return
            if not ((i == 1 and bad == 'pre_frozen') or (i == 3 and bad == 'post_frozen')):
                ui.device.image[120:240, 240:420] = 35 + 55 * i
            if i == 1:
                if bad == 'lost':
                    fix.local = False
                if bad == 'weak':
                    fix.inlier = .54
                if bad == 'height':
                    ui.nav_height_here.return_value = 246.
                if bad == 'gate':
                    ui.nav_gate_at.return_value = True
                if bad == 'wall':
                    ui.nav_flight_clear_of_gates.return_value = False
                if bad == 'wrong_state':
                    monkeypatch.setattr(sh, 'progress', lambda *a: (1, 0))
                if bad == 'bar':
                    monkeypatch.setattr(sh, 'enemy_bars', lambda _: [EnemyBar(400, 123, 80, 5)])
                if bad == 'combo':
                    ui.is_combo.return_value = True
                if bad == 'auto':
                    ui.is_auto_fighting.return_value = True
                if bad == 'unlock':
                    ui.is_field_locked_on.return_value = False
                if bad == 'hp':
                    ui.hp_ratio.return_value = .95
                if bad == 'no_hp':
                    ui.is_hp_bar.return_value = False
                if bad == 'held':
                    ui.joystick.is_down = True
                if bad == 'egg':
                    ui.interact_rows.return_value = [1]
                if bad == 'popup':
                    ui.appear.side_effect = lambda b: b == POPUP_CONFIRM
                if bad == 'flight':
                    ui.is_flying.return_value = True
                if bad == 'late':
                    ui.now = 20.
                if bad == 'late_check':
                    def delay(*args):
                        ui.now += 1.1
                        return 0, 0
                    monkeypatch.setattr(sh, 'progress', delay)
                if bad == 'plate':
                    ui.field_kibo_plates.return_value = [1]
                if bad == 'close':
                    monkeypatch.setattr(bank, '_close_plate', lambda _: True)
                if bad == 'boss':
                    monkeypatch.setattr(bank, 'boss_hp_ratio', lambda _: .8)
            if i == 2:
                fix.camera = 60. if bad == 'miss' else 145.
                if bad == 'stale':
                    fix.local = False
                if bad == 'moved':
                    fix.position = (-71.95, 557.71)
                if bad == 'post_hp':
                    ui.hp_ratio.return_value = .95
                if bad == 'post_wild':
                    ui.field_special_kibo.return_value = 'special'
                if bad == 'new_count':
                    monkeypatch.setattr(sh, 'progress', lambda *a: (0, 1))
            yield

    ui.loop.side_effect = frames
    guard = spec.object_world_pos(spec.objects_by_tag('monster')[1])
    result = bank.observe_upper_guard(ui, spec, fix.position, guard, (0, 0), 12.)
    assert result == ('watch' if bad is None else SKIP if bad in ('post_wild', 'plate', 'close') else FAILED)
    if bad in (None, 'post_one', 'post_frozen', 'miss', 'stale', 'moved', 'post_hp', 'post_wild', 'new_count'):
        ui.joystick.camera_turn.assert_called_once_with(pytest.approx(126.))
    else:
        ui.joystick.camera_turn.assert_not_called()
    bank.walk_pulse.assert_not_called()
    ui.field_fight.assert_not_called()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('bad', [
    None, 'drift', 'no_inner', 'conflict', 'low', 'weak', 'gate', 'near', 'wild', 'boss', 'late', 'stale',
    'no_hud', 'bar', 'angle', 'never_turned', 'timed_out', 'one_after',
])
def test_20093_centre_can_never_start_the_eastern_detour(monkeypatch, bad):
    ui, spec = _plateau(monkeypatch, 20093)
    ui.current.position = facing.CENTRE
    ui.nav_height = spec.pos[2]
    ui.nav_height_at = (885.68, 1118.08)
    ui.nav_height_here.side_effect = lambda _: ui.nav_height
    ui.device.image = np.zeros((720, 1280, 3), dtype=np.uint8)
    ui._mg_move_to = Mock(side_effect=AssertionError('never start an eastern detour'))
    ui.field_fight = Mock(side_effect=AssertionError('no live guard on these views'))
    upper = spec.object_world_pos(spec.objects_by_tag('monster')[1])
    assert facing._ground(ui, spec, facing.CENTRE, upper)
    assert 5.2 < math.dist(upper[:2], facing.CENTRE) < 5.4
    assert not facing._upper(load_walk(spec.plane).mesh, (892.3, 1120.6), 20093)
    monkeypatch.setattr(facing, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(sh, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(sh, 'time', SimpleNamespace(monotonic=lambda: ui.now))
    monkeypatch.setattr(sh, '_objectives', lambda *a: None if bad == 'no_hud' and ui.index == 2 else (0, 0))
    monkeypatch.setattr(sh, 'enemy_bars', lambda _: [])
    monkeypatch.setattr('tasks.explore.minigames.stronghold_edge.upper_arrival', lambda *a: True)
    monkeypatch.setattr(race_fris_cone, '_inner_cone', lambda *a: (
        None if bad == 'no_inner' else 150. if bad == 'conflict' else 83.))
    if bad == 'near':
        monkeypatch.setattr(facing, 'select_targets', lambda *a, **k: [SimpleNamespace(position=facing.CENTRE)])
    if bad == 'never_turned':
        ui.current.camera = 353.

    def frames(**kw):
        for i in range(3 if bad == 'one_after' else 12):
            ui.index = i
            _frame(ui, 30 + 70 * (i % 3), 353. if bad == 'never_turned' else (
                83.4 if i < 2 else bearing(facing.CENTRE, upper)))
            if i == 1:
                if bad == 'drift':
                    ui.current.position = (884.45, 1118.03)
                if bad == 'weak':
                    ui.current.inlier = .45
                if bad == 'low':
                    ui.hp_ratio.return_value = .85
                if bad == 'gate':
                    ui.nav_gate_at.return_value = True
                if bad == 'wild':
                    ui.field_special_kibo.return_value = 'special'
                if bad == 'boss':
                    monkeypatch.setattr(facing, 'boss_hp_ratio', lambda _: .9)
                if bad == 'late':
                    ui.now += 3.
                if bad == 'stale':
                    ui.current.local = False
                if bad == 'bar':
                    monkeypatch.setattr(facing, 'enemy_bars', lambda _: [EnemyBar(412, 270, 102, 4)])
                if bad == 'angle':
                    ui.current.camera = 150.
            if i == 2 and bad == 'timed_out':
                ui.now += 5.
            yield

    ui.loop.side_effect = frames
    assert sh.clear_stronghold(ui, spec) == (SKIP if bad == 'wild' else FAILED)
    if bad in (None, 'no_hud', 'timed_out', 'one_after'):
        ui.joystick.camera_turn.assert_called_once_with(pytest.approx(-86.3, abs=1.4))
    else:
        ui.joystick.camera_turn.assert_not_called()
    ui._mg_move_to.assert_not_called()
    ui.device.click.assert_not_called()
