"""The look round for a name plate, on a view that turns as the game's does"""
import math
import statistics
from types import SimpleNamespace

import pytest

from tasks.kibo import kibo
from tasks.kibo.plate import PLATE_AREA, KiboPlate
from tasks.map.resource.resource import angle_diff
from tests.map.camera_view import View, Walker, known


class Look(Walker):
    kibo_look = kibo.KiboCatch.kibo_look
    kibo_plates_wanted = kibo.KiboCatch.kibo_plates_wanted
    kibo_lock_off = kibo.KiboCatch.kibo_lock_off

    def is_field_locked_on(self, image=None):
        return False

    def update(self, image, now=None):
        self.camera = image
        self._camera_seen(image, self.device.now if now is None else now)
        return SimpleNamespace(camera=image)


@pytest.fixture
def look(monkeypatch):
    def run(at, seed=0, bearing=30., held=False, per_px=.35):
        view = View(monkeypatch, bearing=bearing, seed=seed, noise=1., held=held, per_px=per_px)
        view.joystick.camera_drag = known()
        view.shots = []

        def screenshot():
            view.image = view.cone()
            # What the frame shows, the view turns on while it is searched
            view.frame = view.view()
            return view.image

        def plates(image, **kwargs):
            # The search takes its time
            view.shots.append(view.frame)
            view.now += .55
            diff = angle_diff(at, view.shots[-1]) if at is not None else 180.
            x = kibo.CROSSHAIR[0] + math.tan(math.radians(diff)) * kibo.FOCAL_PX
            if abs(diff) < 60 and PLATE_AREA[0] <= x <= PLATE_AREA[2]:
                return [KiboPlate(icon=(round(x) - (KiboPlate(icon=(0, 0), similarity=1.).body[0]), 200),
                                  similarity=.9)]
            return []

        view.screenshot = screenshot
        monkeypatch.setattr(kibo, 'kibo_plates_fast', plates)
        monkeypatch.setattr(kibo, 'has_label', lambda image, plate: True)
        monkeypatch.setattr(kibo, 'kibo_level_plates', lambda image: [])
        start = view.now
        found = Look(view).kibo_look()
        return found, view.now - start, view.shots
    return run


def test_no_gap(look):
    """Wherever a kibo stands, a look round finds it"""
    for at in range(0, 360, 5):
        found, _, _ = look(at, seed=at)
        assert found is not None and abs(angle_diff(found, at)) < 6, at


def test_factor_of_the_drag_wrong(look):
    """A view that turns 10 % further than known, before that is learnt: the next step makes up for it"""
    for per_px in (.3, .385):
        missed = [at for at in range(0, 720, 3) if look(at % 360, seed=at, per_px=per_px)[0] is None]
        assert not missed, per_px


def test_seconds(look):
    seconds, views = zip(*[(s, len(shots)) for _, s, shots in (look(None, seed=k) for k in range(40))])
    assert statistics.median(views) == 5 and max(views) <= 6
    # 21 to 28 s live on 12-23 before that
    assert statistics.median(seconds) < 10


def test_view_that_does_not_turn(look):
    found, _, shots = look(None, held=True)
    assert found is None and len(shots) == kibo.KIBO_LOOKS


class Views:
    """What one picture shows, for the choice of the plate"""
    def __init__(self, monkeypatch, icon=(), level=()):
        self.device = SimpleNamespace(image=None)
        monkeypatch.setattr(kibo, 'kibo_plates_fast', lambda image: list(icon))
        monkeypatch.setattr(kibo, 'has_label', lambda image, plate: True)
        monkeypatch.setattr(kibo, 'kibo_level_plates', lambda image: list(level))

    kibo_plates_wanted = kibo.KiboCatch.kibo_plates_wanted


def named(name, level=True):
    return KiboPlate(icon=(600, 200), similarity=.8, level=level, name=name)


def test_plate_without_the_icon(monkeypatch):
    """木兜兜 and 林蓬蓬 of 弗利斯城邦, never caught: a level and a name, no icon"""
    plates = [named('木兜兜'), named(''), named('E')]
    assert Views(monkeypatch, level=plates).kibo_plates_wanted() == plates[:1]
    assert Views(monkeypatch, level=plates).kibo_plates_wanted(lambda p: False) == []


def test_wanted_plate_beside_one_with_the_icon(monkeypatch):
    full, new = named('晶晶萤', level=False), named('木兜兜')
    view = Views(monkeypatch, icon=[full], level=[new])
    assert view.kibo_plates_wanted() == [full]
    assert view.kibo_plates_wanted(lambda p: p.name == '木兜兜') == [new]


class Locked:
    kibo_lock_off = kibo.KiboCatch.kibo_lock_off

    def __init__(self, taps):
        self.left, self.tapped = taps, 0
        self.device = SimpleNamespace(screenshot=lambda: None)

    def is_field_locked_on(self, image=None):
        return self.tapped < self.left

    def field_tap(self, button):
        self.tapped += 1


def test_lock_off_before_the_look(monkeypatch):
    monkeypatch.setattr(kibo, 'LOCK_OFF_SECONDS', .01)
    for taps, free in ((0, True), (1, True), (9, False)):
        task = Locked(taps)
        assert task.kibo_lock_off() is free
        assert task.tapped == min(taps, kibo.LOCK_OFF_TAPS)
