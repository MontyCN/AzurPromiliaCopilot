"""
Where the homestead puts what APC builds, on any homestead: spots over the buildable areas of the game data, the
nearest to the spawn first, each tried with the ghost of the game; the spots found full are remembered per config.

- The areas (可建造区域, HomeBlock of plane 701001, block_type 0): per group the area of the highest expansion level
  the homestead has. 1号建筑区 and 2号建筑区 (40x25 m south and north of the path east of the spawn) become their
  2阶扩建 (59x39 m) at 家园扩建等级 2, after 家园扩建·一.
- The spots: each area cut evenly into cells of about PLACE_PITCH metres, which hold the largest footprint APC places
  (夏露露风宿舍 7x7, 锻造铺 6x8); a footprint that fits a quarter of a cell (a field 2x2, most buildings 2x4) is tried
  at the quarters, so small buildings stand side by side. Ordered by the walk from the spawn on the walk grid.
- The test: the ghost of a building lights ✓ where it fits (BUILD_CONFIRM), the status line reads 建筑重合 /
  离开建设区域 / 超出放置区域 where it does not; the ghost of a field lights the hoe (FIELD_HOE_ON).
- The memory, config/<config>.home_place.json: the spots found full with the smallest footprint that did not fit
  there, skipped by later runs for that footprint and larger ones. It is forgotten when ground may have come free (a
  field removed by hand, an expansion). A run looks for some minutes only, the next one goes on with the spots not
  tried yet.
"""
import numpy as np

from alasio.logger import logger

from module.config.config_file import ConfigFile
from tasks.home.keywords import HomeBlock, HomeBuilding, HomeLevel
from tasks.map.route.planner import walk_costs


def home_areas():
    """
    Returns:
        list[HomeBlock]: The building areas of the homestead (block_type 0), the ranch and the strolling areas left out
    """
    return [b for b in HomeBlock.instances.values() if b.block_type == 0 and b.start and b.end]


def building_size(building):
    """
    Args:
        building (int): HomeBuilding id

    Returns:
        tuple[int, int] | None: Its footprint on the grid (home_object.homeItemSize), None if unknown
    """
    building = HomeBuilding.find_or_none(building)
    return tuple(building.size) if building is not None and building.size else None


# A field, 旱田 2016 and 良田 2033
FIELD_SIZE = (2, 2)
# The largest footprint APC places, 夏露露风宿舍
LARGEST = (7, 7)
PLACE_PITCH = 8
# Full spots in a row in one area after which its search goes on from its far side, then in the next area: the ground
# by the spawn and the paths is built on first, the free ground is further on (measured in tests/home/test_place.py)
PLACE_RUN = 4


def footprint(size):
    """
    Returns:
        tuple[int, int]: (short side, long side), a building may stand turned on the grid
    """
    return tuple(sorted(int(v) for v in size))


def footprint_low(sizes):
    """
    Returns:
        tuple[int, int]: The sides no footprint of `sizes` is smaller than, a spot full for it is full for each
    """
    sizes = [footprint(s) for s in sizes]
    return min(s[0] for s in sizes), min(s[1] for s in sizes)


def footprint_high(sizes):
    """
    Returns:
        tuple[int, int]: The sides no footprint of `sizes` is larger than, a spot where one did not fit is full for it
    """
    sizes = [footprint(s) for s in sizes]
    return max(s[0] for s in sizes), max(s[1] for s in sizes)


def place_areas(expansion, areas=None):
    """
    Args:
        expansion (int): 家园扩建等级 of the homestead, 1 before 家园扩建·一 (HomeBlock.unlock 11009|2 opens level 2)
        areas (list[HomeBlock]): Default the building areas of the data

    Returns:
        list[HomeBlock]: Per group the area of the highest level opened, by group
    """
    out = {}
    for area in home_areas() if areas is None else areas:
        if area.level > expansion:
            continue
        if area.group not in out or area.level > out[area.group].level:
            out[area.group] = area
    return [out[group] for group in sorted(out)]


def place_cells(area, pitch=PLACE_PITCH):
    """
    Returns:
        list[tuple[float, float, float, float]]: (x1, z1, x2, z2) of the cells, the area cut evenly into cells of at
            least `pitch` metres
    """
    (ax1, az1), (ax2, az2) = area.start, area.end
    x1, x2 = sorted((ax1, ax2))
    z1, z2 = sorted((az1, az2))
    nx = max(int((x2 - x1) // pitch), 1)
    nz = max(int((z2 - z1) // pitch), 1)
    wx, wz = (x2 - x1) / nx, (z2 - z1) / nz
    return [(x1 + wx * i, z1 + wz * j, x1 + wx * (i + 1), z1 + wz * (j + 1)) for i in range(nx) for j in range(nz)]


def place_spots(areas, size, pitch=PLACE_PITCH):
    """
    Args:
        areas (list[HomeBlock]):
        size (tuple[int, int]): Footprint to place
        pitch (int):

    Returns:
        list[tuple[float, float]]: Where to try it: the middle of each cell, or of each quarter of a cell if it fits a
            quarter; the spots where it would stick out of the area are left out
    """
    short, long = footprint(size)
    out = []
    for area in areas:
        for x1, z1, x2, z2 in place_cells(area, pitch):
            wx, wz = x2 - x1, z2 - z1
            if long <= min(wx, wz) / 2:
                parts = [(x1 + wx * (i + .5) / 2, z1 + wz * (j + .5) / 2) for i in range(2) for j in range(2)]
            else:
                parts = [((x1 + x2) / 2, (z1 + z2) / 2)]
            out += [(round(x, 1), round(z, 1)) for x, z in parts if area_holds(area, (x, z), (short, long))]
    return out


def area_holds(area, spot, size):
    """
    Returns:
        bool: If a footprint centred on the spot stays in the area, either way round
    """
    (ax1, az1), (ax2, az2) = area.start, area.end
    x1, x2 = sorted((ax1, ax2))
    z1, z2 = sorted((az1, az2))
    half = max(size) / 2
    return x1 + half <= spot[0] <= x2 - half and z1 + half <= spot[1] <= z2 - half


def place_order(spots, start, walk=None):
    """
    Args:
        spots (list[tuple[float, float]]):
        start (tuple[float, float]): Where the walks start, the spawn of the scene
        walk (WalkGrid): Walk grid of the plane, None for straight lines

    Returns:
        list[tuple[float, float]]: The spots, the shortest walk from `start` first
    """
    if not spots:
        return []
    costs = walk_costs(walk, [start] * len(spots), spots)
    return [spots[i] for i in np.argsort(costs, kind='stable')]


def near(spot, spots, radius=1.0):
    """
    Returns:
        bool: If a spot is within `radius` metres of one of `spots` (the walks stop ~0.5 m off, a field is 2 m wide)
    """
    return any(abs(spot[0] - x) <= radius and abs(spot[1] - z) <= radius for x, z in spots)


def spot_area(spot, areas):
    """
    Returns:
        int: Id of the area that holds the spot, 0 if none
    """
    for area in areas:
        if area_holds(area, spot, (0, 0)):
            return area.id
    return 0


def place_search(spots, areas, memory, size):
    """
    The spots of a search, those remembered full for `size` left out, in rounds over the areas: in each, from its near
    end until PLACE_RUN full spots in a row, then from its far end the same (the ground by the spawn and the paths is
    built on first, the free ground is further on), then the next area; the next round goes on inwards from both
    ends. The caller tells how a spot went through the memory before asking for the next one: full (mark, taken,
    set_aside) or placed (place), a placement starts the count again.

    Args:
        spots (list[tuple[float, float]]): In the order to try them, the area of the first one first
        areas (list[HomeBlock]):
        memory (PlaceMemory):
        size (tuple[int, int]): Footprint the spots are skipped for

    Yields:
        tuple[float, float]:
    """
    queues = {}
    for spot in spots:
        queues.setdefault(spot_area(spot, areas), []).append(spot)

    def side(queue, near):
        run = 0
        while queue and run < PLACE_RUN:
            spot = queue.pop(0 if near else -1)
            if memory.is_full(spot, size):
                continue
            yield spot
            if memory.last == (float(spot[0]), float(spot[1])):
                run = 0
            elif memory.is_full(spot, size) or spot in memory.red:
                run += 1

    while any(queues.values()):
        for area, queue in queues.items():
            yield from side(queue, near=True)
            if queue:
                logger.info(f'{PLACE_RUN} full spots in a row in area {area}, on from its far side')
            yield from side(queue, near=False)


def spot_key(spot):
    return f'{spot[0]:g},{spot[1]:g}'


class PlaceMemory:
    """
    What the placements of a config found, config/<config>.home_place.json:

        {"version": 1,
         "fields": [fields the home level allows, 家园扩建等级, fields made],
         "full": {"-59.8,-9.9": [[2, 2]], ...},     # spot -> footprints (short, long) that did not fit there
         "red": [[-15.5, 17.2]],                   # left out for red ground without a tap, see set_aside()
         "told": "2026-12-23",                      # the game day the player was told that no ground is free
         "searched": ["2026-12-23", 94, 2, 92, 0], # the game day a search ended without a find: that day, `fields`
                                                    # and `waiting` of then
         "placed": [[-26.1, 19.6, 3], ...],         # what APC put down: x, z, the short side of its footprint
         "last": [-26.1, 19.6],                     # the spot that took the last one, the next search starts there
         "waiting": 2,                              # buildings crafted at the 工作台 still to place
         "crafted": [8001, 13010],                  # HomeBuilding ids of them, for their footprints
         "ready": 1764756000,                       # when the 工作台 is done with them, epoch seconds
         "misses": 0}                               # runs that found the 快捷栏 empty while some still waited
    """

    def __init__(self, config, folder=None):
        """
        Args:
            config (Config | str):
            folder (str): Where the configs are, see ConfigFile; the template config keeps nothing
        """
        self.file = ConfigFile(config, 'home_place', folder=folder)
        self.saved = folder is not None or not getattr(config, 'is_template_config', False)
        data = self.file.load() if self.saved and self.file.exists() else {}
        self.key = data.get('fields')
        if self.key is None and data.get('key'):
            # until 0.4.17: home level, 家园扩建等级, 未开垦 of the hub
            home_level, expansion, plots = data['key']
            level = HomeLevel.find_or_none(f'HomeLevel_{home_level}')
            self.key = [level.plots, expansion, level.plots - plots] if level is not None else None
        self.full = {k: [tuple(f) for f in v] for k, v in data.get('full', {}).items()}
        self.red = [tuple(s) for s in data.get('red', [])]
        self.told = data.get('told')
        self.searched = data.get('searched')
        self.placed = [tuple(p) for p in data.get('placed', [])]
        self.last = tuple(data['last']) if data.get('last') else None
        self.waiting = int(data.get('waiting', 0))
        self.crafted = [int(b) for b in data.get('crafted', [])]
        self.ready = float(data.get('ready', 0))
        self.misses = int(data.get('misses', 0))

    def check(self, key):
        """
        Forget the full spots if ground may have come free: another 家园扩建等级, or fields that are gone. More fields
        allowed free no ground: what stands on a spot still stands there, a spot no walk reached is still out of reach
        (live 12-23: home level 67 had the 224 spots walked to again).

        Args:
            key (list): [fields the home level allows, 家园扩建等级, fields made]
        """
        key = list(key)
        if self.key == key:
            return
        if self.key and key[1] == self.key[1] and key[2] >= self.key[2]:
            self.key = key
            return
        if self.full:
            logger.info(f'Fields {key}, not {self.key}: forget {len(self.full)} full spots')
        self.full = {}
        self.red = []
        # what APC put down is kept (a player may move it, then a spot is skipped that is free): the totems are found
        # and upgraded from these spots (12-21: the spots of the 12-17 totems were lost with a new home level)
        self.key = key

    def is_full(self, spot, size):
        """
        Returns:
            bool: If a footprint as small as `size` or smaller did not fit at the spot
        """
        short, long = footprint(size)
        if any(a <= short and b <= long for a, b in self.full.get(spot_key(spot), ())):
            return True
        # on what APC put down: squares of the short sides, they overlap whichever way round both stand
        return any(abs(spot[0] - x) < (side + short) / 2 and abs(spot[1] - z) < (side + short) / 2
                   for x, z, side in self.placed)

    def mark(self, spot, size):
        """
        The footprint `size` did not fit at the spot, nor will any larger one.
        """
        size = footprint(size)
        if self.is_full(spot, size):
            return
        key = spot_key(spot)
        kept = [f for f in self.full.get(key, ()) if not (size[0] <= f[0] and size[1] <= f[1])]
        self.full[key] = kept + [size]

    def taken(self, spot):
        """
        Something stands on the spot, nothing fits there any more.
        """
        self.mark(spot, FIELD_SIZE)
        self.red = [red for red in self.red if red != (float(spot[0]), float(spot[1]))]

    def set_aside(self, spot):
        """
        The ground of the spot is red, no tap was made there: it is looked at again once no other spot is left, and
        is taken the second time.
        """
        spot = (float(spot[0]), float(spot[1]))
        if spot in self.red:
            self.taken(spot)
        else:
            self.red.append(spot)

    def place(self, spot, size):
        """
        APC put a footprint of `size` down on the spot: the spots it covers are full, the next search starts here.
        """
        self.taken(spot)
        self.placed.append((float(spot[0]), float(spot[1]), min(footprint(size))))
        self.last = (float(spot[0]), float(spot[1]))

    def sizes(self):
        """
        Returns:
            list[tuple[int, int]]: Footprints of the buildings waiting, the largest of a dorm if unknown
        """
        sizes = [size for size in map(building_size, self.crafted) if size]
        return sizes or [LARGEST]

    def save(self, key=None):
        """
        Args:
            key (list): The counts of the next run when nothing else changes, see check()
        """
        if key is not None:
            self.key = list(key)
        if self.waiting <= 0:
            self.waiting, self.crafted, self.ready, self.misses = 0, [], 0, 0
        if not self.saved:
            return
        self.file.save({
            'fields': self.key,
            'full': {k: [list(f) for f in v] for k, v in self.full.items()},
            'red': [list(s) for s in self.red],
            'told': self.told,
            'searched': self.searched,
            'placed': [list(p) for p in self.placed],
            'last': list(self.last) if self.last else None,
            'waiting': self.waiting,
            'crafted': self.crafted,
            'ready': int(self.ready),
            'misses': self.misses,
        })
