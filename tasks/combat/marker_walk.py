"""
The blue marker a dungeon puts on the place to go next (the icon of QuestType 2, a blue trefoil, with the distance
under it: 使用传送阵，继续前进 in 入门训练, live 12-17 "19m" at (224, 367)). Held on the ellipse round the view with
a chevron when the place is out of view, as the gold star of 星之旅谣 (tasks/story/marker.py).

    marker = dungeon_marker(self.device.image)      # QuestMarker((773, 361), 10m) or None
    self.marker_walk_step()                         # one look of the walk: steer at it

The walk is closed-loop like StoryQuest's story_walk_marker: a look, a steer at the marker's bearing, the joystick
kept down between looks; the steps of a fight by hand call it once per look.
"""
import math
import time
from dataclasses import dataclass
from functools import cached_property, lru_cache

import cv2
import numpy as np
from alasio.logger import logger

from assets.combat.objective.asset import INTERACT_DUNGEON_ROW
from tasks.combat.indicator_walk import (
    WALK_NEAR, WALK_RUN_SPEED, WALK_TURN_MIN, WALK_TURN_SECONDS, IndicatorWalk, view_bearing)
from tasks.combat.stage_route import StagePosition, StageRoute
from tasks.story.marker import (
    HELD_AXES, HELD_CENTRE, HELD_TOP, MARKER_EXCLUDE, MarkerIcon, QuestMarker, marker_distance)

# The marker's icon: QuestType 2 (长路余音), the blue trefoil
DUNGEON_MARKER_TYPE = 2
# Blue of its glow; blobs (dilated 5 px) of this many pixels at least, this wide and high: 298-480 px and 20-28 px on
# 13 frames, meadows and crystals give up to 90 blobs a frame of other sizes and each costs a match
BLUE_AREA = 200
BLUE_SIZE = (14, 40)
# A blue area of this many pixels is the sky, a marker before it is one with it: 822 of 1,900 pixels round it are as
# blue as its glow (12-23, 10402: 15 m ahead in full view and not seen for 100 s)
SKY_AREA = 5000
# Where the icon itself is looked for then, at half the size, and the best places that are looked at in full
SKY_VIEW = (82, 90, 1100, 650)
SKY_PLACES = 3
# 0.60-0.78 on the captures of 12-17, the scene below 0.5
DUNGEON_MARKER_SIMILARITY = 0.55
# Arrived: the place's own effect hides the marker within ~2 m (a 传送阵 at 1 m)
MARKER_ARRIVE = 2
# A marker held below this is behind her: the dungeon draws it at the bottom edge with a chevron down (live 12-17:
# "38m" at (578, 590)), below the ellipse of tasks/story/marker.py
BEHIND_Y = 545
# 前往调查: the interaction row is tapped this near to the place only
APPROACH_ROW_METRES = 4
# Seconds the goal may be unread on the way, seconds without its marker before another view
APPROACH_GOAL_LOST = 1.5
APPROACH_SEEK = 2
# Metres further than on the last look: the marker is the one of the next place
APPROACH_NEXT = 12
# Distances: the most a dungeon has, metres two reads may differ standing, metres a second and the seconds they count
# for, looks that have to agree on a value that does not follow from the last one
DISTANCE_MOST = 300
DISTANCE_SLACK = 3
DISTANCE_SPEED = 9
DISTANCE_SECONDS = 2
DISTANCE_AGREE = 4
# On the way of a stage: seconds a frame is late, seconds she runs on with the marker out of view, degrees off the
# middle from which the view turns to it on the run, metres of the way and seconds: less in that time with the metres on
# the marker unchanged is stuck, times that is tried before the walk goes straight at the marker
ROUTE_LATE = 0.5
ROUTE_BLIND = 1.5
ROUTE_AIM = 15
ROUTE_STILL = 3
ROUTE_STILL_SECONDS = 3
ROUTE_STUCK = 5
# Seconds between two jumps where the way goes over a gap
ROUTE_JUMP = 1.
# Seconds between two looks from which the walks of the simulation miss places: logged, so that a slow host can be told
# from a wrong way
WALK_GAP_SLOW = 2.
# Within this many metres the walk goes in short steps of this many seconds
NEAR = 5
NEAR_STEP = 0.3
NEAR_SECONDS_PER_METRE = 0.45
# Near and further to the side than this: the view turns to it first
NEAR_AIM = 8
# Held round the view: the band of the ellipse, wider than the story's
HELD_BAND_WIDE = (0.9, 1.3)


def marker_bearing(marker):
    """
    Returns:
        float: Degrees from the view to the marker's place, positive to the right: its angle on the screen ahead, or
            where it is held round the view (the ellipse of tasks/story/marker.py, wider here: 1.07 at (247, 438) on
            12-17), a marker at the bottom edge behind her
    """
    x, y = marker.point
    (cx, cy), (a, b) = HELD_CENTRE, HELD_AXES
    right, up = (x - cx) / a, (cy - y) / b
    if y >= BEHIND_Y:
        side = 1. if x >= cx else -1.
        return side * (180. - min(abs(right), 1.) * 90.)
    if y >= HELD_TOP and HELD_BAND_WIDE[0] <= math.hypot(right, up) <= HELD_BAND_WIDE[1]:
        return math.degrees(math.atan2(right, up))
    return marker.bearing


def blue_blobs(image):
    """
    Returns:
        tuple[list[tuple[float, float]], bool]: Centres of the blue glows on the view, the HUD left out; if there is
            blue sky
    """
    r, g, b = (image[..., k].astype(np.int16) for k in range(3))
    mask = ((b > 200) & (g > 150) & (r < 190) & (b - r > 50)).astype(np.uint8)
    for x1, y1, x2, y2 in MARKER_EXCLUDE:
        mask[y1:y2, x1:x2] = 0
    mask = cv2.dilate(mask, np.ones((5, 5), np.uint8))
    count, _, stats, centres = cv2.connectedComponentsWithStats(mask, 8)
    out = []
    sky = False
    for k in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[k])
        sky = sky or area >= SKY_AREA
        low, high = BLUE_SIZE
        if area >= BLUE_AREA and low <= w <= high and low <= h <= high:
            out.append((float(centres[k][0]), float(centres[k][1])))
    return out, sky


@lru_cache(maxsize=1)
def _half_icons():
    """
    Returns:
        list[tuple]: Of each size of the icon its half as RGB and mask, and its offset
    """
    out = []
    for rgb, mask, offset in MarkerIcon.of(DUNGEON_MARKER_TYPE).templates:
        size = rgb.shape[1] // 2, rgb.shape[0] // 2
        half = (cv2.resize(mask, size, interpolation=cv2.INTER_AREA) > 0).astype(np.uint8)
        out.append((cv2.resize(rgb, size, interpolation=cv2.INTER_AREA), half, offset))
    return out


def sky_marker(image):
    """
    The marker by its icon alone, 0.6 s: only where the sky hides its glow.

    Returns:
        QuestMarker | None:
    """
    icon = MarkerIcon.of(DUNGEON_MARKER_TYPE)
    x1, y1, x2, y2 = SKY_VIEW
    view = cv2.resize(image[y1:y2, x1:x2], ((x2 - x1) // 2, (y2 - y1) // 2), interpolation=cv2.INTER_AREA)
    best = 0., None
    for rgb, mask, (dx, dy) in _half_icons():
        h, w = rgb.shape[:2]
        result = cv2.matchTemplate(view, rgb, cv2.TM_CCOEFF_NORMED, mask=mask)
        # Even sky has no variance: the match is not a number there, or a huge one
        result[~np.isfinite(result) | (result > 1.01)] = 0
        for _ in range(SKY_PLACES):
            _, _, _, (x, y) = cv2.minMaxLoc(result)
            point = x1 + 2 * (x + w / 2) + dx, y1 + 2 * (y + h / 2) + dy
            best = max(best, icon.match(image, point, radius=5), key=lambda found: found[0])
            result[max(y - 6, 0):y + 7, max(x - 6, 0):x + 7] = 0
    similarity, point = best
    if similarity < DUNGEON_MARKER_SIMILARITY:
        return None
    return QuestMarker(point=point, distance=0, similarity=similarity)


def dungeon_markers(image):
    """
    Returns:
        list[QuestMarker]: The blue markers on this frame
    """
    icon = MarkerIcon.of(DUNGEON_MARKER_TYPE)
    out = []
    blobs, sky = blue_blobs(image)
    for blob in blobs:
        similarity, point = icon.match(image, blob)
        if similarity < DUNGEON_MARKER_SIMILARITY:
            continue
        if any(math.dist(point, m.point) < 20 for m in out):
            continue
        out.append(QuestMarker(point=point, distance=0, similarity=similarity))
    if not out and sky and (marker := sky_marker(image)):
        out.append(marker)
    for marker in out:
        marker.distance = marker_distance(image, marker.point)
    return out


def dungeon_marker(image):
    """
    Returns:
        QuestMarker | None: The nearest blue marker on this frame
    """
    markers = dungeon_markers(image)
    if not markers:
        return None
    return min(markers, key=lambda m: (m.distance <= 0, m.distance, -m.similarity))


@dataclass
class MarkerPoint:
    """The marker for IndicatorWalk, that tells by the place on its own ellipse if it is held"""
    point: tuple
    distance: int
    side: str = ''


class DistanceReader:
    """
    Metres on the marker, misreads left out: 43 was read as 4, 0, 225, 344 and 27861 on 12-23, and each of them was
    walked by. A value that her speed allows since the last one counts, any other only when the looks after it agree.
    """
    def __init__(self):
        self.value = 0
        self.time = 0.
        self.other = 0
        self.count = 0

    def read(self, value):
        """
        Args:
            value (int): As read, 0 if unread

        Returns:
            int: The value if it counts, 0 otherwise
        """
        now = time.time()
        if not 0 < value <= DISTANCE_MOST:
            return 0
        reach = DISTANCE_SLACK + DISTANCE_SPEED * min(now - self.time, DISTANCE_SECONDS)
        if not self.value or abs(value - self.value) > reach:
            self.count = self.count + 1 if abs(value - self.other) <= DISTANCE_SLACK else 1
            self.other = value
            if self.count < (DISTANCE_AGREE if self.value else 2):
                return 0
        self.value, self.time = value, now
        self.count = 0
        return value


class ApproachWalk:
    """
    Mixin of Combat: the goal 前往调查 of a fight by hand is walked to by its blue marker, on the way of the stage where
    the client's data has one (tasks/combat/stage_route.py), straight at the marker elsewhere.

    12-22: 危机讨伐 V and VI put it behind her after the first wave, 19 m and 42 m away. She ran straight ahead until
    the fight was left without progress, at 59 m. 12-23: the last of four places was behind a wall.
    """
    # Dungeon id of the stage, for its way
    combat_dungeon = None

    _approach_seen = 0.
    _approach_goal = 0.
    # The place she walks to, and the metres to it on the last look
    _approach_way = None
    _approach_distance = 0
    _approach_reader = None
    _approach_position = None
    _approach_follow = None
    _approach_last_look = 0.
    # Degrees and metres a second of the joystick, now and on the look before
    _approach_stick = _approach_before = (0., 0.)
    # The marker in view last, since when she comes no nearer, times she was stuck
    _approach_aimed = 0.
    # The side the marker was on last, 1 is right: where to look for it once it is gone
    _approach_side = 1
    _approach_turned = 0.
    _approach_still = None
    _approach_stuck = 0
    _approach_jumped = 0.
    # Time of the last look, seconds between the looks of this walk
    _approach_looked = 0.
    _approach_gaps = ()

    @cached_property
    def _approach_walk(self):
        walk = IndicatorWalk(self, 'place to investigate')
        # Its icon is drawn 3 px higher than the one of a chest: 0.989-1.006 on 13 frames
        walk.centre = (638, 361)
        walk.band = 0.015
        return walk

    def approach_walk_begin(self):
        """
        At the start of a fight
        """
        self._approach_way = None
        self._approach_distance = 0
        self.approach_walk_reset()

    def approach_walk_reset(self):
        self._approach_seen = 0.
        self._approach_goal = 0.
        self._approach_reader = None
        self._approach_position = None
        self._approach_last_look = 0.
        self._approach_stick = self._approach_before = (0., 0.)
        self._approach_aimed = 0.
        self._approach_still = None
        self._approach_stuck = 0
        self._approach_looked = 0.
        self._approach_gaps = []
        self._approach_walk.reset()

    def is_approach_goal(self):
        """
        Returns:
            bool: If the goal is 前往调查; on the way it stays so while unread for less than APPROACH_GOAL_LOST
        """
        now = time.time()
        if self.is_combat_approach():
            self._approach_goal = now
            return True
        return bool(self._approach_seen) and now - self._approach_goal < APPROACH_GOAL_LOST

    def approach_walk_end(self):
        """
        The goal is another one: no finger stays on the joystick
        """
        if self._approach_seen:
            self.joystick.release()
            if gaps := sorted(self._approach_gaps):
                logger.attr('ApproachWalk', {
                    'looks': len(gaps) + 1, 'gap_p50': round(gaps[len(gaps) // 2], 2),
                    'gap_max': round(gaps[-1], 2), 'slow': sum(gap > WALK_GAP_SLOW for gap in gaps),
                    'seconds': round(sum(gaps), 1), 'stuck': self._approach_stuck})
            self.approach_walk_reset()

    def approach_walk_step(self):
        """
        One look of the walk to the place to investigate.

        Returns:
            bool: False if no marker was seen since the goal shows, nothing is done then

        Pages:
            in: dungeon HUD, is_combat_approach()
        """
        now = time.time()
        self._approach_walk.look()
        marker = dungeon_marker(self.device.image)
        if marker is None and not self._approach_seen:
            return False
        if marker is None:
            distance = 0
        else:
            if self._approach_reader is None:
                self._approach_reader = DistanceReader()
            distance = marker.distance = self._approach_reader.read(marker.distance)
        near = distance or (self._approach_distance if self._approach_position is not None else 0)
        if self.appear(INTERACT_DUNGEON_ROW) and 0 < near <= APPROACH_ROW_METRES:
            self.joystick.release()
            if self.appear_then_click(INTERACT_DUNGEON_ROW, interval=2):
                logger.info('Place to investigate: its interaction row')
            return True
        if marker is None:
            # Hidden behind an effect or a button: stand, then another view
            self.joystick.release()
            if now - self._approach_seen > APPROACH_SEEK:
                logger.info('No marker of the place to investigate on screen, look around')
                # On to the side it was on: 12-23 a turn to the right each time took the view away from it again
                self._approach_walk.turn_view(60 * self._approach_side)
                self._approach_seen = now
            return True
        self._approach_seen = now
        if self._approach_looked:
            gap = now - self._approach_looked
            self._approach_gaps.append(gap)
            if gap > WALK_GAP_SLOW:
                logger.warning(f'Look {len(self._approach_gaps) + 1} of the walk {gap:.1f}s after the one before, '
                               f'the host is slow')
        self._approach_looked = now
        held = self._approach_walk.is_held(target := MarkerPoint(marker.point, distance))
        self._approach_side = 1 if marker.point[0] >= self._approach_walk.centre[0] else -1
        logger.attr('Approach', f'({marker.point[0]:.0f}, {marker.point[1]:.0f}), {distance or "?"}m'
                                f'{" held" if held else ""}')
        if distance:
            if self._approach_position is None:
                self._approach_begin_way(distance)
            self._approach_distance = distance
        if self._approach_position and self._approach_route_step(target, held):
            return True
        self._approach_walk.step(target)
        return True

    """
    On the way of the stage
    """

    def _approach_begin_way(self, distance):
        """
        The marker came or came back: the same place as before, or the next one after a fight
        """
        self._approach_position = False
        route = StageRoute.of(self.combat_dungeon) if self.combat_dungeon else None
        if route is None:
            return
        if self._approach_way is None:
            self._approach_way = 0
        elif distance > self._approach_distance + APPROACH_NEXT:
            self._approach_way += 1
        if self._approach_way >= len(route.places):
            logger.warning(f'More places than the {len(route.places)} of scene {route.scene}')
            return
        position = StagePosition(route, self._approach_way, follow=self._approach_follow)
        if not position.start(distance):
            logger.info(f'Place {self._approach_way + 1} of scene {route.scene}: no way known from {distance}m, '
                        f'straight at its marker')
            return
        logger.attr('StageRoute', f'scene {route.scene}, place {self._approach_way + 1} of {len(route.places)}, '
                                  f'{position}')
        self._approach_position = position

    def _approach_route_step(self, target, held):
        """
        Returns:
            bool: False if the walk straight at the marker takes this look
        """
        position, joystick, walk = self._approach_position, self.joystick, self._approach_walk
        self._approach_follow = position.follow
        now = time.time()
        running = joystick.point is not None
        if self._approach_last_look:
            # What the frame shows went on by the last but one steer until the frame before was that late
            seconds = min(now - self._approach_last_look, 3)
            for (bearing, speed), part in ((self._approach_before, min(seconds, ROUTE_LATE)),
                                           (self._approach_stick, max(seconds - ROUTE_LATE, 0))):
                if speed and part:
                    position.move(bearing, speed, part)
        self._approach_last_look = now
        self._approach_before = self._approach_stick
        self._approach_stick = self._approach_stick if running else (0., 0.)
        turning = now - self._approach_turned < WALK_TURN_SECONDS
        bearing = None if held else view_bearing(target)
        # While the view is on its way the marker tells where it was, the steps from here on need where it will be
        if not position.look(target.distance, None if turning else bearing, running=running):
            logger.info(f'No spot of the way fits {target.distance}m, look where she is again')
            joystick.release()
            self._approach_stuck += 1
            if self._approach_stuck > ROUTE_STUCK or not position.start(target.distance, anywhere=True):
                return self._approach_leave_way()
            walk.unsettle()
            return True
        if target.distance and target.distance <= WALK_NEAR:
            return False
        if held and not (turning and running):
            self._approach_still = None
            if running and now - self._approach_aimed < ROUTE_BLIND:
                # The way leads past the marker: on for a moment, the direction of the view is still known
                if not turning and (turn := self._approach_turn_view(position.marker())):
                    self._approach_steer(self._approach_stick[0] - turn, self.joystick.run)
                return True
            if running:
                walk.stand()
                return True
            if walk.settling:
                walk.step_settle(target)
                if walk.settling:
                    return True
            # Out of view by the turns of the run: back by as much as the spots say, by its side if that fails
            turn = position.marker() if self._approach_aimed and not walk.turned else None
            if turn is None or abs(turn) < WALK_TURN_MIN or (turn > 0) != (target.point[0] >= walk.centre[0]):
                walk.step(target)
                return True
            walk.turned += abs(turn)
            walk.turn_view(turn)
            position.turn(turn)
            return True
        self._approach_aimed = now
        if not running and walk.settling:
            # After a turn: until the view stands still
            walk.step_settle(target)
            if walk.settling:
                return True
            position.look(0, bearing)
        still, left = self._approach_still, position.to_go()
        if running and still and abs(still[0] - target.distance) <= 1 and still[1] - left < ROUTE_STILL:
            if now - still[2] > ROUTE_STILL_SECONDS:
                self._approach_stuck += 1
                self._approach_still = None
                if self._approach_stuck > ROUTE_STUCK:
                    return self._approach_leave_way()
                side = 60 if self._approach_stuck % 2 else -60
                logger.info(f'Stuck on the way at {target.distance}m, over it')
                joystick.jump()
                joystick.hold(self._approach_stick[0] + side, 0.8, run=True)
                position.start(target.distance, anywhere=self._approach_stuck > 2)
                walk.unsettle()
                return True
        else:
            self._approach_still = (target.distance, left, now)
        heading, run, jump = position.heading(*self._approach_stick, ROUTE_LATE)
        if heading is None:
            # The spots do not agree on a way yet: at the marker, the distances of the next looks tell
            heading = bearing or 0.
        logger.attr('Way', f'{position}, {heading:.0f} deg')
        walk.turned = 0
        turn = 0. if turning else self._approach_turn_view(bearing)
        self._approach_steer(heading - turn, run or jump)
        if jump and now - self._approach_jumped > ROUTE_JUMP:
            joystick.jump()
            position.jump(heading - turn)
            self._approach_jumped = now
        return True

    def _approach_steer(self, bearing, run):
        self.joystick.camera = 0.
        self.joystick.steer(bearing, run=run)
        self._approach_stick = bearing, WALK_RUN_SPEED if run else WALK_RUN_SPEED / 2

    def _approach_turn_view(self, bearing):
        """
        On the run: the view back to the marker before it leaves it, the finger stays on the joystick

        Returns:
            float: Degrees turned
        """
        if bearing is None or abs(bearing) < ROUTE_AIM:
            return 0.
        self.joystick.camera = 0.
        self.joystick.camera_turn(bearing)
        self._approach_position.turn(bearing)
        self._approach_turned = time.time()
        return bearing

    def _approach_leave_way(self):
        logger.info('The way of the stage does not lead on, straight at the marker')
        self._approach_position = False
        self._approach_walk.reset()
        return False


class MarkerWalk:
    """Mixin of a fight (CombatState: self.joystick)"""
    _marker_last = None

    def marker_walk_reset(self):
        self._marker_last = None

    def marker_walk_step(self, arrive=MARKER_ARRIVE):
        """
        One look of the walk to the blue marker: steer at it, run while it is far.

        Returns:
            str: 'walk' if steering at a marker, 'near' / 'arrive' stepping at it within NEAR / `arrive`, 'interact' if
                its interaction row was tapped, 'lost' if none is on screen (a step ahead where it was last)
        """
        joystick = self.joystick
        if self.appear(INTERACT_DUNGEON_ROW):
            # In range of the place: its row takes her on, 下一阶段 at a 传送阵, 结束教程 at the end of a lesson
            # (live 12-17: standing in it does nothing)
            joystick.release()
            if self.appear_then_click(INTERACT_DUNGEON_ROW, interval=2):
                logger.info('Dungeon marker: its interaction row')
            return 'interact'
        if joystick.turning:
            return 'near'
        marker = dungeon_marker(self.device.image)
        if marker is None:
            joystick.camera = 0.
            last = self._marker_last
            joystick.hold(last.bearing if last is not None else 0., 0.6, run=False)
            return 'lost'
        self._marker_last = marker
        logger.attr('DungeonMarker', marker)
        bearing = marker_bearing(marker)
        joystick.camera = 0.
        if marker.distance and marker.distance <= NEAR:
            # Near: aim the view at it, then a straight walk of its distance (a steer held turns the view round the
            # place and circles it, live 12-17: round a 传送阵 at 1-4 m for minutes). Its middle is what takes her
            joystick.release()
            if abs(bearing) > NEAR_AIM:
                joystick.camera_turn(bearing)
                return 'near'
            joystick.hold(0., max(marker.distance * NEAR_SECONDS_PER_METRE, NEAR_STEP), run=False)
            return 'arrive' if marker.distance <= arrive else 'near'
        joystick.steer(bearing, run=marker.distance > 8 or not marker.distance)
        return 'walk'

    def marker_walk_release(self):
        self.joystick.release()
