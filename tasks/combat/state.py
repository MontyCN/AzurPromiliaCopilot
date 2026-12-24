import math
import time

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.ext.cache import cached_property
from alasio.logger import logger

from assets.combat.state.asset import (
    AUTO_COLLECT_CHECK,
    AUTO_COLLECT_CLOSE,
    COMBAT_APPROACH,
    COMBAT_AUTO_OFF,
    COMBAT_AUTO_ON,
    COMBAT_CHEST_GOAL,
    COMBAT_COMBO,
    COMBAT_EXIT,
    COMBAT_FIGHTING,
    COMBAT_GOAL,
    COMBAT_STANDBY,
    COMBAT_TAKEOVER,
    CUTSCENE_SKIP,
)
from module.base.button import get_button
from module.ocr.ocr import Digit
from tasks.base.ui import UI
from tasks.map.control.joystick import RADIUS_RUN, Joystick

# The 1P row under the objectives: the player's name, then the damage dealt so far, right-aligned.
# Only the digits are read
OCR_COMBAT_DAMAGE = (182, 281, 248, 306)
# Seconds between two reads of the damage, the stall it watches for lasts minutes
DAMAGE_INTERVAL = 3
# The row holds more than this after the first hits
DAMAGE_REAL = 100
# HP bar of the member on the field, the same on the dungeon HUD and the world HUD.
# White fill from the left, the lost part dark (red for a moment after a hit), the HP text drawn over it.
# On the world HUD the slot badge covers the last pixels
HP_BAR = (501, 651, 778, 657)
HP_BAR_BADGE = 758
# The first pixels of the fill, inside the rounded end of the bar. Bright on every HUD frame (231-255),
# darker in skill cut-ins, the boss entrance and dialogs, where the bar is not on screen. The whole bar is drawn light
# blue with a glow while a buff of the team is up (fill 135-175 / 160-210 / 241-255, the lost part lavender): most
# looks of the 日渡尘影 fights with the avatar's visits (12-04 塑流 VI / VII, 524 of 887 bar frames)
HP_BAR_START = (505, 652, 510, 655)
# The edges of the bar two pixels above and below the start, dark around the fill: a bright scene is no bar
HP_BAR_EDGE = 60
# Columns of the bar under the centred HP text
HP_TEXT = (105, 175)
# The blue look: blue minus red at HP_BAR_START, 90-110 on the blue look, 0-5 on the white one
HP_BLUE_LOOK = 40
# Rows of the fill and the frame lines of the bar right above and below it. A column of the blue fill is brighter
# than the lines (green 35-150 over their mean) and about as blue as the start of the bar (230-255; the lost part
# 170-215, more on a blue scene), the lost part is the scene seen through, about as bright as the lines (-45-23)
HP_BAR_CORE = (652, 656)
HP_BAR_LINES = [650, 657]
HP_FILL_CONTRAST = 25
HP_BLUE_FILL = 0.85
# Columns before the slot badge where the end of a full blue fill glows: an end there is full (91% and more)
HP_BLUE_END = 6
# A lower reading makes the member switch or retreat, see CombatState.hp_ratio(): it has to last
HP_CONFIRM = 0.5
# Seconds a low reading has to last, an effect over the bar covers two quick looks
HP_CONFIRM_SECONDS = 0.6
# Shape similarity of the gold COMBO glyphs, 0.57-1.0 with the counter on screen, 0.1-0.2 without
COMBO_SIMILARITY = 0.45


def hp_bar_ratio(image):
    """
    Args:
        image: a frame with the HP bar of the member on the field, see CombatState.is_hp_bar()

    Returns:
        float: HP of the member on the field, 0 to 1, from the length of the white/blue fill
    """
    x1, y1, x2, y2 = HP_BAR
    band = image[y1:y2 + 1, x1:x2 + 1].astype(int)
    min_c = band.min(axis=2)
    lost_outer = (min_c < 150).sum(axis=0) >= (y2 - y1 + 1) - 2
    # The blue look: its fill has a red channel of 135-175, on some frames 5-15 lower and the whole bar read lost
    # (2% at full HP, 12-15 ParticleFarm), and its lost part is the scene seen through, on a bright blue scene as
    # light as the fill (83% read full). Its colour tells neither, its shape does: a column of the fill stands out
    # of the frame lines of the bar and is blue, the empty bar is about as bright as them
    sx1, sy1, sx2, sy2 = HP_BAR_START
    start = image[sy1:sy2 + 1, sx1:sx2 + 1].astype(int)
    full = HP_BAR_BADGE
    if start[..., 2].mean() - start[..., 0].mean() > HP_BLUE_LOOK:
        cy1, cy2 = HP_BAR_CORE
        core = image[cy1:cy2 + 1, x1:x2 + 1].astype(int).mean(axis=0)
        lines = image[HP_BAR_LINES, x1:x2 + 1, 1].astype(int).mean(axis=0)
        fill = (core[:, 1] - lines >= HP_FILL_CONTRAST) & (core[:, 2] >= start[..., 2].mean() * HP_BLUE_FILL)
        # The rounded end of the blue fill glows over the frame lines, then the slot badge with its bright ring
        full = HP_BAR_BADGE - HP_BLUE_END
        fill[full - x1:] = False
        lost_outer = ~fill
    n = len(lost_outer)
    # A low reading must agree with the fill: none right of the HP text, up to the slot badge
    right = lost_outer[HP_TEXT[1] + 1:HP_BAR_BADGE - x1 - 4]
    # 1. Left-of-text scan (cols 5..104, 0%..37.4% HP): zero HP digit text sits here, so >=4 consecutive
    #    dark lost columns immediately measures low HP without ever getting stopped by wide digits ("8"/"9").
    #    Only if the bar right of the text is empty too, a low reading has no fill after it
    if right.mean() > 0.5:
        streak = 0
        for i in range(5, min(HP_TEXT[0], n)):
            if lost_outer[i]:
                streak += 1
                if streak >= 4:
                    return (i - streak + 1) / n
            else:
                streak = 0
    # 2. Right-to-left scan across right side & centered HP text zone (cols 105..175):
    #    filled bar behind digit drop-shadows stays >= 80 on rows 0..5, whereas empty bar drops < 80 between digits.
    lost_text = (min_c[:6] < 80).sum(axis=0) >= 3
    idx = np.arange(n)
    lost = np.where((idx >= HP_TEXT[0]) & (idx <= HP_TEXT[1]), lost_text, lost_outer)
    end, miss = n, 0
    for i in range(n - 1, -1, -1):
        if lost[i]:
            end, miss = i, 0
        else:
            miss += 1
            max_miss = 12 if 100 <= i <= 178 else 3
            if miss > max_miss:
                break
    if x1 + end >= full:
        return 1.
    return end / n


def gold_mask(image):
    """
    Pixels of the gold text of the HUD (COMBO): bright, warm, red above blue
    """
    image = image.astype(np.int16)
    r, g, b = image[..., 0], image[..., 1], image[..., 2]
    return ((r > 180) & (g > 130) & (r - b > 50) & (r >= g)).astype(np.uint8) * 255


# Push of the joystick (tasks/map/control/joystick.py), the run radius
JOYSTICK_RADIUS = RADIUS_RUN
# Walks while native auto battle has nothing in reach: (dx, dy) of the joystick, seconds.
# An outward spiral from where the character stands, forward first: the next wave is usually ahead.
WALK_SPIRAL = [
    (0, -1, 3), (1, 0, 3), (0, 1, 4.5), (-1, 0, 4.5),
    (0, -1, 6), (1, 0, 6), (0, 1, 7.5), (-1, 0, 7.5),
    (0, -1, 9), (1, 0, 9),
]


class CombatState(UI):
    """
    The dungeon HUD while a fight runs: native auto battle and the walk to the arena.
    The HUD is drawn over the 3D scene, every check here is a luma template.
    """
    # Time the HUD has shown 前往调查 with auto battle on, see handle_combat_approach()
    _approach_timer = None
    _approach_holds = 0
    # Auto battle seen off for a while, see handle_combat_auto()
    _auto_off_timer = None
    # Damage dealt as last confirmed, the last read, when the damage last increased and
    # when it was last looked at, see combat_progress_update()
    _progress_damage = 0
    # If the HUD has the 1P row. Without it only the COMBO counter tells that the fight goes on
    combat_damage_row = True
    # If hits (COMBO) are progress where no damage is read. False where hits can go on for nothing: a lesson
    combat_combo_progress = True
    _progress_read = None
    _progress_time = 0.
    _progress_seen = 0.
    # When the damage is read next
    _progress_next = 0.

    def is_combat_executing(self):
        """
        Returns:
            bool: If on the dungeon HUD, from the walk to the arena until the chest
        """
        return self.appear(COMBAT_EXIT) and self.appear(COMBAT_GOAL)

    def is_auto_fighting(self):
        """
        Banner 自动战斗中 above the HP bar: native auto battle has something in reach to fight
        """
        return self.appear(COMBAT_FIGHTING)

    def is_auto_standby(self):
        """
        Banner 待机中: native auto battle (or the HUD with auto off) has nothing to fight
        """
        return self.appear(COMBAT_STANDBY)

    def is_player_takeover(self):
        """
        Banner 玩家接管中: the joystick was moved, the player has the control for a moment
        """
        return self.appear(COMBAT_TAKEOVER)

    def is_combo(self):
        """
        The gold COMBO counter at the upper left shows while hits land, in the field and in commissions.
        In the field it is the sign of a fight: bars over enemies are tiny there.
        Its background is the scene, only the shape of the gold glyphs is compared.
        """
        button = get_button(COMBAT_COMBO)
        template = gold_mask(button.templates[0].image)
        x1, y1, x2, y2 = button.search
        area = gold_mask(self.device.image[y1:y2, x1:x2])
        if not area.any():
            return False
        return float(cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED).max()) >= COMBO_SIMILARITY

    def is_hp_bar(self):
        """
        Returns:
            bool: If the HP bar of the member on the field is on screen, hp_ratio() reads anything otherwise
        """
        x1, y1, x2, y2 = HP_BAR_START
        image = self.device.image
        fill = image[y1:y2 + 1, x1:x2 + 1].astype(int)
        # White (the red channel, should the fill turn red when HP is low), or light blue
        light = (fill[..., 0] > 200) | ((fill[..., 2] > 230) & (fill[..., 1] > 150))
        if not light.all():
            return False
        edges = image[[y1 - 2, y2 + 2], x1:x2 + 1].astype(int)
        return bool(fill.mean() - edges.mean() > HP_BAR_EDGE)

    # The last frame hp_ratio() looked at and the value returned
    _hp_image = None
    _hp_value = 1.
    # (time.time(), reading) of the last HP_CONFIRM_SECONDS and the one before them
    _hp_readings = ((0., 1.),)

    def hp_ratio(self):
        """
        A reading below HP_CONFIRM (the field switches at 0.45 and retreats at 0.2) is not returned as it is but the
        highest of the last HP_CONFIRM_SECONDS: an effect over the bar must not swap or retreat a healthy member, and
        HP that goes down hit by hit follows that much later.

        Returns:
            float: HP of the member on the field, 0 to 1, from the length of the white/blue fill
        """
        image = self.device.image
        if image is self._hp_image:
            return self._hp_value
        raw, now = hp_bar_ratio(image), time.time()
        readings = (*self._hp_readings, (now, raw))
        # The newest one from before that time tells what the bar was when it began
        old = [n for n, (at, _) in enumerate(readings) if now - at >= HP_CONFIRM_SECONDS]
        readings = readings[old[-1]:] if old else readings
        fresh_low = raw < HP_CONFIRM <= self._hp_readings[-1][1]
        self._hp_image, self._hp_readings = image, readings
        if raw >= HP_CONFIRM or raw >= self._hp_value:
            self._hp_value = raw
        else:
            self._hp_value = min(self._hp_value, max(value for _, value in readings))
            if fresh_low:
                logger.info(f'HP {raw:.0%} on one frame, {self._hp_value:.0%} until it lasts')
        return self._hp_value

    def is_combat_auto_on(self):
        """
        The gear left of the toggle only shows while native auto battle is on
        """
        return self.appear(COMBAT_AUTO_ON)

    def handle_combat_auto(self, interval=3):
        """
        Turn on native auto battle, the game remembers it between fights

        Pages:
            in: dungeon HUD

        Returns:
            bool: If clicked
        """
        if self._auto_off_timer is None:
            self._auto_off_timer = Timer(2.5, count=3)
        # The toggle goes off once every wave is beaten, a tap then lands beside the chest popup and closes it
        if self.is_combat_auto_on() or not self.appear(COMBAT_AUTO_OFF) or self.appear(COMBAT_CHEST_GOAL):
            self._auto_off_timer.clear()
            return False
        # The toggle also shows its off look for a moment when the last wave is cleared,
        # right before the chest popup, only act if it stays off
        if not self._auto_off_timer.started():
            self._auto_off_timer.start()
            return False
        if not self._auto_off_timer.reached():
            return False
        if self.appear(COMBAT_AUTO_OFF, interval=interval):
            logger.info('Native auto battle is off, turn it on')
            self.device.click(COMBAT_AUTO_OFF)
            self._auto_off_timer.clear()
            return True
        return False

    def handle_auto_collect_popup(self, interval=2):
        """
        The popup 自动托管领取原初之流宝箱 opens when the gear is tapped by mistake,
        e.g. a tap on the cutscene SKIP pill that lands after the cutscene ended.
        Close it without changing anything.

        Returns:
            bool: If clicked
        """
        if self.appear(AUTO_COLLECT_CHECK) and self.appear(AUTO_COLLECT_CLOSE, interval=interval):
            logger.info('Close the auto collect popup')
            self.device.click(AUTO_COLLECT_CLOSE)
            return True
        return False

    def is_combat_cutscene(self):
        """
        Boss entrance cutscene, it ends by itself
        """
        return self.appear(CUTSCENE_SKIP)

    def combat_approach_reset(self):
        self._approach_timer = Timer(15, count=6)
        self._approach_holds = 0

    def is_combat_waiting(self):
        """
        Native auto battle has nothing to fight: still walking to the arena (objective 前往调查),
        or standing by (banner 待机中) because the next wave is out of its reach.
        """
        return self.appear(COMBAT_APPROACH) or self.is_auto_standby()

    def handle_combat_approach(self):
        """
        Native auto battle only fights what is in reach. When it keeps waiting, walk with the
        joystick in an outward spiral (forward, right, back, left, a little longer each time)
        until the next wave is in reach. Without this, a wave that spawned out of reach is never
        fought and the fight fails on its timer.

        Pages:
            in: dungeon HUD

        Returns:
            bool: If moved
        """
        if self._approach_timer is None:
            self.combat_approach_reset()
        # The banner 待机中 is native auto battle on too: the HUD of 武备获取 has no auto toggle
        if not self.is_combat_waiting() or not (self.is_combat_auto_on() or self.is_auto_standby()):
            self._approach_timer.clear()
            return False
        if not self._approach_timer.started():
            self._approach_timer.start()
            return False
        if not self._approach_timer.reached():
            return False
        if self._approach_holds >= len(WALK_SPIRAL):
            return False

        dx, dy, duration = WALK_SPIRAL[self._approach_holds]
        self._approach_holds += 1
        logger.info(f'Native auto battle keeps waiting, walk ({dx}, {dy}) for {duration}s '
                    f'({self._approach_holds}/{len(WALK_SPIRAL)})')
        self.joystick_hold(dx=dx * JOYSTICK_RADIUS, dy=dy * JOYSTICK_RADIUS, duration=duration)
        # Look again soon after a walk, the banner changes as soon as a wave is in reach
        self._approach_timer = Timer(5, count=3).start()
        return True

    def combat_progress_reset(self):
        self._progress_damage = 0
        self._progress_read = None
        self._progress_time = self._progress_seen = time.time()
        self._progress_next = 0.

    def combat_damage(self):
        """
        Returns:
            int: Damage dealt so far, from the 1P row of the HUD
        """
        return Digit(OCR_COMBAT_DAMAGE, name='CombatDamage').ocr_single_line(self.device.image)

    def combat_progress_update(self, hud=True, read=True):
        """
        Track the damage dealt. Two reads in a row above the damage counted so far count with the lower one:
        the particles of a skill sometimes add a digit to a single read (31537 -> 234425 -> 36115), and damage
        that keeps rising is read differently every time (an outside review found the fight that rose for
        123 s counted as stalled when only two equal reads counted).

        Args:
            hud (bool): If the HUD is on screen. Without it (cutscenes, skill cut-ins, popups)
                nothing is read and the time does not count.
            read (bool): False on the way to the next place: the time counts, there is no damage to read

        Returns:
            float: Seconds since the damage dealt last increased
        """
        now = time.time()
        if not hud:
            # The clock stops while there is no HUD
            self._progress_time += now - self._progress_seen
            self._progress_seen = now
            self._progress_read = None
            return now - self._progress_time
        self._progress_seen = now
        if not read or now < self._progress_next:
            return now - self._progress_time
        self._progress_next = now + DAMAGE_INTERVAL
        if self.combat_damage_row:
            damage = self.combat_damage()
            if self._progress_read is not None:
                lower = min(damage, self._progress_read)
                if lower > self._progress_damage:
                    self._progress_damage = lower
                    self._progress_time = now
            self._progress_read = damage
        # The HUD of the JP client has no 1P row, scenery is read there as a digit or two: hits show in the COMBO
        # counter only (12-22, a fight in its second wave was left as stalled)
        if self.combat_combo_progress and self._progress_damage < DAMAGE_REAL and self.is_combo():
            self._progress_time = now
        return now - self._progress_time

    @cached_property
    def joystick(self) -> Joystick:
        # Tasks of the open world fight too and get this one, not the one of MapControl: the same limit on a mount
        return Joystick(self.device, mounted=lambda: (getattr(self, 'nav_flying', False)
                                                      or getattr(self, 'nav_riding', False)))

    def joystick_hold(self, dx, dy, duration=2.0):
        """
        Run toward a direction on the screen for `duration` seconds, with the joystick of the walk

        Args:
            dx (int): Right on the screen
            dy (int): Down on the screen, negative is forward
            duration (float): Seconds
        """
        joystick = self.joystick
        angle = math.degrees(math.atan2(dx, -dy))
        joystick.hold((joystick.camera + angle) % 360, duration, run=True)
