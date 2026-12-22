"""Reproduce the two Fris stops, keeping the real terrain and the ordinary story handoff."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from tasks.explore.minigames import dulu_fris_entry as entry, escort
from tasks.explore.minigames.data import minigame_spec
from tasks.map.route.walk import load_walk
from tasks.map.world.world import FAILED

STOP = {20111: (848.45, 1296.4), 20112: (4.38, 1232.49)}
AFTER = {20111: (848.58, 1296.91), 20112: (5.17, 1232.67)}


def _session(monkeypatch, pid, bad=None):
    ui = Mock()
    spec = minigame_spec(pid)
    ui._has_nav_context.return_value = ui._mg_move_to.return_value = True
    ui.is_mounted.return_value = ui.is_flying.return_value = ui.is_field_locked_on.return_value = False
    ui.is_auto_fighting.return_value = ui.is_combo.return_value = ui._mg_is_challenge_hud.return_value = False
    ui.is_field_combat.side_effect = lambda: ui.i == 2 and bad == 'combat'
    ui.joystick.is_down = bad == 'stick'
    ui.is_hp_bar.return_value = True
    ui.hp_ratio.side_effect = lambda: .75 if bad == 'hp' and ui.i == 2 else 1.
    ui.field_special_kibo.side_effect = lambda: 'special' if bad == 'special' and ui.i == 2 else None
    ui.field_kibo_plates.side_effect = lambda: [1] if bad == 'wild' and ui.i == 4 else []
    ui.nav_walk.side_effect = load_walk
    ui.nav_height_here.return_value = 182. if bad == 'layer' else 172.16 if pid == 20111 else 244.13
    ui.nav_gate_at.return_value = bad == 'gate'
    ui.nav_flight_clear_of_gates.return_value = bad != 'wall'
    ui.minimap.position = entry._COAST if pid == 20111 else STOP[pid]
    ui.is_in_main.side_effect = lambda: ui.i < 5 or bad == 'swallowed'
    ui.i, ui.now = 0, 0.
    pulse = Mock()
    monkeypatch.setattr(escort, 'pen_flank', lambda *_: None)
    monkeypatch.setattr(escort, '_start_herd', Mock(return_value=False))
    # The measured entry alone. Going round to the row has its own tests (test_minigame_prompt).
    monkeypatch.setattr(escort, '_talk_round', lambda *a: False)
    monkeypatch.setattr(entry, 'time', SimpleNamespace(monotonic=lambda: ui.now))
    monkeypatch.setattr(entry, '_saddle_colour', lambda _: 'red' if bad == 'saddle' else 'white')
    monkeypatch.setattr(entry, 'walk_pulse', pulse)
    monkeypatch.setattr(entry, '_inner_cone',
                        lambda *args: None if bad in ('inner', 'inner_full') else 42. if bad == 'off_heading'
                        else 35. if pid == 20111 else 344.)

    def frames(skip_first, **kw):
        assert not skip_first
        for i in (range(5, 7) if ui.device.click.called else range(5)):
            ui.i = i
            ui.now += .55
            if i == 0 and pid == 20112:
                continue
            ui.device.image = np.full((720, 1280, 3), 28, np.uint8)
            ui.device.image[120:280, 240:420] = 45 if bad == 'frozen' else 40*i
            yield

    def fix(image, rotation):
        assert rotation
        turned = pulse.called and bad != 'did_not_move'
        pos = AFTER[pid] if turned and bad != 'turned_in_place' else STOP[pid]
        if ui.i == 0:
            pos = entry._COAST
        if bad == 'drift' and ui.i == 2:
            pos = pos[0]+.5, pos[1]
        if bad == 'passed' and turned:
            pos = pos[0]+1.5, pos[1]
        heading = 226. if pid == 20111 else 304.
        if turned and bad != 'old_heading':
            heading = 14. if pid == 20111 else 76.
        return SimpleNamespace(
            local=bad != 'global', plane=100000 if bad == 'wrong_plane' else spec.plane, position=pos,
            # 'inner': no inner rings and a full cone off the heading; 'inner_full': the full cone agrees (12-19 21:45)
            camera=211. if bad == 'camera' else 52. if bad == 'inner' and pid == 20111
            else 42. if bad == 'off_heading'
            else 35. if pid == 20111 else 125. if ui.i % 2 else 345.,
            rotation=None if bad in ('rotation', 'rotation_rows') else heading, similarity=.98,
            inlier=.35 if bad == 'weak' else .53)

    def rows(image):
        if not pulse.called and ui.i != 0 and bad != 'rotation_rows':
            return []
        if bad == 'stale':
            ui.now += .7
        if bad == 'missing' or bad == 'single' and ui.i == 4:
            return []
        row = SimpleNamespace(ocr_text='对话记录' if bad == 'wrong' else '对话', button=f'row{ui.i}',
                              score=.7 if bad == 'confidence' else 1., center=(822 if bad == 'shift' else 809, 364))
        return [row, row] if bad == 'multiple' else [row]

    ui.loop.side_effect = frames
    ui.appear.side_effect = lambda button, **kw: (
        (ui.i == 2 and bad == 'popup' and button == entry.POPUP_CONFIRM)
        or (ui.i >= 5 and bad not in ('swallowed', 'other_overlay') and button == entry.STORY_AUTO))
    ui.minimap.update.side_effect = fix
    monkeypatch.setattr(entry.OCR_GUAGUA_ROWS, 'detect_and_ocr', rows)
    return ui, spec, pulse


@pytest.mark.parametrize('pid', [20111, 20112])
@pytest.mark.parametrize('bad', [
    None, 'global', 'weak', 'wrong_plane', 'camera', 'inner', 'rotation', 'drift', 'layer', 'gate', 'wall',
    'frozen', 'stick', 'special', 'popup', 'saddle', 'hp', 'combat', 'wild', 'passed', 'did_not_move',
    'old_heading', 'single', 'missing', 'wrong', 'multiple', 'confidence', 'stale', 'shift', 'swallowed',
    'other_overlay', 'turned_in_place',
])
def test_one_turn_then_two_fresh_rows_and_a_real_transition(monkeypatch, pid, bad):
    ui, spec, pulse = _session(monkeypatch, pid, bad)
    assert escort.dulu_herding(ui, spec) == FAILED
    # 'rotation': without the arrow the turn back goes on the lane check and the row still has to appear (12-19 run 28)
    # 'old_heading': the facing is only logged, the exact row decides (12-20 13:55:59 20111)
    # 'turned_in_place': the pull only turned the character to face Guagua (12-20 14:23:04 20111)
    if bad in (None, 'swallowed', 'other_overlay', 'rotation', 'old_heading', 'turned_in_place'):
        # The fleeting row on frame 0 before the 1.86 m coast cannot be clicked.
        ui.device.click.assert_called_once_with('row4')
    else:
        ui.device.click.assert_not_called()
    if bad in (None, 'swallowed', 'other_overlay', 'wild', 'passed', 'did_not_move', 'old_heading',
               'turned_in_place', 'single', 'missing', 'stale', 'rotation') or (
                   pid == 20112 and bad in ('wrong', 'multiple', 'confidence', 'shift')):
        # Without the recorded facing the turn back step is 60 percent (12-20 07:22:04 20112)
        full = 110 if pid == 20111 else 190
        pulse.assert_called_once_with(ui.device, pytest.approx(-17.5 if pid == 20111 else 95., abs=2.),
                                      round(full * .6) if bad == 'rotation' else full)
    else:
        pulse.assert_not_called()
    if bad in (None, 'rotation', 'old_heading', 'turned_in_place'):
        escort._start_herd.assert_called_once_with(ui, spec, 3)
    else:
        escort._start_herd.assert_not_called()
    ui._mg_trigger_prompt.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()
    ui.field_fight.assert_not_called()


@pytest.mark.parametrize('pid,previous', [(20111, (850.16, 1298.86)), (20112, (6.86, 1233.32))])
@pytest.mark.parametrize('case', ['old', 'other', 'jp', 'no_context', 'changed'])
def test_keep_the_0830_and_0831_entries_and_reject_a_changed_course(monkeypatch, pid, previous, case):
    ui, spec, pulse = _session(monkeypatch, pid)
    if case == 'old':
        ui.minimap.position = previous
    if case == 'jp':
        monkeypatch.setattr(entry, 'game_lang', lambda: 'jp')
    if case == 'other':
        spec = minigame_spec(12040)
    if case == 'no_context':
        ui._has_nav_context.return_value = False
    if case == 'changed':
        spec = replace(spec, objects=spec.objects[1:])
    result = entry.fris_dialogue(ui, spec)
    if case == 'old' and result is not None:
        # The old arrivals 1.8-2.6 m off now settle on the stop (dulu_settle) and take the entry from there
        ui._mg_move_to.assert_called()
        return
    assert result is (False if case == 'changed' else None)
    pulse.assert_not_called()
    ui.device.click.assert_not_called()


def test_20111_row_at_the_stop_without_the_arrow_is_clicked(monkeypatch):
    # 12-19 09:34:51-55 20111: at the coast by Guagua the minimap arrow gave no rotation on any frame while the
    # exact 对话 row stood at (809, 365); the entry failed on the missing rotation
    ui, spec, pulse = _session(monkeypatch, 20111, 'rotation_rows')
    escort.dulu_herding(ui, spec)
    assert ui.device.click.called
    pulse.assert_not_called()


def test_20111_settles_on_the_stop_when_the_npc_walk_ended_short(monkeypatch):
    # 12-19 20:47:04 20111 (run 24): the walk to Guagua stopped at (848.48, 1299.72), 2 m off the stop
    from tasks.explore.minigames import dulu_settle

    spec = minigame_spec(20111)
    stop = entry._STOPS[20111][1]
    calls = []
    monkeypatch.setattr(dulu_settle, 'settle_at_stop',
                        lambda ui, spec_, stop_, **kw: calls.append((stop_, kw['heading'])) or None)
    ui = SimpleNamespace(minimap=SimpleNamespace(position=(848.48, 1299.72)), _has_nav_context=lambda: True)
    monkeypatch.setattr(entry, 'game_lang', lambda: 'cn')
    # Not settled: the usual entry stays
    assert entry.fris_dialogue(ui, spec) is None
    assert calls == [(stop, entry._STOPS[20111][3])]
    # Far away: no settling at all
    calls.clear()
    ui.minimap.position = (860., 1310.)
    assert entry.fris_dialogue(ui, spec) is None and not calls


def test_20111_full_cone_counts_when_the_inner_rings_give_nothing(monkeypatch):
    # 12-19 21:45:34-38 20111: inner rings unreadable, full cone 38.6 for the expected 35: the entry goes on
    ui, spec, pulse = _session(monkeypatch, 20111, 'inner_full')
    escort.dulu_herding(ui, spec)
    ui.device.click.assert_called_once_with('row4')


def test_20111_turns_to_the_heading_when_only_the_camera_is_off(monkeypatch):
    # 12-20 05:26:35-39 20111: on the coast, everything right but the camera at 42 for the expected 35
    ui, spec, pulse = _session(monkeypatch, 20111, 'off_heading')
    escort.dulu_herding(ui, spec)
    assert [c.args[0] for c in ui.camera_set.call_args_list][-2:] == [35., 35.]
