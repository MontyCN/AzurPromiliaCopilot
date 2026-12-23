"""Reproduce the two December 14 altar departures and the coast inside the western pad."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from tasks.explore.minigames import cage_fris as fris, cage_north, cage_pursuit as pursuit
from tasks.explore.minigames.cage_route import _floor
from tasks.explore.minigames.dulu import _flank_clearance
from tasks.map.resource.resource import bearing
from tasks.map.route.navmesh import LinkPoint
from tasks.map.route.walk import load_walk
from tasks.map.world.world import FAILED, SKIP
from tests.explore.test_cage_fris import _session
from tests.explore.test_cage_pursuit import _review

FIRST = (903.30, 1081.61)
SECOND = (904.74, 1082.48)
ALTAR_FIX = (676.77, 1096.59)


@pytest.mark.parametrize('bad', [
    None, 'wrong_start', 'direct', 'lost', 'no_gate', 'hazard', 'after', 'combat', 'no_flight',
])
def test_20398_after_teleport_checks_the_western_bank_again(monkeypatch, bad):
    ui, _, stop = _session(monkeypatch, 20398)
    ui.minimap.position = (676., 1093.) if bad == 'wrong_start' else ALTAR_FIX
    risk = [(1094.8, 1369.9)]
    assert _flank_clearance(ALTAR_FIX, cage_north.PAD, risk) < 8.
    assert _flank_clearance(ALTAR_FIX, fris.BANK, risk) > 25.
    assert _flank_clearance(fris.BANK, cage_north.PAD, risk) > 13.
    if bad == 'direct':
        stop.target = replace(stop.target, position=fris.BANK)
    if bad == 'lost':
        monkeypatch.setattr(fris, '_stable_position', lambda *args: None)
    if bad == 'no_gate':
        ui.nav_flight_clear_of_gates = lambda *args: False
    if bad == 'hazard':
        real = fris.select_targets
        monkeypatch.setattr(fris, 'select_targets', lambda *a, **k: [
            *real(*a, **k), SimpleNamespace(position=(1050., 1367.))])
    if bad == 'no_flight':
        ui._should_fly_shortcut.return_value = False
    visited = []

    def follow(via, current, threshold, height=None):
        assert via == ([ALTAR_FIX] if current.is_via else [])
        assert ui.FLY_DASH_REMAIN >= 80.
        visited.append(current.position)
        if current.is_via:
            assert current.position == fris.BANK and height == pytest.approx(177.27, abs=.05)
            ui.minimap.position = fris.BANK
            if bad == 'after':
                ui.is_field_locked_on = lambda: True
            if bad == 'combat':
                return 'combat'
        return 'arrive'

    result = fris.approach_fris(ui, stop, follow)
    if bad in ('wrong_start', 'direct', 'lost'):
        assert result is None and not visited
    elif bad:
        assert result == ('combat' if bad == 'combat' else 'stuck')
        assert visited == ([fris.BANK] if bad in ('combat', 'after') else [])
    else:
        assert result == 'arrive' and visited == [fris.BANK, cage_north.PAD]
    ui.field_fight.assert_not_called()


@pytest.mark.parametrize('bad', [
    None, 'old', 'outside', 'different', 'poor', 'late', 'frozen', 'lost', 'first_active', 'second_active',
    'third_active', 'second_drift', 'turn_drift', 'wild', 'special', 'locked', 'hp', 'gate', 'stale_height',
    'link', 'slip', 'joystick', 'unknown',
])
def test_20399_in_pad_coast_discards_first_read_and_only_allows_a_fresh_turn(monkeypatch, bad):
    states = ['quiet', 'quiet', 'quiet', 'active', 'active']
    if bad == 'old':
        states = states[:2]
    if bad == 'frozen':
        states = states[:3]
    if bad in ('wild', 'special', 'late'):
        states[1] = bad
    if bad in ('first_active', 'second_active', 'third_active'):
        states[('first_active', 'second_active', 'third_active').index(bad)] = 'active'
    ui, spec, cage = _review(monkeypatch, 20399, states)
    monkeypatch.setattr('tasks.explore.minigames.cage_route._floor', _floor)
    guard = spec.object_world_pos(spec.objects_by_tag('group01')[0])
    walk = load_walk(spec.plane)
    ui.joystick.is_down = bad == 'joystick'
    ui.nav_interrupted = lambda: ''
    ui.nav_walk = lambda _: walk
    ui.nav_height_here = lambda _: None if bad == 'stale_height' else 225.8
    ui.nav_gate_at = lambda _, p: bad == 'gate' and p == SECOND
    if bad == 'link':
        monkeypatch.setattr(walk.mesh, 'route', lambda a, b, **kw: SimpleNamespace(
            status='mesh', points=[LinkPoint(*b, 'drop')]))
    if bad == 'unknown':
        monkeypatch.setattr('tasks.explore.minigames.escort.OCR_ESCORTED.ocr_single_line', lambda _: (0, 0, 0))
    frames, update = ui.loop, ui.minimap.update

    def next_frames(**kw):
        for i, _ in enumerate(frames(**kw)):
            ui.pos = FIRST if i == 0 else SECOND
            if i == 0 and bad == 'different':
                ui.pos = (902.93, 1081.58)
            if i == 1 and bad == 'outside':
                ui.pos = (905.35, 1082.5)
            if (i == 2 and bad == 'second_drift') or (i == 3 and bad == 'turn_drift'):
                ui.pos = FIRST
            if i == 2 and bad == 'frozen':
                ui.device.image[120:280, 240:420] = 80
            if i == 1 and bad == 'hp':
                ui.hp_ratio = lambda: .91
            if i == 1 and bad == 'locked':
                ui.is_field_locked_on = lambda: True
            ui.camera = 52. if not ui.joystick.camera_turn.called else bearing(SECOND, guard)
            ui.index = i
            yield

    def read(*a, **kw):
        fix = update(*a, **kw)
        if ui.index == 1:
            if bad == 'poor':
                fix.similarity = .84
            if bad == 'lost':
                fix.local = False
            if bad == 'slip':
                fix.camera = 63.
        return fix

    ui.loop = next_frames
    ui.minimap.update = read
    result = pursuit.review_first_contact(ui, spec, cage, 140.)
    if bad is None:
        assert result == 'active'
    else:
        assert result == (SKIP if bad in ('wild', 'special') else FAILED)
    if bad in (None, 'turn_drift'):
        ui.joystick.camera_turn.assert_called_once_with(pytest.approx(126.))
    else:
        ui.joystick.camera_turn.assert_not_called()
    ui.field_fight.assert_not_called()
    ui.joystick_hold.assert_not_called()
    ui.device.click.assert_not_called()
