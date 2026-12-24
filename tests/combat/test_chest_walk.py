"""
The walk to the chest of a won fight in a small world: a view behind the character, an indicator held on its ellipse
while the chest is out of view, frames that are late, a stream that loses the green chevron, turns of the view that
come out longer or shorter than asked for.

Which way a held indicator is read is not proven for its top and bottom, so the walk has to arrive for each reading.
"""
import math
import random

import pytest

from module.config.config import Config
from tasks.chest.indicator import ChestIndicator
from tasks.combat import chest_goal
from tasks.combat.chest_goal import CombatChestGoal
from tasks.combat.indicator_walk import IndicatorWalk

CHEST_HELD_CENTRE, CHEST_HELD_AXES = IndicatorWalk.centre, IndicatorWalk.axes
chest_held = IndicatorWalk(None, 'chest').is_held
# 60 degrees over the 720 px of its height
FOCAL = 360 / math.tan(math.radians(30))
READINGS = ['projection', 'mirrored', 'angle']


class World:
    """Metres and degrees, the character at (x, y), 0 degrees is north and clockwise is positive"""

    # Seconds of a look, and how late its frame is
    look = 0.45
    late = 0.3
    # Metres to the chest the row 宝箱 shows in
    row = 2.

    def __init__(self, seed, distance, reading, arrows=0.33, rock=0., pitch=12, below=1.5):
        self.rng = random.Random(seed)
        self.now = 1000.
        self.x = self.y = 0.
        self.yaw = self.rng.uniform(-180, 180)
        way = math.radians(self.rng.uniform(-180, 180))
        self.chest = distance * math.sin(way), distance * math.cos(way)
        # A rock half way, off the straight line a little
        self.rock = (self.chest[0] * 0.5 + 0.3, self.chest[1] * 0.5) if rock else None
        self.rock_radius = rock
        self.pitch = pitch
        # Metres from the camera down to the chest
        self.below = below
        self.reading = reading
        self.arrows = arrows
        self.move = None
        self.turning = 0.
        self.past = [(self.now, self.x, self.y, self.yaw)]
        self.farthest = distance
        # (metres, if the chest is out of view) each time the finger steers
        self.steers = []

    @property
    def distance(self):
        return math.dist((self.x, self.y), self.chest)

    def run(self, seconds):
        for _ in range(max(round(seconds / 0.05), 1)):
            self.now += 0.05
            if self.turning:
                step = max(min(self.turning, 9), -9)
                self.yaw += step
                self.turning -= step
            if self.move:
                bearing, speed = self.move
                way = math.radians(self.yaw + bearing)
                x, y = self.x + math.sin(way) * speed * 0.05, self.y + math.cos(way) * speed * 0.05
                solid = [(self.chest, 0.8)] + ([(self.rock, self.rock_radius)] if self.rock else [])
                for (sx, sy), size in solid:
                    # Along the wall, and not at all head-on
                    off = math.dist((x, y), (sx, sy))
                    if off < size:
                        nx, ny = (x - sx) / off, (y - sy) / off
                        into = -(math.sin(way) * nx + math.cos(way) * ny)
                        x, y = (self.x, self.y) if into > 0.85 else (sx + nx * size, sy + ny * size)
                self.x, self.y = x, y
                # The view follows a character that runs across it
                self.yaw += 2 * math.sin(math.radians(bearing))
            self.farthest = max(self.farthest, self.distance)
            self.past.append((self.now, self.x, self.y, self.yaw))

    def project(self, x, y, yaw):
        """
        Returns:
            tuple: Point of the indicator, if it is held
        """
        way = math.radians(yaw)
        east, north = self.chest[0] - x, self.chest[1] - y
        right = east * math.cos(way) - north * math.sin(way)
        ahead = east * math.sin(way) + north * math.cos(way)
        # The camera 4.5 m behind the character
        pitch, ahead_camera, below = math.radians(self.pitch), ahead + 4.5, self.below
        depth = ahead_camera * math.cos(pitch) + below * math.sin(pitch)
        down = below * math.cos(pitch) - ahead_camera * math.sin(pitch)
        (cx, cy), (a, b) = CHEST_HELD_CENTRE, CHEST_HELD_AXES
        if depth > 0.1:
            dx, dy = FOCAL * right / depth, FOCAL * down / depth
            if math.hypot(dx / a, dy / b) < 1:
                return (cx + dx, cy + dy), False
        if self.reading == 'angle':
            # As the marker of a quest: the top is ahead, the bottom behind
            phi = math.atan2(right, ahead)
            ux, uy = math.sin(phi), -math.cos(phi)
        else:
            # The direction it left the view in; behind the camera the height of some games is turned over
            ux, uy = right / a, down / b
            if self.reading == 'mirrored' and depth < 0:
                uy = -uy
            size = math.hypot(ux, uy) or 1
            ux, uy = ux / size, uy / size
        return (cx + a * ux, cy + b * uy), True

    def indicators(self):
        at = self.now - self.late
        _, x, y, yaw = next((p for p in reversed(self.past) if p[0] <= at), self.past[0])
        point, held = self.project(x, y, yaw)
        point = tuple(round(v + self.rng.uniform(-1, 1)) for v in point)
        side = ''
        if held and self.rng.random() < self.arrows:
            side = 'right' if point[0] >= 640 else 'left'
        return [ChestIndicator(point, round(math.dist((x, y), self.chest)), side)]


class WorldStick:
    def __init__(self, world):
        self.world = world
        self.camera = 0.
        self.point = None

    def steer(self, bearing, run=False, radius=None):
        self.point = (1, 1)
        self.run = run
        world = self.world
        world.steers.append((world.distance, world.project(world.x, world.y, world.yaw)[1]))
        world.move = (bearing - self.camera, 6. if run else 3.)

    def release(self):
        self.point = None
        self.world.move = None

    def hold(self, bearing, seconds, run=False):
        self.steer(bearing, run)
        self.world.run(seconds)
        self.release()

    def camera_turn(self, degree):
        self.world.turning += degree * self.world.rng.uniform(0.6, 1.4)
        self.camera = degree
        self.world.run(0.2)

    def jump(self):
        self.world.jump = self.world.now + 0.8
        self.world.run(0.05)


def walk(monkeypatch, world, walker=CombatChestGoal, module=chest_goal):
    """
    Returns:
        str: 'interact' or 'timeout'
    """
    monkeypatch.setattr('time.perf_counter', lambda: world.now)
    monkeypatch.setattr('time.time', lambda: world.now)
    monkeypatch.setattr(module, 'chest_indicators', lambda main: world.indicators())

    class Device:
        def stuck_record_clear(self):
            pass

    main = walker(config=Config('template', task='Dungeon'), device=Device())
    main.__dict__['joystick'] = WorldStick(world)
    main.appear = main.appear_then_click = lambda *args, **kwargs: world.distance <= world.row
    main.combat_chest_reset()
    for _ in range(1000):
        world.run(world.look)
        result = main.combat_chest_step()
        if result in ('interact', 'timeout'):
            return result
    raise AssertionError('the walk does not end')


def approach(monkeypatch, world, seconds=100):
    """
    The walk to the marker of 前往调查 in the same world

    Returns:
        float: Seconds until the character stands at the place, None if she never did
    """
    from tasks.combat import marker_walk
    monkeypatch.setattr('time.perf_counter', lambda: world.now)
    monkeypatch.setattr('time.time', lambda: world.now)
    # Its ellipse is 3 px higher than the one of the chest
    monkeypatch.setattr(marker_walk, 'dungeon_marker', lambda image: next(
        ChestIndicator((c.point[0], c.point[1] - 3), c.distance) for c in world.indicators()))

    class Main(marker_walk.ApproachWalk):
        device = type('Device', (), {'image': None})
        _progress_time = 0.

        def appear(self, asset, **kwargs):
            return False

    main = Main()
    main.joystick = WorldStick(world)
    main.approach_walk_reset()
    start = world.now
    while world.now - start < seconds:
        world.run(world.look)
        assert main.approach_walk_step()
        if world.distance <= world.row:
            return world.now - start
    return None


class TestApproach:
    @pytest.mark.parametrize('reading', READINGS)
    @pytest.mark.parametrize('distance', [14, 19, 42])
    def test_arrives(self, monkeypatch, reading, distance):
        for seed in range(15):
            world = World(seed, distance, reading)
            assert approach(monkeypatch, world), seed
            assert world.farthest <= distance + 4, seed


class TestWorld:
    @pytest.mark.parametrize('reading', READINGS)
    @pytest.mark.parametrize('distance', [3, 6, 12, 24])
    def test_arrives(self, monkeypatch, reading, distance):
        for seed in range(25):
            world = World(seed, distance, reading)
            assert walk(monkeypatch, world) == 'interact', seed
            assert world.now < 1045, seed
            # Never far away from a chest that was near
            assert world.farthest <= distance + 4, seed

    @pytest.mark.parametrize('arrows', [0, 1])
    def test_chevron_or_not(self, monkeypatch, arrows):
        for seed in range(25):
            assert walk(monkeypatch, World(seed, 10, 'projection', arrows=arrows)) == 'interact', seed

    def test_round_a_rock(self, monkeypatch):
        for seed in range(25):
            assert walk(monkeypatch, World(seed, 14, 'projection', rock=1.2)) == 'interact', seed


    @pytest.mark.parametrize('reading', READINGS)
    @pytest.mark.parametrize('distance', [3, 12, 24])
    def test_slow_looks(self, monkeypatch, reading, distance):
        # 12-22 on a busy host: 2.6 s a look, she ran past the chest between two of them until the time was up
        for seed in range(15):
            world = World(seed, distance, reading)
            world.look, world.late = 2.5, 2.3
            assert walk(monkeypatch, world) == 'interact', seed
            assert world.farthest <= distance + 4, seed

    def test_round_a_wide_wall(self, monkeypatch):
        for seed in range(15):
            assert walk(monkeypatch, World(seed, 26, 'projection', rock=8)) == 'interact', seed

    @pytest.mark.parametrize('reading', READINGS)
    @pytest.mark.parametrize('view', [{'pitch': 25}, {'below': -1.5}, {'below': 5.5}])
    def test_never_in_view(self, monkeypatch, reading, view):
        # A steep view, a chest up on a ledge or far below: held whatever way the view turns
        for seed in range(15):
            world = World(seed, 12, reading, **view)
            assert walk(monkeypatch, world) == 'interact', seed
            assert world.farthest <= 16, seed

    def test_never_in_view_behind_a_rock(self, monkeypatch):
        for seed in range(15):
            assert walk(monkeypatch, World(seed, 14, 'projection', pitch=25, rock=1.2)) == 'interact', seed


class TestHeld:
    @pytest.mark.parametrize('degree', range(0, 360, 15))
    def test_on_the_ellipse_without_a_chevron(self, degree):
        (cx, cy), (a, b) = CHEST_HELD_CENTRE, CHEST_HELD_AXES
        phi = math.radians(degree)
        point = round(cx + a * math.sin(phi)), round(cy - b * math.cos(phi))
        assert chest_held(ChestIndicator(point, 9))

    @pytest.mark.parametrize('point', [
        (1052, 381), (230, 317), (298, 229), (934, 200), (706, 133), (1016, 265), (242, 435), (440, 158)])
    def test_logged_without_a_chevron(self, point):
        # Cloud client, 12-22: the character walked by these as if the chest was in view, up to 32 m away from it
        assert chest_held(ChestIndicator(point, 32))

    def test_in_view(self):
        # JP, 12-22: in view near the edge of it
        assert not chest_held(ChestIndicator((1013, 386), 6))
        assert not chest_held(ChestIndicator((640, 300), 6))


def test_running_out_is_not_standing(monkeypatch):
    # Looks every 0.1 s on which the chest hardly moves: she stands from the first frame on that is late enough
    now = [100.]
    monkeypatch.setattr('time.time', lambda: now[0])
    monkeypatch.setattr('time.perf_counter', lambda: now[0])
    device = type('Device', (), {'frame_time': 0.})()
    walk = IndicatorWalk(type('Main', (), {'device': device, 'joystick': None})(), 'chest')
    walk.unsettle()
    settled = []
    for _ in range(8):
        now[0] += 0.1
        device.frame_time = now[0] - 0.05
        walk.step_settle(ChestIndicator((640, 300), 9))
        settled.append(not walk.settling)
    assert settled.index(True) == 7
