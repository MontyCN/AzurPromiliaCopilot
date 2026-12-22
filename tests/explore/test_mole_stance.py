"""T24: a standing point among the holes, and one run and strike per confirmed mole."""
import math
from types import SimpleNamespace

import pytest

from tasks.explore.minigames import mole_stance as stance
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.mole_sight import behind_player, mound_y, project_x
from tasks.map.resource.resource import angle_diff, bearing


class _Touch:
    def __init__(self, device, contact=0):
        self.device = device
        self.contact = contact

    def _add(self, *command):
        self.device.commands.append(command)
        return self

    def down(self, x, y, contact=None):
        return self._add('down', self.contact if contact is None else contact, x, y)

    def move(self, x, y, contact=None):
        return self._add('move', self.contact if contact is None else contact, x, y)

    def up(self, contact=None):
        return self._add('up', self.contact if contact is None else contact)

    def wait(self, ms):
        return self._add('wait', ms)

    def commit(self):
        return self

    def send(self):
        return self._add('send')


def _device(monkeypatch):
    monkeypatch.setattr(stance, 'TouchBuilder', _Touch)
    return SimpleNamespace(commands=[], stuck_record_clear=lambda: None)


@pytest.mark.parametrize('dist, press', [(1.5, 0.), (2.5, .05), (3.2, .21), (4.86, .25), (5.5, .40), (6.3, .59)])
def test_run_press_ends_short_of_the_mole(dist, press):
    # The release coasts 1.5 m on, a dash from 3.5 m on adds 1.5 m, the run ends 0.8 m before the mole
    assert stance.run_press(dist) == pytest.approx(press, abs=.01)
    # A lead that scored from farther stops up to 2 m short
    assert stance.run_press(dist, stance.STOP_MAX) <= stance.run_press(dist)


def test_a_far_mole_is_one_run_then_the_attack(monkeypatch):
    device = _device(monkeypatch)
    stance.run_and_strike(device, 90., 4.86)
    moves = [c for c in device.commands if c[0] == 'move']
    # Pushed to the run radius to the right, a dash, held for 0.25 s, released before the attack tap
    assert moves[-1][2:] == (200 + 85, 533)
    assert ('wait', 249) in device.commands
    taps = [c for c in device.commands if c[0] == 'down' and c[1] == 0]
    assert taps[0][2:] == (1030, 662)
    attack = taps[1:]
    # One tap: a second one landed on the decoy beside the stance (12055 16:11, -2)
    assert [c[2:] for c in attack] == [(1023, 530)]
    assert device.commands.index(attack[0]) > device.commands.index(('up', 1))
    assert device.commands[-1] == ('send',)


def test_a_close_mole_is_a_short_walking_turn_then_the_attack(monkeypatch):
    device = _device(monkeypatch)
    stance.run_and_strike(device, 0., 1.5)
    moves = [c for c in device.commands if c[0] == 'move']
    # Below the run radius: the character turns and steps, it does not run past
    assert moves == [('move', 1, 200, 490)]
    # (1.5 - 0.8 - 0.45 coast) / 1.3 m/s, the shortest step
    assert ('wait', 192) in device.commands
    assert sum(c[0] == 'down' and c[1] == 0 for c in device.commands) == 1


def test_a_run_without_taps_leaves_the_attack_to_strike_tap(monkeypatch):
    device = _device(monkeypatch)
    stance.run_and_strike(device, 90., 4.86, taps=0)
    assert not [c for c in device.commands if c[0] == 'down' and c[2:] == (1023, 530)]
    assert device.commands[-1] == ('send',)
    device.commands.clear()
    stance.strike_tap(device)
    assert device.commands == [('down', 0, 1023, 530), ('wait', 40), ('up', 0), ('wait', 160), ('send',)]
    device.commands.clear()
    # Facing the hole: the joystick held to the right while the attack lands
    stance.strike_tap(device, 90.)
    assert device.commands[:4] == [('down', 1, 200, 533), ('wait', 20), ('move', 1, 242, 533), ('wait', 60)]
    assert device.commands[4] == ('down', 0, 1023, 530) and device.commands[-2:] == [('up', 1), ('send',)]


def test_run_pulse_walks_the_last_metres(monkeypatch):
    device = _device(monkeypatch)
    stance.run_pulse(device, 0., 6.)
    assert ('move', 1, 200, 533 - 85) in device.commands and ('wait', 1059) in device.commands
    device = _device(monkeypatch)
    stance.run_pulse(device, 0., 1.)
    assert ('move', 1, 200, 533 - 38) in device.commands and ('wait', 423) in device.commands


class _Walk:
    """Level dry ground everywhere, except a wall south of z = -4."""

    mesh = SimpleNamespace(vertex_y=True)

    @staticmethod
    def line(a, b):
        blocked = min(a[1], b[1]) < -4.
        return SimpleNamespace(is_blocked=blocked, water=0., steep=0.)


def test_stance_watches_holes_apart_and_reachable(monkeypatch):
    monkeypatch.setattr(stance, '_floor', lambda mesh, point: 0.)
    holes = [(-2., 6., 0.), (2., 6., 0.), (0., 9., 0.), (-4., 11., 0.), (4., 11., 0.)]
    plan = stance.plan_stance(_Walk(), (0., 0.), holes)
    assert plan is not None and len(plan.watched) >= 3
    assert plan.point[1] >= -4.
    seen = []
    for hole in plan.watched:
        dist = math.dist(plan.point, hole[:2])
        angle = angle_diff(bearing(plan.point, hole), plan.camera)
        x, y = project_x(dist, angle), mound_y(dist)
        assert stance.WATCH <= dist <= stance.FAR and abs(angle) <= stance.HALF_VIEW
        # Its question mark, 24 px right of the mole and 48 px up, stays off the character
        assert not behind_player(x + 24, y - 48) and not behind_player(x + 24, y)
        seen.append((x, y))
    assert all(abs(a[0] - b[0]) > stance.APART_X or abs(a[1] - b[1]) > stance.APART_Y
               for i, a in enumerate(seen) for b in seen[i + 1:])


def test_no_stance_without_ground(monkeypatch):
    monkeypatch.setattr(stance, '_floor', lambda mesh, point: None)
    assert stance.plan_stance(_Walk(), (0., 0.), [(-2., 6., 0.), (2., 6., 0.)]) is None
    assert stance.plan_stance(SimpleNamespace(mesh=None), (0., 0.), [(-2., 6., 0.), (2., 6., 0.)]) is None


# Within reach (2.5-6 m, 7.3 m where that watches more) one view holds two to four holes
@pytest.mark.parametrize('pl, least', [(12055, 3), (12056, 3), (20015, 2), (20016, 2), (20267, 2), (20268, 2),
                                       (20505, 3)])
def test_every_mole_field_has_a_stance_on_its_navmesh(pl, least):
    spec = minigame_spec(pl)
    sign = spec.object_world_pos(spec.objects_by_spawner(6040761)[0])
    holes = tuple(spec.object_world_pos(o) for o in spec.objects_by_spawner(6040770))
    plan = stance.stance_for(spec.plane, sign, holes)
    assert plan is not None and len(plan.watched) >= least
    assert all(stance.WATCH <= math.dist(plan.point, hole[:2]) <= stance.FAR_LEARNT for hole in plan.watched)
    assert all(hole in holes for hole in plan.watched)
    assert math.dist(plan.point, sign[:2]) <= 15.
    assert min(math.dist(plan.point, hole[:2]) for hole in holes) >= stance.NEAR


@pytest.mark.parametrize('pl, least', [(12055, 4), (12056, 4), (20015, 2), (20505, 3)])
def test_stance_watches_the_holes_a_learnt_reach_can_strike(monkeypatch, pl, least):
    """Out to 6 m the stances watched 2-3 holes, 12056 3 of its 8; the longer plan only when it watches more."""
    from tasks.map.route import walk as walk_module

    spec = minigame_spec(pl)
    holes = [spec.object_world_pos(o) for o in spec.objects_by_spawner(6040770)]
    sign = spec.object_world_pos(spec.objects_by_spawner(6040761)[0])
    stance.stance_options.cache_clear()
    planned = stance.stance_for(spec.plane, tuple(sign), tuple(tuple(h) for h in holes))
    assert planned is not None and len(planned.watched) >= least
    near = stance.plan_stance(walk_module.load_walk(spec.plane), sign, holes)
    if len(planned.watched) == len(near.watched):
        # 20015 22:23: the 7.3 m plan with as many holes looked into crates, the 6 m one had scored
        assert planned == near
    assert all(math.dist(planned.point, h[:2]) <= stance.FAR_LEARNT for h in planned.watched)


def test_the_stance_that_scored_best_live_is_played():
    """20015 22:23: the 7.3 m stance looked into crates and scored 0, the 6 m one had scored 2."""
    spec = minigame_spec(12056)
    holes = tuple(tuple(spec.object_world_pos(o)) for o in spec.objects_by_spawner(6040770))
    sign = tuple(spec.object_world_pos(spec.objects_by_spawner(6040761)[0]))
    options = stance.stance_options(spec.plane, sign, holes)
    assert len(options) == 2 and len(options[0].watched) > len(options[1].watched)
    # The plan's preference first, untried or scoring alike
    assert stance.stance_for(spec.plane, sign, holes) == options[0]
    first, second = (stance.stance_key(o) for o in options)
    assert stance.stance_for(spec.plane, sign, holes, {first: 3, second: 3}) == options[0]
    # The other one once it has scored more; the preferred one gets its round first
    assert stance.stance_for(spec.plane, sign, holes, {first: 2, second: 4}) == options[1]
    assert stance.stance_for(spec.plane, sign, holes, {second: 4}) == options[0]
    assert stance.stance_for(spec.plane, sign, holes, {first: 0, second: 1}) == options[1]
