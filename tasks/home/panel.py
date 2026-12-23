"""
The production panel of 建筑管理: one screen for the cooking pot, the 工作台, the 熔炉 and every production building
(SRC: one mixin per screen, CombatPrepare; ALAS: IslandUI).

    | building, queue of 4 rows | tabs, recipes | the card of the selected recipe: name, 拥有数量, materials, quantity |

- The queue: a row is 空闲中, working (made/total and the time left) or 制作完成! with a basket to take the goods.
- The tabs (烹饪锅: 近期 全部 恢复 战斗 生存; 工作台: 生产 装饰 商品 冒险) sit centred over the recipes, 96 px
  apart; the selected one is drawn orange. A building of one tab shows none.
- The recipes: a grid with the name under each picture, or a list with the name in each cell (HomeBuilding.list_type
  2); dragged up for the ones further down.
- The card: the quantity between MIN - and + is a number field, a tap opens the input box of Android. The card of a
  dish has its quality and effects above it, its quantity row is 12 px higher than the one of goods: PANEL_MIN tells.
"""
import difflib
import re
import unicodedata
from functools import cache

import numpy as np

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.home.cook.asset import COOK_FINISHED, COOK_IDLE, COOK_START
from assets.home.produce.asset import PANEL_MIN, PANEL_QUALITY_SWITCH, PRODUCE_LOCKED
from module.base.button import ClickButton, get_button
from module.base.lang import game_lang
from module.base.number import AMOUNT, scale
from module.base.words import has_any_word
from module.ocr.keyword import names_of, normalize
from module.ocr.ocr import Digit, Duration, Ocr
from module.ui.draggable_list import DragList
from module.ui.switch import Switch
from tasks.home.base import HomeUI
from tasks.home.ocr import NeedCounter
from tasks.home.recipe_record import RecipeRecord

# The recipes in the middle, under the tabs if the building has some
OCR_PANEL_RECIPES = Ocr((345, 120, 825, 640), name='OCR_PANEL_RECIPES')
PANEL_RECIPES = DragList('PANEL_RECIPES', (345, 175, 825, 640))
# The card: name with its quality ("普通小份波波饼"), "拥有数量: 10", owned/needed under each material along a curved
# path ("2850/3", "2.1万/1")
OCR_PANEL_NAME = Ocr((866, 146, 1001, 169), name='OCR_PANEL_NAME')
OCR_PANEL_STOCK = Digit((865, 171, 977, 193), name='OCR_PANEL_STOCK')
OCR_PANEL_MATERIALS = Ocr((845, 255, 1060, 385), name='OCR_PANEL_MATERIALS')
# The fourth and last place of the path, only some dishes fill it
OCR_PANEL_MATERIAL_FOURTH = Ocr((1056, 335, 1150, 385), name='OCR_PANEL_MATERIAL_FOURTH')
OCR_PANEL_QUALITY = Ocr((835, 365, 1165, 465), name='OCR_PANEL_QUALITY')
REGEX_MATERIAL = re.compile(AMOUNT + r'/(\d+)')
REGEX_MATERIAL_SLASH_LOST = re.compile(AMOUNT.replace(']?', ']') + r'[17](\d+)')
# The qualities a dish is named with on its card, 1 to 5
DISH_QUALITIES = ('普通', '优质', '卓越', '完美', '臻品', '普通の', '上質な', '極上の', '逸品の', '至高の')
# The queue: 空闲中 of the first row at y=395, a working row shows made/total and the time left
PANEL_QUEUE = ClickButton((150, 370, 345, 645), name='PANEL_QUEUE')
PANEL_ROWS = 4
PANEL_ROW_Y = 395
PANEL_ROW_PITCH = 66
# A picture of the grid is tapped below this y with this height at least: a row half scrolled out has its picture under
# the tabs, the tap on it switched the tab (烈豹鞍具, 12-22)
PANEL_CELL_TOP = 178
PANEL_CELL_HEIGHT = 16
# ... and above this one, else the list is moved to bring it near the middle
PANEL_CELL_BOTTOM = 630
PANEL_CELL_MIDDLE = 380
# ... this far from the middle a picture is still between them
PANEL_CELL_NEAR = 150
# Taps on a recipe before it is taken as one that does not open (locked)
PANEL_RECIPE_TAPS = 3
# The columns of the recipe grid: the centre of the first, the distance to the next
PANEL_GRID_COLUMNS = 4
PANEL_GRID_X0 = 432
PANEL_GRID_PITCH = 98
# Two reads this close are of one caption
PANEL_SAME_CELL = (30, 12)
# Tabs, centred on x=585 above the recipes, the selected one orange
PANEL_TAB_CENTRE = 585
PANEL_TAB_PITCH = 96
PANEL_TAB_Y = (115, 170)


def _plain_kana(text):
    """The kana without their voicing marks: OCR drops or adds them (ポ <-> ホ)."""
    return ''.join(c for c in unicodedata.normalize('NFD', text) if c not in '\u3099\u309a')


@cache
def recipe_names():
    """
    Returns:
        frozenset[str]: Every recipe name of the panels as normalize() gives it
    """
    from tasks.home.keywords import HomeCooking, HomeProduct, HomeSaddleRecipe
    return frozenset(normalize(name) for cls in (HomeProduct, HomeSaddleRecipe, HomeCooking)
                     for recipe in cls.all() for name in names_of(recipe.cn))


def parse_material(text, needs=()):
    """
    Args:
        text (str): "2850/3", "2.1万/1", "0/2"
        needs (Iterable[int]): The amounts the recipe may need of one material. With them the slash behind a unit may be
            read as a digit: "6万/3" came as "6万13" in every read, live 12-23

    Returns:
        tuple[int, int] | None: (owned, needed of one product), owned rounded down as shown
    """
    text = text.replace(',', '').replace(' ', '')
    result = REGEX_MATERIAL.search(text)
    if result is None:
        # Nothing but the slash can follow the unit
        result = REGEX_MATERIAL_SLASH_LOST.fullmatch(text)
        if result is None or int(result.group(3)) not in needs:
            return None
    owned = float(result.group(1)) * scale(result.group(2))
    return int(owned), int(result.group(3))


class PanelTabs(Switch):
    """
    The tabs of a panel, `count` of them (5 on the cooking pot, 4 on the 工作台), state = index. The selected tab is
    drawn orange: get() counts the orange of each tab instead of an asset of every tab of every building.
    """

    def __init__(self, count):
        super().__init__(name=f'PanelTabs{count}', is_selector=True)
        for index in range(count):
            x = int(PANEL_TAB_CENTRE + PANEL_TAB_PITCH * (index - (count - 1) / 2))
            button = ClickButton((x - 30, PANEL_TAB_Y[0], x + 30, PANEL_TAB_Y[1]), name=f'PANEL_TAB_{index}')
            self.add_state(index, check_button=button, click_button=button)

    def get(self, main):
        image = main.device.image
        for data in self.state_list:
            x1, y1, x2, y2 = data['check_button'].area
            area = image[y1:y2, x1:x2].astype(int)
            r, g, b = area[..., 0], area[..., 1], area[..., 2]
            orange = ((r - b > 70) & (r > 180) & (g > 90) & (g < 190)).sum()
            if orange > 150:
                return data['state']
        return 'unknown'


class QueueRowDuration(Duration):
    """Queue row countdown OCR: treats queued '等待中' (JP 開始待ち) rows quietly without logging a warning."""

    def format_result(self, result):
        if has_any_word(result, '等待', '等待中'):
            from datetime import timedelta
            return timedelta(0)
        return super().format_result(result)


# Taps on the switch of the ingredient preference before the card is taken as it is
QUALITY_TAPS = 2
# The words left of the icon, from its corner: they take the tap, the icon does nothing (12-22, 109 taps on it)
QUALITY_LABEL = (-86, 2, -31, 16)


class ProductionPanel(HomeUI):
    # The recipes known of the list shown, of this visit and the ones before it, see _panel_recipe_cells(). y from the
    # start of the list (PANEL_RECIPES.offset)
    _panel_known = ()
    # The list in RecipeRecord, None if it is not kept
    _panel_key = None
    _panel_building = None
    _recipe_record = None

    def panel_opened(self, building=None):
        """
        The panel of a building came up: wait for its queue, its list is at the start.

        Args:
            building (HomeBuilding): Its recipes stand where the visits before found them, None for a list that is
                sorted anew (the dishes)

        Pages:
            in: page_home_produce or page_home_cook
        """
        self.wait_until_stable(PANEL_QUEUE)
        self._panel_building = building
        self._panel_key = None
        self._panel_known = []
        PANEL_RECIPES.offset = 0

    def recipe_record(self):
        """Session-cached RecipeRecord for the current config."""
        if self._recipe_record is None:
            self._recipe_record = RecipeRecord.for_config(self.config)
        return self._recipe_record

    def panel_forget(self):
        """
        The recipes are not where they were read: back to the start of the list, to read it again
        """
        self._panel_known = []
        if self._panel_key is not None:
            self.recipe_record().update(self._panel_key, [])
        if PANEL_RECIPES.offset != 0:
            PANEL_RECIPES.drag_to_start(self)

    def panel_tab(self, tab, tabs):
        """
        Args:
            tab (int | None): Index of the tab to open, None for a building of one tab
            tabs (int): Tabs of the building

        Pages:
            in: page_home_produce
        """
        if tab is not None and tabs > 1 and PanelTabs(tabs).set(tab, main=self):
            # the tab turns orange before its recipes are all there
            PANEL_RECIPES.wait_until_still(self)
            self._panel_known = []
            self._panel_key = None
            PANEL_RECIPES.offset = 0
        if self._panel_building is not None and self._panel_key is None:
            self._panel_key = RecipeRecord.key(self._panel_building.id, tab)
            self._panel_known = self.recipe_record().cells(self._panel_key)

    def panel_quality_high(self):
        """
        Returns:
            bool | None: If the card says 优先高品质食材, None if it has no preference (a single-quality recipe) or is
                unreadable
        """
        for result in OCR_PANEL_QUALITY.detect_and_ocr(self.device.image):
            text = normalize(result.ocr_text)
            if '高品质食材' in text or '高品質の食材' in text or '高品質食材' in text:  # cn-only: JP is named
                return True
            if '低品质食材' in text or '低品質の食材' in text or '低品質食材' in text:  # cn-only: JP is named
                return False
        return None

    def panel_quality_preference(self, high):
        """
        Set which ingredients a dish or flour takes first, on the card of the selected recipe.

        Args:
            high (bool): 优先高品质食材, else 优先低品质食材

        Returns:
            bool: If the card shows the preference asked for
        """
        taps = 0
        for _ in self.loop(skip_first=False, timeout=8):
            current = self.panel_quality_high()
            if current is high:
                return True
            # only a card read with the other preference is switched, a card fading in is not
            if current is not None and self.appear(PANEL_QUALITY_SWITCH):
                if taps >= QUALITY_TAPS:
                    break
                x, y = get_button(PANEL_QUALITY_SWITCH).button[:2]
                dx1, dy1, dx2, dy2 = QUALITY_LABEL
                label = ClickButton((x + dx1, y + dy1, x + dx2, y + dy2), name='PANEL_QUALITY_LABEL')
                if self.click_interval(label, interval=2):
                    taps += 1
                    # taps without effect on card after card must not add up to GameTooManyClickError
                    self.device.click_record_remove(label)
                    continue
        logger.warning(f'Ingredient preference not verified: {"high" if high else "low"}')
        return False

    def panel_idle_rows(self):
        """
        Returns:
            int: Rows of the queue showing 空闲中
        """
        return len(self.match_multi(COOK_IDLE, search=PANEL_QUEUE.area))

    def panel_finished_rows(self):
        """
        Returns:
            list[ClickButton]: The baskets of the rows showing 制作完成!
        """
        return self.match_multi(COOK_FINISHED, search=None)

    def panel_collect(self):
        """
        Take the finished goods of the queue, rows are needed free.

        Returns:
            int: Rows taken

        Pages:
            in: page_home_produce
            out: page_home_produce
        """
        taken = 0
        # the basket fades out a moment after the click; without a click there is nothing to wait for
        empty = Timer(0.3, count=1)
        for _ in self.loop(skip_first=False, timeout=25):
            rows = self.panel_finished_rows()
            if rows:
                empty.clear()
                if self.click_interval(rows[0], interval=2):
                    logger.info(f'Take finished goods at {rows[0].area}')
                    taken += 1
                    empty = Timer(1.5, count=3)
                continue
            if self.ui_additional():
                empty.clear()
                continue
            empty.start()
            if empty.reached():
                break
        return taken

    def panel_finish_times(self):
        """
        Returns:
            list[int]: Seconds until each working row of the queue is done, the idle rows left out

        Pages:
            in: page_home_produce, finished goods taken
        """
        idle = [b.area[1] for b in self.match_multi(COOK_IDLE, search=PANEL_QUEUE.area)]
        out = []
        for row in range(PANEL_ROWS):
            y = PANEL_ROW_Y + PANEL_ROW_PITCH * row
            if any(abs(y - i) < 15 for i in idle):
                continue
            left = QueueRowDuration((236, y + 10, 330, y + 32), name='OCR_ROW_TIME').ocr_single_line(self.device.image)
            # the rows go one after the other: one that waits is done after the one before it
            out.append(int(left.total_seconds()) or max(out, default=0) + 60)
        return out

    def panel_busy_seconds(self):
        """
        Returns:
            int: Seconds until every working row of the queue is done, 0 if every row is idle
        """
        return max(self.panel_finish_times(), default=0)

    def panel_selected(self, name):
        """
        Args:
            name (str): Name of a recipe, a dish is shown with its quality in front (普通小份波波饼)
        """
        text = normalize(OCR_PANEL_NAME.ocr_single_line(self.device.image))
        names = names_of(name)
        for target in names:
            if text == target or (text.endswith(target) and text[:-len(target)] in DISH_QUALITIES):
                return True
        # JP: a long name wraps in the card, the line read holds its head (普通のコーンクラッ|カー)
        for target in names[1:]:
            for quality in DISH_QUALITIES:
                head = text[len(quality):]
                if text.startswith(quality) and len(head) >= 5 and (
                        target.startswith(head)
                        or difflib.SequenceMatcher(None, _plain_kana(head), _plain_kana(target[:len(head)])).ratio()
                        >= 0.8):
                    return True
        return False

    def _panel_recipe_cells_by_column(self):
        """
        The JP captions wrap to two lines inside their cell and the lines of neighbours glue into one
        another when the panel is read at once: each column of the grid is read on its own and the lines of
        one caption (a gap under 14 px) are joined.
        """
        cells = []
        for column in range(PANEL_GRID_COLUMNS):
            cx = PANEL_GRID_X0 + PANEL_GRID_PITCH * column
            lines = []
            for result in Ocr((cx - 56, 175, cx + 56, 640), name='OCR_PANEL_COLUMN').detect_and_ocr(
                    self.device.image):
                text = result.ocr_text.strip()
                # the NEW tag of a recipe not seen yet and its decoration
                if not re.sub(r'[newv十+]', '', normalize(text)):
                    continue
                lines.append((result.box, text))
            lines.sort(key=lambda line: line[0][1])
            groups = []
            for box, text in lines:
                if groups and box[1] - groups[-1][1][3] < 14:
                    groups[-1][0].append(text)
                    head = groups[-1][1]
                    groups[-1][1] = (min(head[0], box[0]), head[1], max(head[2], box[2]), box[3])
                else:
                    groups.append([[text], box])
            for texts, box in groups:
                x1, y1, x2, y2 = box
                button = ClickButton((cx - 30, y1 - 70, cx + 30, y1 - 20), name=f'RECIPE_{"".join(texts)}')
                cells.append((normalize(''.join(texts)), button, cx, y1, cx - 48, cx + 48))
        return cells

    def _panel_recipe_cells(self, grid=True):
        """
        Read the recipe cells in the current view as `(normalized_text, click_button, cx, y1, x1, x2)`, and remember
        them: reading the list takes a second and more, going back to a recipe seen takes one tap.
        """
        cells = self._panel_read_cells(grid=grid)
        # The names say where the list is, better than the drags that brought it here
        place = {cell[0]: cell[3] for cell in self._panel_known if cell[0] in recipe_names()}
        offsets = [place[cell[0]] - cell[3] for cell in cells if cell[0] in place]
        if offsets:
            PANEL_RECIPES.offset = int(np.median(offsets))
            if PANEL_RECIPES.offset < -PANEL_SAME_CELL[1]:
                # Above the start: rows were added over the ones known
                self._panel_known = self._panel_cells_moved(self._panel_known, -PANEL_RECIPES.offset)
                PANEL_RECIPES.offset = 0
        elif PANEL_RECIPES.offset is None:
            # Nothing tells where this view is
            return cells
        # A recipe in view is not where it was known as well
        in_view = {cell[0] for cell in cells if cell[0] in recipe_names()}
        known = [cell for cell in self._panel_known if cell[0] not in in_view]
        for new in self._panel_cells_moved(cells, PANEL_RECIPES.offset):
            is_name = new[0] in recipe_names()
            if not is_name and new[3] - PANEL_RECIPES.offset < PANEL_RECIPES.area[1]:
                # a caption of the tabs, they stay where they are
                continue
            same = [cell for cell in known if abs(cell[2] - new[2]) < PANEL_SAME_CELL[0]
                    and abs(cell[3] - new[3]) < PANEL_SAME_CELL[1]]
            if not is_name and any(cell[0] in recipe_names() for cell in same):
                # read better before
                continue
            known = [cell for cell in known if cell not in same] + [new]
        self._panel_known = known
        if self._panel_key is not None:
            self.recipe_record().update(self._panel_key, self._panel_known)
        return cells

    @staticmethod
    def _panel_cells_moved(cells, dy):
        out = []
        for text, button, cx, y, left, right in cells:
            x1, y1, x2, y2 = button.area
            out.append((text, ClickButton((x1, y1 + dy, x2, y2 + dy), name=button.name), cx, y + dy, left, right))
        return out

    def _panel_known_cell(self, name, grid=True):
        """
        Move the list to a recipe read before.

        Returns:
            ClickButton | None: Its cell in view, None if it was not read yet

        Pages:
            in: page_home_produce
        """
        for arrived in (False, True):
            if not self._panel_known:
                return None
            if PANEL_RECIPES.offset is None:
                self._panel_recipe_cells(grid=grid)
                if PANEL_RECIPES.offset is None:
                    return None
            cells = self._panel_cells_moved(self._panel_known, -PANEL_RECIPES.offset)
            # None for a row under the tabs. The first row of a panel without tabs is as high as they are, tapped there
            cell = self._match_recipe_cell(name, cells, grid=grid)
            if cell is not None and cell.area[1] >= OCR_PANEL_RECIPES.area[1] and cell.area[3] <= PANEL_CELL_BOTTOM:
                return cell
            cell = self._match_recipe_cell(name, cells, grid=grid, tap=False)
            if cell is None or arrived:
                return None
            _, y1, _, y2 = cell.area
            PANEL_RECIPES.move(self, (y1 + y2) // 2 - PANEL_CELL_MIDDLE, near=PANEL_CELL_NEAR)

    def _panel_tap(self, name, cell):
        """
        Tap the cell of a recipe and wait for its card.

        Returns:
            bool: If the card shows it

        Pages:
            in: page_home_produce
        """
        self.device.click(cell)
        for _ in self.loop(skip_first=False, timeout=Timer(2, count=3)):
            if self.panel_selected(name):
                return True
        return False

    def _panel_read_cells(self, grid=True):
        if grid and game_lang() == 'jp':
            return self._panel_recipe_cells_by_column()
        cells = []
        for result in OCR_PANEL_RECIPES.detect_and_ocr(self.device.image):
            # neighbouring captions may come back as one line, "大块头炭烤肉 红萝排骨汤"
            parts = result.ocr_text.split()
            x1, y1, x2, y2 = result.box
            width = (x2 - x1) / max(len(parts), 1)
            for index, part in enumerate(parts):
                px1 = int(x1 + width * index)
                px2 = int(x1 + width * (index + 1))
                cx = (px1 + px2) // 2
                if grid:
                    # the picture above its caption
                    button = ClickButton((cx - 30, y1 - 70, cx + 30, y1 - 20), name=f'RECIPE_{part}')
                else:
                    button = ClickButton(result.box, name=f'RECIPE_{part}')
                cells.append((normalize(part), button, cx, y1, px1, px2))
        return cells

    def _match_recipe_cell(self, name, cells, grid=True, tap=True):
        """
        Args:
            name (str):
            cells (list): See _panel_recipe_cells()
            grid (bool):
            tap (bool): To tap it: one whose picture is under the tabs is not returned, the list has to move first

        Returns:
            ClickButton | None:
        """
        # 水岩卫鞍具 and 火岩卫鞍具 differ by one glyph: a cell that says the one is not a misread of the other
        own = {normalize(n) for n in names_of(name)}
        cells = [cell for cell in cells if cell[0] in own or cell[0] not in recipe_names()]
        button = self._match_recipe_cell_name(name, cells, grid=grid)
        if button is None or not grid or not tap:
            return button
        x1, y1, x2, y2 = button.area
        y1 = max(y1, PANEL_CELL_TOP)
        return ClickButton((x1, y1, x2, y2), name=button.name) if y2 - y1 >= PANEL_CELL_HEIGHT else None

    def _match_recipe_cell_name(self, name, cells, grid=True):
        names = names_of(name)
        for target in names:
            found = self._match_recipe_cell_text(name, target, cells, grid=grid)
            if found is not None:
                return found
        if game_lang() == 'jp':
            return self._match_recipe_cell_fuzzy(name, names[1:], cells)
        return None

    @staticmethod
    def _match_recipe_cell_fuzzy(name, targets, cells):
        """
        A JP caption is read with a glyph wrong or lost now and then (製 cut by the edge of its column, カー read as
        力一): the cell whose text is clearly the closest to the name, and clearly closer than the next one.
        """
        scored = []
        for text, button, *_ in cells:
            plain = _plain_kana(text)
            score = max((difflib.SequenceMatcher(None, plain, _plain_kana(target)).ratio() for target in targets),
                        default=0)
            if len(plain) >= 5:
                # a long name is cut with … in a list: its head
                score = max(score, max((difflib.SequenceMatcher(None, plain, _plain_kana(target)[:len(plain)]).ratio()
                                        for target in targets), default=0))
            scored.append((score, button))
        scored.sort(key=lambda item: -item[0])
        if scored and scored[0][0] >= 0.74 and (len(scored) == 1 or scored[0][0] - scored[1][0] >= 0.1):
            return ClickButton(scored[0][1].area, name=f'RECIPE_{name}')
        return None

    def _match_recipe_cell_text(self, name, target, cells, grid=True):
        for text, button, _, _, _, _ in cells:
            if text == target:
                return ClickButton(button.area, name=f'RECIPE_{name}')
        if grid:
            # Neighbouring 6-char captions in a tight grid can glue without spaces (e.g. "碧羽灵龙鞍具风剪鹰鞍具")
            for text, button, _, y1, px1, px2 in cells:
                if len(text) > len(target) and target in text:
                    pos = text.index(target)
                    frac = (pos + len(target) * 0.5) / len(text)
                    cx = int(px1 + (px2 - px1) * frac)
                    return ClickButton((cx - 30, y1 - 70, cx + 30, y1 - 20), name=f'RECIPE_{name}')
            # A long caption on a grid tile can wrap across two vertically aligned lines (e.g. "细碎的星结之" + "辉")
            for head, button, hx, hy, _, _ in cells:
                if not head or not target.startswith(head):
                    continue
                for tail, _, tx, ty, _, _ in cells:
                    if 0 < ty - hy <= 32 and abs(tx - hx) <= 55 and head + tail == target:
                        return ClickButton(button.area, name=f'RECIPE_{name}')
            # Allow a 1-character OCR glyph confusion on >=4-char recipe names (e.g. "铁景霸主鞍具" -> "铁鬃霸主鞍具")
            if len(target) >= 4:
                for text, button, _, _, _, _ in cells:
                    if len(text) == len(target) and sum(a != b for a, b in zip(text, target)) == 1:
                        return ClickButton(button.area, name=f'RECIPE_{name}')
        return None

    def panel_recipe_cell(self, name, grid=True):
        """
        Args:
            name (str):
            grid (bool): The name under the picture, else inside the cell of a list

        Returns:
            ClickButton | None: The cell of a recipe in view
        """
        return self._match_recipe_cell(name, self._panel_recipe_cells(grid=grid), grid=grid)

    def panel_visible_recipes(self, names, tab=None, tabs=0, grid=True, today=False):
        """
        Scan `tab` downward once and return the subset of `names` shown in the recipe list.

        Args:
            names (Iterable[str]): Candidate recipe names to look for
            tab (int | None): Index of the tab to open before scanning
            tabs (int): Tabs of the building
            grid (bool): The recipes are a grid, else a list
            today (bool): A recipe the list did not have earlier today is not looked for again. Not for a caller that
                notes it as locked: a level gained in between may have added it

        Returns:
            set[str]: Subset of `names` seen on the tab

        Pages:
            in: page_home_produce
        """
        targets = list(names)
        if not targets:
            return set()
        self.panel_tab(tab, tabs)
        visible = {name for name in targets
                   if self._match_recipe_cell(name, self._panel_known, grid=grid, tap=False) is not None}
        whole = today and self._panel_key is not None and self.recipe_record().is_whole(self._panel_key)
        if whole or len(visible) == len(targets):
            return visible
        whole = PANEL_RECIPES.offset == 0
        # A look at the list takes up to 13 s on a busy host
        for _ in self.loop(skip_first=False, timeout=Timer(20, count=12)):
            cells = self._panel_recipe_cells(grid=grid)
            for name in targets:
                if name not in visible and self._match_recipe_cell(name, cells, grid=grid, tap=False) is not None:
                    visible.add(name)
            if len(visible) == len(targets):
                break
            whole = whole and PANEL_RECIPES.offset is not None
            if not PANEL_RECIPES.drag(self, forward=True):
                if whole and self._panel_key is not None:
                    self.recipe_record().update(self._panel_key, self._panel_known, whole=True)
                break
        return visible

    def panel_is_locked(self):
        """
        Returns:
            bool: If the selected recipe displays 前往查看 instead of 开始生产
        """
        return self.appear(PRODUCE_LOCKED)

    def panel_select(self, name, tab=None, tabs=0, grid=True):
        """
        Select a recipe: its tab, then its cell, dragging the recipes down while it is not in view and back up from
        the end of the list (a search before may have left it down).

        Args:
            name (str): Name of the recipe
            tab (int): Index of its tab, None for a building of one tab
            tabs (int): Tabs of the building
            grid (bool): The recipes are a grid, else a list

        Returns:
            bool: If the card shows it

        Pages:
            in: page_home_produce
        """
        if self.panel_selected(name):
            return True
        logger.info(f'Select recipe {name}')
        self.panel_tab(tab, tabs)
        cell = self._panel_known_cell(name, grid=grid)
        if cell is not None:
            if self._panel_tap(name, cell):
                return True
            logger.info(f'{name} is not where it was read, look for it')
            # The view was some rows off: a read of it puts that right. Else the list has changed
            self._panel_recipe_cells(grid=grid)
            cell = self._panel_known_cell(name, grid=grid)
            if cell is not None and self._panel_tap(name, cell):
                return True
            self.panel_forget()
        forward = True
        ends = 0
        taps = 0
        for _ in self.loop(skip_first=False, timeout=40):
            cell = self.panel_recipe_cell(name, grid=grid)
            if cell is not None:
                if taps >= PANEL_RECIPE_TAPS:
                    logger.warning(f'Recipe {name} did not open after clicking (locked?)')
                    return False
                if self._panel_tap(name, cell):
                    return True
                taps += 1
                continue
            if not PANEL_RECIPES.drag(self, forward=forward):
                ends += 1
                if ends >= 2:
                    break
                forward = not forward
        logger.warning(f'Recipe {name} not found')
        return False

    def panel_quantity_row(self):
        """
        Returns:
            int: y of the middle of the quantity row of the card, 0 if the card shows none

        Pages:
            in: page_home_produce, a recipe selected
        """
        if not self.appear(PANEL_MIN):
            return 0
        _, y1, _, y2 = get_button(PANEL_MIN).button
        return (y1 + y2) // 2

    def panel_quantity_ocr(self, y):
        """
        Returns:
            Digit: The number of the quantity field of the row at `y`, read on the field itself (a box on its edge
                read 29 as 20)
        """
        return Digit((960, y - 13, 1045, y + 13), name='OCR_PANEL_QUANTITY')

    def panel_quantity_min(self):
        """
        Tap MIN: the quantity 1, the counters of the materials show the needs of one product.

        Returns:
            bool: If the field shows 1

        Pages:
            in: page_home_produce, a recipe selected
        """
        for _ in self.loop(skip_first=False, timeout=6):
            y = self.panel_quantity_row()
            if not y:
                continue
            if self.panel_quantity_ocr(y).ocr_single_line(self.device.image) == 1:
                return True
            self.click_interval(PANEL_MIN, interval=2)
        logger.warning('The quantity did not go to 1')
        return False

    def panel_set_quantity(self, quantity):
        """
        Type the quantity into the number field of the card.

        Returns:
            bool: If the card shows the quantity

        Pages:
            in: page_home_produce, a recipe selected
            out: page_home_produce
        """
        y = 0
        for _ in self.loop(skip_first=False, timeout=3):
            y = self.panel_quantity_row()
            if y:
                break
        if not y:
            logger.warning('No quantity on the card')
            return False
        field = ClickButton((955, y - 16, 1050, y + 17), name='PANEL_QUANTITY')
        letter = self.panel_quantity_ocr(y)
        if self.ui_input_number(quantity, button=field, letter=letter):
            return True
        logger.error(f'Bug: quantity {quantity} not set, the field reads {letter.ocr_single_line(self.device.image)}')
        self.bug_capture('panel_quantity')
        return False

    def panel_materials(self, needs=()):
        """
        Args:
            needs (list[int]): The amounts the recipe may need of one material, to read counters missing their slash

        Returns:
            list[tuple[int, int]]: (owned, needed) of each material of the card, along its path
        """
        out = []
        results = sorted(OCR_PANEL_MATERIALS.detect_and_ocr(self.device.image), key=lambda r: r.box[0])
        if len(needs) >= 4:
            results += OCR_PANEL_MATERIAL_FOURTH.detect_and_ocr(self.device.image)
        for result in results:
            text = result.ocr_text
            if re.search(r'[万萬KkMm]', text) or not re.search(r'\d', text):
                counter = parse_material(text, needs)
            elif '/' not in text and len(re.findall(r'\d', text)) < 2:
                # Ignore stray single-digit labels (e.g. quantity spinner '1') that cannot be an owned/need ratio
                continue
            else:
                # the loose read may take the slash for a digit ("67/1" -> "6771"), the ink is read again tightly
                x1, y1, x2, y2 = result.box
                ocr = NeedCounter((x1, y1 - 1, x2, y2 + 1), needs=needs, name='OCR_PANEL_MATERIAL')
                owned, _, need = ocr.ocr_single_line(self.device.image)
                counter = (owned, need) if need else None
            if counter is not None:
                out.append(counter)
        return out

    def panel_card(self, needs, quantity=True):
        """
        The card at the quantity 1, read until its counters show the needs of one product.

        Args:
            needs (list[int]): What one product needs of each material, in any order
            quantity (bool): The card has a quantity row; the card of a building (工作台, tab 生产) has none, it makes
                one at a time

        Returns:
            tuple[int, list[tuple[int, int]]] | None: The stock of the product and (owned, needed) of each material
                along the card, None if they are unreadable

        Pages:
            in: page_home_produce, a recipe selected
        """
        if quantity and not self.panel_quantity_min():
            return None
        materials = []
        for _ in self.loop(skip_first=False, timeout=3):
            # the card fades the new numbers in
            materials = self.panel_materials(sorted(needs))
            if sorted(need for _, need in materials) == sorted(needs):
                return OCR_PANEL_STOCK.ocr_single_line(self.device.image), materials
        logger.warning(f'Materials unreadable: {materials}, expect {sorted(needs)}')
        return None

    def _panel_material_owned(self):
        """
        Snapshot current owned counts shown on the recipe card (empty list if image/counters unavailable).
        Used by `panel_start()` to detect batch acceptance immediately on high-level buildings whose
        queue has >4 slots so `panel_idle_rows()` stays saturated at 4 visible idle rows.
        """
        img = getattr(getattr(self, 'device', None), 'image', None)
        if img is None:
            return []
        try:
            return [owned for owned, _ in self.panel_materials()]
        except Exception:
            return []

    def panel_start(self, retry=True):
        """
        Start the batch of the card on a free row.

        Returns:
            bool: If a row took it

        Pages:
            in: page_home_produce, the card at its quantity
            out: page_home_produce
        """
        idle = self.panel_idle_rows()
        finished_before = len(self.panel_finished_rows())
        if not idle:
            logger.info('No free row in the queue')
            return False
        materials_before = self._panel_material_owned()
        clicked = False
        for _ in self.loop(skip_first=False, timeout=10):
            # the materials are taken at once, the row shows the batch a moment later
            if clicked:
                if self.panel_idle_rows() < idle or len(self.panel_finished_rows()) > finished_before:
                    return True
                if materials_before:
                    materials_now = self._panel_material_owned()
                    if (
                        len(materials_now) == len(materials_before)
                        and any(now < prev for now, prev in zip(materials_now, materials_before))
                    ):
                        logger.info(f'Panel batch accepted (materials {materials_before} -> {materials_now})')
                        return True
            if (not clicked or retry) and self.appear_then_click(COOK_START, interval=6):
                clicked = True
                continue
            if self.ui_additional():
                continue
        logger.warning('The batch did not start')
        return False
