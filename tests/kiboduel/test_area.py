from types import SimpleNamespace

import pytest

from alasio.testing.screenshot import image

from assets.base.page.asset import MENU_BACK
from tasks.kiboduel.duel import MAP_AREAS
from tasks.kiboduel.keywords import DuelArea, DuelStage
from tasks.kiboduel.kiboduel import APPROACH, CHALLENGES_PER_RUN, KiboDuel, TALK_SPOTS, area_order
from tasks.kiboduel.plan import gate_quests, level_of, on_plane
from tasks.kiboduel.record import DuelRecord

HELYA = DuelStage.find(1019)
SPROUT_3 = ['金尼', '巴鲁恩', '莉古', '坚尾', '赫露娅']
FLORIS_1 = ['莱拉伊', '佩姬', '伊迪斯', '楚期', '巴纳比']


class FakeFile:
    def __init__(self):
        self.data = {}

    def load(self):
        return self.data

    def save(self, data):
        self.data = data


class TestMapAreas:
    @image('kiboduel/map_floris.webp')
    def test_floris(self, main: KiboDuel):
        # The duel map after the last duelist of 新芽山谷 III, nobody selected
        assert main.appear(MENU_BACK)
        assert main.duel_map_area() == 'floris'
        tier, rows = main.duel_map_rows()
        assert tier == 1
        assert rows == [(name, False) for name in FLORIS_1]

    @image('kiboduel/map_sprout_done.webp')
    def test_sprout(self, main: KiboDuel):
        assert main.duel_map_area() == 'sprout'
        tier, rows = main.duel_map_rows()
        assert tier == 3
        assert rows == [(name, True) for name in SPROUT_3]
        assert [gate.quest_cn for gate in gate_quests([(tier, rows)])] == ['新芽山谷强者对决·一']

    @image('kiboduel/map_village_closed.webp')
    def test_village(self, main: KiboDuel):
        assert main.duel_map_area() == 'village'

    @image('kiboduel/map_areas.webp')
    def test_list(self, main: KiboDuel):
        # The list of areas covers the emblem of the area shown and the return arrow
        assert main.duel_map_area() == ''
        assert not main.appear(MENU_BACK)
        for area in ('sprout', 'floris', 'village'):
            goto = MAP_AREAS[area][1]
            assert main.appear(goto)
            main.device.clicks.clear()
            assert main.appear_then_click(goto)
            assert [str(c) for c in main.device.clicks] == [f'DUEL_AREA_{area.upper()}_GOTO']

    @image('kiboduel/map_tier1.webp')
    def test_panel_open(self, main: KiboDuel):
        assert main.duel_map_area() == ''


def test_area_order():
    assert area_order('map', 'sprout') == ['sprout', 'floris', 'village']
    assert area_order('floris', 'sprout') == ['floris', 'sprout', 'village']
    assert area_order('sprout', 'floris') == ['sprout', 'village', 'floris']
    # An emblem that is not known (a new area): the list the map opened on, as it is
    assert area_order('floris', '') == ['']


def duelists(area, tier, plane):
    """Names of a list of the duel map"""
    return [s.cn for s in DuelStage.instances.values()
            if s.kind == 'region' and (s.area, s.tier, s.plane) == (area, tier, plane)]


def test_level_of_every_list():
    lists = {(s.area, s.tier, s.plane) for s in DuelStage.instances.values() if s.kind == 'region'}
    assert len(lists) == 19
    for area, tier, plane in lists:
        assert level_of(duelists(area, tier, plane)) == (area, tier)
        assert on_plane(duelists(area, tier, plane), plane)
    # Cut off after two names: the lower level, as before
    assert level_of(['燎焰', '阿缇娜']) == (1, 1)
    # 拉拉卡 misread: the four names left are the whole list of VIII, a fifth row shows it is not that one
    assert level_of(['燎焰', '阿缇娜', '拉卡?', '尼多', '拉凯']) == (1, 1)


def test_gate_quest():
    assert level_of(SPROUT_3) == (1, 3) and level_of(FLORIS_1) == (2, 1) and level_of([]) == (0, 0)
    done = [(name, True) for name in SPROUT_3]
    assert gate_quests([(3, done)]) == [DuelArea.find(103)]
    # One duelist left, a level without a quest, nothing read
    assert gate_quests([(3, [*done[:-1], ('赫露娅', False)])]) == []
    assert gate_quests([(1, [(name, True) for name in FLORIS_1])]) == []
    assert gate_quests([(0, [])]) == [] and gate_quests([]) == []
    # Level VIII of 新芽山谷 has duelists on two maps
    names = {plane: duelists(1, 8, plane) for plane in (100000, 200000)}
    valley, village = [(8, [(name, True) for name in names[plane]]) for plane in names]
    assert gate_quests([valley]) == gate_quests([village]) == []
    assert gate_quests([valley, village]) == [DuelArea.find(108)]
    lost = (8, [(name, name != names[200000][0]) for name in names[200000]])
    assert gate_quests([valley, lost]) == []


def test_list_of_the_area():
    village = ['赤牙', '阿拿', '库库雅', '卡露缇', '帕其']
    for names, plane in ((FLORIS_1, 101000), (SPROUT_3, 100000), (village, 200000)):
        assert [p for p in (100000, 101000, 200000) if on_plane(names, p)] == [plane]
    # One name misread
    assert on_plane([*SPROUT_3[:-1], '赫露'], 100000)
    assert not on_plane([], 100000)


def test_old_list_is_not_read_for_the_new_area():
    main = KiboDuel.__new__(KiboDuel)
    old, new = (3, [(name, True) for name in SPROUT_3]), (1, [(name, False) for name in FLORIS_1])
    reads = [old, old, old, new, new]
    main.loop = lambda **kwargs: range(len(reads))
    main.duel_map_rows = lambda: reads.pop(0)
    assert main.duel_map_read('floris') == new
    reads = [old, old]
    assert main.duel_map_read() == old
    reads = [old] * 3
    assert main.duel_map_read('floris') == (0, [])
    # Levels III, VI, VII, VIII, IX of both regions
    assert sorted(a.id for a in DuelArea.instances.values() if a.quest) == [
        103, 106, 107, 108, 109, 203, 206, 207, 208, 209]


class Duelists(KiboDuel):
    """The duel map without a device: the lists of the areas, what was tapped"""

    def __init__(self, first, shown, lists, closed=()):
        self.config = SimpleNamespace(KiboDuel=SimpleNamespace(Area=first))
        self.shown, self.lists, self.closed = shown, lists, closed
        self.visited = []

    def loop(self, **kwargs):
        return range(3)

    def duel_map_area(self):
        return self.shown

    def duel_map_area_goto(self, area):
        self.visited.append(area)
        if area in self.closed:
            return False
        self.shown = area
        return True

    def duel_map_read(self, area=''):
        return self.lists[self.shown]

    def duel_region_claim(self):
        return 0

    def duel_map_locate(self, index):
        return self.shown, index


class TestPick:
    LISTS = {
        '': (1, [('燎焰', False)]),
        'sprout': (3, [(name, name != '赫露娅') for name in SPROUT_3]),
        'floris': (1, [(name, False) for name in FLORIS_1]),
        'village': (2, [(name, True) for name in ('赤牙', '阿拿', '库库雅', '卡露缇', '帕其')]),
    }

    def test_as_the_map_opens(self):
        main = Duelists('map', 'sprout', self.LISTS)
        stage, located, _ = main.duel_pick(DuelRecord(FakeFile()))
        assert stage is HELYA and located == ('sprout', 4) and main.visited == []

    def test_floris_first(self):
        main = Duelists('floris', 'sprout', self.LISTS)
        stage, located, _ = main.duel_pick(DuelRecord(FakeFile()))
        assert stage.cn in FLORIS_1 and stage.area == 2 and main.visited == ['floris']
        assert located == ('floris', FLORIS_1.index(stage.cn))

    def test_other_area_when_stuck(self):
        # 赫露娅 held 新芽山谷 up for a week while 弗利斯 had five duelists to beat
        record = DuelRecord(FakeFile())
        main = Duelists('map', 'sprout', self.LISTS)
        stage, _, _ = main.duel_pick(record, skip={1019})
        assert stage.area == 2 and main.visited == ['floris']

    def test_nobody_left(self):
        lists = {**self.LISTS, 'sprout': (3, [(name, True) for name in SPROUT_3])}
        record = DuelRecord(FakeFile())
        main = Duelists('map', 'sprout', lists, closed=('floris',))
        stage, located, looked = main.duel_pick(record, skip={3001})
        assert stage is None and located is None and [tier for tier, _ in looked] == [3, 2]
        main.duel_blocked_report(looked, record)
        assert record.blocked == [] and DuelRecord(record.file).quests == ['新芽山谷强者对决·一']

    def test_quest_before_the_next_area(self):
        # 新芽山谷 Ⅲ is beaten: its quest first, not the duelists of 弗利斯
        lists = {**self.LISTS, 'sprout': (3, [(name, True) for name in SPROUT_3])}
        main = Duelists('map', 'sprout', lists)
        stage, _, looked = main.duel_pick(DuelRecord(FakeFile()))
        assert stage is None and main.visited == [] and [tier for tier, _ in looked] == [3]
        # Played or not found in this run, or not found today: on to the next area
        stage, _, _ = main.duel_pick(DuelRecord(FakeFile()), skip={3001})
        assert stage.area == 2
        record = DuelRecord(FakeFile())
        record.absent(3001)
        assert Duelists('map', 'sprout', lists).duel_pick(record)[0].area == 2

    def test_area_not_known(self):
        main = Duelists('floris', '', self.LISTS)
        stage, _, _ = main.duel_pick(DuelRecord(FakeFile()))
        assert stage.cn == '燎焰' and main.visited == []


class Walker(KiboDuel):
    def __init__(self, walks=(True,), arrived=None, landing='landing'):
        self.walks, self.arrived, self.landing = list(walks), arrived, landing
        self.done = []

    def teleport_nearest(self, plane, position):
        return self.landing

    def teleport(self, landing):
        self.done.append('teleport')
        return True

    def world_goto(self, plane, position, threshold=1, height=None):
        self.done.append(('walk', position, height))
        return self.walks.pop(0)

    def goto(self, *waypoints):
        self.done += [('foot', tuple(w.position), w.height) for w in waypoints]
        return self.arrived or ['arrive'] * len(waypoints)


class TestApproach:
    def test_up_the_ramp(self):
        main = Walker()
        assert main.duel_approach(HELYA)
        (x, y, z), *way = APPROACH[1019]
        assert main.done == ['teleport', ('walk', (x, z), y), *(('foot', (x, z), y) for x, y, z in way)]

    def test_a_walk_held_up_goes_on(self):
        assert Walker(walks=(False, True)).duel_approach(HELYA)
        assert not Walker(walks=(False, False)).duel_approach(HELYA)

    def test_not_all_the_way(self):
        arrived = ['arrive'] * (len(APPROACH[1019]) - 2) + ['timeout']
        assert not Walker(arrived=arrived).duel_approach(HELYA)
        assert not Walker(landing=None).duel_approach(HELYA)

    def test_way_ends_at_her(self):
        x, y, z = APPROACH[1019][-1]
        assert abs(x - HELYA.position[0]) + abs(z - HELYA.position[1]) < 7 and abs(y - HELYA.height) < 1

    def test_spots(self):
        main = Walker()
        # Heights at a spot: the plaza at 161.8, the ground below at 157.5, both, nothing known
        ground = {0: [161.9], 1: [157.5], 2: [157.5, 161.8], 3: []}
        mesh = SimpleNamespace(candidates=lambda spot: ground[round(spot[0])], contains=lambda tri, spot: True,
                               height=lambda tri, spot: tri)
        main.nav_walk = lambda plane: SimpleNamespace(mesh=mesh)
        spots = [(0, 0), (1, 0), (2, 0), (3, 0)]
        assert main.duel_spots(HELYA, (0, 0), spots) == [(0, 0), (2, 0), (3, 0)]
        assert main.duel_spots(HELYA, (0, 0), [(1, 0)]) == [(1, 0)]
        # The other duelists: every spot as before
        assert main.duel_spots(DuelStage.find(1002), (0, 0), spots) == spots

    @pytest.mark.parametrize('grid', [None, SimpleNamespace()])
    def test_without_a_mesh(self, grid):
        main = Walker()
        main.nav_walk = lambda plane: grid
        assert main.duel_spots(HELYA, HELYA.position, TALK_SPOTS) == list(TALK_SPOTS)


class Seeker(Walker):
    """Reaches every spot, finds a duelist only on the spot `found`"""

    def __init__(self, monkeypatch, seconds, found=None):
        super().__init__()
        self.minimap = SimpleNamespace(position=None)
        self.now, self.seconds, self.found, self.talks = 1000., seconds, found, 0
        monkeypatch.setattr('alasio.base.timer.time.perf_counter', lambda: self.now)

    def ui_page_appear(self, page):
        return False

    def nav_walk(self, plane):
        return None

    def world_goto(self, plane, position, threshold=1, height=None):
        # The ride to the first spot takes longer than the search may
        self.now += self.seconds if self.talks else 600
        return True

    def duel_talk(self, name=None, timeout=30, gait='', limit=0):
        self.talks += 1
        return self.talks == self.found


class TestSearchEnds:
    STAGE = DuelStage.find(1002)

    def test_not_found(self, monkeypatch):
        main = Seeker(monkeypatch, seconds=40)
        assert not main.duel_reach(self.STAGE)
        # 300 s at 40 s a spot, the ride before the first one does not count
        assert main.talks == 9

    def test_found_late(self, monkeypatch):
        assert Seeker(monkeypatch, seconds=40, found=9).duel_reach(self.STAGE)


class TestMissedInARow:
    LISTS = {
        'floris': (1, [(name, False) for name in FLORIS_1]),
        'sprout': (4, [(name, False) for name in ('希拉薇', '萨托尔', '拉克夏', '贝塔恩', '铁牙')]),
        'village': (2, [(name, True) for name in ('赤牙', '阿拿', '库库雅', '卡露缇', '帕其')]),
    }

    def run(self, monkeypatch, *results, start=True):
        """
        Returns:
            tuple[list[int], DuelRecord]: Region of each duelist tried, one per result, the last result for all after
        """
        main = Duelists('floris', 'floris', {area: (tier, list(rows)) for area, (tier, rows) in self.LISTS.items()})
        record = DuelRecord(FakeFile())
        monkeypatch.setattr(DuelRecord, 'for_config', lambda config: record)
        main.duel_map_open = main.duel_map_panel_close = lambda: True
        main.duel_map_leave = lambda: None
        tried = []

        def challenge(stage, record, located):
            result = results[min(len(tried), len(results) - 1)]
            tried.append(stage.area)
            if result == 'victory':
                rows = main.lists[main.shown][1]
                rows[[name for name, _ in rows].index(stage.cn)] = (stage.cn, True)
            elif start:
                record.absent(stage)
            return result, int(result != 'failed')
        main.duel_challenge = challenge
        assert main.duel_challenges() == sum(results[min(i, len(results) - 1)] != 'failed' for i in range(len(tried)))
        return tried, record

    def test_the_next_region_is_still_tried(self, monkeypatch):
        tried, record = self.run(monkeypatch, 'failed')
        assert tried == [2, 2, 1, 1]
        # The ones not tried are no work for the player
        assert record.blocked == ['莱拉伊', '佩姬', '希拉薇', '萨托尔']

    def test_duel_did_not_start(self, monkeypatch):
        tried, record = self.run(monkeypatch, 'failed', start=False)
        assert tried == [2, 2, 1, 1] and record.blocked == []

    def test_within_the_challenges_of_a_run(self, monkeypatch):
        assert self.run(monkeypatch, 'failed', 'failed', 'victory')[0] == [2, 2, 1, 1, 1, 1, 1]
        assert len(self.run(monkeypatch, 'victory')[0]) == CHALLENGES_PER_RUN

    def test_not_in_a_row(self, monkeypatch):
        # One missed, one beaten, one missed: the region goes on
        assert self.run(monkeypatch, 'failed', 'victory', 'failed', 'victory')[0] == [2] * 5 + [1] * 3
        # One missed in each region is no two in a row
        assert self.run(monkeypatch, 'victory', 'victory', 'victory', 'victory', 'failed', 'failed', 'victory')[0] \
            == [2] * 5 + [1] * 3
