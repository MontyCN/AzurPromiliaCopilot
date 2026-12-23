"""Plates at a particle camp: the camp's own kibo are targets, other kibo pause, a special kibo stops the camp."""
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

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


def _ui(monkeypatch, labels=(), plates=(), special=None, corridor=True):
    ui = ParticleFarm.__new__(ParticleFarm)
    ui.device = SimpleNamespace(image=np.zeros((720, 1280, 3), np.uint8))
    ui.raw = list(plates)
    ui.special = special
    monkeypatch.setattr(challenge_plates, 'read_labels', Mock(side_effect=lambda image: list(labels)))
    monkeypatch.setattr(FieldCombat, 'field_kibo_plates', lambda self: list(self.raw))
    monkeypatch.setattr(FieldWorldGuard, 'field_special_kibo', lambda self: self.special)
    monkeypatch.setattr(farm, 'in_corridor', lambda ui, target, guard, plate: corridor)
    return ui


@pytest.mark.parametrize('tags,corridor,kept,own', [
    ([OWN], True, False, True),
    ([OWN_MISREAD], True, False, True),
    # Cut short: let through, no proof
    ([OWN_CUT], True, False, False),
    ([OTHER], True, True, False),
    # No readable tag: a target only inside the camp's spawn corridor
    ([(None, UNTAGGED)], True, False, False),
    ([(None, UNTAGGED)], False, True, False),
    # One name read, the plate beside it not
    ([OWN, (None, KiboPlate((300, 300), .8))], True, False, False),
])
def test_camp_plates(monkeypatch, tags, corridor, kept, own):
    labels = [label for label, _ in tags if label is not None]
    plates = [plate for _, plate in tags]
    ui = _ui(monkeypatch, labels, plates, corridor=corridor)
    # Away from a camp every plate keeps FieldCombat's guard
    assert ui.field_kibo_plates() == plates
    with ui.particle_gate(CAMP) as gate:
        assert gate.confirmed and set(gate.names.values()) == {500156}
        assert ui.field_kibo_plates() == (plates if kept else [])
        # What may be attacked while it stands still
        assert ui._field_own == own
    assert ui._particle_gate is None
    assert ui.field_kibo_plates() == plates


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
    monkeypatch.setattr(challenge_plates, 'read_labels', lambda image: [OWN[0]])
    ui.device.image = ui.device.image.copy()
    assert gate.filter(ui, [OWN[1]]) == [] and gate.own
    assert gate.filter(ui, []) == [] and not gate.own
