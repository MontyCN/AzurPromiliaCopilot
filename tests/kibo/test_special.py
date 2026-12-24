"""
The reaction to a special kibo nearby: the marker on two frames, what the walk and the fights do then, the player's
choice per kind, and that nothing but a plain 珍迹 kibo is ever hit.
"""
import time
from types import SimpleNamespace

import numpy as np
import pytest

from module.config.config import Config
from module.exception import RequestHumanTakeover
from tasks.combat.field import FieldCombat, FieldWorldGuard
from tasks.kibo import special, special_catch
from tasks.kibo.marker import SpecialMarker
from tasks.kibo.special import (
    FLASH, OFF_COLOR, RARE, STAR_COLOR, SpecialSight, special_kind, special_reaction, species_cut)
from tasks.kibo.special_catch import SpecialKiboCatch
from tasks.kibo.special_plate import SpecialPlate
from tasks.map.keywords import Teleport
from tasks.map.world.world import World

MARKER = SpecialMarker((640, 300), 20)
PICTURES = []
NODE = Teleport.find(100101)
# A world_enemy_group whose enemies can be special kibo
OPEN_GROUP, SAFE_GROUP = 23110, 105


class Device:
    image = np.zeros((720, 1280, 3), dtype=np.uint8)

    def __getattr__(self, item):
        return lambda *args, **kwargs: None


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(special, '_LEFT', [])
    monkeypatch.setattr(special, '_FOLLOWER_DUE', [])
    monkeypatch.setattr(special, '_ONCE', [])
    monkeypatch.setattr(special, '_ONCE_EMPTY', [])
    monkeypatch.setattr('tasks.combat.boss_catch.mask_and_save_boss_screenshot',
                        lambda image, prefix='': PICTURES.append(prefix))
    PICTURES.clear()


@pytest.fixture
def config():
    return Config('template')


def tracker(position=(100., 100.)):
    return SimpleNamespace(plane=100000, position=position, result=SimpleNamespace(camera=0.))


@pytest.fixture
def world(config, monkeypatch):
    main = World(config, device=Device())
    main.__dict__['minimap'] = tracker()
    main.shown = [MARKER]
    monkeypatch.setattr(special, 'special_markers', lambda image: list(main.shown))
    return main


class TestKind:
    @pytest.mark.parametrize('name, kind', [
        ('异色小浮蝶', OFF_COLOR), ('星彩小浮蝶', STAR_COLOR), ('闪光小浮蝶', FLASH), ('異彩のハルウ', OFF_COLOR),
        ('星彩のハルウ', STAR_COLOR), ('猎燃狂鲨', FLASH), ('星云伊欧', FLASH), ('', ''),
    ])
    def test_with_marker(self, name, kind):
        # 珍迹 with the marker is a special one: never the kind that may be hit
        assert special_kind(name) == kind

    @pytest.mark.parametrize('name, kind', [
        ('星云伊欧', RARE), ('绒心布里尼', RARE), ('异色星云伊欧', OFF_COLOR), ('猎燃狂鲨', ''), ('', '')])
    def test_without_marker(self, name, kind):
        assert special_kind(name, marker=False) == kind

    @pytest.mark.parametrize('name, cut', [
        ('闪光乐乐蛙乐乐', '闪光乐乐蛙'), ('星彩乐乐蛙', '星彩乐乐蛙'), ('不认识的', '不认识的'), ('', '')])
    def test_name_with_a_neighbour(self, name, cut):
        assert species_cut(name) == cut

    def test_reaction(self, config):
        assert [special_reaction(config, k) for k in (OFF_COLOR, FLASH, STAR_COLOR, RARE, '')] == [
            'catch', 'catch', 'catch', 'notify', 'catch']
        config.SpecialKibo.Flash = 'wait'
        # Its kind unread and the choices differ: only a message
        assert special_reaction(config, '') == 'notify'


class TestLook:
    def test_two_frames(self, world):
        assert world.special_look() is None
        sight = world.special_look()
        assert sight.position == pytest.approx((100., 120.))
        # One frame with it and then none: nothing
        world._special_time = 0
        assert world.special_look() is None
        world.shown = []
        assert world.special_look() is None

    def test_walk(self, world, monkeypatch):
        ran = []
        monkeypatch.setattr(SpecialKiboCatch, 'special_run', lambda self, sight: ran.append(sight) or 'left')
        # A goto() without the handlers of route_walk() is not stopped
        assert not world.is_special_marker() and not world.is_special_marker()
        world._special_armed = True
        assert world.nav_interrupted() == '' and world.nav_interrupted() == 'is_special_marker'
        assert world.handle_special_marker() is False and len(ran) == 1
        # Left there: the walk is not stopped by it again, a fight still sees it
        world._special_time = 0
        assert not world.is_special_marker() and not world.is_special_marker()
        world._special_time = 0
        world.special_look()
        assert world.special_look().left
        assert world.handle_special_marker() is False and len(ran) == 1

    def test_watch_off(self, world):
        world._special_armed = True
        with world.special_watch_off():
            assert not world.is_special_marker() and not world.is_special_marker()
            # No look is no proof either
            assert not world.special_clear_scan()


class TestSeenOnce:
    """12-24 08:03: the marker twice for one look each, 115 m off, and she rode past"""
    FAR = SpecialMarker((640, 300), 115)

    @pytest.fixture
    def seen(self, world):
        world._special_armed = True
        world.shown = [self.FAR]
        assert not world.is_special_marker()
        world.shown = []
        return world

    def test_kept(self, seen):
        assert not seen.is_special_here()
        assert seen.is_special_marker() and PICTURES == ['special_once']
        assert seen.special_once.position == pytest.approx((100., 215.))
        # No fight is started near it until then
        assert seen.is_special_here()

    @pytest.mark.parametrize('again, result', [(None, True), (SpecialSight(MARKER, 100000, (100., 180.), 0.), False)])
    def test_looked_at_again(self, seen, monkeypatch, again, result):
        checked, ran = [], []
        monkeypatch.setattr(SpecialKiboCatch, 'special_check', lambda self, sight: checked.append(sight) or again)
        monkeypatch.setattr(SpecialKiboCatch, 'special_run', lambda self, sight: ran.append(sight) or 'left')
        assert seen.is_special_marker()
        assert seen.handle_special_marker() is result
        assert len(checked) == 1 and ran == ([again] if again else [])
        assert not seen.is_special_marker() and not seen.is_special_here() or again
        # The same place once more: no second trip, no second picture
        seen._special_time = 0
        seen.shown = [self.FAR]
        assert not seen.is_special_marker()
        seen.shown = []
        assert not seen.is_special_marker() and PICTURES == ['special_once']

    def test_the_place_of_one_at_the_edge(self, world):
        world._special_armed = True
        for shown in ([SpecialMarker((1053, 360), 115, side='right')], []):
            world.shown = shown
            world.is_special_marker()
        (_, x, _, _), = special._ONCE
        assert x > 180

    def test_the_search_for_a_rare_kibo_reacts_as_any_task(self, config, monkeypatch):
        """KiboRare is a SpecialKiboCatch, its own walks are watched like those of the others"""
        from tasks.kibo.rare import KiboRare
        main = KiboRare(config, device=Device())
        main.__dict__['minimap'], shown = tracker(), [self.FAR]
        monkeypatch.setattr(special, 'special_markers', lambda image: list(shown))
        monkeypatch.setattr(SpecialKiboCatch, 'special_check', lambda self, sight: None)
        monkeypatch.setattr(SpecialKiboCatch, 'special_run', lambda self, sight: 'caught')
        main._special_armed = True
        assert not main.is_special_marker()
        shown.clear()
        assert main.is_special_marker() and main.handle_special_marker()
        shown.append(MARKER)
        main._special_time = 0
        assert main.special_look_now() and main.handle_special_marker()

    def test_an_old_sight_is_not_taken_for_it(self, world, monkeypatch):
        """One that was left is confirmed again and handled by nobody, then another one shows for one look"""
        checked = []
        monkeypatch.setattr(SpecialKiboCatch, 'special_check', lambda self, sight: checked.append(sight))
        special.special_left_add(100000, (100., 100.))
        world._special_armed = True
        assert not world.is_special_marker() and not world.is_special_marker() and world.special_sight.left
        world.minimap.position = (100., 600.)
        world._special_time = 0
        assert not world.is_special_marker()
        world.shown = []
        assert world.is_special_marker() and world.handle_special_marker()
        assert [sight.here for sight in checked] == [(100., 600.)]

    def test_misreads_come_to_an_end(self, world, monkeypatch):
        """Something that looks like the marker for one look, every 60 m"""
        checked = []
        monkeypatch.setattr(SpecialKiboCatch, 'special_check', lambda self, sight: checked.append(sight))
        world._special_armed = True
        for step in range(10):
            world.minimap.position = (100., 100. + 60 * step)
            world._special_time = 0
            world.shown = [MARKER]
            assert not world.is_special_marker()
            world.shown = []
            if world.is_special_marker():
                assert world.handle_special_marker()
        assert len(checked) == special.ONCE_CHECKS and len(PICTURES) == 10
        # A real one counts again
        world.shown = [MARKER]
        world._special_time = 0
        assert not world.is_special_marker() and world.is_special_marker() and not special._ONCE_EMPTY

    def test_one_that_was_left_is_known_by_its_place(self, world):
        """From the mount it shows from beyond LEFT_METRES"""
        special.special_left_add(100000, (100., 195.))
        assert world.special_sight_of(SpecialMarker((640, 300), 95)).left
        assert not world.special_sight_of(SpecialMarker((640, 300), 20)).left

    def test_confirmed_on_the_way(self, seen):
        assert seen.is_special_marker()
        seen.shown = [MARKER]
        assert not seen.special_look(interval=0.) and seen.special_look(interval=0.)
        assert seen.special_once is None

    @pytest.mark.parametrize('position, plane, age', [
        ((100., 300.), 100000, 0), ((100., 100.), 101000, 0), ((100., 100.), 100000, 400)])
    def test_taken_elsewhere(self, seen, position, plane, age):
        assert seen.is_special_marker()
        seen.minimap.position, seen.minimap.plane = position, plane
        seen._special_once_at -= age
        assert not seen.is_special_marker() and seen.special_once is None

    def test_not_in_a_timed_challenge_or_in_the_air(self, seen):
        assert seen.is_special_marker()
        with seen.special_watch_off():
            assert not seen.is_special_marker()
        seen.nav_flying = True
        assert not seen.is_special_marker()
        seen.nav_flying = False
        assert seen.is_special_marker()

    def test_a_plate_is_only_written_down(self, world, monkeypatch):
        plates = [SpecialPlate((640, 300), 36)]
        world.shown = []
        monkeypatch.setattr(world, '_special_plate_look', lambda: plates)
        assert world.special_look(fight=True) is None
        plates.clear()
        assert world.special_look(fight=True) is None
        assert PICTURES == ['special_once'] and world.special_once is None


class TestCheck:
    """SpecialKiboCatch.special_check"""

    def main(self, config, monkeypatch, looks, walks=()):
        main = Catcher(config)
        looks, walks = list(looks), list(walks)
        main.went = []
        monkeypatch.setattr(main, 'special_marker', lambda seconds=1.2: looks.pop(0) if looks else None)
        monkeypatch.setattr(main, 'special_here', lambda: None)
        monkeypatch.setattr(main, 'ensure_on_foot', lambda: True)
        monkeypatch.setattr(special_catch, 'minimap_special', lambda image: None)

        def world_goto(plane, position, **kwargs):
            assert main.SPECIAL_WATCH and not kwargs['allow_teleport']
            main.went.append(position)
            step = walks.pop(0) if walks else 0
            if step == 'seen':
                main.special_sight = SpecialSight(MARKER, 100000, (100., 150.), 0.)
                main.handle_special_marker()
            main.minimap.position = (100., main.minimap.position[1] + step)

        monkeypatch.setattr(main, 'world_goto', world_goto)
        return main

    SIGHT = SpecialSight(SpecialMarker((640, 300), 115), 100000, (100., 100.), 0.)

    def test_seen_from_here(self, config, monkeypatch):
        main = self.main(config, monkeypatch, [MARKER])
        assert main.special_check(self.SIGHT).position == pytest.approx((100., 120.)) and not main.went

    def test_edge_is_turned_to(self, config, monkeypatch):
        main = self.main(config, monkeypatch, [SpecialMarker((1040, 360), 90, side='right'), MARKER])
        assert main.special_check(self.SIGHT).marker is MARKER

    def test_far_one_is_gone_to(self, config, monkeypatch):
        main = self.main(config, monkeypatch, [None, None], walks=[70])
        assert main.special_check(self.SIGHT) is None
        assert main.went == [pytest.approx((100., 215.))] and not main.SPECIAL_WATCH

    def test_seen_on_the_ride(self, config, monkeypatch):
        main = self.main(config, monkeypatch, [None], walks=['seen'])
        assert main.special_check(self.SIGHT).position == pytest.approx((100., 170.)) and not main.SPECIAL_WATCH

    def test_no_way_ends(self, config, monkeypatch):
        main = self.main(config, monkeypatch, [])
        assert main.special_check(self.SIGHT) is None and len(main.went) == 1

    def test_slow_way(self, config, monkeypatch):
        main = self.main(config, monkeypatch, [], walks=[12, 12, 12, 12])
        assert main.special_check(self.SIGHT) is None and len(main.went) == special_catch.CHECK_WAYS

    def test_a_fight_ends_it(self, config, monkeypatch):
        main = self.main(config, monkeypatch, [], walks=[30, 30])
        fights = [False, False, True]
        monkeypatch.setattr(main, 'is_special_hidden', lambda: fights.pop(0))
        assert main.special_check(self.SIGHT) is None and len(main.went) == 1

    def test_only_a_message_stays_away(self, config, monkeypatch):
        config.SpecialKibo.OffColor = config.SpecialKibo.Flash = config.SpecialKibo.StarColor = 'notify'
        main = self.main(config, monkeypatch, [], walks=[30, 30])
        assert main.special_check(self.SIGHT) is None and not main.went

    @pytest.mark.parametrize('first', [
        SpecialMarker((640, 300), 115), SpecialMarker((1053, 360), 115, side='right')])
    def test_once_more_for_one_look_on_the_ride(self, config, monkeypatch, first):
        """The real watch on the walk: a second flicker did not let any later walk see the steady marker"""
        main = self.main(config, monkeypatch, [])
        flicker = SpecialMarker((640, 300), 100)
        frames = [[], [], [flicker], *[[]] * 6, [flicker], [flicker], [flicker]]
        monkeypatch.setattr(special, 'special_markers', lambda image: frames.pop(0) if frames else [])
        walks = []

        def world_goto(plane, position, **kwargs):
            walks.append(position)
            main.minimap.position = (100., main.minimap.position[1] + 15)
            main._special_armed = True
            for _ in range(8):
                main._special_time = 0
                if main.is_special_marker():
                    main.handle_special_marker()
            main._special_armed = False

        monkeypatch.setattr(main, 'world_goto', world_goto)
        special.special_left_add(100000, SpecialSight(first, 100000, (100., 100.), 0.).about, rows=special._ONCE)
        assert main.special_check(SpecialSight(first, 100000, (100., 100.), 0.)).marker is flicker
        assert len(walks) == 2

    def test_at_the_edge_the_side_is_the_way(self, config, monkeypatch):
        main = self.main(config, monkeypatch, [], walks=[0, 0, 0])
        main.special_check(SpecialSight(SpecialMarker((1053, 360), 115, side='right'), 100000, (100., 100.), 0.))
        assert main.went[0][0] > 180


class TestPlateInAFight:
    def test_word_above_the_bar(self, world, monkeypatch):
        world.shown = []
        monkeypatch.setattr(special, 'special_plates', lambda image: [])
        monkeypatch.setattr(special, 'special_fight_plates', lambda image, bars: [SpecialPlate((640, 300), 36)])
        monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda image: ['bar'])
        # Not on a walk, the marker shows there
        assert world.special_look(interval=0.) is None and not world._special_hits
        world._special_time = 0
        assert world.special_look_now().position == pytest.approx((100., 110.))


class Fighter(FieldWorldGuard, FieldCombat, World):
    def field_attack(self, taps=3):
        raise AssertionError('attacked')

    field_tap = field_attack

    def control_step(self, *args, **kwargs):
        raise AssertionError('attacked')

    def appear(self, *args, **kwargs):
        return False

    def is_in_main(self):
        return True

    def is_auto_fighting(self):
        return True

    def field_leave_combat(self, *args, **kwargs):
        return True


class TestFight:
    @pytest.mark.parametrize('gone, result', [(False, 'avoid'), (True, 'win')])
    def test_no_attack(self, config, monkeypatch, gone, result):
        main = Fighter(config, device=Device())
        main.__dict__['minimap'] = tracker()
        sights = [('marker', 0., 0., 0.)]
        monkeypatch.setattr(main, 'field_special_kibo', lambda: sights.pop() if sights else None)
        monkeypatch.setattr(main, 'field_special_marker', lambda: gone)
        if gone:
            # The fight goes on after it
            monkeypatch.setattr('tasks.combat.field.boss_bar', lambda image: pytest.fail('went on'))
            with pytest.raises(pytest.fail.Exception):
                main.field_fight(provoke=True)
        else:
            assert main.field_fight(provoke=True) == result

    @pytest.mark.parametrize('clear', [True, False])
    def test_strict_after_a_scan(self, config, monkeypatch, clear):
        config.SpecialKibo.Unproven = 'strict'
        main = Fighter(config, device=Device())
        monkeypatch.setattr(main, 'special_clear_scan', lambda: clear)
        assert main.field_must_leave() is not clear
        # A boss goes by the game data only
        assert main.field_must_leave(boss=SimpleNamespace(enemy_group=OPEN_GROUP))


class TestScan:
    @pytest.fixture
    def main(self, world, monkeypatch, clock):
        world.mounts = []
        monkeypatch.setattr(world, 'is_in_main', lambda: True)
        monkeypatch.setattr(world, 'is_field_combat', lambda: False)
        monkeypatch.setattr(world, 'is_mounted', lambda: False)
        monkeypatch.setattr(world, 'mount_set', lambda ride: world.mounts.append(ride) or True)
        monkeypatch.setattr(world, 'ensure_on_foot', lambda: True)
        # A frame a second
        def loop(**kwargs):
            for _ in range(int(kwargs.get('timeout', 8))):
                clock.tick(1)
                yield

        monkeypatch.setattr(world, 'loop', loop)
        monkeypatch.setattr(world, 'is_special_hidden', lambda: False)
        world.shown = []
        return world

    def test_clear(self, main):
        assert main.special_clear_scan() and main.special_clear_scan()
        assert main.mounts == [True]
        # Too far from where it was scanned, or too long ago
        main.minimap.position = (100., 140.)
        assert not main.is_special_clear()
        main.minimap.position = (100., 100.)
        main._special_clear = (time.time() - 100, 100000, (100., 100.))
        assert not main.is_special_clear()

    def test_marker(self, main):
        main.shown = [MARKER]
        assert not main.special_clear_scan()

    def test_fight_hides_it(self, main, monkeypatch):
        monkeypatch.setattr(main, 'is_special_hidden', lambda: True)
        assert not main.special_clear_scan()

    def test_no_mount_or_fight(self, main, monkeypatch):
        monkeypatch.setattr(main, 'mount_set', lambda ride: False)
        assert not main.special_clear_scan()
        monkeypatch.setattr(main, 'is_field_combat', lambda: True)
        assert not main.special_clear_scan()


class TestFollower:
    @pytest.fixture
    def main(self, world, monkeypatch, clock):
        from tasks.map.bigmap.bigmap import BigMap
        from tasks.map.control.state import NavState
        monkeypatch.setattr(time, 'time', lambda: 1_800_000_000. + clock.now)
        world.shown, world.sets, world.looks, world.hidden = [], [], [], []
        world.is_in_main = lambda: True
        world.is_special_hidden = lambda: world.looks.append(1) or bool(world.hidden and world.hidden.pop(0))
        world.loop = lambda **kwargs: (clock.tick(0.5) for _ in range(int(kwargs['timeout'] * 2)))
        monkeypatch.setattr(special, 'minimap_special', lambda image: None)
        monkeypatch.setattr(special, 'special_plates', lambda image: [])
        monkeypatch.setattr(NavState, 'follower_set', lambda self, out: self.sets.append(out) or True)
        monkeypatch.setattr(BigMap, 'teleport', lambda self, teleport: True)
        world.follower_state = lambda: 'away'

        def map_init(plane, position):
            world.__dict__['minimap'] = SimpleNamespace(plane=int(getattr(plane, 'id', plane)), position=position)

        world.map_init = map_init
        return world

    def test_calm(self, main):
        assert main.follower_set(True) and main.sets == [True]
        assert 2 <= len(main.looks) <= 3

    def test_put_away_at_any_time(self, main):
        main.shown, main.hidden = [MARKER], [True] * 9
        assert main.follower_set(False) and main.sets == [False] and not main.looks

    @pytest.mark.parametrize('sign', ['fight', 'later', 'marker', 'icon', 'plate', 'left', 'census'])
    def test_stays_away(self, main, monkeypatch, sign):
        if sign in ('fight', 'later'):
            main.hidden = [sign == 'fight', True]
        elif sign == 'marker':
            main.shown = [MARKER]
        elif sign == 'icon':
            monkeypatch.setattr(special, 'minimap_special', lambda image: MARKER)
        elif sign == 'plate':
            monkeypatch.setattr(special, 'special_plates', lambda image: [MARKER])
        elif sign == 'left':
            special.special_left_add(100000, (120., 100.))
        else:
            monkeypatch.setattr('tasks.stroll.census.special_kibo_near', lambda *args, **kwargs: ('rare_kibo', 1, 1, 1))
        assert not main.follower_set(True) and main.sets == []

    def test_after_the_next_teleport(self, main):
        main.shown = [MARKER]
        assert not main.follower_set(True)
        assert main.teleport(NODE) and main.sets == []
        main.shown = []
        assert main.teleport(NODE) and main.sets == [True]
        assert main.teleport(NODE) and main.sets == [True]

    def test_the_place_of_the_landing_counts(self, main, monkeypatch):
        # Left where the teleport starts, not where it lands
        special.special_left_add(100000, (110., 100.))
        assert not main.follower_set(True)
        assert main.teleport(NODE) and main.sets == [True]
        # The other way round
        main.follower_later()
        special.special_left_add(NODE.arrival_plane.id, NODE.landing)
        assert main.teleport(NODE) and main.sets == [True]

    def test_out_already_beside_it(self, main):
        main.shown = [MARKER]
        main.follower_state = lambda: 'out'
        assert not main.follower_set(True) and main.sets == [False]
        assert special._FOLLOWER_DUE

    @pytest.mark.parametrize('due', [True, False])
    def test_a_hunt_takes_over_what_is_due(self, config, due):
        from tasks.kibo.kibo import KiboCatch
        hunt = KiboCatch(config, device=Device())
        hunt.follower_state = lambda: 'away'
        if due:
            hunt.follower_later()
        hunt.kibo_follower_away()
        assert hunt.kibo_follower_was_out is due and not special._FOLLOWER_DUE

    def test_the_marker_a_fight_hides(self, main):
        # It shows again some seconds after the fight
        main._special_fight_at = time.time()
        main.is_special_here = lambda: time.time() - main._special_fight_at > 4
        assert not main.follower_set(True) and main.sets == []

    @pytest.mark.parametrize('over, sets', [(True, [True]), (False, [])])
    def test_end_of_a_catch(self, config, over, sets):
        # Live 12-23: called out beside a 星彩松野鹿 that was not caught, it hit something
        catcher = SpecialKiboCatch(config, device=Device())
        catcher.kibo_card_stock = lambda: SimpleNamespace(save=lambda: None)
        catcher.is_in_main = lambda: True
        done = []
        catcher.follower_set = done.append
        catcher.kibo_follower_was_out, catcher._special_over = True, over
        catcher.special_end()
        assert done == sets and bool(special._FOLLOWER_DUE) != over


class Catcher(SpecialKiboCatch):
    """Everything of the device replaced, the hits and throws written down"""

    # Read off the showcase of a catch
    showcase = ''

    def __init__(self, config, name='', results=(), marker=MARKER):
        super().__init__(config, device=Device())
        self.__dict__['minimap'] = tracker()
        self.__dict__['joystick'] = SimpleNamespace(camera_turn=lambda d: None, camera_rest=lambda: None)
        self.log, self.reports = [], []
        self.name, self.results, self.marker = name, list(results), marker
        self.bars, self.around = [100], []
        self.near, self.far, self.alone = [], [], True
        # Looks at which a fight hides the marker
        self.hidden = 0

    def is_special_hidden(self):
        self.hidden -= 1
        return self.hidden >= 0

    def special_gone(self):
        return self.marker is None and not self.is_special_hidden()

    def special_frame(self, what):
        return ''

    def special_report(self, status, kind, action, plane=None):
        self.reports.append((status, kind))

    def special_approach(self, position=None, around=False):
        self.around.append(around)
        return self.marker

    def special_sign(self, seconds=1.2):
        return self.marker

    def signs(self):
        return [self.marker] if self.marker is not None else []

    def special_step_back(self):
        self.log.append('back')

    def special_withdraw(self):
        self.log.append('away')
        return True

    def special_marker(self, seconds=1.2):
        return self.marker

    def special_read_name(self, marker=None):
        return self.name

    def special_end(self):
        pass

    def field_tap(self, button):
        pass

    def field_attack(self, taps=3):
        self.log.append(f'hit{taps}')
        if len(self.bars) > 1:
            self.bars.pop(0)

    def rare_settled(self, seconds):
        return (self.bars[0] or 0) / 100

    def special_too_far(self):
        return self.far.pop(0) if self.far else False

    def special_near(self):
        return self.near.pop(0) if self.near else False

    def rare_alone(self):
        return self.alone

    def hp_ratio(self):
        return 1.

    def is_hp_bar(self):
        return True

    def boss_lock_camera(self):
        pass

    def mount_set(self, ride):
        return True

    def goto(self, *waypoints):
        return ['arrive']

    def world_goto(self, plane, position, **kwargs):
        return True

    def rare_beatable(self):
        return True

    def rare_week_done(self, plane):
        return False

    def loop(self, **kwargs):
        return range(1)

    def special_throw(self, throws=30, min_rate=0.):
        result = self.results.pop(0)
        self.throws_log = [] if result in ('low_rate', 'none', 'no_card', 'refused') else [{'result': result}]
        self.log.append(f'throw{min_rate:.0f}')
        if result == 'caught':
            self.marker = None
            self.caught_name = self.showcase
        return result


class TestReaction:
    def test_catch(self, config):
        main = Catcher(config, '猎燃狂鲨', ['missed', 'caught'])
        assert main.special_run(None) == 'caught'
        assert main.reports == [('seen', FLASH), ('caught', FLASH)]
        assert not any(entry.startswith('hit') for entry in main.log)

    def test_hidden_by_a_fight_is_not_gone(self, config):
        main = Catcher(config, '异色小浮蝶', ['missed', 'missed', 'caught'])
        throw = main.special_throw

        def fights(**kwargs):
            result = throw(**kwargs)
            main.marker = None
            main.hidden = 2 if result == 'missed' else 0
            return result

        def calm():
            main.log.append('away')
            main.marker, main.hidden = MARKER, 0
            return True

        main.special_throw, main.special_withdraw = fights, calm
        assert main.special_run(None) == 'caught'
        # In calm only: out of the fight before each card
        assert main.log == ['throw0', 'away', 'throw0', 'away', 'throw0']

    @pytest.mark.parametrize('first', ['', '显影松野厕'])
    @pytest.mark.parametrize('second, result', [('异色乐乐蛙', 'caught'), ('', 'left')])
    def test_kind_not_read_with_mixed_settings(self, config, monkeypatch, first, second, result):
        monkeypatch.setattr(type(config.SpecialKibo), 'Flash', 'notify', raising=False)
        main = Catcher(config, name=first, results=['caught'])
        approach = main.special_approach

        def other_side(position=None, around=False):
            main.name = second if around else main.name
            return approach(position, around)

        actions = []
        main.special_approach = other_side
        main.special_report = lambda status, kind, action, plane=None: actions.append(action[0])
        assert main.special_run() == result and main.around[:2] == [False, True]
        # Not as if the player had chosen it for this kind
        assert ('看不清' in actions[0]) == (not second)

    def test_too_far_off_is_walked_to(self, config):
        # Live 12-24: 25 s in star-link mode with its marker at 34 m
        main = Catcher(config, name='异色乐乐蛙', results=['caught'])
        main.far = [True, True]
        assert main.special_run() == 'caught'
        # The way there, then once for each look from too far off, and no throw before the last one
        assert main.around[:3] == [False] * 3 and main.log.count('throw0') == 1

    def test_never_close_enough(self, config):
        main = Catcher(config, name='异色乐乐蛙')
        main.far = [True] * 50
        assert main.special_run() == 'left'
        assert 'throw0' not in main.log

    @pytest.mark.parametrize('result', ['no_card', 'box_full'])
    def test_left(self, config, result):
        main = Catcher(config, '异色小浮蝶', [result])
        assert main.special_run(None) == 'left'
        assert main.reports[-1] == ('left', OFF_COLOR)

    @pytest.mark.parametrize('name, kind', [('异色小浮蝶', OFF_COLOR), ('猎燃狂鲨', FLASH), ('星彩小浮蝶', STAR_COLOR)])
    def test_card_unreadable(self, config, name, kind):
        # A card not read is looked at again, it is not hit in between
        main = Catcher(config, name, ['card_unreadable', 'card_unreadable', 'caught'])
        assert main.special_run(None) == 'caught' and main.reports[-1] == ('caught', kind)
        assert main.log == ['throw0'] * 3
        # Three times in a row: left, as with no card
        main = Catcher(config, name, ['card_unreadable'] * 2 + ['missed'] + ['card_unreadable'] * 3 + ['caught'])
        assert main.special_run(None) == 'left' and main.results == ['caught']
        assert main.log == ['throw0'] * 6

    def test_most_cards(self, config):
        config.SpecialKibo.CatchCards = 4
        main = Catcher(config, '星彩小浮蝶', ['missed'] * 9)
        assert main.special_run(None) == 'left' and len(main.results) == 5
        assert main.reports[-1] == ('left', STAR_COLOR)

    def test_what_counts_as_a_card(self, config):
        # One that missed comes back; knocked out after a card flew is no closed way
        config.SpecialKibo.CatchCards = 3
        main = Catcher(config, '星彩小浮蝶', ['missed'] * 9 + ['caught'])
        throw = main.special_throw

        def refunded(**kwargs):
            result = throw(**kwargs)
            main.throws_log = [{'result': 'miss_refunded'}]
            main.knocked_out += 1
            return result

        main.special_throw = refunded
        assert main.special_run(None) == 'caught'

    def test_too_low_and_nothing_heals(self, config):
        main = Catcher(config, '星彩小浮蝶', ['missed'] * 9)
        main.hp_ratio = lambda: .2
        assert main.special_run(None) == 'left' and main.log == ['away']

    def test_no_throw_while_it_fights(self, config):
        main = Catcher(config, '星彩小浮蝶', ['missed'] * 9)
        main.is_special_hidden = lambda: True
        main.special_withdraw = lambda: main.log.append('away')
        assert main.special_run(None) == 'left' and set(main.log) == {'away'}

    @pytest.mark.parametrize('name', ['显影松野厕', '松野', '星彩', '松野鹿松野'])
    def test_no_kind_from_a_misread_name(self, name):
        # Live 12-23: a 星彩松野鹿 was called 闪光
        assert special_kind(name) in ('', STAR_COLOR if '星彩' in name else '')
        assert special_kind('松野鹿') == FLASH

    def test_card_unreadable_in_a_fight(self, config):
        # HP low between two looks at the card: away first, never a hit back
        main = Catcher(config, '异色小浮蝶', ['card_unreadable', 'card_unreadable', 'caught'])
        ratios = [1., .1, 1., 1.]
        main.hp_ratio = lambda: ratios.pop(0) if ratios else 1.
        assert main.special_run(None) == 'caught'
        assert main.log == ['throw0', 'away', 'throw0', 'throw0']

    def test_never_hit_whatever_happens(self, config, clock):
        main = Catcher(config, '星彩小浮蝶', ['none', 'none', 'refused', 'missed'] * 50)
        throw = main.special_throw

        def slow(**kwargs):
            clock.tick(15)
            return throw(**kwargs)

        main.special_throw = slow
        assert main.special_run(None) == 'left'
        # Its marker is there: tried until the time is over, from another side when nothing is locked twice
        assert main.log.count('throw0') >= config.SpecialKibo.CatchMinutes * 60 // 20
        assert not any(entry.startswith('hit') for entry in main.log)
        assert main.around[1:5] == [False, True, False, False]
        # Nor is anything hit back on its walks
        assert main.field_must_leave() and not main._special_only

    def test_kind_from_the_showcase(self, config):
        # It fought, no name on its plate (live 12-22)
        main = Catcher(config, '', ['missed', 'caught'])
        main.showcase = '星彩棕木鹿'
        assert main.special_run(None) == 'caught'
        assert main.reports == [('seen', ''), ('caught', STAR_COLOR)] and main.special_name == '星彩棕木鹿'

    def test_another_one_caught(self, config):
        main = Catcher(config, '异色小浮蝶', ['caught', 'caught'])
        throw = main.special_throw

        def still_here(**kwargs):
            result = throw(**kwargs)
            main.marker = MARKER if main.results else None
            return result

        main.special_throw = still_here
        assert main.special_run(None) == 'caught' and main.results == []

    def test_notify_and_wait(self, config):
        config.SpecialKibo.OffColor = 'notify'
        config.SpecialKibo.StarColor = 'wait'
        main = Catcher(config, '异色小浮蝶')
        assert main.special_run(None) == 'left' and main.log == []
        main = Catcher(config, '星彩小浮蝶')
        with pytest.raises(RequestHumanTakeover):
            main.special_run(None)
        assert main.log == []


class TestRare:
    @pytest.fixture(autouse=True)
    def weaken(self, config):
        config.SpecialKibo.Rare = 'weaken'

    def run(self, config, results, bars=(100,), **attrs):
        main = Catcher(config, '星云伊欧', results)
        main.bars = list(bars)
        for key, value in attrs.items():
            setattr(main, key, value)
        return main, main.rare_run((0., 0.))

    @staticmethod
    def hits(main):
        return sum(entry.startswith('hit') for entry in main.log)

    def test_high_rate_no_hit(self, config):
        main, result = self.run(config, ['caught'])
        assert result == 'caught' and main.log == ['throw60']
        assert main.reports == [('seen', RARE), ('caught', RARE)] and not main._rare

    def test_failed_throws_are_no_reason_to_hit(self, config):
        """The rate decides, and a failed card raises it"""
        main, result = self.run(config, ['missed', 'missed', 'missed', 'caught'])
        assert result == 'caught' and not self.hits(main)

    def test_low_rate_weakens(self, config):
        main, result = self.run(config, ['low_rate', 'low_rate', 'caught'], bars=(100, 95, 90, 85, 80))
        assert result == 'caught'
        assert main.log == ['throw60', 'hit1', 'hit1', 'throw60', 'hit1', 'hit1', 'throw60']

    @pytest.mark.parametrize('bars, hits', [((100, 75, 70), 1), ((100, 95, 70, 65), 2)])
    def test_a_strong_hit_ends_the_hitting(self, config, bars, hits):
        main, result = self.run(config, ['low_rate', 'missed', 'missed', 'caught'], bars=bars)
        assert main.log == ['throw60', *['hit1'] * hits, 'throw0', 'throw0', 'throw0'] and result == 'caught'

    @pytest.mark.parametrize('bars, hits', [
        ((100, 90, 80, 70, 60, 50, 40, 34, 20), 7),
        # A hit twice as strong as the last ones would be too much
        ((100, 81, 62, 42.5, 22), 3)])
    def test_low_bar_ends_the_hitting(self, config, bars, hits):
        main, _ = self.run(config, ['low_rate'] * ((hits + 1) // 2) + ['caught'], bars=bars)
        assert self.hits(main) == hits and main.log[-1] == 'throw0'

    def test_bar_gone_ends_the_hitting(self, config):
        main, _ = self.run(config, ['low_rate', 'caught'], bars=(100, 90, None))
        assert main.log == ['throw60', 'hit1', 'hit1', 'throw0']

    def test_not_alone_not_hit(self, config):
        main, _ = self.run(config, ['low_rate', 'caught'], alone=False)
        assert main.log == ['throw60', 'throw0']

    def test_level_unknown_cards_only(self, config):
        main, _ = self.run(config, ['caught'], rare_beatable=lambda: None)
        assert main.log == ['throw0']

    def test_too_strong(self, config):
        main, result = self.run(config, [], rare_beatable=lambda: False)
        assert result == 'left' and main.log == []

    def test_a_special_one_comes_first(self, config):
        """It shows next to the 珍迹 one after a failed card: caught as a special one, nothing is hit"""
        main, result = self.run(config, ['low_rate', 'caught'], near=[False, True], alone=False, name='异色小浮蝶')
        assert result == 'caught' and not self.hits(main)
        assert main.reports[-1] == ('caught', OFF_COLOR) and not main._rare

    def test_a_try_is_counted_first(self, config):
        main, _ = self.run(config, [], rare_week_done=lambda plane: True)
        assert main.rare_record.row(100000)['tries'] == 1
        config.SpecialKibo.Rare = 'wait'
        main = Catcher(config, '星云伊欧')
        with pytest.raises(RequestHumanTakeover):
            main.rare_run((0., 0.))
        assert main.rare_record.row(100000)['state'] == 'done'

    def test_week_done(self, config):
        main, result = self.run(config, [], rare_week_done=lambda plane: True)
        assert result == 'left' and main.log == []

    def test_default_only_notifies(self, config):
        config.SpecialKibo.Rare = 'notify'
        main, result = self.run(config, [])
        assert result == 'left' and main.log == [] and main.reports == [('seen', RARE)]


class TestAfterFight:
    """The boss farm of 12-20 went on for over an hour under a special kibo"""

    @pytest.fixture
    def main(self, world, monkeypatch, clock):
        monkeypatch.setattr(world, 'is_in_main', lambda: True)
        world.frames = 0
        # The fight hides the marker for so many frames, it shows after so many
        world.fight, world.shows = 3, None

        def loop(**kwargs):
            for _ in range(int(kwargs['timeout'])):
                clock.tick(1)
                world.frames += 1
                world.shown = [MARKER] if world.shows is not None and world.frames >= world.shows else []
                yield

        monkeypatch.setattr(world, 'loop', loop)
        monkeypatch.setattr(world, 'is_special_hidden', lambda: world.frames <= world.fight)
        return world

    def test_shows_after_the_fight(self, main):
        main.shows = 3 + 5
        assert main.special_after_fight() is not None

    def test_nothing_there(self, main):
        assert main.special_after_fight() is None
        # Not given up before it had the time to come back
        assert main.frames >= 3 + special.FIGHT_HIDES

    def test_fight_goes_on(self, main):
        main.fight = 100
        assert main.special_after_fight() is None


def test_where():
    assert special.special_where(44, 44.) == ('东北方向 44 米', '44 m to the north-east')
    assert special.special_where(36, 359., high=True) == ('北方向 36 米，在高处', '36 m to the north, high up')
    assert special.special_where(0, 180.) == ('南方向', 'to the south')


def test_position():
    sight = SpecialSight(SpecialMarker((640, 300), 30), 100000, (0., 0.), 90.)
    assert sight.position == pytest.approx((30., 0.), abs=1e-6)
    sight.marker = SpecialMarker((227, 360), 30, 'left')
    assert sight.position is None
    # High above: the distance is no way on the map
    sight.marker = SpecialMarker((640, 128), 40, 'up')
    assert sight.position is None


def test_card_order():
    from tasks.kibo.card import FAMILIES
    assert all(set(order) <= set(FAMILIES) for order in special_catch.CARD_ORDER.values())
