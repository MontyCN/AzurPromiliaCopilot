"""Regression cases for T26/T28, including the failed PL11005 detour and the five-Dulu layout."""
import math
from types import SimpleNamespace

import pytest

from assets.explore.asset import MG_SUBMAP_CHALLENGE_CHECK
from assets.story.asset import STORY_HIDE, STORY_SKIP
# Imported before any test patches tasks.combat.enemy.enemy_bars: a module first imported under that patch
# keeps the fake for the rest of the session (it broke test_cage_route's bank walk).
from tasks.explore.minigames import cage_waterfall  # noqa: F401
from tasks.explore.minigames import escort
from tasks.explore.minigames.data import minigame_spec, minigame_specs
from tasks.explore.minigames.runner import WorldMinigames
from tasks.map.world.world import DONE, FAILED, SKIP


def _ui(spec):
    ui = WorldMinigames.__new__(WorldMinigames)
    ui.minimap = SimpleNamespace(position=spec.pos[:2])
    ui.minimap.update = lambda *a, **kw: SimpleNamespace(position=ui.minimap.position, similarity=.95, inlier=.8)
    ui.device = SimpleNamespace(image=None)
    ui.is_in_main = lambda: True
    ui.is_field_combat = lambda: False
    ui.is_flying = lambda: False
    ui.is_mounted = lambda: False
    ui.appear = lambda button: button == MG_SUBMAP_CHALLENGE_CHECK
    ui.match_white = lambda *a, **kw: False
    ui.loop = lambda **kwargs: range(4)
    ui._mg_dismount = lambda: None
    ui.field_special_kibo = lambda: None
    ui.camera_set = lambda *a, **kw: True
    ui.moves = []
    ui.fights = []
    ui.prompts = []
    ui.device.click = ui.prompts.append
    ui.is_auto_fighting = lambda: False
    ui.interact_rows = lambda keyword: [SimpleNamespace(ocr_text='打开', button='cage', center=(810, 364))]

    def move(plane, pos, **kw):
        assert plane == spec.plane and not kw['allow_fly'] and not ui.map_mount
        ui.minimap.position = pos[:2]
        ui.moves.append(pos)
        return True

    def fight(**kw):
        assert kw['shiny_action'] == 'abort'
        ui.fights.append(ui.minimap.position)
        return 'win'

    ui._mg_move_to = move
    ui.field_fight = fight
    ui._mg_trigger_prompt = lambda _s, **kw: ui.prompts.append(kw['keywords']) or '对话'
    ui.interact_until_gone = lambda *a, **kw: True
    return ui


@pytest.mark.parametrize('first,second', [(True, True), (True, False), (False, True), (False, False)])
def test_t28_11004_obscured_header_requires_both_goal_labels_and_verified_counters(monkeypatch, first, second):
    ui = _ui(minigame_spec(11004))
    ui.appear = lambda a: ((first and a == escort.MG_RESCUE_GOAL) or (second and a == escort.MG_RESCUE_ESCORT))
    monkeypatch.setattr(escort.OCR_RESCUED, 'ocr_single_line', lambda _: (0, 1, 1))
    monkeypatch.setattr(escort.OCR_ESCORTED, 'ocr_single_line', lambda _: (0, 1, 1))
    assert escort._escort_progress(ui) == ((0, 0) if first and second else None)
    assert not escort.escort_hud(ui)
    monkeypatch.setattr(escort.OCR_ESCORTED, 'ocr_single_line', lambda _: (1, 0, 1))
    assert escort._escort_progress(ui) is None
    assert not ui.prompts


def test_t28_two_valid_reads_required(monkeypatch):
    ui = _ui(minigame_spec(11006))
    samples = iter([(1, 0, 1), (0, 0, 0), (0, 1, 1), (0, 1, 1)])
    monkeypatch.setattr(escort.OCR_RESCUED, 'ocr_single_line', lambda _: next(samples))
    monkeypatch.setattr(escort.OCR_ESCORTED, 'ocr_single_line', lambda _: (0, 1, 1))
    assert escort._escort_progress(ui) == (0, 0)
    # Impossible combination: arrived without having been rescued.
    monkeypatch.setattr(escort.OCR_RESCUED, 'ocr_single_line', lambda _: (0, 1, 1))
    monkeypatch.setattr(escort.OCR_ESCORTED, 'ocr_single_line', lambda _: (1, 0, 1))
    assert escort._escort_progress(ui) is None


def test_t28_pl20085_slash_in_the_delivery_counter_is_not_a_completed_rescue():
    assert escort.OCR_ESCORTED.format_result('011') == (0, 1, 1)
    assert escort.OCR_RESCUED.format_result('0 / 1') == (0, 1, 1)
    assert escort.OCR_RESCUED.format_result('1/1') == (1, 0, 1)
    for bad in ('11', '111', '1011'):
        assert escort.OCR_RESCUED.format_result(bad) == (0, 0, 0)


@pytest.mark.parametrize('bad', ['flying', 'mounted', 'unknown', 'drift', 'dialog', 'protected', 'late', None])
def test_t28_pl20402_requires_a_nearby_grounded_fix_after_landing(monkeypatch, bad):
    spec = minigame_spec(20402)
    ui = _ui(spec)
    trigger = spec.object_world_pos(spec.objects_by_tag('trigger02')[0])
    land = []
    ui.ensure_on_foot = lambda: land.append(True) or True
    ui.is_flying = lambda: not land or bad == 'flying'
    ui.is_mounted = lambda: bad == 'mounted'
    ui.field_special_kibo = lambda: 'special' if bad == 'protected' and land else None
    ui.appear = lambda _: bad == 'dialog'
    pos = trigger[:2] if bad != 'drift' else (trigger[0] + 8, trigger[1])
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=pos, local=bad != 'unknown', similarity=.97, inlier=.75, plane=spec.plane)
    if bad == 'late':
        ui.loop = lambda **kw: range(1)
    observations = []
    monkeypatch.setattr(escort, '_escort_progress', lambda *a, **k: observations.append(len(land)) or (0, 0))
    ui.field_fight = lambda **kw: ui.fights.append(kw) or 'retreat'
    assert ui.solve_t28_chick_escort(spec) == FAILED
    assert land == ([] if bad == 'dialog' else [True])
    assert observations == ([] if bad else [1])
    assert bool(ui.fights) == (bad is None)
    assert not ui.prompts and ui.map_mount


@pytest.mark.parametrize('pl', [20084, 20087, 20400])
def test_t28_bright_background_keeps_double_counter_gate(pl, monkeypatch):
    spec = minigame_spec(pl)
    ui = _ui(spec)
    assert spec.objects_by_tag('qibo01')[0].spawner == 279
    assert spec.objects_by_tag('qibo02')[0].spawner == 281
    ui.appear = lambda _btn: False
    ui.match_white = lambda btn, **kw: btn == MG_SUBMAP_CHALLENGE_CHECK and kw['threshold'] == 215
    rows = iter([(0, 0, 0), (0, 1, 1), (0, 1, 1)])
    monkeypatch.setattr(escort.OCR_RESCUED, 'ocr_single_line', lambda _: next(rows))
    monkeypatch.setattr(escort.OCR_ESCORTED, 'ocr_single_line', lambda _: (0, 1, 1))
    assert escort._escort_progress(ui) == (0, 0)
    ui.match_white = lambda *a, **kw: False
    assert escort._escort_progress(ui) is None


def test_t28_pl20087_waits_for_two_fresh_fixes_after_fight():
    ui = _ui(minigame_spec(20087))
    ui.appear = lambda _: False
    headings = iter([True, False, True, True])
    ui.match_white = lambda *a, **kw: next(headings)
    positions = iter([(255.0, 371.7), (254.9, 371.6), (254.8, 371.5)])
    ui.minimap.update = lambda *a, **kw: SimpleNamespace(position=next(positions), similarity=.96, inlier=.8)
    assert escort._cage_position(ui) == (254.8, 371.5)


def test_t28_waits_for_rescue_after_cage_interaction(monkeypatch):
    ui = _ui(minigame_spec(11006))
    samples = iter([(0, 1, 1), (0, 1, 1), (1, 0, 1), (1, 0, 1)])
    monkeypatch.setattr(escort.OCR_RESCUED, 'ocr_single_line', lambda _: next(samples))
    monkeypatch.setattr(escort.OCR_ESCORTED, 'ocr_single_line', lambda _: (0, 1, 1))
    assert escort._escort_progress(ui, wait_rescue=True) == (1, 0)


def test_t28_rescue_required_before_escort(monkeypatch):
    spec = minigame_spec(11006)
    ui = _ui(spec)
    monkeypatch.setattr(escort, '_escort_progress', lambda *a, **kw: (0, 0))
    assert ui.solve_t28_chick_escort(spec) == FAILED
    assert ui.moves == [spec.object_world_pos(spec.objects_by_tag(t)[0]) for t in ('trigger02', 'outCagePoint')]
    assert len(ui.fights) == 1
    assert ui.prompts == ['cage']
    assert ui.map_mount and not ui.chest_count


def test_t28_only_open_cage_at_the_exit_with_two_identical_readings():
    spec = minigame_spec(11006)
    ui = _ui(spec)
    points = {o.tag: spec.object_world_pos(o) for o in spec.objects}
    ui.minimap.position = points['trigger03'][:2]
    assert not escort._open_cage(ui, points)
    ui.minimap.position = points['outCagePoint'][:2]
    replies = iter(['打开', '打开宝箱', '糖心包菜', '糖心包菜'])
    ui.interact_rows = lambda _: [SimpleNamespace(ocr_text=next(replies), center=(811, 364), button='cage')]
    assert not escort._open_cage(ui, points)
    ui.is_auto_fighting = lambda: True
    assert not escort._open_cage(ui, points)
    assert not ui.prompts


def test_t28_pl11006_reacquires_after_moving_through_the_cage_and_walks_back():
    spec = minigame_spec(11006)
    ui = _ui(spec)
    points = {o.tag: spec.object_world_pos(o) for o in spec.objects}
    fixes = iter([(482.4, -5.9), (482.4, -5.9), (491.5, -10.1), (495, -14.9), (495, -14.9),
                  (491.38, -10.17), (491.38, -10.17)])
    ui.minimap.update = lambda *a, **kw: SimpleNamespace(position=next(fixes), similarity=.95, inlier=.8)
    ui._mg_move_to = lambda _, pos, **kw: ui.moves.append((pos, kw.get('speed', 'run'))) or True
    angles = []
    ui.camera_set = lambda deg, **kw: angles.append(deg) or True
    assert escort._approach_cage(ui, spec, points)
    assert ui.moves == [(points['outCagePoint'], 'run'), (points['outCagePoint'], 'walk')]
    assert len(angles) == 1 and 15 < angles[0] < 25


@pytest.mark.parametrize('label,combat,expected', [('打开', False, True), ('打开宝箱', False, False),
                                                   ('打开', True, False)])
def test_t28_pl11011_stationary_cage_prompt_survives_camera_oscillation(label, combat, expected):
    spec = minigame_spec(11011)
    ui = _ui(spec)
    points = {o.tag: spec.object_world_pos(o) for o in spec.objects}
    ui.minimap.position = (-195.43, 462.19)
    ui.camera_set = lambda *a, **k: False
    ui.is_field_combat = lambda: combat
    ui.interact_rows = lambda _: [SimpleNamespace(ocr_text=label, center=(810, 364), button='cage')]
    assert escort._approach_cage(ui, spec, points) is expected
    assert not ui.moves and not ui.prompts
    assert escort._open_cage(ui, points) is expected
    assert ui.prompts == (['cage'] if expected else [])


def test_t28_exit_can_be_outside_interaction_range(monkeypatch):
    spec = minigame_spec(11006)
    ui = _ui(spec)
    points = {o.tag: spec.object_world_pos(o) for o in spec.objects}
    ui.minimap.position = (491.2, -10.62)
    assert math.dist(ui.minimap.position, points['cage'][:2]) > 2.
    monkeypatch.setattr(escort, '_escort_progress', lambda ui: (0, 0))
    with escort.on_foot(ui):
        assert escort._close_cage_gap(ui, spec, points)
        assert math.dist(ui.moves[0][:2], points['cage'][:2]) == pytest.approx(1.65)
        assert not escort._close_cage_gap(ui, spec, points)
    assert not ui.prompts


def test_t28_camera_reacquired_after_combat_and_one_missed_approach():
    spec = minigame_spec(11006)
    ui = _ui(spec)
    points = {o.tag: spec.object_world_pos(o) for o in spec.objects}
    fixes = iter([(488.6, -17.6)] * 2 + [(489.2, -19)] * 2 + [(491.38, -10.17)] * 2)
    ui.minimap.update = lambda *a, **k: SimpleNamespace(position=next(fixes), camera=179., similarity=.95, inlier=.8)
    ui.map_camera = 21.
    ui.is_field_combat = lambda: False
    ui._mg_move_to = lambda *a, **kw: ui.moves.append((ui.map_camera, kw.get('speed', 'run'))) or len(ui.moves) == 2
    assert escort._approach_cage(ui, spec, points)
    assert ui.moves == [(176., 'walk'), (176., 'run')]


def test_t28_missing_hud_or_failed_move_never_fights(monkeypatch):
    spec = minigame_spec(11006)
    ui = _ui(spec)
    monkeypatch.setattr(escort, '_escort_progress', lambda *a, **kw: None)
    assert ui.solve_t28_chick_escort(spec) == FAILED
    monkeypatch.setattr(escort, '_escort_progress', lambda *a, **kw: (0, 0))
    ui._mg_move_to = lambda *a, **kw: False
    assert ui.solve_t28_chick_escort(spec) == FAILED
    assert not ui.fights and not ui.prompts and ui.map_mount


@pytest.mark.parametrize('bad', ['wrong_progress', None])
def test_t28_20402_already_under_guard_lock_rechecks_in_place(monkeypatch, bad):
    from tasks.explore.minigames import camps

    spec = minigame_spec(20402)
    ui = _ui(spec)
    ui.is_mounted = lambda: False
    ui.device.image = object()
    ui.appear = lambda a: a in (escort.MG_RESCUE_GOAL, escort.MG_RESCUE_ESCORT) or (
        bad == 'overlay' and a == escort.POPUP_CONFIRM)
    ui.field_kibo_plates = lambda: [object()] if bad == 'plate' else []
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=(738.16, 713.5), local=bad != 'lost', similarity=.72, inlier=.78, plane=spec.plane)
    if bad == 'one_frame':
        ui.loop = lambda **kw: range(1)
    monkeypatch.setattr(camps, '_close_plate', lambda _: False)
    monkeypatch.setattr(escort, '_guard_signal', lambda _: True)
    monkeypatch.setattr(escort, '_escort_progress', lambda _: (1, 0) if bad == 'wrong_progress' else (0, 0))
    ui.field_fight = lambda **kw: ui.fights.append(kw) or 'timeout'
    assert ui.solve_t28_chick_escort(spec) == FAILED
    assert ui.fights == ([] if bad else [{'timeout': 140, 'provoke': False, 'shiny_action': 'abort'}])
    assert not ui.moves and not ui.prompts and not ui.chest_count


def test_t28_20399_approach_the_trigger_without_moving_the_cage_or_record():
    from tasks.explore.minigames.cage_route import _clear_pad
    from tasks.map.route.walk import load_walk

    spec = minigame_spec(20399)
    original = spec.to_route_target()
    stage = escort.escort_route_target(original)
    assert stage.position == spec.object_world_pos(spec.objects_by_tag('trigger02')[0])[:2]
    assert stage.position == (904.4, 1083.14)
    assert stage.height == pytest.approx(225.57, abs=.02)
    assert original.position == (909.228, 1080.604)
    assert (stage.key, stage.ref, stage.region) == (original.key, original.ref, original.region)
    assert _clear_pad(load_walk(spec.plane), stage.position, stage.height)
    assert escort.escort_route_target(stage) is stage
    for other in (11004, 20398, 20401, 20402):
        target = minigame_spec(other).to_route_target()
        assert escort.escort_route_target(target) is target


@pytest.mark.parametrize('bad', ['jp', 'ambiguous', 'no_floor', 'water', 'wall', 'hazard', 'blocked'])
def test_t28_20399_keep_original_route_when_landing_is_unverified(monkeypatch, bad):
    from dataclasses import replace

    import numpy as np

    from tasks.explore.minigames import cage_route, data
    from tasks.map.route import planner, target, walk

    spec = minigame_spec(20399)
    original = spec.to_route_target()
    if bad == 'jp':
        monkeypatch.setattr(escort, 'game_lang', lambda: 'jp')
    elif bad == 'ambiguous':
        extra = spec.objects_by_tag('trigger02')[0]
        monkeypatch.setattr(data, 'minigame_spec', lambda _: replace(spec, objects=(*spec.objects, extra)))
    elif bad == 'no_floor':
        monkeypatch.setattr(cage_route, '_floor', lambda *a: None)
    elif bad == 'water':
        monkeypatch.setattr(cage_route, '_clear_pad', lambda *a: False)
    elif bad == 'wall':
        monkeypatch.setattr(planner, 'airwall_crossing_mask', lambda *a: np.array([[True, False]]))
    elif bad == 'hazard':
        monkeypatch.setattr(target, 'select_targets', lambda *a, **k: [SimpleNamespace(position=(905., 1084.))])
    else:
        monkeypatch.setattr(walk.load_walk(spec.plane).mesh, 'route',
                            lambda *a, **kw: SimpleNamespace(status='no_route'))
    assert escort.escort_route_target(original) is original


@pytest.mark.parametrize('at_trigger', [False, True])
def test_t28_20399_sweep_respects_gates_at_both_locations(monkeypatch, at_trigger):
    from tasks.explore.minigames import runner

    ui = WorldMinigames.__new__(WorldMinigames)
    ui.mg_rest_enabled = False
    ui._region_options = lambda: (None, None, False)
    ui.nav_fly_has_stamina = False
    ui.nav_fly_plane_allowed = lambda plane: True
    original = minigame_spec(20399).to_route_target()
    blocked = (904.4, 1083.14) if at_trigger else original.position
    ui.nav_gates_closed = lambda _: [SimpleNamespace(covers=lambda x, z: (x, z) == blocked)]
    ui.bigmap_plane_set = lambda _: pytest.fail('must not leave for a closed rescue site')
    monkeypatch.setattr(runner, 'minigame_targets', lambda *a, **k: [original])
    ui.sweep_minigame_types([28], planes=[101000], record=SimpleNamespace(filter=lambda targets: targets))


@pytest.mark.parametrize('pl,start', [(11004, (-462.82, -190.59)), (20399, (904.4, 1083.14))])
@pytest.mark.parametrize('bad', ['special', 'rescued', 'escorted', None])
def test_t28_11004_and_20399_engaged_arrival_fights_where_it_stands(monkeypatch, pl, start, bad):
    # 06:22:21 PL20399: guards and wild kibo fought around the trigger. The old arrival
    # review refused on that very fight. Any active rescue with engaged guards is fought.
    from dataclasses import replace

    import numpy as np

    spec = minigame_spec(pl)
    if bad == 'other_board':
        spec = replace(spec, id=11005)
    elif bad == 'wrong_group':
        spec = replace(spec, objects=tuple(replace(o, expand_id=1769) if o.tag == 'group01' else o
                                           for o in spec.objects))
    ui = _ui(spec)
    ui.minimap.position = start
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    frame = 0

    def frames(**kw):
        nonlocal frame
        for _ in range(1 if bad == 'one_frame' else 2):
            frame += 1
            if bad != 'frozen':
                ui.device.image[120, 240] = frame
            yield None

    def update(*a, **kw):
        point = ui.minimap.position
        if frame == 2:
            point = {'drift': (start[0] + .5, start[1]),
                     'wrong_spawn': (-463.62, -189.65) if pl == 11004 else (906.2, 1084.1),
                     'wrong_marker': (-462., -194.55) if pl == 11004 else (903.27, 1079.)}.get(bad, point)
        other_plane = 101000 if spec.plane == 100000 else 100000
        return SimpleNamespace(position=point, local=bad != 'lost', similarity=.91, inlier=.81,
                               plane=other_plane if bad == 'wrong_plane' else spec.plane)

    ui.loop = frames
    ui.minimap.update = update
    ui.appear = lambda a: a in (escort.MG_RESCUE_GOAL, escort.MG_RESCUE_ESCORT) or (
        frame == 2 and bad == 'popup' and a == escort.POPUP_CONFIRM)
    ui.is_mounted = lambda: frame == 2 and bad == 'mounted'
    ui.is_flying = lambda: frame == 2 and bad == 'flying'
    ui.is_hp_bar = lambda: True
    ui.hp_ratio = lambda: .1 if bad == 'low_hp' else 1.
    ui.is_combo = lambda: not ui.fights and not (frame == 2 and bad == 'no_combo')
    ui.field_special_kibo = lambda: 'special' if bad == 'special' and frame == 2 else None
    ui.field_kibo_plates = lambda: [object()] if bad == 'wild' and frame == 2 else []
    monkeypatch.setattr(escort, 'game_lang', lambda: 'jp' if bad == 'jp' else 'cn')
    monkeypatch.setattr(escort, '_rescue_frame', lambda _: not (bad == 'nest' and frame == 2))
    monkeypatch.setattr('tasks.explore.minigames.camps._close_plate', lambda _: bad == 'large_plate' and frame == 2)
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda _: [] if bad == 'no_bars' and frame == 2 else [1])
    monkeypatch.setattr(escort.OCR_RESCUED, 'ocr_single_line', lambda _: (
        (1, 0, 1) if ui.prompts or (bad == 'rescued' and frame == 2) else (0, 1, 1)))
    point = {o.tag: spec.object_world_pos(o) for o in spec.objects}
    monkeypatch.setattr(escort.OCR_ESCORTED, 'ocr_single_line', lambda _: (
        (1, 0, 1) if ui.minimap.position == point['trigger03'][:2] or (bad == 'escorted' and frame == 2)
        else (0, 1, 1)))
    ui.field_fight = lambda **kw: ui.fights.append((frame, ui.minimap.position, kw)) or 'win'
    assert ui.solve_t28_chick_escort(spec) == (SKIP if bad == 'special' else FAILED if bad else DONE)
    if bad:
        assert not ui.fights and not ui.prompts and not ui.chest_count
    else:
        assert ui.fights[0] == (2, start, {'timeout': 140, 'provoke': False, 'shiny_action': 'abort'})
        assert ui.moves == [point[t] for t in ('outCagePoint', 'trigger01', 'trigger03', 'chest')]
        assert ui.prompts == ['cage'] and ui.chest_count == 1
    assert ui.map_mount


def test_t28_special_kibo_after_approach_blocks_attack(monkeypatch):
    spec = minigame_spec(11006)
    ui = _ui(spec)
    ui.field_special_kibo = lambda: ('shiny',) if ui.moves else None
    monkeypatch.setattr(escort, '_escort_progress', lambda *a, **kw: (0, 0))
    assert ui.solve_t28_chick_escort(spec) == SKIP
    assert not ui.fights and not ui.chest_count


@pytest.mark.parametrize('pl,seconds', [(11011, 140), (20088, 140), (11012, 140), (20401, 140), (20399, 140)])
def test_t28_ambush_uses_its_own_guard_count_and_group(monkeypatch, pl, seconds):
    spec = minigame_spec(pl)
    ui = _ui(spec)
    samples = iter([(1, 0), (1, 0), (1, 1)])
    monkeypatch.setattr(escort, '_escort_progress', lambda *a, **kw: next(samples))
    ui.field_fight = lambda **kw: ui.fights.append(kw) or 'win'
    assert ui.solve_t28_chick_escort(spec) == DONE
    assert ui.fights == [{'provoke': True, 'timeout': seconds, 'shiny_action': 'abort'}]


def test_t28_20401_timed_out_elite_ambush_does_not_provoke_again_or_collect(monkeypatch):
    spec = minigame_spec(20401)
    ui = _ui(spec)
    monkeypatch.setattr(escort, '_escort_progress', lambda *a, **kw: (1, 0))
    ui.field_fight = lambda **kw: ui.fights.append(kw) or 'timeout'
    assert ui.solve_t28_chick_escort(spec) == FAILED
    assert ui.fights == [{'provoke': True, 'timeout': 140, 'shiny_action': 'abort'}]
    assert not ui.chest_count and not ui.prompts


@pytest.mark.parametrize('result,expected', [
    ('timeout', FAILED), ('retreat', FAILED), ('shiny', SKIP), ('avoid', SKIP),
])
def test_t28_pl20398_single_group_gets_one_continuous_guarded_encounter(monkeypatch, result, expected):
    from tasks.explore.minigames import cage_pursuit

    spec = minigame_spec(20398)
    assert len(spec.objects_by_tag('group01')) == 1
    ui = _ui(spec)
    monkeypatch.setattr(escort, '_escort_progress', lambda *a, **kw: (0, 0))
    monkeypatch.setattr(cage_pursuit, 'review_first_contact', lambda *a: 'active')
    monkeypatch.setattr(escort, 'time', SimpleNamespace(monotonic=lambda: 0.))
    ui.field_fight = lambda **kw: ui.fights.append(kw) or result
    assert ui.solve_t28_chick_escort(spec) == expected
    assert ui.fights == [{'provoke': False, 'timeout': 140, 'shiny_action': 'abort'}]
    assert not ui.prompts and not ui.chest_count and ui.map_mount


def _watched_cage(monkeypatch, pl):
    from unittest.mock import Mock

    spec = minigame_spec(pl)
    cage = spec.object_world_pos(spec.objects_by_tag('cage')[0])
    ui = _ui(spec)
    ui.device.screenshot_interval_set = Mock()
    ui.device.image = 'rescue'
    ui.minimap.observer = old = Mock()
    ui.is_hp_bar = lambda: True
    ui.hp_ratio = lambda: .71
    ui.field_kibo_plates = lambda: []
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        plane=spec.plane, local=True, position=cage[:2], similarity=.95, inlier=.75)
    now = SimpleNamespace(seconds=0.)
    monkeypatch.setattr(escort, 'time', SimpleNamespace(monotonic=lambda: now.seconds))
    monkeypatch.setattr(escort, 'get_button', lambda asset: SimpleNamespace(
        match=lambda image: (image == 'nest' if asset == escort.MG_STRONGHOLD_TREASURE else image == 'rescue')))
    monkeypatch.setattr(escort, '_guard_signal', lambda _: True)
    monkeypatch.setattr(escort.OCR_RESCUED, 'ocr_single_line', lambda _: (0, 1, 1))
    monkeypatch.setattr(escort.OCR_ESCORTED, 'ocr_single_line', lambda _: (0, 1, 1))
    return ui, spec, cage, old, now


def test_t28_fight_follows_the_guards_inside_20m(monkeypatch):
    """12:02:44: the outward-speed check ended a fight the character won at full HP, 10 m from the cage."""
    ui, spec, cage, old, now = _watched_cage(monkeypatch, 20398)

    def fight(**kw):
        ui.fights.append(kw)
        for i, gap in enumerate((5.3, 6.9, 9.16, 12.08, 18.5)):
            now.seconds = float(i)
            ui.minimap.observer('rescue', SimpleNamespace(
                plane=spec.plane, position=(cage[0] + gap, cage[1]), local=True, similarity=.93, inlier=.75))
        return 'win'

    ui.field_fight = fight
    assert escort._cage_encounter(ui, spec, cage, engaged=True) is None
    assert len(ui.fights) == 1 and not ui.moves
    assert ui.minimap.observer is old and old.call_count == 5


@pytest.mark.parametrize('pl,position,scene', [
    (20398, (1112.25, 1355.9), 'nest'),  # 4.91 m from T29 PL20092
    (20398, (1102.61, 1375.97), 'nest'),  # a nest header beside the cage
    (20399, (925.0, 1038.), 'rescue'),  # past 45 m with labels still visible
])
@pytest.mark.parametrize('returning', [False, True])
def test_t28_far_drift_or_nest_walks_back_and_fights_on(monkeypatch, pl, position, scene, returning):
    ui, spec, cage, old, now = _watched_cage(monkeypatch, pl)

    def fight(**kw):
        ui.fights.append(kw)
        if len(ui.fights) == 1:
            now.seconds = 30.
            ui.minimap.observer(scene, SimpleNamespace(
                plane=spec.plane, position=position, local=True, similarity=.892, inlier=.637))
            pytest.fail('the drift must interrupt the fight')
        return 'win'

    ui.field_fight = fight
    ui.map_mount = False
    timeout = 80 if returning else 140
    assert escort._cage_encounter(ui, spec, cage, engaged=True, returning=returning) is None
    assert ui.moves == [cage]
    # Back at the cage a hurt guard may have no readable bar: lock on to it.
    assert ui.fights[1] == {'provoke': True, 'timeout': timeout - 30., 'shiny_action': 'abort'}
    assert ui.minimap.observer is old
    assert not ui.prompts and not ui.chest_count


@pytest.mark.parametrize('bad', ['again', 'expired', 'plane'])
def test_t28_encounter_ends_on_its_budget_or_another_map(monkeypatch, bad):
    ui, spec, cage, old, now = _watched_cage(monkeypatch, 20398)
    far = SimpleNamespace(plane=spec.plane if bad != 'plane' else 0, position=(cage[0] + 46, cage[1]),
                          local=True, similarity=.95, inlier=.75)

    def fight(**kw):
        ui.fights.append(kw)
        now.seconds = 141. if bad == 'expired' else 10. * len(ui.fights)
        ui.minimap.observer('rescue', far)
        pytest.fail('the observer must interrupt')

    ui.field_fight = fight
    ui.map_mount = False
    assert escort._cage_encounter(ui, spec, cage, engaged=True) == FAILED
    assert len(ui.fights) == (3 if bad == 'again' else 1)
    assert ui.moves == ([cage] * 3 if bad == 'again' else [])
    assert ui.minimap.observer is old


def _quiet_11007(monkeypatch, marks):
    import numpy as np

    from assets.explore.marker.asset import MG_MARKER_COMPLETE, MG_MARKER_PENDING
    from module.base.button import get_button
    from tasks.explore.minigames import camps

    spec = minigame_spec(11007)
    pad = (318.78, 122.53, 240.45)
    ui = _ui(spec)
    ui.appear = lambda _: False
    ui.is_combo = lambda: False
    ui.field_kibo_plates = lambda: []
    ui.interact_rows = lambda _: []
    ui.nav_flight_clear_of_gates = lambda *a: True
    ui.nav_walk = lambda _: None
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=ui.minimap.position, similarity=.98, inlier=.71, local=True, plane=spec.plane)
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    monkeypatch.setattr(escort, 'chest_indicators', lambda _: [])
    monkeypatch.setattr(escort, '_escort_progress', lambda *a, **kw: None)
    monkeypatch.setattr(camps, '_camp_lookout', lambda *a: pad)

    def frames(**kw):
        for mark in marks if ui.minimap.position == pad[:2] else [None, None]:
            ui.device.image = np.full((720, 1280, 3), (82, 124, 98), np.uint8)
            if mark is not None:
                marker = MG_MARKER_COMPLETE if mark else MG_MARKER_PENDING
                ui.device.image[125:146, 125:142] = get_button(marker).templates[0].image
            yield

    ui.loop = frames
    return ui, spec, pad


@pytest.mark.parametrize('marks,expected', [
    ([True], FAILED), ([True, None, True], FAILED), ([False, False], FAILED),
    ([False, True], FAILED), ([True, True], DONE),
])
def test_t28_quiet_cage_only_certified_by_two_ticks_on_site(monkeypatch, marks, expected):
    ui, spec, pad = _quiet_11007(monkeypatch, marks)
    assert ui.solve_t28_chick_escort(spec) == expected
    out = spec.object_world_pos(spec.objects_by_tag('outCagePoint')[0])
    assert ui.moves[ui.moves.index(pad) - 1:ui.moves.index(pad) + 1] == [out, pad]
    # Without a near chest indicator and its row, the later visit to the delivery slot taps nothing.
    assert ui.moves[-1] == pad if expected == DONE else len(ui.moves) > ui.moves.index(pad) + 1
    assert getattr(ui, '_mg_checked_escort', None) == (spec.id if expected == DONE else None)
    assert not ui.prompts and not ui.fights and not ui.chest_count and ui.map_mount


@pytest.mark.parametrize('danger', ['rare', 'wild', 'reward', 'row', 'combat', 'dialog', 'objective',
                                    'gate', 'lost', 'wrong_plane', 'scored', 'no_path', 'wrong_site'])
def test_t28_quiet_cage_blocks_unsafe_rechecks(monkeypatch, danger):
    from dataclasses import replace

    from assets.base.popup.asset import POPUP_CONFIRM
    from tasks.explore.minigames import camps

    ui, spec, pad = _quiet_11007(monkeypatch, [True, True])
    if danger == 'rare':
        ui.field_special_kibo = lambda: 'special' if ui.moves else None
    elif danger == 'wild':
        ui.field_kibo_plates = lambda: [object()]
    elif danger == 'reward':
        from tasks.chest.indicator import ChestIndicator

        monkeypatch.setattr(escort, 'chest_indicators', lambda _: [ChestIndicator((640, 300), 9)])
    elif danger == 'row':
        ui.interact_rows = lambda _: [object()]
    elif danger == 'combat':
        ui.is_field_combat = lambda: True
    elif danger in ('dialog', 'objective'):
        ui.appear = lambda a: a == (POPUP_CONFIRM if danger == 'dialog' else MG_SUBMAP_CHALLENGE_CHECK)
    elif danger == 'gate':
        ui.nav_flight_clear_of_gates = lambda *a: False
    elif danger in ('lost', 'wrong_plane'):
        ui.minimap.update = lambda *a, **k: SimpleNamespace(plane=101000 if danger == 'wrong_plane' else spec.plane,
                                                           local=False)
    elif danger == 'scored':
        spec = replace(spec, scores=(1, 2, 3))
    elif danger == 'no_path':
        monkeypatch.setattr(camps, '_camp_lookout', lambda *a: None)
    else:
        ui._mg_move_to = lambda *a, **kw: True
        ui.minimap.position = (300., 103.)
    assert ui.solve_t28_chick_escort(spec) == FAILED
    assert pad not in ui.moves
    assert not ui.prompts and not ui.fights and not ui.chest_count


def test_t28_quiet_cage_rechecks_safety_before_the_second_tick(monkeypatch):
    ui, spec, pad = _quiet_11007(monkeypatch, [True, True])
    states = iter([False, True])
    ui.is_field_combat = lambda: ui.minimap.position == pad[:2] and next(states)
    assert ui.solve_t28_chick_escort(spec) == FAILED
    assert pad in ui.moves and not ui.prompts and not ui.fights and not ui.chest_count


def test_t28_pl11007_has_a_walkable_lookout_beyond_the_arrow():
    from tasks.explore.minigames.camps import _camp_lookout
    from tasks.map.minimap.radar import MIN_RADAR_RADIUS_PX
    from tasks.map.resource.resource import load_map
    from tasks.map.route.walk import load_walk

    spec = minigame_spec(11007)
    here = spec.object_world_pos(spec.objects_by_tag('outCagePoint')[0])[:2]
    walk = load_walk(spec.plane)
    pad = _camp_lookout(walk, spec, here)
    assert pad and (math.dist(spec.pos[:2], pad[:2]) - 2.5) * load_map(spec.plane).px_per_m > MIN_RADAR_RADIUS_PX
    line = walk.line(here, pad[:2])
    assert not line.is_blocked and not line.water and not line.steep


@pytest.mark.parametrize('bad', ['one_frame', 'moved', 'plate', 'timeout', 'still_waiting', 'no_chest', None])
def test_t28_20085_waiting_at_delivery_requires_verified_active_encounter_and_reward(monkeypatch, bad):
    from tasks.explore.minigames import camps

    spec = minigame_spec(20085)
    ui = _ui(spec)
    end = spec.object_world_pos(spec.objects_by_tag('trigger03')[0])
    ui.device.image = object()
    ui.is_mounted = lambda: False
    ui.field_kibo_plates = lambda: [object()] if bad == 'plate' else []
    ui.field_fight = lambda **kw: ui.fights.append(kw) or ('timeout' if bad == 'timeout' and len(ui.fights) > 1
                                                        else 'win')
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=(930., 1210.) if bad == 'moved' else (949.57, 1210.1), local=True, similarity=.98, inlier=.73)
    if bad == 'one_frame':
        ui.loop = lambda **kwargs: range(1)
    monkeypatch.setattr(camps, '_close_plate', lambda _: False)
    monkeypatch.setattr(escort, '_guard_signal', lambda _: ui.minimap.position == end[:2])
    monkeypatch.setattr(escort, '_escort_progress', lambda *a, **kw: (
        (1, 1) if len(ui.fights) == 2 and bad != 'still_waiting' else (1, 0)))
    claimed = []
    monkeypatch.setattr(escort, 'claim_escort_chest', lambda *_: claimed.append(True) or bad != 'no_chest')
    assert ui.solve_t28_chick_escort(spec) == (DONE if bad is None else FAILED)
    assert bool(claimed) == (bad in (None, 'no_chest'))
    assert len(ui.fights) == (1 if bad in ('one_frame', 'moved', 'plate') else 2)
    if len(ui.fights) == 2:
        assert ui.fights[1] == {'provoke': False, 'timeout': 80, 'shiny_action': 'abort'}


def test_t28_escort_order_all_layouts(monkeypatch):
    from tasks.explore.minigames import cage_delivery, cage_pursuit

    def at_delivery(ui, spec, progress):
        assert spec.id == 11010 and progress == (1, 1)
        assert ui.moves[-1] == spec.object_world_pos(spec.objects_by_tag('trigger03')[0])
        ui.chest_count += 1
        return True

    monkeypatch.setattr(cage_delivery, 'claim_delivery', at_delivery)

    monkeypatch.setattr(cage_pursuit, 'review_first_contact', lambda *a: 'active')
    for spec in minigame_specs(types=[28]):
        ui = _ui(spec)
        if spec.id == 20401:
            import numpy as np

            ui.device.image = np.zeros((720, 1280, 3), np.uint8)
            ui.is_combo = lambda: False
            ui.field_kibo_plates = lambda: []
            ui.minimap.update = lambda *a, **k: SimpleNamespace(
                plane=101000, position=ui.minimap.position, local=True, similarity=.95, inlier=.8)
        samples = iter([(0, 0), (0, 0), (1, 0), (1, 0), (1, 1)])
        monkeypatch.setattr(escort, '_escort_progress', lambda *a, **kw: next(samples))
        assert ui.solve_t28_chick_escort(spec) == DONE
        ambush = 'group02' if spec.id == 11005 else 'trigger01'
        tags = ('trigger02', 'outCagePoint', ambush, 'trigger03', 'chest')
        if spec.id == 11010:
            tags = tags[:-1]
        assert ui.moves == [spec.object_world_pos(spec.objects_by_tag(t)[0]) for t in tags]
        assert ui.fights == [ui.moves[0][:2], ui.moves[2][:2]]
        assert ui.chest_count == 1 and ui.map_mount


@pytest.mark.parametrize('arrived', [None, (1, 1)])
def test_t28_needs_golden_chest_even_if_hud_drops(monkeypatch, arrived):
    spec = minigame_spec(11003)
    ui = _ui(spec)
    ui.interact_until_gone = lambda *a, **kw: False
    samples = iter([(1, 0), (1, 0), arrived])
    monkeypatch.setattr(escort, '_escort_progress', lambda *a, **kw: next(samples))
    assert ui.solve_t28_chick_escort(spec) == FAILED
    assert not ui.chest_count


@pytest.mark.parametrize('pos, opened', [((541.55, -9.29), True), ((538., -9.), False), (None, False)])
def test_t28_solid_chest_requires_fresh_fix_and_real_open(pos, opened):
    spec = minigame_spec(11006)
    ui = _ui(spec)
    ui._mg_move_to = lambda *a, **k: False
    ui.is_field_combat = lambda: False
    ui.minimap.update = lambda *a, **k: SimpleNamespace(position=pos, similarity=.97, inlier=.74)
    assert escort._open_reward(ui, spec, 'chest') is opened
    assert ui.chest_count == int(opened)
    ui.interact_until_gone = lambda *a, **k: False
    assert not escort._open_reward(ui, spec, 'chest')
    assert ui.chest_count == int(opened)


def test_t26_accept_exact_reply_then_read_delayed_objective(monkeypatch):
    spec = minigame_spec(12039)
    ui = _ui(spec)
    clicks = []
    ui.click_interval = lambda btn, **kw: clicks.append(btn)
    ui.loop = lambda **kwargs: range(10)
    ui.is_in_main = lambda: bool(clicks)
    ui.appear = lambda btn: btn in (STORY_HIDE, STORY_SKIP, MG_SUBMAP_CHALLENGE_CHECK)
    rows = [
        SimpleNamespace(ocr_text='我还有事。', button='leave'),
        SimpleNamespace(ocr_text='帮助呱呱。', button='help'),
    ]
    monkeypatch.setattr(escort.OCR_REPLIES, 'detect_and_ocr', lambda _: rows)
    goals = iter(((0, 5, 5), (0, 3, 3), (0, 3, 3)))
    monkeypatch.setattr(escort.OCR_HERD, 'ocr_single_line', lambda _: next(goals))
    monkeypatch.setattr(escort.OCR_HERD_SCORE, 'ocr_single_line', lambda _: (0, 0, 0))
    assert escort._start_herd(ui, spec, 3)
    assert clicks == ['help']


def test_t26_no_confirmed_goal_never_walks_to_decorations(monkeypatch):
    spec = minigame_spec(12039)
    ui = _ui(spec)
    monkeypatch.setattr(escort.OCR_HERD, 'ocr_single_line', lambda _: (0, 0, 0))
    monkeypatch.setattr(escort.OCR_HERD_SCORE, 'ocr_single_line', lambda _: (0, 0, 0))
    assert ui.solve_t26_dulu_herding(spec) == FAILED
    assert ui.moves == [spec.pos]
    assert not ui.chest_count and not ui.fights


def test_t26_night_counter_uses_large_score_when_slash_blends_into_grass(monkeypatch):
    ui = _ui(minigame_spec(12039))
    monkeypatch.setattr(escort.OCR_HERD, 'ocr_single_line', lambda _: (0, 0, 0))
    monkeypatch.setattr(escort.OCR_HERD_SCORE, 'ocr_single_line', lambda _: (1, 2, 3))
    assert escort._herd_count(ui, 3) == 1
    assert escort._herd_count(ui, 5) is None


def _mock_drive(ui, animal, pen, *, budget, delivered, props, reference=None, gaps=()):
    ui.moves.append(pen)
    ui.minimap.position = pen[:2]
    return delivered()


def test_t26_pen_and_herd_are_tagged_not_props(monkeypatch):
    visiting = []
    references = []

    def drive(ui, animal, pen, **kw):
        visiting.append(animal)
        references.append(kw.get('reference'))
        return _mock_drive(ui, animal, pen, **kw)

    monkeypatch.setattr(escort, 'drive_dulu', drive)
    for spec in minigame_specs(types=[26]):
        visiting.clear()
        references.clear()
        ui = _ui(spec)
        pen = spec.object_world_pos(spec.objects_by_tag('trigger')[0])
        herd = [spec.object_world_pos(o) for o in spec.objects_by_tag('qibo')]
        total = len(herd)
        assert total == (5 if spec.id == 20004 else 3)
        samples = iter([x for i in range(total + 1) for x in (i, i)])
        monkeypatch.setattr(escort, '_herd_count', lambda *a: next(samples))
        assert ui.solve_t26_dulu_herding(spec) == DONE
        assert sorted(visiting) == sorted(herd)
        assert references == ([None, visiting[2], None] if spec.id in (12054, 20115) else [None] * total)
        for i, animal in enumerate(visiting):
            side, rear, goal = ui.moves[1 + i * 3:4 + i * 3]
            assert goal == pen
            assert math.dist(side[:2], animal[:2]) > 5
            assert math.dist(rear[:2], goal[:2]) == pytest.approx(math.dist(animal[:2], goal[:2]) + 10)
        assert ui.chest_count == 3 and not ui.fights and ui.map_mount


@pytest.mark.parametrize('pl,first', [
    (12039, (446.59, 205.93)), (20115, (728.884, -78.418)), (20002, (389.097, 425.86)),
])
def test_t26_first_drive_avoids_props_between_the_animal_and_pen(pl, first):
    spec = minigame_spec(pl)
    pen = spec.object_world_pos(spec.objects_by_tag('trigger')[0])
    animals = [spec.object_world_pos(o) for o in spec.objects_by_tag('qibo')]
    props = [spec.object_world_pos(o)[:2] for o in spec.objects_by_spawner(6040750, 6021850)]
    plan = escort._herd_order(animals, pen, props)
    assert plan[0][:2] == first
    assert sorted(plan) == sorted(animals)
    if props:
        nearest = min(animals, key=lambda a: math.dist(a[:2], pen[:2]))
        assert plan[0] != nearest and escort._herd_order(animals, pen, [])[0] == nearest


@pytest.mark.parametrize('pl', [12039, 20115])
def test_t26_remeasured_entry_avoids_the_nearest_prop_without_shifting_the_actual_pen(pl):
    from tasks.explore.minigames import dulu

    spec = minigame_spec(pl)
    pen = spec.object_world_pos(spec.objects_by_tag('trigger')[0])
    props = [spec.object_world_pos(o)[:2] for o in spec.objects_by_spawner(6040750, 6021850)]
    animals = [spec.object_world_pos(o) for o in spec.objects_by_tag('qibo')]
    nearest = min(animals, key=lambda a: math.dist(a[:2], pen[:2]))
    aim = dulu._entry_aim(nearest, pen, props)
    assert dulu._lane_clearance(nearest, pen, props) < 1.2
    assert dulu._lane_clearance(nearest, aim, props) >= 1.65
    assert 0 < math.dist(aim[:2], pen[:2]) <= 2.
    assert dulu._entry_aim(nearest, pen, ()) == pen
    assert dulu._entry_aim((pen[0] - 3., pen[1]), pen, [(pen[0] - 1., pen[1])]) == pen


def test_t26_avoidance_does_not_turn_into_an_adjacent_prop():
    from tasks.explore.minigames import dulu

    animal, pen = (0., 0.), (0., 14.)
    props = [(0., 9.), (-.6, 8.)]
    aim = dulu._entry_aim(animal, pen, props)
    assert aim[0] > 0 and math.dist(aim, pen) <= 2.
    assert dulu._entry_aim(animal, pen, [(0., -3.), (0., 16.)]) == pen


@pytest.mark.parametrize('misses', [1, 2])
def test_t26_reacquires_after_a_brief_hud_loss_after_the_final_stride(monkeypatch, misses):
    from tasks.explore.minigames import dulu

    ui = _ui(minigame_spec(12039))
    states = iter([False] * misses + [True, True])
    monkeypatch.setattr(dulu, 'escort_hud', lambda _: next(states))
    ui.loop = lambda **kwargs: range(misses + 2)
    ui.minimap.position = (433.49, 186.21)
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=ui.minimap.position, local=True, camera=24., similarity=.857, inlier=.8)
    monkeypatch.setattr(dulu, '_markers', lambda *_, **__: [dulu.ChestIndicator((270, 250), 13, 'left')])
    assert dulu._observe(ui, (430.96, 195.44)) == (None, 348)
    assert not ui.moves


@pytest.mark.parametrize('reason', ['global', 'moving', 'popup', 'no_hud'])
def test_t26_unknown_or_moving_fix_cannot_authorize_a_push(monkeypatch, reason):
    from tasks.explore.minigames import dulu

    ui = _ui(minigame_spec(12039))
    if reason == 'popup':
        ui.appear = lambda _: True
    if reason == 'no_hud':
        ui.appear = lambda _: False
    pos = iter([(0, 0), (0, .8)] * 2 if reason == 'moving' else [(0, 0)] * 4)
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=next(pos), local=reason != 'global', camera=4., similarity=.95, inlier=.8)
    monkeypatch.setattr(dulu, '_markers', lambda *_, **__: [dulu.ChestIndicator((640, 218), 9)])
    assert dulu._observe(ui, (0, 9)) == (None, None)


def test_t26_large_angle_reacquisition_uses_the_animal_side_and_remeasures(monkeypatch):
    from alasio.base.timer import Timer
    from tasks.explore.minigames import dulu

    ui = _ui(minigame_spec(20002))
    ui.minimap.position = (387.27, 435.69)
    ui.map_camera = 79.
    expected = (389.097, 425.86)
    turns = []
    ui.camera_set = lambda aim, threshold, trials: turns.append((aim, trials))
    views = iter([(None, 118.), ((389.1, 425.9), None)])
    monkeypatch.setattr(dulu, '_observe', lambda *args, **kw: next(views))
    assert dulu._reacquire(ui, expected, Timer(10).start()) == (389.1, 425.9)
    assert turns == [(pytest.approx(169.5, abs=.2), 0)]
    assert not ui.moves


def test_t26_near_sideways_drive_needs_a_short_realign():
    from tasks.explore.minigames import dulu

    assert dulu._lineup((1.6, 0), (0, 4), (0, 14)) == pytest.approx((0, -5))
    assert dulu._lineup((.6, 0), (0, 4), (0, 14)) is None


@pytest.mark.parametrize('frames,main,expected', [
    (1, True, False), (2, False, False), (2, True, True),
])
def test_t26_missing_final_count_requires_a_stable_world_before_gold(monkeypatch, frames, main, expected):
    ui = _ui(minigame_spec(12039))
    ui.loop = lambda **kw: range(frames)
    ui.appear = lambda _: False
    ui.is_in_main = lambda: main
    monkeypatch.setattr(escort, '_herd_count', lambda *a: None)
    assert escort._herd_advanced(ui, 3, 3) is expected
    assert not escort._herd_advanced(ui, 1, 3)
    assert not ui.chest_count


def test_t26_stale_animal_plan_stops_and_never_credits_a_chest(monkeypatch):
    monkeypatch.setattr(escort, 'drive_dulu', _mock_drive)
    spec = minigame_spec(12039)
    ui = _ui(spec)
    monkeypatch.setattr(escort, '_herd_count', lambda *a: 0)
    assert ui.solve_t26_dulu_herding(spec) == FAILED
    assert len(ui.moves) == 4 and not ui.chest_count


def test_t26_lower_tier_chests_are_not_gold(monkeypatch):
    monkeypatch.setattr(escort, 'drive_dulu', _mock_drive)
    spec = minigame_spec(12054)
    ui = _ui(spec)
    samples = iter([0, 0, 1, 1, 2, 2, 3, 3])
    monkeypatch.setattr(escort, '_herd_count', lambda *a: next(samples))
    results = iter([False, True, True, False])
    ui.interact_until_gone = lambda *a, **kw: next(results)
    # The round was won: DONE, after one more try at the gold chest (12-19 12054)
    assert ui.solve_t26_dulu_herding(spec) == DONE
    assert ui.chest_count == 2 and ui.map_mount
    # Won at once in the test: 3 stars for the record
    assert ui._mg_stars == 3


def test_t26_ambiguous_chest_row_never_counts_gold():
    spec = minigame_spec(20002)
    ui = _ui(spec)
    gold, silver = [spec.object_world_pos(spec.objects_by_tag(t)[0]) for t in ('chest_2', 'chest_1')]
    ui.minimap.position = ((gold[0] + silver[0]) / 2, (gold[1] + silver[1]) / 2)
    ui._mg_move_to = lambda *a, **kw: True
    assert not escort._open_reward(ui, spec, 'chest_2')
    assert not ui.chest_count


def test_t26_rear_view_rejects_side_arrows_and_projects_live_dulu(monkeypatch):
    import cv2
    import numpy as np
    from tasks.explore.minigames import dulu

    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    for x, y in ((661, 236), (225, 338)):
        cv2.circle(image, (x, y), 12, (30, 132, 190), -1)
        cv2.circle(image, (x, y), 10, (210, 235, 250), 2)
        cv2.ellipse(image, (x, y), (2, 4), 0, 0, 360, (240, 240, 255), -1)
    assert list(dulu.marker_centres(image)) == [(661, 236), (225, 338)]
    monkeypatch.setattr(dulu.Digit, 'ocr_single_line', lambda *_: 9)
    spec = minigame_spec(12039)
    spawn = spec.object_world_pos(spec.objects_by_tag('qibo')[0])
    pen = spec.object_world_pos(spec.objects_by_tag('trigger')[0])
    here = (432.65, 189.95)
    animal = dulu.locate_dulu(image, here, 21, spawn)
    assert animal == pytest.approx((435.75, 198.40), abs=0.01)
    assert math.dist(spawn[:2], animal) > 5
    rear = dulu._lineup(here, animal, pen)
    assert rear and math.dist(rear, animal) == pytest.approx(9.)
    # This approach is more than 45 degrees off the rear axis. It needs a
    # second correction without crossing the flight zone of the animal.
    final = dulu._lineup(rear, animal, pen)
    assert final and dulu._lineup(final, animal, pen) is None
    image[200:280, 600:720] = 0
    assert dulu.locate_dulu(image, here, 21, spawn) is None


@pytest.mark.parametrize('here, camera, marker, distance', [
    ((433.72, 186.27), 21.5, (408, 224), 11),
    ((434.34, 185.75), 22.2, (371, 220), 11),
    ((433.71, 186.97), 22.9, (340, 228), 9),
])
def test_t26_pl12039_off_centre_view_keeps_the_same_rear_approach(here, camera, marker, distance):
    from tasks.explore.minigames import dulu

    spec = minigame_spec(12039)
    spawn = spec.object_world_pos(spec.objects_by_tag('qibo')[0])
    pen = spec.object_world_pos(spec.objects_by_tag('trigger')[0])
    animal, turn = dulu._track([dulu.ChestIndicator(marker, distance)], here, camera, spawn)
    assert turn is None and animal
    assert math.dist(here, animal) == pytest.approx(distance)
    assert math.dist(animal, spawn[:2]) < 1.65
    assert dulu._lineup(here, animal, pen) is None


@pytest.mark.parametrize('x, distance, side', [
    (976, 2, ''), (640, 1, ''), (640, 21, ''), (920, 9, 'right'), (410, 5, 'left'),
])
def test_t26_ambiguous_near_or_clipped_ray_cannot_authorise_walking(x, distance, side):
    from tasks.explore.minigames import dulu

    assert dulu._herd_position(dulu.ChestIndicator((x, 215), distance, side), (0., 0.), 90.) is None


def test_t26_edge_markers_turn_the_camera_only_after_two_consistent_frames(monkeypatch):
    from alasio.base.timer import Timer
    from tasks.explore.minigames import dulu

    ui = _ui(minigame_spec(12039))
    ui.minimap.position = here = (441.27, 192.17)
    expected = (438.6, 196.8)
    hud = [
        dulu.ChestIndicator((965, 213), 9, 'right'),
        dulu.ChestIndicator((1050, 320), 14, 'right'),
    ]
    assert dulu._track(hud, here, 304, expected) == (None, 36)
    records = iter([hud, hud] + [[dulu.ChestIndicator((640, 250), 9)]] * 2)
    cameras = iter([304, 304, 340, 340])
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=here, similarity=.90, inlier=.8, camera=next(cameras)
    )
    turns = []
    ui.camera_set = lambda angle, **kw: turns.append(angle) or False
    monkeypatch.setattr(dulu, '_markers', lambda *_, **__: iter(next(records)))
    animal = dulu._reacquire(ui, expected, Timer(10).start())
    assert turns == [340] and not ui.moves
    assert animal and math.dist(here, animal) == pytest.approx(9)
    assert ui.map_camera == 337


def test_t26_visible_animal_at_radius_094_and_clamped_arrow_are_distinct(monkeypatch):
    from tasks.explore.minigames import dulu

    monkeypatch.setattr(dulu, 'marker_centres', lambda _: [(371, 220), (1021, 265)])
    monkeypatch.setattr(dulu, 'arrow_side', lambda *_: '')
    monkeypatch.setattr(dulu.Digit, 'ocr_single_line', lambda *_: 11)
    animal, = list(dulu._markers(None))
    monkeypatch.setattr(dulu, 'marker_centres', lambda _: [(1021, 265)])
    clamped, = list(dulu._markers(None))
    assert animal.side == '' and clamped.side == 'right'
    assert dulu._track([clamped], (434.33, 185.75), 303, (430.96, 195.44)) == (None, 36)
    pos, aim = dulu._track([animal], (434.33, 185.75), 22, (430.96, 195.44))
    assert pos and math.dist(pos, (430.96, 195.44)) < 5 and aim is None


def test_t26_conflicting_arrows_and_multiple_visible_animals_are_not_targets():
    from tasks.explore.minigames import dulu

    right = dulu.ChestIndicator((965, 213), 9, 'right')
    left = dulu.ChestIndicator((210, 220), 8, 'left')
    assert dulu._track([right, left], (0, 0), 0, (0, 9)) == (None, None)
    a = dulu.ChestIndicator((610, 245), 8)
    b = dulu.ChestIndicator((750, 256), 10)
    assert dulu._track([a, b], (0, 0), 0, (0, 9)) == (None, None)


def test_t26_pl12039_recentres_before_spurious_sidestep(monkeypatch):
    from alasio.base.timer import Timer
    from tasks.explore.minigames import dulu

    ui = _ui(minigame_spec(12039))
    ui.minimap.position = (433.70, 186.26)
    ui.map_camera = 19
    readings = iter([((434.40, 197.24), None), ((431.06, 195.29), None)])
    monkeypatch.setattr(dulu, '_observe', lambda *args, **kw: next(readings))
    turns = []
    ui.camera_set = lambda aim, threshold, trials: turns.append((aim, trials))
    point = dulu._reacquire(ui, (430.96, 195.44), Timer(10).start())
    assert point == (431.06, 195.29)
    assert len(turns) == 1 and turns[0][1] == 0
    assert turns[0][0] == pytest.approx(343, abs=1)
    assert not ui.moves


def test_t26_pl12039_oscillation_rechecks_instead_of_undoing_last_step(monkeypatch):
    from alasio.base.timer import Timer
    from tasks.explore.minigames import dulu

    ui = _ui(minigame_spec(12039))
    ui.minimap.position = (433.70, 186.26)
    readings = iter([(434.40, 197.24), (431.06, 195.29)])
    monkeypatch.setattr(dulu, '_reacquire', lambda *args, **kw: next(readings))
    monkeypatch.setattr(dulu, '_observe', lambda *args, **kw: (None, 305))

    def step(ui, here, dest):
        ui.moves.append(dest)
        ui.minimap.position = (439., 189.22)

    monkeypatch.setattr(dulu, '_step', step)
    assert not dulu.drive_dulu(ui, (430.96, 195.44, 0), (424.96, 213.25, 0),
                               budget=Timer(30).start(), delivered=lambda: False)
    assert len(ui.moves) == 1


def test_t26_flank_and_rear_use_a_single_on_foot_batch(monkeypatch):
    ui = _ui(minigame_spec(12039))
    spec = minigame_spec(12039)
    monkeypatch.setattr(escort, '_start_herd', lambda *args: True)
    batches = []
    ui._mg_sprint_batch = lambda plane, batch, **kwargs: batches.append(batch) or False
    assert ui.solve_t26_dulu_herding(spec) == FAILED
    assert len(batches) == 1 and len(batches[0]) == 2
    assert batches[0][0][1] > batches[0][1][1]
    assert len(ui.moves) == 1


def test_t26_pl12039_chooses_flank_clear_of_the_pen_exit():
    spec = minigame_spec(12039)
    obstacles = [spec.object_world_pos(o)[:2] for o in spec.objects_by_spawner(6040750, 6021850, 112)]
    animal = spec.object_world_pos(spec.objects_by_tag('qibo')[0])
    pen = spec.object_world_pos(spec.objects_by_tag('trigger')[0])
    for here in ((423.15, 211.58), (423.11, 211.6)):
        side, _ = escort.herd_approach(here, animal, pen, obstacles)
        assert side[0] > animal[0]


def test_t26_pl12039_nearer_second_animal_does_not_reverse_the_camera():
    from tasks.explore.minigames import dulu

    # 01:18:31: the 6 m marker at the left edge belongs to a different Dulu.
    expected = (417.04, 204.81)
    here = (413.3, 196.8)
    left = dulu.ChestIndicator((241, 426), 6, 'left')
    assert dulu._track([left], here, 328, expected) == (None, 36)
    right = dulu.ChestIndicator((974, 498), 10, 'right')
    assert dulu._track([left, right], here, 262, expected) == (None, 36)


def test_t26_realigns_when_dulu_flees_sideways_and_stops_on_counter(monkeypatch):
    from alasio.base.timer import Timer
    from tasks.explore.minigames import dulu

    ui = _ui(minigame_spec(12039))
    ui.minimap.position = (0, 0)
    # First drive, then a sidestep when the animal darts right, then two pushes.
    readings = iter([(0, 9), (4, 13), (4, 13), (2, 19)])
    pen = (0, 25, 0)
    monkeypatch.setattr(dulu, '_reacquire', lambda *a, **kw: next(readings))

    def step(ui, here, dest):
        ui.moves.append(dest)
        if len(ui.moves) == 1:
            ui.minimap.position = (0, 5)
        elif len(ui.moves) == 3:
            ui.minimap.position = (3, 11)
        else:
            ui.minimap.position = dest

    monkeypatch.setattr(dulu, '_step', step)
    assert dulu.drive_dulu(ui, (0, 8, 0), pen, budget=Timer(60).start(), delivered=lambda: len(ui.moves) == 4)
    assert ui.moves[0] == (0, 6)
    assert ui.moves[1][0] > 4 and ui.moves[1][1] < 13
    for point, animal in zip(ui.moves[2:], [(4, 13), (2, 19)]):
        assert math.dist(point, animal) == pytest.approx(3)
        assert math.dist(point, pen[:2]) == pytest.approx(3 + math.dist(animal, pen[:2]))


@pytest.mark.parametrize('pl,counts,expected', [
    (12054, [0, 1, 1], True), (20115, [0, 1, 1], True), (12054, [0, 1, 0, 0, 0], False),
    (20115, [0, 0, 0, 0], False), (12054, [0, 2, 2, 0, 0], False), (12054, [0, 0, 1, 1], True),
])
def test_t26_last_push_rechecks_delayed_counter_before_turning(monkeypatch, pl, counts, expected):
    from unittest.mock import Mock

    from alasio.base.timer import Timer
    from tasks.explore.minigames import dulu

    ui = _ui(minigame_spec(pl))
    here, animal, pen = {
        12054: ((-1.1, -508.), (.8, -499.2), (2.1, -492.8, 0)),
        20115: ((724., -94.1), (722.1, -102.9), (720.446, -110.24, 0)),
    }[pl]
    ui.minimap.position = here
    ui.loop = lambda **kwargs: range(2)
    ui.appear = lambda *a, **kw: False
    ui.is_in_main = lambda: True
    find = Mock(side_effect=[animal, None])
    steps = Mock()
    monkeypatch.setattr(dulu, '_reacquire', find)
    monkeypatch.setattr(dulu, '_step', steps)
    monkeypatch.setattr(dulu, 'escort_hud', lambda _: True)
    monkeypatch.setattr(escort, '_herd_count', Mock(side_effect=counts))
    assert dulu.drive_dulu(ui, (*animal, 0), pen, budget=Timer(60).start(),
                           delivered=lambda: escort._herd_advanced(ui, 1, 3)) == expected
    assert find.call_count == (1 if expected else 2)
    assert steps.call_count == 1
    assert escort._herd_count.call_count == len(counts)


@pytest.mark.parametrize('pl,first,delay', [(12054, .78, 3.61), (20115, .92, 2.55)])
def test_pen_recheck_waits_for_dulu_to_enter_and_confirms_twice(monkeypatch, pl, first, delay):
    from unittest.mock import Mock

    from alasio.base.timer import Timer
    from tasks.explore.minigames import dulu

    ui = _ui(minigame_spec(pl))
    ui.minimap.position = (-1.1, -508.)
    ui.device.image = 0
    reads = []
    now = [first]
    monkeypatch.setattr('alasio.base.timer.time.perf_counter', lambda: now[0])

    def frames(*, skip_first=True, **kwargs):
        timeout = kwargs['timeout'].reset()
        if skip_first:
            yield
        while not timeout.reached():
            now[0] += .75
            ui.device.image += 1
            yield

    def count(_, total):
        reads.append(ui.device.image)
        return int(now[0] >= delay)

    ui.loop = frames
    find = Mock(return_value=(.8, -499.2))
    monkeypatch.setattr(dulu, '_reacquire', find)
    monkeypatch.setattr(dulu, '_step', Mock())
    monkeypatch.setattr(escort, '_herd_count', count)
    assert dulu.drive_dulu(ui, (.8, -499.2, 0), (2.1, -492.8, 0), budget=Timer(60).start(),
                           delivered=lambda: escort._herd_advanced(ui, 1, 3))
    assert reads == list(range(6 if pl == 12054 else 5))
    find.assert_called_once()


def test_t26_stall_stops_without_a_phantom_delivery(monkeypatch):
    from alasio.base.timer import Timer
    from tasks.explore.minigames import dulu

    ui = _ui(minigame_spec(12039))
    ui.minimap.position = (0, 0)
    monkeypatch.setattr(dulu, '_reacquire', lambda *a, **kw: (0, 8))
    monkeypatch.setattr(dulu, '_step', lambda ui, here, dest, **kw: ui.moves.append(dest))
    assert not dulu.drive_dulu(ui, (0, 6, 0), (0, 20, 0), budget=Timer(60).start(), delivered=lambda: False)
    assert ui.moves == [(0, 5), (0, 5)]


@pytest.mark.parametrize('period,expected', [(.3, 2), (.53, 2), (.65, 1), (.15, 4)])
def test_t26_run_releases_stick_before_screenshot(monkeypatch, period, expected):
    from tasks.explore.minigames import dulu

    ui = _ui(minigame_spec(12039))
    ui.map_camera = 0
    events = []
    ui.device.touch_send = lambda builder: events.append(builder)
    ui.device.stuck_record_clear = lambda: None
    clock = [1.]

    def frames(*, skip_first, timeout):
        assert not skip_first
        for _ in range(6):
            clock[0] += period
            events.append('frame')
            yield

    monkeypatch.setattr('alasio.base.timer.time.perf_counter', lambda: clock[0])
    monkeypatch.setattr(dulu, 'game_lang', lambda: 'cn')
    ui.loop = frames
    dulu._step(ui, (0, 0), (0, 13))
    assert events[0].commands[-2:] == ['u 1\n', 'c\n']
    assert events[0].delay <= 1500
    assert events[1:] == ['frame'] * expected


def test_t28_reapproaches_the_reward_from_the_delivery_side():
    spec = minigame_spec(11006)
    ui = _ui(spec)
    ui.is_field_combat = lambda: False
    rows = iter([False, True])
    ui.interact_until_gone = lambda *a, **k: next(rows)
    with escort.on_foot(ui):
        assert escort._open_reward(ui, spec, 'chest')
    assert len(ui.moves) == 3 and ui.moves[0] == ui.moves[-1]
    assert math.dist(ui.moves[0][:2], ui.moves[1][:2]) == pytest.approx(2.4)
    assert ui.chest_count == 1


def test_t28_pl11008_claim_at_solid_chest_rim(monkeypatch):
    from tasks.chest.indicator import ChestIndicator

    spec = minigame_spec(11008)
    ui = _ui(spec)
    ui.is_field_combat = lambda: False
    ui.appear = lambda _: False
    ui._mg_move_to = lambda *a, **k: False
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=(487.84, -150.82), similarity=.98, inlier=.74, camera=258
    )
    marker = ChestIndicator((572, 316), 2)
    seen = []
    ui.interact_rows = lambda _: seen.append('read') or [SimpleNamespace(center=(809, 364))]
    monkeypatch.setattr(escort, 'chest_indicators', lambda _: [marker])
    assert escort.claim_escort_chest(ui, spec)
    assert seen == ['read', 'read'] and ui.chest_count == 1
    ui.interact_until_gone = lambda *a, **kw: False
    assert not escort.claim_escort_chest(ui, spec)
    assert ui.chest_count == 1


@pytest.mark.parametrize('bad', ['side', 'range', 'ambiguous', 'camera', 'unconfirmed', 'combat'])
def test_t28_solid_chest_rejects_unrelated_or_unconfirmed_indicators(monkeypatch, bad):
    from tasks.chest.indicator import ChestIndicator

    ui = _ui(minigame_spec(11008))
    ui.appear = lambda _: False
    ui.is_field_combat = lambda: bad == 'combat'
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=(487.84, -150.82), similarity=.98, inlier=.74, camera=75 if bad == 'camera' else 258
    )
    markers = [ChestIndicator((572, 316), 5 if bad == 'range' else 2, 'left' if bad == 'side' else '')]
    if bad == 'ambiguous':
        markers.append(ChestIndicator((680, 310), 2))
    if bad == 'unconfirmed':
        ui.loop = lambda **kw: range(1)
    monkeypatch.setattr(escort, '_open_reward', lambda *a: False)
    monkeypatch.setattr(escort, 'chest_indicators', lambda _: markers)
    ui.interact_until_gone = lambda *a, **kw: pytest.fail('must not tap an ambiguous chest')
    assert not escort.claim_escort_chest(ui, minigame_spec(11008))
    assert not ui.chest_count


def test_pl20085_cage_row_survives_the_final_stride_only_on_the_exit_segment():
    spec = minigame_spec(20085)
    points = {o.tag: spec.object_world_pos(o) for o in spec.objects}
    assert escort._at_cage_exit((984.5, 1265.6), points)
    assert not escort._at_cage_exit((985.2, 1266.0), points)
    assert not escort._at_cage_exit(points['cage'][:2], points)


@pytest.mark.parametrize('bad', [
    'one_row', 'wrong_row', 'ambiguous', 'drift', 'global', 'camera', 'no_progress', 'still_far',
    'combat', 'wild', 'special', 'missing_label', 'wrong_side', 'outside', None,
])
def test_t28_20401_late_open_needs_two_new_fixes_inside_two_metres(monkeypatch, bad):
    spec = minigame_spec(20401)
    points = {o.tag: spec.object_world_pos(o) for o in spec.objects}
    ui = _ui(spec)
    start = (-122.47, 152.93)
    stopped = (-121.73, 152.90)
    if bad == 'wrong_side':
        stopped = (-122.20, 153.88)
    if bad == 'outside':
        stopped = (-121.97, 152.87)
    steps = iter([start, start, stopped, stopped])
    fixes = iter([(-121.59, 152.90), (-121.07, 152.92), (-121.09, 152.94), (-121.06, 152.92)])
    ui.is_combo = lambda: False
    ui.appear = lambda a: a in (MG_SUBMAP_CHALLENGE_CHECK, escort.MG_RESCUE_GOAL, escort.MG_RESCUE_ESCORT) and (
        bad != 'missing_label' or a != escort.MG_RESCUE_ESCORT)
    ui.field_kibo_plates = lambda: [object()] if bad == 'wild' else []
    ui.field_special_kibo = lambda: 'special' if bad == 'special' and ui.moves else None
    ui.is_field_combat = lambda: bool(ui.moves) and bad == 'combat'

    def update(*a, **k):
        pos = next(steps, None)
        if pos is None:
            pos = next(fixes)
            if bad == 'drift':
                pos = (-119., 155.)
            elif bad == 'still_far':
                pos = (-121.59, 152.9)
        ui.minimap.position = pos
        return SimpleNamespace(position=pos, local=bad != 'global', plane=spec.plane, similarity=.952,
                               inlier=.607, camera=214. if bad == 'camera' else 87.)

    ui.minimap.update = update
    ui._mg_move_to = lambda plane, pos, **kw: ui.moves.append(pos) or False
    row = SimpleNamespace(ocr_text='打开宝箱' if bad == 'wrong_row' else '打开', center=(808, 365), button='open')
    replies = iter([[row], [], []])
    ui.interact_rows = lambda _: next(replies) if bad == 'one_row' else [row] * (2 if bad == 'ambiguous' else 1)
    monkeypatch.setattr(escort, '_escort_progress', lambda _: (1, 0) if bad == 'no_progress' else (0, 0))
    assert escort._close_cage_gap(ui, spec, points) is (bad is None)
    assert len(ui.moves) == 1 and not ui.prompts
    if bad is None:
        assert math.dist(ui.minimap.position, points['cage'][:2]) < 2.
        assert escort._open_cage(ui, points)
        assert ui.prompts == ['open']


@pytest.mark.parametrize('bad', ['combat', 'auto', 'protected', 'wrong_progress', 'still_far', 'wrong_row', None])
def test_t28_pl20085_exit_requires_a_shorter_approach_before_a_camera_turn(monkeypatch, bad):
    spec = minigame_spec(20085)
    points = {o.tag: spec.object_world_pos(o) for o in spec.objects}
    ui = _ui(spec)
    # 13:56:35.757 reached outCagePoint. The last stride then took the
    # character even farther away, with no row through four camera turns.
    ui.minimap.position = (986.02, 1264.11)
    ui.is_field_combat = lambda: bad == 'combat'
    ui.is_auto_fighting = lambda: bad == 'auto'
    ui.field_special_kibo = lambda: ('special',) if bad == 'protected' else None
    monkeypatch.setattr(escort, '_escort_progress', lambda _: (1, 0) if bad == 'wrong_progress' else (0, 0))
    ui.camera_set = lambda *a, **k: False
    row = SimpleNamespace(ocr_text='打开宝箱' if bad == 'wrong_row' else '打开', center=(810, 364), button='cage')
    ui.interact_rows = lambda _: [row] if ui.moves and bad != 'still_far' else []

    def walk(plane, target, **kw):
        assert plane == spec.plane and not kw['allow_fly'] and kw['speed'] == 'walk'
        assert math.dist(target[:2], points['cage'][:2]) == pytest.approx(1.65)
        ui.moves.append(target)
        if bad != 'still_far':
            ui.minimap.position = (984.50, 1265.60)
        return False  # The earlier approach timed out while the final step was still pending.

    ui._mg_move_to = walk
    assert escort._approach_cage(ui, spec, points) is (bad is None)
    assert not ui.prompts and not ui.fights
    assert len(ui.moves) == int(bad in ('still_far', 'wrong_row', None))
    if not bad:
        assert escort._open_cage(ui, points)
        assert ui.prompts == ['cage']


@pytest.mark.parametrize('danger', ['special', 'plate', 'single', 'distant', None])
def test_pl20402_guard_recheck_rejects_unrelated_encounters(monkeypatch, danger):
    spec = minigame_spec(20402)
    ui = _ui(spec)
    cage = spec.object_world_pos(spec.objects_by_tag('cage')[0])
    ui.is_field_combat = lambda: True
    ui.field_special_kibo = lambda: 'special' if danger == 'special' else None
    ui.field_kibo_plates = lambda: danger == 'plate'
    pos = (cage[0] + 8., cage[1]) if danger == 'distant' else cage[:2]
    fix = SimpleNamespace(position=pos, local=True, similarity=.98, inlier=.8)
    ui.minimap.update = lambda *a, **k: fix
    bars = iter([True, False, True, False] if danger == 'single' else [True] * 4)
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda image: next(bars))
    assert escort._guards_returned(ui, cage) is (danger is None)
    assert not ui.fights and not ui.prompts


@pytest.mark.parametrize('bad', ['transient', 'fly', 'plate', 'changed', 'locked_only', None])
def test_t28_pl20402_manual_fight_interrupts_the_return_before_another_walk(monkeypatch, bad):
    import numpy as np

    spec = minigame_spec(20402)
    points = {o.tag: spec.object_world_pos(o) for o in spec.objects}
    ui = _ui(spec)
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    ui.is_combo = lambda: bad != 'locked_only'
    ui.is_field_locked_on = lambda: True
    ui.field_kibo_plates = lambda: [object()] if bad == 'plate' else []
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=ui.minimap.position, local=True, similarity=.73, inlier=.75, plane=spec.plane)
    # 14:02:15.49 the first return reached this position in a manual fight.
    # The next walk under lock drifted to (736.48, 722.48).
    here = (738.23, 712.05)
    if bad == 'locked_only':
        ui.minimap.position = here
        monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda _: [object()])
        assert not escort._guards_returned(ui, points['cage'])
        return
    states = iter([True, True, False, False, False, False])
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars',
                        lambda _: [object()] if bad != 'transient' or next(states) else [])
    progress = iter([(0, 0), (1, 0) if bad == 'changed' else (0, 0)])
    monkeypatch.setattr(escort, '_escort_progress', lambda *args, **kw: next(progress))

    def fight(**kw):
        ui.fights.append(kw)
        ui.minimap.position = here
        if bad == 'fly':
            ui.is_flying = lambda: True
        return 'win' if len(ui.fights) == 1 else 'retreat'

    ui.field_fight = fight
    assert ui.solve_t28_chick_escort(spec) == FAILED
    assert ui.moves == [points['trigger02']]
    # With the rescue still 0/1 the cage is shut: the guards are up, whatever their bars read. The field
    # fight keeps its own plate guard. A flight or a changed objective still ends here.
    assert len(ui.fights) == (1 if bad in ('fly', 'changed') else 2)
    if bad not in ('fly', 'changed'):
        assert ui.fights[1] == {'provoke': True, 'timeout': 80, 'shiny_action': 'abort'}
    assert not ui.prompts and not ui.chest_count


def test_t26_pl20002_marker_survives_bright_field_after_camera_turn(monkeypatch):
    from tasks.explore.minigames import dulu

    ui = _ui(minigame_spec(20002))
    ui.appear = lambda a: False
    ui.match_white = lambda a, **kw: a == MG_SUBMAP_CHALLENGE_CHECK and kw['threshold'] == 215
    ui.minimap.position = (387.32, 435.72)
    ui.minimap.update = lambda *a, **k: SimpleNamespace(position=ui.minimap.position, camera=118.,
                                                        similarity=.97, inlier=.8)
    monkeypatch.setattr(dulu, '_markers', lambda *_, **__: [dulu.ChestIndicator((966, 296), 9)])
    point, turn = dulu._observe(ui, (389.097, 425.86))
    assert turn is None and point == pytest.approx((390.53, 427.31), abs=.1)
    monkeypatch.setattr(escort.OCR_HERD, 'ocr_single_line', lambda _: (0, 3, 3))
    assert escort._herd_count(ui, 3) == 0
    assert not escort._herd_advanced(ui, 3, 3)
    ui.match_white = lambda *a, **k: False
    assert dulu._observe(ui, (389.097, 425.86)) == (None, None)


def _left_chest(monkeypatch, spec, reads):
    """Quiet cage after an earlier delivery: the HUD is gone, the gold chest waits at its slot."""
    from tasks.chest.indicator import ChestIndicator
    from tasks.map.control import joystick

    ui = _ui(spec)
    ui.appear = lambda _: False
    ui._has_nav_context = lambda: False
    ui._mg_settle = lambda *_: None
    ui.map_mount = False
    ui.minimap.update = lambda *a, **k: SimpleNamespace(position=ui.minimap.position, camera=90.,
                                                        similarity=.95, inlier=.8, local=True, plane=spec.plane)
    reads = iter(reads)
    state = {}

    def read(_):
        state['now'] = next(reads, ([], 0))
        return [ChestIndicator((698, 595), d) for d in state['now'][0]]

    pulses = []
    monkeypatch.setattr(joystick, 'walk_pulse', lambda device, heading, ms: pulses.append(heading))
    monkeypatch.setattr(escort, 'chest_indicators', read)
    ui.interact_rows = lambda _: [SimpleNamespace(ocr_text='开启宝箱', center=(808, 365))] * state['now'][1]
    return ui, pulses


def test_t28_pl11004_quiet_cage_opens_the_chest_left_at_the_delivery(monkeypatch):
    spec = minigame_spec(11004)
    # 12-13 20:22: 2 m indicator and one 开启宝箱 row, 1.9 m from the solid chest.
    ui, pulses = _left_chest(monkeypatch, spec, [([2], 1)] * 2)
    chest = spec.object_world_pos(spec.objects_by_tag('chest')[0])
    assert escort.claim_left_chest(ui, spec)
    assert ui.moves[0] == spec.object_world_pos(spec.objects_by_tag('trigger03')[0])
    assert math.dist(ui.moves[1][:2], chest[:2]) == pytest.approx(1.7)
    assert ui.chest_count == 1 and not pulses


def test_t28_pl11010_rim_without_a_row_turns_then_tries_the_next_side(monkeypatch):
    spec = minigame_spec(11010)
    # 12-14 21:43: on the rim at 0 m facing away, no row. The turn alone is not enough here.
    ui, pulses = _left_chest(monkeypatch, spec, [([0], 0), ([0], 0), ([1], 1), ([1], 1)])
    assert escort.claim_left_chest(ui, spec)
    assert len(ui.moves) == 3 and len(pulses) == 1 and ui.chest_count == 1


@pytest.mark.parametrize('reads', [[([2, 3], 1)] * 30, [([9], 1)] * 30, [([2], 2)] * 30, [([2], 0)] * 30])
def test_t28_left_chest_needs_one_near_chest_and_one_row(monkeypatch, reads):
    spec = minigame_spec(11004)
    ui, _ = _left_chest(monkeypatch, spec, reads)
    ui.interact_until_gone = lambda *a, **kw: pytest.fail('must not tap')
    assert not escort.claim_left_chest(ui, spec)
    assert not ui.chest_count


@pytest.mark.parametrize('result,here,plane,expected', [
    ('timeout', (1104.65, 1382.54), 101000, 'arrive'),  # 06:19:06, 3.39 m off while fighting
    ('stuck', (1104.65, 1382.54), 101000, 'arrive'),
    ('timeout', (1115.47, 1386.76), 101000, 'timeout'),
    ('timeout', (1104.65, 1382.54), 100000, 'timeout'),
    ('lost', (1104.65, 1382.54), 101000, 'lost'),
])
def test_t28_cage_arrival_hands_a_near_timeout_to_the_rescue(result, here, plane, expected):
    from tasks.map.route.planner import RouteStop

    target = minigame_spec(20398).to_route_target()
    stop = RouteStop((1101.3, 1383.), 'minigame', target=target)
    ui = WorldMinigames.__new__(WorldMinigames)
    ui.minimap = SimpleNamespace(position=here, plane=plane)
    assert ui._cage_arrival(stop, result) == expected


def test_t28_20398_stopped_northern_steps_fight_the_engaged_guards(monkeypatch):
    from tasks.explore.minigames import cage_north, cage_pursuit

    spec = minigame_spec(20398)
    ui = _ui(spec)
    ui.minimap.position = (1104.65, 1382.54)
    ui.device.image = object()
    ui._has_nav_context = lambda: True
    ui.appear = lambda a: a in (escort.MG_RESCUE_GOAL, escort.MG_RESCUE_ESCORT)
    monkeypatch.setattr(escort, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(cage_north, 'approach_north', lambda *a: False)
    monkeypatch.setattr(escort, '_guard_signal', lambda _: True)
    monkeypatch.setattr(escort, '_escort_progress', lambda *a, **kw: (0, 0))
    monkeypatch.setattr(escort, '_cage_encounter', lambda ui, spec, cage, engaged, **kw: ui.fights.append(
        engaged) or FAILED)
    monkeypatch.setattr(cage_pursuit, 'review_first_contact', lambda *a: pytest.fail('already engaged'))
    assert ui.solve_t28_chick_escort(spec) == FAILED
    assert ui.fights == [True]

def test_t26_reprimes_the_minimap_beside_guagua_after_the_dialogue(monkeypatch):
    # PL20003 14:56: the 25 s dialogue outlasted the local search and the
    # whole-plane search failed on the night minimap. The player stood still.
    spec = minigame_spec(20003)
    ui = _ui(spec)
    npc = spec.object_world_pos(spec.objects_by_tag('npc')[0])
    calls = []
    ui.minimap.plane = spec.plane
    ui.minimap.reckon = lambda position, radius: calls.append((position, radius))

    class Planned(Exception):
        pass

    def order(*a):
        raise Planned

    monkeypatch.setattr(escort, '_start_herd', lambda *a: True)
    monkeypatch.setattr(escort, '_herd_order', order)
    with pytest.raises(Planned):
        ui.solve_t26_dulu_herding(spec)
    assert calls == [(npc[:2], 6.)]


def test_t26_taps_the_talk_row_again_when_no_dialogue_opened(monkeypatch):
    # PL20002 11:11:08 (wave 7b): a third row appeared under the tap, the list moved
    # up 25 px and the tap landed between rows. The 对话 row stayed for 30 s.
    from tasks.explore.minigames import runner

    class Elapsed:
        def __init__(self, *a, **kw):
            pass

        def start(self):
            return self

        def reset(self):
            return self

        def reached(self):
            return True

    spec = minigame_spec(20002)
    ui = _ui(spec)
    ui.appear = lambda button: False
    ui.loop = lambda **kwargs: range(3)
    rows = [SimpleNamespace(ocr_text='对话', button='talk'), SimpleNamespace(ocr_text='金沙南瓜', button='pumpkin')]
    monkeypatch.setattr(escort, 'Timer', Elapsed)
    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', lambda _: rows)
    monkeypatch.setattr(escort.OCR_HERD, 'ocr_single_line', lambda _: (0, 0, 0))
    monkeypatch.setattr(escort.OCR_HERD_SCORE, 'ocr_single_line', lambda _: (0, 0, 0))
    assert not escort._start_herd(ui, spec, 3)
    assert ui.prompts == ['talk'] * 3


def test_t26_steps_towards_guagua_when_no_talk_row_came_up(monkeypatch):
    # PL20112 12:59-13:00 (wave 9): 1 m from Guagua facing away, no 对话 row for 4 s
    from tasks.explore.minigames import runner
    from tasks.map.control import joystick

    spec = minigame_spec(20112)
    npc = spec.object_world_pos(spec.objects_by_tag('npc')[0])
    ui = _ui(spec)
    ui.minimap.update = lambda *a, **kw: SimpleNamespace(position=(7.73, 1231.68), camera=140., local=True,
                                                         plane=spec.plane)
    ui.appear = lambda button: False
    ui.loop = lambda **kwargs: range(2)
    pulses = []
    monkeypatch.setattr(joystick, 'walk_pulse', lambda device, heading, ms: pulses.append(ms))
    rows = iter([[], [SimpleNamespace(ocr_text='对话', button='talk')]])
    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', lambda _: next(rows))
    assert escort._face_guagua(ui, spec, npc)
    assert pulses == [160] and ui.prompts == ['talk']


@pytest.mark.usefixtures('slow_looks')
def test_t26_broken_plan_waits_for_the_clock_then_claims(monkeypatch):
    # Live 18:30: a round left to run out counted on the panel even below 1★
    spec = minigame_spec(20113)
    ui = _ui(spec)
    hud = iter([True] * 5 + [False] * 5)
    claimed = []
    monkeypatch.setattr(escort, 'escort_hud', lambda _: next(hud))
    monkeypatch.setattr(escort, '_herd_rewards', lambda ui, spec, tier: claimed.append(tier) or FAILED)
    ui.loop = lambda **kw: range(10)
    assert escort._herd_wait_out(ui, spec, 180.) == FAILED
    assert claimed == [False]


def test_t26_dulu_behind_the_camera_turns_to_its_bearing_not_the_edge_hint(monkeypatch):
    # Live 12-19 07:53:31-38 20003: the rear walk ended at (38.32, 556.72) with the camera at 226,
    # the third Dulu 9.6 m away at 46.7 degrees. The bottom-edge hint said 191, then 227 and 263:
    # three turns away from it and the round was dropped.
    from alasio.base.timer import Timer
    from tasks.explore.minigames import dulu
    from tasks.map.resource.resource import angle_diff, bearing

    ui = _ui(minigame_spec(20003))
    ui.minimap.position = here = (38.32, 556.72)
    expected = (45.298, 563.286)
    ui.map_camera = 226.
    turns = []
    ui.camera_set = lambda angle, **kw: turns.append(angle) or setattr(ui, 'map_camera', angle)
    readings = iter([(None, 191.), (expected, None)])
    monkeypatch.setattr(dulu, '_observe', lambda *a, **kw: next(readings))
    assert dulu._reacquire(ui, expected, Timer(10).start()) == expected
    assert len(turns) == 1 and abs(angle_diff(turns[0], bearing(here, expected))) < 1


@pytest.mark.parametrize('won, within_tier, gold, expected, tries', [
    # 12-19 20115: 3/3 in 132 s (2★, no gold chest), recorded failed while the panel rose
    (True, False, False, DONE, 3),
    # 12-19 12054: 3/3 in 115 s (3★), the gold walk stopped short: one more try, still DONE
    (True, True, False, DONE, 4),
    (True, True, True, DONE, 3),
    # A round that broke (idled to the end) is never DONE by its chests
    (False, False, True, FAILED, 3),
    (False, True, True, DONE, 3),
])
def test_t26_a_won_round_is_done_whatever_the_chests_did(monkeypatch, won, within_tier, gold, expected, tries):
    spec = minigame_spec(20115)
    ui = _ui(spec)
    ui.appear = lambda *a, **kw: False
    ui.is_in_main = lambda: True
    calls = []
    monkeypatch.setattr(escort, '_open_reward',
                        lambda _ui, _spec, tag, **kw: calls.append(tag) or tag != 'chest_2' or gold)
    assert escort._herd_rewards(ui, spec, within_tier, won=won) == expected
    assert len(calls) == tries


def test_t26_stars_of_a_won_round_reach_the_record_for_the_three_star_phase(monkeypatch):
    # 12-19 20115 won 3/3 in 132 s = 2★: DONE, but the 3★ phase must come back to it
    from tasks.map.route.record import RouteRecord

    spec = minigame_spec(20115)
    target = spec.to_route_target()
    record = RouteRecord(SimpleNamespace(load=lambda: {}, save=lambda d: None))
    record.done(target, stars=2)
    assert record.entries[target.key]['stars'] == 2 and record.below_three_stars(target)
    record.done(target, stars=3)
    assert not record.below_three_stars(target)
    # A done entry from before stars were kept meant the gold chest (3★)
    record.done(target)
    assert 'stars' not in record.entries[target.key] and not record.below_three_stars(target)

    ui = _ui(spec)
    ui._mg_stars = 2
    record.done(target)
    WorldMinigames.on_route_stop_done(ui, SimpleNamespace(target=target), record=record)
    assert record.entries[target.key]['stars'] == 2 and ui._mg_stars is None
