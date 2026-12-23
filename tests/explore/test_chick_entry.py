"""T05: turn to the chick for the row, keep the click guard to the course, wait out a live course."""
import collections
import math
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from alasio.base.exception import GameTooManyClickError

from module.device.device import StuckAndClickMixin
from tasks.explore.minigames import camps, chick, chick_entry
from tasks.explore.minigames.data import minigame_spec
from tasks.map.control.waypoint import GotoController
from tasks.map.resource.resource import angle_diff, bearing
from tasks.map.world.world import FAILED

# Recorded arrival fixes and cameras, all 1.1-2.3 m from the chick with no 奇波变身 row.
ARRIVALS = {
    20011: ((81.5, 711.71), 58.),
    10104: ((552.57, -273.28), 144.),
    20010: ((672.64, 515.31), 231.),
    10101: ((-364.7, -351.94), 235.),
}
ROW = SimpleNamespace(center=(825, 365), button='奇波变身')


def _entry(pid, bad=None, needs='camera'):
    spec = minigame_spec(pid)
    chicken = spec.objects_by_tag('qb')[0]
    position, camera = ARRIVALS[pid]
    if bad == 'far':
        position = (position[0] + 4., position[1])
    ui = MagicMock()
    ui.is_in_main.return_value = True
    ui.appear.side_effect = lambda button: bad == 'popup'
    ui.is_field_combat.return_value = False
    ui._mg_is_challenge_hud.return_value = False
    for name in ('is_mounted', 'is_flying', 'is_auto_fighting', 'is_combo'):
        getattr(ui, name).return_value = False
    pulses = []
    view = {'camera': camera}
    frame = 0

    def update(*a, **kw):
        nonlocal frame
        frame += 1
        shift = .5 * (frame % 2) if bad == 'moving' else 0.
        return SimpleNamespace(position=(position[0] + shift, position[1]), camera=view['camera'],
                               plane=spec.plane, local=bad != 'global', similarity=.97, inlier=.6)

    def turn(aim, **kw):
        view['camera'] = aim
        return True

    def rows(*a):
        if bad == 'no_row':
            return []
        return [ROW] if (pulses if needs == 'step' else ui.camera_set.called) else []

    ui.minimap.update.side_effect = update
    ui.camera_set.side_effect = turn
    ui.loop.side_effect = lambda **kw: range(4)
    ui.interact_rows.side_effect = rows
    return ui, spec, chicken, pulses


@pytest.fixture
def quiet(monkeypatch):
    monkeypatch.setattr(camps, '_protected', lambda ui: False)
    monkeypatch.setattr(camps, '_close_plate', lambda image: False)
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda image: [])


def test_recorded_arrivals_had_the_chick_off_the_camera():
    for pid, (position, camera) in ARRIVALS.items():
        spec = minigame_spec(pid)
        bird = spec.object_world_pos(spec.objects_by_tag('qb')[0])
        assert abs(angle_diff(bearing(position, bird), camera)) > 45.
        assert 1. <= math.dist(position, bird[:2]) <= 2.5


@pytest.mark.parametrize('needs', ['camera', 'step'])
@pytest.mark.parametrize('pid', sorted(ARRIVALS))
def test_turn_to_the_chick_from_the_recorded_arrival(monkeypatch, quiet, pid, needs):
    ui, spec, chicken, pulses = _entry(pid, needs=needs)
    monkeypatch.setattr(chick_entry, 'walk_pulse', lambda device, heading, ms: pulses.append((heading, ms)))
    assert chick_entry.face_chick(ui, spec, chicken)
    position, camera = ARRIVALS[pid]
    bird = spec.object_world_pos(chicken)
    ui.camera_set.assert_called_once_with(pytest.approx(bearing(position, bird)), threshold=20, trials=3)
    ui.device.click.assert_called_once_with('奇波变身')
    if needs == 'camera':
        assert not pulses
        return
    (heading, ms), = pulses
    # Straight ahead on the turned camera.
    assert heading == pytest.approx(-GotoController.CONE_OFFSET)
    assert 120 <= ms <= 550
    # Never walk through the chick, and stay in the three-metre range.
    from tasks.map.control.waypoint import MotionModel

    travel = MotionModel.WALK_SPEED * ms / 1000 + MotionModel.COAST_WALK
    assert travel <= math.dist(position, bird[:2]) - .4
    assert math.dist(position, bird[:2]) - travel <= 3.


@pytest.mark.parametrize('bad', ['far', 'popup', 'moving', 'global', 'special', 'plate', 'mounted'])
def test_no_turn_or_step_without_a_steady_safe_fix_in_reach(monkeypatch, quiet, bad):
    ui, spec, chicken, pulses = _entry(20011, bad)
    if bad == 'special':
        monkeypatch.setattr(camps, '_protected', lambda ui: True)
    if bad == 'plate':
        monkeypatch.setattr(camps, '_close_plate', lambda image: True)
    if bad == 'mounted':
        ui.is_mounted.return_value = True
    monkeypatch.setattr(chick_entry, 'walk_pulse', lambda device, heading, ms: pulses.append((heading, ms)))
    assert not chick_entry.face_chick(ui, spec, chicken)
    assert not pulses
    ui.camera_set.assert_not_called()
    ui.device.click.assert_not_called()


def test_one_turn_one_step_and_never_a_tap_without_the_row(monkeypatch, quiet):
    ui, spec, chicken, pulses = _entry(20011, 'no_row')
    monkeypatch.setattr(chick_entry, 'walk_pulse', lambda device, heading, ms: pulses.append((heading, ms)))
    assert not chick_entry.face_chick(ui, spec, chicken)
    # One turn and one step on the cone, then the cone-free sweep: 8 turns, each with a short step ahead
    assert len(pulses) == 9 and ui.camera_set.call_count == 1 and ui.joystick.camera_turn.call_count == 8
    assert all(p == (0., 120) for p in pulses[1:])
    ui.device.click.assert_not_called()


def test_engage_turns_in_place_before_walking_around_guagua(monkeypatch, quiet):
    ui, spec, chicken, pulses = _entry(20011)
    ui._mg_move_to.return_value = True
    ui.minimap.position = ARRIVALS[20011][0]
    ui.nav_height_here.return_value = None
    monkeypatch.setattr(chick_entry, 'walk_pulse', lambda device, heading, ms: pulses.append((heading, ms)))
    assert chick._engage(ui, spec, spec.object_world_pos(spec.objects_by_tag('npc')[0]))
    # Only the approach to Guagua. No second walk to the far side of the pair.
    assert ui._mg_move_to.call_count == 1
    ui._mg_face_nearby.assert_not_called()
    assert not pulses


def _guard():
    device = StuckAndClickMixin()
    device.click_record = collections.deque(maxlen=30)
    return device


# PL10106 09:24 and PL11027 10:07, the history printed by the guard.
OPENING = ['OCR_奇波变身', *['STORY_SCENE_LINE'] * 4, 'OCR_我就不能辜负菜鸡的期待了', *['STORY_SCENE_LINE'] * 2]


def _flights(device, count):
    for _ in range(count):
        device.click_record_add('CHICK_FLIGHT')
        device.click_record_check()


def test_recorded_dialogue_history_made_the_sixth_flight_fail():
    device = _guard()
    device.click_record.extend(OPENING)
    with pytest.raises(GameTooManyClickError):
        _flights(device, 6)


def test_course_forgets_the_dialogue_and_productive_flights_only():
    device = _guard()
    device.click_record.extend(OPENING)
    ui = SimpleNamespace(device=device)
    chick._forget_clicks(ui, 'STORY_SCENE_LINE')
    _flights(device, 6)
    chick._forget_clicks(ui, 'CHICK_FLIGHT')
    _flights(device, 11)
    # Twelve flights in a row without a new seed still stop the course.
    with pytest.raises(GameTooManyClickError):
        _flights(device, 1)


@pytest.mark.parametrize('frames, expected', [
    ([(False, True)], True),
    ([(False, False), (False, False), (True, False)], True),
    ([(False, False)] * 4, False),
    ([('popup', True)], False),
])
def test_course_running_survives_a_seed_over_the_label(frames, expected):
    # PL20010 12:47: a passing seed sprite hid the label for several frames, the flight control stayed.
    ui = MagicMock()
    state = {}

    def loop(**kw):
        for frame in frames:
            state['frame'] = frame
            yield None

    def appear(button):
        label, flight = state['frame']
        if button == chick.POPUP_CONFIRM:
            return label == 'popup'
        if button == chick.CHICK_SEED_LABEL:
            return label is True
        return button == chick.CHICK_FLIGHT and flight

    ui.loop.side_effect = loop
    ui.appear.side_effect = appear
    ui.match_white.return_value = False
    assert chick._course_running(ui) is expected


def test_failed_course_with_flight_control_waits_instead_of_back(monkeypatch):
    ui = MagicMock()
    ui.appear.side_effect = lambda button: button == chick.CHICK_FLIGHT
    ui.match_white.return_value = False
    ui.loop.side_effect = lambda **kw: range(2)
    monkeypatch.setattr(chick, '_engage', lambda *a: True)
    monkeypatch.setattr(chick, '_start', lambda *a: True)
    monkeypatch.setattr(chick, '_collect', lambda *a: FAILED)
    wait = MagicMock(return_value=True)
    monkeypatch.setattr(chick, '_wait_for_end', wait)
    assert chick.chick_seeds(ui, minigame_spec(10104)) == FAILED
    wait.assert_called_once_with(ui)
    ui.device.key_back.assert_not_called()


LOW = (172.136, -478.159, 127.899)
WEST = (168.556, -474.499, 134.274)


def _course_10105(*taken):
    spec = minigame_spec(10105)
    seeds = [spec.object_world_pos(o) for o in spec.objects_by_tag('zz') if o.spawner == 6021410]
    return [p for p in seeds if p not in taken]


def test_recorded_late_seed_below_the_ledge_is_attributed():
    # PL10105 05:03:36-38: the count went 1 -> 2 at (172.36, -478.18), 5.3 m from the target.
    remaining = _course_10105((185.866, -476.309, 133.484))
    for here in ((172.38, -478.16), (172.36, -478.18), (172.35, -478.18)):
        assert chick._passed_seed(here, WEST, remaining, 1, 133.484) == LOW
    assert chick._passed_seed((172.36, -478.18), WEST, remaining, 2, 133.484) is None
    assert chick._passed_seed((172.36, -478.18), LOW, remaining, 1, 133.484) is None
    # Between the low seed and the target, either could have paid.
    assert chick._passed_seed((170.3, -476.3), WEST, remaining, 1, 133.484) is None
    # A seed 0.9-3.2 m away that is not the target is never credited.
    assert chick._passed_seed((171.2, -477.4), WEST, remaining, 1, 133.484) is None
    # Two columns in reach cannot be told apart.
    assert chick._passed_seed((172.36, -478.18), WEST, [*remaining, (172.9, -478.6, 128.)], 1, 133.484) is None


def test_pick_up_returns_the_late_seed_for_the_collect_loop(monkeypatch, clock):
    from tests.explore.test_minigame_chick import _transformed

    ui = _transformed()
    remaining = _course_10105((185.866, -476.309, 133.484))
    fix = ui.minimap.update.return_value
    fix.plane, fix.position, fix.camera = 100000, (172.36, -478.18), 218.

    def frames(**kw):
        for _ in range(3):
            clock.tick(.35)
            yield None

    ui.loop.side_effect = frames
    monkeypatch.setattr(chick, '_score', lambda *_: 2)
    assert chick._pick_up(ui, minigame_spec(10105), WEST, 19, 1, 133.484, chick.Timer(150).start(),
                          remaining=remaining) == 2
    assert ui._mg_chick_passed == LOW


@pytest.mark.parametrize('hovering, column, folds', [
    (True, 'stack', 1), (True, 'level', 0), (False, 'stack', 0),
])
def test_one_fold_through_a_lower_column_after_a_lift(monkeypatch, clock, hovering, column, folds):
    from tests.explore.test_minigame_chick import _transformed

    ui = _transformed()
    spec = minigame_spec(10105)
    remaining = _course_10105((185.866, -476.309, 133.484))
    top = (181.478, -483.498, 133.911)
    if column == 'level':
        remaining = [p for p in remaining if p[:2] != top[:2]] + [top]
    fix = ui.minimap.update.return_value
    # 05:03:07-17: hovering 0.47 m from the column, still 1/19.
    fix.plane, fix.position, fix.camera = 100000, (181.42, -483.52), 216.

    def frames(**kw):
        for _ in range(40):
            clock.tick(.35)
            yield None

    ui.loop.side_effect = frames
    monkeypatch.setattr(chick, '_score', lambda *_: 1)
    monkeypatch.setattr(chick, 'walk_pulse', MagicMock())
    assert chick._pick_up(ui, spec, top, 19, 1, 133.484, chick.Timer(150).start(),
                          remaining=remaining, hovering=hovering) is None
    assert ui.device.click.call_count == folds


@pytest.mark.parametrize('target, lifts', [
    ((549.623, -286.203, 218.185), 1),
    # Wave 9 (20011 pen, 10104 balcony): a stall towards any seed now hops once
    ((549.5, -291.13, 223.45), 1),
    ((542.59, -287.89, 213.69), 1),
])
def test_one_lift_at_the_platform_edge(monkeypatch, clock, target, lifts):
    # PL10104 09:59:46-50: 8/19 on the ring at 213.69 m, two strides stalled at the platform side.
    from tests.explore.test_minigame_chick import _transformed

    ui = _transformed()
    spec = minigame_spec(10104)
    fix = ui.minimap.update.return_value
    fix.plane, fix.position, fix.camera = 100000, (551.97, -283.65), 140.
    pulses = []
    flown = []

    def frames(**kw):
        for _ in range(30):
            clock.tick(.4)
            yield None

    def pulse(device, heading, ms):
        pulses.append(ms)
        clock.tick(ms / 1000)
        if flown:
            # Airborne strides clear the edge and reach the seed.
            fix.position = target[:2]

    ui.loop.side_effect = frames
    ui.device.click.side_effect = lambda button: flown.append(button)
    monkeypatch.setattr(chick, 'walk_pulse', pulse)
    monkeypatch.setattr(chick, '_score', lambda *_: 9 if flown and fix.position == target[:2] else 8)
    result = chick._pick_up(ui, spec, target, 19, 8, 213.69, chick.Timer(150).start(), remaining=[target])
    assert flown == [chick.CHICK_FLIGHT] * lifts
    assert result == (9 if lifts else None)


def test_a_late_lift_gets_ten_more_seconds(monkeypatch, clock):
    # PL20010 13:20:08: the lift came 12 s into the 16 s pickup
    from tests.explore.test_minigame_chick import _transformed

    ui = _transformed()
    calls = []

    def loop(**kw):
        calls.append(kw['timeout'])
        yield None

    ui.loop.side_effect = loop
    lifted = False
    phases = chick._phases(ui, 16., lambda: lifted)
    next(phases)
    lifted = True
    assert list(phases) == [None] and calls == [16., 10.]
    assert list(chick._phases(ui, 16., lambda: False)) == [None] and calls == [16., 10., 16.]


def test_hop_then_fold_onto_the_seed(monkeypatch, clock):
    # Wave 11 20011 15:00:50-15:01:10: held at (83.12, 712.54), hop, glided to 0.08 m of
    # the first seed (1.5 m up) with wings spread, 0/25 for 14 s. Fold once over it.
    from tests.explore.test_minigame_chick import _transformed

    ui = _transformed()
    spec = minigame_spec(20011)
    target = (85.68, 713.35, 252.36)
    fix = ui.minimap.update.return_value
    fix.plane, fix.position, fix.camera = 101000, (83.12, 712.54), 58.6
    clicks = []

    def frames(**kw):
        for _ in range(60):
            clock.tick(.4)
            yield None

    def pulse(device, heading, ms):
        clock.tick(ms / 1000)
        if clicks:
            fix.position = (85.6, 713.4)

    ui.loop.side_effect = frames
    ui.device.click.side_effect = lambda button: clicks.append(button)
    monkeypatch.setattr(chick, 'walk_pulse', pulse)
    # The seed only counts once folded
    monkeypatch.setattr(chick, '_score', lambda *_: 1 if len(clicks) >= 2 else 0)
    result = chick._pick_up(ui, spec, target, 25, 0, 250.848, chick.Timer(150).start(), remaining=[target])
    assert clicks == [chick.CHICK_FLIGHT] * 2
    assert result == 1


def test_no_cone_sweeps_the_camera_until_the_row_shows(monkeypatch, quiet):
    # Wave 11 10104 15:04:52-57: beside the 「?」 and lantern icons the cone never read for 2.5 s
    ui, spec, chicken, pulses = _entry(10104)
    fix = ui.minimap.update.side_effect
    ui.minimap.update.side_effect = lambda *a, **kw: SimpleNamespace(**{**vars(fix()), 'camera': None})
    turns = []
    ui.joystick.camera_turn.side_effect = turns.append
    ui.interact_rows.side_effect = lambda *a: [ROW] if len(turns) >= 3 else []
    monkeypatch.setattr(chick_entry, 'walk_pulse', lambda device, heading, ms: pulses.append((heading, ms)))
    assert chick_entry.face_chick(ui, spec, chicken)
    ui.camera_set.assert_not_called()
    assert turns == [63.] * 3 and pulses == [(0., 120)] * 2
    ui.device.click.assert_called_once_with('奇波变身')
