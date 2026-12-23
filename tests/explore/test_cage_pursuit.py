"""Verify the manual-action guard at the frame rates observed on the two open cages and waterfall."""
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from tasks.combat.enemy import EnemyBar
from tasks.combat.field import FieldCombat
from tasks.explore.minigames import cage_pursuit, cage_route, camps, escort
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.runner import WorldMinigames
from tasks.map.resource.resource import bearing
from tasks.map.world.world import FAILED, SKIP

NEAR = [EnemyBar(605, 268, 70, 5)]
FAR = [EnemyBar(605, 190, 70, 2)]


def _session(monkeypatch, pid):
    ui = WorldMinigames.__new__(WorldMinigames)
    spec = minigame_spec(pid)
    cage = spec.object_world_pos(spec.objects_by_tag('cage')[0])
    ui.device = SimpleNamespace(image=np.zeros((720, 1280, 3), np.uint8), screenshot_interval_set=Mock())
    ui.field_special_kibo = lambda: None
    ui.field_kibo_plates = lambda: []
    ui.is_in_main = lambda: True
    ui.appear = ui.is_flying = ui.is_mounted = ui.is_auto_fighting = ui.is_field_combat = lambda *a: False
    ui.is_combo = lambda: True
    ui.control_release = Mock()
    ui.joystick_hold = Mock(side_effect=AssertionError('unexpected joystick input'))
    ui.minimap = SimpleNamespace(observer=Mock())
    ui.stamp, ui.pos, ui.bars = 0., cage[:2], NEAR
    ui.field_fight = Mock()
    ui._mg_camp_pursuit = None
    ui._mg_move_to = Mock()
    ui.interact_until_gone = Mock()
    ui.rescue = True
    ui.camera = 3.

    def update(image, rotation=False):
        fix = SimpleNamespace(local=True, position=ui.pos, plane=spec.plane, similarity=.95, inlier=.75,
                              camera=ui.camera)
        if ui.pos is not None:
            ui.minimap.observer(image, fix)
        return fix

    ui.minimap.update = Mock(side_effect=update)
    monkeypatch.setattr(escort, 'time', SimpleNamespace(monotonic=lambda: ui.stamp))
    monkeypatch.setattr(escort, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(escort, 'get_button', lambda a: SimpleNamespace(match=lambda _: False))
    monkeypatch.setattr(escort, '_rescue_frame', lambda _: ui.rescue)
    monkeypatch.setattr(cage_pursuit, 'enemy_bars', lambda _: ui.bars)
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda _: ui.bars)
    monkeypatch.setattr(cage_pursuit, '_close_plate', lambda _: False)
    monkeypatch.setattr(camps, '_close_plate', lambda _: False)
    parent = Mock(return_value=False)
    monkeypatch.setattr(FieldCombat, 'field_far_walk', parent)
    return ui, spec, cage, parent


@pytest.mark.parametrize('pl', [20398, 20399, 20401])
@pytest.mark.parametrize('seen', ['combo', 'bar', 'quiet', 'old'])
def test_guard_contact_after_the_trigger_can_only_suppress_provocation(monkeypatch, pl, seen):
    ui, spec, cage, _ = _session(monkeypatch, pl)
    ui.is_combo = lambda: seen == 'combo'
    ui.bars = NEAR if seen == 'bar' else []
    ui.field_fight.return_value = 'win'
    old = ui.minimap.observer
    review = Mock(return_value=FAILED)
    monkeypatch.setattr(cage_pursuit, 'review_first_contact', review)
    ui.loop = lambda **kw: range(3)
    ui.minimap.position = cage[:2]
    if pl in (20398, 20399) and seen == 'quiet':
        assert escort._cage_encounter(ui, spec, cage, engaged=False) == FAILED
        review.assert_called_once()
        ui.field_fight.assert_not_called()
        assert ui.minimap.observer is old and ui._mg_camp_pursuit is None
        return
    if pl in (20398, 20399) and seen != 'old':
        # 08:06:59 / 08:08:33: the review refused while the guards were already attacking. Fight them.
        assert escort._cage_encounter(ui, spec, cage, engaged=False) is None
        review.assert_called_once()
        ui.field_fight.assert_called_once_with(provoke=False, timeout=140, shiny_action='abort')
        assert ui.minimap.observer is old and ui._mg_camp_pursuit is None
        return
    assert escort._cage_encounter(ui, spec, cage, engaged=seen == 'old') is None
    review.assert_not_called()
    # 23:16:41: the waterfall cage (20401) is never provoked.
    ui.field_fight.assert_called_once_with(provoke=seen == 'quiet' and pl != 20401, timeout=140, shiny_action='abort')
    assert ui.minimap.observer is old and ui._mg_camp_pursuit is None


def test_20398_an_outward_run_inside_20m_keeps_fighting(monkeypatch):
    """12:02:44: 5.33 -> 9.16 m in 1.42 s while the character won at full HP. The fight goes on."""
    ui, spec, cage, parent = _session(monkeypatch, 20398)

    def fight(**kw):
        for i, (stamp, point, bars) in enumerate([
            (0., (1098.8, 1376.79), []), (.73, (1097.39, 1377.55), []), (1.42, (1096.37, 1380.08), NEAR),
        ], start=1):
            ui.stamp, ui.pos, ui.bars = stamp, point, bars
            ui.device.image[120, 240] = i
            assert not ui.field_far_walk(bars)
        return 'win'

    ui.field_fight.side_effect = fight
    assert escort._cage_encounter(ui, spec, cage, True) is None
    assert parent.call_count == 3
    ui._mg_move_to.assert_not_called()


def _review(monkeypatch, pl, states, off=136.):
    ui, spec, cage, _ = _session(monkeypatch, pl)
    guard = spec.object_world_pos(spec.objects_by_tag('group01')[0])
    ui.pos = (1100.55, 1375.94) if pl == 20398 else (904.4, 1083.14)
    direction = bearing(ui.pos, guard)
    ui.camera = (direction + off) % 360.
    ui.joystick = SimpleNamespace(camera_turn=Mock())
    ui.is_hp_bar = lambda: True
    ui.hp_ratio = lambda: 1.
    ui.is_field_locked_on = lambda: False
    ui.nav_height_here = lambda _: guard[2]
    ui.nav_gate_at = lambda *a: False
    ui.nav_flight_clear_of_gates = lambda *a: True
    ui.nav_walk = lambda _: SimpleNamespace(mesh=SimpleNamespace(tags=True, vertex_y=True),
                                           line=lambda *a: SimpleNamespace(water=0., steep=0., is_blocked=False))
    ui.field_attack = ui.device.click = Mock()
    ui.field_fight.return_value = 'win'
    monkeypatch.setattr(cage_route, '_floor', lambda *a: guard[2])
    monkeypatch.setattr(cage_pursuit, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(cage_pursuit, 'boss_hp_ratio', lambda _: None)
    monkeypatch.setattr(cage_pursuit, 'boss_active_layer_ratio', lambda _: None)
    monkeypatch.setattr(escort.OCR_RESCUED, 'ocr_single_line', lambda _: (0, 1, 1))
    monkeypatch.setattr(escort.OCR_ESCORTED, 'ocr_single_line', lambda _: (0, 1, 1))

    def frames(**kw):
        assert not kw['skip_first']
        for i, state in enumerate(states):
            ui.stamp += .5
            ui.bars = NEAR if state in ('active', 'near', 'frozen', 'stale_camera') else FAR if state == 'far' else []
            ui.is_combo = lambda value=state: value in ('active', 'combo', 'frozen', 'stale_camera')
            ui.is_field_locked_on = lambda value=state: value == 'lock'
            if state != 'frozen':
                ui.device.image[120:280, 240:420] = (i + 1) * 40
            if ui.joystick.camera_turn.called and state != 'stale_camera':
                ui.camera = direction
            if state == 'drift':
                ui.pos = (ui.pos[0] + .55, ui.pos[1])
            if state == 'late':
                ui.stamp = 9.
            if state == 'wild':
                ui.field_kibo_plates = lambda: [object()]
            if state == 'special':
                ui.field_special_kibo = lambda: ('shiny',)
            if state == 'nest':
                ui.rescue = False
            yield None

    ui.loop = frames
    return ui, spec, cage


@pytest.mark.parametrize('pl', [20398, 20399])
@pytest.mark.parametrize('states,seconds,off,turn', [
    (['active', 'active'], 139., 136., None), (['quiet', 'quiet', 'active', 'active'], 138., 136., -126.),
    (['quiet', 'quiet', 'active', 'active'], 138., 100., -98.),
    (['quiet', 'quiet', 'active', 'active'], 138., -60., 58.8),
])
def test_review_only_returns_verified_contact_to_the_passive_encounter(monkeypatch, pl, states, seconds, off, turn):
    ui, spec, cage = _review(monkeypatch, pl, states, off)
    old = ui.minimap.observer
    assert escort._cage_encounter(ui, spec, cage, engaged=False) is None
    ui.field_fight.assert_called_once_with(provoke=False, timeout=seconds, shiny_action='abort')
    if len(states) == 4:
        ui.joystick.camera_turn.assert_called_once_with(pytest.approx(turn))
    else:
        ui.joystick.camera_turn.assert_not_called()
    ui.device.click.assert_not_called()
    ui._mg_move_to.assert_not_called()
    ui.joystick_hold.assert_not_called()
    assert ui.minimap.observer is old and ui._mg_camp_pursuit is None


@pytest.mark.parametrize('states', [
    ['quiet'], ['quiet', 'drift'], ['near', 'near'], ['quiet', 'far'], ['lock', 'lock'],
    ['combo', 'combo'], ['active', 'frozen'], ['quiet', 'special'], ['quiet', 'wild'],
    ['quiet', 'quiet', 'active'], ['quiet', 'quiet', 'active', 'frozen'],
    ['quiet', 'quiet', 'stale_camera', 'stale_camera'], ['quiet', 'quiet', 'near', 'near'],
    ['quiet', 'quiet', 'combo', 'combo'], ['quiet', 'quiet', 'wild'], ['quiet', 'quiet', 'nest'],
    ['quiet', 'quiet', 'late'], ['quiet', 'quiet', 'quiet', 'quiet'],
])
def test_failed_contact_can_never_lock_on_or_chase(monkeypatch, states):
    ui, spec, cage = _review(monkeypatch, 20398, states)
    # Without a fight already under way after the review (see the guard contact test above).
    monkeypatch.setattr(escort, '_fight_started', lambda _: False)
    result = escort._cage_encounter(ui, spec, cage, engaged=False)
    assert result == (SKIP if states[-1] in ('wild', 'special') else FAILED)
    assert ui.joystick.camera_turn.call_count == int(states[:2] == ['quiet', 'quiet'])
    ui.field_fight.assert_not_called()
    ui.device.click.assert_not_called()
    ui.joystick_hold.assert_not_called()
    ui._mg_move_to.assert_not_called()


@pytest.mark.parametrize('bad', [
    'jp', 'trigger', 'low', 'gate', 'boss', 'floor', 'wrong_layer', 'popup', 'escort', 'rescued', 'close_plate',
])
def test_20399_review_cannot_turn_on_stale_arrival_or_unknown_objectives(monkeypatch, bad):
    ui, spec, cage = _review(monkeypatch, 20399, ['quiet', 'quiet', 'active', 'active'])
    if bad == 'jp':
        monkeypatch.setattr(cage_pursuit, 'game_lang', lambda: 'jp')
    if bad == 'trigger':
        ui.pos = (901.62, 1080.64)  # 06:29:53, 3.74 m from trigger02 despite the earlier arrival.
    if bad == 'low':
        ui.hp_ratio = lambda: .2
    if bad == 'gate':
        ui.nav_flight_clear_of_gates = lambda *a: False
    if bad == 'boss':
        monkeypatch.setattr(cage_pursuit, 'boss_hp_ratio', lambda _: .9)
    if bad == 'floor':
        monkeypatch.setattr(cage_route, '_floor', lambda *a: None)
    if bad == 'wrong_layer':
        ui.nav_height_here = lambda _: 220.
    if bad == 'popup':
        ui.appear = lambda *a: True
    if bad == 'escort':
        monkeypatch.setattr(escort.OCR_ESCORTED, 'ocr_single_line', lambda _: (0, 0, 0))
    if bad == 'rescued':
        monkeypatch.setattr(escort.OCR_RESCUED, 'ocr_single_line', lambda _: (1, 0, 1))
    if bad == 'close_plate':
        monkeypatch.setattr(cage_pursuit, '_close_plate', lambda _: True)
    assert cage_pursuit.review_first_contact(ui, spec, cage, 140.) == (SKIP if bad == 'close_plate' else FAILED)
    ui.joystick.camera_turn.assert_not_called()
    ui.field_fight.assert_not_called()


@pytest.mark.parametrize('bad', [
    None, 'single', 'previous', 'twice', 'nonzero', 'wrong_goal', 'rescued', 'quiet', 'drift', 'other',
    'frozen', 'lost', 'special', 'wild', 'locked', 'no_contact', 'late', 'different_view', 'replay',
])
def test_004740_ambiguous_second_counter_discards_both_reads_before_rechecking(monkeypatch, bad):
    states = ['active', 'active', 'active']
    if bad in ('special', 'wild', 'late', 'frozen'):
        states[2] = bad
    if bad == 'single':
        states.pop()
    if bad == 'no_contact':
        states[2] = 'combo'
    if bad == 'locked':
        states[1] = 'lock'
    if bad == 'quiet':
        states[0] = 'quiet'
    ui, spec, cage = _review(monkeypatch, 20399, states)
    ui.camera = 90. if bad == 'different_view' else 60.8
    if bad != 'other':
        ui.pos = (904.01, 1081.67)
    frames = ui.loop

    def views(**kw):
        for ui.index, frame in enumerate(frames(**kw)):
            if ui.index == 2:
                if bad == 'replay':
                    ui.device.image[120:280, 240:420] = 40
                if bad == 'drift':
                    ui.pos = (904.30, 1081.67)
                if bad == 'lost':
                    ui.rescue = False
            yield frame

    ui.loop = views

    def read(_):
        if bad == 'previous':
            return (0, 0, 0) if ui.index == 1 else (0, 1, 1)
        if bad == 'twice' or ui.index == 0:
            if bad == 'nonzero':
                return 1, 0, 1
            if bad == 'wrong_goal':
                return 0, 2, 2
            return 0, 0, 0
        return 0, 1, 1

    if bad == 'rescued':
        monkeypatch.setattr(escort.OCR_RESCUED, 'ocr_single_line', lambda _: (1, 0, 1))
    monkeypatch.setattr(escort.OCR_ESCORTED, 'ocr_single_line', read)
    result = cage_pursuit.review_first_contact(ui, spec, cage, 140.)
    if bad is None:
        assert result == 'active' and ui.index == 2
    else:
        assert result == (SKIP if bad in ('wild', 'special') else FAILED)
    ui.joystick.camera_turn.assert_not_called()
    ui.joystick_hold.assert_not_called()
    ui.device.click.assert_not_called()
    ui.field_fight.assert_not_called()


@pytest.mark.parametrize('pl,point,yaw,bars', [
    (20401, (-120.89, 156.10), 0., []),  # past the cage (17:03:25: beside it is the fight)
    (20401, (-121.78, 157.36), 0., FAR),
])
def test_guard_holds_no_more_than_the_existing_encounter_budget(monkeypatch, pl, point, yaw, bars):
    ui, spec, cage, parent = _session(monkeypatch, pl)
    ui.pos, ui.camera, ui.bars = point, yaw + 3., bars

    def fight(**kw):
        for ui.stamp in (0., .6, 1.8):
            assert ui.field_far_walk(bars)
        ui.stamp = 2.5
        ui.field_far_walk(NEAR)
        pytest.fail('must not release the pause after the wait limit')

    ui.field_fight.side_effect = fight
    assert escort._cage_encounter(ui, spec, cage, True) == FAILED
    assert ui.control_release.call_count == 4 and ui._mg_camp_pursuit is None
    parent.assert_not_called()
    ui.joystick_hold.assert_not_called()


@pytest.mark.parametrize('pl,point,bars', [
    (20399, (898.04, 1079.84), []),  # 10:16:20: 10.1 m, combo without a readable bar
    (20399, (900.5, 1081.5), FAR),
    (20398, (1096.37, 1380.08), FAR),
])
def test_20398_20399_far_walk_is_never_held(monkeypatch, pl, point, bars):
    ui, spec, cage, parent = _session(monkeypatch, pl)
    ui.pos, ui.bars = point, bars

    def fight(**kw):
        for ui.stamp in (0., .6, 1.8, 2.5, 4.):
            assert not ui.field_far_walk(bars)
        return 'win'

    ui.field_fight.side_effect = fight
    assert escort._cage_encounter(ui, spec, cage, True) is None
    assert parent.call_count == 5 and ui._mg_camp_pursuit is None


@pytest.mark.parametrize('bad', [
    'near', 'inward', 'stale', 'hud', 'boss', 'layered', 'cutin', 'plate', 'special', 'close', 'popup', 'flight',
    'time',
])
def test_20399_only_fresh_safe_actions_continue_and_restore_the_old_guard(monkeypatch, bad):
    ui, spec, cage, parent = _session(monkeypatch, 20399)
    old = ui._mg_camp_pursuit = object()

    def fight(**kw):
        ui.pos, ui.bars = (898.04, 1079.84), []
        assert not ui.field_far_walk([])  # 10:16:20: no outward hold at 10.1 m
        ui.stamp, ui.camera = (.7 if bad != 'time' else 140.), 93.
        if bad == 'stale':
            ui.pos = None
        if bad == 'hud':
            ui.rescue = False
        if bad == 'boss':
            monkeypatch.setattr(cage_pursuit, 'boss_hp_ratio', lambda _: .7)
        if bad == 'layered':
            monkeypatch.setattr(cage_pursuit, 'boss_active_layer_ratio', lambda _: .7)
        if bad == 'plate':
            ui.field_kibo_plates = lambda: [object()]
        if bad == 'special':
            ui.field_special_kibo = lambda: 'special'
        if bad == 'close':
            monkeypatch.setattr(cage_pursuit, '_close_plate', lambda _: True)
        if bad == 'popup':
            ui.appear = lambda a: True
        if bad == 'flight':
            ui.is_flying = lambda: True
        if bad == 'cutin':
            ui.is_in_main = lambda: False  # 14:12:20: an ultimate's full-screen cut-in
        ui.field_far_walk(FAR if bad == 'inward' else NEAR)
        return 'win'

    ui.field_fight.side_effect = fight
    # A lost header (cut-in), a missing fix or an elite bar no longer end a winning fight.
    ok = bad in ('near', 'inward', 'stale', 'hud', 'boss', 'layered', 'cutin')
    assert escort._cage_encounter(ui, spec, cage, True) == (None if ok else FAILED)
    assert parent.call_count == 1 + int(ok)
    assert ui._mg_camp_pursuit is old
    ui.joystick_hold.assert_not_called()
