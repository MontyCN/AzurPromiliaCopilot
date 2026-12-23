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
