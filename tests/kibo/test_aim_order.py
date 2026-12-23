"""
The order starlink_aim() looks for a kibo in: by its plate before the small moves for the aim assist (12-18..23: "No
kibo plate" in 20 of 21 aims that came to the plate, the moves had taken 10 s and the kibo had walked on), and a second
look if it walked out of the crosshair before the release.
"""
from types import SimpleNamespace

import numpy as np
import pytest

from tasks.kibo import catch
from tasks.kibo.catch import CROSSHAIR, KiboCatchUI
from tasks.kibo.plate import KiboPlate


class Hold:
    def __init__(self):
        self.offset = (0, 0)
        self.ended = ''

    def move(self, offset, wait=0):
        self.offset = offset

    def jitter(self):
        pass

    def release(self):
        self.ended = 'release'

    def release_moving(self):
        self.ended = 'release moving'

    def cancel(self):
        self.ended = 'cancel'


class Aim(KiboCatchUI):
    """`finds` are the ways that find the kibo, `rates` what the lock panel shows before each release."""

    def __init__(self, finds, rates=(80.,)):
        self.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8))
        self.hold = Hold()
        self.finds = finds
        self.rates = list(rates)
        self.asked = []
        self.locked = False

    def aim_hold(self):
        return self.hold

    def aim_screenshot(self):
        pass

    def aim_cancel(self, hold):
        hold.cancel()

    def ask(self, way):
        self.asked.append(way)
        self.locked = way in self.finds
        return self.locked

    def aim_lock_still(self, hold):
        return self.locked or (not self.asked or self.asked[-1] == 'lost') and self.ask('ahead')

    def is_target_locked(self):
        return self.locked

    def aim_plate(self, hold, steps=8, start=None, offset=(0, 0)):
        return self.ask('plate')

    def aim_nudge(self, hold):
        return self.ask('assist')

    def aim_find(self, hold, sweep=None, **kwargs):
        return self.ask('sweep')

    def starlink_rate(self):
        rate = self.rates.pop(0)
        if not rate:
            self.locked = False
            self.asked.append('lost')
        return rate

    def starlink_progress(self):
        return None

    def appear(self, button, *args, **kwargs):
        return False


@pytest.mark.parametrize('finds, asked', [
    (['ahead', 'plate'], ['ahead']),
    (['plate', 'assist'], ['ahead', 'plate']),
    (['assist', 'sweep'], ['ahead', 'plate', 'assist']),
    (['sweep'], ['ahead', 'plate', 'assist', 'sweep']),
])
@pytest.mark.parametrize('adsorb', [False, True])
def test_order(finds, asked, adsorb):
    aim = Aim(finds)
    assert aim.starlink_aim(adsorb=adsorb)
    assert aim.asked == asked
    assert aim.aim_how == asked[-1]
    assert aim.hold.ended == ('release moving' if adsorb else 'release')


def test_no_plates_asked():
    aim = Aim(['plate', 'assist'])
    assert aim.starlink_aim(use_plates=False)
    assert aim.asked == ['ahead', 'assist']


def test_nothing_found():
    aim = Aim([])
    assert not aim.starlink_aim()
    assert aim.asked == ['ahead', 'plate', 'assist', 'sweep']
    assert aim.hold.ended == 'cancel'


def test_walked_out_before_the_release():
    aim = Aim(['plate'], rates=[0., 80.])
    assert aim.starlink_aim(adsorb=True)
    assert aim.asked == ['ahead', 'plate', 'lost', 'ahead', 'plate']
    assert aim.hold.ended == 'release moving'


def test_walked_out_each_time():
    aim = Aim(['plate'], rates=[0., 0.])
    assert not aim.starlink_aim(adsorb=True)
    assert aim.asked.count('plate') == 2
    assert aim.hold.ended == 'cancel' and aim.aim_how == ''


def test_no_second_sweep():
    aim = Aim(['sweep'], rates=[0.])
    assert not aim.starlink_aim()
    assert aim.asked.count('sweep') == 1


def test_second_look_from_where_the_camera_is():
    """The first place of a throw after a miss is an absolute one, back there the kibo is out of the picture"""
    aim = Aim(['plate'], rates=[0., 80.])
    probes = []
    aim.aim_probe = lambda hold, offset, settle=None: probes.append(offset) or False
    assert aim.starlink_aim(offset=(0, 28))
    assert probes == [(0, 14)]
    assert aim.asked[-3:] == ['lost', 'ahead', 'plate']


class Plates(KiboCatchUI):
    def __init__(self, locked):
        self.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8))
        self.locked = locked
        self.looks = 0

    def aim_screenshot(self):
        self.looks += 1

    def is_target_locked(self):
        return self.locked


@pytest.mark.parametrize('locked, looks', [(True, 1), (False, 2)])
def test_one_look_on_the_body_with_its_rate(monkeypatch, locked, looks):
    """The plate of a species never caught (no icon) counts; a second look only while the rate does not show"""
    plate = KiboPlate(icon=(640, 260), similarity=.9, scale=1., level=True)
    offset = (CROSSHAIR[0] - plate.body[0], CROSSHAIR[1] - plate.body[1])
    monkeypatch.setattr(catch, 'guard_plates', lambda image: [plate])
    aim = Plates(locked)
    assert aim.aim_plate(Hold(), offset=offset)
    assert aim.looks == looks


def test_no_plate(monkeypatch):
    monkeypatch.setattr(catch, 'guard_plates', lambda image: [])
    aim = Plates(True)
    assert not aim.aim_plate(Hold())
    assert aim.looks == 1
