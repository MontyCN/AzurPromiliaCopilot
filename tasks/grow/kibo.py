from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.page.asset import MENU_BACK, MENU_CLOSE
from assets.grow.character.asset import CHARACTER_CHECK, DETAIL_TAB_ON
from assets.grow.kibo.asset import (
    FEED_BUTTON, FEED_CHECK, FEED_CONFIRM, FEED_REFUND, FRUIT_CHECK, FRUIT_MINUS, KIBO_CHECK, KIBO_DETAIL, KIBO_FEED,
    TEAM_CHECK)
from module.base.button import ClickButton
from module.ocr.ocr import Digit, DigitCounter, Ocr
from tasks.base.page import page_kibo
from tasks.grow.cells import Cell
from tasks.grow.character import POPUP_BLANK, GrowCharacter, Panel
from tasks.grow.keywords import ExpItem

# The kibo of the selected character on 角色, above its badge; opens 编队 of that kibo
KIBO_SPRITE = ClickButton((150, 520, 210, 570), name='KIBO_SPRITE')
# 奇波喂食: level, level cap and exp of the selected kibo
OCR_FEED_LEVEL = Digit((795, 93, 880, 135), name='OCR_FEED_LEVEL')
OCR_FEED_CAP = Digit((805, 145, 875, 175), name='OCR_FEED_CAP')
OCR_FEED_EXP = DigitCounter((785, 172, 890, 194), name='OCR_FEED_EXP')
# 奇波喂食 from the box: the kibo of the box down the left, the first ones without scrolling
FEED_LIST_X = 55
FEED_LIST_Y = (138, 230, 325, 420, 512, 605)
# Fruit cards, 2 x 2: top left corner of each card
FRUIT_CARDS = ((40, 110), (313, 110), (40, 235), (313, 235))


def fruit_cells(image, minus_buttons):
    """
    Read the fruit cards of 奇波喂食.

    Args:
        image: Screenshot
        minus_buttons (list[ClickButton]): The - of the cards with fruits given

    Returns:
        list[Cell]: Cards of experience fruits, with their owned and given counts
    """
    fruits = ExpItem.of('kibo')
    out = []
    for x0, y0 in FRUIT_CARDS:
        name = Ocr((x0 + 15, y0 + 13, x0 + 160, y0 + 37), name='OCR_FRUIT_NAME').ocr_single_line(image)
        item = ExpItem.find_ocr(name, candidates=fruits) if name else None
        if item is None:
            continue
        text = Ocr((x0 + 10, y0 + 77, x0 + 100, y0 + 98), name='OCR_FRUIT_COUNT').ocr_single_line(image)
        # "x100", "暂未获得" when there is none
        digits = ''.join(c for c in text if c.isdigit())
        count = int(digits) if digits else 0
        given_area = (x0 + 205, y0 + 1, x0 + 254, y0 + 20)
        given = 0
        if any(x0 - 20 <= (b.area[0] + b.area[2]) // 2 <= x0 + 15 and y0 - 15 <= (b.area[1] + b.area[3]) // 2 <= y0 + 20
               for b in minus_buttons):
            given = Digit(given_area, name='OCR_FRUIT_GIVEN').ocr_single_line(image)
        button = ClickButton((x0 + 20, y0 + 40, x0 + 230, y0 + 75), name=f'FRUIT_{item.name}')
        out.append(Cell(item=item, count=count, given=given, button=button, given_area=given_area,
                        minus_area=(x0 - 30, y0 - 20, x0 + 30, y0 + 35)))
    return out


class GrowKibo(GrowCharacter):
    def fruit_cells(self):
        return fruit_cells(self.device.image, self.match_multi(FRUIT_MINUS, search=None))

    def is_kibo_detail(self):
        return self.appear(KIBO_DETAIL) or self.match_white(KIBO_DETAIL, similarity=0.65)

    def kibo_team_enter(self, row):
        """
        Open 奇波喂食 of the kibo of a team member: its sprite on 角色, then the magnifier of 编队.
        编队 is never touched otherwise, its list below would change the team.

        Args:
            row (int): Roster row of the character

        Pages:
            in: Any
            out: 奇波喂食 of that kibo
        """
        logger.info(f'Kibo of character {row}')
        self.character_show(row)
        self.character_enter()
        for _ in self.loop(timeout=30):
            if self.appear(FEED_CHECK):
                break
            if self.appear(TEAM_CHECK):
                if self.is_kibo_detail():
                    if self.get_interval_timer(KIBO_DETAIL, interval=3).reached():
                        self.device.click(KIBO_DETAIL)
                        self.interval_reset(KIBO_DETAIL, interval=3)
                continue
            if self.appear(DETAIL_TAB_ON):
                if self.get_interval_timer(KIBO_SPRITE, interval=3).reached():
                    self.device.click(KIBO_SPRITE)
                    self.interval_reset(KIBO_SPRITE, interval=3)
                continue
        self.wait_until_stable(FEED_BUTTON)

    def kibo_box_enter(self):
        """
        Open 奇波喂食 from the box, the first kibo of the box selected.

        Pages:
            in: Any
            out: 奇波喂食
        """
        self.ui_ensure(page_kibo)
        for _ in self.loop(timeout=20):
            if self.appear(FEED_CHECK):
                break
            if self.appear(KIBO_CHECK) and self.appear_then_click(KIBO_FEED, interval=3):
                continue
        self.wait_until_stable(FEED_BUTTON)

    def kibo_queue_enter(self, row: dict) -> bool:
        """
        Open 奇波喂食 of a kibo of TeamSet's leveling queue straight from its box: turn 奇波小屋 to its house, tap
        it (the 30 kibo of a house in the order of the 编队 kibo list: 10 a row there, 6 a row here), check the name,
        then 喂食.

        Args:
            row: a line of team.json kibo_targets (kibo, house, row, col)

        Returns:
            bool: If 奇波喂食 shows that kibo

        Pages:
            in: Any
            out: 奇波喂食 of the kibo if True, page_kibo else
        """
        from tasks.kibo_grow.grow import BOX_COLUMNS, BOX_NEXT, BOX_PREV, BOX_ROWS, OCR_BOX_INDEX, OCR_BOX_NAME, \
            OCR_FEED_NAME, cjk, leading_number
        from tasks.kibo_grow.plan import species_by_name
        name, house = row.get('kibo') or '', int(row.get('house') or 0)
        index = int(row.get('row') or 0) * 10 + int(row.get('col') or 0)
        if not name or not house or index >= len(BOX_ROWS) * len(BOX_COLUMNS):
            return False
        self.ui_ensure(page_kibo)
        for _ in self.loop(timeout=40):
            now = leading_number(OCR_BOX_INDEX.ocr_single_line(self.device.image))
            if now == house:
                break
            if not now:
                continue
            self.click_interval(BOX_NEXT if now < house else BOX_PREV, interval=2)
        x, y = BOX_COLUMNS[index % len(BOX_COLUMNS)], BOX_ROWS[index // len(BOX_COLUMNS)] - 40
        cell = ClickButton((x - 30, y - 30, x + 30, y + 30), name=f'BOX_QUEUE_{name}')
        def read(ocr):
            # 星彩 kibo (another colouring) carry the word before the species' name: 星彩小黑小白
            text = cjk(ocr.ocr_single_line(self.device.image))
            return species_by_name(text[2:] if text.startswith('星彩') else text)

        species = None
        for _ in self.loop(timeout=10):
            species = read(OCR_BOX_NAME)
            if species is not None and species.cn == name:
                break
            self.click_interval(cell, interval=2)
        else:
            logger.warning(f'Box {house} cell {index} is not {name} (read {species.cn if species else "-"}), '
                           f'TeamSet reads the houses again on its next run')
            return False
        for _ in self.loop(timeout=20):
            if self.appear(FEED_CHECK):
                break
            if self.appear(KIBO_CHECK) and self.appear_then_click(KIBO_FEED, interval=3):
                continue
        self.wait_until_stable(FEED_BUTTON)
        species = read(OCR_FEED_NAME)
        if species is None or species.cn != name:
            logger.warning(f'奇波喂食 shows {species.cn if species else "-"}, not {name}')
            self.kibo_leave()
            return False
        return True

    def kibo_read(self):
        """
        Returns:
            tuple[Panel, int]: The selected kibo (level, exp), its level cap

        Pages:
            in: 奇波喂食, fruits closed
        """
        image = self.device.image
        level = OCR_FEED_LEVEL.ocr_single_line(image)
        cap = OCR_FEED_CAP.ocr_single_line(image)
        exp, _, total = OCR_FEED_EXP.ocr_single_line(image)
        logger.attr('Kibo', f'Lv{level}/{cap} {exp}/{total}')
        return Panel(level=level, exp=exp, total=total, cells=[], uni=0, capped=0 < cap <= level), cap

    def kibo_box_select(self, index):
        """
        Select a kibo in the column of 奇波喂食 opened from the box.

        Args:
            index (int): From the top, 0 to len(FEED_LIST_Y) - 1

        Returns:
            tuple[Panel, int]: As kibo_read()
        """
        button = ClickButton((FEED_LIST_X - 30, FEED_LIST_Y[index] - 30, FEED_LIST_X + 30, FEED_LIST_Y[index] + 30),
                             name=f'FEED_LIST_{index}')
        self.device.click(button)
        last, read = None, None
        stable = Timer(0.5, count=2).start()
        for _ in self.loop(timeout=8):
            read = self.kibo_read()
            now = (read[0].level, read[0].exp, read[1])
            if now != last:
                last = now
                stable.reset()
                continue
            if stable.reached():
                break
        return read

    def fruit_open(self):
        """
        Pages:
            in: 奇波喂食
            out: its fruits
        """
        for _ in self.loop(timeout=20):
            if self.appear(FRUIT_CHECK):
                break
            if self.appear(FEED_CHECK) and self.appear_then_click(FEED_BUTTON, interval=3):
                continue
        self.wait_until_stable(FEED_CONFIRM)

    def handle_feed_refund(self):
        """
        材料返还: the fruits over the cap come back after a feed, closed by a tap below

        Returns:
            bool: If clicked
        """
        if self.appear(FEED_REFUND):
            if self.get_interval_timer(POPUP_BLANK, interval=1.5).reached():
                self.device.click(POPUP_BLANK)
                self.interval_reset(POPUP_BLANK, interval=1.5)
                return True
        return False

    def fruit_confirm(self):
        """
        Tap 确认喂食 until the fruits are eaten, the fruits close by themselves.

        Pages:
            in: fruits, some given
            out: 奇波喂食
        """
        logger.info('Feed confirm')
        settle = Timer(1.5, count=3)
        for _ in self.loop(timeout=30):
            if self.handle_feed_refund():
                settle.reset()
                continue
            if self.appear(FRUIT_CHECK):
                settle.reset()
                if self.match_multi(FRUIT_MINUS, search=None):
                    self.appear_then_click(FEED_CONFIRM, interval=3)
                    continue
                # Nothing given, close the fruits
                self.appear_then_click(MENU_BACK, interval=3)
                continue
            if self.appear(FEED_CHECK):
                if not settle.started():
                    settle.start()
                if settle.reached():
                    break

    def kibo_feed(self, plan_fn, what='kibo'):
        """
        Feed the selected kibo what `plan_fn` asks for.

        Args:
            plan_fn (callable): (Panel with the fruit cells) -> dict[ExpItem, int], empty to stop
            what (str): Name of it in the log of what was spent

        Returns:
            tuple[int, int]: Level before and after

        Pages:
            in: 奇波喂食
            out: 奇波喂食
        """
        self.device.screenshot()
        panel, _ = self.kibo_read()
        before = after = panel.level
        for _ in range(4):
            if panel.capped or not panel.level:
                break
            self.fruit_open()
            self.device.screenshot()
            panel.cells = self.fruit_cells()
            logger.attr('FruitStock', {c.item.cn: c.count for c in panel.cells})
            plan = plan_fn(panel)
            given = self.items_give(plan, self.fruit_cells, FRUIT_MINUS) if plan else {}
            if not given:
                self.fruit_confirm()
                break
            self.fruit_confirm()
            self.device.screenshot()
            last = panel
            panel, _ = self.kibo_read()
            after = panel.level
            self.spending.add(what, last.level, after, given)
            if not self.wants_more(plan_fn, panel, last.cells, given):
                break
        logger.attr('KiboLevel', f'{before} -> {after}')
        return before, after

    def kibo_leave(self):
        """
        Pages:
            in: 奇波喂食 or its fruits, 编队 of a kibo, the box
            out: page_character if it came from there, else the box or the main menu
        """
        for _ in self.loop(timeout=30):
            if self.appear(CHARACTER_CHECK) or self.appear(KIBO_CHECK):
                break
            if self.handle_feed_refund():
                continue
            if self.appear(FRUIT_CHECK) or self.appear(FEED_CHECK):
                self.appear_then_click(MENU_BACK, interval=2)
                continue
            if self.appear(TEAM_CHECK) and self.appear_then_click(MENU_CLOSE, interval=2):
                continue
