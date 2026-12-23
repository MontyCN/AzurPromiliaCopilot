"""
锻造铺, the forge of the homestead: the weekly battle pass task 在家园中打造5件装备 (5 pieces of equipment a week).

The panel (装备制作) lists the recipes of the equipment sets on the left, unlocked by clearing the 武备获取 dungeon of
the set (烈炎之佑 I here); the first one is selected when it opens, on the difficulty used last (I to IV), the chore
selects I. A piece takes 1 minute, one per row of the
4-row queue. Materials of 烈炎之佑 I: 黄玉 x3, 月麻布 x5, 青铜锭 x10, 火元素微粒 x50 (HomeForging 5).

The chore forges what the week still needs from what is in stock. What the stock misses goes to the production
plan (青铜锭 at the 熔炉, 月麻布 at the 纺车 from the 月麻 of the farm), so the next runs make it. Without a kibo
stationed (the only 锻造 kibo here is on the ranch, which is never taken) the pieces are of the lowest quality,
which is enough for the task.
"""
import math

from alasio.logger import logger

from assets.home.cook.asset import COOK_FINISHED
from assets.home.produce.asset import FORGE_CHECK, FORGE_IDLE, FORGE_START
from module.base.button import ClickButton
from module.ocr.keyword import names_of, normalize
from module.ocr.ocr import Ocr
from tasks.base.page import page_home_building
from tasks.home.building import HomeBuildingList
from tasks.home.keywords import HomeBuilding, HomeForging
from tasks.home.ocr import NeedCounter
from tasks.home.produce import item_recipe

FORGE_BUILDING = 2024
OCR_FORGE_NAME = Ocr((640, 90, 900, 122), name='OCR_FORGE_NAME')
# The queue on the left, and the materials of the selected recipe at the bottom: icons 80 px apart, counters under
FORGE_QUEUE = (40, 430, 250, 710)
FORGE_MATERIAL_X = (680, 760, 840, 920)
FORGE_MATERIAL_Y = (540, 566)
FORGE_ROWS = 4
# The difficulty pills I II III IV above the drops; the panel opens on the last one used (IV, live 2026-12-21), the
# chore forges the lowest one
FORGE_TIERS = tuple(ClickButton((x - 25, 190, x + 25, 225), name=f'FORGE_TIER_{i + 1}')
                    for i, x in enumerate((687, 751, 815, 878)))
# 节材之赐 takes 10% off the forging materials (1094/22 for 24 黄玉 of 苍雷之卫 IV, 1159/4 for 5 精鞣皮革)
FORGE_SAVING = 0.9


def forge_needs(recipe):
    """
    Returns:
        list[int]: What one piece takes of each material of the card, in its order (the first choice of a slot)
    """
    return [m[2] for m in recipe.materials] + [c[0][2] for c in recipe.choices]


def need_values(need):
    """
    Returns:
        set[int]: The amounts the card may show for a material of the data, with 节材之赐 learnt or not
    """
    saved = need * FORGE_SAVING
    return {need, math.floor(saved), math.ceil(saved)} - {0}


class HomeForge(HomeBuildingList):
    # materials the forging of the week misses, (table, id) -> amount, for the production plan
    forge_short = None
    # total materials required for the remaining weekly forge target, protected from lower-priority card crafting
    forge_reserve = None

    def forge_recipe(self):
        """
        Returns:
            HomeForging | None: The recipe of the panel, the lowest tier of its set (selected when it opens)
        """
        name = normalize(OCR_FORGE_NAME.ocr_single_line(self.device.image))
        recipes = [f for f in HomeForging.instances.values() if name in names_of(f.cn)]
        return min(recipes, key=lambda f: f.difficulty) if recipes else None

    def forge_materials(self, recipe):
        """
        Returns:
            list[tuple[int, int]]: (owned, needed) of each material of the card, in its order
        """
        needs = sorted({value for need in forge_needs(recipe) for value in need_values(need)})
        out = []
        for x in FORGE_MATERIAL_X[:len(needs)]:
            box = (x - 40, FORGE_MATERIAL_Y[0], x + 40, FORGE_MATERIAL_Y[1])
            counter = NeedCounter(box, needs=needs, name='OCR_FORGE_MATERIAL')
            owned, _, need = counter.ocr_single_line(self.device.image)
            if not need:
                # the grey 1万 of the particles comes back as 访 from the cut-out ink (live 2026-12-21), the plain read
                # of the box keeps it
                text = Ocr(box, name='OCR_FORGE_MATERIAL_PLAIN').ocr_single_line(self.device.image)
                owned, _, need = counter.format_result(text)
            out.append((owned, need))
        return out

    def forge_select_tier(self, recipe):
        """
        Select the difficulty of the recipe, the counters of the card turn to its materials.

        Returns:
            list[tuple[int, int]] | None: forge_materials() of the recipe, None if the card never showed them

        Pages:
            in: page_home_forge
        """
        tier = FORGE_TIERS[recipe.difficulty - 1]
        for _ in self.loop(skip_first=False, timeout=6):
            materials = self.forge_materials(recipe)
            if all(need in need_values(want) for (_, need), want in zip(materials, forge_needs(recipe))):
                return materials
            self.click_interval(tier, interval=2)
        logger.warning(f'The card does not show the materials of {recipe.cn} {recipe.difficulty}')
        return None

    def forge_idle_rows(self):
        return len(self.match_multi(FORGE_IDLE, search=FORGE_QUEUE))

    def forge_collect(self):
        """
        Take the finished pieces of the queue.

        Pages:
            in: page_home_forge
            out: page_home_forge
        """
        for _ in self.loop(skip_first=False, timeout=10):
            if self.handle_reward():
                continue
            if not self.appear(FORGE_CHECK):
                continue
            rows = self.match_multi(COOK_FINISHED, search=FORGE_QUEUE)
            if not rows:
                break
            self.click_interval(rows[0], interval=2)

    def forge_open(self):
        """
        Returns:
            bool: If the panel of the 锻造铺 is open

        Pages:
            in: Any
            out: page_home_forge, or page_home_building without a 锻造铺
        """
        self.building_list_open()
        tile = self.building_find(HomeBuilding.find(FORGE_BUILDING))
        if tile is None:
            # placed by HomeBuild once crafted
            return False
        for _ in self.loop(skip_first=False, timeout=20):
            if self.appear(FORGE_CHECK):
                break
            if self.ui_page_appear(page_home_building):
                self.click_interval(tile, interval=3)
                continue
            self.ui_additional()
        self.wait_until_stable(ClickButton(FORGE_QUEUE, name='FORGE_QUEUE'))
        return True

    def forge(self):
        """
        Forge what the week still needs from the materials in stock, note what is short for the production plan.

        Returns:
            int: Pieces started

        Pages:
            in: Any
            out: page_home_building
        """
        conf = self.config.HomeForge
        record = self.config.HomeForgedWeek
        record.update()
        left = conf.WeeklyTarget - record.Value
        self.forge_short = {}
        self.forge_reserve = {}
        if left <= 0:
            logger.info(f'Forged {record.Value} this week, target {conf.WeeklyTarget} reached')
            return 0
        logger.hr('Home forge', level=1)
        if not self.forge_open():
            logger.info('No 锻造铺 in the homestead')
            return 0
        self.forge_collect()
        recipe = self.forge_recipe()
        if recipe is None:
            logger.warning('Forging recipe unreadable')
            self.ui_goto(page_home_building)
            return 0
        materials = self.forge_select_tier(recipe)
        if materials is None:
            self.ui_goto(page_home_building)
            return 0
        idle = self.forge_idle_rows()
        refs = [tuple(m[:2]) for m in recipe.materials] + [tuple(c[0][:2]) for c in recipe.choices]
        can = min((owned // need for owned, need in materials), default=0)
        logger.attr('Forge', f'{recipe.cn} {materials}, {idle} rows idle, {left} to forge this week')
        started = 0
        for _ in range(min(left, can, idle)):
            before = self.forge_idle_rows()
            self.device.click(FORGE_START)
            for _ in self.loop(skip_first=False, timeout=5):
                if self.forge_idle_rows() < before:
                    started += 1
                    break
            else:
                logger.warning('The forge did not start')
                break
        if started:
            record.set(record.Value + started)
        # what the rest of the week needs and the stock lacks
        rest = left - started
        for ref, (owned, need) in zip(refs, materials):
            total = need * rest
            if total > 0:
                self.forge_reserve[ref] = total
            short = total - max(owned - need * started, 0)
            if short > 0:
                self.forge_short[ref] = short
                # raw materials (黄玉, element particles) are gathered, products made by the production plan
                if self.home_needs is not None and item_recipe(ref) is None:
                    self.home_needs[ref] += short
        logger.attr('ForgeStarted', started)
        logger.attr('ForgeShort', {f'{t}:{i}': n for (t, i), n in self.forge_short.items()})
        self.ui_goto(page_home_building)
        return started
