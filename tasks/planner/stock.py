"""
What the bag holds of the plan's items: the counts under their icons on sub-tab 2 of 道具 in 背包, and the 尤尼 at
the top.
"""
import re

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.planner.asset import BAG_SUB_1, BAG_SUB_2, BAG_SUB_3, BAG_SUB_4
from module.base.button import ClickButton
from module.ocr.ocr import Digit, Ocr
from module.ui.draggable_list import DragList
from module.ui.switch import Switch
from tasks.base.page import page_bag
from tasks.base.ui import UI
from tasks.grow.keywords import ExpItem, RuneBox, RuneRecipe, TalentRune
from tasks.item.icon import SCALE_BAG, ItemIcon, item_find_grid, item_icon
from tasks.item.keywords import Item
from tasks.planner.model import EXP, FRUIT, UNI, item_key

# The viewport of the 道具 grid in 背包 ends at y=666; cells below clip their count bar (y=661..685)
BAG_VIEW_TOP = 140
BAG_VIEW_BOTTOM = 660
BAG_GRID = ClickButton((100, 130, 900, 666), name='BAG_GRID')
# Wait two consecutive non-moving drags (~1.5s+) before deciding the bag grid is at the bottom
# More views than any bag has (6 to 8 of them in 2026-12), the limit of a list that never stops moving
BAG_VIEWS = 40
BAG_LIST = DragList('BAG_LIST', area=(105, 138, 895, 660), direction='down', drag_vector=(0.65, 0.78))

# common_item.type of what kibo growth takes, all on the material sub tab: potential fruits, 源脉果, factor fruits,
# 源金果, 潜能训练补给, evolution items, 回响
KIBO_ITEM_TYPES = frozenset({320, 321, 322, 330, 411, 499, 503})

BAG_SUB_TAB = Switch('BagSubTab', is_selector=True)
BAG_SUB_TAB.add_state('special', check_button=BAG_SUB_1)
BAG_SUB_TAB.add_state('material', check_button=BAG_SUB_2)
BAG_SUB_TAB.add_state('gather', check_button=BAG_SUB_3)
BAG_SUB_TAB.add_state('potion', check_button=BAG_SUB_4)


def parse_uni(text):
    """
    Parse 尤尼 counts as shown in the bag / character pill: '437242', '1m', '1.5m', '500k', '12.5万'.

    Returns:
        int:
    """
    cleaned = text.strip().replace(',', '').replace(' ', '').lower()
    match = re.search(r'(\d+(?:\.\d+)?)([mk万])?(?![a-z])', cleaned)
    if not match:
        return 0
    num, suffix = match.group(1), match.group(2) or ''
    scale = {'m': 1_000_000, '万': 10_000, 'k': 1_000}.get(suffix, 1)
    try:
        return int(round(float(num) * scale))
    except ValueError:
        return 0


class OcrBagUni(Ocr):
    """尤尼 pill at top-right of 背包: integers below 1m, abbreviated as e.g. '1m' at >= 1,000,000"""

    def format_result(self, result):
        return parse_uni(result)


# Selected item title on the right detail panel of 背包 (e.g. '高级星赐启辉礼盒')
OCR_BAG_DETAIL_TITLE = Ocr((940, 222, 1210, 260), name='OCR_BAG_DETAIL_TITLE')
OCR_BAG_UNI = OcrBagUni((1075, 24, 1180, 54), name='OCR_BAG_UNI')


def resolve_rune_box(title):
    """Resolve right-panel bag title text to a RuneBox keyword if any."""
    if not title:
        return None
    return RuneBox.find_or_none(title) or RuneBox.find_ocr(title)


def stock_needs_boxes(bills):
    """True if any character bill requests a TalentRune (selectable RuneBoxes on sub-tab 1 can cover it)."""
    for bill in bills:
        for items in bill.values():
            for key, _ in items:
                if key[0] == 'common_item' and TalentRune.of_item(key[1]) is not None:
                    return True
    return False


def count_area(button):
    """The count on the dark bar under an icon found in the grid"""
    x1, y1, x2, y2 = button.area
    x, y = (x1 + x2) // 2, (y1 + y2) // 2
    return x - 42, y + 40, x + 42, y + 61


def is_cell_visible(button):
    """True when both the item icon and its count bar sit fully inside the bag grid viewport"""
    return button.area[1] >= BAG_VIEW_TOP and count_area(button)[3] <= BAG_VIEW_BOTTOM


def is_cell_selected(image, button):
    """True when a bag grid cell shows the warm-white selection frame just above its top edge."""
    x1, y1, x2, _ = button.area
    strip = image[max(0, y1 - 18):max(0, y1 - 16), x1 + 10:x2 - 10]
    return strip.size > 0 and float(strip.mean()) > 140


def stock_of(counts, crystal_reserve=0, fruit_reserve=0):
    """
    Args:
        counts (dict[Item, int]): Count of each item found
        crystal_reserve (int): Kept of each 星脉结晶 (Grow.CrystalReserve)
        fruit_reserve (int): Kept of each 星语果 (Grow.FruitReserve)

    Returns:
        dict[tuple, int]: Plan item -> amount above the reserves, the experience items as experience
    """
    out = {}
    for item, count in counts.items():
        exp = ExpItem.find_or_none(item.id)
        if exp is not None:
            reserve = crystal_reserve if exp.target == 'hero_soul' else fruit_reserve
            key, amount = (EXP if exp.target == 'hero_soul' else FRUIT), max(count - reserve, 0) * exp.exp
        else:
            key, amount = item_key((item.table, item.id)), count
        out[key] = out.get(key, 0) + amount
    return out


def kibo_scan_items(config):
    """
    The materials of the last kibo plan (KiboPlanner: 源脉果, 回响, potential fruits, evolution items, 潜能训练补给)
    that lie on the material sub tab, so that its next bill knows what is owned.

    Returns:
        list[Item]:
    """
    from tasks.kibo_planner.model import kibo_plan_load
    items = [Item.find_or_none(row.item[1]) for row in kibo_plan_load(config).rows if row.item[0] == 'common_item']
    return [item for item in items if item is not None and item.type in KIBO_ITEM_TYPES]


def stock_scan_items(bills):
    """
    Collect all BAG_SUB_2 Item keywords to read counts for: all ExpItems plus any needed materials (灵粹, 装备材料,
    周本材料, 星赐) and their upward RuneRecipe ingredient chains (excluding sub-tab-1 RuneBoxes).
    """
    seen = {}
    for exp in ExpItem.instances.values():
        kw = exp.item_keyword
        seen[kw.id] = kw

    def add_common(ident, stack=()):
        if ident in seen or RuneBox.find_or_none(ident) is not None:
            return
        kw = Item.find_or_none(ident)
        if kw is not None:
            seen[kw.id] = kw
        recipe = RuneRecipe.find_or_none(ident)
        if recipe is not None and ident not in stack:
            for table, mat_id, _ in recipe.materials:
                if table == 'common_item':
                    add_common(mat_id, stack + (ident,))

    for bill in bills:
        for items in bill.values():
            for key, _ in items:
                if key[0] == 'common_item':
                    add_common(key[1])
    return list(seen.values())


class PlannerStock(UI):
    def bag_counts(self, items):
        """
        Args:
            items (list[Item]): Items to look for

        Returns:
            dict[Item, int]: Count of each unclipped item found on the current screenshot

        Pages:
            in: page_bag
        """
        icons = [item_icon(item) for item in items if item.icon_file]
        found = item_find_grid(self.device.image, icons, tuple(BAG_GRID.area))
        counts = {}
        for icon, button in found.items():
            if not is_cell_visible(button):
                continue
            counts[icon.item] = Digit(count_area(button), name='BagCount').ocr_single_line(self.device.image)
        return counts

    def bag_scan(self, items):
        """
        Scroll down the current 道具 grid until every requested item has been read unclipped or the list ends.
        The end of the list ends the scan, not the clock: on a busy host one view takes 40 s to search, and a scan cut
        off by a time limit looks like a bag without the runes of its last views. The guard counts views.

        Args:
            items (list[Item]):

        Returns:
            tuple[dict[Item, int], bool]: The counts, and if the scan is a full one: False if it was given up before
                the end of the list, an item without a count is then not known to be missing

        Pages:
            in: page_bag
        """
        targets = [item for item in items if item.icon_file]
        counts = {}
        if not targets:
            return counts, True
        for _ in self.loop(timeout=Timer(0, count=BAG_VIEWS)):
            remaining = [item for item in targets if not counts.get(item)]
            for item, n in self.bag_counts(remaining).items():
                counts[item] = max(counts.get(item, 0), n)
            if len(counts) >= len(targets):
                break
            if not BAG_LIST.drag(self):
                break
        else:
            logger.warning(f'The bag did not end within {BAG_VIEWS} views, items may be missing')
            return counts, False
        return counts, True

    def bag_box_read(self, button):
        """
        Click a suitcase box cell on sub-tab 1 of 道具 and read its RuneBox keyword and stack count.
        Only clicks the grid cell on the left; never touches the right-panel 打开 button.

        Returns:
            tuple[RuneBox | None, int]: (None, 0) for something else than a 星赐礼盒, (None, -1) if not read
        """
        title = ''
        self.interval_clear(button)
        last = None
        stable = Timer(0.4, count=2).start()
        for _ in self.loop(timeout=5):
            if not is_cell_selected(self.device.image, button):
                last = None
                stable.reset()
                if self.get_interval_timer(button, interval=1.5).reached():
                    self.device.click(button)
                    self.interval_reset(button, interval=1.5)
                continue
            title = OCR_BAG_DETAIL_TITLE.ocr_single_line(self.device.image)
            box = resolve_rune_box(title)
            if box is None or box != last:
                last = box
                stable.reset()
                continue
            if stable.reached():
                break
        else:
            return None, 0 if title and last is None else -1
        return last, Digit(count_area(button), name='BagCount').ocr_single_line(self.device.image)

    def bag_scan_boxes(self):
        """
        Read counts of selectable 星赐礼盒 on sub-tab 1 of 道具 without opening any box.

        Returns:
            tuple[dict[Item, int], bool]: The counts, and if every box was read
        """
        BAG_SUB_TAB.set('special', main=self)
        self.wait_until_stable(BAG_GRID)
        template = ItemIcon(Item.find(1520001))
        buttons = sorted(
            (b for b in template.find_all(self.device.image, tuple(BAG_GRID.area), SCALE_BAG)
             if is_cell_visible(b)),
            key=lambda b: (b.area[1] // 40, b.area[0]),
        )
        counts, full = {}, True
        for index, button in enumerate(buttons):
            cell = ClickButton(button.area, name=f'BAG_BOX_{index}')
            box, count = self.bag_box_read(cell)
            if box is not None and count > 0:
                kw = Item.find(box.id)
                counts[kw] = counts.get(kw, 0) + count
            elif box is not None or count < 0:
                logger.warning(f'星赐礼盒 {index} of the bag not read')
                full = False
        return counts, full

    def planner_stock(self, extra_items=(), boxes=False):
        """
        Args:
            extra_items (list[Item] | tuple): Additional BAG_SUB_2 items to read besides ExpItem
            boxes (bool): True to also inspect selectable 星赐礼盒 on sub-tab 1

        Returns:
            tuple[dict[tuple, int], bool]: Plan item -> amount owned above Grow's reserves, and if the whole bag was
                read: a partial one says nothing about the items it lacks

        Pages:
            in: Any
            out: page_bag
        """
        self.ui_ensure(page_bag)
        counts, full = {}, True
        if boxes:
            counts, full = self.bag_scan_boxes()
        BAG_SUB_TAB.set('material', main=self)
        self.wait_until_stable(BAG_GRID)
        uni = 0
        for _ in self.loop(timeout=3):
            uni = OCR_BAG_UNI.ocr_single_line(self.device.image)
            if uni:
                break
        by_id = {exp.item_keyword.id: exp.item_keyword for exp in ExpItem.instances.values()}
        for item in extra_items:
            if item.id not in by_id and RuneBox.find_or_none(item.id) is None:
                by_id[item.id] = item
        found, ended = self.bag_scan(list(by_id.values()))
        for item, count in found.items():
            counts[item] = counts.get(item, 0) + count
        logger.attr('BagCounts', {item.cn: n for item, n in counts.items()})
        conf = self.config
        stock = stock_of(counts, conf.cross_get('Grow', 'Grow', 'CrystalReserve', 0),
                         conf.cross_get('Grow', 'Grow', 'FruitReserve', 0))
        stock[UNI] = max(uni - conf.cross_get('Grow', 'Grow', 'UniReserve', 0), 0)
        return stock, full and ended
