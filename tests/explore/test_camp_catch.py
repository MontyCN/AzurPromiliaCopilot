"""CN guarded chests of passive wild kibo: 星结 the guards, never an attack, and log what the chest does."""
import time
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from tasks.explore.minigames import camp_catch, camp_roster, camps
from tasks.explore.minigames.camp_catch import ChestState, catch_camp_guards
from tasks.explore.minigames.camp_labels import CONFIRMED, EMPTY, PENDING, UNKNOWN, Reading
from tasks.explore.minigames.data import minigame_spec
from tasks.kibo.catch import wild_fly_sweep
from tasks.map.world.world import DONE, FAILED, SKIP

RAMS = Reading(CONFIRMED, ((500038, 22, 869, 165, 21), (500039, 23, 520, 177, 14)))
SEALED = ChestState(0, 1, True)
OPEN = ChestState(1, 1, False)


@pytest.fixture(autouse=True)
def cn(monkeypatch):
    monkeypatch.setattr(camp_roster, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(camps, 'game_lang', lambda: 'cn')


def _camp(monkeypatch, pl=10311, readings=(), results=(), special=None, chest=None):
    """
    Args:
        readings: What read_guards returns, one after the other, then EMPTY
        results: What catch() returns, one after the other
        special: special_near() of each approach, None for none
        chest: callable(caught) -> ChestState
    """
    spec = minigame_spec(pl)
    roster = camp_roster.camp_roster(spec)
    reward = spec.object_world_pos(spec.objects_by_spawner(50030)[0])
    guard = spec.object_world_pos(spec.objects_by_spawner(99010, 99016)[0])
    ui = SimpleNamespace(caught=0, chest_count=0)
    ui.config = SimpleNamespace(
        cross_get=lambda task, group, arg, default: {('KiboCatch', 'CardReserve'): 5}[task, arg])
    ui.device = SimpleNamespace(image=np.zeros((720, 1280, 3), np.uint8))
    ui.is_in_main = lambda: True
    ui.appear = lambda *a, **k: False
    ui.is_field_combat = ui.is_combo = ui.is_auto_fighting = lambda: False
    ui.minimap = SimpleNamespace(update=lambda *a, **k: SimpleNamespace(
        position=reward[:2], similarity=.95, inlier=.7))
    ui.joystick = SimpleNamespace(camera_turn=Mock())
    ui.camera_set = Mock()
    ui._mg_settle = Mock()
    ui._mg_move_to = Mock()
    ui.follower_state = Mock(return_value='out')
    ui.follower_set = Mock(return_value=True)
    queue = list(results)

    def catch(**kwargs):
        result = queue.pop(0)
        ui.caught += result == 'caught'
        return result

    ui.catch = Mock(side_effect=catch)
    state = chest or (lambda caught: SEALED)
    ui.interact_rows = lambda keyword: [object()] * state(ui.caught).rows
    ui.interact_until_gone = Mock(return_value=True)
    ui.field_fight = Mock()
    seen = list(readings)
    monkeypatch.setattr(camp_catch, 'read_guards', lambda ui, reader: seen.pop(0) if seen else Reading(EMPTY))
    specials = list(special) if special else []
    monkeypatch.setattr(camp_catch, 'special_near', Mock(side_effect=lambda *a: specials.pop(0) if specials else None))
    monkeypatch.setattr(camp_catch, 'chest_state', lambda ui: state(ui.caught))
    monkeypatch.setattr(camps, 'enemy_bars', lambda image: [])
    monkeypatch.setattr(camp_catch, 'enemy_bars', lambda image: [])
    return ui, spec, roster, reward, guard


def _run(ui, spec, roster, reward, guard):
    return catch_camp_guards(ui, spec, roster, reward, guard, time.monotonic() + 170.)


def test_three_catches_then_an_open_chest_is_done_with_the_cheapest_card_above_the_reserve(monkeypatch):
    camp = _camp(monkeypatch, readings=[RAMS] * 6, results=['caught'] * 3,
                 chest=lambda caught: OPEN if caught == 3 else SEALED)
    ui = camp[0]
    assert _run(*camp) == DONE
    assert ui.catch.call_count == 3 and ui.chest_count == 1
    for call in ui.catch.call_args_list:
        assert call.kwargs == {'card': 'cheapest', 'reserve': 5, 'throws': 3, 'step_up': False}
    # The census and the big map before every approach, never a fight.
    assert camp_catch.special_near.call_count == 3
    ui.field_fight.assert_not_called()
    # The follower walked off before the first throw and came back after.
    assert [call.args for call in ui.follower_set.call_args_list] == [(False,), (True,)]


def test_sealed_chest_after_the_whole_group_is_caught_stops_the_catch_path(monkeypatch):
    camp = _camp(monkeypatch, readings=[RAMS] * 6, results=['caught'] * 3)
    ui = camp[0]
    assert _run(*camp) == FAILED
    assert ui.catch.call_count == 3 and ui.chest_count == 0
    # Looked around twice for the rest before deciding the group was gone.
    assert ui.joystick.camera_turn.call_count == 2
    assert 'still sealed' in ui._mg_camp_catch_stop
    # The next camp of the run neither throws nor fights.
    other = _camp(monkeypatch, pl=20288, readings=[RAMS] * 2, results=['caught'])
    other[0]._mg_camp_catch_stop = ui._mg_camp_catch_stop
    assert _run(*other) == FAILED
    other[0].catch.assert_not_called()
    other[0].field_fight.assert_not_called()


def test_a_sealed_chest_with_part_of_the_group_caught_does_not_stop_the_path(monkeypatch):
    camp = _camp(monkeypatch, readings=[RAMS] * 2, results=['caught'])
    ui = camp[0]
    assert _run(*camp) == FAILED
    assert not getattr(ui, '_mg_camp_catch_stop', None)


@pytest.mark.parametrize('result', ['no_card', 'box_full', 'card_unreadable'])
def test_no_card_above_the_reserve_or_a_full_box_stops_and_reports(monkeypatch, result):
    camp = _camp(monkeypatch, readings=[RAMS] * 4, results=[result])
    ui = camp[0]
    assert _run(*camp) == FAILED
    assert ui.catch.call_count == 1 and ui._mg_camp_catch_stop == camp_catch.STOPS[result]


def test_special_kibo_near_the_camp_ends_the_visit_before_a_throw(monkeypatch):
    camp = _camp(monkeypatch, readings=[RAMS] * 4, results=['caught'], special=['special_kibo marker within 40 m'])
    assert _run(*camp) == SKIP
    camp[0].catch.assert_not_called()


def test_a_special_kibo_seen_at_the_second_approach_still_ends_the_visit(monkeypatch):
    camp = _camp(monkeypatch, readings=[RAMS] * 4, results=['caught', 'caught'],
                 special=[None, 'special kibo in the census near the camp'])
    assert _run(*camp) == SKIP
    assert camp[0].catch.call_count == 1


@pytest.mark.parametrize('reading', [Reading(UNKNOWN), Reading(PENDING, RAMS.guards)])
def test_an_unknown_tag_or_a_single_sighting_is_no_throw(monkeypatch, reading):
    camp = _camp(monkeypatch, readings=[reading])
    assert _run(*camp) == SKIP
    camp[0].catch.assert_not_called()
    camp_catch.special_near.assert_not_called()


def test_tags_must_be_confirmed_again_after_the_big_map(monkeypatch):
    camp = _camp(monkeypatch, readings=[RAMS, Reading(UNKNOWN)])
    assert _run(*camp) == SKIP
    camp[0].catch.assert_not_called()


def test_no_guard_in_view_leaves_the_ordinary_approach_to_go_on(monkeypatch):
    camp = _camp(monkeypatch)
    assert _run(*camp) is None
    camp[0].catch.assert_not_called()
    camp[0].follower_set.assert_not_called()
    camp_catch.special_near.assert_not_called()


def test_a_fight_or_a_popup_is_no_place_for_star_link(monkeypatch):
    camp = _camp(monkeypatch, readings=[RAMS] * 2, results=['caught'])
    ui = camp[0]
    ui.is_field_combat = lambda: True
    assert _run(*camp) == SKIP
    ui.catch.assert_not_called()
    ui.field_fight.assert_not_called()


def test_plateless_guards_are_swept_for_by_their_rate(monkeypatch):
    # PL20281: 啵啵丁 has no card icon on its plate.
    camp = _camp(monkeypatch, pl=20281, readings=[Reading(CONFIRMED, ((500357, 40, 600, 200, 16),))] * 2,
                 results=['caught'], chest=lambda caught: OPEN if caught else SEALED)
    assert _run(*camp) == DONE
    assert camp[0].catch.call_args.kwargs == {'card': 'cheapest', 'reserve': 5, 'throws': 3, 'step_up': False,
                                              'sweep': wild_fly_sweep, 'use_plates': False}


def test_only_the_fourteen_passive_camps_left_take_the_catch_path(monkeypatch):
    passive = [pl for pl in (10168, 10311, 20281, 20283, 20286, 20288, 20289, 20290, 20291, 20297, 20298, 20307,
                             20313, 20315, 20316) if camp_roster.camp_roster(minigame_spec(pl)).passive]
    assert len(passive) == 14 and 20286 not in passive
    # Members of each group as in world_enemy_group.enemyList: 长尾啾 comes in a pair.
    assert {pl: camp_roster.camp_roster(minigame_spec(pl)).members for pl in passive if pl in (20291, 10311)} == {
        20291: 2, 10311: 3}
    # Monster camps and the bat camp with a chasing member keep their fights.
    for pl in (10234, 20286, 20300):
        assert not camp_roster.camp_roster(minigame_spec(pl)).passive


@pytest.mark.parametrize('catch', [False, True])
@pytest.mark.parametrize('pl', [10311, 20288, 20286, 10234, 20300])
def test_clear_camp_hands_kibo_camps_to_the_defeat_path_and_the_catch_path_only_when_on(monkeypatch, pl, catch):
    from tasks.explore.minigames import camp_defeat

    spec = minigame_spec(pl)
    ui = SimpleNamespace(_mg_dismount=Mock())
    seen = []
    monkeypatch.setattr(camp_catch, 'CATCH_GUARDS', catch)
    monkeypatch.setattr(camp_catch, 'catch_camp_guards',
                        lambda ui, spec, roster, reward, guard, deadline: seen.append(('catch', roster.kind)) or SKIP)
    monkeypatch.setattr(camp_defeat, 'defeat_camp_guards',
                        lambda ui, spec, roster, reward, guard, deadline: seen.append(('defeat', roster.kind)) or SKIP)
    monkeypatch.setattr(camps, '_arrival_bars', lambda *a: False)
    monkeypatch.setattr(camps, '_observe', lambda *a, **k: (FAILED, None))
    outcome = camps.clear_camp(ui, spec)
    kind = camp_roster.camp_roster(spec).kind
    if pl in (10234, 20300):
        assert seen == [] and outcome == FAILED
    elif catch:
        assert seen == [('catch', kind)]
    elif pl == 20286:
        # The chasing bat keeps the bounded fight; no card, no provoke
        assert seen == [] and outcome == FAILED
    else:
        assert seen == [('defeat', camp_roster.KIBO)] and outcome == SKIP


def test_20286_chaser_that_attacks_first_is_left_to_the_bounded_fight(monkeypatch):
    camp = _camp(monkeypatch, pl=20286, readings=[RAMS] * 2, results=['caught'])
    ui = camp[0]
    ui.is_field_combat = lambda: True
    assert _run(*camp) is None
    ui.catch.assert_not_called()
    # A passive camp in the same state is left alone.
    camp = _camp(monkeypatch, pl=20288, readings=[RAMS] * 2, results=['caught'])
    camp[0].is_field_combat = lambda: True
    assert _run(*camp) == SKIP


class _Census:
    rows = []

    def __init__(self, file):
        self.saved = False

    def add(self, plane, kind, position, now=None, ref=0):
        _Census.rows.append((plane, kind, tuple(position)))

    def save(self):
        _Census.rows.append('saved')


def _bigmap(monkeypatch, markers=(), census=None, opens=True, covered=True):
    from tasks.stroll import census as module

    _Census.rows = []
    monkeypatch.setattr(module, 'Census', _Census)
    ui = SimpleNamespace(config='camp_test', ui_goto_main=Mock())
    ui.field_special_kibo = lambda: census
    ui.bigmap_plane_set = Mock(return_value=opens)
    view = SimpleNamespace(contains=lambda x, z, area: covered)

    def located():
        ui.view = view
        return list(markers)

    ui.bigmap_markers = Mock(side_effect=located)
    ui.view = view
    return ui


def _marker(kind, position):
    return SimpleNamespace(kind=SimpleNamespace(id=kind), position=position)


def test_special_marker_on_the_big_map_near_the_guards_is_recorded_and_ends_the_visit(monkeypatch):
    spec = minigame_spec(20288)
    guard = spec.object_world_pos(spec.objects_by_spawner(99010)[0])
    near, far = (guard[0] + 25., guard[1]), (guard[0] + 60., guard[1])
    ui = _bigmap(monkeypatch, [_marker(92, near), _marker(97, far), _marker(1, guard[:2])])
    assert camp_catch.special_near(ui, spec, guard) == 'special_kibo marker within 40 m'
    assert _Census.rows == [(101000, 'special_kibo', near), (101000, 'rare_kibo', far), 'saved']
    ui.ui_goto_main.assert_called()
    # A rare kibo 60 m away is recorded, the camp is still free.
    ui = _bigmap(monkeypatch, [_marker(97, far)])
    assert camp_catch.special_near(ui, spec, guard) is None


@pytest.mark.parametrize('case', ['census', 'closed', 'uncovered', 'unlocated'])
def test_a_census_row_or_a_big_map_that_does_not_show_the_camp_ends_the_visit(monkeypatch, case):
    spec = minigame_spec(20288)
    guard = spec.object_world_pos(spec.objects_by_spawner(99010)[0])
    ui = _bigmap(monkeypatch, census=('special_kibo', 1., 2., 0) if case == 'census' else None,
                 opens=case != 'closed', covered=case != 'uncovered')
    if case == 'unlocated':
        # The view of an earlier visit of the map is still there, this one was not localised.
        ui.bigmap_markers = Mock(return_value=[])
    assert camp_catch.special_near(ui, spec, guard)
    if case == 'census':
        ui.bigmap_plane_set.assert_not_called()


def test_read_guards_needs_a_tag_for_every_plate_and_two_empty_views(monkeypatch):
    from tasks.kibo.plate import KiboPlate

    ui = SimpleNamespace(device=SimpleNamespace(image=None), is_in_main=lambda: True, appear=lambda *a, **k: False,
                         is_field_combat=lambda: False, is_combo=lambda: False, is_auto_fighting=lambda: False,
                         loop=lambda **kw: range(6))
    monkeypatch.setattr(camp_catch, 'enemy_bars', lambda image: [])
    plates = []
    ui.field_kibo_plates = lambda: plates

    class Reader:
        def __init__(self, *readings):
            self.readings = list(readings)

        def reset(self):
            pass

        def observe(self, image):
            return self.readings.pop(0)

    pending = Reading(PENDING, RAMS.guards)
    assert camp_catch.read_guards(ui, Reader(pending, RAMS)) == RAMS
    assert camp_catch.read_guards(ui, Reader(Reading(EMPTY), Reading(EMPTY))).status == EMPTY
    # PL10311: the icon of the Lv.22 plate right of its tag. A plate elsewhere has no tag: not a known guard.
    plates[:] = [KiboPlate((930, 176), .8)]
    assert camp_catch.read_guards(ui, Reader(pending, RAMS)) == RAMS
    plates.append(KiboPlate((300, 500), .8))
    assert camp_catch.read_guards(ui, Reader(*[RAMS] * 6)).status == UNKNOWN


@pytest.mark.parametrize('special', [False, True])
def test_20307_arrival_lets_its_deer_plates_through_to_the_catch_path(monkeypatch, special):
    from tasks.explore.minigames import camp_chest

    spec = minigame_spec(20307)
    ui = SimpleNamespace(device=SimpleNamespace(image=np.zeros((720, 1280, 3), np.uint8)), is_in_main=lambda: True,
                         appear=lambda *a, **k: False, _mg_is_challenge_hud=lambda: False, is_mounted=lambda: False,
                         is_flying=lambda: False, _mg_dismount=Mock(), field_kibo_plates=lambda: [object()],
                         field_special_kibo=lambda: ('special_kibo', 0., 0., 0) if special else None)
    monkeypatch.setattr(camp_chest, '_saddle_colour', lambda image: 'white')
    reward = spec.object_world_pos(spec.objects_by_spawner(50030)[0])
    # 棕木鹿 plates at the chest: the catch path reads them. A special kibo near still ends the arrival.
    assert camp_chest.prepare_camp_arrival(ui, spec, reward, catchable=True) == (SKIP if special else None)
    assert camp_chest.prepare_camp_arrival(ui, spec, reward) == SKIP


def test_unreadable_far_tags_take_a_walk_towards_the_passive_spawn_first(monkeypatch):
    # PL20313 16:59: 啵啵丁 read as 吸版丁 from 20 m. Its spawn is 4.9 m from the chest.
    tags = Reading(CONFIRMED, ((500357, 56, 620, 255, 21),))
    camp = _camp(monkeypatch, pl=20313, readings=[Reading(UNKNOWN), tags, tags], results=['caught'],
                 chest=lambda caught: OPEN if caught else SEALED)
    ui, spec, _, _, guard = camp
    assert _run(*camp) == DONE
    ui._mg_move_to.assert_called_once_with(spec.plane, guard, threshold=camp_catch.CLOSE_ENOUGH, speed='walk',
                                           allow_fly=False, timeout=10.)
    # Two walks at most, then the unknown tag ends the visit.
    camp = _camp(monkeypatch, pl=20313, readings=[Reading(UNKNOWN)] * 3, results=['caught'])
    assert _run(*camp) == SKIP
    assert camp[0]._mg_move_to.call_count == 2 and not camp[0].catch.called
