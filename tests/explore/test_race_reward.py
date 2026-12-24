"""The nearest physical chest need not be the one selected by the interaction row."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from tasks.explore.minigames import rewards
from tasks.explore.minigames.data import minigame_spec
from tasks.map.world.world import DONE, FAILED
from tests.explore.test_challenge_progress import scored_board


@pytest.mark.parametrize('bad', [
    None, 'ambiguous', 'wild', 'layer', 'hud', 'far', 'unknown', 'closed', 'nonlocal', 'blocked',
    'wrong_plane', 'no_prompt', 'jp', 'other_tag',
])
def test_12039_coasted_gold_approach_needs_a_single_verified_chest(monkeypatch, bad):
    from tasks.chest import indicator
    from tasks.explore.minigames import camps
    from tasks.map.route.walk import load_walk

    spec = minigame_spec(12039)
    ui = scored_board(spec)
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    ui.minimap.position = (414.5, 209.45) if bad == 'far' else (414.86, 209.45)
    ui.minimap.update = lambda *a, **k: SimpleNamespace(
        position=ui.minimap.position, local=bad != 'nonlocal', similarity=.95, inlier=.8,
        plane=101000 if bad == 'wrong_plane' else 100000)
    ui._mg_move_to = lambda *a, **k: True
    ui._has_nav_context = lambda: True
    ui.is_mounted = ui.is_flying = ui.is_combo = ui.is_auto_fighting = lambda: False
    ui._mg_is_challenge_hud = lambda: bad == 'hud'
    ui.nav_flight_clear_of_gates = lambda *a: bad != 'blocked'
    ui.nav_gate_at = lambda *a: bad == 'closed'
    ui.nav_walk = load_walk
    ui.interact_until_gone = Mock(side_effect=AssertionError)
    monkeypatch.setattr(camps, '_protected', lambda _: bad == 'wild')
    monkeypatch.setattr(rewards, 'game_lang', lambda: 'jp' if bad == 'jp' else 'cn')
    if bad == 'layer':
        monkeypatch.setattr('tasks.explore.minigames.cage_route._floor', lambda *args: 202.)
    near = indicator.ChestIndicator((796, 439), 0 if bad == 'unknown' else 1)
    far = indicator.ChestIndicator((1046, 411), 5)
    monkeypatch.setattr(indicator, 'chest_indicators', lambda _: [near, far] + ([near] if bad == 'ambiguous' else []))
    inspect = Mock(return_value=bad != 'no_prompt')
    monkeypatch.setattr(rewards, '_face_isolated_chest', inspect)
    assert rewards.open_reward(ui, spec, 'chest_1' if bad == 'other_tag' else 'chest_2') == (bad is None)
    assert inspect.called == (bad in (None, 'no_prompt'))
    assert ui.chest_count == int(bad is None)


@pytest.mark.parametrize('bad', [
    None, 'silver', 'other_reward', 'nonrace', 'jp', 'popup', 'lost_position', 'remote', 'global', 'weak',
    'drift', 'overlay', 'wrong_plane', 'combat', 'active', 'no_icon', 'lost_icon', 'missing', 'single',
    'wrong_number', 'switch', 'frozen', 'reencoded',
])
@pytest.mark.parametrize('pid', [10048, 12039])
def test_twice_confirmed_race_or_herd_drop_near_the_finish(monkeypatch, bad, pid):
    spec = minigame_spec(pid)
    position_at_lid = (-645.33, -129.07) if pid == 10048 else (415.40, 210.07)
    if bad == 'other_reward':
        spec = replace(spec, reward='6001301|6001201|6001503')
    if bad == 'nonrace':
        spec = replace(spec, type=12)
    monkeypatch.setattr(rewards, 'game_lang', lambda: 'jp' if bad == 'jp' else 'cn')
    ui = scored_board(spec)
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    last = False

    def frames(**kw):
        nonlocal last
        yield
        if bad == 'single':
            return
        last = True
        if bad != 'frozen':
            ui.device.image[358:375, 620:651] = 8 if bad == 'reencoded' else 148
        yield

    def locate(*args, **kw):
        position = position_at_lid
        if last:
            x, z = position
            position = {'lost_position': None, 'remote': (x - 6., z), 'drift': (x + .52, z)}.get(bad, position)
        return SimpleNamespace(plane=101000 if bad == 'wrong_plane' else spec.plane, position=position,
                               local=bad != 'global', similarity=.58 if bad == 'weak' else .89, inlier=.82)

    ui.loop = frames
    ui.minimap.update = locate
    ui.is_in_main = lambda: not (bad == 'overlay' and last)
    ui.is_field_combat = lambda: bad == 'combat'
    ui._mg_is_challenge_hud = lambda: bad == 'active'
    ui.appear = lambda a: ((a == rewards.MG_RACE_CRYSTAL and bad != 'no_icon' and not (bad == 'lost_icon' and last))
                           or (a == rewards.POPUP_CONFIRM and bad == 'popup'))
    amount = {'missing': '', 'wrong_number': '115', 'silver': '10'}.get(bad, '15')
    monkeypatch.setattr(rewards.OCR_RACE_CRYSTALS, 'ocr_single_line',
                        lambda _: '10' if bad == 'switch' and last else amount)
    slots = [spec.object_world_pos(o) for o in spec.objects_by_tag('chest_0', 'chest_1', 'chest_2')]
    expected = {None: 'chest_2', 'silver': 'chest_1'}.get(bad)
    assert rewards._race_reward_tier(ui, spec, slots) == expected


@pytest.mark.parametrize('case', ['gold', 'stale', 'silver', 'unknown', 'two'])
def test_10048_count_actual_openings_and_resolve_ambiguous_stance(monkeypatch, case):
    spec = minigame_spec(10048)
    ui = scored_board(spec)
    ui.minimap.position = (-645.3, -129.)
    ui.appear = lambda a: a == rewards.MG_RACE_CRYSTAL and case == 'stale'

    def opened(ui, spec, tag, **kw):
        if tag != ('chest_2' if case == 'silver' else 'chest_1'):
            return False
        ui.chest_count += 2 if case == 'two' else 1
        return True

    monkeypatch.setattr(rewards, 'open_reward', opened)
    tier = Mock(return_value={'silver': 'chest_1', 'unknown': None}.get(case, 'chest_2'))
    monkeypatch.setattr(rewards, '_race_reward_tier', tier)
    assert rewards.claim_scored_rewards(ui, spec) == (DONE if case == 'gold' else FAILED)
    assert tier.call_count == int(case not in ('stale', 'two'))
    assert ui.chest_count == (2 if case == 'two' else 1)
    assert getattr(ui, '_mg_race_gold', None) == (spec.id if case == 'gold' else None)


@pytest.mark.parametrize('bad', [
    None, 'stale', 'silver', 'other_finish', 'partial', 'no_claim', 'stale_icon', 'ambiguous', 'no_result',
])
@pytest.mark.usefixtures('slow_looks')
def test_verified_gold_outweighs_a_late_local_clock_only_for_this_run(monkeypatch, clock, bad):
    from tasks.explore.minigames import race

    spec = minigame_spec(10048)
    ui = scored_board(spec)
    ui.minimap.position = (-645.3, -129.)
    ui._mg_race_gold = spec.id
    ui.is_mounted = ui.is_flying = lambda: False
    ui.appear = lambda a: a == rewards.MG_RACE_CRYSTAL and bad == 'stale_icon'
    monkeypatch.setattr(race, '_start', lambda *_: True)
    monkeypatch.setattr(race, '_wait_clock', lambda ui, spec, course: float(course.limit))
    monkeypatch.setattr(race, '_active', lambda _: False)
    monkeypatch.setattr(race, '_race', lambda *args: clock.tick(51.) or bad != 'partial')
    monkeypatch.setattr(rewards, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(rewards, '_race_reward_tier', lambda *args: (
        None if bad == 'stale' else 'chest_1' if bad == 'silver' else 'chest_2'))

    def opened(ui, spec, tag, **kw):
        if tag != 'chest_2' or bad == 'no_claim':
            return False
        ui.chest_count += 2 if bad == 'ambiguous' else 1
        return True

    def collect(s, require_chest):
        result = rewards.claim_scored_rewards(ui, s)
        if bad == 'other_finish':
            ui._mg_race_gold = 10039
        return FAILED if bad == 'no_result' else result

    monkeypatch.setattr(rewards, 'open_reward', opened)
    ui._mg_claim_all_rewards = Mock(side_effect=collect)
    assert race.mount_race(ui, spec) == (DONE if bad is None else FAILED)
    if bad == 'partial':
        ui._mg_claim_all_rewards.assert_not_called()
    else:
        assert ui._mg_race_gold is None
