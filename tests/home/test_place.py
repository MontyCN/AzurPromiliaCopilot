"""
Placement on two homesteads: one before 家园扩建·一 (1号建筑区 and 2号建筑区) and one after it (their 2阶扩建), each
with ground taken by the player near the spawn. The scene is simulated with the frames of the live homestead: the
HUD in a building area (快捷栏) or outside it, 建造模式 with ✓ lit or 建筑重合, 耕作模式 with the hoe lit or grey.
"""
import os
import time

import numpy as np
import pytest
from alasio.base.image.imfile import image_load

from module.config.config import Config
from tasks.home.base import OCR_HOME_LEVEL
from tasks.home.home import Home
from tasks.home.place import (
    FIELD_SIZE, PLACE_RUN, PlaceMemory, area_holds, building_size, footprint, footprint_high, footprint_low,
    home_areas, place_areas, place_cells, place_order, place_search, place_spots, spot_area, spot_key)
from tasks.home.construct import CONSTRUCT_ORDER
from tasks.home import scene
from tasks.home.scene import SCENE_SPAWN
from tests.sim import SimDevice

FOLDER = os.path.join(os.path.dirname(__file__), '..', '..', 'collection', 'home')


def frame(name):
    return image_load(os.path.join(FOLDER, f'{name}.webp'))


FRAMES = {name: frame(name) for name in (
    'scene_area', 'scene_spawn', 'scene_build_fits', 'scene_build_overlap', 'scene_farm_mode',
    'scene_farm_mode_snap')}
# 耕作模式 with 吸附对齐 on and free ground: the grey hoe of the snap frame lit up like on the first frame
FRAMES['farm_lit'] = FRAMES['scene_farm_mode_snap'].copy()
FRAMES['farm_lit'][490:575, 1015:1100] = FRAMES['scene_farm_mode'][490:575, 1015:1100]
# The golden frame is on the card tapped, 旱田 on the live frames: 良田 88 px to its right
for name in ('farm_lit', 'scene_farm_mode', 'scene_farm_mode_snap'):
    good = FRAMES[name].copy()
    good[612:708, 636:725], good[612:708, 548:637] = FRAMES[name][612:708, 548:637], FRAMES[name][612:708, 636:725]
    FRAMES[f'{name}_good'] = good
# The hoe lit on red ground
for name in ('farm_lit', 'farm_lit_good'):
    FRAMES[f'{name}_red'] = FRAMES[name].copy()
    FRAMES[f'{name}_red'][476:524, 545:705] = frame('field_red')[:48]


def overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


class SimHome(SimDevice):
    """
    The homestead scene: the character at `position`, the rectangles (x1, z1, x2, z2) of what stands on the ground,
    the 快捷栏 {cell: [building id, count]}. A building stands centred on the character, its short side along x;
    a field on the 2 m grid of 吸附对齐.
    """

    def __init__(self, clock, expansion, taken=(), bar=None, unreachable=(), caps=(44, 20), idle=0,
                 missed_cards=0, red=False):
        self.areas = place_areas(expansion)
        self.position = SCENE_SPAWN
        self.taken = [tuple(r) for r in taken]
        self.bar = {cell: list(v) for cell, v in (bar or {}).items()}
        self.unreachable = set(unreachable)
        self.mode = 'scene'
        self.cell = None
        self.snap = False
        self.fields = [0, 0]
        self.caps = caps
        # taps on the lit hoe that make nothing, taps on a card that do not select it
        self.idle = idle
        self.missed_cards = missed_cards
        # the hoe is lit where something stands too, on a red ghost; None: the ghost is red everywhere
        self.red = red
        self.hoes = 0
        self.card = 0
        self.placed = []
        self.walks = []
        super().__init__(clock)

    def in_area(self, rect):
        return any(a.start[0] <= rect[0] and rect[2] <= a.end[0] and a.start[1] <= rect[1] and rect[3] <= a.end[1]
                   for a in self.areas)

    def building_rect(self):
        short, long = footprint(building_size(self.bar[self.cell][0]))
        x, z = round(self.position[0] - short / 2), round(self.position[1] - long / 2)
        return x, z, x + short, z + long

    def field_rect(self):
        x, z = np.floor(self.position[0] / 2) * 2, np.floor(self.position[1] / 2) * 2
        return float(x), float(z), float(x + 2), float(z + 2)

    def fits(self, rect):
        return self.in_area(rect) and not any(overlap(rect, r) for r in self.taken)

    def in_building_area(self):
        x, z = self.position
        return self.in_area((x, z, x, z))

    def render(self):
        if self.mode == 'build':
            return FRAMES['scene_build_fits' if self.fits(self.building_rect()) else 'scene_build_overlap']
        if self.mode == 'farm':
            good = '_good' if self.card else ''
            if not self.snap:
                return FRAMES[f'scene_farm_mode{good}']
            fits = self.fields[self.card] < self.caps[self.card] and self.fits(self.field_rect())
            if self.red is None or self.red and not fits:
                return FRAMES[f'farm_lit{good}_red']
            return FRAMES[('farm_lit' if fits else 'scene_farm_mode_snap') + good]
        return FRAMES['scene_area' if self.in_building_area() else 'scene_spawn']

    def on_click(self, button):
        name = button.name
        self.hoes += name == 'FIELD_HOE'
        if self.mode == 'scene':
            if name.startswith('SHORTCUT_') and self.in_building_area():
                cell = int(name.split('_')[1])
                if self.bar.get(cell, [0, 0])[1] > 0:
                    self.mode, self.cell = 'build', cell
            elif name == 'FARM_MODE_ENTER' and self.in_building_area():
                self.mode = 'farm'
        elif self.mode == 'build':
            if name == 'BUILD_CONFIRM' and self.fits(self.building_rect()):
                self.taken.append(self.building_rect())
                self.placed.append((self.bar[self.cell][0], self.position))
                self.bar[self.cell][1] -= 1
                self.mode = 'scene'
            elif name == 'BUILD_CANCEL':
                self.mode = 'scene'
        elif self.mode == 'farm':
            if name == 'FARM_SNAP_OFF':
                self.snap = True
            elif name == 'FARM_MODE_EXIT':
                self.mode = 'scene'
            elif name.startswith('FIELD_CARD') and self.missed_cards:
                self.missed_cards -= 1
            elif name == 'FIELD_CARD_DRY':
                self.card = 0
            elif name == 'FIELD_CARD_GOOD':
                self.card = 1
            elif name == 'FIELD_HOE' and self.fields[self.card] < self.caps[self.card] \
                    and self.fits(self.field_rect()):
                if self.idle:
                    self.idle -= 1
                    return
                self.taken.append(self.field_rect())
                self.fields[self.card] += 1

    def goto(self, spot):
        self.walks.append(tuple(spot))
        if tuple(spot) in self.unreachable:
            return False
        self.position = tuple(spot)
        return True

    def step(self, direction):
        dx, dz = {'right': (1, 0), 'left': (-1, 0), 'up': (0, 1), 'down': (0, -1)}[direction]
        self.position = (self.position[0] + dx, self.position[1] + dz)
        # walking out of the area ends the farm mode
        if self.mode == 'farm' and not self.in_building_area():
            self.mode = 'scene'


def home(device, memory, level=38, expanded=True, plots=0):
    main = Home(Config('template', task='Home'), device=device)
    main.config.HomeLevel.Value = level
    main.config.HomeBuild.Expanded = int(expanded)
    main.hub_chips = {'workers': 0, 'plots': plots, 'pasture': 0}
    main.place_memory = memory
    main.world_goto = lambda plane, spot, threshold=None: device.goto(spot)
    main.nav_walk = lambda plane: None
    main.scene_enter = lambda: None
    main.scene_leave = lambda: None
    main.field_step = device.step
    main.captures = []
    main.bug_capture = lambda name, image=None: main.captures.append(name)
    main.field_counts = lambda: ((device.fields[0], device.caps[0]), (device.fields[1], device.caps[1]))
    main.build_shortcut_cells = lambda: {c: v[1] for c, v in device.bar.items() if v[1] > 0}
    return main


# Before 家园扩建·一: the player's fields fill the west half of 1号建筑区, next to the spawn
LAYOUT_SMALL = dict(expansion=1, taken=[(-64, -30, -44, -5)])
# After it: fields along the north path and a row of the player's buildings in the south, by the spawn
LAYOUT_LARGE = dict(expansion=2, taken=[(-64, 5, -40, 13), (-64, -18, -30, -5), (-30, -9, -20, -5)])


class TestAreas:
    def test_small(self):
        areas = place_areas(1)
        assert [a.id for a in areas] == [101, 102]
        assert [len(place_cells(a)) for a in areas] == [15, 15]

    def test_large(self):
        # 家园扩建等级 2: each group takes its 2阶扩建, which holds the area it replaces
        areas = place_areas(2)
        assert [a.id for a in areas] == [104, 103]
        assert [len(place_cells(a)) for a in areas] == [28, 28]

    def test_spots_cover_the_areas(self):
        for expansion in (1, 2):
            areas = place_areas(expansion)
            for size in [FIELD_SIZE] + [building_size(b) for b in CONSTRUCT_ORDER]:
                spots = place_spots(areas, size)
                assert spots
                # each spot holds the footprint either way round
                assert all(any(area_holds(a, s, footprint(size)) for a in areas) for s in spots)
            # small footprints at the quarters of the cells, the large ones in their middle
            cells = sum(len(place_cells(a)) for a in areas)
            assert len(place_spots(areas, (2, 4))) == cells * 4
            assert len(place_spots(areas, (7, 7))) == cells

    def test_order(self):
        # the nearest walk from the spawn first: the corner of 1号建筑区 by the path, then of 2号建筑区
        spots = place_order(place_spots(place_areas(1), (7, 7)), SCENE_SPAWN)
        assert spots[:2] == [(-60.0, -9.2), (-60.0, 9.2)]
        d = [np.hypot(s[0] - SCENE_SPAWN[0], s[1] - SCENE_SPAWN[1]) for s in spots]
        assert d == sorted(d)

    def test_walk_grid(self):
        # on the walk grid of the homestead the corner by the spawn stays first
        from tasks.map.route.walk import load_walk
        walk = load_walk(701001)
        assert walk is not None
        spots = place_order(place_spots(place_areas(2), (7, 7)), SCENE_SPAWN, walk=walk)
        assert len(spots) == 56
        assert spots[0] == (-59.8, -9.9)

    def test_sizes(self):
        # every building HomeConstruct crafts has its footprint
        assert all(building_size(b) for b in CONSTRUCT_ORDER)
        # home_object.homeItemSize of the first level: 熔炉 2x4, the dorm 7x7, the display 2x2
        assert (building_size(2004), building_size(5001), building_size(13010)) == ((2, 4), (7, 7), (2, 2))
        assert footprint_low([(3, 4), (2, 2), (7, 7)]) == (2, 2)
        assert footprint_high([(2, 4), (3, 3)]) == (3, 4)

    def test_data(self):
        # the building areas of home_block: 1号建筑区 40x25, its 2阶扩建 59x39; the ranch and the strolling areas out
        sizes = {a.id: (a.end[0] - a.start[0], a.end[1] - a.start[1]) for a in home_areas()}
        assert sizes == {101: (40, 25), 102: (40, 25), 103: (59, 39), 104: (59, 39)}


class TestMemory:
    def test_full(self):
        memory = PlaceMemory(Config('template', task='Home'))
        spot = (-60.0, -9.2)
        memory.mark(spot, (2, 4))
        # no larger footprint fits where a 2x4 did not, either way round
        assert memory.is_full(spot, (4, 2)) and memory.is_full(spot, (7, 7)) and memory.is_full(spot, (3, 4))
        assert not memory.is_full(spot, (2, 2)) and not memory.is_full(spot, (3, 3))
        # something put there: full for all
        memory.taken(spot)
        assert memory.is_full(spot, (2, 2))
        assert memory.full[spot_key(spot)] == [(2, 2)]

    def test_key(self):
        memory = PlaceMemory(Config('template', task='Home'))
        memory.check([92, 2, 92])
        memory.taken((-60.0, -9.2))
        memory.check([92, 2, 92])
        assert memory.full
        memory.place((-26.1, 19.6), (1, 1))
        # a home level with two more fields, one of them made by hand (live 12-23, level 67): nothing came free
        memory.check([94, 2, 92])
        memory.check([94, 2, 93])
        assert len(memory.full) == 2 and memory.key == [94, 2, 93]
        # a field removed by hand
        memory.check([94, 2, 92])
        assert not memory.full
        # new ground
        memory.taken((-60.0, -9.2))
        memory.check([94, 3, 92])
        assert not memory.full
        # what was put down is kept, the totems are found from there
        assert memory.placed == [(-26.1, 19.6, 1)]

    def test_file_before_0417(self, tmp_path):
        # home level 66 allows 92 fields, 2 were not made
        memory = PlaceMemory('alas', folder=str(tmp_path))
        memory.taken((-60.0, -9.2))
        memory.file.save({'key': [66, 2, 2], 'full': {'-60,-9.2': [[2, 2]]}, 'placed': []})
        loaded = PlaceMemory('alas', folder=str(tmp_path))
        assert loaded.key == [92, 2, 90]
        loaded.check([94, 2, 92])
        assert loaded.is_full((-60.0, -9.2), (2, 2))

    def test_file(self, tmp_path):
        memory = PlaceMemory('alas', folder=str(tmp_path))
        assert memory.waiting == 0 and not memory.full
        memory.mark((-60.0, -9.2), (3, 3))
        memory.waiting, memory.crafted, memory.ready = 2, [8001, 13010], 1764756000
        memory.save([38, 2, 0])
        loaded = PlaceMemory('alas', folder=str(tmp_path))
        assert loaded.key == [38, 2, 0]
        assert loaded.is_full((-60.0, -9.2), (3, 4)) and not loaded.is_full((-60.0, -9.2), (2, 2))
        assert (loaded.waiting, loaded.crafted, loaded.ready) == (2, [8001, 13010], 1764756000)
        assert loaded.sizes() == [(3, 3), (2, 2)]
        # all placed: nothing waits
        loaded.waiting = 0
        loaded.save()
        assert PlaceMemory('alas', folder=str(tmp_path)).crafted == []


@pytest.mark.parametrize('layout', [LAYOUT_SMALL, LAYOUT_LARGE], ids=['small', 'large'])
class TestPlaceBuildings:
    def run(self, clock, tmp_path, layout, bar):
        device = SimHome(clock, layout['expansion'], taken=layout['taken'], bar=bar)
        memory = PlaceMemory('alas', folder=str(tmp_path))
        memory.waiting = sum(v[1] for v in bar.values())
        memory.crafted = [v[0] for v in bar.values() for _ in range(v[1])]
        main = home(device, memory, expanded=layout['expansion'] == 2)
        memory.check(main.place_key(0))
        return device, memory, main

    def test_first_fit(self, clock, tmp_path, layout):
        # 元素星楔 3x3 and a 奇波展示台 2x2 crafted
        device, memory, main = self.run(clock, tmp_path, layout, {0: [8001, 1], 1: [13010, 1]})
        assert main.build_buildings() == 2
        assert memory.waiting == 0
        # each on free ground of an open area, nothing of the player's moved
        assert len(device.placed) == 2
        for rect in device.taken[len(layout['taken']):]:
            assert device.in_area(rect)
            assert not any(overlap(rect, r) for r in layout['taken'])
        # the spots tried are spots of the areas, every one is remembered full or holds what was placed
        candidates = place_spots(place_areas(layout['expansion']), (3, 3))
        assert all(s in candidates for s in device.walks)
        assert all(memory.is_full(s, (3, 3)) for s in device.walks)
        assert not any(s in main.build_spots((3, 3)) for s in device.walks)
        # the search starts in the area of the spot nearest the spawn, the next one goes on from the last placed
        areas = place_areas(layout['expansion'])
        first = place_order(candidates, SCENE_SPAWN)[0]
        assert spot_area(device.walks[0], areas) == spot_area(first, areas)
        assert memory.last == device.placed[-1][1]

    def test_rerun_skips_full(self, clock, tmp_path, layout):
        device, memory, main = self.run(clock, tmp_path, layout, {0: [8001, 1]})
        assert main.build_buildings() == 1
        memory.save(main.place_key(0))
        first = list(device.walks)
        assert len(first) > 1
        # the next 元素星楔: the spots found full and the one taken are not walked to again
        device.bar = {0: [8001, 1]}
        device.walks = []
        memory = PlaceMemory('alas', folder=str(tmp_path))
        memory.waiting, memory.crafted = 1, [8001]
        main.place_memory = memory
        memory.check(main.place_key(0))
        assert main.build_buildings() == 1
        assert device.walks and not set(device.walks) & set(first)
        assert device.placed[1][1] != device.placed[0][1]

    def test_large_building(self, clock, tmp_path, layout):
        # 夏露露风宿舍 7x7 goes to the middle of a free cell
        device, memory, main = self.run(clock, tmp_path, layout, {2: [5001, 1]})
        assert main.build_buildings() == 1
        building, spot = device.placed[0]
        assert building == 5001
        assert spot in place_spots(place_areas(layout['expansion']), (7, 7))

    def test_empty_bar(self, clock, tmp_path, layout):
        # the bar is empty: the crafted one may still be in the queue of the bench (live 12-17: the 4th building of the
        # 工作室 came out after the run), looked for again later, given up the second time (placed by hand)
        device, memory, main = self.run(clock, tmp_path, layout, {})
        memory.waiting, memory.crafted = 1, [8001]
        assert main.build_buildings() == 0
        assert memory.waiting == 1 and memory.misses == 1
        assert memory.ready > 0
        assert device.clicks == []
        assert main.build_buildings() == 0
        assert memory.waiting == 0

    def test_bar_without_waiting(self, clock, tmp_path, layout):
        # a building in the 快捷栏 that no run counted (the 4th of the 工作室, a totem bought): placed all the same
        device, memory, main = self.run(clock, tmp_path, layout, {0: [8001, 1]})
        memory.waiting, memory.crafted = 0, []
        assert main.build_buildings() == 1
        assert memory.waiting == 0

    def test_unreachable(self, clock, tmp_path, layout):
        # the spot nearest the spawn is never reached: remembered, the next one tried
        order = place_order(place_spots(place_areas(layout['expansion']), (3, 3)), SCENE_SPAWN)
        device, memory, main = self.run(clock, tmp_path, layout, {0: [8001, 1]})
        device.unreachable = {order[0]}
        assert main.build_buildings() == 1
        assert memory.is_full(order[0], (2, 2))


@pytest.mark.parametrize('layout', [LAYOUT_SMALL, LAYOUT_LARGE], ids=['small', 'large'])
class TestPlaceFields:
    def test_fields(self, clock, tmp_path, layout):
        # 6 fields to place, 良田 at 16 of 20: 4 良田 first, then 2 旱田
        device = SimHome(clock, layout['expansion'], taken=layout['taken'])
        device.fields = [40, 16]
        memory = PlaceMemory('alas', folder=str(tmp_path))
        main = home(device, memory, expanded=layout['expansion'] == 2, plots=6)
        memory.check(main.place_key(6))
        assert main.build_fields(6) == 6
        assert device.fields == [42, 20]
        for rect in device.taken[len(layout['taken']):]:
            assert device.in_area(rect)
            assert not any(overlap(rect, r) for r in layout['taken'])
        # the spots where no field fitted are remembered, and the one the fields started from
        assert device.walks
        assert all(memory.is_full(s, FIELD_SIZE) for s in device.walks)

    def test_build(self, clock, tmp_path, layout, monkeypatch):
        # the whole step: the 2 fields the hub counts, the memory saved with the counts the hub will show
        device = SimHome(clock, layout['expansion'], taken=layout['taken'])
        device.fields = [42, 20]
        memory = PlaceMemory('alas', folder=str(tmp_path))
        main = home(device, memory, expanded=layout['expansion'] == 2, plots=2)
        monkeypatch.setattr(scene, 'PlaceMemory', lambda config: memory)
        assert main.build() == 2
        loaded = PlaceMemory('alas', folder=str(tmp_path))
        assert loaded.key == main.place_key(0)
        assert loaded.full

    def test_search_limit(self, clock, tmp_path, layout, monkeypatch):
        # live 12-23: a spot a minute, 224 of them, and no field fits: the run ends, the one of the next day goes on
        device = SimHome(clock, layout['expansion'], taken=[(-70, -50, 0, 50)])
        folder = str(tmp_path)
        day = ['2026-12-23']
        monkeypatch.setattr(scene, 'server_day', lambda: day[0])
        monkeypatch.setattr(scene, 'PlaceMemory', lambda config: PlaceMemory('alas', folder=folder))
        walks = []
        for _ in range(2):
            main = home(device, None, expanded=layout['expansion'] == 2, plots=2)
            goto = main.world_goto

            def walk(plane, spot, threshold=None, goto=goto):
                clock.tick(60)
                return goto(plane, spot, threshold)

            main.world_goto = walk
            device.walks = []
            start = clock.now
            assert main.build() == 0
            assert 240 <= clock.now - start < 330
            walks.append(list(device.walks))
            # not again today, unless something changes
            device.walks = []
            assert main.build() == 0 and not device.walks
            main.hub_chips['plots'] = 1
            assert main.place_key(1) != PlaceMemory('alas', folder=folder).searched[1:4]
            day[0] = '2026-12-24'
        # the first walk of a run is the look at the 快捷栏, the others look for fields
        first, second = walks[0][1:], walks[1][1:]
        assert len(first) == len(second) == 3
        assert not set(first) & set(second)

    def test_walk_past_the_limit(self, clock, tmp_path, layout, monkeypatch):
        # live 12-23: one walk of 3 min went on past the limit. It ends there, and the spot is not to blame
        device = SimHome(clock, layout['expansion'], taken=[(-70, -50, 0, 50)])
        monkeypatch.setattr(scene, 'PlaceMemory', lambda config: PlaceMemory('alas', folder=str(tmp_path)))
        main = home(device, None, expanded=layout['expansion'] == 2, plots=2)
        main.build_buildings = lambda: 0

        def walk(plane, spot, threshold=None):
            device.walks.append(tuple(spot))
            for _ in range(999):
                clock.tick(1)
                if main.is_search_late in main.nav_interrupts() and main.nav_interrupted():
                    return False
            return False

        main.is_special_marker = main.is_rare_kibo = lambda: False
        main.world_goto = walk
        start = clock.now
        assert main.build() == 0
        assert len(device.walks) == 1 and 240 <= clock.now - start < 250
        assert not main.place_memory.full and main.place_memory.searched
        # the walks after it are not cut
        assert not main.is_search_late()

    def test_idle_hoe(self, clock, tmp_path, layout, monkeypatch):
        # live 12-23: the hoe is lit, 12 taps made nothing at 3 spots
        device = SimHome(clock, layout['expansion'], taken=layout['taken'], idle=99)
        monkeypatch.setattr(scene, 'PlaceMemory', lambda config: PlaceMemory('alas', folder=str(tmp_path)))
        main = home(device, None, expanded=layout['expansion'] == 2, plots=2)
        main.build_buildings = lambda: 0
        assert main.build() == 0
        assert device.idle == 97
        assert main.captures == ['field_idle_1_before', 'field_idle_2_tapped', 'field_idle_3_after'] * 2
        assert not main.place_memory.is_full(device.walks[-1], FIELD_SIZE)
        device.walks = []
        assert main.build() == 0 and not device.walks

    def test_red_ground(self, clock, tmp_path, layout, monkeypatch):
        # live 12-23: the hoe is lit on red ground and makes nothing: a tap at two spots tells, the search goes on
        device = SimHome(clock, layout['expansion'], taken=layout['taken'], red=True)
        device.fields = [44, 18]
        monkeypatch.setattr(scene, 'PlaceMemory', lambda config: PlaceMemory('alas', folder=str(tmp_path)))
        main = home(device, None, expanded=layout['expansion'] == 2, plots=2)
        main.build_buildings = lambda: 0
        assert main.build() == 2
        assert device.fields == [44, 20] and main.captures == ['field_refused_on_red', 'field_made_on_free']
        assert device.hoes == 4
        memory = main.place_memory
        assert all(memory.is_full(spot, FIELD_SIZE) or spot in memory.red for spot in device.walks)

    def few_spots(self, main, tmp_path, crafted=None, keep=5):
        """A home with every spot known full but `keep` of them"""
        memory = PlaceMemory('alas', folder=str(tmp_path))
        memory.check(main.place_key(2))
        spots = place_spots(place_areas(main.home_expansion()), FIELD_SIZE)
        for spot in spots[keep:]:
            memory.taken(spot)
        if crafted:
            memory.waiting, memory.crafted, memory.ready = 1, [crafted], time.time() + 7200
        memory.save()
        return spots[:keep]

    def test_red_ground_everywhere(self, clock, tmp_path, layout, monkeypatch):
        # left out for its colour alone, a spot is looked at once more before it counts as taken
        device = SimHome(clock, layout['expansion'], taken=[(-70, -50, 0, 50)], red=True)
        monkeypatch.setattr(scene, 'PlaceMemory', lambda config: PlaceMemory('alas', folder=str(tmp_path)))
        main = home(device, None, expanded=layout['expansion'] == 2, plots=2)
        main.build_buildings = lambda: 0
        spots = self.few_spots(main, tmp_path)
        assert main.build() == 0
        assert set(device.walks) == set(spots) and device.hoes == 2 and len(main.place_memory.red) == 3
        device.walks = []
        assert main.build() == 0
        assert len(device.walks) == 3 and not set(main.build_spots(FIELD_SIZE)) - set(main.place_memory.red)
        for _ in range(3):
            main.build()
        device.walks = []
        assert main.build() == 0 and not device.walks and not main.place_memory.red

    def test_lost_tap_on_red(self, clock, tmp_path, layout, monkeypatch):
        # the ghost is red on free ground too and the first tap goes lost: that spot is given up, no other
        device = SimHome(clock, layout['expansion'], red=None, idle=1)
        monkeypatch.setattr(scene, 'PlaceMemory', lambda config: PlaceMemory('alas', folder=str(tmp_path)))
        main = home(device, None, expanded=layout['expansion'] == 2, plots=2)
        main.build_buildings = lambda: 0
        assert main.build() == 2
        assert main.captures[:2] == ['field_refused_on_red', 'field_made_on_red']

    def test_always_red(self, clock, tmp_path, layout, monkeypatch):
        # should the ghost of 良田 be red on free ground too, the fields are made all the same
        device = SimHome(clock, layout['expansion'], taken=[], red=None)
        monkeypatch.setattr(scene, 'PlaceMemory', lambda config: PlaceMemory('alas', folder=str(tmp_path)))
        main = home(device, None, expanded=layout['expansion'] == 2, plots=2)
        main.build_buildings = lambda: 0
        assert main.build() == 2 and main.captures[0] == 'field_made_on_red'

    def test_known_trees_and_fields(self, clock, tmp_path, layout, monkeypatch):
        # no walk to a spot a fruit tree or a known 良田 stands on
        memory = PlaceMemory('alas', folder=str(tmp_path))
        main = home(SimHome(clock, layout['expansion']), memory, expanded=layout['expansion'] == 2)
        spots = main.build_spots(FIELD_SIZE)
        tree, field = spots[0], spots[5]
        main.home_plan = lambda: ([(tree[0] + 0.6, tree[1])], [(field[0], field[1] - 0.6)])
        assert main.build_spots(FIELD_SIZE) == [s for s in spots if s not in (tree, field)]

    @pytest.mark.parametrize('crafted', [None, 2004, 5001])
    def test_no_ground(self, clock, tmp_path, layout, monkeypatch, crafted):
        # every spot is known full: the player is told once a day, without a trip. A small building waits or a large
        # one is still on the bench, whose spots are others than those of the fields
        device = SimHome(clock, layout['expansion'])
        monkeypatch.setattr(scene, 'PlaceMemory', lambda config: PlaceMemory('alas', folder=str(tmp_path)))
        warnings = []
        monkeypatch.setattr(scene.logger, 'warning', warnings.append)
        main = home(device, None, expanded=layout['expansion'] == 2, plots=2)
        self.few_spots(main, tmp_path, crafted=crafted, keep=0)
        assert [main.build() for _ in range(3)] == [0, 0, 0] and not device.walks
        # the building is not held back until tomorrow
        assert crafted != 5001 or not main.place_memory.searched
        assert len(warnings) == 1 and 'No free ground in the home for 2 more fields' in warnings[0]

    def test_one_tap_lost(self, clock, tmp_path, layout, monkeypatch):
        # one tap on the card and one on the hoe go lost: the fields are made all the same
        device = SimHome(clock, layout['expansion'], taken=layout['taken'], idle=1, missed_cards=1)
        device.fields = [44, 18]
        monkeypatch.setattr(scene, 'PlaceMemory', lambda config: PlaceMemory('alas', folder=str(tmp_path)))
        main = home(device, None, expanded=layout['expansion'] == 2, plots=2)
        assert main.build() == 2
        assert device.fields == [44, 20]
        assert not main.place_memory.searched

    def test_level_up(self, clock, tmp_path, layout, monkeypatch):
        # between the level up and the next receipt the hub counts fields the level known does not allow
        device = SimHome(clock, layout['expansion'], taken=layout['taken'])
        main = home(device, PlaceMemory('alas', folder=str(tmp_path)), level=66, plots=2)
        main.home_level_up = True
        assert main.build() == 0 and not device.walks
        before = main.config.HomePlots.Total
        main.record_places()
        assert main.config.HomePlots.Total == before
        monkeypatch.setattr(OCR_HOME_LEVEL, 'ocr_single_line', lambda _: 67)
        main.record_home_level()
        assert (main.config.HomePlots.Value, main.config.HomePlots.Total) == (92, 94)
        assert not main.home_level_up


def test_capture_shows_the_ground_only():
    main = Home(Config('template'), device=SimDevice(None))
    kept = []
    main.bug_capture = lambda name, image: kept.append(image)
    screen = np.full((720, 1280, 3), 90, dtype=np.uint8)
    for _ in range(2):
        main.field_ground_capture(screen, 'field_made_on_free')
    x1, y1, x2, y2 = scene.FIELD_GHOST
    assert len(kept) == 1 and (kept[0][y1:y2, x1:x2] == 90).all()
    assert (kept[0] > 0).sum() == (x2 - x1) * (y2 - y1) * 3


# Like the homestead of this account in December 2026: the owner's mines, pots and fields all round the spawn in both
# areas, APC's buildings of the first round north-east; free ground only at the far, expanded ends
LAYOUT_DENSE = dict(expansion=2, taken=[(-64, -44, -30, -5), (-64, 5, -24, 30), (-24, 20, -12, 44)])
# Built on at both ends of the north area, the south one full: free ground in the middle of the north area only
LAYOUT_RING = dict(expansion=2, taken=[(-64, -44, -5, -5), (-64, 5, -40, 44), (-22, 5, -5, 44)])


def measure(layout, placements, new):
    """
    Place `placements` buildings of 3x3, one a run, the memory kept between the runs, on a geometric homestead.

    Args:
        new (bool): The search of place_search() from the last placement, else the plain walk order from the spawn

    Returns:
        list[int]: Spots tried for each placement
    """
    areas = place_areas(layout['expansion'])
    taken = [tuple(r) for r in layout['taken']]
    memory = PlaceMemory(Config('template', task='Home'))
    size = (3, 3)

    def fits(spot):
        x, z = spot
        rect = (x - 1.5, z - 1.5, x + 1.5, z + 1.5)
        return any(area_holds(a, spot, size) for a in areas) and not any(overlap(rect, r) for r in taken)

    tried = []
    for _ in range(placements):
        count = 0
        start = memory.last if new and memory.last else SCENE_SPAWN
        spots = [s for s in place_order(place_spots(areas, size), start) if not memory.is_full(s, size)]
        search = place_search(spots, areas, memory, size) if new else iter(spots)
        for spot in search:
            count += 1
            if fits(spot):
                x, z = spot
                taken.append((x - 1.5, z - 1.5, x + 1.5, z + 1.5))
                if new:
                    memory.place(spot, size)
                else:
                    memory.taken(spot)
                break
            memory.mark(spot, size)
        tried.append(count)
    return tried


class TestSearchSpeed:
    @pytest.mark.parametrize('layout', [LAYOUT_SMALL, LAYOUT_LARGE, LAYOUT_DENSE, LAYOUT_RING],
                             ids=['small', 'large', 'dense', 'ring'])
    def test_fewer_spots(self, layout):
        old = measure(layout, 6, new=False)
        new = measure(layout, 6, new=True)
        print(f'spots tried per placement: before {old} = {sum(old)}, after {new} = {sum(new)}')
        # every building is placed both ways
        assert all(n > 0 for n in old + new)
        assert sum(new) <= sum(old)
        # after the first, the next one goes beside the last
        assert all(n <= 2 for n in new[1:])

    def test_dense(self):
        # the first placement on a homestead full round the spawn: far fewer spots than the plain walk order
        old = measure(LAYOUT_DENSE, 1, new=False)
        new = measure(LAYOUT_DENSE, 1, new=True)
        assert new[0] * 2 < old[0]
        assert new[0] <= 2 * PLACE_RUN + 2


@pytest.mark.parametrize('name', ['dense', 'ring'])
def test_red_ground_search(name, clock, tmp_path, monkeypatch):
    # red spots set aside count for PLACE_RUN too: 46 walks on the dense homestead without, a run has time for about 4
    layout = {'dense': LAYOUT_DENSE, 'ring': LAYOUT_RING}[name]
    device = SimHome(clock, layout['expansion'], taken=layout['taken'], red=True)
    device.fields = [44, 18]
    monkeypatch.setattr(scene, 'PlaceMemory', lambda config: PlaceMemory('alas', folder=str(tmp_path)))
    main = home(device, None, plots=2)
    main.build_buildings = lambda: 0
    assert main.build() == 2
    assert name == 'ring' or len(device.walks) <= 10
