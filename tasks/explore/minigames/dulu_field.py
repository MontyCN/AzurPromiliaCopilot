"""The ground round a pen as a grid: how far every place is from the inside of the pen, round fences and walls.

Up to 12-22 the Dulu were pushed at the centre of the pen in a straight line. Every pen is open on one side only
(`dulu_pens`), and walls the navmesh knows stand round some of them (20112 a terrace, 20002 a round wall).
"""
import math

import numpy as np

# Metres of a cell, half the side of the square
CELL = .5
HALF = 40.
# A step higher than this between two cells is a wall
STEP = .6
# What a fence keeps free of a Dulu's or the player's centre
CLEAR = .45
# Ground further up or down than this belongs to another floor
LAYER = 9.
SHIFTS = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]


def raster(mesh, centre):
    """
    Heights of the navmesh round a place.

    Args:
        mesh: NavMesh, or None for flat ground
        centre: (x, z, height)

    Returns:
        np.ndarray: (n, n) heights over the centre, row by z upwards, column by x, nan without ground
    """
    n = round(2 * HALF / CELL)
    if mesh is None or mesh.vertex_y is None:
        return np.zeros((n, n))
    axis = (np.arange(n) + .5) * CELL - HALF
    grid = np.full((n, n), np.nan)
    corners = mesh.vertices[mesh.triangles] - np.asarray(centre[:2], float)
    near = np.flatnonzero((corners.min(1) < HALF).all(1) & (corners.max(1) > -HALF).all(1))
    for k in near:
        (x0, z0), (x1, z1), (x2, z2) = corners[k]
        area = (z1 - z2) * (x0 - x2) + (x2 - x1) * (z0 - z2)
        if abs(area) < 1e-9:
            continue
        i0, i1 = np.searchsorted(axis, (min(x0, x1, x2) - 1e-6, max(x0, x1, x2) + 1e-6))
        j0, j1 = np.searchsorted(axis, (min(z0, z1, z2) - 1e-6, max(z0, z1, z2) + 1e-6))
        if i0 == i1 or j0 == j1:
            continue
        x, z = axis[None, i0:i1], axis[j0:j1, None]
        a = ((z1 - z2) * (x - x2) + (x2 - x1) * (z - z2)) / area
        b = ((z2 - z0) * (x - x2) + (x0 - x2) * (z - z2)) / area
        ys = mesh.vertex_y[mesh.triangles[k]] - centre[2]
        height = a * ys[0] + b * ys[1] + (1 - a - b) * ys[2]
        part = grid[j0:j1, i0:i1]
        take = ((a >= -1e-6) & (b >= -1e-6) & (a + b <= 1 + 1e-6) & (np.abs(height) < LAYER)
                & (np.isnan(part) | (np.abs(height) < np.abs(np.nan_to_num(part, nan=1e9)))))
        part[take] = np.broadcast_to(height, part.shape)[take]
    return grid


class Ground:
    """
    Args:
        centre: (x, z, height) of the pen
        rails: (x, z, bearing, half length, half width) of what stands there, metres from the centre
        mesh: NavMesh or None
    """

    def __init__(self, centre, rails=(), mesh=None):
        self.centre = np.asarray(centre[:2], float)
        self.height = raster(mesh, centre)
        self.n = n = len(self.height)
        axis = (np.arange(n) + .5) * CELL - HALF
        self.x, self.z = np.meshgrid(axis, axis)
        self.free = ~np.isnan(self.height)
        for x, z, along, a, b in rails:
            s, c = math.sin(math.radians(along)), math.cos(math.radians(along))
            dx, dz = self.x - x, self.z - z
            long, wide = np.maximum(np.abs(dx * s + dz * c) - a, 0), np.maximum(np.abs(dx * c - dz * s) - b, 0)
            self.free &= np.hypot(long, wide) > CLEAR
        self.edges = []
        for dj, di in SHIFTS:
            there = np.roll(self.free, (dj, di), (0, 1)) & self.free
            step = np.abs(np.nan_to_num(np.roll(self.height, (dj, di), (0, 1)) - self.height, nan=99.))
            there &= step <= STEP * math.hypot(dj, di)
            if dj:
                there[0 if dj > 0 else -1] = False
            if di:
                there[:, 0 if di > 0 else -1] = False
            self.edges.append(np.where(there, CELL * math.hypot(dj, di), np.inf))

    def cell(self, points):
        """(row, column) of (n, 2) world points, held inside the grid."""
        at = ((np.asarray(points, float) - self.centre + HALF) / CELL).astype(int).clip(0, self.n - 1)
        return at[..., 1], at[..., 0]

    def is_free(self, points):
        return self.free[self.cell(points)]

    def spread(self, start, weight=None):
        """
        Least way from every cell to the start cells.

        Args:
            start: (n, n) cost the start cells begin with, inf elsewhere
            weight: (n, n) factor on the way through a cell

        Returns:
            np.ndarray: (n, n) metres, inf where no way leads
        """
        field = np.where(self.free, start, np.inf)
        edges = self.edges if weight is None else [e * weight for e in self.edges]
        for _ in range(4 * self.n):
            new = field
            for (dj, di), edge in zip(SHIFTS, edges):
                new = np.minimum(new, np.roll(field, (dj, di), (0, 1)) + edge)
            if np.array_equal(new, field):
                break
            field = new
        return field

    def to_pen(self, radius):
        """Way of a Dulu into the pen. A blocked cell has the value of the nearest ground, so that a read that puts
        a Dulu into a fence still has a way."""
        field = self.spread(np.where(np.hypot(self.x, self.z) <= max(radius - .8, CELL), 0., np.inf))
        for _ in range(6):
            grown = np.min([np.roll(field, shift, (0, 1)) for shift in SHIFTS], axis=0) + 1.5 * CELL
            field = np.where(np.isinf(field), grown, field)
        return field

    def at(self, field, points):
        """Field at (n, 2) world points."""
        return field[self.cell(points)]

    def down(self, field, point, metres):
        """The place this far down the field."""
        j, i = (int(v) for v in self.cell(point))
        gone = 0.
        while gone < metres and field[j, i] > 0:
            steps = [(field[j - dj, i - di], j - dj, i - di) for (dj, di), e in zip(SHIFTS, self.edges)
                     if 0 <= j - dj < self.n and 0 <= i - di < self.n and (np.isfinite(e[j, i]) or not self.free[j, i])]
            best = min(steps, default=(np.inf, j, i))
            if best[0] >= field[j, i]:
                break
            gone += CELL * math.hypot(best[1] - j, best[2] - i)
            j, i = best[1:]
        return float(self.centre[0] + self.x[j, i]), float(self.centre[1] + self.z[j, i])
