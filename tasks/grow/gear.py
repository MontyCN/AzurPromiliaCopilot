import re

import numpy as np
from alasio.base.timer import Timer
from alasio.ext.cache import cached_property
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.grow.character.asset import CHARACTER_CHECK, EQUIP_TAB_ON
from assets.grow.gear.asset import (
    GEAR_ENHANCE_CHECK, GEAR_ENHANCE_CONFIRM, GEAR_ONE_KEY, GEAR_QUICK_ON,
    STAR_CANCEL, STAR_CONFIRM, STAR_CONFIRM_CHECK, STAR_ONE_KEY, STAR_RANK_UP, STAR_RANK_UP_CANCEL,
    STAR_RANK_UP_CHECK, STAR_RANK_UP_CONFIRM, STAR_RESULT, STAR_REWARD_READY, STAR_TAB_ON)
from assets.grow.soul.asset import SOUL_ENHANCE, SOUL_REPLACE_BACK, SOUL_REPLACE_CHECK
from assets.planner.asset import REPLACE_EQUIP, REPLACE_UNEQUIP
from module.base.button import ClickButton
from module.ocr.ocr import Digit, Ocr
from tasks.base.page import page_character
from tasks.grow.character import OCR_UNI, POPUP_BLANK
from tasks.grow.soul import EQUIP_TAB, GrowSoul
from tasks.planner.model import UNI, item_text
from tasks.planner.stock import OcrBagUni


class OcrRankUp(Ocr):
    def format_result(self, result):
        """
        Returns:
            int: The rank left by a 临阶, "Lv.1 >> Lv.2" is 1; 0 unless the second one is the next
        """
        ranks = [int(n) for n in re.findall(r'\d+', result)]
        return ranks[0] if len(ranks) == 2 and ranks[1] == ranks[0] + 1 else 0


# Tab 装备 of 角色: the five pieces above 详情 / 一键装备, left to right: earring, pants, weapon, top, ring
GEAR_SLOTS = (
    ClickButton((892, 400, 932, 480), name='GEAR_SLOT_1'),
    ClickButton((955, 420, 995, 500), name='GEAR_SLOT_2'),
    ClickButton((1017, 400, 1057, 480), name='GEAR_SLOT_3'),
    ClickButton((1087, 420, 1127, 500), name='GEAR_SLOT_4'),
    ClickButton((1139, 400, 1179, 480), name='GEAR_SLOT_5'),
)
# The upper part of each capsule, without its red dot: near black behind a piece, the 3D scene shines through grey when
# the slot is empty. Share of dark pixels: 0.16 (a large bright weapon) to 0.84 with a piece, 0.00 without
# Gear.slot of each, left to right
GEAR_SLOT_IDS = (4, 3, 1, 2, 5)
GEAR_SLOT_TOPS = ((894, 382, 930, 432), (957, 402, 993, 452), (1017, 382, 1053, 432), (1078, 402, 1114, 452),
                  (1139, 382, 1175, 432))
GEAR_SLOT_FILLED = 0.08
STAR_TAB = ClickButton((235, 660, 315, 686), name='STAR_TAB')
# 装备强化: the current level of "02 » 03", the materials, the 尤尼 of 强化
OCR_GEAR_LEVEL = Digit((988, 128, 1036, 166), name='OCR_GEAR_LEVEL')
GEAR_MATERIALS = tuple((x1 + 4, 557, x2 - 4, 579) for x1, x2 in ((860, 947), (955, 1042), (1050, 1137), (1145, 1232)))
# The line in the colour of the item's quality runs over the top rows of the cell: the gold one of 幻彩的灵粹 counted as
# red text (12-23: 23/1 was short, 霜雪万年 stayed at +12). Red pixels of a count: 18 to 54, none in a white one
GEAR_LINE = 3
GEAR_RED = 8
OCR_GEAR_COST = Digit((895, 610, 975, 636), name='OCR_GEAR_COST')
# The confirm of 一键赐予: the cost bar (element particles of one or more elements, then 尤尼; its items move with
# their number, green, 尤尼 the last one), the 尤尼 owned (top right, further right than on the other pages)
STAR_COST_LINE = (270, 508, 1000, 533)
# An icon stands between two numbers of the line, some 40 px, the digits of one are 3 px apart at most
STAR_COST_GAP = 15
OCR_STAR_OWNED = OcrBagUni((1160, 24, 1252, 52), name='OCR_STAR_OWNED')
# From here on the pill of the 尤尼 owned is abbreviated and says only how many there are at least: '1m' for 1,254,560
UNI_ABBREVIATED = 1_000_000
# 临阶预览: the rank and the next one ("Lv.1 >> Lv.2"), the 尤尼 on its button, the 尤尼 owned
OCR_RANK_UP_RANK = OcrRankUp((780, 305, 945, 333), name='OCR_RANK_UP_RANK')
OCR_RANK_UP_COST = Digit((904, 521, 956, 544), name='OCR_RANK_UP_COST')
OCR_RANK_UP_OWNED = OcrBagUni((1165, 25, 1240, 51), name='OCR_RANK_UP_OWNED')


def red_pixels(image, area):
    """Pixels of red text, the count of a material the game has too few of"""
    x1, y1, x2, y2 = area
    pixels = image[y1:y2, x1:x2].reshape(-1, 3).astype(np.int16)
    r, g, b = pixels[:, 0], pixels[:, 1], pixels[:, 2]
    return int(((r > 170) & (r - g > 60) & (r - b > 60)).sum())


def gear_slots_unseen(image):
    """
    Slots of the tab 装备 that show no piece: empty, still fading in, or behind something bright

    Returns:
        list[int]: 0 to 4, left to right
    """
    unseen = []
    for slot, (x1, y1, x2, y2) in enumerate(GEAR_SLOT_TOPS):
        if (image[y1:y2, x1:x2].max(axis=2) < 60).mean() < GEAR_SLOT_FILLED:
            unseen.append(slot)
    return unseen


def star_cost_uni(image):
    """
    Args:
        image (np.ndarray): Screenshot of the confirm of 一键赐予

    Returns:
        int: 尤尼 it costs, the last number of the cost line, 0 if not read
    """
    x1, y1, x2, y2 = STAR_COST_LINE
    line = image[y1:y2, x1:x2].astype(int)
    green = (line[..., 1] - line[..., 0] > 25) & (line[..., 1] - line[..., 2] > 25)
    columns = np.flatnonzero(green.sum(axis=0) >= 2)
    if not columns.size:
        return 0
    start = columns[np.append(0, np.flatnonzero(np.diff(columns) > STAR_COST_GAP) + 1)[-1]]
    area = (x1 + int(start) - 4, y1, x1 + int(columns[-1]) + 5, y2)
    return Digit(area, name='OCR_STAR_COST').ocr_single_line(image)


class GrowGear(GrowSoul):
    # What a confirm of the tab 星赐 showed on the frame before, pressed once two frames agree
    star_confirm_read = None

    def gear_tab_enter(self, row, fast=False):
        """
        Args:
            row (int): Roster row of the character
            fast (bool): Without the wait for its pieces, the caller compares the one it opens

        Pages:
            in: Any
            out: page_character, tab 装备 of that character
        """
        if fast:
            self.ui_ensure(page_character)
            self.character_pick(row)
        else:
            self.character_show(row)
        for _ in self.loop(timeout=20):
            if self.appear(EQUIP_TAB_ON):
                break
            if self.appear(CHARACTER_CHECK) and self.get_interval_timer(EQUIP_TAB, interval=3).reached():
                self.device.click(EQUIP_TAB)
                self.interval_reset(EQUIP_TAB, interval=3)
        # The pieces fade in with the tab
        if not fast:
            self.wait_until_stable(GEAR_ONE_KEY)

    def gear_slot_is_empty(self, slot):
        """
        The second look at a slot that shows no piece: 装备替换 opened from it offers 装备 for an empty slot with
        something to put in, 卸下 for a slot in use.

        Args:
            slot (int): 0 to 4, left to right on the tab 装备

        Pages:
            in: page_character, tab 装备
            out: page_character, tab 装备
        """
        button = GEAR_SLOTS[slot]
        empty = False
        stable = Timer(1, count=3)
        for _ in self.loop(timeout=12):
            if self.appear(EQUIP_TAB_ON):
                if self.get_interval_timer(button, interval=3).reached():
                    self.device.click(button)
                    self.interval_reset(button, interval=3)
                continue
            if not self.appear(SOUL_REPLACE_CHECK):
                continue
            if self.appear(REPLACE_UNEQUIP):
                break
            if not self.appear(REPLACE_EQUIP):
                stable.clear()
                continue
            if not stable.started():
                stable.start()
            if stable.reached():
                empty = True
                break
        else:
            logger.info(f'Nothing to equip in slot {slot + 1}')
        self.gear_leave()
        return empty

    def gear_has_empty_slot(self, row):
        """
        Returns:
            bool: If a slot of the character is empty and the bag has a piece for it

        Pages:
            in: Any
            out: page_character, tab 装备
        """
        self.gear_tab_enter(row)
        # The pieces fade in one by one
        unseen = None
        stable = Timer(1.5, count=3).start()
        for _ in self.loop(timeout=8):
            now = gear_slots_unseen(self.device.image)
            if not now:
                return False
            if now != unseen:
                unseen = now
                stable.reset()
                continue
            if stable.reached():
                break
        logger.attr('GearSlotsUnseen', [slot + 1 for slot in unseen])
        return any(self.gear_slot_is_empty(slot) for slot in unseen)

    def gear_equip(self, row):
        """
        Setting GearEquip. 一键装备 picks by the numbers of each piece alone: it takes sets apart and puts on weapons
        of a foreign element, so by default only a member with an empty slot gets it.

        Returns:
            bool: If it was pressed: pieces have moved

        Pages:
            in: Any
            out: page_character, tab 装备
        """
        mode = self.config.Grow.GearEquip
        if mode == 'keep':
            return False
        if mode == 'empty' and not self.gear_has_empty_slot(row):
            logger.info(f'Character {row} has no empty slot to fill, its gear stays')
            return False
        self.gear_one_key(row)
        return True

    def gear_one_key(self, row):
        """
        一键装备: the game puts the best free gear and 灵子 of the bag on the character, nothing is spent.
        It asks 可能会卸下已装备的部位，是否继续？ first.

        Pages:
            in: Any
            out: page_character, tab 装备
        """
        logger.info(f'One-key equip of character {row}')
        self.gear_tab_enter(row)
        clicked = False
        settle = Timer(2, count=4)
        for _ in self.loop(timeout=30):
            if self.handle_popup_confirm():
                clicked = True
                settle.reset()
                continue
            if not self.appear(EQUIP_TAB_ON):
                settle.reset()
                continue
            if not clicked:
                if self.appear_then_click(GEAR_ONE_KEY, interval=3):
                    settle.reset()
                    clicked = True
                continue
            if not settle.started():
                settle.start()
            if settle.reached():
                break

    def gear_piece_shown(self, gear, level):
        """
        Compare the piece on 装备替换 with the one that is meant, before anything is spent on it: the pieces of a tab
        follow the ring of the roster late, a tap on a slot before that opens the piece of the member before.

        Args:
            gear (Gear):
            level (int): Its level

        Returns:
            bool: If it is that piece at that level

        Pages:
            in: 装备替换
        """
        shown = '', 0
        for _ in self.loop(timeout=3):
            if not self.appear(SOUL_REPLACE_CHECK):
                continue
            shown = self.gear_title_read()
            if shown == (gear.cn, level):
                return True
        logger.warning(f'装备替换 shows {shown[0]} +{shown[1]}, not {gear.cn} +{level}')
        return False

    def gear_enhance_open(self, row, slot, gear, level, twin=False):
        """
        gear_enhance_enter() of the piece that is meant: compared on 装备替换, once more after the full wait for the
        character if it is another one.

        Args:
            row (int): Roster row of the character
            slot (int): 0 to 4, left to right on the tab 装备
            gear (Gear): The piece, None if not known: only the full wait then
            level (int): Its level
            twin (bool): If another member has the same piece at the same level, which the page cannot tell apart

        Returns:
            bool: If the page 装备强化 of that piece is open

        Pages:
            in: Any
            out: 装备强化 of the piece if True, page_character else
        """
        if gear is None or level is None:
            if self.gear_enhance_enter(row, slot):
                return True
            logger.info('No gear in this slot')
            return False
        for fast in ((False,) if twin else (True, False)):
            if self.gear_enhance_enter(row, slot, gear, level, fast=fast):
                return True
            # The next try is the full wait, also with the ring on that row already
            self.character_shown = None
            self.gear_leave()
        logger.warning(f'{gear.cn} +{level} of character {row} not found, nothing is spent on it')
        return False

    def gear_enhance_enter(self, row, slot, gear=None, level=0, fast=False):
        """
        Args:
            row (int): Roster row of the character
            slot (int): 0 to 4, left to right on the tab 装备
            gear (Gear): The piece that has to be there, None if not known
            level (int): Its level
            fast (bool): As gear_tab_enter()

        Returns:
            bool: If the page 装备强化 of that piece is open, False if the slot is empty or has another one

        Pages:
            in: Any
            out: 装备强化 of the piece, 装备替换 of another one
        """
        self.gear_tab_enter(row, fast=fast)
        button = GEAR_SLOTS[slot]
        compared = gear is None
        for _ in self.loop(timeout=30):
            if self.appear(GEAR_ENHANCE_CHECK):
                break
            if self.appear(SOUL_REPLACE_CHECK):
                if not compared:
                    if not self.gear_piece_shown(gear, level):
                        return False
                    compared = True
                if self.appear_then_click(SOUL_ENHANCE, interval=3):
                    continue
                continue
            if self.appear(EQUIP_TAB_ON) and self.get_interval_timer(button, interval=3).reached():
                self.device.click(button)
                self.interval_reset(button, interval=3)
                continue
        else:
            return False
        self.wait_until_stable(GEAR_ENHANCE_CONFIRM)
        # One level a tap: the materials shown are those of the next level
        for _ in self.loop(timeout=10):
            if not self.appear(GEAR_QUICK_ON):
                break
            self.appear_then_click(GEAR_QUICK_ON, interval=2)
        return True

    def gear_enhance_affordable(self, uni_reserve, items=(), stock=None):
        """
        Args:
            uni_reserve (int): 尤尼 kept
            items (Sequence[tuple[tuple, int]]): (item, amount) of the next level in the order of the cells, if known
            stock (dict[tuple, int]): What is read of them is added, for the levels behind this one

        Returns:
            tuple[bool, int, int]: (if the next level can be paid above the reserve, 尤尼 it costs, 尤尼 owned);
                the material cells that are short are left in gear_cells_short

        Pages:
            in: 装备强化
        """
        image = self.device.image
        self.gear_cells_short = []
        if not self.appear(GEAR_ENHANCE_CONFIRM):
            # At the highest level there is no 强化
            return False, 0, OCR_UNI.ocr_single_line(image)
        cost = OCR_GEAR_COST.ocr_single_line(image)
        uni = OCR_UNI.ocr_single_line(image)
        cells = GEAR_MATERIALS[:len(items)] if items else GEAR_MATERIALS
        counts = []
        for i, area in enumerate(cells):
            needed = items[i][1] if items else 0
            text, owned, enough = self.gear_material_read(area, needed)
            counts.append(text)
            if not enough:
                self.gear_cells_short.append(i)
            if stock is not None and items and owned is not None:
                stock[items[i][0]] = owned
        logger.attr('GearLevelCost', f'{[c for c in counts if c]} + {cost} 尤尼')
        return self.gear_level_paid(self.gear_cells_short, cost, uni, uni_reserve), cost, uni

    def gear_material_read(self, area, needed=0):
        """
        Owned / needed of a material. The numbers decide; the game writes the owned one red where it is too few, which
        tells where the numbers cannot be read. Where the two do not agree the cell is read a second time.

        Args:
            area (tuple[int, int, int, int]): Of GEAR_MATERIALS
            needed (int): Amount the level needs, 0 if not known. A read with another one is a misread

        Returns:
            tuple[str, int | None, bool]: (text read, amount owned or None if not read, if it is enough)

        Pages:
            in: 装备强化
        """
        for attempt in range(2):
            if attempt:
                self.device.screenshot()
            image = self.device.image
            text = Ocr(area, name='OCR_GEAR_MATERIAL').ocr_single_line(image).strip()
            red = red_pixels(image, (area[0], area[1] + GEAR_LINE, area[2], area[3])) > GEAR_RED
            match = re.match(r'^(\d+)/(\d+)$', text)
            if not match and not needed:
                # The piece is not known: a cell without a material, or only the colour tells
                return text, None, not red
            # '7618' is 76/8, its slash read as a 1: only believed where the colour says the same
            slash = re.match(rf'^(\d+)1{needed}$', text)
            if not match and slash and (int(slash.group(1)) >= needed) != red:
                return text, int(slash.group(1)), not red
            if not match or needed and int(match.group(2)) != needed:
                owned, enough = None, not red
                continue
            owned = int(match.group(1))
            enough = owned >= int(match.group(2))
            if enough != red:
                break
        return text, owned, enough

    def gear_level_paid(self, short, cost, uni, uni_reserve):
        """
        Returns:
            bool: If nothing is short of the next level, else what is goes to grow_short
        """
        if short:
            logger.info(f'Materials short: cells {short}')
            self.grow_short.add('gear')
            return False
        if uni - cost < uni_reserve:
            logger.info(f'尤尼 {uni} - {cost} below the reserve {uni_reserve}')
            self.grow_short.add('uni')
            return False
        return True

    @cached_property
    def gear_items_short(self):
        """
        Returns:
            set[tuple]: Items (table, id) the pieces raised this run were short of, see gear_enhance()
        """
        return set()

    def gear_level_items(self, gear, level):
        """
        The items of the next level in the order of their cells on 装备强化 (the 尤尼 are on the button).

        Returns:
            list[tuple]: (table, id), [] if the piece is not known
        """
        return [item for item, _ in self.gear_level_cost(gear, level)]

    def gear_level_cost(self, gear, level):
        """
        Returns:
            list[tuple[tuple, int]]: gear_level_items() with the amount of each
        """
        if gear is None or level > gear.max_level:
            return []
        return [((table, ident), amount) for table, ident, amount in gear.levels[level] if (table, ident) != UNI]

    def gear_enhance(self, row, slot, uni_reserve, max_levels=15, goal=None, gear=None, level=None, twin=False):
        """
        Raise one piece of gear a level at a time while the materials are there and 尤尼 stays above the reserve.

        Args:
            row (int): Roster row of the character
            slot (int): 0 to 4, left to right on the tab 装备
            uni_reserve (int): 尤尼 kept
            max_levels (int): At most this many levels
            goal (int): Level to stop at, None for the highest
            gear (Gear): The piece, if known: an item a piece before it was short of (gear_items_short) is then not
                spent on it, and what this one is short of is added there. Compared with the page before
            level (int): Its level, for the comparison
            twin (bool): As gear_enhance_open()

        Returns:
            int: Levels gained

        Pages:
            in: Any
            out: page_character, tab 装备
        """
        logger.hr(f'Gear enhance: character {row}, slot {slot + 1}', level=3)
        if not self.gear_enhance_open(row, slot, gear, level, twin=twin):
            return 0
        self.device.screenshot()
        start = level = OCR_GEAR_LEVEL.ocr_single_line(self.device.image)
        spent = 0
        # Owned of the items of this piece, as read and less what its levels took
        stock = {}
        uni = 0
        for _ in range(max_levels):
            if goal is not None and level >= goal:
                break
            step = self.gear_level_cost(gear, level)
            items = [item for item, _ in step]
            kept = self.gear_items_short.intersection(items)
            if kept:
                logger.info(f'Kept for a piece before this one: {[item_text(item) for item in kept]}')
                break
            if step and uni and all(item in stock for item in items):
                # The cells show the same items as before, less what was spent
                cost = gear.levels[level][-1][2]
                self.gear_cells_short = [i for i, (item, amount) in enumerate(step) if stock[item] < amount]
                logger.attr('GearLevelCost', f'{[f"{stock[item]}/{amount}" for item, amount in step]} + {cost} 尤尼, '
                                             f'by the levels before')
                ok = self.gear_level_paid(self.gear_cells_short, cost, uni, uni_reserve)
            else:
                ok, cost, uni = self.gear_enhance_affordable(uni_reserve, items=step, stock=stock)
            if not ok:
                self.gear_items_short.update(items[i] for i in self.gear_cells_short if i < len(items))
                if cost and uni - cost < uni_reserve:
                    self.gear_items_short.add(UNI)
                break
            self.device.click(GEAR_ENHANCE_CONFIRM)
            highest = level + 1 >= gear.max_level if gear is not None else None
            if not self.gear_level_bought(level, uni, cost, highest):
                logger.warning('No 尤尼 spent on the tap, stop')
                break
            self.device.click_record_remove(GEAR_ENHANCE_CONFIRM)
            level += 1
            spent += cost
            for item, amount in step:
                if item in stock:
                    stock[item] -= amount
            if highest:
                logger.info(f'Highest level +{level}')
                break
            if goal is not None and level >= goal:
                break
            # The next level's materials fade in; at the highest level there is no 强化 any more
            self.wait_until_stable(GEAR_ENHANCE_CONFIRM)
            if not self.appear(GEAR_ENHANCE_CONFIRM):
                logger.info(f'Highest level +{level}')
                break
            # The pill shows 1,000,000 and more as '1m': how much is left of it is not known, read it again
            uni = uni - cost if uni < UNI_ABBREVIATED else OCR_UNI.ocr_single_line(self.device.image)
        if level > start:
            self.spending.add(f'gear character row {row} slot {slot + 1}', start, level, {}, spent)
        self.gear_leave()
        return level - start

    def gear_level_bought(self, level, uni, cost, highest):
        """
        Wait for the level after a tap on 强化. It turns ~2 s after the tap, after a flash. The 尤尼 owned drop by the
        cost of the button: that is the level bought, also at the last level where the page shows the highest level
        alone (no 强化, the level read fails there: three rarity-2 pieces were read as stuck at +6 at their +7). At
        1,000,000 尤尼 and more the pill shows an abbreviated '1m', there the level read counts, and for the last level
        that 强化 is gone (12-23: a ring at its +12 counted as not bought).

        Args:
            level (int): Level before the tap
            uni (int): 尤尼 owned before it
            cost (int): 尤尼 the level costs
            highest (bool | None): If the level bought is the highest of the piece, None if that is not known

        Returns:
            bool: If the level was bought
        """
        gone = Timer(1.5, count=3)
        for _ in self.loop(timeout=8):
            if self.handle_level_up_popup():
                continue
            if not self.appear(GEAR_ENHANCE_CHECK):
                continue
            if uni < UNI_ABBREVIATED:
                if OCR_UNI.ocr_single_line(self.device.image) == uni - cost:
                    return True
                continue
            if highest is not False:
                if self.appear(GEAR_ENHANCE_CONFIRM):
                    gone.clear()
                elif not gone.started():
                    gone.start()
                elif gone.reached():
                    return True
                if highest:
                    continue
            if OCR_GEAR_LEVEL.ocr_single_line(self.device.image) > level:
                return True
        return False

    def gear_leave(self):
        """
        Pages:
            in: 装备强化 or 装备替换
            out: page_character
        """
        for _ in self.loop(timeout=30):
            if self.appear(CHARACTER_CHECK):
                break
            if self.handle_level_up_popup():
                continue
            if self.appear_then_click(SOUL_REPLACE_BACK, interval=2):
                continue

    def handle_star_confirm(self, uni_reserve):
        """
        The confirm of 一键赐予: 完成星赐将消耗以下道具，是否进行一键星赐, with the runes it gives and their
        cost.

        Returns:
            int | None: 尤尼 it costs once confirmed, None if the dialog is not there (or not read twice the same yet),
                0 when cancelled for the reserve.
        """
        if not self.appear(STAR_CONFIRM_CHECK):
            self.star_confirm_read = None
            return None
        # The dialog slides in, read until two frames agree
        read = OCR_STAR_OWNED.ocr_single_line(self.device.image), star_cost_uni(self.device.image)
        if read != self.star_confirm_read or not all(read):
            self.star_confirm_read = read
            return None
        owned, cost = read
        logger.attr('StarCost', f'{cost} 尤尼, owned {owned}{" or more" if owned >= UNI_ABBREVIATED else ""}')
        if owned - cost < uni_reserve:
            logger.info(f'尤尼 {owned} - {cost} below the reserve {uni_reserve}, cancel')
            self.appear_then_click(STAR_CANCEL, interval=3)
            return 0
        if self.appear_then_click(STAR_CONFIRM, interval=3):
            return cost
        return None

    def star_tab_enter(self, row):
        """
        Pages:
            in: Any
            out: page_character, tab 星赐 of the character
        """
        self.character_show(row)
        for _ in self.loop(timeout=20):
            if self.appear(STAR_TAB_ON):
                break
            if self.appear(CHARACTER_CHECK) and self.get_interval_timer(STAR_TAB, interval=3).reached():
                self.device.click(STAR_TAB)
                self.interval_reset(STAR_TAB, interval=3)
        # The runes turn in
        self.wait_until_stable(STAR_ONE_KEY)

    def handle_star_result(self):
        """
        What a gift of the tab 星赐 shows: LEVEL UP of a rune or of the 临阶度, closed by a tap below, or an 获得.

        Returns:
            bool: If handled
        """
        if self.appear(STAR_RESULT):
            if self.get_interval_timer(POPUP_BLANK, interval=1.5).reached():
                self.device.click(POPUP_BLANK)
                self.interval_reset(POPUP_BLANK, interval=1.5)
            return True
        return self.handle_level_up_popup() or self.handle_reward()

    def star_one_key(self, row, uni_reserve):
        """
        一键赐予 of the tab 星赐: every rune of the current rank the character can be given (each a skill level or
        stats, for element particles and 尤尼), after its confirm with the cost.

        Returns:
            int | None: 尤尼 spent, 0 if no rune was given, None if it was refused for the reserve

        Pages:
            in: page_character, tab 星赐
            out: page_character, tab 星赐
        """
        if not self.appear(STAR_ONE_KEY):
            logger.info('Nothing to give')
            return 0
        self.device.click(STAR_ONE_KEY)
        cost = 0
        refused = given = False
        settle = Timer(3, count=6).start()
        for _ in self.loop(timeout=40):
            paid = self.handle_star_confirm(uni_reserve)
            if paid is not None:
                cost = paid or cost
                refused |= not paid
                settle.reset()
                continue
            if self.handle_popup_confirm():
                settle.reset()
                continue
            if self.handle_star_result():
                given = True
                settle.reset()
                continue
            if not self.appear(STAR_TAB_ON):
                settle.reset()
                continue
            if settle.reached():
                break
        else:
            logger.warning('一键赐予 did not end, leave it')
            self.appear_then_click(STAR_CANCEL)
        if cost and given:
            self.spending.add(f'星赐 one-key character row {row}', 0, 0, {}, cost)
            return cost
        if cost:
            logger.warning(f'一键赐予 confirmed for {cost} 尤尼 but no LEVEL UP seen, not counted as spent')
        return None if refused else 0

    def handle_star_rank_up(self, uni_reserve, rank, expected):
        """
        The confirm of 临阶, 临阶预览: the stats of the next rank and the 尤尼 it costs. Nothing is pressed before rank,
        cost and 尤尼 owned are read twice the same, and only on the rank and the cost expected: another one is a
        misread, and with it the wrong boss material, which the page does not name.

        Args:
            uni_reserve (int): 尤尼 kept
            rank (int): The rank read on the tab
            expected (int): 尤尼 the 临阶 out of it costs by the game data

        Returns:
            int | None: 尤尼 it costs once confirmed, None if the dialog is not there or not read yet, 0 when cancelled
        """
        if not self.appear(STAR_RANK_UP_CHECK):
            self.star_confirm_read = None
            return None
        image = self.device.image
        read = tuple(ocr.ocr_single_line(image) for ocr in (OCR_RANK_UP_RANK, OCR_RANK_UP_COST, OCR_RANK_UP_OWNED))
        if read != self.star_confirm_read or not all(read):
            self.star_confirm_read = read
            return None
        shown, cost, owned = read
        logger.attr('StarRankUpCost', f'rank {shown} -> {shown + 1}, {cost} 尤尼, owned {owned}')
        if (shown, cost) != (rank, expected):
            if self.appear_then_click(STAR_RANK_UP_CANCEL, interval=3):
                logger.warning(f'临阶 out of rank {shown} for {cost} 尤尼 on the page, rank {rank} for {expected} on '
                               f'the tab, cancel')
                return 0
            return None
        if owned - cost < uni_reserve:
            if self.appear_then_click(STAR_RANK_UP_CANCEL, interval=3):
                logger.info(f'尤尼 {owned} - {cost} below the reserve {uni_reserve}, cancel')
                self.grow_short.add('uni')
                return 0
            return None
        if self.appear_then_click(STAR_RANK_UP_CONFIRM, interval=3):
            return cost
        return None

    def star_rank_up(self, row, uni_reserve, rank, expected):
        """
        Press 临阶. The button takes the place of 一键赐予 once the five runes of the rank are given and the level of
        the character allows the next one; before that level there is 前往升级.

        12-22: after the press the tab is in sight again for some 3 s, with the runes of the next rank, before LEVEL UP
        opens over it. So the tab ends this only once LEVEL UP was closed, or has not come for 15 s.

        Args:
            row (int): Roster row of the character
            uni_reserve (int), rank (int), expected (int): See handle_star_rank_up()

        Returns:
            int: 尤尼 of the 临阶 confirmed, 0 if none was. If the rank rose is for the tab to say, not for the press

        Pages:
            in: page_character, tab 星赐
            out: page_character, tab 星赐
        """
        cost = 0
        level_up = refused = False
        settle = Timer(3, count=6).start()
        opens = Timer(15, count=8).start()
        # 临阶预览 is read and gone after the press well before this
        stays = Timer(12, count=12)
        late = Timer(15, count=15)
        asks = Timer(10, count=10)
        for _ in self.loop(timeout=50):
            if self.appear(STAR_RANK_UP_CHECK):
                if refused:
                    # Decided to leave, whatever the page reads now
                    self.star_rank_up_close()
                    settle.reset()
                    continue
                if not stays.started():
                    stays.start()
                paid = self.handle_star_rank_up(uni_reserve, rank, expected)
                if paid:
                    cost = paid
                elif paid == 0 or stays.reached():
                    if paid is None:
                        logger.warning(f'临阶 of character {row} was not {"accepted" if cost else "readable"}, '
                                       f'leave 临阶预览')
                    self.star_rank_up_close()
                    refused = True
                settle.reset()
                continue
            # No dialog but 临阶预览 is known here, what another one asks is not agreed to. By its 确认: the 取消 of
            # 临阶预览 looks like that of the dialog while the page fades in
            if self.appear(POPUP_CONFIRM):
                if self.handle_popup_cancel():
                    logger.warning(f'临阶 of character {row} asks something not known, cancel')
                    refused = True
                if not asks.started():
                    asks.start()
                if asks.reached():
                    logger.warning(f'临阶 of character {row}: the dialog does not close')
                    break
                settle.reset()
                continue
            level_up = level_up or bool(self.appear(STAR_RESULT))
            if self.handle_star_result():
                settle.reset()
                continue
            if not self.appear(STAR_TAB_ON):
                settle.reset()
                continue
            if level_up or refused:
                if settle.reached():
                    break
                continue
            if cost:
                if not late.started():
                    late.start()
                if late.reached():
                    logger.warning(f'No LEVEL UP after the 临阶 of character {row}')
                    break
                continue
            if opens.reached():
                break
            if self.appear_then_click(STAR_RANK_UP, interval=5):
                continue
        return cost

    def star_rank_up_close(self):
        """
        Pages:
            in: 临阶预览
            out: page_character, tab 星赐
        """
        for _ in self.loop(timeout=10):
            if self.appear(STAR_TAB_ON):
                break
            if self.appear_then_click(STAR_RANK_UP_CANCEL, interval=2):
                continue

    def star_reward_claim(self):
        """
        临阶度提升奖励: while the chest next to 属性加成 is lit, a tap on it claims what the ranks reached give.

        Pages:
            in: page_character, tab 星赐
            out: page_character, tab 星赐
        """
        settle = Timer(1.5, count=3).start()
        for _ in self.loop(timeout=20):
            if self.handle_reward():
                settle.reset()
                continue
            if self.appear_then_click(STAR_REWARD_READY, interval=3):
                logger.info('Claim 临阶度提升奖励')
                settle.reset()
                continue
            if not self.appear(STAR_TAB_ON):
                settle.reset()
                continue
            if settle.reached():
                break
