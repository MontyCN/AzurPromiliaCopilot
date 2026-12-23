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
    ui.device = SimpleNamespace(image=np.zeros((720, 1280, 3), np.uint8))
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
