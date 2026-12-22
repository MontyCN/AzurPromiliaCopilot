import math
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from assets.base.popup.asset import POPUP_CONFIRM
from tasks.explore.minigames import runner, stronghold
from tasks.explore.minigames.data import minigame_spec
from tasks.map.world.world import DONE, FAILED, SKIP


@pytest.mark.parametrize('digits, total, expected', [
    ('313', 3, 3), ('012', 2, 0), ('1/1', 1, 1), ('1/3', 3, 1),
    ('1/3', 2, None), ('3/2', 2, None), ('13', 3, None), ('1/10', 1, None),
])
def test_t29_hud_uses_known_number_of_groups(digits, total, expected):
    assert stronghold._counter(digits, total) == expected


def _scene(monkeypatch, pid=11018):
    spec = minigame_spec(pid)
    target = spec.object_world_pos(spec.objects_by_spawner(6040908, 6040909)[0])
    ui = Mock()
    ui.device.image = np.zeros((720, 1280, 3), dtype=np.uint8)
    ui.device.image[254:273, 35:53] = (12, 168, 96)
    ui.is_in_main.return_value = True
    ui.appear.side_effect = lambda button, **kw: button != POPUP_CONFIRM
    ui.field_special_kibo.return_value = None
    ui.field_kibo_plates.return_value = []
    ui.loop.side_effect = lambda **kw: range(5)
    ui._mg_move_to.return_value = True
    ui.is_field_combat.return_value = False
    ui.is_combo.return_value = False
    ui.nav_height_here.return_value = target[2]
    fix = SimpleNamespace(plane=spec.plane, position=target[:2], local=True, similarity=.94, inlier=.69)
    ui.minimap.update.return_value = fix
    row = SimpleNamespace(center=(811, 364), ocr_text='???', button='treasure')
    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', lambda _: [row])
    monkeypatch.setattr(stronghold, 'enemy_bars', lambda _: [])
    n = len(spec.objects_by_tag('monster'))
    monkeypatch.setattr(stronghold.OCR_STRONGHOLD_GROUPS, 'ocr_single_line', lambda _: f'{n}/{n}')
    monkeypatch.setattr(stronghold.OCR_STRONGHOLD_TREASURE, 'ocr_single_line',
                        lambda img: '1/1' if img[291, 40, 1] else '0/1')
    return ui, spec, fix, row


@pytest.mark.parametrize('bad', [
    None, 'completed', 'no_progress', 'different', 'lost', 'other_plane', 'out_of_range', 'unsteady',
    'flying', 'combo', 'combat', 'popup', 'unknown', 'inside', 'jp', 'other_type', 'locked', 'blocked',
    'late_popup', 'still_active', 'one_clear', 'neighbor', 'cross_plane', 'refused', 'wrong_landing', 'treasure',
])
def test_leave_unfinished_stronghold_requires_stable_objectives_and_an_activated_exit(monkeypatch, bad):
    from tasks.map.bigmap.bigmap import BigmapUnavailable
    from tasks.map.keywords import Teleport

    ui, spec, fix, _ = _scene(monkeypatch, 20320)
    if bad == 'jp':
        monkeypatch.setattr(stronghold, 'game_lang', lambda: 'jp')
    if bad == 'other_type':
        spec = minigame_spec(20405)
    node, far, inside, neighbor, other = map(Teleport.find, (1010005, 1010006, 1010012, 1010010, 1000101))
    unseen = Mock(kind='star_node', landing=(420., -108.), plane_id=101000, arrival_plane_id=101000)
    ui.world_teleports.return_value = [inside, neighbor, other, far, unseen, node]
    ui.teleports_activated = {'unknown': set(), 'inside': {inside}, 'neighbor': {neighbor},
                              'cross_plane': {other}}.get(bad, {inside, far, node})
    ui.appear.side_effect = lambda a, **kw: (a == stronghold.MG_STRONGHOLD_TREASURE and bad == 'treasure') or (
        a == POPUP_CONFIRM and (bad == 'popup' or (bad == 'late_popup' and ui._teleport_confirm.called)))
    ui.is_field_combat.return_value = bad == 'combat'
    ui.is_combo.return_value = bad == 'combo'
    ui.is_flying.return_value = bad == 'flying'
    ui._teleport_state.return_value = bad != 'locked'
    ui._teleport_confirm.return_value = bad != 'refused'
    if bad == 'blocked':
        ui._teleport_state.side_effect = BigmapUnavailable
    landing = SimpleNamespace(**vars(fix))
    landing.position = node.landing if bad != 'wrong_landing' else spec.pos[:2]
    ui.minimap.update.side_effect = lambda *a, **k: landing if ui._teleport_confirm.called else fix
    ui._mg_is_challenge_hud.side_effect = [bad == 'still_active' or (bad == 'one_clear' and j < 4) for j in range(5)]
    fix.local = bad != 'lost'
    if bad == 'other_plane':
        fix.plane = 100000
    if bad == 'out_of_range':
        fix.position = (460., -110.)
    if bad == 'unsteady':
        other = SimpleNamespace(**vars(fix))
        other.position = (fix.position[0] + 1., fix.position[1])
        ui.minimap.update.side_effect = [fix, other, fix, other, fix]
    states = [(1, 0), (0, 0)] * 3 if bad == 'different' else [
        {'completed': (2, 1), 'no_progress': None}.get(bad, (1, 0))] * 5
    monkeypatch.setattr(stronghold, 'progress', Mock(side_effect=states))
    assert stronghold.leave_unfinished(ui, spec) is (bad is None)
    if bad in (None, 'locked', 'blocked', 'refused', 'late_popup', 'still_active', 'one_clear',
               'wrong_landing', 'treasure'):
        ui._teleport_state.assert_called_once_with(node)
        if bad not in ('locked', 'blocked'):
            ui._teleport_confirm.assert_called_once_with(max_clicks=1)
        if bad not in ('locked', 'blocked', 'refused'):
            ui.map_init.assert_called_once_with(node.arrival_plane, node.landing)
            ui.nav_height_set.assert_called_once_with(node.landing_height, node.landing)
    else:
        ui._teleport_state.assert_not_called()
    ui.teleport.assert_not_called()
    ui.joystick_hold.assert_not_called()
    ui.field_fight.assert_not_called()
    ui.device.click.assert_not_called()


def test_t29_single_action_after_verified_hud_clear(monkeypatch):
    ui, spec, *_ = _scene(monkeypatch)

    def complete(button):
        assert button == 'treasure'
        ui.device.image[282:301, 35:53] = (12, 168, 96)

    ui.device.click.side_effect = complete
    assert runner.WorldMinigames.solve_t29_guarded_cage(ui, spec) == DONE
    ui.field_fight.assert_not_called()
    ui.device.click.assert_called_once_with('treasure')
    ui._mg_claim_all_rewards.assert_not_called()


@pytest.mark.parametrize('reason', [
    'wrong_layer', 'wrong_plane', 'missing_height', 'unknown_fix', 'competing_egg', 'wrong_row',
    'dialog', 'unconfirmed_clear', 'not_full', 'no_treasure_hud', 'extra_124', 'stale',
])
def test_t29_never_selects_an_ambiguous_interaction(monkeypatch, reason):
    pid = 11021 if reason == 'competing_egg' else 11018
    ui, spec, fix, row = _scene(monkeypatch, pid)
    if reason == 'wrong_layer':
        ui.nav_height_here.return_value += 6
    elif reason == 'wrong_plane':
        fix.plane = 101000
    elif reason == 'missing_height':
        ui.nav_height_here.return_value = None
    elif reason == 'unknown_fix':
        fix.position = None
    elif reason == 'wrong_row':
        row.center = (810, 388)
    elif reason == 'dialog':
        ui.appear.side_effect = lambda *a, **k: True
    elif reason == 'unconfirmed_clear':
        ui.device.image[:] = 0
    elif reason == 'not_full':
        monkeypatch.setattr(stronghold.OCR_STRONGHOLD_GROUPS, 'ocr_single_line', lambda _: '1/3')
    elif reason == 'no_treasure_hud':
        ui.appear.side_effect = lambda *a, **k: False
    elif reason == 'extra_124':
        monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', lambda _: [row, row])
    elif reason == 'stale':
        fix.local = False
    result = stronghold.clear_stronghold(ui, spec)
    if reason in ('wrong_layer', 'missing_height'):
        # 12-19 20:07:37 (PL20320): a stale tracked height does not refuse a claim whose treasure row shows within
        # 2 m of the treasure: the row is the game's own word that it is in reach
        ui.device.click.assert_called_once_with('treasure')
    else:
        assert result == FAILED
        ui.device.click.assert_not_called()
    ui.field_fight.assert_not_called()


def test_t29_the_nearby_egg_requires_a_different_standing_point(monkeypatch):
    ui, spec, fix, row = _scene(monkeypatch, 11021)
    target = spec.object_world_pos(spec.objects[0])
    obstacles = stronghold._other_interactions(spec, target)
    assert obstacles and stronghold._position(ui, spec, target, obstacles) is None
    fix.position = stronghold.approach_point(target, obstacles)[:2]
    assert stronghold._position(ui, spec, target, obstacles) == fix.position


@pytest.mark.parametrize('after', ['unchanged', 'disappeared', 'dialog'])
def test_t29_no_credit_without_treasure_progress(monkeypatch, after):
    ui, spec, _, row = _scene(monkeypatch)
    row.ocr_text = '打开'

    def open_treasure(_):
        if after == 'disappeared':
            ui.appear.side_effect = lambda *a, **k: False
        elif after == 'dialog':
            ui.appear.side_effect = lambda *a, **k: True

    ui.device.click.side_effect = open_treasure
    assert stronghold.clear_stronghold(ui, spec) == FAILED
    ui.device.click.assert_called_once_with('treasure')
    ui._mg_claim_all_rewards.assert_not_called()


@pytest.mark.parametrize('guard', ['special', 'plates'])
def test_t29_never_provokes_wild_kibo(monkeypatch, guard):
    ui, spec, *_ = _scene(monkeypatch)
    ui.is_field_combat.return_value = True
    if guard == 'special':
        ui.field_special_kibo.return_value = (1, 2)
    else:
        ui.field_kibo_plates.return_value = [object()]
    assert stronghold.clear_stronghold(ui, spec) == SKIP
    ui.field_fight.assert_not_called()
    ui.device.click.assert_not_called()


def test_pl11018_missing_hud_reapproaches_actual_nest_once_without_input(monkeypatch):
    ui, spec, fix, _ = _scene(monkeypatch, 11018)
    fix.position = (429.87, -381.28)
    ui.nav_height_here.return_value = 102.
    ui.loop.side_effect = lambda **kw: range(14)
    elapsed = iter(range(20))
    monkeypatch.setattr(stronghold, 'time', SimpleNamespace(monotonic=lambda: next(elapsed)))
    monkeypatch.setattr(stronghold, 'progress', lambda *args: None)
    assert stronghold.clear_stronghold(ui, spec) == FAILED
    ui._mg_move_to.assert_called_once()
    assert not ui._mg_move_to.call_args.kwargs['allow_fly']
    ui.device.click.assert_not_called()
    ui.field_fight.assert_not_called()


def test_pl11021_five_delayed_objective_frames_do_not_trigger_a_blind_approach(monkeypatch):
    ui, spec, fix, _ = _scene(monkeypatch, 11021)
    fix.position = (-490.54, 129.30)
    times = (0., .5, 1.1, 1.9, 2.8, 4.4, 5.2)
    clock = SimpleNamespace(now=0.)
    monkeypatch.setattr(stronghold, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    readings = iter([None] * 5 + [(1, 0), (1, 0)])
    monkeypatch.setattr(stronghold, 'progress', lambda *args: next(readings))
    monkeypatch.setattr(stronghold, '_claim', Mock(return_value=FAILED))

    def frames(**kw):
        for clock.now in times:
            yield None

    ui.loop.side_effect = frames
    assert stronghold.clear_stronghold(ui, spec) == FAILED
    stronghold._claim.assert_called_once()
    ui._mg_move_to.assert_not_called()
    ui.device.click.assert_not_called()
    ui.field_fight.assert_not_called()


@pytest.mark.parametrize('bad', [
    None, 'cave', 'unknown', 'gate', 'stale', 'mounted', 'plate', 'lost', 'water', 'ridge', 'void', 'detour', 'blocked',
])
def test_pl11025_stop_on_the_bank_above_the_cave_without_walking_to_the_egg(monkeypatch, bad):
    from contextlib import nullcontext

    from tasks.explore.minigames import cage_route
    from tasks.map.route.navmesh import WATER_TAG
    from tasks.map.route.walk import load_walk

    ui, spec, fix, _ = _scene(monkeypatch, 11025)
    fix.position = (-88.19, 557.58)
    nest = spec.object_world_pos(spec.objects_by_spawner(6040908, 6040909)[0])
    ui.nav_height_here.return_value = {'cave': 101.52, 'unknown': None}.get(bad, spec.pos[2])
    ui.nav_walk.return_value = walk = load_walk(spec.plane)
    ui.nav_flight_clear_of_gates.return_value = bad != 'gate'
    ui.is_mounted.return_value = bad == 'mounted'
    ui.is_flying.return_value = ui.is_auto_fighting.return_value = False
    ui.world_interrupts.return_value = [(ui.is_world_combat, ui.handle_world_combat)]
    ui.joystick = nullcontext()
    ui._goto.return_value = ['stuck' if bad == 'blocked' else 'arrive']
    if bad == 'plate':
        ui.field_kibo_plates.return_value = [object()]
    if bad == 'lost':
        fix.local = False
    if bad == 'stale':
        monkeypatch.setattr(cage_route, '_stable_position', lambda *args: (-87., 557.5))
    if bad in ('water', 'ridge', 'void', 'detour'):
        mesh = Mock(wraps=walk.mesh)
        mesh.tags = walk.mesh.tags
        if bad == 'water':
            mesh.tags = np.full_like(walk.mesh.tags, WATER_TAG)
        if bad == 'void':
            mesh.height.return_value = 101.24
        if bad == 'ridge':
            mesh.height.side_effect = lambda t, p: 269. if p[0] > -80 else walk.mesh.height(t, p)
        if bad == 'detour':
            mesh.route.return_value = SimpleNamespace(status='mesh', points=[(-74., 566.), (-74., 559.)])
        ui.nav_walk.return_value = SimpleNamespace(mesh=mesh)
    assert stronghold._reenter(ui, spec, nest) == (bad is None)
    if bad in (None, 'blocked'):
        wp, = ui._goto.call_args.args
        assert wp.position == (-74., 559.) and wp.precise and wp.speed == 'walk'
        assert wp.expected_end == [ui.is_world_combat] and ui._goto.call_args.kwargs['end']
        ui.nav_height_set.assert_called_once_with(pytest.approx(267., abs=.85), fix.position)
    else:
        ui._goto.assert_not_called()
        ui.nav_height_set.assert_not_called()
    ui._mg_move_to.assert_not_called()
    ui.device.click.assert_not_called()
    ui.field_fight.assert_not_called()


def test_pl11021_landing_on_true_ground_rechecks_near_the_nest_once(monkeypatch):
    from tasks.map.route.walk import load_walk

    ui, spec, fix, _ = _scene(monkeypatch, 11021)
    fix.position = (-490.54, 129.30)
    ui.nav_height_here.return_value = spec.pos[2]
    ui.nav_walk.return_value = load_walk(spec.plane)
    elapsed = iter(range(30))
    monkeypatch.setattr(stronghold, 'time', SimpleNamespace(monotonic=lambda: next(elapsed)))
    ui.loop.side_effect = lambda **kw: range(20)
    monkeypatch.setattr(stronghold, 'progress', lambda *args: None)
    assert stronghold.clear_stronghold(ui, spec) == FAILED
    ui._mg_move_to.assert_called_once()
    call = ui._mg_move_to.call_args
    assert call.kwargs['allow_fly'] is False
    assert call.args[1] == pytest.approx((-489.87, 140.05, 159.795), abs=.01)
    ui.device.click.assert_not_called()
    ui.field_fight.assert_not_called()


@pytest.mark.parametrize('bad', ['height', 'uncertain', 'water', 'wrong_plane', 'gate', 'lost'])
def test_t29_no_long_reentry_on_uncertain_surface_or_fix(monkeypatch, bad):
    from tasks.map.route.navmesh import WATER_TAG

    ui, spec, fix, _ = _scene(monkeypatch, 11021)
    fix.position = (-490.54, 129.30)
    mesh = ui.nav_walk.return_value.mesh
    mesh.candidates.return_value = [0, 1]
    mesh.contains.return_value = True
    mesh.tags = [WATER_TAG if bad == 'water' else 0, 0]
    mesh.height.side_effect = [139.36 if bad in ('height', 'uncertain') else 159.2,
                               139.36 if bad == 'height' else 159.2]
    target = spec.object_world_pos(spec.objects[0])
    mesh.route.return_value = SimpleNamespace(status='mesh', points=[target[:2]])
    ui.nav_flight_clear_of_gates.return_value = bad != 'gate'
    if bad == 'wrong_plane':
        fix.plane = 101000
    if bad == 'lost':
        fix.local = False
    assert not stronghold._reenter(ui, spec, target)
    ui._mg_move_to.assert_not_called()
    ui.device.click.assert_not_called()


def test_pl11021_rechecks_guard_after_detour_before_last_walk(monkeypatch):
    ui, spec, fix, _ = _scene(monkeypatch, 11021)
    target = fix.position
    fix.position = spec.pos[:2]
    attempts = []

    def step(plane, point, **kw):
        attempts.append(kw['speed'])
        fix.position = (target[0] - 3., target[1] - 4.)
        ui.field_special_kibo.return_value = 'protected'
        return False

    ui._mg_move_to.side_effect = step
    assert stronghold.clear_stronghold(ui, spec) == SKIP
    assert attempts == ['run']
    ui.device.click.assert_not_called()
    ui.field_fight.assert_not_called()


@pytest.mark.parametrize('after, active, expected', [
    ([(3, 1), None], False, DONE),
    ([(3, 1), (3, 1)], True, DONE),
    ([(3, 1), (3, 0)], True, FAILED),
    ([(3, 1), None], True, FAILED),
    ([None, None], False, FAILED),
])
def test_pl11018_one_frame_green_completion_then_quest_tracker(monkeypatch, after, active, expected):
    ui, spec, *_ = _scene(monkeypatch)
    ui._mg_is_challenge_hud.return_value = active
    readings = iter(after)
    monkeypatch.setattr(stronghold, 'progress',
                        lambda *args: next(readings, None) if ui.device.click.called else (3, 0))
    assert stronghold.clear_stronghold(ui, spec) == expected
    ui.device.click.assert_called_once_with('treasure')


def test_pl11021_settled_on_outer_side_of_nest_can_claim_only_after_double_read(monkeypatch):
    ui, spec, fix, _ = _scene(monkeypatch, 11021)
    # PL11021 06:47, the coarse run and jump reached the egg, then the short
    # walk coasted to the side of the nest opposite that competing interaction.
    fix.position = (-490.04, 140.48)
    ui.nav_height_here.return_value = 160.37
    ui.device.click.side_effect = lambda _: ui.device.image.__setitem__(
        (slice(282, 301), slice(35, 53)), (12, 168, 96))
    assert stronghold.clear_stronghold(ui, spec) == DONE
    ui.device.click.assert_called_once_with('treasure')
    ui.field_fight.assert_not_called()


@pytest.mark.parametrize('point, height', [
    ((-490.04, 140.48), 139.36),  # same x,z but the lower layer
    ((-490.18, 140.54), 160.37),  # beyond the reserved 0.5 m margin
    ((-488.58, 139.54), 160.37),  # next to the egg after the jump
    ((-489.16, 140.79), 160.37),  # 1.44 m but a closer competing prompt
])
def test_pl11021_checks_layer_and_egg_separation_before_acting(monkeypatch, point, height):
    ui, spec, fix, _ = _scene(monkeypatch, 11021)
    # Use a slightly closer alternative obstacle for the last case, within 1.8 m.
    target = spec.object_world_pos(spec.objects[0])
    obstacles = stronghold._other_interactions(spec, target)
    if point == (-489.16, 140.79):
        obstacles.append(((-489.16, 139.13), 1.3))
    fix.position = point
    ui.nav_height_here.return_value = height
    assert stronghold._position(ui, spec, target, obstacles) is None


@pytest.mark.parametrize('bad', ['none', 'plate', 'special', 'stale', 'no_hud'])
def test_pl20094_flyby_during_arrival_requires_current_guard_and_objective(monkeypatch, bad):
    from tasks.combat.field import FIELD_ENGAGE
    from tasks.explore.minigames import stronghold_edge

    ui, spec, fix, _ = _scene(monkeypatch, 20094)
    # This trace tests the observation window only. The recorded lower
    # approach itself is now rejected in test_stronghold_edge.py.
    monkeypatch.setattr(stronghold_edge, 'upper_arrival', lambda *_: True)
    monkeypatch.setattr(stronghold_edge, 'upper_approach', lambda *_: True)
    monkeypatch.setattr(stronghold_edge, 'guard_bout', lambda obj, _, timeout: obj.field_fight(
        provoke=False, timeout=timeout, shiny_action='abort'))
    fix.position = (662.77, 1308.84)
    fix.camera = 45.
    clock = SimpleNamespace(now=0.)
    monkeypatch.setattr(stronghold, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    # The only matching red bar (428,150,72,2) passed through the
    # camera 0.8s into the previous one-second blind settle.
    monkeypatch.setattr(stronghold, 'enemy_bars', lambda _: [object()] if clock.now == 1.4 else [])
    monkeypatch.setattr(stronghold, 'progress', lambda *args: None if bad == 'no_hud' and clock.now >= 1. else (0, 0))

    def frames(**kw):
        for clock.now in (0., .6, 1., 1.4):
            if clock.now == 1.4:
                ui.field_kibo_plates.return_value = [object()] if bad == 'plate' else []
                ui.field_special_kibo.return_value = 'protected' if bad == 'special' else None
                fix.local = bad != 'stale'
            yield None

    ui.loop.side_effect = frames
    ui.field_fight.return_value = 'none'
    assert stronghold.clear_stronghold(ui, spec) == (SKIP if bad in ('special', 'plate') else FAILED)
    ui._mg_move_to.assert_called_once()
    ui._mg_settle.assert_not_called()
    if bad == 'none':
        ui.field_fight.assert_called_once_with(provoke=False, timeout=FIELD_ENGAGE - 1., shiny_action='abort')
    else:
        ui.field_fight.assert_not_called()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('miss', [(664.4, 1033.5), (671., 977.9)])
def test_pl20091_stop_chasing_before_and_after_leaving_the_objective(monkeypatch, miss):
    from tasks.map.route.walk import load_walk

    ui, spec, fix, _ = _scene(monkeypatch, 20091)
    # The site's checks for when the squad can take its Lv.60 迅狼 (_team_short skips it until then)
    monkeypatch.setattr(stronghold, '_team_short', lambda *a: '')
    fix.position = (656.74, 1080.79)
    ui.is_combo.return_value = True
    ui.is_mounted.return_value = ui.is_flying.return_value = ui.nav_gate_at.return_value = False
    ui.nav_walk.side_effect = load_walk
    ui.minimap.observer = ui._mg_camp_pursuit = None
    ui.device.has_cached_screenshot.return_value = True

    def frames(**kw):
        for i in range(5):
            ui.device.image[120:240, 240:420] = 45 * i
            yield None

    ui.loop.side_effect = frames
    monkeypatch.setattr(stronghold, 'progress', lambda *args: (0, 0))

    def chase(**kwargs):
        # 12:45: even with the goal still displayed the nearest guard
        # was already 44m away. The final fix was 111m from the centre.
        fix.position = miss
        return 'timeout'

    ui.field_fight.side_effect = chase

    def frames(**kw):
        for i in range(12):
            ui.device.image[120:240, 240:420] = 21 * i
            yield None

    ui.loop.side_effect = frames
    assert stronghold.clear_stronghold(ui, spec) == FAILED
    ui.field_fight.assert_called_once_with(provoke=False, timeout=24., shiny_action='abort')
    # 12-19 08:31:04 (PL20256): within the challenge range, back towards the nearest spawn WALKBACKS times before
    # the pursuit is stopped; out of the range the visit ends at once
    inside = math.dist(miss, spec.pos[:2]) <= spec.range
    assert ui._mg_move_to.call_count == (stronghold.WALKBACKS if inside else 0)
    ui.device.click.assert_not_called()


def test_pl20322_short_pursuit_can_continue_but_two_groups_cannot_claim(monkeypatch):
    ui, spec, fix, _ = _scene(monkeypatch, 20322)
    fix.position = (675.9, -83.3)
    fix.camera = 354.
    ui.field_fight.return_value = 'win'
    ui.is_combo.side_effect = lambda: not ui.field_fight.called
    monkeypatch.setattr(stronghold, 'progress', lambda *args: (2, 0) if ui.field_fight.called else (0, 0))
    assert stronghold.clear_stronghold(ui, spec) == FAILED
    ui.field_fight.assert_called_once_with(provoke=False, timeout=24., shiny_action='abort')
    ui._mg_move_to.assert_called_once()
    ui.device.click.assert_not_called()


def test_pl20320_off_camera_win_requires_another_look_and_fresh_reads(monkeypatch):
    ui, spec, fix, _ = _scene(monkeypatch, 20320)
    fix.position = (334.29, -104.98)
    fix.camera = 285.
    clock = SimpleNamespace(now=0.)
    monkeypatch.setattr(stronghold, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(stronghold, 'progress', lambda *args: (0, 0))
    ui.field_fight.return_value = 'win'
    ui.is_combo.side_effect = lambda: clock.now in (1.7, 7.)

    def frames(**kw):
        for clock.now in (0., .6, 1.1, 1.7, 3., 5., 7.):
            yield None

    ui.loop.side_effect = frames
    assert stronghold.clear_stronghold(ui, spec) == FAILED
    ui._mg_move_to.assert_called_once()
    ui.field_fight.assert_called_once()
    ui.camera_set.assert_called_once()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('returns', [True, False])
def test_pl11015_arrival_bars_delay_walking_but_cannot_authorize_fighting(monkeypatch, returns):
    ui, spec, fix, _ = _scene(monkeypatch, 11015)
    ui._mg_camp_pursuit = None
    fix.position = (-274.7, -117.3)
    fix.camera = 120.
    clock = SimpleNamespace(now=0.)
    monkeypatch.setattr(stronghold, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(stronghold, 'progress', lambda *args: (0, 0))
    bars = [object(), object()]
    monkeypatch.setattr(stronghold, 'enemy_bars',
                        lambda _: bars if clock.now == 0. or (returns and clock.now == 2.8) else [])
    ui.field_fight.return_value = 'none'

    def frames(**kw):
        for clock.now in (.7, 1.6, 2.8):
            yield None
        if not returns:
            clock.now = 4.2
            yield None

    ui.loop.side_effect = frames
    assert stronghold.clear_stronghold(ui, spec) == FAILED
    assert ui.field_fight.call_count == int(returns)
    assert ui._mg_move_to.call_count == int(not returns)
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('pid', [11017, 11019, 20090, 20091, 20092, 20259, 20322])
def test_t29_route_far_markers_to_a_dry_standing_point_without_changing_identity(pid):
    import math

    from tasks.map.route.walk import load_walk

    spec = minigame_spec(pid)
    original = spec.to_route_target()
    stage = stronghold.stronghold_route_target(original)
    assert stage.key == original.key and stage.ref == original.ref and stage.region == original.region
    assert original.position == spec.pos[:2]
    nest = spec.object_world_pos(spec.objects_by_spawner(6040908, 6040909)[0])
    assert math.dist(stage.position, nest[:2]) == pytest.approx(4., abs=.01)
    assert min(math.dist(stage.position, spec.object_world_pos(g)[:2])
               for g in spec.objects_by_tag('monster')) >= 5.
    mesh = load_walk(spec.plane).mesh
    x, z = stage.position
    for p in (stage.position, (x + 1, z), (x - 1, z), (x, z + 1), (x, z - 1)):
        assert stronghold._dry_height(mesh, p) == pytest.approx(stage.height, abs=1.)
    point = stronghold.approach_point(nest, stronghold._other_interactions(spec, nest))
    path = mesh.route(stage.position, point[:2], heights=(stage.height, point[2]), radius=.6)
    assert path.status == 'mesh' and path.points and not any(hasattr(q, 'kind') for q in path.points)
    assert stronghold.stronghold_route_target(stage) is stage


@pytest.mark.parametrize('pid', [10149, 11015, 11021, 11025, 20094, 20320])
def test_t29_keep_an_unrelated_nearby_or_ambiguous_marker(pid):
    target = minigame_spec(pid).to_route_target()
    assert stronghold.stronghold_route_target(target) is target


@pytest.mark.parametrize('bad', ['water', 'overlap', 'lip', 'jump', 'detour', 'egg', 'unreachable'])
def test_t29_never_select_a_hazardous_alternate_landing(monkeypatch, bad):
    import math

    from tasks.map.route import walk
    from tasks.map.route.navmesh import WATER_TAG

    spec = minigame_spec(20090)
    original = spec.to_route_target()
    nest = spec.object_world_pos(spec.objects[0])
    mesh = Mock()
    mesh.tags = [WATER_TAG if bad == 'water' else 0, 0]
    mesh.candidates.return_value = [0, 1] if bad == 'overlap' else [0]
    mesh.contains.side_effect = lambda t, p: (
        bad != 'lip' or math.dist(p, nest[:2]) < 1. or abs(math.dist(p, nest[:2]) - 4.) < .02)
    mesh.height.side_effect = lambda t, p: nest[2] + t * 5.
    points = [nest[:2]]
    if bad == 'jump':
        points.insert(0, SimpleNamespace(kind='jump'))
    if bad == 'detour':
        points.insert(0, original.position)
    if bad == 'egg':
        monkeypatch.setattr(stronghold, '_other_interactions',
                            lambda s, p: [] if p == nest else [(p[:2], 1.3)])
    mesh.route.return_value = SimpleNamespace(status='no_route' if bad == 'unreachable' else 'mesh', points=points)
    monkeypatch.setattr(walk, 'load_walk', lambda _: SimpleNamespace(mesh=mesh))
    assert stronghold.stronghold_route_target(original) is original


def test_t29_recheck_closed_gate_even_on_a_short_nest_approach(monkeypatch):
    ui, spec, fix, _ = _scene(monkeypatch, 20090)
    nest = spec.object_world_pos(spec.objects[0])
    fix.position = (-38.56, 1195.03)
    ui.nav_flight_clear_of_gates.return_value = False
    assert not stronghold._reenter(ui, spec, nest)
    ui._mg_move_to.assert_not_called()
    ui.device.click.assert_not_called()


def _stalled_guard(monkeypatch):
    from tasks.map.route.walk import load_walk

    ui, spec, fix, _ = _scene(monkeypatch, 20090)
    fix.position = (-43.81, 1178.61)
    fix.camera = 107.
    ui.is_mounted.return_value = ui.is_flying.return_value = False
    ui.nav_walk.side_effect = load_walk
    ui.nav_flight_clear_of_gates.return_value = True
    ui.device.image[254:273, 35:53] = 0
    monkeypatch.setattr(stronghold.OCR_STRONGHOLD_GROUPS, 'ocr_single_line', lambda _: '213')
    guard = spec.object_world_pos(spec.objects_by_tag('monster')[1])
    return ui, spec, fix, guard


@pytest.mark.parametrize('bad', [
    'global', 'plane', 'moving', 'far', 'weak', 'missing', 'counter', 'found', 'timer', 'popup', 'mounted',
    'gate', 'different_floor', 'special', 'plate', 'close_combat', 'close', None,
])
def test_pl20090_only_reobserve_verified_guard_after_a_stalled_walk(monkeypatch, bad):
    from tasks.explore.minigames import camps

    ui, spec, fix, guard = _stalled_guard(monkeypatch)
    ui.loop.side_effect = lambda **kw: range(2)
    monkeypatch.setattr(camps, '_close_plate', lambda _: bad in ('close_combat', 'close'))
    if bad == 'global':
        fix.local = False
    elif bad == 'plane':
        fix.plane = 100000
    elif bad == 'moving':
        other = SimpleNamespace(**vars(fix))
        other.position = (-44.51, 1178.63)
        ui.minimap.update.side_effect = [fix, other]
    elif bad == 'far':
        fix.position = (-44.57, 1192.66)
    elif bad == 'weak':
        fix.inlier = .3
    elif bad == 'missing':
        fix.position = None
    elif bad == 'counter':
        readings = iter(['213', '113'])
        monkeypatch.setattr(stronghold.OCR_STRONGHOLD_GROUPS, 'ocr_single_line', lambda _: next(readings))
    elif bad == 'found':
        ui.device.image[282:301, 35:53] = (12, 168, 96)
    elif bad == 'popup':
        ui.appear.side_effect = lambda *a, **k: True
    elif bad == 'mounted':
        ui.is_mounted.return_value = True
    elif bad == 'gate':
        ui.nav_flight_clear_of_gates.return_value = False
    elif bad == 'different_floor':
        guard = (*guard[:2], 250.34)
    elif bad == 'special':
        ui.field_special_kibo.side_effect = [None, None, 'shiny']
    elif bad == 'plate':
        ui.field_kibo_plates.side_effect = [[], [object()]]
    elif bad == 'close_combat':
        ui.is_combo.return_value = True
    expected = {None: 'watch', 'close': 'turned', 'close_combat': SKIP, 'special': SKIP, 'plate': SKIP}
    deadline = 0. if bad == 'timer' else float('inf')
    assert stronghold._recheck_guard(ui, spec, guard, 3, deadline) == expected.get(bad, FAILED)
    if bad == 'close':
        ui.camera_set.assert_called_once_with(pytest.approx(183.3, abs=.2), threshold=20, trials=2)
    else:
        ui.camera_set.assert_not_called()
    ui.field_fight.assert_not_called()
    ui._mg_move_to.assert_not_called()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('after', ['quiet', 'protected', 'late_plate', 'lost_hud', 'bar', 'distant', 'stale'])
def test_pl20090_timeout_only_reopens_observation_not_a_long_pursuit_or_treasure(monkeypatch, after):
    from tasks.explore.minigames import camps

    ui, spec, fix, guard = _stalled_guard(monkeypatch)
    clock = SimpleNamespace(now=0.)
    monkeypatch.setattr(stronghold, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    fix.position = (-37.14, 1195.95)
    calls = []

    def move(plane, target, **kw):
        assert plane == spec.plane and not kw['allow_fly']
        calls.append(target)
        fix.position = (-44.57, 1192.66) if len(calls) == 1 else (-43.81, 1178.61)
        return len(calls) == 1

    def frames(**kw):
        if kw.get('timeout') == 5.:
            yield
            yield
            return
        for clock.now in (0., .5, 1., 3.5, 4., 9., 10., 11., 16., 21.):
            if clock.now >= 10.:
                ui.field_special_kibo.return_value = 'shiny' if after == 'protected' else None
                ui.is_combo.return_value = after in ('bar', 'distant') and not ui.field_fight.called
                if after == 'distant':
                    fix.position = (-44.57, 1192.66)
            yield

    def state(*a):
        if clock.now >= 10.:
            if after == 'lost_hud':
                return None
            if after == 'stale':
                return (1, 0)
        return 2, 0

    ui.loop.side_effect = frames
    ui._mg_move_to.side_effect = move
    ui.field_fight.return_value = 'none'
    monkeypatch.setattr(stronghold, 'progress', state)
    monkeypatch.setattr(camps, '_close_plate', lambda _: len(calls) == 2 and (
        clock.now == 9. or after == 'late_plate'))
    assert stronghold.clear_stronghold(ui, spec) == (SKIP if after in ('protected', 'late_plate') else FAILED)
    assert len(calls) == 2 and calls[-1] == guard
    assert ui.field_fight.call_count == int(after == 'bar')
    assert ui.camera_set.call_count == 2
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('after', ['four', 'one_frame', 'three', 'lost'])
def test_pl11017_reobserve_from_444cm_but_never_count_three_of_four_as_clear(monkeypatch, after):
    from tasks.map.route.walk import load_walk

    ui, spec, fix, _ = _scene(monkeypatch, 11017)
    fix.position = (-723.26, 22.73)
    fix.camera = 131.
    ui.is_mounted.return_value = ui.is_flying.return_value = False
    ui.nav_walk.side_effect = load_walk
    ui.nav_flight_clear_of_gates.return_value = True
    ui._mg_move_to.return_value = False
    ui.loop.side_effect = lambda **kw: range(2 if kw.get('timeout') == 5. else 4)
    # W's two local fixes agreed at 3/4, 0/1 on the 118.58m surface.
    # Only later new evidence may send control to the treasure checks.
    ui.device.image[254:273, 35:53] = 0
    readings = iter(['314'] * 4 + {
        'four': ['414', '414'], 'one_frame': ['414', '314'], 'three': ['314', '314'], 'lost': ['', ''],
    }[after])

    def groups(image):
        value = next(readings)
        image[254:273, 35:53] = (12, 168, 96) if value == '414' else 0
        return value

    monkeypatch.setattr(stronghold.OCR_STRONGHOLD_GROUPS, 'ocr_single_line', groups)
    claim = Mock(return_value=FAILED)
    monkeypatch.setattr(stronghold, '_claim', claim)
    assert stronghold.clear_stronghold(ui, spec) == FAILED
    assert claim.call_count == int(after == 'four')
    # 12-20 12:02: a walk the spawn does not reach is followed by a flight there (11017 has its reach)
    assert [c.kwargs['allow_fly'] for c in ui._mg_move_to.call_args_list] == [False, True]
    assert all(c.args[1] == (-720.72, 26.37, 119.26) for c in ui._mg_move_to.call_args_list)
    ui.field_fight.assert_not_called()
    ui.device.click.assert_not_called()


def test_sweep_checks_gate_at_both_the_original_marker_and_the_adjusted_stance(tmp_path, monkeypatch):
    from module.config.config_file import ConfigFile
    from tasks.explore.minigames import runner
    from tasks.map.route.record import RouteRecord

    ui = runner.WorldMinigames.__new__(runner.WorldMinigames)
    ui.mg_rest_enabled = False
    ui._region_options = lambda: (None, None, False)
    ui.nav_fly_has_stamina = False
    ui.nav_fly_plane_allowed = lambda plane: True
    targets = [minigame_spec(i).to_route_target() for i in (20090, 20259)]
    alternate = stronghold.stronghold_route_target(targets[1])
    assert alternate.position != targets[1].position
    closed = {targets[0].position, alternate.position}
    ui.nav_gates_closed = lambda _: [SimpleNamespace(covers=lambda x, z: (x, z) in closed)]
    ui.bigmap_plane_set = lambda _: pytest.fail('must not travel into a closed region')
    visited = []

    def adjust(target):
        visited.append(target.key)
        return alternate

    monkeypatch.setattr(runner, 'minigame_targets', lambda *a, **k: targets)
    monkeypatch.setattr(stronghold, 'stronghold_route_target', adjust)
    record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
    ui.sweep_minigame_types([29], planes=[101000], record=record)
    assert visited == [targets[1].key]
    assert not record.entries


@pytest.mark.parametrize('bad', [
    'heading', 'treasure_label', 'missing_groups', 'wrong_groups', 'wrong_total', 'missing_treasure',
    'wrong_treasure', 'green_groups', 'green_treasure', 'missing_tick', 'other_language', None,
])
def test_pl20322_sunlit_rock_only_replaces_the_heading_match(monkeypatch, bad):
    from module.base.button import get_button

    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    title = stronghold.MG_SUBMAP_CHALLENGE_CHECK
    label = stronghold.MG_STRONGHOLD_TREASURE
    header = get_button(title).templates[0]
    x, y, right, bottom = header.area
    # A bright/dark split through the white title, as on W frames
    # 81–86. Preserve the glyph shapes but not the original background.
    crop = frame[y:bottom, x:right]
    crop[:, :34] = (189, 171, 148)
    if bad != 'heading':
        crop[header.image.min(axis=2) >= 215] = 245
    if bad != 'treasure_label':
        treasure = get_button(label).templates[0]
        x, y, right, bottom = treasure.area
        frame[y:bottom, x:right] = treasure.image
    if bad == 'green_groups':
        frame[254:273, 35:53] = (12, 168, 96)
    if bad == 'green_treasure':
        frame[282:301, 35:53] = (12, 168, 96)
    if bad == 'other_language':
        monkeypatch.setattr(stronghold, 'game_lang', lambda: 'jp')
    ui = runner.WorldMinigames.__new__(runner.WorldMinigames)
    ui.device = SimpleNamespace(image=frame, stuck_record_add=lambda b: None)
    assert not ui.appear(title, similarity=.75)
    assert ui.match_white(title, threshold=215, similarity=.90) is (bad != 'heading')
    groups = {'missing_groups': '', 'wrong_groups': '4/3', 'wrong_total': '0/4', 'missing_tick': '3/3'}
    found = {'missing_treasure': '', 'wrong_treasure': '0/2'}
    monkeypatch.setattr(stronghold.OCR_STRONGHOLD_GROUPS, 'ocr_single_line', lambda _: groups.get(bad, '013'))
    monkeypatch.setattr(stronghold.OCR_STRONGHOLD_TREASURE, 'ocr_single_line', lambda _: found.get(bad, '0/1'))
    # PL20094 12-19 06:47: the heading is not required, the label, both counts and the ticks are
    assert stronghold.progress(ui, 3) == ((0, 0) if bad in (None, 'heading', 'other_language') else None)


def _rock_scene(monkeypatch):
    from tasks.map.route.walk import load_walk

    ui, spec, fix, _ = _scene(monkeypatch, 20320)
    fix.position = (319.41, -119.07)
    fix.camera = 37.
    ui.is_mounted.return_value = ui.is_flying.return_value = False
    ui.nav_walk.side_effect = load_walk
    ui.nav_flight_clear_of_gates.return_value = True
    ui.device.image[254:273, 35:53] = 0
    monkeypatch.setattr(stronghold.OCR_STRONGHOLD_GROUPS, 'ocr_single_line', lambda _: '1/2')
    return ui, spec, fix


@pytest.mark.parametrize('bad', [
    'other', 'stale_view', 'budget', 'mounted', 'flying', 'distant', 'moving', 'lost', 'global', 'plane',
    'blocked', 'water', 'wrong_layer', 'missing', 'changed', 'dialog', 'combat', 'wild', 'special',
    'move_failed', 'false_arrival', 'late_wild', 'late_special', 'late_bar', 'late_dialog', 'late_counter', None,
])
def test_pl20320_short_look_back_requires_two_safe_fixes_on_both_sides(monkeypatch, bad):
    from tasks.explore.minigames import camps

    ui, spec, fix = _rock_scene(monkeypatch)
    ui.loop.side_effect = lambda **kw: range(2)
    prior = (317.82, -118.98)
    if bad == 'other':
        spec = minigame_spec(20322)
    elif bad == 'stale_view':
        prior = (331.68, -105.16)
    elif bad == 'mounted':
        ui.is_mounted.return_value = True
    elif bad == 'flying':
        ui.is_flying.return_value = True
    elif bad == 'distant':
        fix.position = (339.35, -108.26)
    elif bad == 'moving':
        other = SimpleNamespace(**vars(fix))
        other.position = (319.9, -119.07)
        ui.minimap.update.side_effect = [fix, other]
    elif bad == 'lost':
        fix.position = None
    elif bad == 'global':
        fix.local = False
    elif bad == 'plane':
        fix.plane = 100000
    elif bad == 'blocked':
        ui.nav_flight_clear_of_gates.return_value = False
    elif bad == 'water':
        line = SimpleNamespace(is_blocked=False, steep=False, water=1.)
        monkeypatch.setattr(ui.nav_walk(spec.plane), 'line', lambda *a: line)
    elif bad == 'wrong_layer':
        original = stronghold._dry_height
        monkeypatch.setattr(stronghold, '_dry_height', lambda m, p: 264. if 316. < p[0] < 318. else original(m, p))
    elif bad == 'missing':
        monkeypatch.setattr(stronghold, 'progress', lambda *a: None)
    elif bad == 'changed':
        states = iter([(1, 0), (0, 0)])
        monkeypatch.setattr(stronghold, 'progress', lambda *a: next(states))
    elif bad == 'dialog':
        ui.appear.side_effect = lambda *a, **k: True
    elif bad == 'combat':
        ui.is_combo.return_value = True
    elif bad == 'wild':
        ui.field_kibo_plates.return_value = [object()]
    elif bad == 'special':
        ui.field_special_kibo.return_value = 'shiny'
    elif bad == 'late_wild':
        monkeypatch.setattr(camps, '_close_plate', lambda _: ui._mg_move_to.called)

    def move(plane, point, **kw):
        assert plane == spec.plane and point == pytest.approx((315., -115., 245.46), abs=.02)
        assert not kw['allow_fly'] and kw['speed'] == 'walk' and kw['timeout'] <= 7.
        if bad != 'false_arrival':
            fix.position = point[:2]
        if bad == 'late_special':
            ui.field_special_kibo.return_value = 'shiny'
        elif bad == 'late_bar':
            monkeypatch.setattr(stronghold, 'enemy_bars', lambda _: [object()])
        elif bad == 'late_dialog':
            ui.appear.side_effect = lambda *a, **k: True
        elif bad == 'late_counter':
            monkeypatch.setattr(stronghold, 'progress', lambda *a: (1, 1))
        return bad != 'move_failed'

    ui._mg_move_to.side_effect = move
    deadline = 0 if bad == 'budget' else float('inf')
    assert stronghold._rock_lookout(ui, spec, prior, deadline) == ('watch' if bad is None else FAILED)
    assert ui._mg_move_to.call_count == int(bad in (None, 'move_failed', 'false_arrival') or bad.startswith('late_'))
    if bad is None:
        ui.camera_set.assert_called_once_with(pytest.approx(144.7, abs=.2), threshold=20, trials=2)
    else:
        ui.camera_set.assert_not_called()
    ui.device.click.assert_not_called()
    ui.field_fight.assert_not_called()


@pytest.mark.parametrize('after', [
    'quiet', 'late_bar', 'wild', 'lost', 'single_clear', 'confirmed', 'active', 'single_bar', 'no_bars',
    'active_then_wild',
])
def test_pl20320_field_win_at_one_of_two_only_allows_a_single_lookout(monkeypatch, after):
    ui, spec, fix = _rock_scene(monkeypatch)
    clock = SimpleNamespace(now=0.)
    monkeypatch.setattr(stronghold, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    calls = []

    def move(plane, point, **kw):
        calls.append(point[:2])
        assert len(calls) <= 2
        fix.position = point[:2]
        return True

    def frames(**kw):
        if kw.get('timeout') == 5.:
            yield
            yield
            return
        for clock.now in (0., .5, 1., 4., 5., 6., 7., 8., 9., 10., 11., 12., 13., 16.):
            if not calls:
                fix.position = (329.29, -108.26)
            if clock.now == 6.:
                fix.position = (317.82, -118.98)
            if clock.now == 7.:
                fix.position = (319.41, -119.07)
            if (clock.now >= 9. and after == 'wild') or (clock.now >= 11. and after == 'active_then_wild'):
                ui.field_kibo_plates.return_value = [object()]
            yield

    def state(*a):
        if clock.now >= 9.:
            if after == 'lost':
                return None
            if after == 'confirmed' or (after == 'single_clear' and clock.now == 9.):
                return 2, 0
        return (1, 0) if clock.now >= 5. else (0, 0)

    def win(**kwargs):
        assert kwargs['shiny_action'] == 'abort' and not kwargs['provoke']
        return 'win'

    ui.loop.side_effect = frames
    ui._mg_move_to.side_effect = move
    ui.field_fight.side_effect = win
    ui.is_combo.side_effect = lambda: clock.now == 6. or (
        clock.now >= 9. and after in ('active', 'active_then_wild', 'single_bar', 'no_bars'))

    def bars(_):
        if (clock.now >= 9. and after in ('active', 'active_then_wild', 'late_bar')
                or after == 'single_bar' and clock.now == 10.):
            return [object()]
        return []

    monkeypatch.setattr(stronghold, 'enemy_bars', bars)
    monkeypatch.setattr(stronghold, 'progress', state)
    check_route = Mock(return_value=False)
    monkeypatch.setattr(stronghold, '_rock_reward_approach', check_route)
    claim = Mock(return_value=FAILED)
    monkeypatch.setattr(stronghold, '_claim', claim)
    assert stronghold.clear_stronghold(ui, spec) == (SKIP if after in ('wild', 'active_then_wild') else FAILED)
    assert calls == [(331.68, -105.16), (315., -115.)]
    assert ui.camera_set.call_count == 2
    assert check_route.call_count == int(after == 'confirmed')
    # 12-19: a refused rock approach falls through to the claim after the clear
    assert claim.call_count == int(after == 'confirmed')
    assert ui.field_fight.call_count == (2 if after == 'active' else 1)
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('bad', [
    'lower', 'ambiguous', 'no_flight', 'glider', 'unknown', 'gate', 'roof', 'lost', 'combat', 'wild',
    'lost_progress', 'still_active', 'already_above', None,
])
def test_pl20320_clear_needs_verified_upper_ground_before_walking_to_the_egg_free_side(monkeypatch, bad):
    ui, spec, fix = _rock_scene(monkeypatch)
    target = spec.object_world_pos(spec.objects_by_spawner(6040909, 6040908)[0])
    point = stronghold.approach_point(target, stronghold._other_interactions(spec, target))
    pad = (332.5, -115.)
    fix.position = pad if bad == 'already_above' else (315., -115.)
    ui.nav_fly_has_stamina = bad == 'glider'
    ui._fly_plane_confirmed_set.return_value = set() if bad == 'unknown' else {spec.plane}
    ui.collectible_flight_enabled.return_value = bad != 'no_flight'
    ui.nav_gate_at.return_value = True if bad == 'gate' else None
    ui._nav_target_has_roof.return_value = bad == 'roof'
    ui.nav_flight_profile.return_value = (245.46, 264.89, 269.05)
    ui._should_fly_shortcut.return_value = True
    ui.nav_fly_allowed.return_value = True
    mesh = ui.nav_walk(spec.plane).mesh
    assert stronghold._dry_height(mesh, point[:2]) is None
    assert mesh.route((315., -115.), point[:2], heights=(245.46, target[2]), radius=.65).status == 'no_route'
    assert mesh.route(pad, point[:2], heights=(264.89, target[2]), radius=.65).status == 'mesh'

    def fly(wp, end):
        assert wp.position == pad and wp.height == pytest.approx(264.89, abs=.02)
        assert wp.precise and end and not wp.expected_end[0]()
        if bad == 'lower':
            fix.position = (339.35, -108.26)
        elif bad == 'ambiguous':
            fix.position = (333.5, -115.)
        else:
            fix.position = pad
        if bad == 'combat':
            ui.is_combo.return_value = True
            assert wp.expected_end[0]()
        elif bad == 'wild':
            ui.field_kibo_plates.return_value = [object()]
            assert wp.expected_end[0]()
        return ['lost'] if bad == 'lost' else ['arrive']

    def state(*a):
        if bad == 'lost_progress' and ui._goto_fly.called:
            return None
        return (2, int(ui.device.click.called and bad != 'still_active'))

    def walk(plane, p, **kw):
        assert plane == spec.plane and p == point and not kw['allow_fly']
        assert fix.position == pad
        fix.position = p[:2]
        return True

    monkeypatch.setattr(stronghold, 'progress', state)
    ui._goto_fly.side_effect = fly
    ui._mg_move_to.side_effect = walk
    success = bad in (None, 'already_above')
    # 12-19: whatever the rock approach refuses, the claim after the clear decides (claim_cleared, tested on its own)
    real = stronghold.claim_cleared
    placed = success or bad == 'still_active'
    monkeypatch.setattr(stronghold, 'claim_cleared', lambda *a: real(*a) if placed else 'claimed')
    expected = DONE if success else FAILED if bad == 'still_active' else 'claimed'
    assert stronghold.clear_stronghold(ui, spec) == expected
    grounded = ('already_above', 'no_flight', 'glider', 'unknown', 'gate', 'roof')
    assert ui._goto_fly.call_count == int(bad not in grounded)
    assert ui._mg_move_to.call_count == ui.device.click.call_count == int(placed)
    ui.field_fight.assert_not_called()


@pytest.mark.parametrize('pid,levels,skip', [
    (20091, None, True), (20091, [50, 52, 48], True), (20091, [56, 55, 57], False),
    (20092, [56, 55, 57], True), (20092, [65, 64, 63], False),
])
def test_wolf_strongholds_wait_for_a_squad_near_their_level(monkeypatch, pid, levels, skip):
    from tasks.combat import squad_record

    ui, spec, *_ = _scene(monkeypatch, pid)
    monkeypatch.setattr(squad_record, 'squad_levels', lambda config: levels)
    assert bool(stronghold._team_short(ui, spec)) is skip
    if skip:
        assert stronghold.clear_stronghold(ui, spec) == SKIP
        ui.field_fight.assert_not_called()
        ui._mg_move_to.assert_not_called()


def test_squad_record_round_trip_and_age(tmp_path, monkeypatch):
    from tasks.combat import squad_record

    store = {}

    class File:
        def __init__(self, config, name):
            assert name == 'squad'

        def exists(self):
            return bool(store)

        def load(self):
            return dict(store)

        def save(self, data):
            store.clear()
            store.update(data)

    monkeypatch.setattr(squad_record, 'ConfigFile', File)
    assert squad_record.squad_levels('apc') is None
    squad_record.squad_save('apc', [60, 0, 58], now=1000)
    assert squad_record.squad_levels('apc', now=1000 + 3600) == [60, 58]
    assert squad_record.squad_levels('apc', now=1000 + squad_record.SQUAD_FRESH + 1) is None


def test_pl11020_sweeps_for_the_flying_group_before_failing(monkeypatch):
    from tasks.explore.minigames import stronghold_provoke

    ui, spec, fix, _ = _scene(monkeypatch, 11020)
    fix.camera = 281.
    monkeypatch.setattr(stronghold, 'progress', lambda *args: (0, 0))
    monkeypatch.setattr(stronghold, '_objectives', lambda *args: (0, 0))
    ui.loop.side_effect = lambda **kw: range(60)
    clock = SimpleNamespace(now=0.)

    def monotonic():
        clock.now += .4
        return clock.now

    monkeypatch.setattr(stronghold, 'time', SimpleNamespace(monotonic=monotonic))
    calls = []
    monkeypatch.setattr(stronghold_provoke, 'sweep_for_group', lambda *args: calls.append(args[1].id) or FAILED)
    assert stronghold.clear_stronghold(ui, spec) == FAILED
    # 12-16 22:37:48: a failed first sweep is followed by the second one
    assert calls == [11020] * stronghold.SWEEPS
    ui.device.click.assert_not_called()
