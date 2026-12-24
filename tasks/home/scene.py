"""
The homestead scene (家园): the 3D homestead itself, where the fields and the buildings stand and 栗栗花 sells seeds.

It is entered with the house icon at the top left of the world HUD (or 家园 of the main menu) and 是否要进入家园？, and
left with the same icon and 是否要离开家园？. Its HUD is the world HUD (page_main) with the level banner
「36 星临者的家园」. Nothing fights there and its HUD has no HP bar, so walks run without the fight check. Its big map
(冒险地图 家园) has no texture in the assets yet (assets/map/bigmap/texture/701001.webp): until it has, a lost
position is not looked up there, the walk reckons. A scene chore always leaves the scene again: the other tasks
start from page_main in the open world.

Building areas (可建造区域, home_block) light up when the character walks in. Inside one:
- 耕作模式, the pill above the skill buttons: the hoe 开垦 cultivates a field where the character stands, lit where
  the ghost of a field fits; the soil cards at the bottom count 旱田 / 良田 placed of the caps of the home level
  (24/44, 0/20). It costs nothing; with 吸附对齐 on the fields snap to the grid next to each other. Walking out of
  the area ends the mode. The farm kibo sow a new field at once.
- the 快捷栏 (shortcut bar, shown in the building areas only) holds the buildings crafted at the 工作台; a tap starts
  建造模式 with the ghost of the building on the character, ✓ lights up and places it where it fits (the status line
  reads 建筑重合 / 离开建设区域 / 超出放置区域 when it does not). The minimap is hidden in both modes.
Outside the areas lies land of the next expansion: 「家园扩建等级2级后解锁」, opened by the 家园扩建 quests of 栗栗花.
Where APC puts things: tasks/home/place.py.
"""
import math
import os
import re
import time

import numpy as np

from alasio.base.timer import Timer
from alasio.ext import env
from alasio.logger import logger

from assets.base.page.asset import MENU_CLOSE
from assets.base.popup.asset import POPUP_CANCEL, POPUP_CONFIRM
from assets.base.page.asset import MENU_CHECK
from assets.home.scene.asset import (
    BUILD_CHECK, BUILD_CONFIRM, BUILD_ROTATE, DORM_CHECK, EXPAND_SUBMIT, FARM_GUIDE_CLOSE, FARM_MODE_ENTER,
    FARM_MODE_EXIT, FARM_SNAP_OFF, FARM_SNAP_ON, FIELD_HOE_ON, MENU_GOTO_SCENE, RARE_BUY, RARE_COIN, SCENE_CHECK,
    SEED_SHOP_CHECK, SHORTCUT_BAR)
from module.base.button import ClickButton
from module.base.number import AMOUNT, scale
from module.base.server_day import server_day
from module.base.words import has_word
from module.ocr.ocr import Digit, DigitCounter, Ocr
from tasks.base.page import page_home, page_home_rare_shop, page_main
from tasks.home.base import CoinOcr, HomeUI, home_coin_guide
from tasks.home.building import HomeBuildingList
from tasks.home.ground import free_block, ground_cells
from tasks.home.place import (
    FIELD_SIZE, PlaceMemory, area_holds, footprint_high, footprint_low, near, place_areas, place_order,
    place_search, place_spots)
from tasks.map.bigmap.view import TEXTURE_FOLDER
from tasks.map.keywords import MapPlane
from tasks.map.world.world import World
from tasks.shop.keywords import ShopGoods_2080301

SCENE_PLANE = 701001
# 栗栗花 by the spawn (world_markers 701301), her talk menu: 家园扩建, 栗栗花小铺, 栗栗花
SEED_SHOP_SPOT = (-69.33, -2.98)
OCR_TALK_MENU = Ocr((735, 295, 1030, 440), name='OCR_TALK_MENU')
# Where the scene starts after entering it, at the junction of the paths by 栗栗花
SCENE_SPAWN = (-66.6, -1.2)
# The house icon at the top left of the HUD: enters the homestead from the world, leaves it in the homestead
SCENE_TOGGLE = ClickButton((195, 160, 230, 195), name='SCENE_TOGGLE')
OCR_SCENE_DIALOG = Ocr((440, 335, 840, 380), name='OCR_SCENE_DIALOG')
# 耕作模式: the soil cards "24/44" (旱田) and "0/20" (良田), the hoe, the 复原 button is never used
OCR_FIELD_DRY = DigitCounter((556, 680, 630, 702), name='OCR_FIELD_DRY')
OCR_FIELD_GOOD = DigitCounter((644, 680, 716, 702), name='OCR_FIELD_GOOD')
FIELD_CARD_DRY = ClickButton((556, 622, 630, 700), name='FIELD_CARD_DRY')
FIELD_CARD_GOOD = ClickButton((644, 622, 718, 700), name='FIELD_CARD_GOOD')
FIELD_HOE = ClickButton((1020, 495, 1095, 570), name='FIELD_HOE')
# Steps of the farm mode: slow swipes from inside the joystick, about half a field each (live 2026-12-03)
FIELD_STEP_FROM = (300, 520)
FIELD_STEPS = {'right': (370, 520), 'left': (230, 520), 'down': (300, 590), 'up': (300, 450)}
FIELD_STEP_SECONDS = 0.45
# The character digs a field for about 2 s
FIELD_DIG_SECONDS = 1.8
# Taps in a row on a lit hoe that make no field, after which none is made that day: the cause is not the ground. One is
# lost now and then (12-04: 5 at one spot, then 4 fields in 7 at the next), all 12 were on 2026-12-23
FIELD_IDLE = 2
# The near half of the ghost of a field, at the feet of the character: red where something stands. The hoe is lit on red
# ground too, and makes nothing (live 12-23 19:36, 2 taps of 2; red on 35 to 52 % of the area, 0 on free ground)
FIELD_GHOST = (555, 482, 695, 518)
FIELD_GHOST_RED = 0.15
# Spots where a tap on red ground made nothing, after which red ground is not tapped again in that run
FIELD_RED_PROOFS = 2


class HomeScene(World, HomeUI):
    """
    Pages:
        the homestead scene is page_main with SCENE_CHECK
    """

    def is_in_scene(self):
        return self.is_in_main() and self.appear(SCENE_CHECK)

    def is_build_mode(self):
        """
        Returns:
            bool: If 建造模式 is open: its title, faint over a bright sky, or the white rotate button by the ✓
        """
        return self.appear(BUILD_CHECK) or self.match_white(BUILD_ROTATE)

    """
    No fights in the homestead, no big map until its texture is in the assets
    """

    def hp_ratio(self):
        if self.appear(SCENE_CHECK):
            return 1.
        return super().hp_ratio()

    def is_field_combat(self):
        if self.appear(SCENE_CHECK):
            return False
        return super().is_field_combat()

    def scene_no_bigmap(self):
        """
        Returns:
            bool: If in the homestead and the texture of its big map (冒险地图 家园) is not among the assets yet, a
                lost fix is not looked up there
        """
        if self.minimap.plane != SCENE_PLANE and not self.is_in_scene():
            return False
        return not os.path.exists(os.path.join(str(env.PROJECT_ROOT), TEXTURE_FOLDER, f'{SCENE_PLANE}.webp'))

    def nav_fly_allowed(self, plane=None):
        # no flight in the homestead: a walk stuck among the buildings tried to take off, jumped three times without
        # the flying HUD and was left on an unknown page (totem survey, live 2026-12-21)
        here = plane if plane is not None else self.minimap.plane
        if here is not None and MapPlane.find(here).id == SCENE_PLANE:
            return False
        return super().nav_fly_allowed(plane=plane)

    def world_relocate(self):
        if self.scene_no_bigmap():
            logger.warning('Position lost in the homestead, no texture of its big map to look it up')
            return False
        return super().world_relocate()

    def nav_relocate(self):
        # a walk that lost its fix in the homestead goes on reckoning without the texture of its big map
        if self.scene_no_bigmap():
            return None
        return super().nav_relocate()

    def world_position(self, toward=None):
        self.ui_goto_main()
        if self.scene_no_bigmap():
            # the minimap only, searched on the whole plane if it was not set
            if self.minimap.plane != SCENE_PLANE:
                self.map_init(SCENE_PLANE)
            return self.world_locate(timeout=8)
        return super().world_position(toward=toward)

    def teleport_nearest(self, plane, position):
        # no teleports in the homestead
        if MapPlane.find(plane).id == SCENE_PLANE:
            return None
        return super().teleport_nearest(plane, position)

    """
    Entering and leaving
    """

    def scene_dialog(self, word):
        """
        Returns:
            bool: If the dialog 是否要进入家园？ / 是否要离开家园？ asks for `word` ('进入' or '离开')
        """
        return self.appear(POPUP_CONFIRM) and has_word(OCR_SCENE_DIALOG.ocr_single_line(self.device.image), word)

    def scene_enter(self):
        """
        Pages:
            in: Any
            out: page_main in the homestead scene, the tracker on its map
        """
        logger.hr('Scene enter', level=2)
        self.ui_ensure(page_main)
        # the scene loads for 10-15 s after the confirm; the HUD has to stay a moment, the character lands on the spawn
        landed = Timer(1.5, count=3)
        inside = False
        for _ in self.loop(skip_first=False, timeout=90):
            if self.is_in_scene():
                landed.start()
                if landed.reached():
                    break
                continue
            landed.clear()
            if self.scene_dialog('进入'):
                self.appear_then_click(POPUP_CONFIRM, interval=3)
                continue
            if self.scene_dialog('离开'):
                # the toggle asks to leave: in the homestead already, its banner not matched (live 12-21, the game
                # resumed in the homestead)
                self.appear_then_click(POPUP_CANCEL, interval=3)
                inside = True
                continue
            if self.is_in_main():
                if inside:
                    logger.info('In the homestead already')
                    break
                self.click_interval(SCENE_TOGGLE, interval=5)
                continue
            # the loading screen
            self.device.stuck_record_clear()
            self.ui_additional()
        if inside:
            # anywhere in the homestead, not at the spawn
            self.map_init(SCENE_PLANE)
        else:
            self.map_init(SCENE_PLANE, position=SCENE_SPAWN, radius=30)

    def scene_leave(self):
        """
        Pages:
            in: the homestead scene, or already out of it
            out: page_main in the open world
        """
        logger.hr('Scene leave', level=2)
        for _ in self.loop(skip_first=False, timeout=90):
            if self.is_in_main() and not self.appear(SCENE_CHECK):
                break
            if self.scene_dialog('离开'):
                self.appear_then_click(POPUP_CONFIRM, interval=3)
                continue
            if self.scene_dialog('进入'):
                self.appear_then_click(POPUP_CANCEL, interval=3)
                continue
            if self.is_in_scene():
                self.click_interval(SCENE_TOGGLE, interval=5)
                continue
            self.device.stuck_record_clear()
            if self.ui_additional():
                continue
            if self.appear_then_click(FARM_MODE_EXIT, interval=3):
                continue
            # a shop of the scene left open, 栗栗花小铺
            if self.appear(SEED_SHOP_CHECK) and self.appear_then_click(MENU_CLOSE, interval=3):
                continue
            # 建造模式 left open: its X puts the building back into its cell
            if self.is_build_mode():
                self.click_interval(BUILD_CANCEL, interval=3)
                continue
        self.minimap.plane = None

    def dorm_dialog(self):
        """
        Returns:
            bool: If the dialog is 是否离开宿舍？ (寮を離れますか？)
        """
        if not self.appear(POPUP_CONFIRM):
            return False
        text = OCR_SCENE_DIALOG.ocr_single_line(self.device.image)
        return has_word(text, '离开') and has_word(text, '宿舍')

    def dorm_leave(self):
        """
        Out of a dorm (宿舍, e.g. 镜花洲·柔风别院, since the 12-21 client). Its HUD has the dorm icon at the top left
        instead of the menu, so it is no page_main: the back key opens the menu over it, the menu's 家园 enters the
        homestead after 是否离开宿舍？ (live 12-21; it may ask 是否要进入家园？ too), and the homestead is left into the
        open world. The dorm's own exit button moves a character out (是否确认将涂山小玉搬出？), it is never tapped.

        Pages:
            in: the dorm HUD
            out: page_main in the open world
        """
        logger.hr('Dorm leave', level=2)
        for _ in self.loop(skip_first=False, timeout=90):
            if self.is_in_scene():
                break
            if self.scene_dialog('进入') or self.dorm_dialog():
                self.appear_then_click(POPUP_CONFIRM, interval=3)
                continue
            if self.appear(MENU_CHECK) and self.appear_then_click(MENU_GOTO_SCENE, interval=5):
                continue
            if self.appear(DORM_CHECK, interval=5):
                self.device.key_back()
                continue
            # the loading screen of the homestead
            self.device.stuck_record_clear()
        self.scene_leave()

    """
    耕作模式
    """

    def farm_mode_enter(self):
        """
        Returns:
            bool: If in 耕作模式, False outside a buildable area

        Pages:
            in: the homestead scene, in a buildable area
            out: 耕作模式, 吸附对齐 on
        """
        for _ in self.loop(skip_first=False, timeout=10):
            if self.appear(FARM_MODE_EXIT):
                break
            # the guide pages of the first time
            if self.appear_then_click(FARM_GUIDE_CLOSE, interval=2):
                continue
            if self.appear_then_click(FARM_MODE_ENTER, interval=3):
                continue
        else:
            logger.warning('No 耕作模式 here, not in a buildable area')
            return False
        for _ in self.loop(skip_first=False, timeout=5):
            if self.appear(FARM_SNAP_ON):
                break
            if self.appear_then_click(FARM_SNAP_OFF, interval=2):
                continue
        return True

    def farm_mode_exit(self):
        for _ in self.loop(skip_first=False, timeout=10):
            if not self.appear(FARM_MODE_EXIT):
                break
            if self.appear_then_click(FARM_MODE_EXIT, interval=3):
                continue

    def field_counts(self):
        """
        Returns:
            tuple[tuple[int, int], tuple[int, int]]: (placed, cap) of 旱田 and of 良田, (0, 0) when unreadable

        Pages:
            in: 耕作模式
        """
        dry, _, dry_cap = OCR_FIELD_DRY.ocr_single_line(self.device.image)
        good, _, good_cap = OCR_FIELD_GOOD.ocr_single_line(self.device.image)
        return (dry, dry_cap), (good, good_cap)

    def field_step(self, direction):
        """
        One step of about half a field, `direction` on the screen ('right', 'left', 'down', 'up'): a timed swipe,
        its duration is the length of the push.
        """
        if hasattr(self.device, 'swipe_timed'):
            self.device.swipe_timed(FIELD_STEP_FROM, FIELD_STEPS[direction], FIELD_STEP_SECONDS)
        else:
            self.device.swipe_adb(FIELD_STEP_FROM, FIELD_STEPS[direction], FIELD_STEP_SECONDS)

    # Taps in a row on a lit hoe that made no field, see FIELD_IDLE
    field_idle = 0
    # The spot the fields start from, and the spots where a tap on red ground made nothing, None once one made a field
    # there. Learned in each run: no picture of 良田 on free ground shows yet that its ghost is never red there, see
    # field_ground_capture()
    field_spot = None
    field_red_spots = frozenset()
    # At this spot: the hoe was tapped, red ground was left out without a tap
    field_tapped = False
    field_left_out = False
    field_ground_kept = frozenset()

    def is_field_red(self):
        """
        Returns:
            bool: If the ghost of the field is red

        Pages:
            in: 耕作模式
        """
        image = self.image_crop(FIELD_GHOST).astype(np.int16)
        red, green = image[..., 0], image[..., 1]
        return bool(((red - green > 70) & (red > 150)).mean() > FIELD_GHOST_RED)

    def is_field_left_out(self):
        """
        Returns:
            bool: If the ground is red and red ground makes no field, by the taps of this run

        Pages:
            in: 耕作模式
        """
        spots = self.field_red_spots
        if spots is None or not (self.field_spot in spots or len(spots) >= FIELD_RED_PROOFS):
            return False
        if not self.is_field_red():
            return False
        self.field_left_out = True
        return True

    def field_ground_capture(self, image, name):
        """
        Keep the ground of a tap on the hoe, once a run for each name and nothing else of the screen: the proof if red
        ground may be left out before the first tap.

        Args:
            image (np.ndarray): Screenshot before the tap
            name (str): What came of it
        """
        if name in self.field_ground_kept:
            return
        self.field_ground_kept |= {name}
        x1, y1, x2, y2 = FIELD_GHOST
        ground = np.zeros_like(image)
        ground[y1:y2, x1:x2] = image[y1:y2, x1:x2]
        self.bug_capture(name, image=ground)

    def field_selected(self, good):
        """
        Returns:
            bool: If the soil card is the selected one, by its golden frame (a white one is a little green, the grass
                shines through)
        """
        x1, y1, x2, _ = (FIELD_CARD_GOOD if good else FIELD_CARD_DRY).area
        red, green, _ = self.device.image[y1 - 3:y1, x1 + 14:x2 - 10].mean(axis=(0, 1))
        return bool(red > green + 4)

    def field_select(self, good):
        """
        Select a soil card, the hoe lights up at once where a field of it fits.

        Args:
            good (bool): 良田, else 旱田

        Returns:
            bool: If a field fits where the character stands

        Pages:
            in: 耕作模式
        """
        for _ in self.loop(skip_first=False, timeout=3):
            if self.field_selected(good):
                break
            self.click_interval(FIELD_CARD_GOOD if good else FIELD_CARD_DRY, interval=1)
        else:
            logger.warning(f'The card of {"良田" if good else "旱田"} does not look selected')
        for _ in self.loop(skip_first=False, timeout=Timer(0.6, count=2)):
            if self.appear(FIELD_HOE_ON):
                return not self.is_field_left_out()
        return False

    def field_cultivate(self, good):
        """
        Cultivate a field where the character stands, if the ghost of a field fits there (the hoe is lit).

        Args:
            good (bool): 良田, else 旱田

        Returns:
            bool | None: If a field was made, None if the farm mode ended (the character left the area). A lit hoe that
                made nothing counts in `field_idle`
        """
        # the character slides a moment after a step: the hoe tells the ground where it stops
        lit = None
        still = Timer(0.4, count=2)
        for _ in self.loop(skip_first=False, timeout=3):
            if not self.appear(FARM_MODE_EXIT):
                return None
            now = self.appear(FIELD_HOE_ON)
            if now != lit:
                lit = now
                still.reset()
            if still.reached():
                break
        if not lit or self.is_field_left_out():
            return False
        red = self.is_field_red()
        self.field_tapped = True
        index = 1 if good else 0
        before = self.field_counts()[index][0]
        # one button for every field of the rows
        ground, shown = self.device.image, None
        self.device.click_record_remove(FIELD_HOE)
        self.device.click(FIELD_HOE)
        # the character digs for about 2 s, the soil card counts the field
        dig = Timer(FIELD_DIG_SECONDS, count=3).start()
        # a message of the game shows about then
        message = Timer(1).start()
        for _ in self.loop(skip_first=False, timeout=6):
            if not self.appear(FARM_MODE_EXIT):
                return None
            if dig.reached() and self.field_counts()[index][0] > before:
                self.field_idle = 0
                if red:
                    self.field_red_spots = None
                if good:
                    self.field_ground_capture(ground, 'field_made_on_red' if red else 'field_made_on_free')
                return True
            if shown is None and message.reached():
                shown = self.device.image
        if red and self.field_red_spots is not None:
            logger.info('Nothing made on red ground: something stands there')
            self.field_red_spots |= {self.field_spot}
            self.field_ground_capture(ground, 'field_refused_on_red')
            return False
        self.field_idle += 1
        logger.warning(f'The hoe was lit and made nothing, {self.field_idle} in a row')
        self.bug_capture('field_idle_1_before', image=ground)
        self.bug_capture('field_idle_2_tapped', image=shown)
        self.bug_capture('field_idle_3_after')
        return False

    def field_row(self, good, count, direction, first=False):
        """
        Make fields stepping one way; a field taken or the edge of the area makes a step fail, three failures in a row
        end the row.

        Returns:
            tuple[int, bool]: Fields made, and if the farm mode is still on (it ends when the character leaves the
                area, the fields made before stay counted)
        """
        made = 0
        misses = 0
        if first:
            result = self.field_cultivate(good)
            if result is None:
                return made, False
            made += int(result)
        while made < count and misses < 3 and self.field_idle < FIELD_IDLE:
            self.field_step(direction)
            result = self.field_cultivate(good)
            if result is None:
                return made, False
            if result:
                made += 1
                misses = 0
            else:
                misses += 1
        return made, True

    def field_fill(self, good, count, width=6, start=True):
        """
        Cultivate up to `count` fields in snake rows from where the character stands: a row to the right, a step
        down, a row to the left ...

        Args:
            good (bool): 良田, else 旱田
            count (int):
            width (int): Fields a row
            start (bool): Nothing is made if a field does not fit where the character stands, else the row goes on
                from there (after the fields of the other soil)

        Returns:
            int: Fields made

        Pages:
            in: 耕作模式
            out: 耕作模式, or the scene if the character left the area
        """
        if not self.field_select(good) and start:
            logger.info(f'No {"良田" if good else "旱田"} fits here')
            return 0
        made = 0
        rows = [('right', True), ('down', False), ('left', False), ('down', False)]
        index = 0
        stale = 0
        while made < count and stale < 2 and self.field_idle < FIELD_IDLE:
            direction, first = rows[index % len(rows)]
            want = 1 if direction == 'down' else width
            result, on = self.field_row(good, min(want, count - made), direction, first=start and first and index == 0)
            made += result
            if not on:
                logger.info('Out of the buildable area')
                break
            stale = stale + 1 if not result else 0
            index += 1
        logger.attr('FieldsMade', f'{made} {"良田" if good else "旱田"}')
        return made


# The cells of the 快捷栏, shown in the building areas only (SHORTCUT_BAR), the count of the building in each under its
# picture. A cell emptied by a placement stays empty, the others do not move up
SHORTCUT_X = (442, 521, 600, 679, 758, 837)
SHORTCUT_STRIP_DARK = 100
# Pages of the 快捷栏, the dots under it
SHORTCUT_PAGES = 5


def shortcut_cell(index):
    x = SHORTCUT_X[index]
    return ClickButton((x - 32, 602, x + 32, 676), name=f'SHORTCUT_{index}')


# 建造模式: its X, the status line (建筑重合 / 离开建设区域 / 超出放置区域 while it does not fit)
BUILD_CANCEL = ClickButton((980, 380, 1026, 426), name='BUILD_CANCEL')
OCR_BUILD_STATUS = Ocr((360, 82, 930, 108), name='OCR_BUILD_STATUS')
# Seconds after which an empty 快捷栏 is looked at again while crafted buildings are missing
BENCH_RECHECK = 3600
# Metres from a spot that count as standing on it: a 2x4 building in a quarter of a cell has 0.2-0.5 m each side
PLACE_THRESHOLD = 1.2
# Metres the ghost is walked to free ground in view (right and ahead together), steps of about one metre
NUDGE_REACH = 4
# Minutes after which a run walks to no other spot: the two areas have 224 spots for a field, a spot takes about one,
# two if it is not reached (live 12-23, two fields of a new home level)
SEARCH_MINUTES = 4


class HomeBuild(HomeScene, HomeBuildingList):
    # What the placements found, read by build()
    place_memory: PlaceMemory = None
    # Runs from the moment the scene is entered to look for ground, see SEARCH_MINUTES
    search_limit = Timer(SEARCH_MINUTES * 60)
    # The search ended without a look at every spot: not again on this game day
    search_over = False

    def is_search_late(self):
        """
        Returns:
            bool: If the time to look for ground is over
        """
        return self.search_limit.started() and self.search_limit.reached()

    def nav_interrupts(self):
        # ends a walk to a spot too, one took 3 min (live 12-23)
        return super().nav_interrupts() + [self.is_search_late]

    def home_expansion(self):
        """
        Returns:
            int: 家园扩建等级, 2 after 家园扩建·一
        """
        return 2 if self.config.HomeBuild.Expanded else 1

    def place_key(self, plots):
        """
        Args:
            plots (int): 未开垦 of the hub

        Returns:
            list: The counts the memory of the full spots holds for, see PlaceMemory.check()
        """
        level = self.home_level()
        total = level.plots if level is not None else 0
        return [total, self.home_expansion(), total - plots]

    def build_spots(self, size, skip=None):
        """
        Args:
            size (tuple[int, int]): Footprint to place
            skip (tuple[int, int]): Leave out the spots full for this footprint, default `size`

        Returns:
            list[tuple[float, float]]: Spots of the open areas to try, the shortest walk first from the spot that took
                the last placement (the free ground goes on there), from the spawn before the first
        """
        skip = size if skip is None else skip
        spots = place_spots(place_areas(self.home_expansion()), size)
        start = self.place_memory.last or SCENE_SPAWN
        spots = place_order(spots, start, walk=self.nav_walk(SCENE_PLANE))
        trees, fields = self.home_plan()
        spots = [spot for spot in spots
                 if not self.place_memory.is_full(spot, skip) and not near(spot, trees) and not near(spot, fields)]
        if size == FIELD_SIZE:
            # red ground is looked at again once no other is left
            return [spot for spot in spots if spot not in self.place_memory.red] or spots
        return spots

    def home_plan(self):
        """
        What is known to stand in the homestead beside what APC placed (PlaceMemory). Where the buildings of the player
        stand is in no data, their ground shows red.

        Returns:
            tuple[list[tuple[float, float]], list[tuple[float, float]]]: Fruit trees and 良田
        """
        from tasks.home.fruit_tree import FruitRecord
        record = FruitRecord(self.config)
        return [(x, z) for _, x, z in record.trees], record.fields

    def build_no_ground(self, plots):
        """
        Every spot was tried and fields are left: tell the player once a day.
        """
        if self.place_memory.told == server_day():
            return
        self.place_memory.told = server_day()
        trees, fields = self.home_plan()
        logger.warning(f'No free ground in the home for {plots} more fields (良田 or 旱田). Known to stand there: '
                       f'{len(trees)} fruit trees, {len(fields)} 良田; buildings and fields take the rest, or it is '
                       f'out of reach. Make room by hand to have them placed')

    def build_search(self, size, skip=None):
        """
        Yields:
            tuple[float, float]: The spots of build_spots(); an area is left after PLACE_RUN full spots in a row, the
                search SEARCH_MINUTES after build() began, the next run goes on with the spots not tried yet
        """
        skip = size if skip is None else skip
        areas = place_areas(self.home_expansion())
        memory = self.place_memory
        for spot in place_search(self.build_spots(size, skip=skip), areas, memory, skip):
            if self.is_search_late():
                logger.info(f'Looked for free ground for {SEARCH_MINUTES} minutes, the next search goes on')
                self.search_over = True
                return
            yield spot

    def build(self):
        """
        Place what waits on the nearest free ground of the building areas: the buildings crafted at the 工作台 (in
        the 快捷栏) first, then the fields the hub counts as 未开垦, 良田 first. Nothing placed is moved.

        Returns:
            int: Buildings and fields placed

        Pages:
            in: Any
            out: page_main in the open world if anything was placed, else unchanged
        """
        memory = self.place_memory = PlaceMemory(self.config)
        plots = self.hub_chips.get('plots', 0)
        if self.home_level_up:
            # the hub counts the fields of the new level, the level itself is on the next receipt
            logger.info('The homestead level rose, the next run places what it allows')
            return 0
        memory.check(self.place_key(plots))
        if memory.searched == [server_day(), *memory.key, memory.waiting]:
            logger.info('Looked for free ground today already, nothing changed')
            return 0
        buildings = memory.waiting > 0 and time.time() >= memory.ready
        if buildings and not self.build_spots(footprint_high(memory.sizes()), skip=footprint_low(memory.sizes())):
            logger.info(f'{memory.waiting} buildings wait, every spot is full for them')
            buildings = False
        fields = plots > 0 and bool(self.build_spots(FIELD_SIZE))
        placed = made = 0
        if buildings:
            # what the benches made goes to the 快捷栏 once collected
            self.building_list_enter()
            self.building_collect()
        if buildings or fields:
            logger.hr('Build homestead', level=1)
            self.scene_enter()
            self.search_limit = Timer(SEARCH_MINUTES * 60).start()
            self.search_over = False
            self.field_idle = 0
            self.field_red_spots = self.field_ground_kept = frozenset()
            # In guide mode a field-only visit should leave stored buildings in the shortcut bar.
            if buildings or not home_coin_guide(self.config):
                placed = self.build_buildings()
            if fields:
                made = self.build_fields(plots)
            self.search_limit.clear()
            self.scene_leave()
        if self.search_over and not placed and not made:
            # a search that finds something goes on in the next run
            memory.searched = [server_day(), *memory.key, memory.waiting]
        if plots > made and not self.build_spots(FIELD_SIZE):
            self.build_no_ground(plots - made)
            if not memory.waiting or not self.build_spots(
                    footprint_high(memory.sizes()), skip=footprint_low(memory.sizes())):
                memory.searched = [server_day(), *self.place_key(plots - made), memory.waiting]
        # the fields made are no more 未开垦 on the hub
        memory.save(self.place_key(plots - made))
        if placed:
            from tasks.home.building import BuildingLayoutRecord
            layout = BuildingLayoutRecord.for_config(self.config)
            layout.invalidate()
            layout.save()
        return placed + made

    def build_goto(self, spot):
        """
        Walk to a spot of a building area. A spot that is not reached or shows no 快捷栏 (no building area there) is
        remembered full.

        Returns:
            bool: If standing on it

        Pages:
            in: the homestead scene
            out: the homestead scene
        """
        if not self.world_goto(SCENE_PLANE, spot, threshold=PLACE_THRESHOLD):
            if self.is_search_late():
                # not a fault of the spot
                return False
            logger.info(f'Spot {spot} not reached')
            self.place_memory.taken(spot)
            self.place_memory.save()
            return False
        for _ in self.loop(skip_first=False, timeout=2):
            if self.appear(SHORTCUT_BAR):
                return True
        # outside the areas, or on a field: the bar hides where the character stands on one
        logger.info(f'Spot {spot} shows no 快捷栏')
        self.place_memory.taken(spot)
        self.place_memory.save()
        return False

    def build_shortcut_pages(self):
        """
        Look through the pages of the 快捷栏 (dots under it, swiped sideways) for one that holds something: a page
        emptied by placements stays where it is (live 12-17: 9 totems bought, the last 3 and a building on page 2).

        Returns:
            dict[int, int]: Cells of the first page that holds something, {} if every page is empty

        Pages:
            in: the homestead scene, in a building area
        """
        cells = self.build_shortcut_cells()
        for _ in range(SHORTCUT_PAGES - 1):
            if cells:
                return cells
            self.device.drag((800, 640), (450, 640), name='SHORTCUT_PAGE')
            self.device.click_record_remove('SHORTCUT_PAGE')
            self.wait_until_stable(ClickButton((400, 600, 880, 680), name='SHORTCUT'), timeout=Timer(1.5, count=4))
            cells = self.build_shortcut_cells()
        return cells

    def build_shortcut_cells(self):
        """
        Returns:
            dict[int, int]: Cell index -> buildings in it, of the cells that hold some
        """
        out = {}
        image = self.device.image
        for index, x in enumerate(SHORTCUT_X):
            # a cell that holds a building has the dark strip of its count, an empty cell is see-through (live: the
            # strip 68-73 bright, an empty cell 133-210 and its noise was read as a count)
            if image[664:676, x - 30:x + 30].mean() > SHORTCUT_STRIP_DARK:
                continue
            count = Digit((x - 32, 656, x + 32, 680), name='OCR_SHORTCUT_COUNT').ocr_single_line(image)
            out[index] = max(count, 1)
        return out

    def build_confirm(self):
        """
        Put the ghost down if ✓ lights up within a moment.

        Returns:
            bool: If placed

        Pages:
            in: 建造模式
            out: the homestead scene if placed, else 建造模式
        """
        clicked = False
        nofit = Timer(1, count=3)
        for _ in self.loop(skip_first=False, timeout=10):
            if clicked and not self.is_build_mode():
                logger.info('Building placed')
                return True
            if self.appear_then_click(BUILD_CONFIRM, interval=2):
                clicked = True
                continue
            if clicked:
                continue
            nofit.start()
            if nofit.reached():
                break
        return False

    def build_nudge(self, spot, size):
        """
        The ghost does not fit: read the ground in view (red where something stands, grass in a building area of the
        data, see tasks/home/ground.py), walk the ghost to the nearest free block of its footprint with the joystick
        and put it down if ✓ lights up there.

        Args:
            spot (tuple[float, float]): Where the character stands
            size (tuple[int, int]): Footprint of the building

        Returns:
            tuple[float, float] | None: Where it was put down, None if not

        Pages:
            in: 建造模式
            out: the homestead scene if placed, else 建造模式
        """
        camera = self.map_camera
        if camera is None:
            return None
        rad = math.radians(camera)
        areas = place_areas(self.home_expansion())

        def world(dx, dz):
            # the camera looks along its bearing: in front is (sin, cos), to the right (cos, -sin)
            return (spot[0] + dz * math.sin(rad) + dx * math.cos(rad),
                    spot[1] + dz * math.cos(rad) - dx * math.sin(rad))

        def inside(dx, dz):
            return any(area_holds(area, world(dx, dz), (1, 1)) for area in areas)

        block = free_block(ground_cells(self.device.image, inside=inside), size)
        if block is None or abs(block[0]) + abs(block[1]) > NUDGE_REACH:
            return None
        dx, dz = block
        logger.info(f'Free ground in view {dx:+d} m right, {dz:+d} m ahead: the ghost goes there')
        for direction, steps in (('right' if dx > 0 else 'left', abs(dx)), ('up' if dz > 0 else 'down', abs(dz))):
            for _ in range(steps):
                self.field_step(direction)
        if self.build_confirm():
            return world(dx, dz)
        return None

    def build_try(self, cell, spot=None, size=None):
        """
        Put the building of a cell of the 快捷栏 down where the character stands, if its ghost fits there, else on
        the free ground in view nearby (build_nudge).

        Args:
            cell (int): Cell of the 快捷栏
            spot (tuple[float, float]): Where the character stands, to look for free ground nearby
            size (tuple[int, int]): Footprint of the building

        Returns:
            bool | tuple[float, float] | None: True if placed where the character stands, the spot if placed on the
                free ground nearby, False if it fits nowhere in view, None if 建造模式 did not open

        Pages:
            in: the homestead scene, in a building area
            out: the homestead scene
        """
        slot = shortcut_cell(cell)
        for _ in self.loop(skip_first=False, timeout=6):
            if self.is_build_mode():
                break
            self.click_interval(slot, interval=2)
        else:
            logger.warning('建造模式 did not open')
            return None
        # ✓ lights up where the ghost fits, the status line tells why it does not
        if self.build_confirm():
            return True
        logger.info(f'No fit: {OCR_BUILD_STATUS.ocr_single_line(self.device.image)}')
        if spot is not None and size is not None:
            placed = self.build_nudge(spot, size)
            if placed is not None:
                return placed
        self.build_cancel()
        return False

    def build_cancel(self):
        """
        Pages:
            in: 建造模式
            out: the homestead scene, the building back in its cell
        """
        for _ in self.loop(skip_first=False, timeout=6):
            if not self.is_build_mode():
                return
            self.click_interval(BUILD_CANCEL, interval=2)

    def build_buildings(self):
        """
        Place what the 快捷栏 holds (the buildings crafted at the 工作台 and the 工作室, the totems bought), each at the
        first spot where its ghost fits, until the bar is empty.

        Returns:
            int: Buildings placed

        Pages:
            in: the homestead scene
            out: the homestead scene
        """
        memory = self.place_memory
        # which cell holds which of the crafted buildings is not known: the spots are those of the largest, a spot is
        # skipped if the smallest did not fit there and remembered full for the largest
        low, high = footprint_low(memory.sizes()), footprint_high(memory.sizes())
        placed = 0
        empty = False
        for spot in self.build_search(high, skip=low):
            if not self.build_goto(spot):
                continue
            # the 快捷栏 itself tells what waits: buildings crafted, totems bought, anything left there by hand
            cells = self.build_shortcut_pages()
            if not cells:
                empty = True
                break
            fit = self.build_try(min(cells), spot=spot, size=high)
            if fit is None:
                continue
            if fit is True:
                placed += 1
                memory.place(spot, low)
                memory.waiting -= 1
            elif fit:
                # on the free ground beside the spot
                placed += 1
                memory.mark(spot, high)
                memory.place(fit, low)
                memory.waiting -= 1
            else:
                memory.mark(spot, high)
            # what was found stays if the run stops on the way
            memory.save()
            if fit:
                # still in the area: the bar shows if more waits
                self.device.screenshot()
                if not self.build_shortcut_pages():
                    empty = True
                    break
        if empty and memory.waiting > 0:
            # crafted ones still in the queue of the bench, or taken out of it later: looked for again after the
            # next collect, given up the second time the bar is found empty (placed by hand)
            memory.misses += 1
            if memory.misses >= 2:
                logger.info(f'The 快捷栏 is empty again, {memory.waiting} crafted are not coming')
                memory.waiting = 0
            else:
                logger.info(f'The 快捷栏 is empty, {memory.waiting} crafted are not out of the bench yet')
                memory.ready = time.time() + BENCH_RECHECK
        elif placed:
            memory.misses = 0
        memory.waiting = max(memory.waiting, 0)
        logger.attr('BuildingsPlaced', f'{placed}, {max(memory.waiting, 0)} wait')
        return placed

    def build_fields(self, count):
        """
        Cultivate up to `count` fields, 良田 first then 旱田, in snake rows from the nearest spots where a field fits.

        Returns:
            int: Fields made

        Pages:
            in: the homestead scene
            out: the homestead scene
        """
        memory = self.place_memory
        made = 0
        for spot in self.build_search(FIELD_SIZE):
            if made >= count:
                break
            if not self.build_goto(spot):
                continue
            if not self.farm_mode_enter():
                memory.taken(spot)
                continue
            (dry, dry_cap), (good, good_cap) = self.field_counts()
            logger.attr('Fields', f'旱田 {dry}/{dry_cap}, 良田 {good}/{good_cap}')
            if dry >= dry_cap and good >= good_cap:
                logger.info('The caps of the home level are reached')
                self.farm_mode_exit()
                break
            here = 0
            idle = self.field_idle
            self.field_spot, self.field_tapped, self.field_left_out = spot, False, False
            for kind, placed, cap in ((True, good, good_cap), (False, dry, dry_cap)):
                if self.field_idle >= FIELD_IDLE:
                    break
                if made + here < count and placed < cap and self.appear(FARM_MODE_EXIT):
                    # 良田 first (also supports permanent fruit trees), then 旱田 go on from the end of its rows
                    fields = self.field_fill(good=kind, count=min(cap - placed, count - made - here), start=not here)
                    if kind and fields and not here:
                        # the first 良田 is where the character stood: a spot for a fruit tree
                        from tasks.home.fruit_tree import record_good_field
                        record_good_field(self.config, spot)
                    here += fields
            made += here
            # a field stands on the spot now, or none fitted
            if here:
                memory.place(spot, FIELD_SIZE)
            elif self.field_left_out and not self.field_tapped:
                memory.set_aside(spot)
            elif self.field_idle == idle:
                memory.taken(spot)
            memory.save()
            self.farm_mode_exit()
            if self.field_idle >= FIELD_IDLE:
                logger.warning('The hoe makes no field today, no spot is to blame')
                self.search_over = True
                break
        logger.attr('FieldsPlaced', made)
        return made


# 家园扩建·一: the permit 家园扩建许可 of 闪亮奇珍 (珍品道具), handed in to 栗栗花
PERMIT = ShopGoods_2080301.cn
PERMIT_PRICE = ShopGoods_2080301.price
# 家园等级 from which the quest 家园扩建·一 is given, no table has it; the 星识等级 of the permit is read on its card
EXPAND_HOME_LEVEL = 30
RARE_TAB_ITEMS = ClickButton((80, 430, 146, 500), name='RARE_TAB_ITEMS')
OCR_RARE_GRID = Ocr((195, 120, 1215, 610), name='OCR_RARE_GRID')
OCR_RARE_COINS = CoinOcr((1090, 25, 1185, 52), name='OCR_RARE_COINS')
OCR_RARE_CARD_TITLE = Ocr((265, 200, 560, 236), name='OCR_RARE_CARD_TITLE')
OCR_RARE_PRICE = Ocr((735, 463, 800, 488), name='OCR_RARE_PRICE')
TALK_EXPAND = '家园扩建'


def parse_wan(text):
    """
    Returns:
        int: "10万" -> 100000, "5000" -> 5000, 0 when unreadable
    """
    text = text.replace(' ', '')
    res = re.search(AMOUNT, text)
    if not res:
        return 0
    return int(float(res.group(1)) * scale(res.group(2)))


class HomeExpand(HomeBuild):
    def expand_buy_permit(self):
        """
        Buy the 家园扩建许可 at 闪亮奇珍 if it is unlocked and the coins stay above the reserve.

        Returns:
            str: 'bought', 'owned' (sold out: bought before), 'locked' (星识等级 too low), 'coins', 'failed'

        Pages:
            in: Any
            out: page_home
        """
        logger.hr('Expand: permit', level=2)
        self.ui_ensure(page_home_rare_shop)
        # 珍品道具, the tab of the permit
        results = []
        for _ in self.loop(skip_first=False, timeout=8):
            results = OCR_RARE_GRID.detect_and_ocr(self.device.image)
            if any(has_word(r.ocr_text, PERMIT) for r in results):
                break
            self.click_interval(RARE_TAB_ITEMS, interval=3)
        card = None
        state = 'failed'
        for result in results:
            if has_word(result.ocr_text, PERMIT):
                x1, y1, x2, y2 = result.box
                card = ClickButton((x1 - 40, y1 - 110, x2 + 20, y1 - 10), name='PERMIT_CARD')
                # the state of the card: 已售罄 or the lock of the level over its picture, else its price
                below = [r.ocr_text for r in Ocr((x1 - 60, y1 - 100, x2 + 40, y2 + 45), name='OCR_PERMIT_CARD')
                         .detect_and_ocr(self.device.image)]
                below += [r.ocr_text for r in Ocr((x1 - 20, y1 - 75, x2 + 20, y1 - 45), name='OCR_PERMIT_STATE')
                          .detect_and_ocr(self.device.image)]
                if any(has_word(t, '售罄') for t in below):
                    state = 'owned'
                elif any(has_word(t, '解锁') for t in below):
                    state = 'locked'
                else:
                    state = 'open'
                break
        if card is None:
            logger.warning(f'No {PERMIT} in 闪亮奇珍')
            state = 'failed'
        elif state == 'open':
            state = self.expand_buy_card(card)
        logger.attr('Permit', state)
        self.ui_ensure(page_home)
        return state

    def expand_buy_card(self, card):
        price = 0
        for _ in self.loop(skip_first=False, timeout=6):
            if has_word(OCR_RARE_CARD_TITLE.ocr_single_line(self.device.image), PERMIT):
                # the price fades in with the card
                price = parse_wan(OCR_RARE_PRICE.ocr_single_line(self.device.image))
                if price == PERMIT_PRICE:
                    break
                continue
            self.click_interval(card, interval=2)
        else:
            if not price:
                return 'failed'
        image = self.device.image
        coins = OCR_RARE_COINS.ocr_single_line(image)
        if coins <= 0:
            # 49.6万 on the bar: read the dashboard record instead
            coins = self.config.HomeCoin.Value
        if not self.appear(RARE_COIN) or price != PERMIT_PRICE:
            logger.warning(f'{PERMIT}: price {price} not 闪亮的硬币 {PERMIT_PRICE}, buy nothing')
            return 'failed'
        if coins - price < self.config.HomeFarm.CoinReserve:
            logger.info(f'Coins {coins} - {price} would go below the reserve')
            return 'coins'
        logger.info(f'Buy {PERMIT} for {price} 闪亮的硬币')
        for _ in self.loop(skip_first=False, timeout=10):
            if self.handle_reward():
                return 'bought'
            if self.appear_then_click(RARE_BUY, interval=3):
                continue
        return 'failed'

    def expand_hand_in(self):
        """
        Hand the permit to 栗栗花: 家园扩建 of her talk menu, 提交, the story scene skipped.

        Returns:
            bool: If handed in

        Pages:
            in: Any
            out: page_main in the open world
        """
        logger.hr('Expand: hand in', level=2)
        self.scene_enter()
        done = False
        if self.world_goto(SCENE_PLANE, SEED_SHOP_SPOT, threshold=1.5):
            for _ in self.loop(skip_first=False, timeout=60):
                if done and self.is_in_scene():
                    break
                if self.appear_then_click(EXPAND_SUBMIT, interval=3):
                    done = True
                    continue
                if done:
                    # the story scene of the expansion
                    self.device.stuck_record_clear()
                    self.ui_additional()
                    continue
                texts = OCR_TALK_MENU.detect_and_ocr(self.device.image)
                has_expand = any(has_word(r.ocr_text, TALK_EXPAND) for r in texts)
                if any(has_word(r.ocr_text, '小铺') for r in texts) and not has_expand:
                    # her menu without 家园扩建: handed in before
                    logger.info('No 家园扩建 at 栗栗花, the homestead is expanded already')
                    done = True
                    break
                for result in texts:
                    if has_word(result.ocr_text, TALK_EXPAND):
                        button = ClickButton(result.box, name='TALK_EXPAND')
                        self.click_interval(button, interval=3)
                        break
        self.scene_leave()
        logger.attr('Expanded', done)
        return done

    def expand(self):
        """
        家园扩建·一 once: buy the permit when 星识等级 allows and the coins stay above the reserve, hand it in.
        A locked permit is tried again the next game day.

        Returns:
            bool: If the homestead was expanded
        """
        conf = self.config.HomeBuild
        if conf.Expanded or self.config.HomeLevel.Value < EXPAND_HOME_LEVEL:
            return False
        today = server_day()
        if conf.ExpandTried == today:
            return False
        conf.ExpandTried = today
        state = self.expand_buy_permit()
        if state not in ('bought', 'owned'):
            return False
        if self.expand_hand_in():
            # new ground: the spots found full are forgotten with the old 家园扩建等级, see HomeBuild.place_key()
            conf.Expanded = 1
            return True
        return False
