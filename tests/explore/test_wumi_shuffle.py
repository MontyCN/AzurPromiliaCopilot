from contextlib import nullcontext
from types import SimpleNamespace

import numpy as np
import pytest

from tasks.explore.minigames import runner
from tasks.explore.minigames.data import minigame_spec, minigame_specs
from tasks.explore.minigames.wumi_shuffle import OCR_WUMI_COUNT, WumiShuffle, crate_approach, ordered_crates


def test_t31_slot_order_on_all_boards():
    for spec in minigame_specs(types=[31]):
        slots = ordered_crates(spec)
        raw = spec.objects_by_spawner(30050)
        assert slots == [spec.object_world_pos(raw[i]) for i in [4, 3, 2, 0, 1]]
        for index, slot in enumerate(slots):
            stand = np.array(crate_approach(spec, slots, index))
            assert np.linalg.norm(stand - slot) == pytest.approx(0.75)
            assert index == np.argmin(np.linalg.norm(np.array(slots) - stand, axis=1))


def test_022838_raised_face_confirms_entry_before_any_pair():
    """The first crate shifts (-22,-51) in the sole airborne frame, then lands before the next."""
    idle = np.random.default_rng(42).integers(20, 85, (720, 1280, 1), dtype=np.uint8).repeat(3, axis=2)
    airborne = idle.copy()
    airborne[450:560, 245:323] = 90
    airborne[441:492, 237:295] = idle[492:543, 259:317]
    track = WumiShuffle()
    for now, frame in ((0., idle), (3.11, idle), (3.57, airborne), (4.12, idle)):
        track.observe(frame, now)
    assert track.raised and track.jump == 0 and track.landed
    assert track.slot() is None
    for pair in ((2, 3), (1, 3), (0, 1), (2, 3), (0, 4), ()):
        track.update(pair)
    assert track.slot() == 1


def test_022838_nearest_position_may_be_facing_a_different_crate():
    from tasks.explore.minigames.wumi_shuffle import facing_crate

    slots = ordered_crates(minigame_spec(20242))
    # 02:29:13, same world position as the actual pick. Facing 18 degrees, the
    # highlighted foreground box was beyond the two boxes behind it.
    here = (240.72, 1113.91)
    assert not facing_crate(here, 18., slots, slots[1])
    assert not facing_crate(here, None, slots, slots[1])
    assert facing_crate(here, 334., slots, slots[1])


def test_004711_last_two_exchanges_survive_camera_return():
    """Frame 21 shows both right-hand slots moving. The next frame has slot 3 back on the ground."""
    idle = np.random.default_rng(31).integers(20, 85, (720, 1280, 1), dtype=np.uint8).repeat(3, axis=2)
    track = WumiShuffle()
    track.observe(idle, 0)
    track.observe(idle, 3)
    for moved in ((1,), (1,), (), (0, 1), (0, 2), (0, 4), (0, 2), (3, 4), (2, 4), ()):
        track.update(moved)
    track.observe(100 - idle, 13.04)
    shifted = idle.copy()
    shifted[450:560, 240:510] = 100 - shifted[450:560, 240:510]
    track.observe(shifted, 13.4)
    assert track.returned
    assert track.swaps[-2:] == [(3, 4), (2, 4)]
    assert track.slot() == 0


def test_215033_sparse_single_pair_before_camera_return_is_not_a_complete_shuffle():
    track = WumiShuffle()
    for moved in ((1,), (1,), (), (2, 3), ()):
        track.update(moved)
    track.returned = True
    assert track.slot() is None


def test_t31_slot_replay_pl20242():
    """Recreate the visible changes at f16..37 without private frames."""
    idle = np.random.default_rng(42).integers(20, 85, (720, 1280, 1), dtype=np.uint8).repeat(3, axis=2)
    tracker = WumiShuffle()
    tracker.observe(idle, 0)
    tracker.observe(idle, 3)
    for moved in ((4,), (4,), (), (2, 3), (2, 3), (0, 4), (0, 4), (0, 1), (0, 4), ()):
        image = idle.copy()
        for index in moved:
            x = [287, 462, 647, 824, 950][index]
            image[450:560, x - 42:x + 42] = 100 - image[450:560, x - 42:x + 42]
        if moved == (0, 1):
            # The outgoing pair's trail passes in front of the centre box on f31.
            image[470:530, 625:660] = (230, 190, 130)
        tracker.observe(image, 10)
    assert tracker.jump == 4
    assert tracker.swaps == [(2, 3), (0, 4), (0, 1), (0, 4)]
    assert tracker.slot() == 1


def test_pl20241_sunlit_fourth_slot_tracks_five_swaps_without_a_phantom_sixth():
    from tasks.explore.minigames.wumi_shuffle import _patches, _similarity, _sunlit_fourth

    rng = np.random.default_rng(20241)
    idle = rng.integers(20, 85, (720, 1280, 1), dtype=np.uint8).repeat(3, axis=2)
    idle[450:551, 770:824] += np.array([146, 97, 50], dtype=np.uint8)
    fourth = list(_patches(idle))[3]
    lower = idle[498:545, 770:824]
    assert _similarity(fourth, fourth) == 0.
    assert _sunlit_fourth(fourth, lower, idle)
    expected = [(1, 4), (0, 4), (2, 4), (0, 3), (2, 4)]
    tracker = WumiShuffle()
    tracker.observe(idle, 0)
    tracker.observe(idle, 2.5)
    for i, moved in enumerate([(0,), (0,), (), *expected, (4,), (), ()]):
        image = idle.copy()
        for index in moved:
            x = [287, 462, 647, 824, 950][index]
            view = image[450:560, x - 56:x + 42]
            view[:] = np.roll(view, 18, axis=0)
        if i == 8:
            # The last dust cloud partially covers the lower edge but the lid stays put.
            image[530:539, 770:824] = (220, 202, 151)
        tracker.observe(image, 3.6 + i * .8)
    assert tracker.jump == 0 and tracker.swaps == expected
    assert tracker.slot() == 4


@pytest.mark.parametrize('bad', ['uniform', 'lid', 'edge', 'cold', 'missing'])
def test_pl20241_sunlit_lid_needs_separate_lower_edge_confirmation(bad):
    from tasks.explore.minigames.wumi_shuffle import _sunlit_fourth

    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    image[450:551, 770:824] = np.random.default_rng(41).integers(130, 224, (101, 54, 1), dtype=np.uint8)
    image[450:551, 770:824, 2] -= 50
    if bad == 'uniform':
        image[:] = (220, 180, 130)
    if bad == 'cold':
        image[450:551, 770:824] //= 3
        image[450:551, 770:824, 2] = image[450:551, 770:824, 0]
    lid = image[452:510, 780:823].copy()
    lower = image[498:545, 770:824].copy() if bad != 'missing' else None
    if bad == 'lid':
        image[452:498, 780:823] = (220, 180, 130)
    if bad == 'edge':
        image[510:545, 770:824] = (220, 180, 130)
    assert not _sunlit_fourth(lid, lower, image)


def test_t31_sparse_frames_recover_the_jump_from_entry_stars(monkeypatch):
    """pl=20242 at 21:50. Just one airborne frame, one star frame and one partially obscured pair."""
    from tasks.explore.minigames import wumi_shuffle

    idle = np.zeros((720, 1280, 3), dtype=np.uint8)
    landing = idle.copy()
    landing[435:463, 464:492] = (255, 222, 113)
    landing[505:531, 432:458] = (255, 222, 113)
    scores = iter([
        1, -0.42, 1, 1, 0.91,  # jumping second slot
        0.99, 0.84, 1, 1, 0.85,  # landing
        1, 0.99, 0.39, 0.66, 0.83,  # third and fourth, one partly covered by a skill
        1, 0.99, 0.99, 0.88, 0.49,  # unrelated partial movement
        0.99, 0.99, 0.99, 0.99, 0.86,
    ])
    monkeypatch.setattr(wumi_shuffle, '_similarity', lambda old, cur: next(scores))
    tracker = WumiShuffle()
    for frame, elapsed in ((idle, 0), (idle, 2.57), (idle, 3.85), (landing, 4.86),
                           (idle, 6.92), (idle, 7.79), (idle, 10.25)):
        tracker.observe(frame, elapsed)
    assert tracker.jump == 1 and tracker.swaps == [(2, 3)]
    assert tracker.slot() == 1


@pytest.mark.parametrize('moves', [[], [(2,), (1, 2), ()], [(3,), (3,), ()], [(2,), (2,), (1, 2)]])
def test_t31_incomplete_tracks_not_guessed(moves):
    tracker = WumiShuffle()
    for moved in moves:
        tracker.update(moved)
    assert tracker.slot() is None


def _pick_ui(monkeypatch, pos):
    wm = runner.WorldMinigames.__new__(runner.WorldMinigames)
    wm.clicks = []
    wm.device = SimpleNamespace(image=object(), click=wm.clicks.append)
    fix = SimpleNamespace(position=pos[:2], camera=30, rotation=None, similarity=.98, inlier=.58, local=True)
    wm.minimap = SimpleNamespace(update=lambda _: fix)
    wm.joystick = SimpleNamespace(camera_turn=lambda _: None)
    wm._mg_settle = lambda *_: None
    wm._mg_move_to = lambda *a, **kw: True
    wm._t31_is_active = wm.is_in_main = lambda: True
    wm.loop = lambda **kw: range(3)
    wm.appear = lambda *args: False
    prompt = SimpleNamespace(ocr_text='藏在这里?', center=(830, 364), button='pick')
    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', lambda _: [prompt])
    return wm


@pytest.mark.parametrize('found', [False, True])
def test_t31_only_interacts_at_the_verified_slot_and_requires_reward_evidence(monkeypatch, found):
    spec = minigame_specs(types=[31])[0]
    pos = ordered_crates(spec)[2]
    wm = _pick_ui(monkeypatch, pos)
    monkeypatch.setattr(OCR_WUMI_COUNT, 'ocr_single_line', lambda _: '1/1' if found else '0/1')
    assert wm._t31_try_crate(spec, pos) is found
    assert wm.clicks == ['pick'] * (1 if found else 3)


def test_t31_never_clicks_after_drifting_to_another_crate(monkeypatch):
    spec = minigame_specs(types=[31])[0]
    crates = ordered_crates(spec)
    wm = _pick_ui(monkeypatch, crates[4])
    fix = wm.minimap.update(None)
    positions = iter([crates[4][:2], crates[3][:2]] * 3)

    def update(image):
        fix.position = next(positions)
        return fix

    wm.minimap.update = update
    assert not wm._t31_try_crate(spec, crates[4])
    assert not wm.clicks


def _end_outline():
    # PL20242 at 06:43:59. Position (244.79, 1116.38), camera 254.1°, no arrow.
    # The left part of the top edge was hidden by the character.
    frame = np.full((720, 1280, 3), 54, np.uint8)
    frame[458:460, 701:757] = 238
    frame[467:530, 689:691] = 235
    frame[481:544, 776:778] = 234
    return frame


@pytest.mark.parametrize('bad', [
    'none', 'missing_side', 'missing_lid', 'wrong_projection', 'wrong_facing', 'adjacent', 'bright', 'transient',
])
def test_064319_only_the_isolated_end_crate_can_replace_a_missing_arrow(monkeypatch, bad):
    crates = ordered_crates(minigame_spec(20242))
    ui = _pick_ui(monkeypatch, (244.79, 1116.38))
    fix = ui.minimap.update(None)
    fix.camera = 254.1
    frame = _end_outline()
    if bad == 'missing_side':
        frame[480:550, 775:780] = 54
    elif bad == 'missing_lid':
        frame[458:460] = 54
    elif bad == 'wrong_projection':
        frame = np.roll(frame, -120, axis=1)
    elif bad == 'wrong_facing':
        fix.rotation = 151.
    elif bad == 'adjacent':
        fix.position = (243.26, 1115.54)
    elif bad == 'bright':
        frame[:] = 255

    def frames(**kw):
        ui.device.image = frame
        yield None
        if bad == 'transient':
            ui.device.image = np.zeros_like(frame)
        yield None

    ui.loop = frames
    monkeypatch.setattr('tasks.map.control.joystick.walk_pulse', lambda *args: None)
    ui._mg_settle = lambda *_: None
    assert ui._t31_select(crates, crates[4]) is (bad == 'none')
    assert ui.clicks == (['pick'] if bad == 'none' else [])


def test_064319_stop_coasting_then_correct_laterally_before_facing(monkeypatch):
    spec = minigame_spec(20242)
    crates = ordered_crates(spec)
    stand = crate_approach(spec, crates, 4)
    ui = _pick_ui(monkeypatch, stand)
    fix = ui.minimap.update(None)
    fix.camera = 252.4
    # First fix still lies in the correct slot, but the next two are 0.70 m
    # from its neighbour. Recover, turn, then require two new prompt frames.
    stream = [
        ((243.97, 1115.56), 233.),
        ((243.26, 1115.54), 350.), ((243.28, 1115.55), 350.),
        (stand[:2], 66.), (stand[:2], 66.),
        (stand[:2], 330.), (stand[:2], 330.),
    ]
    moves = []

    def frames(**kw):
        for i, (fix.position, fix.rotation) in enumerate(stream):
            ui.frame = i
            yield None

    ui.loop = frames
    ui._mg_settle = lambda *_: None
    ui.device.click = lambda row: ui.clicks.append((ui.frame, row))
    monkeypatch.setattr('tasks.map.control.joystick.walk_pulse',
                        lambda _, heading, ms: moves.append((ui.frame, heading, ms)))
    assert ui._t31_select(crates, crates[4], stand)
    assert [i for i, _, _ in moves] == [2, 4]
    assert [ms for _, _, ms in moves] == [420, 95]
    assert moves[0][1] == pytest.approx(68 - 252.4 + 3, abs=1.)
    assert ui.clicks == [(6, 'pick')]


@pytest.mark.parametrize('guard', ['popup', 'combat'])
def test_t31_abort_repositioning_when_the_scene_changes(monkeypatch, guard):
    spec = minigame_spec(20242)
    crates = ordered_crates(spec)
    ui = _pick_ui(monkeypatch, crates[4])
    visits = []
    ui._mg_move_to = lambda *a, **k: visits.append(a[1]) or False
    ui.appear = lambda a: guard == 'popup' and a == runner.POPUP_CONFIRM
    ui.is_field_combat = lambda: guard == 'combat'
    assert not ui._t31_try_crate(spec, crates[4])
    assert visits == [crate_approach(spec, crates, 4)]
    assert not ui.clicks


def test_t31_reacquires_the_same_slot_after_a_swallowed_click(monkeypatch):
    spec = minigame_specs(types=[31])[0]
    pos = ordered_crates(spec)[0]
    wm = _pick_ui(monkeypatch, pos)
    readings = iter(['0/1'] * 3 + ['1/1', '1/1'])
    monkeypatch.setattr(OCR_WUMI_COUNT, 'ocr_single_line', lambda _: next(readings))
    assert wm._t31_try_crate(spec, pos)
    assert wm.clicks == ['pick', 'pick']


def test_t31_a_transient_or_unrelated_row_is_not_actionable(monkeypatch):
    spec = minigame_specs(types=[31])[0]
    pos = ordered_crates(spec)[2]
    wm = _pick_ui(monkeypatch, pos)
    rows = iter([[SimpleNamespace(ocr_text='藏在这里?', button='pick', center=(830, 364))], [],
                 [SimpleNamespace(ocr_text='藏在这里购买', button='forbidden', center=(830, 364))]])
    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', lambda _: next(rows))
    assert not wm._t31_select(ordered_crates(spec), pos)
    assert not wm.clicks


@pytest.mark.parametrize('ys, accepted', [
    ((339, 389), False), ((339,), False), ((389,), False), ((364, 389), False),
    ((364,), True), ((365,), True),
])
def test_110641_competing_labels_are_never_the_middle_prompt(monkeypatch, ys, accepted):
    from tasks.explore.minigames.wumi_shuffle import crate_prompt

    rows = [SimpleNamespace(ocr_text='藏在这里？', center=(831, y), button='pick') for y in ys]
    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', lambda _: rows)
    assert bool(crate_prompt(None)) is accepted


def test_110641_turn_camera_before_walking_and_require_fresh_stable_single_action(monkeypatch):
    spec = minigame_spec(20240)
    crates = ordered_crates(spec)
    stand = crate_approach(spec, crates, 2)
    ui = _pick_ui(monkeypatch, stand)
    fix = ui.minimap.update(None)
    fix.position = (709.23, 1021.24)
    events = []
    ui.joystick.camera_turn = lambda angle: events.append(('turn', ui.frame, angle))
    ui.device.click = lambda row: events.append(('pick', ui.frame, row))
    monkeypatch.setattr('tasks.map.control.joystick.walk_pulse',
                        lambda _, heading, ms: events.append(('walk', ui.frame, ms)))

    def frames(**kw):
        # 260 -> 64 -> 261 was a cone reading flip, not a physical turn.
        for i, cam in enumerate((260, 64, 261, 261, 18, 19, 20, 20, 65, 20, 21)):
            ui.frame, fix.camera = i, cam
            fix.rotation = 78. if i < 6 else 34.
            yield None

    def prompt(_):
        ys = (339, 389) if ui.frame == 7 else (364,)
        return [SimpleNamespace(ocr_text='藏在这里?', center=(830, y), button='centre') for y in ys]

    ui.loop = frames
    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', prompt)
    assert ui._t31_select(crates, crates[2], stand)
    assert events == [('turn', 3, pytest.approx(89., abs=1.5)), ('walk', 5, 95), ('pick', 10, 'centre')]


@pytest.mark.parametrize('bad', ['camera', 'row', 'global'])
def test_t31_unstable_fixes_or_rows_cannot_authorise_an_input(monkeypatch, bad):
    spec = minigame_spec(20240)
    crates = ordered_crates(spec)
    ui = _pick_ui(monkeypatch, crates[2])
    fix = ui.minimap.update(None)

    def frames(**kw):
        for i in range(4):
            fix.camera = (260., 64.)[i % 2] if bad == 'camera' else 260.
            fix.local = bad != 'global'
            ui.frame = i
            yield None

    def prompt(_):
        x = 830 + 20 * (ui.frame % 2) if bad == 'row' else 830
        return [SimpleNamespace(ocr_text='藏在这里?', center=(x, 364), button='pick')]

    ui.loop = frames
    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', prompt)
    assert not ui._t31_select(crates, crates[2])
    assert not ui.clicks


@pytest.mark.parametrize('trail, expected', [('both', 1), ('left', 0), ('right', 0), ('background', 0)])
def test_t31_pair_already_at_rest_before_next_frame(monkeypatch, trail, expected):
    """PL20242 at 22:49: the 609 ms gap hides a fast swap between the leftmost two crates."""
    from tasks.explore.minigames import wumi_shuffle

    idle = np.zeros((720, 1280, 3), dtype=np.uint8)
    frame = idle.copy()
    frame[410:450, 339:417] = (231, 203, 140)
    if trail != 'right':
        frame[421:438, 281:299] = (231, 203, 140)
    if trail != 'left':
        frame[406:439, 448:468] = (231, 203, 140)
    if trail == 'background':
        idle = frame.copy()
    scores = iter([
        .96, -.09, 1, .98, .84,  # initial jump and landing
        1, -.04, 1, 1, .78,
        1, .82, .99, 1, .84,  # all five crates grounded before the first exchange
        1, -.05, .97, 1, .40,  # observed 1↔4
        -.15, 1, 1, .99, .43,  # 0↔4
        .98, -.22, 1, .99, .43,  # 1↔4
        1, .03, .97, .53, .73,  # 1↔3
        .78, .95, .13, .39, .83,  # hidden 0↔1, observed 2↔3
        .99, .99, .77, .99, .83,
    ])
    monkeypatch.setattr(wumi_shuffle, '_similarity', lambda old, cur: next(scores))
    tracker = WumiShuffle()
    for elapsed in (0, 2.60, 3.78, 4.16, 5.03, 6.94, 9.49, 10.99, 11.97, 12.58, 13.04):
        tracker.observe(frame if elapsed == 12.58 else idle, elapsed)
    assert tracker.slot() == expected
    assert tracker.swaps.count((0, 1)) == int(trail == 'both')


@pytest.mark.parametrize('label, attempts', [('深藏器中·乌咪', 2), ('乌咪', 1), ('深藏器中购买', 1)])
def test_t31_only_replays_when_the_original_challenge_returns(monkeypatch, label, attempts):
    spec = minigame_specs(types=[31])[0]
    wm = runner.WorldMinigames.__new__(runner.WorldMinigames)
    wm.device = SimpleNamespace(image=object(), screenshot_interval_set=lambda *args: None)
    wm.minimap = SimpleNamespace(position=ordered_crates(spec)[2][:2])
    wm._mg_dismount = lambda: None
    wm._mg_move_to = lambda *a, **kw: True
    wm._t31_slot = 2
    wm._t31_wait_shuffle_end = lambda *a: True
    wm._t31_select = lambda *a: True
    states = iter([False, False] * attempts)
    wm._t31_is_active = lambda: next(states)
    wm.is_in_main = lambda: True
    wm.loop = lambda **kw: range(2)
    wm.appear = lambda *args: False
    requested = []
    wm._mg_trigger_prompt = lambda sp, keywords, wait_s: requested.append(keywords) or keywords[0]
    monkeypatch.setattr(runner, 'find_safe_interact_row', lambda *args, **kw: (label, object()))
    assert wm.solve_t31_hidden_wumi_photo(spec) == 'failed'
    assert requested == [('深藏器中',)] * attempts


def test_t31_recovers_short_swap_even_when_both_crates_are_at_rest(monkeypatch):
    """PL20243 00:48. Slot 3 jumps, exchanges with 2, then only a trail remains between 1 and 2."""
    from tasks.explore.minigames import wumi_shuffle

    idle = np.zeros((720, 1280, 3), dtype=np.uint8)
    frame = idle.copy()
    frame[410:426, 436:489] = (231, 203, 140)
    frame[426:440, 514:595] = (231, 203, 140)
    frame[439:452, 615:650] = (231, 203, 140)
    scores = iter([
        1, 1, 1, .2, 1,
        1, 1, 1, .2, 1,
        1, 1, 1, 1, 1,
        1, 1, .16, .27, 1,
        1, .89, .95, .99, .95,
        .36, 1, 1, .29, 1,
        1, 1, .22, .37, 1,
        1, 1, 1, 1, 1,
    ])
    monkeypatch.setattr(wumi_shuffle, '_similarity', lambda old, cur: next(scores))
    tracker = WumiShuffle()
    for elapsed in (0, 2.64, 5.38, 6.02, 6.52, 8.60, 9.31, 9.87, 10.93, 12.04):
        tracker.observe(frame if elapsed == 9.31 else idle, elapsed)
    assert tracker.swaps == [(2, 3), (1, 2), (0, 3), (2, 3)]
    assert tracker.slot() == 1


def test_t31_sunlit_wood_can_settle_without_a_cool_colour_mask():
    """PL20243 01:42. The first crate becomes wholly sunlit as it settles."""
    from tasks.explore.minigames.wumi_shuffle import _similarity

    face = np.full((94, 78, 3), (176, 128, 77), dtype=np.uint8)
    face[34:44, 28:61] = (85, 49, 23)
    face[44:62, 42:61] = (68, 32, 12)
    face[65:77, 12:31] = (75, 43, 21)
    sunlit = face.copy()
    sunlit[:, :35] += 45
    assert _similarity(face, sunlit) > 0.62
    assert _similarity(face, np.roll(sunlit, 26, axis=0)) < 0.62
    # Uniform dust or a bright HUD patch cannot supply positive evidence.
    cloud = np.full_like(face, (238, 195, 119))
    assert _similarity(cloud, cloud) == 0
    assert _similarity(face[:, :42], sunlit[:, :42]) == 0


@pytest.mark.parametrize('labels, verified', [
    (['乌咪', '深藏器中·乌咪'], False),
    (['深藏器中·乌咪', '深藏器中·乌咪'], True),
    (['深藏器中购买', '深藏器中购买'], False),
])
def test_pl20242_requires_a_returned_start_trigger_at_the_anchor(monkeypatch, labels, verified):
    ui = runner.WorldMinigames.__new__(runner.WorldMinigames)
    spec = minigame_spec(20242)
    ui.device = SimpleNamespace(image=object())
    ui.is_in_main = lambda: True
    ui.is_field_combat = ui._t31_is_active = lambda: False
    ui.appear = lambda _: False
    ui.loop = lambda **kw: range(2)
    visits = []
    ui._mg_move_to = lambda plane, pos, **kw: visits.append(pos) or True
    responses = iter(labels)
    monkeypatch.setattr(runner, 'find_safe_interact_row', lambda *a, **k: (next(responses), None))
    assert ui._t31_reacquire_start(spec) == verified
    assert visits == [spec.pos]


def test_pl20242_overlap_three_trails_preserve_each_real_swap(monkeypatch):
    from tasks.explore.minigames import wumi_shuffle as shuffle

    idle = np.zeros((720, 1280, 3), dtype=np.uint8)
    base = np.random.default_rng(42).integers(15, 126, (47, 54, 3), dtype=np.uint8)
    idle[498:545, 770:824] = base
    frames = [
        ((.99, .90, .0, .97, .44), False),
        ((.99, .99, -.04, .59, .34), True),
        ((.99, .99, .22, .85, .41), False),
        ((1., .99, .64, .96, .75), False),
        ((.99, .99, -.05, .0, .79), False),
        ((.99, .16, 1., .0, .79), False),
        ((1., .10, .68, -.16, .79), False),
        ((.26, .13, 1., .0, .80), True),
        ((.54, 1., .98, .0, .40), False),
        ((1., .13, .98, .51, .01), True),
        ((1., .97, .98, .98, .76), True),
    ]
    values = iter(v for scores, _visible in frames for v in scores)
    monkeypatch.setattr(shuffle, '_similarity', lambda old, new: next(values))
    track = WumiShuffle()
    track.observe(idle, 0)
    track.observe(idle, 3)
    for group in ((4,), (4,), ()):
        track.update(group)
    for i, (_, visible) in enumerate(frames):
        image = idle.copy()
        if not visible:
            image[498:545, 770:824] = 0
        track.observe(image, 8 + .4 * i)
    assert track.swaps == [(2, 4), (2, 3), (1, 3), (0, 1), (3, 4), (1, 4)]
    assert track.slot() == 0


def test_t31_three_changed_slots_without_visual_or_trail_evidence_are_ambiguous():
    from tasks.explore.minigames.wumi_shuffle import _overlap_pair

    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    changed = (0, 3, 4)
    for last in (None, (0, 3), (1, 0)):
        assert _overlap_pair(frame[498:545, 770:824], frame, [.25] * 5, changed, last) == changed


def test_pl20242_frame22_needs_the_stationary_lid_to_resolve_a_close_margin():
    from tasks.explore.minigames.wumi_shuffle import _overlap_pair

    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    lid = np.random.default_rng(42).integers(18, 123, (35, 68, 3), dtype=np.uint8)
    lower = frame[498:545, 770:824]
    moved = (0, 3, 4)
    scores = [.54, 1., .99, 0., .43]
    assert _overlap_pair(lower, frame, scores, moved, (0, 1), [lid]) == moved
    frame[450:485, 253:321] = lid
    assert _overlap_pair(lower, frame, scores, moved, (0, 1), [lid]) == (3, 4)
    assert _overlap_pair(lower, frame, scores, moved, (1, 2), [lid]) == moved
    scores[4] = .53
    assert _overlap_pair(lower, frame, scores, moved, (0, 1), [lid]) == moved


def test_pl20243_082055_six_verified_swaps_return_to_the_entry_slot(monkeypatch):
    """Reproduce per-slot similarities through the sixth swap and the return pan."""
    from tasks.explore.minigames import wumi_shuffle as shuffle

    idle = np.zeros((720, 1280, 3), dtype=np.uint8)
    idle[498:545, 770:824] = np.random.default_rng(43).integers(15, 126, (47, 54, 3), dtype=np.uint8)
    trace = [
        (4.87, (.99, .98, .98, -.27, .95)),
        (5.46, (.99, .98, .98, -.27, .94)),
        (6.11, (.96, .96, .94, .55, .93)),
        (6.64, (.99, .98, .98, .92, .96)),
        (8.30, (.07, .00, .98, .98, .95)),
        (8.69, (.93, -.02, .98, .99, .00)),
        (9.13, (.99, .02, .99, .99, .00)),
        (9.50, (.99, .01, .99, .99, .00)),
        (9.89, (.99, -.15, .13, .99, .93)),
        (10.19, (.31, .93, .95, -.20, .92)),
        (10.64, (.15, .98, .97, .00, .90)),
        (11.07, (.67, .92, .14, .00, .85)),
        (11.92, (.30, .98, .95, .00, .85)),
        (12.57, (.98, .98, .98, .98, .81)),
        (13.70, (.22, -.21, -.19, .55, .25)),
    ]
    samples = iter(value for _, scores in trace for value in scores)
    monkeypatch.setattr(shuffle, '_similarity', lambda old, new: next(samples))
    track = WumiShuffle()
    track.observe(idle, 0)
    track.observe(idle, 2.61)
    for now, _ in trace:
        track.observe(idle, now)
    assert track.returned and track.jump == 3
    assert track.swaps == [(0, 1), (1, 4), (1, 2), (0, 3), (2, 3), (0, 3)]
    assert track.slot() == 3


@pytest.mark.parametrize('frames, completed', [
    (['0/1', '1/1', '1/1'], True),
    (['0/1', '1/1', '0/1'], False),
    (['1/1', '', '1/1'], False),
])
def test_pl20243_direct_reward_needs_two_matching_count_frames(monkeypatch, frames, completed):
    wm = _pick_ui(monkeypatch, ordered_crates(minigame_spec(20243))[3])
    source = iter(frames)
    wm._mg_wumi_found = False
    monkeypatch.setattr(OCR_WUMI_COUNT, 'ocr_single_line', lambda _: next(source))
    assert (wm._t31_pick_result() == 'reward') == completed
    assert wm._mg_wumi_found == completed


def test_pl20242_start_from_the_side_that_showed_the_full_prompt():
    from tasks.explore.minigames.wumi_shuffle import sign_approach

    # Two distinct runs started here. Standing on the Wumi side only showed its name.
    point = sign_approach(minigame_spec(20242))
    assert np.linalg.norm(np.array(point[:2]) - (237.37, 1111.43)) < .15
    for spec in minigame_specs(types=[31]):
        side = sign_approach(spec)
        if spec.id == 20083:
            assert side is None
            continue
        wumi = spec.object_world_pos(spec.objects_by_spawner(60)[0])
        assert np.linalg.norm(np.array(side[:2]) - spec.pos[:2]) == pytest.approx(.95)
        assert np.linalg.norm(np.array(side[:2]) - wumi[:2]) > 2.


def test_t31_missing_sign_never_starts_from_a_floating_name_or_new_combat():
    ui = runner.WorldMinigames.__new__(runner.WorldMinigames)
    spec = minigame_spec(20242)
    ui._mg_dismount = lambda: None
    ui.is_in_main = lambda: True
    ui._t31_is_active = lambda: False
    ui.is_field_combat = lambda: bool(moved)
    ui.appear = lambda a: False
    ui._mg_trigger_prompt = lambda *a, **kw: prompts.append(kw['keywords']) or None
    ui._mg_move_to = lambda plane, pos, **kw: moved.append(pos) or True
    prompts, moved = [], []
    assert ui.solve_t31_hidden_wumi_photo(spec) == 'failed'
    assert len(moved) == 1 and prompts == [('深藏器中',)]


@pytest.mark.parametrize('pl,expected', [(20240, (709.14, 1024.08)), (20241, (872.55, 1064.47))])
def test_wumi_rim_uses_wide_landing_then_short_level_walk(pl, expected):
    import math

    from tasks.explore.minigames.wumi_shuffle import crate_route_target
    from tasks.map.route.navmesh import WATER_TAG
    from tasks.map.route.walk import load_walk

    original = minigame_spec(pl).to_route_target()
    target = crate_route_target(original)
    assert target.key == original.key and target.ref == original.ref
    assert target.position == pytest.approx(expected, abs=.015)
    assert 1.99 <= math.dist(target.position, original.position) <= 5.51
    mesh = load_walk(target.plane).mesh
    for angle in range(0, 360, 30):
        x, z = target.position
        p = x + 2.4 * math.cos(math.radians(angle)), z + 2.4 * math.sin(math.radians(angle))
        triangles = [t for t in mesh.candidates(p) if mesh.contains(t, p)]
        assert triangles and all(mesh.tags[t] != WATER_TAG and abs(mesh.height(t, p) - target.height) < 1.6
                                 for t in triangles)
    path = mesh.route(target.position, original.position, heights=(target.height, original.height), radius=.6)
    assert path.status == 'mesh' and path.points and not any(hasattr(q, 'kind') for q in path.points)


@pytest.mark.parametrize('pl', [20242, 20243, 20083, 20066])
def test_wumi_unchanged_approach_on_other_decks_and_activities(pl):
    from tasks.explore.minigames.wumi_shuffle import crate_route_target

    original = minigame_spec(pl).to_route_target()
    assert crate_route_target(original) == original


@pytest.mark.parametrize('result', ['arrive', 'timeout', 'unreachable', 'interrupted'])
def test_pl20241_only_the_direct_final_flight_omits_late_dashes(monkeypatch, result):
    import math

    from tasks.explore.collectibles import WorldCollectibles
    from tasks.explore.minigames.wumi_shuffle import crate_route_target
    from tasks.map.route.planner import RouteStop

    ui = runner.WorldMinigames.__new__(runner.WorldMinigames)
    target = crate_route_target(minigame_spec(20241).to_route_target())
    stop = RouteStop(target.position, 'minigame', target=target)
    inherited = ui.FLY_DASH_REMAIN
    assert 'FLY_DASH_REMAIN' not in vars(ui)
    seen = []

    def route(self, via, destination, threshold=None, height=None):
        assert not via and destination is stop and threshold is None and height is None
        seen.append(self.FLY_DASH_REMAIN)
        if result == 'interrupted':
            raise RuntimeError('interrupted')
        return result

    monkeypatch.setattr(WorldCollectibles, 'route_walk', route)
    if result == 'interrupted':
        with pytest.raises(RuntimeError, match='interrupted'):
            ui.route_walk([], stop)
    else:
        assert ui.route_walk([], stop) == result
    assert len(seen) == 1
    # S 15:13:28 was still 86 m away. The next dash and T 15:50:30
    # were both too close to the same deck. Earlier travel is unaffected.
    for here in ((823.5, 1067.5), (847.7, 1066.6)):
        assert inherited < math.dist(here, target.position) < seen[0]
    assert math.dist((787.1, 1071.6), target.position) > seen[0]
    assert 'FLY_DASH_REMAIN' not in vars(ui) and ui.FLY_DASH_REMAIN == inherited


@pytest.mark.parametrize('pl, via, threshold, height', [
    (20240, [], None, None), (20242, [], None, None), (20243, [], None, None),
    (20083, [], None, None), (20066, [], None, None), (20241, [(850., 1050.)], None, None),
    (20241, [], .8, None), (20241, [], None, 228.6),
])
def test_t31_dash_policy_never_changes_other_targets_or_custom_approaches(monkeypatch, pl, via, threshold, height):
    from tasks.explore.collectibles import WorldCollectibles
    from tasks.map.route.planner import RouteStop

    ui = runner.WorldMinigames.__new__(runner.WorldMinigames)
    ui.FLY_DASH_REMAIN = 19.
    target = minigame_spec(pl).to_route_target()
    stop = RouteStop(target.position, 'minigame', target=target)
    calls = []

    def route(self, points, destination, **kwargs):
        calls.append((points, destination, kwargs, self.FLY_DASH_REMAIN))
        return 'arrive'

    monkeypatch.setattr(WorldCollectibles, 'route_walk', route)
    assert ui.route_walk(via, stop, threshold, height) == 'arrive'
    assert calls == [(via, stop, {'threshold': threshold, 'height': height}, 19.)]
    assert ui.FLY_DASH_REMAIN == 19.


def test_pl20241_preserves_a_more_conservative_instance_setting(monkeypatch):
    from tasks.explore.collectibles import WorldCollectibles
    from tasks.map.route.planner import RouteStop

    ui = runner.WorldMinigames.__new__(runner.WorldMinigames)
    ui.FLY_DASH_REMAIN = 80.
    target = minigame_spec(20241).to_route_target()
    stop = RouteStop(target.position, 'minigame', target=target)
    monkeypatch.setattr(WorldCollectibles, 'route_walk', lambda self, *a, **k: self.FLY_DASH_REMAIN)
    assert ui.route_walk([], stop) == 80.
    assert ui.FLY_DASH_REMAIN == 80.


def _north_bank_session():
    from tasks.explore.minigames.wumi_shuffle import crate_route_target
    from tasks.map.route.planner import RouteStop
    from tasks.map.route.walk import load_walk

    ui = runner.WorldMinigames.__new__(runner.WorldMinigames)
    target = crate_route_target(minigame_spec(20241).to_route_target())
    ui.nav_walk = lambda plane=None: load_walk(plane or target.plane)
    ui.nav_gates_closed = lambda *a: []
    ui.nav_fly_has_stamina = False
    ui.map_mount = True
    ui.minimap = SimpleNamespace(plane=target.plane, position=(676.8, 1096.6), result=SimpleNamespace(camera=82.))
    ui.nav_height_set(289.09, (676.564, 1096.729))
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        plane=target.plane, position=ui.minimap.position, local=True, similarity=.98, inlier=.73)
    ui.device = SimpleNamespace(image=np.zeros((720, 1280, 3), np.uint8))
    ui.loop = lambda **kwargs: range(2)
    ui.is_in_main = lambda: True
    ui.appear = ui.is_field_combat = ui.is_combo = ui.is_auto_fighting = lambda *a: False
    ui.is_mounted = ui.is_flying = lambda: False
    ui.field_kibo_plates = lambda: []
    ui.field_special_kibo = ui._mg_dismount = lambda: None
    return ui, RouteStop(target.position, 'minigame', target=target)


@pytest.mark.parametrize('outcome', [
    'arrive', 'timeout', 'under_deck', 'interrupted', 'gap', 'late', 'edge_timeout', 'overshoot', 'edge_combat',
    'long_drop', 'direct_combat', 'edge_dead', 'west_timeout',
])
def test_pl20241_land_on_north_bank_then_cross_only_the_measured_drop(monkeypatch, outcome):
    from tasks.explore.collectibles import WorldCollectibles
    from tasks.explore.minigames.cage_route import _floor

    ui, stop = _north_bank_session()
    calls = []
    original_hold = ui.LINK_HOLD

    def step(device, heading, duration):
        assert not ui.map_mount and calls[-1] == 'walk'
        assert device is ui.device and 0 < duration <= 320
        ui.minimap.position = (874.14, 1077.43)

    monkeypatch.setattr('tasks.map.control.joystick.walk_pulse', step)
    ui._mg_settle = lambda seconds: None

    def correct(plane, point, **kw):
        assert plane == stop.target.plane and not kw['allow_fly'] and kw['speed'] == 'walk'
        if calls[-1] == 'drop':
            assert outcome == 'long_drop' and not ui.map_mount
            assert point == pytest.approx((871.05, 1072.72, 228.41), abs=.02)
            calls.append('corner')
        else:
            assert point[:2] == (874.14, 1077.43)
        ui.minimap.position = point[:2]
        return True

    def drop(kind, takeoff, landing):
        calls.append('drop')
        assert not ui.map_mount and ui.minimap.position == (874.14, 1077.43)
        assert ui.LINK_HOLD['drop'] >= 1.8 and ui.LINK_HOLD is not original_hold
        assert kind == takeoff.kind == 'drop' and takeoff.height == pytest.approx(-2.83, abs=.02)
        assert takeoff == pytest.approx((873.58, 1077.32), abs=.02)
        assert landing == pytest.approx((871.22, 1075.84), abs=.02)
        assert _floor(ui.nav_walk().mesh, takeoff) == pytest.approx(231.25, abs=.02)
        assert _floor(ui.nav_walk().mesh, landing) == pytest.approx(228.41, abs=.02)
        if outcome == 'interrupted':
            raise RuntimeError('interrupted')
        ui.minimap.position = {'gap': (872.30, 1077.38), 'long_drop': (866.66, 1073.21)}.get(
            outcome, (869.1, 1074.1))
        return 'failed' if outcome in ('gap', 'late') else 'over'

    ui._mg_move_to = correct
    ui.nav_link = drop
    ui.handle_world_dead = lambda: calls.append('revive')

    def approach(wp, end):
        assert end and wp.precise and wp.speed == 'walk'
        assert wp.threshold == (1.4 if wp.position == (874.14, 1077.43) else .5)
        assert wp.expected_end[:2] == [ui.is_world_combat, ui.is_world_dead]
        assert wp.expected_end[2].__name__ == 'ridge_danger'
        assert not ui.map_mount
        if wp.position == (874.14, 1077.43):
            calls.append('walk')
            ui.minimap.position = (870.8, 1075.9) if outcome == 'overshoot' else (874.04, 1078.29)
            if outcome == 'edge_timeout':
                return ['timeout']
            if outcome == 'edge_combat':
                return ['is_world_combat']
            if outcome == 'direct_combat':
                return ['combat']
            if outcome == 'edge_dead':
                return ['is_world_dead']
        return ['arrive']

    ui.joystick = nullcontext()
    ui._goto = approach

    def route(self, points, destination, threshold=None, height=None):
        calls.append(destination.kind)
        if self.map_mount:
            assert destination.position == pytest.approx((886., 1082.5)) and not points
            assert threshold == 2. and height == pytest.approx(229.92, abs=.02)
            assert self.map_mount and self.FLY_DASH_REMAIN == 64.
            if outcome == 'timeout':
                return 'timeout'
            if outcome == 'west_timeout':
                self.minimap.position = (882.44, 1082.37)
                return 'timeout'
            # U reported arrival underneath the boards. Even a mesh lookup
            # there returns the height of the deck, 228.62 m.
            self.minimap.position = (874., 1065.05) if outcome == 'under_deck' else (887.5, 1081.)
            return 'arrive'
        assert not self.map_mount and 'FLY_DASH_REMAIN' not in vars(self)
        assert not any(hasattr(p, 'kind') for p in points)
        assert destination is stop
        assert self.minimap.position == ((871.05, 1072.72) if outcome == 'long_drop' else (869.1, 1074.1))
        assert self.nav_height_at == self.minimap.position
        assert self.nav_height == pytest.approx(228.4, abs=.05)
        assert points[0] == pytest.approx((871.31, 1072.41), abs=.02)
        return 'arrive'

    monkeypatch.setattr(WorldCollectibles, 'route_walk', route)
    if outcome == 'interrupted':
        with pytest.raises(RuntimeError, match='interrupted'):
            ui.route_walk([], stop)
    else:
        expected = {'under_deck': 'stuck', 'gap': 'stuck', 'edge_timeout': 'timeout', 'late': 'arrive',
                    'overshoot': 'stuck', 'edge_combat': 'combat', 'direct_combat': 'combat',
                    'edge_dead': 'stuck', 'long_drop': 'arrive', 'west_timeout': 'arrive'}
        assert ui.route_walk([], stop) == expected.get(outcome, outcome)
    if outcome in ('timeout', 'under_deck'):
        assert calls == ['via']
    elif outcome == 'edge_dead':
        assert calls == ['via', 'walk', 'revive']
    elif outcome in ('edge_timeout', 'edge_combat', 'direct_combat', 'overshoot'):
        assert calls == ['via', 'walk']
    elif outcome == 'long_drop':
        assert calls == ['via', 'walk', 'drop', 'corner', 'minigame']
    elif outcome in ('gap', 'interrupted'):
        assert calls == ['via', 'walk', 'drop']
    else:
        assert calls == ['via', 'walk', 'drop', 'minigame']
    assert ui.LINK_HOLD is original_hold and 'LINK_HOLD' not in vars(ui)
    assert ui.map_mount and 'FLY_DASH_REMAIN' not in vars(ui)


@pytest.mark.parametrize('bad', ['glider', 'ground', 'gate', 'stale_height', 'combat', 'lip', 'shiny', 'nearby'])
def test_pl20241_no_new_approach_without_a_confirmed_safe_flight(bad):
    from tasks.explore.minigames.wumi_shuffle import ridge_landing

    ui, stop = _north_bank_session()
    if bad == 'glider':
        ui.nav_fly_has_stamina = True
    elif bad == 'ground':
        ui.map_mount = False
    elif bad == 'gate':
        ui.nav_flight_clear_of_gates = lambda *a: False
    elif bad == 'stale_height':
        ui.nav_height_set(220., ui.minimap.position)
    elif bad == 'combat':
        ui.is_field_combat = lambda: True
    elif bad == 'lip':
        ui._last_fly_lip_target = ((871., 1060.), 228.)
    elif bad == 'shiny':
        ui.field_special_kibo = lambda: 'shiny'
    elif bad == 'nearby':
        ui.minimap.position = (881.68, 1068.28)
    assert ridge_landing(ui, stop) is None


@pytest.mark.parametrize('bad', ['gap', 'drift', 'gate', 'wrong_floor', 'plate', 'global', 'off_axis', 'too_far',
                                 'short', 'late_combat', 'wrong_link', 'unknown', 'late_shiny'])
def test_pl20241_no_crossing_without_a_confirmed_stance_and_deck(monkeypatch, bad):
    from tasks.explore.minigames.wumi_shuffle import ridge_crossing
    from tasks.map.route.navmesh import LinkPoint

    ui, stop = _north_bank_session()
    takeoff = LinkPoint(873.58, 1077.32, 'drop', -2.83)
    landing = (871.22, 1075.84)
    ui.minimap.position = (874.14, 1077.43)
    ui.LINK_HOLD = {'drop': 2.}
    original = ui.LINK_HOLD
    crossed = []

    def drop(*a):
        crossed.append(a)
        assert ui.LINK_HOLD['drop'] == 2.
        ui.minimap.position = {
            'off_axis': (870.71, 1072.39), 'too_far': (865., 1074.), 'short': (872.30, 1077.38)
        }.get(bad, (869.1, 1074.1))
        return 'unknown' if bad == 'unknown' else 'over'

    ui.nav_link = drop
    if bad == 'gap':
        ui.minimap.position = (872.30, 1077.38)
    elif bad == 'drift':
        ui.minimap.position = (874.04, 1078.29)
        monkeypatch.setattr('tasks.map.control.joystick.walk_pulse', lambda *args: None)
        ui._mg_settle = lambda seconds: None
    elif bad == 'gate':
        ui.nav_flight_clear_of_gates = lambda *a: False
    elif bad == 'wrong_floor':
        ui.minimap.position = (871.22, 1075.84)
    elif bad == 'plate':
        ui.field_kibo_plates = lambda: [object()]
    elif bad == 'global':
        ui.minimap.update = lambda *a, **k: SimpleNamespace(plane=101000, local=False)
    elif bad == 'late_combat':
        ui.is_field_combat = lambda: bool(crossed)
    elif bad == 'wrong_link':
        takeoff = LinkPoint(873.58, 1077.32, 'drop', -4.)
    elif bad == 'late_shiny':
        ui.field_special_kibo = lambda: object() if crossed else None
    assert not ridge_crossing(ui, stop.target, takeoff, landing)
    assert len(crossed) == int(bad in ('off_axis', 'too_far', 'short', 'late_combat', 'unknown', 'late_shiny'))
    assert ui.LINK_HOLD is original


@pytest.mark.parametrize('bad', [None, 'coast', 'stalled', 'wrong_way', 'missing_camera', 'combat', 'wild'])
def test_pl20241_last_metre_on_upper_bank_stays_under_control(monkeypatch, bad):
    from tasks.explore.minigames.wumi_shuffle import ridge_crossing
    from tasks.map.route.navmesh import LinkPoint

    ui, stop = _north_bank_session()
    ui.minimap.position = (875., 1078.2)
    ui.map_mount = False
    ui._mg_settle = lambda seconds: None
    if bad == 'missing_camera':
        ui.minimap.result.camera = None
    pulses, links = [], []

    def step(device, heading, duration):
        assert device is ui.device and 130 <= duration <= 320
        assert 140 <= heading <= 165
        pulses.append(duration)
        if bad == 'combat':
            ui.is_field_combat = lambda: True
        elif bad == 'wild':
            ui.field_kibo_plates = lambda: [object()]
        ui.minimap.position = {
            'coast': (873.3, 1076.8), 'stalled': (875., 1078.2), 'wrong_way': (875.7, 1078.3)
        }.get(bad, (874.65, 1077.88) if len(pulses) == 1 else (874.22, 1077.48))

    def cross(*args):
        assert ui.minimap.position == (874.22, 1077.48)
        links.append(args)
        ui.minimap.position = (869.1, 1074.1)
        return 'over'

    monkeypatch.setattr('tasks.map.control.joystick.walk_pulse', step)
    ui.nav_link = cross
    edge = LinkPoint(873.58, 1077.32, 'drop', -2.83)
    assert ridge_crossing(ui, stop.target, edge, (871.22, 1075.84)) is (bad is None)
    assert len(links) == int(bad is None)
    assert len(pulses) == (2 if bad is None else int(bad != 'missing_camera'))


@pytest.mark.parametrize('bad', [
    'failed', 'reverse', 'too_far', 'off_axis', 'missing', 'next_bend', 'gate', 'gap', 'lower', 'disconnected',
    'jump', 'detour', 'missed', 'drift', 'global', 'combat', 'no_move',
])
def test_pl20241_long_drop_requires_a_connected_deck_and_a_fresh_stop(monkeypatch, bad):
    from tasks.explore.minigames import cage_route, wumi_shuffle
    from tasks.map.route.navmesh import LinkPoint, NavRoute

    ui, stop = _north_bank_session()
    takeoff = LinkPoint(873.58, 1077.32, 'drop', -2.83)
    landing = (871.22, 1075.84)
    via = (871.31, 1072.41)
    ui.minimap.position = (874.17, 1077.45)
    end = (866.66, 1073.21)
    calls = []

    def drop(*a):
        ui.minimap.position = {
            'reverse': (876., 1077.5), 'too_far': (866., 1073.), 'off_axis': (867., 1072.2),
        }.get(bad, end)
        return 'failed' if bad == 'failed' else 'over'

    def walk(plane, point, **kw):
        calls.append(point)
        if bad != 'no_move':
            ui.minimap.position = point[:2]
        if bad in ('drift', 'global'):
            fixes = iter([point[:2], (870.52, 1072.72)])
            ui.minimap.update = lambda *a, **k: SimpleNamespace(
                plane=plane, position=next(fixes), local=bad != 'global', similarity=.95, inlier=.72)
        if bad == 'combat':
            ui.is_field_combat = lambda: True
        return bad != 'missed'

    ui.nav_link = drop
    ui._mg_move_to = walk
    if bad == 'missing':
        via = None
    if bad == 'next_bend':
        via = (871.71, 1071.48)
    if bad == 'gate':
        ui.nav_flight_clear_of_gates = lambda plane, a, b: a != end
    if bad in ('gap', 'lower'):
        floor = cage_route._floor
        blocked = None if bad == 'gap' else 225.
        monkeypatch.setattr(cage_route, '_floor',
                            lambda mesh, p: blocked if 868. < p[0] < 869. and p[1] < 1073.5 else floor(mesh, p))
    if bad in ('disconnected', 'jump', 'detour'):
        path = {'disconnected': [], 'jump': [LinkPoint(871.05, 1072.72, 'jump'), via],
                'detour': [(866.66, 1075.), via]}[bad]
        route = NavRoute(path, 'mesh' if path else 'no_route', 'found' if path else 'graph')
        monkeypatch.setattr(ui.nav_walk(), 'mesh_route', lambda *a, **k: route)
    assert not wumi_shuffle.ridge_crossing(ui, stop.target, takeoff, landing, deck_via=via)
    assert len(calls) == int(bad in ('missed', 'drift', 'global', 'combat', 'no_move'))


@pytest.mark.parametrize('bad', ['flat', 'uphill', 'wrong_drop', 'gate', 'combat', 'global'])
def test_pl20241_rechecks_a_directed_route_from_the_landing(monkeypatch, bad):
    from tasks.explore.minigames.wumi_shuffle import ridge_walk_in
    from tasks.map.route.navmesh import LinkPoint

    ui, stop = _north_bank_session()
    pad = ui.minimap.position = (886., 1082.5)
    if bad == 'combat':
        ui.is_field_combat = lambda: True
    elif bad == 'global':
        ui.minimap.update = lambda *a, **k: SimpleNamespace(plane=101000, local=False)
    elif bad == 'gate':
        ui.nav_flight_clear_of_gates = lambda plane, a, b: b != (871.22, 1075.84)
    else:
        first = {'flat': (873.58, 1077.32), 'uphill': LinkPoint(873.58, 1077.32, 'jump', 2.83),
                 'wrong_drop': LinkPoint(876.71, 1077.32, 'drop', -2.83)}[bad]
        path = SimpleNamespace(status='mesh', points=[first, (871.22, 1075.84), stop.position])
        monkeypatch.setattr(ui.nav_walk(), 'mesh_route', lambda *a, **kw: path)
    assert ridge_walk_in(ui, stop.target, pad, 229.92) is None


@pytest.mark.parametrize('point', [(882.44, 1082.37), (881.60, 1082.60), (882.40, 1082.50)])
def test_pl20241_timeout_checks_the_real_west_bank_and_keeps_the_same_drop(point):
    from tasks.explore.minigames.wumi_shuffle import ridge_walk_in

    ui, stop = _north_bank_session()
    ui.minimap.position = point
    pad = (886., 1082.5)
    assert ridge_walk_in(ui, stop.target, pad, 229.92) is None
    via = ridge_walk_in(ui, stop.target, pad, 229.92, timed_out=True)
    assert via[0].kind == 'drop' and via[0] == pytest.approx((873.58, 1077.32), abs=.02)
    assert via[1] == pytest.approx((871.22, 1075.84), abs=.02)
    assert via[2] == pytest.approx((871.31, 1072.41), abs=.02)
    assert ui.nav_height_at == point and ui.nav_height == pytest.approx(230.3, abs=.25)


@pytest.mark.parametrize('bad', [
    'start', 'wrong_bank', 'north_drift', 'rim', 'east', 'too_far', 'wrong_pad', 'wrong_height', 'other_board', 'jp',
    'global', 'moving', 'mounted', 'flying', 'combat', 'wild', 'special', 'popup', 'gate', 'hole', 'cliff',
    'water', 'detour', 'extra_step', 'wrong_drop',
])
def test_pl20241_ground_timeout_does_not_weaken_the_bank_or_crossing_checks(monkeypatch, bad):
    from dataclasses import replace

    from module.base import lang
    from tasks.explore.minigames import cage_route
    from tasks.explore.minigames.wumi_shuffle import RIDGE_STAND, ridge_walk_in

    ui, stop = _north_bank_session()
    pad = (886., 1082.5)
    height = 229.92
    target = stop.target
    previous = ui.nav_height_at
    ui._mg_dismount = lambda: pytest.fail('must not dismount on a timed out flight')
    ui.minimap.position = {
        'start': (676.8, 1096.6), 'wrong_bank': (905.5, 1085.7), 'north_drift': (882.5, 1084.5),
        # X walked across here but did not stop. At 2.25m south there is no floor.
        'rim': (882.40, 1081.50),
        'east': (887., 1082.5), 'too_far': (881., 1082.5),
    }.get(bad, (882.44, 1082.37))
    if bad == 'wrong_pad':
        pad = (885., 1082.5)
    elif bad == 'wrong_height':
        height = 229.2
    elif bad == 'other_board':
        target = replace(target, ref=20240)
    elif bad == 'jp':
        monkeypatch.setattr(lang, 'game_lang', lambda: 'jp')
    elif bad == 'global':
        ui.minimap.update = lambda *a, **k: SimpleNamespace(plane=target.plane, local=False)
    elif bad == 'moving':
        fixes = iter([(882.44, 1082.37), (883.15, 1082.5)])
        ui.minimap.update = lambda *a, **k: SimpleNamespace(
            plane=target.plane, local=True, position=next(fixes), similarity=.98, inlier=.7)
    elif bad == 'mounted':
        ui.is_mounted = lambda: True
    elif bad == 'flying':
        ui.is_flying = lambda: True
    elif bad == 'combat':
        ui.is_field_combat = lambda: True
    elif bad == 'wild':
        ui.field_kibo_plates = lambda: [object()]
    elif bad == 'special':
        ui.field_special_kibo = lambda: 'special'
    elif bad == 'popup':
        ui.appear = lambda *a: True
    elif bad == 'gate':
        ui.nav_flight_clear_of_gates = lambda plane, a, b: b != RIDGE_STAND[:2]
    elif bad in ('hole', 'cliff'):
        real_floor = cage_route._floor
        monkeypatch.setattr(cage_route, '_floor', lambda mesh, p: (
            (None if bad == 'hole' else 227.) if 877.5 <= p[0] <= 878.5 else real_floor(mesh, p)))
    elif bad == 'water':
        real_line = ui.nav_walk().line
        monkeypatch.setattr(ui.nav_walk(), 'line', lambda a, b: (
            SimpleNamespace(is_blocked=False, water=1., steep=0.) if b == RIDGE_STAND[:2] else real_line(a, b)))
    elif bad in ('detour', 'extra_step', 'wrong_drop'):
        original = ui.nav_walk().mesh_route

        def route(a, b, **kw):
            path = original(a, b, **kw)
            if (b == RIDGE_STAND[:2]) == (bad == 'detour'):
                if bad == 'wrong_drop':
                    return SimpleNamespace(status='mesh', points=path.points[1:])
                return SimpleNamespace(status='mesh', points=[(879.9, 1081.4), *path.points])
            return path

        monkeypatch.setattr(ui.nav_walk(), 'mesh_route', route)
    assert ridge_walk_in(ui, target, pad, height, timed_out=True) is None
    assert ui.nav_height_at == previous
