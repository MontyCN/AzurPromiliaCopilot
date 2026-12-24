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
    position.at = 100.                              # when the frame was taken
    position.start(43)                              # False if no spot near the last place fits
    position.look(43, bearing=5.)                   # the marker in view, 5 degrees right of the middle
    position.heading(100.4)                         # 78., True, False: degrees from the middle of the view, run, jump
    position.steer(100.4, 78., 6.)                  # from then on she runs that way
    position.move(101.2)                            # until the next frame
"""
import json
import math
import os
from functools import lru_cache

import numpy as np
from alasio.ext import env

from tasks.kibo.kibo import FOCAL_PX as FOCAL
from tasks.map.control.waypoint import MotionModel
from tasks.story.marker import HELD_AXES

FOLDER = 'assets/combat/route'
NO_WAY = 65535
SPOTS = 500
# Scenes with a way that is not known to lead there: Crisis.Stage = auto leaves their stages out. 637: over boulders to
# its second place, half of the simulated walks miss it. 620: live on 12-23 she fell off the edge beside a root on the
# way to the third place, on 12-24 she won there after a fall. 6902: no fight yet, where it goes down is not known. Two
# won fights take a scene out of here, as 10202 and 10405 did for 630 on 12-23.
UNPROVEN = {620, 637, 6902}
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
# How high the marker stands in the view tells how high she is: the ground of the map fits within 3 pixels in the middle
# and 19 at most, 69 m to 9 m from it (12-23, 10405, 38 looks, FOCAL from the game's 60 degrees). Degrees the camera
# looks down, metres it is behind her (and as high as the marker), pixels and metres of ground that are off
PITCH, PITCH_OFF = 4., 1.
CAMERA_BACK = 6.
RISE_OFF = 6.
RISE_GROUND = 0.6
RISE_METRES = 8
# Looks in a row on which hardly a spot has the marker that high: the camera looks another way than thought (a target
# locked on turns it), the degrees are taken from the marker then
RISE_LOOKS = 4
RISE_LEAST = 0.05
# Degrees a second the view turns after her when she runs to its side (12-23, 30 pairs of looks of two dungeon fights:
# -9 to 0, it hardly does)
FOLLOW, FOLLOW_OFF = -4., 5.
# Degrees a drag of the view is off (39 drags of 12-23: 4.5, whatever their size)
TURN_OFF = 5.
# Seconds from an input to the frame that shows it, the way of both through the stream. Not measured, so each spot has
# its own and the turns of the view tell which are right. The age of a frame (frame_age) is not in it
LATE, LATE_OFF, LATE_LEAST = 0.5, 0.2, 0.1
# Seconds after a drag until the view turns and that it turns for (12-22)
TURN_WAIT = 0.2
TURN_SECONDS = 1.
# Seconds she runs on after the joystick is let go: 1.5 m (MotionModel.COAST_RUN)
COAST = MotionModel.COAST_RUN / MotionModel.RUN_SPEED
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
# Metres to a drop that is near, degrees to both sides of the way it counts
EDGE = 10.
EDGE_OFF = 25
# Metres a spot may have moved if she stood
STOOD = 0.8
# Metres back she goes after a stall
BACK = 3.
# Spots that are put somewhere else at each look, within that many metres
SCATTER, SCATTER_METRES = 25, 12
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
    def __init__(self, route, way, like=None, seed=0, by=None):
        """
        Args:
            route (StageRoute):
            way (int): Index of the place she walks to
            by (int | None): Index of a place before it that she walks to first, from the start of the stage. The marker
                is on `way` all the time
            like (StagePosition | None): The one before, for what it learnt of the view and the inputs on their way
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
        self.follow = self.random.normal(FOLLOW, FOLLOW_OFF, SPOTS) if like is None else like.follow
        self.late = (np.maximum(self.random.normal(LATE, LATE_OFF, SPOTS), LATE_LEAST) if like is None
                     else like.late)
        # Degrees the camera looks down
        self.pitch = (self.random.normal(PITCH, PITCH_OFF, SPOTS) if like is None
                      else like.pitch + self.random.normal(0, PITCH_OFF / 2, SPOTS))
        self.pitch_off = 0
        # The joystick: since when, degrees from the middle of the view, metres a second
        self.steers = [(0., 0., 0.)] if like is None else list(like.steers)
        # Drags of the view: when, the degrees of each spot
        self.turns = [] if like is None else list(like.turns)
        # When the last frame was taken, and until when the inputs are in it for each spot
        self.at = 0. if like is None else like.at
        self.until = self.at - self.late
        # The last distance and what each spot had then: she that comes no nearer runs against something, and the spots
        # that do not are where she is
        self.last = 0
        self.before = None
        # The spots at the look before
        self.was = np.zeros((2, SPOTS))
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
        self.speed = self.random.normal(1, 0.15, SPOTS)
        self.was = np.stack([self.x, self.z])
        self.before = None
        self.until = self.at - self.late
        self.aimed = False
        self.track = []
        self.last = 0
        return True

    def onward(self):
        """
        Past the place before: the same spots on the way to the one the marker is on

        Returns:
            StagePosition | None: None if there is no ground of that way round here
        """
        out = StagePosition(self.route, self.way, like=self)
        ground = np.isfinite(out.left(self.x, self.z))
        if ground.mean() < 0.3:
            return None
        pick = self.random.choice(np.flatnonzero(ground), SPOTS)
        for name in ('x', 'z', 'camera', 'speed', 'follow', 'late', 'until', 'pitch', 'was', 'before', 'last',
                     'aimed'):
            setattr(out, name, getattr(self, name))
        out.track = list(self.track)
        out._pick(pick)
        return out

    def back(self):
        """
        Returns:
            float | None: Degrees from the middle of the view to where she came from, None if she did not come far
        """
        x, z = self.x.mean(), self.z.mean()
        for was_x, was_z in reversed(self.track):
            if math.hypot(was_x - x, was_z - z) >= BACK:
                return self._mean(math.atan2(was_x - x, was_z - z) - np.radians(self._view(math.inf)))
        return None

    def free(self, bearing, metres):
        """
        Returns:
            float: Share of the spots with ground all the way in a direction, degrees from the middle of the view
        """
        way = np.radians(self._view(math.inf) + bearing)
        return float(self._clear(self.x, self.z, self.x + np.sin(way) * metres, self.z + np.cos(way) * metres).mean())

    def drop(self, bearing, metres=EDGE):
        """
        Args:
            bearing (float): Degrees from the middle of the view
            metres (float):

        Returns:
            float: Share of the spots with a drop within so many metres that way, EDGE_OFF degrees to both sides
        """
        if self.route.fall is None:
            return 0.
        found = np.zeros(SPOTS, bool)
        for off in (-EDGE_OFF, 0, EDGE_OFF):
            way = np.radians(self._view(math.inf) + bearing + off)
            for far in np.arange(self.route.cell, metres, 2 * self.route.cell):
                i, j, _ = self._cell(self.x + np.sin(way) * far, self.z + np.cos(way) * far)
                found |= self.route.fall[i, j].astype(bool)
        return float(found.mean())

    def stood(self):
        """
        She did not move since the look before: the spots that ran on are not where she is
        """
        far = np.hypot(self.x - self.was[0], self.z - self.was[1])
        weight = np.where(far < STOOD, 1, 0.1)
        self._pick(self.random.choice(SPOTS, SPOTS, p=weight / weight.sum()))

    def _pick(self, pick):
        """
        Only these spots, some of them more than once
        """
        self.x, self.z, self.camera, self.speed = self.x[pick], self.z[pick], self.camera[pick], self.speed[pick]
        self.follow, self.late, self.until = self.follow[pick], self.late[pick], self.until[pick]
        self.pitch, self.was = self.pitch[pick], self.was[:, pick]
        self.turns = [(at, turn[pick]) for at, turn in self.turns]
        if self.before is not None:
            self.before = self.before[pick]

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

    def steer(self, at, bearing, speed):
        """
        Args:
            at (float): When the joystick was put there
            bearing (float): Degrees from the middle of the view
            speed (float): Metres a second, 0 as it was let go
        """
        if not speed:
            at, bearing = at + COAST, self.steers[-1][1]
        # Steered on before she stood still
        self.steers = [steer for steer in self.steers[-20:] if steer[0] < at or not steer[0]] + [(at, bearing, speed)]

    def turn(self, at, degree):
        """
        A drag that ended then turns the view by about as much
        """
        self.turns = self.turns[-5:] + [(at, degree + self.random.normal(0, TURN_OFF, SPOTS))]

    def move(self, at):
        """
        On to the next frame

        Args:
            at (float): When it was taken
        """
        self.at = max(at, self.at)
        until = np.maximum(self.at - self.late, self.until)
        self.x, self.z, self.camera = self._moved(until)
        self.until = until

    def jump(self, bearing):
        """
        She jumps on the run that way: the spots before a gap or a ledge get over it. One of four stays, a jump can fail

        Args:
            bearing (float): Degrees from the middle of the view the joystick points to
        """
        way = np.radians(self._view(math.inf) + bearing + self.random.normal(0, 6, SPOTS))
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

    def _moved(self, until):
        """
        Args:
            until (np.ndarray): The inputs up to then have come to each spot

        Returns:
            tuple: x, z and camera of the spots
        """
        x, z, camera = self.x, self.z, self.camera
        off = self.random.normal(0, 6, SPOTS)
        since, bearings, speeds = (np.array(v) for v in zip(*self.steers))
        seconds = until - self.until
        steps = max(math.ceil(float(seconds.max()) / STEP), 1)
        for step in range(steps):
            begin, end = self.until + seconds * step / steps, self.until + seconds * (step + 1) / steps
            camera = camera + self._turned(begin, end)
            now = np.maximum(np.searchsorted(since, (begin + end) / 2, side='right') - 1, 0)
            if not speeds[now].any():
                continue
            bearing, length = bearings[now], speeds[now] * self.speed * seconds / steps
            camera = camera + self.follow * np.sin(np.radians(bearing)) * (speeds[now] > 0) * seconds / steps
            way = np.radians(camera + bearing + off)
            east, north = np.sin(way) * length, np.cos(way) * length
            # Along a wall: each axis for itself, no further at once than a wall is thick
            parts = max(math.ceil(float(length.max()) / 0.4), 1)
            for _ in range(parts):
                to = x + east / parts
                x = np.where(self._joined(x, z, to, z), to, x)
                to = z + north / parts
                z = np.where(self._joined(x, z, x, to), to, z)
        return x, z, camera

    def _turned(self, begin, end):
        """
        Returns:
            np.ndarray | float: Degrees the drags turn the view between the two times
        """
        return sum(degree * (np.clip((end - at - TURN_WAIT) / TURN_SECONDS, 0, 1)
                             - np.clip((begin - at - TURN_WAIT) / TURN_SECONDS, 0, 1)) for at, degree in self.turns)

    def _view(self, at=None):
        """
        Returns:
            np.ndarray: Where the camera of the spots points then, on the frame by default
        """
        return self.camera if at is None else self.camera + self._turned(self.until, at)

    def _rise(self, bearing):
        """
        Returns:
            np.ndarray: Pixels the marker should stand above the middle of the view
        """
        i, j, _ = self._cell(self.x, self.z)
        ahead = np.hypot(self.x - self.goal[0], self.z - self.goal[2]) * math.cos(math.radians(bearing)) + CAMERA_BACK
        up = self.goal[1] - self.height[i, j]
        sin, cos = np.sin(np.radians(self.pitch)), np.cos(np.radians(self.pitch))
        return FOCAL * (ahead * sin + up * cos) / np.maximum(ahead * cos - up * sin, 1)

    def above(self, right, up):
        """
        Args:
            right, up (float): Pixels from the middle of the view to a marker held at its top

        Returns:
            float: Degrees to the right the place is
        """
        rise = max(float(np.median(self._rise(0))), up)
        return math.degrees(math.asin(np.clip(right / up * rise / FOCAL, -1, 1)))

    def _scatter(self, distance):
        """
        A few spots anew on ground round the others that fits the distance: the real place may have none left
        """
        i, j, _ = self._cell(np.median(self.x), np.median(self.z))
        reach = round(SCATTER_METRES / self.route.cell)
        top, left = max(int(i) - reach, 0), max(int(j) - reach, 0)
        rows, columns = np.nonzero(np.isfinite(self.dist[top:int(i) + reach + 1, left:int(j) + reach + 1]))
        if not len(rows):
            return
        x = self.route.origin[0] + (left + columns + 0.5) * self.route.cell
        z = self.route.origin[2] + (top + rows + 0.5) * self.route.cell
        weight = np.exp(-0.5 * ((self.metres(x, z) - distance) / DISTANCE_STANDING) ** 2)
        if weight.sum() < 0.2:
            return
        pick = self.random.choice(len(x), SCATTER, p=weight / weight.sum())
        self.x[:SCATTER], self.z[:SCATTER] = x[pick], z[pick]
        self.before[:SCATTER] = distance

    def _hidden(self, side):
        """
        Args:
            side (int): Of the view the marker is held on, 1 is right

        Returns:
            np.ndarray: If the spots have the marker out of view too, on that side
        """
        off = np.degrees(np.arctan2(self.goal[0] - self.x, self.goal[2] - self.z)) - self.camera
        off = (off + 180) % 360 - 180
        across = FOCAL * np.tan(np.radians(np.clip(off, -80, 80)))
        seen = np.hypot(across / HELD_AXES[0], self._rise(0) / HELD_AXES[1]) < 0.95
        # Behind her both sides are near
        return ~seen & ((off * side > 0) | (np.abs(off) > 160))

    def look(self, distance, bearing=None, running=False, rise=None, side=0):
        """
        Args:
            distance (int): Metres on the marker, 0 if unread
            bearing (float | None): Degrees from the middle of the view to the marker, None while out of view
            running (bool): If the joystick is held
            rise (float | None): Pixels the marker stands above the middle of the view
            side (int): Of the view it is held on while out of view, 1 is right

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
            if bearing is not None and rise is not None and distance >= RISE_METRES:
                off = (self._rise(bearing) - rise) / math.hypot(RISE_OFF, FOCAL * RISE_GROUND / distance)
                fits = np.exp(-0.5 * off ** 2)
                self.pitch_off = self.pitch_off + 1 if (weight * fits).sum() < RISE_LEAST * weight.sum() else 0
                if self.pitch_off < RISE_LOOKS:
                    weight = weight * (0.1 + fits)
                else:
                    # Next to nothing is lost: these looks told nothing of the ground
                    self.pitch = self.pitch + np.degrees(
                        np.arctan2(rise, FOCAL) - np.arctan2(self._rise(bearing), FOCAL))
                    self.pitch_off = 0
            if side and self.aimed:
                weight = weight * np.where(self._hidden(side), 1, 0.1)
            pick = self.random.choice(SPOTS, SPOTS, p=weight / weight.sum())
            self._pick(pick)
            self.last, self.before = distance, metres[pick]
            x = self.x + self.random.normal(0, 0.25, SPOTS)
            z = self.z + self.random.normal(0, 0.25, SPOTS)
            free = self._joined(self.x, self.z, x, z)
            self.x, self.z = np.where(free, x, self.x), np.where(free, z, self.z)
            self.pitch = self.pitch + self.random.normal(0, 0.1, SPOTS)
            self._scatter(distance)
            self.was = np.stack([self.x, self.z])
        if bearing is not None:
            self.camera = np.degrees(np.arctan2(self.goal[0] - self.x, self.goal[2] - self.z)) - bearing
            self.aimed = True
        self.track.append((float(self.x.mean()), float(self.z.mean())))
        return True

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
        return self._mean(np.arctan2(self.goal[0] - self.x, self.goal[2] - self.z) - np.radians(self._view(math.inf)))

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

    def heading(self, now=None):
        """
        Args:
            now (float | None): She is as much further as she was steered until then, None for where the frame shows her

        Returns:
            tuple[float | None, bool, bool]: Degrees from the middle of the view the way goes on, None if the spots do
                not agree; if it goes straight on for a run; if a jump is due
        """
        x, z, camera = self.x, self.z, self.camera
        if now is not None:
            x, z, _ = self._moved(np.maximum(self.until, now))
            camera = self._view(now + STEER)
        way, jump = self._direction(x, z, camera, AHEAD)
        heading = self._mean(way)
        later = self._mean(self._direction(x, z, camera, AHEAD_RUN)[0])
        straight = heading is not None and later is not None and abs((later - heading + 180) % 360 - 180) < BEND
        return heading, straight, heading is not None and jump.mean() > 0.5

    def __str__(self):
        return (f'({np.median(self.x):.0f}, {np.median(self.z):.0f}) '
                f'+-{math.hypot(self.x.std(), self.z.std()):.0f}m, '
                f'{self.to_go():.0f}m to go')
