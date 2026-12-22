"""Press a challenge's own start row, from whichever side of its object the game offers it.

The row is the game's word that the object is in reach: its exact text, in the slot of the interaction column, read
twice at one place, is all a start needs. Nothing here depends on a recorded pose. What stands beside the row (a wild
kibo's name, a quest distance) is not an action and does not matter.

12-21, one evening of production: 10202 read 开启 on five frames and left because 火岩灵 stood in the column with it;
20100 read 堆叠抱枕 twice and left because the hero stood 0.2 m off a recorded pose; 12039 pushed into the two stones
between it and Guagua; 20268 read 阅读 once, then a wild Lv.51 kibo knocked her off its board.
"""
import math

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from module.base.words import variants
from tasks.map.resource.resource import angle_diff, bearing
from tasks.map.route.navmesh import WATER_TAG

# The text of an action row starts here whatever its length (开启, 对话, 堆叠抱枕, 搭建祖赞卡之梯)
ROW_LEFT = (772, 812)
ROW_SCORE = .85
# The circle walked around the object: clear of what stands beside it, then of the object alone
RINGS = (2.8, 2.)
# From an object placed by the challenge (a stone, a sign, a fence post) and from the target itself
OBSTACLE_GAP = .75
TARGET_GAP = .8
LEVEL = 1.2
# A row counts for the object only this near to it
REACH = 3.5


def prompt_row(image, words):
    """
    Args:
        image: Screenshot
        words: Action texts, CN

    Returns:
        The one row in the action slot whose whole text is one of `words`, None without one or with two
    """
    from tasks.explore.minigames.runner import OCR_MG_INTERACT

    known = {text for word in words for text in variants(word)}
    rows = [r for r in OCR_MG_INTERACT.detect_and_ocr(image)
            if (r.ocr_text or '').strip() in known and r.score >= ROW_SCORE
            and ROW_LEFT[0] <= r.box[0] <= ROW_LEFT[1]]
    return rows[0] if len(rows) == 1 else None


def _attacked(ui):
    from tasks.combat.enemy import enemy_bars

    return bool(ui.is_field_combat() or ui.is_auto_fighting() or ui.is_combo() or enemy_bars(ui.device.image))


def press_prompt(ui, words, *, refuse=(), timeout=2.5, guard=None):
    """
    Read the column where the character stands and press the row of `words`.

    Args:
        guard: Called on every frame, what it returns ends the reading (False to leave the object), None goes on

    Returns:
        True pressed; False this object must be left (a dialog, a special kibo, a row of `refuse`);
        'attacked' something fights the character; None nothing offered
    """
    previous = None
    for _ in ui.loop(skip_first=False, timeout=Timer(timeout, count=4)):
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM):
            return False
        if ui.field_special_kibo() is not None:
            logger.warning('Prompt: a special kibo is near, leaving')
            return False
        if ui.is_flying() or ui.is_mounted():
            previous = None
            continue
        if guard is not None and guard() is False:
            return False
        row = prompt_row(ui.device.image, words)
        if row is not None:
            if previous is not None and math.dist(previous, row.center) <= 8.:
                logger.info(f'Prompt: {row.ocr_text} in reach at {ui.minimap.position}')
                ui.device.click(row.button)
                return True
            previous = row.center
            continue
        previous = None
        if refuse and prompt_row(ui.device.image, refuse) is not None:
            return False
        if _attacked(ui):
            return 'attacked'
    return None


class Surroundings:
    """Where one can stand and walk around a target: its own floor, clear of what stands there."""

    def __init__(self, ui, plane, target, obstacles=()):
        walk = ui.nav_walk(plane) if ui._has_nav_context() else None
        self.mesh = getattr(walk, 'mesh', None)
        if self.mesh is not None and (self.mesh.vertex_y is None or self.mesh.tags is None):
            self.mesh = None
        self.ui = ui
        self.plane = plane
        self.target = target
        self.obstacles = [o[:2] for o in obstacles if math.dist(o[:2], target[:2]) > .3]

    def at(self, angle, radius):
        yaw = math.radians(angle)
        return self.target[0] + radius * math.sin(yaw), self.target[1] + radius * math.cos(yaw)

    def free(self, point):
        if any(math.dist(point, o) < OBSTACLE_GAP for o in self.obstacles):
            return False
        if self.ui.nav_gate_at(self.plane, point) is not None:
            return False
        if self.mesh is None:
            return True
        return any(self.mesh.contains(t, point) and self.mesh.tags[t] != WATER_TAG
                   and abs(self.mesh.height(t, point) - self.target[2]) <= LEVEL
                   for t in self.mesh.candidates(point))

    def clear(self, start, end):
        """
        The start itself may touch an obstacle: that is why we leave it. A fence or a closed gate is never crossed.
        """
        if not self.ui.nav_flight_clear_of_gates(self.plane, start, end):
            return False
        steps = max(2, math.ceil(math.dist(start, end) / .25))
        for i in range(1, steps + 1):
            point = (start[0] + (end[0] - start[0]) * i / steps, start[1] + (end[1] - start[1]) * i / steps)
            if math.dist(point, start) < .5 and i < steps:
                continue
            if math.dist(point, self.target[:2]) < TARGET_GAP or not self.free(point):
                return False
        return True

    def path(self, here, angle, radius):
        """
        Returns:
            list[tuple] | None: Points to walk to stand `radius` off the target on the side `angle`, the shorter way
        """
        stand = self.at(angle, radius)
        if not self.free(stand):
            return None
        if self.clear(here, stand):
            return [stand]
        start = bearing(self.target, here)
        turn = angle_diff(angle, start)
        for ring in RINGS:
            for way in (turn, turn - 360. if turn > 0 else turn + 360.):
                count = max(1, math.ceil(abs(way) / 40.))
                points = [self.at(start + way * i / count, ring) for i in range(count + 1)] + [stand]
                if all(self.clear(a, b) for a, b in zip([here, *points], points)):
                    return points
        return None


def open_prompt(ui, spec, target, words, *, refuse=(), obstacles=(), radius=1.3, seconds=75., guard=None):
    """
    Press the row of `words` at `target`, walking round it until the game offers the row.

    Args:
        spec: The challenge
        target: (x, z, height) of the object
        words: Action texts, CN
        refuse: Actions that mean this object must be left as it is
        obstacles: (x, z, ...) of what the challenge placed around the target
        radius: Metres from the target to stand at
        seconds: Limit for the whole search
        guard: press_prompt()

    Returns:
        bool: If the row was pressed
    """
    limit = Timer(seconds).start()
    around = Surroundings(ui, spec.plane, target, obstacles)

    def read():
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (fix.position is None or not fix.local or fix.plane != spec.plane
                or math.dist(fix.position, target[:2]) > REACH):
            return None
        result = press_prompt(ui, words, refuse=refuse, guard=guard)
        if result == 'attacked':
            # A wild kibo, and nothing on it tells a 闪光 one from an ordinary one (game data, 12-22): never struck
            logger.warning(f'Prompt: attacked beside {words[0]}, leaving')
            return False
        return result

    result = read()
    if result is not None:
        return result
    ui._mg_face_nearby(target)
    result = read()
    if result is not None:
        return result
    here = ui.minimap.position
    if here is None:
        return False
    first = bearing(target, here)
    for turn in (0., 45., -45., 90., -90., 135., -135., 180.):
        here = ui.minimap.position
        if limit.reached() or here is None or math.dist(here, target[:2]) > 12.:
            break
        path = around.path(here, first + turn, radius)
        if path is None:
            continue
        logger.info(f'Prompt: no {words[0]} yet, round to {(first + turn) % 360:.0f}° of the object')
        for point in path:
            end = point is path[-1]
            ui._mg_move_to(spec.plane, (*point, target[2]), threshold=.4 if end else .7, allow_fly=False,
                           speed='walk', timeout=6.)
            if not ui.is_in_main():
                return False
        ui._mg_face_nearby(target)
        result = read()
        if result is not None:
            return result
    logger.warning(f'Prompt: no {words[0]} around {target[:2]}')
    return False
