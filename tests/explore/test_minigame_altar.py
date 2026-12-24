"""T14 child puzzle isolation and parent repair proof."""
import math
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from assets.explore.asset import MG_SUBMAP_CHALLENGE_CHECK
from tasks.explore.minigames import altar
from tasks.explore.minigames.data import minigame_spec, minigame_specs
from tasks.explore.minigames.runner import OCR_MG_INTERACT, WorldMinigames
from tasks.explore.minigames.solvers_extra import child_playable_spec, parse_t14_child_ids
from tasks.map.world.world import DONE, FAILED, SKIP


def _row(text, centre=(805, 364)):
    return SimpleNamespace(ocr_text=text, center=centre, button=text)


def _ui(spec):
    ui = WorldMinigames.__new__(WorldMinigames)
    ui.moves = []
    ui.clicks = []
    ui.device = SimpleNamespace(click=ui.clicks.append, image=None)
    ui.loop = lambda **kwargs: range(4)
    ui.is_in_main = lambda: True
    # the challenge header leaves once the parent's 获取 has been tapped
    ui.appear = lambda b, **kwargs: b == MG_SUBMAP_CHALLENGE_CHECK and '获取' not in ui.clicks
    ui.minimap = SimpleNamespace(position=spec.pos[:2])
    ui.minimap.update = lambda *a, **k: SimpleNamespace(position=ui.minimap.position, similarity=.93, inlier=.78)
    ui.is_field_combat = lambda: False
    ui.field_special_kibo = lambda: None
    ui.field_fight = MagicMock(return_value='win')
    ui.nav_height_here = lambda here: None
    ui._mg_settle = lambda *a: None
    ui._mg_dismount = lambda: None
    ui._mg_claim_all_rewards = MagicMock(return_value=DONE)
    ui._mg_face_nearby = MagicMock()
    ui.camera_set = MagicMock()
    ui.joystick = SimpleNamespace(camera_turn=MagicMock())
    ui.device.screenshot = lambda: None

    def move(plane, pos, **kw):
        ui.moves.append(pos)
        ui.minimap.position = pos[:2]
        return True

    ui._mg_move_to = move
    return ui


def test_t14_child_indices_are_playable_ids_not_dense_offsets():
    spec = child_playable_spec(minigame_spec(10200), 10174)
    plan = altar.fire_child_plan(spec)
    assert [o.idx for o in plan] == [3, 5, 6, 8, 9, 10]
    active = {1, 2, 9, 10}
    for obj in plan:
        active.symmetric_difference_update({obj.idx})
        if obj.idx not in (5, 10):
            active.symmetric_difference_update({obj.idx + 1})
    assert active == set(range(1, 11))


def test_t14_bad_child_or_unknown_links_cannot_be_solved():
    spec = child_playable_spec(minigame_spec(10200), 10174)
    assert not altar.fire_child_plan(replace(spec, id=1))
    assert not altar.fire_child_plan(replace(spec, str_param='mutualExclusionStr#4:19|defaultActiveIndexStr#0'))


def test_t09_child_has_no_chest_or_local_reward_sweep(monkeypatch):
    child = child_playable_spec(minigame_spec(10200), 10174)
    ui = _ui(child)
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    seen = []

    def read(_):
        # The row leaves once during each cast, then returns on the lit bowl.
        if len(seen) < len(ui.clicks):
            seen.append(None)
            return []
        return [_row('调查')]

    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', read)
    assert ui.solve_t09_spirit_steps(child) == DONE
    assert ui.moves == [child.object_world_pos(o) for o in altar.fire_child_plan(child)]
    assert ui.clicks == ['调查'] * 6 and not ui.chest_count
    ui._mg_claim_all_rewards.assert_not_called()


def test_t09_standalone_chestless_altar_is_not_a_child(monkeypatch):
    spec = minigame_spec(20237)
    ui = _ui(spec)
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: [_row('调查')])
    assert ui.solve_t09_spirit_steps(replace(spec, objects=tuple(spec.objects_by_tag('sz')))) == SKIP
    assert not ui.moves and not ui.clicks


def test_t09_rejects_moving_investigate_row(monkeypatch):
    spec = minigame_spec(20237)
    ui = _ui(spec)
    ys = iter((340, 390) * 4)
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: [_row('调查', (805, next(ys)))])
    assert ui.solve_t09_spirit_steps(spec) == FAILED
    assert not ui.clicks


def test_t14_10215_rectangular_board_uses_real_tiles_and_exact_push_direction():
    child = child_playable_spec(minigame_spec(10202), 10215)
    plan = altar.altar_board_plan(child)
    floor = {child.object_world_pos(o) for o in child.objects_by_spawner(6021490, 6021500)}
    boxes = {child.object_world_pos(o)[:2] for o in child.objects_by_tag('box')}
    for step in plan:
        if step['action'] == 'toggle_za':
            assert step['pos'] in floor
            continue
        assert step['box_pos'] in floor and step['to_pos'] in floor
        start = step['box_pos'][:2]
        stop = step['to_pos'][:2]
        behind = step['stand_pos'][:2]
        assert math.dist(behind, start) == pytest.approx(1.75)
        assert math.dist(behind, stop) == pytest.approx(1.75 + math.dist(start, stop))
        boxes.remove(start)
        boxes.add(stop)
    assert boxes == {child.object_world_pos(o)[:2] for o in child.objects_by_tag('des')}


@pytest.mark.parametrize('text, result', [
    ('修复石柱 0/3', 0), ('击败守卫怪物修复石柱 1/1', None), ('修复残破的石柱 2／3', 2),
    ('点燃火坛 3/3', None), ('修复石柱 13/3', None), ('修复石柱 1/30', None),
])
def test_t14_progress_is_specific_to_the_altar(text, result):
    assert altar.repaired([_row(text)]) == result


@pytest.mark.parametrize('status', [FAILED, SKIP, None])
def test_t14_failed_child_does_not_run_the_rest_or_visit_parent_rewards(monkeypatch, status):
    spec = minigame_spec(10200)
    ui = _ui(spec)
    ui.solve_t09_spirit_steps = MagicMock(return_value=status)
    monkeypatch.setattr(altar, '_count', lambda *a, **k: 0)
    assert ui.solve_t14_altar(spec) == (SKIP if status == SKIP else FAILED)
    ui.solve_t09_spirit_steps.assert_called_once()
    ui.field_fight.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()


def test_t14_unresolved_child_blocks_inputs(monkeypatch):
    spec = minigame_spec(10200)
    ui = _ui(spec)
    monkeypatch.setattr(altar, 'child_playable_spec', lambda *a: None)
    assert ui.solve_t14_altar(spec) == SKIP
    assert not ui.moves and not ui.clicks


@pytest.mark.parametrize('progress', [None, 1, 2])
def test_t14_unknown_or_ambiguous_partial_progress_never_replays_puzzles(monkeypatch, progress):
    spec = minigame_spec(10200)
    ui = _ui(spec)
    monkeypatch.setattr(altar, '_count', lambda *a, **k: progress)
    assert ui.solve_t14_altar(spec) == FAILED
    assert len(ui.moves) == 1 and not ui.clicks
    ui._mg_claim_all_rewards.assert_not_called()


@pytest.mark.usefixtures('slow_looks')
def test_t14_all_parent_layouts_need_a_real_gold_chest(monkeypatch):
    for spec in minigame_specs(types=[14]):
        ui = _ui(spec)
        ui._mg_claim_all_rewards.return_value = FAILED
        monkeypatch.setattr(altar, '_count', lambda *a, **kw: 3)
        # a reopened 3/3 challenge still taps the parent's 获取 first (14:57 mg-altar7)
        monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: [_row('获取')])
        assert ui.solve_t14_altar(spec) == FAILED
        assert ui.clicks == ['获取']
        ui._mg_claim_all_rewards.assert_called_once_with(spec, require_chest=True)
        assert len(parse_t14_child_ids(spec)) == 3


@pytest.mark.usefixtures('slow_looks')
def test_t14_parent_owns_the_only_reward_after_three_repairs(monkeypatch):
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda _: [])
    spec = minigame_spec(10200)
    ui = _ui(spec)
    ui.solve_t09_spirit_steps = MagicMock(return_value=DONE)
    monkeypatch.setattr(altar, '_count', lambda *a, **kw: len(ui.clicks))
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: [_row('修复石柱'), _row('获取', (805, 420))])
    assert ui.solve_t14_altar(spec) == DONE
    # three child repairs, then the parent pillar's 获取 (13:39 mg-altar7: all 1/1 and the challenge still up)
    assert ui.clicks == ['修复石柱'] * 3 + ['获取'] and ui.moves[0] == ui.moves[-1]
    ui._mg_claim_all_rewards.assert_called_once_with(spec, require_chest=True)


@pytest.mark.usefixtures('slow_looks')
def test_t14_unreadable_count_right_after_opening_starts_at_zero(monkeypatch):
    """05:53 / 05:59 (mg-altar7): 12062 and 10200 opened, then the goal rows were unreadable."""
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda _: [])
    spec = minigame_spec(10200)
    ui = _ui(spec)
    ui.solve_t09_spirit_steps = MagicMock(return_value=DONE)
    reads = iter([None])
    monkeypatch.setattr(altar, '_count', lambda *a, **kw: next(reads, len(ui.clicks) - 1))
    monkeypatch.setattr(altar, '_active', lambda _: bool(ui.clicks) and '获取' not in ui.clicks)
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr',
                        lambda _: [_row('修复石柱'), _row('获取', (805, 420))] if ui.clicks else [_row('开启')])
    monkeypatch.setattr(altar, '_interact_at_pillar',
                        lambda ui_, spec_, pos, labels: ui.clicks.append(labels[0]) or True)
    assert ui.solve_t14_altar(spec) == DONE
    assert len(ui.clicks) == 5


def test_t14_unconfirmed_repair_never_visits_second_child(monkeypatch):
    spec = minigame_spec(10200)
    ui = _ui(spec)
    ui.solve_t09_spirit_steps = MagicMock(return_value=DONE)
    monkeypatch.setattr(altar, '_count', lambda *a, **kw: 0)
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: [_row('修复')])
    assert ui.solve_t14_altar(spec) == FAILED
    assert ui.clicks == ['修复']
    ui.field_fight.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()


@pytest.mark.parametrize('owner, child_id', [(10145, 10203), (10194, 10218)])
def test_t14_no_blind_attacks_or_puzzle_casts_at_rotary_pillars(owner, child_id, monkeypatch):
    spec = minigame_spec(owner)
    ui = _ui(spec)
    child = child_playable_spec(spec, child_id)
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: [_row('上层'), _row('中层')])
    monkeypatch.setattr(altar, '_count', lambda *a, **k: 0)
    # Neither pillar opens (two rings only): nothing is tapped; the caller's counter read and repair decide.
    assert altar._child(ui, child, 0) == DONE
    assert not ui.clicks
    ui.field_fight.assert_not_called()


def _guard_ui(monkeypatch, spec, rows, counts, bars=()):
    ui = _ui(spec)
    ui.joystick = SimpleNamespace(camera_turn=MagicMock())
    ui.device.screenshot = lambda: None
    counts, bars = iter(counts), iter(bars)
    monkeypatch.setattr(altar, '_count', lambda *a, **k: next(counts, 0))
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: rows)
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda _: next(bars, []))
    return ui


def _spots(child):
    sign = child.object_world_pos(child.objects_by_spawner(30100)[0])
    return sign, sorted((child.object_world_pos(o) for o in child.objects_by_spawner(99010)),
                        key=lambda g: math.dist(g[:2], sign[:2]))


def test_t14_guard_child_investigates_once_then_fights_and_looks_round(monkeypatch):
    """05:55 (mg-altar7) PL10216: 调查 woke the guards; fight there, look round, then walk to each spot."""
    spec = minigame_spec(10194)
    child = child_playable_spec(spec, 10216)
    rows = [[_row('调查')]]
    ui = _guard_ui(monkeypatch, spec, rows, [])
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: rows[0] if not ui.clicks else [])
    assert altar._child(ui, child, 0) == DONE
    assert ui.clicks == ['调查']
    sign, spots = _spots(child)
    # each empty-screen end goes back to the sign and its three sides before the next guard spot
    assert [m for m in ui.moves if m in spots] == spots and ui.moves[0] == sign
    assert ui.field_fight.call_count == 3
    ui.field_fight.assert_called_with(timeout=90, provoke=True, shiny_action='abort')
    assert ui.joystick.camera_turn.call_count == 12


def test_t14_guard_child_fights_again_while_a_guard_is_in_view(monkeypatch):
    spec = minigame_spec(10194)
    child = child_playable_spec(spec, 10216)
    ui = _guard_ui(monkeypatch, spec, [_row('调查')], [0, 0, 1], bars=[[], [1]])
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: [] if ui.clicks else [_row('调查')])
    assert altar._child(ui, child, 0) == DONE
    assert ui.field_fight.call_count == 2
    sign, spots = _spots(child)
    assert ui.moves[0] == sign and ui.moves[-1] == spots[0]


def test_t14_guard_child_wakes_reset_guards_again(monkeypatch):
    """08:03-08:05 (mg-altar7) PL12064: after the fight the sign offered 调查 again; wake them again (<= 3)."""
    spec = minigame_spec(12062)
    child = child_playable_spec(spec, 12064)
    ui = _guard_ui(monkeypatch, spec, [_row('调查')], [])
    assert altar._child(ui, child, 1) == DONE
    assert ui.clicks == ['调查'] * 4
    assert ui.field_fight.call_count == 6


def test_t14_guard_child_stops_once_the_counter_moves(monkeypatch):
    spec = minigame_spec(10200)
    ui = _guard_ui(monkeypatch, spec, [_row('调查')], [1, 2])
    assert altar._child(ui, child_playable_spec(spec, 10208), 1) == DONE
    assert ui.field_fight.call_count == 1


@pytest.mark.parametrize('rows', [[], [_row('调查'), _row('调查', (805, 420))], [_row('采集')]])
def test_t14_guard_child_taps_only_a_sole_investigation(monkeypatch, rows):
    spec = minigame_spec(10202)
    ui = _guard_ui(monkeypatch, spec, rows, [])
    assert altar._child(ui, child_playable_spec(spec, 10213), 0) == DONE
    assert not ui.clicks
    assert ui.field_fight.call_count == 3


@pytest.mark.parametrize('result, expected', [('avoid', SKIP), ('shiny', SKIP), ('retreat', FAILED),
                                              ('timeout', FAILED)])
def test_t14_guard_result_is_checked(monkeypatch, result, expected):
    spec = minigame_spec(10200)
    ui = _guard_ui(monkeypatch, spec, [_row('调查')], [])
    ui.field_fight.return_value = result
    assert altar._child(ui, child_playable_spec(spec, 10208), 1) == expected
    ui.field_fight.assert_called_once_with(timeout=90, provoke=True, shiny_action='abort')


def test_t14_guard_child_leaves_for_a_special_kibo(monkeypatch):
    spec = minigame_spec(10200)
    ui = _guard_ui(monkeypatch, spec, [_row('调查')], [])
    ui.field_special_kibo = lambda: 'special'
    assert altar._child(ui, child_playable_spec(spec, 10208), 1) == SKIP
    ui.field_fight.assert_not_called()




def test_t14_locked_rotary_pillars_then_investigate_the_sign(monkeypatch):
    """10:10 / 10:12 (mg-altar7) PL12065: both 列序 pillars locked with 0/1; 调查 the child's sign."""
    spec = minigame_spec(12062)
    child = child_playable_spec(spec, 12065)
    ui = _ui(spec)
    monkeypatch.setattr(altar, '_rotary', lambda *a, **k: 'locked')
    monkeypatch.setattr(altar, '_count', lambda *a, **k: 2)
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: [_row('调查')])
    assert altar._child(ui, child, 2) == DONE
    assert ui.clicks == ['调查']
    assert ui.moves[-1] == child.object_world_pos(child.objects_by_spawner(30100)[0])


@pytest.mark.parametrize('rows, gone, far', [
    ([], True, False), ([_row('开启宝箱'), _row('开启宝箱', (805, 420))], False, False), ([], False, True)])
@pytest.mark.usefixtures('slow_looks')
def test_t14_finished_altar_with_no_chest_row_left_has_its_rewards(monkeypatch, rows, gone, far):
    """12-16 19:26 PL10145: three taps opened all three chests, the tier claim credited two."""
    from types import SimpleNamespace

    spec = minigame_spec(10145)
    ui = _ui(spec)
    if far:
        # The walk stopped short: a read away from the cluster never says "none left".
        ui._mg_move_to = lambda plane, pos, **kw: False
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    key = spec.to_route_target().key
    ui._active_route_record = SimpleNamespace(entries={key: {'rewards': {'gold': True, 'finished': True}}})
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: rows)
    assert altar._chests_gone(ui, spec) is gone
    chests = [spec.object_world_pos(o) for o in spec.objects_by_tag('chest_2', 'chest_1', 'chest_0')]
    if not far:
        assert math.dist(ui.moves[-1][:2], tuple(sum(c[i] for c in chests) / 3 for i in range(2))) < .01


def test_t14_four_position_path_covers_every_combination():
    """12-16 19:10-19:15 PL10218: the 6040900 pillars never solved on the 27-state path."""
    from tasks.explore.minigames.solvers_extra import T14_PILLAR_HAMILTONIAN_4

    turns = [0, 0, 0]
    seen4, seen3 = {(0, 0, 0)}, {(0, 0, 0)}
    for layer in T14_PILLAR_HAMILTONIAN_4:
        turns[layer] += 1
        seen4.add(tuple(t % 4 for t in turns))
        seen3.add(tuple(t % 3 for t in turns))
    assert len(T14_PILLAR_HAMILTONIAN_4) == 63 and len(seen4) == 64 and len(seen3) == 27


def test_t14_6040900_pillars_take_the_four_position_path(monkeypatch):
    from tasks.explore.minigames.solvers_extra import T14_PILLAR_HAMILTONIAN, T14_PILLAR_HAMILTONIAN_4

    spec = minigame_spec(10194)
    paths = {}
    def rotary(ui, child, pos, *a, path=None):
        paths.setdefault(child.id, path)
        return 'locked'

    monkeypatch.setattr(altar, '_rotary', rotary)
    monkeypatch.setattr(altar, '_count', lambda *a, **k: 2)
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: [])
    for cid in (10217, 10218):
        altar._child(_ui(spec), child_playable_spec(spec, cid), 2)
    assert paths == {10217: T14_PILLAR_HAMILTONIAN, 10218: T14_PILLAR_HAMILTONIAN_4}


@pytest.mark.usefixtures('slow_looks')
def test_t14_a_sole_chest_row_left_at_the_cluster_is_opened(monkeypatch):
    """21:32:14 (mg-altar8) PL12062: the gold chest still offered its row at the centre after the tier claim."""
    from types import SimpleNamespace

    spec = minigame_spec(12062)
    ui = _ui(spec)
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    ui.chest_count = 0
    ui._active_route_record = SimpleNamespace(entries={spec.to_route_target().key: {'rewards': {'opened': 2}}})
    opened = []
    ui.interact_until_gone = lambda *a, **k: opened.append(1) or True
    ui.loop = lambda **kw: range(8)
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: [] if opened else [_row('宝箱')])
    assert altar._chests_gone(ui, spec) is True
    assert opened == [1] and ui.chest_count == 1
