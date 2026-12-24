"""Plates at a particle camp: the camp's own kibo are targets, other kibo pause, a special kibo stops the camp."""
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from tasks.combat import field
from tasks.combat.field import FieldCombat, FieldWorldGuard
from tasks.explore.minigames import camp_roster, challenge_plates
from tasks.explore.minigames.camp_labels import Label
from tasks.kibo.plate import KiboPlate
from tasks.map.route.target import RouteTarget
from tasks.map.world.world import SKIP
from tasks.particle import farm
from tasks.particle.farm import ParticleFarm
from tasks.particle.plan import ParticleGain

# Camp 5012 of 火花雀 (500156) on 新芽山谷
CAMP = RouteTarget(position=(10., 20.), kind='enemy_fixed', object_id=1, spawner=99015, plane=100000, ref=5012,
                   reborn='6|600')
# Its own kibo: Lv.12 火花雀, the card icon right of the tag
OWN = Label(12, '火花雀', 700, 180, 18), KiboPlate((746, 188), .8)
# One character misread (edit distance 1) still names it
OWN_MISREAD = Label(12, '火花鹊', 700, 180, 18), KiboPlate((746, 188), .8)
OWN_CUT = Label(12, '火花', 700, 180, 18), KiboPlate((746, 188), .8)
# Another kibo next to the camp
OTHER = Label(31, '小夜蝠', 700, 180, 18), KiboPlate((746, 188), .8)
# A plate whose tag was not read
UNTAGGED = KiboPlate((746, 188), .8)


@pytest.fixture(autouse=True)
def cn(monkeypatch):
    monkeypatch.setattr(camp_roster, 'game_lang', lambda: 'cn')


def _ui(monkeypatch, labels=(), plates=(), special=None, corridor=True, species=(), unproven='usual'):
    ui = ParticleFarm.__new__(ParticleFarm)
    ui.config = SimpleNamespace(SpecialKibo=SimpleNamespace(Unproven=unproven))
    ui.device = SimpleNamespace(image=np.zeros((720, 1280, 3), np.uint8), frame_time=None)
    ui.raw = list(plates)
    ui.special = special
    monkeypatch.setattr(challenge_plates, 'read_labels', Mock(side_effect=lambda image: list(labels)))
    monkeypatch.setattr(challenge_plates, 'plate_reading',
                        lambda image, plate, names: (dict(species).get(plate.icon, 0), '', ''))
    monkeypatch.setattr(FieldCombat, 'field_kibo_plates', lambda self: list(self.raw))
    monkeypatch.setattr(FieldWorldGuard, 'field_special_kibo', lambda self: self.special)
    monkeypatch.setattr(farm, 'in_corridor', lambda ui, target, guard, plate: corridor)
    return ui


@pytest.mark.parametrize('tags,corridor,kept', [
    ([OWN], True, False),
    ([OWN_MISREAD], True, False),
    ([OWN_CUT], True, False),
    ([OTHER], True, True),
    # No readable tag: a target only inside the camp's spawn corridor
    ([(None, UNTAGGED)], True, False),
    ([(None, UNTAGGED)], False, True),
    ([OWN, (None, KiboPlate((300, 300), .8))], True, False),
])
def test_camp_plates(monkeypatch, tags, corridor, kept):
    labels = [label for label, _ in tags if label is not None]
    plates = [plate for _, plate in tags]
    ui = _ui(monkeypatch, labels, plates, corridor=corridor)
    # Away from a camp every plate keeps FieldCombat's guard
    assert ui.field_kibo_plates() == plates
    with ui.particle_gate(CAMP) as gate:
        assert gate.confirmed and set(gate.names.values()) == {500156}
        assert ui.field_kibo_plates() == (plates if kept else [])
        # A tag alone is no proof, a hidden 异色 before the name would not show in it
        assert not ui._field_own
    assert ui._particle_gate is None
    assert ui.field_kibo_plates() == plates


# Next to the crosshair, and farther off
NEAR, FAR = (660, 320), (300, 200)


@pytest.mark.parametrize('species,kept,own', [
    ({NEAR: 500156}, [], True),
    ({NEAR: 500156, FAR: 500156}, [], True),
    # One that is not read, or has a tag before its name
    ({NEAR: 500156, FAR: 0}, [], False),
    ({NEAR: 0, FAR: 500156}, [], False),
    # An ordinary kibo of another species beside the camp, and one that lock-on would take
    ({NEAR: 500156, FAR: 500518}, [], True),
    ({NEAR: 500518, FAR: 500156}, [], False),
    ({NEAR: 500518}, [], False),
])
def test_what_a_camp_may_attack(monkeypatch, species, kept, own):
    ui = _ui(monkeypatch, plates=[KiboPlate(icon, 1.) for icon in species], species=species)
    with ui.particle_gate(CAMP) as gate:
        assert ui.field_kibo_plates() == kept and ui._field_own == own
        assert gate.nearest[0] == {500156: '火花雀', 500518: '森浮浮', 0: '?'}[species.get(NEAR, 0)]


@pytest.mark.parametrize('species,own', [
    ({NEAR: 500156, FAR: 500156}, True), ({NEAR: 500156, FAR: 500518}, False)])
def test_no_other_kibo_near_under_strict(monkeypatch, species, own):
    ui = _ui(monkeypatch, plates=[KiboPlate(icon, 1.) for icon in species], species=species, unproven='strict')
    with ui.particle_gate(CAMP):
        assert ui.field_kibo_plates() == [] and ui._field_own == own


def test_a_frame_of_what_was_locked(monkeypatch):
    ui = _ui(monkeypatch, plates=[KiboPlate(NEAR, 1.)], species={NEAR: 500156})
    frames = []
    monkeypatch.setattr(farm, 'save_frame', lambda image, folder, name: frames.append((image[0, 0, 0], name)))
    ui.field_special_now = lambda: False
    ui.field_tap = ui.field_attack = lambda *args: None
    ui.is_field_locked_on = lambda: False
    ui.loop = lambda timeout: ()
    with ui.particle_gate(CAMP):
        for look, locked in enumerate((False, True, True)):
            ui.device.image[:] = look
            assert ui.field_start(ui.field_kibo_plates(), locked)
        # A picture takes longer to write than a look: not while the fight is started
        assert not frames
    ui.particle_sheet_keep(CAMP)
    (first, name), = frames
    assert first == 1 and name.endswith('_locked')
    ui.particle_sheet_keep(CAMP)
    assert len(frames) == 1


@pytest.mark.parametrize('read', [0., 7.])
@pytest.mark.parametrize('turned_to', ['own', 'other', 'special'])
def test_what_is_judged_after_a_lock_on_is_a_picture_of_after_the_turn(monkeypatch, turned_to, read):
    """Live 12-23 20:41: the picture came .8 s after the tap, its plates were read 7 s after it"""
    now, done = [100.], []
    ui = _ui(monkeypatch)
    turned = SimpleNamespace(at=0.)

    def screenshot():
        now[0] += .3
        turned.at = now[0]

    def loop(timeout):
        end = now[0] + timeout.limit
        while now[0] < end:
            screenshot()
            yield

    monkeypatch.setattr(field, 'time', SimpleNamespace(time=lambda: now[0]))
    ui.loop, ui.is_field_locked_on = loop, lambda: False
    ui.field_special_now = lambda: turned_to == 'special' and turned.at > 101.
    ui.field_tap = lambda *args: done.append(('lock', now[0]))
    ui.field_attack = lambda *args: done.append(('attack', turned.at))
    locked = False
    for _ in range(2):
        # A look of field_fight(): the picture, then its plates
        screenshot()
        ui._field_own = turned.at < 101. or turned_to != 'other'
        now[0] += read
        locked = ui.field_start([], locked)
    assert [name for name, _ in done] == ['lock'] + ['attack'] * (turned_to == 'own')
    assert turned.at - done[0][1] >= field.LOCK_SECONDS


def test_no_gate_outside_camps(monkeypatch):
    ui = _ui(monkeypatch, [OWN[0]], [OWN[1]])
    other = RouteTarget(position=(0., 0.), kind='enemy_fixed', object_id=2, spawner=0, plane=100000, ref=1)
    with ui.particle_gate(other) as gate:
        assert gate is None
        assert ui.field_kibo_plates() == [OWN[1]]


def test_special_kibo_stops_the_camp_at_once(monkeypatch):
    ui = _ui(monkeypatch, [OWN[0]], [OWN[1]])
    ui.combat_enemies = ()
    ui.particle_beaten_on_way = None
    ui.particle_gain = ParticleGain()
    ui.particle_team_ok = lambda: True
    calls = []
    ui.control_release = lambda: calls.append('release')
    ui.field_kibo_away = lambda plates=(): calls.append('away')
    ui.device.screenshot_interval_set = lambda *a: None

    def field_fight(provoke=False, **kw):
        # Mid-fight: the census places a 异色 kibo within 40 m
        calls.append('fight')
        ui.special = ('special_kibo', 12., 18., 0)
        ui.field_special_kibo()
        calls.append('pressed on')
        return 'win'

    ui.field_fight = field_fight
    stop = SimpleNamespace(target=CAMP)
    assert ui.particle_stop(stop) == SKIP
    assert calls == ['fight', 'release', 'away']
    assert ui._particle_gate is None and ui.combat_enemies == ()
    # Outside a camp FieldCombat's own handling stays (steps away, looks again)
    assert ui.field_special_kibo() == ('special_kibo', 12., 18., 0)


def test_a_plate_without_a_tag_in_a_challenge(monkeypatch):
    """T03 / T29 have no corridor: such a plate does not pause the challenge, and it is no proof of an enemy"""
    ui = _ui(monkeypatch, [], [UNTAGGED])
    gate = challenge_plates.PlateGate(None, species=[500156], label='T03')
    gate.confirmed = True
    assert gate.filter(ui, ui.raw) == [] and not gate.own
    monkeypatch.setattr(challenge_plates, 'plate_reading', lambda image, plate, names: (500156, '', ''))
    ui.device.image = ui.device.image.copy()
    assert gate.filter(ui, [OWN[1]]) == [] and gate.own
    assert gate.filter(ui, []) == [] and not gate.own
    # There a kibo of another species pauses by its tag, as before: a far one has none
    monkeypatch.setattr(challenge_plates, 'plate_reading', lambda image, plate, names: (500518, '', ''))
    ui.device.image = ui.device.image.copy()
    assert gate.filter(ui, [OWN[1]]) == [] and not gate.own
    monkeypatch.setattr(challenge_plates, 'read_labels', lambda image: [OTHER[0]])
    ui.device.image = ui.device.image.copy()
    assert gate.filter(ui, [OTHER[1]]) == [OTHER[1]] and not gate.own


def test_a_sheet_of_the_plates_before_the_fight(monkeypatch):
    """12-23: 7 of 12 camps ended with nothing to fight, and one last frame does not say which plate kept it so"""
    ui = _ui(monkeypatch, [], [OWN[1], UNTAGGED], species={OWN[1].icon: 500156})
    kept, lines = [], []
    monkeypatch.setattr(farm, 'save_sheet', lambda sheet, folder, name, keep: kept.append((sheet, name, keep)) or name)
    monkeypatch.setattr(farm.logger, 'attr', lambda name, text: lines.append((name, text)))
    with ui.particle_gate(CAMP):
        ui.field_kibo_plates()
        assert not ui._particle_looks
        ui._field_starting = True
        ui.field_kibo_plates()
        ui.raw = []
        ui.field_kibo_plates()
    assert not kept
    ui.particle_sheet_keep(CAMP)
    (sheet, _, keep), = kept
    assert len(sheet.cells) == 2 and keep == 30
    assert lines[-1][0] == 'ParticlePlates' and lines[-1][1].startswith('2 looks')
    with ui.particle_gate(CAMP):
        ui.field_kibo_plates()
    ui.particle_sheet_keep(CAMP)
    assert len(kept) == 1 and lines[-1] == ('ParticlePlates', '1 looks, {}, 0 left out, no plate')
    # The team is low: the line alone
    ui.raw = [OWN[1]]
    with ui.particle_gate(CAMP):
        ui.field_kibo_plates()
    ui.particle_sheet_keep(CAMP, write=False)
    assert len(kept) == 1 and lines[-1][1].endswith('not written')


STAR = (640, 400)


def _start(monkeypatch, looks, clock=0., **kw):
    """field_kibo_plates() before a fight is started, on looks of (species by place of the plate, star of lock-on)"""
    species = {}
    ui = _ui(monkeypatch, species=species, **kw)
    monkeypatch.setattr(challenge_plates, 'plate_reading',
                        lambda image, plate, names: species.get(plate.icon, (0, '', 'text')))
    now = [100.]
    monkeypatch.setattr(farm, 'time', SimpleNamespace(time=lambda: now[0], strftime=lambda form: ''))
    ui._field_starting = True
    results = []
    with ui.particle_gate(CAMP):
        # As field_fight() does on a look with a plate that was not read
        ui._field_kibo_at = clock
        for seen, at, seconds in looks:
            now[0] += seconds
            species.clear()
            species.update({icon: (kibo, 'name', '') if kibo else (0, '', 'text') for icon, kibo in seen.items()})
            ui.raw = [KiboPlate(icon, 1., level=True) for icon in seen]
            # An empty picture is another one for the readings kept
            ui.device.image = np.zeros((720, 1280, 3), np.uint8)
            monkeypatch.setattr(farm, 'lock_star', lambda image: at)
            results.append((ui.field_kibo_plates(), ui._field_own))
            ui._field_lock_new = False
    return ui, results


# The plate of what wears the star, one beside it, and one next to the crosshair
OVER, BESIDE = (653, 290), (900, 300)
OWN_ID, OTHER_ID = 500156, 500518


@pytest.mark.parametrize('seen, star, own', [
    ({OVER: OWN_ID, BESIDE: OTHER_ID}, STAR, True),
    # Nearest to the crosshair, but another one is locked on
    ({OVER: OWN_ID, BESIDE: OTHER_ID}, (887, 420), False),
    # What is locked on has no plate in the picture
    ({OVER: OWN_ID}, (300, 300), False),
    ({OVER: OWN_ID, BESIDE: 0}, STAR, False),
    ({OVER: OWN_ID}, None, True),
])
def test_the_star_tells_what_an_attack_hits(monkeypatch, seen, star, own):
    _, ((_, result),) = _start(monkeypatch, [(seen, star, 1.)])
    assert result == own


@pytest.mark.parametrize('look, own', [
    # Its plate is above the picture, or flickers
    (({}, STAR, 1.), True),
    (({BESIDE: OTHER_ID}, STAR, 1.), True),
    (({}, (660, 420), 1.), True),
    # Another place, a while later, the lock is gone, or a plate is not read
    (({}, (980, 420), 1.), False),
    (({}, STAR, farm.OWN_SECONDS + 1), False),
    (({}, None, 1.), False),
    (({BESIDE: 0}, STAR, 1.), False),
    # Another one is locked on now
    (({OVER: OTHER_ID}, STAR, 1.), False),
])
def test_what_was_read_on_the_locked_kibo_counts_a_while(monkeypatch, look, own):
    _, results = _start(monkeypatch, [({OVER: OWN_ID}, STAR, 1.), look])
    assert [result for _, result in results] == [True, own]


def test_a_new_lock_forgets_the_old_one(monkeypatch):
    ui, _ = _start(monkeypatch, [({OVER: OWN_ID}, STAR, 1.)])
    ui._particle_gate, ui._field_lock_new = SimpleNamespace(own=False, sure=False, locked=0), True
    assert not ui.particle_own_look([], STAR)


@pytest.mark.parametrize('looks, lifted', [
    ([{OVER: OWN_ID}, {OVER: OWN_ID}], True),
    ([{(700, 300): OWN_ID}, {(690, 300): OTHER_ID}], True),
    # One look is not enough, nor one with nothing or with another plate that is not read between them
    ([{OVER: OWN_ID}], False),
    ([{OVER: OWN_ID}, {}, {OVER: OWN_ID}], True),
    ([{OVER: OWN_ID}, {BESIDE: 0}, {BESIDE: OWN_ID}], False),
    # A plate at another place
    ([{BESIDE: OWN_ID}, {BESIDE: OWN_ID}], False),
])
def test_a_plate_that_is_read_after_all(monkeypatch, looks, lifted):
    ui, _ = _start(monkeypatch, [({OVER: 0}, STAR, 1.)] + [(look, STAR, 1.) for look in looks],
                   clock=1., corridor=False)
    assert (ui._field_kibo_at == 0.) == lifted


@pytest.mark.parametrize('apart, needed', [(0., None), (.1, 6), (.3, 3), (.5, 2), (2., 2)])
def test_quick_pictures_of_one_moment_do_not_lift_the_quiet(monkeypatch, apart, needed):
    """The looks that read the plate are half a second apart from the first to the last, however many there are"""
    for count in range(1, 9):
        later = [({OVER: OWN_ID}, STAR, apart + 1e-6 if apart else 0.)] * (count - 1)
        ui, _ = _start(monkeypatch, [({OVER: 0}, STAR, 1.), ({OVER: OWN_ID}, STAR, 1.)] + later,
                       clock=1., corridor=False)
        assert (ui._field_kibo_at == 0.) == (needed is not None and count >= needed), count


def test_the_second_look_is_measured_from_the_first_that_reads(monkeypatch):
    """One with a plate less starts anew: the look after it is a first one again"""
    looks = [({OVER: 0, BESIDE: OWN_ID}, 1.), ({OVER: OWN_ID, BESIDE: OWN_ID}, 1.), ({OVER: OWN_ID}, 1.),
             ({OVER: OWN_ID, BESIDE: OWN_ID}, 1.), ({OVER: OWN_ID, BESIDE: OWN_ID}, .3)]
    ui, _ = _start(monkeypatch, [(seen, STAR, seconds) for seen, seconds in looks], clock=1., corridor=False)
    assert ui._field_kibo_at == 1.


def test_a_plate_that_went_behind_another_one(monkeypatch):
    """Two plates next to each other, one not read: with one left, the other may stand behind it"""
    near = OVER[0] + 60, OVER[1]
    ui, _ = _start(monkeypatch, [({OVER: 0, near: OWN_ID}, STAR, 1.), ({OVER: 0}, STAR, 1.)]
                   + [({OVER: OWN_ID}, STAR, 1.)] * 4, clock=1., corridor=False)
    assert ui._field_kibo_at == 1.
    ui, _ = _start(monkeypatch, [({OVER: 0, near: OWN_ID}, STAR, 1.)]
                   + [({OVER: OWN_ID, near: OWN_ID}, STAR, 1.)] * 2, clock=1., corridor=False)
    assert ui._field_kibo_at == 0.


@pytest.mark.parametrize('special, before, clock', [(0., 0., 0.), (99., 0., 99.), (0., 98., 98.)])
def test_only_the_quiet_of_the_plate_is_lifted(monkeypatch, special, before, clock):
    """A special kibo seen for one look is behind a rock on the next, nothing that is read later tells it is gone"""
    monkeypatch.setattr(ParticleFarm, '_field_kibo_at', before)
    monkeypatch.setattr(ParticleFarm, '_field_special_at', special)
    ui, _ = _start(monkeypatch, [({OVER: 0}, STAR, 1.)] + [({OVER: OWN_ID}, STAR, 1.)] * 2, clock=100., corridor=False)
    assert ui._field_kibo_at == clock


def test_a_name_with_a_special_word_ends_the_camp(monkeypatch):
    ui = _ui(monkeypatch, plates=[KiboPlate(OVER, 1.)])
    monkeypatch.setattr(challenge_plates, 'plate_reading', lambda image, plate, names: (0, '星彩火花雀', 'special'))
    monkeypatch.setattr(farm, 'lock_star', lambda image: None)
    ui._field_starting = True
    with ui.particle_gate(CAMP), pytest.raises(farm.ParticleSpecialStop) as stop:
        ui.field_kibo_plates()
    assert stop.value.args[0] == ('name', '星彩火花雀')
    # In a fight and in a challenge it pauses as every other kibo does
    ui._field_starting = False
    with ui.particle_gate(CAMP):
        assert ui.field_kibo_plates() == ui.raw


@pytest.mark.parametrize('unproven', ['usual', 'strict'])
def test_the_kibo_of_a_camp_next_to_it(monkeypatch, unproven):
    """12-24: a 雾粘蛙 of the camp 24.7 m away stood in that of 雾球蛙 and was left"""
    near, far = (RouteTarget(position=(10. + away, 20.), kind='enemy_fixed', object_id=2, spawner=1, plane=100000,
                             ref=ref, reborn='6|600') for away, ref in ((24.7, 5074), (31., 5012)))
    asked = []
    monkeypatch.setattr(farm, 'select_targets', lambda plane, categories: asked.append(plane) or [near, far])
    ui = _ui(monkeypatch, unproven=unproven)
    with ui.particle_gate(CAMP) as gate:
        species = set(gate.names.values())
    other = set(farm.target_camp(near).species)
    assert other and species == ({500156} | other if unproven == 'usual' else {500156})
    assert bool(asked) == (unproven == 'usual')


def _look_on(monkeypatch):
    ui, done = _ui(monkeypatch), []
    monkeypatch.setattr(farm, 'lock_star', lambda image: None)
    ui.is_field_locked_on, ui.loop = lambda: False, lambda timeout: ()
    monkeypatch.setattr(farm, 'time', SimpleNamespace(time=lambda: 100.))
    ui.particle_turn = lambda degree: done.append(('turn', round(degree)))
    ui.joystick_hold = lambda dx, dy, duration: done.append(('walk', round(dx), duration))
    return ui, done


@pytest.mark.parametrize('target, steps', [
    # (seconds ago, x, size)
    ((1, 640, 1.), [('walk', 0, 1.4)]),
    # The camera is 60 degrees high
    ((1, 1100, 1.), [('turn', 36), ('walk', 0, 1.4)]),
    ((1, 180, 1.6), [('turn', -36), ('walk', 0, .8)]),
    # Right before her
    ((1, 660, 2.8), []),
    ((farm.SEEN_SECONDS + 1, 640, 1.), [('turn', 120)]),
])
def test_to_what_was_seen(monkeypatch, target, steps):
    ui, done = _look_on(monkeypatch)
    ago, x, size = target
    ui._particle_target = 100. - ago, x, size
    assert ui.field_look_on()
    assert done == steps


def test_no_more_turns_where_nothing_is(monkeypatch):
    ui, done = _look_on(monkeypatch)
    assert [ui.field_look_on() for _ in range(4)] == [True, True, False, False]
    assert done == [('turn', 120)] * 2
    ui._field_own = True
    assert ui.field_look_on() and len(done) == 2


@pytest.mark.parametrize('seen, x', [
    # Its own, then one that is not read, then what is locked on; not a kibo of another species
    ({BESIDE: OWN_ID, OVER: 0}, BESIDE[0]), ({BESIDE: 0, OVER: OTHER_ID}, BESIDE[0]), ({}, STAR[0]),
    ({OVER: OTHER_ID}, None),
])
def test_what_is_walked_to(monkeypatch, seen, x):
    ui, _ = _start(monkeypatch, [(seen, STAR, 1.)])
    assert (ui._particle_target and ui._particle_target[1]) == x


class _Button:
    """The lock-on button: a tap locks on if something is there, and lets go of what is locked"""

    def __init__(self, ui, on, there=True, gold=False):
        self.on, self.there, self.gold, self.taps = on, there, gold, 0
        ui.field_tap = self.tap
        ui.is_field_locked_on = lambda: self.on or self.gold
        ui.field_special_now = lambda: False
        ui.loop = lambda timeout: ()

    def tap(self, button):
        self.taps += 1
        self.on = not self.on and self.there


@pytest.mark.parametrize('on, star, there, taps, locked, idle', [
    (False, None, True, 1, True, False),
    # Still on from the camp before (12-24 00:26 and 00:32): not let go, or taken again
    (True, STAR, True, 0, True, False),
    (True, None, True, 2, True, False),
    # Nothing to lock on: no waiting
    (False, None, False, 1, False, True),
])
def test_a_tap_does_not_let_go(monkeypatch, on, star, there, taps, locked, idle):
    ui = _ui(monkeypatch)
    monkeypatch.setattr(field, 'lock_star', lambda image: star)
    button = _Button(ui, on, there)
    assert ui.field_start([], False)
    assert (button.taps, button.on, ui._field_idle) == (taps, locked, idle)
    assert ui._field_lock_new


def test_on_golden_ground_a_lock_is_not_let_go(monkeypatch):
    ui = _ui(monkeypatch)
    monkeypatch.setattr(field, 'lock_star', lambda image: None)
    button = _Button(ui, False, gold=True)
    assert ui.field_start([], False)
    assert button.taps == 1 and button.on and ui._field_gold


def test_near_a_kibo_that_is_not_read_nothing_is_waited_for(monkeypatch):
    ui = _ui(monkeypatch)
    _Button(ui, False)
    assert not ui.field_start([KiboPlate(NEAR, 1.)], False) and ui._field_idle


def test_a_lock_on_what_is_not_attacked_is_let_go(monkeypatch):
    ui, done = _look_on(monkeypatch)
    button = _Button(ui, True)
    assert ui.field_look_on() and button.taps == 1 and not button.on
    # The ground looks like the button
    ui._field_gold, button.on = True, True
    assert ui.field_look_on() and button.taps == 1


class _Camp:
    """Looks of field_fight() at a camp with the star of lock-on on it from the camp before"""

    def __init__(self, monkeypatch, seen, star, reading=None, unproven='usual'):
        self.lines, self.done = {}, []
        self.ui = ui = _ui(monkeypatch, plates=[KiboPlate(icon, 1., level=True) for icon in seen], unproven=unproven)
        monkeypatch.setattr(challenge_plates, 'plate_reading', lambda image, plate, names: seen[plate.icon])
        for module in (farm, field):
            monkeypatch.setattr(module, 'lock_star', lambda image: star)
        monkeypatch.setattr(farm.logger, 'attr', lambda name, text: self.lines.update({name: str(text)}))
        monkeypatch.setattr(FieldCombat, 'field_attack', lambda ui, taps=3: self.done.append('attack'))
        ui.field_tap = lambda button: self.done.append('lock')
        ui.particle_turn = lambda degree: self.done.append(f'turn {degree:.0f}')
        ui.joystick_hold = lambda dx, dy, duration: self.done.append(f'walk {duration}')
        ui.is_field_locked_on, ui.field_special_now, ui.loop = lambda: True, lambda: False, lambda timeout: ()

    def looks(self, count=4):
        self.ui._field_starting, locked = True, False
        for _ in range(count):
            self.ui.device.image = np.zeros((720, 1280, 3), np.uint8)
            locked = self.ui.field_start(self.ui.field_kibo_plates(), locked)


READ_OWN, READ_OTHER = (OWN_ID, '火花雀', ''), (OTHER_ID, '森浮浮', '')
STAR_BESIDE = (887, 420)


@pytest.mark.parametrize('seen, star, attacks, why', [
    ({OVER: READ_OWN, BESIDE: READ_OTHER}, STAR, 3, {'its own': 4}),
    # The star is on the bystander, the camp's own one stands next to the crosshair
    ({OVER: READ_OWN, BESIDE: READ_OTHER}, STAR_BESIDE, 0, {'another one locked on': 4}),
    # A species that is not known, a name like one of the camp
    ({OVER: READ_OWN, BESIDE: (0, '火花省', 'text')}, STAR, 0, None),
    ({OVER: (0, '火花省', 'text')}, STAR, 0, None),
    # Something may stand before the name
    ({OVER: (0, '火花雀', 'place')}, STAR, 0, None),
])
def test_what_is_attacked_with_the_lock_of_before(monkeypatch, seen, star, attacks, why):
    camp = _Camp(monkeypatch, seen, star)
    with camp.ui.particle_gate(CAMP):
        camp.looks()
    # The lock is not touched on the first look, and nothing is hit before the look after it
    assert camp.done.count('attack') == attacks == camp.ui._particle_attacks
    assert why is None or camp.ui._particle_why == why
    assert camp.ui._field_idle == (star == STAR_BESIDE or not all(kibo for kibo, _, _ in seen.values()) and
                                   camp.ui._field_idle)


@pytest.mark.parametrize('beside', [False, True])
def test_a_special_kibo_of_the_species_of_the_camp(monkeypatch, beside):
    seen = {BESIDE if beside else OVER: (0, '星彩火花雀', 'special'), **({OVER: READ_OWN} if beside else {})}
    camp = _Camp(monkeypatch, seen, STAR)
    with camp.ui.particle_gate(CAMP), pytest.raises(farm.ParticleSpecialStop):
        camp.looks()
    assert not camp.done and camp.ui._particle_why == {'a special name': 1}


@pytest.mark.parametrize('kept, attacks', [(True, 0), (False, 3)])
def test_the_star_of_before_is_gone_on_the_next_look(monkeypatch, kept, attacks):
    """The view did not turn to what was locked before: the camp's own kibo at the crosshair is not what is hit"""
    camp = _Camp(monkeypatch, {OVER: READ_OWN}, None)
    stars = iter([STAR] if kept else [])
    monkeypatch.setattr(field, 'lock_star', lambda image: next(stars, None))
    with camp.ui.particle_gate(CAMP):
        camp.looks()
    assert camp.done.count('attack') == attacks


def test_a_line_of_every_visit(monkeypatch):
    camp = _Camp(monkeypatch, {OVER: READ_OWN}, STAR)

    def fight(target, provoke):
        with camp.ui.particle_gate(target):
            camp.looks()
        return 'none'

    camp.ui.particle_team_ok, camp.ui.particle_camp_fight = lambda: True, fight
    camp.ui.particle_capture = camp.ui.particle_sheet_keep = lambda *args, **kwargs: None
    camp.ui.particle_stop(SimpleNamespace(target=CAMP))
    line = camp.lines['ParticleVisit']
    assert ', none, ' in line and line.endswith("s, 3 attacks to start it, 0 turns, looks {'its own': 4}")


def test_a_star_without_a_plate_is_not_waited_for(monkeypatch):
    """12-24, 菇噜噜 at (866, 1110): 26 and 16 looks at a 重岩蹄 far off, 57 s each"""
    camp = _Camp(monkeypatch, {}, STAR)
    with camp.ui.particle_gate(CAMP):
        # The time of the picture counts, not that of the look: quick ones show the same moment
        for shown, idle in ((50., False), (50., False), (50.3, False), (50.9, False), (51., True)):
            camp.ui.device.frame_time = shown
            camp.looks(1)
            assert camp.ui._field_idle is idle, shown
        assert camp.ui._particle_why == {'locked on, no plate': 5}
    assert not camp.done


def test_a_plate_between_two_looks_without_one(monkeypatch):
    """12-24 08:58:28.7 to 31.2: not read for 1.7 s, then read from the same place"""
    looks = [({}, STAR, 1.), ({}, STAR, .6), ({OVER: OWN_ID}, STAR, .6), ({}, STAR, .6), ({}, STAR, .6)]
    for count in range(1, len(looks) + 1):
        ui, _ = _start(monkeypatch, looks[:count], corridor=False)
        assert not ui._field_idle, count


def test_a_star_without_a_plate_is_followed_twice(monkeypatch):
    ui, done = _look_on(monkeypatch)
    for _ in range(3):
        ui._particle_target = 99., 640, 0.
        assert ui.field_look_on()
    assert done == [('walk', 0, 1.4)] * 2 + [('turn', 120)]


@pytest.mark.parametrize('own_ago, seen, star_ago, quiet_ago, seconds, over', [
    (None, False, None, 99, farm.EMPTY_SECONDS - 1, False), (None, False, None, 99, farm.EMPTY_SECONDS, True),
    # The looks after a walk to a star (12-24 03:02, 雾球蛙, won: its first plate after 25 s)
    (None, False, 3, 99, farm.EMPTY_SECONDS + 1, False), (None, False, 7, 99, farm.EMPTY_SECONDS + 1, True),
    (None, True, None, 99, farm.EMPTY_SECONDS, False), (None, True, None, 99, farm.SEEN_OWN_SECONDS, True),
    # Its plate flickers: one look without it
    (2, True, None, 99, farm.SEEN_OWN_SECONDS + 1, False), (9, True, None, 99, farm.SEEN_OWN_SECONDS + 1, True),
    (0, True, None, 99, farm.VIEW_OWN_SECONDS, True),
    # 12-24 08:55, 小黑小白: left while its plate was read, before the quiet after another look was over
    (0, True, None, 12, farm.VIEW_OWN_SECONDS + 1, False), (0, True, None, 26, farm.VIEW_OWN_SECONDS + 1, True),
    (0, True, None, 1, farm.MOST_SECONDS, True)])
def test_the_seconds_of_a_camp_without_a_fight(monkeypatch, own_ago, seen, star_ago, quiet_ago, seconds, over):
    ui, done = _look_on(monkeypatch)
    ui._particle_since, ui._particle_seen_own, ui._field_own = 100. - seconds, seen, own_ago == 0
    ui._particle_own_at = 100. - own_ago if own_ago is not None else 0.
    ui._particle_star_at = 100. - star_ago if star_ago is not None else 0.
    ui._field_kibo_at = 100. - quiet_ago
    assert ui.particle_time_over() is over and ui.field_look_on() is not over


def test_a_plate_that_flickers_does_not_let_go_of_the_lock(monkeypatch):
    """12-24 08:58, 菇噜噜: read, two looks 'place', read again from the same place"""
    seen = {OVER: READ_OWN}
    camp = _Camp(monkeypatch, seen, STAR)
    locked = False
    with camp.ui.particle_gate(CAMP):
        camp.ui._field_starting = True
        for reading in (READ_OWN, READ_OWN, (0, '火花雀', 'place'), (0, '火花雀', 'place'), READ_OWN):
            seen[OVER] = reading
            camp.ui.device.image = np.zeros((720, 1280, 3), np.uint8)
            before = len(camp.done)
            plates = camp.ui.field_kibo_plates()
            camp.ui._field_kibo_at = 0.
            locked = camp.ui.field_start([], locked)
            assert not camp.ui._field_idle and (reading == READ_OWN or len(camp.done) == before), plates
    assert camp.done.count('attack') == 2 and 'lock' not in camp.done


def test_its_own_kibo_is_turned_to_while_nothing_may_be_attacked(monkeypatch):
    ui, done = _look_on(monkeypatch)
    ui._field_own, ui._particle_target = True, (100., 1043, 1.5)
    assert ui.field_look_on() and done == [('turn', 33), ('walk', 0, .8)]
    monkeypatch.setattr(farm, 'lock_star', lambda image: STAR)
    ui._particle_target = 100., 1043, 1.5
    assert ui.field_look_on() and len(done) == 2


def test_a_kibo_of_the_camp_aside_is_faced_before_the_lock_on(monkeypatch):
    camp = _Camp(monkeypatch, {BESIDE: READ_OWN}, None)
    with camp.ui.particle_gate(CAMP):
        camp.looks(1)
        assert camp.done == ['turn 23', 'walk 1.4'] and not camp.ui._field_lock_new
        camp.looks(2)
    # Not for ever, and nothing is hit before the look after the lock-on
    assert camp.done.count('turn 23') == farm.LOCK_FACES and 'lock' in camp.done and 'attack' not in camp.done


def test_a_kibo_that_is_not_sure_is_not_faced_before_the_lock_on(monkeypatch):
    camp = _Camp(monkeypatch, {BESIDE: READ_OWN, OVER: (0, '火花雀', 'place')}, None)
    with camp.ui.particle_gate(CAMP):
        camp.looks(1)
    assert not any(step.startswith(('turn', 'attack')) for step in camp.done)


def test_closer_after_attacks_that_started_nothing(monkeypatch):
    """12-24 08:58, 菇噜噜: three bursts at it and no fight"""
    camp = _Camp(monkeypatch, {OVER: READ_OWN}, STAR)
    with camp.ui.particle_gate(CAMP):
        camp.looks(4)
        assert camp.ui._particle_missed is not None
    assert [step for step in camp.done if step != 'lock'] == ['attack', 'attack', 'walk 0.8', 'attack', 'walk 0.8']
