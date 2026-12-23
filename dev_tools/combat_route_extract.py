"""
Extract the ways between the places of a dungeon fought by hand into `assets/combat/route/<scene>.npz`, with
`assets/combat/route/index.json`: dungeon id -> scene.

A stage of 危机讨伐 has up to four places (前往调查, a wave at each). Their positions are the objects of its scene with
`autoBattleIndex` (`worldmap_<scene>`), the way is the shortest one on the navigation mesh of the scene's art. No table
links a dungeon to its scene: it is the only one with the same enemies, as many of each, and the same waves
(`dungeon.enemy`, `dungeon.difficultIndex`; one scene for each of the 46 stages, client 1.0.1).

Two ways leave the mesh (a root as a bridge in 620, stairs in 637). Theirs is searched on the colliders of the scene,
what the body stands on and runs into. Both then lead past the wall that opens after the wave before (spawner 25052),
which the search does not know of.

A file has for every way k (from place k to place k + 1, k = 0 the way to the first one):
- `dist<k>`: uint16, metres of the way left to the place, in 0.1 m; 65535 where there is no way
- `height<k>`: int16, height of the ground there above `origin`, in cm
and `origin` (x, y, z of the corner of cell 0, 0; row = z, column = x), `cell` (metres), `places` (n, 3), `known` (n,):
if there is a way from the place before, and with colliders `fall`: the cells beside the ground she falls from. The game
puts her back near the start of the stage then, so every way has the ground from the first place on.

Run (needs the client's resources, the decoded tables, and for the colliders UnityPy, see docs/DATA.md; the environment
of AzurPromiliaData with PYTHONPATH=<site-packages of APC> has all):
    python -m dev_tools.combat_route_extract --data /path/AzurPromiliaData --tables <tables> \
        --index <index.sqlite3> --res <.res> [--apk base.apk] [--check]
"""
import argparse
import heapq
import io
import json
import math
import re
import sys
import zipfile
from collections import Counter, defaultdict
from functools import partial
from pathlib import Path

import numpy as np

OUT = Path('assets/combat/route')
CELL = 0.5
# Metres kept round the places, metres of a way kept past its start
MARGIN = 40
BEYOND = 40
# Metres round two places the colliders are read in
COLLIDER_MARGIN = np.array([25., 20., 25.])
# Two grounds of a cell this far apart are two layers
LAYER = 0.5
# What the character gets over between two pieces of the mesh: metres of a gap, up, down
JUMP, UP, DOWN = 2.5, 1.5, 6.
# Metres up from a cell to the next: on the mesh, and what is not jumped on the colliders. 12-23, 620: she ran against a
# step of 0.7 m and did not get up
STEP = 0.6
STEP_WALKED = 0.4
# How much dearer a cell is that has a wall or an edge within 1, 2, 3 ... cells. Where she is is known to a few metres
# only: 12-23 the shortest way in 620 went through a slot of 1.5 m between a boulder and a crevice, she fell into it.
# Beside it was a slope of 5 m
NARROW = [3., 2.4, 1.9, 1.5, 1.2]
# The same for a drop, up to 7 m: on the run her place is known to 5 m. No surface from DROP metres below the ground
# beside it on. A cell of it costs less than WALL_FURTHER of tasks/combat/stage_route.py
EDGE = [4., 4., 3.7, 3.4, 3.1, 2.8, 2.5, 2.2, 2., 1.8, 1.6, 1.4, 1.3, 1.2]
DROP = 4.
# Colliders: degrees from which a face is a wall, metres above the ground the body takes, the headroom
STEEP = 52
BODY = (0.75, 1.75)
HEADROOM = (0.6, 1.8)
# Corners and faces of a box collider
BOX = np.array([[x, y, z] for x in (-.5, .5) for y in (-.5, .5) for z in (-.5, .5)])
BOX_FACES = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1], [2, 3, 7], [2, 7, 6],
                      [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]])
# Spawners: the place to investigate, a group of enemies
SPAWNER_PLACE = 6021401
SPAWNER_ENEMY = 99016
NO_WAY = 65535


class Tables:
    def __init__(self, folder):
        self.folder = Path(folder)

    def rows(self, name):
        return json.loads((self.folder / f'{name}.json').read_text(encoding='utf-8'))['rows']


def scene_objects(tables):
    """
    Returns:
        dict: scene id -> objects, of the scenes with an order for auto battle
    """
    out = {}
    for file in sorted(tables.folder.glob('worldmap_*.json')):
        match = re.fullmatch(r'worldmap_(\d+)', file.stem)
        if match:
            rows = tables.rows(file.stem)
            if any('autoBattleIndex#' in str(r['expandParams']) for r in rows):
                out[int(match[1])] = rows
    return out


def match_scenes(tables, scenes):
    """
    Returns:
        dict: dungeon id -> scene id, for the stages of 危机讨伐
    """
    pack = {r['id']: r['enemyId'] for r in tables.rows('enemy_pack')}
    groups = {r['id']: r['enemyList'] for r in tables.rows('world_enemy_group')}
    dungeons = {r['id']: r for r in tables.rows('dungeon')}
    have = {}
    for scene, rows in scenes.items():
        enemies, waves = Counter(), set()
        for r in rows:
            if r['spawnerId'] == SPAWNER_ENEMY and r['expandId'] in groups:
                waves.add(r['id'])
                enemies.update(pack.get(int(e), int(e)) for e in str(groups[r['expandId']]).split('|') if e)
        have[scene] = enemies, waves
    out = {}
    for stage in tables.rows('dungeon_crisiscrusade'):
        dungeon = dungeons[stage['dungeonId']]
        want = Counter()
        for part in dungeon['enemy'].split('|'):
            enemy, _, count = part.partition('#')
            want[int(enemy)] += int(count or 1)
        waves = {int(p.split('#')[0]) for p in dungeon['difficultIndex'].split('|') if p}
        found = [s for s, (enemies, ids) in have.items() if enemies == want and waves <= ids]
        if len(found) != 1:
            raise ValueError(f'Dungeon {dungeon["id"]}: scenes {found}')
        out[dungeon['id']] = found[0]
    return out


def scene_places(rows):
    """
    Returns:
        list[tuple]: x, y, z of the places to investigate, in their order
    """
    places = []
    for r in rows:
        index = re.search(r'autoBattleIndex#(\d+)', str(r['expandParams']))
        if index and r['spawnerId'] == SPAWNER_PLACE:
            places.append((int(index[1]), tuple(float(v) for v in r['position'].split('|'))))
    return [p for _, p in sorted(places)]


def load_mesh(args, art):
    sys.path.insert(0, args.data)
    from promilia_data import navmesh
    from promilia_data.inventory import indexed_bundles
    from promilia_data.source import ResourceSource
    paths = json.loads((Path(args.tables).parent / 'asset-paths.json').read_text(encoding='utf-8'))
    prefix = f'{navmesh.NAV_PREFIX}{art}/'
    files = {r['path'][len(prefix):]: r['bundle_id'] for r in paths[navmesh.NAV_PACKAGE].values()
             if (r.get('path') or '').startswith(prefix)}
    specs = {s['bundle_id']: s for s in indexed_bundles(Path(args.index), navmesh.NAV_PACKAGE, set(files.values()))}
    source = ResourceSource(apk=Path(args.apk) if args.apk else None, res=Path(args.res))

    def read(name):
        return source.bundle(navmesh.NAV_PACKAGE, specs[files[name]], max_bytes=256 * 1024 * 1024)[0]

    graph = navmesh.read_settings(read('graph_settings.bytes'))['graphs'][navmesh.MAIN_GRAPH]
    mesh = navmesh.decode_graph(graph, read('graph0_tile_offset.bytes'), read('graph0_tile.bytes'))
    return np.asarray(mesh['vertices'], np.float64).reshape(-1, 3), np.asarray(mesh['triangles']).reshape(-1, 3)


def load_colliders(args, art, low, high):
    """
    Returns:
        np.ndarray: (n, 3, 3) triangles of the colliders in the box, metres. Capsules count as boxes
    """
    from promilia_data import colliders
    from promilia_data.inventory import indexed_bundles
    from promilia_data.source import ResourceSource
    paths = json.loads((Path(args.tables).parent / 'asset-paths.json').read_text(encoding='utf-8'))['default_package']
    by_path = {r['path']: r for r in paths.values() if r.get('path')}
    source = ResourceSource(apk=Path(args.apk) if args.apk else None, res=Path(args.res))
    config = colliders.read_config(source, Path(args.index), paths, art)
    infos = []
    for info in config['colliders']:
        lods = info.get('lodMeshes') or []
        name = config['meshes'][lods[0]] if lods else None
        if info['attribBits'] & colliders.TRIGGER_BIT or info['colliderType'] == 2 and name is None:
            continue
        position = info['position']
        if name and colliders.is_terrain(name) or all(
                low[k] - MARGIN < position[axis] < high[k] + MARGIN for k, axis in ((0, 'x'), (2, 'z'))):
            infos.append((info, name if info['colliderType'] == 2 else None))
    names = {name for _, name in infos if name}
    wanted = {by_path[f'Assets/ResourcesAssets/{n}']['bundle_id'] for n in names
              if f'Assets/ResourcesAssets/{n}' in by_path}
    specs = {s['bundle_id']: s for s in indexed_bundles(Path(args.index), 'default_package', wanted)}
    meshes = {name: colliders.read_mesh(source, specs, by_path, name) for name in sorted(names)}
    out = []
    for info, name in infos:
        centre = [info['center'][a] for a in 'xyz']
        if name:
            if not meshes[name]:
                continue
            vertices = np.array(meshes[name]['vertices']).reshape(-1, 3)
            faces = np.array(meshes[name]['triangles']).reshape(-1, 3)
        elif info['colliderType'] == 0:
            vertices, faces = BOX * [info['size'][a] for a in 'xyz'] + centre, BOX_FACES
        else:
            width = 2 * info['radius']
            vertices, faces = BOX * [width, max(info['height'], width), width] + centre, BOX_FACES
        matrix = np.array(colliders.world_matrix(info))
        world = vertices @ matrix[:, :3].T + matrix[:, 3]
        if (world.max(axis=0) >= low).all() and (world.min(axis=0) <= high).all():
            out.append(world[faces])
    return np.concatenate(out)


def collider_ground(triangles, origin, shape):
    """
    Returns:
        dict: (row, column) -> heights a body can stand at, as raster()
        set: (column, height, row) of the walls, a height is 0.25 m from `origin`
        dict: (row, column) -> heights of all that is not a wall
    """
    normal = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    flat = np.abs(normal[:, 1]) / (np.linalg.norm(normal, axis=1) + 1e-12)
    vertices, faces = triangles.reshape(-1, 3), np.arange(triangles.shape[0] * 3).reshape(-1, 3)
    steep = math.cos(math.radians(STEEP))
    floors = raster(vertices, faces[flat > steep], origin, shape)
    covers = raster(vertices, faces[flat > 0.05], origin, shape)
    # Walls: points on them every 0.2 m, in cells of 0.25 m height
    walls = set()
    for a, b, c in triangles[flat <= steep]:
        n = min(max(int(max(np.linalg.norm(b - a), np.linalg.norm(c - a), np.linalg.norm(c - b)) / 0.2), 1), 400)
        u, v = np.meshgrid(np.arange(n + 1) / n, np.arange(n + 1) / n)
        inside = u + v <= 1.0001
        points = a + u[inside][:, None] * (b - a) + v[inside][:, None] * (c - a)
        cells = np.floor((points - origin) / [CELL, 0.25, CELL]).astype(int)
        inside = ((cells[:, [0, 2]] >= 0) & (cells[:, [0, 2]] < [shape[1], shape[0]])).all(axis=1)
        walls.update(map(tuple, cells[inside].tolist()))
    ground = defaultdict(list)
    for (i, j), heights in floors.items():
        for h in heights:
            low = int((h + BODY[0] - origin[1]) / 0.25)
            if any((j, y, i) in walls for y in range(low, low + int((BODY[1] - BODY[0]) / 0.25))):
                continue
            if not any(HEADROOM[0] < other - h < HEADROOM[1] for other in covers.get((i, j), ())):
                ground[i, j].append(h)
    return ground, walls, covers


def drops(reached, walls, covers, origin, shape):
    """
    Args:
        reached (iterable): (row, column, height) of the ground she gets to

    Returns:
        np.ndarray: Cells up to 2 m beside that ground she falls from
    """
    fall, landed = np.zeros(shape, bool), np.zeros(shape, bool)
    seen = {(i, j) for i, j, _ in reached}
    edge = [(i, j, h, 0) for i, j, h in reached]
    near = set()
    for i, j, h, steps in edge:
        for k, m in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
            if (k, m) in seen or (k, m, round(h)) in near or steps == 4 \
                    or not (0 <= k < shape[0] and 0 <= m < shape[1]):
                continue
            near.add((k, m, round(h)))
            low, heights = int((h + BODY[0] - origin[1]) / 0.25), covers.get((k, m), ())
            if any(-DROP <= other - h < HEADROOM[1] for other in heights):
                # An edge of the ground above it is not one of the ground that goes on there
                landed[k, m] = True
                continue
            if any((m, y, k) in walls for y in range(low, low + 4)):
                continue
            fall[k, m] = True
            edge.append((k, m, h, steps + 1))
    fall &= ~landed
    # Not a crack she steps over: only where a square of a metre is free
    wide = fall[:-1, :-1] & fall[1:, :-1] & fall[:-1, 1:] & fall[1:, 1:]
    fall[:] = False
    for di, dj in ((0, 0), (1, 0), (0, 1), (1, 1)):
        fall[di:shape[0] - 1 + di, dj:shape[1] - 1 + dj] |= wide
    return fall


def raster(vertices, triangles, origin, shape):
    """
    Returns:
        dict: (row, column) -> heights of the grounds there
    """
    height, width = shape
    ground = defaultdict(list)
    for triangle in triangles:
        a, b, c = vertices[triangle]
        low = np.floor((np.minimum(np.minimum(a, b), c) - origin) / CELL).astype(int)
        high = np.floor((np.maximum(np.maximum(a, b), c) - origin) / CELL).astype(int)
        i0, i1, j0, j1 = max(low[2], 0), min(high[2], height - 1), max(low[0], 0), min(high[0], width - 1)
        area = (b[2] - c[2]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[2] - c[2])
        if i1 < i0 or j1 < j0 or abs(area) < 1e-9:
            continue
        column, row = np.meshgrid(np.arange(j0, j1 + 1), np.arange(i0, i1 + 1))
        x, z = origin[0] + (column + 0.5) * CELL, origin[2] + (row + 0.5) * CELL
        u = ((b[2] - c[2]) * (x - c[0]) + (c[0] - b[0]) * (z - c[2])) / area
        v = ((c[2] - a[2]) * (x - c[0]) + (a[0] - c[0]) * (z - c[2])) / area
        w = 1 - u - v
        inside = (u >= -1e-6) & (v >= -1e-6) & (w >= -1e-6)
        y = u * a[1] + v * b[1] + w * c[1]
        for i, j, h in zip(row[inside].tolist(), column[inside].tolist(), y[inside].tolist()):
            layers = ground[i, j]
            if all(abs(h - other) > LAYER for other in layers):
                layers.append(h)
    return ground


def nearest(ground, origin, place, reach=8):
    i, j = int((place[2] - origin[2]) / CELL), int((place[0] - origin[0]) / CELL)
    best = min(((math.hypot(di, dj) * CELL + abs(h - place[1]), (i + di, j + dj, h))
                for di in range(-reach, reach + 1) for dj in range(-reach, reach + 1)
                for h in ground.get((i + di, j + dj), ())), default=None)
    if best is None:
        raise ValueError(f'No ground at {place}')
    return best[1]


def clearance(cells, dear):
    """
    Returns:
        np.ndarray: How much dearer each cell is, `dear` for 1, 2, 3 ... cells to the nearest of `cells`
    """
    out, near = np.ones(cells.shape), cells.copy()
    for cost in dear:
        grown = near.copy()
        grown[1:] |= near[:-1]
        grown[:-1] |= near[1:]
        near = grown.copy()
        near[:, 1:] |= grown[:, :-1]
        near[:, :-1] |= grown[:, 1:]
        out[near & (out == 1)] = cost
    return out


def ways(ground, goal, walls=None, floor=0., fall=None, covers=None, back=True):
    """
    Args:
        walls (set | None): The walls of collider_ground(), `floor` the height of their lowest cell: gaps they do not
            close are jumped. A thin wall is a gap of the mesh too, so none are jumped without them
        fall (np.ndarray | None): drops()
        covers (dict | None): All surfaces of collider_ground(), she does not pass through one
        back (bool): False for the ways from `goal` to there

    Returns:
        dict: (row, column, height) -> metres of the way from there to the goal, more beside a wall or an edge (see
            NARROW), a jump dearer than a walk
    """
    reach = 1 if walls is None else int(JUMP / CELL)
    offsets = [(di, dj, math.hypot(di, dj) * CELL) for di in range(-reach, reach + 1) for dj in range(-reach, reach + 1)
               if 0 < math.hypot(di, dj) <= max(reach, 1.5)]
    offsets.sort(key=lambda o: o[2])

    missing = np.ones((max(i for i, _ in ground) + 2 * len(NARROW), max(j for _, j in ground) + 2 * len(NARROW)), bool)
    rows, columns = np.array(list(ground)).T
    missing[rows, columns] = False
    narrow = clearance(missing, NARROW)
    if fall is not None:
        edges = np.zeros(missing.shape, bool)
        edges[:fall.shape[0], :fall.shape[1]] = fall[:missing.shape[0], :missing.shape[1]]
        narrow = np.maximum(narrow, clearance(edges, EDGE))

    def beside_wall(i, j):
        return missing[i, j] or narrow[i, j] >= NARROW[0]

    def closed(i, j, di, dj, h):
        """If a wall is between two cells, at the height of a body in a jump over `h`"""
        steps = max(abs(di), abs(dj)) * 2
        low = int((h + BODY[0] - floor) / 0.25)
        cells = {(round(i + di * k / steps), round(j + dj * k / steps)) for k in range(1, steps)}
        return any((b, y, a) in walls for a, b in cells for y in range(low, low + 4))

    def through(cell, low, high):
        """If a surface is between two heights of a cell: 12-23, 620, a way off a root went into the ground under it"""
        return any(low + HEADROOM[0] < other < high + HEADROOM[0] for other in (covers or {}).get(cell, ()))

    done, best, heap = set(), {goal: 0.}, [(0., goal)]
    while heap:
        cost, node = heapq.heappop(heap)
        if node in done:
            continue
        done.add(node)
        i, j, h = node
        for di, dj, length in offsets:
            for other in ground.get((i + di, j + dj), ()):
                # Walked from `other` to `h`: the search goes backwards
                rise = h - other if back else other - h
                if max(abs(di), abs(dj)) == 1 and (abs(rise) <= STEP if walls is None else
                                                   -STEP <= rise <= STEP_WALKED):
                    step = length * narrow[i + di, j + dj]
                elif walls is not None and -DOWN <= rise <= UP and not closed(i, j, di, dj, max(h, other)) \
                        and not through((i, j) if (rise < 0) == back else (i + di, j + dj),
                                        min(h, other), max(h, other)):
                    # A climb is dear, one step up to open ground before a row of boulders, but all that is jumped is
                    # less than WALL_NEARER of tasks/combat/stage_route.py
                    step = length + 2 + (2 * rise if rise > 0 else -rise * 0.5) + (0.5 if beside_wall(i, j) else 0)
                else:
                    continue
                key = (i + di, j + dj, other)
                if cost + step < best.get(key, math.inf):
                    best[key] = cost + step
                    heapq.heappush(heap, (cost + step, key))
    return best


def scene_route(places, vertices, triangles, colliders):
    """
    Args:
        colliders (callable): (low, high) of a box -> its triangles, for a way that leaves the mesh
    """
    points = np.array(places)
    origin = np.floor(points.min(axis=0) - MARGIN)
    top = np.ceil(points.max(axis=0) + MARGIN)
    shape = int((top[2] - origin[2]) / CELL), int((top[0] - origin[0]) / CELL)
    mesh = raster(vertices, triangles, origin, shape)
    arrays = {'origin': origin.astype(np.float32), 'cell': np.float32(CELL), 'places': points.astype(np.float32)}
    known = []
    for k, place in enumerate(places):
        ground, walls, covers = mesh, None, None
        for source in ('mesh', 'colliders'):
            if source == 'colliders':
                before = points[:k + 1]
                low, high = before.min(axis=0) - COLLIDER_MARGIN, before.max(axis=0) + COLLIDER_MARGIN
                ground, walls, covers = collider_ground(colliders(low, high), origin, shape)
            best = ways(ground, nearest(ground, origin, place), walls, origin[1], covers=covers)
            if walls:
                fall = drops(list(best), walls, covers, origin, shape)
                arrays['fall'] = arrays.get('fall', False) | fall
                best = ways(ground, nearest(ground, origin, place), walls, origin[1], fall, covers)
            begin = [best.get(nearest(ground, origin, before)) for before in places[:k]]
            start = begin[-1] if k else 0.
            if start is not None:
                break
        known.append(start is not None)
        limit = max((cost for cost in begin if cost is not None), default=0.) + BEYOND
        dist, height = np.full(shape, NO_WAY, np.uint16), np.zeros(shape, np.int16)
        # Of two grounds of a cell the one that is less of a detour on the way from the place before. 12-23, 620: the
        # ground under a root is nearer to the 3rd place, but she walks on the root
        detour = {} if not walls or start is None else ways(
            ground, nearest(ground, origin, places[k - 1]), walls, origin[1], fall, covers, back=False)
        least = np.full(shape, np.inf)
        for (i, j, h), cost in best.items():
            rank = cost + (detour.get((i, j, h), 1000.) if detour else 0.)
            if cost <= limit and rank < least[i, j]:
                least[i, j] = rank
                dist[i, j] = round(cost * 10)
                height[i, j] = round((h - origin[1]) * 100)
        if None in begin[:-1] and start is not None:
            # No way from the first places on this ground: to the place before
            missing = (dist == NO_WAY) & (arrays[f'dist{k - 1}'] < NO_WAY)
            dist[missing] = arrays[f'dist{k - 1}'][missing] + round(start * 10)
            height[missing] = arrays[f'height{k - 1}'][missing]
        arrays[f'dist{k}'], arrays[f'height{k}'] = dist, height
        length = 'none' if start is None else f'{start:.1f} m on the {source}'
        print(f'  way {k}: {length if k else "to the first place"}')
    if 'fall' in arrays:
        # Beside the ground of one way, on the ground of another: she lands there
        arrays['fall'] = arrays['fall'] & np.all([arrays[f'dist{k}'] == NO_WAY for k in range(len(places))], axis=0)
    arrays['known'] = np.array(known)
    return arrays


def npz(arrays):
    """
    Returns:
        bytes: The same for the same arrays, without the time of the run
    """
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, array in arrays.items():
            part = io.BytesIO()
            np.save(part, array)
            archive.writestr(zipfile.ZipInfo(f'{name}.npy', (1980, 1, 1, 0, 0, 0)), part.getvalue(),
                             zipfile.ZIP_DEFLATED, 9)
    return stream.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--data', required=True, help='AzurPromiliaData, for its reader of the client')
    parser.add_argument('--tables', required=True)
    parser.add_argument('--index', required=True)
    parser.add_argument('--res', required=True)
    parser.add_argument('--apk')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    tables = Tables(args.tables)
    scenes = scene_objects(tables)
    art = {r['id']: r['artScene'] for r in tables.rows('world_city')}
    index, files = {}, {}
    for dungeon, scene in sorted(match_scenes(tables, scenes).items()):
        places = scene_places(scenes[scene])
        if len(places) < 2:
            # One place: she stands in it when the fight begins
            continue
        index[str(dungeon)] = scene
        if scene not in files:
            print(f'{scene} {art[scene]}, {len(places)} places')
            colliders = partial(load_colliders, args, art[scene])
            files[scene] = npz(scene_route(places, *load_mesh(args, art[scene]), colliders))
    out = {OUT / f'{scene}.npz': data for scene, data in files.items()}
    out[OUT / 'index.json'] = (json.dumps(index, indent=0) + '\n').encode()
    changed = [path for path, data in out.items() if not path.exists() or path.read_bytes() != data]
    if args.check:
        print('changed:', [str(p) for p in changed])
        return 1 if changed else 0
    OUT.mkdir(parents=True, exist_ok=True)
    for path in changed:
        path.write_bytes(out[path])
        print(f'write {path} {len(out[path])}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
