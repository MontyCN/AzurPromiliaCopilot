"""Verify that T24 only opens at the actual sign and never attacks unidentified targets."""
import math
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from assets.base.popup.asset import POPUP_CONFIRM
from assets.explore.mole.asset import MG_MOLE_GOAL, MG_MOLE_TIMER
from module.base.button import get_button
from tasks.explore.minigames import mole, mole_stance, runner
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.runner import WorldMinigames
from tasks.map.world.world import DONE, FAILED, SKIP


def _session(monkeypatch, pl=12055):
    spec = minigame_spec(pl)
    ui = WorldMinigames.__new__(WorldMinigames)
    ui.device = SimpleNamespace(click=Mock(), image=None, screenshot_interval_set=Mock())
    ui.loop = lambda **kw: range(4)
    ui._mg_dismount = Mock()
    ui._mg_move_to = Mock(return_value=True)
    ui._mg_diag = Mock()
    ui.is_in_main = lambda: True
    ui.is_field_combat = lambda: False
    ui.field_special_kibo = lambda: None
    ui.field_kibo_plates = lambda: []
    ui.appear = lambda b: False
    ui.follower_state = lambda: 'away'
    ui.follower_set = Mock(return_value=True)
    ui.minimap = SimpleNamespace(update=lambda *a, **k: SimpleNamespace(
        position=spec.pos[:2], similarity=.96, inlier=.67))
    monkeypatch.setattr(runner, 'find_safe_interact_row', lambda *a, **kw: ('阅读', 'sign'))
    # The lead swap reads the HUD portraits: its own tests below
    monkeypatch.setattr(mole, '_lead_swap', lambda ui, spec: None)
    # Going round the board for its row: test_minigame_prompt
    monkeypatch.setattr('tasks.explore.minigames.prompt.open_prompt', lambda *a, **kw: False)
    return ui, spec


@pytest.mark.parametrize('missing', [6040761, 6040770])
def test_unmapped_board_cannot_guess_entry_or_collect_rewards(monkeypatch, missing):
    ui, spec = _session(monkeypatch, 20267)
    broken = replace(spec, objects=tuple(o for o in spec.objects if o.spawner != missing))
    assert ui.solve_t24_pot_whack_wumi(broken) == SKIP
    ui._mg_move_to.assert_not_called()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('pl, sign', [
    (20267, (446.64, 1016.71, 252.084)),
    (20268, (330.53, 312.59, 204.855)),
])
def test_t24_recovered_sign_requires_arrival_before_reading(monkeypatch, pl, sign):
    ui, spec = _session(monkeypatch, pl)
    assert ui.solve_t24_pot_whack_wumi(spec) == FAILED
    assert ui._mg_move_to.call_args.args == (spec.plane, sign)
    ui.device.click.assert_not_called()
    ui.minimap.update = lambda *a, **k: SimpleNamespace(position=sign[:2], similarity=.96, inlier=.67)
    assert ui.solve_t24_pot_whack_wumi(spec) == FAILED
    ui.device.click.assert_called_once_with('sign')


@pytest.mark.parametrize('guard', ['special', 'plate', 'dialog', 'unrelated', 'one_frame', 'offsign', 'lost'])
def test_t24_sign_requires_two_safe_matching_readings(monkeypatch, guard):
    ui, spec = _session(monkeypatch)
    if guard == 'special':
        ui.field_special_kibo = lambda: ('shiny',)
    elif guard == 'plate':
        ui.field_kibo_plates = lambda: [object()]
    elif guard == 'dialog':
        ui.appear = lambda b: b == POPUP_CONFIRM
    elif guard == 'unrelated':
        monkeypatch.setattr(runner, 'find_safe_interact_row', lambda *a, **kw: ('阅读详情', 'other'))
    elif guard == 'one_frame':
        ui.loop = lambda **kw: range(1)
    elif guard == 'offsign':
        ui, spec = _session(monkeypatch, 20015)  # Its sign is 17 m from the challenge anchor.
    else:
        ui._mg_move_to.return_value = False
    assert ui.solve_t24_pot_whack_wumi(spec) != DONE
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('frames, read', [((1,), True), ((1, 2, 3, 4), False)])
def test_t24_a_passing_plate_at_the_board_holds_the_reading(monkeypatch, frames, read):
    """12-16 11:38 / 11:40: sparkles matched the plate icon at .71 on one frame at the 20505 and 12056 boards."""
    ui, spec = _session(monkeypatch)
    # With a stance planned the board is read without turning to the field first: call 0 is the arrival check
    ui._has_nav_context = lambda: True
    monkeypatch.setattr(mole, 'stance_for', lambda *a: object())
    calls = iter(range(100))
    ui.field_kibo_plates = lambda: [object()] if next(calls) in frames else []
    ui.solve_t24_pot_whack_wumi(spec)
    if read:
        ui.device.click.assert_called_once_with('sign')
    else:
        ui.device.click.assert_not_called()


def test_t24_special_guard_rechecked_after_sign(monkeypatch):
    ui, spec = _session(monkeypatch)
    ui.field_special_kibo = lambda: ('rare',) if ui.device.click.called else None
    assert ui.solve_t24_pot_whack_wumi(spec) == SKIP
    ui.device.click.assert_called_once_with('sign')
    ui._mg_diag.assert_not_called()


def test_t24_countdown_is_not_active_play(monkeypatch):
    ui, spec = _session(monkeypatch)
    assert ui.solve_t24_pot_whack_wumi(spec) == FAILED
    ui.device.click.assert_called_once_with('sign')
    ui._mg_diag.assert_not_called()


@pytest.mark.parametrize('digits,expected', [
    ('00108', (0, 8, 8)), ('03108', (3, 5, 8)), ('08108', (8, 0, 8)),
    ('09108', (0, 0, 0)), ('0018', (0, 0, 0)), ('00109', (0, 0, 0)), ('80108', (0, 0, 0)),
    # PL12056 22:13: 02/15 at night, 35 frames in a row
    ('02115', (2, 13, 15)), ('021115', (2, 13, 15)), ('16115', (0, 0, 0)),
])
def test_20016_counter_requires_exact_two_digit_goal(digits, expected):
    assert mole.OCR_MOLE_GOAL.format_result(digits) == expected


@pytest.mark.parametrize('bad', [None, 'title', 'timer', 'label', 'other', 'jp'])
def test_20016_white_goal_keeps_clock_observation_only_during_a_verified_round(monkeypatch, bad):
    spec = minigame_spec(12055 if bad == 'other' else 20016)
    ui = Mock()
    monkeypatch.setattr(mole, 'game_lang', lambda: 'jp' if bad == 'jp' else 'cn')
    ui.appear.side_effect = lambda a, **kw: (
        (a == MG_MOLE_TIMER and bad != 'timer') or (a == mole.MG_SUBMAP_CHALLENGE_CHECK and bad != 'title'))
    ui.match_white.return_value = bad != 'label'
    assert mole._round_hud(ui, spec) == (bad is None)
    if bad is None:
        ui.match_white.assert_called_once_with(MG_MOLE_GOAL, threshold=190, similarity=.86)
    ui.field_attack.assert_not_called()
    ui.device.click.assert_not_called()


def _playback(monkeypatch, scores, sights=None):
    """A round of frames: `scores` per frame (None: the HUD is gone), the mole reading per frame."""
    ui, spec = _session(monkeypatch)
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    ui.device.stuck_record_clear = Mock()
    ui.joystick = SimpleNamespace(camera_turn=Mock())
    ui._mg_settle = Mock()
    ui.field_attack = Mock()
    ui.nav_walk = lambda plane: None
    ui.is_field_locked_on = ui.is_mounted = ui.is_flying = lambda: False
    ui._mg_claim_all_rewards = Mock(return_value=DONE)
    ui._mg_is_challenge_hud = lambda: False
    ui.appear = lambda a: a in (MG_MOLE_GOAL, MG_MOLE_TIMER) and ui.score is not None
    hole = spec.object_world_pos(spec.objects_by_tag('hole')[0])
    fix = SimpleNamespace(position=(hole[0], hole[1] - 4.), rotation=0., camera=0., similarity=.95, inlier=.75)
    ui.minimap.update = lambda *a, **k: fix
    clock = SimpleNamespace(now=0.)
    monkeypatch.setattr(mole, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    sights = [(hole, (600, 380), 576)] * len(scores) if sights is None else sights

    def frames(**kw):
        for i, score in enumerate(scores):
            ui.score = score
            ui.sight = sights[i]
            clock.now = 1. + i * .45
            yield None

    ui.loop = frames
    monkeypatch.setattr(mole.OCR_MOLE_GOAL, 'ocr_single_line', lambda _: (ui.score, 10 - ui.score, 10))
    monkeypatch.setattr(mole, 'visible_moles', lambda *a: [] if ui.sight is None else [
        (math.dist(fix.position, ui.sight[0][:2]), *ui.sight)])
    monkeypatch.setattr(mole, 'run_and_strike', Mock())
    monkeypatch.setattr(mole, 'strike_tap', Mock())
    ui.field_tap = Mock()
    # The look after the run sees the question still there
    ui.device.screenshot = lambda: ui.device.image
    monkeypatch.setattr(mole, 'question_left', lambda *a: True)
    monkeypatch.setattr(mole, 'run_pulse', Mock())
    return ui, spec, [hole], fix


def test_strike_on_the_first_reading_and_again_after_a_miss(monkeypatch):
    """12055 10:05: a 2.6 m mole showed for 2.1 s, a strike after a second reading left 1.5 s in and met MISS."""
    ui, spec, holes, fix = _playback(monkeypatch, [0] * 14)
    assert mole._play(ui, spec, holes) == FAILED
    # A strike on frame 0, 0.8 s for its point (frame 1), the next one on frame 2 and so on
    assert mole.run_and_strike.call_count == 7
    _, heading, dist = mole.run_and_strike.call_args.args
    # Aimed by the mole's column on the screen (576), not by the cone and the catalogue (3 deg)
    assert dist == pytest.approx(4.) and heading == pytest.approx(mole.screen_angle(576, 4.)) and heading < -3.
    ui.field_attack.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()


def test_the_run_stops_for_a_look_and_taps_only_on_a_question_still_there(monkeypatch):
    ui, spec, holes, fix = _playback(monkeypatch, [0] * 4)
    verdicts = iter([False, None, True])
    monkeypatch.setattr(mole, 'question_left', lambda *a: next(verdicts))
    assert mole._play(ui, spec, holes) == FAILED
    # Frame 0 runs and finds it gone, no tap; frame 1 cannot tell and taps; its 0.8 s wait takes frame 2
    assert mole.run_and_strike.call_count == 3
    assert all(c.kwargs == {'taps': 0, 'stop': mole.STOP_SHORT} for c in mole.run_and_strike.call_args_list)
    assert mole.strike_tap.call_count == 2
    # Each tap faces the hole from where the run ended: due north with the cone at 0 is 3 deg on the joystick
    _, facing = mole.strike_tap.call_args.args
    assert facing == pytest.approx(-mole.GotoController.CONE_OFFSET)


def test_reach_is_learnt_from_the_round_strikes():
    reach = mole._Reach()
    assert reach.stop == mole.STOP_SHORT
    # A whip lead scored from 3 m at the tap: the next runs stop up to 2 m short
    assert reach.hit(1.6) and reach.stop == pytest.approx(1.4)
    assert reach.hit(3.) and reach.stop == mole.STOP_MAX
    assert not reach.hit(1.)
    # Misses on a question still seen bring it closer two by two; unseen ones (late) say nothing
    assert not reach.miss(1.9, False) and not reach.miss(None, True)
    assert not reach.miss(1.9, True) and reach.miss(1.9, True) and reach.stop == pytest.approx(1.6)
    for _ in range(10):
        reach.miss(.5, True)
    assert reach.stop == reach.LEAST


def test_a_strike_scored_from_farther_lets_the_next_runs_stop_shorter(monkeypatch):
    ui, spec, holes, fix = _playback(monkeypatch, [0, 0, 1, 1, 1, 1])
    ui.minimap.update = lambda *a, **k: fix
    assert mole._play(ui, spec, holes) == FAILED
    # The look before the first tap stood 4 m from the hole, the score moved: the next run stops 2 m short
    stops = [c.kwargs['stop'] for c in mole.run_and_strike.call_args_list]
    assert stops[0] == mole.STOP_SHORT and stops[-1] == mole.STOP_MAX


def test_a_lead_that_scores_from_farther_runs_at_farther_moles(monkeypatch):
    ui, spec, holes, fix = _playback(monkeypatch, [0, 0, 1, 1, 1, 1])
    catalogue = [spec.object_world_pos(o) for o in spec.objects_by_tag('hole')]
    far = (mole_stance.REACH + 1., catalogue[1], (700, 300), 680)
    near = (4., holes[0], (600, 380), 576)
    readings = iter([[near], [far], [far], [far]])
    monkeypatch.setattr(mole, 'visible_moles', lambda *a: next(readings, []))
    assert mole._play(ui, spec, catalogue) == FAILED
    # The first strike scored from 4 m at the look: runs stop 2 m short, a mole 7.3 m off is in reach
    dists = [c.args[2] for c in mole.run_and_strike.call_args_list]
    assert dists[0] == 4. and dists[-1] == mole_stance.REACH + 1.


def test_every_hole_competes_for_a_question_before_reach_is_applied(monkeypatch):
    ui, spec, holes, fix = _playback(monkeypatch, [0] * 2, [None] * 2)
    catalogue = [spec.object_world_pos(o) for o in spec.objects_by_tag('hole')]
    seen = []
    monkeypatch.setattr(mole, 'visible_moles', lambda image, here, camera, holes, floor: seen.append(holes) or [])
    assert mole._play(ui, spec, catalogue) == FAILED
    assert seen and all(h == catalogue for h in seen)
    assert max(math.dist(fix.position, h[:2]) for h in catalogue) > mole_stance.REACH


def test_cone_median_steadies_a_flipping_reading():
    cone = mole._Cone()
    # PL20505: 44 deg, with a third of the readings at 29-30 deg
    assert cone.update(44.) == 44.
    assert cone.update(30.) in (30., 44.)
    assert cone.update(44.) == 44.
    assert cone.update(29.) == 44. and cone.update(43.) == 43.
    cone.reset()
    assert cone.update(359.) == 359. and cone.update(1.) == 1. and cone.update(0.) == 0.


def test_strike_the_nearest_mole_in_reach(monkeypatch):
    ui, spec, holes, fix = _playback(monkeypatch, [0] * 2, [None] * 2)
    catalogue = [spec.object_world_pos(o) for o in spec.objects_by_tag('hole')]
    far = [(mole_stance.REACH + .5, catalogue[1], (700, 300), 680)]
    near = [(3., catalogue[2], (800, 390), 776), (5., catalogue[3], (500, 360), 476)]
    readings = iter([far, far + near])
    monkeypatch.setattr(mole, 'visible_moles', lambda *a: next(readings))
    assert mole._play(ui, spec, catalogue) == FAILED
    # The one beyond reach is never run at, the nearer of the other two is
    mole.run_and_strike.assert_called_once()
    _, heading, dist = mole.run_and_strike.call_args.args
    assert dist == 3. and heading == pytest.approx(mole.screen_angle(776, 3.))


@pytest.mark.parametrize('last, result, strikes', [(3, FAILED, 5), (29, SKIP, 1)])
def test_a_lock_right_after_our_strike_is_waited_out(monkeypatch, last, result, strikes):
    ui, spec, holes, fix = _playback(monkeypatch, [0] * 12 if last == 3 else [0] * 30)
    # A lock from frame 1, after the strike on frame 0: gone 1.35 s later, or still there after 2.7 s
    frame = iter(range(100))
    ui.is_field_locked_on = lambda: 1 <= ui.i <= last

    original = ui.loop

    def loop(**kw):
        for _ in original(**kw):
            ui.i = next(frame)
            yield None

    ui.loop = loop
    monkeypatch.setattr(mole, '_reticle_idle', lambda image: False)
    assert mole._play(ui, spec, holes) == result
    assert mole.run_and_strike.call_count == strikes


def test_score_moves_on_two_equal_readings_also_down_after_a_decoy(monkeypatch):
    # 3 -> 1 (a decoy took two points), then 1 -> 2 after the next strike
    scores = [3, 3, 3, 1, 1, 1, 1, 2, 2, 2]
    ui, spec, holes, _ = _playback(monkeypatch, scores, [None] * len(scores))
    seen = []
    monkeypatch.setattr(mole.logger, 'info', lambda text: seen.append(text))
    assert mole._play(ui, spec, holes) == FAILED
    mole.run_and_strike.assert_not_called()
    assert [t for t in seen if 'score' in t] == [
        'T24 pl=12055: score 0 -> 3/10', 'T24 pl=12055: score 3 -> 1/10', 'T24 pl=12055: score 1 -> 2/10']


@pytest.mark.usefixtures('slow_looks')
def test_full_score_must_be_confirmed_and_gold_reward_claimed(monkeypatch):
    ui, spec, holes, _ = _playback(monkeypatch, [9, 9, 9, 10, 10, 10, None, None], [None] * 8)
    ui._mg_claim_all_rewards.return_value = FAILED
    assert mole._play(ui, spec, holes) == FAILED
    ui._mg_claim_all_rewards.assert_called_once_with(spec, require_chest=True)
    mole.run_and_strike.assert_not_called()


def test_one_reading_of_ten_is_no_success(monkeypatch):
    ui, spec, holes, _ = _playback(monkeypatch, [9, 9, 10, None, None], [None] * 5)
    assert mole._play(ui, spec, holes) == FAILED
    ui._mg_claim_all_rewards.assert_not_called()


@pytest.mark.parametrize('bad', ['special', 'plate', 'enemy', 'lock', 'flying', 'dialog', 'lost'])
def test_midgame_guards_prevent_a_strike(monkeypatch, bad):
    ui, spec, holes, fix = _playback(monkeypatch, [0, 0, 0])
    if bad == 'special':
        ui.field_special_kibo = lambda: ('shiny',)
    elif bad == 'plate':
        ui.field_kibo_plates = lambda: [object()]
        monkeypatch.setattr(mole, '_plates_near', lambda image: [object()])
    elif bad == 'enemy':
        monkeypatch.setattr(mole, 'enemy_bars', lambda _: [object()])
    elif bad == 'lock':
        ui.is_field_locked_on = lambda: True
    elif bad == 'flying':
        ui.is_flying = lambda: True
    elif bad == 'lost':
        fix.similarity = .5
    else:
        ui.appear = lambda asset: asset == POPUP_CONFIRM
    assert mole._play(ui, spec, holes) != DONE
    mole.run_and_strike.assert_not_called()
    mole.run_pulse.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()


@pytest.mark.parametrize('last, result, strikes', [(3, FAILED, 3), (8, SKIP, 0)])
def test_a_passing_plate_holds_inputs_a_staying_one_ends_the_round(monkeypatch, last, result, strikes):
    """PL12055 01:53: a firefly read as a kibo plate for about a second."""
    ui, spec, holes, fix = _playback(monkeypatch, [0] * 10)
    frame = iter(range(100))
    monkeypatch.setattr(mole, '_plates_near', lambda image: [object()] if ui.i <= last else [])

    original = ui.loop

    def loop(**kw):
        for _ in original(**kw):
            ui.i = next(frame)
            yield None

    ui.loop = loop
    assert mole._play(ui, spec, holes) == result
    assert mole.run_and_strike.call_count == strikes
    mole.run_pulse.assert_not_called()


@pytest.mark.parametrize('last, result, strikes', [(3, FAILED, 3), (8, SKIP, 0)])
def test_a_passing_enemy_bar_holds_inputs_a_staying_one_ends_the_round(monkeypatch, last, result, strikes):
    """12055 16:11: one enemy, mount or flight reading two seconds after a strike ended a running round."""
    ui, spec, holes, fix = _playback(monkeypatch, [0] * 10)
    frame = iter(range(100))
    monkeypatch.setattr(mole, 'enemy_bars', lambda _: [object()] if ui.i <= last else [])

    original = ui.loop

    def loop(**kw):
        for _ in original(**kw):
            ui.i = next(frame)
            yield None

    ui.loop = loop
    assert mole._play(ui, spec, holes) == result
    assert mole.run_and_strike.call_count == strikes


def test_an_unread_counter_keeps_the_score_and_the_strikes(monkeypatch):
    """PL12056 22:13: the counter read (0, 0, 0) for 35 s and the round stopped looking for moles."""
    ui, spec, holes, _ = _playback(monkeypatch, [0] * 3)
    monkeypatch.setattr(mole.OCR_MOLE_GOAL, 'ocr_single_line', lambda _: (0, 0, 0))
    assert mole._play(ui, spec, holes) == FAILED
    assert mole.run_and_strike.call_count == 2
    ui._mg_claim_all_rewards.assert_not_called()


@pytest.mark.parametrize('last, result, strikes', [(1, FAILED, 4), (30, SKIP, 0)])
def test_a_passing_lock_reading_holds_a_staying_one_ends_the_round(monkeypatch, last, result, strikes):
    """20016 07:07: the golden quest marker drifted over the lock button for one frame. 20015 11:41: a lock that
    stays is let go with the lock button twice before it ends the round."""
    ui, spec, holes, fix = _playback(monkeypatch, [0] * 10 if last == 1 else [0] * 30)
    frame = iter(range(100))
    ui.is_field_locked_on = lambda: ui.i <= last

    original = ui.loop

    def loop(**kw):
        for _ in original(**kw):
            ui.i = next(frame)
            yield None

    ui.loop = loop
    monkeypatch.setattr(mole, '_reticle_idle', lambda image: False)
    assert mole._play(ui, spec, holes) == result
    assert mole.run_and_strike.call_count == strikes
    if result == SKIP:
        assert [c.args for c in ui.field_tap.call_args_list] == [(mole.FIGHT_LOCKON,)] * 2


def test_a_released_lock_lets_the_round_go_on(monkeypatch):
    ui, spec, holes, fix = _playback(monkeypatch, [0] * 12)
    ui.is_field_locked_on = lambda: not ui.field_tap.called
    monkeypatch.setattr(mole, '_reticle_idle', lambda image: False)
    assert mole._play(ui, spec, holes) == FAILED
    ui.field_tap.assert_called_once_with(mole.FIGHT_LOCKON)
    assert mole.run_and_strike.call_count > 0


def test_hold_walks_to_the_stance_then_turns_the_camera(monkeypatch):
    ui, spec, holes, fix = _playback(monkeypatch, [0] * 7, [None] * 7)
    stance = mole_stance.Stance(point=(fix.position[0] + 3., fix.position[1]), camera=40., floor=0., watched=())
    assert mole._play(ui, spec, holes, stance) == FAILED
    # Never at the stance: a run on every frame (the 0.35 s coast is over by the next) up to the six of one
    # approach, never a camera drag
    assert mole.run_pulse.call_count == mole._Hold.STEPS == 6
    _, heading, gap = mole.run_pulse.call_args.args
    assert gap == pytest.approx(3.) and heading == pytest.approx(93.)
    ui.joystick.camera_turn.assert_not_called()
    mole.run_pulse.reset_mock()
    stance = mole_stance.Stance(point=fix.position, camera=40., floor=0., watched=())
    ui, spec, holes, fix = _playback(monkeypatch, [0] * 5, [None] * 5)
    # Each drag is left 0.6 s to settle (the next frame, at 20 deg, is mid-turn)
    turned = iter([0., 20., 28., 28., 39.])
    ui.minimap.update = lambda *a, **k: SimpleNamespace(**{**vars(fix), 'camera': next(turned)})
    assert mole._play(ui, spec, holes, stance) == FAILED
    mole.run_pulse.assert_not_called()
    # 40 deg, then the 12 deg left at the measured gain 28 / 40
    first, second = (c.args[0] for c in ui.joystick.camera_turn.call_args_list)
    assert first == pytest.approx(40.) and second == pytest.approx(12. / (28. / 40.), abs=.01)


def test_hold_keeps_the_camera_when_the_walks_end_just_off_the_stance(monkeypatch):
    """20015 09:13: six walks ended 0.53 m off, the camera never turned to the stance's 116 deg from 282."""
    ui, spec, holes, fix = _playback(monkeypatch, [0] * 8, [None] * 8)
    stance = mole_stance.Stance(point=(fix.position[0] + .53, fix.position[1]), camera=116., floor=0., watched=())
    assert mole._play(ui, spec, holes, stance) == FAILED
    assert mole.run_pulse.call_count == mole._Hold.STEPS
    ui.joystick.camera_turn.assert_called()
    # 116 deg to turn: the largest drag first
    assert ui.joystick.camera_turn.call_args_list[0].args[0] == pytest.approx(63.)


def test_a_mole_in_reach_comes_before_the_stance_walk(monkeypatch):
    ui, spec, holes, fix = _playback(monkeypatch, [0])
    stance = mole_stance.Stance(point=(fix.position[0] + 3., fix.position[1]), camera=0., floor=0., watched=())
    assert mole._play(ui, spec, holes, stance) == FAILED
    mole.run_and_strike.assert_called_once()
    mole.run_pulse.assert_not_called()


@pytest.mark.parametrize('second, clears', [
    ('00:59:10', 1), ('00：59：83', 1), ('01:03:10', 0), ('01:07:10', 0),
    ('00:15:05', 0), ('00:00:00', 0), ('00:69:21', 0), ('01:59:10', 0), ('0/10', 0),
])
def test_12055_only_real_clock_progress_extends_wait(monkeypatch, second, clears):
    ui, spec, holes, _ = _playback(monkeypatch, [])
    fake_clock = SimpleNamespace(now=0.)
    monkeypatch.setattr(mole, 'time', SimpleNamespace(monotonic=lambda: fake_clock.now))
    monkeypatch.setattr(mole, 'visible_moles', lambda *a: [])
    monkeypatch.setattr(mole.OCR_MOLE_CLOCK, 'ocr_single_line', Mock(side_effect=['01:03:10', second]))

    def frames(**kw):
        ui.score = 0
        for fake_clock.now in (4., 8.):
            yield None

    ui.loop = frames
    assert mole._play(ui, spec, holes) == FAILED
    assert ui.device.stuck_record_clear.call_count == clears
    ui.field_attack.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()


@pytest.mark.parametrize('bad', ['title', 'door', 'one_frame', 'other_height', 'dialog', None])
def test_t24_failed_result_only_exits_a_recognised_panel(monkeypatch, bad):
    ui, spec, holes, _ = _playback(monkeypatch, [None] if bad == 'one_frame' else [None] * 3)
    if bad == 'dialog':
        ui.appear = lambda a: a == POPUP_CONFIRM
    image = ui.device.image
    if bad != 'title':
        y = 185 if bad == 'other_height' else 241
        image[y:y+22, 557:720] = get_button(mole.MG_LINK_RESULT_HEADER).templates[0].image
    if bad != 'door':
        image[590:646, 362:408] = get_button(mole.MG_CLOUD_RESULT_EXIT).templates[0].image
    assert mole._play(ui, spec, holes) == FAILED
    if bad is None:
        ui.device.click.assert_called_once()
        assert tuple(ui.device.click.call_args.args[0].button) == (424, 605, 539, 631)
    else:
        ui.device.click.assert_not_called()
    ui.field_attack.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()


def _complete(stars):
    """The finished round panel of 12055 09:15: COMPLETE!!, the exit door, `stars` gold stars."""
    image = np.full((720, 1280, 3), 60, np.uint8)
    image[228:298, 330:630] = get_button(mole.MG_MOLE_COMPLETE).templates[0].image
    image[555:611, 363:409] = get_button(mole.MG_MOLE_RESULT_EXIT).templates[0].image
    for x, y in mole._STARS[:stars]:
        image[y - 16:y + 16, x - 16:x + 16] = (250, 215, 90)
    return image


@pytest.mark.parametrize('stars', [0, 1, 2, 3])
def test_complete_panel_counts_its_stars(stars):
    button, lit = mole._complete_exit(_complete(stars))
    assert lit == stars and button == (425, 570, 540, 596)
    # 12055 00:07: the translucent door matched .779 over the blurred field, the banner .97
    image = _complete(stars)
    image[555:611, 363:409] = 90
    assert mole._complete_exit(image) == ((425, 570, 540, 596), stars)
    assert mole._complete_exit(np.full((720, 1280, 3), 60, np.uint8)) is None


@pytest.mark.parametrize('stars, frames, gold', [(1, 2, False), (3, 2, True), (1, 1, None)])
@pytest.mark.usefixtures('slow_looks')
def test_complete_panel_exits_then_opens_the_earned_chests(monkeypatch, stars, frames, gold):
    """12055 09:15: 4/10 showed COMPLETE with one star for 60 s, nothing recognised it."""
    from tasks.explore.minigames import rewards

    ui, spec, holes, _ = _playback(monkeypatch, [])
    page = _complete(stars)
    screens = [page] * frames + ['world'] * 3

    def loop(**kw):
        for screen in screens[:]:
            screens.pop(0)
            ui.device.image = page if screen is page else np.zeros((720, 1280, 3), np.uint8)
            ui.screen = screen
            yield None

    ui.loop = loop
    ui.score = None
    ui.is_in_main = lambda: ui.screen == 'world'
    collect = Mock(return_value=DONE)
    monkeypatch.setattr(rewards, 'collect_result', collect)
    mole._play(ui, spec, holes)
    if gold is None:
        ui.device.click.assert_not_called()
        collect.assert_not_called()
    else:
        assert ui.device.click.call_args.args[0].name == 'T24_RESULT_EXIT'
        assert tuple(ui.device.click.call_args.args[0].button) == (425, 570, 540, 596)
        collect.assert_called_once_with(ui, spec, gold=gold)


def _sunlit():
    image = np.full((720, 1280, 3), (207, 165, 102), np.uint8)
    image[501:561, 801:861] = get_button(mole.MG_MOLE_UNLOCKED).templates[0].image
    return image


def test_t24_pl12055_sand_colour_behind_white_reticle_does_not_mask_a_real_lock():
    ui = WorldMinigames.__new__(WorldMinigames)
    ui.device = SimpleNamespace(image=_sunlit())
    assert not ui.is_field_locked_on()
    assert not mole._locked(ui)
    # A real selected target has a pronounced dark ring and gold interior.
    patch = ui.device.image[501:561, 801:861]
    patch[(24 ** 2 <= mole._R2) & (mole._R2 <= 28 ** 2)] = (55, 51, 42)
    assert ui.is_field_locked_on() and mole._locked(ui)
    # Bare ground, no button at all
    ui.device.image[:] = (207, 165, 102)
    assert not mole._locked(ui)


@pytest.mark.parametrize('riding', [False, True])
def test_yellow_ground_behind_the_saddle_is_no_ride(riding):
    """PL12056 19:14 and PL20015 22:47: 260-300 yellow pixels from the grass and sand behind the white saddle."""
    from tasks.map.control.state import MOUNT_AREA

    ui = WorldMinigames.__new__(WorldMinigames)
    image = np.full((720, 1280, 3), (235, 195, 110), np.uint8)
    x1, y1, x2, y2 = MOUNT_AREA
    image[y1 + 12:y2 - 12, x1 + 12:x2 - 12] = (240, 200, 90) if riding else (245, 245, 245)
    ui.device = SimpleNamespace(image=image, stuck_record_add=lambda *a: None)
    assert ui.is_mounted() == riding
    assert mole._riding(ui) == riding


@pytest.mark.parametrize('ground, rim', [((140, 130, 77), 14), ((205, 175, 100), 7)])
def test_white_reticle_on_yellow_grass_is_idle(ground, rim):
    """PL12056 19:14 grass and PL20505 07:25 wheat behind the idle button."""
    ui = WorldMinigames.__new__(WorldMinigames)
    image = np.full((720, 1280, 3), ground, np.uint8)
    template = get_button(mole.MG_MOLE_UNLOCKED).templates[0].image
    patch = image[501:561, 801:861]
    patch[mole._RIM] = np.clip(patch[mole._RIM].astype(int) + rim, 0, 255)
    patch[mole._arrow_mask()] = template[mole._arrow_mask()]
    ui.device = SimpleNamespace(image=image)
    assert not ui.is_field_locked_on()
    assert not mole._locked(ui)
    assert mole._reticle_idle(image)
    # Without its white arrow heads it is not the idle button
    patch[mole._arrow_mask()] = (210, 170, 60)
    assert not mole._reticle_idle(image)


@pytest.mark.parametrize('bad', ['single', 'special', 'plate', 'combat', 'unstable', None])
def test_t24_104024_face_the_field_before_reading_after_two_fixes(monkeypatch, bad):
    ui, spec = _session(monkeypatch)
    ui.joystick = SimpleNamespace(camera_turn=Mock())
    ui._mg_settle = Mock()
    holes = [spec.object_world_pos(o) for o in spec.objects_by_tag('hole')]
    yaw = iter([308., 274.] if bad == 'unstable' else [308., 307.])
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=(-214.98, -574.96), camera=next(yaw), similarity=.99, inlier=.8)
    ui.loop = lambda **kw: range(1 if bad == 'single' else 2)
    if bad == 'special':
        ui.field_special_kibo = lambda: ('shiny',)
    if bad == 'plate':
        ui.field_kibo_plates = Mock(side_effect=[[], [object()]])
    if bad == 'combat':
        ui.is_field_combat = lambda: True
    result = mole._face_field(ui, spec.pos, holes)
    if bad:
        assert result in (FAILED, SKIP)
        ui.joystick.camera_turn.assert_not_called()
    else:
        assert result is None
        ui.joystick.camera_turn.assert_called_once()
        # 60 degrees off
        assert ui.joystick.camera_turn.call_args.args[0] == pytest.approx(60., abs=1.)
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('duration', [1, 3, 5])
def test_t24_plate_at_countdown_blocks_inputs_then_requires_two_fresh_hud_frames(monkeypatch, duration):
    ui, spec = _session(monkeypatch)
    ui.i = 0
    ui.appear = lambda a: a in (mole.MG_SUBMAP_CHALLENGE_CHECK, MG_MOLE_GOAL, MG_MOLE_TIMER)
    ui.field_kibo_plates = lambda: [object()] if ui.device.click.called and ui.i < duration else []

    def frames(**kw):
        for ui.i in range(5):
            yield None

    ui.loop = frames
    play = Mock(return_value=FAILED)
    monkeypatch.setattr(mole, '_play', play)
    assert mole.observe_mole(ui, spec) == (SKIP if duration == 5 else FAILED)
    ui.device.click.assert_called_once_with('sign')
    if duration == 5:
        play.assert_not_called()
    else:
        play.assert_called_once()
        assert ui.i == duration + 1
        # Read every 0.1 s during the round, back to the default after it
        assert [c.args for c in ui.device.screenshot_interval_set.call_args_list] == [(.1,), ()]


@pytest.mark.parametrize('rows_after_step', [True, False])
def test_no_reading_row_at_the_board_takes_one_step_towards_the_field(monkeypatch, rows_after_step):
    """12055 14:14: drop-landed 1.5 m east of the board, no interaction row."""
    ui, spec = _session(monkeypatch)
    sign = spec.object_world_pos(spec.objects_by_spawner(6040761)[0])
    ui.minimap = SimpleNamespace(update=lambda *a, **k: SimpleNamespace(
        position=(sign[0] + 1.2, sign[1] + 1.), camera=0., similarity=.96, inlier=.67))
    clock = SimpleNamespace(now=0.)
    monkeypatch.setattr(mole, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    pulse = Mock()
    monkeypatch.setattr(mole, 'run_pulse', pulse)

    def frames(**kw):
        for i in range(16):
            clock.now = i * .5
            yield None

    ui.loop = frames
    monkeypatch.setattr(runner, 'find_safe_interact_row', lambda *a, **kw: (
        ('阅读', 'sign') if rows_after_step and pulse.called else None))
    assert mole.observe_mole(ui, spec) == FAILED
    pulse.assert_called_once()
    _, heading, metres = pulse.call_args.args
    # To 1.2 m in front of the board towards the field: about 1.1 m west of where it landed
    assert metres == pytest.approx(1.06, abs=.05) and -85. < (heading + 180.) % 360. - 180. < -70.
    if rows_after_step:
        ui.device.click.assert_called_once_with('sign')
        ui._mg_diag.assert_not_called()
    else:
        ui.device.click.assert_not_called()
        ui._mg_diag.assert_called_once_with(spec, 'no_read')


@pytest.mark.parametrize('state', ['out', 'away', ''])
def test_follower_put_away_for_the_round_and_back_after(monkeypatch, state):
    """12056 00:11: the follower kibo hovered over the near holes and hid their question marks."""
    ui, spec = _session(monkeypatch)
    ui.follower_state = lambda: state
    played = Mock(return_value=FAILED)
    monkeypatch.setattr(mole, '_read_and_play', played)
    assert mole.observe_mole(ui, spec) == FAILED
    played.assert_called_once()
    if state == 'out':
        assert [c.args for c in ui.follower_set.call_args_list] == [(False,), (True,)]
    else:
        ui.follower_set.assert_not_called()


@pytest.mark.usefixtures('slow_looks')
def test_complete_panel_waits_for_its_stars_and_counts_the_score(monkeypatch):
    """20016 09:12: 6/8 read 0/3 stars, the stars had not lit yet."""
    from tasks.explore.minigames import rewards

    ui, spec, holes, _ = _playback(monkeypatch, [])
    page = _complete(0)
    clock = SimpleNamespace(now=0.)
    monkeypatch.setattr(mole, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    screens = ['game'] * 3 + ['panel'] * 10 + ['world'] * 3
    clicked = []

    def loop(**kw):
        for i, screen in enumerate(screens):
            clock.now = i * .45
            ui.score = 6 if screen == 'game' else None
            ui.device.image = page if screen == 'panel' else np.zeros((720, 1280, 3), np.uint8)
            ui.screen = screen
            yield None

    ui.loop = loop
    ui.score = 6
    ui.is_in_main = lambda: ui.screen == 'world'
    monkeypatch.setattr(mole, 'visible_moles', lambda *a: [])
    ui.device.click = Mock(side_effect=lambda b: clicked.append(clock.now))
    collect = Mock(return_value=DONE)
    monkeypatch.setattr(rewards, 'collect_result', collect)
    mole._play(ui, spec, holes)
    # The panel came at 1.35 s; no exit before 3 s of it, then 6/10 counts as two stars (tiers 3, 6)
    assert clicked and clicked[0] >= 1.35 + 3.
    collect.assert_called_once_with(ui, spec, gold=False)


def test_round_frames_search_plates_every_2_s_and_hold_the_fix_while_still(monkeypatch):
    """12056 18:42: frames 0.6-0.8 s apart; plates took 123 ms and the minimap 109 ms of each."""
    ui, spec, holes, fix = _playback(monkeypatch, [0] * 12, [None] * 12)
    searched, updates = [], []
    monkeypatch.setattr(mole, '_plates_near', lambda image: searched.append(1) or [])
    ui.minimap.update = lambda *a, **k: updates.append(1) or fix
    seen = []
    monkeypatch.setattr(mole.logger, 'info', lambda text: seen.append(text))
    assert mole._play(ui, spec, holes) == FAILED
    # 12 frames 0.45 s apart over 4.95 s, no input: plates at 0, 2.25 and 4.5 s, the fix at 0, 1.35, 2.7, 4.05 s
    assert len(searched) == 3
    assert len(updates) == 4
    assert any('12 frames read in median' in t and 'screenshots median' in t for t in seen)
    assert any('swings 0 hit, 0 missed, 0 decoy; 0 runs found the question gone' in t for t in seen)


def test_an_input_drops_the_held_fix(monkeypatch):
    ui, spec, holes, fix = _playback(monkeypatch, [0] * 4)
    updates = []
    ui.minimap.update = lambda *a, **k: updates.append(1) or fix
    assert mole._play(ui, spec, holes) == FAILED
    # A strike on frame 0 (its look reads the minimap too), the next frame reads it again; frame 2 holds it
    assert mole.run_and_strike.call_count == 2
    assert len(updates) >= 5


def test_a_round_keeps_the_best_score_of_its_stance():
    class _File:
        data = {}

        def load(self):
            return self.data

        def save(self, data):
            self.data = data

    record = _File()
    spec = minigame_spec(20015)
    planned = mole_stance.Stance(point=(476.73, 628.58), camera=116., floor=0., watched=())
    ui = SimpleNamespace(_mole_best=2)
    mole._remember_stance(ui, spec, record, planned)
    assert record.data == {'20015': {'476.7,628.6,116': 2}}
    # A lower round leaves the best; a decoy at the end does not lower it (the best is kept while playing)
    ui._mole_best = 1
    mole._remember_stance(ui, spec, record, planned)
    assert record.data == {'20015': {'476.7,628.6,116': 2}}


def test_side_faces_tell_the_lead_and_the_swap_comes_back(monkeypatch):
    """12-16: 兰香子 led with 末音 (slot 1) and 莉莉 (slot 3) at the side; 末音 leads the round, slot 2 after."""
    spec = minigame_spec(20505)
    ui = SimpleNamespace(device=SimpleNamespace(image=np.zeros((720, 1280, 3), np.uint8)),
                         team_side_slots=lambda: [1, 3], team_active_slot=lambda sides: 2,
                         team_active_set=Mock(return_value=True), is_in_main=lambda: True)
    monkeypatch.setattr(mole, '_side_members', lambda image, roster: ['末音', None])
    monkeypatch.setattr(mole, '_round_hud', lambda ui, spec: False)
    assert mole._lead_swap(ui, spec) == 2
    ui.team_active_set.assert_called_once_with(1)
    mole._lead_back(ui, spec, 2)
    assert ui.team_active_set.call_args.args == (2,)
    # 末音 not at the side (it leads, or is not in the squad): nothing swapped, nothing to restore
    ui.team_active_set.reset_mock()
    monkeypatch.setattr(mole, '_side_members', lambda image, roster: ['兰香子', None])
    assert mole._lead_swap(ui, spec) is None
    mole._lead_back(ui, spec, None)
    ui.team_active_set.assert_not_called()

