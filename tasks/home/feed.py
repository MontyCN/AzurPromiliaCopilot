import math
import re
from functools import cache

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.home.food.asset import FOOD_STAR
from module.base.button import ClickButton
from module.ocr.ocr import Digit, DigitCounter, Ocr
from tasks.base.page import page_home, page_home_food
from tasks.home.base import home_arg, home_coin_guide, home_hours
from tasks.home.keywords import HomeCooking, HomeFood
from tasks.home.strip import HomeStrip, icon_family
from tasks.item.keywords import Item

# "饱腹值 25/12400" at the top of the food table
OCR_FOOD_SATIETY = DigitCounter((585, 149, 696, 176), name='OCR_FOOD_SATIETY')
# Inventory of the food table
FOOD_STRIP = (95, 550, 1110, 680)
# y range of the stars under a food icon
FOOD_STAR_BAND = (636, 650)
# Label "饱腹值+25" on top of a stack, x relative to the middle of the cell
FOOD_LABEL = (-44, 565, 44, 585)
REGEX_LABEL = re.compile(r'\+(\d+)')
# Count of the last whole slot of the strip at its start, the 8th
OCR_FOOD_LAST = Digit((945, 650, 1025, 671), name='OCR_FOOD_LAST')


@cache
def food_options():
    """
    Returns:
        list[HomeFood]: Every food with an icon, the choices of HomeFeed.Foods
    """
    out = []
    for food in HomeFood.all():
        item = Item.find_or_none(food.id)
        if item is not None and item.icon_file:
            out.append(food)
    return out


@cache
def food_icons():
    """
    Returns:
        dict[str, ItemIcon]: One icon per kind of food, game icon path -> ItemIcon
    """
    return icon_family(Item.find(food.id) for food in food_options())


@cache
def food_stars():
    """
    Returns:
        dict[int, int]: Food id -> stars, the quality of the cooking pot (普通 1 to 臻品 5).
            Foods that are not cooked have no stars.
    """
    return {item: quality for recipe in HomeCooking.all() for quality, _, item in recipe.variants}


# A working kibo spends 1 satiety every 576 s on gathering/ranch/hatchery jobs (HomeLaborJob = 6.25/h)
KIBO_SATIETY_PER_HOUR = 6.25
FEED_MARGIN = 1.5
# Extra satiety buffer so a mid/high production batch does not empty the table and trigger the -40% fatigue penalty
PRODUCTION_SATIETY_BUFFER = 600
# 野果鉴别 can raise common wild fruit from +1 to +2. The inventory label is the live value.
GUIDE_WILD_FRUITS = frozenset({306000, 306001, 306002, 306003, 306004, 306006, 306012})
# Buff of 高能量饮食法: the satiety of the table food +10%, the labels of the inventory show the raised value
# (live 2026-12-20: 普通小份波波饼 +55 for 50 in the data, every stack was unknown and the table ran empty)
SATIETY_BUFF = 1047


@cache
def satiety_boosts():
    """
    Returns:
        tuple[int, ...]: Raises of the food satiety a label may show, in ‱: none, and each technology that raises it
    """
    from tasks.home.keywords import HomeTechnology
    out = {0}
    for tech in HomeTechnology.all():
        if SATIETY_BUFF in tech.buffs and str(tech.buff_params).isdigit():
            out.add(int(tech.buff_params))
    return tuple(sorted(out))


def satiety_fits(food_satiety, label):
    """
    Args:
        food_satiety (int): HomeFood.pet_satiety
        label (int): The satiety on the label of a stack

    Returns:
        bool: If the label is the food's satiety, raised or not by a technology (rounded either way)
    """
    if food_satiety <= 0 or label <= 0:
        return False
    for boost in satiety_boosts():
        raised = food_satiety * (10000 + boost) / 10000
        if math.floor(raised) <= label <= math.ceil(raised):
            return True
    return False


class HomeFeed(HomeStrip):
    def feed_allowed_foods(self):
        """
        Returns:
            list[HomeFood]: Foods the user allows, in the order they are used
        """
        options = food_options()
        foods = [HomeFood.find(name) for name in home_arg(self.config, 'HomeFeed', 'Foods', ())]
        return [food for food in foods if food in options]

    def get_food_satiety(self):
        """
        Returns:
            tuple[int, int]: (current, capacity)
        """
        current, _, total = OCR_FOOD_SATIETY.ocr_single_line(self.device.image)
        return current, total

    def get_stack_satiety(self, button):
        """
        Args:
            button (ClickButton): Icon of a stack

        Returns:
            int: Satiety of one food of the stack, from its label "饱腹值+25", 0 if unreadable
        """
        ocr = Ocr(self.stack_area(button, FOOD_LABEL), name='OCR_FOOD_LABEL')
        # "饱腹值+25+", the label has a + ornament on its ends
        result = REGEX_LABEL.search(ocr.ocr_single_line(self.device.image))
        return int(result.group(1)) if result else 0

    def food_stacks(self, icon):
        """
        The stacks of one kind of food on the table inventory and which food each is.
        The kind is in the icon, the quality in the satiety label and in the stars under the icon.

        Args:
            icon (ItemIcon): An icon of food_icons()

        Returns:
            list[tuple[ClickButton, HomeFood]]: From left to right, stacks that cannot be told apart are left out
        """
        kind = [food for food in food_options() if Item.find(food.id).icon == icon.item.icon]
        stacks = []
        guide = home_coin_guide(self.config)
        for button in self.strip_stacks(icon, list(food_icons().values()), FOOD_STRIP):
            satiety = self.get_stack_satiety(button)
            foods = [food for food in kind if satiety_fits(food.pet_satiety, satiety)]
            if guide and satiety == 2:
                foods += [food for food in kind if food.id in GUIDE_WILD_FRUITS and food not in foods]
            elif guide:
                foods = [food for food in foods if food.id not in GUIDE_WILD_FRUITS]
            if len(foods) > 1:
                # several qualities give the same satiety, e.g. +100
                stars = self.strip_stars(FOOD_STAR, button, FOOD_STAR_BAND)
                foods = [food for food in foods if food_stars().get(food.id, 0) == stars]
            if len(foods) == 1:
                stacks.append((button, foods[0]))
            else:
                logger.warning(f'Unknown stack of {icon.item.cn} at {button.area}, satiety +{satiety}')
        return stacks

    def food_stack(self, food):
        """
        Args:
            food (HomeFood):

        Returns:
            ClickButton | None: The stack of the food in the view of the table inventory
        """
        icon = food_icons()[Item.find(food.id).icon]
        for button, found in self.food_stacks(icon):
            if found == food:
                return button
        return None

    def find_food(self, foods):
        """
        Single-pass priority scan across `FOOD_STRIP`: checks all allowed `foods` on each strip view
        so an inventory without the top-ranked foods scans the strip once instead of rewinding `len(foods)` times.

        Args:
            foods (list[HomeFood]): Allowed foods, in the order they are used

        Returns:
            tuple[HomeFood, ClickButton] | None: The highest-priority allowed food present on the table inventory
                and its stack, dragged into view

        Pages:
            in: page_home_food
        """
        foods = list(foods)
        if not foods:
            return None
        if self.strip_scrolled:
            self.strip_rewind(FOOD_STRIP)

        def _best_visible(limit):
            for idx in range(limit):
                food = foods[idx]
                btn = self.food_stack(food)
                if btn is not None:
                    return idx, food, btn
            return None

        cur_view = 0
        best = None
        hit = _best_visible(len(foods))
        if hit is not None:
            if hit[0] == 0:
                return hit[1], hit[2]
            best = (*hit, 0)
        if not OCR_FOOD_LAST.ocr_single_line(self.device.image):
            return (best[1], best[2]) if best is not None else None

        for step in range(1, 11):
            if not self.strip_drag(FOOD_STRIP, forward=True):
                break
            self.strip_scrolled = True
            cur_view = step
            limit = best[0] if best is not None else len(foods)
            hit = _best_visible(limit)
            if hit is not None:
                if hit[0] == 0:
                    return hit[1], hit[2]
                best = (*hit, cur_view)

        if best is None:
            return None
        best_food, best_btn, best_view = best[1], best[2], best[3]
        if best_view == cur_view:
            return best_food, best_btn
        self.strip_rewind(FOOD_STRIP)
        for _ in range(best_view):
            if not self.strip_drag(FOOD_STRIP, forward=True):
                break
            self.strip_scrolled = True
        btn = self.food_stack(best_food)
        return (best_food, btn) if btn is not None else None

    def feed_table(self, target, foods):
        """
        Put whole food stacks on the table until satiety reaches the target.
        One click on a stack puts all of it.

        Pages:
            in: page_home_food
            out: page_home_food
        """
        fed = 0
        satiety = None
        wait = Timer(5, count=10)
        for _ in self.loop(skip_first=False):
            if not self.on_page(page_home_food):
                continue
            current, total = self.get_food_satiety()
            if total <= 0:
                # counter still fading in
                continue
            if satiety is not None and current == satiety and not wait.reached():
                # the last stack is still flying to the table
                continue
            if current >= target:
                logger.info(f'Satiety {current} reached target {target}')
                break
            found = self.find_food(foods)
            if found is None:
                logger.info('No allowed food left')
                break
            food, button = found
            logger.info(f'Satiety {current}/{total} < {target}, feed {food.cn}')
            self.device.click(button)
            fed += 1
            satiety = current
            wait.reset()
        self.record_satiety(current, total)
        self.hub_satiety = current, total
        return fed

    def feed_workers(self):
        level = self.home_level()
        return level.worker_max - self.hub_chips.get('workers', 0) if level is not None else 0

    def feed_rate(self):
        """
        The kibo working the production rows eat per piece made, far more than the jobs of the model: the rate measured
        between two reads of the hub counts.

        Returns:
            float: Satiety the working kibo eat an hour
        """
        return max(self.feed_workers() * KIBO_SATIETY_PER_HOUR, self.satiety_rate())

    def feed_target(self):
        """
        Satiety the table should hold: what the working kibo eat until the next run, with a margin, and at least
        HomeFeed.TargetSatiety. A kibo eats by itself at the table when hungry, an empty table stops the work.

        Returns:
            int:
        """
        workers = self.feed_workers()
        # until the next feed of the Home task; HomeCook reads it too
        rate = self.feed_rate()
        need = int(rate * home_hours(self.config) * FEED_MARGIN)
        if workers > 0 and not home_coin_guide(self.config):
            need += PRODUCTION_SATIETY_BUFFER
        target = max(home_arg(self.config, 'HomeFeed', 'TargetSatiety', 1000), need)
        logger.attr('FeedTarget', f'{target} ({workers} workers, {rate:.0f}/h)')
        return target

    def table_low(self):
        """
        Returns:
            bool: If the table holds less than the feed target, as the hub or the food page read it last. True if it
                is not read: feed() looks at the table itself
        """
        current, total = self.hub_satiety
        return total <= 0 or current < min(self.feed_target(), total)

    def table_hours(self):
        """
        Returns:
            float | None: Hours until the table is empty, None if it is not read or nobody eats
        """
        current, total = self.hub_satiety
        rate = self.feed_rate()
        return current / rate if total > 0 and rate > 0 else None

    def feed(self):
        """
        Pages:
            in: Any
            out: page_home or page_home_food
        """
        logger.hr('Home feed', level=1)
        foods = self.feed_allowed_foods()
        if not foods:
            logger.info('No food allowed, skip feeding')
            return 0
        target = self.feed_target()
        self.ui_ensure(page_home)
        current, total = self.hub_satiety = self.get_hub_satiety()
        self.record_satiety(current, total)
        if total > 0:
            target = min(target, total)
            if current >= target:
                logger.info(f'Satiety {current}/{total} already reached target {target}')
                return 0
        self.ui_goto(page_home_food)
        self.strip_scrolled = False
        # the inventory slides in with the page
        self.wait_until_stable(ClickButton(FOOD_STRIP, name='FOOD_STRIP'))
        return self.feed_table(target, foods)
