from dataclasses import dataclass, field, replace
from typing import Dict, List

import numpy as np
from alasio.base.timer import Timer
from alasio.ext.cache import cached_property
from alasio.logger import logger

from assets.base.page.asset import MENU_CLOSE
from assets.grow.character.asset import (
    CHARACTER_CHECK, CHARACTER_LEVEL_UP, DETAIL_TAB_ON, TEAM_BADGE_1, TEAM_BADGE_2, TEAM_BADGE_3)
from assets.grow.kibo.asset import FEED_REFUND
from assets.grow.level.asset import CELL_MINUS, LEVEL_CAPPED, LEVEL_CHECK, LEVEL_CONFIRM, LEVEL_UP_POPUP
from module.base.button import ClickButton, get_button
from module.exception import GameStuckError
from module.ocr.ocr import Digit, DigitCounter, Ocr
from tasks.base.account import player_level_save
from tasks.base.page import page_character, page_menu
from tasks.base.ui import UI
from tasks.grow.cells import LEVEL_CELLS, Cell, stock_of
from tasks.grow.keywords import ExpItem
from tasks.grow.plan import stock_exp
from tasks.planner.stock import OcrBagUni

# 星识等级 on the main menu, "Lv.25" right of the player name; the name itself is never read
OCR_PLAYER_LEVEL = Ocr((425, 52, 480, 75), name='OCR_PLAYER_LEVEL')

# Roster of 角色: portraits down the left, the team first, each member with the badge of its slot
ROSTER_X = 68
ROSTER_Y = 138
ROSTER_PITCH = 80
ROSTER_VISIBLE = 7
# Below it the last portrait in sight fades out
ROSTER_BOTTOM = 620
TEAM_BADGES = (TEAM_BADGE_1, TEAM_BADGE_2, TEAM_BADGE_3)
# Selected character: level and exp on the bar at the right, "33" and "46/2400"
OCR_CHAR_LEVEL = Digit((930, 220, 970, 243), name='OCR_CHAR_LEVEL')
OCR_CHAR_EXP = DigitCounter((1095, 223, 1170, 241), name='OCR_CHAR_EXP')
# Its kibo at the bottom left, "23⁄乌尔"
OCR_KIBO_BADGE = Ocr((128, 586, 250, 610), name='OCR_KIBO_BADGE')
DETAIL_TAB = ClickButton((96, 660, 196, 686), name='DETAIL_TAB')
# Its 生命, 攻击, 防御 in the rows below the bar, the totals with gear and 灵子 (末音 Lv49: 2913 here, the summary of
# 装备 > 详情 had 2443+512 at Lv50). Not read on that summary any more: a set effect moves its rows down, it read
# '' / '0.0%' / '565' as HP / ATK / DEF (production 12-04 07:25 and 07:33)
OCR_STATS = (
    Digit((1110, 333, 1206, 354), name='OCR_STAT_HP'),
    Digit((1110, 362, 1206, 383), name='OCR_STAT_ATK'),
    Digit((1110, 391, 1206, 412), name='OCR_STAT_DEF'),
)

# 升级 panel: the level ring and its exp, the 尤尼 owned
OCR_PANEL_LEVEL = Digit((1000, 125, 1078, 168), name='OCR_PANEL_LEVEL')
OCR_PANEL_EXP = DigitCounter((1000, 168, 1078, 188), name='OCR_PANEL_EXP')
OCR_UNI = OcrBagUni((1095, 24, 1175, 50), name='OCR_UNI')
# LEVEL UP after a level-up is closed by a tap anywhere
POPUP_BLANK = ClickButton((560, 600, 720, 660), name='POPUP_BLANK')
# Taps on an item to give before its count is read again
GIVE_BURST = 10
# 尤尼 a level-up costs per exp (measured: 100 exp cost 20, 55100 cost 11020)
UNI_PER_EXP = 0.2


def roster_button(row):
    y = ROSTER_Y + ROSTER_PITCH * row
    # The game does not take a tap on the faded part of the last portrait (12-23: one at y 631)
    return ClickButton((ROSTER_X - 25, y - 25, ROSTER_X + 25, min(y + 25, ROSTER_BOTTOM)), name=f'ROSTER_{row}')


# The portrait selected has a white ring around it, 33 to 39 px from its center. The share of white pixels on the best
# circle of it is 0.66 to 0.93 and the space outside of it is darker by 0.47 or more; beside a white background both
# are white, up to 0.19 apart (97 frames of three accounts).
ROSTER_RING = (33, 39)
ROSTER_RING_OUTSIDE = 45
ROSTER_RING_WHITE = 0.6
ROSTER_RING_CONTRAST = 0.35
ROSTER_RING_Y = 136
ROSTER_RING_PITCH = 81.5


def roster_selected(image):
    """
    Returns:
        int | None: Roster row of the character selected, on every tab of 角色; None if it is not one of the rows in
            sight or cannot be told
    """
    top = ROSTER_RING_Y - 50
    white = image[top:ROSTER_BOTTOM, ROSTER_X - 50:ROSTER_X + 50].min(axis=2) > 205
    ys, xs = np.ogrid[:white.shape[0], :white.shape[1]]
    found = []
    for row in range(ROSTER_VISIBLE):
        distance = np.hypot(ys - 50 - ROSTER_RING_PITCH * row, xs - 50)
        ring = max(white[abs(distance - radius) <= 1].mean() for radius in range(ROSTER_RING[0], ROSTER_RING[1] + 1))
        outside = white[abs(distance - ROSTER_RING_OUTSIDE) <= 2].mean()
        if ring > ROSTER_RING_WHITE and ring - outside > ROSTER_RING_CONTRAST:
            found.append(row)
    return found[0] if len(found) == 1 else None


def leading_number(text):
    """'23乌尔' -> 23, '50/蓬尾狐' -> 50, 0 if it does not start with digits"""
    digits = ''
    for char in text:
        if char.isdigit():
            digits += char
        elif digits:
            break
    return int(digits) if digits else 0


def kibo_badge_level(text):
    """
    Level of a kibo from its badge, '31小夜蝠' -> 31. A Lv.1 badge's thin 1 reads as a letter ('y笑般若', 12-18 live)
    or not at all: a badge with a kibo's name and no number is level 1, a badge without a kibo is 0.
    """
    level = leading_number(text)
    if level:
        return level
    from tasks.kibo.keywords import KiboSpecies
    names = {s.cn for s in KiboSpecies.instances.values() if s.cn}
    return 1 if any(name in text for name in names) else 0


@dataclass
class Panel:
    """What a level-up panel shows"""
    level: int
    exp: int
    # Exp to the next level, 0 if not shown
    total: int
    cells: List[Cell]
    uni: int
    # Cannot level up now, e.g. 星识等级30可继续升级
    capped: bool

    @property
    def stock(self) -> Dict[ExpItem, int]:
        return stock_of(self.cells)


@dataclass
class Stats:
    hp: int
    atk: int
    defence: int

    def __str__(self):
        return f'HP {self.hp} / ATK {self.atk} / DEF {self.defence}'


def given_uni(given):
    """
    Args:
        given (dict[ExpItem, int]): 星脉结晶 given to a character or a 灵子

    Returns:
        int: 尤尼 that costs. Not from the 尤尼 read before and after: from 1,000,000 on those are '1m', a difference of
            nothing or of a million
    """
    return int(sum(item.exp * n for item, n in given.items()) * UNI_PER_EXP)


@dataclass
class Spending:
    """What a run of Grow spent, for the log"""
    items: Dict[ExpItem, int] = field(default_factory=dict)
    uni: int = 0
    # 'character row 2: Lv33 -> Lv50', ...
    changes: List[str] = field(default_factory=list)

    def add(self, what, before, after, given, uni=0):
        """
        Args:
            what (str): e.g. 'character row 2'
            before (int): Level before
            after (int): Level after
            given (dict[ExpItem, int]): Items used
            uni (int): 尤尼 used
        """
        for item, n in given.items():
            self.items[item] = self.items.get(item, 0) + n
        self.uni += max(uni, 0)
        exp = sum(item.exp * n for item, n in given.items())
        self.changes.append(f'{what}: Lv{before} -> Lv{after}, {exp} exp, {max(uni, 0)} 尤尼, '
                            f'{ {item.cn: n for item, n in given.items()} }')
        logger.attr('Spent', self.changes[-1])

    def log(self):
        logger.hr('Grow spent', level=2)
        for change in self.changes:
            logger.info(change)
        logger.attr('SpentItems', {item.cn: n for item, n in self.items.items()})
        logger.attr('SpentExp', sum(item.exp * n for item, n in self.items.items()))
        logger.attr('SpentUni', self.uni)


class GrowCharacter(UI):
    @cached_property
    def spending(self):
        return Spending()

    @cached_property
    def grow_short(self):
        """
        set[str]: What this Grow run ran short of, kinds of tasks/grow/feed.py KINDS: a 日常委托 run that gives
        one of them calls Grow again
        """
        return set()

    def player_level_get(self):
        """
        Returns:
            int: 星识等级, 0 if unreadable

        Pages:
            in: Any
            out: page_menu
        """
        self.ui_ensure(page_menu)
        level = 0
        for _ in self.loop(timeout=3):
            level = leading_number(OCR_PLAYER_LEVEL.ocr_single_line(self.device.image).replace('Lv.', ''))
            if level:
                break
        logger.attr('PlayerLevel', level)
        player_level_save(self.config, level)
        return level

    def character_enter(self):
        """
        Pages:
            in: Any
            out: page_character, tab 详情
        """
        self.ui_ensure(page_character)
        for _ in self.loop(timeout=10):
            if self.appear(DETAIL_TAB_ON):
                break
            if self.appear(CHARACTER_CHECK) and self.get_interval_timer(DETAIL_TAB, interval=2).reached():
                self.device.click(DETAIL_TAB)
                self.interval_reset(DETAIL_TAB, interval=2)

    def roster_team_rows(self):
        """
        Returns:
            list[int]: Roster rows of the team members from the top, the team comes first in the roster

        Pages:
            in: page_character
        """
        rows = []
        # The badges fade in after the page: a team always has its slot 1
        for _ in self.loop(timeout=5):
            rows = []
            for row, badge in enumerate(TEAM_BADGES):
                y = ROSTER_Y + ROSTER_PITCH * row
                if not get_button(badge).match(self.device.image, search=(104, y - 22, 144, y + 24)):
                    break
                rows.append(row)
            if rows:
                break
        logger.attr('TeamRows', rows)
        return rows

    def character_select(self, row):
        """
        Select a character in the roster and read it.

        Args:
            row (int): Roster row from the top, 0 to ROSTER_VISIBLE - 1

        Returns:
            tuple[int, int, int]: (level, exp, exp to the next level), all 0 if another one stays selected: the roster
                has no character there. On 12-23 a tap was not taken, the 枫糖 Lv34 of that row was read as the Lv70
                selected before and that one got the level-up of the day.

        Pages:
            in: page_character, tab 详情
        """
        self.device.click(roster_button(row))
        self.character_shown = None
        # The detail of the new character slides in: wait for two equal reads
        last, now = None, (0, 0, 0)
        stable = Timer(0.5, count=2).start()
        again = Timer(2, count=3).start()
        clicks = 1
        for _ in self.loop(timeout=8):
            selected = roster_selected(self.device.image)
            if selected is not None and selected != row:
                last = None
                stable.reset()
                if again.reached():
                    if clicks >= 2:
                        logger.warning(f'Roster row {selected} stays selected, no character in row {row}')
                        return 0, 0, 0
                    self.device.click(roster_button(row))
                    clicks += 1
                    again.reset()
                continue
            level = OCR_CHAR_LEVEL.ocr_single_line(self.device.image)
            exp, _, total = OCR_CHAR_EXP.ocr_single_line(self.device.image)
            now = (level, exp, total)
            if now != last:
                last = now
                stable.reset()
                continue
            if level > 0 and stable.reached():
                break
        logger.attr(f'Character {row}', f'Lv{now[0]} {now[1]}/{now[2]}')
        return now

    # Roster row whose character is known to be on the tabs too, see character_show()
    character_shown = None

    def character_show(self, row):
        """
        Select a character and wait for its texts on 详情: what the other tabs show has followed by then. For
        everything that reads a character or spends on it without a look at what is open.

        Args:
            row (int): Roster row from the top, 0 to ROSTER_VISIBLE - 1

        Pages:
            in: Any
            out: page_character, the character selected
        """
        self.ui_ensure(page_character)
        if self.character_shown == row and roster_selected(self.device.image) == row:
            return
        self.character_enter()
        self.character_select(row)
        if roster_selected(self.device.image) not in (None, row):
            # What comes next would go to another character
            raise GameStuckError(f'Roster row {row} cannot be selected')
        self.character_shown = row

    def character_pick(self, row):
        """
        Select a character without reading it, on the tab that is open: its portrait gets the ring. What the tab shows
        follows a moment later, how long is not known: only for what is compared with the piece expected before
        anything is spent (gear_enhance(), soul_level_up()), character_show() for all else.

        Args:
            row (int): Roster row from the top, 0 to ROSTER_VISIBLE - 1

        Pages:
            in: page_character
            out: page_character, the character selected
        """
        clicked = False
        settle = Timer(1.2, count=2)
        for _ in self.loop(timeout=8):
            # The white of other pages can look like a ring
            if not self.appear(CHARACTER_CHECK):
                settle.clear()
                continue
            if roster_selected(self.device.image) == row:
                if not clicked:
                    return
                if not settle.started():
                    settle.start()
                if settle.reached():
                    return
                continue
            settle.clear()
            if self.click_interval(roster_button(row), interval=2.5):
                clicked = True
                self.character_shown = None
        logger.info('No ring on the roster, read the character')
        self.character_show(row)

    def character_stats_read(self):
        """
        Returns:
            Stats: HP, ATK, DEF of the selected character with its gear and 灵子, 0 where unreadable

        Pages:
            in: page_character, tab 详情
        """
        return Stats(*(ocr.ocr_single_line(self.device.image) for ocr in OCR_STATS))

    def character_stats(self, row):
        """
        Args:
            row (int): Roster row from the top

        Returns:
            Stats: HP, ATK, DEF of the character with its gear and 灵子

        Pages:
            in: Any
            out: page_character, tab 详情, the character selected
        """
        self.character_enter()
        self.character_select(row)
        # The rows slide in with the character: two equal reads
        stats, last = None, None
        for _ in self.loop(timeout=6):
            stats = self.character_stats_read()
            if stats == last and stats.hp:
                break
            last = stats
        logger.attr(f'Stats {row}', stats)
        return stats

    def character_kibo_level(self):
        """
        Returns:
            int: Level of the kibo of the selected character, from its badge, 0 if none

        Pages:
            in: page_character, tab 详情
        """
        level = kibo_badge_level(OCR_KIBO_BADGE.ocr_single_line(self.device.image))
        logger.attr('KiboOfCharacter', level)
        return level

    """
    Giving items
    """

    def wants_more(self, plan_fn, panel, cells, given):
        """
        If plan_fn would give more after a level-up: asked with the items left by what was given, so that they are not
        opened again only to give nothing.

        Args:
            plan_fn (callable): Panel -> dict[ExpItem, int]
            panel (Panel): As read after the level-up, without cells
            cells (list[Cell]): As read before it
            given (dict[ExpItem, int]):

        Returns:
            bool:
        """
        if panel.capped or not panel.level:
            return False
        left = [replace(cell, count=cell.count - given.get(cell.item, 0), given=0) for cell in cells]
        return bool(plan_fn(replace(panel, cells=left)))

    def cell_given(self, cell, minus):
        """
        Args:
            cell (Cell):
            minus: The - badge of a cell with items given

        Returns:
            int: Given count of one cell on the current screenshot, 0 without its -
        """
        if not get_button(minus).match(self.device.image, search=cell.minus_area):
            return 0
        return Digit(cell.given_area, name='OCR_CELL_GIVEN').ocr_single_line(self.device.image)

    def items_give(self, plan, read_cells, minus):
        """
        Tap the cells until the given counts are the plan, up to GIVE_BURST taps in a row and never more than are
        missing. The next taps wait until the screen shows all of the last ones. If it does not, the item goes on one
        tap at a time, and a single tap the game refuses (the exp at its cap) ends the giving of that item. The cells
        are read once, then only the count of the cell tapped.

        Args:
            plan (dict[ExpItem, int]):
            read_cells (callable): Returns the cells on the current screenshot
            minus: The - badge of a cell with items given

        Returns:
            dict[ExpItem, int]: Given counts, read again at the end
        """
        logger.info(f'Give: { {item.cn: n for item, n in plan.items()} }')
        cells = {cell.item: cell for cell in read_cells()}
        given = {item: cell.given for item, cell in cells.items()}
        refused = set()
        slow = set()
        # The item of the taps the screen does not show yet, and how many they are
        pending, taps = None, 0
        shown = 0
        pending_timer = Timer(1.5, count=3)
        for _ in self.loop(skip_first=True, timeout=120):
            if pending is not None:
                now = self.cell_given(cells[pending], minus)
                # Still counting up: none of the taps is lost yet
                if now > shown:
                    shown = now
                    pending_timer.reset()
                # A lower read is a frame mid-update, wait for the next one
                if now < given[pending] + taps and not pending_timer.reached():
                    continue
                if now <= given[pending] and taps == 1:
                    logger.info(f'Tap on {pending.cn} not taken')
                    refused.add(pending)
                elif now < given[pending] + taps:
                    logger.info(f'{taps} taps on {pending.cn}: {given[pending]} -> {now}, one at a time')
                    slow.add(pending)
                if now > given[pending]:
                    given[pending] = now
                    # One item per tap: 26 taps on one cell are no stuck loop. A tap that is not taken stays in the
                    # record, so a cell that never counts up still ends in an error
                    self.device.click_record_remove(cells[pending].button)
                pending = None
            todo = None
            for item, want in plan.items():
                if item in cells and given[item] < want and item not in refused:
                    todo = item
                    break
            if todo is None:
                break
            taps = 1 if todo in slow else min(plan[todo] - given[todo], GIVE_BURST)
            if taps > 1:
                self.device.multi_click(cells[todo].button, taps)
            else:
                self.device.click(cells[todo].button)
            pending, shown = todo, given[todo]
            pending_timer.reset()
        self.device.screenshot()
        given = {cell.item: cell.given for cell in read_cells() if cell.given}
        logger.attr('Given', {item.cn: n for item, n in given.items()})
        return given

    def handle_level_up_popup(self):
        """
        LEVEL UP / 属性提升 after a level-up of a character or a 灵子, and 材料返还 when the items went over its cap
        (12-22: a 灵子 to 80/80 waited out both loops behind it)

        Returns:
            bool: If clicked
        """
        if self.appear(LEVEL_UP_POPUP) or self.appear(FEED_REFUND):
            if self.get_interval_timer(POPUP_BLANK, interval=1.5).reached():
                self.device.click(POPUP_BLANK)
                self.interval_reset(POPUP_BLANK, interval=1.5)
                return True
        return False

    """
    升级 panel of a character
    """

    def level_panel_enter(self):
        """
        Pages:
            in: page_character, a character selected
            out: 升级 panel
        """
        logger.info('Level panel enter')
        for _ in self.loop(timeout=20):
            if self.appear(LEVEL_CHECK):
                break
            if self.appear_then_click(CHARACTER_LEVEL_UP, interval=3):
                continue
        # The items fade in with the panel
        self.wait_until_stable(LEVEL_CONFIRM)

    def level_cells(self):
        return LEVEL_CELLS.cells(self.device.image, self.match_multi(CELL_MINUS, search=None))

    def level_panel_read(self):
        """
        Returns:
            Panel:

        Pages:
            in: 升级 panel
        """
        image = self.device.image
        capped = self.appear(LEVEL_CAPPED)
        level = OCR_PANEL_LEVEL.ocr_single_line(image)
        exp, _, total = OCR_PANEL_EXP.ocr_single_line(image)
        uni = OCR_UNI.ocr_single_line(image)
        cells = [] if capped else self.level_cells()
        panel = Panel(level=level, exp=exp, total=total, cells=cells, uni=uni, capped=capped)
        logger.attr('LevelPanel', f'Lv{level} {exp}/{total} capped={capped} uni={uni} '
                                  f'stock={ {c.item.cn: c.count for c in cells} }')
        if cells:
            self.config.GrowCrystalExp.set(stock_exp(panel.stock))
        return panel

    def level_confirm(self):
        """
        Tap 升级 until the given items are used, close LEVEL UP.

        Pages:
            in: 升级 panel, items given
            out: 升级 panel, nothing given
        """
        logger.info('Level confirm')
        clicked = False
        # LEVEL UP comes 2-4 s after the tap, after a blur; none when the level did not change
        settle = Timer(3, count=6)
        for _ in self.loop(timeout=30):
            if self.handle_level_up_popup():
                settle.reset()
                continue
            # 本次有N点强化经验溢出，溢出后经验不返还: the plan keeps the overflow below one small item
            if self.handle_popup_confirm():
                continue
            if not self.appear(LEVEL_CHECK):
                settle.reset()
                continue
            if self.match_multi(CELL_MINUS, search=None):
                if self.appear_then_click(LEVEL_CONFIRM, interval=3):
                    clicked = True
                    settle.reset()
                continue
            if not clicked:
                logger.warning('Nothing given to confirm')
                break
            if not settle.started():
                settle.start()
            if settle.reached():
                break

    def level_panel_close(self):
        """
        Pages:
            in: 升级 panel
            out: page_character
        """
        for _ in self.loop(timeout=20):
            if self.appear(CHARACTER_CHECK) and not self.appear(LEVEL_CHECK):
                break
            if self.handle_level_up_popup():
                continue
            if self.appear(LEVEL_CHECK) and self.appear_then_click(MENU_CLOSE, interval=2):
                continue

    def character_level_up(self, plan_fn, what='character'):
        """
        Open the 升级 panel of the selected character, give what `plan_fn` asks for, confirm, again while it asks
        for more, close the panel.

        Args:
            plan_fn (callable): Panel -> dict[ExpItem, int], empty to stop
            what (str): Name of it in the log of what was spent

        Returns:
            tuple[int, int]: Level before and after

        Pages:
            in: page_character, a character selected
            out: page_character
        """
        self.level_panel_enter()
        self.device.screenshot()
        panel = self.level_panel_read()
        before = panel.level
        for _ in range(4):
            if panel.capped:
                logger.info('Character at its level cap')
                break
            plan = plan_fn(panel)
            if not plan:
                break
            given = self.items_give(plan, self.level_cells, CELL_MINUS)
            if not given:
                logger.warning('Nothing could be given')
                break
            self.level_confirm()
            self.device.screenshot()
            last = panel
            panel = self.level_panel_read()
            self.spending.add(f'{what}', last.level, panel.level, given, given_uni(given))
        self.level_panel_close()
        logger.attr('CharacterLevel', f'{before} -> {panel.level}')
        return before, panel.level
