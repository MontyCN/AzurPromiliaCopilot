"""
The cooking pot (烹饪锅): the food of the 奇波餐桌, cooked from the crops on the production panel (tasks/home/panel.py).

A batch is left to cook, the next run of the pot takes it from the queue (HomeCook is its own task, delayed to the end
of the batch); the Home task feeds the table from the stock.
"""
import math

from alasio.base.timer import Timer
from alasio.logger import logger

from module.base.words import has_word
from module.ocr.ocr import DigitCounter, Ocr
from tasks.base.page import page_home_building, page_home_cook, page_home_produce
from tasks.home.base import GUIDE_GOLD_LEVEL, home_arg, known_player_level
from tasks.home.building import BUILDING_LIST_DRAG, LIST_COLUMNS, HomeBuildingList
from tasks.home.feed import HomeFeed, food_icons
from tasks.home.keywords import HomeBuilding, HomeCooking, HomeFood
from tasks.home.needs import needs_save
from tasks.home.panel import (
    OCR_PANEL_NAME, PANEL_ROW_PITCH, PANEL_ROW_Y, PANEL_ROWS, PanelTabs, ProductionPanel,
)
from tasks.item.keywords import Item

# Cooking buildings in 建筑管理: 烹饪锅 (10001) and upgraded 料理铺 (2027, same 5-tab ProductionPanel)
COOKING_POT_ID = 10001
KITCHEN_ID = 2027

# The tabs of the pot: 近期 全部 恢复 战斗 生存, every recipe is in 全部
COOK_TABS = 5
COOK_TAB_ALL = 1
COOK_TABS_NO_RECENT = 4
COOK_TAB_ALL_NO_RECENT = 0
OCR_COOK_TABS = Ocr((350, 115, 820, 175), name='OCR_COOK_TABS')
# Per-row batch ceiling enforced by the cooking pot input box (typing >100 clamps to 100 with MAX greyed out)
COOK_BATCH_MAX = 100
# Items of 金麦 in all qualities, the material shown on the dashboard
WHEAT_ITEMS = (400101, 400102, 400103, 400104, 400105)
WHEAT_KEY = ('common_item', 400101)
WHEAT_MIN_FLOOR = 400
GUIDE_BISCUIT = 1051
GUIDE_BISCUIT_ITEM = 9002901
GUIDE_GOLD_DISHES = (1018, 1010)  # 金麦腿扒千层, 暖洋洋炖菜
# Queue sprites are smaller than the ones on the food table.
COOK_QUEUE_ICON_SCALE = 0.2


def guide_biscuit_target(feed_target, satiety, capacity, stock_floor):
    """
    Biscuits to have in the bag and in the pot: two feeds, less what lies on the table. With only what the table missed
    at the moment the bag was empty at the next feed (live 12-23: 6 cooked at 04:00, none at 04:47, the table at 0 from
    09:35 to 13:52).

    Args:
        feed_target (int): See HomeFeed.feed_target()
        satiety (int): On the table
        capacity (int): Of the table, 0 if not read
        stock_floor (int): HomeCook.TargetStock

    Returns:
        int: 0 if the table alone holds two feeds
    """
    if capacity <= 0:
        return 0
    missing = 2 * min(feed_target, capacity) - satiety
    if missing <= 0:
        return 0
    per_biscuit = HomeFood.find(GUIDE_BISCUIT_ITEM).pet_satiety
    return max(stock_floor, math.ceil(missing / per_biscuit))


def cook_wheat_shortage(wheat_owned, target, wheat_per=4, cooked=0):
    """
    Wheat short of two cooking targets (at least WHEAT_MIN_FLOOR), after subtracting what was just started.
    """
    floor = max(WHEAT_MIN_FLOOR, 2 * target * wheat_per)
    remaining = max(wheat_owned - cooked * wheat_per, 0)
    return max(floor - remaining, 0)


def cook_recipes():
    """
    Returns:
        list[HomeCooking]: Recipes of the cooking pot that have materials, not the flours of the mill (mill.py)
    """
    from tasks.home.mill import is_mill_recipe
    return [r for r in HomeCooking.all() if r.materials and r.time > 0 and not is_mill_recipe(r)]


class HomeCook(ProductionPanel, HomeBuildingList, HomeFeed):
    def cook_buildings(self):
        """Return placed-candidate cooking buildings in priority order (`烹饪锅`, then `料理铺`)."""
        out = []
        for bid in (COOKING_POT_ID, KITCHEN_ID):
            building = HomeBuilding.find_or_none(bid)
            if building is not None:
                out.append(building)
        return out

    def cook_find_tile(self, building_id=None):
        """
        Locate `烹饪锅` (or upgraded `料理铺`) in `建筑管理` regardless of `NO.x` slot order or
        finished-dish bubbles (fixes Issue #13 where a static `NO.5` template clicked `投食点`).
        """
        targets = self.cook_buildings()
        if building_id is not None:
            targets = [building for building in targets if building.id == building_id]
        if not targets:
            return None
        layout = self.building_layout()

        def _pick(found):
            if not found:
                return None
            for wanted in targets:
                for building, tile, _slot in found:
                    if building.id == wanted.id:
                        return tile
            return found[0][1]

        # The one the scan from the top finds: the first in the list, the pot if both are in one view
        known = [(slots[0], building) for building in targets if (slots := layout.slots_of(building.id))]
        if known:
            first = min(slot for slot, _ in known)
            building = next(b for slot, b in known if (slot - 1) // LIST_COLUMNS <= (first - 1) // LIST_COLUMNS + 1)
            if (tile := self.building_goto(building)) is not None:
                layout.save()
                return tile
        self.building_list_enter()
        tile = BUILDING_LIST_DRAG.insight(
            self,
            find=lambda: _pick(self.building_view_scan(targets=targets, layout=layout)[0]),
        )
        if tile is None:
            self.building_list_enter()
            tile = BUILDING_LIST_DRAG.insight(
                self,
                find=lambda: _pick(
                    self.building_view_scan(targets=targets, layout=layout, ocr_fallback=True)[0]
                ),
            )
        layout.save()
        if tile is None:
            logger.warning('No 烹饪锅 or 料理铺 in the building list')
        return tile

    def cook_open(self, building_id=None) -> bool:
        """
        Open the `烹饪锅` (or `料理铺`) production panel via `HomeBuildingList` pixel-sprite & OCR scan.

        Returns:
            bool: True if the cooking panel is open, False if no cooking building is placed
        """
        if getattr(self, 'device', None) is None:
            return True
        if building_id is None and self.ui_page_appear(page_home_cook):
            return True
        self.building_list_open()
        self.building_collect()
        tile = self.cook_find_tile() if building_id is None else self.cook_find_tile(building_id)
        if tile is None:
            return False
        wrong_panel = Timer(4.0, count=6)
        for _ in self.loop(skip_first=False, timeout=20):
            if self.ui_page_appear(page_home_cook) or self.ui_page_appear(page_home_produce):
                # without an id the first pot of the list is open, which one is not told
                self.panel_opened(HomeBuilding.find(building_id) if building_id else None)
                return True
            if self.ui_page_appear(page_home_building):
                wrong_panel.clear()
                self.click_interval(tile, interval=3)
                continue
            if self.ui_additional():
                wrong_panel.clear()
                continue
            wrong_panel.start()
            if wrong_panel.reached():
                logger.warning('Opened non-cooking building panel from 建筑管理, closing back')
                if not self.handle_ui_close(interval=1.5):
                    self.handle_ui_back(interval=1.5)
                wrong_panel.reset()
        logger.warning('Cooking panel did not open in time')
        return False

    def _max_tab_orange(self, count: int) -> int:
        image = self.device.image
        best = 0
        for data in PanelTabs(count).state_list:
            x1, y1, x2, y2 = data['check_button'].area
            area = image[y1:y2, x1:x2].astype(int)
            r, g, b = area[..., 0], area[..., 1], area[..., 2]
            orange = int(((r - b > 70) & (r > 180) & (g > 90) & (g < 190)).sum())
            if orange > best:
                best = orange
        return best

    def cook_tab_layout(self):
        """Return the number of visible tabs and the index of 全部."""
        tabs5 = PanelTabs(COOK_TABS)
        tabs4 = PanelTabs(COOK_TABS_NO_RECENT)
        with_recent = tabs5.get(self) != 'unknown'
        without_recent = tabs4.get(self) != 'unknown'
        if with_recent and not without_recent:
            return COOK_TABS, COOK_TAB_ALL
        if without_recent and not with_recent:
            return COOK_TABS_NO_RECENT, COOK_TAB_ALL_NO_RECENT

        labels = OCR_COOK_TABS.detect_and_ocr(self.device.image)
        if any(has_word(label.ocr_text, '近期') for label in labels):
            return COOK_TABS, COOK_TAB_ALL
        for label in labels:
            if has_word(label.ocr_text, '全部'):
                x = (label.box[0] + label.box[2]) / 2
                if x < 465:
                    return COOK_TABS_NO_RECENT, COOK_TAB_ALL_NO_RECENT
                return COOK_TABS, COOK_TAB_ALL

        if with_recent and without_recent:
            # Wide active orange pill straddling the 12px window overlap while white-on-orange OCR missed:
            # pick whichever layout's centered slot contains more orange highlight pixels.
            if self._max_tab_orange(COOK_TABS_NO_RECENT) > self._max_tab_orange(COOK_TABS):
                return COOK_TABS_NO_RECENT, COOK_TAB_ALL_NO_RECENT
        return COOK_TABS, COOK_TAB_ALL

    def cook_select(self, name):
        if getattr(self, 'device', None) is None:
            return self.panel_select(name, tab=COOK_TAB_ALL, tabs=COOK_TABS)
        if self.panel_selected(name):
            return True
        tabs, tab = self.cook_tab_layout()
        logger.attr('CookTabLayout', f'{tabs} tabs, 全部 index {tab}')
        return self.panel_select(name, tab=tab, tabs=tabs)

    def cook_target(self, recipe):
        """
        Food to keep: two runs of feeding (see feed_target) of the plain quality of the recipe, at least
        HomeCook.TargetStock.

        Returns:
            int:
        """
        conf = self.config.HomeCook
        food = HomeFood.find_or_none(recipe.variants[0][2]) if recipe.variants else None
        if food is None or not food.pet_satiety:
            return conf.TargetStock
        return max(conf.TargetStock, math.ceil(2 * self.feed_target() / food.pet_satiety))

    def cook_guide_batch(self, recipe, target=None):
        """Start one verified batch. None signals an unconfirmed start and ends this visit."""
        from tasks.home.mill import card_quality

        if not self.cook_select(recipe.cn) or self.panel_is_locked():
            return 0
        high = target is None
        # the name of the card decides, whether the switch took the tap or not
        self.panel_quality_preference(high)
        card = self.panel_card([material.amount for material in recipe.materials])
        if card is None:
            return 0
        stock, materials = card
        quality = card_quality(OCR_PANEL_NAME.ocr_single_line(self.device.image), default=0)
        if (high and quality < 2) or (not high and quality != 1):
            logger.info(f'Skip guide cooking: {recipe.cn} at quality {quality}')
            return 0
        reserve = self.config.HomeCook.MaterialReserve
        batch = min([COOK_BATCH_MAX] + [(owned - reserve) // need for owned, need in materials])
        if not high:
            batch = min(batch, target - stock)
            self.config.HomeWheat.set(materials[0][0])
        if batch <= 0 or not self.panel_set_quantity(batch):
            return 0
        logger.info(f'Guide cooking: {batch} x {recipe.cn}, quality {quality}')
        return batch if self.panel_start(retry=False) else None

    def cook_guide_queued_biscuits(self):
        """Count verified biscuit batches in this building. Other dishes do not cover feed demand."""
        icon = food_icons()[Item.find(GUIDE_BISCUIT_ITEM).icon]
        image = self.device.image
        queued = 0
        for row in range(PANEL_ROWS):
            y = PANEL_ROW_Y + row * PANEL_ROW_PITCH
            if icon.find(image, (156, y - 18, 225, y + 45), scale=COOK_QUEUE_ICON_SCALE) is None:
                continue
            counter = DigitCounter((222, y - 11, 278, y + 11), name='OCR_COOK_QUEUED_AMOUNT')
            made, _, total = counter.ocr_single_line(image)
            if 0 <= made <= total <= COOK_BATCH_MAX:
                queued += total
        return queued

    def cook_guide(self):
        """Prefer the pot for feeding, using the kitchen for any fallback and the gold dishes."""
        started = 0
        pot_finish, kitchen_finish = [], []
        current, capacity = self.hub_satiety
        target = guide_biscuit_target(self.feed_target(), current, capacity, self.config.HomeCook.TargetStock)
        feed = home_arg(self.config, 'HomeFeed', 'Enable', True) and target > 0
        kitchen_available = not feed or self.cook_open(KITCHEN_ID)
        in_kitchen = feed and kitchen_available
        kitchen_queued = pot_queued = 0
        if in_kitchen:
            self.panel_collect()
            kitchen_queued = self.cook_guide_queued_biscuits()
            kitchen_finish = self.panel_finish_times()
        if feed and target > kitchen_queued:
            in_kitchen = False
            if self.cook_open(COOKING_POT_ID):
                self.panel_collect()
                pot_queued = self.cook_guide_queued_biscuits()
                missing = target - pot_queued - kitchen_queued
                if missing > 0 and self.panel_idle_rows():
                    batch = self.cook_guide_batch(HomeCooking.find(GUIDE_BISCUIT), target=missing)
                    if batch is None:
                        return started, self.panel_finish_times() + kitchen_finish
                    started += batch
                pot_finish = self.panel_finish_times()

        feed = feed and not started and target > pot_queued + kitchen_queued
        gold = known_player_level(self.config, default=0) >= GUIDE_GOLD_LEVEL
        if (feed or gold) and kitchen_available and (in_kitchen or self.cook_open(KITCHEN_ID)):
            if not in_kitchen:
                self.panel_collect()
                if feed:
                    kitchen_queued = self.cook_guide_queued_biscuits()
            missing = target - pot_queued - kitchen_queued
            if feed and missing > 0 and self.panel_idle_rows():
                batch = self.cook_guide_batch(HomeCooking.find(GUIDE_BISCUIT), target=missing)
                if batch is None:
                    return started, pot_finish + self.panel_finish_times()
                started += batch
            recipes = [HomeCooking.find(ident) for ident in GUIDE_GOLD_DISHES] if gold else []
            rows_left = min(PANEL_ROWS, self.panel_idle_rows())
            while rows_left > 0:
                progress = 0
                for recipe in recipes:
                    if not rows_left or not self.panel_idle_rows():
                        break
                    batch = self.cook_guide_batch(recipe)
                    if batch is None:
                        return started + progress, pot_finish + self.panel_finish_times()
                    progress += batch
                    rows_left -= bool(batch)
                started += progress
                if not progress:
                    break
            kitchen_finish = self.panel_finish_times()
        needs_save(self.config, 'cook', {})
        return started, pot_finish + kitchen_finish

    def cook(self):
        """
        Take the cooked food from the queue, then start a batch of the recipe while the stock is below the target and
        the materials allow.

        Returns:
            int: Food started

        Pages:
            in: Any
            out: page_home_cook
        """
        logger.hr('Home cook', level=1)
        conf = self.config.HomeCook
        recipe = HomeCooking.find(conf.Recipe)
        if not self.cook_open():
            return 0
        self.panel_collect()
        if getattr(self, 'device', None) is not None and not (
            self.ui_page_appear(page_home_cook) or self.ui_page_appear(page_home_produce)
        ):
            if not self.cook_open():
                return 0
        if not self.cook_select(recipe.cn):
            return 0
        card = self.panel_card([m.amount for m in recipe.materials])
        if card is None:
            logger.warning('Material counters unreadable, skip cooking')
            return 0
        stock, materials = card
        idle = self.panel_idle_rows()
        logger.attr('CookStock', stock)
        logger.attr('CookMaterials', materials)
        logger.attr('CookIdleRows', idle)
        target = self.cook_target(recipe)
        is_wheat = bool(recipe.materials and recipe.materials[0].items == WHEAT_ITEMS)
        if is_wheat:
            wheat_owned, wheat_per = materials[0]
            self.config.HomeWheat.set(wheat_owned)
        started = 0
        if stock >= target:
            logger.info(f'Stock {stock} reached target {target}')
        elif idle <= 0:
            logger.info('No idle row in the cooking queue')
        else:
            remaining = min([target - stock] + [(owned - conf.MaterialReserve) // need for owned, need in materials])
            if remaining <= 0:
                logger.info(f'Materials {materials} are not enough above the reserve {conf.MaterialReserve}')
            else:
                rows_left = idle
                while remaining > 0 and rows_left > 0:
                    batch = min(remaining, COOK_BATCH_MAX)
                    if not self.panel_set_quantity(batch):
                        break
                    logger.info(f'Start cooking {batch}')
                    if not self.panel_start():
                        break
                    started += batch
                    remaining -= batch
                    rows_left -= 1
        if is_wheat:
            short = cook_wheat_shortage(wheat_owned, target, wheat_per=wheat_per, cooked=started)
            needs_save(self.config, 'cook', {WHEAT_KEY: short} if short > 0 else {})
        return started
