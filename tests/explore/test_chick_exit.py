"""The bright tree behind the seed objective must not send a live round to generic recovery."""
from unittest.mock import Mock

import pytest
from alasio.base.exception import GameStuckError, GameTooManyClickError

from tasks.explore.minigames import chick
from tasks.explore.minigames.data import minigame_spec
from tasks.map.world.world import FAILED
from tests.explore.test_minigame_chick import _ui


@pytest.mark.parametrize('bad', [
    None, 'header', 'flight', 'other_course', 'jp', 'weak', 'wrong_total', 'only_one',
])
def test_11027_white_label_on_a_tree_needs_both_controls_and_an_exact_count(monkeypatch, bad):
    ui = _ui()
    ui._mg_chick_course = 10101 if bad == 'other_course' else 11027
    available = {chick.CHICK_FLIGHT, chick.MG_SUBMAP_CHALLENGE_CHECK}
    if bad == 'header':
        available.remove(chick.MG_SUBMAP_CHALLENGE_CHECK)
    if bad == 'flight':
        available.remove(chick.CHICK_FLIGHT)
    ui.appear.side_effect = lambda button: button in available
    ui.match_white.return_value = bad != 'weak'
    ui.loop.side_effect = lambda **kw: range(1 if bad == 'only_one' else 2)
    monkeypatch.setattr(chick, 'game_lang', lambda: 'jp' if bad == 'jp' else 'cn')
    monkeypatch.setattr(chick.OCR_WORLD_SEEDS, 'ocr_single_line', lambda _: '0/19' if bad == 'wrong_total' else '0/18')
    # Without the white label (other course, jp, weak match) the flight button, the heading and the exact
    # seed counter still identify the running course (12-19 20011 16:32: label and restart row over white)
    assert chick._start(ui, 18) == (bad in (None, 'other_course', 'jp', 'weak'))
    if bad is None:
        ui.match_white.assert_called_with(chick.CHICK_SEED_LABEL, threshold=190, similarity=.85)
    ui.device.click.assert_not_called()
    ui.device.key_back.assert_not_called()


@pytest.mark.parametrize('error', [GameStuckError, GameTooManyClickError, None])
@pytest.mark.parametrize('bad', ['one_world', 'popup', 'flight', 'active', None])
@pytest.mark.usefixtures('slow_looks')
def test_interrupted_chick_waits_for_world_without_pressing_back(monkeypatch, error, bad):
    ui = _ui()
    ui.phase = 'round'
    ui.is_in_main.side_effect = lambda: ui.phase == 'world'
    ui._mg_is_challenge_hud.side_effect = lambda: bad == 'active'

    def appear(button):
        if ui.phase == 'round':
            return button in (chick.CHICK_SEED_LABEL, chick.CHICK_FLIGHT)
        return (bad == 'popup' and button == chick.POPUP_CONFIRM) or (bad == 'flight' and button == chick.CHICK_FLIGHT)

    def frames(**kw):
        for ui.phase in ['round', 'world'] + ([] if bad == 'one_world' else ['world']):
            yield

    ui.loop.side_effect = frames
    ui.appear.side_effect = appear
    monkeypatch.setattr(chick, '_engage', lambda *args: True)
    monkeypatch.setattr(chick.OCR_CHICK_TIME, 'ocr_single_line', lambda _: '01:55')
    monkeypatch.setattr(chick, '_start', lambda *args: True)
    monkeypatch.setattr(chick, '_collect', Mock(return_value=FAILED, side_effect=error))
    assert chick.chick_seeds(ui, minigame_spec(10106)) == FAILED
    assert ui._mg_exit_unresolved == (bad is not None)
    assert ui._mg_chick_course is None
    ui.device.screenshot_interval_set.assert_called_with()
    ui.device.click.assert_not_called()
    ui.device.key_back.assert_not_called()
    ui._mg_claim_all_rewards.assert_not_called()


@pytest.mark.parametrize('bad', [None, 'wrong_board', 'jp', 'weak', 'missing', 'frozen', 'popup'])
def test_20010_covered_counter_can_only_wait_for_a_real_decrement(monkeypatch, clock, bad):
    ui = _ui()
    ui._mg_chick_course = 10106 if bad == 'wrong_board' else 20010
    ui.is_in_main.return_value = False
    ui.appear.side_effect = lambda button: ((button == chick.CHICK_FLIGHT and bad != 'missing')
                                            or (button == chick.POPUP_CONFIRM and bad == 'popup'))
    ui.match_white.return_value = bad != 'weak'
    monkeypatch.setattr(chick, 'game_lang', lambda: 'jp' if bad == 'jp' else 'cn')
    times = iter(['01:13', '01:13' if bad == 'frozen' else '01:10'])
    monkeypatch.setattr(chick.OCR_CHICK_TIME, 'ocr_single_line', lambda _: next(times))

    def frames(**kw):
        for _ in range(2):
            clock.tick(3.2)
            yield

    ui.loop.side_effect = frames
    assert not chick._wait_for_end(ui)
    assert ui.device.stuck_record_clear.call_count == int(bad is None)
    ui.device.click.assert_not_called()
    ui.device.key_back.assert_not_called()
