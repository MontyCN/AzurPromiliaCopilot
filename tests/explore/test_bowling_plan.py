"""T19 rolls aimed from the board data and the yaw kept from the transformation."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from tasks.explore.minigames import bowling, bowling_plan as plan, look_time
from tasks.explore.minigames.data import minigame_spec
from tasks.map.control.waypoint import GotoController
from tasks.map.resource.resource import angle_diff


def test_a_rail_across_the_lane_bounces_the_roll_back():
    barrels = [(0., 10.), (0., 12.)]
    assert plan._ray((0., 0.), 0., barrels, []) == [0, 1]
    # A fence across the lane at 11 m: the first barrel falls, the roll comes back
    assert plan._ray((0., 0.), 0., barrels, [((0., 11.), 90., 2., .15)]) == [0]
    assert plan._ray((0., 0.), 0., barrels, [((0., 8.), 90., 2., .15)]) == []
    # A fence along the lane beside it does not stop it
    assert plan._ray((0., 0.), 0., barrels, [((1.3, 8.), 0., 2., .15)]) == [0, 1]


def test_a_rail_at_45_degrees_banks_the_roll_sideways():
    # Rolling north into a fence running north-east turns the roll east: (3, 4.3) is reached, (0, 8) is not
    rail = ((0., 5.), 45., 2., .15)
    assert plan._ray((0., 0.), 0., [(3., 4.3), (0., 8.)], [rail]) == [0]


def test_20095_never_aims_into_the_front_rail():
    # Wave cl 07:18-07:19: rolls along 225.5°, 214.0° and 208.2° all met the fence across both inner
    # columns (homography of the overhead replay: centre 220.1° at 9.1 m, 4.5 m long) and came back.
    spec = minigame_spec(20095)
    origin = spec.object_world_pos(spec.objects_by_tag('start')[0])[:2]
    rails = plan.spec_rails(spec, origin)
    barrels = [spec.object_world_pos(o)[:2] for o in bowling._barrels(spec)]
    for lane in (225.5, 214.0, 208.2):
        assert plan._ray(origin, lane, barrels, rails) == []
    lanes = plan.spec_plan(spec)
    assert lanes and all(min(abs(angle_diff(lane, a)) for a in (225.5, 214.0, 208.2)) > 1. for lane, *_ in lanes)


def test_rails_come_from_the_playable_asset():
    # Fence 21 of 20095 at yaw 38.68 runs at 128.68°, 8.3 m out across the axis: the front rail the wave cl
    # rolls ran into (measured on the replay as 126.5° at 9.1 m before the asset was decoded)
    spec = minigame_spec(20095)
    rails = plan.spec_rails(spec)
    assert len(rails) == len(spec.objects_by_tag('Rebound0')) == 11
    front = [r for r in rails if abs(r[0][0] - (spec.pos[0] - 3.915)) < .01][0]
    assert front[1] == pytest.approx(128.68) and front[2] == 2. and front[3] == .15
    assert plan.spec_rails(replace(spec, id=1)) == []


@pytest.mark.parametrize('pid', [12035, 12036, 20009, 20202, 20203])
def test_every_board_has_a_robust_plan_to_gold(pid):
    spec = minigame_spec(pid)
    lanes = plan.spec_plan(spec)
    assert sum(hits for _, hits, _, _ in lanes) >= spec.target_3star_score
    # The first lane keeps most of its barrels within the aiming error
    assert lanes[0][2] >= .7 * lanes[0][1]


def test_20095_reaches_the_first_chests_within_the_shown_trajectory():
    # One rebound and 24 m, as the game's own aim preview: fence 21 shields both inner columns
    spec = minigame_spec(20095)
    assert spec.scores[1] <= sum(hits for _, hits, _, _ in plan.spec_plan(spec)) < spec.target_3star_score


def test_arrow_probe_is_off_after_wave_7a():
    assert not any(plan.PROBE_ARROWS.values())
    spec = minigame_spec(12036)
    assert plan.arrow_lane(spec, 60.) == pytest.approx(71.4, abs=.1)
    assert plan.arrow_lane(replace(spec, objects=tuple(o for o in spec.objects if o.tag != 'arrow')), 60.) is None


def test_a_board_without_a_lane_probes_the_middle_of_the_barrels():
    spec = minigame_spec(20203)
    lanes = plan.spec_plan(spec)
    assert len(lanes) >= 1
    no_barrels = replace(spec, objects=tuple(o for o in spec.objects if o.tag != 'blq'))
    assert plan.spec_plan(no_barrels) == []


def _gauge(fill_from=None, shift=0):
    image = np.full((720, 1280, 3), 40, np.uint8)
    for y in range(plan.GAUGE_TOP, plan.GAUGE_BOTTOM + 1):
        # The arc edges between the measured rows
        left = int(np.interp(y, [e[0] for e in plan.GAUGE_EDGES], [e[1] for e in plan.GAUGE_EDGES])) + shift
        right = int(np.interp(y, [e[0] for e in plan.GAUGE_EDGES], [e[2] for e in plan.GAUGE_EDGES])) + shift
        filled = fill_from is not None and y >= fill_from
        image[y, left:right + 1] = (238, 145, 80) if filled else (249, 190, 152)
    return image


def test_gauge_reads_the_filled_part_of_the_arc():
    assert plan.gauge_fill(np.full((720, 1280, 3), 40, np.uint8)) is None
    assert plan.gauge_fill(_gauge()) == 0.
    assert plan.gauge_fill(_gauge(585)) == pytest.approx(
        (plan.GAUGE_BOTTOM - 585) / (plan.GAUGE_BOTTOM - plan.GAUGE_TOP))
    # Orange scenery at another place: wheat and pink flowers read 0.5-1.0 before the edges were required
    assert plan.gauge_fill(_gauge(585, shift=12)) is None


class Screen:
    image = None

    def stuck_record_clear(self):
        pass


class Gauge:
    """The charge gauge as filmed on 20202 (12-24 01:16): seconds since it began to fill -> part filled"""
    TIMES = (0., .35, .91, 1.55, 2.2)
    PARTS = (0., .158, .368, .719, 1.)

    def __init__(self, clock, monkeypatch, look, *, delay=.4, turn=None, dark=0):
        self.clock, self.look, self.delay, self.turn, self.dark = clock, look, delay, turn, dark
        self.down = self.up = None
        self.looks = 0
        gauge = self

        class Builder:
            def __init__(self, device, contact):
                self.calls = []

            def down(self, *point):
                self.calls.append(('down', 0))
                return self

            def wait(self, ms):
                self.calls.append(('wait', ms))
                return self

            def up(self):
                self.calls.append(('up', 0))
                return self

            def commit(self):
                return self

            def send(self):
                for name, ms in self.calls:
                    clock.tick(ms / 1000)
                    if name != 'wait':
                        setattr(gauge, name, clock.now)

        monkeypatch.setattr(plan, 'TouchBuilder', Builder)
        monkeypatch.setattr(plan, 'gauge_fill', lambda image: image)
        self.ui = SimpleNamespace(loop=self.loop, device=Screen())

    def fill(self, now):
        since = now - self.down - self.delay
        if self.turn is not None and since > self.turn:
            since = max(0., 2 * self.turn - since)
        return float(np.interp(since, self.TIMES, self.PARTS))

    def loop(self, skip_first=False, timeout=6.):
        while self.clock.now - self.down < timeout:
            self.looks += 1
            self.ui.device.image = None if self.looks <= self.dark else self.fill(self.clock.now)
            # The picture is as old as the look when it is judged
            self.clock.tick(self.look)
            yield


@pytest.mark.parametrize('look', [.05, .1, .2, .3, .45, .65, .8])
@pytest.mark.parametrize('delay', [.3, .4, .5, .6])
def test_the_roll_is_released_at_the_same_charge_at_every_look_time(clock, monkeypatch, look, delay):
    # A third is enough to get out, from 0.72 on the reading the roll left the challenge
    gauge = Gauge(clock, monkeypatch, look, delay=delay)
    plan.charged_roll(gauge.ui)
    assert .45 <= gauge.fill(gauge.up) - plan.GAUGE_RATE * look <= .68


@pytest.mark.parametrize('look', [.1, .3, .65, .8])
def test_with_the_time_of_the_picture_the_charge_itself_is_the_same(clock, monkeypatch, look):
    gauge = Gauge(clock, monkeypatch, look)
    monkeypatch.setattr(look_time.time, 'time', lambda: clock.now)
    type(gauge.ui.device).frame_time = property(lambda device: clock.now - look)
    try:
        plan.charged_roll(gauge.ui)
    finally:
        del type(gauge.ui.device).frame_time
    # 0.58 on a picture 0.2 s old
    assert gauge.fill(gauge.up) == pytest.approx(.67, abs=.08)


@pytest.mark.parametrize('look', [.2, .3, .65])
def test_a_board_with_a_weak_roll_keeps_it(clock, monkeypatch, look):
    gauge = Gauge(clock, monkeypatch, look)
    plan.charged_roll(gauge.ui, charge=.2)
    assert .2 <= gauge.fill(gauge.up) - plan.GAUGE_RATE * look <= .45


def test_the_age_of_the_picture_counts_where_it_is_known(clock, monkeypatch):
    monkeypatch.setattr(look_time.time, 'time', lambda: 100.)
    old, new = SimpleNamespace(frame_time=99.4), SimpleNamespace(frame_time=99.9)
    assert plan._release_in(new, .3, .45) - plan._release_in(old, .3, .45) == pytest.approx(.5)
    assert plan._release_in(SimpleNamespace(frame_time=99.8), .3, .45) == pytest.approx(
        plan._release_in(SimpleNamespace(), .3, .45))


def test_a_gauge_that_turns_back_down_is_released_at_once(clock, monkeypatch):
    gauge = Gauge(clock, monkeypatch, .15, turn=1.)
    plan.charged_roll(gauge.ui)
    assert gauge.up - gauge.down < 2.2


def test_a_gauge_never_seen_ends_with_the_time(clock, monkeypatch):
    gauge = Gauge(clock, monkeypatch, .3, dark=99)
    assert plan.charged_roll(gauge.ui) is None
    assert gauge.up - gauge.down == pytest.approx(6., abs=.4)


@pytest.mark.parametrize('knocked, gold', [(2, False), (5, False), (6, True)])
def test_a_lower_tier_opens_its_chests_without_claiming_gold(monkeypatch, knocked, gold):
    from tasks.explore.minigames import rewards

    spec = minigame_spec(12036)
    ui = MagicMock()
    ui._mg_is_challenge_hud.return_value = False
    ui.is_in_main.return_value = True
    ui.appear.return_value = False
    ui.loop = lambda **kw: iter([None])
    calls = []
    monkeypatch.setattr(rewards, 'collect_result', lambda ui, spec, gold: calls.append(gold) or 'result')
    assert bowling.finish_bowling(ui, spec, 10, knocked) == 'result'
    assert calls == [gold]


def test_view_yaw_uses_the_cone_offset_and_rejects_a_weak_fix():
    fix = SimpleNamespace(position=(1., 2.), camera=10., local=True, similarity=.9, inlier=.6)
    assert plan.view_yaw(fix) == pytest.approx((10. + GotoController.CONE_OFFSET) % 360.)
    assert plan.cone_target(plan.view_yaw(fix)) == pytest.approx(10.)
    assert plan.view_yaw(SimpleNamespace(**{**vars(fix), 'similarity': .5})) is None
    assert plan.view_yaw(SimpleNamespace(**{**vars(fix), 'local': False})) is None
    assert plan.view_yaw(SimpleNamespace(**{**vars(fix), 'camera': None})) is None
    assert plan.view_yaw(None) is None


def _frame(value):
    return np.full((720, 1280, 3), value, np.uint8)


def _rear(monkeypatch, frames, states):
    ui = MagicMock()
    ui.is_in_main.return_value = False
    ui.appear.side_effect = lambda button, **kw: button == plan.MG_BOWLING_ROLL
    ui._mg_is_challenge_hud.return_value = True
    stream = iter(zip(frames, states))

    def loop(**kw):
        for frame, state in stream:
            ui.device.image = frame
            ui.state = state
            yield

    ui.loop = loop
    monkeypatch.setattr(bowling, '_rear_view', lambda image: True)
    monkeypatch.setattr(bowling, 'read_rolls', lambda image, total: ui.state)
    return ui


def test_first_roll_turns_once_from_the_kept_yaw(monkeypatch):
    ui = _rear(monkeypatch, [_frame(50)] * 2 + [_frame(90)] * 2, [(0, 3)] * 4)
    knocked, yaw, scene = plan.aim_planned(ui, 10., 30., 6, 3, 0)
    assert (knocked, yaw) == (0, 30.)
    ui.joystick.camera_turn.assert_called_once_with(pytest.approx(20.))
    assert scene is not None


def test_an_aligned_view_rolls_without_a_drag(monkeypatch):
    ui = _rear(monkeypatch, [_frame(50)] * 2, [(0, 3)] * 2)
    assert plan.aim_planned(ui, 30., 30.5, 6, 3, 0)[:2] == (0, 30.)
    ui.joystick.camera_turn.assert_not_called()


def test_later_rolls_wait_for_the_view_of_the_last_roll(monkeypatch):
    # 20095 22:36: still frames of the armadillo stopped on the plaza (28 apart from the roll view) came
    # before the view returned to the yaw of the roll. Only that view may be turned from.
    reference = plan._scene(_frame(80))
    frames = [_frame(140)] * 3 + [_frame(84)] * 2 + [_frame(30)] * 2
    ui = _rear(monkeypatch, frames, [(3, 2)] * 7)
    knocked, yaw, _ = plan.aim_planned(ui, 30., 10., 6, 2, 3, reference)
    assert (knocked, yaw) == (3, 10.)
    ui.joystick.camera_turn.assert_called_once_with(pytest.approx(-20.))


def test_a_moving_view_or_another_turn_never_starts_a_drag(monkeypatch):
    frames = [_frame(v) for v in (10, 40, 70, 100, 130)]
    ui = _rear(monkeypatch, frames, [(0, 3)] * 5)
    assert plan.aim_planned(ui, 10., 30., 6, 3, 0) is None
    ui = _rear(monkeypatch, [_frame(50)] * 4, [(0, 2)] * 4)
    assert plan.aim_planned(ui, 10., 30., 6, 3, 0) is None
    ui.joystick.camera_turn.assert_not_called()


def test_a_large_turn_is_asked_for_at_once(monkeypatch):
    ui = _rear(monkeypatch, [_frame(50)] * 2 + [_frame(90)] * 2, [(0, 3)] * 4)
    plan.aim_planned(ui, 56., 205., 6, 3, 0)
    # The joystick splits it into drags
    ui.joystick.camera_turn.assert_called_once_with(pytest.approx(149.))


def _read(monkeypatch, views):
    """The barrels on screen show these directions one after the other, None where they are not clear."""
    views = iter(views)
    monkeypatch.setattr('tasks.explore.minigames.bowling_view.barrel_yaw', lambda image, spec, expected: next(views))


def test_the_direction_comes_from_the_barrels_before_and_after_the_turn(monkeypatch):
    # 20202 12-24 14:25: the minimap said 339.2°, the view showed 336.6°: no turn, 0/10 and out of the area
    ui = _rear(monkeypatch, [_frame(50)] * 2 + [_frame(90)] * 2, [(0, 3)] * 4)
    _read(monkeypatch, [336.6, 340.2])
    assert plan.aim_planned(ui, 339.2, 340., 10, 3, 0, spec='board')[:2] == (0, 340.2)
    ui.joystick.camera_turn.assert_called_once_with(pytest.approx(3.4))


def test_a_small_error_is_turned_past_and_back(monkeypatch):
    # A drag of 1.2° is no more than a tap
    ui = _rear(monkeypatch, [_frame(50)] * 2 + [_frame(90)] * 2 + [_frame(52)] * 2, [(0, 3)] * 6)
    _read(monkeypatch, [338.8, 346.1, 340.1])
    assert plan.aim_planned(ui, 339., 340., 10, 3, 0, spec='board')[1] == 340.1
    assert [c.args[0] for c in ui.joystick.camera_turn.call_args_list] == [pytest.approx(7.2), pytest.approx(-6.1)]


def test_a_turn_past_the_lane_comes_back_without_a_reading(monkeypatch):
    ui = _rear(monkeypatch, [_frame(50)] * 2 + [_frame(90)] * 2 + [_frame(52)] * 2, [(0, 3)] * 6)
    _read(monkeypatch, [338.8, None, None])
    assert plan.aim_planned(ui, 339., 340., 10, 3, 0, spec='board')[1] == pytest.approx(340.)
    assert [c.args[0] for c in ui.joystick.camera_turn.call_args_list] == [pytest.approx(7.2), pytest.approx(-6.)]


def test_barrels_that_are_not_clear_leave_the_kept_yaw(monkeypatch):
    ui = _rear(monkeypatch, [_frame(50)] * 2 + [_frame(90)] * 2, [(0, 3)] * 4)
    _read(monkeypatch, [None, None])
    assert plan.aim_planned(ui, 10., 30., 10, 3, 0, spec='board')[:2] == (0, 30.)
    ui.joystick.camera_turn.assert_called_once_with(pytest.approx(20.))


def test_the_turns_for_one_roll_are_limited(monkeypatch):
    frames = [_frame(v) for i in range(6) for v in [50 + 40 * (i % 2)] * 2]
    ui = _rear(monkeypatch, frames, [(0, 3)] * 12)
    _read(monkeypatch, [330.] * 6)
    assert plan.aim_planned(ui, 330., 340., 10, 3, 0, spec='board')[1] == 330.
    assert ui.joystick.camera_turn.call_count == plan.TURNS


def test_a_view_that_came_back_a_little_beside_is_not_waited_for_until_the_end(monkeypatch):
    # 14:25:12: 16.9 from the view of the last roll by _difference, .8° beside it. The barrels tell it at once
    reference = plan._scene(_frame(80))
    ui = _rear(monkeypatch, [_frame(100)] * 2 + [_frame(30)] * 2, [(3, 2)] * 4)
    _read(monkeypatch, [335.8, 270.1])
    assert plan.aim_planned(ui, 336.5, 270., 10, 2, 3, reference, 'board')[:2] == (3, 270.1)
    # Without them after a while
    monkeypatch.setattr(plan, 'BACK_AFTER', 0.)
    ui = _rear(monkeypatch, [_frame(100)] * 3 + [_frame(30)] * 2, [(3, 2)] * 5)
    _read(monkeypatch, [None] * 5)
    assert plan.aim_planned(ui, 336.5, 270., 10, 2, 3, reference, 'board')[:2] == (3, 270.)


def test_planned_turns_roll_three_times_along_the_plan(monkeypatch):
    spec = minigame_spec(20203)
    lanes = [(205., 3, 3., 14.), (218., 3, 3., 14.)]
    ui = MagicMock()
    ui._bowling_yaw = 205.
    aims = iter([(0, lanes[0][0], 'a'), (3, lanes[1][0], 'b'), (5, lanes[0][0], 'c')])
    seen = []

    def aim(ui, yaw, lane, total, remaining, floor, reference, spec):
        seen.append((round(yaw, 2), round(lane, 2), remaining, floor, reference))
        return next(aims)

    monkeypatch.setattr(plan, 'aim_planned', aim)
    monkeypatch.setitem(plan.PROBE_ARROWS, 20203, False)
    rolls = []
    monkeypatch.setattr(plan, 'charged_roll', lambda ui, charge=None: rolls.append(charge))
    monkeypatch.setattr(bowling, 'finish_bowling', lambda ui, spec, total, knocked: ('finish', knocked))
    assert bowling._planned_turns(ui, spec, 6, lanes) == ('finish', 5)
    first, second = lanes[0][0], lanes[1][0]
    assert seen == [(205., first, 3, 0, None), (first, second, 2, 0, 'a'), (second, first, 1, 3, 'b')]
    assert len(rolls) == 3


def test_planned_turns_finish_the_round_when_a_view_never_settles(monkeypatch):
    # 12036 10:28: the only round that played all three rolls moved the panel 62 -> 63/67 at 0/10
    spec = minigame_spec(20203)
    ui = MagicMock()
    ui._bowling_yaw = 205.
    ui.is_in_main.return_value = False
    ui.appear.return_value = True
    ui._mg_is_challenge_hud.return_value = True
    aims = iter([(0, 205., 'a'), None, (0, 218., 'c')])
    monkeypatch.setattr(plan, 'aim_planned', lambda *a: next(aims))
    monkeypatch.setitem(plan.PROBE_ARROWS, 20203, False)
    rolls = []
    monkeypatch.setattr(plan, 'charged_roll', lambda ui, charge=None: rolls.append(charge))
    monkeypatch.setattr(bowling, 'finish_bowling', lambda ui, spec, total, knocked: 'finish')
    assert bowling._planned_turns(ui, spec, 6, [(205., 3, 3., 14.), (218., 3, 3., 14.)]) == 'finish'
    assert len(rolls) == 3


def test_20095_rolls_at_its_own_low_charge(monkeypatch):
    spec = minigame_spec(20095)
    ui = MagicMock()
    ui._bowling_yaw = 225.
    aims = iter([(0, 225.5, 'a'), (0, 225.5, 'b'), (0, 225.5, 'c')])
    lanes = []
    monkeypatch.setattr(plan, 'aim_planned', lambda ui, yaw, lane, *a: lanes.append(lane) or next(aims))
    rolls = []
    monkeypatch.setattr(plan, 'charged_roll', lambda ui, charge=None: rolls.append(charge))
    monkeypatch.setattr(bowling, 'finish_bowling', lambda ui, spec, total, knocked: 'finish')
    assert bowling._planned_turns(ui, spec, 10, plan.spec_plan(spec)) == 'finish'
    assert rolls == [plan.CHARGE_BY_BOARD[20095]] * 3
    assert lanes == [plan.FIRST_LANE[20095]] * 3
