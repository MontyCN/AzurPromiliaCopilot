"""PL20396 at 08:05:20: two fresh investigation rows appeared during the settling interval."""
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from tasks.explore.minigames import runner, scarecrow
from tasks.explore.minigames import scarecrow_entry as entry
from tasks.explore.minigames.data import minigame_spec
from tasks.map.route.walk import load_walk
from tasks.map.world.world import FAILED, SKIP


@pytest.fixture
def arrival(monkeypatch):
    ui = Mock()
    spec = minigame_spec(20396)
    dummy = spec.object_world_pos(spec.objects_by_tag('dummy')[0])
    ui.is_in_main.return_value = ui._has_nav_context.return_value = ui.is_hp_bar.return_value = True
    ui.hp_ratio.return_value = 1.
    ui.appear.return_value = ui.is_flying.return_value = ui.is_mounted.return_value = False
    ui.is_field_combat.return_value = ui.is_auto_fighting.return_value = ui.is_combo.return_value = False
    ui.is_field_locked_on.return_value = False
    ui.field_kibo_plates.return_value = []
    ui.field_special_kibo.return_value = None
    ui._mg_move_to.return_value = True
    ui.nav_walk.side_effect = load_walk
    ui.nav_height_here.return_value = 221.
    ui.nav_gate_at.return_value = False
    ui.nav_flight_clear_of_gates.return_value = True
    ui.minimap.position = entry.NORTHWEST
    fix = SimpleNamespace(plane=101000, position=entry.NORTHWEST, local=True, similarity=.98, inlier=.62,
                          rotation=164., camera=353.)
    ui.minimap.update.return_value = fix
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    ui.tick = 0
    ui.now = 0.
    monkeypatch.setattr(entry, 'time', SimpleNamespace(monotonic=lambda: ui.now))
    for mod in (scarecrow, entry):
        monkeypatch.setattr(mod, 'game_lang', lambda: 'cn')
        monkeypatch.setattr(mod, 'enemy_bars', lambda _: [])
    monkeypatch.setattr(entry, '_close_plate', lambda _: False)
    monkeypatch.setattr(scarecrow, '_wave_bars', lambda _: [])
    # Who the plates belong to, and going round the post: test_scarecrow_plate, test_minigame_prompt
    monkeypatch.setattr(scarecrow, '_plates', lambda ui, spec: [])
    monkeypatch.setattr('tasks.explore.minigames.prompt.open_prompt', lambda *a, **kw: False)
    monkeypatch.setattr(entry, 'walk_pulse', Mock())
    yield ui, spec, dummy, fix
    ui.field_fight.assert_not_called()
    ui.control_step.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()
    ui._mg_settle.assert_not_called()
    ui.camera_set.assert_not_called()


def _play(ui, fix, monkeypatch, event):
    def frames(**kw):
        assert not kw['skip_first']
        for i in range(2, 4) if not ui.tick else range(4, 9):
            ui.tick = i
            ui.now = float(i)
            ui.device.image = ui.device.image.copy()
            ui.device.image[120:180, 400:490] = (6 if event == 'frozen' and i == 7 else i) * 25
            if i == 4:
                if event == 'pre_wild':
                    ui.field_kibo_plates.return_value = [1]
                if event == 'pre_special':
                    ui.field_special_kibo.return_value = (1, 2)
                if event == 'pre_bar':
                    monkeypatch.setattr(scarecrow, '_wave_bars', lambda _: [1])
                if event == 'pre_close':
                    monkeypatch.setattr(entry, '_close_plate', lambda _: True)
                if event == 'pre_only':
                    ui.is_combo.return_value = True
            if i == 6:
                fix.position, fix.camera, fix.rotation = (592.22, 727.41), 352., 143.
            if i == 7:
                fix.position, fix.camera = (592.20, 727.43), 353.7
                if event == 'gap':
                    ui.now += 1.
                if event == 'wild':
                    ui.field_kibo_plates.return_value = [1]
                if event == 'special':
                    ui.field_special_kibo.return_value = (2, 3)
                if event == 'close':
                    monkeypatch.setattr(entry, '_close_plate', lambda _: True)
                if event == 'no_main':
                    ui.is_in_main.return_value = False
                if event == 'bar':
                    monkeypatch.setattr(entry, 'enemy_bars', lambda _: [1])
                if event == 'boss':
                    monkeypatch.setattr(entry, 'boss_hp_ratio', lambda _: .6)
                if event == 'auto':
                    ui.is_auto_fighting.return_value = True
                if event == 'locked':
                    ui.is_field_locked_on.return_value = True
                if event == 'low_hp':
                    ui.hp_ratio.return_value = .1
                if event == 'flying':
                    ui.is_flying.return_value = True
                if event == 'popup':
                    ui.appear.return_value = True
                if event == 'gate':
                    ui.nav_flight_clear_of_gates.return_value = False
                if event == 'lost':
                    fix.local = False
                if event == 'plane':
                    fix.plane = 100000
                if event == 'heading':
                    fix.rotation = 164.
                if event == 'camera':
                    fix.camera = 120.
                if event == 'drift':
                    fix.position = (591.62, 726.60)
                if event == 'layer':
                    ui.nav_height_here.return_value = 215.
                if event == 'untracked':
                    ui.nav_height_here.return_value = None
                if event == 'active':
                    monkeypatch.setattr(scarecrow, '_active', lambda _: True)
            if i == 8:
                fix.position = (591.62, 726.60)
            ui.device.click.assert_not_called()
            yield

    def rows(image):
        if ui.tick not in (6, 7):
            return []
        row = SimpleNamespace(ocr_text='调查', center=(816-ui.tick, 364), score=.99995, button=f'row{ui.tick}')
        if ui.tick == 7:
            if event == 'late':
                ui.now += .51
            if event == 'replaced':
                ui.device.image = image.copy()
            if event == 'single':
                return []
            if event == 'duplicate':
                return [row, row]
            if event == 'ambiguous':
                return [row, SimpleNamespace(ocr_text='确认')]
            if event == 'weak':
                row.score = .72
            if event == 'offset':
                row.center = (810, 390)
            if event == 'text':
                row.ocr_text = '调查机关'
            if event == 'other':
                row.ocr_text = '按压'
        return [row]

    ui.loop.side_effect = frames
    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', rows)


@pytest.mark.parametrize('bad', [
    'pre_wild', 'pre_special', 'pre_close', 'pre_bar', 'pre_only', 'wild', 'special', 'close', 'bar',
    'boss', 'auto', 'locked', 'low_hp', 'popup', 'gate', 'flying', 'no_main', 'lost', 'plane', 'heading', 'camera',
    'drift', 'layer', 'untracked', 'active', 'single', 'duplicate', 'ambiguous', 'weak', 'text', 'other', 'offset',
    'late', 'gap', 'frozen', 'replaced', None,
])
def test_20396_only_the_current_verified_investigation_button_is_allowed(arrival, monkeypatch, bad):
    ui, spec, dummy, fix = arrival
    _play(ui, fix, monkeypatch, bad)
    protected = bad in ('pre_special', 'special')
    expected = 'triggered' if bad is None else SKIP if protected else FAILED
    assert scarecrow._start(ui, spec, dummy) == expected
    if bad is None or protected:
        ui._mg_face_nearby.assert_not_called()
    else:
        # 20396 12:06: a refused northwest check falls back to the ordinary turn instead of ending the challenge
        assert ui._mg_face_nearby.call_count <= 2
    if bad and bad.startswith('pre_'):
        entry.walk_pulse.assert_not_called()
    else:
        entry.walk_pulse.assert_called_once()
        assert entry.walk_pulse.call_args.args[2] == 95
    if bad is None:
        ui.device.click.assert_called_once_with('row7')
    else:
        ui.device.click.assert_not_called()


@pytest.mark.parametrize('case', ['other', 'jp', 'other_side', 'wrong_dummy', 'no_nav', 'water', 'detour'])
def test_20396_entry_does_not_move_in_an_unknown_scene(arrival, monkeypatch, case):
    ui, spec, dummy, fix = arrival
    if case == 'other':
        spec = minigame_spec(20355)
    if case == 'jp':
        monkeypatch.setattr(entry, 'game_lang', lambda: 'jp')
    if case == 'other_side':
        fix.position = (591.42, 726.)
    if case == 'wrong_dummy':
        dummy = spec.pos
    if case == 'no_nav':
        ui._has_nav_context.return_value = False
    if case == 'water':
        monkeypatch.setattr(load_walk(spec.plane), 'line', lambda *a: SimpleNamespace(water=True))
    if case == 'detour':
        monkeypatch.setattr(load_walk(spec.plane).mesh, 'route', lambda *a, **k: SimpleNamespace(status='no_route'))
    expected = FAILED if case in ('no_nav', 'water', 'detour') else None
    assert entry.face_and_verify(ui, spec, dummy, fix.position) == expected
    entry.walk_pulse.assert_not_called()
    ui.device.click.assert_not_called()


def test_20396_already_visible_pair_skips_the_turn(arrival, monkeypatch):
    ui, spec, dummy, _ = arrival
    ui.loop.side_effect = lambda **kw: range(2)
    monkeypatch.setattr(runner, 'find_safe_interact_row', lambda *a, **k: ('调查', 'original'))
    assert scarecrow._start(ui, spec, dummy) == 'triggered'
    ui.device.click.assert_called_once_with('original')
    ui._mg_face_nearby.assert_not_called()
    entry.walk_pulse.assert_not_called()


@pytest.mark.parametrize('bad', [
    None, 'empty', 'one', 'moved', 'yaw', 'approach', 'frozen', 'enemy', 'behind', 'wild', 'health', 'post_gate',
])
def test_20396_western_overshoot_only_turns_once_and_needs_fresh_rows(arrival, monkeypatch, bad):
    ui, spec, dummy, fix = arrival
    ui.minimap.position = fix.position = entry.WEST
    fix.rotation, fix.camera = (56. if bad == 'yaw' else 1.), 354.
    if bad == 'approach':
        ui.nav_flight_clear_of_gates.return_value = False

    def frames(**kw):
        for i in range(1, 6):
            ui.tick = i
            ui.now += .55
            ui.device.image = ui.device.image.copy()
            ui.device.image[120:180, 400:490] = 0 if bad == 'frozen' else i*35
            if entry.walk_pulse.called:
                fix.position = (592.55, 726.91) if bad == 'moved' else (591.76, 726.67)
                fix.rotation = 2. if bad == 'behind' else 104.
                if bad == 'wild':
                    ui.field_kibo_plates.return_value = ['wild']
                if bad == 'enemy':
                    monkeypatch.setattr(entry, 'enemy_bars', lambda _: [1])
                if bad == 'health':
                    ui.hp_ratio.return_value = .82
                if bad == 'post_gate':
                    ui.nav_gate_at.return_value = True
            yield

    def rows(_):
        if not entry.walk_pulse.called or bad == 'empty' or bad == 'one' and ui.tick != 3:
            return []
        return [SimpleNamespace(ocr_text='调查', score=.99, center=(809,364), button='investigate')]

    ui.loop.side_effect = frames
    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', rows)
    result = entry.face_and_verify(ui, spec, dummy, fix.position)
    assert result == ('triggered' if bad is None else SKIP if bad == 'wild' else FAILED)
    assert entry.walk_pulse.call_count == int(bad not in ('yaw', 'approach', 'frozen'))
    assert ui.device.click.call_count == int(bad is None)
