"""Choose the first search pan for known Fris views. Never infer a launch angle."""
import math
import time
from dataclasses import dataclass

import cv2
import numpy as np

from module.base.lang import game_lang
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.race_fris_cone import _inner_cone
from tasks.map.resource.resource import angle_diff, bearing

# Degrees of one turn of the search for the barrels
SWEEP = 49.


def _scene(image):
    return cv2.cvtColor(image[120:364, 160:1110], cv2.COLOR_RGB2GRAY)


def _same_view(before, current):
    """The distant skyline must survive the change from character to armadillo."""
    matches = []
    for y in (36, 86, 136):
        for x in (30, 130, 230, 330, 530, 630, 730, 830):
            part = before[y:y+44, x:x+66]
            if part.std() < 9.:
                continue
            area = current[y-18:y+82, x-24:x+90]
            _, score, _, (u, v) = cv2.minMaxLoc(cv2.matchTemplate(area, part, cv2.TM_CCOEFF_NORMED))
            if score >= .78 and abs(u-24) <= 13 and abs(v-18) <= 28:
                matches.append((x, y, score))
    return (len(matches) >= 4 and len({y for _, y, _ in matches}) >= 2
            and max(x for x, _, _ in matches) - min(x for x, _, _ in matches) >= 200
            and sum(score >= .86 for _, _, score in matches) >= 2)


def _hedge_view(before, current):
    """PL20009. The nearby wall moves more than the distant arch during transformation."""
    for x, y, dx, dy in ((84, 44, 24, 32), (144, 80, 54, 54), (564, 8, -18, 3),
                         (804, 8, -2, 1), (804, 44, -2, 1), (804, 116, -18, 7)):
        tile = before[y:y+34, x:x+45]
        if tile.std() < 9.:
            return False
        strip = current[y-8:y+100, x-24:x+120]
        _, score, _, (u, v) = cv2.minMaxLoc(cv2.matchTemplate(strip, tile, cv2.TM_CCOEFF_NORMED))
        if not score >= .86 or abs(u - 24 - dx) > 3 or abs(v - 8 - dy) > 3:
            return False
    return True


@dataclass
class _Opening:
    board: int
    requested: float
    stamp: float
    sky: np.ndarray
    first: np.ndarray | None = None
    hedge: bool = False

    def observe(self, image):
        from tasks.explore.minigames.bowling import _rear_view

        check = _hedge_view if self.hedge else _same_view
        if (not 0. < time.monotonic() - self.stamp <= 22. or not _rear_view(image)
                or not check(self.sky, _scene(image))):
            self.first = None
            return None
        scene = image[230:560:5, 100:1170:5]
        if self.first is not None and np.count_nonzero(cv2.absdiff(self.first, scene).max(axis=2) > 15) >= 10:
            return self.requested
        self.first = scene.copy()
        return None


def remember_opening(ui, spec, fix):
    """Call on the same fresh local fix as the second verified transformation row."""
    if (spec.id not in (20009, 20203) or game_lang() != 'cn' or spec.plane != 101000
            or spec.type != 19 or spec != minigame_spec(spec.id) or not fix.local
            or fix.plane != spec.plane or fix.position is None or getattr(fix, 'camera', None) is None
            or not (fix.similarity >= .92 and fix.inlier >= .54)
            or not all(map(math.isfinite, (*fix.position, fix.camera)))):
        return
    image = ui.device.image
    if getattr(image, 'shape', None) != (720, 1280, 3) or image.dtype != np.uint8:
        return
    angle = _inner_cone(ui.minimap, image, fix)
    if angle is None or not abs(angle_diff(angle, fix.camera)) <= 4.:
        return
    # 07:16: four 49° sweeps carried the pasture view from 52° to
    # about 251° (the two triangles at +39°). Stop one sweep earlier
    # and keep two ordinary searches in reserve. The treeline starts
    # 84° from the course. Its fourth sweep hid the challenge HUD.
    start, = spec.objects_by_tag('start')
    barrels = spec.objects_by_tag('blq')
    if len(barrels) != 6 or any(o.spawner != 6021640 for o in barrels):
        return
    centre = tuple(sum(spec.object_world_pos(o)[i] for o in barrels) / 6 for i in range(2))
    direction = bearing(spec.object_world_pos(start), centre)
    if spec.id == 20203:
        origin, expected = (393.2, 289.82), 52.
        # Two groups, offset from the middle by 8° on either side.
        turn = angle_diff(direction, angle) + 8. - 2 * SWEEP
    elif (math.dist(fix.position, (99.68, 812.86)) <= .26 and abs(angle_diff(angle, 344.)) <= 2.5
          and abs(angle_diff(fix.camera, 344.)) <= 2.5):
        # 00:13:21. The first sweep passed the barrels between frames.
        turn = angle_diff(direction, angle)
        if 18.5 <= turn <= 24.:
            ui._bowling_opening = _Opening(spec.id, turn, time.monotonic(), _scene(image), hedge=True)
        return
    elif (math.dist(fix.position, (98.22, 813.69)) <= .30
          and abs(angle_diff(angle, 81.)) <= 3. and abs(angle_diff(fix.camera, 81.)) <= 3.):
        # 21:55:23: the initial view faced the hay bale and city at
        # 81°. A positive sweep took the field behind the large tree.
        turn = angle_diff(direction, angle)
        if -79.5 <= turn <= -71.:
            ui._bowling_opening = _Opening(spec.id, turn, time.monotonic(), _scene(image))
        return
    elif math.dist(fix.position, (99.67, 812.23)) <= .35:
        # 19:02: the approach from the south faces 27°. A right
        # sweep would turn away from the barrels at 5.6° into the trees.
        turn = angle_diff(direction, angle)
        if (abs(angle_diff(angle, 27.)) > 4. or abs(angle_diff(fix.camera, 27.)) > 4.
                or not -25.5 <= turn <= -17.):
            return
        ui._bowling_opening = _Opening(spec.id, turn, time.monotonic(), _scene(image))
        return
    else:
        origin, expected = (98.24, 813.79), 281.
        turn = angle_diff(direction, angle)
    if (math.dist(fix.position, origin) > .55 or abs(angle_diff(angle, expected)) > 6.
            or not 59.5 <= turn <= 92.):
        return
    ui._bowling_opening = _Opening(spec.id, turn, time.monotonic(), _scene(image))


def take_opening(ui, board, total, remaining, floor):
    """Use once, before the first sweep only. Old sessions and later rolls cannot inherit it."""
    opening = vars(ui).pop('_bowling_opening', None)
    if (isinstance(opening, _Opening) and opening.board == board and game_lang() == 'cn'
            and (total, remaining, floor) == (6, 3, 0)):
        return opening
    return None
