"""T05. Reconcile transformation and seed pickup with the actual challenge HUD."""
import math
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from tasks.explore.minigames import chick
from tasks.explore.minigames.data import minigame_spec, minigame_specs
from tasks.map.world.world import DONE, FAILED, SKIP


def _ui():
    ui = MagicMock()
    ui.loop.side_effect = lambda **kwargs: range(5)
    ui.is_in_main.return_value = True
    ui.appear.side_effect = lambda button: button == chick.MG_SUBMAP_CHALLENGE_CHECK
    ui.interact_rows.return_value = [SimpleNamespace(center=(825, 365), button='奇波变身')]
    ui.handle_guide_card.return_value = False
    ui._mg_move_to.return_value = True
    ui._mg_claim_all_rewards.return_value = DONE
    ui._mg_is_challenge_hud.return_value = False
    ui.minimap.position = None
    ui.minimap.update.return_value = SimpleNamespace(position=(0, 0), similarity=.9, inlier=.8)
    ui.nav_height_here.return_value = None
    ui.is_field_combat.return_value = False
    return ui


def test_t05_all_layouts_use_seed_tags_and_tiers(monkeypatch):
    layouts = minigame_specs(types=[5])
    assert len(layouts) == 7
    seen = []
    monkeypatch.setattr(chick, '_start', lambda ui, total: True)
    monkeypatch.setattr(chick, '_collect', lambda ui, spec, seeds: seen.append(seeds) or FAILED)
    for spec in layouts:
        ui = _ui()
        assert chick.chick_seeds(ui, spec) == FAILED
        expected = [spec.object_world_pos(o) for o in spec.objects_by_spawner(6021410)]
        assert seen[-1] == expected
        assert len(expected) == int(spec.parsed_params()['tier3'])
        assert ui._mg_move_to.call_args.args[1] == spec.object_world_pos(spec.objects_by_tag('npc')[0])
        ui.device.click.assert_called_once_with('奇波变身')
        ui._mg_claim_all_rewards.assert_not_called()


def test_t05_incomplete_layout_never_acts():
    spec = minigame_spec(10101)
    ui = _ui()
    assert chick.chick_seeds(ui, replace(spec, int_param='maxGoals#18|tier3#3')) == SKIP
    assert chick.chick_seeds(ui, replace(spec, objects=spec.objects[1:])) == SKIP
    ui._mg_move_to.assert_not_called()


@pytest.mark.parametrize('bad', ['empty', 'two_rows', 'moving', 'stuck'])
def test_t05_only_one_confirmed_transform_row_is_tapped(bad):
    spec = minigame_spec(10101)
    ui = _ui()
    if bad == 'moving':
        ui.interact_rows.side_effect = [[SimpleNamespace(center=(805, y))] for y in range(285, 386, 20)]
    elif bad == 'stuck':
        ui._mg_move_to.return_value = False
    else:
        ui.interact_rows.return_value *= 0 if bad == 'empty' else 2
    assert chick.chick_seeds(ui, spec) == FAILED
    ui.device.click.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()


def test_t05_unknown_dialog_never_confirms_or_chases_rewards():
    ui = _ui()
    ui.appear.side_effect = lambda btn: btn == chick.POPUP_CONFIRM
    assert chick.chick_seeds(ui, minigame_spec(10101)) == FAILED
    ui._mg_try_start_intro_drawer.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()
    assert ui._mg_move_to.call_count == 1


def test_t05_pl10101_realign_outside_the_pair_before_two_identical_reads():
    spec = minigame_spec(10101)
    ui = _ui()
    ui.minimap.position = (-364.73, -351.90)
    ui.minimap.update.return_value.position = ui.minimap.position
    ui.nav_height_here.return_value = 105.3
    row = SimpleNamespace(center=(825, 365), button='奇波变身')
    ui.interact_rows.side_effect = [[], [], [], [], [], [row], [row]]
    assert chick._engage(ui, spec, spec.pos)
    assert ui._mg_move_to.call_count == 2
    alternate = ui._mg_move_to.call_args.args[1]
    assert alternate[0] > spec.pos[0] and alternate[1] > spec.pos[1]
    assert ui._mg_move_to.call_args.kwargs['speed'] == 'walk'
    assert ui._mg_move_to.call_args.kwargs['timeout'] <= 5
    ui._mg_face_nearby.assert_called_once()
    assert ui.interact_rows.call_count == 7
    ui.device.click.assert_called_once_with('奇波变身')


def test_t05_no_extra_movement_on_wrong_layer_or_missing_fix():
    spec = minigame_spec(10101)
    ui = _ui()
    ui.minimap.position = spec.pos[:2]
    ui.nav_height_here.return_value = spec.pos[2] + 8
    assert not chick._engage(ui, spec, spec.pos)
    ui._mg_move_to.assert_not_called()
    ui.nav_height_here.return_value = spec.pos[2]
    ui.minimap.update.return_value.position = None
    ui.interact_rows.return_value = []
    assert not chick._engage(ui, spec, spec.pos)
    assert ui._mg_move_to.call_count == 1
    ui._mg_face_nearby.assert_not_called()
    ui.device.click.assert_not_called()


def test_t05_reposition_alone_never_confirms_missing_prompt():
    spec = minigame_spec(10101)
    ui = _ui()
    ui.minimap.update.return_value.position = (-364.73, -351.90)
    ui.interact_rows.return_value = []
    assert not chick._engage(ui, spec, spec.pos)
    assert ui._mg_move_to.call_count == 2
    assert ui.interact_rows.call_count == 10
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('bad', [
    'jp', 'other', 'missing', 'wrong_layer', 'water', 'slope', 'wall', 'gate', 'moving', 'turning', 'facing',
    'unreadable', 'frozen', 'weak', 'wrong_plane', 'global', 'already_in_range', 'early_row', 'battle', 'wild',
    'special', 'popup', 'mounted', 'flying', 'active', 'no_move', 'one_after', 'frozen_after', 'bad_label',
    'ambiguous', 'off_centre', 'shifted', 'late_plate', 'late_special', 'late_bars', 'late_popup', 'coast', None,
])
def test_10101_one_short_return_after_coasting_past_the_pair(monkeypatch, bad):
    import numpy as np

    from tasks.explore.minigames import cage_route, camps, runner
    from tasks.map.route.walk import load_walk

    spec = minigame_spec(10101)
    if bad == 'other':
        spec = replace(spec, id=10105)
    ui = _ui()
    ui.minimap.position = (-364.67, -351.47)
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    ui.interact_rows.return_value = []
    ui.nav_walk.side_effect = load_walk
    ui.nav_gate_at.return_value = bad == 'gate'
    ui.nav_flight_clear_of_gates.return_value = bad != 'wall'
    ui.is_mounted.return_value = bad == 'mounted'
    ui.is_flying.return_value = bad == 'flying'
    ui.is_auto_fighting.return_value = False
    ui.is_combo.return_value = bad == 'battle'
    ui._mg_is_challenge_hud.return_value = bad == 'active'
    ui.field_kibo_plates.return_value = [object()] if bad == 'wild' else []
    pulse = MagicMock()
    # This is the fallback after turning to the chick in place (tests/explore/test_chick_entry.py).
    monkeypatch.setattr('tasks.explore.minigames.chick_entry.face_chick', lambda *a: False)
    monkeypatch.setattr(chick, 'game_lang', lambda: 'jp' if bad == 'jp' else 'cn')
    monkeypatch.setattr(chick, 'walk_pulse', pulse)
    if bad == 'missing':
        ui.nav_walk.side_effect = lambda _: None
    if bad == 'water':
        ui.nav_walk.side_effect = lambda pid: SimpleNamespace(mesh=load_walk(pid).mesh,
                                                              line=lambda *a: SimpleNamespace(is_blocked=False,
                                                                                              water=True))
    if bad == 'slope':
        original = cage_route._floor
        monkeypatch.setattr(cage_route, '_floor', lambda m, p: original(m, p) if p[0] > -363. else 106.)
    frame = 0

    def frames(skip_first, timeout):
        nonlocal frame
        if ui._mg_face_nearby.call_count == 0 or ui.interact_rows.call_count < 4:
            yield from range(2)
            return
        for frame in range(1, 4 if bad == 'one_after' else 5):
            if bad != 'frozen' and (not pulse.called or bad != 'frozen_after'):
                ui.device.image[120, 240] = frame
            yield None

    def update(*a, **k):
        pos = (-362.73, -350.66) if not pulse.called or bad == 'no_move' else (-363.32, -351.2)
        if bad == 'coast' and pulse.called:
            pos = (-363.27, -351.99)
        if bad == 'already_in_range' and frame:
            pos = (-363.32, -351.2)
        if bad == 'moving' and frame % 2:
            pos = (-362.93, -350.53)
        camera = 234. if bad == 'turning' and frame % 2 else 254.
        rotation = None if bad == 'unreadable' else (217. if bad == 'facing' else 77.)
        return SimpleNamespace(position=pos, local=bad != 'global', plane=0 if bad == 'wrong_plane' else spec.plane,
                               camera=camera, rotation=rotation, similarity=.95,
                               inlier=.31 if bad == 'weak' and frame else .75)

    def rows(_):
        if not pulse.called:
            return [object()] if bad == 'early_row' else []
        centre = (824, 364)
        if bad == 'off_centre':
            centre = (880, 364)
        if bad == 'shifted' and frame == 4:
            centre = (832, 364)
        label = '奇波变身中' if bad == 'bad_label' else '奇波变身'
        row = SimpleNamespace(ocr_text=label, center=centre, button='start')
        return [SimpleNamespace(center=(759, 226))] + [row] * (2 if bad == 'ambiguous' else 1)

    ui.minimap.update.side_effect = update
    ui.loop.side_effect = frames
    ui.nav_height_here.side_effect = lambda _: 114. if bad == 'wrong_layer' and frame else 105.3
    ui.appear.side_effect = lambda _: (bad == 'popup' and frame > 0) or (bad == 'late_popup' and frame == 4)
    ui.field_special_kibo.side_effect = lambda: (
        'rare' if bad == 'special' or (bad == 'late_special' and frame == 4) else None)
    monkeypatch.setattr(camps, '_close_plate', lambda _: bad == 'late_plate' and frame == 4)
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda _: [1] if bad == 'late_bars' and frame == 4 else [])
    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', rows)
    assert chick._engage(ui, spec, spec.pos) is (bad in (None, 'coast'))
    assert ui._mg_move_to.call_count == 2 and ui.interact_rows.call_count == 4
    if bad in ('no_move', 'one_after', 'frozen_after', 'bad_label', 'ambiguous', 'off_centre', 'shifted',
               'late_plate', 'late_special', 'late_bars', 'late_popup', 'coast', None):
        pulse.assert_called_once_with(ui.device, pytest.approx(-23.5, abs=.5), 420)
    else:
        pulse.assert_not_called()
    if bad in (None, 'coast'):
        ui.device.click.assert_called_once_with('start')
    else:
        ui.device.click.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()


def test_t05_waits_for_matching_total_and_two_zeroes(monkeypatch):
    ui = _ui()
    ui.is_in_main.return_value = False
    ui.appear.side_effect = lambda btn: btn in (chick.MG_EXIT, chick.MG_CHALLENGE_CHECK)
    ui._mg_try_start_intro_drawer.return_value = True
    samples = iter([(0, 10, 10), (0, 18, 18), (0, 18, 18)])
    monkeypatch.setattr(chick.OCR_SEEDS, 'ocr_single_line', lambda _: next(samples))
    assert chick._start(ui, 18)
    ui._mg_try_start_intro_drawer.assert_called_once()
    ui._mg_move_to.assert_not_called()


@pytest.mark.parametrize('reply, times', [
    ('我就不能辜负菜鸡的期待了。', 1), ('帮助呱呱', 0), ('购买', 0),
])
def test_t05_only_takes_the_seed_challenge_reply_twice_seen(monkeypatch, reply, times):
    ui = _ui()
    ui.is_in_main.return_value = False
    ui.appear.side_effect = lambda btn: btn in (chick.STORY_HIDE, chick.STORY_SKIP)
    ui.loop.side_effect = lambda **kwargs: range(2)
    rows = [SimpleNamespace(ocr_text='抱歉，我还有点事...', button='leave'),
            SimpleNamespace(ocr_text=reply, button='accept')]
    monkeypatch.setattr(chick.OCR_REPLIES, 'detect_and_ocr', lambda image: rows)
    assert not chick._start(ui, 18)
    assert ui.click_interval.call_count == times
    if times:
        ui.click_interval.assert_called_once_with('accept', interval=2)


@pytest.mark.parametrize('bad', [None, 'third', 'offset', 'other', 'missing', 'single'])
def test_10105_decline_bubble_never_counts_as_an_extra_choice_or_a_tap(monkeypatch, bad):
    from module.ocr.ocr import BoxedResult

    ui = _ui()
    ui.is_in_main.return_value = False
    ui.appear.side_effect = lambda btn: btn in (chick.STORY_HIDE, chick.STORY_SKIP)
    ui.loop.side_effect = lambda **kwargs: range(1 if bad == 'single' else 4)
    ui.click_interval.return_value = True
    rows = [BoxedResult((883, 352, 1080, 373), chick.ACCEPT_REPLY, .98),
            BoxedResult((880, 397, 1033, 424), '未知' if bad == 'missing' else chick.DECLINE_REPLY, .98),
            BoxedResult((906, 443, 926, 461) if bad == 'offset' else (841, 400, 862, 417),
                        '买' if bad == 'third' else '电', .70)]
    monkeypatch.setattr(chick.OCR_REPLIES, 'detect_and_ocr', lambda image: rows)
    assert not chick._start(ui, 18 if bad == 'other' else 19)
    if bad is None:
        assert ui.click_interval.call_count == 1
        assert ui.click_interval.call_args.args[0].area == rows[0].box
    else:
        ui.click_interval.assert_not_called()


def _transformed():
    ui = _ui()
    ui.is_in_main.return_value = False
    ui.appear.side_effect = lambda button: button in (
        chick.MG_SUBMAP_CHALLENGE_CHECK, chick.MG_SUBMAP_RESTART, chick.CHICK_SEED_LABEL, chick.CHICK_FLIGHT,
    )
    ui.minimap.update.return_value = SimpleNamespace(plane=100000, position=(-362.7, -352.), local=True,
                                                    inlier=.75, similarity=.95, camera=257.)
    return ui


@pytest.mark.parametrize('digits, expected', [
    ('0118', 0), ('0718', 0), ('0/18', 0), ('10／18', 10), ('18118', 18),
    ('19118', None), ('0119', None), ('118', None), ('0/1', None), ('1O/18', None),
])
def test_t05_validates_the_total_before_repairing_the_slash(digits, expected):
    assert chick._parse_seeds(digits, 18) == expected


@pytest.mark.parametrize('text, right, goal, expected', [
    ('', '00', '18', 0), ('?', '01', '18', 1), ('', '18', '18', 18),
    ('0/19', '01', '18', None), ('0119', '00', '18', None), ('', '01', '19', None),
    ('', '品I', '18', None), ('', '19', '18', None), ('', '1', '18', None),
])
def test_t05_scoreboard_recovery_requires_exact_gold_total(monkeypatch, text, right, goal, expected):
    ui = _transformed()
    monkeypatch.setattr(chick.OCR_WORLD_SEEDS, 'ocr_single_line', lambda _: text)
    monkeypatch.setattr(chick.OCR_SEED_SCORE, 'ocr_single_line', lambda _: right)
    monkeypatch.setattr(chick.OCR_SEED_GOAL, 'ocr_single_line', lambda _: goal)
    assert chick._score(ui, 18) == expected


def test_t05_transformation_starts_directly_after_story_without_a_drawer(monkeypatch):
    ui = _transformed()
    values = iter(['0119', '0118', '0/18'])
    monkeypatch.setattr(chick.OCR_WORLD_SEEDS, 'ocr_single_line', lambda _: next(values))
    assert chick._start(ui, 18)
    ui._mg_try_start_intro_drawer.assert_not_called()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('bad', ['missing_map', 'missing_ability', 'stale', 'no_heading', 'wrong_plane', 'popup'])
def test_t05_no_dead_reckoning_or_loot(monkeypatch, bad):
    ui = _transformed()
    fix = ui.minimap.update.return_value
    if bad == 'missing_map':
        fix.position = None
    if bad == 'stale':
        fix.local = False
    if bad == 'missing_ability':
        ui.appear.side_effect = lambda btn: btn in (chick.MG_SUBMAP_RESTART, chick.CHICK_SEED_LABEL)
    if bad == 'no_heading':
        fix.camera = None
    if bad == 'wrong_plane':
        fix.plane = 101000
    if bad == 'popup':
        ui.appear.side_effect = lambda btn: True
    monkeypatch.setattr(chick, 'walk_pulse', lambda *args: pytest.fail('unverified movement'))
    monkeypatch.setattr(chick, '_score', lambda *args: 0)
    assert chick._collect(ui, minigame_spec(10101), [(-362.349, -348.236, 106.098)]) == FAILED
    ui._mg_move_to.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('reward', [DONE, FAILED])
@pytest.mark.usefixtures('slow_looks')
def test_t05_stacked_seeds_need_matching_count_then_gold_reward(monkeypatch, reward):
    spec = minigame_spec(10101)
    ui = _transformed()
    ui._mg_claim_all_rewards.return_value = reward
    samples = iter([2, 2, 3, 3])
    seed_points = [(1, 0, 109), (1, 0, 106), (4, 0, 109)]
    ui.minimap.update.side_effect = [
        SimpleNamespace(plane=100000, position=(x, 0), local=True, similarity=.95, inlier=.7, camera=10)
        for x in (1, 1, 1, 1, 4, 4)
    ]
    ui.is_in_main.return_value = True
    monkeypatch.setattr(chick, '_score', lambda *_: next(samples))
    assert chick._collect(ui, spec, seed_points) == reward
    assert seed_points == []
    ui._mg_move_to.assert_not_called()
    ui._mg_claim_all_rewards.assert_called_once_with(spec, require_chest=True)


def test_t05_pl10101_first_seed_uses_current_cone_and_auto_release(monkeypatch):
    spec = minigame_spec(10101)
    ui = _transformed()
    seeds = [spec.object_world_pos(o) for o in spec.objects_by_tag('zz')]
    pulses = []
    monkeypatch.setattr(chick, 'walk_pulse', lambda *args: pulses.append(args))
    monkeypatch.setattr(chick.OCR_WORLD_SEEDS, 'ocr_single_line', lambda _: '0118')
    assert chick._collect(ui, spec, seeds) == FAILED
    assert pulses[0][1] % 360 == pytest.approx(111, abs=1.)
    assert pulses[0][2] == 450
    assert len(seeds) == 18
    ui._mg_move_to.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()


def test_t05_wrong_seed_increment_cannot_skip_unrelated_stacks(monkeypatch):
    ui = _transformed()
    first = (-362.7, -352., 106.)
    seeds = [first, (-368., -357., 109.)]
    monkeypatch.setattr(chick, '_score', lambda *_: 2)
    assert chick._collect(ui, minigame_spec(10101), seeds) == FAILED
    assert len(seeds) == 2
    ui._mg_claim_all_rewards.assert_not_called()


def test_t05_watchdog_prevents_stale_input_after_timeout(monkeypatch, clock):
    ui = _transformed()
    ui.loop.side_effect = lambda **kwargs: clock.tick(181) or range(3)
    monkeypatch.setattr(chick, 'walk_pulse', lambda *a: pytest.fail('expired challenge'))
    assert chick._collect(ui, minigame_spec(10101), [(-362.349, -348.236, 106.098)]) == FAILED
    ui._mg_claim_all_rewards.assert_not_called()


def test_t05_column_flight_only_after_two_stable_fixes_and_score_reads(monkeypatch, clock):
    ui = _transformed()
    spec = minigame_spec(10101)
    pulses = []

    def advance(**kwargs):
        for i in range(5):
            clock.tick(.8)
            yield i

    ui.loop.side_effect = advance
    samples = iter([1, 1, 2, 2])
    monkeypatch.setattr(chick, '_score', lambda *_: next(samples))
    monkeypatch.setattr(chick, 'walk_pulse', lambda *args: pulses.append(args))
    result = chick._pick_up(ui, spec, (-362.7, -352., 109.), 18, 1, 106., chick.Timer(150).start())
    assert result == 2 and not pulses
    ui.device.click.assert_called_once_with(chick.CHICK_FLIGHT)


@pytest.mark.parametrize('bad', ['none', 'heading', 'drift', 'no_score', 'popup', 'lost'])
def test_t05_last_confirmed_frame_only_saves_one_sample_when_the_next_fix_agrees(monkeypatch, bad):
    ui = _transformed()
    spec = minigame_spec(10101)
    ui.loop.side_effect = lambda **kwargs: range(1)
    fix = ui.minimap.update.return_value
    prior = SimpleNamespace(position=fix.position, camera=fix.camera)
    if bad == 'heading':
        fix.camera += 30
    if bad == 'drift':
        fix.position = (fix.position[0] + .7, fix.position[1])
    if bad == 'lost':
        fix.local = False
    if bad == 'popup':
        ui.appear.side_effect = lambda _: True
    monkeypatch.setattr(chick, '_score', lambda *_: None if bad == 'no_score' else 1)
    sent = []
    monkeypatch.setattr(chick, 'walk_pulse', lambda *args: sent.append(args))
    result = chick._pick_up(ui, spec, (-368.548, -357.542, 105.774), 18, 1, 106.,
                            chick.Timer(150).start(), previous_fix=prior)
    assert result is None
    assert len(sent) == int(bad == 'none')


@pytest.mark.parametrize('frames,expected', [(1, None), (2, 4)])
def test_t05_new_pickup_always_needs_two_fresh_counter_reads(monkeypatch, frames, expected):
    ui = _transformed()
    ui.loop.side_effect = lambda **kw: range(frames)
    prior = ui.minimap.update.return_value
    monkeypatch.setattr(chick, '_score', lambda *_: 4)
    result = chick._pick_up(ui, minigame_spec(10101), (*prior.position, 112.35), 18, 3, 108.836,
                            chick.Timer(150).start(), previous_fix=prior, same_column=True)
    assert result == expected
    ui.device.click.assert_not_called()


def test_t05_never_returns_to_login_during_a_live_seed_countdown(monkeypatch, clock):
    ui = _transformed()

    def advance(**kwargs):
        for _ in range(3):
            clock.tick(3.2)
            yield None

    ui.loop.side_effect = advance
    times = iter(('01:02', '00:59', '00:56'))
    monkeypatch.setattr(chick.OCR_CHICK_TIME, 'ocr_single_line', lambda _: next(times))
    chick._wait_for_end(ui)
    ui.device.click.assert_not_called()
    ui.device.key_back.assert_not_called()
    assert ui.device.stuck_record_clear.call_count == 2


def test_t05_10101_low_stack_bypasses_the_chick_and_the_market_stall():
    import math

    spec = minigame_spec(10101)
    first, stack = (-362.46, -347.89), (-368.548, -357.542)
    path = [first, *chick._bypass_pair(spec, first, stack), stack]
    assert len(path) == 4
    assert path[1][0] > first[0]  # 06:29:48: screen-left of the chick, opposite the stall
    assert chick.bearing(first, path[1]) - 218 == pytest.approx(-50, abs=2)
    for start, end in zip(path, path[1:]):
        for obj in spec.objects_by_tag('npc', 'qb'):
            point = spec.object_world_pos(obj)[:2]
            for i in range(21):
                here = tuple(a + (b - a) * i / 20 for a, b in zip(start, end))
                assert math.dist(here, point) > 2
    assert chick._bypass_pair(spec, (-363.22, -352.16), (-362.349, -348.236)) == []
    assert chick._bypass_pair(spec, stack, (-368.548, -357.542)) == []


def test_t05_10101_bypass_rechecks_the_position_and_does_not_count_a_detour(monkeypatch, clock):
    ui = _transformed()
    spec = minigame_spec(10101)
    first, stack = (-362.46, -347.89), (-368.548, -357.542, 105.774)
    via = chick._bypass_pair(spec, first, stack)
    frames = [first, first, via[0], via[0], via[1], via[1], stack[:2], stack[:2]]

    def advance(**kwargs):
        for p in frames:
            clock.tick(.65)
            ui.minimap.update.return_value = SimpleNamespace(plane=100000, position=p, local=True,
                                                            inlier=.75, similarity=.95, camera=218.)
            yield p

    ui.loop.side_effect = advance
    scores = iter((1, 1, 1, 1, 1, 1, 2, 2))
    monkeypatch.setattr(chick, '_score', lambda *_: next(scores))
    pulses = []
    monkeypatch.setattr(chick, 'walk_pulse', lambda _device, angle, ms: pulses.append((angle, ms)))
    count = chick._pick_up(ui, spec, stack, 18, 1, 106.098, chick.Timer(150).start(), via=via)
    assert count == 2 and len(pulses) == 3
    assert pulses[0][0] < -40 and pulses[-1][0] > 30
    assert all(100 <= ms <= 1150 for _, ms in pulses)
    ui.device.click.assert_not_called()


def test_pl10101_count_after_coasting_past_first_seed_needs_a_real_crossing():
    target = (-362.349, -348.236, 106.098)
    origin = (-362.71, -352.03)
    assert chick._crossed_seed(origin, (-362.6, -345.6), target, 1.15)
    assert not chick._crossed_seed(origin, (-362.6, -350.9), target, 1.15)
    assert not chick._crossed_seed((-364.3, -352.), (-364.3, -346.), target, 1.15)
    assert not chick._crossed_seed(origin, (-362.6, -345.6), target, .3)
    assert not chick._crossed_seed(None, (-362.6, -345.6), target, 1.15)


@pytest.mark.parametrize('fault', ['moved', 'changed_score', 'popup', 'combat_hud', 'lost_map'])
def test_t05_blocked_column_needs_two_fresh_unchanged_scores(monkeypatch, fault):
    ui = _transformed()
    spec = minigame_spec(10101)
    if fault == 'moved':
        ui.minimap.update.side_effect = [
            SimpleNamespace(plane=100000, position=(i, 1), local=True, similarity=.95, inlier=.8, camera=218.)
            for i in range(5)]
    elif fault == 'popup':
        ui.appear.side_effect = lambda _: True
    elif fault == 'combat_hud':
        ui.appear.side_effect = lambda _: False
    elif fault == 'lost_map':
        ui.minimap.update.return_value.local = False
    readings = iter([1, 2] if fault == 'changed_score' else [1] * 5)
    monkeypatch.setattr(chick, '_score', lambda *_: next(readings))
    assert not chick._can_change_target(ui, spec, 18, 1, chick.Timer(150).start())
    ui.device.click.assert_not_called()


@pytest.mark.usefixtures('slow_looks')
def test_t05_10101_collision_defers_the_whole_column_without_credit(monkeypatch):
    ui = _transformed()
    spec = minigame_spec(10101)
    first = (-362.349, -348.236, 106.098)
    low, high = (-368.548, -357.542, 105.774), (-368.548, -357.542, 108.836)
    alternative = (-355.364, -357.99, 107.245)
    seeds = [first, low, high, alternative]
    ui.minimap.update.return_value.position = first[:2]
    played = []

    def pick_up(_ui, _spec, target, total, collected, *a, **k):
        played.append((target, collected))
        if target == low and collected == 1:
            return None
        ui.minimap.update.return_value.position = target[:2]
        return collected + 1

    ui.is_in_main.return_value = True
    monkeypatch.setattr(chick, '_pick_up', pick_up)
    monkeypatch.setattr(chick, '_score', lambda *_: 1)
    assert chick._collect(ui, spec, seeds) == DONE
    assert played == [(first, 0), (low, 1), (alternative, 1), (low, 2), (high, 3)]
    assert not seeds
    ui._mg_claim_all_rewards.assert_called_once()


def test_t05_stalled_route_stops_after_one_return_pass(monkeypatch):
    ui = _transformed()
    spec = minigame_spec(10101)
    seeds = [(x, 0, 106.) for x in range(3)]
    ui.minimap.update.return_value.position = (0., 0.)
    pickups = MagicMock(side_effect=[1, None, None, None, None])
    monkeypatch.setattr(chick, '_pick_up', pickups)
    monkeypatch.setattr(chick, '_score', lambda *_: 1)
    assert chick._collect(ui, spec, seeds) == FAILED
    assert pickups.call_count == 5
    assert len(seeds) == 2
    ui._mg_claim_all_rewards.assert_not_called()


def test_t05_10101_landing_at_the_log_collects_two_seeds_of_the_same_column(monkeypatch, clock):
    spec = minigame_spec(10101)
    remaining = [spec.object_world_pos(o) for o in spec.objects_by_tag('zz')][1:4]
    target = remaining[-1]
    here = (-369.61, -339.35)
    assert chick._column_pickup(here, target, remaining, 2)
    assert not chick._column_pickup(here, target, [target], 2)
    assert not chick._column_pickup(here, target, [*remaining, (-371., -340., 106.)], 2)
    assert not chick._column_pickup((-370., -340.), target, remaining, 2)
    # 10:03:28: two stable reads at 6, then the chick landed beside a log.
    frames = [((-369.63, -339.30), 6), ((-369.62, -339.31), 6),
              ((-369.60, -339.34), 8), (here, 8)]
    ui = _transformed()

    def replay(**kw):
        for position, count in frames:
            clock.tick(.7)
            ui.minimap.update.return_value.position = position
            ui.device.image = count
            yield None

    ui.loop.side_effect = replay
    monkeypatch.setattr(chick, '_score', lambda ui, _: ui.device.image)
    monkeypatch.setattr(chick, 'walk_pulse', MagicMock())
    assert chick._pick_up(ui, spec, target, 18, 6, 112.35, chick.Timer(150).start(), remaining=remaining) == 8
    chick.walk_pulse.assert_called_once()
    ui.device.click.assert_not_called()


def test_t05_10101_two_seconds_after_launch_can_still_show_the_old_score(monkeypatch, clock):
    ui = _transformed()
    spec = minigame_spec(10101)
    ui.minimap.update.return_value.position = (-368.18, -358.08)
    target = (-368.548, -357.542, 108.836)

    def replay(**kw):
        for _ in range(7):
            clock.tick(.7)
            yield None

    ui.loop.side_effect = replay
    samples = iter((2, 2, 2, 2, 2, 4, 4))
    monkeypatch.setattr(chick, '_score', lambda *_: next(samples))
    monkeypatch.setattr(chick, 'walk_pulse', lambda *args: pytest.fail('must wait for vertical movement'))
    assert chick._pick_up(ui, spec, target, 18, 2, 105.774, chick.Timer(150).start()) == 4
    ui.device.click.assert_called_once_with(chick.CHICK_FLIGHT)


@pytest.mark.parametrize('bad', [None, 'adjacent', 'expired', 'not_same', 'flat', 'jp', 'no_score'])
def test_10101_lift_only_after_stable_bottom_seed_at_the_tree(monkeypatch, clock, bad):
    ui = _transformed()
    spec = minigame_spec(10101)
    target = (-368.548, -357.542, 108.836)
    remaining = [target, (-368.548, -357.542, 112.35)]
    if bad == 'adjacent':
        remaining.append((-370., -357., 106.))
    ui.minimap.update.return_value.position = (-369.71, -357.61)
    monkeypatch.setattr(chick, 'game_lang', lambda: 'jp' if bad == 'jp' else 'cn')
    monkeypatch.setattr(chick, 'walk_pulse', MagicMock())
    monkeypatch.setattr(chick, '_score', lambda ui, _: ui.device.image)

    def frames(**kw):
        readings = [2, 2, 4, 4] if bad is None else [2, 2]
        for value in readings:
            clock.tick(.8)
            ui.device.image = value
            yield None

    ui.loop.side_effect = frames
    score = chick._pick_up(ui, spec, target, 18, 2, 108.5 if bad == 'flat' else 105.774,
                           chick.Timer(.1 if bad == 'expired' else 150).start(),
                           remaining=remaining, same_column=bad != 'not_same')
    if bad in (None, 'no_score'):
        chick.walk_pulse.assert_not_called()
        ui.device.click.assert_called_once_with(chick.CHICK_FLIGHT)
    else:
        ui.device.click.assert_not_called()
    assert score == (4 if bad is None else None)


def test_t05_remaining_seed_at_same_log_needs_another_verified_increment(monkeypatch, clock):
    ui = _transformed()
    spec = minigame_spec(10101)
    ui.minimap.update.return_value.position = (-369.61, -339.35)
    target = (-368.512, -337.316, 107.256)

    def replay(**kw):
        for _ in range(6):
            clock.tick(.8)
            yield None

    ui.loop.side_effect = replay
    samples = iter((8, 8, 8, 8, 9, 9))
    monkeypatch.setattr(chick, '_score', lambda *_: next(samples))
    monkeypatch.setattr(chick, 'walk_pulse', MagicMock())
    score = chick._pick_up(ui, spec, target, 18, 8, 109.7, chick.Timer(150).start(),
                           remaining=[target], same_column=True)
    assert score == 9
    chick.walk_pulse.assert_called_once()
    ui.device.click.assert_called_once_with(chick.CHICK_FLIGHT)


def test_t05_10101_accelerates_only_after_collecting_a_vertical_stack(monkeypatch):
    ui = _transformed()
    spec = minigame_spec(10101)
    seeds = [spec.object_world_pos(o) for o in spec.objects_by_tag('zz')]
    ui.minimap.update.return_value.position = (-363.23, -353.42)
    ids = {point: i for i, point in enumerate(seeds)}
    calls = []

    def pickup(ui, spec, target, total, collected, height, budget, **kw):
        calls.append((ids[target], kw['same_column'], kw['airborne']))
        if collected == 8:
            return 18  # Impossible gain at a single column. Stop without claiming.
        ui.minimap.update.return_value.position = target[:2]
        if collected == 6:
            ui.minimap.update.return_value.position = (-369.61, -339.35)
        return {0: 1, 1: 2, 2: 4, 4: 5, 5: 6, 6: 8}[collected]

    monkeypatch.setattr(chick, '_pick_up', pickup)
    assert chick._collect(ui, spec, seeds) == FAILED
    assert calls == [(0, False, False), (7, False, False), (6, True, False), (8, False, True),
                     (4, False, True), (3, False, True), (1, True, False)]
    assert len(seeds) == 10
    ui._mg_claim_all_rewards.assert_not_called()


def test_t05_10101_clear_corner_and_short_airborne_segments(monkeypatch):
    ui = _transformed()
    spec = minigame_spec(10101)
    via = chick._bypass_pair(spec, (-362.58, -348.58), (-368.548, -357.542))
    assert chick._can_cut_corner(spec, (-359.04, -352.82), via[1])
    assert chick._can_cut_corner(spec, (-363.17, -356.93), (-368.548, -357.542))
    assert not chick._can_cut_corner(spec, (-364.74, -350.75), via[1])
    ui.minimap.update.return_value.position = (-368.20, -358.13)
    ui.loop.side_effect = lambda **kwargs: range(2)
    monkeypatch.setattr(chick, '_score', lambda *_: 4)
    pulses = []
    monkeypatch.setattr(chick, 'walk_pulse', lambda device, angle, ms: pulses.append(ms))
    for airborne in (False, True):
        assert chick._pick_up(ui, spec, (-372.388, -351.462, 112.35), 18, 4, 112.35,
                              chick.Timer(150).start(), airborne=airborne) is None
    assert pulses == [1150, 2200]


@pytest.mark.parametrize('airborne, nearby, expected', [(True, False, 5), (False, False, None), (True, True, None)])
def test_t05_10101_confirmed_airborne_seed_at_231cm(monkeypatch, clock, airborne, nearby, expected):
    ui = _transformed()
    spec = minigame_spec(10101)
    target = (-372.388, -351.462, 112.35)
    remaining = [target, (-373.798, -342.842, 112.35)]
    if nearby:
        remaining.append((-370., -354., 112.35))
    frames = [((-368.13, -357.68), 4), ((-368.12, -357.69), 4), ((-370.99, -353.54), 4),
              ((-371.45, -353.34), 5), ((-371.11, -353.37), 5), ((-371.08, -353.36), 5)]

    def replay(**kw):
        for position, count in frames:
            clock.tick(.55)
            ui.minimap.update.return_value.position = position
            ui.device.image = count
            yield None

    ui.loop.side_effect = replay
    monkeypatch.setattr(chick, '_score', lambda ui, _: ui.device.image)
    monkeypatch.setattr(chick, 'walk_pulse', MagicMock())
    assert chick._pick_up(ui, spec, target, 18, 4, 112.35, chick.Timer(150).start(),
                          remaining=remaining, airborne=airborne) == expected
    chick.walk_pulse.assert_called_once()
    ui.device.click.assert_not_called()


class ChickReplay:
    """Run the actual joystick decisions against a separate seed collision and score model."""

    def __init__(self, clock, pid, *, speed=4.2, frame=.55, lag=.35, reject=None, layers=False):
        self.clock = clock
        self.spec = minigame_spec(pid)
        self.seeds = tuple(self.spec.object_world_pos(o) for o in self.spec.objects_by_spawner(6021410))
        # A horizontal timing benchmark projects both the game and the
        # controller onto one floor. Only the layered replay uses 3D input.
        self.remaining = list(self.seeds) if layers else [(x, z, self.spec.pos[2]) for x, z, _ in self.seeds]
        npc = self.spec.object_world_pos(self.spec.objects_by_tag('npc')[0])
        self.pos = (-363.23, -353.42) if pid == 10101 else npc[:2]
        self.speed, self.frame, self.lag = speed, frame, lag
        self.start = clock.now
        self.reject, self.layers = reject, layers
        self.flight = None
        self.pulses, self.flaps = [], []
        self.picked = {}
        self.ui = SimpleNamespace(
            minimap=SimpleNamespace(update=self.fix), loop=self.frames, appear=self.appear,
            device=SimpleNamespace(image=object(), click=self.flap),
            is_in_main=lambda: self.score() == len(self.seeds),
            _mg_is_challenge_hud=lambda: self.score() < len(self.seeds),
            _mg_claim_all_rewards=MagicMock(return_value=DONE),
        )

    def fix(self, *args, **kw):
        return SimpleNamespace(position=self.pos, plane=self.spec.plane, camera=235., local=True,
                               similarity=.98, inlier=.74)

    def appear(self, button):
        return button in (chick.MG_SUBMAP_CHALLENGE_CHECK, chick.CHICK_FLIGHT, chick.CHICK_SEED_LABEL)

    def flap(self, button):
        assert button == chick.CHICK_FLIGHT
        self.flaps.append(self.pos)
        if self.flight is None:
            self.flight = self.clock.now
        else:
            # A descent passes through intermediate seed heights too.
            self.flight = min(self.flight, self.clock.now - 33.)

    def score(self):
        return sum(t <= self.clock.now for t in self.picked.values())

    def advance(self, dt, direction=None):
        # Sweep at 25Hz and test EVERY seed, without knowing the controller's
        # destination. The simplified horizontal replay measures route cost
        # only. The PL10101 layered replay separately models a finite flight.
        n = max(1, math.ceil(dt * 25))
        for _ in range(n):
            step = dt / n
            self.clock.tick(step)
            if self.flight is not None and self.clock.now - self.flight > 35.:
                self.flight = None
            flying = self.layers and self.flight is not None
            if direction is not None:
                distance = (2.7 if flying else self.speed) * step
                self.pos = (self.pos[0] + distance * math.sin(direction),
                            self.pos[1] + distance * math.cos(direction))
            if self.layers:
                # The two observed groups sit on ground at ~106m and
                # ~107m. Rise over 2.6s, hold, then descend near the log.
                floor = 106. if self.pos[0] < -360. else 107.
                elapsed = self.clock.now - self.flight if flying else 0.
                height = floor + 6.4 * min(1., elapsed / 2.6, (35. - elapsed) / 2.)
                position = (*self.pos, height)
            else:
                position = self.pos
            for i, seed in enumerate(self.seeds):
                if i == self.reject or i in self.picked:
                    continue
                if math.dist(position, seed[:len(position)]) <= (1.45 if self.layers else 1.):
                    self.picked[i] = self.clock.now + self.lag

    def walk(self, device, heading, ms):
        self.pulses.append((self.pos, ms))
        self.advance(ms / 1000, math.radians(heading + 232.))

    def frames(self, **kw):
        timeout = kw.get('timeout', 8.)
        timer = timeout if isinstance(timeout, chick.Timer) else chick.Timer(timeout)
        timer.start()
        while not timer.reached() and self.clock.now - self.start < 160.:
            self.advance(self.frame)
            self.ui.device.image = object()
            yield None

    def run(self, monkeypatch):
        monkeypatch.setattr(chick, 'walk_pulse', self.walk)
        monkeypatch.setattr(chick, '_score', lambda ui, total: self.score())
        return chick._collect(self.ui, self.spec, self.remaining)


@pytest.mark.parametrize('pid', [s.id for s in minigame_specs(types=[5])])
@pytest.mark.parametrize('speed,frame', [(4.2, .55), (5.3, .8)])
def test_t05_all_horizontal_routes_use_actual_positions_and_independent_pickups(clock, monkeypatch, pid, speed, frame):
    replay = ChickReplay(clock, pid, speed=speed, frame=frame)
    assert replay.run(monkeypatch) == DONE
    assert replay.score() == len(replay.seeds)
    assert not replay.remaining
    assert replay.clock.now - replay.start < 150.
    replay.ui._mg_claim_all_rewards.assert_called_once_with(replay.spec, require_chest=True)


@pytest.mark.parametrize('frame,lag', [(.4, .35), (.55, 1.), (.8, .35), (1.1, .35)])
def test_t05_10101_flight_then_return_to_the_second_seed_group(clock, monkeypatch, frame, lag):
    replay = ChickReplay(clock, 10101, layers=True, frame=frame, lag=lag)
    assert replay.run(monkeypatch) == DONE
    assert replay.score() == 18 and not replay.remaining
    visits = list(replay.picked)
    # First stack up, the two 112.35m points, then down at the log.
    assert visits[:9] == [0, 7, 6, 5, 8, 4, 3, 2, 1]
    # The long transfer must reach the three low points without
    # taking off early and leaving one underneath the second circuit.
    assert visits[9:12] == [9, 10, 11]
    # Reach the final stack from the ground, then use a single lift to
    # reach all three roof seeds. No extra descent on the far side.
    assert visits[12:] == [12, 13, 14, 15, 16, 17]
    assert len(replay.flaps) == 3
    assert math.dist(replay.flaps[-1], replay.seeds[12][:2]) <= .7
    assert replay.clock.now - replay.start < 150.
    replay.ui._mg_claim_all_rewards.assert_called_once_with(replay.spec, require_chest=True)


@pytest.mark.parametrize('jump', [1, 2, 3])
def test_10101_count_each_layer_of_the_last_stack_before_finishing_the_roof(monkeypatch, jump):
    spec = minigame_spec(10101)
    ui = _transformed()
    seeds = [spec.object_world_pos(o) for o in spec.objects_by_spawner(6021410)]
    ids = {p: i for i, p in enumerate(seeds)}
    ui.minimap.update.return_value.position = (-363.23, -353.42)
    roof = []

    def pickup(ui, spec, target, total, collected, height, budget, **kw):
        ui.minimap.update.return_value.position = target[:2]
        if collected == 11:
            ui.minimap.update.return_value.position = (-345.15, -363.28)
        if collected == 12:
            assert ids[target] == 12 and not kw['airborne']
            return 12 + jump
        if collected >= 15:
            roof.append((ids[target], kw['airborne']))
            if collected == 17:
                return 19  # A missed or impossible final read must not claim gold.
        return collected + 1

    monkeypatch.setattr(chick, '_pick_up', pickup)
    assert chick._collect(ui, spec, seeds) == FAILED
    assert roof == [(15, True), (16, True), (17, True)]
    ui._mg_claim_all_rewards.assert_not_called()


@pytest.mark.parametrize('bad', [None, 'other', 'jp', 'partial', 'no_lift', 'low_roof', 'far', 'second_low'])
def test_10101_at_twelve_avoid_the_tent_wall_and_lift_at_the_remaining_column(monkeypatch, bad):
    spec = minigame_spec(10101)
    remaining = [spec.object_world_pos(o) for o in spec.objects_by_spawner(6021410)][12:]
    here = (-345.15, -363.28, 107.771)
    if bad == 'other':
        spec = minigame_spec(10104)
    elif bad == 'jp':
        monkeypatch.setattr(chick, 'game_lang', lambda: 'jp')
    elif bad == 'partial':
        remaining.pop()
    elif bad == 'no_lift':
        remaining[2] = (-351., -373., 112.116)
    elif bad == 'low_roof':
        remaining[4] = (*remaining[4][:2], 110.1)
    elif bad == 'far':
        here = (-386., -360., 107.771)
    elif bad == 'second_low':
        remaining[4] = (*remaining[4][:2], 107.771)
    assert chick._tent_lift(spec, here, remaining) == (remaining[0] if bad is None else None)


@pytest.mark.parametrize('miss', [4, 9, 12])
def test_t05_10101_airborne_low_or_last_seed_not_paid_is_never_credited(clock, monkeypatch, miss):
    replay = ChickReplay(clock, 10101, layers=True, reject=miss)
    assert replay.run(monkeypatch) == FAILED
    assert replay.score() == 17 and miss not in replay.picked
    assert replay.remaining == [replay.seeds[miss]]
    replay.ui._mg_claim_all_rewards.assert_not_called()


def test_t05_pl10101_one_lift_can_show_an_intermediate_counter_before_the_top(clock, monkeypatch):
    ui = _transformed()
    spec = minigame_spec(10101)
    top = (-368.548, -357.542, 112.35)
    fix = ui.minimap.update.return_value
    fix.position = (-368.13, -357.68)

    def frames(**kw):
        # 10:37:51.399 -> 10:37:52.211. The upper seed is still
        # travelling to the counter when the first two reads agree.
        for value in (3, 4, 4):
            clock.tick(.4)
            ui.device.image = value
            yield None

    ui.loop.side_effect = frames
    monkeypatch.setattr(chick, '_score', lambda ui, _: ui.device.image)
    monkeypatch.setattr(chick, 'walk_pulse', MagicMock())
    assert chick._pick_up(ui, spec, top, 18, 3, 108.836, chick.Timer(150).start(),
                          remaining=[top], same_column=True, rising=True, previous_fix=fix) == 4
    chick.walk_pulse.assert_not_called()
    ui.device.click.assert_not_called()


def test_t05_jp_replies_wrap_to_two_lines_and_are_told_by_their_first_characters(monkeypatch):
    from module.base.lang import set_game_lang
    set_game_lang('jp')
    try:
        ui = _ui()
        ui.is_in_main.return_value = False
        ui.appear.side_effect = lambda btn: btn in (chick.STORY_HIDE, chick.STORY_SKIP)
        ui.loop.side_effect = lambda **kwargs: range(2)
        rows = [SimpleNamespace(ocr_text='キャバードの期待を裏切るわけに', button='accept'),
                SimpleNamespace(ocr_text='はいかないね。', button='tail'),
                SimpleNamespace(ocr_text='ごめん、いまはちょっと用事があ', button='leave'),
                SimpleNamespace(ocr_text='って……', button='tail2')]
        monkeypatch.setattr(chick.OCR_REPLIES, 'detect_and_ocr', lambda image: rows)
        assert not chick._start(ui, 18)
        ui.click_interval.assert_called_once_with('accept', interval=2)
        # another reply never is the accept
        rows[0] = SimpleNamespace(ocr_text='購入する', button='buy')
        ui.click_interval.reset_mock()
        assert not chick._start(ui, 18)
        ui.click_interval.assert_not_called()
    finally:
        set_game_lang('cn')
