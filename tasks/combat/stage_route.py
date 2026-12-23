"""
The way between the places of a dungeon fought by hand, on the ground of its scene (assets/combat/route, written by
dev_tools/combat_route_extract.py).

The HUD of a dungeon has no map: the marker of 前往调查 tells the metres to the place and, in view, its direction. She
is near the last place when the marker comes, so few spots of the ground fit that distance, and fewer after some steps.
StagePosition keeps a cloud of such spots, moves it as the joystick does and drops what no longer fits. Each spot knows
the way on, the direction of the camera follows from the marker.

12-23, 危机讨伐 V 前段勘路: the last place was 43 m away behind a wall, its way led 16 m along it and through an arch.

    route = StageRoute.of(3034)                     # None for a dungeon without one
    position = StagePosition(route, 3)              # the way to the fourth place
    position.start(43)                              # False if no spot near the last place fits
    position.look(43, bearing=5.)                   # the marker in view, 5 degrees right of the middle
    position.heading()                              # 78., True, False: degrees from the middle of the view, run, jump
    position.move(78., 6., 0.5)                     # ran half a second
"""
import json
import math
import os
from functools import lru_cache

import numpy as np
from alasio.ext import env

FOLDER = 'assets/combat/route'
NO_WAY = 65535
SPOTS = 500
# Scenes with a way that no fight has walked to its end. 637: over boulders to its second place, half of the simulated
# walks miss it. 620: live on 12-23 she fell off the edge beside a root on the way to the third place. Crisis.Stage =
# auto leaves their stages out. Take a scene out of here after a won fight in it.
UNPROVEN = {620, 637}
# Metres round the last place she may stand at after the fight there
FIGHT_METRES = 14.
# Metres a distance is off, standing and on the run (the frame is late)
DISTANCE_STANDING = 1.
DISTANCE_RUNNING = 2.5
# Degrees a bearing is off from what the steps of a spot say
BEARING_OFF = 12.
FOLLOW_MOST = 45.
# Metres of the way ahead that a spot looks for its direction, those of a run between two looks, and the degrees between
# the two from which she walks: a run goes past the corner of a wall
AHEAD = 2.5
AHEAD_RUN = 7.
BEND = 35
# Metres the way left may change in a step: less than round a wall, nearer over a gap it jumps
WALL_NEARER = 8.
WALL_FURTHER = 3.
# Cells of a gap the way jumps over, metres up from a cell to the next that take a jump too, metres before either from
# which she jumps
GAP = 5
LEDGE = 1.
AHEAD_JUMP = 1.5
# Share of the spots that have to fit a distance, less is a wrong guess
FIT = 0.02


class StageRoute:
    def __init__(self, scene):
        self.scene = scene
        with np.load(os.path.join(env.PROJECT_ROOT, FOLDER, f'{scene}.npz')) as data:
            self.origin = data['origin'].astype(float)
            self.cell = float(data['cell'])
            self.places = data['places'].astype(float)
            self.known = data['known'].tolist()
            self.dist = [data[f'dist{k}'].astype(np.float32) / 10 for k in range(len(self.places))]
            self.height = [data[f'height{k}'].astype(np.float32) / 100 + self.origin[1]
                           for k in range(len(self.places))]
        for dist in self.dist:
            dist[dist >= NO_WAY / 10] = np.inf

    @classmethod
    def of(cls, dungeon):
        """
        Args:
            dungeon (int): Dungeon id

        Returns:
            StageRoute | None:
        """
        scene = _index().get(str(dungeon))
        return None if scene is None else _load(scene)

    @classmethod
    def walks(cls, dungeon):
        """
        Returns:
            int: Walks between the waves of a stage, 0 where all of them come at one place
        """
        route = cls.of(dungeon)
        return 0 if route is None else len(route.places) - 1

    @staticmethod
    def unproven(dungeon):
        """
        Returns:
            bool: If a way of its scene is not known to lead there
        """
        return _index().get(str(dungeon)) in UNPROVEN


@lru_cache
def _index():
    with open(os.path.join(env.PROJECT_ROOT, FOLDER, 'index.json'), encoding='utf-8') as file:
        return json.load(file)


@lru_cache(maxsize=2)
def _load(scene):
    return StageRoute(scene)


class StagePosition:
    def __init__(self, route, way, follow=None, seed=0):
        """
        Args:
            route (StageRoute):
            way (int): Index of the place she walks to
            follow (np.ndarray | None): What the way before learnt of it
        """
        self.route = route
        self.way = way
        self.dist = route.dist[way]
        self.height = route.height[way]
        self.goal = route.places[way]
        self.random = np.random.default_rng(seed)
        self.x = self.z = self.camera = self.speed = np.zeros(0)
        # Degrees a second the view turns after her when she runs straight across it. Not measured, so each spot has its
        # own and the marker tells which are right
        self.follow = self.random.uniform(0, FOLLOW_MOST, SPOTS) if follow is None else follow
        # If the direction of the camera is known
        self.aimed = False

    def _cell(self, x, z):
        """
        Returns:
            tuple: Row, column, if the spot is on the map
        """
        rows, columns = self.dist.shape
        i = np.floor((z - self.route.origin[2]) / self.route.cell).astype(int)
        j = np.floor((x - self.route.origin[0]) / self.route.cell).astype(int)
        inside = (i >= 0) & (i < rows) & (j >= 0) & (j < columns)
        return np.clip(i, 0, rows - 1), np.clip(j, 0, columns - 1), inside

    def left(self, x, z):
        """
        Returns:
            np.ndarray: Metres of the way left from each spot, inf where no ground is
        """
        i, j, inside = self._cell(x, z)
        return np.where(inside, self.dist[i, j], np.inf)

    def _joined(self, x, z, to_x, to_z, ledge=LEDGE):
        """
        Args:
            ledge (float): Metres up that are one

        Returns:
            np.ndarray: If each step is on the ground, not up a ledge and not through a wall: behind one the way left is
                another
        """
        with np.errstate(invalid='ignore'):
            change = self.left(to_x, to_z) - self.left(x, z)
            i, j, _ = self._cell(x, z)
            k, m, _ = self._cell(to_x, to_z)
            return ((change > -WALL_NEARER) & (change < WALL_FURTHER)
                    & (self.height[k, m] - self.height[i, j] < ledge))

    def metres(self, x, z):
        """
        Returns:
            np.ndarray: Metres to the place as the marker tells them, straight and with the height
        """
        i, j, _ = self._cell(x, z)
        return np.sqrt((x - self.goal[0]) ** 2 + (z - self.goal[2]) ** 2 + (self.height[i, j] - self.goal[1]) ** 2)

    def start(self, distance, anywhere=False):
        """
        Args:
            distance (int): Metres on the marker
            anywhere (bool): Not only round the last place

        Returns:
            bool: If there is ground that fits
        """
        i, j = np.nonzero(np.isfinite(self.dist))
        x = self.route.origin[0] + (j + 0.5) * self.route.cell
        z = self.route.origin[2] + (i + 0.5) * self.route.cell
        weight = np.exp(-0.5 * ((self.metres(x, z) - distance) / DISTANCE_STANDING) ** 2)
        if self.way and not anywhere:
            last = self.route.places[self.way - 1]
            weight = weight * np.exp(-0.5 * ((x - last[0]) ** 2 + (z - last[2]) ** 2) / FIGHT_METRES ** 2)
        # Ten cells at two sigma: less is no place she can be at
        if weight.sum() < 0.2:
            return False
        pick = self.random.choice(len(x), SPOTS, p=weight / weight.sum())
        self.x = x[pick] + self.random.uniform(-0.25, 0.25, SPOTS)
        self.z = z[pick] + self.random.uniform(-0.25, 0.25, SPOTS)
        self.camera = np.zeros(SPOTS)
        self.speed = self.random.normal(1, 0.2, SPOTS)
        self.aimed = False
        return True

    def move(self, bearing, speed, seconds):
        """
        Args:
            bearing (float): Degrees from the middle of the view the joystick points to
            speed (float): Metres a second
            seconds (float):
        """
        self.x, self.z = self._moved(bearing, speed, seconds)
        self.camera = self.camera + self.follow * math.sin(math.radians(bearing)) * seconds

    def jump(self, bearing):
        """
        She jumps on the run that way: the spots before a gap or a ledge get over it. One of four stays, a jump can fail

        Args:
            bearing (float): Degrees from the middle of the view the joystick points to
        """
        way = np.radians(self.camera + bearing + self.random.normal(0, 6, SPOTS))
        i, j, _ = self._cell(self.x, self.z)
        last, height = self.dist[i, j], self.height[i, j]
        x, z = self.x.copy(), self.z.copy()
        # Those that come to a gap, those that are beyond it
        before, over = np.zeros(SPOTS, bool), self.random.random(SPOTS) < 0.25
        for metres in np.arange(1, 2 * (AHEAD_JUMP + GAP * self.route.cell)) * self.route.cell:
            to_x, to_z = self.x + np.sin(way) * metres, self.z + np.cos(way) * metres
            i, j, _ = self._cell(to_x, to_z)
            left = self.left(to_x, to_z)
            ground = np.isfinite(left)
            with np.errstate(invalid='ignore'):
                fits = ground & (left - last > -WALL_NEARER) & (left - last < WALL_FURTHER)
            ledge = fits & (self.height[i, j] - height > LEDGE)
            land = ~over & fits & (before | ledge)
            x, z = np.where(land, to_x, x), np.where(land, to_z, z)
            over |= land
            before |= ~fits
            on = fits & ~before
            last, height = np.where(on, left, last), np.where(on, self.height[i, j], height)
        self.x, self.z = x, z

    def _moved(self, bearing, speed, seconds):
        spot_x, spot_z = self.x, self.z
        steps = max(math.ceil(speed * seconds / 0.4), 1)
        way = np.radians(self.camera + bearing + self.random.normal(0, 6, SPOTS))
        length = speed * seconds / steps * self.speed
        for _ in range(steps):
            # Along a wall: each axis for itself
            x = spot_x + np.sin(way) * length
            spot_x = np.where(self._joined(spot_x, spot_z, x, spot_z), x, spot_x)
            z = spot_z + np.cos(way) * length
            spot_z = np.where(self._joined(spot_x, spot_z, spot_x, z), z, spot_z)
        return spot_x, spot_z

    def look(self, distance, bearing=None, running=False):
        """
        Args:
            distance (int): Metres on the marker, 0 if unread
            bearing (float | None): Degrees from the middle of the view to the marker, None while out of view
            running (bool): If the joystick is held

        Returns:
            bool: False if nothing fits any more, start() again then
        """
        if distance:
            sigma = DISTANCE_RUNNING if running else DISTANCE_STANDING
            weight = np.exp(-0.5 * ((self.metres(self.x, self.z) - distance) / sigma) ** 2)
            if weight.sum() < SPOTS * FIT:
                return False
            if bearing is not None and self.aimed:
                off = np.degrees(np.arctan2(self.goal[0] - self.x, self.goal[2] - self.z)) - self.camera - bearing
                off = (off + 180) % 360 - 180
                weight = weight * (0.1 + np.exp(-0.5 * (off / BEARING_OFF) ** 2))
            pick = self.random.choice(SPOTS, SPOTS, p=weight / weight.sum())
            x = self.x[pick] + self.random.normal(0, 0.25, SPOTS)
            z = self.z[pick] + self.random.normal(0, 0.25, SPOTS)
            free = self._joined(self.x[pick], self.z[pick], x, z)
            self.x, self.z = np.where(free, x, self.x[pick]), np.where(free, z, self.z[pick])
            self.camera, self.speed, self.follow = self.camera[pick], self.speed[pick], self.follow[pick]
        if bearing is not None:
            self.camera = np.degrees(np.arctan2(self.goal[0] - self.x, self.goal[2] - self.z)) - bearing
            self.aimed = True
        return True

    def turn(self, degree):
        """
        The view turned, by about as much
        """
        self.camera = self.camera + degree * self.random.normal(1, 0.2, SPOTS)

    def to_go(self):
        """
        Returns:
            float: Metres of the way left
        """
        return float(np.median(self.left(self.x, self.z)))

    def marker(self):
        """
        Returns:
            float | None: Degrees from the middle of the view the marker should be at, None if the spots do not agree
        """
        return self._mean(np.arctan2(self.goal[0] - self.x, self.goal[2] - self.z) - np.radians(self.camera))

    @staticmethod
    def _mean(radians):
        east, north = np.sin(radians).mean(), np.cos(radians).mean()
        if math.hypot(east, north) < 0.35:
            return None
        return math.degrees(math.atan2(east, north))

    def _down(self, i, j, reach):
        """
        Returns:
            tuple: Row, column of the ground within `reach` cells of each with the least way left
        """
        rows, columns = self.dist.shape
        best, bi, bj = self.dist[i, j], i, j
        for di in range(-reach, reach + 1):
            for dj in range(-reach, reach + 1):
                ni, nj = np.clip(i + di, 0, rows - 1), np.clip(j + dj, 0, columns - 1)
                value = self.dist[ni, nj]
                nearer = value < best
                best, bi, bj = np.where(nearer, value, best), np.where(nearer, ni, bi), np.where(nearer, nj, bj)
        return bi, bj

    def _direction(self, x, z, metres):
        """
        Returns:
            tuple[np.ndarray, np.ndarray]: Radians from the middle of the view the way goes on from the spots, that many
                metres of it; if it goes over a gap or up a ledge within AHEAD_JUMP
        """
        start = i, j = self._cell(x, z)[:2]
        jump = np.zeros(len(x), bool)
        for step in range(round(metres / self.route.cell)):
            k, m = self._down(i, j, 1)
            if step < AHEAD_JUMP / self.route.cell:
                jump |= (k == i) & (m == j) & (self.dist[i, j] > 1) | (self.height[k, m] - self.height[i, j] > LEDGE)
            i, j = k, m
        # Where no ground beside a spot is nearer the way goes over a gap
        k, m = self._down(i, j, GAP)
        end = (i == start[0]) & (j == start[1])
        i, j = np.where(end, k, i), np.where(end, m, j)
        return np.arctan2(self.route.origin[0] + (j + 0.5) * self.route.cell - x,
                          self.route.origin[2] + (i + 0.5) * self.route.cell - z) - np.radians(self.camera), jump

    def heading(self, bearing=0., speed=0., late=0.):
        """
        Args:
            bearing, speed, late: The joystick and the seconds the frame is late: she is that much further by now

        Returns:
            tuple[float | None, bool, bool]: Degrees from the middle of the view the way goes on, None if the spots do
                not agree; if it goes straight on for a run; if a jump is due
        """
        x, z = self._moved(bearing, speed, late) if speed else (self.x, self.z)
        way, jump = self._direction(x, z, AHEAD)
        heading = self._mean(way)
        later = self._mean(self._direction(x, z, AHEAD_RUN)[0])
        straight = heading is not None and later is not None and abs((later - heading + 180) % 360 - 180) < BEND
        return heading, straight, heading is not None and jump.mean() > 0.5

    def __str__(self):
        return (f'({np.median(self.x):.0f}, {np.median(self.z):.0f}) '
                f'+-{math.hypot(self.x.std(), self.z.std()):.0f}m, '
                f'{self.to_go():.0f}m to go')
