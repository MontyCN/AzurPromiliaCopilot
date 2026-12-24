"""Verify T14 repair identities independently of the order of the HUD rows."""

import math
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from tasks.explore.minigames import altar
from tasks.explore.minigames.data import minigame_spec, minigame_specs
from tasks.explore.minigames.runner import OCR_MG_INTERACT
from tasks.explore.minigames.solvers_extra import child_playable_spec, parse_t14_child_ids
from tasks.map.world.world import DONE, FAILED
from tests.explore.test_minigame_altar import _row, _ui


def test_altar_goal_labels_agree_with_the_child_spawners_on_every_board():
    label_for_spawner = {
        99010: '击败守卫怪物修复石柱',
        6021523: '完成祭火之坛修复石柱',
        6021530: '完成列序石柱修复石柱',
        6040900: '完成列序石柱修复石柱',
        6040720: '完成巡灵踏板修复石柱',
        6021490: '完成遗碑方阵修复石柱',
    }
    for spec in minigame_specs(types=[14]):
        goals = altar.repair_goals(spec)
        for cid, goal in zip(parse_t14_child_ids(spec), goals, strict=True):
            child = child_playable_spec(spec, cid)
            labels = {label_for_spawner[o.spawner] for o in child.objects if o.spawner in label_for_spawner}
            assert labels == ({goal} if len(child.objects) > 1 else set())
            if len(child.objects) == 1:
                assert goal == '修复石柱'


@pytest.mark.parametrize('bad', [
    None, 'short', 'other', 'title', 'next_row', 'side', 'unrelated', 'missing', 'one', 'height', 'jp', 'combat',
])
def test_10199_remote_distance_above_the_activation_row(monkeypatch, bad):
    import numpy as np

    from tasks.explore.minigames import cage_route
    from tasks.map.route.walk import load_walk

    spec = minigame_spec(10199)
    ui = _ui(spec)
    origin = spec.object_world_pos(spec.objects_by_tag('main')[0])
    ui.loop = lambda **kw: range(1 if bad == 'one' else 2)
    ui.nav_walk = load_walk
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    ui.appear = lambda *a, **k: False
    ui.camera_set = ui._mg_face_nearby = MagicMock()
    ui.is_auto_fighting = ui.is_combo = ui.is_mounted = ui.is_flying = lambda: False
    ui.field_kibo_plates = lambda: []
    ui.is_field_combat = lambda: bad == 'combat'
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=(214.24, -322.72), plane=spec.plane, local=True, similarity=.98, inlier=.65)
    monkeypatch.setattr(altar, 'game_lang', lambda: 'jp' if bad == 'jp' else 'cn')
    if bad == 'height':
        monkeypatch.setattr(cage_route, '_floor', lambda *args: 134.)
    rows = [_row('开启', (808, 364)), _row('363m', (963, 213))]
    if bad == 'short':
        rows[1].ocr_text = '2m'
    if bad == 'other':
        rows.append(_row('调查', (803, 420)))
    if bad == 'title':
        rows[1].ocr_text = '任务'
    if bad == 'next_row':
        rows[1].center = (963, 321)
    if bad == 'side':
        rows[0].center = (846, 361)
    if bad == 'unrelated':
        rows[0].ocr_text = '开启宝箱'
    if bad == 'missing':
        rows.pop(0)
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: rows[::-1])
    # 12:38 wave 9: '36' (a clipped 363m) stood elsewhere. Any off-slot distance label is now dropped,
    # on the pillar's own floor; 'title', 'other', 'unrelated' and the rest still refuse.
    opened = bad in (None, 'short', 'next_row', 'side', 'jp')
    assert altar._interact_at_pillar(ui, spec, origin, altar.START_ALTAR) is opened
    assert ui.clicks == (['开启'] if opened else [])
    if opened:
        ui.camera_set.assert_not_called()


@pytest.mark.parametrize('bad', [
    None, 'no_unit', 'moved', 'wrong_distance', 'weak', 'double', 'other', 'missing', 'action', 'short',
])
def test_10199_clipped_map_distance_requires_a_complete_second_read(monkeypatch, bad):
    a = _row('363' if bad != 'short' else '36', (980, 233))
    b = _row('开启' if bad != 'action' else '对话', (808, 364))
    label = _row({'no_unit': '363', 'wrong_distance': '365m'}.get(bad, '363m'),
                 (971 if bad == 'moved' else 989, 233))
    label.score = .82 if bad == 'weak' else .999
    labels = [_row('X', (989, 206)), label]
    if bad == 'double':
        labels.append(_row('111m', (934, 233)))
    monkeypatch.setattr(altar.OCR_ALTAR_DISTANCE, 'detect_and_ocr', lambda _: labels)
    rows = altar._without_tracked_marker([b, a], 12062 if bad == 'other' else 10199,
                                         None if bad == 'missing' else object())
    assert rows == ([b] if bad is None else [b, a])


def test_three_independent_counters_are_order_insensitive_and_can_split():
    goals = altar.repair_goals(minigame_spec(10200))
    rows = [_row('修复石柱 0/1'), _row('击败守卫怪物修复石柱（1／1）'),
            _row('完成祭火之坛修复石柱', (123, 261)), _row('1/1', (245, 265))]
    assert altar.repair_progress(rows, goals) == (2, {0, 1})
    assert altar.repair_progress(rows[:-1] + [_row('1/1', (245, 283))], goals) is None
    assert altar.repair_progress(rows + [_row('修复石柱 1/3')], goals) is None
    assert altar.repair_progress(rows + [_row('完成祭火之坛修复石柱 0/1')], goals) is None
    assert altar.repair_progress(rows, altar.repair_goals(minigame_spec(10199))) is None


def test_jp_aggregate_and_individual_labels_survive_the_region_upgrade():
    goals = altar.repair_goals(minigame_spec(10199))
    rows = [_row('石柱を修復する 0/1'), _row('守衛モンスターを倒して石柱を修復する 1/1'),
            _row('巡霊プレートの仕掛けを解いて石柱を修復する 1/1')]
    assert altar.repair_progress(rows, goals) == (2, {0, 1})
    assert altar.repair_progress([_row('石柱を修復する 2/3')], goals) == (2, set())
    assert altar.repaired([_row('石柱を修復する 13/3')]) is None


@pytest.mark.parametrize('bad', [
    None, 'normal', 'other', 'missing', 'wrong_row', 'aggregate', 'one', 'popup', 'jp', 'weak', 'conflicting',
])
def test_10194_white_header_still_needs_two_complete_split_objective_reads(monkeypatch, bad):
    spec = minigame_spec(10194)
    ui = _ui(spec)
    ui.loop = lambda **kwargs: range(1 if bad == 'one' else 2)
    ui.appear = lambda a, **kw: (a == altar.MG_SUBMAP_CHALLENGE_CHECK and bad == 'normal'
                                 or a == altar.POPUP_CONFIRM and bad == 'popup')
    ui.match_white = MagicMock(return_value=bad != 'weak')
    monkeypatch.setattr(altar, 'game_lang', lambda: 'jp' if bad == 'jp' else 'cn')
    goals = altar.repair_goals(spec)
    data = [_row(title + '0/1', (128, y)) for title, y in zip(goals, (259, 285, 312))]
    if bad == 'missing':
        data.pop()
    if bad == 'aggregate':
        data = [_row('修复石柱0/3')]
    if bad == 'wrong_row':
        data[1].center = (128, 311)
    if bad == 'conflicting':
        data.append(_row('修复石柱1/3'))
    if bad == 'other':
        goals = altar.repair_goals(minigame_spec(10200))
    monkeypatch.setattr(altar.OCR_ALTAR_GOALS, 'detect_and_ocr', lambda _: data)
    assert altar._count(ui, goals=goals) == (0 if bad in (None, 'normal') else None)
    if bad is None:
        ui.match_white.assert_called_with(altar.MG_SUBMAP_CHALLENGE_CHECK, threshold=215, similarity=.89)
    assert not ui.clicks


@pytest.mark.parametrize('pl,here', [(10200, (-531.03, -26.72)), (10199, (214.2, -322.7))])
def test_parent_sign_accepts_only_the_stable_single_action(monkeypatch, pl, here):
    spec = minigame_spec(pl)
    ui = _ui(spec)
    origin = spec.object_world_pos(spec.objects_by_tag('main')[0])
    ui.appear = lambda *a, **k: False
    fix = SimpleNamespace(position=here, local=True, similarity=.98, inlier=.75)
    ui.minimap.update = lambda *a, **k: fix
    for rows in ([_row('开启宝箱')], [_row('开启', (803, 339))], [_row('开启'), _row('开启宝箱')]):
        monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: rows)
        assert not altar._press(ui, origin, altar.START_ALTAR)
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: [_row('开启')])
    fix.local = False
    assert not altar._press(ui, origin, altar.START_ALTAR)
    fix.local = True
    assert altar._press(ui, origin, altar.START_ALTAR)
    assert ui.clicks == ['开启']


@pytest.mark.parametrize('bad', [
    [_row('修复石柱', (110, 260)), _row('0/3', (225, 260)), _row('2/3', (303, 260))],
    [_row('修复石柱', (110, 260)), _row('0/3', (84, 260))],
    [_row('修复石柱', (110, 260)), _row('0/3', (225, 300))],
    [_row('击败守卫怪物修复石柱 1/3')],
    [_row('修复石柱 3/3'), _row('修复石柱 0/1')],
    [_row('修复石柱 0/3'), _row('修复石柱 2/1')],
])
def test_inconsistent_rows_do_not_confirm_a_repair(bad):
    assert altar.repair_progress(bad, altar.repair_goals(minigame_spec(10200))) is None


def test_combined_rotary_count_does_not_identify_which_pillar_was_repaired(monkeypatch):
    spec = minigame_spec(10194)
    ui = _ui(spec)
    rows = [_row('完成列序石柱修复石柱1/2'), _row('击败守卫怪物修复石柱1/1')]
    assert altar.repair_progress(rows, altar.repair_goals(spec)) == (2, {0})
    monkeypatch.setattr(altar.OCR_ALTAR_GOALS, 'detect_and_ocr', lambda _: rows)
    # 17:19 (mg-altar7): the twin 列序 children are tried, the later first; neither repairs here, so the visit fails
    tried = []
    def count(*a, completed=None, **k):
        if completed is not None:
            completed.add(0)
        return 2

    monkeypatch.setattr(altar, '_count', count)
    monkeypatch.setattr(altar, '_child', lambda ui_, child, *a: tried.append(child.id) or FAILED)
    assert ui.solve_t14_altar(spec) == FAILED
    assert tried == [10218, 10217]
    assert not ui.clicks
    ui.field_fight.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()


def _rotary_rows(guard=0, left=0, right=0):
    return [_row(f'击败守卫怪物修复石柱{guard}/1', (128, 260)),
            _row(f'完成列序石柱修复石柱{left}/1', (129, 287)), _row(f'完成列序石柱修复石柱{right}/1', (128, 313))]


@pytest.mark.parametrize('bits, known', [
    ((0, 0, 0), set()), ((1, 0, 0), {0}), ((0, 0, 1), set()), ((1, 1, 0), {0}),
    ((0, 1, 1), {1, 2}), ((1, 1, 1), {0, 1, 2}),
])
def test_10194_two_separate_rotary_rows_count_without_guessing_an_identity(bits, known):
    rows = _rotary_rows(*bits)
    goals = altar.repair_goals(minigame_spec(10194))
    assert altar.repair_progress(rows[::-1], goals) == (sum(bits), known)


@pytest.mark.parametrize('bad', ['one', 'duplicate', 'shifted', 'combined', 'aggregate', 'other', 'jp'])
def test_10194_does_not_merge_overlapping_or_conflicting_rows(monkeypatch, bad):
    goals = altar.repair_goals(minigame_spec(10200 if bad == 'other' else 10194))
    rows = _rotary_rows()
    if bad == 'one':
        rows.pop()
    elif bad == 'duplicate':
        rows[2] = rows[1]
    elif bad == 'shifted':
        rows[2].center = (127, 338)
    elif bad == 'combined':
        rows.append(_row('完成列序石柱修复石柱0/2'))
    elif bad == 'aggregate':
        rows.append(_row('修复石柱3/3'))
    elif bad == 'jp':
        monkeypatch.setattr(altar, 'game_lang', lambda: 'jp')
    assert altar.repair_progress(rows, goals) is None


@pytest.mark.usefixtures('slow_looks')
def test_10194_twin_rotary_rows_try_the_unconfirmed_child(monkeypatch):
    spec = minigame_spec(10194)
    ui = _ui(spec)
    monkeypatch.setattr(altar.OCR_ALTAR_GOALS, 'detect_and_ocr', lambda _: _rotary_rows(1, 0, 1))
    # the twin that repairs ends at 3/3 and the parent's 获取 follows
    counts = iter([2, 2, 2, 3, 3])

    def count(*a, completed=None, **k):
        if completed is not None:
            completed.add(0)
        return next(counts, 3)

    monkeypatch.setattr(altar, '_count', count)
    tried = []
    monkeypatch.setattr(altar, '_child', lambda ui_, child, *a: tried.append(child.id) or DONE)
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: [_row('获取')])
    assert ui.solve_t14_altar(spec) == DONE
    assert tried == [10218]
    assert ui.clicks == ['获取']
    ui.field_fight.assert_not_called()


@pytest.mark.usefixtures('slow_looks')
def test_10194_rotary_checks_parent_progress_after_a_turn(monkeypatch):
    spec = minigame_spec(10194)
    child = child_playable_spec(spec, 10217)
    ui = _ui(spec)
    # One read finds the rings already open, two more for the turn, then the cycle.
    rows = iter([[_row(label) for label in altar.RINGS]] * 3 + [[], []])
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: next(rows))
    monkeypatch.setattr(altar.OCR_ALTAR_GOALS, 'detect_and_ocr', lambda _: _rotary_rows(1, 1, 0))
    assert altar._child(ui, child, 1, altar.repair_goals(spec)) == DONE
    assert ui.clicks == ['下层']
    ui._mg_claim_all_rewards.assert_not_called()


@pytest.mark.parametrize('case', ['look', 'two_looks', 'far', 'never_opens', 'open'])
def test_10203_investigates_the_rotary_pillar_before_its_rings(monkeypatch, case):
    """07:58 wave cl: 调查 above two 月麻 gather rows, no ring control until the pillar is investigated."""
    spec = minigame_spec(10145)
    child = child_playable_spec(spec, 10203)
    pos = (-272.7, -371.9, 109.632)
    ui = _ui(child)
    ui.minimap.position = (-278.0, -371.9) if case == 'far' else (-271.38, -372.9)
    ui.loop = lambda **kw: range(6)

    def read(_):
        if case == 'open' or (ui.clicks and case != 'never_opens'):
            return [_row(label) for label in altar.RINGS]
        looks = [_row('调查')] * (2 if case == 'two_looks' else 1)
        return looks + [_row('月麻', (808, 412)), _row('月麻', (808, 460))]

    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', read)
    assert altar._open_rings(ui, child, pos) is (case in ('look', 'open'))
    assert ui.clicks == (['调查'] if case in ('look', 'never_opens') else [])


@pytest.mark.usefixtures('slow_looks')
def test_resume_runs_only_the_confirmed_unfinished_child(monkeypatch):
    spec = minigame_spec(10200)
    ui = _ui(spec)
    ui.solve_t09_spirit_steps = MagicMock(return_value=DONE)

    def objectives(_):
        return [_row('击败守卫怪物修复石柱1/1'), _row('修复石柱1/1'),
                _row(f'完成祭火之坛修复石柱{int(bool(ui.clicks))}/1')]

    monkeypatch.setattr(altar.OCR_ALTAR_ROWS_CN, 'detect_and_ocr', objectives)
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: [_row('修复'), _row('获取', (805, 420))])
    assert ui.solve_t14_altar(spec) == DONE
    # the child repair, then (13:39 mg-altar7) the parent pillar's 获取 with all three 1/1
    assert ui.clicks == ['修复', '获取']
    assert ui.solve_t09_spirit_steps.call_args.args[0].id == 10174
    ui.field_fight.assert_not_called()
    ui._mg_claim_all_rewards.assert_called_once_with(spec, require_chest=True)


def test_progress_with_alternating_child_identities_never_arms_a_resume(monkeypatch):
    spec = minigame_spec(10200)
    ui = _ui(spec)
    rows = iter([[_row(f'击败守卫怪物修复石柱{n}/1'), _row(f'修复石柱{1 - n}/1'),
                  _row('完成祭火之坛修复石柱0/1')] for n in (1, 0, 1, 0)])
    monkeypatch.setattr(altar.OCR_ALTAR_ROWS_CN, 'detect_and_ocr', lambda _: next(rows))
    assert ui.solve_t14_altar(spec) == FAILED
    assert not ui.clicks and len(ui.moves) == 1
    ui._mg_claim_all_rewards.assert_not_called()


def test_10200_slow_fade_and_truncated_counter_need_two_later_full_reads(monkeypatch):
    spec = minigame_spec(10200)
    ui = _ui(spec)
    goals = altar.repair_goals(spec)
    noisy = [_row('完成祭火之坛修复石柱0./1'), _row('击败守卫怪物修复石柱0/'), _row('修复石柱0/1')]
    good = [_row(f'{goal}0/1') for goal in goals]
    assert altar.repair_progress(noisy, goals) is None
    assert altar.repair_progress(noisy[:1] + good[1:], goals) is None
    # Wave 9 (10194/12062): a named goal whose '/1' is cut still counts by its numerator.
    assert altar.repair_progress([good[0], noisy[1], good[2]], goals) == (0, frozenset())
    reads = MagicMock(side_effect=[noisy, good, good[::-1]])
    monkeypatch.setattr(altar.OCR_ALTAR_ROWS_CN, 'detect_and_ocr', reads)
    monkeypatch.setattr(altar, '_active', lambda _: ui.device.image != 'fading')

    def frames(skip_first, timeout):
        assert not skip_first
        # Model a stream where each screenshot alone takes the whole time budget.
        timeout.limit = 0.
        timeout.start()
        for frame in ('fading', 'partial', 'first', 'second'):
            if timeout.reached():
                break
            ui.device.image = frame
            yield None

    ui.loop = frames
    completed = set()
    assert altar._count(ui, goals=goals, completed=completed) == 0
    assert reads.call_count == 3 and not completed and not ui.clicks


@pytest.mark.parametrize('bad', [
    'missing', 'wrong_label', 'misplaced', 'duplicate', 'extra_counter', 'unreadable', 'wrong_denominator',
    'different_value', 'one_read', 'other_altar', 'jp', None,
])
def test_10199_covered_guard_requires_two_full_independent_fractions(monkeypatch, bad):
    spec = minigame_spec(10200 if bad == 'other_altar' else 10199)
    ui = _ui(spec)
    goals = altar.repair_goals(spec)
    label = goals[1] if bad != 'wrong_label' else '击败怪物修复石柱'
    row = _row(label + '0!', (119, 314 if bad == 'misplaced' else 286))
    rows = [_row(goals[0] + '1/1', (127, 261)), row, _row('修复石柱0/1', (81, 313)), _row('384m', (215, 327))]
    if bad == 'missing':
        rows.pop(0)
    if bad == 'duplicate':
        rows.append(row)
    if bad == 'extra_counter':
        rows.append(_row('1/1', (240, 285)))
    raw = {'unreadable': '011', 'wrong_denominator': '0/3', 'different_value': '1/1'}.get(bad, '0/1')
    fraction = MagicMock(side_effect=[raw] + ([''] if bad == 'one_read' else [raw]) * 3)
    monkeypatch.setattr(altar, 'game_lang', lambda: 'jp' if bad == 'jp' else 'cn')
    monkeypatch.setattr(altar.OCR_ALTAR_ROWS_CN, 'detect_and_ocr', lambda _: rows)
    monkeypatch.setattr(altar.OCR_ALTAR_GOALS, 'detect_and_ocr', lambda _: rows)
    monkeypatch.setattr(altar.OCR_ALTAR_GUARD_CN, 'ocr_single_line', fraction)
    completed = set()
    result = altar._count(ui, goals=goals, completed=completed)
    assert row.ocr_text == label + '0!'
    assert result == (1 if bad is None else None)
    assert completed == ({0} if bad is None else set())
    if bad in ('wrong_label', 'misplaced', 'duplicate', 'extra_counter', 'other_altar', 'jp'):
        fraction.assert_not_called()
    assert not ui.clicks


@pytest.mark.parametrize('pl, lang', [(10200, 'jp'), (10194, 'cn')])
def test_long_or_grouped_goals_keep_the_full_reader(monkeypatch, pl, lang):
    spec = minigame_spec(pl)
    ui = _ui(spec)
    monkeypatch.setattr(altar, 'game_lang', lambda: lang)
    row = _row('石柱を修復する 0/3' if lang == 'jp' else '修复石柱 0/3')
    full = MagicMock(return_value=[row])
    monkeypatch.setattr(altar.OCR_ALTAR_GOALS, 'detect_and_ocr', full)
    assert altar._count(ui, goals=altar.repair_goals(spec)) == 0
    assert full.call_count == 2


def test_pillar_turn_still_requires_two_matching_rows(monkeypatch):
    spec = minigame_spec(10200)
    ui = _ui(spec)
    ui.minimap.update = lambda *a, **k: SimpleNamespace(position=ui.minimap.position, local=True,
                                                        similarity=.96, inlier=.8)
    pos = (spec.pos[0], spec.pos[1] + 1.9, spec.pos[2])
    ui.camera_set = MagicMock()
    ui._mg_face_nearby = MagicMock()
    rows = iter([[], [], [], [], [_row('修复')], [], [_row('修复')], [_row('修复')]])
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: next(rows))
    assert altar._interact_at_pillar(ui, spec, pos, altar.REPAIR)
    ui.camera_set.assert_called_once()
    ui._mg_face_nearby.assert_called_once_with(pos)
    assert ui.clicks == ['修复']


@pytest.mark.parametrize('case', [
    'wolves', 'wild', 'special', 'displaced', 'wrong_plane', 'late_combat', 'miss', 'single', 'ready', 'turn',
    'herd',
])
def test_10145_rechecks_displacement_and_the_camera_before_trying_again(monkeypatch, case):
    import numpy as np

    spec = minigame_spec(10145)
    origin = spec.object_world_pos(spec.objects_by_tag('main')[0])
    ui = _ui(spec)
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    ui.is_combo = ui.is_auto_fighting = ui.is_flying = ui.is_mounted = lambda: False
    ui.appear = lambda *a, **k: False
    ui.camera_set = MagicMock()
    # PL10199 d15: a far herd in the arrival view, gone once the camera faced the pillar.
    ui.field_kibo_plates = lambda: [object()] if case == 'wild' or (case == 'herd' and not ui.camera_set.called) else []
    ui.field_special_kibo = lambda: 'rare' if case == 'special' else None
    ui._mg_face_nearby = MagicMock()
    ui.is_field_combat = lambda: case == 'late_combat' and ui._mg_face_nearby.called
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda _: [object()] if case == 'wolves' else [])

    def update(*a, **k):
        pos = (-278.34, -413.32)
        if ui.camera_set.called and case == 'displaced':
            pos = (-282.4, -411.9)
        elif ui._mg_face_nearby.called:
            pos = (-278.99, -409.73)
        return SimpleNamespace(position=pos, local=True, plane=101000 if case == 'wrong_plane' else 100000,
                               camera=30., rotation=168., similarity=.95, inlier=.7)

    ui.minimap.update = update
    rows = iter([[_row('开启')]] + [[]] * 3)

    def prompts(_):
        if case == 'ready' or case in ('turn', 'herd') and ui.camera_set.call_count == 2:
            return [_row('开启')]
        if case == 'single' and ui.camera_set.call_count == 2:
            return next(rows)
        return []

    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', prompts)
    assert altar._interact_at_pillar(ui, spec, origin, altar.START_ALTAR) is (case in ('ready', 'turn', 'herd'))
    if case in ('wolves', 'special', 'ready', 'wrong_plane'):
        assert not ui.moves and not ui.camera_set.called
    elif case == 'wild':
        # 10:41 wave 7b: a plain wild plate is logged; the turn and the second read still happen.
        assert ui.camera_set.call_count == 2
    elif case == 'displaced':
        assert not ui.moves and not ui._mg_face_nearby.called
    elif case == 'late_combat':
        assert ui.camera_set.call_count == 1
    else:
        assert ui.camera_set.call_count == 2
        assert ui.camera_set.call_args.args[0] == pytest.approx(167., abs=.5)
    assert ui.clicks == (['开启'] if case in ('turn', 'ready', 'herd') else [])


@pytest.mark.parametrize('bad', [
    'one', 'off_centre', 'other_action', 'second_action', 'pin_near_action', 'no_range', 'odd_range', 'unpaired',
    'wrong_plane', 'global', 'weak', 'too_far', 'wrong_layer', 'unknown_layer', 'popup', 'combat', 'wild', 'special',
    'large', 'other', 'jp', None,
])
def test_12062_only_excludes_the_remote_tracked_marker_from_the_start_row(monkeypatch, bad):
    import numpy as np

    from tasks.explore.minigames import cage_route, camps
    from tasks.map.route.walk import load_walk

    spec = minigame_spec(12062)
    origin = spec.object_world_pos(spec.objects_by_tag('main')[0])
    ui = _ui(spec)
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    ui.nav_walk = load_walk
    ui.is_auto_fighting = ui.is_combo = ui.is_mounted = ui.is_flying = lambda: False
    # A plain plate no longer stops a pillar press; 'wild' is now a special kibo arriving.
    ui.field_kibo_plates = lambda: []
    ui.field_special_kibo = lambda: 'special' if bad in ('special', 'wild') else None
    ui.appear = lambda a, **k: bad == 'popup' and a == altar.POPUP_CONFIRM
    ui.camera_set = ui._mg_face_nearby = MagicMock()
    ui.loop = lambda **kw: range(1 if bad == 'one' else 2)
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=(-463., 413.4) if bad == 'too_far' else (-464.4, 413.4),
        plane=101000 if bad == 'wrong_plane' else spec.plane, local=bad != 'global',
        similarity=.52 if bad == 'weak' else .96, inlier=.69)
    monkeypatch.setattr(altar, 'game_lang', lambda: 'jp' if bad == 'jp' else 'cn')
    monkeypatch.setattr(camps, '_close_plate', lambda _: bad == 'large')
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda _: [1] if bad == 'combat' else [])
    if bad == 'wrong_layer':
        monkeypatch.setattr(cage_route, '_floor', lambda *a: 128.)
    elif bad == 'unknown_layer':
        ui.nav_walk = lambda _: None
    rows = [_row('开启', (808, 364)), _row('文', (943, 484)), _row('1273m', (944, 519))]
    if bad == 'off_centre':
        rows[0].center = (890, 364)
    elif bad == 'other_action':
        rows[0].ocr_text = '开启宝箱'
    elif bad == 'second_action':
        rows.append(_row('调查', (810, 410)))
    elif bad == 'pin_near_action':
        rows[1].center = (811, 404)
    elif bad == 'no_range':
        rows.pop()
    elif bad == 'odd_range':
        rows[2].ocr_text = '12m'
    elif bad == 'unpaired':
        rows[1].center = (938, 484)
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: rows[::-1])
    if bad == 'other':
        spec = minigame_spec(10200)
    # In JP there is no 12062 entrance: the generic marker drop applies (wave 9).
    opened = bad in (None, 'jp')
    assert altar._interact_at_pillar(ui, spec, origin, altar.START_ALTAR) is opened
    assert ui.clicks == (['开启'] if opened else [])
    if opened:
        ui.camera_set.assert_not_called()


@pytest.mark.parametrize('case', ['plinth', 'stand', 'far', 'stays', 'facing'])
def test_10194_reads_the_prompt_from_the_ground_west_of_the_plinth(monkeypatch, case):
    """12-15 05:21: dropped on the plinth 1.06 m from the anchor, no 开启 before or after facing it."""
    import numpy as np

    spec = minigame_spec(10194)
    origin = spec.object_world_pos(spec.objects_by_tag('main')[0])
    ui = _ui(spec)
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    ui.is_combo = ui.is_auto_fighting = ui.is_flying = ui.is_mounted = lambda: False
    ui.appear = lambda *a, **k: False
    ui.field_kibo_plates = lambda: []
    ui.camera_set = MagicMock()
    ui._mg_face_nearby = MagicMock()
    ui.minimap.position = {'plinth': (274.89, -317.91), 'stand': (274.1, -317.84),
                           'far': (279.6, -318.6), 'stays': (274.89, -317.91), 'facing': (271.9, -319.2)}[case]
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=ui.minimap.position, local=True, plane=spec.plane, similarity=.95, inlier=.7)
    monkeypatch.setattr(altar, 'game_lang', lambda: 'cn')
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda _: [])

    facing = []

    def move(plane, pos, **kw):
        assert not kw['allow_fly'] and kw['speed'] == 'walk'
        ui.moves.append(pos)
        if pos[:2] == origin[:2]:
            # 07:55 wave cl: the walk into the plinth stops 1.5 m out, facing the anchor.
            ui.minimap.position = (274.12, -318.05)
            facing.append(True)
        elif case != 'stays':
            ui.minimap.position = pos[:2]
        return True

    ui._mg_move_to = move
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: (
        [_row('开启')] if abs(ui.minimap.position[0] - 274.05) <= .1 and (case != 'facing' or facing) else []))
    # 14:31 wave 11: a stuck stand walk within 1.6 m still reads and walks into the plinth ('stays').
    opened = case in ('plinth', 'stand', 'facing', 'stays')
    assert altar._interact_at_pillar(ui, spec, origin, altar.START_ALTAR) is opened
    assert ui.clicks == (['开启'] if opened else [])
    assert len(ui.moves) == {'plinth': 1, 'stays': 3, 'facing': 2}.get(case, 0)
    ui._mg_face_nearby.assert_not_called()


@pytest.mark.parametrize('case', ['wolves', 'quiet', 'special', 'lost', 'jp', 'second_wave'])
def test_10145_answers_the_pack_that_attacks_at_the_entrance(monkeypatch, case):
    """12-13 22:07 and 12-14 10:33: Lv.9 伶牙狼 with HP bars bit the hero at the pillar."""
    import numpy as np

    spec = minigame_spec(10145)
    origin = spec.object_world_pos(spec.objects_by_tag('main')[0])
    ui = _ui(spec)
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    ui.appear = lambda *a, **k: False
    ui.is_combo = ui.is_auto_fighting = lambda: False
    ui.is_field_combat = lambda: case != 'quiet' and (not ui.field_fight.called or (
        case == 'second_wave' and ui.field_fight.call_count == 1))
    ui.field_special_kibo = lambda: 'rare' if case == 'special' else None
    ui.field_fight = MagicMock(return_value='avoid' if case == 'lost' else 'win')
    monkeypatch.setattr(altar, 'game_lang', lambda: 'jp' if case == 'jp' else 'cn')
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda _: [])
    tries = []
    # 10:42 wave 7b: the pack came back after a 'win'; the third press opened.
    need = 3 if case == 'second_wave' else 2
    monkeypatch.setattr(altar, '_interact_at_pillar', lambda *a: tries.append(a) or len(tries) >= need)
    monkeypatch.setattr(altar, '_walk', lambda *a: True)
    # An unconfirmed partial count ends the visit after the entrance (an unreadable one now means 0/3).
    monkeypatch.setattr(altar, '_count', lambda *a, **k: 1)
    assert altar.altar(ui, spec) == FAILED
    fought = {'wolves': 1, 'lost': 1, 'second_wave': 2}.get(case, 0)
    assert ui.field_fight.call_count == fought
    if fought:
        assert ui.field_fight.call_args.kwargs == {'timeout': 90, 'provoke': False, 'shiny_action': 'abort'}
    assert len(tries) == {'wolves': 2, 'second_wave': 3}.get(case, 1)
    assert all(t[2] == origin for t in tries)


def test_10202_steps_off_the_pedestal_to_the_east_stand(monkeypatch):
    """08:17 wave cl: dropped onto the pedestal 0.6 m from the anchor, no row; opened from the east on 12-13."""
    import numpy as np

    spec = minigame_spec(10202)
    origin = spec.object_world_pos(spec.objects_by_tag('main')[0])
    ui = _ui(spec)
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    ui.is_combo = ui.is_auto_fighting = ui.is_flying = ui.is_mounted = lambda: False
    ui.appear = lambda *a, **k: False
    ui.field_kibo_plates = lambda: []
    ui.camera_set = MagicMock()
    ui._mg_face_nearby = MagicMock()
    ui.minimap.position = (207.33, 277.67)
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=ui.minimap.position, local=True, plane=spec.plane, similarity=.95, inlier=.7)
    monkeypatch.setattr(altar, 'game_lang', lambda: 'cn')
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda _: [])
    monkeypatch.setattr('tasks.explore.minigames.altar_main_side.open_from_south', lambda *a: None)
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: (
        [_row('开启')] if math.dist(ui.minimap.position, (209.2, 277.63)) <= .1 else []))
    assert altar._interact_at_pillar(ui, spec, origin, altar.START_ALTAR)
    assert ui.clicks == ['开启'] and ui.moves[0][:2] == (209.2, 277.63)


def test_10210_layer_turns_while_the_ring_controls_stay(monkeypatch):
    """10:47 wave 7b: after 下层 the rows stayed in place while the layer turned (its glyph changed)."""
    spec = minigame_spec(10194)
    child = child_playable_spec(spec, 10217)
    ui = _ui(spec)
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: [_row(label) for label in altar.RINGS])
    monkeypatch.setattr(altar, 'Timer', lambda *a, **k: SimpleNamespace(start=lambda: SimpleNamespace(
        reached=lambda: True)))
    # The parent counts the repair after the second turn.
    monkeypatch.setattr(altar.OCR_ALTAR_GOALS, 'detect_and_ocr', lambda _: _rotary_rows(1, int(len(ui.clicks) >= 2), 0))
    assert altar._child(ui, child, 1, altar.repair_goals(spec)) == DONE
    assert len(ui.clicks) == 2
