import re

from alasio.base.timer import getnow
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.home.hub.asset import HARVEST_CHECK, HARVEST_CLOSE, UPGRADE_CHECK
from assets.home.labour.asset import LABOUR_FILTER_CHECK
from module.base.button import ClickButton
from module.base.number import REGEX_AMOUNT, scale
from module.base.words import has_any_word
from module.ocr.ocr import Digit, DigitCounter, Ocr
from tasks.base.account import player_level_load
from tasks.base.ui import UI
from tasks.home.keywords import HomeLevel
from tasks.home.needs import needs_save

# A balance below this part of the last one is a misread, see coin_plausible(). From a small balance, below this many
# coins, a purchase may take that much
COIN_DROP = 0.1
COIN_DROP_FROM = 20000
COIN_DOUBT_HOURS = 24


class CoinOcr(Ocr):
    """
    闪亮的硬币 owned, as a lower bound. From 1,000,000 on the pages shorten it and drop the rest (live 12-22: 1123462 as
    1m; the shop bar showed 49.6万 before), Digit read that as 1 and nothing was bought any more.
    """

    def format_result(self, result):
        """
        Returns:
            int: Coins there are at least, 0 if not read
        """
        found = REGEX_AMOUNT.fullmatch(re.sub(r'[\s,，]', '', result))
        if found is None:
            return 0
        text, unit = found.groups()
        if not unit:
            return int(text) if text.isdecimal() else 0
        # one step of the shown digits less, in case it was rounded up; a unit is only shown from a whole one on
        step = scale(unit) // 10 ** len(text.partition('.')[2])
        coins = round(float(text) * scale(unit))
        return max(coins - step, scale(unit)) if coins >= scale(unit) else max(coins - step, 0)


def coin_plausible(last, since, coins, now):
    """
    Args:
        last (int): Coins noted before
        since (datetime | None): When
        coins (int): Read now
        now (datetime):

    Returns:
        bool: If the read may be noted. A fall to less than a tenth is no purchase of these tasks (806482 -> 1 on
            12-22); once the old value is a day old the new one is taken, the player spends coins too
    """
    if coins <= 0:
        return False
    if last < COIN_DROP_FROM or coins >= last * COIN_DROP or since is None:
        return True
    return (now - since).total_seconds() > COIN_DOUBT_HOURS * 3600


# Text of the dialog 上限已满, two lines:
# 部分元素微粒存储上限已满，是否仍要领取？ / 只能领取未达到存储上限的元素微粒
OCR_COLLECT_DIALOG = Ocr((380, 320, 900, 385), name='OCR_COLLECT_DIALOG')

# Satiety counter above the 奇波餐桌 button of the hub, "550/12400". It is centred, more digits widen it both ways
OCR_HUB_SATIETY = DigitCounter((816, 565, 922, 591), name='OCR_HUB_SATIETY')
# Chips at the top left of the hub while something is free: "未派驻:3" "未开垦:12" "未放养:3"
OCR_HUB_CHIPS = Ocr((20, 85, 230, 240), name='OCR_HUB_CHIPS')
HUB_CHIPS = {'未派驻': 'workers', '未开垦': 'plots', '未放养': 'pasture'}
# JP: 未派遣:13 seen live; the other two chips are read as the words the game would use (they show only while
# something is free, none was free to see)
HUB_CHIPS_JP = {'未派遣': 'workers', '未開墾': 'plots', '未開拓': 'plots', '未耕作': 'plots',
                '未放牧': 'pasture', '未放養': 'pasture', '未飼育': 'pasture'}
# The X of the filter popup of 劳作管理
LABOUR_FILTER_CLOSE = ClickButton((1222, 105, 1255, 138), name='LABOUR_FILTER_CLOSE')
# Level badge on top of the 收获物品 receipt
OCR_HOME_LEVEL = Digit((610, 72, 670, 118), name='OCR_HOME_LEVEL')
# 星识等级 required by the guide before using crops for the two gold recipes.
GUIDE_GOLD_LEVEL = 40
# Hours between two reads of the table a rate is measured over: shorter ones are noise, longer ones may hide a feed
SATIETY_RATE_HOURS = (1 / 6, 12)


def satiety_rate(previous, since, current, now, rate):
    """
    The satiety the kibo eat an hour, from two reads of the table without a feed between.

    Args:
        previous (int | None): The last read
        since (datetime | None): When it was read
        current (int): The read now
        now (datetime):
        rate (float): The rate measured before, 0 if none

    Returns:
        float: The rate, half the new measure and half the old one; a table read empty only tells the rate was at
            least that (12-22: 605 -> 495 in 8 min, ~825/h for 32 workers, the model said 200/h)
    """
    if previous is None or since is None or current >= previous:
        return rate
    hours = (now - since).total_seconds() / 3600
    if not SATIETY_RATE_HOURS[0] <= hours <= SATIETY_RATE_HOURS[1]:
        return rate
    measured = (previous - current) / hours
    if current <= 0:
        return max(rate, measured)
    return measured if rate <= 0 else (rate + measured) / 2


def home_arg(config, group, arg, default):
    """
    An arg of a group of the Home task, also for the tasks of its chores (HomeCook plans with the feeding of Home)

    Args:
        config (Config):
        group (str): e.g. 'HomeFeed'
        arg (str): e.g. 'TargetSatiety'
        default: If the arg can not be read
    """
    if getattr(config, 'task', None) == 'Home':
        return getattr(getattr(config, group, None), arg, default)
    return config.cross_get('Home', group, arg, default=default)


def home_hours(config):
    """
    Returns:
        int: Hours between two runs of the Home task (Home.RunInterval)
    """
    return home_arg(config, 'Home', 'RunInterval', 4)


def home_coin_guide(config):
    return home_arg(config, 'Home', 'CoinGuide', False)


def known_player_level(config, default=999):
    """
    Last known account 星识等级: of the menu as Grow, Planner or Trial read it last (player_level_save), else of the
    state files of Planner and KiboPlanner.
    Returns `default` when unknown so callers do not falsely hide unlocked goods.
    """
    if config is None or getattr(config, 'is_template_config', False):
        return default
    level = player_level_load(config)
    if level > 0:
        return level
    from tasks.planner.model import plan_load
    plan = plan_load(config)
    if plan is not None and plan.player_level > 0:
        return int(plan.player_level)
    from tasks.kibo_planner.model import kibo_plan_load
    kplan = kibo_plan_load(config)
    if kplan is not None and kplan.player_level > 0:
        return int(kplan.player_level)
    logger.info(f'星识等级 not known yet (Grow or Planner read it), taken as {default}')
    return default


class HomeUI(UI):
    # chips and table satiety of the hub read on this run, see home_state()
    hub_chips = {}
    hub_satiety = (0, 0)
    # A level up was closed and no receipt has shown the new level yet
    home_level_up = False
    # raw materials the chores of the run are short of, (table, id) -> amount, for Gather
    home_needs = None

    def on_page(self, page):
        """
        For the state loops of a chore: whether the screen is on `page`, handling
        the popups when it is not.

        Returns:
            bool: If on the page
        """
        if self.ui_page_appear(page):
            return True
        self.ui_additional()
        return False

    def handle_home_popup(self, interval=2):
        """
        The popups of the homestead: the 收获物品 receipt after collecting and the
        家园等级提升 popup that may follow it.

        Returns:
            bool: If clicked
        """
        if self.appear(HARVEST_CHECK) and self.appear_then_click(HARVEST_CLOSE, interval=interval):
            logger.info('Close harvest receipt')
            self.record_home_level()
            return True
        if self.appear_then_click(UPGRADE_CHECK, interval=interval):
            logger.info('Close homestead level up')
            self.home_level_up = True
            return True
        if self.handle_particle_cap(interval=interval):
            return True
        # the filter of 劳作管理 left open by an interrupted run covers the page and its return arrow
        if self.appear(LABOUR_FILTER_CHECK, interval=interval):
            logger.info('Close the labour filter')
            self.device.click(LABOUR_FILTER_CLOSE)
            return True
        return False

    def handle_particle_cap(self, interval=2):
        """
        The dialog 上限已满 after any collect (hub basket, 一键收取 of the building list) while an element
        particle is at its hold limit (issue #54).
        确认 collects everything else and leaves the particles at the limit in the basket; 取消 would collect
        nothing and meet the same dialog on every run.

        Returns:
            bool: If clicked
        """
        # the interval of POPUP_CONFIRM is taken only for this dialog, the chores confirm their own dialogs with it
        if not self.appear(POPUP_CONFIRM):
            return False
        text = ''.join(result.ocr_text for result in OCR_COLLECT_DIALOG.detect_and_ocr(self.device.image))
        if not has_any_word(text, '微粒', '上限'):
            return False
        if not self.appear(POPUP_CONFIRM, interval=interval):
            return False
        logger.warning('Some element particles are at their hold limit, collect the rest')
        self.device.click(POPUP_CONFIRM)
        return True

    def ui_additional(self):
        if self.handle_home_popup():
            return True
        return super().ui_additional()

    def get_hub_satiety(self):
        """
        Pages:
            in: page_home

        Returns:
            tuple[int, int]: (current, capacity), (0, 0) if unreadable
        """
        # the counter is still coming in with the page, one read of seven lost digits of the capacity: 2656/307 for
        # 2656/30700 (live 12-23 14:39: no food was cooked and none put on the table)
        level = self.home_level()
        least = level.table_food_max if level is not None else 1
        for _ in self.loop(timeout=3):
            current, _, total = OCR_HUB_SATIETY.ocr_single_line(self.device.image)
            if total >= least and current <= total:
                return current, total
        logger.warning('The satiety of the table is not read on the hub')
        return 0, 0

    def get_hub_chips(self):
        """
        Pages:
            in: page_home

        Returns:
            dict[str, int]: Free worker places, empty plots, free pasture places
                ('workers', 'plots', 'pasture'), 0 for a chip that does not show
        """
        out = dict.fromkeys(HUB_CHIPS.values(), 0)
        for result in OCR_HUB_CHIPS.detect_and_ocr(self.device.image):
            chips = {**HUB_CHIPS, **HUB_CHIPS_JP}
            res = re.search('(' + '|'.join(chips) + r')\D*(\d+)', result.ocr_text)
            if res:
                out[chips[res.group(1)]] = int(res.group(2))
        logger.attr('HubChips', out)
        return out

    def record_home_level(self):
        """
        The level badge of the 收获物品 receipt: the home level decides the plots, the workers and the table.

        Pages:
            in: the 收获物品 receipt
        """
        level = OCR_HOME_LEVEL.ocr_single_line(self.device.image)
        if 0 < level <= 100 and level != self.config.HomeLevel.Value:
            self.config.HomeLevel.set(level)
            self.home_level_up = False
            self.record_places()

    def home_level(self):
        """
        Returns:
            HomeLevel | None: The level last read on a receipt
        """
        return HomeLevel.find_or_none(f'HomeLevel_{self.config.HomeLevel.Value}')

    def home_state(self):
        """
        Read the chips of the hub, the free places the chores plan with, and record the use of the plots
        and the workers.

        Returns:
            dict[str, int]: See get_hub_chips()

        Pages:
            in: page_home
        """
        self.hub_chips = self.get_hub_chips()
        self.hub_satiety = self.get_hub_satiety()
        self.record_satiety(*self.hub_satiety)
        self.record_places()
        return self.hub_chips

    def record_places(self):
        """
        The use of the plots and the workers, from the chips of the hub and the home level. Not between a level up and
        the receipt that shows the new level: the chips count its places already (live 12-23: 90/92 for 92/94).
        """
        level = self.home_level()
        if level is None or not self.hub_chips or self.home_level_up:
            return
        self.config.HomePlots.set(max(level.plots - self.hub_chips['plots'], 0), level.plots)
        self.config.HomeWorkers.set(max(level.worker_max - self.hub_chips['workers'], 0), level.worker_max)

    def home_needs_save(self, source, make=None, reserve=None):
        """
        Write what the chores of this task are short of into the needs file (tasks/home/needs.py), Gather brings
        the raw materials of it; call Gather if anything is.

        Args:
            source (str): 'home' or 'orders'
            make (dict[tuple[str, int], int] | None): Products the forge/construct lack, for HomeProduce
            reserve (dict[tuple[str, int], int] | None): Total quantities reserved for forge/construct
        """
        if self.home_needs is None or self.config.is_template_config:
            return
        short = {key: amount for key, amount in self.home_needs.items() if amount > 0}
        needs_save(self.config, source, short, make=make, reserve=reserve)
        logger.attr('HomeNeeds', {f'{t}:{i}': n for (t, i), n in sorted(short.items())})
        if short:
            self.config.task_call('Gather', force_call=False)

    def bug_capture(self, name, image=None):
        """
        Keep the screen of something that went wrong, UID and nickname masked: log/bug/<name>_<time>.webp

        Args:
            name (str):
            image (np.ndarray): A screenshot of before, default the current one
        """
        import os
        import time
        from alasio.base.image.imfile import image_save
        from alasio.ext import env
        from module.base.private import privacy_mask
        folder = os.path.join(str(env.PROJECT_ROOT), 'log', 'bug')
        os.makedirs(folder, exist_ok=True)
        file = os.path.join(folder, f'{name}_{time.strftime("%Y%m%d_%H%M%S")}.webp')
        image_save(file, privacy_mask(self.device.image if image is None else image))
        logger.warning(f'Bug capture: {file}')

    def record_satiety(self, current, total):
        if total > 0 and current <= total:
            dashboard = self.config.HomeSatiety
            rate = satiety_rate(dashboard.Value, dashboard.Time, current, getnow(), self.satiety_rate())
            if rate != self.satiety_rate():
                logger.attr('SatietyRate', f'{rate:.0f}/h')
                self.satiety_rate_save(rate)
            dashboard.set(current, total)

    def satiety_rate(self):
        """
        Returns:
            float: Satiety the table loses an hour, measured between two reads of the hub (0 until measured)
        """
        if getattr(self.config, 'is_template_config', False):
            return 0.
        from module.config.config_file import ConfigFile
        file = ConfigFile(self.config, 'satiety')
        return float(file.load().get('rate', 0.)) if file.exists() else 0.

    def satiety_rate_save(self, rate):
        if getattr(self.config, 'is_template_config', False):
            return
        from module.config.config_file import ConfigFile
        ConfigFile(self.config, 'satiety').save({'rate': round(rate, 1)})
