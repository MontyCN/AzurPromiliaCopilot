"""
The signs of a special kibo close by (live 12-22, 岩甲蜥): the word SPECIAL on its plate, the marker above the
crosshair under the rate of a lock, and that a card flies only at one of them.
"""
from dataclasses import replace
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from module.config.config import Config
from tasks.combat.enemy import enemy_bars
from tasks.kibo import catch, shiny, special_catch
from tasks.kibo.catch import AIM_CANCEL, KiboCatchUI
from tasks.kibo.marker import SpecialMarker, marker_over_crosshair, special_markers
from tasks.kibo.plate import KiboPlate
from tasks.kibo.special_catch import AIM_LOOK, SpecialKiboCatch
from tasks.kibo.special_plate import (
    SpecialPlate, is_special_word, name_below, read_special, special_fight_plates, special_plate_name, special_plates)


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


class TestName:
    """12-24: a 辣鸡 caught, told as 摩空球, whose larger plate stood in front of its own"""

    @staticmethod
    def namer(frame):
        main = Aimer([(None, False)])
        main.device.image = load(f'kibo/{frame}')
        main.special_sign = lambda seconds=1.2: None
        main.special_read_name = lambda marker=None: pytest.fail('the plate of another kibo is read')
        return main

    def test_below_the_word(self):
        assert self.namer('special_name_calm').special_name_here() == '辣鸡'

    def test_another_plate_in_front(self):
        assert self.namer('special_name_hidden').special_name_here() == ''

    def test_read_on_the_way(self):
        main = self.namer('special_name_hidden')
        main.special_sign = lambda seconds=1.2: pytest.fail('read already')
        assert main.special_name_here(SpecialPlate((640, 200), 43, name='辣鸡')) == '辣鸡'

    def test_close_by(self):
        # Larger than what is read around the word
        plates = special_plates(image := load('kibo/jp_lock_plate'))
        assert plates[0].name == '' and special_plate_name(image, plates[0]).startswith('星彩')

    @pytest.mark.parametrize('rows, name', [
        ([((640, 212), 30, 'Lv.58'), ((641, 223), 30, '辣鸡')], '辣鸡'),
        # Of the plate beside it or far below
        ([((610, 223), 40, '摩空球')], ''), ([((642, 270), 40, '摩空球')], ''), ([((640, 180), 40, '摩空球')], ''),
        ([((640, 223), 30, '54.5%')], '')])
    def test_place(self, rows, name):
        assert name_below((640, 200), 44, rows) == name


class TestFollowed:
    """12-24: 11 s from the first lock to the throw, every look read the word for half a second"""

    def test_without_reading(self, monkeypatch):
        image = load('kibo/special_name_calm')
        plate = special_plates(image)[0]
        main = Aimer([(None, True)])
        main.device.image = image
        monkeypatch.setattr(special_catch, 'read_special', lambda *args, **kwargs: pytest.fail('read'))
        monkeypatch.setattr(special_catch, 'special_markers', lambda *args: pytest.fail('looked for a marker'))
        (x, _), sign = SpecialKiboCatch.special_target(main, replace(plate, point=(plate.point[0] + 80, 200)))
        assert sign == 'plate' and x == pytest.approx(plate.point[0], abs=15) and main._special_tracked

    @staticmethod
    def aimer(frames):
        """Its word was read ahead on the look before, the frames are the ones that show the lock"""
        plate = SpecialPlate((640, 280), 44)
        main = Aimer([(None, True)])

        def target(near=None):
            main._special_word, main._special_tracked = plate, True
            return plate.body, 'plate'

        def screenshot():
            main.device.image = frames.pop(0) if len(frames) > 1 else frames[0]

        main.special_target, main.aim_screenshot = target, screenshot
        return main

    def test_read_again_before_the_throw(self):
        # The word on the frame is 125 px higher than the crosshair needs it
        image = load('kibo/special_name_calm')
        ahead = np.roll(image, 125, axis=0)
        main = self.aimer([np.zeros_like(image), image, ahead])
        assert main.special_aim() and main.hold.log == ['throw']
        assert main._special_word.point[1] == pytest.approx(280, abs=8)

    def test_a_glow_is_no_proof(self):
        main = self.aimer([np.zeros((720, 1280, 3), np.uint8)])
        assert not main.special_aim() and main.hold.log == ['cancel']


@pytest.mark.parametrize('read', ['辣鸡NEW', '辣鸡 NEW', '辣鸡'])
def test_the_badge_is_no_part_of_the_name(monkeypatch, read):
    ui = Aimer([(None, False)])
    ui.caught_kibo = None
    ui.is_get_pet = lambda: True
    ui.device.click = lambda button: None
    monkeypatch.setattr(catch, 'OCR_GET_PET_NAME', SimpleNamespace(ocr_single_line=lambda image: read))
    assert ui.handle_get_pet() and ui.caught_name == '辣鸡' and ui.caught_kibo.cn == '辣鸡'


class TestCovered:
    """The word hidden, or another kibo at the crosshair too: no throw, and no waiting for ever"""

    @staticmethod
    def other(monkeypatch, plates, frame='special_name_calm'):
        main = Aimer([(None, True)])
        main.device.image = load(f'kibo/{frame}')
        if plates is not None:
            monkeypatch.setattr(special_catch, 'guard_plates', lambda image, area=None: plates)
            monkeypatch.setattr(special_catch, 'has_label', lambda image, plate: True)
            monkeypatch.setattr(special_catch, 'plate_scale', lambda image, plate: 0.)
        main._special_word = SpecialPlate((640, 285), 40)
        return main.special_other_ahead()

    @pytest.mark.parametrize('plate, ahead', [
        # Its own level
        (((655, 294), 1.), False),
        # One before it, one beside it, one whose body is far above the crosshair
        (((700, 170), 3.4), True), (((900, 294), 1.), False), (((655, 100), 1.), False),
        # Its plate at the same height as the word
        (((640, 285), 2.), True)])
    def test_another_plate(self, monkeypatch, plate, ahead):
        assert self.other(monkeypatch, [KiboPlate(plate[0], 0.9, plate[1])]) is ahead

    def test_its_own_plate_on_a_frame(self, monkeypatch):
        assert not self.other(monkeypatch, None)

    @staticmethod
    def ahead(image, plate):
        """special_other_ahead() with the body of the word moved to the crosshair"""
        main = Aimer([(None, True)])
        main.device.image = np.roll(image, (360 - plate.body[1], 640 - plate.body[0]), axis=(0, 1))
        main._special_word = replace(plate, point=(640, plate.point[1] + 360 - plate.body[1]))
        return main.special_other_ahead()

    def test_letters_hidden(self):
        # 「SPECI」 is a shorter word, its own level is farther from it then
        image = load('kibo/special_name_calm')
        x, y = special_plates(image)[0].point
        image[y - 7:y + 6, x + 10:x + 24] = 60
        plate = read_special(image, (x, y))
        assert plate.width < 38 and not self.ahead(image, plate)

    def test_another_one_in_front(self):
        image = load('kibo/special_name_hidden')
        assert self.ahead(image, special_plates(image)[0])

    @pytest.mark.parametrize('word, other', [(None, False), (True, True)])
    def test_given_up_after_a_while(self, monkeypatch, word, other):
        clock = [100.]
        monkeypatch.setattr('alasio.base.timer.time.perf_counter', lambda: clock[0])
        main = TestFollowed.aimer([np.zeros((720, 1280, 3), np.uint8)])

        def ahead():
            clock[0] += 1.
            main._special_word = SpecialPlate((640, 280), 44) if word else None
            return bool(word)

        def loop(**kwargs):
            for _ in range(200):
                yield

        main.special_word_ahead, main.special_other_ahead, main.loop = ahead, lambda: other, loop
        assert not main.special_aim() and main.hold.log == ['cancel'] and main._special_covered
        assert special_catch.AIM_HIDDEN_SECONDS <= clock[0] - 100 <= special_catch.AIM_HIDDEN_SECONDS + 2


class TestUnreadName:
    @pytest.fixture
    def record(self, monkeypatch):
        record = shiny.ShinyRecord(None, readonly=True)
        monkeypatch.setattr(shiny.ShinyRecord, 'for_config', classmethod(lambda cls, config: record))
        return record

    @pytest.fixture
    def told(self, monkeypatch):
        told = []
        monkeypatch.setattr('module.notify.notify_shiny', lambda config, **kwargs: told.append(kwargs))
        return told

    @pytest.mark.parametrize('caught, kept', [('辣鸡', '辣鸡'), ('', '')])
    def test_caught_and_completed(self, record, told, caught, kept):
        main = Aimer([(None, False)])
        main.__dict__['minimap'] = SimpleNamespace(plane=101000, position=(243.9, 184.4))
        main.special_steps_clear('test')
        for name in ('special_follower_away', 'special_end'):
            setattr(main, name, lambda: None)
        sign = SpecialPlate((640, 285), 40)
        main.special_approach = lambda *args, **kwargs: sign
        main.special_name_here = lambda sign=None: ''
        thrown = []

        def catch_it(marker, kind):
            thrown.append(kind)
            main.caught_name = caught
            return 'caught'

        main.special_catch = catch_it
        main.field_attack = lambda *args, **kwargs: pytest.fail('attacked')
        assert main.special_run() == 'caught' and thrown == ['']
        assert '名字看不清' in told[0]['action'] and '绝不攻击' in told[0]['action']
        seen, last = record.rows
        assert (seen['status'], last['status']) == ('seen', 'caught')
        assert kept in seen['name'] and seen['name'] == last['name']
        assert bool(seen.get('unread')) == (not caught)
        assert ('名字看不清' in told[1]['action']) == (not caught)


@pytest.mark.parametrize('x', [660, 688, 693, 697, 720])
def test_after_the_word_where_the_glow_is_ahead_already(x):
    """The middle of the glow is up to 16 px off that of the word: the finger stood still at the edge of what is near"""
    image = load('kibo/special_name_hidden')
    plate = special_plates(image)[0]
    main = Aimer([(None, True)])
    main.special_target = lambda near=None: SpecialKiboCatch.special_target(main, near)
    # The large plate beside it is not what this is about
    main.special_other_ahead = lambda: False
    start = [0]

    def screenshot():
        # Read once in the middle, out of reach of a lock, then it steps aside to x and stands there
        turned = main.hold.offset[0] - start[0]
        shift = (x if main.looked > 1 else 760) - plate.point[0] - round(turned * special_catch.AIM_GAIN)
        main.device.image = np.roll(image, (360 - plate.body[1], shift), axis=(0, 1))

    def loop(**kwargs):
        for main.looked in range(1, 13):
            if main.looked == 2:
                start[0] = main.hold.offset[0]
            screenshot()
            yield

    main.loop, main.aim_screenshot = loop, screenshot
    assert main.special_aim() and main.hold.log[-1] == 'throw' and main.looked <= 5


def test_never_locked_and_only_a_glow(monkeypatch):
    """Another glow was followed: looked for once more instead of ending with a kibo that is not locked from here"""
    main = TestFollowed.aimer([np.zeros((720, 1280, 3), np.uint8)])
    main.is_target_locked = lambda: False
    main.device.image = np.zeros((720, 1280, 3), np.uint8)
    seen = []

    def ahead():
        seen.append(1)
        main._special_word = None
        return False

    main.special_word_ahead = ahead
    target, timer = main.special_target, special_catch.Timer
    main.special_target = lambda near=None: target(near) if not seen else None
    monkeypatch.setattr(special_catch, 'Timer', lambda limit, count=0: timer(0, count=count))
    assert not main.special_aim()
    # Once around from here, then the end
    assert seen == [1] and len(main.hold.log) == len(AIM_LOOK) + 1
