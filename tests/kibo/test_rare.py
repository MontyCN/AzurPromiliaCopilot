"""
The search for the 珍迹 kibo of a map: refresh, order of the points, what is asked of the game and what is kept
"""
import math
import time
from datetime import datetime
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from alasio.base.timer import Timer

from assets.map.bigmap.asset import BIGMAP_RARE_CARD
from module import notify
from module.base.button import Button
from module.base.server_day import SERVER_TZ
from module.config.config import Config
from module.exception import GameStuckError, RequestHumanTakeover
from tasks.combat.enemy import EnemyBar, enemy_bars
from tasks.kibo import shiny, special_catch
from tasks.kibo.keywords.rare_spot import RARE_SPOTS
from tasks.kibo.marker import RARE_ICON, marker_over_crosshair, rare_markers, special_markers
from tasks.kibo.rare import MARK_SIMILARITY, KiboRare, map_mark, rare_order
from tasks.kibo.rare_record import CATCH_TRIES, RareRecord, rare_refresh
from tasks.kibo.special import RARE_SPECIES
from tasks.kibo.special_catch import RareSign, SpecialKiboCatch, bar_share, rare_height, rare_plates
from tasks.map.bigmap.bigmap import MAP_TAP_AREA
from tasks.map.keywords import MapMarkerType, Teleport
from tasks.map.world.world import World
from tasks.stroll import census

VALLEY, CITY = 100000, 101000


def at(*args):
    return datetime(*args, tzinfo=SERVER_TZ).timestamp()


class TestPlan:
    def test_data(self):
        assert {row[0] for row in RARE_SPOTS.values()} == RARE_SPECIES
        assert [len(RARE_SPOTS[p][3]) for p in (VALLEY, CITY)] == [10, 7]
        assert [m.cn for m in MapMarkerType.instances.values() if RARE_ICON in m.icon_files] == ['珍迹奇波']
        assert rare_height(VALLEY, (-70, 380)) == RARE_SPOTS[VALLEY][3][9][1] and rare_height(VALLEY, (0, 0)) is None

    @pytest.mark.parametrize('now, refresh', [
        ((2026, 12, 22, 20, 0), (2026, 12, 21, 4)), ((2026, 12, 21, 3, 59), (2026, 12, 17, 4)),
        ((2026, 12, 21, 4, 0), (2026, 12, 21, 4)), ((2026, 12, 27, 23, 0), (2026, 12, 24, 4)),
    ])
    def test_refresh(self, now, refresh):
        assert rare_refresh((1, 4), at(*now)) == at(*refresh)

    def test_order(self):
        """The points in range of a landing come first"""
        landings = [t for t in Teleport.instances.values() if t.kind != 'gate' and t.landing
                    and t.arrival_plane_id == VALLEY]
        order = rare_order(RARE_SPOTS[VALLEY][3], landings)
        assert len(order) == 10
        assert [m for _, m in order] == sorted(m for _, m in order)
        assert {i + 1 for i, _ in order[:4]} == {2, 6, 9, 10}
        assert rare_order(RARE_SPOTS[VALLEY][3], []) == []

    def test_record(self):
        record = RareRecord(None, readonly=True)
        row = record.row(VALLEY, now=at(2026, 12, 22, 20))
        row.update(state='none', visited=[1, 2])
        assert record.row(VALLEY, now=at(2026, 12, 23, 20)) is row
        assert record.row(VALLEY, now=at(2026, 12, 24, 5))['visited'] == []


class Search(KiboRare):
    def __init__(self, search='search', card=True, kibo=None, week_done=False, unreached=()):
        self.config = Config('template')
        self.config.override(KiboRare_Search=search)
        self.device = SimpleNamespace(image=None)
        self.card, self.kibo, self.week_done, self.unreached = card, kibo, week_done, unreached
        self.went, self.reports, self.ran = [], [], []
        self.here = None
        # Seen on the HUD, a neighbour's icon covers it on the map
        self.on_hud, self.result, self.error = False, 'caught', None
        self.__dict__['minimap'] = SimpleNamespace(plane=VALLEY, position=None)

    def rare_card(self, plane):
        return self.card

    def rare_week_done(self, plane):
        return self.week_done

    def rare_landings(self, plane):
        return [SimpleNamespace(landing=(RARE_SPOTS[plane][3][3][0], RARE_SPOTS[plane][3][3][2], 0.))]

    def world_goto(self, plane, position, threshold=None, height=None, allow_teleport=True):
        points = [(x, z) for x, _, z in RARE_SPOTS[plane][3]]
        index = min(range(len(points)), key=lambda i: math.dist(points[i], position))
        self.went.append(index)
        self.here = position
        self.minimap.position = (position[0] + (150. if index in self.unreached else 11.), position[1])
        return index not in (*self.unreached, *self.gave_up)

    # Points at which the walk gives up close by
    gave_up = ()

    def rare_hud(self, plane, position):
        return self.look(plane) if self.on_hud else None

    def rare_mark(self, plane, position):
        return None if self.on_hud else self.look(plane)

    def look(self, plane):
        if self.kibo is not None and math.dist(self.kibo, self.here) <= RARE_SPOTS[plane][2]:
            return self.kibo
        return None

    def rare_run(self, position, counted=False):
        assert counted
        self.ran.append(position)
        if self.error is not None:
            raise self.error
        self.card = self.result != 'caught'
        return self.result

    def special_report(self, status, kind, action, plane=None):
        assert plane is not None
        self.reports.append(status)


def limit(seconds=1000):
    return Timer(seconds).start()


class TestSearch:
    def test_found(self):
        x, _, z = RARE_SPOTS[VALLEY][3][6]
        task = Search(kibo=(x + 5, z))
        assert task.rare_visit(VALLEY, limit()) is False
        assert task.went[0] == 3 and task.went[-2:] == [6, 6]
        assert task.ran == [(x + 5, z)]
        assert task.reports == ['seen']
        assert task.rare_record.row(VALLEY)['state'] == 'done'
        # Until the next refresh nobody goes there again
        task.went.clear()
        assert task.rare_visit(VALLEY, limit()) is False
        assert task.went == []

    @pytest.mark.parametrize('on_hud', [False, True])
    def test_walk_gives_up_close_by(self, on_hud):
        """Live 12-22: 11 m from the kibo the walk said it had not arrived, and the arrow covered the mark"""
        x, _, z = RARE_SPOTS[VALLEY][3][9]
        task = Search(kibo=(x, z))
        task.gave_up, task.on_hud = range(10), on_hud
        task.rare_visit(VALLEY, limit())
        assert task.ran == [(x, z)] and not task.rare_record.row(VALLEY)['failed']

    def test_still_there(self):
        """Not caught: straight to it in the next runs, a few times"""
        x, _, z = RARE_SPOTS[VALLEY][3][6]
        task = Search(kibo=(x, z))
        task.result = 'left'
        task.config.override(SpecialKibo_Rare='weaken')
        task.rare_visit(VALLEY, limit())
        for tries in range(2, CATCH_TRIES + 3):
            task.went.clear()
            task.rare_visit(VALLEY, limit())
            assert task.went == ([6] if tries <= CATCH_TRIES else [])
        assert len(task.ran) == CATCH_TRIES

    def test_errors_are_tries(self):
        x, _, z = RARE_SPOTS[VALLEY][3][6]
        task = Search(kibo=(x, z))
        task.config.override(SpecialKibo_Rare='weaken')
        task.error = GameStuckError('stuck')
        for _ in range(CATCH_TRIES):
            with pytest.raises(GameStuckError):
                task.rare_visit(VALLEY, limit())
        assert task.rare_visit(VALLEY, limit()) is False and len(task.ran) == CATCH_TRIES

    def test_wait_stops_once(self):
        """The player starts APC again: it is not stopped by the same kibo until the next refresh"""
        x, _, z = RARE_SPOTS[VALLEY][3][6]
        task = Search(kibo=(x, z))
        task.config.override(SpecialKibo_Rare='wait')
        task.error = RequestHumanTakeover('here')
        with pytest.raises(RequestHumanTakeover):
            task.rare_visit(VALLEY, limit())
        assert task.rare_visit(VALLEY, limit()) is False and len(task.ran) == 1

    def test_error_on_the_way(self):
        """A point whose way ends in an error is given up like one that was not reached"""
        task = Search()
        goto = task.world_goto

        def stuck(plane, position, **kwargs):
            goto(plane, position, **kwargs)
            if task.went[-1] == 3:
                raise GameStuckError('stuck')
            return True

        task.world_goto = stuck
        for _ in range(2):
            with pytest.raises(GameStuckError):
                task.rare_visit(VALLEY, limit())
        assert task.rare_visit(VALLEY, limit()) is False
        assert task.went.count(3) == 2 and task.rare_record.row(VALLEY)['state'] == 'none'

    def test_walk_given_up(self):
        """
        Once more after the other points, then not on the same day. The two walks of a day are one try of the refresh
        """
        task = Search()
        goto = task.world_goto

        def far(plane, position, **kwargs):
            goto(plane, position, **kwargs)
            task.walk_given_up = 'no nearer than 300 m in 15 s' if task.went[-1] == 3 else ''
            if task.walk_given_up:
                task.__dict__['minimap'].position = (5000., 5000.)
            return not task.walk_given_up

        task.world_goto = far
        assert task.rare_visit(VALLEY, limit()) is False
        assert task.rare_visit(VALLEY, limit()) is False
        assert task.went.count(3) == 2 and task.went[-1] == 3
        row = task.rare_record.row(VALLEY)
        assert row['state'] == 'seen' and row['failed'] == [3]
        task.rare_record.row(VALLEY)['given_up']['day'] = '2026-01-01'
        assert task.rare_visit(VALLEY, limit()) is False
        assert task.went.count(3) == 4 and row['failed'] == [3, 3] and row['state'] == 'none'

    def test_other_tasks_keep_out(self, monkeypatch):
        """The mark on the census stays for days, also after the catch"""
        record = RareRecord(None, readonly=True)
        monkeypatch.setattr(RareRecord, 'for_config', classmethod(lambda cls, config: record))
        monkeypatch.setattr(census.Census, 'near', lambda *args, **kwargs: ('rare_kibo', 10., 20.))
        world = World(Config('template'), device=SimpleNamespace(image=None))
        world.config.override(SpecialKibo_Rare='weaken')
        world.__dict__['minimap'] = SimpleNamespace(plane=VALLEY, position=(0., 0.))
        world._special_armed = True
        assert world.is_rare_kibo()
        for change in ({'state': 'done'}, {'state': 'found', 'tries': CATCH_TRIES}):
            record.row(VALLEY).update(change)
            world._rare_time = 0.
            assert not world.is_rare_kibo()

    def test_gone_whatever_the_throws_said(self):
        x, _, z = RARE_SPOTS[VALLEY][3][6]
        task = Search(kibo=(x, z))
        run = task.rare_run
        task.rare_run = lambda position, **kwargs: run(position, **kwargs) and setattr(task, 'card', False)
        task.result = 'gone'
        task.rare_visit(VALLEY, limit())
        assert task.rare_record.row(VALLEY)['state'] == 'done'

    def test_caught_by_the_player(self):
        """The notice that was here is gone before the search ended"""
        task = Search()
        task.rare_visit(VALLEY, limit(0))
        task.card = False
        assert task.rare_visit(VALLEY, limit()) is False
        assert task.rare_record.row(VALLEY)['state'] == 'done' and not task.went

    def test_none(self):
        task = Search()
        assert task.rare_visit(CITY, limit()) is False
        assert sorted(task.went) == list(range(7))
        assert task.reports == ['seen', 'left'] and not task.ran

    @pytest.mark.parametrize('kwargs', [{'search': 'notify'}, {'week_done': True}])
    def test_only_told(self, kwargs):
        """One message a refresh, nobody walks"""
        task = Search(**kwargs)
        for _ in range(2):
            assert task.rare_visit(VALLEY, limit()) is False
        assert task.reports == ['seen'] and not task.went

    @pytest.mark.parametrize('card', [False, None])
    def test_no_notice(self, card):
        task = Search(card=card)
        assert task.rare_visit(VALLEY, limit()) is False
        assert not task.reports and not task.went
        assert task.rare_record.row(VALLEY)['state'] == ''

    def test_time_up(self):
        """What is left is looked at in the next run"""
        task = Search()
        assert task.rare_visit(VALLEY, limit(0)) is True
        assert task.reports == ['seen'] and not task.went
        task.rare_record.row(VALLEY)['visited'] += [0, 1, 2]
        task.rare_visit(VALLEY, limit())
        assert sorted(task.went) == [3, 4, 5, 6, 7, 8, 9]

    def test_unreached(self):
        """A point that can not be reached does not keep the task running for ever"""
        task = Search(unreached=(2,))
        assert task.rare_visit(VALLEY, limit()) is True
        assert task.rare_visit(VALLEY, limit()) is False
        assert task.went.count(2) == 2 and len(task.went) == 11
        assert task.rare_record.row(VALLEY)['state'] == 'none'


def load(name):
    return cv2.cvtColor(cv2.imread(f'collection/kibo/{name}.webp'), cv2.COLOR_BGR2RGB)


class TestFrames:
    """12-22: 星云伊欧 on point 10 of 新芽山谷, from the map to the catch"""

    @pytest.mark.parametrize('name, there', [('rare_map_covered', True), ('rare_map_none', False)])
    def test_map(self, name, there):
        image = load(name)
        assert bool(Button(BIGMAP_RARE_CARD).match(image)) is there
        score, (x, y) = map_mark(image, MAP_TAP_AREA)
        assert (score >= MARK_SIMILARITY) is there
        if there:
            assert math.dist((x, y), (635, 383)) < 8

    @pytest.mark.parametrize('name, markers, plates', [
        ('rare_marker', 1, 0), ('rare_plate', 0, 1), ('rare_lock_plate', 0, 1), ('rare_gone', 0, 0)])
    def test_signs(self, name, markers, plates):
        image = load(name)
        assert len(rare_markers(image)) == markers and not special_markers(image)
        found = rare_plates(image)
        assert len(found) == plates
        # The rate covers the end of the name under a lock: enough to aim at, not to hit
        assert all(sign.is_plain is ('lock' not in name) for sign in found)

    def test_lock(self):
        image = load('rare_lock_marker')
        x, _ = marker_over_crosshair(image, rare=True).point
        assert abs(x - 640) < 45
        # Neither is the other kind's
        assert marker_over_crosshair(image) is None
        assert marker_over_crosshair(load('special_lock_marker'), rare=True) is None

    def test_level(self, main):
        main.device.image = load('rare_plate')
        assert main.rare_level() == 45

    @pytest.mark.parametrize('tagged', [False, True])
    @pytest.mark.parametrize('zoom', [1.2, 1.5, 2.])
    def test_any_size(self, main, zoom, tagged):
        """
        Close by its plate is bigger: the frame blown up round it, the label of another marker on its left taken out,
        two more letters in front of the name for a tag
        """
        image = load('rare_plate')
        image[240:290, 219:277] = image[295, 277]
        if tagged:
            image[269:286, 274:291] = image[269:286, 291:308]
        w, h = int(1280 / zoom), int(720 / zoom)
        x, y = max(329 - w // 2, 0), max(265 - h // 2, 0)
        main.device.image = cv2.resize(image[y:y + h, x:x + w], (1280, 720), interpolation=cv2.INTER_CUBIC)
        sign, = rare_plates(main.device.image)
        assert sign.scale > 1.1 and sign.is_plain is not tagged
        assert main.rare_level() == (0 if tagged else 45)

    def test_neighbour(self, main):
        """The 火岩灵 has a plate without the icon of a kibo: nothing is hit with it in sight"""
        main.device.image = load('rare_marker')
        assert main.signs() and not main.rare_alone()

    @pytest.mark.parametrize('name, index, share', [
        ('combat/enemy_mobs', 0, .6), ('combat/enemy_mobs', 1, .6), ('combat/enemy_mobs', 2, .52),
        ('kibo/special_plate_fight', 0, 1.)])
    def test_bar_share(self, name, index, share):
        image = cv2.cvtColor(cv2.imread(f'collection/{name}.webp'), cv2.COLOR_BGR2RGB)
        assert bar_share(image, enemy_bars(image)[index]) == pytest.approx(share, abs=.07)


class Looker(SpecialKiboCatch):
    """On still frames, or on what the detectors are said to see"""

    def __init__(self, config):
        super().__init__(config, device=SimpleNamespace(image=np.zeros((720, 1280, 3), np.uint8)))
        self._rare = True
        self.near = False

    def loop(self, timeout=1, **kwargs):
        for _ in range(int(timeout * 10)):
            self.tick()
            yield

    def is_in_main(self):
        return True

    def special_near(self):
        return self.near


@pytest.fixture
def main(clock):
    main = Looker(Config('template'))
    main.tick = lambda: clock.tick(.1)
    return main


class TestGuard:
    """What is aimed at and hit is the 珍迹 kibo, never the 火岩灵 next to it"""

    @pytest.fixture(autouse=True)
    def seen(self, monkeypatch):
        """Plates (name, icon) and bars on screen, the level above the bars"""
        seen = SimpleNamespace(plates=[], bars=[], level='Lv.45', markers=[], labels=[], width=0)
        plate = lambda name, icon: SimpleNamespace(  # noqa: E731
            name=name, icon=icon, body=(icon[0], icon[1] + 60), scale=1.)
        monkeypatch.setattr(special_catch, 'guard_plates', lambda image: [plate(*row) for row in seen.plates])
        monkeypatch.setattr(special_catch, 'has_label', lambda image, plate: True)
        monkeypatch.setattr(special_catch, 'plate_name', lambda image, plate: plate.name)
        monkeypatch.setattr(special_catch, 'rare_name_width', lambda image, plate: seen.width or 8 * len(plate.name))
        monkeypatch.setattr(special_catch, 'enemy_bars', lambda image: [EnemyBar(*bar) for bar in seen.bars])
        monkeypatch.setattr(special_catch, 'read_labels', lambda image: [
            SimpleNamespace(name=name, x=x, y=y) for name, (x, y) in seen.plates + seen.labels])
        monkeypatch.setattr(special_catch, 'rare_markers', lambda image: seen.markers)
        monkeypatch.setattr(special_catch, 'marker_over_crosshair', lambda image, rare: None)
        monkeypatch.setattr(special_catch.Ocr, 'ocr_single_line', lambda self, image: seen.level)
        return seen

    def test_aim(self, main, seen):
        seen.plates = [('火岩灵', (640, 300)), ('', (600, 300))]
        assert main.special_target() is None and not main.signs()
        seen.plates.append(('星云伊欧', (900, 300)))
        assert main.special_target() == ((900, 360), 'plate')

    def test_bar(self, main, seen):
        main._rare_level = 45
        seen.bars = [(600, 200, 80, 4)]
        assert main.special_target() is None, 'it was never hit'
        main._rare_share = .9
        assert main.special_target() == ((640, 247), 'bar') and main.signs()
        for level, bars in (('Lv.43', seen.bars), ('', seen.bars), ('Lv.45', seen.bars * 2)):
            seen.level, seen.bars = level, bars
            assert main.special_target() is None and not main.signs()

    @pytest.mark.parametrize('plates, bars, alone', [
        ([('星云伊欧', (640, 300))], [], True),
        # Off to the side, a neighbour, one without a readable name, a fight, a tag
        ([('星云伊欧', (1000, 300))], [], False),
        ([('星云伊欧', (640, 300)), ('火岩灵', (900, 300))], [], False),
        ([('星云伊欧', (640, 300)), ('', (900, 300))], [], False),
        ([('星云伊欧', (640, 300))], [(600, 200, 80, 4)], False),
        *(([(tag + '星云伊欧', (640, 300))], [], False) for tag in ('异色', '色', '异巴', '光', '彩')),
        ([], [], False)])
    def test_first_hit(self, main, seen, plates, bars, alone):
        seen.plates, seen.bars = plates, bars
        assert main.rare_alone() is alone
        main.near = True
        assert not main.rare_alone()

    def test_tag_unread(self, main, seen):
        """Only the name was read, but the letters on the screen are two more"""
        seen.plates, seen.width = [('星云伊欧', (640, 300))], 48
        assert not main.rare_alone() and main.rare_level() == 0

    def test_plain_on_two_frames(self, main, seen):
        """Its marker alone tells nothing about a tag"""
        seen.markers = [SimpleNamespace(point=(640, 300), side='')]
        assert not main.rare_alone()

    @pytest.mark.parametrize('level, team, beatable', [
        (45, 80, True), (45, 81, None), (45, 0, None), (0, 80, None), (55, 50, True), (55, 49, False)])
    def test_levels(self, main, monkeypatch, level, team, beatable):
        main.rare_level = lambda: level
        monkeypatch.setattr(main.config.GrowTeamLevel, 'update', lambda: None)
        main.config.GrowTeamLevel.Value = team
        assert main.rare_beatable() is beatable

    def test_next_hit(self, main, seen):
        main._rare_level, main._rare_share = 45, .9
        seen.bars, seen.labels = [(600, 200, 80, 4)], [('', (605, 183))]
        assert main.rare_alone()
        seen.labels.append(('火岩灵', (900, 183)))
        assert not main.rare_alone()
        seen.labels.pop()
        seen.level = 'Lv.43'
        assert not main.rare_alone()

    def test_level(self, main, seen):
        seen.plates = [('星云伊欧', (640, 300))]
        assert main.rare_level() == 45
        seen.plates = [('闪光星云伊欧', (640, 300))]
        assert main.rare_level() == 0, 'a tag: cards only'
        assert main.rare_beatable() is None

    def test_sign(self):
        assert RareSign((0, 0), (0, 0), '星云伊欧', width=29).is_plain
        assert not RareSign((0, 0), (0, 0), '星云伊欧', width=46).is_plain
        assert not RareSign((0, 0), (0, 0), '星彩星云伊欧', width=46).is_plain and not RareSign((0, 0), (0, 0)).is_plain


class TestWeek:
    """rare_week_done() as it is: it crashed on the live search of 12-22"""

    def test_two_a_week(self, main, monkeypatch):
        record = shiny.ShinyRecord(None, readonly=True)
        monkeypatch.setattr(shiny.ShinyRecord, 'for_config', classmethod(lambda cls, config: record))
        # Looked at on the big map: the character is elsewhere, or not located yet
        main.__dict__['minimap'] = SimpleNamespace(plane=None, position=None)
        main.special_name = 'what the showcase was read as'
        assert main.rare_week_done(VALLEY) is False
        record.add('caught', '珍迹奇波 星云伊欧')
        record.add('caught', '珍迹奇波 绒心布里尼')
        record.add('left', '珍迹奇波 星云伊欧')
        record.add('caught', '珍迹奇波 星云伊欧', now=time.time() - 8 * 86400)
        assert main.rare_week_done(VALLEY) is False
        # Read wrong, or in Japanese: its species counts
        record.add('caught', '珍迹奇波 星云伊', species=500220)
        assert main.rare_week_done(VALLEY) is True and main.rare_week_done(CITY) is False

    def test_seen_counted_once(self, monkeypatch):
        """The search goes on in a later run and ends without it: still one kibo on the dashboard"""
        record = shiny.ShinyRecord(None, readonly=True)
        monkeypatch.setattr(shiny.ShinyRecord, 'for_config', classmethod(lambda cls, config: record))
        monkeypatch.setattr(notify, 'notify_shiny', lambda config, **kwargs: True)
        added, rows = [], None
        for seconds in (0, 1000):
            task = Search()
            task.special_report = SpecialKiboCatch.special_report.__get__(task)
            monkeypatch.setattr(task.config.KiboShinySeen, 'add', lambda: added.append(1))
            rows = task.rare_record.planes = rows if rows is not None else task.rare_record.planes
            task.rare_visit(VALLEY, limit(seconds))
        assert [row['status'] for row in record.rows] == ['seen', 'left'] and len(added) == 1

    @pytest.mark.parametrize('here', [None, VALLEY, CITY])
    def test_from_any_map(self, monkeypatch, here):
        """Both 星云伊欧 of the week are caught: 绒心布里尼 is looked for, wherever the character stands"""
        record = shiny.ShinyRecord(None, readonly=True)
        monkeypatch.setattr(shiny.ShinyRecord, 'for_config', classmethod(lambda cls, config: record))
        sent = []
        monkeypatch.setattr(notify, 'notify_shiny', lambda config, **kwargs: sent.append(kwargs))
        for _ in range(2):
            record.add('caught', '珍迹奇波 星云伊欧', plane=VALLEY, species=500220)
        task = Search()
        for name in ('rare_week_done', 'special_report'):
            setattr(task, name, getattr(SpecialKiboCatch, name).__get__(task))
        task.minimap.plane, task.minimap.position = here, (1., 2.)
        assert task.rare_visit(VALLEY, limit()) is False and not task.went
        task.rare_visit(CITY, limit())
        assert len(task.went) == len(RARE_SPOTS[CITY][3])
        # The message names the map of the kibo, not a place of the character
        assert [(row['plane'], row['position']) for row in sent] == [
            ('新芽山谷', None), ('弗利斯城邦', None), ('弗利斯城邦', None)]
        assert [row['plane'] for row in record.rows[2:]] == [VALLEY, CITY, CITY]


class Hitter(Looker):
    """A bar that loses its parts one frame after the other"""

    def __init__(self, config, hit, lag=5):
        super().__init__(config)
        self.hit, self.lag, self.hp, self.coming, self.taps = hit, lag, 1., [], 0
        self.lowest = 1.

    def loop(self, **kwargs):
        for _ in super().loop(**kwargs):
            if self.coming:
                self.hp -= self.coming.pop(0)
            yield

    def field_attack(self, taps=1):
        self.taps += 1
        self.coming = [0.] * self.lag + list(self.hit)

    def rare_alone(self):
        return True

    def is_field_locked_on(self):
        return True

    def rare_bar(self):
        return None if self.hp <= 0 else self.hp if self.taps else None


class TestWeaken:
    @pytest.mark.parametrize('hit, lag, taps, left', [
        # Parts are waited for, as late as they were on 12-22
        ((.06, .06, .06), 5, 4, .28), ((.15, .15, .15), 5, 1, .55), ((.04,), 12, 17, .32), ((.18,), 5, 4, .28)])
    def test_measured_to_the_end(self, clock, monkeypatch, hit, lag, taps, left):
        monkeypatch.setattr(special_catch, 'bar_share', lambda image, bar: bar)
        main = Hitter(Config('template'), hit, lag)
        main.tick = lambda: clock.tick(.1)
        for _ in range(20):
            if main._rare_hits_over:
                break
            main.rare_weaken()
        assert main._rare_hits_over and (main.taps, main.hp) == (taps, pytest.approx(left))

    def test_a_late_part_belongs_to_its_hit(self, clock, monkeypatch):
        """12 % at once and 12 % after the look: a hit of 24 %, no second one"""
        monkeypatch.setattr(special_catch, 'bar_share', lambda image, bar: bar)
        main = Hitter(Config('template'), (.12, *[0.] * 25, .12))
        main.tick = lambda: clock.tick(.1)
        # The look at the rate between two hits takes its time
        alone = main.rare_alone
        main.rare_alone = lambda: [None for _ in main.loop(timeout=3)] and alone()
        for _ in range(5):
            if not main._rare_hits_over:
                main.rare_weaken()
        assert main.taps == 1 and main.hp == pytest.approx(.76)
