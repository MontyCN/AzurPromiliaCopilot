"""
The way to a special kibo by its marker, in a small world: the marker as the game draws it, on an ellipse for a kibo out
of the picture, with the distance through the air. Live 12-23: one 32 m off was left, the view cone had been read the
wrong way round.
"""
import math
from types import SimpleNamespace

import numpy as np
import pytest

from module.config.config import Config
from tasks.kibo import special_catch
from tasks.kibo.marker import MINIMAP_RIM, ORBIT, MinimapSpecial, SpecialMarker, marker_side
from tasks.kibo.special_catch import CATCH_METRES, LOST_LOOKS, SpecialKiboCatch, place_by_distances, way_left
from tasks.map.resource.resource import angle_diff, bearing, distance

FOCAL = 623.5


class Place(SpecialKiboCatch):
    """
    Args:
        kibo (tuple): x, z, metres above the ground
        camera (float): Where she looks at the start
        flipped (range): Readings of the view cone that are the wrong way round
        icon (str): 'always', 'riding' or '' for its figure on the minimap
        way_up (bool): If there is a way to the level it is on
        low (int): Px the view is too low by, after an aim
        hidden (int): Looks at the minimap until her place is found again
    """

    def __init__(self, kibo, camera=321., flipped=(), icon='', way_up=True, there=True, low=0, hidden=0):
        super().__init__(Config('template'), device=SimpleNamespace(
            image=np.zeros((720, 1280, 3), np.uint8), screenshot=lambda: None))
        self.kibo, self.view, self.flipped, self.icon, self.way_up = kibo, camera, flipped, icon, way_up
        self.there, self.low, self.hidden = there, low, hidden
        self.at, self.up, self.riding, self.cones = (100., 100.), 0., False, 0
        self.map_camera = camera
        self.__dict__['minimap'] = SimpleNamespace(plane=101000, position=self.at, update=self.cone)
        if hidden:
            self.minimap.position = None
        self.__dict__['joystick'] = SimpleNamespace(camera_turn=self.turn, camera_rest=lambda: None)
        self.walks, self.reports = [], []

    def cone(self, image, **kwargs):
        self.cones += 1
        self.minimap.position = self.at if self.cones > self.hidden else None
        return SimpleNamespace(position=self.minimap.position,
                               camera=(self.view + 180 * (self.cones in self.flipped)) % 360)

    def turn(self, degree):
        self.view = (self.view + degree) % 360

    def metres(self):
        return math.hypot(distance(self.at, self.kibo[:2]), self.kibo[2] - self.up)

    def special_marker(self, seconds=1.2):
        if not self.there or self.metres() > 35:
            return None
        off = angle_diff(bearing(self.at, self.kibo[:2]), self.view)
        flat = max(distance(self.at, self.kibo[:2]), .1)
        y = 300 - FOCAL * (self.kibo[2] - self.up) / flat - self.low
        metres = max(round(self.metres()), 1)
        if abs(off) < 38 and 128 < y < 590:
            return SpecialMarker((640 + FOCAL * math.tan(math.radians(off)), y), metres)
        # On the ellipse, in its direction in the view: far below it is at the bottom, as one behind her
        across, up = math.sin(math.radians(off)), math.cos(math.radians(off))
        if abs(off) < 38 and y >= 590:
            up = -up
        point = 640 + ORBIT[0] * across, 360 - ORBIT[1] * up
        return SpecialMarker(point, metres, marker_side(point))

    special_sign = special_marker

    def signs(self):
        marker = self.special_marker()
        return [marker] if marker else []

    def loop(self, **kwargs):
        return range(1)

    def is_in_main(self):
        return True

    def is_special_hidden(self):
        return False

    def is_field_combat(self):
        return False

    def ensure_on_foot(self):
        self.riding = False

    def mount_set(self, ride):
        self.riding = ride
        return True

    def camera_set(self, target, threshold=15, trials=5):
        self.view = self.map_camera = target

    def goto(self, *waypoints):
        target, stop = waypoints[-1].position, waypoints[-1].threshold * .8
        way = distance(self.at, target)
        part = max(way - stop, 0) / way if way else 0.
        self.walk((self.at[0] + (target[0] - self.at[0]) * part, self.at[1] + (target[1] - self.at[1]) * part), self.up)
        return ['arrive']

    def world_goto(self, plane, position, threshold=None, height=None, allow_teleport=True):
        # Its level is only reached by one who asks for it there
        near = distance(position, self.kibo[:2]) <= 8 and height is not None and abs(height - self.kibo[2]) <= 8
        self.walk(position, height=self.kibo[2] if near and self.way_up else self.up)
        return near

    def nav_height_here(self, position):
        return self.up

    def walk(self, position, height):
        self.walks.append(position)
        self.at, self.up = tuple(position), height
        self.minimap.position = self.at

    def special_frame(self, what):
        return ''

    def special_report(self, status, kind, action, plane=None):
        self.reports.append((status, action[0]))

    def special_lift_view(self):
        self.low = max(self.low - 200, 0)

    def special_around(self):
        return None

    def special_end(self):
        pass

    def kibo_follower_away(self):
        pass


@pytest.fixture(autouse=True)
def on_the_minimap(monkeypatch):
    """Its figure on the minimap, 1.2 px a metre and not farther out than the rim"""
    main = SimpleNamespace(place=None)

    def icon(image):
        self = main.place
        if self is None or not self.there or self.icon != 'always' and not (self.icon and self.riding):
            return None
        angle = math.radians(bearing(self.at, self.kibo[:2]))
        away = min(distance(self.at, self.kibo[:2]) * 1.2, 59)
        centre = MinimapSpecial((0, 0), 1.).offset
        return MinimapSpecial((away * math.sin(angle) - centre[0], -away * math.cos(angle) - centre[1]), .9)

    monkeypatch.setattr(special_catch, 'minimap_special', icon)
    monkeypatch.setattr(special_catch, 'star_world', lambda tracker, star: (
        tracker.position[0] + star.offset[0] / 1.2, tracker.position[1] - star.offset[1] / 1.2))
    return main


def around(degrees, metres, height=0.):
    angle = math.radians(degrees)
    return 100 + metres * math.sin(angle), 100 + metres * math.cos(angle), height


def test_view_cone_the_wrong_way_round():
    """As on 12-23: 32 m off behind her, the cone wrong from the reading after the turns on"""
    main = Place(around(132, 32), flipped=range(1, 3))
    assert main.special_approach() is not None
    assert main.metres() <= CATCH_METRES + 1
    # Never away from it
    assert distance(main.walks[0], main.kibo[:2]) < 15


@pytest.mark.parametrize('degrees', range(0, 360, 30))
@pytest.mark.parametrize('icon', ['', 'always'])
def test_on_level_ground(on_the_minimap, degrees, icon):
    main = on_the_minimap.place = Place(around(degrees, 30), icon=icon)
    assert main.special_approach() is not None
    assert main.metres() <= CATCH_METRES + 1 and len(main.walks) <= 2


def test_the_view_is_low(on_the_minimap):
    """Live JP 12-23: after a throw the marker was above the picture, 14 m off on level ground"""
    main = on_the_minimap.place = Place(around(30, 14), camera=30., low=350)
    assert main.special_approach() is not None
    assert main.low < 350 and main.metres() <= CATCH_METRES + 1 and len(main.walks) == 1


def test_no_height_by_a_lifted_view(on_the_minimap):
    """Above her, but below the crosshair once the view is lifted"""
    main = on_the_minimap.place = Place(around(30, 14, 10), camera=30., icon='always')
    main._special_at = main.kibo[:2]
    main.special_on_minimap()
    marker = SpecialMarker((640, 460), 17)
    main.special_locate(marker)
    assert main._special_height < 0
    main._special_lifted = True
    main.special_locate(marker)
    assert main._special_height == 0
    # Still above the crosshair: above her
    main.special_locate(SpecialMarker((640, 200), 17))
    assert main._special_height > 0


@pytest.mark.parametrize('icon, metres', [('', 14), ('riding', 80)])
def test_her_place_is_not_known_yet(on_the_minimap, icon, metres):
    """Live JP 12-23: "no way closer" at 14 m after star-link mode, and left with its figure on the minimap"""
    main = on_the_minimap.place = Place(around(30, metres), camera=30., icon=icon, hidden=1)
    assert main.special_approach() is not None
    assert main.metres() <= CATCH_METRES + 1


@pytest.mark.parametrize('height', [14, 22, -18])
@pytest.mark.parametrize('degrees', [20, 132, 250])
@pytest.mark.parametrize('icon', ['', 'always'])
def test_on_another_level(on_the_minimap, degrees, height, icon):
    main = on_the_minimap.place = Place(around(degrees, 24, height), icon=icon)
    assert main.special_approach() is not None
    assert main.metres() <= CATCH_METRES + 1


def test_no_way_up_is_told(on_the_minimap, clock):
    main = on_the_minimap.place = Place(around(45, 20, 30), icon='always', way_up=False)
    looks = []

    def gone():
        clock.tick(200)
        looks.append(1)
        return False

    main.special_gone = gone
    main.config.SpecialKibo.CatchMinutes = 7
    assert main.special_run() == 'left'
    # Tried again until the time was over
    assert len(looks) == 3
    status, text = main.reports[-1]
    assert status == 'left' and text.startswith('它还在') and '高 ' in text and '走不过去' in text


def test_gone_is_told():
    main = Place(around(45, 20), there=False)
    main.special_gone = lambda: True
    assert main.special_run() == 'left'
    assert main.reports == [('left', '标记出现过，走过去没有找到')]


def test_only_on_the_minimap_while_riding(on_the_minimap):
    """Too far for the marker: 80 m, its figure stands on the rim"""
    main = on_the_minimap.place = Place(around(131, 80), icon='riding')
    assert main.special_approach() is not None
    assert main.metres() <= CATCH_METRES + 1


def test_not_gone_with_its_figure_on_the_minimap(on_the_minimap):
    main = on_the_minimap.place = Place(around(10, 60), icon='always')
    assert not main.special_gone()


def test_not_gone_while_its_plate_is_behind_her():
    # Live 12-23 17:34: no marker so close, its plate behind her. It was reported gone and followed her
    main = Place(around(180, 4), camera=0.)
    main.special_quiet = lambda seconds: abs(angle_diff(bearing(main.at, main.kibo[:2]), main.view)) > 50
    assert not main.special_gone()
    main.there, main.special_quiet = False, lambda seconds: True
    assert main.special_gone()


def test_withdraw_until_calm():
    main = Place(around(90, 4))
    main._special_at = main.kibo[:2]
    main.special_calm = lambda limit: main.metres() > 30
    main.special_tired = lambda: False
    assert main.special_withdraw() and len(main.walks) == 1
    # It follows in every direction
    main.special_calm = lambda limit: False
    assert not main.special_withdraw() and len(main.walks) == 4


@pytest.mark.parametrize('sides, slot, healed', [([.4, .9], 3, False), ([.4, None], None, True)])
def test_rest(sides, slot, healed):
    main = Place(around(90, 40))
    log = []
    main._special_at = main.kibo[:2]
    main.special_tired = lambda: True
    main.team_side_hp, main.team_side_slots = lambda: sides, lambda: [1, 3]
    main.team_active_set = lambda chosen: log.append(chosen) or True
    node = SimpleNamespace(kind='star_node', cn='', position=(0., 0.), landing=(5., 5.), arrival_plane=101000)
    main.world_teleports = lambda plane: [node]
    main.teleport = lambda chosen: log.append('teleport') or True
    main.map_init = lambda plane, position: None
    main.is_hp_bar = lambda: False
    main.special_rest()
    assert log == (['teleport'] if healed else [slot])


@pytest.mark.parametrize('hp', [.45, .35, .1])
def test_withdraw_at_any_hp(hp):
    # NavState ends a walk below 40 % in a fight, live 12-23 17:35:27 beside the kibo
    main = Place(around(90, 4))
    main.hp_ratio = lambda: hp
    main._special_at = main.kibo[:2]
    walk = main.walk
    main.walk = lambda position, height: walk(position, height) if main.handle_walk_combat() else None
    main.special_calm = lambda limit: main.metres() > 30
    main.special_tired = lambda: False
    assert main.special_withdraw()
    assert not main._special_flees and main.handle_walk_combat() is (hp >= main.FLEE_HP)


def test_a_fight_before_it_is_seen():
    # It hides the marker: out of it instead of standing in it until the time is over
    main = Place(around(90, 4))
    fight = [True]
    main.is_special_hidden = lambda: fight[0]
    main.special_sign = lambda seconds=1.2: None if fight[0] else main.special_marker()
    main.special_tired = lambda: False
    main.special_withdraw = lambda: fight.__setitem__(0, False)
    main.special_read_name = lambda marker: '星彩松野鹿'
    main.special_catch = lambda marker, kind: 'caught'
    assert main.special_run() == 'caught' and fight == [False]


def test_tired_and_not_there(clock):
    # Nothing heals the team: that it is gone is still found out, and told
    main = Place(around(90, 4), there=False)
    main.special_tired = lambda: True
    main._special_height = 0.
    withdraws = []
    main.special_withdraw = lambda: withdraws.append(clock.tick(25)) or True
    main.special_quiet = lambda seconds: True
    assert main.special_run() == 'left' and len(withdraws) == 1
    assert '没有找到' in main.reports[-1][1]


def test_a_fight_that_never_ends(clock):
    main = Place(around(90, 4), there=False)
    main.is_special_hidden = lambda: True
    main.special_tired = lambda: False
    withdraws = []
    main.special_withdraw = lambda: withdraws.append(clock.tick(60))
    assert main.special_run() == 'left' and len(withdraws) < LOST_LOOKS
    assert '还在' in main.reports[-1][1]


def test_the_own_kibo_is_put_away_on_the_way_back():
    # A team wipe or a teleport on the way brought it out
    main = Place(around(90, 300))
    main._special_at = main.kibo[:2]
    out, where = [True], []

    def away():
        out[0] = False
        where.append(main.metres())

    def travel(plane, position, threshold=None, height=None, allow_teleport=True):
        assert threshold >= 25 and not out[0]
        out[0] = True
        main.at = around(90, 300 - threshold)[:2]
        main.minimap.position = main.at
        return True

    main.kibo_follower_away, main.world_goto = away, travel
    walk = main.walk
    main.walk = lambda *args, **kwargs: (out[0] and pytest.fail('it is out')) or walk(*args, **kwargs)
    assert main.special_approach() is not None and main.metres() <= CATCH_METRES + 1
    assert len(where) == 2 and min(where) >= 25


@pytest.mark.parametrize('mount', [True, False])
def test_back_after_a_withdraw(mount):
    # 40 m off no marker shows, and the mount may be refused: that is not gone
    main = Place(around(90, 40))
    main.mount_set = lambda ride: mount
    main._special_at = main.kibo[:2]
    main.special_quiet = lambda seconds: main.special_marker() is None
    assert not main.special_gone()
    assert main.special_approach() is not None and main.metres() <= CATCH_METRES + 1
    # There it can be told
    main.there = False
    assert main.special_gone()


def test_one_limit_for_all(on_the_minimap, clock):
    # A blocked way to a figure on the rim
    main = on_the_minimap.place = Place(around(90, 80), icon='riding')
    walks = []
    main.goto = lambda *waypoints: walks.append(1) or clock.tick(40)
    assert main.special_approach() is None and len(walks) == 2
    main._special_limit = special_catch.Timer(60).start()
    clock.tick(70)
    assert main.special_approach() is None and len(walks) == 2


def test_minimap_figure():
    # Live 12-23 17:11, from about (656, 1105)
    icon = MinimapSpecial((178.5, 151.0), .91)
    assert icon.bearing == pytest.approx(130, abs=1) and icon.on_rim
    assert math.hypot(*icon.offset) > MINIMAP_RIM


def test_way_left():
    # 24 m on the map, 14 m up: 20 m walked towards it
    assert way_left((0, 0), 27.8, (0, 20), 14.6, 0.) == pytest.approx(4, abs=.2)
    # Level ground, whole metres
    assert way_left((0, 0), 32, (0, 22), 10, 0.) == pytest.approx(10, abs=.5)
    # Too short a way, across it, or a distance that does not fit
    assert way_left((0, 0), 20, (0, 3), 17, 0.) is None
    assert way_left((0, 0), 20, (20, 0), 28, 0.) is None
    assert way_left((0, 0), 20, (0, 15), 30, 0.) is None


def test_place_by_distances():
    # 10 m east and 8 m north of the first place, 15 m up, whole metres
    kibo, places = (10., 8.), [(0., 0.), (0., 9.), (9., 9.)]
    looks = [(p, round(math.hypot(distance(p, kibo), 15))) for p in places]
    assert distance(place_by_distances(looks), kibo) < 2.5
    # Two places, or three in one line
    assert place_by_distances(looks[:2]) is None
    assert place_by_distances([((0., 0.), 20), ((0., 9.), 15), ((0.5, 18.), 14)]) is None
    # It walked away between them
    assert place_by_distances([looks[0], looks[1], (places[2], 60)]) is None


@pytest.mark.parametrize('hidden, limit', [(False, True), (True, False)])
def test_what_is_written_before_a_throw(monkeypatch, hidden, limit):
    main = Place(around(90, 8))
    main._special_at = main.kibo[:2]
    main.is_special_hidden = lambda: hidden
    main.is_hp_bar, main.hp_ratio, main.follower_state = lambda: True, lambda: .64, lambda: ''
    main._special_limit = special_catch.Timer(900).start() if limit else None
    lines, frames = [], []
    monkeypatch.setattr(special_catch.logger, 'attr', lambda name, text: lines.append((name, text)))
    main.special_frame = frames.append
    main.special_hands_on = lambda: None
    main.catch = lambda **kwargs: 'none'
    assert main.special_throw(throws=1) == 'none' and frames == ['star']
    name, text = lines[0]
    assert name == 'SpecialThrow' and text.startswith('fight' if hidden else 'calm')
    assert 'HP 64%, own kibo unread, 8 m' in text and ('of 900' in text) == limit


@pytest.mark.parametrize('states, put_away_at', [(['away'], 1), (['', '', 'out'], 3), ([''] * 9, 9)])
def test_the_button_of_the_own_kibo_is_read_for_a_while(states, put_away_at):
    main = Place(around(90, 8))
    left, looks = list(states), []
    main.loop = lambda **kwargs: range(9)
    main.follower_state = lambda: looks.append(1) or (left.pop(0) if left else '')
    main.kibo_follower_away = lambda: looks.append('away')
    main.special_follower_away()
    assert looks == [1] * put_away_at + ['away']


def test_not_where_it_was_thought_to_be(on_the_minimap):
    """
    Live 12-24: on the rim of the minimap, so walked to 40 m in its direction. Nothing there, and from the sides of
    that place its marker showed 34 m off: star-link was tried from there, at the kibo that stood nearest
    """
    main = on_the_minimap.place = Place(around(0, 62))
    blind = [None] * 3
    main.special_sign = lambda seconds=1.2: blind.pop() if blind else main.special_marker()
    main.special_around = main.special_marker
    main._special_at = main._special_icon = None
    sign = main.special_approach(around(0, 40)[:2])
    assert sign is not None and sign.distance <= CATCH_METRES
    assert main.metres() <= CATCH_METRES


@pytest.mark.parametrize('markers, plates, rare, far', [
    ([34], False, False, True), ([25], False, False, False), ([], False, False, False),
    # The distance was not read
    ([0], False, False, False),
    # One close by among them, or its marker is out and its plate shows
    ([34, 20], False, False, False), ([34], True, False, False),
    ([34], False, True, False),
])
def test_too_far_for_a_card(monkeypatch, markers, plates, rare, far):
    main = Place(around(0, 20))
    main._rare = rare
    main.sign_markers = lambda: [SpecialMarker((640, 200), metres) for metres in markers]
    monkeypatch.setattr(special_catch, 'special_plates', lambda image: ['SPECIAL'] * plates)
    assert main.special_too_far() == far


def test_no_name_from_a_plate_beside_a_marker_out_of_the_picture():
    """12-24: an ordinary 冰灵偶 in the picture, the marker of the 异色兔耳鳐 below it for 「behind her」"""
    main = Place(around(0, 20))
    main.loop = lambda **kwargs: pytest.fail('a plate is read')
    assert main.special_read_name(SpecialMarker((620, 595), 34, 'down')) == ''


def test_only_the_direction_was_known(on_the_minimap):
    """The same place walked to: it is searched from there, the sides of an empty place are not gone through"""
    main = on_the_minimap.place = Place(around(0, 74), icon='riding')
    main.special_around = lambda: pytest.fail('around an empty place')
    main._special_at = main._special_icon = None
    main._special_guess = True
    sign = main.special_approach(around(0, 40)[:2])
    assert sign is not None and main.metres() <= CATCH_METRES and not main._special_guess


def test_a_place_that_was_seen_is_gone_around(on_the_minimap):
    main = on_the_minimap.place = Place(around(0, 40), there=False)
    tried = []
    main.special_around = lambda: tried.append(main.at)
    main._special_at = main._special_icon = None
    assert main.special_approach(around(0, 40)[:2]) is None and tried


@pytest.mark.parametrize('off, seen, turns', [
    (0, True, 0), (60, True, 1), (-140, True, 2),
    # Close by the marker is out, its plate only shows in the picture
    (60, False, 1), (-60, False, 2), (180, False, 3),
])
def test_in_front_before_star_link(on_the_minimap, off, seen, turns):
    main = on_the_minimap.place = Place(around(0, 10), camera=-off % 360)
    turned = []

    def aside(turn):
        turned.append(turn)
        main.turn(turn)

    def sign(seconds=1.2):
        marker = main.special_marker()
        return marker if seen or not marker.side else None

    main.special_look_aside, main.special_sign = aside, sign
    found = main.special_front()
    if turns == 3:
        assert found is None and main.view == -off % 360
    else:
        assert found is not None and not found.side
    assert len(turned) <= turns


def test_no_aim_at_a_marker_out_of_reach(monkeypatch):
    main = Place(around(0, 34))
    ended = []
    main.aim_hold = lambda: SimpleNamespace(offset=(0, 0), move=lambda *args, **kwargs: pytest.fail('looked around'))
    main.aim_check = lambda: None
    main.aim_cancel = ended.append
    main.special_target = lambda near=None: None
    main.is_target_locked = lambda: False
    main.sign_markers = lambda: [SpecialMarker((1056, 388), 34, 'right')]
    assert not main.special_aim() and len(ended) == 1


@pytest.mark.parametrize('signs, read', [
    ([], False), ([SpecialMarker((640, 200), 34)], False), ([SpecialMarker((1056, 388), 12, 'right')], False),
    ([SpecialMarker((640, 200), 12)], True), ([SpecialMarker((300, 200), 34), SpecialMarker((640, 200), 12)], True),
])
def test_a_name_only_beside_a_sign_seen_now(signs, read):
    """An ordinary plate is in the picture each time, its plain name would tell 闪光"""
    main = Place(around(0, 10))
    main.signs = lambda: signs
    asked = []
    main.special_read_name = lambda marker=None: asked.append(marker) or '冰灵偶'
    assert main.special_name_here() == ('冰灵偶' if read else '')
    assert asked == ([signs[-1]] if read else [])


def test_front_does_not_swing():
    # At the edge a marker tells the side only: 70 to the right, then less back
    main = Place(around(0, 10))
    turned = []
    seen = iter([SpecialMarker((1056, 388), 12, 'right'), SpecialMarker((224, 388), 12, 'left'),
                 SpecialMarker((224, 388), 12, 'left')])
    main.special_look_aside = turned.append
    main.special_sign = lambda seconds=1.2: next(seen, SpecialMarker((640, 200), 12))
    assert not main.special_front().side
    assert turned[0] > 0 and 0 > turned[1] >= -turned[0] / 2 and turned[2] < 0


@pytest.mark.parametrize('metres, looks', [((34, 12), True), ((34, 0), True), ((34, 30), False)])
def test_the_nearest_marker_at_the_edge_counts(metres, looks):
    main = Place(around(0, 12))
    moved = []
    hold = SimpleNamespace(offset=(0, 0), move=lambda *args, **kwargs: moved.append(args))
    main.aim_hold, main.aim_check, main.aim_cancel = lambda: hold, lambda: None, lambda hold: None
    main.special_target, main.is_target_locked = lambda near=None: None, lambda: False
    main.sign_markers = lambda: [SpecialMarker((1056, 388), m, 'right') for m in metres]
    assert not main.special_aim() and bool(moved) == looks


def test_on_the_mount_first_where_only_its_direction_is_known(on_the_minimap):
    """12-24: 16 s of waiting and turning around at 34 m, the marker showed 3 s after the ride began"""
    main = on_the_minimap.place = Place(around(0, 74), icon='riding')
    main._special_at = main._special_icon = None
    main._special_guess = True
    log = []
    mount, aside = main.mount_set, main.special_look_aside
    main.mount_set = lambda ride: log.append('ride') or mount(ride)
    main.special_look_aside = lambda turn: log.append('turn') or aside(turn)
    assert main.special_approach(around(0, 40)[:2]) is not None and log[0] == 'ride'
