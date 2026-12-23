"""A highlighted 3/3 may hold the solver, never award a clear or authorize input."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tasks.combat.enemy import EnemyBar
from tasks.kibo.plate import KiboPlate
from tasks.explore.minigames import stronghold
from tasks.explore.minigames import stronghold_glow as glow
from tasks.map.world.world import FAILED, SKIP
from tests.explore.test_stronghold import _scene


def _paint(ui, i, mode):
    a = ui.device.image
    a.fill(0)
    a[120:280, 240:420] = (i * 43) % 255
    if mode == 'gold':
        a[253:274, 35:207] = (170, 150, 86)
        a[253:274, 35:44] = (181, 206, 141)
        a[253:274, 54:157:4] = (181, 206, 141)
        a[253:274, 170:172] = (181, 206, 141)
    elif mode == 'green':
        a[254:273, 35:53] = (12, 168, 96)
    ui.frame = i


def _visit(monkeypatch, pid):
    ui, spec, fix, _ = _scene(monkeypatch, pid)
    ui.is_auto_fighting.return_value = ui.is_field_locked_on.return_value = False
    ui.is_flying.return_value = ui.is_mounted.return_value = False
    ui.nav_gate_at.return_value = False
    ui.nav_flight_clear_of_gates.return_value = True
    ui.match_white.return_value = False
    fix.position = (-39.60, 1191.9) if pid == 20090 else (680.99, -58.48)
    clock = SimpleNamespace(now=0.)
    for mod in (glow, stronghold):
        monkeypatch.setattr(mod, 'time', SimpleNamespace(monotonic=lambda: clock.now))
        monkeypatch.setattr(mod, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(glow, '_close_plate', lambda _: False)
    monkeypatch.setattr(stronghold, '_reenter', Mock(side_effect=AssertionError))
    monkeypatch.setattr(stronghold, '_claim', Mock(return_value=FAILED))
    return ui, spec, fix, clock


def _quiet(ui):
    ui.field_fight.assert_not_called()
    ui._mg_move_to.assert_not_called()
    ui.camera_set.assert_not_called()
    ui.device.click.assert_not_called()
    ui.handle_world_dead.assert_not_called()
    stronghold._reenter.assert_not_called()


@pytest.mark.parametrize('bad', [
    'no_title', 'no_treasure', 'unreadable', 'incomplete', 'found', 'tick', 'blank', 'solid', 'no_count',
    'no_text', 'no_mark', 'other', 'jp', None,
])
def test_20090_raw_pair_preserves_strict_progress_without_a_second_ocr(monkeypatch, bad):
    ui, spec, _, _ = _visit(monkeypatch, 20091 if bad == 'other' else 20090)
    _paint(ui, 1, 'gold')
    image = ui.device.image
    if bad == 'jp':
        monkeypatch.setattr(glow, 'game_lang', lambda: 'jp')
    if bad == 'no_title':
        default = ui.appear.side_effect
        ui.appear.side_effect = lambda b, **kw: b != stronghold.MG_SUBMAP_CHALLENGE_CHECK and default(b, **kw)
    if bad == 'no_treasure':
        ui.appear.side_effect = lambda b, **kw: b != stronghold.MG_STRONGHOLD_TREASURE
    if bad == 'blank':
        image.fill(0)
    if bad == 'solid':
        image[253:274, 35:207] = (176, 150, 97)
    if bad == 'no_count':
        image[253:274, 164:207] = 0
    if bad == 'no_text':
        image[253:274, 54:157] = 0
    if bad == 'no_mark':
        image[253:274, 35:53] = 0
    if bad == 'tick':
        image[282:301, 35:53] = (12, 168, 96)
    groups = Mock(return_value={'unreadable': 'Q/3', 'incomplete': '2/3'}.get(bad, '313'))
    treasure = Mock(return_value='1/1' if bad == 'found' else '0/1')
    monkeypatch.setattr(stronghold.OCR_STRONGHOLD_GROUPS, 'ocr_single_line', groups)
    monkeypatch.setattr(stronghold.OCR_STRONGHOLD_TREASURE, 'ocr_single_line', treasure)
    raw = []
    state = stronghold.progress(ui, 3, spec, raw)
    decision = glow.GlowWait().observe(ui, spec, state, 20., raw=tuple(raw))
    assert state == ((2, 0) if bad == 'incomplete' else None)
    # PL20094 12-19 06:47: the heading is not required, its absence reads like the full HUD
    assert decision == ('waiting' if bad in (None, 'no_title') else None)
    assert groups.call_count == treasure.call_count == int(bad != 'no_treasure')
    if bad in (None, 'no_title'):
        assert raw == [3, 0] and not stronghold._checked(image, 263)
    _quiet(ui)


@pytest.mark.parametrize('pid', [20090, 20322])
@pytest.mark.parametrize('event', [
    'short', 'frozen', 'lost', 'wrong_plane', 'drift', 'stale', 'gate', 'wall', 'flight', 'mount', 'popup',
    'boss', 'wild', 'special', 'close', 'regression', 'title', 'expired', 'slow_pair', 'timeout', 'still_gold',
    'one_green', 'two_green', 'quiet', 'renewed',
])
def test_main_loop_cannot_act_while_waiting_for_real_green(monkeypatch, pid, event):
    ui, spec, fix, clock = _visit(monkeypatch, pid)
    groups = Mock(side_effect=lambda _: '2/3' if event == 'regression' and ui.frame == 3 else '313')
    monkeypatch.setattr(stronghold.OCR_STRONGHOLD_GROUPS, 'ocr_single_line', groups)
    ui.is_combo.side_effect = lambda: ui.frame in (1, 2) or (event == 'renewed' and ui.frame == 5)

    def frames(**kw):
        assert kw['timeout'] == 220.
        n = {'short': 1, 'one_green': 3, 'two_green': 4}.get(event, 5)
        for i in range(1, n + 1):
            clock.now = float(i)
            _paint(ui, i, 'gold' if i < 3 or event in ('still_gold', 'timeout') else 'green')
            if i == 2 and event == 'frozen':
                _paint(ui, 1, 'gold')
            if i == 2 and event == 'slow_pair':
                clock.now = 4.1
            if i == 3:
                if event == 'lost':
                    fix.position = None
                if event == 'wrong_plane':
                    fix.plane = 100000
                if event == 'drift':
                    fix.position = fix.position[0] + 3.2, fix.position[1]
                if event == 'stale':
                    fix.local = False
                if event == 'gate':
                    ui.nav_gate_at.return_value = True
                if event == 'wall':
                    ui.nav_flight_clear_of_gates.return_value = False
                if event == 'flight':
                    ui.is_flying.return_value = True
                if event == 'mount':
                    ui.is_mounted.return_value = True
                if event == 'popup':
                    ui.appear.side_effect = lambda *a, **k: True
                if event == 'boss':
                    monkeypatch.setattr(glow, 'boss_hp_ratio', lambda _: .1)
                if event == 'wild':
                    ui.field_kibo_plates.return_value = [KiboPlate((700, 200), .8)]
                if event == 'special':
                    ui.field_special_kibo.return_value = 'rare'
                if event == 'close':
                    monkeypatch.setattr(glow, '_close_plate', lambda _: True)
                if event == 'title':
                    ui.appear.side_effect = lambda b, **kw: b != stronghold.MG_SUBMAP_CHALLENGE_CHECK
                if event == 'expired':
                    clock.now = 220.
                if event == 'timeout':
                    clock.now = 9.
            stronghold._claim.assert_not_called()
            yield

    ui.loop.side_effect = frames
    result = stronghold.clear_stronghold(ui, spec)
    assert result == (SKIP if event in ('wild', 'special', 'close') else FAILED)
    assert stronghold._claim.call_count == int(event == 'quiet')
    _quiet(ui)


@pytest.mark.parametrize('event', ['lock', 'bar', 'combo', 'auto', 'clear'])
def test_even_a_green_three_of_three_cannot_walk_during_contact(monkeypatch, event):
    ui, spec, _, clock = _visit(monkeypatch, 20090)
    if event == 'lock':
        ui.is_field_locked_on.return_value = True
    if event == 'bar':
        monkeypatch.setattr(stronghold, 'enemy_bars', lambda _: [EnemyBar(625, 347, 27, 5)])
    if event == 'combo':
        ui.is_combo.return_value = True
    if event == 'auto':
        ui.is_auto_fighting.return_value = True

    def frames(**kw):
        for i in range(1, 6):
            clock.now = i
            _paint(ui, i, 'green')
            yield

    ui.loop.side_effect = frames
    assert stronghold.clear_stronghold(ui, spec) == FAILED
    assert stronghold._claim.call_count == int(event == 'clear')
    _quiet(ui)


def test_prior_misses_do_not_start_a_walk_on_the_first_glowing_frame(monkeypatch):
    ui, spec, _, clock = _visit(monkeypatch, 20090)

    def frames(**kw):
        for i, clock.now in enumerate((0., 2., 4., 6., 7., 8.)):
            _paint(ui, i, 'gold' if i >= 3 else 'blank')
            yield

    ui.loop.side_effect = frames
    monkeypatch.setattr(stronghold.OCR_STRONGHOLD_GROUPS, 'ocr_single_line', lambda _: '313' if ui.frame >= 3 else '')
    assert stronghold.clear_stronghold(ui, spec) == FAILED
    assert ui.frame == 5
    stronghold._claim.assert_not_called()
    _quiet(ui)
