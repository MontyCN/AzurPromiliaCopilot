"""PL10106: preserve the first ascent and a genuine transfer, stop a failed sequence at 6/19."""
import math
from dataclasses import replace
from unittest.mock import Mock, call

import pytest

from tasks.explore.minigames import chick, chick_ascent
from tasks.explore.minigames.data import minigame_spec
from tasks.map.world.world import FAILED
from tests.explore.test_minigame_chick import _transformed


def _layout():
    spec = minigame_spec(10106)
    return spec, [spec.object_world_pos(o) for o in spec.objects_by_tag('zz') if o.spawner == 6021410]


@pytest.mark.parametrize('bad', [
    None, 'jp', 'other', 'total', 'changed', 'pad', 'same_column', 'before', 'after', 'high_layer', 'other_seed',
    'later_stack', 'far_column', 'flat', 'duplicate',
])
def test_stop_is_specific_to_the_unverified_upper_crossing(monkeypatch, bad):
    spec, seeds = _layout()
    assert len(seeds) == 19
    assert len({p[:2] for p in seeds[:3]}) == 1
    pad = spec.object_world_pos(spec.objects_by_tag('mushroom')[0])
    assert math.dist(pad[:2], seeds[5][:2]) == pytest.approx(.953, abs=.001)
    assert min(p[2] for p in seeds[6:]) == 162.795  # The last column also has a much lower seed.
    height, total = seeds[5][2], 19
    remaining = seeds[6:]
    if bad == 'jp':
        monkeypatch.setattr(chick_ascent, 'game_lang', lambda: 'jp')
    if bad == 'other':
        spec = minigame_spec(10101)
    if bad == 'total':
        total = 18
    if bad == 'changed':
        spec = replace(spec, type=26)
    if bad == 'pad':
        spec = replace(spec, objects=tuple(o for o in spec.objects if o.tag != 'mushroom'))
    if bad == 'before':
        remaining = seeds[5:]
    if bad == 'after':
        remaining = seeds[8:] + [seeds[6]]
    if bad == 'high_layer':
        height = seeds[7][2]
    if bad == 'flat':
        remaining = [(x, z, height) for x, z, _ in remaining]
    if bad == 'duplicate':
        remaining[-1] = remaining[-2]
    if bad == 'other_seed':
        remaining[-1] = seeds[4]
    candidates = {'same_column': seeds[1:3], 'later_stack': seeds[9:10], 'far_column': seeds[16:19]}
    for dest in candidates.get(bad, seeds[6:9]):
        assert chick_ascent.would_repeat_unverified_lift(spec, remaining, dest, height, total) is (bad is None)


@pytest.mark.parametrize('advanced', [False, True])
def test_actual_first_stack_and_sixth_seed_never_stop_the_first_high_attempt(monkeypatch, clock, advanced):
    spec, seeds = _layout()
    ui = _transformed()
    fix = ui.minimap.update.return_value
    fix.position, fix.camera = (-340.37, -6.62), 74.
    ui.device.image = object()
    ui.score = 0
    before = (-338.93, 1.16)
    sixth = (-320.09, 4.56)
    high = (-338.91, -2.97)
    # Pairs mirror the measured horizontal fixes, not simulated height
    # gains. Only the displayed score can advance the column.
    stages = [
        [(fix.position, 0), (before, 1)],
        [(before, 1), (before, 3)],
        [(before, 3), ((-334.08, -1.54), 4)],
        [((-334.08, -1.54), 4), ((-330.39, .43), 5)],
        [((-330.39, .43), 5), ((-325.04, 2.42), 5), (sixth, 6)],
        [(sixth, 6), ((-324.29, 2.56), 6), ((-328.5, 1.15), 6), ((-331.33, -.2), 6),
         ((-334.54, -.96), 6), ((-336.91, -1.65), 6), (high, 6)],
    ]
    if advanced:
        stages[-1] += [(high, 7)]
        # Reaching the next attempt proves that the new score was honored.
        stages.append([])
    else:
        stages[-1] += [(high, 6)] * 5
    stages.append([(high, 7 if advanced else 6)])  # _can_change_target
    stages.append([(high, 7 if advanced else 6)])  # _course_running before the wait
    frame_sets = iter(stages)
    attempts, taps = [], []
    original = chick._pick_up

    def frames(**kwargs):
        for pos, value in next(frame_sets):
            for _ in range(2):
                clock.tick(.7)
                ui.device.image = object()
                ui.score = value
                fix.position = pos
                yield None

    def visit(main, layout, target, total, collected, *args, **kwargs):
        attempts.append((seeds.index(target), collected))
        if advanced and collected == 7:
            return None
        return original(main, layout, target, total, collected, *args, **kwargs)

    def toggle(button):
        assert button == chick.CHICK_FLIGHT
        taps.append((ui.score, fix.position))

    ui.device.click.side_effect = toggle
    ui.loop.side_effect = frames
    monkeypatch.setattr(chick, '_pick_up', visit)
    monkeypatch.setattr(chick, 'walk_pulse', Mock())
    monkeypatch.setattr(chick, '_score', lambda *_: ui.score)
    monkeypatch.setattr(chick, '_start', lambda *_: True)
    monkeypatch.setattr(chick, '_engage', lambda *_: True)
    monkeypatch.setattr(chick, '_wait_for_end', Mock())
    monkeypatch.setattr(chick_ascent, 'would_repeat_unverified_lift',
                        Mock(wraps=chick_ascent.would_repeat_unverified_lift))
    assert chick.chick_seeds(ui, spec) == FAILED
    assert attempts[:6] == [(0, 0), (1, 1), (3, 3), (4, 4), (5, 5), (7, 6)]
    assert taps == [(1, before), (6, high)]
    if not advanced:
        assert len(attempts) == 6
        chick_ascent.would_repeat_unverified_lift.assert_called_once_with(spec, seeds[6:], seeds[7], seeds[5][2], 19)
    else:
        assert len(attempts) == 7 and attempts[-1][1] == 7
        chick_ascent.would_repeat_unverified_lift.assert_not_called()
    chick._wait_for_end.assert_called_once_with(ui)
    assert ui.device.screenshot_interval_set.call_args_list == [call(.3), call()]
    ui.device.click_record_clear.assert_not_called()
    # Only the dialogue taps and the flights before a verified seed leave the click guard.
    removed = ui.device.click_record_remove.call_args_list
    assert removed[0] == call('STORY_SCENE_LINE')
    assert removed[1:] == [call('CHICK_FLIGHT')] * (len(removed) - 1) and len(removed) > 1
    ui.device.key_back.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()
