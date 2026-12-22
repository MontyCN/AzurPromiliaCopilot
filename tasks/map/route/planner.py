"""
Routes over a plane: the targets are grouped by the nearest unlocked teleport landing, each group is ordered
(nearest neighbour, then 2-opt) and cut into legs of bounded length; every leg starts at a landing point.
Positions are world metres (x, z). The stops are plain data for the walking controller (tasks/map/control):
'via' stops are points of a detour or of the roads, the others are targets.

Where the plane has roads (tasks/map/route/roads.py, the paths the game walks its characters along), a segment
goes over them when that is cheaper than walking straight; an off-road metre costs OFFROAD road metres, so the
costs prefer targets near the roads.

    from tasks.map.route.planner import plan_route
    from tasks.map.route.target import select_targets
    plan = plan_route(select_targets(100000, categories=['chest']), teleports=unlocked)
    for leg in plan.legs:
        teleport(leg.teleport)                  # tasks/map/bigmap, arrive at leg.teleport.landing
        for stop in leg.stops:
            goto(stop.position)                  # 'via': walk through; else interact with stop.target
"""
import math
import time
from dataclasses import dataclass, field
from typing import List, Optional

import numpy as np

from alasio.logger import logger

from functools import lru_cache
from tasks.map.route.objects import plane_id
from tasks.map.route.roads import OFFROAD, RoadRoute, load_roads
from tasks.map.route.target import RouteTarget
from tasks.map.route.walk import load_walk

# Default bounds of a leg: metres walked from the landing, number of targets
MAX_LEG_LENGTH = 1000.
MAX_LEG_STOPS = 30
# Pairs farther apart than this get the straight distance times BLOCKED_FACTOR when their line is blocked,
# closer ones the cost of their line on the walk grid
LINE_PAIRS_M = 250.
BLOCKED_FACTOR = 1.6
# A pair that neither the mesh's directed graph (a drop it cannot climb back) nor the grid's connected parts join
# (joined()) costs this many times its line, each way on its own: the order goes down a drop, not up it
UNREACHABLE_FACTOR = 20.
# Targets closer than LINK_M are one cluster; a cluster farther than REMOTE_M from every landing goes whole to
# the landing nearest to it, so its long approach is walked once
LINK_M = 120.
REMOTE_M = 300.
# Past the leg bounds a new leg starts from a landing if that walk is at most this many metres longer than
# walking on: a fresh start at a known point, without walking out of a remote cluster and back again
RESTART_SLACK = 150.
# Estimates for the statistics: running speed, seconds at a target, seconds of a teleport
RUN_SPEED = 6.
TARGET_SECONDS = 5.
TELEPORT_SECONDS = 10.


@dataclass
class RouteStop:
    # (x, z) metres
    position: tuple
    # Category of the target, 'via' for a point of a detour
    kind: str
    object_id: int = 0
    item_id: int = 0
    ref: int = 0
    target: Optional[RouteTarget] = None

    @property
    def is_via(self):
        return self.kind == 'via'

    def __str__(self):
        return f'RouteStop({self.kind}, ({self.position[0]:.1f}, {self.position[1]:.1f}))'

    __repr__ = __str__


class RouteLeg:
    def __init__(self, teleport, stops=None, length=0., road=0., _targets=None, _resolver=None):
        # Teleport keyword (tasks.map.keywords.Teleport) the leg starts with
        self.teleport = teleport
        self._stops = list(stops) if stops is not None else []
        # Metres from the landing over every stop
        self.length = float(length)
        # Of these, metres on the roads
        self.road = float(road)
        self._targets = _targets
        self._resolver = _resolver

    @property
    def is_resolved(self):
        return self._resolver is None

    def resolve(self):
        if self._resolver is not None:
            resolver = self._resolver
            self._resolver = None
            resolver(self)
        return self

    @property
    def stops(self):
        if self._resolver is not None:
            self.resolve()
        return self._stops

    @stops.setter
    def stops(self, value):
        self._resolver = None
        self._stops = value

    @property
    def offroad(self):
        return self.length - self.road

    @property
    def start(self):
        return self.teleport.landing

    @property
    def targets(self):
        if self._targets is not None and self._resolver is not None:
            return list(self._targets)
        return [stop.target for stop in self._stops if stop.target is not None]

    def __str__(self):
        return f'RouteLeg({self.teleport.cn}, {len(self.targets)} targets, {self.length:.0f} m)'

    __repr__ = __str__


@dataclass
class RoutePlan:
    plane: int
    legs: List[RouteLeg]
    # Targets of another plane, or of a plane without a usable teleport
    unreachable: List[RouteTarget]
    # Planning time in seconds
    seconds: float = 0.
    # Straight target-to-target segments before detours: count, crossing water, crossing blocked cells
    segments: int = 0
    segments_water: int = 0
    segments_blocked: int = 0
    # Segments over the roads, the off-road metres at their ends, the metres of the segments walked without them
    segments_road: int = 0
    road_ends: List[float] = field(default_factory=list)
    direct: List[float] = field(default_factory=list)

    @property
    def targets(self):
        return [t for leg in self.legs for t in leg.targets]

    @property
    def length(self):
        return sum(leg.length for leg in self.legs)

    def stats(self, resolve=True):
        """
        Args:
            resolve (bool): Resolve any deferred leg detours before summarising

        Returns:
            dict: legs, targets, metres, metres per target, via points, segment shares, an estimate of the time
        """
        if resolve:
            for leg in self.legs:
                leg.resolve()
        targets = len(self.targets)
        via = sum(1 for leg in self.legs for stop in leg._stops if stop.is_via)
        eta = self.length / RUN_SPEED + targets * TARGET_SECONDS + len(self.legs) * TELEPORT_SECONDS
        return {
            'plane': self.plane, 'legs': len(self.legs), 'targets': targets, 'unreachable': len(self.unreachable),
            'teleports': len({leg.teleport.id for leg in self.legs}), 'metres': round(self.length),
            'metres_per_target': round(self.length / targets, 1) if targets else 0.,
            'longest_leg': round(max((leg.length for leg in self.legs), default=0.)), 'via': via,
            'segments': self.segments,
            'water_share': round(self.segments_water / self.segments, 3) if self.segments else 0.,
            'blocked_share': round(self.segments_blocked / self.segments, 3) if self.segments else 0.,
            'road_share': round(sum(leg.road for leg in self.legs) / max(self.length, 1e-6), 3),
            'road_segments': round(self.segments_road / max(len(self.road_ends) // 2 + len(self.direct), 1), 3),
            'road_end_m': _quantiles(self.road_ends), 'direct_m': _quantiles(self.direct),
            'leg_road_share': _quantiles([leg.road / leg.length for leg in self.legs if leg.length > 0], 3),
            'eta_minutes': round(eta / 60, 1), 'planning_seconds': round(self.seconds, 2),
        }


def _quantiles(values, digits=1):
    """Median, 90th percentile and maximum"""
    if not values:
        return None
    v = np.asarray(values)
    return [round(float(np.median(v)), digits), round(float(np.percentile(v, 90)), digits),
            round(float(v.max()), digits)]


def usable_teleports(plane, teleports):
    """Teleports in `teleports` that land on `plane` (gates have no landing)"""
    plane = plane_id(plane)
    return [t for t in teleports if t.landing and not t.is_gate and t.arrival_plane_id == plane]


def _euclid(points):
    p = np.asarray(points, dtype=np.float64)
    return np.hypot(p[:, None, 0] - p[None, :, 0], p[:, None, 1] - p[None, :, 1])


def walk_costs(walk, starts, ends):
    """
    Walking cost estimates of segments: the cost of the straight line on the walk grid, at least the straight
    distance; a blocked line costs BLOCKED_FACTOR times its length (the detour is not known yet).
    """
    a = np.asarray(starts, dtype=np.float64).reshape(-1, 2)
    b = np.asarray(ends, dtype=np.float64).reshape(-1, 2)
    straight = np.hypot(b[:, 0] - a[:, 0], b[:, 1] - a[:, 1])
    if walk is None or not len(a):
        return straight
    costs = walk.line_costs(a, b)
    return np.where(np.isinf(costs), straight * BLOCKED_FACTOR, np.maximum(costs, straight))


class _Reach:
    """joined() for many pairs at once: the mesh's components and the grid's part of each point"""

    def __init__(self, walk, points):
        self.walk = walk
        self.mesh = walk.mesh if walk is not None else None
        self.points = np.asarray(points, dtype=np.float64).reshape(-1, 2)
        self._sets = {}
        self.labels = []
        self.blocked = []
        self._index = {}
        if walk is None:
            self.labels_arr = np.empty(0, dtype=np.int64)
            return
        obstacles = walk.mesh_obstacles() if self.mesh is not None else None
        for idx, p in enumerate(self.points.tolist()):
            self._index.setdefault((p[0], p[1]), idx)
            cell = walk.cell_of(*p)
            if walk.contains(*cell):
                i, j = walk.snap(cell)
                label = int(walk.labels[j, i])
                self.labels.append(label)
                self.blocked.append(not label and obstacles is not None and bool(obstacles[j, i]))
            else:
                self.labels.append(-1)
                self.blocked.append(False)
        self.labels_arr = np.asarray(self.labels, dtype=np.int64)

    def _point_sets(self, u):
        s = self._sets.get(u)
        if s is None:
            if self.mesh is None:
                s = []
            else:
                component = self.mesh.strong()[0]
                s = sorted({int(component[t]) for t in self.mesh.candidates(self.points[u])})
            self._sets[u] = s
        return s

    def joined_pair(self, u, v):
        if self.walk is None:
            return True
        lu, lv = self.labels[u], self.labels[v]
        if lu < 0 or lv < 0 or (lu and lu == lv):
            return True
        if (not lu and self.blocked[u]) or (not lv and self.blocked[v]):
            return False
        if self.mesh is not None:
            starts, goals = self._point_sets(u), self._point_sets(v)
            if starts and goals and any(self.mesh._reachable(c)[goals].any() for c in starts):
                return True
        if lu:
            return self.walk.snap(self.walk.cell_of(*self.points[v]), part=lu) is not None
        return False

    def factors(self, i, j):
        """UNREACHABLE_FACTOR where neither the mesh's directed graph nor the grid's parts join point i to point j"""
        out = np.ones(len(i))
        if self.walk is None or not len(i):
            return out
        lu = self.labels_arr[i]
        lv = self.labels_arr[j]
        need = (lu >= 0) & (lv >= 0) & ((lu == 0) | (lu != lv))
        if not need.any():
            return out
        for n in np.flatnonzero(need).tolist():
            u, v = int(i[n]), int(j[n])
            if (not lu[n] and self.blocked[u]) or (not lv[n] and self.blocked[v]):
                out[n] = UNREACHABLE_FACTOR
                continue
            starts, goals = self._point_sets(u), self._point_sets(v)
            if starts and goals and any(self.mesh._reachable(c)[goals].any() for c in starts):
                continue
            out[n] = UNREACHABLE_FACTOR
        return out


@lru_cache(maxsize=8)
def permanent_airwall_segments(plane: int):
    """
    Cached `(S, 2, 2)` float64 array of infinite-height permanent `air_wall` boundary segments on `plane`
    (e.g. `WorldGate_200499` outer boundary & `WorldGate_200500` central crystal wall on 100000,
    `WorldGate_200135` outer boundary on 101000) so straight-line 3D aerial planning never routes across
    concave boundary bays or permanent airwall rings.
    """
    from tasks.map.keywords.classes import WorldGate

    pid = plane_id(plane)
    segs = []
    for gate in WorldGate.instances.values():
        if (
            gate.plane_id == pid
            and gate.kind == 'air_wall'
            and not gate.initially_off
            and gate.loop
            and not gate.appear
            and not gate.disappear
        ):
            loop = gate.loop
            n = len(loop)
            for idx in range(n):
                segs.append((loop[idx], loop[(idx + 1) % n]))
    if not segs:
        return np.zeros((0, 2, 2), dtype=np.float64)
    return np.asarray(segs, dtype=np.float64)


def airwall_crossing_mask(starts, ends, plane: int):
    """
    Vectorized `(N, M)` boolean mask that is True wherever segment `starts[i] -> ends[j]` strictly intersects
    any permanent `air_wall` boundary segment on `plane`.
    """
    a = np.asarray(starts, dtype=np.float64).reshape(-1, 2)
    b = np.asarray(ends, dtype=np.float64).reshape(-1, 2)
    segs = permanent_airwall_segments(plane)
    if not len(a) or not len(b) or not len(segs):
        return np.zeros((len(a), len(b)), dtype=bool)
    c = segs[:, 0, :]  # (S, 2)
    d = segs[:, 1, :]  # (S, 2)
    # Broadcast shapes: a=(N,1,1,2), b=(1,M,1,2), c=(1,1,S,2), d=(1,1,S,2)
    ax, az = a[:, None, None, 0], a[:, None, None, 1]
    bx, bz = b[None, :, None, 0], b[None, :, None, 1]
    cx, cz = c[None, None, :, 0], c[None, None, :, 1]
    dx, dz = d[None, None, :, 0], d[None, None, :, 1]
    cdx, cdz = dx - cx, dz - cz
    abx, abz = bx - ax, bz - az
    d1 = cdx * (az - cz) - cdz * (ax - cx)
    d2 = cdx * (bz - cz) - cdz * (bx - cx)
    d3 = abx * (cz - az) - abz * (cx - ax)
    d4 = abx * (dz - az) - abz * (dx - ax)
    hit = (((d1 > 0.) & (d2 < 0.)) | ((d1 < 0.) & (d2 > 0.))) & (((d3 > 0.) & (d4 < 0.)) | ((d3 < 0.) & (d4 > 0.)))
    return hit.any(axis=2)


def distance_matrix(points, walk=None, roads=None, reach=None, indices=None, plane=0):
    """
    Walking cost estimates between points, each way on its own: on the walk grid for all pairs in moderate
    groups (<= 2000 pairs) or pairs closer than LINE_PAIRS_M (with BLOCKED_FACTOR on unchecked long off-road
    pairs so >LINE_PAIRS_M cliff lines never undercut closer blocked lines, and UNREACHABLE_FACTOR where the
    mesh does not join), OFFROAD times that when the plane has roads, or over the roads where cheaper
    """
    d = _euclid(points)
    if walk is None or len(points) < 2:
        if walk is None and plane and len(points) >= 2:
            cross = airwall_crossing_mask(points, points, plane)
            if cross.any():
                d = np.where(cross, d * UNREACHABLE_FACTOR, d)
        return d
    a, b = np.triu_indices(len(points), 1)
    near = (d[a, b] <= LINE_PAIRS_M) if len(a) > 2000 else np.ones(len(a), dtype=bool)
    points = np.asarray(points, dtype=np.float64)
    if reach is None:
        reach = _Reach(walk, points)
        indices = np.arange(len(points), dtype=np.int64)
    else:
        indices = np.asarray(indices, dtype=np.int64)
    an, bn = a[near], b[near]
    if len(an):
        costs = walk_costs(walk, points[an], points[bn])
        d[an, bn] = costs * reach.factors(indices[an], indices[bn])
        d[bn, an] = costs * reach.factors(indices[bn], indices[an])
    af, bf = a[~near], b[~near]
    if len(af):
        far_c = d[af, bf] * BLOCKED_FACTOR
        d[af, bf] = far_c * reach.factors(indices[af], indices[bf])
        d[bf, af] = far_c * reach.factors(indices[bf], indices[af])
    if roads is not None:
        d = np.minimum(d * OFFROAD, roads.costs(walk, points, points))
        np.fill_diagonal(d, 0.)
    return d


def cost_matrix(starts, ends, walk=None, roads=None, reach=None, start_idx=None, end_idx=None, plane=0):
    """
    Walking cost estimates from each start to each end, as distance_matrix()

    Returns:
        np.ndarray: (len(starts), len(ends))
    """
    a = np.asarray(starts, dtype=np.float64).reshape(-1, 2)
    b = np.asarray(ends, dtype=np.float64).reshape(-1, 2)
    d = np.hypot(a[:, None, 0] - b[None, :, 0], a[:, None, 1] - b[None, :, 1])
    if walk is None or not len(a) or not len(b):
        if walk is None and plane and len(a) and len(b):
            cross = airwall_crossing_mask(a, b, plane)
            if cross.any():
                d = np.where(cross, d * UNREACHABLE_FACTOR, d)
        return d
    i, j = np.nonzero(d <= LINE_PAIRS_M)
    if len(i):
        if reach is None:
            reach = _Reach(walk, np.concatenate([a, b]))
            start_idx = np.arange(len(a), dtype=np.int64)
            end_idx = np.arange(len(b), dtype=np.int64) + len(a)
        else:
            start_idx = np.asarray(start_idx, dtype=np.int64)
            end_idx = np.asarray(end_idx, dtype=np.int64)
        d[i, j] = walk_costs(walk, a[i], b[j]) * reach.factors(start_idx[i], end_idx[j])
    if roads is not None:
        d = np.minimum(d * OFFROAD, roads.costs(walk, a, b))
    return d


def route_points(walk, roads, a, b, detours=True):
    """
    The way from a to b: over the roads when that is cheaper than walking straight (OFFROAD times the cost of
    the line on the walk grid), else the line, or the A* detour of the walk grid around lakes and cliffs.

    Returns:
        RoadRoute: Points ending at b, the metres on and off the roads
    """
    a = (float(a[0]), float(a[1]))
    b = (float(b[0]), float(b[1]))
    if roads is not None:
        road = roads.route(walk, a, b)
        if road is not None and road.cost < OFFROAD * float(walk_costs(walk, [a], [b])[0]):
            return road
    if walk is not None and detours:
        found = walk.plan(a, b)
        # No way known: no points, the leg leaves the target unresolved instead of walking the line blind
        points = found.points if found.ok else []
    else:
        points = [b]
    metres, here = 0., a
    for point in points:
        metres += math.hypot(point[0] - here[0], point[1] - here[1])
        here = point
    # A LinkPoint (navmesh.py) stays one: the walk jumps or drops there
    return RoadRoute(points=[p if isinstance(p, tuple) else tuple(p) for p in points], cost=metres, road=0.,
                     ends=(metres, 0.))


def clusters(points, link=None):
    """
    Single-linkage clusters of points closer than `link` metres.

    Returns:
        list[list[int]]: Indices of the points of each cluster
    """
    link = LINK_M if link is None else link
    n = len(points)
    parent = list(range(n))

    def root(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    if n > 1:
        a, b = np.where(np.triu(_euclid(points) <= link, 1))
        for i, j in zip(a.tolist(), b.tolist()):
            ri, rj = root(i), root(j)
            if ri != rj:
                parent[ri] = rj
    out = {}
    for k in range(n):
        out.setdefault(root(k), []).append(k)
    return list(out.values())


# Exact Held-Karp dynamic programming cap on non-start targets (`m = n - 1 <= 15` -> <= 85 ms, globally optimal)
EXACT_TOUR_TARGETS = 15
# Iterated local search double-bridge restarts for medium groups (`16 < n <= 80`)
ILS_RESTARTS = 3


def _tour_cost(d, tour):
    if len(tour) < 2:
        return 0.
    return float(d[tour[:-1], tour[1:]].sum())


def _held_karp_open(d, start=0):
    """
    Exact Held-Karp bitmask DP for an open asymmetric TSP starting at `start`.
    Provably globally optimal over all `(n - 1)!` permutations for directed cost matrix `d`.
    """
    n = len(d)
    nodes = [k for k in range(n) if k != start]
    m = len(nodes)
    if m == 0:
        return [start]
    if m == 1:
        return [start, nodes[0]]
    sub = d[np.ix_(nodes, nodes)]
    start_cost = d[start, nodes]
    full = 1 << m
    dp = np.full((full, m), np.inf, dtype=np.float64)
    parent = np.full((full, m), -1, dtype=np.int8)
    for u in range(m):
        dp[1 << u, u] = start_cost[u]
    masks_by_k = [[] for _ in range(m + 1)]
    for mask in range(1, full):
        masks_by_k[mask.bit_count()].append(mask)
    for k in range(1, m):
        masks = np.asarray(masks_by_k[k], dtype=np.int32)
        dp_k = dp[masks]
        for v in range(m):
            bit = 1 << v
            valid = (masks & bit) == 0
            if not valid.any():
                continue
            vmasks = masks[valid]
            cand = dp_k[valid] + sub[:, v][None, :]
            best_u = np.argmin(cand, axis=1)
            best_c = cand[np.arange(len(vmasks)), best_u]
            nmasks = vmasks | bit
            better = best_c < dp[nmasks, v]
            if better.any():
                idx = np.flatnonzero(better)
                dp[nmasks[idx], v] = best_c[idx]
                parent[nmasks[idx], v] = best_u[idx].astype(np.int8)
    end_u = int(np.argmin(dp[full - 1]))
    path = []
    mask = full - 1
    u = end_u
    while u >= 0:
        path.append(nodes[u])
        pu = int(parent[mask, u])
        mask ^= (1 << u)
        u = pu
    path.reverse()
    return [start] + path


def _nn_tour(d, start=0):
    n = len(d)
    left = set(range(n)) - {start}
    tour = [start]
    while left:
        here = tour[-1]
        nearest = min(left, key=lambda k: d[here, k])
        tour.append(nearest)
        left.remove(nearest)
    return np.asarray(tour, dtype=np.int64)


def _insertion_tour(d, start=0, farthest=False):
    """
    Open-path insertion heuristic (cheapest or farthest insertion): anchors the global geometry
    first so greedy nearest-neighbour traps (visiting a close outlier first) are avoided.
    """
    n = len(d)
    if n <= 2:
        return _nn_tour(d, start=start)
    left = [k for k in range(n) if k != start]
    first = max(left, key=lambda k: d[start, k]) if farthest else min(left, key=lambda k: d[start, k])
    tour = [start, first]
    left.remove(first)
    while left:
        if farthest:
            # Pick the unvisited node farthest from the current partial path
            t_arr = np.asarray(tour, dtype=np.int64)
            l_arr = np.asarray(left, dtype=np.int64)
            min_to_tour = np.minimum(d[np.ix_(t_arr, l_arr)].min(axis=0), d[np.ix_(l_arr, t_arr)].min(axis=1))
            pick = left[int(np.argmax(min_to_tour))]
            best_pos, best_delta = len(tour), d[tour[-1], pick]
            for pos in range(1, len(tour)):
                delta = d[tour[pos - 1], pick] + d[pick, tour[pos]] - d[tour[pos - 1], tour[pos]]
                if delta < best_delta:
                    best_delta, best_pos = delta, pos
            tour.insert(best_pos, pick)
            left.remove(pick)
        else:
            best_pick, best_pos, best_delta = left[0], len(tour), math.inf
            for cand in left:
                tail_delta = d[tour[-1], cand]
                if tail_delta < best_delta:
                    best_delta, best_pick, best_pos = tail_delta, cand, len(tour)
                for pos in range(1, len(tour)):
                    delta = d[tour[pos - 1], cand] + d[cand, tour[pos]] - d[tour[pos - 1], tour[pos]]
                    if delta < best_delta:
                        best_delta, best_pick, best_pos = delta, cand, pos
            tour.insert(best_pos, best_pick)
            left.remove(best_pick)
    return np.asarray(tour, dtype=np.int64)


def _refine_2opt(d, tour, passes=30, deadline=None):
    """Exact-asymmetric 2-opt segment reversal refinement until local convergence."""
    n = len(tour)
    if n < 3:
        return tour
    tour = tour.copy()
    for _ in range(passes):
        improved = False
        for i in range(1, n - 1):
            forward = np.concatenate([[0.], np.cumsum(d[tour[:-1], tour[1:]])])
            backward = np.concatenate([[0.], np.cumsum(d[tour[1:], tour[:-1]])])
            a, b = tour[i - 1], tour[i]
            j = np.arange(i + 1, n)
            c = tour[j]
            nxt = np.append(tour[i + 2:], -1)
            inside = (backward[j] - backward[i]) - (forward[j] - forward[i])
            after = np.where(nxt >= 0, d[b, np.maximum(nxt, 0)] - d[c, np.maximum(nxt, 0)], 0.)
            delta = d[a, c] - d[a, b] + inside + after
            k = int(np.argmin(delta))
            if delta[k] < -1e-9:
                tour[i:j[k] + 1] = tour[i:j[k] + 1][::-1]
                improved = True
        if not improved or (deadline is not None and time.thread_time() > deadline):
            break
    return tour


def _refine_2opt_oropt(d, tour, passes=30, deadline=None, seg_lens=(1, 2, 3)):
    """
    Joint 2-opt (segment reversal) + Or-opt (relocating blocks of length 1..3 forward or reversed)
    for open asymmetric tours. Converges 2-opt first so it is strictly monotonic against pure 2-opt,
    then breaks relocation traps (such as moving a single mis-ordered node across the path).
    """
    n = len(tour)
    if n < 3:
        return tour
    tour = _refine_2opt(d, tour, passes=passes, deadline=deadline)
    for _ in range(max(passes // 3, 4)):
        if deadline is not None and time.thread_time() > deadline:
            break
        improved = False
        for seg_len in seg_lens:
            if n <= seg_len + 1:
                continue
            i = 1
            while i <= n - seg_len:
                a = tour[i - 1]
                head = tour[i]
                tail = tour[i + seg_len - 1]
                after_seg = tour[i + seg_len] if i + seg_len < n else -1
                rem_delta = (d[a, after_seg] if after_seg >= 0 else 0.) - d[a, head] - (
                    d[tail, after_seg] if after_seg >= 0 else 0.)
                if seg_len == 1:
                    rev_pen = 0.
                elif seg_len == 2:
                    rev_pen = d[tail, head] - d[head, tail]
                else:
                    mid = tour[i + 1]
                    rev_pen = (d[tail, mid] + d[mid, head]) - (d[head, mid] + d[mid, tail])
                rest = np.concatenate([tour[:i], tour[i + seg_len:]])
                p_nodes = rest
                q_nodes = np.append(rest[1:], -1)
                old_edge = np.where(q_nodes >= 0, d[p_nodes, np.maximum(q_nodes, 0)], 0.)
                fwd_add = d[p_nodes, head] + np.where(q_nodes >= 0, d[tail, np.maximum(q_nodes, 0)], 0.) - old_edge
                if seg_len > 1:
                    rev_add = d[p_nodes, tail] + np.where(
                        q_nodes >= 0, d[head, np.maximum(q_nodes, 0)], 0.) - old_edge + rev_pen
                else:
                    rev_add = fwd_add
                fwd_add[i - 1] = np.inf
                if seg_len > 1:
                    rev_add[i - 1] = np.inf
                bf = int(np.argmin(fwd_add))
                br = int(np.argmin(rev_add)) if seg_len > 1 else bf
                if seg_len > 1 and rev_add[br] < fwd_add[bf]:
                    best_ins, best_add, use_rev = br, float(rev_add[br]), True
                else:
                    best_ins, best_add, use_rev = bf, float(fwd_add[bf]), False
                if rem_delta + best_add < -1e-9:
                    block = tour[i:i + seg_len][::-1] if use_rev else tour[i:i + seg_len]
                    tour = np.concatenate([rest[:best_ins + 1], block, rest[best_ins + 1:]])
                    improved = True
                    continue
                i += 1
        if not improved:
            break
        tour = _refine_2opt(d, tour, passes=passes, deadline=deadline)
    return tour


def _double_bridge_kick(tour, rng):
    """Non-sequential 4-opt perturbation keeping `tour[0]` fixed."""
    n = len(tour)
    if n < 9:
        return tour.copy()
    cuts = np.sort(rng.choice(np.arange(1, n - 1), size=3, replace=False))
    c1, c2, c3 = int(cuts[0]), int(cuts[1]), int(cuts[2])
    return np.concatenate([tour[:c1], tour[c3:], tour[c2:c3], tour[c1:c2]])


def order_tour(d, start=0, passes=30, deadline=None):
    """
    Open tour from `start` over every node:
    - `passes <= 0`: pure nearest neighbour baseline.
    - `n - 1 <= EXACT_TOUR_TARGETS` (<= 15 targets): exact Held-Karp bitmask DP (globally optimal over
      all `(n - 1)!` permutations, including asymmetric one-way drop/cliff costs).
    - Larger groups (`n > 16`): multi-start construction (nearest neighbour, farthest insertion,
      cheapest insertion for moderate sizes) refined by joint `2-opt + Or-opt(1, 2, 3)` and deterministic
      double-bridge Iterated Local Search (ILS) within `deadline`.

    Args:
        d (np.ndarray): (n, n) costs, d[i, j] from i to j (not symmetric: a drop is walked one way)
        start (int):
        passes (int): Max refinement passes (`0` for nearest neighbour only)
        deadline (float): time.thread_time() after which refinement / ILS stops

    Returns:
        list[int]: Node order, starting at `start`
    """
    d = np.asarray(d, dtype=np.float64)
    n = len(d)
    if n <= 1:
        return [int(start)] if n == 1 else []
    if passes <= 0:
        return [int(k) for k in _nn_tour(d, start=start)]
    if n - 1 <= EXACT_TOUR_TARGETS:
        return _held_karp_open(d, start=start)

    seeds = [_nn_tour(d, start=start)]
    if n <= 80 and (deadline is None or time.thread_time() < deadline):
        seeds.append(_insertion_tour(d, start=start, farthest=True))
    if n <= 35 and (deadline is None or time.thread_time() < deadline):
        seeds.append(_insertion_tour(d, start=start, farthest=False))

    seg_lens = (1, 2, 3) if n <= 45 else ((1, 2) if n <= 90 else (1,))
    best_tour = None
    best_cost = math.inf
    for seed in seeds:
        cand = _refine_2opt_oropt(d, seed, passes=passes, deadline=deadline, seg_lens=seg_lens)
        cost = _tour_cost(d, cand)
        if cost < best_cost:
            best_tour, best_cost = cand, cost
        if deadline is not None and time.thread_time() > deadline:
            break

    restarts = ILS_RESTARTS if n <= 45 else (2 if n <= 80 else 0)
    if restarts > 0 and best_tour is not None:
        rng = np.random.default_rng(0)
        for _ in range(restarts):
            if deadline is not None and time.thread_time() > deadline:
                break
            kicked = _double_bridge_kick(best_tour, rng)
            cand = _refine_2opt_oropt(
                d, kicked, passes=max(passes // 2, 10), deadline=deadline, seg_lens=seg_lens)
            cost = _tour_cost(d, cand)
            if cost + 1e-9 < best_cost:
                best_tour, best_cost = cand, cost

    return [int(k) for k in best_tour]


def _refine_tour_detours(d, points, walk, roads, deadline=None, rounds=2, route_cache=None):
    """
    Lazy exact-detour refinement for small exact-DP groups: `distance_matrix()` approximates blocked lines
    by `straight * BLOCKED_FACTOR`, which can underestimate steep cliff detours. Evaluate real `route_points`
    only on blocked edges of the current tour, raise their cost in `d`, and re-solve `order_tour` (up to
    `rounds` iterations), caching computed routes for `_leg()` to reuse without repeating A*.
    """
    tour = order_tour(d, start=0, deadline=deadline)
    if walk is None or len(points) < 3:
        return tour
    offroad = OFFROAD if roads is not None else 1.
    evaluated = set()
    for _ in range(rounds):
        if deadline is not None and time.thread_time() > deadline:
            break
        changed = False
        for u, v in zip(tour[:-1], tour[1:]):
            if (u, v) in evaluated:
                continue
            evaluated.add((u, v))
            a, b = points[u], points[v]
            straight = math.hypot(b[0] - a[0], b[1] - a[1])
            if straight < 1.:
                continue
            if not walk.line(a, b).is_blocked and straight <= LINE_PAIRS_M:
                continue
            key = (a, b)
            rr = route_cache.get(key) if route_cache is not None else None
            if rr is None:
                rr = route_points(walk, roads, a, b, detours=True)
                if route_cache is not None:
                    route_cache[key] = rr
            if not rr.points:
                real_cost = straight * UNREACHABLE_FACTOR * offroad
            else:
                seg_len = 0.
                cur = a
                for pt in rr.points:
                    seg_len += math.hypot(pt[0] - cur[0], pt[1] - cur[1])
                    cur = pt
                real_cost = rr.road + (seg_len - rr.road) * offroad
            if real_cost > d[u, v] + 1.:
                d[u, v] = real_cost
                changed = True
        if not changed:
            break
        tour = order_tour(d, start=0, deadline=deadline)
    return tour


def plan_route(targets, teleports, walk=None, plane=None, max_leg_length=MAX_LEG_LENGTH,
               max_leg_stops=MAX_LEG_STOPS, detours=True, time_limit=10., roads=None):
    """
    Args:
        targets (list[RouteTarget]):
        teleports: Unlocked Teleport keywords (any plane, the usable ones are picked)
        walk (WalkGrid): Walk grid of the plane, loaded if None, `False` for straight lines only
        roads (RoadNetwork): Roads of the plane, loaded if None, `False` to walk without them
        plane: MapPlane keyword or id, the plane of the first target if None
        max_leg_length (float): Metres a leg walks from its landing before a teleport is taken again
        max_leg_stops (int): Targets a leg visits before a teleport is taken again
            (both are exceeded where every landing is much farther from the next target than the player)
        detours (bool): Replace straight lines through lakes, cliffs and blocked cells by A* paths
        time_limit (float): Processor seconds for the tours of all groups. Loading the map, the costs and the paths of
            the legs do not count, nor do other programs on a busy machine: a tour cut short costs minutes of walking

    Returns:
        RoutePlan:
    """
    started = time.time()
    if plane is None:
        plane = targets[0].plane if targets else 0
    plane = plane_id(plane)
    if walk is None:
        walk = load_walk(plane)
    walk = walk or None
    if roads is None:
        roads = load_roads(plane) if walk is not None else None
    roads = roads or None
    teleports = usable_teleports(plane, teleports)
    here = [t for t in targets if t.plane == plane]
    unreachable = [t for t in targets if t.plane != plane]
    if not teleports:
        return RoutePlan(plane=plane, legs=[], unreachable=unreachable + here, seconds=time.time() - started)

    # Groups by the nearest landing, by the cost of the straight line on the grid
    positions = np.array([t.position for t in here], dtype=np.float64).reshape(-1, 2)
    landing_pts = np.array([t.landing for t in teleports], dtype=np.float64).reshape(-1, 2)
    all_points = np.vstack([positions, landing_pts]) if here else landing_pts
    reach = _Reach(walk, all_points) if walk is not None and here else None
    if roads is not None and walk is not None and len(all_points):
        roads.attach(walk, all_points)
    target_idx = np.arange(len(here), dtype=np.int64)
    tp_idx = len(here) + np.arange(len(teleports), dtype=np.int64)
    landing_costs = cost_matrix(positions, landing_pts, walk, roads, reach=reach,
                                start_idx=target_idx, end_idx=tp_idx, plane=plane) \
        if here else np.zeros((0, len(teleports)))
    nearest = {id(target): (teleports[int(np.argmin(row))], float(np.min(row)))
               for target, row in zip(here, landing_costs)}
    groups = [[] for _ in teleports]
    for members in clusters(positions):
        costs = landing_costs[members]
        if costs.min() > REMOTE_M:
            # A remote cluster: one landing for all, the one closest to any of its targets
            landing = int(np.argmin(costs.min(axis=0)))
            for k in members:
                groups[landing].append(here[k])
        else:
            for k in members:
                groups[int(np.argmin(landing_costs[k]))].append(here[k])

    target_order = {id(t): k for k, t in enumerate(here)}
    tp_point_idx = {id(t): len(here) + k for k, t in enumerate(teleports)}
    groups = [sorted(group, key=lambda t: target_order[id(t)]) for group in groups]
    budget = time_limit
    legs = []
    plan = RoutePlan(plane=plane, legs=legs, unreachable=unreachable)
    logged = False
    last_log = started
    done_targets = 0
    for teleport, group in zip(teleports, groups):
        if not group:
            continue
        points = [teleport.landing] + [t.position for t in group]
        grp_indices = [tp_point_idx[id(teleport)]] + [target_order[id(t)] for t in group]
        d = distance_matrix(points, walk, roads, reach=reach, indices=grp_indices, plane=plane)
        route_cache = {}
        tour_started = time.thread_time()
        deadline = tour_started + budget
        if detours and walk is not None and len(here) <= 200 and len(group) <= EXACT_TOUR_TARGETS:
            order = _refine_tour_detours(d, points, walk, roads, deadline=deadline, route_cache=route_cache)[1:]
        else:
            order = order_tour(d, start=0, deadline=deadline)[1:]
        budget -= time.thread_time() - tour_started
        ordered = [group[k - 1] for k in order]
        for leg_targets, leg_teleport in _split(ordered, teleport, nearest, walk, max_leg_length, max_leg_stops,
                                                landings=teleports, unresolved=plan.unreachable, reach=reach,
                                                point_idx=target_order, tp_idx=tp_point_idx):
            legs.append(_leg(leg_teleport, leg_targets, walk, roads, detours, plan, route_cache=route_cache))
        done_targets += len(group)
        now = time.time()
        if now - started > 1.0 and now - last_log >= 1.0:
            logged = True
            last_log = now
            logger.info(f'Plan route {plane}: {done_targets}/{len(here)} targets ({now - started:.1f}s)')
    plan.seconds = time.time() - started
    if logged or plan.seconds > 1.0:
        logger.info(f'Plan route {plane}: {len(here)} targets -> {len(legs)} legs in {plan.seconds:.2f}s')
    return plan


def _cost(walk, roads, a, b, reach=None, ia=None, ib=None):
    if walk is None or roads is not None or reach is None or ia is None or ib is None:
        return float(cost_matrix([a], [b], walk, roads)[0, 0])
    d = math.hypot(b[0] - a[0], b[1] - a[1])
    if d > LINE_PAIRS_M:
        return d
    return float(walk_costs(walk, [a], [b])[0] * reach.factors(np.array([ia]), np.array([ib]))[0])


def joined(walk, a, b):
    """
    Whether a walk from a to b can have a plan: the mesh's directed graph joins them, or the walk grid has them in one
    connected part (as its A* snaps the ends). True without a grid or for an end off it.
    """
    if walk is None:
        return True
    ca, cb = walk.cell_of(*a), walk.cell_of(*b)
    mesh = walk.mesh
    if walk.contains(*ca) and walk.contains(*cb):
        sa, sb = walk.snap(ca), walk.snap(cb)
        la, lb = walk.labels[sa[1], sa[0]], walk.labels[sb[1], sb[0]]
        if la and la == lb:
            return True
        if not la or not lb:
            obstacles = walk.mesh_obstacles() if mesh is not None else None
            if obstacles is not None and ((not la and obstacles[sa[1], sa[0]]) or (not lb and obstacles[sb[1], sb[0]])):
                return False
        if mesh is not None and mesh.reaches(a, b):
            return True
        return bool(la) and walk.snap(sb, part=la) is not None
    if mesh is not None and mesh.reaches(a, b):
        return True
    return True


def _split(ordered, teleport, nearest, walk, max_length, max_stops, landings=(), unresolved=None,
           reach=None, point_idx=None, tp_idx=None):
    """
    Cut an ordered group into legs. Past the bounds a new leg starts at the landing nearest to the next target,
    if walking from there is at most RESTART_SLACK longer than walking on: a remote cluster is walked through in
    one leg instead of walking out from the same landing again and again. The bounds are in metres of the walk
    grid, without the off-road factor of the roads. A target that the leg's last point does not join (joined():
    a drop away, another part) starts a new leg at the nearest of `landings` that joins it, the same choice as
    select.choose_start makes for a single target; one that no landing joins goes to `unresolved`, not walked
    blind.
    """
    # Precompute consecutive walk costs along the ordered tour in one vectorised call
    consec_costs = None
    if walk is not None and len(ordered) > 1:
        starts = np.array([t.position for t in ordered[:-1]], dtype=np.float64)
        ends = np.array([t.position for t in ordered[1:]], dtype=np.float64)
        dists = np.hypot(ends[:, 0] - starts[:, 0], ends[:, 1] - starts[:, 1])
        consec_costs = dists.copy()
        near = dists <= LINE_PAIRS_M
        if near.any():
            wc = walk_costs(walk, starts[near], ends[near])
            if reach is not None and point_idx is not None:
                ia = np.array([point_idx[id(t)] for t in ordered[:-1]], dtype=np.int64)[near]
                ib = np.array([point_idx[id(t)] for t in ordered[1:]], dtype=np.int64)[near]
                wc = wc * reach.factors(ia, ib)
            consec_costs[near] = wc

    def is_joined(ua, a, ub, b):
        if reach is not None and ua is not None and ub is not None:
            return reach.joined_pair(ua, ub)
        return joined(walk, a, b)

    def seg_cost(ua, a, ub, b):
        return _cost(walk, None, a, b, reach=reach, ia=ua, ib=ub)

    leg, length, here, here_idx, start = [], 0., teleport.landing, (tp_idx[id(teleport)] if tp_idx else None), teleport
    prev_target = None
    for idx, target in enumerate(ordered):
        tgt_idx = point_idx[id(target)] if point_idx else None
        if not is_joined(here_idx, here, tgt_idx, target.position):
            def tp_i(t):
                return tp_idx[id(t)] if tp_idx else None

            fit = [t for t in landings if is_joined(tp_i(t), t.landing, tgt_idx, target.position)]
            if not fit:
                if unresolved is not None:
                    unresolved.append(target)
                continue
            best = min(fit, key=lambda t: seg_cost(tp_i(t), t.landing, tgt_idx, target.position))
            if leg:
                yield leg, start
            start, leg, length, here = best, [], 0., best.landing
            here_idx = tp_idx[id(best)] if tp_idx else None
            prev_target = None
        if consec_costs is not None and prev_target is ordered[idx - 1] and idx > 0:
            step = float(consec_costs[idx - 1])
        else:
            step = seg_cost(here_idx, here, tgt_idx, target.position)
        if leg and (length + step > max_length or len(leg) >= max_stops):
            best, _ = nearest[id(target)]
            best_idx = tp_idx[id(best)] if tp_idx else None
            restart = seg_cost(best_idx, best.landing, tgt_idx, target.position)
            if restart <= step + RESTART_SLACK:
                yield leg, start
                start, leg, length, here, step = best, [], 0., best.landing, restart
                here_idx = best_idx
        leg.append(target)
        length += step
        here = target.position
        here_idx = tgt_idx
        prev_target = target
    if leg:
        yield leg, start


def _append_segment(leg_stops, here, target, route, plan):
    points = route.points
    if route.road > 0:
        plan.segments_road += 1
        plan.road_ends.extend(route.ends)
    else:
        plan.direct.append(route.ends[0])
    for point in points[:-1]:
        leg_stops.append(RouteStop(position=point, kind='via'))
    leg_stops.append(RouteStop(position=target.position, kind=target.kind, object_id=target.object_id,
                               item_id=target.item_id, ref=target.ref, target=target))
    length = 0.
    for point in points:
        length += math.hypot(point[0] - here[0], point[1] - here[1])
        here = point
    return length, route.road, here


def _leg(teleport, targets, walk, roads, detours, plan, route_cache=None):
    here = teleport.landing
    previous_target = None
    segments = []
    est_length = 0.
    est_road = 0.
    has_pending = False
    attached = getattr(roads, '_attached', {}).get(walk) if roads is not None and walk is not None else None
    for target in targets:
        if walk is not None and previous_target is not None:
            line = walk.line(here, target.position)
            plan.segments += 1
            plan.segments_water += line.water > 0
            plan.segments_blocked += line.is_blocked
        else:
            line = None
        route = route_cache.get((here, target.position)) if route_cache else None
        if route is not None and not route.points:
            route = None
        if route is None and roads is not None:
            if line is None:
                wc = float(walk_costs(walk, [here], [target.position])[0])
            else:
                wc = (math.hypot(target.position[0] - here[0], target.position[1] - here[1]) * BLOCKED_FACTOR
                      if line.is_blocked else max(line.cost, line.length))
            max_road = OFFROAD * wc
            if attached is not None:
                ka = (round(float(here[0]), 2), round(float(here[1]), 2))
                kb = (round(float(target.position[0]), 2), round(float(target.position[1]), 2))
                ca = attached.get(ka)
                cb = attached.get(kb)
                if ca is None or cb is None or (ca[0][0] >= 0 and cb[0][0] >= 0):
                    route = roads.route(walk, here, target.position, max_cost=max_road)
            else:
                route = roads.route(walk, here, target.position, max_cost=max_road)
        if route is not None:
            seg_len = 0.
            cur = here
            for point in route.points:
                seg_len += math.hypot(point[0] - cur[0], point[1] - cur[1])
                cur = point
            segments.append((here, target, route, seg_len))
            est_length += seg_len
            est_road += route.road
            here = target.position
            previous_target = target
            continue
        if walk is None or not detours:
            b = (float(target.position[0]), float(target.position[1]))
            seg_len = math.hypot(b[0] - here[0], b[1] - here[1])
            fast = RoadRoute(points=[b], cost=seg_len, road=0., ends=(seg_len, 0.))
            segments.append((here, target, fast, seg_len))
            est_length += seg_len
            here = target.position
            previous_target = target
            continue
        if line is None:
            line = walk.line(here, target.position)
        if line.is_straight:
            b = (float(target.position[0]), float(target.position[1]))
            fast = RoadRoute(points=[b], cost=line.length, road=0., ends=(line.length, 0.))
            segments.append((here, target, fast, line.length))
            est_length += line.length
        else:
            has_pending = True
            cap = line.length * BLOCKED_FACTOR
            est = min(line.cost, cap) if math.isfinite(line.cost) else cap
            est = max(est, line.length)
            segments.append((here, target, None, est))
            est_length += est
        here = target.position
        previous_target = target

    if not has_pending:
        leg = RouteLeg(teleport=teleport)
        cur = teleport.landing
        for _, target, route, _ in segments:
            seg_len, road_m, cur = _append_segment(leg._stops, cur, target, route, plan)
            leg.length += seg_len
            leg.road += road_m
        return leg

    def resolve_leg(leg):
        leg_stops = []
        cur = teleport.landing
        total_len = 0.
        total_road = 0.
        for expected_start, target, precomputed, _ in segments:
            if precomputed is not None and cur == expected_start:
                route = precomputed
            else:
                route = route_points(walk, roads, cur, target.position, detours=detours)
            if not route.points:
                plan.unreachable.append(target)
                continue
            seg_len, road_m, cur = _append_segment(leg_stops, cur, target, route, plan)
            total_len += seg_len
            total_road += road_m
        leg._stops = leg_stops
        leg.length = total_len
        leg.road = total_road
        leg._targets = None

    return RouteLeg(teleport=teleport, length=est_length, road=est_road,
                    _targets=list(targets), _resolver=resolve_leg)
