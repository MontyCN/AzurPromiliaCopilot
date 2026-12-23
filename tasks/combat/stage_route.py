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
# Metres the distance to the first place is off where she is put back after a fall
BACK_METRES = 5.
# Metres a distance is off, standing and on the run (the frame is late)
DISTANCE_STANDING = 1.
DISTANCE_RUNNING = 2.5
# Metres the change of the distance between two looks is off, and the least a spot counts whatever its own change is:
# the ground of the map is not all of it
CHANGE_OFF = 1.5
CHANGE_LEAST = 0.05
# Degrees a bearing is off from what the steps of a spot say
BEARING_OFF = 12.
# Degrees a second the view turns after her when she runs to its side (12-23, 30 pairs of looks of two dungeon fights:
# -9 to 0, it hardly does)
FOLLOW, FOLLOW_OFF = -4., 5.
# Degrees a drag of the view is off (39 drags of 12-23: 4.5, whatever their size)
TURN_OFF = 5.
# Seconds a frame is late, seconds after a drag until the view turns and that it turns for (12-22)
LATE = 0.6
TURN_WAIT = 0.2
TURN_SECONDS = 1.
# Seconds a steer lasts in the middle, seconds of a step the view is taken as still
STEER = 0.5
STEP = 0.2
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
LEDGE = 0.4
AHEAD_JUMP = 1.5
# Metres back she goes after a stall
BACK = 3.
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
            # Cells she falls from, None where only the mesh is known
            self.fall = data['fall'] if 'fall' in data else None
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
    def __init__(self, route, way, follow=None, seed=0, by=None):
        """
        Args:
            route (StageRoute):
            way (int): Index of the place she walks to
            by (int | None): Index of a place before it that she walks to first, from the start of the stage. The marker
                is on `way` all the time
            follow (np.ndarray | None): What the way before learnt of it
        """
        self.route = route
        self.way = way
        self.by = way if by is None else by
        self.dist = route.dist[self.by]
        self.height = route.height[self.by]
        self.goal = route.places[way]
        self.random = np.random.default_rng(seed)
        # Metres on the marker from the ground furthest away
        i, j = np.nonzero(np.isfinite(self.dist))
        self.furthest = float(self.metres(route.origin[0] + (j + 0.5) * route.cell,
                                          route.origin[2] + (i + 0.5) * route.cell).max())
        self.x = self.z = self.camera = self.speed = np.zeros(0)
        # Degrees a second the view turns after her when she runs straight across it. Not measured, so each spot has its
        # own and the marker tells which are right
        self.follow = self.random.normal(FOLLOW, FOLLOW_OFF, SPOTS) if follow is None else follow
        # Drags the view has not followed to the end, as the frames show it: [seconds until it does, seconds it turns
        # for, degrees]
        self.turns = []
        # The last distance and what each spot had then: she that comes no nearer runs against something, and the spots
        # that do not are where she is
        self.last = 0
        self.before = None
        # If the direction of the camera is known
        self.aimed = False
        # Where the spots were at the looks, from their last start on
        self.track = []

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

    def start(self, distance, anywhere=False, first=0, near=0):
        """
        Args:
            distance (int): Metres on the marker
            anywhere (bool): Not only round the last place
            first (int): Metres to the first place when the stage began, if she is back there
            near (float): Metres round where the spots are now, if she did not get on there

        Returns:
            bool: If there is ground that fits
        """
        i, j = np.nonzero(np.isfinite(self.dist))
        x = self.route.origin[0] + (j + 0.5) * self.route.cell
        z = self.route.origin[2] + (i + 0.5) * self.route.cell
        weight = np.exp(-0.5 * ((self.metres(x, z) - distance) / DISTANCE_STANDING) ** 2)
        if near:
            away = np.hypot(x - np.median(self.x), z - np.median(self.z))
            weight = weight * np.exp(-0.5 * (away / near) ** 2)
        elif self.way and not anywhere:
            last = self.route.places[self.way - 1]
            weight = weight * np.exp(-0.5 * ((x - last[0]) ** 2 + (z - last[2]) ** 2) / FIGHT_METRES ** 2)
        elif first:
            away = np.hypot(x - self.route.places[0][0], z - self.route.places[0][2])
            weight = weight * np.exp(-0.5 * ((away - first) / BACK_METRES) ** 2)
        # Ten cells at two sigma: less is no place she can be at
        if weight.sum() < 0.2:
            return False
        pick = self.random.choice(len(x), SPOTS, p=weight / weight.sum())
        self.x = x[pick] + self.random.uniform(-0.25, 0.25, SPOTS)
        self.z = z[pick] + self.random.uniform(-0.25, 0.25, SPOTS)
        self.camera = np.zeros(SPOTS)
        self.speed = self.random.normal(1, 0.2, SPOTS)
        self.aimed = False
        self.turns = []
        self.track = []
        self.last = 0
        return True

    def onward(self):
        """
        Past the place before: the same spots on the way to the one the marker is on

        Returns:
            StagePosition | None: None if there is no ground of that way round here
        """
        out = StagePosition(self.route, self.way, follow=self.follow)
        ground = np.isfinite(out.left(self.x, self.z))
        if ground.mean() < 0.3:
            return None
        pick = self.random.choice(np.flatnonzero(ground), SPOTS)
        out.x, out.z, out.camera, out.speed, out.follow = (
            v[pick] for v in (self.x, self.z, self.camera, self.speed, self.follow))
        out.turns = [[wait, last, turn[pick]] for wait, last, turn in self.turns]
        out.aimed, out.track = self.aimed, list(self.track)
        if self.last:
            out.last, out.before = self.last, self.before[pick]
        return out

    def back(self):
        """
        Returns:
            float | None: Degrees from the middle of the view to where she came from, None if she did not come far
        """
        x, z = self.x.mean(), self.z.mean()
        for was_x, was_z in reversed(self.track):
            if math.hypot(was_x - x, was_z - z) >= BACK:
                return self._mean(math.atan2(was_x - x, was_z - z) - np.radians(self._view()))
        return None

    def free(self, bearing, metres):
        """
        Returns:
            float: Share of the spots with ground all the way in a direction, degrees from the middle of the view
        """
        way = np.radians(self._view() + bearing)
        return float(self._clear(self.x, self.z, self.x + np.sin(way) * metres, self.z + np.cos(way) * metres).mean())

    def _clear(self, x, z, to_x, to_z):
        """
        Returns:
            np.ndarray: If the straight line from each spot leads over ground, not up a ledge
        """
        steps = max(math.ceil(float(np.max(np.hypot(to_x - x, to_z - z))) / self.route.cell * 2), 1)
        out = np.ones(len(x), bool)
        i, j, _ = self._cell(x, z)
        height = self.height[i, j]
        for step in range(1, steps + 1):
            i, j, inside = self._cell(x + (to_x - x) * step / steps, z + (to_z - z) * step / steps)
            out &= inside & np.isfinite(self.dist[i, j]) & (self.height[i, j] - height < LEDGE)
            height = self.height[i, j]
        return out

    def move(self, bearing, speed, seconds):
        """
        Args:
            bearing (float): Degrees from the middle of the view the joystick points to
            speed (float): Metres a second
            seconds (float):
        """
        self.x, self.z, self.camera, self.turns = self._moved(bearing, speed, seconds)

    def jump(self, bearing):
        """
        She jumps on the run that way: the spots before a gap or a ledge get over it. One of four stays, a jump can fail

        Args:
            bearing (float): Degrees from the middle of the view the joystick points to
        """
        way = np.radians(self._view() + bearing + self.random.normal(0, 6, SPOTS))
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
        """
        Returns:
            tuple: x, z and camera of the spots after it, the turns of the view that are left
        """
        x, z, camera, turns = self.x, self.z, self.camera, [list(turn) for turn in self.turns]
        off = bearing + self.random.normal(0, 6, SPOTS)
        steps = max(math.ceil(speed * seconds / 0.4), math.ceil(seconds / STEP), 1)
        length = speed * seconds / steps * self.speed
        for _ in range(steps):
            camera, turns = self._turned(camera, turns, seconds / steps)
            if speed:
                camera = camera + self.follow * math.sin(math.radians(bearing)) * seconds / steps
                way = np.radians(camera + off)
                # Along a wall: each axis for itself
                to = x + np.sin(way) * length
                x = np.where(self._joined(x, z, to, z), to, x)
                to = z + np.cos(way) * length
                z = np.where(self._joined(x, z, x, to), to, z)
        return x, z, camera, turns

    @staticmethod
    def _turned(camera, turns, seconds):
        """
        Returns:
            tuple: The camera that many seconds later, the turns that are left then
        """
        left = []
        for wait, last, degree in turns:
            part = min(max(seconds - wait, 0), last)
            camera = camera + degree * part / TURN_SECONDS
            if last - part > 0.001:
                left.append([max(wait - seconds, 0), last - part, degree])
        return camera, left

    def _view(self, seconds=LATE + STEER):
        """
        Returns:
            np.ndarray: Where the camera of the spots points that long after the frame, the middle of the next steer
        """
        return self._turned(self.camera, self.turns, seconds)[0]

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
            metres = self.metres(self.x, self.z)
            weight = np.exp(-0.5 * ((metres - distance) / sigma) ** 2)
            if weight.sum() < SPOTS * FIT:
                return False
            if self.last:
                off = (metres - self.before) - (distance - self.last)
                weight = weight * (CHANGE_LEAST + np.exp(-0.5 * (off / CHANGE_OFF) ** 2))
            if bearing is not None and self.aimed:
                off = np.degrees(np.arctan2(self.goal[0] - self.x, self.goal[2] - self.z)) - self.camera - bearing
                off = (off + 180) % 360 - 180
                weight = weight * (0.1 + np.exp(-0.5 * (off / BEARING_OFF) ** 2))
            pick = self.random.choice(SPOTS, SPOTS, p=weight / weight.sum())
            self.last, self.before = distance, metres[pick]
            x = self.x[pick] + self.random.normal(0, 0.25, SPOTS)
            z = self.z[pick] + self.random.normal(0, 0.25, SPOTS)
            free = self._joined(self.x[pick], self.z[pick], x, z)
            self.x, self.z = np.where(free, x, self.x[pick]), np.where(free, z, self.z[pick])
            self.camera, self.speed, self.follow = self.camera[pick], self.speed[pick], self.follow[pick]
            self.turns = [[wait, last, turn[pick]] for wait, last, turn in self.turns]
        if bearing is not None:
            self.camera = np.degrees(np.arctan2(self.goal[0] - self.x, self.goal[2] - self.z)) - bearing
            self.aimed = True
            self.turns = []
        self.track.append((float(self.x.mean()), float(self.z.mean())))
        return True

    def turn(self, degree):
        """
        A drag turns the view by about as much, from now on: the frames show it later
        """
        self.turns.append([LATE + TURN_WAIT, TURN_SECONDS, degree + self.random.normal(0, TURN_OFF, SPOTS)])

    def to_go(self):
        """
        Returns:
            float: Metres of the way left
        """
        return float(np.median(self.left(self.x, self.z)))

    def marker(self):
        """
        Returns:
            float | None: Degrees from the middle of the view the marker should be at once it stands, None if the spots
                do not agree
        """
        return self._mean(np.arctan2(self.goal[0] - self.x, self.goal[2] - self.z) - np.radians(self._view(60)))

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

    def _direction(self, x, z, camera, metres):
        """
        The straight line to the last cell of the way that far that can be seen from the spot, not through the corner of
        a wall: 12-23, 10402, she ran into a root for 4 s, the way out of the pocket before it led back first

        Returns:
            tuple[np.ndarray, np.ndarray]: Radians from the middle of the view the way goes on from the spots, that many
                metres of it; if it goes over a gap or up a ledge within AHEAD_JUMP
        """
        start = i, j = self._cell(x, z)[:2]
        jump = np.zeros(len(x), bool)
        aim_i, aim_j = i, j
        for step in range(round(metres / self.route.cell)):
            k, m = self._down(i, j, 1)
            if step < AHEAD_JUMP / self.route.cell:
                jump |= (k == i) & (m == j) & (self.dist[i, j] > 1) \
                        | (self.height[k, m] - self.height[i, j] > LEDGE * np.hypot(k - i, m - j))
            i, j = k, m
            seen = step == 0
            if step and metres <= AHEAD:
                seen = self._clear(x, z, self.route.origin[0] + (j + 0.5) * self.route.cell,
                                   self.route.origin[2] + (i + 0.5) * self.route.cell)
            aim_i, aim_j = np.where(seen | jump | (metres > AHEAD), (i, j), (aim_i, aim_j))
        i, j = aim_i, aim_j
        # Where no ground beside a spot is nearer the way goes over a gap
        k, m = self._down(i, j, GAP)
        end = (i == start[0]) & (j == start[1])
        i, j = np.where(end, k, i), np.where(end, m, j)
        return np.arctan2(self.route.origin[0] + (j + 0.5) * self.route.cell - x,
                          self.route.origin[2] + (i + 0.5) * self.route.cell - z) - np.radians(camera), jump

    def heading(self, bearing=0., speed=0., late=0.):
        """
        Args:
            bearing, speed, late: The joystick and the seconds the frame is late: she is that much further by now

        Returns:
            tuple[float | None, bool, bool]: Degrees from the middle of the view the way goes on, None if the spots do
                not agree; if it goes straight on for a run; if a jump is due
        """
        x, z = self._moved(bearing, speed, late)[:2] if speed else (self.x, self.z)
        camera = self._view(late + STEER)
        way, jump = self._direction(x, z, camera, AHEAD)
        heading = self._mean(way)
        later = self._mean(self._direction(x, z, camera, AHEAD_RUN)[0])
        straight = heading is not None and later is not None and abs((later - heading + 180) % 360 - 180) < BEND
        return heading, straight, heading is not None and jump.mean() > 0.5

    def __str__(self):
        return (f'({np.median(self.x):.0f}, {np.median(self.z):.0f}) '
                f'+-{math.hypot(self.x.std(), self.z.std()):.0f}m, '
                f'{self.to_go():.0f}m to go')
