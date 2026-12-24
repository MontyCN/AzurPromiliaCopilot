"""
Seeds from 栗栗花小铺, the seed shop of the homestead, for 闪亮的硬币 (currency 103).

The coordinator's rules (2026-12-03): only seeds the farm plan needs for the next runs, within the daily limits
of the shop, never below HomeFarm.CoinReserve, at most HomeFarm.DailySpend a day; the price shown must be
闪亮的硬币 and the goods the intended seed, else nothing is bought.

The shop is an NPC in the homestead scene (plane 701001), not a page of the hub: the trip to her is the World
part of this chore.
"""
import math
import time
from sqlite3 import Error as SQLiteError

import msgspec
from alasio.base.timer import Timer
from alasio.ext.file.filelock import FilelockTimeout, SQLiteFileLock
from alasio.logger import logger

from assets.base.page.asset import MENU_CLOSE
from assets.home.scene.asset import SEED_SHOP_CHECK, SHOP_BUY, SHOP_COIN, TALK_SHOP_ROW
from module.base.button import ClickButton, get_button
from module.base.lang import game_lang
from module.base.number import REGEX_AMOUNT, scale
from module.base.words import variants
from module.config.config_file import ConfigFile
from module.ocr.keyword import names_of, normalize
from module.ocr.ocr import Digit, Ocr
from module.ui.draggable_list import DragList
from tasks.home.keywords import HomeSeed, HomeShopGoods
from tasks.home.scene import HomeScene
from tasks.map.resource.const import CAMERA_FOCAL
from tasks.shop.ui import PriceBarOcr, parse_limit


class SeedBalanceOcr(PriceBarOcr):
    def format_result(self, result):
        """Return a lower bound on the balance and whether the display is exact."""
        match = REGEX_AMOUNT.fullmatch(result.replace(',', '').strip())
        if not match:
            return 0, False
        text, unit = match.groups()
        if not unit:
            return (int(text), True) if text.isdecimal() else (0, False)
        # Leave one unit of the displayed precision in reserve in case the UI rounded up. A whole number drops
        # its ".0" (live 12-21: 1m for 1.0xm), the precision is still the first decimal: 1m is 900000 at least, not 0.
        coins = super().format_result(result)
        precision = max(1, scale(unit) // 10 ** max(len(text.partition('.')[2]), 1))
        return max(0, coins - precision), False

# The talk menu of 栗栗花: 家园扩建, 栗栗花小铺, 栗栗花
OCR_TALK = Ocr((735, 295, 1030, 440), name='OCR_TALK')
TALK_SHOP = '栗栗花小铺'
# The plate over her head, 栗栗花小铺 with 栗栗花 under it: at y 308 to 470 on the seven frames of failed openings.
# The camera stands SHOP_CAMERA metres behind the character, who is in the middle of the screen, and sees SHOP_FOCAL
# pixels a metre at a metre; a plate as far away as the character is SHOP_PLATE_WIDTH wide.
OCR_SHOP_PLATE = Ocr((0, 240, 1280, 560), name='OCR_SHOP_PLATE')
SHOP_CAMERA, SHOP_FOCAL, SHOP_PLATE_WIDTH = 3.5, CAMERA_FOCAL, 120
# A plate this close to the edge of the screen is cut
SHOP_PLATE_CUT = 8
# Steps towards her until her row shows, and what a second of walking makes
SHOP_STEPS = 5
WALK_SPEED = 1.6
# The shop page: 闪亮的硬币 owned, the grid of packs (3 columns), the panel of the selected pack
OCR_SHOP_COINS = Digit((1090, 25, 1185, 52), name='OCR_SHOP_COINS')
OCR_SHOP_BALANCE = SeedBalanceOcr(OCR_SHOP_COINS.area, name='OCR_SEED_SHOP_BALANCE')
SHOP_GRID = (75, 180, 515, 610)
OCR_SHOP_GRID = Ocr(SHOP_GRID, name='OCR_SHOP_GRID')
OCR_PACK_NAME = Ocr((800, 436, 960, 462), name='OCR_PACK_NAME')
OCR_PACK_QUANTITY = Digit((990, 572, 1055, 597), name='OCR_PACK_QUANTITY')
# With the coin before it, which is cut off by its colour: the line does not stand still, on 12-24 it began 3 px further
# left than before and a box from 712 on cut the first figure (800 read as 300, 1600 as 600)
OCR_PACK_COST = PriceBarOcr((682, 646, 790, 672), name='OCR_PACK_COST')
# Looks at the panel of the right pack and count, but another cost, after which the price on its card decides
PACK_COST_LOOKS = 4
# and the seconds since the first of them: on a fast host four looks pass while the cost still counts up
PACK_COST_SECONDS = 2
# Visits a day that may fail to read or find the same pack, no other trip is made for it that day
SEED_TRIES = 2
PACK_PLUS = ClickButton((1115, 568, 1158, 600), name='PACK_PLUS')
# As many as are left to buy today, or as the coins pay
PACK_MAX = ClickButton((1178, 568, 1220, 600), name='PACK_MAX')
# Taps on + or - in a row before the count is read again
PACK_TAPS = 10
# From a card to the next one of its row, from a row to the next one (seed_shop.webp: titles at x 144, 294, 443 and
# y 190, 376, 562), and the end of the first column
SHOP_PITCH = (150, 186)
SHOP_FIRST_COLUMN = 219
# the interval of the taps on a card while the panel does not show its pack
SHOP_GRID_TIMER = ClickButton(SHOP_GRID, name='SHOP_GRID')
# The grid dragged by about two rows of packs, from the gap between the second and the third column: a drag that
# starts on a card does not always move it (live 2026-12-03)
SHOP_LIST = DragList('SHOP_LIST', SHOP_GRID, drag_vector=(0.6, 0.7), drag_area=(358, 240, 372, 560))
# - of the panel; "本日限购: 5", what is left to buy today
PACK_MINUS = ClickButton((888, 568, 930, 600), name='PACK_MINUS')
# (the JP badge 本日の購入制限：N is wider, it starts at x=1115)
OCR_PACK_LIMIT = Digit((1100, 435, 1245, 461), name='OCR_PACK_LIMIT')
OCR_PACK_LIMIT_TEXT = Ocr((1100, 435, 1245, 461), name='OCR_PACK_LIMIT')

SEED_SHOP = 200001
SHOP_CURRENCY = ('currency', 103)
# 栗栗花小铺 on the map of the homestead (world_markers 701301)
SEED_SHOP_PLANE = 701001
SEED_SHOP_POSITION = (-69.33, -2.98)
SEED_PURCHASE_TIMEOUT = 10


class SeedPurchase(msgspec.Struct):
    goods: int
    left: int
    packs: int
    cost: int
    started: float
    day: str = ''
    held_on: str = ''


class SeedShopRecord(msgspec.Struct):
    day: str
    spent: int
    pending: SeedPurchase | None = None
    exhausted: list[int] = msgspec.field(default_factory=list)
    holds: list[SeedPurchase] = msgspec.field(default_factory=list)
    # Goods id of a pack that could not be read or found, once for each visit
    failed: list[int] = msgspec.field(default_factory=list)

    @property
    def held_cost(self):
        return sum(order.cost for order in self.holds)

    @property
    def budget_used(self):
        return self.spent + self.held_cost

    @property
    def given_up(self):
        return {goods for goods in self.failed if self.failed.count(goods) >= SEED_TRIES}


def shop_plate(results):
    """
    Where 栗栗花 stands, by the plate over her head.

    Args:
        results (list[BoxedResult]): OCR_SHOP_PLATE.detect_and_ocr()

    Returns:
        tuple[float, float] | None: (degrees clockwise from the view of the camera, metres from the character), None
            if her plate is not in sight
    """
    found = None
    for result in results:
        text = normalize(result.ocr_text)
        x1, _, x2, _ = result.box
        for name in map(normalize, variants(TALK_SHOP)):
            if name in text:
                part = 1.
            elif x1 <= SHOP_PLATE_CUT and len(text) > 1 and name.endswith(text):
                # the edge of the screen cuts it: the rest gives its size
                part = len(text) / len(name)
            elif x2 >= 1280 - SHOP_PLATE_CUT and len(text) > 1 and name.startswith(text):
                part = len(text) / len(name)
            else:
                continue
            width = (x2 - x1) / part
            middle = x2 - width / 2 if x1 <= SHOP_PLATE_CUT else x1 + width / 2
            if found is None or part > found[0]:
                found = (part, middle, width)
    if found is None:
        return None
    _, middle, width = found
    depth = SHOP_CAMERA * SHOP_PLATE_WIDTH / max(width, 1)
    side = (middle - 640) * depth / SHOP_FOCAL
    ahead = depth - SHOP_CAMERA
    return math.degrees(math.atan2(side, ahead)), math.hypot(side, ahead)


def pack_named(text, goods):
    """
    Args:
        text (str): The name of a pack as the shop shows it, normalised
        goods (HomeShopGoods):

    Returns:
        bool: If it is this pack, in the language of the game. A JP name is cut with … when long.
    """
    names = names_of(goods.cn)
    if text in names:
        return True
    if game_lang() != 'jp' or len(text) < 6:
        return False
    # cut with … in a card, or one glyph misread (…10個 as …101)
    # (the last glyph only: 金麦の種10個 is not 金麦の種1個)
    return any(name.startswith(text) or (len(text) == len(name) and text[:-1] == name[:-1])
               for name in names[1:])


def card_named(text, goods):
    """
    Args:
        text (str): The title of a card as read, long ones end with ...
        goods (HomeShopGoods):

    Returns:
        bool: If it is the card of this pack
    """
    raw = text.strip()
    names = names_of(goods.cn)
    text = normalize(raw.rstrip('.…'))
    # Only allow prefix matching when the title is genuinely ellipsized ('丰盈玉米种子*1...');
    # exact match otherwise so '金麦种子' (1x) never false-matches '金麦种子*10' (10x).
    if raw.endswith(('.', '…')):
        return len(text) >= 3 and any(name.startswith(text) for name in names)
    return text in names


def card_button(goods, spot):
    """
    Args:
        goods (HomeShopGoods):
        spot (tuple[int, int]): Middle and top of the title of its card

    Returns:
        ClickButton | None: The picture under the title. None for a card that is not whole in the grid: a tap on one
            cut by the bottom misses it (seen live)
    """
    x, y = spot
    if y < SHOP_GRID[1] or y + 110 > SHOP_GRID[3]:
        return None
    return ClickButton((x - 45, y + 30, x + 45, y + 110), name=f'PACK_{goods.id}')


def card_price_area(card):
    """
    Args:
        card (ClickButton): See card_button()

    Returns:
        tuple[int, int, int, int]: The price at the bottom of the card, for one pack, with the coin before it
    """
    x1, y1, x2, _ = card.area
    middle = (x1 + x2) // 2
    return middle - 50, y1 + 114, middle + 50, y1 + 142


def spot_before(spot):
    """
    Returns:
        tuple[int, int]: The place of the card before this one: where it goes when one before it is sold out, that one
            goes to the end of the grid
    """
    x, y = spot
    if x > SHOP_FIRST_COLUMN:
        return x - SHOP_PITCH[0], y
    return x + 2 * SHOP_PITCH[0], y - SHOP_PITCH[1]


def seed_packs(level=999):
    """
    Returns:
        dict[int, HomeShopGoods]: Seed item id -> the daily pack of the shop the player level unlocks
    """
    out = {}
    for goods in HomeShopGoods.instances.values():
        if goods.shop != SEED_SHOP or tuple(goods.cost[:2]) != SHOP_CURRENCY:
            continue
        if goods.refresh[:1] != (4,) or goods.item[2] <= 1 or goods.player_level > level:
            continue
        out[goods.item[1]] = goods
    return out


def daily_pack_cost(level=999):
    """
    Returns:
        int: Coins all the daily seed packs the player level unlocks cost, every pack bought to its limit
            (8300 with every pack unlocked)
    """
    return sum(goods.cost[2] * goods.limit for goods in seed_packs(level).values())


def plan_seed_purchase(wanted, coins, spent, reserve, cap, level=999, bought=None):
    """
    Packs to buy for the seeds the farm plan misses.

    Args:
        wanted (list[tuple[HomeSeed, int]]): Seeds the plan would plant beyond the stock, most needed first
        coins (int): 闪亮的硬币 owned
        spent (int): Coins spent on seeds today
        reserve (int): Coins never spent
        cap (int): Coins spent on seeds a day at most
        level (int): Player level, packs unlock with it
        bought (dict[int, int]): Goods id -> packs bought today, the shop shows what is left

    Returns:
        list[tuple[HomeShopGoods, int]]: (goods, packs)
    """
    bought = bought or {}
    budget = min(coins - reserve, cap - spent)
    packs = seed_packs(level)
    out = []
    for seed, amount in wanted:
        goods = packs.get(seed.seed_item)
        if goods is None or amount <= 0 or budget <= 0:
            continue
        price = goods.cost[2]
        count = min(math.ceil(amount / goods.item[2]), goods.limit - bought.get(goods.id, 0), budget // price)
        if count > 0:
            out.append((goods, count))
            budget -= count * price
    return out


def shop_seed(goods):
    """
    Returns:
        HomeSeed | None: The seed of a pack, the plain star the shop sells
    """
    return next((s for s in HomeSeed.all() if s.seed_item == goods.item[1]), None)


def seeds_wanted(plan_with_shop, stock, reserve):
    """
    Seeds a plan made as if the shop's packs were in stock would plant beyond the real stock.

    Args:
        plan_with_shop (list[tuple[HomeSeed, int]]): plan_seeds() with the stock and the daily packs of the shop
        stock (dict[HomeSeed, int]): Seeds in the warehouse
        reserve (int): Seeds kept of every kind

    Returns:
        list[tuple[HomeSeed, int]]: (seed, amount) in the order of the plan
    """
    left = {seed: max(count - reserve, 0) for seed, count in stock.items()}
    out = []
    for seed, amount in plan_with_shop:
        short = amount - left.get(seed, 0)
        left[seed] = max(left.get(seed, 0) - amount, 0)
        if short > 0:
            out.append((seed, short))
    return out


def stock_with_shop(stock, reserve, level=999, unavailable=()):
    """
    Returns:
        dict[HomeSeed, int]: The stock plus the available daily packs, at the plain star the shop sells
    """
    out = dict(stock)
    for goods in seed_packs(level).values():
        seed = shop_seed(goods)
        if seed is not None and goods.id not in unavailable:
            out[seed] = max(out.get(seed, 0), reserve) + goods.limit * goods.item[2]
    return out


class HomeSeedShop(HomeScene):
    # The card tapped last
    seed_card = None
    # seed_shop_find() dragged the grid
    seed_grid_moved = False

    def seed_shop_cap(self, level=None):
        """
        Args:
            level (int): Player level, the known one if None

        Returns:
            int: Coins the seeds may take today: HomeFarm.DailySpend, or all the daily packs of the level with
                HomeFarm.BuyDailyPacks (purchase-limited, a pack not bought today is lost at 04:00)
        """
        conf = self.config.HomeFarm
        if not conf.BuyDailyPacks:
            return conf.DailySpend
        if level is None:
            from tasks.home.base import known_player_level
            level = known_player_level(self.config)
        return max(conf.DailySpend, daily_pack_cost(level))

    def seed_shop_day(self):
        server = self.config.servertime
        update = self.config.HomeSeedSpend.ServerUpdate
        return server.get_last_update(update).astimezone(server.tz).date().isoformat()

    def seed_shop_record(self):
        # The dashboard includes purchases from versions before receipt accounting.
        dashboard = self.config.HomeSeedSpend
        day = self.seed_shop_day()
        spent = 0 if dashboard.is_expired() else dashboard.Value
        pending, holds = None, []
        file = ConfigFile(self.config, 'seed_shop')
        if file.exists():
            try:
                record = msgspec.convert(file.load(), type=SeedShopRecord)
            except msgspec.ValidationError as error:
                logger.error(f'Cannot read seed purchase record: {error}')
                return None
            if record.spent < 0 or any(order.cost <= 0 for order in record.holds):
                logger.error('Invalid spending in seed purchase record')
                return None
            if record.pending is not None and not record.pending.day:
                record.pending.day = record.day
            if record.day == day:
                record.spent = max(record.spent, spent)
                return record
            pending, holds = record.pending, record.holds
        if self.config.HomeFarm.SeedShopDay == day:
            # The old marker could follow a lost confirmation without recording the charge.
            logger.warning('Legacy seed spending is uncertain for this budget day, wait for the next reset')
            return None
        return SeedShopRecord(day, spent, pending=pending, holds=holds)

    def seed_shop_snapshot(self):
        """Repair the dashboard under the same lock before taking a stock snapshot, even without a trip."""
        lock = self.seed_shop_acquire()
        if lock is None:
            return None
        try:
            record = self.seed_shop_record()
            if record is not None:
                self.seed_shop_sync_spend(record)
            return record
        finally:
            lock.release()

    def seed_shop_save(self, record, **changes):
        if record.day != self.seed_shop_day():
            logger.info('Seed shop budget day changed, keep the last saved receipt')
            return False
        # Write the receipt and spending in the same atomic replacement.
        updated = msgspec.structs.replace(record, **changes)
        try:
            ConfigFile(self.config, 'seed_shop').save(msgspec.to_builtins(updated))
        except OSError as error:
            logger.error(f'Cannot save seed purchase record: {error}')
            return False
        record.spent = updated.spent
        record.pending = updated.pending
        record.exhausted = updated.exhausted
        record.holds = updated.holds
        record.failed = updated.failed
        self.seed_shop_sync_spend(record)
        return True

    def seed_shop_failed(self, goods, record):
        """A pack that could not be read or found in this visit, see SEED_TRIES"""
        self.seed_shop_save(record, failed=[*record.failed, goods.id])

    def seed_shop_sync_spend(self, record):
        dashboard = self.config.HomeSeedSpend
        if record.spent == dashboard.Value and not dashboard.is_expired():
            return
        server = self.config.servertime
        recorded_at = server.now()
        reset = server.get_last_update(dashboard.ServerUpdate)
        if recorded_at >= reset and record.day == reset.astimezone(server.tz).date().isoformat():
            # Keep the timestamp tied to this budget day even if the write crosses the next reset.
            with self.config.batch_set():
                dashboard.Value = record.spent
                dashboard.Time = recorded_at

    def seed_shop_open(self):
        """
        Walk to 栗栗花 and open her shop. She walks about, and her talk menu goes away when she does: a tap on it that
        opens nothing (seen live) is followed by another walk to her.

        Returns:
            bool: If the shop is open

        Pages:
            in: the homestead scene
            out: SEED_SHOP_CHECK
        """
        logger.hr('Seed shop open', level=2)
        for attempt in range(3):
            if not self.world_goto(SEED_SHOP_PLANE, SEED_SHOP_POSITION, threshold=1.5):
                logger.warning('Did not reach 栗栗花')
                continue
            if not self.seed_shop_face():
                logger.info(f'No row of the shop, try {attempt + 1}')
                continue
            tapped = None
            for _ in self.loop(skip_first=False, timeout=12):
                if self.appear(SEED_SHOP_CHECK):
                    return True
                # the shop opens about 2 s after the tap
                if tapped is not None and time.time() - tapped < 4:
                    continue
                # the row of the talk menu by its icon: her nameplate above her head reads 栗栗花小铺 too
                if self.appear(TALK_SHOP_ROW):
                    # the whole row, from where its icon matched this time
                    x1, y1, x2, y2 = get_button(TALK_SHOP_ROW).button
                    self.device.click(ClickButton((x1, y1, x1 + 280, y2), name='TALK_SHOP'))
                    tapped = time.time()
                    continue
                if tapped is not None:
                    # neither the menu nor the shop: she walked off, walk to her again
                    break
            logger.info(f'The shop did not open, try {attempt + 1}')
        logger.error('Bug: the seed shop did not open')
        self.bug_capture('seed_shop_open')
        return False

    def seed_shop_face(self):
        """
        The talk rows of 栗栗花 show within some 2 m and only while the character looks at her. She walks about, a walk
        to her spot ends with the back to her now and then (live 12-08 to 12-22, 7 trips lost), or beside a visitor
        whose 对话 is the only row (兰香子, live 12-22). So: steps towards the plate over her head until the row shows.

        Returns:
            bool: If the row of the shop, or the shop, is on screen

        Pages:
            in: the homestead scene
            out: the homestead scene, or SEED_SHOP_CHECK
        """
        turned = 0
        for _ in range(SHOP_STEPS):
            # the rows come a moment after the character stopped
            for _ in self.loop(skip_first=False, timeout=2):
                if self.appear(TALK_SHOP_ROW) or self.appear(SEED_SHOP_CHECK):
                    return True
            plate = shop_plate(OCR_SHOP_PLATE.detect_and_ocr(self.device.image))
            if plate is None:
                # behind the camera
                turned += 1
                self.joystick.camera_turn(120)
                continue
            angle, distance = plate
            logger.info(f'栗栗花 is {distance:.1f} m away, {angle:.0f} from the view, turned {turned} times')
            # up to an arm's length; when she is there already the step only turns the character to her
            seconds = min(max((distance - 1) / WALK_SPEED, 0.2), 1.5)
            self.joystick.hold(self.joystick.camera + angle, seconds)
        self.device.screenshot()
        return self.appear(TALK_SHOP_ROW) or self.appear(SEED_SHOP_CHECK)

    def seed_shop_close(self):
        """
        Pages:
            in: SEED_SHOP_CHECK, maybe under a 获得 popup
            out: the homestead scene
        """
        for _ in self.loop(skip_first=False, timeout=15):
            if self.is_in_scene():
                break
            if self.handle_reward():
                continue
            if self.appear(SEED_SHOP_CHECK):
                if self.get_interval_timer(MENU_CLOSE, interval=3).reached():
                    self.device.click(MENU_CLOSE)
                    self.get_interval_timer(MENU_CLOSE, interval=3).reset()

    def seed_shop_card(self, goods):
        """
        Returns:
            ClickButton | None: The card of a pack in view, by its title (long ones end with ...)

        Pages:
            in: SEED_SHOP_CHECK
        """
        for result in OCR_SHOP_GRID.detect_and_ocr(self.device.image):
            if not card_named(result.ocr_text, goods):
                continue
            x1, y1, x2, y2 = result.box
            # the picture under the title; a card cut by the bottom of the grid does not count, a tap there
            # misses it (seen live)
            if y1 + 110 > SHOP_GRID[3]:
                continue
            return ClickButton((x1, y1 + 30, x2, y1 + 110), name=f'PACK_{goods.id}')
        return None

    def seed_shop_find(self, goods):
        """
        Returns:
            ClickButton | None: The card of a pack, dragged into view

        Pages:
            in: SEED_SHOP_CHECK
        """
        # down from where the grid is to its end, then back up; the drags start between two columns, so a drag that
        # does not move the grid is its end (2026-12-04 09:36: two drags down did not reach 水灵瓜 in its third row)
        self.seed_grid_moved = True
        for forward in (True, False):
            card = SHOP_LIST.insight(self, find=lambda: self.seed_shop_card(goods), forward=forward,
                                     skip_first_screenshot=False)
            if card is not None:
                return card
        return None

    def seed_shop_cards(self, wanted):
        """
        The packs in view, all by one read of the grid.

        Args:
            wanted (list[HomeShopGoods]): Packs to look for

        Returns:
            list[tuple[HomeShopGoods, tuple[int, int], bool]]: (goods, spot, sold out) in the order of the grid, the
                row cut by the bottom too. See card_button() for the spot

        Pages:
            in: SEED_SHOP_CHECK
        """
        results = OCR_SHOP_GRID.detect_and_ocr(self.device.image)
        sold = [r.box for r in results if '售罄' in r.ocr_text or '売り切れ' in r.ocr_text]
        cards = []
        for result in results:
            goods = next((g for g in wanted if card_named(result.ocr_text, g)), None)
            if goods is None:
                continue
            x1, y1, x2, _ = result.box
            x = (x1 + x2) // 2
            badge = any(b[0] < x < b[2] and y1 < b[1] < y1 + 110 for b in sold)
            cards.append((goods, (x, y1), badge))
        if cards:
            top = min(y for _, (_, y), _ in cards)
            cards.sort(key=lambda card: (round((card[1][1] - top) / SHOP_PITCH[1]), card[1][0]))
        return cards

    def seed_shop_next(self, purchases, reserve, budget, record, moved=False):
        """
        The packs to buy one after the other, in the order of the grid: a view is read once, and a pack bought to its
        limit goes to the end of the grid, so the cards after it are one place further on (live 2026-12-23: a read of
        the grid takes 2 to 11 s, one for each pack was 107 s of a trip of 7 min). If the coins do not pay for all of
        them, in the order given, the most needed first.

        Args:
            purchases (list[tuple[HomeShopGoods, int]]): (goods, packs)
            reserve (int): Coins never spent
            budget (int): Coins left for today
            record (SeedShopRecord): Tells after each pack if it was bought to its limit
            moved (bool): If the grid may not be at its start

        Yields:
            tuple[HomeShopGoods, int, int | None]: (goods, packs, left to buy today). The pack is selected if packs are
                left, None if it was not looked for

        Pages:
            in: SEED_SHOP_CHECK
            out: SEED_SHOP_CHECK
        """
        balance = 0
        for _ in self.loop(skip_first=False, timeout=2):
            balance, _ = OCR_SHOP_BALANCE.ocr_single_line(self.device.image)
            if balance:
                break
        if sum(goods.cost[2] * packs for goods, packs in purchases) > min(budget, balance - reserve - record.held_cost):
            for goods, packs in purchases:
                yield goods, packs, None
            return

        waiting = {goods.id: (goods, packs) for goods, packs in purchases}
        missed = set()
        if moved and waiting:
            SHOP_LIST.drag_to_start(self)
        start = True
        for _ in self.loop(skip_first=False):
            if not waiting:
                break
            cards = self.seed_shop_cards([goods for goods, _ in waiting.values()])
            again = False
            while cards:
                goods, spot, sold = cards.pop(0)
                card = card_button(goods, spot)
                if card is None:
                    continue
                left = 0 if sold else self.seed_shop_tap(goods, card)
                if left is None and goods.id not in missed:
                    # not where it should be: the view is read again
                    missed.add(goods.id)
                    again = True
                    break
                _, packs = waiting.pop(goods.id)
                if left is None:
                    self.seed_shop_failed(goods, record)
                    continue
                self.seed_grid_moved = False
                yield goods, packs, left
                if self.seed_grid_moved:
                    # the pack was looked for: the spots are old and the grid is anywhere
                    if waiting:
                        SHOP_LIST.drag_to_start(self)
                    start = again = True
                    break
                if left and goods.id in record.exhausted:
                    if not start:
                        # further down the grid goes back to its start (live 12-24)
                        start = again = True
                        break
                    cards = [(g, spot_before(s), badge) for g, s, badge in cards]
                    again = True
            # others came into view where cards went to the end
            if waiting and not again:
                if not SHOP_LIST.drag(self):
                    logger.info(f'Not in the shop: {[goods.cn for goods, _ in waiting.values()]}')
                    for goods, _ in waiting.values():
                        self.seed_shop_failed(goods, record)
                    break
                start = False

    def seed_shop_panel(self):
        """
        Returns:
            tuple[str, int, int, int]: Name, packs, cost and coins as the panel of the selected pack shows them
        """
        image = self.device.image
        return (normalize(OCR_PACK_NAME.ocr_single_line(image)), OCR_PACK_QUANTITY.ocr_single_line(image),
                OCR_PACK_COST.ocr_single_line(image), OCR_SHOP_COINS.ocr_single_line(image))

    def seed_shop_count(self, packs, left):
        """
        Set the count of the selected pack, only the count is read while it is tapped. seed_shop_settle() reads the
        whole panel afterwards.

        Args:
            packs (int): Count to set
            left (int): Packs left to buy today, what MAX sets

        Pages:
            in: SEED_SHOP_CHECK, the panel of the pack
        """
        last = None
        tapped = maxed = False
        for _ in self.loop(skip_first=False, timeout=8):
            count = OCR_PACK_QUANTITY.ocr_single_line(self.device.image)
            if count == packs:
                return
            # the count goes up while the taps come in: it has to be still before the next ones
            still = count == last or not tapped
            last = count
            if not count or not still or not self.get_interval_timer(PACK_PLUS, interval=1).reached():
                continue
            if packs == left and not maxed:
                self.device.click(PACK_MAX)
                maxed = True
            else:
                button = PACK_PLUS if count < packs else PACK_MINUS
                self.device.multi_click(button, min(abs(packs - count), PACK_TAPS))
                self.device.click_record_remove(button)
            tapped = True
            self.get_interval_timer(PACK_PLUS, interval=1).reset()

    def seed_shop_settle(self, goods, packs, timeout=6):
        """
        Read the panel until it is still and shows what the game data says it should: the name of the pack, `packs`
        of them for packs x its price. The panel slides in and counts up, a frame in between reads wrong
        ("20" as "201"), so only two equal reads in a row count; a card that is not selected yet is tapped again.
        If only the cost disagrees, seed_shop_cost_known() decides after some looks.

        Returns:
            tuple[str, int, int, int] | None: The settled read, None if it still disagrees after `timeout`
        """
        expected = (normalize(goods.cn), packs, packs * goods.cost[2])
        # 1 -> 19 packs takes longer than one: the time goes with the packs
        eff_timeout = max(timeout, 6 + packs * 1.6)
        last = None
        costs = []
        enough = False
        wrong = Timer(PACK_COST_SECONDS)
        still = Timer(3, count=6)
        for _ in self.loop(skip_first=False, timeout=eff_timeout):
            read = self.seed_shop_panel()
            if pack_named(read[0], goods):
                # the name in the language of the game is the pack
                read = (expected[0], *read[1:])
            same = (read == last)
            if same:
                if read[:3] == expected:
                    return read
                # still, but not what was asked: the wrong card or an amount to set
                if not still.started():
                    still.start()
            else:
                still.clear()
            last = read
            if read[:2] == expected[:2]:
                if read[2] != expected[2]:
                    costs.append(read[2])
                    wrong.start()
                if len(costs) >= PACK_COST_LOOKS and wrong.reached():
                    enough = True
                    break
                continue
            if still.started() and still.reached():
                break
            if read[0] != expected[0]:
                # not selected yet: tap its card again, bringing it into view if it is not
                if self.get_interval_timer(SHOP_GRID_TIMER, interval=2).reached():
                    card = self.seed_shop_card(goods) or self.seed_shop_find(goods)
                    if card is not None:
                        self.device.click(card)
                        self.seed_card = card
                    self.get_interval_timer(SHOP_GRID_TIMER, interval=2).reset()
            elif same and read[1] != packs:
                # still at another count: the taps it is off by, then read again. A slow read may show the count of a
                # moment ago, what goes past is stepped back
                button = PACK_PLUS if read[1] < packs else PACK_MINUS
                if self.get_interval_timer(PACK_PLUS, interval=1).reached():
                    self.device.multi_click(button, min(abs(packs - read[1]), PACK_TAPS))
                    self.device.click_record_remove(button)
                    self.get_interval_timer(PACK_PLUS, interval=1).reset()
        # the time may be up before there were enough looks at the right pack and count
        if enough or last and last[:2] == expected[:2] and not any(cost > expected[2] for cost in costs):
            # the last looks only, the first may show the cost while it counted up
            if self.seed_shop_cost_known(goods, packs, costs[-PACK_COST_LOOKS:]):
                return (*expected, last[3])
        else:
            logger.warning(f'{goods.cn} not bought: the shop shows {last}, expected {expected} (name, packs, cost)')
        self.bug_capture('seed_pack')
        return None

    def seed_shop_cost_known(self, goods, packs, costs):
        """
        The name and the count of the panel are right, its cost was read as something else: the price on the card of
        the pack is the second proof. A cost that keeps reading higher than expected is taken as it is.

        Args:
            goods (HomeShopGoods):
            packs (int):
            costs (list[int]): What the cost line read

        Returns:
            bool: If the packs cost what they should

        Pages:
            in: SEED_SHOP_CHECK, the panel of the pack
        """
        price = goods.cost[2]
        higher = [cost for cost in costs if cost > packs * price]
        if any(higher.count(cost) > 1 for cost in higher):
            logger.warning(f'{goods.cn} not bought: {packs} cost {max(higher, key=higher.count)}, '
                           f'expected {packs * price}')
            return False
        if self.seed_card is None:
            logger.warning(f'{goods.cn} not bought: the cost of {packs} could not be read')
            return False
        shown = PriceBarOcr(card_price_area(self.seed_card), name='OCR_CARD_PRICE').ocr_single_line(self.device.image)
        if shown != price:
            logger.warning(f'{goods.cn} not bought: neither the cost of {packs} nor the price of one could be read')
            return False
        logger.info(f'The cost of {packs} x {goods.cn} is not readable, its card shows {price} for one')
        return True

    def seed_shop_daily_limit(self, goods):
        if not pack_named(normalize(OCR_PACK_NAME.ocr_single_line(self.device.image)), goods):
            return None
        period, left = parse_limit(OCR_PACK_LIMIT_TEXT.ocr_single_line(self.device.image))
        if left == 0 or (period == 'daily' and 0 < left <= goods.limit):
            return left
        return None

    def seed_shop_select_limit(self, goods, card):
        badge = ''.join(r.ocr_text for r in Ocr(card.area, name='OCR_PACK_SOLD_OUT').detect_and_ocr(self.device.image))
        if '售罄' in badge or '売り切れ' in badge:
            return 0
        return self.seed_shop_tap(goods, card)

    def seed_shop_tap(self, goods, card):
        """
        Returns:
            int | None: Packs left to buy today as the panel of the pack shows it, None if the card does not open it
        """
        self.device.click(card)
        self.seed_card = card
        self.interval_reset(card, interval=2)
        previous = None
        for _ in self.loop(skip_first=False, timeout=4):
            left = self.seed_shop_daily_limit(goods)
            if left is not None and left == previous:
                return left
            previous = left
        logger.warning(f'Daily seed limit unreadable for {goods.cn}')
        return None

    def seed_shop_pack_limit(self, goods):
        card = self.seed_shop_find(goods)
        return self.seed_shop_select_limit(goods, card) if card is not None else None

    def seed_shop_refresh_holds(self, record):
        holds = []
        for order in record.holds:
            if order.held_on != record.day and time.time() - order.started >= SEED_PURCHASE_TIMEOUT:
                goods = HomeShopGoods.find_or_none(order.goods)
                left = self.seed_shop_pack_limit(goods) if goods is not None else None
                if record.day != self.seed_shop_day():
                    return False
                if goods is not None and left == goods.limit:
                    logger.info(f'New daily quota verified for {goods.cn}, release its budget hold')
                    continue
                if left is not None:
                    order = msgspec.structs.replace(order, held_on=record.day)
            holds.append(order)
        return holds == record.holds or self.seed_shop_save(record, holds=holds)

    def seed_shop_reconcile(self, record):
        purchase = record.pending
        if purchase is None:
            return True
        goods = HomeShopGoods.find_or_none(purchase.goods)
        if goods is None or not 0 < purchase.packs <= purchase.left <= goods.limit or purchase.cost <= 0:
            logger.error('Invalid pending seed purchase record')
            return False
        left = self.seed_shop_pack_limit(goods)
        if record.day != self.seed_shop_day():
            return False

        same_day = purchase.day == record.day
        if same_day and left == purchase.left - purchase.packs:
            logger.info(f'Verified pending seed purchase of {goods.cn}')
            exhausted = record.exhausted + [goods.id] if left == 0 else record.exhausted
            return self.seed_shop_save(record, spent=record.spent + purchase.cost, pending=None, exhausted=exhausted)

        if time.time() - purchase.started < SEED_PURCHASE_TIMEOUT:
            logger.warning(f'Seed purchase of {goods.cn} still awaits confirmation')
            return False
        if not same_day and left == goods.limit:
            logger.info(f'Full quota verified for {goods.cn} in the new budget day')
            return self.seed_shop_save(record, pending=None)
        # Even an unchanged quota cannot rule out a late acknowledgement. Reserve this pack's full cost.
        order = msgspec.structs.replace(purchase, held_on=record.day)
        logger.warning(f'Seed purchase of {goods.cn} is uncertain at quota {left}, hold {purchase.cost} coins')
        return self.seed_shop_save(record, pending=None, holds=[*record.holds, order])

    def seed_shop_buy(self, goods, packs, reserve, budget, record, left=None):
        """
        Buy the verified packs, within the live balance, pack limit and daily budget.

        Args:
            goods (HomeShopGoods):
            packs (int): Packs wanted
            reserve (int): Coins never spent
            budget (int): Coins left for today
            record (SeedShopRecord):
            left (int): Packs left to buy today if the pack is selected already, None to look for it

        Returns:
            tuple[int, int] | None: Available packs requested and coins paid, or None if the trip must stop.

        Pages:
            in: SEED_SHOP_CHECK
            out: SEED_SHOP_CHECK
        """
        if left is None:
            left = self.seed_shop_pack_limit(goods)
        if left is None:
            self.seed_shop_failed(goods, record)
            return packs, 0
        expected = min(packs, left)
        if left == 0:
            if not self.seed_shop_save(record, exhausted=[*record.exhausted, goods.id]):
                return None
            return 0, 0
        balance, _ = OCR_SHOP_BALANCE.ocr_single_line(self.device.image)
        affordable = min(budget, balance - reserve - record.held_cost)
        packs = min(expected, affordable // goods.cost[2])
        if packs <= 0:
            return expected, 0

        self.seed_shop_count(packs, left)
        read = self.seed_shop_settle(goods, packs)
        if read is None:
            self.seed_shop_failed(goods, record)
            return expected, 0
        _, _, cost, _ = read
        if not self.appear(SHOP_COIN):
            logger.error(f'Bug: {goods.cn} does not show the 闪亮的硬币 icon, buy nothing')
            self.bug_capture('seed_pack_coin')
            self.seed_shop_failed(goods, record)
            return expected, 0
        if cost > budget:
            return expected, 0

        timeout = Timer(SEED_PURCHASE_TIMEOUT, count=20).start()
        clicked = rewarded = False
        coins, exact = 0, False
        for _ in self.loop(skip_first=False):
            if timeout.reached():
                break
            if self.handle_reward():
                # A pack bought to its limit leaves the panel and goes to the end of the grid, and from a million on the
                # balance shows 1m: the 获得 popup is all that tells it (live 12-23, 3 purchases of 3 not confirmed)
                rewarded = clicked
                continue
            if not self.appear(SEED_SHOP_CHECK):
                continue
            if clicked:
                if record.day != self.seed_shop_day():
                    break
                after, after_exact = OCR_SHOP_BALANCE.ocr_single_line(self.device.image)
                balance_matches = not record.holds and exact and after_exact and after == coins - cost
                if rewarded or balance_matches or self.seed_shop_daily_limit(goods) == left - packs:
                    exhausted = record.exhausted + [goods.id] if left == packs else record.exhausted
                    if not self.seed_shop_save(
                            record, spent=record.spent + cost, pending=None, exhausted=exhausted):
                        return None
                    logger.info(f'Seed purchase confirmed: {packs} x {goods.cn}, spent {cost} coins')
                    # the popup may still come
                    for _ in self.loop(skip_first=False, timeout=3):
                        if rewarded or self.handle_reward():
                            break
                    return expected, cost
            elif self.appear(SHOP_BUY, interval=3):
                server = self.config.servertime
                update = self.config.HomeSeedSpend.ServerUpdate
                until_reset = (server.get_next_update(update) - server.now()).total_seconds()
                if record.day != self.seed_shop_day() or until_reset <= SEED_PURCHASE_TIMEOUT:
                    return None
                conf = self.config.HomeFarm
                if cost > self.seed_shop_cap() - record.budget_used:
                    return expected, 0
                if self.seed_shop_daily_limit(goods) != left:
                    self.seed_shop_failed(goods, record)
                    return expected, 0
                coins, exact = OCR_SHOP_BALANCE.ocr_single_line(self.device.image)
                coin_floor = max(reserve, conf.CoinReserve) + record.held_cost
                if coins <= 0 or coins - cost < coin_floor:
                    logger.info(f'Coins {coins} - {cost} would go below the reserve {coin_floor}')
                    return expected, 0
                purchase = SeedPurchase(goods.id, left, packs, cost, time.time(), day=record.day)
                if not self.seed_shop_save(record, pending=purchase):
                    return None
                if record.day != self.seed_shop_day():
                    return None
                logger.info(f'Buy {packs} x {goods.cn} for {cost} 闪亮的硬币')
                self.device.click(SHOP_BUY)
                clicked = True
        if clicked:
            logger.warning(f'Unconfirmed seed purchase: {goods.cn}, {packs} packs, expected cost {cost}')
            self.bug_capture('seed_pack_buy')
            return None
        # the button to buy did not show
        self.seed_shop_failed(goods, record)
        return expected, 0

    def seed_shop_acquire(self):
        lock = SQLiteFileLock(ConfigFile(self.config, 'seed_shop').file + '.lock', timeout=0)
        try:
            if not lock.is_locked:
                return lock.acquire()
        except FilelockTimeout:
            pass
        except (OSError, SQLiteError) as error:
            logger.error(f'Cannot lock seed purchases: {error}')
            return None
        logger.info('Seed shop is already running for this config')
        return None

    def seed_shop_trip(self, purchases, reserve, budget=None, *, expected_record=None):
        """
        Serialize purchase and reconciliation for this configuration across worker processes.

        Returns:
            int | None | tuple[int, bool]: Coins spent, None if the ordinary trip was skipped, or spending and
            whether all packs were bought or sold out if a budget was passed.

        Pages:
            in: Any
            out: page_main in the open world if the trip took place
        """
        lock = self.seed_shop_acquire()
        if lock is None:
            return None if budget is None else (0, False)
        try:
            return self.seed_shop_locked_trip(purchases, reserve, budget, expected_record)
        finally:
            lock.release()

    def seed_shop_locked_trip(self, purchases, reserve, budget, expected_record):
        record = self.seed_shop_record()
        if record is None:
            return None if budget is None else (0, False)
        if expected_record is not None and record != expected_record:
            logger.info('Seed purchases changed after the warehouse snapshot, skip its plan')
            return None if budget is None else (0, False)
        self.seed_shop_sync_spend(record)
        logger.hr('Seed shop', level=1)
        spent = 0
        results = []
        pending = record.pending
        moved = pending is not None or bool(record.holds)
        self.scene_enter()
        if self.seed_shop_open():
            if (record.day == self.seed_shop_day() and self.seed_shop_reconcile(record)
                    and self.seed_shop_refresh_holds(record)):
                unavailable = {order.goods for order in record.holds}
                if expected_record is not None and pending is not None and record.spent > expected_record.spent:
                    # The warehouse stock may predate the recovered purchase of this pack.
                    unavailable.add(pending.goods)
                results = [(goods.cn, 0, 0) for goods, _ in purchases if goods.id in record.exhausted]
                wanted = [(goods, packs) for goods, packs in purchases
                          if goods.id not in record.exhausted and goods.id not in unavailable]

                def coins_left():
                    left = self.seed_shop_cap() - record.budget_used
                    return left if budget is None else min(left, budget - spent)

                for goods, packs, left in self.seed_shop_next(wanted, reserve, coins_left(), record, moved=moved):
                    remaining = coins_left()
                    if remaining < goods.cost[2]:
                        continue
                    result = self.seed_shop_buy(goods, packs, reserve, remaining, record, left=left)
                    if result is None:
                        break
                    planned, cost = result
                    spent += cost
                    bought = cost // goods.cost[2]
                    results.append((goods.cn, planned, bought))
            self.seed_shop_close()
        self.scene_leave()
        logger.attr('SeedPacks', ', '.join(f'{name} {bought}/{planned}' for name, planned, bought in results))
        complete = (
            record.pending is None and len(results) == len(purchases)
            and all(bought == planned for _, planned, bought in results)
        )
        if not complete:
            logger.info('Some seed packs are still outstanding')
        logger.attr('SeedCoinsSpent', spent)
        return spent if budget is None else (spent, complete)
