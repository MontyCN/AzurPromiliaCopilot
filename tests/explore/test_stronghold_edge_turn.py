"""PL20093. The barless hold can turn the camera once, and never lengthens the encounter."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from assets.base.popup.asset import GET_REWARD, POPUP_CONFIRM
from tasks.combat.enemy import EnemyBar
from tasks.explore.minigames import camp_chest, stronghold
from tasks.explore.minigames import stronghold_edge as edge
from tests.explore.test_stronghold_edge import _session

HERE = (884.89, 1118.14)
BAR = [EnemyBar(605, 250, 102, 5)]


@pytest.fixture
def plateau(monkeypatch):
    ui, _ = _session(monkeypatch, HERE, pid=20093)
    ui.now = 0.
    ui.current.camera = 84.2
    ui.current.similarity = .98
    ui.current.inlier = .66
    ui.appear.side_effect = lambda button: button == edge.MG_STRONGHOLD_TREASURE
    ui.is_hp_bar.return_value = ui.is_combo.return_value = True
    ui.hp_ratio.return_value = .9
    ui.is_field_locked_on.return_value = ui.is_auto_fighting.return_value = ui.joystick.is_down = False
    monkeypatch.setattr(camp_chest, '_saddle_colour', lambda _: 'white')
    monkeypatch.setattr(stronghold, 'progress', Mock(return_value=(0, 0)))
    monkeypatch.setattr(edge, 'time', SimpleNamespace(monotonic=lambda: ui.now))
    guard = edge._Edge(ui.nav_walk(101000), 20093)

    def frame(stamp, level, bars=()):
        ui.now = stamp
        ui.device.image[120:280, 300:490] = level
        return guard.hold(ui, bars)

    yield ui, guard, frame
    ui.device.click.assert_not_called()
    ui.joystick_hold.assert_not_called()
    ui._mg_move_to.assert_not_called()
    ui.field_attack.assert_not_called()
    ui.control_step.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()


def test_153423_stationary_pair_then_two_new_bar_views(plateau):
    ui, guard, frame = plateau
    assert frame(0., 22)
    ui.current.position = (884.88, 1118.2)
    assert frame(.68, 70)
    ui.joystick.camera_turn.assert_called_once_with(pytest.approx(-82.9, abs=1.4))
    assert guard.missing == 0.
    # Even a new bar cannot use the pre-turn view.
    assert frame(.86, 70, BAR)
    ui.current.camera = 355.
    assert frame(1.34, 138, BAR)
    assert frame(1.55, 138, BAR)
    assert not frame(1.94, 210, BAR)
    assert guard.missing is None
    assert frame(2.2, 22)
    assert frame(2.8, 70)
    ui.joystick.camera_turn.assert_called_once()


@pytest.mark.parametrize('bad', [
    'frozen', 'noise', 'one', 'late', 'late_ocr', 'no_heading', 'wrong_heading', 'displaced', 'weak',
    'weak_inlier', 'locked', 'no_combo', 'auto', 'light', 'saddle', 'low_hp', 'reward', 'no_objective',
    'bad_count', 'already_cleared', 'no_path', 'held', 'jp', 'other',
])
def test_barless_frames_cannot_relax_existing_guards(plateau, monkeypatch, bad):
    ui, guard, frame = plateau
    if bad == 'jp':
        monkeypatch.setattr(edge, 'game_lang', lambda: 'jp')
    if bad == 'other':
        guard.pid = 20094
        ui.current.position = (676.94, 1319.77)
    assert frame(0., 22)
    if bad == 'no_heading':
        ui.current.camera = None
    if bad == 'wrong_heading':
        ui.current.camera = 210.
    if bad == 'displaced':
        ui.current.position = (884.94, 1118.88)
    if bad == 'weak':
        ui.current.similarity = .8
    if bad == 'weak_inlier':
        ui.current.inlier = .44
    if bad == 'locked':
        ui.is_field_locked_on.return_value = True
    if bad == 'no_combo':
        ui.is_combo.return_value = False
    if bad == 'auto':
        ui.is_auto_fighting.return_value = True
    if bad == 'light':
        monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda _: BAR)
    if bad == 'saddle':
        monkeypatch.setattr(camp_chest, '_saddle_colour', lambda _: 'yellow')
    if bad == 'low_hp':
        ui.hp_ratio.return_value = .88
    if bad == 'reward':
        ui.appear.side_effect = lambda a: a in (GET_REWARD, edge.MG_STRONGHOLD_TREASURE)
    if bad == 'no_objective':
        ui.appear.side_effect = lambda _: False
    if bad == 'bad_count':
        stronghold.progress.return_value = None
    if bad == 'already_cleared':
        stronghold.progress.return_value = (2, 0)
    if bad == 'no_path':
        ui.nav_flight_clear_of_gates.return_value = False
    if bad == 'held':
        ui.joystick.is_down = True
    if bad == 'late_ocr':
        stronghold.progress.side_effect = lambda *a: setattr(ui, 'now', ui.now + .51) or (0, 0)
    if bad != 'one':
        value = {'frozen': 22, 'noise': 28}.get(bad, 70)
        assert frame(2.1 if bad == 'late' else .68, value)
    with pytest.raises(edge.PursuitStopped):
        frame(2.51, 135)
    ui.joystick.camera_turn.assert_not_called()


@pytest.mark.parametrize('bad', [
    'rare', 'plate', 'close', 'popup', 'mounted', 'flying', 'outside', 'lost', 'boss', 'expired', 'moved',
    'wrong_heading', 'stale', 'no_guard', 'counter', 'no_objective', 'blocked', 'late',
])
def test_new_view_cannot_bypass_plateau_or_deadline(plateau, monkeypatch, bad):
    ui, guard, frame = plateau
    assert frame(0., 22)
    assert frame(.68, 70)
    ui.joystick.camera_turn.assert_called_once()
    ui.current.camera = 350.
    assert frame(1.12, 144, BAR)
    if bad == 'rare':
        ui.field_special_kibo.return_value = ('rare',)
    if bad == 'plate':
        ui.field_kibo_plates.return_value = ['wild']
    if bad == 'close':
        monkeypatch.setattr(edge, '_close_plate', lambda _: True)
    if bad == 'popup':
        ui.appear.side_effect = lambda b: b == POPUP_CONFIRM
    if bad == 'mounted':
        ui.is_mounted.return_value = True
    if bad == 'flying':
        ui.is_flying.return_value = True
    if bad == 'outside':
        ui.current.position = (897.31, 1124.87)
    if bad == 'lost':
        ui.current.local = False
    if bad == 'boss':
        monkeypatch.setattr(edge, 'boss_hp_ratio', lambda _: .8)
    if bad == 'moved':
        ui.current.position = (884.94, 1118.88)
    if bad == 'wrong_heading':
        ui.current.camera = 150.
    if bad == 'no_objective':
        ui.appear.side_effect = lambda _: False
    if bad == 'counter':
        stronghold.progress.return_value = (1, 0)
    if bad == 'late':
        stronghold.progress.side_effect = lambda *a: setattr(ui, 'now', ui.now + .6) or (0, 0)
    if bad == 'blocked':
        ui.nav_flight_clear_of_gates.return_value = False
    with pytest.raises(edge.PursuitStopped):
        bars = [EnemyBar(605, 250, 70, 2)] if bad == 'blocked' else [] if bad == 'no_guard' else BAR
        assert frame(2.51 if bad == 'expired' else 1.65, 144 if bad == 'stale' else 205, bars)
        frame(2.6, 250, bars)
    ui.joystick.camera_turn.assert_called_once()
