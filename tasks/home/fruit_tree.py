"""
果树, the fruit trees of the homestead: bought once at 栗栗花小铺, planted on 良田, harvested by the farm kibo for days.

From the game data (home_seeds, common_item, goods, journey_task_target, words):
- 栗栗花小铺 (HomeShop 200001) sells six seeds, each 永久限购 1, for 闪亮的硬币: 源脉 and 星语 for 5000
  (星识等级 20) and 50000 (30), 因子 for 50000 (25) and 100000 (45). The journey tasks
  种植X果树·一/二 ask for two trees of each.
- A tree grows on 良田 only (fieldType 3; 旱田: 「可以种植作物。无法种植果树。」): 星语 and 源脉 on one 良田 (2x2 m),
  因子 on a 2x2 block of four (its CSCropPlant names a main field and three followers).
- The seed item becomes the tree of its common_item.subId (310975 星语 58, 311914 源脉 88, 310970 因子 83).
- 星语 ripens in 24 h, then every 12 h: 18-20 淡味星语果 (100 kibo exp each). 源脉 and 因子 ripen in 48 h, then
  every 24 h: 6-10 青涩的源脉果 (kibo 源脉, the tree is its only source), 因子果 (kibo gene mutation). A tree takes 60
  water every 8 h; the kibo of the farm hut water and harvest it like the crops.
- A tree is planted by hand: on the field, the bottom bar holds the seeds, 播种 (WorldInteraction 5004) sows the one
  picked. 铲除 on the crop HUD clears a field: 「非果树类种子不会返还哦，一分钟之内，奇波不会在这块田上播种」.

The plan, like a player:
- buy the seeds the player level unlocks and the shop still sells, while the coins stay above the reserve of the seed
  shop (HomeFarm.CoinReserve plus a day of HomeFarm.DailySpend, the daily packs keep their money) and a 良田 can take
  the tree: the cheap ones first, then the scarcest fruit (源脉 > 因子 > 星语);
- the permanent limit is the receipt: the panel's 永久限购 is read before every purchase, a restart never buys twice;
- plant each seed held on an empty 良田, or (HomeFruitTree.ClearCrop) a 良田 whose ripe crop, or with 'growing' the
  growing crop that loses least (the longest time left), is cleared for it; trees are never cleared. The trees and
  where they stand are kept in config/<config>.fruit_trees.json.
"""
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import cache

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CANCEL, POPUP_CONFIRM
from assets.home.fruit.asset import CROP_ERADICATE, FARM_ROW
from assets.home.scene.asset import SEED_SHOP_CHECK, SHOP_BUY, SHOP_COIN
from module.base.button import ClickButton
from module.base.server_day import server_day
from module.base.words import has_word
from module.config.config_file import ConfigFile
from module.ocr.keyword import names_of, normalize
from module.ocr.ocr import Ocr
from module.ui.draggable_list import DragList
from tasks.home.base import known_player_level
from tasks.home.farm import seed_icons
from tasks.home.keywords import HomeSeed, HomeShopGoods
from tasks.home.scene import SCENE_PLANE, HomeBuild
from tasks.home.seed_shop import (
    OCR_PACK_COST,
    OCR_PACK_LIMIT_TEXT,
    OCR_PACK_NAME,
    OCR_SHOP_BALANCE,
    OCR_SHOP_GRID,
    SHOP_GRID,
    SHOP_LIST,
    HomeSeedShop,
    pack_named,
)
from tasks.item.icon import ItemIcon, item_find
from tasks.item.keywords import Item
from tasks.map.interact import WorldInteract
from tasks.map.keywords import WorldInteraction_5004, WorldInteraction_5006
from tasks.shop.ui import parse_limit

SEED_SHOP = 200001
# Standing on a field: the crop HUD (name, stage, time, 铲除), the seed bar at the bottom (icons scaled 0.26)
OCR_CROP_NAME = Ocr((800, 272, 940, 302), name='OCR_CROP_NAME')
# 「01时14分后成熟」 or 「已成熟」
OCR_CROP_TIME = Ocr((840, 302, 1005, 328), name='OCR_CROP_TIME')
OCR_CLEAR_DIALOG = Ocr((440, 324, 840, 347), name='OCR_CLEAR_DIALOG')
SEED_BAR = (400, 590, 880, 690)
SCALE_SEED_BAR = 0.26
# The bar has 5 pages of 6 seeds (the dots under it), dragged to the left for the next one
SEED_BAR_PAGES = 4
SEED_BAR_LIST = DragList('SEED_BAR', SEED_BAR, direction='right')
# 持有N under the picture of the panel
OCR_FRUIT_HELD = Ocr((620, 586, 710, 612), name='OCR_FRUIT_HELD')
# HomeBuilding group of 良田
GOOD_FIELD = 2033
SHOP_CURRENCY = ('currency', 103)
FRUIT_CROP_TYPE = 3
# 良田 a tree of a size takes, a field is 2x2 m
FIELD_METRES = 2
# The fruit the account has no other source of first: 源脉果 (kibo 源脉), 因子果 (gene mutation), 星语果 (kibo exp)
SCARCITY = {'源脉果树': 0, '因子果树': 1, '星语果树': 2}


@dataclass(frozen=True)
class FruitGoods:
    goods: HomeShopGoods
    seed: HomeSeed
    item: Item

    @property
    def price(self):
        return self.goods.cost[2]

    @property
    def fields(self):
        return tree_fields(self.seed)

    @property
    def name(self):
        return self.goods.cn


def tree_fields(seed):
    """
    Returns:
        int: 良田 a tree takes, 1 for 星语 / 源脉 (2x2 m), 4 for 因子 (4x4 m)
    """
    width, height = tuple(seed.size or (FIELD_METRES, FIELD_METRES))
    return max(1, width // FIELD_METRES) * max(1, height // FIELD_METRES)


def tree_seed(item):
    """
    Args:
        item (Item | int): A seed item

    Returns:
        HomeSeed | None: The 1★ tree it grows into, None if it is no fruit-tree seed. The projection leaves
            HomeSeed.seed_item of the trees empty (their seeds are no field seed), the tree is the one named like the
            seed without 种子.
    """
    item = item if isinstance(item, Item) else Item.find_or_none(item)
    if item is None or not item.cn.endswith('种子'):
        return None
    crop = item.cn[:-2]
    for seed in HomeSeed.all():
        if seed.crop_type == FRUIT_CROP_TYPE and seed.star == 1 and seed.crop == crop:
            return seed
    return None


@cache
def fruit_goods():
    """
    Returns:
        list[FruitGoods]: The fruit-tree seeds of 栗栗花小铺, sold once each for 闪亮的硬币
    """
    out = []
    for goods in HomeShopGoods.instances.values():
        if goods.shop != SEED_SHOP or tuple(goods.cost[:2]) != SHOP_CURRENCY or goods.limit != 1:
            continue
        if goods.item[0] != 'common_item':
            continue
        item = Item.find_or_none(goods.item[1])
        seed = tree_seed(item) if item is not None else None
        if seed is not None:
            out.append(FruitGoods(goods, seed, item))
    return sorted(out, key=fruit_order)


def fruit_order(fruit):
    """
    Buy order: the cheap ones first, then the scarcest fruit.
    """
    return fruit.price, SCARCITY.get(fruit.seed.crop, len(SCARCITY)), fruit.goods.id


def fruit_of(goods_id):
    return next((f for f in fruit_goods() if f.goods.id == goods_id), None)


def fruit_items():
    """
    Returns:
        dict[int, FruitGoods]: Seed item id -> the cheapest goods of it, for its tree and size
    """
    out = {}
    for fruit in fruit_goods():
        out.setdefault(fruit.item.id, fruit)
    return out


# Coins enough for every seed: what is left to buy without a look at the balance
COINS_ANY = 10 ** 9


def plan_fruit_buys(on_sale, coins, reserve, fields, level=999, block=False):
    """
    Seeds to buy now.

    Args:
        on_sale (list[FruitGoods]): Goods the shop still sells (永久限购 1)
        coins (int): 闪亮的硬币 owned
        reserve (int): Coins that stay after the purchases
        fields (int): 良田 that can take a tree now, less what the seeds held already take
        level (int): Player level, the goods unlock with it
        block (bool): If a 2x2 block of 良田 is known for a big tree (因子)

    Returns:
        list[FruitGoods]: In buy order
    """
    budget = coins - reserve
    out = []
    for fruit in sorted(on_sale, key=fruit_order):
        if fruit.goods.player_level > level:
            continue
        if fruit.price > budget:
            logger.info(f'{fruit.name} {fruit.price}: coins {coins} would go below {reserve}')
            continue
        if fruit.fields > fields or (fruit.fields > 1 and not block):
            logger.info(f'{fruit.name}: no room for {fruit.fields} 良田')
            continue
        out.append(fruit)
        budget -= fruit.price
        fields -= fruit.fields
    return out


def tree_room(good_cap, good_placed, trees, clear_crop, empty=0):
    """
    良田 that can take a tree.

    Args:
        good_cap (int): 良田 the home level allows
        good_placed (int): 良田 placed
        trees (list[int]): Seed items of the trees planted
        clear_crop (bool): If a crop may be cleared for a tree
        empty (int): 良田 known empty

    Returns:
        int:
    """
    items = fruit_items()
    taken = sum(items[item].fields for item in trees if item in items)
    new = max(good_cap - good_placed, 0)
    if clear_crop:
        return max(good_cap - taken, 0)
    return max(new + empty, 0)


def plant_order(held):
    """
    Args:
        held (dict[int, int]): Seed item -> fruit-tree seeds held

    Returns:
        list[FruitGoods]: One entry per seed to plant, the big trees first (a block of four is the hard one to find
            while the 良田 are free), then the buy order
    """
    items = fruit_items()
    out = []
    for item, count in held.items():
        fruit = items.get(item)
        if fruit is not None:
            out += [fruit] * max(count, 0)
    return sorted(out, key=lambda f: (-f.fields, fruit_order(f)))


def near(spot, spots, radius=1.0):
    """
    Returns:
        bool: If a spot is within `radius` metres of one of `spots` (the walks stop ~0.5 m off, a field is 2 m wide)
    """
    return any(abs(spot[0] - x) <= radius and abs(spot[1] - z) <= radius for x, z in spots)


# Where a spot is tried: where the walk stops, then 0.7 m off it each way
PROBES = ((0, 0), (0.7, 0), (-0.7, 0), (0, 0.7), (0, -0.7))


def plant_spots(fields, trees, dry):
    """
    The 良田 to try a tree on: the ones HomeBuild cultivated or a tree took, without the ones a tree stands on or
    that took none.

    Returns:
        list[tuple[float, float]]:
    """
    out = []
    for spot in fields:
        spot = (round(spot[0], 1), round(spot[1], 1))
        if near(spot, trees) or near(spot, dry) or near(spot, out):
            continue
        out.append(spot)
    return out


def record_good_field(config, spot):
    """
    Remember a 良田 HomeBuild cultivated, for the fruit trees.
    """
    record = FruitRecord(config)
    spot = (round(spot[0], 1), round(spot[1], 1))
    if not near(spot, record.fields):
        record.fields.append(spot)
        record.save()


@dataclass(frozen=True)
class FieldCrop:
    spot: tuple
    name: str
    # seconds until ripe, 0 when ripe, None if not read
    left: object


def parse_crop_time(text):
    """
    Returns:
        int | None: Seconds of 「34分02秒后成熟」 / 「01时14分后成熟」, 0 for 「已成熟」, None if not read
    """
    text = text.replace(' ', '')
    if has_word(text, '已成熟'):
        return 0
    res = re.search(r'(?:(\d+)[时時])?(?:(\d+)分)?(?:(\d+)秒)?', text)
    if not res or not any(res.groups()):
        return None
    hours, minutes, seconds = (int(v) if v else 0 for v in res.groups())
    return hours * 3600 + minutes * 60 + seconds


def clear_order(crops, mode):
    """
    The crops that may make way for a tree, in the order to try them.

    Args:
        crops (list[FieldCrop]): Crops seen on the 良田
        mode (str): HomeFruitTree.ClearCrop: 'never', 'ripe', 'growing'

    Returns:
        list[FieldCrop]: The ripe ones first; with 'growing', then the growing ones with the longest time left
            first (sown last, the least lost); only crops whose name and time were read for sure
    """
    if mode not in ('ripe', 'growing'):
        return []
    sure = [c for c in crops if crop_kind(c.name) == 'crop' and c.left is not None]
    ripe = [c for c in sure if c.left == 0]
    if mode == 'ripe':
        return ripe
    growing = sorted((c for c in sure if c.left > 0), key=lambda c: -c.left)
    return ripe + growing


class FruitRecord:
    """
    config/<config>.fruit_trees.json: the goods seen sold (bought by APC or the player before), the seeds held, the
    trees planted and where, the 良田 found.

        {"sold": [2010202], "seeds": {"310975": 1}, "trees": [[311914, -11.3, 22.1]], "fields": [[-11.3, 22.1]],
         "day": "2026-12-21"}
    """

    def __init__(self, config, folder=None):
        self.file = ConfigFile(config, 'fruit_trees', folder=folder)
        self.readonly = folder is None and bool(getattr(config, 'is_template_config', False))
        data = self.file.load() if (not self.readonly and self.file.exists()) else {}
        self.sold = [int(g) for g in data.get('sold', [])]
        self.trees = [(int(t[0]), float(t[1]), float(t[2])) for t in data.get('trees', [])]
        self.fields = [(float(f[0]), float(f[1])) for f in data.get('fields', [])]
        self.seeds = {int(k): int(v) for k, v in data.get('seeds', {}).items()}
        # spots where a tree did not take: 旱田, or no field at all
        self.dry = [(float(f[0]), float(f[1])) for f in data.get('dry', [])]
        # the game day of the last trip, the sold-out goods may not show in the grid at all
        self.day = str(data.get('day', ''))

    def tree_items(self):
        return [item for item, _, _ in self.trees]

    def held(self):
        """
        Returns:
            dict[int, int]: Seed item -> fruit-tree seeds held: 持有N of the shop panel, plus what was bought and
                less what was planted since
        """
        return {item: n for item, n in self.seeds.items() if n > 0}

    def complete(self, level=999):
        """
        Returns:
            bool: If every seed the level unlocks is sold and none waits to be planted
        """
        unlocked = {f.goods.id for f in fruit_goods() if f.goods.player_level <= level}
        return unlocked <= set(self.sold) and not self.held()

    def save(self):
        if self.readonly:
            return
        self.file.save({'sold': sorted(set(self.sold)),
                        'trees': [list(t) for t in self.trees],
                        'fields': [list(f) for f in self.fields], 'day': self.day,
                        'seeds': {str(k): v for k, v in sorted(self.seeds.items())},
                        'dry': [list(f) for f in self.dry]})


def card_goods(text, truncated):
    """
    Args:
        text (str): A card title of the shop grid, normalised, without its ellipsis
        truncated (bool): If the title ended with an ellipsis

    Returns:
        str | None: CN name of the fruit-tree seed of the title
    """
    for name in dict.fromkeys(f.name for f in fruit_goods()):
        names = names_of(name)
        if text in names:
            return name
        if truncated and len(text) >= 3 and any(n.startswith(text) for n in names):
            return name
    return None


def card_prices(title, prices):
    """
    Args:
        title (tuple): Box of a card title
        prices (list[tuple[int, tuple]]): (price, box) of the numbers of the grid

    Returns:
        list[int]: The numbers under the title, at the bottom of its card (about 147 px lower); the coin icon before
            the price may read as a number of its own (live: 7)
    """
    x1, y1, x2, _ = title
    middle = (x1 + x2) / 2
    return [price for price, (px1, py1, px2, _) in prices
            if px1 - 60 <= middle <= px2 + 60 and 110 <= py1 - y1 <= 185]


def parse_held(text):
    """
    Returns:
        int: 「持有1」 -> 1, 0 if unread
    """
    res = re.search(r'(\d+)', text.replace(' ', ''))
    return int(res.group(1)) if res else 0


def goods_on_panel(name, cost):
    """
    Returns:
        FruitGoods | None: The goods of a name at a price: the same seed is sold twice, at two prices
    """
    return next((f for f in fruit_goods() if f.name == name and f.price == cost), None)


class FruitShop(HomeSeedShop):
    def fruit_cards(self):
        """
        Returns:
            list[tuple[FruitGoods, ClickButton]]: The fruit-tree cards in view, told apart by the price under each:
                the same seed is sold twice

        Pages:
            in: SEED_SHOP_CHECK
        """
        results = OCR_SHOP_GRID.detect_and_ocr(self.device.image)
        prices = []
        for result in results:
            text = result.ocr_text.replace(',', '').strip()
            if text.isdecimal():
                prices.append((int(text), result.box))
        out = []
        for result in results:
            raw = result.ocr_text.strip()
            truncated = raw.endswith(('.', '…'))
            name = card_goods(normalize(raw.rstrip('.…')), truncated)
            if name is None:
                continue
            x1, y1, x2, y2 = result.box
            # the picture under the title; a card cut by the bottom of the grid is no target (see seed_shop_card)
            if y1 + 110 > SHOP_GRID[3]:
                continue
            candidates = card_prices(result.box, prices)
            fruit = next((f for f in map(lambda p: goods_on_panel(name, p), candidates) if f is not None), None)
            if fruit is None:
                logger.info(f'Card {name} at {candidates}: not a fruit-tree goods')
                continue
            out.append((fruit, ClickButton((x1, y1 + 30, x2, y1 + 110), name=f'FRUIT_{fruit.goods.id}')))
        return out

    def fruit_panel(self, fruit, timeout=5):
        """
        Read the panel of the selected card until two reads in a row agree.

        Returns:
            tuple[int, int] | None: (left to buy, 0 when sold; seeds held: 持有N), None if the panel does not show
                the goods
        """
        last = None
        for _ in self.loop(skip_first=False, timeout=timeout):
            read = self.fruit_panel_read(fruit)
            if read is not None and read == last:
                return read
            last = read
        return None

    def fruit_panel_read(self, fruit):
        """
        Returns:
            tuple[int, int] | None: (left to buy, seeds held) on this screenshot, None if the panel does not show the
                goods or its limit is not read
        """
        image = self.device.image
        if not pack_named(normalize(OCR_PACK_NAME.ocr_single_line(image)), fruit.goods):
            return None
        period, left = parse_limit(OCR_PACK_LIMIT_TEXT.ocr_single_line(image))
        if period not in ('permanent', '') or left < 0:
            return None
        return left, parse_held(OCR_FRUIT_HELD.ocr_single_line(image))

    def fruit_scan(self, stop=None):
        """
        Read every fruit-tree card of the grid, from its start.

        Args:
            stop (FruitGoods): Stop on the card of these goods, left selected

        Returns:
            dict[int, tuple[int, int]]: Goods id -> (left to buy, seeds of it held) of the cards read

        Pages:
            in: SEED_SHOP_CHECK
            out: SEED_SHOP_CHECK
        """
        SHOP_LIST.drag_to_start(self, skip_first_screenshot=False)
        out = {}
        for _ in range(12):
            for fruit, card in self.fruit_cards():
                if fruit.goods.id in out:
                    continue
                self.device.click(card)
                read = self.fruit_panel(fruit)
                if read is None:
                    logger.warning(f'The panel of {fruit.name} {fruit.price} did not show')
                    continue
                logger.attr('FruitCard', f'{fruit.name} {fruit.price}: left {read[0]}, held {read[1]}')
                out[fruit.goods.id] = read
                if stop is not None and fruit == stop:
                    return out
            if not SHOP_LIST.drag(self):
                break
        return out

    def fruit_balance(self):
        """
        Returns:
            int: 闪亮的硬币 at the top right of the shop, 0 if not read in a few seconds (live 12-21: 0 once, right
                after the grid was dragged back)
        """
        for _ in self.loop(skip_first=False, timeout=4):
            coins, _ = OCR_SHOP_BALANCE.ocr_single_line(self.device.image)
            if coins > 0:
                return coins
        return 0

    def fruit_buy(self, fruit, reserve):
        """
        Buy one fruit-tree seed, its card selected.

        Returns:
            bool: If bought

        Pages:
            in: SEED_SHOP_CHECK, the card of the goods selected
            out: SEED_SHOP_CHECK
        """
        read = self.fruit_panel(fruit)
        cost = OCR_PACK_COST.ocr_single_line(self.device.image)
        if read is None or read[0] != 1 or cost != fruit.price:
            logger.warning(f'{fruit.name}: the panel reads {read} at {cost}, expected 1 left at {fruit.price}')
            self.bug_capture('fruit_panel')
            return False
        if not self.appear(SHOP_COIN):
            logger.error(f'Bug: {fruit.name} does not show the 闪亮的硬币 icon, buy nothing')
            self.bug_capture('fruit_coin')
            return False
        coins = self.fruit_balance()
        if coins - fruit.price < reserve:
            logger.info(f'Coins {coins} - {fruit.price} would go below the reserve {reserve}')
            return False
        logger.info(f'Buy {fruit.name} for {fruit.price} 闪亮的硬币, coins {coins}')
        clicked = False
        rewarded = False
        for _ in self.loop(skip_first=False, timeout=12):
            if self.handle_reward():
                rewarded = rewarded or clicked
                continue
            if not self.appear(SEED_SHOP_CHECK):
                continue
            if clicked:
                # the 获得 popup of the seed, or the panel at 永久限购: 0 (live 12-21: the panel deselects, the sold
                # card goes to the end of the grid)
                read = self.fruit_panel_read(fruit)
                if rewarded or (read is not None and read[0] == 0):
                    logger.info(f'Bought {fruit.name}')
                    return True
                continue
            if self.appear_then_click(SHOP_BUY, interval=3):
                clicked = True
                continue
        if not clicked:
            return False
        # the shop is the receipt: its card says if the seed was sold
        left = self.fruit_scan(stop=fruit).get(fruit.goods.id, (-1, 0))[0]
        if left == 0:
            logger.info(f'Bought {fruit.name}, the card is sold out')
            return True
        logger.warning(f'{fruit.name}: the purchase is not confirmed (left {left}), the next run reads the shop again')
        self.bug_capture('fruit_buy')
        return False


def is_tree_name(text):
    """
    Returns:
        bool: If a text names a fruit tree, 星语果树 (OCR reads 屈语果树 at times) / 星満の果樹
    """
    return has_word(text, '果树')


def crop_kind(text):
    """
    Args:
        text (str): Name on a crop HUD or in the 铲除 dialog

    Returns:
        str: 'tree' (a fruit tree, never cleared), 'crop' (a field crop read for sure, may be cleared) or 'unknown'
            (not read well enough to clear: live, 星语果树 read as 屈语集树 at night)
    """
    text = normalize(text)
    if not text:
        return 'unknown'
    if is_tree_name(text) or any(c in text for c in '树樹'):  # cn-only: 樹 is the JP one
        return 'tree'
    best, kind = 0., 'unknown'
    for name, tree in crop_names().items():
        ratio = SequenceMatcher(None, text, name).ratio()
        if name in text:
            ratio = max(ratio, 0.9)
        if ratio > best:
            best, kind = ratio, ('tree' if tree else 'crop')
    return kind if best >= 0.6 else 'unknown'


@cache
def crop_names():
    """
    Returns:
        dict[str, bool]: Normalised name of every crop as the HUD shows it (派派, ペペ, 普通のペペ) -> if a tree
    """
    out = {}
    for seed in HomeSeed.all():
        tree = seed.crop_type == FRUIT_CROP_TYPE
        for name in (seed.crop, seed.jp.replace('の種', '') if seed.jp else ''):
            if name:
                out[normalize(name)] = tree
        if seed.jp and 'の' in seed.jp and not tree:
            out[normalize(seed.jp.split('の', 1)[1].replace('の種', ''))] = tree
    return out


def dialog_crop(text):
    """
    Returns:
        str: The crop of 「是否确认铲除派派？」, JP 「ペペを取り除きますか？」, '' if the text is no such dialog
    """
    res = re.search(r'铲除(.+?)[?？]|^(.+?)を取り除', text.replace(' ', ''))
    return (res.group(1) or res.group(2)) if res else ''


def tree_named(text):
    """
    Returns:
        str | None: Crop of the fruit tree a crop HUD names
    """
    seed = HomeSeed.find_ocr(text, threshold=0.6, candidates=[f.seed for f in fruit_goods()])
    return seed.crop if seed is not None else None


@cache
def bar_icons():
    """
    Returns:
        list[ItemIcon]: The field seeds and the fruit-tree seeds, the family of the seed bar
    """
    return list(seed_icons().values()) + [ItemIcon(f.item) for f in fruit_items().values()]


class HomeFruitTree(FruitShop, HomeBuild, WorldInteract):
    # crops cleared for trees on this run, for the log
    fruit_cleared = []

    def fruit_reserve(self):
        """
        Returns:
            int: Coins that stay: the reserve of the seed shop and a day of its daily packs
        """
        conf = self.config.HomeFarm
        return int(conf.CoinReserve) + int(conf.DailySpend)

    def fruit_room(self, record):
        """
        Returns:
            int: 良田 that can take a tree, less what the seeds held already take
        """
        level = self.home_level()
        cap = level.cap(GOOD_FIELD) if level is not None else 0
        # the hub counts 未开垦 of both soils; the 良田 are cultivated first (HomeBuild)
        placed = max(cap - self.hub_chips.get('plots', 0), 0)
        room = tree_room(cap, placed, record.tree_items(), self.config.HomeFruitTree.ClearCrop != 'never')
        held = sum(f.fields for f in plant_order(record.held()))
        logger.attr('FruitRoom', f'{room} 良田 of {cap}, {held} for the seeds held')
        return room - held

    def fruit_shop(self, record):
        """
        Read the fruit-tree cards, buy what plan_fruit_buys() picks.

        Returns:
            list[FruitGoods]: Bought

        Pages:
            in: the homestead scene
            out: the homestead scene
        """
        logger.hr('Fruit tree shop', level=2)
        if not self.seed_shop_open():
            return []
        bought = []
        cards = self.fruit_scan()
        for goods, (left, _) in cards.items():
            if left == 0 and goods not in record.sold:
                record.sold.append(goods)
        for goods, (_, held) in cards.items():
            record.seeds[fruit_of(goods).item.id] = held
        record.save()
        on_sale = [fruit_of(goods) for goods, (left, _) in cards.items() if left > 0]
        coins = self.fruit_balance()
        if coins <= 0:
            logger.warning('The coins of the shop are not read, buy nothing')
            self.seed_shop_close()
            return []
        reserve = self.fruit_reserve()
        plan = plan_fruit_buys(on_sale, coins, reserve, self.fruit_room(record),
                               level=known_player_level(self.config))
        logger.attr('FruitPlan', [f'{f.name} {f.price}' for f in plan])
        for fruit in plan:
            if self.fruit_scan(stop=fruit).get(fruit.goods.id, (0, 0))[0] != 1:
                continue
            if self.fruit_buy(fruit, reserve):
                record.sold.append(fruit.goods.id)
                record.seeds[fruit.item.id] = record.seeds.get(fruit.item.id, 0) + 1
                record.save()
                bought.append(fruit)
        self.seed_shop_close()
        logger.attr('FruitBought', [f.name for f in bought])
        return bought

    """
    Planting
    """

    def tree_crop(self):
        """
        Returns:
            str | None: Name on the crop HUD of the field the character stands on, None if no crop HUD
        """
        if not self.appear(CROP_ERADICATE):
            return None
        return OCR_CROP_NAME.ocr_single_line(self.device.image)

    def bar_seeds(self):
        """
        Returns:
            dict[int, ClickButton]: Seed item -> its cell in the seed bar shown on a field
        """
        found = item_find(self.device.image, bar_icons(), SEED_BAR, SCALE_SEED_BAR)
        return {icon.item.id: button for icon, button in found.items()}

    def field_state(self):
        """
        Returns:
            str | None: 'tree', 'crop' (growing), 'ripe' (a crop 已成熟), 'unknown' (see crop_kind()) or 'empty' for
                the field the character stands on, None if not on a field
        """
        # the bar shows a moment before the crop HUD (live 12-21: a ripe crop read as empty): two equal reads
        last = None
        for _ in self.loop(skip_first=False, timeout=Timer(2.5, count=6)):
            state = self.field_state_read()
            if state is not None and state == last:
                return state
            last = state
        return last

    def field_state_read(self):
        """
        Returns:
            str | None: field_state() on this screenshot
        """
        name = self.tree_crop()
        if name is not None:
            kind = crop_kind(name)
            if kind == 'crop' and has_word(OCR_CROP_TIME.ocr_single_line(self.device.image), '已成熟'):
                return 'ripe'
            return kind
        if self.bar_seeds():
            return 'empty'
        return None

    def tree_clear(self):
        """
        铲除 the crop of the field, its seed is lost; the kibo do not sow the field for a minute. The dialog has to
        name a crop that is no fruit tree.

        Returns:
            bool: If cleared

        Pages:
            in: the homestead scene, on a field with a crop
            out: the homestead scene, on the empty field
        """
        clicked = False
        for _ in self.loop(skip_first=False, timeout=10):
            if self.appear(POPUP_CONFIRM):
                text = OCR_CLEAR_DIALOG.ocr_single_line(self.device.image)
                if crop_kind(dialog_crop(text)) == 'crop':
                    logger.info(f'Clear: {text}')
                    self.appear_then_click(POPUP_CONFIRM, interval=3)
                    clicked = True
                    continue
                logger.warning(f'Dialog {text!r} is not the clearing of a crop, cancel')
                self.appear_then_click(POPUP_CANCEL, interval=3)
                return False
            if clicked and not self.appear(CROP_ERADICATE):
                return True
            if not clicked and self.appear_then_click(CROP_ERADICATE, interval=3):
                continue
        return False

    def tree_harvest(self):
        """
        收获 the ripe crop of the field the character stands on, the harvest goes to the bag.

        Returns:
            bool: If the crop HUD went away
        """
        for _ in self.loop(skip_first=False, timeout=6):
            if not self.appear(CROP_ERADICATE):
                logger.info('Harvested the ripe crop')
                return True
            # the 收获 row half under the crop HUD (live 12-21) is not read: on a ripe crop the farm row is 收获
            row = self.interact_row(WorldInteraction_5006)
            if row is not None:
                self.click_interval(row, interval=2)
                continue
            if self.appear_then_click(FARM_ROW, interval=2):
                continue
        return False

    def tree_sow(self, fruit):
        """
        Pick the seed in the bar and 播种 it on the empty field the character stands on.

        Returns:
            bool | None: True if the crop HUD shows the tree, False if the field took no tree, None if the seed was
                not found in the bar (its pages turned)

        Pages:
            in: the homestead scene, on an empty field
            out: the homestead scene
        """
        picked = False
        pages = 0
        timeout = Timer(10, count=20).start()
        for _ in self.loop(skip_first=False):
            if timeout.reached():
                break
            name = self.tree_crop()
            if name is not None:
                if tree_named(name) == fruit.seed.crop:
                    logger.info(f'Sown: {name}')
                    return True
                # the HUD of the crop just cleared fades out
                continue
            if not picked:
                seeds = self.bar_seeds()
                if not seeds:
                    # the bar slides in once the field is empty
                    continue
                cell = seeds.get(fruit.item.id)
                if cell is None:
                    if pages < SEED_BAR_PAGES and SEED_BAR_LIST.drag(self):
                        pages += 1
                        timeout.reset()
                        continue
                    logger.warning(f'{fruit.item.cn} is not in the seed bar')
                    self.bug_capture('fruit_bar')
                    return None
                self.device.click(cell)
                picked = True
                timeout.reset()
                continue
            row = self.interact_row(WorldInteraction_5004)
            if row is not None:
                self.click_interval(row, interval=2)
                continue
        if not picked:
            logger.warning('The seed bar did not show')
            self.bug_capture('fruit_bar')
            return None
        logger.info(f'{fruit.seed.crop} did not take here')
        self.bug_capture('fruit_sow')
        return False

    def tree_sow_here(self, fruit, record, state):
        """
        Plant on the field the character stands on, its crop cleared first if `state` is 'ripe' or 'crop'.

        Returns:
            bool | None: True if planted, False if the field took no tree (旱田, recorded), None if not tried
        """
        _, (x, z) = self.world_position()
        spot = (round(x, 1), round(z, 1))
        logger.attr('FruitField', f'{spot}: {state}')
        if near(spot, record.dry):
            return None
        if state == 'ripe' and self.tree_harvest():
            # harvested, nothing lost: the field is empty for a moment, before the kibo sow it
            state = 'empty'
        if state in ('ripe', 'crop'):
            name = self.tree_crop()
            left = OCR_CROP_TIME.ocr_single_line(self.device.image)
            if not self.tree_clear():
                return None
            self.fruit_cleared.append(f'{name} {spot} {left}')
            logger.attr('FruitCleared', self.fruit_cleared)
        sown = self.tree_sow(fruit)
        if sown is None:
            return None
        if sown:
            record.trees.append((fruit.item.id, *spot))
            if not near(spot, record.fields):
                record.fields.append(spot)
            record.seeds[fruit.item.id] = max(record.seeds.get(fruit.item.id, 0) - 1, 0)
            record.save()
            return True
        record.dry.append(spot)
        record.save()
        return False

    def tree_read(self):
        """
        Returns:
            tuple[str | None, str, int | None]: field_state(), the crop name, the seconds until ripe (0 when ripe,
                None if not read)
        """
        state = self.field_state()
        if state not in ('crop', 'ripe'):
            return state, '', None
        name = self.tree_crop() or ''
        return state, name, parse_crop_time(OCR_CROP_TIME.ocr_single_line(self.device.image))

    def tree_plant(self, fruit, record, spots):
        """
        Plant a tree of 1 良田 on the recorded 良田, HomeFruitTree.ClearCrop deciding what may make way:
        never (empty 良田 only), ripe (then a ripe crop), growing (then the growing crop that loses least: the one
        sown last, with the longest time left; owner 12-21). Trees are never cleared. A field is 2 m wide and the
        position in the homestead is a metre off at times, so each spot is tried where the walk stops and a
        little off it.

        Returns:
            bool: If planted
        """
        mode = self.config.HomeFruitTree.ClearCrop
        trees = [(tx, tz) for _, tx, tz in record.trees]
        crops = []
        for x, z in spots:
            for dx, dz in PROBES:
                spot = (round(x + dx, 1), round(z + dz, 1))
                if near(spot, trees, radius=0.5):
                    continue
                if not self.world_goto(SCENE_PLANE, spot, threshold=0.35):
                    continue
                state, name, left = self.tree_read()
                if state == 'empty':
                    result = self.tree_sow_here(fruit, record, state)
                    if result:
                        return True
                    if result is False:
                        break
                if state in ('crop', 'ripe'):
                    # a crop only right on the recorded 良田, a step off it may be the 旱田 next to it
                    if (dx, dz) == (0, 0):
                        crops.append(FieldCrop(spot, name, left))
                    # one read per field: the next spot
                    break
        logger.attr('FruitCrops', [f'{c.name} {c.spot} {c.left}' for c in crops])
        for crop in clear_order(crops, mode):
            # back on the same field: the walk stops a little off at times, two tries
            state, name, left = None, '', None
            for _ in range(2):
                if not self.world_goto(SCENE_PLANE, crop.spot, threshold=0.3):
                    continue
                state, name, left = self.tree_read()
                if state is not None:
                    break
            # still the crop it was: the kibo harvest and sow on their own
            if state not in ('crop', 'ripe') or crop_kind(name) != 'crop' or left is None:
                logger.info(f'{crop.spot}: {state} {name} {left}, not the crop seen')
                continue
            if mode != 'growing' and state != 'ripe':
                continue
            result = self.tree_sow_here(fruit, record, state)
            if result:
                return True
            if result is False:
                continue
        return False

    def fruit_plant_all(self, record):
        """
        Plant the tree seeds held, see plant_order().

        Returns:
            int: Trees planted

        Pages:
            in: the homestead scene
            out: the homestead scene
        """
        order = plant_order(record.held())
        if not order:
            return 0
        self.fruit_cleared = []
        logger.hr('Fruit tree plant', level=2)
        planted = 0
        for fruit in order:
            if fruit.fields > 1:
                # a 2x2 block of 良田 for 因子: not looked for yet, the seed waits
                logger.info(f'{fruit.seed.crop} needs a 2x2 block of 良田, keep the seed')
                continue
            spots = plant_spots(record.fields, [(x, z) for _, x, z in record.trees], record.dry)
            if not self.tree_plant(fruit, record, spots):
                logger.warning(f'No 良田 took {fruit.seed.crop}, the seed waits for the next run')
                break
            planted += 1
        logger.attr('FruitPlanted', planted)
        return planted

    def fruit_trees(self):
        """
        Buy the fruit-tree seeds and plant them, once a game day while something is left to buy or to plant. A seed no
        field took waits for the next day too: 7 trips of 4 to 14 min for the same one on 12-22.

        Returns:
            int: Trees planted

        Pages:
            in: Any
            out: page_main in the open world if the scene was entered
        """
        record = FruitRecord(self.config)
        level = known_player_level(self.config)
        if record.complete(level):
            return 0
        today = server_day()
        if record.day == today:
            return 0
        unsold = [f for f in fruit_goods() if f.goods.id not in record.sold]
        if not record.held() and not plan_fruit_buys(unsold, COINS_ANY, 0, self.fruit_room(record), level=level):
            # The walk to the shop takes 2 min
            logger.info('No room for any fruit tree still on sale')
            return 0
        logger.hr('Fruit trees', level=1)
        lock = self.seed_shop_acquire()
        if lock is None:
            return 0
        try:
            self.scene_enter()
            self.fruit_shop(record)
            planted = self.fruit_plant_all(record)
            record.day = today
            record.save()
            self.scene_leave()
        finally:
            lock.release()
        return planted
