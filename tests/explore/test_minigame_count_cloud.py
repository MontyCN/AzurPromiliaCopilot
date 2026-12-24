"""T41 must not tap scenery on a dialogue page or on a false numeric score."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, call

import cv2
import numpy as np
import pytest

from assets.base.popup.asset import POPUP_CONFIRM
from assets.explore.asset import MG_DRAWER_GOLD, MG_DRAWER_SILVER, MG_DRAWER_START
from assets.story.asset import STORY_HIDE, STORY_SKIP
from module.base.button import get_button
from tasks.explore.minigames import count_cloud, runner, solvers_extra
from tasks.explore.minigames.count_cloud import Cloud, CloudTracker, cloud_targets
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.runner import WorldMinigames
from tasks.map.world.world import DONE, FAILED
from tasks.story.story import STORY_SCENE_LINE


def _session(monkeypatch, scenes):
    ui = WorldMinigames.__new__(WorldMinigames)
    ui.device = SimpleNamespace(click=Mock(), image=np.full((720, 1280, 3), 255, np.uint8),
                                stuck_record_clear=Mock(), screenshot_interval_set=Mock())
    ui._mg_dismount = Mock()
    ui._mg_move_to = Mock(return_value=True)
    ui._mg_face_nearby = Mock()
    ui.click_interval = Mock(return_value=True)
    ui.handle_guide_card = Mock(return_value=False)
    ui._mg_diag = Mock()
    ui.page = ''
    pages = iter(['world', 'world', *scenes])

    def loop(**kw):
        for scene in pages:
            ui.page = scene
            yield None

    ui.loop = loop
    ui.is_in_main = lambda: ui.page == 'world'

    def visible(asset):
        if ui.page in ('drawer', 'incomplete'):
            return asset == MG_DRAWER_GOLD or (ui.page == 'drawer' and asset == MG_DRAWER_SILVER)
        if ui.page == 'confirm':
            return asset == POPUP_CONFIRM
        return ui.page not in ('world', 'view') and asset in (STORY_HIDE, STORY_SKIP)

    ui.appear = visible
    ui.appear_then_click = Mock(return_value=True)
    monkeypatch.setattr(runner, 'find_safe_interact_row', lambda *a, **k: ('数浮云', 'trigger'))
    monkeypatch.setattr(count_cloud.OCR_CLOUD_LINE, 'detect_and_ocr', lambda _: [SimpleNamespace(ocr_text=ui.page)])
    return ui


def test_t41_20403_900028_enters_only_after_the_help_branch(monkeypatch):
    lines = ['呱呱,你怎么了?', '呱呱的头好晕呱…', '浮云们和其他奇波混在一起了呱，呱呱数来数去，总是数不清楚呱。',
             '你可以帮呱呱数一下吗，现在田里究竟有几只浮云呱？', '谢谢你呱！']
    ui = _session(monkeypatch, [s for s in lines for _ in range(2)] + ['drawer'])
    replies = [SimpleNamespace(ocr_text='抱歉，我还有点事…', button='leave'),
               SimpleNamespace(ocr_text='帮助呱呱。', button='help')]
    monkeypatch.setattr(count_cloud.OCR_CLOUD_CHOICES, 'detect_and_ocr', lambda _: replies)
    assert count_cloud.start_cloud_challenge(ui, minigame_spec(20403))
    ui.device.click.assert_called_once_with('trigger')
    assert [c.args[0] for c in ui.click_interval.call_args_list] == [STORY_SCENE_LINE] * 3 + ['help', STORY_SCENE_LINE]
    ui.appear_then_click.assert_called_once_with(MG_DRAWER_START, interval=2.)


def test_t41_20403_second_line_after_a_separate_speaker_name(monkeypatch):
    ui = _session(monkeypatch, ['dialogue'] * 2)
    rows = [SimpleNamespace(ocr_text='呱呱'), SimpleNamespace(ocr_text='呱呱的头好晕呱...')]
    monkeypatch.setattr(count_cloud.OCR_CLOUD_LINE, 'detect_and_ocr', lambda _: rows)
    assert not count_cloud.start_cloud_challenge(ui, minigame_spec(20403))
    ui.click_interval.assert_called_once_with(STORY_SCENE_LINE, interval=1.5)


@pytest.mark.parametrize('accepted,divider,box,ok', [
    (False, '一册', (646, 547, 682, 576), True),
    (False, '财', (656, 551, 683, 573), True),
    (True, '一咖', (651, 550, 683, 574), True),
    (True, '一', (640, 544, 681, 572), True),
    (False, '一册', (646, 573, 682, 596), False),
    (True, '一', (440, 544, 481, 572), False),
    (True, '未知行', (640, 544, 681, 572), False),
])
def test_t41_20403_confirm_only_full_reply_under_the_divider(monkeypatch, accepted, divider, box, ok):
    from module.ocr.ocr import BoxedResult

    ui = _session(monkeypatch, [])
    body = '谢谢你呱!' if accepted else '呱呱的头好晕呱...'
    rows = [BoxedResult((609, 509, 672, 548), '呱呱', .98), BoxedResult(box, divider, .72),
            BoxedResult((556, 567, 723, 598), body, .97)]
    monkeypatch.setattr(count_cloud.OCR_CLOUD_LINE, 'detect_and_ocr', lambda _: rows)
    assert bool(count_cloud._conversation(ui, accepted)) == ok
    assert count_cloud._conversation(ui, not accepted) is None
    rows[-1].ocr_text = '这是一句未知的对白'
    assert count_cloud._conversation(ui, accepted) is None


@pytest.mark.parametrize('pl', [20404, 20405, 20406])
def test_t41_other_boards_need_no_guagua_dialogue(monkeypatch, pl):
    ui = _session(monkeypatch, ['drawer'])
    assert count_cloud.start_cloud_challenge(ui, minigame_spec(pl))
    ui.click_interval.assert_not_called()
    assert ui._mg_move_to.call_args.args[1] == minigame_spec(pl).pos


@pytest.mark.parametrize('page', ['confirm', 'incomplete', '随便一段对白。', '呱呱,你怎么了?'])
def test_t41_unknown_dialogue_or_incomplete_medals_never_confirm(monkeypatch, page):
    ui = _session(monkeypatch, [page])
    assert not count_cloud.start_cloud_challenge(ui, minigame_spec(20403))
    ui.click_interval.assert_not_called()
    ui.appear_then_click.assert_not_called()


@pytest.mark.parametrize('pl', [20405, 20406])
@pytest.mark.parametrize('ticks,scenes,allowed', [
    ((328, 360), ['incomplete', 'incomplete'], True),
    ((330, 362), ['incomplete', 'incomplete'], True),
    ((328, 360), ['incomplete'], False),
    ((328, 360), ['incomplete', 'world', 'incomplete'], False),
    ((328, 360), ['incomplete', 'confirm', 'incomplete'], False),
    ((357, 389), ['incomplete', 'incomplete'], False),
    ((296, 328, 360), ['incomplete', 'incomplete'], False),
    ((360,), ['incomplete', 'incomplete'], False),
])
def test_t41_silver_tick_requires_two_lower_rewards_on_consecutive_frames(monkeypatch, pl, ticks, scenes, allowed):
    ui = _session(monkeypatch, scenes)
    original = ui.appear
    ui.appear = lambda a: original(a) or (a == MG_DRAWER_START and ui.page == 'incomplete')
    tick = get_button(count_cloud.MG_DRAWER_CHECKED).templates[0].image
    for y in ticks:
        ui.device.image[y:y+16, 835:851] = tick
    assert count_cloud.start_cloud_challenge(ui, minigame_spec(pl)) is allowed
    assert ui.appear_then_click.call_count == int(allowed)
    ui.device.click.assert_called_once_with('trigger')


def test_t41_never_clicks_a_generic_prompt_or_unrelated_help(monkeypatch):
    ui = _session(monkeypatch, ['drawer'])
    monkeypatch.setattr(runner, 'find_safe_interact_row', lambda *a, **k: ('调查', 'unknown'))
    assert not count_cloud.start_cloud_challenge(ui, minigame_spec(20403))
    ui.device.click.assert_not_called()
    ui = _session(monkeypatch, ['帮我把嘟噜找回来。'] * 2)
    monkeypatch.setattr(count_cloud.OCR_CLOUD_CHOICES, 'detect_and_ocr', lambda _: [
        SimpleNamespace(ocr_text='帮助呱呱。', button='help')])
    assert not count_cloud.start_cloud_challenge(ui, minigame_spec(20403))
    ui.click_interval.assert_not_called()


def test_t41_white_blob_and_integer_cannot_trigger_clicks_or_rewards(monkeypatch):
    ui = _session(monkeypatch, ['drawer', 'view', 'view'])
    monkeypatch.setattr(solvers_extra.OCR_T41_SCORE, 'ocr_single_line', lambda _: '11')
    monkeypatch.setattr(solvers_extra, 'detect_t41_white_sheep_blobs', lambda _: [(600, 300, 240)])
    ui._mg_claim_all_rewards = Mock()
    assert ui.solve_t41_count_cloud(minigame_spec(20404)) == FAILED
    ui.device.click.assert_called_once_with('trigger')
    ui._mg_claim_all_rewards.assert_not_called()


def _pasture():
    return np.full((720, 1280, 3), (102, 111, 58), np.uint8)


def _stamp(frame, asset, center):
    tile = get_button(asset).templates[0].image
    h, w = tile.shape[:2]
    x, y = center[0] - w // 2, center[1] - h // 2
    frame[y:y+h, x:x+w] = tile


@pytest.mark.parametrize('feature', [
    count_cloud.MG_CLOUD_HORN, count_cloud.MG_CLOUD_MUZZLE, count_cloud.MG_CLOUD_PROFILE, None,
])
def test_t41_measured_wool_features_and_rear_view(feature):
    frame = _pasture()
    cv2.circle(frame, (570, 330), 40, (224, 206, 194), -1)
    if feature:
        _stamp(frame, feature, (570, 330))
    else:
        cv2.line(frame, (577, 352), (578, 368), (106, 92, 147), 5)
    hit, = cloud_targets(frame)
    assert abs(hit.x - 570) < 10 and abs(hit.y - 330) < 10


def test_t41_ignores_progress_mascot_white_kibo_and_scenery():
    frame = _pasture()
    for x, color in [(145, (218, 228, 223)), (412, (239, 230, 222)), (692, (215, 198, 180))]:
        cv2.circle(frame, (x, 405), 40, color, -1)
    cv2.line(frame, (150, 425), (153, 441), (110, 93, 141), 4)
    cv2.circle(frame, (390, 612), 35, (224, 206, 194), -1)
    _stamp(frame, count_cloud.MG_CLOUD_HORN, (390, 612))
    _stamp(frame, count_cloud.MG_CLOUD_MUZZLE, (1026, 70))
    assert not cloud_targets(frame)
    assert not cloud_targets(frame[::2, ::2])


def test_t41_pl20404_moonlight_still_requires_the_face_or_horn():
    frame = _pasture()
    cv2.circle(frame, (570, 330), 40, (176, 172, 182), -1)
    assert not cloud_targets(frame)
    _stamp(frame, count_cloud.MG_CLOUD_MUZZLE, (570, 330))
    cloud, = cloud_targets(frame)
    assert abs(cloud.x - 570) < 10 and abs(cloud.y - 330) < 10


@pytest.mark.parametrize('asset', [
    count_cloud.MG_CLOUD_OVERHEAD_LEFT, count_cloud.MG_CLOUD_OVERHEAD_RIGHT, count_cloud.MG_CLOUD_OVERHEAD_REAR,
    count_cloud.MG_CLOUD_OVERHEAD_TAIL, count_cloud.MG_CLOUD_OVERHEAD_BACK, count_cloud.MG_CLOUD_OVERHEAD_SIDE,
])
def test_t41_pl20405_flock_keeps_each_region_in_screen_space(asset):
    frame = _pasture()
    # A previous face search also has a local origin. It cannot change the coordinates
    # of the other flock members farther down the screen.
    cv2.circle(frame, (570, 245), 40, (224, 206, 194), -1)
    _stamp(frame, count_cloud.MG_CLOUD_MUZZLE, (570, 245))
    _stamp(frame, asset, (810, 375))
    _stamp(frame, asset, (290, 495))
    hits = cloud_targets(frame, overhead=True)
    for x, y in ((570, 245), (810, 375), (290, 495)):
        assert any(abs(h.x - x) < 8 and abs(h.y - y) < 8 for h in hits)


@pytest.mark.parametrize('asset', [
    count_cloud.MG_CLOUD_DISTANT_HORN, count_cloud.MG_CLOUD_DISTANT_SMALL, count_cloud.MG_CLOUD_DISTANT_PROFILE,
])
def test_t41_pl20406_distant_curls_need_a_dark_core_and_surrounding_wool(asset):
    frame = _pasture()
    cv2.circle(frame, (515, 333), 22, (162, 160, 169), -1)
    assert not cloud_targets(frame, distant=True)
    _stamp(frame, asset, (515, 333))
    hit, = cloud_targets(frame, distant=True)
    assert abs(hit.x - 515) < 6 and abs(hit.y - 333) < 6


def test_t41_already_counted_star_prevents_retargeting_after_occlusion():
    frame = _pasture()
    cloud = Cloud(1097, 262, 18, .87)
    # PL20406, frame 57. The star can sit beyond the wool's bounding box.
    cv2.circle(frame, (1134, 236), 6, (248, 179, 120), -1)
    assert count_cloud._already_counted(frame, cloud)
    tracker = CloudTracker()
    assert tracker.pick([Cloud(1085, 261, 20, .87)], 0., 32, image=frame) is None
    assert tracker.pick([cloud], .4, 32, image=frame) is None


@pytest.mark.parametrize('marked, attempts', [(False, 2), (True, 1)])
def test_t41_persistent_slow_target_allows_at_most_one_unmarked_retry(marked, attempts):
    frame = _pasture()
    tracker = CloudTracker()
    cloud = Cloud(728, 338, 21, .91)
    taps = []
    for i in range(24):
        if i >= 2 and marked:
            cv2.circle(frame, (747, 310), 6, (248, 179, 120), -1)
        if tracker.pick([cloud], i * .4, 32, image=frame):
            taps.append(i * .4)
    assert len(taps) == attempts
    if not marked:
        assert taps[1] - taps[0] >= 2.5


@pytest.mark.parametrize('pid, total, gold', [(20404, 5, 12), (20405, 3, 15), (20406, 5, 21)])
def test_t41_cloud_is_the_only_scoring_species_across_camera_routes(pid, total, gold):
    params = minigame_spec(pid).parsed_params()
    assert [params[f'kiboConfigId_{i}'] for i in (1, 2, 3)] == ['220377', '-1', '-1']
    assert len(params['waveTags'].split(';')) == total
    assert int(params['tier3']) == gold


def test_t41_pl20404_avoid_the_lamb_below_the_target_as_the_camera_moves():
    frame = _pasture()
    cloud = Cloud(945, 427, 18, .90)
    assert not count_cloud._crowded(frame, cloud, (968, 422))
    _stamp(frame, count_cloud.MG_CLOUD_DECOY, (940, 448))
    assert count_cloud._crowded(frame, cloud, (968, 422))
    tracker = CloudTracker()
    assert tracker.pick([Cloud(926, 429, 18, .91)], 0., 32, image=frame) is None
    assert tracker.pick([cloud], .4, 32, image=frame) is None


@pytest.mark.parametrize('value, expected', [
    ('02/16', 2), ('12 / 16', 12), ('16/16', 16), ('17/16', None), ('10/10', None), ('12', None), ('', None),
])
def test_t41_result_count_must_fit_the_total_and_the_board_goal(monkeypatch, value, expected):
    monkeypatch.setattr(count_cloud.OCR_CLOUD_RESULT, 'ocr_single_line', lambda _: value)
    assert count_cloud._result_count(_pasture(), 12) == expected


def test_t41_waits_for_a_second_sighting_and_limits_motion_compensation():
    tracker = CloudTracker()
    assert tracker.pick([Cloud(360, 310, 29, .88)], 0., 32) is None
    x, y = tracker.pick([Cloud(420, 310, 29, .82)], .5, 32)
    assert 420 < x <= 452 and y == 310
    assert tracker.pick([Cloud(480, 310, 29, .92)], 1., 32) is None
    assert tracker.pick([], 1.4, 32) is None
    assert tracker.pick([Cloud(574, 310, 29, .94)], 1.8, 32) is None


def test_t41_rejects_camera_cuts_and_weak_unconfirmed_marks():
    tracker = CloudTracker()
    for frame, x in enumerate((255, 430, 445, 455, 460)):
        assert tracker.pick([Cloud(x, 310, 20, .66)], frame * .2, 32) is None
    assert tracker.pick([Cloud(930, 310, 20, .95)], 1.2, 32) is None
    assert tracker.pick([Cloud(935, 310, 20, .92)], 3., 32) is None


def _dense_cloud(cloud):
    frame = _pasture()
    cv2.circle(frame, cloud[:2], 39, (187, 176, 191), -1)
    _stamp(frame, count_cloud.MG_CLOUD_MUZZLE, cloud[:2])
    return frame


@pytest.mark.parametrize('before,after,dt', [
    (Cloud(999, 398, 39, .77), Cloud(900, 395, 22, .96), .64),
    (Cloud(1063, 398, 13, .75), Cloud(897, 409, 16, .735), .96),
    (Cloud(854, 398, 16, .75), Cloud(778, 400, 16, .745), .41),
])
def test_pl20403_fast_leftward_match_requires_the_same_curl_in_both_patches(before, after, dt):
    # 10:34 camera rail. These real displacements exceeded the former
    # 96px or 165px/s gates, despite a clear, moving facial feature.
    tracker = CloudTracker(dense=True)
    assert tracker.pick([before], 0., 32, image=_dense_cloud(before)) is None
    x, y = tracker.pick([after], dt, 32, image=_dense_cloud(after))
    assert 20 <= after.x - x <= 32 and abs(after.y - y) <= 6
    assert tracker.tracks[0].attempts == 1
    ordinary = CloudTracker()
    assert ordinary.pick([before], 0., 32, image=_dense_cloud(before)) is None
    assert ordinary.pick([after], dt, 32, image=_dense_cloud(after)) is None


@pytest.mark.parametrize('before,after,dt', [
    (Cloud(987, 392, 29, .91), Cloud(1001, 332, 29, .73), .4),
    (Cloud(1008, 411, 17, .85), Cloud(1019, 355, 13, .75), .72),
    (Cloud(496, 432, 19, .79), Cloud(532, 427, 17, .80), .45),
    (Cloud(515, 407, 14, .79), Cloud(518, 380, 14, .87), .51),
])
def test_pl20403_does_not_link_two_different_rows_even_if_their_features_match(before, after, dt):
    tracker = CloudTracker(dense=True)
    assert tracker.pick([before], 0., 32, image=_dense_cloud(before)) is None
    assert tracker.pick([after], dt, 32, image=_dense_cloud(after)) is None


@pytest.mark.parametrize('bad', [
    'previous_star', 'star', 'previous_lamb', 'lamb', 'no_detail', 'wrong_patch', 'overlap',
    'too_fast', 'weak', 'unconfirmed', 'outside', 'cut',
])
def test_pl20403_fast_motion_cannot_bypass_other_cloud_guards(bad):
    tracker = CloudTracker(dense=True)
    before = Cloud(1063, 398, 13, .75)
    hit = Cloud(897, 409, 16, .735)
    if bad == 'outside':
        before, hit = Cloud(217, 398, 13, .75), Cloud(51, 409, 16, .735)
    if bad == 'weak':
        hit = hit._replace(confidence=.715)
    old, frame = _dense_cloud(before), _dense_cloud(hit)
    if bad == 'previous_star':
        cv2.circle(old, (before.x, before.y - 44), 6, (248, 179, 120), -1)
    if bad == 'star':
        cv2.circle(frame, (hit.x, hit.y - 44), 6, (248, 179, 120), -1)
    if bad == 'previous_lamb':
        _stamp(old, count_cloud.MG_CLOUD_DECOY, (before.x, before.y + 29))
    if bad == 'lamb':
        _stamp(frame, count_cloud.MG_CLOUD_DECOY, (hit.x, hit.y + 29))
    if bad == 'no_detail':
        frame[:] = 165
    if bad == 'wrong_patch':
        frame = _pasture()
        _stamp(frame, count_cloud.MG_CLOUD_HORN, hit[:2])
    hits = [hit]
    if bad == 'overlap':
        hits.append(Cloud(hit.x - 47, hit.y, 20, .86))
    assert tracker.pick([before], 0., 32, image=old) is None
    if bad == 'cut':
        tracker.last = None
    assert tracker.pick(hits, .55 if bad == 'too_fast' else .96, 32,
                        image=frame, observe_only=bad == 'unconfirmed') is None


@pytest.mark.parametrize('lang,board,dense', [('cn', 20403, True), ('jp', 20403, False), ('cn', 20404, False)])
def test_dense_rail_is_enabled_only_on_the_measured_board(monkeypatch, lang, board, dense):
    monkeypatch.setattr(count_cloud, 'game_lang', lambda: lang)
    tracker = Mock(wraps=CloudTracker)
    monkeypatch.setattr(count_cloud, 'CloudTracker', tracker)
    ui = _rail(monkeypatch, ['other'])
    count_cloud._count(ui, minigame_spec(board), 4, 11, 32)
    tracker.assert_called_once_with(dense=dense)


def test_pl20403_interrupted_observation_must_not_fall_back_to_geometry():
    tracker = CloudTracker(dense=True)
    hit = Cloud(520, 360, 22, .89)
    frame = _dense_cloud(hit)
    assert tracker.pick([hit], 1., 32, image=frame) is None
    assert tracker.pick([hit], 1.4, 32, image=frame[::2]) is None
    assert tracker.pick([hit], 1.8, 32, image=frame) is None


@pytest.mark.parametrize('case', ['gap', 'busy', 'slow', 'pause', 'other_wave', 'unread', 'jp', 'other_board'])
def test_third_wave_search_respects_earlier_taps_and_confirmation(monkeypatch, case):
    from tasks.explore.minigames import cloud_third

    frames = ['running', 'running', 'pause' if case == 'pause' else 'end']
    wave = '第2/4波' if case == 'other_wave' else '第3/4波'
    ui = _rail(monkeypatch, frames, score='' if case == 'unread' else '05', wave=wave)
    if case == 'jp':
        monkeypatch.setattr(count_cloud, 'game_lang', lambda: 'jp')
    early = (611, 310)
    late = (941, 463)
    third = Mock()

    def extra(image, hits, now, tap, observe_only, strikes):
        assert tap is None
        if case == 'slow':
            ui.now += .35
        return None if observe_only else late

    third.observe.side_effect = extra
    monkeypatch.setattr(cloud_third, 'ThirdWave', lambda: third)
    monkeypatch.setattr(count_cloud.CloudTracker, 'pick',
                        lambda *a, **k: early if case == 'busy' and not k['observe_only'] else None)
    spec = minigame_spec(20404 if case == 'other_board' else 20403)
    count_cloud._count(ui, spec, 4, 11, 32)
    if case == 'busy':
        third.note.assert_called_once_with(early)
    else:
        third.note.assert_not_called()
    if case == 'pause':
        third.reset.assert_called()
    if case in ('gap', 'busy', 'pause'):
        ui.device.click.assert_called_once()
        x, y = early if case == 'busy' else late
        assert ui.device.click.call_args.args[0].area == (x-3, y-3, x+3, y+3)
    else:
        ui.device.click.assert_not_called()


@pytest.mark.parametrize('bad', [
    'none', 'near', 'stale', 'marked', 'lamb', 'weak', 'vertical', 'unconfirmed', 'non_dense',
])
def test_20403_v_distant_curl_recovered_after_a_slow_read(bad):
    # 17:38:52 -> 17:38:54 on the camera's final sweep. First look
    # carried an OCR delay. Match the curl again before projecting.
    before = Cloud(905, 365, 13, .74)
    hit = Cloud(780, 368, 12, .83)
    if bad == 'weak':
        before = before._replace(confidence=.72)
    if bad == 'vertical':
        hit = hit._replace(y=395)
    a, b = _dense_cloud(before), _dense_cloud(hit)
    if bad == 'marked':
        cv2.circle(b, (hit.x, hit.y - 44), 6, (248, 179, 120), -1)
    if bad == 'lamb':
        _stamp(a, count_cloud.MG_CLOUD_DECOY, (before.x, before.y + 31))
    tracker = CloudTracker(dense=bad != 'non_dense')
    tracker.distant = bad != 'near'
    assert tracker.pick([before], 0., 32, image=a, observe_only=True) is None
    point = tracker.pick([hit], 1.56 if bad == 'stale' else 1.253, 32,
                         image=b, observe_only=bad == 'unconfirmed')
    if bad == 'none':
        assert point == (748, 368)
    else:
        assert point is None


@pytest.mark.parametrize('bad', [
    'none', 'cut', 'blank', 'wrong_motion', 'wrong_location', 'marked', 'lamb', 'two_missing',
    'other_cloud', 'low_confidence', 'near', 'unconfirmed',
])
def test_20403_v_single_missed_detection_requires_matching_visible_middle_curl(bad):
    tracker = CloudTracker(dense=True)
    tracker.distant = bad != 'near'
    before, mid, hit = Cloud(350, 426, 16, .766), Cloud(334, 445, 16, .75), Cloud(288, 421, 17, .7397)
    if bad == 'wrong_motion':
        mid = mid._replace(x=367)
    if bad == 'wrong_location':
        mid = mid._replace(y=481)
    if bad == 'low_confidence':
        hit = hit._replace(confidence=.71)
    a, b, d = _dense_cloud(before), _dense_cloud(mid), _dense_cloud(hit)
    if bad == 'blank':
        b[:] = 55
    if bad == 'marked':
        cv2.circle(b, (mid.x, mid.y - 35), 6, (248, 179, 120), -1)
    if bad == 'lamb':
        _stamp(b, count_cloud.MG_CLOUD_DECOY, (mid.x, mid.y - 31))
    assert tracker.pick([before], 0., 32, image=a) is None
    missing = [] if bad != 'other_cloud' else [Cloud(889, 353, 13, .88)]
    assert tracker.pick(missing, .56, 32, image=b) is None
    if bad == 'cut':
        tracker.last = None
    if bad == 'two_missing':
        assert tracker.pick([], .86, 32, image=b) is None
    point = tracker.pick([hit], 1.163, 32, image=d, observe_only=bad == 'unconfirmed')
    if bad == 'none':
        assert point == (264, 420)
    else:
        assert point is None


@pytest.mark.parametrize('text, expected', [
    ('第1/5波', 1), ('第 3 / 5 波', 3), ('第575波', 5), ('第6/5波', None), ('第3/4波', None), ('1/5', None), ('', None),
])
def test_t41_wave_must_match_this_camera_path(monkeypatch, text, expected):
    ui = _session(monkeypatch, [])
    monkeypatch.setattr(count_cloud.OCR_CLOUD_WAVE, 'ocr_single_line', lambda _: text)
    assert count_cloud._read_wave(ui, 5) == expected


def _rail(monkeypatch, scenes, *, score='00', wave='第1/5波', frozen=False):
    ui = _session(monkeypatch, [])
    ui.now = 0.
    monkeypatch.setattr(count_cloud, 'time', SimpleNamespace(monotonic=lambda: ui.now))
    monkeypatch.setattr(count_cloud.OCR_CLOUD_WAVE, 'ocr_single_line', lambda _: wave)
    monkeypatch.setattr(solvers_extra.OCR_T41_SCORE, 'ocr_single_line', lambda _: score)
    pages = {
        'running': (count_cloud.MG_CLOUD_COUNTER, count_cloud.MG_CLOUD_RUNNING),
        'countdown': (count_cloud.MG_CLOUD_COUNTER,),
        'pause': (count_cloud.MG_CLOUD_PAUSED, count_cloud.MG_CLOUD_RESUME),
        'other': (count_cloud.MG_CLOUD_RESUME,),
        'popup': (POPUP_CONFIRM,),
    }
    ui.appear = lambda a: a in pages.get(ui.page, ())
    stream = iter(scenes)

    def loop(**kw):
        for scene in stream:
            ui.page = scene
            ui.now += .35
            frame = _pasture()
            x = 570 if frozen else 570 + round(15 * ui.now)
            cv2.circle(frame, (x, 330), 40, (224, 206, 194), -1)
            _stamp(frame, count_cloud.MG_CLOUD_MUZZLE, (x, 330))
            ui.device.image = frame
            yield None

    ui.loop = loop
    return ui


def test_t41_skip_unrecognised_board_before_opening(monkeypatch):
    ui = _session(monkeypatch, ['drawer'])
    spec = minigame_spec(20404)
    assert not count_cloud.start_cloud_challenge(ui, replace(spec, int_param='kiboConfigId_1#9'))
    ui.device.click.assert_not_called()


def test_t41_moving_cloud_clicked_once_while_challenge_confirmed(monkeypatch):
    ui = _rail(monkeypatch, ['countdown'] * 2 + ['running'] * 6 + ['world'])
    assert count_cloud._count(ui, minigame_spec(20404), 5, 12, 32) == (1, 0, 1)
    ui.device.click.assert_called_once()
    left, top, right, bottom = ui.device.click.call_args.args[0].area
    x, y = (left + right) / 2, (top + bottom) / 2
    assert 589 < x < 608 and abs(y - 330) < 10
    ui.device.stuck_record_clear.assert_called_once()


def test_t41_no_stable_count_from_reusing_a_single_score_read(monkeypatch):
    ui = _rail(monkeypatch, ['running'] * 12 + ['world'])
    score = Mock(side_effect=['00', '01'])
    monkeypatch.setattr(solvers_extra.OCR_T41_SCORE, 'ocr_single_line', score)
    result = count_cloud._count(ui, minigame_spec(20404), 5, 12, 32)
    assert result[:2] == (1, 0)
    assert score.call_count == 2


@pytest.mark.parametrize('scenes, options', [
    (['countdown'] * 4, {}),
    (['running', 'popup', 'running'], {}),
    (['running', 'other', 'running'], {}),
    (['running'] * 5, {'score': '12'}),
    (['running'] * 5, {'score': '?'}),
    (['running'] * 5, {'wave': '第3/4波'}),
    (['running'] * 5, {'frozen': True}),
])
def test_t41_cloud_alone_does_not_authorise_a_tap(monkeypatch, scenes, options):
    ui = _rail(monkeypatch, scenes, **options)
    assert count_cloud._count(ui, minigame_spec(20404), 5, 12, 32) is None
    ui.device.click.assert_not_called()
    ui.click_interval.assert_not_called()


def test_t41_pause_requires_both_templates_after_active_challenge(monkeypatch):
    ui = _rail(monkeypatch, ['pause', 'pause', 'running', 'pause', 'pause', 'pause'])
    assert count_cloud._count(ui, minigame_spec(20404), 5, 12, 32) is None
    ui.device.click.assert_not_called()
    # From the second look on, a touch the page did not take is repeated after the interval
    assert ui.click_interval.call_args_list == [call(count_cloud.MG_CLOUD_RESUME, interval=2.)] * 2


def _settlement(*, star=True, doorway=True, heading=True):
    frame = _pasture()
    if heading:
        _stamp(frame, count_cloud.MG_LINK_RESULT_HEADER, (640, 196))
    _stamp(frame, count_cloud.MG_CLOUD_RESULT_FACE, (511, 468))
    if doorway:
        _stamp(frame, count_cloud.MG_CLOUD_RESULT_EXIT, (386, 583))
    if star:
        _stamp(frame, count_cloud.MG_CLOUD_RESULT_THREE, (738, 146))
        _stamp(frame, count_cloud.MG_CLOUD_RESULT_GOLD, (708, 420))
    return frame


def test_t41_shared_settlement_requires_both_anchors_and_follows_the_actual_door():
    assert count_cloud._result_panel(_settlement(doorway=False)) is None
    assert count_cloud._result_panel(_settlement(heading=False)) is None
    button, star = count_cloud._result_panel(_settlement(star=False))
    assert not star
    assert 552 < button[1] < button[3] < 610
    assert count_cloud._result_panel(_settlement()) == (button, True)
    transition = _settlement(star=False)
    _stamp(transition, count_cloud.MG_CLOUD_RESULT_GOLD, (708, 420))
    assert count_cloud._result_panel(transition) == (button, False)


@pytest.mark.parametrize('star', [True, False])
def test_20406_sunlit_gold_check_needs_the_illuminated_third_star(star):
    # 21/27 showed a brighter gold lid. The tick was visible one
    # frame before the animated third star reached its final position.
    image = _settlement(star=star)
    template = get_button(count_cloud.MG_CLOUD_RESULT_GOLD).templates[1]
    image[409:432, 694:722] = template.image
    for heading in (True, False):
        if not heading:
            image[164:222, 480:799] = 0
        panel = count_cloud._result_panel(image)
        if heading:
            assert panel and panel[1] is star
        else:
            assert panel is None


@pytest.mark.parametrize('count, taps, lit, chest, expected', [
    (11, 12, True, DONE, DONE),  # The last tap scored during the transition.
    (12, 12, True, FAILED, FAILED),
    (3, 10, False, DONE, FAILED),
    (8, 14, False, DONE, FAILED),
    (12, 2, False, DONE, FAILED),  # Inconsistent with the number of taps.
])
def test_t41_result_waits_for_stars_and_requires_gold_chest(monkeypatch, count, taps, lit, chest, expected):
    ui = _session(monkeypatch, [])
    ui.now = 0.
    monkeypatch.setattr(count_cloud, 'time', SimpleNamespace(monotonic=lambda: ui.now))
    monkeypatch.setattr(count_cloud.OCR_CLOUD_RESULT, 'ocr_single_line', lambda _: '')
    ui._mg_claim_all_rewards = Mock(return_value=chest)
    pages = ['anim', 'anim', 'star' if lit else 'anim', 'star' if lit else 'anim', 'anim', 'world', 'world']

    def loop(**kw):
        for page in pages:
            ui.page = page
            ui.now += 1.
            ui.device.image = _settlement(star=page == 'star')
            yield None

    ui.loop = loop
    ui.appear = lambda a: False
    spec = minigame_spec(20404)
    assert count_cloud._finish(ui, spec, count, taps, 4, 12) == expected
    ui.device.click.assert_called_once()
    if count < 4 and not lit or taps < 4:
        ui._mg_claim_all_rewards.assert_not_called()
    else:
        ui._mg_claim_all_rewards.assert_called_once_with(spec, require_chest=True)


def test_t41_no_finish_after_early_exit_or_unknown_result(monkeypatch):
    ui = _rail(monkeypatch, ['running'] * 6 + ['world', 'world', 'world'])
    ui._mg_claim_all_rewards = Mock()
    assert count_cloud.play_cloud_challenge(ui, minigame_spec(20404)) == FAILED
    ui.device.screenshot_interval_set.assert_called_with()
    ui._mg_claim_all_rewards.assert_not_called()
    ui = _rail(monkeypatch, ['other', 'other', 'popup'])
    assert count_cloud._finish(ui, minigame_spec(20404), 12, 14, 4, 12) == FAILED
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('terminal, lit, expected', [
    ('02/16', False, FAILED),  # PL20404 first complete run
    ('02/16', True, FAILED),
    ('12/16', True, DONE),  # PL20404 after night lighting and overlapping kibo handling
])
def test_t41_pl20404_terminal_fraction_has_priority_over_stale_counter(monkeypatch, terminal, lit, expected):
    ui = _session(monkeypatch, [])
    ui._mg_claim_all_rewards = Mock(return_value=DONE)
    ui.appear = lambda a: False
    ui.now = 0.
    monkeypatch.setattr(count_cloud, 'time', SimpleNamespace(monotonic=lambda: ui.now))
    monkeypatch.setattr(count_cloud.OCR_CLOUD_RESULT, 'ocr_single_line', lambda _: terminal)

    def loop(**kw):
        for page in ['result'] * 6 + ['world', 'world']:
            ui.page = page
            ui.now += 1.
            ui.device.image = _settlement(star=lit)
            yield None

    ui.loop = loop
    old_score = 10 if expected == DONE else 12
    assert count_cloud._finish(ui, minigame_spec(20404), old_score, 14, 4, 12) == expected
    ui.device.click.assert_called_once()
    assert ui._mg_claim_all_rewards.call_count == int(expected == DONE)


def test_pl20405_dusk_requires_several_fleece_shapes_and_rejects_daytime_decoys(monkeypatch):
    shapes = [(100 + 180 * i, 210, 60, 40, 1600) for i in range(5)]
    colours = [(4, 204), (2, 184), (-2, 189), (-3, 195), (0, 249)]

    def example(image, x, y, w, h):
        idx = (x - 100) // 180
        return Cloud(x, y, 15, .81 if idx != 3 else .74), *colours[idx]

    monkeypatch.setattr(count_cloud, '_overhead', example)
    flock = count_cloud._overhead_flock
    assert not flock(None, shapes[:2])
    assert set(flock(None, shapes)) == {(x, y) for x, y, *_ in shapes[:4]}
    colours[:] = [(15, 173), (14, 170), (13, 165), (6, 185), (7, 190)]
    assert set(flock(None, shapes)) == {(x, y) for x, y, *_ in shapes[:3]}


def test_pl20406_turning_horn_joins_a_strong_side_view():
    frame = _pasture()
    cv2.circle(frame, (120, 429), 51, (186, 183, 197), -1)
    _stamp(frame, count_cloud.MG_CLOUD_SIDE_CURL, (140, 430))
    hits = cloud_targets(frame, distant=True)
    assert any(abs(h.x - 140) <= 21 and abs(h.y - 430) <= 15 for h in hits)
    tracker = CloudTracker()
    assert tracker.pick([Cloud(148, 423, 17, .73)], 0., 32) is None
    assert tracker.pick([Cloud(171, 429, 26, .83)], .5, 32) is not None


@pytest.mark.parametrize('width, height', [(8, 7), (7, 7), (5, 6), (6, 4)])
def test_pl20405_recognizes_small_stars_only_directly_over_a_distant_head(width, height):
    frame = _pasture()
    frame[189:189 + height, 320:320 + width] = (248, 179, 120)
    assert count_cloud._already_counted(frame, Cloud(312, 218, 16, .85))
    assert not count_cloud._already_counted(frame, Cloud(312, 218, 32, .85))
    assert not count_cloud._already_counted(frame, Cloud(278, 218, 16, .85))
    assert not count_cloud._already_counted(frame, Cloud(312, 247, 16, .85))
    tracker = CloudTracker()
    assert tracker.pick([Cloud(316, 219, 16, .81)], 1., 32, image=frame) is None
    assert tracker.pick([Cloud(312, 218, 16, .85)], 1.4, 32, image=frame) is None


@pytest.mark.parametrize('x,y,radius,dx,dy,w,h', [
    (186, 369, 29, -34, -80, 19, 19), (600, 351, 30, 48, -69, 23, 22),
    (679, 206, 16, -20, -23, 5, 8), (738, 355, 19, 16, -46, 12, 7),
    (545, 309, 22, 12, -26, 7, 7),
])
def test_t41_near_and_partly_hidden_stars_stay_with_their_own_cloud(x, y, radius, dx, dy, w, h):
    frame = _pasture()
    u, v = x + dx - w // 2, y + dy - h // 2
    frame[v:v+h, u:u+w] = (248, 179, 120)
    assert count_cloud._already_counted(frame, Cloud(x, y, radius, .87))
    assert not count_cloud._already_counted(frame, Cloud(x + 135, y, radius, .87))
    assert not count_cloud._already_counted(frame, Cloud(x, y + 90, radius, .87))


@pytest.mark.parametrize('colour, y, expected', [
    ((109, 111, 150), 362, True),  # PL20405 dusk ribbon
    ((109, 111, 125), 362, False),  # grass under a pale interaction label
    ((109, 111, 150), 552, False),  # PL20406 horse at the bottom edge
])
def test_back_requires_saturated_ribbon_and_space_under_the_fleece(colour, y, expected):
    frame = _pasture()
    wool = np.zeros(frame.shape[:2], dtype=np.uint8)
    cv2.circle(wool, (437, y - 25), 25, 1, -1)
    frame[wool != 0] = (171, 168, 178)
    frame[y - 15:y, 435:440] = colour
    hits = list(count_cloud._backs(*cv2.split(frame), wool, distant=True))
    assert bool(hits) == expected


def _golden_bank():
    return np.full((720, 1280, 3), (212, 161, 67), np.uint8)


@pytest.mark.parametrize('point', [(952, 195), (960, 197), (1013, 188), (1169, 221), (873, 222)])
def test_20406_sunlit_cliff_and_rainbow_cannot_authorize_a_tap(point):
    a = _golden_bank()
    x, y = point
    if y < 200:
        # W frames 124/128/144: the upper crack tripped the trailing
        # ribbon test in the old, unrestricted rear-view detector.
        cv2.circle(a, point, 40, (179, 164, 169), -1)
        cv2.line(a, (x, y + 20), (x, y + 37), (106, 92, 147), 5)
    else:
        cv2.circle(a, point, 34, (186, 183, 197), -1)
        _stamp(a, count_cloud.MG_CLOUD_SIDE_CURL, point)
    assert cloud_targets(a, distant=True)
    assert not cloud_targets(a, distant=True, riverbank=True)


@pytest.mark.parametrize('point,asset', [
    ((311, 283), count_cloud.MG_CLOUD_HORN), ((583, 518), count_cloud.MG_CLOUD_MUZZLE),
    ((132, 336), count_cloud.MG_CLOUD_PROFILE), ((838, 409), count_cloud.MG_CLOUD_SIDE_CURL),
])
def test_20406_bright_fleece_recovers_only_a_verified_feature(point, asset):
    frame = _golden_bank()
    cv2.circle(frame, point, 42, (246, 224, 193), -1)
    assert not cloud_targets(frame, distant=True, riverbank=True)
    _stamp(frame, asset, point)
    if asset in (count_cloud.MG_CLOUD_PROFILE, count_cloud.MG_CLOUD_SIDE_CURL):
        assert not cloud_targets(frame, distant=True)
    found = cloud_targets(frame, distant=True, riverbank=True)
    assert len(found) == 1
    assert found[0][:2] == pytest.approx(point, abs=11)


@pytest.mark.parametrize('point,star,width', [
    ((503, 273), (533, 237), 18), ((1161, 269), (1212, 242), 17), ((1148, 409), (1138, 381), 15),
])
def test_20406_star_with_an_orange_background_excludes_only_its_host(point, star, width):
    image = _golden_bank()
    cloud = Cloud(*point, 21, .94)
    assert not count_cloud._bank_star(image, cloud)
    template = get_button(count_cloud.MG_CLOUD_BANK_STAR).templates[0].image
    x, y = star[0] - width // 2, star[1] - width // 2
    image[y:y+width, x:x+width] = cv2.resize(template, (width, width))
    assert count_cloud._bank_star(image, cloud)
    assert not count_cloud._bank_star(image, cloud._replace(x=point[0] - 140))
    image[y:y+width, x:x+width] = cv2.cvtColor(
        cv2.cvtColor(image[y:y+width, x:x+width], cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)
    assert not count_cloud._bank_star(image, cloud)


@pytest.mark.parametrize('x, size, visible', [
    (1221, 17, False), (1226, 17, False), (1244, 17, False), (59, 14, False),
    (1216, 17, True), (71, 22, True), (78, 14, True), (1226, 24, True),
])
def test_20406_small_animal_requires_an_unclipped_star_search_on_sunlit_bank(monkeypatch, x, size, visible):
    image = _golden_bank()
    candidate = Cloud(x, 389, size, .92)
    monkeypatch.setattr(count_cloud, '_faces', lambda *args: [candidate])
    monkeypatch.setattr(count_cloud, '_backs', lambda *args, **kw: [])
    assert bool(cloud_targets(image, riverbank=True, distant=True)) == visible
    assert cloud_targets(image, distant=True)


def test_20406_partial_star_on_fleece_requires_a_bright_rim():
    image = _golden_bank()
    cloud = Cloud(1210, 401, 17, .83)
    image[386:394, 1218:1227] = (246, 183, 98)
    assert not count_cloud._bank_star(image, cloud)
    image[384:396, 1216:1229] = (250, 212, 167)
    image[386:394, 1218:1227] = (246, 183, 98)
    assert count_cloud._bank_star(image, cloud)


def test_20406_moonlight_and_other_servers_retain_the_original_detection(monkeypatch):
    frame = _pasture()
    cv2.circle(frame, (570, 216), 36, (176, 172, 182), -1)
    _stamp(frame, count_cloud.MG_CLOUD_MUZZLE, (570, 216))
    old = cloud_targets(frame, distant=True)
    assert old and old == cloud_targets(frame, distant=True, riverbank=True)
    monkeypatch.setattr(count_cloud, 'game_lang', lambda: 'other')
    day = _golden_bank()
    cv2.circle(day, (570, 330), 42, (246, 224, 193), -1)
    _stamp(day, count_cloud.MG_CLOUD_HORN, (570, 330))
    assert cloud_targets(day, distant=True, riverbank=True) == cloud_targets(day, distant=True)


@pytest.mark.parametrize('pid, wave, total, distant, overhead', [
    (20405, 1, 3, True, False), (20405, 2, 3, True, False), (20405, 3, 3, False, True),
    (20403, 1, 4, False, False), (20403, 3, 4, False, False), (20403, 4, 4, True, False),
    (20406, 1, 5, True, False), (20406, 2, 5, True, False), (20406, 3, 5, True, False),
    (20406, 4, 5, True, False), (20406, 5, 5, True, False), (20404, 5, 5, False, False),
])
def test_t41_distant_search_only_on_confirmed_camera_routes(monkeypatch, pid, wave, total, distant, overhead):
    ui = _rail(monkeypatch, ['running'] * 3 + ['world'], wave=f'第{wave}/{total}波')
    search = Mock(return_value=[])
    monkeypatch.setattr(count_cloud, 'cloud_targets', search)
    assert count_cloud._count(ui, minigame_spec(pid), total, 15, 32) == (wave, 0, 0)
    expected = {'distant': distant, 'overhead': overhead}
    if pid == 20406:
        expected['riverbank'] = True
        if wave in (2, 3):
            expected['dusk_curls'] = True
    elif pid == 20403 and wave < total:
        expected['flock_back'] = True
    assert search.called and all(call.kwargs == expected for call in search.call_args_list)
    ui.device.click.assert_not_called()


def test_pl20406_step_off_the_board_to_the_dry_side(monkeypatch):
    from tasks.explore.minigames import flower_music

    spec = minigame_spec(20406)
    ui = _session(monkeypatch, [])
    ui.page = 'world'
    ui.is_field_combat = lambda: False
    ui.nav_walk = lambda _: SimpleNamespace(mesh=object())
    ui.camera_set = Mock()
    stable = lambda pos: SimpleNamespace(plane=spec.plane, position=pos, local=True, similarity=.98, inlier=.7)
    fixes = iter([stable((727.52, 431.18)), stable((727.70, 432.84))])
    ui.minimap = SimpleNamespace(update=lambda *a, **k: next(fixes))
    monkeypatch.setattr(flower_music, '_level_floor', lambda mesh, point, height, tol: True)
    assert count_cloud._board_retry(ui, spec, spec.pos)
    side = ui._mg_move_to.call_args.args[1]
    assert 727.5 < side[0] < 728.0 and 432.6 < side[1] < 433.0
    ui._mg_face_nearby.assert_called_once_with(spec.pos)


@pytest.mark.parametrize('bad', ['edge', 'world', 'combat'])
def test_t41_no_step_off_an_unconfirmed_or_steep_approach(monkeypatch, bad):
    from tasks.explore.minigames import flower_music

    spec = minigame_spec(20406)
    ui = _session(monkeypatch, [])
    ui.page = 'confirm' if bad == 'world' else 'world'
    ui.is_field_combat = lambda: bad == 'combat'
    ui.nav_walk = lambda _: SimpleNamespace(mesh=object())
    fix = SimpleNamespace(plane=spec.plane, position=spec.pos[:2], local=True, similarity=.97, inlier=.6)
    ui.minimap = SimpleNamespace(update=lambda *a, **k: fix)
    monkeypatch.setattr(flower_music, '_level_floor', lambda mesh, point, height, tol: point[1] < 432.2)
    assert not count_cloud._board_retry(ui, spec, spec.pos)
    ui._mg_move_to.assert_not_called()
    ui.device.click.assert_not_called()


def test_t41_20403_conversation_in_jp(monkeypatch):
    from module.base.lang import set_game_lang
    set_game_lang('jp')
    try:
        lines = ['コロコロ、どうしたの？', '頭がくらくらするケロ……',
                 'クロディーメたちが、ほかのキボと混ざってしまったケロ。なんど数えても、わからなくなるケロ。',
                 '代わりに数えてくれないケロ？いま、畑にはクロディーメが何匹いるケロ？', '助かるケロ！']
        ui = _session(monkeypatch, [s for s in lines for _ in range(2)] + ['drawer'])
        replies = [SimpleNamespace(ocr_text='ほかに用事がある', button='leave'),
                   SimpleNamespace(ocr_text='コロコロを助ける', button='help')]
        monkeypatch.setattr(count_cloud.OCR_CLOUD_CHOICES, 'detect_and_ocr', lambda _: replies)
        assert count_cloud.start_cloud_challenge(ui, minigame_spec(20403))
        clicks = [c.args[0] for c in ui.click_interval.call_args_list]
        assert clicks == [STORY_SCENE_LINE] * 3 + ['help', STORY_SCENE_LINE]
    finally:
        set_game_lang('cn')
