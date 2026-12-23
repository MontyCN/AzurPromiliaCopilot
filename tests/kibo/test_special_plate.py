"""
The signs of a special kibo close by (live 12-22, 岩甲蜥): the word SPECIAL on its plate, the marker above the
crosshair under the rate of a lock, and that a card flies only at one of them.
"""
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from module.config.config import Config
from tasks.combat.enemy import enemy_bars
from tasks.kibo import special_catch
from tasks.kibo.catch import AIM_CANCEL, KiboCatchUI
from tasks.kibo.marker import SpecialMarker, marker_over_crosshair, special_markers
from tasks.kibo.special_catch import AIM_LOOK, SpecialKiboCatch
from tasks.kibo.special_plate import SpecialPlate, is_special_word, special_fight_plates, special_plates


def load(name):
    return cv2.cvtColor(cv2.imread(f'collection/{name}.webp'), cv2.COLOR_BGR2RGB)


PLAIN = ['base/world_day', 'base/world_night', 'kibo/plate_world_day', 'kibo/plate_world_pink']


@pytest.mark.parametrize('text, expected', [
    ('SPECIAL', True), ('$PECIAL', True), ('ECHAL', True), ('SPE', False), ('Lv.21', False), ('PLACE', False),
    ('CENTRAL', False), ('SPECIALIST', False)])
def test_word(text, expected):
    assert is_special_word(text) is expected


class TestPlate:
    @pytest.mark.parametrize('name, point', [('special_plate_fight', (558, 291)), ('special_plate_far', (820, 293))])
    def test_fighting(self, name, point):
        image = load(f'kibo/{name}')
        # No marker shows then
        assert special_markers(image) == []
        plates = special_plates(image)
        assert len(plates) == 1
        assert plates[0].point == pytest.approx(point, abs=6)

    def test_above_the_bar(self):
        image = load('kibo/special_plate_fight')
        bars = enemy_bars(image)
        assert len(bars) == 1 and len(special_fight_plates(image, bars)) == 1

    @pytest.mark.parametrize('name', PLAIN)
    def test_plain(self, name):
        assert special_plates(load(name)) == []

    def test_distance(self):
        assert SpecialPlate((640, 300), 36).distance == 10
        assert SpecialPlate((640, 300), 90).body == (640, 457)


class TestMarkerOverCrosshair:
    @pytest.mark.parametrize('name, found', [
        ('kibo/special_lock_marker', True),
        # The ring of the lock covers its lower part
        ('kibo/special_lock_covered', True),
        # Leaves in front of the plate, and no marker in that moment
        ('kibo/special_lock_hidden', False), *((name, False) for name in PLAIN)])
    def test_frames(self, name, found):
        assert (marker_over_crosshair(load(name)) is not None) is found


class Hold:
    def __init__(self):
        self.offset, self.log = (0, 0), []

    def move(self, offset, wait=0):
        self.offset = offset
        self.log.append(offset)

    def release(self):
        self.log.append('release')

    def release_moving(self, steps=0):
        self.log.append('throw')

    def cancel(self):
        self.log.append('cancel')

    def cancel_x(self):
        self.log.append('x')


class TestCancel:
    @pytest.mark.parametrize('locked, end', [
        ([False], ['cancel']),
        # A kibo is locked where the finger went down: lifted there it is a throw
        ([True, False], [AIM_CANCEL[1], 'release']),
        ([True] * 4, [AIM_CANCEL[3], 'x'])])
    def test_never_on_a_lock(self, locked, end):
        ui = KiboCatchUI.__new__(KiboCatchUI)
        ui.device = SimpleNamespace(screenshot=lambda: None)
        looks = iter(locked)
        ui.is_starlink_open = lambda: True
        ui.is_target_locked = lambda: next(looks)
        hold = Hold()
        ui.aim_cancel(hold)
        assert hold.log[-len(end):] == end


class Aimer(SpecialKiboCatch):
    """Looks as (sign or None, locked), the last one for ever"""

    def __init__(self, looks):
        super().__init__(Config('template'), device=SimpleNamespace(
            image=np.zeros((720, 1280, 3), np.uint8), screenshot=lambda: None))
        self.looks, self.hold = list(looks), Hold()
        self._special_only = True

    def loop(self, **kwargs):
        for _ in range(40):
            yield
            if len(self.looks) > 1:
                self.looks.pop(0)

    def aim_hold(self):
        return self.hold

    def is_starlink_open(self):
        return True

    def special_target(self, near=None):
        return (self.looks[0][0], 'marker') if self.looks[0][0] is not None else None

    def is_target_locked(self):
        return self.looks[0][1]

    def aim_nudge(self, hold):
        return False

    def aim_cancel(self, hold):
        hold.log.append('cancel')

    def starlink_rate(self):
        return 100.

    def starlink_progress(self):
        return None

    def special_frame(self, what):
        return ''


HERE, ASIDE, LEFT = (645, 366), (800, 366), (300, 366)


class TestAim:
    def test_throw_at_its_sign(self):
        main = Aimer([(ASIDE, False), (HERE, True)])
        assert main.starlink_aim(sweep=None, offset=(0, 28))
        assert main.hold.log[-1] == 'throw' and main.hold.log[0][0] > 0
        assert main.aim_how == 'special marker' and main.aim_rate == 100.

    @pytest.mark.parametrize('looks', [
        # A lock at 100 % and no sign: any kibo
        [(None, True)],
        # The sign is somewhere else than the lock
        [(ASIDE, True)],
        [(None, False)],
        # Ahead, but out of reach
        [(HERE, False)]])
    def test_no_throw_without_it(self, looks):
        main = Aimer(looks)
        assert not main.starlink_aim(sweep=None)
        assert main.hold.log[-1] == 'cancel' and 'throw' not in main.hold.log

    def test_lost_on_the_way(self):
        # Live 12-23: at the left of the picture, gone on the next looks, and the finger went back to where it began
        main = Aimer([(LEFT, True)] + [(None, True)] * 4 + [(HERE, True)])
        assert main.starlink_aim(sweep=None)
        moves = [entry for entry in main.hold.log if isinstance(entry, tuple)]
        assert moves[0][0] < -50 and all(x <= moves[0][0] for x, _ in moves)

    def test_its_marker_at_the_edge(self):
        main = Aimer([(None, True)] * 2 + [(HERE, True)])
        main.sign_markers = lambda: [SpecialMarker((250, 420), 11, 'left')]
        assert main.starlink_aim(sweep=None)
        assert main.hold.log[0][0] < -100

    def test_its_marker_above_the_picture(self):
        # Live JP 12-23: she looked at the ground before her feet, its marker 13 m off at the top
        frames = [load('kibo/jp_lock_low'), load('kibo/jp_lock_plate')]
        main = Aimer([(None, False)])
        main.__dict__['minimap'] = SimpleNamespace(position=None)
        main.map_camera = 90.
        main.special_target = lambda near=None: SpecialKiboCatch.special_target(main, near)

        def loop(**kwargs):
            for _ in range(10):
                main.device.image = frames[main.hold.offset[1] < 0]
                yield

        main.loop = loop
        assert special_markers(frames[0])[0].side == 'up'
        main.starlink_aim()
        # Up first, then to its plate, left of the crosshair
        (first, up), (then, _) = main.hold.log[:2]
        assert up == special_catch.AIM_RISE and then < first - 10

    def test_the_camera_after_an_aim_without_a_throw(self):
        # It is remembered where she looks: the next walk went the wrong way
        main = Aimer([(None, True)] * 2 + [(None, False)])
        main.map_camera = 90.
        main.sign_markers = lambda: [SpecialMarker((1030, 420), 11, 'right')]
        assert not main.starlink_aim()
        turned = main.hold.offset[0] / special_catch.AIM_DEGREE
        assert turned > 100 and main.map_camera == pytest.approx((90 + turned) % 360)

    def test_no_drag_down_after_a_throw(self, monkeypatch):
        drags = []
        monkeypatch.setattr(KiboCatchUI, '_level_camera_pitch', lambda ui: drags.append(1))
        main = Aimer([(HERE, True)])
        main.is_in_starlink = lambda: False
        main.is_in_main = lambda: True
        main._level_camera_pitch()
        assert not drags
        # A bright sky hides the HUD
        main.is_in_main = lambda: False
        main._level_camera_pitch()
        assert len(drags) == 1
        main._special_only = False
        main._level_camera_pitch()
        assert len(drags) == 2

    def test_waits_on_the_lock(self):
        # Leaves hide the sign in turns: the finger stays where it is
        main = Aimer([(HERE, False)] + [(None, True)] * 5 + [(HERE, True)])
        assert main.starlink_aim()
        assert main.hold.log == ['throw']

    def test_looks_around_without_a_throw(self):
        main = Aimer([(None, False)])
        assert not main.starlink_aim()
        assert main.hold.log == [*AIM_LOOK, 'cancel']

    def test_frame(self, monkeypatch):
        main = Aimer([(None, True)])
        main.__dict__['minimap'] = SimpleNamespace(position=None)
        for name in ('special_lock_marker', 'special_lock_covered', 'special_plate_calm'):
            main.device.image = load(f'kibo/{name}')
            (x, y), _ = SpecialKiboCatch.special_target(main)
            assert abs(x - 640) <= special_catch.AIM_NEAR[0] and abs(y - 360) <= special_catch.AIM_NEAR[1]
        main.device.image = load('kibo/special_lock_hidden')
        assert SpecialKiboCatch.special_target(main) is None


class Walker(SpecialKiboCatch):
    """Signs one after the other, the last one for ever; the walks written down"""

    def __init__(self, signs, position=(100., 100.), camera=0.):
        super().__init__(Config('template'), device=SimpleNamespace(
            image=np.zeros((720, 1280, 3), np.uint8)))
        self.signs, self.walks, self.turns = list(signs), [], []
        minimap = SimpleNamespace(plane=100000, position=position)
        minimap.update = lambda image: SimpleNamespace(position=minimap.position, camera=camera)
        self.__dict__['minimap'] = minimap
        self.__dict__['joystick'] = SimpleNamespace(camera_turn=self.turns.append, camera_rest=lambda: None)

    def special_sign(self, seconds=1.2):
        return self.signs.pop(0) if len(self.signs) > 1 else self.signs[0]

    def special_search(self):
        return None

    def special_frame(self, what):
        return ''

    def special_follower_away(self):
        pass

    def ensure_on_foot(self):
        return True

    def camera_set(self, target, threshold=15, trials=5):
        self.turns.append(round(target))
        return True

    def goto(self, *waypoints):
        self.walks.append('goto')
        return ['arrive']

    def world_goto(self, plane, position, threshold=None, height=None, allow_teleport=True):
        assert not allow_teleport
        self.walks.append(position)
        self.minimap.position = position
        return True


PLATE = SpecialPlate((640, 300), 36)


class TestApproach:
    def test_plate_takes_over(self):
        # 20 m, then so close that the marker is gone and only the plate shows
        main = Walker([SpecialMarker((640, 300), 20), PLATE])
        assert main.special_approach() is PLATE
        assert main.walks == ['goto'] and main._special_at == pytest.approx((100., 110.))

    def test_a_rock_between(self):
        # Nothing shows from here, 12 m from where it was seen: from the next side it does
        main = Walker([None, None, None, PLATE])
        assert main.special_approach(position=(100., 112.)) is PLATE
        assert len(main.walks) == 2
        for spot in main.walks:
            assert np.hypot(spot[0] - 100, spot[1] - 112) == pytest.approx(special_catch.AROUND_METRES)

    def test_not_here(self):
        main = Walker([None])
        assert main.special_approach(position=(100., 112.)) is None
        # Each side once, over the whole catch
        assert len(main.walks) == len(special_catch.AROUND_TURNS)
        main.special_approach()
        assert len(main.walks) == len(special_catch.AROUND_TURNS)
