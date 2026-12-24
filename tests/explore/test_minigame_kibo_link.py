"""Synthetic icon grids exercise recognition and pair feedback independently of game recordings."""
from collections import Counter
import random
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.kibo_link import _plan_pairs, play_board, read_board
from tasks.explore.minigames.runner import WorldMinigames
from tasks.explore.minigames.solvers_extra import (
    T35_BOARD_ROI,
    cluster_t35_board_icons,
    parse_t35_disabled_cells,
    solve_lianliankan_board,
    solve_lianliankan_pair,
)
from tasks.map.world.world import DONE, FAILED


@pytest.mark.parametrize('pl, seed', [(20276, 5), (20276, 61), (20276, 79), (20279, 66), (20280, 108)])
def test_t35_greedy_dead_end_is_avoided_before_first_tap(pl, seed):
    p = minigame_spec(pl).parsed_params()
    w, h = int(p['boardWidth']), int(p['boardHeight'])
    holes = parse_t35_disabled_cells(p['disabledCells'])
    cards = [i for i, n in enumerate(p['cardAmountsStr'].split(','), 1) for _ in range(int(n))]
    random.Random(pl * 10000 + seed).shuffle(cards)
    count = len(cards)
    grid = [[0 if (r, c) in holes else cards.pop() for c in range(w)] for r in range(h)]
    assert len(solve_lianliankan_board(grid)) * 2 < count
    plan = _plan_pairs(grid)
    assert len(plan) * 2 == count
    for a, b in plan:
        assert grid[a[0]][a[1]] == grid[b[0]][b[1]] != 0
        # Check each unreflected pair independently against the existing solver. Negative
        # numbers are solid obstacles, leaving just these two cards available for matching.
        check = [[-1 if v else 0 for v in row] for row in grid]
        for r, c in (a, b):
            check[r][c] = 1
            grid[r][c] = 0
        assert set(solve_lianliankan_pair(check)) == {a, b}
    assert not any(v for row in grid for v in row)


def test_t35_unresolvable_square_does_not_return_a_partial_plan():
    assert _plan_pairs([[1, 2, 0, 3], [2, 1, 0, 3]]) == []


def _deal(pl=20275, flip=False, arrangement=None):
    params = minigame_spec(pl).parsed_params()
    w, h = int(params['boardWidth']), int(params['boardHeight'])
    disabled = parse_t35_disabled_cells(params['disabledCells'])
    holes = {(h - 1 - r, c) for r, c in disabled} if flip else disabled
    amounts = [int(n) for n in params['cardAmountsStr'].split(',') if int(n)]
    img = np.full((720, 1280, 3), (203, 173, 121), np.uint8)
    rng = np.random.default_rng(pl)
    pictures = [rng.integers(10, 240, (8, 8, 3)).repeat(5, axis=0).repeat(5, axis=1) for _ in amounts]
    if arrangement:
        cards = iter(pictures[ord(c) - ord('A')] for row in arrangement for c in row if c != '.')
    else:
        cards = iter(pic for n, pic in zip(amounts, pictures) for _ in range(n))
    # 20275 measures 59-60 px faces at 65.3 px spacing. Also exercise a smaller
    # centred board with an unused column, so the 11-column solver cannot hardcode that pitch.
    pitch = 65.3 if w == 10 else 59.7
    half = int(round(0.45 * pitch))
    for r in range(h):
        for c in range(w):
            if (r, c) in holes:
                continue
            x = round(640 + (c - (w - 1) / 2) * pitch)
            y = round(356 + (r - (h - 1) / 2) * pitch)
            img[y - half:y + half, x - half:x + half] = (255, 254, 242)
            img[y - 20:y + 20, x - 20:x + 20] = next(cards) + rng.integers(-4, 5, (40, 40, 3))
    return img, (w, h, disabled, T35_BOARD_ROI, amounts)


def _clear(image, board, cells):
    out = image.copy()
    for cell in cells:
        x, y = board.centers[cell]
        out[y - 30:y + 30, x - 30:x + 30] = (186, 159, 106)
    return out


def _select(image, board, cell):
    out = image.copy()
    x, y = board.centers[cell]
    card = out[y - 30:y + 30, x - 30:x + 30]
    card[np.min(card, axis=2) > 225] = (131, 219, 176)
    return out


@pytest.mark.parametrize('pl', [20275, 20276, 20278, 20279, 20280])
@pytest.mark.parametrize('flip', [False, True])
def test_t35_matches_exact_deal_in_both_orientations(pl, flip):
    image, args = _deal(pl, flip)
    board = read_board(image, *args)
    assert board is not None
    counts = Counter(v for row in board.grid for v in row if v)
    assert sorted(counts.values()) == sorted(args[-1])
    assert board.matches(image)
    assert sum(v == 0 for row in board.grid for v in row) == len(args[2])


def test_t35_unknown_partial_and_mismatched_deals_are_not_forced_into_pairs():
    image, args = _deal()
    board = read_board(image, *args)
    pair = solve_lianliankan_pair(board.grid)
    assert read_board(_clear(image, board, pair[:1]), *args) is None
    assert read_board(_clear(image, board, pair), *args) is None
    assert read_board(image, *args[:4], [4] * 13) is None
    assert read_board(image[:330], *args) is None
    for unknown in (None, np.zeros_like(image), np.random.default_rng(42).integers(256, size=image.shape, dtype='u1')):
        assert read_board(unknown, *args) is None
        _, centers = cluster_t35_board_icons(unknown, *args[:3], n_species=len(args[-1]))
        assert not centers


def _runner(frames):
    ui = WorldMinigames.__new__(WorldMinigames)
    ui.device = SimpleNamespace(click=Mock(), image=None)
    ui.appear = lambda *a, **k: False
    ui.is_in_main = lambda: ui.device.image is None
    ui._mg_claim_all_rewards = Mock(return_value=DONE)
    sequence = iter(frames)

    def loop(**kw):
        for frame in sequence:
            ui.device.image = frame
            yield None

    ui.loop = loop
    return ui


def _retry_frame(checks=(357, 389), *, gold=True, start=True):
    from module.base.button import get_button
    from tasks.explore.minigames import kibo_link as link

    image = np.full((720, 1280, 3), 218, np.uint8)
    if start:
        image[655:681, 978:1026] = get_button(link.MG_DRAWER_START).templates[0].image
    if gold:
        image[316:340, 818:848] = get_button(link.MG_DRAWER_GOLD).templates[0].image
    for y in checks:
        image[y:y + 16, 835:851] = get_button(link.MG_DRAWER_CHECKED).templates[0].image
    return image


@pytest.mark.parametrize('case', [
    'retry', 'empty', 'single', 'gold', 'complete', 'different_layout', 'no_gold', 'no_start', 'popup', 'main',
])
def test_pl20276_retry_requires_silver_and_bronze_ticks_twice(case):
    from module.base.button import get_button
    from tasks.explore.minigames import kibo_link as link

    checks = {
        'empty': (), 'single': (389,), 'gold': (325, 357),
        'complete': (325, 357, 389), 'different_layout': (340, 372),
    }
    second = _retry_frame(checks.get(case, (357, 389)), gold=case != 'no_gold', start=case != 'no_start')
    ui = _runner([second, second])
    ui.device.image = _retry_frame()
    ui.is_in_main = lambda: ui.device.image is second and case == 'main'
    ui.appear = lambda a: ((ui.device.image is second and case == 'popup') if a == link.POPUP_CONFIRM
                           else bool(get_button(a).match(ui.device.image)))
    ui.appear_then_click = Mock(return_value=True)
    assert link.start_link_retry(ui) is (case == 'retry')
    if case == 'retry':
        ui.appear_then_click.assert_called_once_with(link.MG_DRAWER_START, interval=2.)
    else:
        ui.appear_then_click.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()


def test_t35_requires_two_stable_frames_before_any_tap():
    image, _ = _deal()
    ui = _runner([image, np.zeros_like(image), None])
    assert play_board(ui, minigame_spec(20275), T35_BOARD_ROI) == FAILED
    ui.device.click.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()


def test_t35_no_second_tap_on_stale_or_wrong_selection():
    image, args = _deal()
    board = read_board(image, *args)
    pair = solve_lianliankan_pair(board.grid)
    assert board.matches(_select(image, board, pair[0]), selected=pair[0])
    for frame in (image, _select(image, board, pair[1])):
        ui = _runner([image, image, frame, frame])
        assert play_board(ui, minigame_spec(20275), T35_BOARD_ROI) == FAILED
        assert ui.device.click.call_count == 1


def test_t35_a_card_that_took_no_touch_is_touched_again(clock):
    # A look takes .12 s: the touch came while the last pair was still leaving the board
    image, args = _deal()
    board = read_board(image, *args)
    pair = solve_lianliankan_pair(board.grid)
    green = _select(image, board, pair[0])
    frames = [image, image, *[image] * 11, green, *[green] * 11, _clear(image, board, pair), None]
    ui = _runner(frames)
    loop = ui.loop

    def quick(**kw):
        for _ in loop(**kw):
            yield
            clock.tick(.12)
    ui.loop = quick
    assert play_board(ui, minigame_spec(20275), T35_BOARD_ROI) == FAILED
    r1, r2 = (f'T35_{r}_{c}' for r, c in pair)
    assert [str(c.args[0].name) for c in ui.device.click.call_args_list][:4] == [r1, r1, r2, r2]


def test_t35_the_exit_is_touched_again_while_the_result_stays(clock):
    from tasks.explore.minigames import kibo_link

    ui = _runner([object()] * 24)
    ui.is_in_main = lambda: False
    ui.appear = lambda button, *a, **k: button in (kibo_link.MG_LINK_RESULT_HEADER, kibo_link.MG_LINK_RESULT_EXIT,
                                                   kibo_link.MG_LINK_RESULT_THREE)
    loop = ui.loop

    def quick(**kw):
        for _ in loop(**kw):
            yield
            clock.tick(.12)
    ui.loop = quick
    assert kibo_link._result(ui, minigame_spec(20275), 10., 80) == FAILED
    assert ui.device.click.call_count == 2


def test_t35_small_blue_icon_survives_green_background_but_an_unrelated_patch_does_not():
    image, args = _deal()
    board = read_board(image, *args)
    first, _ = solve_lianliankan_pair(board.grid)
    x, y = board.centers[first]
    changed = image.copy()
    changed[y - 26:y + 26, x - 26:x + 26] = (131, 219, 176)
    assert not board.matches(changed, selected=first)
    changed[y - 12:y + 12, x - 12:x + 12] = image[y - 12:y + 12, x - 12:x + 12]
    assert board.matches(changed, selected=first)


def test_t35_cleared_recess_and_disabled_slot_have_different_backgrounds():
    image, args = _deal(20278)
    board = read_board(image, *args)
    pair = solve_lianliankan_pair(board.grid)
    both = _clear(image, board, pair)
    assert board.matches(both, removed=pair)
    for cell in pair:
        x, y = board.centers[cell]
        both[y - 10:y + 10, x - 10:x + 10] = (203, 173, 121)
    assert not board.matches(both, removed=pair)


@pytest.mark.parametrize('pl, arrangement, expected', [
    (20275, ['..AB..CD..', '..EF..GE..', 'GHCF..BHCD', 'CHEGBGGDDI',
             'AHEFABFAAI', 'HHAI..CFCE', '..EF..IG..', '..BI..BI..'], 26),
    (20278, ['..A....B..', '.CDE..DCA.', 'FGEDHBCBAG', 'CHFEDBFHGG',
             '.EAHDDFEF.', '..EHGBAH..', '...BACC...', '....FG....'], 24),
])
def test_t35_replay_complete_plans_from_second_deal(pl, arrangement, expected):
    image, args = _deal(pl, arrangement=arrangement)
    board = read_board(image, *args)
    assert board.grid == [['.ABCDEFGHI'.index(c) for c in row] for row in arrangement]
    cleared = 0
    while pair := solve_lianliankan_pair(board.grid):
        cleared += 1
        for r, c in pair:
            board.grid[r][c] = 0
    assert cleared == expected


@pytest.mark.parametrize('change, taps', [('blocked', 1), ('same', 2), ('single', 2), ('main', 2), ('pair', 3)])
def test_t35_no_next_tap_until_both_cards_disappear(change, taps):
    image, args = _deal()
    board = read_board(image, *args)
    pair = solve_lianliankan_pair(board.grid)
    after = _clear(image, board, pair if change == 'pair' else pair[:1] if change == 'single' else [])
    if change == 'main':
        after = None
    ui = _runner([image, image, _select(image, board, pair[0]), after, after])
    if change == 'blocked':
        ui.appear = lambda *a, **k: ui.device.click.called
    assert play_board(ui, minigame_spec(20275), T35_BOARD_ROI) == FAILED
    assert ui.device.click.call_count == taps
    ui._mg_claim_all_rewards.assert_not_called()


@pytest.mark.parametrize('change, taps', [
    ('clear', 4), ('stale', 3), ('returned', 3), ('shuffled', 2), ('dimmed', 2), ('popup', 2),
])
def test_t35_next_green_selection_rechecks_previous_pair(change, taps):
    image, args = _deal(20276)
    board = read_board(image, *args)
    first, second = _plan_pairs(board.grid)[:2]
    after = _clear(image, board, first)
    if change == 'shuffled':
        # Both requested cards disappeared, but a different pair of icons swapped places.
        a = second[0]
        b = next(cell for cell in board.centers if cell not in first and
                 board.grid[cell[0]][cell[1]] not in (0, board.grid[a[0]][a[1]]))
        x1, y1 = board.centers[a]
        x2, y2 = board.centers[b]
        one = after[y1 - 20:y1 + 20, x1 - 20:x1 + 20]
        two = after[y2 - 20:y2 + 20, x2 - 20:x2 + 20]
        one[:], two[:] = two.copy(), one.copy()
    if change == 'dimmed':
        after = after // 2
    selected = _select(image if change == 'returned' else after, board, second[0])
    if change == 'stale':
        selected = after
    ui = _runner([image, image, _select(image, board, first[0]), after, selected])
    if change == 'popup':
        ui.appear = lambda *a, **k: ui.device.image is after
    assert play_board(ui, minigame_spec(20276), T35_BOARD_ROI) == FAILED
    assert ui.device.click.call_count == taps
    ui._mg_claim_all_rewards.assert_not_called()


@pytest.mark.parametrize('pl, elapsed, expected', [
    (20278, 80., DONE), (20278, 80.1, FAILED), (20280, 119.5, DONE), (20280, 121., FAILED),
])
def test_t35_gold_requires_the_correct_board_time(pl, elapsed, expected):
    from tasks.explore.minigames.kibo_link import _finish

    spec = minigame_spec(pl)
    ui = _runner([])
    ui._mg_claim_all_rewards.return_value = DONE
    assert _finish(ui, spec, elapsed, int(spec.parsed_params()['tier3']), three=True) == expected
    ui._mg_claim_all_rewards.assert_called_once_with(spec, require_chest=True)


@pytest.mark.parametrize('lights, expected', [
    ((False, False, False, True, True), DONE), ((True, False, True), FAILED), ((False, False), FAILED),
])
def test_t35_result_waits_for_actual_third_star(lights, expected):
    from tasks.explore.minigames import kibo_link as link

    ui = _runner([*lights, None])
    ui.appear = lambda a: a in (link.MG_LINK_RESULT_EXIT, link.MG_LINK_RESULT_HEADER) or (
        a == link.MG_LINK_RESULT_THREE and ui.device.image is True)
    assert link._result(ui, minigame_spec(20278), 45., 80) == expected
    if expected == DONE:
        ui.device.click.assert_called_once_with(link.MG_LINK_RESULT_EXIT)
    else:
        ui.device.click.assert_not_called()


@pytest.mark.parametrize('lights, reward, expected', [
    (0, DONE, FAILED), (1, DONE, FAILED), (2, FAILED, FAILED), (2, DONE, DONE),
])
def test_t35_complete_deal_still_needs_gold_confirmation(lights, reward, expected):
    from tasks.explore.minigames import kibo_link as link

    # PL20275 at 02:20:53. The same anonymised pattern was visible for eleven full frames.
    # Use synthetic textures for the nine groups and no game images in the repository.
    arrangement = [
        '..AB..CD..', '..EF..FB..', 'CEGH..IAFG', 'ACHDGHDFDE',
        'IHCGBBDIHI', 'EGHB..FABG', '..CE..CE..', '..II..FD..',
    ]
    image, args = _deal(arrangement=arrangement)
    board = read_board(image, *args)
    assert board.grid == [['.ABCDEFGHI'.index(c) for c in row] for row in arrangement]
    frames = [image, image]
    while pair := solve_lianliankan_pair(board.grid):
        frames.append(_select(image, board, pair[0]))
        image = _clear(image, board, pair)
        for r, c in pair:
            board.grid[r][c] = 0
        frames.append(image)
    assert not any(v for row in board.grid for v in row)
    ui = _runner([*frames, image, *([True] * lights), None])
    ui.appear = lambda a: ui.device.image is True and a in (
        link.MG_LINK_RESULT_HEADER, link.MG_LINK_RESULT_EXIT, link.MG_LINK_RESULT_THREE)
    ui._mg_claim_all_rewards.return_value = reward
    spec = minigame_spec(20275)
    assert play_board(ui, spec, T35_BOARD_ROI) == expected
    assert ui.device.click.call_count == sum(args[-1]) + (lights >= 2)
    ui._mg_claim_all_rewards.assert_called_once_with(spec, require_chest=True)


def test_pl20276_selected_blue_icon_requires_green_texture_and_overall_similarity():
    from tasks.explore.minigames.kibo_link import _selected_texture

    # Synthetic orthogonal colour changes with .60 whole-patch similarity
    # and .90 green-channel similarity, including a green highlight negative.
    spectrum = np.array([.38, .90, .52])
    expected = np.tile([1., 1., 1., 0., 0., 0.], 2) / np.sqrt(6)
    picked = np.tile(np.r_[spectrum, np.sqrt(1 - spectrum ** 2)], 2) / np.sqrt(6)
    assert _selected_texture(picked, expected)
    assert not _selected_texture(-np.roll(picked, 3), expected)
    assert not _selected_texture(np.zeros_like(picked), expected)
    picked[::3] = 0.
    assert not _selected_texture(picked, expected)
