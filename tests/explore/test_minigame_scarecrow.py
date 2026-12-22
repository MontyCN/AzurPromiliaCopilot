import math
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import numpy as np
import pytest

from tasks.explore.minigames import runner, scarecrow
from tasks.explore.minigames.data import minigame_spec, minigame_specs
from tasks.map.world.world import DONE, FAILED, SKIP


def _scene(monkeypatch, spec, frames):
    ui = runner.WorldMinigames.__new__(runner.WorldMinigames)
    ui._mg_dismount = lambda: None
    ui._mg_move_to = lambda *a, **k: True
    ui._mg_face_nearby = lambda *a: None
    ui.is_in_main = lambda: True
    ui.actions = []
    ui.device = SimpleNamespace(click=ui.actions.append, image=None, screenshot_interval_set=Mock(),
                                stuck_record_clear=Mock())
    ui.field_special_kibo = lambda: 'special' if ui.device.image == 'special' else None
    ui.field_kibo_plates = lambda: []
    ui.appear = lambda a, **kw: a == scarecrow.MG_SUBMAP_CHALLENGE_CHECK and ui.device.image in ('quiet', 'wave')
    ui.is_field_combat = ui.is_auto_fighting = ui.is_combo = lambda: False
    ui.is_hp_bar = lambda: True
    ui.hp_ratio = lambda: .94
    ui.minimap = SimpleNamespace(update=lambda *a, **k: SimpleNamespace(
        position=spec.pos[:2], similarity=.95, inlier=.8, camera=0., local=True, plane=spec.plane))
    ui.joystick = MagicMock()
    ui.handle_guide_card = lambda **kw: False
    ui._mg_try_start_intro_drawer = Mock()
    monkeypatch.setattr('tasks.explore.minigames.prompt.open_prompt', lambda *a, **kw: False)
    monkeypatch.setattr(scarecrow, 'enemy_bars', lambda img: ['enemy'] if img == 'wave' else [])
    monkeypatch.setattr(scarecrow, '_wave_bars', lambda img: scarecrow.enemy_bars(img))
    monkeypatch.setattr(scarecrow, 'boss_hp_ratio', lambda _: None)
    monkeypatch.setattr(scarecrow, 'boss_active_layer_ratio', lambda _: None)
    # The frame-level tests below were written for holding the post; 'tag' has its own tests
    monkeypatch.setattr(scarecrow, 'GUARD_MODE', {spec.id: 'hold'})
    monkeypatch.setattr(scarecrow, 'PLAYED', True)
    ui.now = 0.
    monkeypatch.setattr(scarecrow, 'time', SimpleNamespace(monotonic=lambda: ui.now))
    monkeypatch.setattr(scarecrow.OCR_GUARD_TIMER, 'ocr_single_line', lambda _: f'01:{30 - int(ui.now):02}:00')
    monkeypatch.setattr(scarecrow.OCR_GUARD_HP, 'ocr_single_line', lambda _: '100%')
    monkeypatch.setattr(runner, 'find_safe_interact_row',
                        lambda img, **kw: ('修复稻草人', 'repair') if img == 'prompt' else None)

    def combat(bars, no_burst=False):
        # Every live frame of the defence is handed to the fight controller, with or without a bar
        assert bars == (['enemy'] if ui.device.image == 'wave' else [])
        ui.actions.append(ui.device.image)
        return 'attack'

    ui.control_reset = Mock()
    ui.control_release = Mock()
    ui.control_end = Mock()
    ui.control_step = combat
    ui.field_fight = Mock(side_effect=AssertionError('Do not leave the scarecrow to chase a distant target'))
    stream = iter(frames)

    def loop(**kw):
        for frame in stream:
            ui.now = max(100. if frame == 'end' else 0., ui.now + 1.)
            ui.device.image = frame
            yield frame

    ui.loop = loop
    monkeypatch.setattr(scarecrow, 'open_reward', lambda ui, spec, tag: ui.actions.append(tag) or True)
    return ui


@pytest.mark.parametrize('bad', ['bar', 'combo', None])
def test_scarecrow_pl20396_slow_the_last_step_and_never_turn_during_a_fight(monkeypatch, bad):
    spec = minigame_spec(20396)
    ui = _scene(monkeypatch, spec, ['empty', 'empty', 'prompt', 'prompt'])
    ui.minimap.position = (591.35, 727.51)
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=(592.2, 727.45), similarity=.97, inlier=.71, camera=351.)
    ui._mg_move_to = Mock(return_value=True)
    ui._mg_face_nearby = Mock()
    ui.is_combo = lambda: bad == 'combo'
    monkeypatch.setattr(scarecrow, 'enemy_bars', lambda _: [object()] if bad == 'bar' else [])
    dummy = spec.object_world_pos(spec.objects_by_tag('dummy')[0])
    assert scarecrow._start(ui, spec, dummy) == (FAILED if bad else 'triggered')
    ui._mg_move_to.assert_called_once_with(spec.plane, dummy, threshold=1.6, allow_fly=False, speed='walk', timeout=10.)
    assert ui._mg_face_nearby.call_count == int(not bad)
    assert ui.actions == ([] if bad else ['repair'])


def test_scarecrow_20396_reads_a_ready_prompt_before_turning_away(monkeypatch):
    spec = minigame_spec(20396)
    ui = _scene(monkeypatch, spec, ['prompt', 'prompt', 'empty', 'empty'])
    # 12:18:44: four valid 调查 rows were lost by an unnecessary step.
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=(592.2, 727.45), similarity=.97, inlier=.71, camera=351.)
    ui._mg_face_nearby = Mock()
    monkeypatch.setattr(runner, 'find_safe_interact_row', lambda image, **kw: ('调查', 'investigate'))
    dummy = spec.object_world_pos(spec.objects_by_tag('dummy')[0])
    assert scarecrow._start(ui, spec, dummy) == 'triggered'
    assert ui.actions == ['investigate']
    ui._mg_face_nearby.assert_not_called()


@pytest.mark.parametrize('bad', ['combat', 'auto', 'special', 'popup', 'far', None])
def test_scarecrow_faces_the_dummy_only_after_steady_safe_misses(monkeypatch, bad):
    spec = minigame_spec(20396)
    ui = _scene(monkeypatch, spec, ['empty'] * 4 + ['prompt'] * 2)
    ui._mg_face_nearby = Mock()
    if bad == 'combat':
        ui.is_field_combat = lambda: True
    elif bad == 'auto':
        ui.is_auto_fighting = lambda: True
    elif bad == 'special':
        ui.field_special_kibo = lambda: 'special' if ui.now >= 2 else None
    elif bad == 'popup':
        ui.appear = lambda a, **kw: a == scarecrow.POPUP_CONFIRM
    elif bad == 'far':
        ui.minimap.update = lambda *a, **k: SimpleNamespace(
            position=(593., 736.), similarity=.97, inlier=.71, camera=351.)
    dummy = spec.object_world_pos(spec.objects_by_tag('dummy')[0])
    result = scarecrow._start(ui, spec, dummy)
    if bad:
        ui._mg_face_nearby.assert_not_called()
        assert result in (SKIP, FAILED)
        assert not ui.actions
    else:
        assert result == 'triggered'
        ui._mg_face_nearby.assert_called_once_with(dummy)
        assert ui.actions == ['repair']


@pytest.mark.parametrize('similarity, timer, hp, expected', [
    (.746, '01:27:65', '100%', True),  # PL20351, timer MM:SS:hundredths
    (.746, '00:56:40', '48%', True),
    (.105, '01:28:62', '', False),  # entrance, timer alone before the objectives
    (.746, '01:27:65', '', False),
    (.746, '', '100%', False),
    (.746, '01:55:65', '99%', False),
    (.746, '00:00:00', '80%', False),
    (.746, '01:27:65', '0%', False),
    (.746, '01:27:65', '110%', False),
    (.132, '01:27:65', '100%', False),
])
def test_scarecrow_pl20351_faint_heading_requires_timer_and_hp(monkeypatch, similarity, timer, hp, expected):
    ui = _scene(monkeypatch, minigame_spec(20351), [])
    ui.appear = lambda a, **kw: a == scarecrow.MG_SUBMAP_CHALLENGE_CHECK and similarity >= kw['similarity']
    monkeypatch.setattr(scarecrow.OCR_GUARD_TIMER, 'ocr_single_line', lambda _: timer)
    monkeypatch.setattr(scarecrow.OCR_GUARD_HP, 'ocr_single_line', lambda _: hp)
    assert scarecrow._active(ui) is expected


@pytest.mark.parametrize('idx', [2, 6])
def test_scarecrow_rejects_unknown_wave_before_opening(monkeypatch, idx):
    spec = minigame_spec(20396)
    ui = _scene(monkeypatch, spec, ['prompt'] * 2 + ['wave'] * 3)
    spec = replace(spec, objects=tuple(replace(o, expand_id=0) if o.idx == idx else o for o in spec.objects))
    assert ui.solve_t23_defense_wave(spec) == SKIP
    assert not ui.actions


def test_scarecrow_flying_elite_below_timer_needs_both_gauges(monkeypatch):
    # PL20396 06:42:21, three rows of muted red and a one-pixel white secondary gauge.
    monkeypatch.setattr(scarecrow, 'enemy_bars', lambda _: [])
    frame = np.full((720, 1280, 3), (83, 91, 126), np.uint8)
    red = [(221, 125, 131), (167, 71, 79), (141, 73, 86)]
    frame[66:69, 623:682] = np.asarray(red, np.uint8)[:, None]
    assert not scarecrow._wave_bars(frame)
    frame[72, 623:682] = (247, 243, 255)
    assert scarecrow._wave_bars(frame) == [scarecrow.EnemyBar(623, 66, 59, 3)]
    frame[70:77, 623:682] = 235  # Flash rather than a thin secondary gauge.
    assert not scarecrow._wave_bars(frame)
    frame[70:77, 623:682] = (83, 91, 126)
    frame[72, 623:682] = 255
    for dx, dy in ((0, -30), (-570, 0), (490, 150)):
        assert not scarecrow._wave_bars(np.roll(frame, (dy, dx), axis=(0, 1)))


def test_scarecrow_close_attacker_needs_level_and_shaded_fill(monkeypatch):
    monkeypatch.setattr(scarecrow, 'enemy_bars', lambda _: [])
    frame = np.full((720, 1280, 3), (45, 70, 90), np.uint8)
    frame[134:144, 864:976] = (230, 68, 87)
    frame[134:136, 864:976] = (249, 156, 154)
    assert not scarecrow._wave_bars(frame)
    frame[112:118, 893:900] = 246
    assert scarecrow._wave_bars(frame) == [scarecrow.EnemyBar(864, 134, 112, 10)]
    frame[134:136, 864:976] = (230, 68, 87)
    assert not scarecrow._wave_bars(frame)


@pytest.mark.parametrize('x,y,w,h', [(1016, 204, 82, 3), (884, 274, 227, 12), (886, 200, 47, 3)])
def test_scarecrow_right_flank_requires_disc_glyph_level_and_bar(monkeypatch, x, y, w, h):
    # 20396_104139, three distances of a Lv.51 attacker against the wheat.
    import cv2

    monkeypatch.setattr(scarecrow, 'enemy_bars', lambda _: [])
    frame = np.full((720, 1280, 3), (45, 70, 90), np.uint8)
    frame[y:y+h, x:x+w] = (213, 77, 93)
    frame[y, x:x+w] = (235, 155, 141)
    assert not scarecrow._wave_bars(frame)
    size = max(20, h * 5)
    cx, cy = x + size // 4, y - size // 2
    cv2.circle(frame, (cx, cy), size // 4, (239, 145, 61), -1)
    assert not scarecrow._wave_bars(frame)
    frame[cy-2:cy+2, cx-2:cx+2] = 241
    assert not scarecrow._wave_bars(frame)
    frame[cy-1:cy+2, x+size:x+size+3] = 172
    assert scarecrow._wave_bars(frame) == [scarecrow.EnemyBar(x, y, w, h)]
    # A bright field next to the badge, a flat streak and a bar over the
    # portraits themselves must not provide the extra sighting.
    sky = frame.copy()
    sky[y-size:y-2, x+int(.75*size):x+w] = 211
    assert not scarecrow._wave_bars(sky)
    assert not scarecrow._wave_bars(np.roll(frame, 1095 - x, axis=1))
    frame[y, x:x+w] = (213, 77, 93)
    assert not scarecrow._wave_bars(frame)


def test_scarecrow_20396_overlap_does_not_inflate_attacker_count(monkeypatch):
    # Same bar in both the left and central windows at x=252 / 253.
    monkeypatch.setattr(scarecrow, 'enemy_bars', lambda _: [])
    frame = np.full((720, 1280, 3), (45, 70, 90), np.uint8)
    frame[176:179, 252:345] = (213, 77, 93)
    frame[176, 252:345] = (236, 145, 121)
    frame[163:169, 262:276] = 240
    frame[182, 252:345] = 240
    bars = scarecrow._wave_bars(frame)
    assert len(bars) == 1 and bars[0].y == 176 and abs(bars[0].x - 252) <= 1


@pytest.mark.parametrize('x,y,w,h', [(30, 217, 191, 8), (186, 148, 79, 2), (224, 170, 83, 3), (35, 300, 56, 4)])
def test_scarecrow_edge_threat_needs_both_level_and_shaded_bar(monkeypatch, x, y, w, h):
    # 08:06:55 / 08:07:08 / 08:07:12 / 08:07:15 on PL20396.
    monkeypatch.setattr(scarecrow, 'enemy_bars', lambda _: [])
    frame = np.full((720, 1280, 3), (68, 96, 123), np.uint8)
    frame[y:y+h, x:x+w] = (225, 75, 96)
    frame[y, x:x+w] = (239, 146, 144)
    assert not scarecrow._wave_bars(frame)
    frame[y-17:y-10, x+8:x+17] = 217
    bar, = scarecrow._wave_bars(frame)
    assert abs(bar.x - x) <= 1 and bar.y == y and bar.w == w
    frame[y, x:x+w] = (225, 75, 96)
    assert not scarecrow._wave_bars(frame)


def test_scarecrow_ignores_map_disc_and_flat_overlay(monkeypatch):
    monkeypatch.setattr(scarecrow, 'enemy_bars', lambda _: [])
    frame = np.full((720, 1280, 3), (68, 96, 123), np.uint8)
    for x, y in ((110, 125), (56, 265)):
        frame[y:y+4, x:x+66] = (225, 75, 96)
        frame[y, x:x+66] = (239, 146, 144)
        frame[y-17:y-10, x+8:x+17] = 217
    frame[269:272, 56:122] = 245
    assert not scarecrow._wave_bars(frame)


def test_scarecrow_low_elite_health_at_edge_needs_the_entire_secondary_gauge(monkeypatch):
    # 09:46:58.67, a short red fragment above the bright 72px gauge.
    frame = np.full((720, 1280, 3), (68, 96, 123), np.uint8)
    monkeypatch.setattr(scarecrow, 'enemy_bars', lambda _: [])
    frame[279:283, 210:240] = (220, 84, 95)
    assert not scarecrow._wave_bars(frame)
    frame[287, 210:240] = 245
    assert not scarecrow._wave_bars(frame)
    frame[287, 240:283] = 245
    bar, = scarecrow._wave_bars(frame)
    assert bar.y == 279 and bar.w == 30


def _defence(monkeypatch, frames, pid=20396):
    spec = minigame_spec(pid)
    ui = _scene(monkeypatch, spec, frames)
    anchor = spec.object_world_pos(spec.objects_by_tag('dummy')[0])
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=anchor[:2], similarity=.95, inlier=.8, camera=0., local=True, plane=spec.plane)
    ui.reads = 0

    def clock(_):
        ui.reads += 1
        return f'01:{30 - int(ui.now):02}:00'

    monkeypatch.setattr(scarecrow.OCR_GUARD_TIMER, 'ocr_single_line', clock)
    return ui, spec, anchor


@pytest.mark.parametrize('pid', [spec.id for spec in minigame_specs(types=[23])])
def test_scarecrow_fights_every_live_frame_without_waiting_for_a_bar(monkeypatch, pid):
    # 00:56:51-00:57:22 on PL20356: 9 inputs in 27.5s while two-frame bar checks failed over the wheat.
    ui, spec, _ = _defence(monkeypatch, ['prompt'] * 2 + ['quiet'] * 3 + ['wave'] + ['quiet'] * 8 + ['end'] * 3, pid)
    assert ui.solve_t23_defense_wave(spec) == DONE
    # Two ticking reads start the defence, then every frame is an input
    assert ui.actions == ['repair'] + ['quiet', 'quiet', 'wave'] + ['quiet'] * 8 + ['chest']
    ui.control_reset.assert_called_once_with(keep_team=True, record_ocr=False)
    ui.control_end.assert_called_once_with()


def test_scarecrow_reads_the_clock_every_few_seconds_once_running(monkeypatch):
    ui, spec, _ = _defence(monkeypatch, ['prompt'] * 2 + ['quiet'] * 12)
    assert ui.solve_t23_defense_wave(spec) == FAILED
    # 2 reads to confirm, then one per CLOCK_INTERVAL of the 10 remaining one-second frames
    assert ui.reads == 2 + 5


def test_scarecrow_lost_before_the_end_never_goes_to_the_chest(monkeypatch):
    ui, spec, _ = _defence(monkeypatch, ['prompt'] * 2 + ['quiet'] * 4 + ['failed'] * 3)
    assert ui.solve_t23_defense_wave(spec) == FAILED
    assert 'chest' not in ui.actions
    ui.control_end.assert_called_once_with()


@pytest.mark.parametrize('when', ['before', 'during'])
def test_scarecrow_special_kibo_always_leaves(monkeypatch, when):
    ui, spec, _ = _defence(monkeypatch, ['prompt'] * 2 + ['quiet'] * 6)
    start = 3 if when == 'before' else 6
    ui.field_special_kibo = lambda: 'rare' if ui.now >= start else None
    assert ui.solve_t23_defense_wave(spec) == SKIP
    assert ui.actions == ['repair'] + ['quiet'] * (0 if when == 'before' else 2)


@pytest.mark.parametrize('level, real', [(0, False), (5, False), (9, True)])
def test_scarecrow_plate_needs_its_level_text(level, real):
    # 20355 07:12: a 0.71 icon match on a far hillside had no white Lv.NN and skipped the challenge
    image = np.full((720, 1280, 3), (150, 120, 60), np.uint8)
    image[200, 870:870 + level] = 230
    assert scarecrow._plate_level(image, SimpleNamespace(icon=(919, 205))) is real


def test_scarecrow_returns_only_from_a_steady_reading(monkeypatch):
    ui, spec, anchor = _defence(monkeypatch, ['prompt'] * 2 + ['quiet'] * 8)
    away = (anchor[0] + 16., anchor[1])
    path = {5: (anchor[0] + 16.9, anchor[1]), 6: away, 7: away}
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=path.get(int(ui.now), anchor[:2]), similarity=.95, inlier=.8, camera=0., local=True,
        plane=spec.plane)
    steps = []
    monkeypatch.setattr(scarecrow, '_return_step', lambda ui, fix, anchor, distance: steps.append(ui.now))
    assert ui.solve_t23_defense_wave(spec) == FAILED
    # 5: still moving after a skill, 6: moved 0.9 m since, 7: steady, one pulse back
    assert steps == [7.]
    assert ui.actions == ['repair', 'quiet'] + ['quiet'] * 3


def test_scarecrow_walks_back_from_far(monkeypatch):
    ui, spec, anchor = _defence(monkeypatch, ['prompt'] * 2 + ['quiet'] * 6)
    far = (anchor[0] + 20., anchor[1])
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=far if 5 <= ui.now <= 6 else anchor[:2], similarity=.95, inlier=.8, camera=0., local=True,
        plane=spec.plane)
    ui._mg_move_to = Mock(return_value=True)
    assert ui.solve_t23_defense_wave(spec) == FAILED
    # The approach to the post, then back from 20 m on each frame: past HOLD_LIMIT nothing waits for a steady fix
    assert ui._mg_move_to.call_count == 3
    ui._mg_move_to.assert_called_with(spec.plane, anchor, threshold=2., allow_fly=False, speed='run', timeout=8.)


def test_scarecrow_quiet_view_turns_to_the_current_lane(monkeypatch):
    ui, spec, anchor = _defence(monkeypatch, ['prompt'] * 2 + ['quiet'] * 8)
    assert ui.solve_t23_defense_wave(spec) == FAILED
    spawns = [spec.object_world_pos(o) for idx in spec.parsed_params()['MonsterGroupIndexes'].split(',')
              for o in spec.objects if str(o.idx) == idx]
    view = scarecrow._lane_view(anchor, spawns, 0., 10)
    turns = [c.args[0] for c in ui.joystick.camera_turn.call_args_list]
    expected = scarecrow._view_turn(0., view)
    assert turns and all(t == expected for t in turns) if expected is not None else not turns


def test_scarecrow_hold_goes_back_at_once_past_the_limit_and_keeps_lock_on(monkeypatch):
    ui, spec, anchor = _defence(monkeypatch, ['prompt'] * 2 + ['quiet'] * 6)
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=(anchor[0] + 19., anchor[1]) if ui.now == 5 else anchor[:2], similarity=.95, inlier=.8, camera=0.,
        local=True, plane=spec.plane)
    steps = []
    monkeypatch.setattr(scarecrow, '_return_step', lambda ui, fix, target, distance: steps.append((ui.now, target)))
    locks = []
    step = ui.control_step

    def control_step(bars, no_burst=False):
        locks.append(ui._manual_locked)
        return step(bars)

    ui.control_step = control_step
    assert ui.solve_t23_defense_wave(spec) == FAILED
    assert steps == [(5., anchor)]
    # 20396 18:56: fliers hover 8-10 m from the post, the controller's lock-on is left to work on them
    assert locks and not any(locks)


def test_guard_plan_meets_each_trio_on_its_lane_and_stays_out_after_the_last():
    anchor, spawns = (0., 0., 0.), [(18., 0., 0.), (0., 18., 0.), (-18., 0., 0.), (0., -18., 0.)]
    plan = scarecrow.GuardPlan(1, 'tag', anchor, spawns, 10)
    # Birds walk 2 m/s from 18 m: they pass 9 m out about 4 s after their spawn
    assert plan.target(0.) == ((9., 0., 0.), scarecrow.TAG_RADIUS)
    assert plan.target(8.9)[0] == (9., 0., 0.)
    # 22:58: birds left behind go back to the post, the later trios are met at their spawn
    assert plan.target(9.1)[0] == (0., 15., 0.)
    assert plan.target(29.1)[0] == (0., -15., 0.)
    # The last trio was met out there: stay away from the post with the birds that follow
    assert plan.target(60.)[0] == (0., -15., 0.)
    assert scarecrow.GuardPlan(1, 'hold', anchor, spawns, 10).target(0.) == (anchor, scarecrow.HOLD_RADIUS)
    assert scarecrow.GuardPlan(1, 'other', anchor, spawns, 10).mode == 'tag'


def test_guard_plan_fights_at_the_post_for_a_while_when_it_loses_hp_and_logs_each_wave():
    anchor, spawns = (0., 0., 0.), [(18., 0., 0.)] * 4
    plan = scarecrow.GuardPlan(1, 'tag', anchor, spawns, 10)
    for t, hp in ((1., 100), (3., 100), (5., 99), (9., 97), (11., 96)):
        plan.record(t, hp)
    # Wave 1 closes with the first reading after 10 s (96%), as 10:26:40 carried 20396's first loss
    assert plan.waves == [4] and plan.lane(11.) == 1 and plan.lane(8.) == 0
    plan.record(14., 93)
    assert plan.lane(14.) == 1
    # 20396 wave 5: 82% -> 58% in about 4 s
    plan.record(15., 82)
    assert plan.target(15.) == (anchor, scarecrow.POST_RADIUS)
    assert plan.target(15. + scarecrow.POST_STAY - .1)[0] == anchor
    assert plan.target(15. + scarecrow.POST_STAY)[0] == plan.points[2]
    assert plan.summary().startswith('tag')


def test_scarecrow_tag_runs_to_the_first_lane(monkeypatch):
    ui, spec, anchor = _defence(monkeypatch, ['prompt'] * 2 + ['quiet'] * 4)
    monkeypatch.setattr(scarecrow, 'GUARD_MODE', {})
    monkeypatch.setattr(scarecrow, '_return_step', lambda *a: None)
    ui._mg_move_to = Mock(return_value=True)
    assert ui.solve_t23_defense_wave(spec) == FAILED
    first = [spec.object_world_pos(o) for idx in spec.parsed_params()['MonsterGroupIndexes'].split(',')
             for o in spec.objects if str(o.idx) == idx][0]
    point = scarecrow.GuardPlan(spec.id, 'tag', anchor, [first], 10).points[0]
    assert math.dist(point[:2], anchor[:2]) == pytest.approx(scarecrow.TAG_DISTANCE)
    ui._mg_move_to.assert_any_call(spec.plane, point, threshold=2., allow_fly=False, speed='run', timeout=4.)


def test_scarecrow_taps_lock_on_again_every_cycle_while_birds_are_in_view(monkeypatch):
    ui, spec, _ = _defence(monkeypatch, ['prompt'] * 2 + ['wave'] * 8)
    ui._manual_locked = False
    taps = []

    def control_step(bars, no_burst=False):
        if bars and not ui._manual_locked:
            ui._manual_locked = True
            taps.append(ui.now)
        return 'attack'

    ui.control_step = control_step
    assert ui.solve_t23_defense_wave(spec) == FAILED
    # One look a second: lock-on on the first wave look, then again after each LOCK_CYCLE
    assert len(taps) >= 3 and all(b - a >= scarecrow.LOCK_CYCLE for a, b in zip(taps[1:], taps[2:]))


def test_scarecrow_steps_in_when_no_row_appears_after_facing(monkeypatch):
    # 20351 10:25:27-36: 1.41 m from the post, ten empty interaction reads, the challenge never started
    spec = minigame_spec(20351)
    ui = _scene(monkeypatch, spec, ['empty'] * 8 + ['prompt'] * 2)
    post = spec.object_world_pos(spec.objects_by_tag('dummy')[0])
    monkeypatch.setattr(scarecrow, '_position', lambda ui: (post[0] + 1.41, post[1]))
    ui._mg_face_nearby = Mock()
    ui._mg_move_to = Mock(return_value=True)
    faces = []
    monkeypatch.setattr(scarecrow, '_face_post', lambda ui, dummy, duration: faces.append(duration))
    dummy = spec.object_world_pos(spec.objects_by_tag('dummy')[0])
    assert scarecrow._start(ui, spec, dummy) == 'triggered'
    ui._mg_move_to.assert_called_with(spec.plane, dummy, threshold=1., allow_fly=False, speed='walk', timeout=4.)
    ui._mg_face_nearby.assert_called_once_with(dummy)
    assert faces == [90]


def test_scarecrow_pushes_toward_the_post_twice_when_the_back_stays_turned(monkeypatch):
    # 20396 14:15: 0.87 m from the post, the character's back to it on 14 empty reads after the step-in
    spec = minigame_spec(20396)
    ui = _scene(monkeypatch, spec, ['empty'] * 13 + ['prompt'] * 2)
    post = spec.object_world_pos(spec.objects_by_tag('dummy')[0])
    monkeypatch.setattr(scarecrow, '_position', lambda ui: (post[0] + .87, post[1]))
    ui._mg_face_nearby = Mock()
    ui._mg_move_to = Mock(return_value=True)
    faces = []
    monkeypatch.setattr(scarecrow, '_face_post', lambda ui, dummy, duration: faces.append(duration))
    dummy = spec.object_world_pos(spec.objects_by_tag('dummy')[0])
    assert scarecrow._start(ui, spec, dummy) == 'triggered'
    assert faces == [90, 160]
    assert ui._mg_move_to.call_count == 2  # the approach and one step-in


def test_scarecrow_claims_the_chest_when_the_defence_is_already_over(monkeypatch):
    # 20351 12:05: no scarecrow, a 宝箱 row on every read and the chest marker 3 m away
    spec = minigame_spec(20351)
    ui = _scene(monkeypatch, spec, ['chest'] * 3)
    monkeypatch.setattr(runner, 'find_safe_interact_row',
                        lambda img, **kw: ('宝箱', 'box') if img == 'chest' and '宝箱' in kw['keywords'] else None)
    assert ui.solve_t23_defense_wave(spec) == DONE
    assert ui.actions == ['chest']
    ui.control_reset.assert_not_called()


def test_scarecrow_20396_refused_entry_check_falls_back_to_facing(monkeypatch):
    # 20396 12:06: face_and_verify refused at 1.6 m and ended the challenge in 1.6 s
    from tasks.explore.minigames import scarecrow_entry

    spec = minigame_spec(20396)
    ui = _scene(monkeypatch, spec, ['empty'] * 3 + ['prompt'] * 2)
    ui._mg_face_nearby = Mock()
    monkeypatch.setattr(scarecrow, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(scarecrow_entry, 'face_and_verify', lambda *a: FAILED)
    dummy = spec.object_world_pos(spec.objects_by_tag('dummy')[0])
    assert scarecrow._start(ui, spec, dummy) == 'triggered'
    ui._mg_face_nearby.assert_called_once_with(dummy)
    assert ui.actions == ['repair']


def test_scarecrow_keeps_the_ultimate_and_the_kibo_for_two_birds(monkeypatch):
    ui, spec, _ = _defence(monkeypatch, ['prompt'] * 2 + ['quiet'] * 2 + ['wave'] * 2 + ['pair'] * 2)
    pair = [SimpleNamespace(x=300, y=200, w=80, h=6), SimpleNamespace(x=700, y=210, w=80, h=6)]
    bars = {'pair': pair, 'wave': ['enemy']}
    monkeypatch.setattr(scarecrow, '_wave_bars', lambda img: bars.get(img, []))
    live = ('quiet', 'wave', 'pair')
    ui.appear = lambda a, **kw: a == scarecrow.MG_SUBMAP_CHALLENGE_CHECK and ui.device.image in live
    seen = []
    ui.control_step = lambda bars, no_burst=False: seen.append((len(bars), no_burst)) or 'attack'
    ui.solve_t23_defense_wave(spec)
    assert (0, True) in seen and (1, True) in seen and (2, False) in seen


def test_scarecrow_steps_off_a_flat_post_it_stands_on(monkeypatch):
    # 20395 12-19 06:04: on top of the damaged post at 0.29 m, no row on any read
    spec = minigame_spec(20395)
    ui = _scene(monkeypatch, spec, ['empty'] * 8 + ['prompt'] * 2)
    dummy = spec.object_world_pos(spec.objects_by_tag('dummy')[0])
    monkeypatch.setattr(scarecrow, '_position', lambda ui: (dummy[0] + .2, dummy[1] + .2))
    ui._mg_face_nearby = Mock()
    ui._mg_move_to = Mock(return_value=True)
    monkeypatch.setattr(scarecrow, '_face_post', lambda *a: None)
    assert scarecrow._start(ui, spec, dummy) == 'triggered'
    point = [c.args[1] for c in ui._mg_move_to.call_args_list if c.kwargs.get('threshold') == .5][0]
    assert math.dist(point[:2], dummy[:2]) == pytest.approx(scarecrow.STEP_OFF)


@pytest.mark.parametrize('kind, held', [('attacker', False), ('ordinary', False), ('unknown', True)])
def test_scarecrow_only_an_unread_plate_holds_the_strike(monkeypatch, kind, held):
    ui, spec, _ = _defence(monkeypatch, ['prompt'] * 2 + ['quiet'] * 7 + ['end'] * 3)
    _name_plates(monkeypatch, lambda: kind if 6 <= ui.now <= 7 else None)
    assert ui.solve_t23_defense_wave(spec) == DONE
    assert ui.actions == ['repair'] + ['quiet'] * (4 if held else 6) + ['chest']


def test_scarecrow_a_special_kibo_read_in_the_round_ends_it(monkeypatch):
    ui, spec, _ = _defence(monkeypatch, ['prompt'] * 2 + ['quiet'] * 7 + ['end'] * 3)
    _name_plates(monkeypatch, lambda: 'special' if ui.now >= 6 else None)
    assert ui.solve_t23_defense_wave(spec) == SKIP
    assert ui.actions == ['repair'] + ['quiet'] * 2
    assert ui.control_end.called


def _name_plates(monkeypatch, kind):
    from tasks.explore.minigames.plate_identity import PlateReader
    from tasks.kibo.plate import KiboPlate

    monkeypatch.setattr(PlateReader, 'look', lambda self, plates, now: (
        [(KiboPlate((600, 200), .8), kind())] if kind() else []))
