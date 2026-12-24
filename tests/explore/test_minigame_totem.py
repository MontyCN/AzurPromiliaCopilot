from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from assets.base.popup.asset import POPUP_CONFIRM
from assets.explore.asset import MG_DRAWER_CHECKED, MG_DRAWER_START, MG_TOTEM_TITLE
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.runner import WorldMinigames
from tasks.explore.minigames.totem import inspect_totem
from tasks.map.world.world import DONE, FAILED


@pytest.mark.parametrize('case', ['cn', 'jp', 'glider', 'unknown', 'gate', 'pad_gate'])
def test_totem_sweep_checks_access_at_both_pedestal_and_landing(monkeypatch, case):
    from dataclasses import replace

    from tasks.explore.minigames import runner, totem_entry

    target = minigame_spec(10222).to_route_target()
    pad = replace(target, position=(target.position[0], target.position[1] + 2.))
    ui = WorldMinigames.__new__(WorldMinigames)
    ui.mg_rest_enabled = False
    ui._region_options = lambda: (None, None, False)
    ui.nav_fly_has_stamina = {'glider': True, 'unknown': None}.get(case, False)
    ui.nav_fly_plane_allowed = lambda plane: True
    blocked = {'gate': target.position, 'pad_gate': pad.position}.get(case)
    ui.nav_gates_closed = lambda _: [SimpleNamespace(covers=lambda x, z: (x, z) == blocked)]
    ui.bigmap_plane_set = MagicMock(return_value=False)
    route = MagicMock(return_value=pad)
    monkeypatch.setattr(totem_entry, 'totem_route_target', route)
    monkeypatch.setattr(runner, 'game_lang', lambda: 'jp' if case == 'jp' else 'cn')
    monkeypatch.setattr(runner, 'minigame_targets', lambda *a, **k: [target])
    ui.sweep_minigame_types([16], planes=[target.plane], record=SimpleNamespace(filter=list, save=MagicMock()))
    if case in ('cn', 'pad_gate'):
        route.assert_called_once_with(ui, target)
    else:
        route.assert_not_called()
    assert ui.bigmap_plane_set.called == (blocked is None)


def _drawer(rows):
    ui = MagicMock()
    ui.is_in_main.return_value = False
    ui.appear.side_effect = lambda a: a in (MG_TOTEM_TITLE, MG_DRAWER_START)
    ui.loop.side_effect = lambda **kwargs: range(len(rows))
    ui.match_multi.side_effect = [[SimpleNamespace(area=(835, y, 851, y + 16)) for y in frame] for frame in rows]
    return ui


@pytest.mark.parametrize('ticks, expected', [
    ([(308, 340, 372)] * 2, (0, 1, 2)),
    ([(308, 340)] * 2, (0, 1)),
    ([(308, 340, 372), (308, 340)], None),
    ([(308, 309, 340)] * 2, None),
    ([(308, 340, 400)] * 2, None),
    ([()] * 2, ()),
])
def test_totem_ticks_require_distinct_tiers_on_two_frames(ticks, expected):
    ui = _drawer(ticks)
    assert inspect_totem(ui) == expected
    assert ui.match_multi.call_args.args[0] == MG_DRAWER_CHECKED
    ui.device.click.assert_not_called()


def test_pl10220_closed_challenge_and_return_to_world_avoid_replay():
    ui = _drawer([(308, 340, 372)] * 2)
    ui.is_in_main.side_effect = lambda: ui.device.key_back.called
    ui._t16_start.return_value = True
    assert WorldMinigames.solve_t16_zuzanka_stack(ui, minigame_spec(10220)) == DONE
    ui.device.key_back.assert_called_once()
    ui.appear_then_click.assert_not_called()
    assert ui._mg_checked_totem == 10220


def test_totem_popup_not_a_build_screen():
    ui = _drawer([(308, 340, 372)] * 2)
    ui.appear.side_effect = lambda a: a in (POPUP_CONFIRM, MG_TOTEM_TITLE, MG_DRAWER_START)
    ui._t16_start.return_value = True
    assert WorldMinigames.solve_t16_zuzanka_stack(ui, minigame_spec(10220)) == FAILED
    ui.appear_then_click.assert_not_called()
    ui.device.click.assert_not_called()


def test_pl10220_bird_uses_head_and_attached_statue_not_wings():
    import numpy as np
    from tasks.explore.minigames.totem import carrier

    frame = np.full((720, 1280, 3), 134, dtype=np.uint8)
    frame[143:177, 490:508] = (243, 181, 108)
    assert carrier(frame) is None
    frame[182:268, 467:536] = 37
    assert carrier(frame) == (498, 160)
    frame[143:177, 750:768] = (243, 181, 108)
    frame[182:268, 727:796] = 37
    assert carrier(frame) is None


def test_pl10220_waits_for_inward_pass_and_accounts_for_latency():
    from tasks.explore.minigames.totem import crossing_delay

    assert crossing_delay((9.92, 459, 86), (10.44, 528, 169), .375) == pytest.approx(.042, abs=.002)
    assert crossing_delay((13.89, 457, 106), (14.34, 500, 167), .440) == pytest.approx(.107, abs=.002)
    assert crossing_delay((0., 794, 44), (.6, 830, 144), .26) is None
    assert crossing_delay((0., 830, 144), (.4, 773, 57), .26) is None
    assert crossing_delay((0., 830, 144), (1.1, 773, 160), .26) is None
    assert crossing_delay((0., 830, 144), (.5, 649, 112), .26) is None


def test_stack_never_places_again_before_count_has_advanced(monkeypatch):
    from tasks.explore.minigames import totem

    ui = MagicMock()
    ui.is_in_main.return_value = False
    ui.appear.side_effect = lambda a: a in (totem.MG_TOTEM_CHECK, totem.MG_TOTEM_PLACE)
    ui.loop.side_effect = lambda **kw: range(11)
    monkeypatch.setattr(totem, 'stack_count', lambda *args: 0)
    monkeypatch.setattr(totem, 'carrier', lambda image: (500, 167))
    monkeypatch.setattr(totem, 'crossing_delay', lambda *args: .17)
    assert totem.play_totem(ui, minigame_spec(10220)) == FAILED
    ui.device.touch_send.assert_called_once()
    commands = ui.device.touch_send.call_args.kwargs['builder'].commands
    assert commands[:2] == ['w 170\n', 'd 0 1039 531 100\n']
    ui.device.screenshot_interval_set.assert_called_with()


@pytest.mark.parametrize('age,wait', [(None, 170), (.2, 170), (.05, 320), (.3, 70), (.6, 0)])
def test_the_throw_waits_for_the_age_the_leads_were_measured_with(monkeypatch, age, wait):
    # A picture is .1 s old now, the leads come from pictures about .2 s old: without this it throws .1 s early
    from tasks.explore.minigames import look_time, totem

    ui = MagicMock()
    ui.is_in_main.return_value = False
    ui.appear.side_effect = lambda a: a in (totem.MG_TOTEM_CHECK, totem.MG_TOTEM_PLACE)
    ui.loop.side_effect = lambda **kw: range(11)
    ui.device.frame_time = None if age is None else 100. - age
    monkeypatch.setattr(look_time.time, 'time', lambda: 100.)
    monkeypatch.setattr(totem, 'stack_count', lambda *args: 0)
    monkeypatch.setattr(totem, 'carrier', lambda image: (500, 167))
    monkeypatch.setattr(totem, 'crossing_delay', lambda *args: .17)
    assert totem.play_totem(ui, minigame_spec(10220)) == FAILED
    commands = ui.device.touch_send.call_args.kwargs['builder'].commands
    assert commands[0] == (f'w {wait}\n' if wait else 'd 0 1039 531 100\n')


def test_stack_pause_only_ends_after_both_verified_controls():
    from tasks.explore.minigames import totem

    ui = MagicMock()
    active = {totem.MG_TOTEM_PAUSED}
    ui.appear.side_effect = lambda a: a in active
    assert not totem.close_paused_challenge(ui)
    active.add(POPUP_CONFIRM)
    active.add(totem.MG_TOTEM_END)
    assert not totem.close_paused_challenge(ui)
    active.remove(POPUP_CONFIRM)
    assert totem.close_paused_challenge(ui)
    ui.appear_then_click.assert_called_once_with(totem.MG_TOTEM_END, interval=2.)


def test_pl10220_must_account_for_horizontal_carry_before_the_downstroke():
    from tasks.explore.minigames.totem import crossing_delay

    before = (13.73, 788, 64)
    turn = (14.13, 840, 124)
    late = (14.52, 802, 184)
    # This first shot overshot the tower by 149px at the old 234ms delay.
    assert crossing_delay(turn, late, .779) is None
    assert crossing_delay(before, turn, .794) == pytest.approx(.138, abs=.005)
    assert crossing_delay((13.73, 495, 64), (14.13, 458, 124), .794) == pytest.approx(.138, abs=.005)
    assert crossing_delay((13.73, 788, 124), (14.13, 840, 124), .794) is None


@pytest.mark.parametrize('pl,total,goal', [
    (10219, 12, 9), (10221, 16, 13), (10222, 20, 17), (10223, 17, 14), (10224, 14, 11), (20100, 14, 11),
])
def test_totem_uses_each_boards_count_and_gold_threshold(monkeypatch, pl, total, goal):
    from tasks.explore.minigames import rewards, totem

    spec = minigame_spec(pl)
    assert spec.counts_for_exploration
    assert int(spec.parsed_params()['TargetMaxCount']) == total and spec.target_3star_score == goal
    assert len(spec.objects_by_tag('base')) == 1
    assert spec.objects_by_tag('chest_2')[0].spawner == 50030
    for score in [goal - 1, goal]:
        ui = MagicMock()
        ui.appear.return_value = False
        ui.loop.side_effect = lambda **kw: range(3)
        ui.is_in_main.side_effect = [False, False, True]
        monkeypatch.setattr(totem, '_result_exit', lambda _: object())
        monkeypatch.setattr(totem.OCR_STACK_SCORE, 'ocr_single_line', lambda _: str(score))
        monkeypatch.setattr(totem.OCR_STACK_RESULT, 'ocr_single_line', lambda _: f'{score}/{total}')
        collect = MagicMock(side_effect=lambda ui, spec, gold: DONE if gold else FAILED)
        monkeypatch.setattr(rewards, 'collect_result', collect)
        assert totem._finish_stack(ui, spec, total) == (DONE if score == goal else FAILED)
        # A lower result still opens its chests, without claiming gold.
        collect.assert_called_once_with(ui, spec, gold=score == goal)
        ui.device.click.assert_called_once()


@pytest.mark.parametrize('gap', ['pause', 'slow'])
@pytest.mark.parametrize('resumed', [[0, 0], [1, 1], [1, 0], [None, 0]])
def test_totem_discard_confirmed_count_and_arc_across_an_interruption(monkeypatch, gap, resumed):
    from tasks.explore.minigames import totem

    # 05:28 PL10220 frames 36-38 show the pause panel. Only two
    # active frames follow before the next pause at frame 41.
    ui = MagicMock()
    ui.is_in_main.return_value = ui.appear.return_value = False
    ui.handle_guide_card.return_value = False
    # PL10219 now needs a fitted right turn (test_totem_phase). The single-pair release of PL10220
    # keeps the same count and interruption gates.
    spec = minigame_spec(10220)
    now = [0.]

    def frames(**kw):
        for i in range(8 if gap == 'pause' else 7):
            now[0] += 1.8 if i == 3 and gap == 'slow' else .4
            ui.frame = i
            yield None

    ui.loop.side_effect = frames
    monkeypatch.setattr(totem, 'time', SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(totem, 'running', lambda _: gap != 'pause' or ui.frame != 3)
    counts = iter([0, 0, *resumed, None, None])
    monkeypatch.setattr(totem, 'stack_count', lambda *args: next(counts))
    tracked = []

    def head(_):
        tracked.append(ui.frame)
        return (840, 106) if len(tracked) == 3 else (810, 48)

    monkeypatch.setattr(totem, 'carrier', head)
    assert totem.play_totem(ui, spec) == FAILED
    verified = [2, 6, 7] if gap == 'pause' else [2, 5, 6]
    assert tracked == (verified if resumed == [0, 0] else [2])
    assert ui.device.touch_send.call_count == int(resumed == [0, 0])
    ui.device.click.assert_not_called()
    ui.device.key_back.assert_not_called()


@pytest.mark.parametrize('previous,head,interval,delay,waited,expected', [
    ((810, 48), (840, 106), .4, .21, 0., True),
    ((784, 66), (838, 126), .35, .18, 2., True),
    ((501, 69), (459, 126), .36, .021, 0., False),
    ((517, 59), (472, 77), .347, .279, 16., False),
    ((818, 52), (839, 119), .572, .056, 14., False),
    ((824, 64), (839, 122), .37, .16, 5., False),
    ((824, 64), (839, 122), .37, .16, 10., True),
    ((790, 52), (829, 101), .21, .304, 0., False),
    ((787, 48), (839, 123), .4, .09, 20., False),
    ((787, 48), (839, 123), .43, .18, 20., False),
])
def test_10221_prefers_approaching_right_turn_with_fresh_capture(previous, head, interval, delay, waited, expected):
    from tasks.explore.minigames.totem import _right_arc

    assert _right_arc((0., *previous), (interval, *head), interval, delay, waited) is expected


def _night_carving(x, y):
    import numpy as np

    frame = np.full((720, 1280, 3), (59, 113, 163), np.uint8)
    frame[y-16:y+17, x-10:x+10] = (231, 182, 91)
    wood = frame[y+24:y+136, x-30:x+30]
    wood[:] = (84, 99, 123)
    wood[:8, 17:43] = (151, 164, 181)
    wood[16:25, :16] = wood[16:25, 44:] = (51, 65, 87)
    wood[16:25, 20:40] = (90, 106, 126)
    wood[32:48, 10:50] = (51, 68, 87)
    wood[64:88, 17:43] = (118, 148, 174)
    wood[96:108, 17:43] = (36, 44, 58)
    return frame, wood


@pytest.mark.parametrize('bad', [
    'flat', 'sky', 'brow', 'one_eye', 'bridge', 'chin', 'base', 'neutral', 'red', 'head', 'duplicate', 'jp', None,
])
def test_pl10219_moonlight_still_requires_both_eyes_and_a_carved_base(monkeypatch, bad):
    from tasks.explore.minigames import totem

    image, body = _night_carving(840, 130)
    if bad == 'flat':
        body[:] = (118, 148, 174)
    elif bad == 'sky':
        body[64:88, 17:43] = (46, 156, 239)
    elif bad == 'brow':
        body[:8, 17:43] = (84, 99, 123)
    elif bad == 'one_eye':
        body[16:25, :16] = (101, 111, 121)
    elif bad == 'bridge':
        body[16:25, 20:40] = (51, 65, 87)
    elif bad == 'chin':
        body[32:48, 10:50] = (120, 139, 158)
    elif bad == 'base':
        body[96:108, 17:43] = (120, 139, 158)
    elif bad == 'neutral':
        body[64:88, 17:43] = 146
    elif bad == 'red':
        body[64:88, 17:43] = (164, 143, 125)
    elif bad == 'head':
        image[114:147, 830:850] = 0
    elif bad == 'duplicate':
        image[:, 420:500] = image[:, 800:880]
    monkeypatch.setattr(totem, 'game_lang', lambda: 'jp' if bad == 'jp' else 'cn')
    # Wave 11: a darker bridge leaves a carving over cool sky, which the wider carving check accepts.
    if bad in (None, 'bridge'):
        assert totem.carrier(image) == pytest.approx((840, 130), abs=1.)
    else:
        assert totem.carrier(image) is None


def test_pl10219_night_arc_after_attempt_seven_is_visible_before_the_downstroke():
    from tasks.explore.minigames import totem

    # 21:45:28.43 and 21:45:28.83. The attempt counter stayed at
    # 07/12 for a minute because both good head detections were rejected.
    before = totem.carrier(_night_carving(786, 66)[0])
    turn = totem.carrier(_night_carving(840, 130)[0])
    assert before and turn
    assert totem.crossing_delay((0., *before), (.4, *turn), .80) == pytest.approx(.10, abs=.015)


@pytest.mark.parametrize('rows, checked, opened', [
    (['拆除祖赞卡之梯', '宝箱'], False, True),   # 10224 d14 12:32
    (['2宝箱', '拆除祖赞卡之梯'], True, True),   # 10224 wave cl 08:26: the chest icon read as '2'
    (['拆除祖赞卡之梯', '金', '1m'], False, True),  # 10223 wave cl 08:24: the chest 4 m off, no row
    (['拆除祖赞卡之梯'], True, False),          # chests already claimed beside this tower: phase 2's gates
    ([], False, False),
])
def test_standing_tower_opens_its_chest_and_never_demolishes(monkeypatch, rows, checked, opened):
    import numpy as np

    from tasks.explore.minigames import rewards, totem_demolish
    from tasks.explore.minigames.runner import OCR_MG_INTERACT, WorldMinigames

    spec = minigame_spec(10224)
    ui = MagicMock()
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    ui.is_in_main.return_value = True
    ui.appear.return_value = False
    ui._t16_start.return_value = False
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: [
        SimpleNamespace(ocr_text=text, center=(808, 340 + 48 * i)) for i, text in enumerate(rows)])
    monkeypatch.setattr(totem_demolish, 'chests_checked', lambda *a: checked)
    marked = MagicMock()
    monkeypatch.setattr(totem_demolish, 'mark_chests_checked', marked)
    monkeypatch.setattr(totem_demolish, 'may_demolish', lambda *a: False)
    collect = MagicMock(return_value=FAILED)
    monkeypatch.setattr(rewards, 'collect_result', collect)
    assert WorldMinigames.solve_t16_zuzanka_stack(ui, spec) == FAILED
    if opened:
        collect.assert_called_once_with(ui, spec, gold=False)
        marked.assert_called_once_with(ui, spec)
    else:
        collect.assert_not_called()
    ui.device.click.assert_not_called()
