"""T02 finish: the world after the last pickup, the CLEARED screen, and finish chests left for a later visit."""
import math
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from tasks.explore.minigames import race, race_finish, race_pilot
from tasks.explore.minigames.data import minigame_spec
from tasks.map.route.record import RouteRecord
from tasks.map.world.world import DONE, FAILED
from tests.explore.test_race_pilot import Rider


class Record(RouteRecord):
    def __init__(self):
        self.entries = {}
        self.saved = 0

    def save(self, now=None):
        self.saved += 1


def _screens(frames):
    """A ui that shows one screen per frame: 'world', 'race', 'cleared', 'banner' or 'popup'."""
    ui = MagicMock()
    shown = iter(frames)
    state = {'now': None}

    def loop(**kw):
        for screen in shown:
            state['now'] = screen
            yield None

    ui.loop.side_effect = loop
    ui.is_in_main.side_effect = lambda: state['now'] in ('world', 'race')
    ui._mg_is_challenge_hud.side_effect = lambda: state['now'] == 'race'
    ui.match_white.return_value = False

    def appear(button, **kw):
        if button is race.POPUP_CONFIRM:
            return state['now'] == 'popup'
        if button in (race_finish.MG_RACE_CLEARED, race_finish.MG_RACE_RESULT_EXIT):
            return state['now'] == 'cleared'
        return False

    ui.appear.side_effect = appear
    return ui


@pytest.mark.usefixtures('slow_looks')
def test_level_up_banner_and_toast_are_waited_out_without_a_tap():
    # PL12081, 09:12:24-28: race HUD gone, banner over the world, then the plain world
    ui = _screens(['race', 'banner', 'banner', 'banner', 'world', 'world'])
    assert race_finish.wait_finish(ui, minigame_spec(12081))
    ui.device.click.assert_not_called()


@pytest.mark.usefixtures('slow_looks')
def test_cleared_screen_is_left_by_its_exit_after_two_frames():
    # PL10053, 09:07:59: CHALLENGE CLEARED with 结算退出 / 重新挑战
    ui = _screens(['cleared', 'cleared', 'cleared', 'world', 'world'])
    assert race_finish.wait_finish(ui, minigame_spec(10053))
    ui.device.click.assert_called_once_with(race_finish.MG_RACE_RESULT_EXIT)


@pytest.mark.parametrize('frames', [['cleared'] + ['popup'] * 3, ['banner'] * 60, ['race'] * 60])
def test_no_world_after_the_finish_is_no_claim(frames):
    ui = _screens(frames)
    assert not race_finish.wait_finish(ui, minigame_spec(12081))


def test_two_quick_looks_without_the_race_hud_are_no_finish():
    # The HUD is hard to read over bright water for a moment, a look takes 0.3 s
    assert not race_finish.wait_finish(_screens(['race', 'world', 'world']), minigame_spec(12081))


def _claiming_ui(opened, gold_drop=False):
    ui = MagicMock()
    ui.chest_count = 0
    ui._active_route_record = Record()

    def claim(spec, require_chest):
        ui.chest_count += opened
        if gold_drop:
            ui._mg_race_gold = spec.id
        return DONE if opened else FAILED

    ui._mg_claim_all_rewards.side_effect = claim
    return ui


@pytest.mark.parametrize('gold,drop,expected', [(True, False, DONE), (False, False, FAILED), (False, True, DONE)])
def test_finish_claims_chests_and_only_gold_counts_three_stars(gold, drop, expected):
    spec = minigame_spec(12081)
    ui = _claiming_ui(3, gold_drop=drop)
    race_finish.remember_finish(ui, spec, gold)
    assert race_finish.pending_finish(ui, spec) == ('gold' if gold else 'cleared')
    assert race_finish.claim_finish(ui, spec, gold) == expected
    # Opened chests do not come back
    assert race_finish.pending_finish(ui, spec) is None


def test_finished_race_with_chests_left_is_claimed_without_racing(monkeypatch):
    spec = minigame_spec(12081)
    ui = _claiming_ui(3)
    race_finish.remember_finish(ui, spec, True)
    ui._mg_move_to.return_value = True
    started = MagicMock()
    monkeypatch.setattr(race, '_start', started)
    assert race.mount_race(ui, spec) == DONE
    started.assert_not_called()
    gold_chest = spec.object_world_pos(spec.objects_by_tag('chest_2')[0])
    assert ui._mg_move_to.call_args.args[1] == gold_chest
    assert race_finish.pending_finish(ui, spec) is None


def test_finish_with_nothing_left_races_again_next_time(monkeypatch):
    spec = minigame_spec(12081)
    ui = _claiming_ui(0)
    race_finish.remember_finish(ui, spec, True)
    ui._mg_move_to.return_value = True
    assert race.mount_race(ui, spec) == FAILED
    assert race_finish.pending_finish(ui, spec) is None


def test_done_entry_or_no_record_has_nothing_pending():
    spec = minigame_spec(12081)
    ui = _claiming_ui(3)
    race_finish.remember_finish(ui, spec, True)
    ui._active_route_record.entries[spec.to_route_target().key]['status'] = DONE
    assert race_finish.pending_finish(ui, spec) is None
    assert race_finish.pending_finish(SimpleNamespace(), spec) is None


def test_pilot_counts_a_finish_behind_the_level_up_banner(clock, monkeypatch):
    # PL12081: 13/14 read, the last pickup cleared the HUD before the next read, then the banner
    rider = Rider(clock, 12081)
    total = len(rider.course.seeds)
    seen = {'gone': None}

    def hud():
        if rider.count >= total and seen['gone'] is None:
            seen['gone'] = rider.frame
        return rider.count < total

    rider.ui._mg_is_challenge_hud = hud
    rider.ui.is_in_main = lambda: seen['gone'] is None or rider.frame <= seen['gone'] + 1
    monkeypatch.setattr(race.OCR_SEEDS, 'ocr_single_line',
                        lambda _: (min(rider.count, total - 1), total - min(rider.count, total - 1), total))
    monkeypatch.setattr(race_pilot, 'read_markers', rider.markers)
    monkeypatch.setattr(race_pilot, 'fly_pulse', rider.pulse)
    from alasio.base.timer import Timer

    assert race_pilot.Pilot(rider.ui, rider.course, Timer(rider.course.limit).start(), rider).run()
    assert rider.count == total


def test_pilot_still_fails_on_a_screen_change_mid_course(clock, monkeypatch):
    rider = Rider(clock, 12081)
    rider.ui.is_in_main = lambda: rider.count < 5
    monkeypatch.setattr(race.OCR_SEEDS, 'ocr_single_line', rider.score)
    monkeypatch.setattr(race_pilot, 'read_markers', rider.markers)
    monkeypatch.setattr(race_pilot, 'fly_pulse', rider.pulse)
    from alasio.base.timer import Timer

    assert not race_pilot.Pilot(rider.ui, rider.course, Timer(rider.course.limit).start(), rider).run()
    assert rider.count == 5


def _at_sign(ui, spec, monkeypatch):
    course = race.Course.from_spec(spec)
    def start(ui, *a):
        ui._mg_race_sign = None
        return False

    monkeypatch.setattr(race, '_start', start)
    ui.is_in_main.return_value = True
    ui.appear.return_value = False
    ui.is_field_combat.return_value = False
    ui._mg_is_challenge_hud.return_value = False
    ui.match_white.return_value = False
    ui.minimap.update.return_value = SimpleNamespace(position=course.entrance[:2], local=True,
                                                     similarity=.95, inlier=.8)
    ui._mg_move_to.return_value = True


def test_sign_without_a_prompt_leaves_the_record_and_the_finish_alone(monkeypatch):
    # PL20018 17:59 and PL10107 22:34: no prompt at the sign; neither had finished, yet missing finish
    # chests were taken as a race completed earlier. Only the drawer's medals or the panel tell that.
    spec = minigame_spec(12081)
    ui = _claiming_ui(3)
    _at_sign(ui, spec, monkeypatch)
    assert race.mount_race(ui, spec) == FAILED
    ui._mg_move_to.assert_not_called()
    assert spec.to_route_target().key not in ui._active_route_record.entries


def test_failed_start_away_from_the_sign_does_not_fly_to_the_finish(monkeypatch):
    spec = minigame_spec(12081)
    ui = _claiming_ui(3)
    _at_sign(ui, spec, monkeypatch)
    ui.minimap.update.return_value = SimpleNamespace(position=(0., 0.), local=True, similarity=.95, inlier=.8)
    assert race.mount_race(ui, spec) == FAILED
    ui._mg_move_to.assert_not_called()


@pytest.mark.parametrize('tag', ['chest_2', 'chest_0'])
def test_race_chest_without_a_row_is_faced_from_the_free_side(tag):
    # PL12081 11:38:55: beside the gold chest, facing away, no row; PL10077 12:15: on the bronze lid
    from tasks.explore.minigames import rewards

    spec = minigame_spec(12081)
    pos = spec.object_world_pos(spec.objects_by_tag(tag)[0])
    others = [spec.object_world_pos(o)[:2] for o in spec.objects_by_tag('chest_2', 'chest_1', 'chest_0')
              if spec.object_world_pos(o) != pos]
    ui = MagicMock()
    ui.chest_count = 0
    ui._mg_move_to.return_value = True
    ui.is_in_main.return_value = True
    ui.is_field_combat.return_value = False
    ui.appear.return_value = False
    # Arrived on the side away from the other tiers, as open_reward walks there for gold
    ring = [(pos[0] + 1.2 * math.cos(i * math.pi / 12), pos[1] + 1.2 * math.sin(i * math.pi / 12)) for i in range(24)]
    here = max(ring, key=lambda p: min(math.dist(p, other) for other in others))
    ui.minimap.position = here
    ui.minimap.update.return_value = SimpleNamespace(position=here, similarity=.95, inlier=.8)
    ui.loop.side_effect = lambda **kw: iter(range(3))
    ui.interact_rows.return_value = []
    ui.interact_until_gone.side_effect = [False, True]
    assert rewards.open_reward(ui, spec, tag)
    side = ui._mg_move_to.call_args.args[1]
    assert abs(math.dist(side[:2], pos[:2]) - 1.4) < .01
    assert min(math.dist(side[:2], other) for other in others) > 2.
    ui._mg_face_nearby.assert_called_once_with(pos)


def test_race_chest_retry_stops_on_a_popup():
    from tasks.explore.minigames import rewards

    spec = minigame_spec(12081)
    ui = MagicMock()
    ui.is_in_main.return_value = True
    ui.is_field_combat.return_value = False
    ui.appear.side_effect = lambda button, **kw: button is rewards.POPUP_CONFIRM
    pos = spec.object_world_pos(spec.objects_by_tag('chest_1')[0])
    assert not rewards._face_race_chest(ui, spec, 'chest_1', pos)
    ui._mg_move_to.assert_not_called()

