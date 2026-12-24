"""
What the character does, read from the world HUD: riding, its HP, and the checks that interrupt a walk.

The mount button at the bottom left shows a white kibo with an up arrow on foot and a yellow one with a down
arrow while riding. The village and the homestead have no mount button.

A fight in the field: native auto battle shows 自动战斗中 above the HP bar when something is in its reach (fight
track, COMBAT_FIGHTING), but while the joystick is held the banner reads 玩家接管中 whatever happens. So a walk
also watches the HP bar: HP going down while walking means something hits the character.
"""
import numpy as np

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.combat.state.asset import COMBAT_FIGHTING
from assets.map.control.asset import FLY_DOWN, FLY_UP, MOUNT_DASH
from module.base.button import ClickButton
from tasks.base.ui import UI
from tasks.combat.state import CombatState

# Mount button of the world HUD, tap to get on or off the riding kibo, and the area of its icon and ring
MOUNT_BUTTON = (68, 566)
MOUNT_AREA = (38, 536, 98, 596)
# The saddle alone, the scene does not shine through it
SADDLE_AREA = (53, 551, 83, 581)
# Mount HUD bars at bottom-center-left (1280x720): satiety (fork+knife) and flight stamina (lightning bolt)
SATIETY_ICON_AREA = (515, 554, 533, 569)
SATIETY_BAR_AREA = (534, 558, 616, 567)
STAMINA_ICON_AREA = (513, 586, 533, 606)
STAMINA_BAR_AREA = (534, 591, 616, 602)
# Flying mount ascend button core area (1280x720): shows a vivid red prohibition slash (🚫) over the white
# winged up-arrow when regional exploration level has not unlocked free flying on the current map.
FLY_UP_AREA = (1048, 388, 1094, 434)
# Follower kibo button at the bottom right: a kibo head and an arrow, down while the follower walks with the
# character, up while it is put away. A tap toggles (probe 12-03: one tap away, the next back beside the
# character). The area of the arrow
FOLLOWER_BUTTON = (1204, 643)
FOLLOWER_ARROW = (1208, 613, 1230, 673)


def _count(image, area, condition):
    x1, y1, x2, y2 = area
    region = image[y1:y2, x1:x2].astype(int)
    return int(condition(region[:, :, 0], region[:, :, 1], region[:, :, 2]).sum())


def _bar_fill_ratio(image, area, require_left=False):
    """
    Normalized fill ratio [0.0, 1.0] of a horizontal mount HUD bar (bright emerald normal, bright orange/red low).
    Returns None if no filled bar pixels are present.
    """
    x1, y1, x2, y2 = area
    reg = image[y1:y2, x1:x2].astype(int)
    r, g, b = reg[:, :, 0], reg[:, :, 1], reg[:, :, 2]
    green = (g >= 185) & (g - r >= 60) & (g - b >= 20)
    warn = (r >= 200) & (r - b >= 100) & (g <= 170)
    mask = green | warn
    cols = mask.sum(axis=0) >= 2 if require_left else mask.any(axis=0)
    if not cols.any():
        return None
    if require_left and not cols[:8].any():
        return None
    filled = int(np.where(cols)[0][-1]) + 1
    return min(max(filled / float(max(x2 - x1, 1)), 0.0), 1.0)


def _icon_colored_pixels(image, area):
    """Count bright HUD green/orange/red icon pixels inside `area` (rejects olive sunlit grass)."""
    return _count(
        image,
        area,
        lambda r, g, b: ((g >= 185) & (g - r >= 60) & (g - b >= 20)) | ((r >= 200) & (r - b >= 100) & (g <= 170)),
    )


class NavState(UI):
    # The walk hands over to handle_walk_combat() when HP dropped this much since the walk started
    HURT_DROP = 0.04
    # and stays so for these seconds, an effect over the HP bar covers two quick looks
    HURT_SECONDS = 0.6
    # Below this HP a fight is not fled on foot, the walk stops and its caller decides (teleport away)
    FLEE_HP = 0.4
    # Seconds between two taps of the follower button
    FOLLOWER_INTERVAL = 1.

    def is_mounted(self):
        """
        Returns:
            bool: If riding: the saddle of the mount button is yellow, 234-431 px, on foot it is white with 0-26 px

        Only the saddle is read. A light wooden floor or sand round the button counted 232-915 px in MOUNT_AREA with
        her on foot (弗利斯 12-24): "she rides", and the tap to get off put her in the saddle.
        """
        yellow = _count(self.device.image, SADDLE_AREA,
                        lambda r, g, b: (r > 220) & (g > 180) & (b < 170) & (r - b > 60))
        return yellow >= 100

    def is_mount_available(self):
        """
        Returns:
            bool: If the HUD has a mount button: white saddle and ring on foot (530-585 px), yellow riding
        """
        if self.is_mounted():
            return True
        white = _count(self.device.image, MOUNT_AREA, lambda r, g, b: (r > 200) & (g > 200) & (b > 200))
        return white >= 400

    def is_flying(self):
        """
        Universal flight HUD detector: `FLY_DOWN` (white winged down arrow) is exclusive to active flying
        mode across all flying/gliding mount types (`moveType` 2, 1|2, 2|3, 5, 6), regardless of player
        mount species or roulette slot order.

        Returns:
            bool:
        """
        if self.device.image is None:
            return False
        return bool(self.appear(FLY_DOWN))

    def is_fly_up_visible(self):
        """True when the flying HUD ascend button (`FLY_UP`) is visible."""
        if self.device.image is None:
            return False
        return bool(self.appear(FLY_UP))

    def is_fly_up_locked(self):
        """
        True when `FLY_UP` is occluded by the red prohibition slash (`🚫`), indicating regional free flight
        is locked by exploration level on the current map (e.g. Exploration Lv.1 before Lv.2 unlock).
        If the unobstructed white `FLY_UP` arrow template matches cleanly, returns False immediately so
        red scenery behind the translucent button (e.g. carnival tents, sunset) never false-triggers.
        """
        if self.device.image is None or self.is_fly_up_visible():
            return False
        red = _count(
            self.device.image,
            FLY_UP_AREA,
            lambda r, g, b: (r > 155) & (r - g > 40) & (r - b > 40),
        )
        return red >= 80

    def mount_mode(self):
        """
        Universal mount locomotion state read directly from the HUD.

        Returns:
            str: `'flying'`, `'ground'`, or `'foot'`
        """
        if self.is_flying():
            return 'flying'
        if self.is_mounted():
            return 'ground'
        return 'foot'

    def mount_dash_ready(self):
        """
        True when the mount sprint/dash button shows the horse icon (ready to tap, not on numeric cooldown).
        Works universally across mounts with different sprint cooldowns (`4s`, `5.5s`, `6s`).
        """
        if self.device.image is None:
            return False
        return bool(self.appear(MOUNT_DASH))

    def flight_stamina(self):
        """
        Normalized flight stamina bar ratio in `[0.0, 1.0]` while flying, or `None` when not flying or when
        the player's flying mount has no paraglider stamina bar (`moveType` 2/6).
        Requires the lightning-bolt stamina icon to be present so sunlit grass/foliage behind the HUD
        cannot trigger false stamina readings on stamina-free true flyers.

        Returns:
            float | None:
        """
        if not self.is_flying():
            return None
        if _icon_colored_pixels(self.device.image, STAMINA_ICON_AREA) < 10:
            return None
        ratio = _bar_fill_ratio(self.device.image, STAMINA_BAR_AREA, require_left=True)
        return ratio if ratio is not None else 0.0

    def mount_satiety(self):
        """
        Normalized mount satiety bar ratio in `[0.0, 1.0]` while mounted, or `None` if absent.

        Returns:
            float | None:
        """
        if self.device.image is None or not (self.is_mounted() or self.is_flying()):
            return None
        ratio = _bar_fill_ratio(self.device.image, SATIETY_BAR_AREA)
        if ratio is not None:
            return ratio
        if _icon_colored_pixels(self.device.image, SATIETY_ICON_AREA) >= 12:
            return 0.0
        return None

    def follower_state(self):
        """
        Returns:
            str: 'out' while the follower kibo walks with the character, 'away' while put away,
                '' if the button can not be read (its summon animation, a bright scene behind)
        """
        x1, y1, x2, y2 = FOLLOWER_ARROW
        white = self.device.image[y1:y2, x1:x2].min(axis=2) > 200
        # The arrow alone is 176 px, the half it points to has 110 of them
        if not 120 <= int(white.sum()) <= 240:
            return ''
        half = (y2 - y1) // 2
        top, bottom = int(white[:half].sum()), int(white[half:].sum())
        if bottom > top + 20:
            return 'out'
        if top > bottom + 20:
            return 'away'
        return ''

    def follower_set(self, out):
        """
        Bring the follower kibo back or put it away, a field action of the HUD like the mount

        Args:
            out (bool): True to have it walk with the character

        Returns:
            bool: If the button shows the state
        """
        want = 'out' if out else 'away'
        logger.info(f'Follower set: {want}')
        button = ClickButton(
            (FOLLOWER_BUTTON[0] - 8, FOLLOWER_BUTTON[1] - 8, FOLLOWER_BUTTON[0] + 8, FOLLOWER_BUTTON[1] + 8),
            name='FOLLOWER_BUTTON')
        # The button takes a moment to show the new state (its summon animation hides it): a tap is repeated only
        # after FOLLOWER_INTERVAL, twice at most
        interval = Timer(self.FOLLOWER_INTERVAL)
        tapped = 0
        for _ in self.loop(timeout=5):
            state = self.follower_state()
            if state == want:
                return True
            if state and tapped < 2 and interval.reached():
                self.device.click(button)
                interval.reset()
                tapped += 1
        logger.warning(f'Follower set {want}: no change on the HUD')
        return False

    # HP of the member on the field, 0 to 1: the HP bar is the same on the world HUD as in a dungeon
    hp_ratio = CombatState.hp_ratio
    _hp_image = CombatState._hp_image
    _hp_value = CombatState._hp_value
    _hp_readings = CombatState._hp_readings

    def is_field_combat(self):
        """
        A fight started in the field: 自动战斗中 of native auto battle. Override with the field combat of the fight
        track for more.

        Returns:
            bool:
        """
        return self.appear(COMBAT_FIGHTING)

    def handle_walk_combat(self):
        """
        Something fights the character during a walk. Override with the field combat of the fight track: fight, then
        return True to walk on. Until then the walk flees: it keeps running to its target while HP stays above
        FLEE_HP, else it stops and its caller decides (teleport away).

        Returns:
            bool: True to walk on, False to end the walk with 'combat'
        """
        hp = self.hp_ratio()
        if hp >= self.FLEE_HP:
            logger.info(f'Fight on the way, HP {hp:.2f}: keep running')
            return True
        logger.warning(f'Fight on the way, HP {hp:.2f}: stop the walk')
        return False

    def nav_interrupts(self):
        """
        Checks that end a walk, called every frame on the world HUD. The name of the one that fired is the
        result of the walk.

        Returns:
            list[callable]:
        """
        return []

    def nav_interrupted(self):
        """
        Returns:
            str: Name of the interrupt that fired, '' if none
        """
        for check in self.nav_interrupts():
            if check():
                logger.info(f'Walk interrupted: {check.__name__}')
                return check.__name__
        return ''
