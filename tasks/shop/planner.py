"""
What to buy in the shops that sell for a soft currency, using ALAS-style filter rules (module/shop):

1. Gacha tickets first, everywhere (纯粹 / 璀璨 / 析光忆痕, the costItem of every banner), regardless of period.
2. Limited goods ordered by the shop's ALAS-style filter tokens (``ShopFilter``): value class / filter order ALWAYS
   takes precedence over refresh period (a low-value periodic growth item never beats a higher-value permanent one).
   Within the same filter slot and value class, ``permanent`` limited goods come before recurring ``daily`` /
   ``weekly`` / ``monthly`` limits so one-time milestones and deep discounts are cleared instead of starved forever.
   Shops like 闪亮奇珍 default to ``gacha > permanent > ...`` so permanent one-time items clear before recurring
   growth materials; finite-currency shops like 特殊兑换 keep pure value-class ordering.
3. Eggs: species the codex lacks, then species with a strong labour score, random eggs last (tasks/codex/plan.py).
Never: a price in 秘虹晶, stamina (原初水滴) outside 闪亮奇珍's free home-coin offer, goods without a limit (currency
waits for the next limited goods), vehicles, 幻彩的星结卡 (APC never throws it), quest items (家园扩建许可: HomeBuild).
Not in the default filter: kibo evolution items, affection gifts, home buildings, lore books, 尤尼.
Homestead materials of the world NPC shops (building materials, 月麻, cooking ingredients, fruits) are the class
`home`: bought only up to a need the caller passes in `caps` (tasks/shop/world.py, the homestead needs file).
Within one item the cheapest tier first; a recurring periodic tier at twice the price of the item's cheapest tier or
more is left unless the shop allows expensive tiers (one-time permanent discount tiers and gacha tickets are kept).
"""
import re
from dataclasses import dataclass

from alasio.logger import logger

from module.ocr.keyword import normalize
from tasks.codex.plan import LABOUR_PRIORITY, egg_rank
from tasks.item.keywords import Item
from tasks.kibo.keywords import KiboEgg
from tasks.shop.keywords import ShopGoods

# Value classes of goods, the filter tokens of the config
GACHA = 'gacha'
STAMINA = 'stamina'
CLASS_OPTIONS = ('gacha', 'stamina', 'runes', 'gear', 'kibo', 'materials', 'exp', 'cards', 'eggs', 'evolution',
                 'gifts', 'buildings', 'books', 'currency', 'home', 'training')
FILTER_DEFAULT = 'gacha > runes > gear > kibo > materials > exp > cards > eggs'
SHINY_FILTER_DEFAULT = 'gacha > stamina > permanent > runes > gear > kibo > materials > exp > eggs > cards'
FILTER_OPTIONS = ('gacha', 'stamina', 'permanent', 'runes', 'gear', 'kibo', 'materials', 'exp', 'cards', 'eggs',
                  'evolution', 'gifts', 'buildings', 'books', 'currency', 'home', 'training')
# The NPC shops of the world (tasks/shop/world.py), 尤尼 is also what growth spends: 星赐 boxes, kibo growth, 灵粹,
# then what the homestead and the growth plan lack (both capped by the need), star bond cards. The purple accessories
# of the 百炼 tabs (30000 each) are left to the player
WORLD_FILTER_DEFAULT = 'gacha > runes > kibo > materials > home > exp > cards'
# The shop of an event (tasks/event/shop.py) costs twice what an event gives. 尤尼 is cheap there, 150000 for 240
EVENT_FILTER_DEFAULT = 'gacha > runes > gear > currency > kibo > materials > exp > cards'
PERIODIC_PERIODS = ('daily', 'weekly', 'monthly')
PERIOD_TOKENS = ('daily', 'weekly', 'monthly', 'permanent', 'periodic')
# Unicode > and - variants normalized like alasio.base.filter
_RE_GT = re.compile(r'[＞﹥›˃ᐳ❯\n]')
_RE_DASH = re.compile(r'[‐‑‒–—―−－﹣﹘⁃]')

# common_item.type -> class
ITEM_TYPE_CLASS = {
    501: 'gacha',  # 抽卡券
    357: 'runes',  # 灵子素材 追忆的丝绪
    424: 'runes',  # 星赐 永耀之星辰
    605: 'gear',  # 装备材料 织造图谱
    320: 'kibo', 321: 'kibo', 322: 'kibo', 330: 'kibo', 503: 'kibo',  # potential fruit, 源脉, factor, 回响
    # 潜能训练补给: APC never trains (a training releases the partner), in no default filter: bought when the player
    # adds the class or gives KiboPlanner a number of trainings
    411: 'training',
    401: 'materials',  # 灵粹
    400: 'exp', 402: 'exp',  # 星脉结晶, 星语果
    410: 'cards',  # 星结卡
    499: 'evolution',  # 奇波成长道具 of one species
    110: 'gifts',  # 牵绊礼物
    100: 'never',  # 原初水滴, stamina
    300: 'never',  # 任务, 家园扩建许可
}
# Select boxes (common_item type 6), by what they hold (giftBagReward)
BOX_CLASS = {
    1520001: 'runes', 1520002: 'runes', 1520003: 'runes', 1520004: 'runes', 1520005: 'runes',  # 星赐启辉礼盒
    1520032: 'runes', 1520033: 'runes',  # 首领星赐秘礼
    1520900: 'runes',  # 特别记忆礼盒: 灵子
    1600040: 'gear', 1600041: 'gear',  # 自选箱 of equipment
    1520013: 'materials',  # 清光灵粹礼盒
    1600050: 'kibo',  # 恒光之蛋·自选: a guaranteed-species egg
    2300000: 'kibo',  # 曦光回响礼盒
}
# Goods of other tables
TABLE_CLASS = {'soulessence': 'runes', 'accessory_customed': 'gear', 'pet_customized': 'kibo', 'pet_egg': 'eggs',
               'library_readings': 'books', 'home_building': 'buildings', 'vehicle': 'never', 'currency': 'currency'}
# 幻彩的星结卡 is never thrown by APC
NEVER_ITEMS = {1000091}
# The NPC shops of the world: 城镇商店 新芽山谷 / 弗利斯, 云游商店 百炼 / 杂物 of both, 水果商店, 伊冬书铺
WORLD_SHOPS = frozenset({1110, 1120, 1211, 1212, 1221, 1222, 1000, 130200})
# common_item.type of their homestead materials: wood, stone, ore, 月麻 / 云棉, meat, 星结之辉, leather, fruits,
# sugar / honey (type 300 is also the quest items elsewhere, 家园扩建许可: only these shops count it as material)
HOME_TYPES = frozenset({300, 301, 303, 305, 308, 312, 313, 355, 360})
PREMIUM = ('currency', 1)
HOME_COIN = ('currency', 103)
# 闪亮奇珍 - 角色养成: the only shop allowed to buy weekly 原初水滴 (paid in free 闪亮的硬币)
SHINY_STAMINA_SHOPS = frozenset({200022})
# Within the same class/slot, clear permanent limits before refreshing periodic limits; gacha prefers periodic first
PERIOD_ORDER = {'permanent': 0, 'daily': 1, 'weekly': 2, 'monthly': 3}
GACHA_PERIOD_ORDER = {'daily': 0, 'weekly': 1, 'monthly': 2, 'permanent': 3}
# A recurring tier at this times the price of its item's cheapest tier or more is an expensive tier
EXPENSIVE_TIER = 2


def goods_class(goods):
    """
    Returns:
        str: One of CLASS_OPTIONS, or 'never'
    """
    table, ident, _ = goods.item
    if tuple(goods.cost[:2]) == PREMIUM or ident in NEVER_ITEMS:
        return 'never'
    if table == 'common_item':
        item = Item.instances.get(ident)
        if item is None:
            return 'never'
        if item.type == 6:
            return BOX_CLASS.get(ident, 'never')
        if goods.shop in WORLD_SHOPS and item.type in HOME_TYPES:
            return 'home'
        if item.type == 100:
            # Weekly 原初水滴 is only allowed in 闪亮奇珍 for free 闪亮的硬币, never for 秘虹晶 or other shops
            if goods.shop in SHINY_STAMINA_SHOPS and tuple(goods.cost[:2]) == HOME_COIN:
                return STAMINA
            return 'never'
        return ITEM_TYPE_CLASS.get(item.type, 'never')
    return TABLE_CLASS.get(table, 'never')


def _goods_name_index():
    """Normalized ShopGoods.cn -> canonical cn, and valid ShopGoods/item integer IDs."""
    names = {}
    ids = set()
    for goods in ShopGoods.instances.values():
        names.setdefault(normalize(goods.cn), goods.cn)
        ids.add(goods.id)
        ids.add(goods.item[1])
    return names, ids


def _period_matches(period, rule_period):
    if rule_period == 'periodic':
        return period in PERIODIC_PERIODS
    return period == rule_period


def _normalize_token(raw, names, ids):
    token = str(raw).strip()
    if not token:
        return None
    low = token.lower()
    if low in CLASS_OPTIONS or low in PERIOD_TOKENS:
        return low
    dash = _RE_DASH.sub('-', token)
    if '-' in dash:
        left, right = (part.strip() for part in dash.split('-', 1))
        l_low, r_low = left.lower(), right.lower()
        if l_low in CLASS_OPTIONS and r_low in PERIOD_TOKENS:
            return f'{l_low}-{r_low}'
        if l_low in PERIOD_TOKENS and r_low in CLASS_OPTIONS:
            return f'{r_low}-{l_low}'
        if r_low in PERIOD_TOKENS:
            canon = names.get(normalize(left))
            if canon is not None:
                return f'{canon}-{r_low}'
        if l_low in PERIOD_TOKENS:
            canon = names.get(normalize(right))
            if canon is not None:
                return f'{canon}-{l_low}'
    if token.isdigit() and int(token) in ids:
        return token
    return names.get(normalize(token))


def parse_filter(value):
    """
    Parse an ALAS-style shop filter into normalized selector tokens.

    Supported tokens:
    - Value classes: ``gacha``, ``runes``, ``gear``, ``kibo``, ``materials``, ``exp``, ``cards``, ``eggs``,
      ``evolution``, ``gifts``, ``buildings``, ``books``, ``currency``
    - Periods: ``permanent``, ``daily``, ``weekly``, ``monthly``, ``periodic``
    - Compound class/name + period: ``runes-permanent``, ``eggs-permanent``, ``kibo-monthly``, ``斗士之果-permanent``
    - Specific goods name or ID: ``斗士之果``, ``星彩的恩赞奇波蛋``, ``2040307``

    Args:
        value (str | tuple[str, ...] | list[str]): Filter DSL string or tuple from a filter-order arg

    Returns:
        list[str]:
    """
    if isinstance(value, str):
        lines = []
        for line in value.splitlines():
            left, sep, _ = line.partition('#')
            lines.append(left if sep else line)
        cleaned = _RE_GT.sub('>', '>'.join(lines))
        raw_tokens = cleaned.split('>')
    else:
        raw_tokens = value
    names, ids = _goods_name_index()
    out = []
    for raw in raw_tokens:
        norm = _normalize_token(raw, names, ids)
        if norm is not None and norm not in out:
            out.append(norm)
    return out


# Rules of a filter that name goods
NAMED_RULES = ('id', 'name', 'name_period')


class ShopFilter:
    """ALAS-style cascading selector filter for shop goods."""

    def __init__(self, value=FILTER_DEFAULT):
        self.tokens = parse_filter(value)
        self.rules = []
        explicit_classes = []
        for token in self.tokens:
            if token in CLASS_OPTIONS:
                self.rules.append(('class', token, None))
                if token != GACHA:
                    explicit_classes.append(token)
            elif token in PERIOD_TOKENS:
                self.rules.append(('period', token, None))
            elif '-' in token:
                left, period = token.rsplit('-', 1)
                if left in CLASS_OPTIONS:
                    self.rules.append(('class_period', left, period))
                    if left != GACHA:
                        explicit_classes.append(left)
                else:
                    self.rules.append(('name_period', left, period))
            elif token.isdigit():
                self.rules.append(('id', int(token), None))
            else:
                self.rules.append(('name', token, None))

        # Bare period tokens like 'permanent' scope to explicitly enabled classes when any non-gacha class is listed
        self.allowed_classes = set(explicit_classes) if explicit_classes else None
        class_order = []
        for kind, arg1, _ in self.rules:
            if kind in ('class', 'class_period') and arg1 not in class_order:
                class_order.append(arg1)
        for cls in CLASS_OPTIONS:
            if cls not in class_order:
                class_order.append(cls)
        self._class_rank = {cls: i for i, cls in enumerate(class_order)}

    def class_rank(self, cls):
        return self._class_rank.get(cls, len(self._class_rank))

    def match_slot(self, goods, cls=None):
        """
        Returns:
            int | None: Index of the first matching rule in the filter, None if excluded
        """
        if cls is None:
            cls = goods_class(goods)
        if cls == 'never':
            return None
        for idx, (kind, arg1, arg2) in enumerate(self.rules):
            if kind == 'class':
                if cls == arg1:
                    return idx
            elif kind == 'period':
                allowed = self.allowed_classes is None or cls in self.allowed_classes
                if allowed and _period_matches(goods.period, arg1):
                    return idx
            elif kind == 'class_period':
                if cls == arg1 and _period_matches(goods.period, arg2):
                    return idx
            elif kind == 'id':
                if goods.id == arg1 or goods.item[1] == arg1:
                    return idx
            elif kind == 'name':
                if goods.cn == arg1:
                    return idx
            elif kind == 'name_period':
                if goods.cn == arg1 and _period_matches(goods.period, arg2):
                    return idx
        return None

    def matches(self, goods, cls=None):
        return self.match_slot(goods, cls=cls) is not None


def _want_weight(goods, kibo_wants):
    if not kibo_wants or not goods.item:
        return 0
    return max(0, int(kibo_wants.get(goods.item[1], 0)))


def filter_wanted(candidates, filter_text=FILTER_DEFAULT, kibo_wants=None):
    """
    Goods of a shop that the purchase plan may buy (always includes limited gacha tickets, excludes 'never' and
    unlimited goods). When `kibo_wants` (`{item_id: weight}`) is given, needed non-banned items are also included.
    """
    sf = ShopFilter(filter_text)
    out = []
    for goods in candidates:
        cls = goods_class(goods)
        if goods.limit < 0 or cls == 'never':
            continue
        if cls == GACHA or sf.matches(goods, cls) or _want_weight(goods, kibo_wants) > 0:
            out.append(goods)
    return out


def cheapest_tiers(goods_list):
    """
    Returns:
        dict[tuple, int]: (table, id) of an item -> the lowest price of its tiers in the shop
    """
    out = {}
    for goods in goods_list:
        key = tuple(goods.item[:2])
        out[key] = min(out.get(key, goods.price), goods.price)
    return out


@dataclass
class Offer:
    """A good on screen and what is left to buy of it this period"""
    goods: object
    left: int


def plan_purchase(offers, balance, filter_text=FILTER_DEFAULT, steady=True, level=999, reserve=0, budget=None,
                  expensive=False, record=None, labour=LABOUR_PRIORITY, kibo_wants=None, egg_priority=None,
                  caps=None, worth=None, save=False, stop=None):
    """
    Args:
        offers (list[Offer]): Goods in the shop and the purchases left
        balance (int): The currency owned
        filter_text (str | tuple[str, ...]): ALAS-style filter ordering classes / periods / items to buy
        steady (bool): Retained for caller compatibility; filter order always decides across classes and permanent
            limited goods take priority over recurring periodic ones within the same slot/class
        level (int): 星识等级 of the account
        reserve (int): The currency never spent
        budget (int | None): The currency to spend at most on goods other than gacha tickets, None for no cap
        expensive (bool): Buy recurring periodic tiers at twice the cheapest price of their item too
        record (CodexRecord): The codex, for the order of eggs
        labour (tuple[int, ...]): Work types by need, for the order of eggs
        kibo_wants (dict[int, int] | None): Optional KiboPlanner `{item_id: weight}` boost (never bypasses gacha
            priority or safety bans)
        egg_priority (dict[int, float] | None): Optional KiboPlanner `{egg_id: bonus}` priority passed to `egg_rank`
        caps (dict[tuple, int] | None): (table, id) of an item -> how many of it to buy at most, over all its goods
            (a good of 10 counts 10); goods of the class `home` are only bought with a cap
        worth (dict[tuple, tuple[tuple, int]] | None): (table, id) of an item -> (key of caps, what one is worth
            of it): items of one cap, e.g. 星脉结晶 of 500 and 2000 experience under the experience short
        save (bool): Stop at the first goods the balance does not cover and save for them, instead of spending the
            rest on what comes later: for a currency that ends before everything can be bought
        stop (list[ShopGoods] | None): Gets the goods it saves for, they are not logged then

    Returns:
        list[tuple[ShopGoods, int]]: (goods, how many) in the order to buy
    """
    sf = ShopFilter(filter_text)
    cheapest = cheapest_tiers([o.goods for o in offers])
    perm_slot = next(
        (i for i, (kind, arg1, arg2) in enumerate(sf.rules)
         if (kind == 'period' and arg1 == 'permanent')
         or (kind == 'class_period' and arg2 == 'permanent')),
        None,
    )
    kibo_slot = next(
        (i for i, (kind, arg1, _) in enumerate(sf.rules) if kind in ('class', 'class_period') and arg1 == 'kibo'),
        None,
    )
    # Goods named in front of every class are the player's own choice: before the tickets too
    front = next((i for i, (kind, _, _) in enumerate(sf.rules) if kind not in NAMED_RULES), len(sf.rules))
    # (sort key, goods, purchases at most)
    candidates = []
    for offer in offers:
        goods = offer.goods
        cls = goods_class(goods)
        if offer.left <= 0 or goods.limit < 0 or goods.player_level > level or cls == 'never':
            continue
        if cls == 'home' and (caps is None or tuple(goods.item[:2]) not in caps) and (
                worth is None or tuple(goods.item[:2]) not in worth):
            continue
        slot = sf.match_slot(goods, cls)
        if slot is not None and slot < front:
            candidates.append(((-1, slot, -goods.rarity, goods.price, goods.order, goods.id), goods, offer.left))
            continue
        if cls == GACHA:
            # tickets first everywhere, whatever the classes of the filter
            candidates.append(((0, 0, 0, 0, GACHA_PERIOD_ORDER.get(goods.period, 3), -goods.rarity, goods.price,
                                goods.order, goods.id), goods, offer.left))
            continue
        want = _want_weight(goods, kibo_wants)
        if slot is None:
            if want <= 0:
                continue
            if goods.period == 'permanent' and perm_slot is not None:
                slot = perm_slot
            elif kibo_slot is not None:
                slot = kibo_slot
            else:
                slot = len(sf.rules)
        min_price = cheapest[tuple(goods.item[:2])]
        if not expensive and goods.period != 'permanent' and goods.price >= EXPENSIVE_TIER * min_price > 0:
            continue
        # Respect the ShopFilter slot order (so `permanent` and explicit overrides stay intact);
        # within the same slot, KiboPlanner-wanted items bubble ahead of generic items.
        want_tier = 0 if want > 0 else 1
        key = (1, slot, want_tier, -want, sf.class_rank(cls), PERIOD_ORDER.get(goods.period, 3))
        # the better good first, then within one item its cheapest tier
        tail = (-goods.rarity, goods.price, goods.order, goods.id)
        if cls == 'eggs':
            egg = KiboEgg.instances.get(goods.item[1])
            rank = (
                egg_rank(egg, record, labour, priority=egg_priority)
                if (egg is not None and (record is not None or egg_priority))
                else (4,)
            )
            if rank[0] == 0 and offer.left < goods.limit:
                # an egg of this species was bought this period: it covers the species until it hatches
                rank = (2,) + tuple(rank[1:])
            if rank[0] == 0:
                # the first egg completes the codex, the next ones are labour rolls
                candidates.append((key + (0,) + tuple(rank) + tail, goods, 1))
                if offer.left > 1:
                    candidates.append((key + (1,) + tuple(rank) + tail, goods, offer.left - 1))
                continue
            candidates.append((key + (1,) + tuple(rank) + tail, goods, offer.left))
            continue
        candidates.append((key + tail, goods, offer.left))
    candidates.sort(key=lambda c: c[0])
    money = balance - reserve
    spend = budget
    wants = dict(caps) if caps else {}
    worth = worth or {}
    counts = {}
    for key, goods, cap in candidates:
        price = goods.price
        gacha = key[0] == 0
        afford = money // price if price > 0 else cap
        if not gacha and spend is not None:
            afford = min(afford, spend // price if price > 0 else cap)
        count = min(cap, afford)
        item = tuple(goods.item[:2])
        want, value = worth.get(item, (item, 1))
        value *= max(int(goods.item[2] or 1), 1)
        if want in wants:
            # not past the need, one when less than one is needed (experience 300 short: one 清莹 of 500)
            count = min(count, wants[want] // value or (1 if wants[want] > 0 else 0))
        if save and afford < cap and price > 0:
            if count > 0:
                counts[goods] = counts.get(goods, 0) + count
            if stop is None:
                logger.info(f'Save for {goods.cn}({goods.id}), {price} each')
            else:
                stop.append(goods)
            break
        if count <= 0:
            continue
        counts[goods] = counts.get(goods, 0) + count
        money -= count * price
        if want in wants:
            wants[want] = max(wants[want] - count * value, 0)
        if not gacha and spend is not None:
            spend -= count * price
    return list(counts.items())
