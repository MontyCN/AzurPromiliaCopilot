"""
Buildings of the homestead crafted at the 工作台 (tab 生产), the ones that add a feature or a production line first.

A card of the tab shows how many of its building the homestead has of how many the home level allows ("1/3" for
孵化桩), a locked card (a technology of a higher 星识等级) shows a lock and no counter. A crafted building goes into
the 快捷栏 of the homestead scene once taken from the queue, HomeBuild places it where it fits.

The order (coordinator, 2026-12-03): what opens a production line or a feature first, then the capacity copies by
what the orders, the labour and the forge need; decorations never.
"""
import re
import time

from alasio.logger import logger

from module.base.button import ClickButton
from module.ocr.ocr import Ocr
from tasks.base.page import page_home_building, page_home_produce
from tasks.home.base import home_coin_guide
from tasks.home.building import HomeBuildingList
from tasks.home.keywords import HomeBuilding, HomeBuildingRecipe
from tasks.home.ocr import NeedCounter
from tasks.home.panel import OCR_PANEL_RECIPES, PANEL_RECIPES, ProductionPanel
from tasks.home.place import PlaceMemory
from tasks.home.produce import item_recipe

WORKBENCH = 1000
# The benches that craft buildings: 工作台, then 工作室
BENCHES = (WORKBENCH, 2023)
# HomeBuilding ids in the order they are crafted: 闪锡矿场 (a mine of a new ore), 磨坊 (flours), 孵化桩 (more eggs),
# 共鸣石台 (starlink cards), the second 熔炉 and 纺车 (青铜锭 and 月麻布 of the forge and the orders), the other second
# copies, 元素星楔 (more element particles kept), the dorm, the display, then progression/Lv30+ buildings in unlock
# order: 元素石炉 (Lv15), 锻造铺 (Lv20), 镜铁矿场 / 熔炼铺 / 纺织铺 / 制革铺 / 工作室 / 料理铺 (Lv30), 空铁矿场 (Lv45)
CONSTRUCT_ORDER = (
    13011, 2014, 3023, 11001, 2004, 2008, 10001, 1000, 2007, 8001, 5001, 13010,
    2009, 2024, 13012, 2020, 2022, 2021, 2023, 2027, 13013,
)
# Build the gold-dish chain and essential collection buildings before extra production capacity.
GUIDE_BUILD_COUNTS = {
    2014: 1, 2023: 1, 2027: 1, 3023: 3, 13004: 1, 13005: 1,
    13011: 1, 13012: 1, 13013: 1, 2020: 1, 2021: 1, 2022: 1,
    11001: 1, 2024: 1, 2004: 2, 10001: 1, 1000: 2,
}
# Columns of the cards of the tab, x of the middle of the name under the picture
CARD_COLUMNS = (430, 535, 640, 745)


def material_refs(materials, counters):
    """
    Args:
        materials (tuple): ((table, id, amount), ...) of a recipe
        counters (list[tuple[int, int]]): (owned, needed of one) along the card

    Returns:
        list[tuple[str, int] | None]: (table, id) of each counter, by what one building needs of it
    """
    left = list(materials)
    out = []
    for _, need in counters:
        found = next((m for m in left if m[2] == need), None)
        if found is not None:
            left.remove(found)
        out.append(tuple(found[:2]) if found is not None else None)
    return out


def building_recipe(building):
    """
    Returns:
        HomeBuildingRecipe | None: The recipe of the 生产 tab that makes the building
    """
    for recipe in HomeBuildingRecipe.instances.values():
        if recipe.tab == '301' and recipe.building == building.id:
            return recipe
    return None


def construct_benches(caps):
    """
    Split the buildings to craft by the bench that makes them: the 工作台 (production group 1) makes most, the 工作室
    (group 20) also makes the Lv30 shops 熔炼铺 / 制革铺 / 纺织铺 / 料理铺 that the 工作台 does not.

    Args:
        caps (dict[int, int]): HomeBuilding id -> buildings the home level allows

    Returns:
        list[tuple[int, dict[int, int]]]: (bench HomeBuilding id, the part of `caps` crafted there), 工作台 first
    """
    out = []
    left = dict(caps)
    for bench in BENCHES:
        group = HomeBuilding.find(bench).production_group
        mine = {}
        for building_id, cap in list(left.items()):
            recipe = building_recipe(HomeBuilding.find(building_id))
            if recipe is not None and group in (recipe.group or (1,)):
                mine[building_id] = cap
                left.pop(building_id)
        out.append((bench, mine))
    return out


class HomeConstruct(ProductionPanel, HomeBuildingList):
    # Products the buildings to craft lack, (table, id) -> amount, made by HomeProduce (needs file "make")
    construct_make = {}
    # Total craftable material quantities reserved for buildings to construct
    construct_reserve = {}

    def construct_cards(self, caps):
        """
        Args:
            caps (dict[int, int]): HomeBuilding id -> buildings the home level allows

        Returns:
            dict[int, tuple[int, ClickButton]]: HomeBuilding id -> (buildings the homestead has, the card) of the
                cards in view that show their counter
        """
        candidates = [HomeBuilding.find(b) for b in caps]
        out = {}
        for result in OCR_PANEL_RECIPES.matched_ocr(self.device.image, HomeBuilding, candidates=candidates):
            building = result.matched_keyword
            x1, y1, x2, y2 = result.box
            column = min(CARD_COLUMNS, key=lambda c: abs(c - (x1 + x2) // 2))
            # "1/3" in white at the bottom right of the picture, just over the name (the cards are drawn askew);
            # a lost slash is read with the cap of the level
            box = (column + 8, y1 - 26, column + 55, y1 + 2)
            text = re.sub(r'[^0-9/]', '', Ocr(box, name='OCR_CARD_COUNT').ocr_single_line(self.device.image))
            owned, _, total = NeedCounter(box, needs=[caps[building.id]], name='OCR_CARD_COUNT').format_result(text)
            if total == caps[building.id]:
                out[building.id] = (owned, ClickButton((column - 40, y1 - 100, column + 40, y1 - 5),
                                                       name=f'CARD_{building.id}'))
        return out

    def construct_one(self, building, card, reserve, coin_reserve=None):
        """
        Returns:
            bool: If one was started

        Pages:
            in: page_home_produce of the 工作台, tab 生产
        """
        recipe = building_recipe(building)
        if recipe is None:
            return False
        for _ in self.loop(skip_first=False, timeout=6):
            if self.panel_selected(building.cn):
                break
            self.click_interval(card, interval=2)
        else:
            logger.warning(f'The card of {building.cn} did not open')
            return False
        # a building is made one at a time, its card has no quantity
        read = self.panel_card([m[2] for m in recipe.materials], quantity=False)
        if read is None:
            return False
        _, materials = read
        # the reserve keeps raw materials; a product (尘石砖 of 奇波展示台) is made for it by HomeProduce
        refs = material_refs(recipe.materials, materials)
        keep = [coin_reserve if coin_reserve is not None and ref == ('currency', 103)
                else reserve if ref is None or item_recipe(ref) is None else 0 for ref in refs]
        if any(owned - need < k for (owned, need), k in zip(materials, keep)):
            logger.info(f'{building.cn}: materials {materials} would go below the reserve {reserve}')
            for ref, (owned, need), k in zip(refs, materials, keep):
                short = need + k - owned
                if ref is None or short <= 0:
                    continue
                if k:
                    # gathered, see HomeUI.home_needs_save()
                    if self.home_needs is not None:
                        self.home_needs[ref] += short
                else:
                    self.construct_make[ref] = self.construct_make.get(ref, 0) + short
                    self.construct_reserve[ref] = self.construct_reserve.get(ref, 0) + need
            return False
        if not self.panel_idle_rows():
            logger.info('No free row in the 工作台')
            return False
        logger.info(f'Craft {building.cn}')
        started = self.panel_start() if coin_reserve is None else self.panel_start(retry=False)
        return None if not started and coin_reserve is not None else started

    def construct_at(self, bench, caps, reserve, targets=None, coin_reserve=None):
        """
        Craft at a bench (工作台 or 工作室, tab 生产) the buildings of `caps` it makes that the homestead lacks, one
        of each, in the order of CONSTRUCT_ORDER.

        Args:
            bench (HomeBuilding):
            caps (dict[int, int]): HomeBuilding id -> buildings the home level allows, of the ones the bench makes
            reserve (int): Raw materials kept

        Returns:
            tuple[list[int], int]: HomeBuilding ids crafted, seconds until the queue of the bench is done

        Pages:
            in: page_home_building
            out: page_home_building
        """
        tile = self.building_find(bench)
        if tile is None:
            return [], 0
        for _ in self.loop(skip_first=False, timeout=20):
            if self.ui_page_appear(page_home_produce):
                break
            self.click_interval(tile, interval=3)
        else:
            return [], 0
        self.panel_opened()
        self.panel_collect()
        self.panel_tab(bench.tabs.index('301'), len(bench.tabs))
        crafted = []
        cards = self.construct_cards(caps)
        logger.attr('Buildings', {HomeBuilding.find(b).cn: f'{cards[b][0]}/{caps[b]}' for b in cards})
        for building_id in (GUIDE_BUILD_COUNTS if targets is not None else CONSTRUCT_ORDER):
            if building_id not in caps:
                continue
            found = cards.get(building_id)
            if found is None and targets is not None:
                for forward in (True, False):
                    found = PANEL_RECIPES.insight(self, forward=forward, skip_first_screenshot=False,
                                                  find=lambda: self.construct_cards(caps).get(building_id))
                    if found is not None:
                        break
            if found is None:
                continue
            owned, card = found
            if owned >= (targets or caps)[building_id]:
                continue
            result = self.construct_one(HomeBuilding.find(building_id), card, reserve, coin_reserve=coin_reserve)
            if result is None:
                logger.warning(f'Guide building start unconfirmed: {HomeBuilding.find(building_id).cn}')
                self.construct_uncertain = True
                break
            if result:
                crafted.append(building_id)
                # the tab puts the cards still to build first: a craft moves the cards, read them again
                cards = self.construct_cards(caps)
            if not self.panel_idle_rows():
                break
        busy = self.panel_busy_seconds() if crafted else 0
        self.ui_goto(page_home_building)
        return crafted, busy

    def construct(self):
        """
        Craft the buildings the home level allows and the homestead lacks, one of each a run, in the order of
        CONSTRUCT_ORDER: at the 工作台, then at the 工作室 the ones only it makes (熔炼铺, 制革铺, 纺织铺, 料理铺, the
        buildings of the chains of the big orders). The buildings crafted before are placed first
        (PlaceMemory.waiting).

        Returns:
            int: Buildings crafted

        Pages:
            in: Any
            out: page_home_building
        """
        memory = PlaceMemory(self.config)
        if memory.waiting:
            logger.info(f'{memory.waiting} buildings crafted before wait to be placed')
            return 0
        level = self.home_level()
        if level is None:
            return 0
        guide = home_coin_guide(self.config)
        order = GUIDE_BUILD_COUNTS if guide else CONSTRUCT_ORDER
        caps = {b: level.cap(b) for b in order if level.cap(b)}
        targets = {b: min(cap, GUIDE_BUILD_COUNTS[b]) for b, cap in caps.items()} if guide else caps
        coin_reserve = self.config.HomeTotem.CoinReserve if guide else None
        logger.hr('Construct', level=1)
        self.building_list_open()
        # what the queue made earlier goes to the 快捷栏
        self.building_collect()
        self.construct_make = {}
        self.construct_reserve = {}
        self.construct_uncertain = False
        # the raw materials production keeps
        reserve = self.config.cross_get('HomeProduce', 'HomeProduce', 'MaterialReserve', default=100)
        crafted = []
        busy = 0
        layout = self.building_layout()
        for bench_id, group in construct_benches(caps):
            group = {b: cap for b, cap in group.items() if len(layout.slots_of(b)) < targets[b]}
            if not group:
                continue
            made, seconds = self.construct_at(HomeBuilding.find(bench_id), group, reserve,
                                              targets=targets if guide else None, coin_reserve=coin_reserve)
            crafted += made
            busy = max(busy, seconds)
            if self.construct_uncertain:
                break
        if crafted:
            # HomeBuild places them once the bench is done and they are in the 快捷栏
            memory.waiting, memory.crafted = len(crafted), crafted
            memory.ready = time.time() + busy
            memory.save()
        logger.attr('Crafted', [HomeBuilding.find(b).cn for b in crafted])
        return len(crafted)
