"""
What Affinity gives to whom and what it buys, from the game data and what the account shows (affinity.py).

A gift is worth `favour` to a character who likes it and `normal` to the others (hero_favorability_gift); every
character likes one gift of each price (1000 / 8000 / 24000 闪亮的硬币 at 闪亮奇珍 - 礼物, weekly 20 / 15 / 10 of each).
A character takes 10 gifts a day. A gift has no other use, so the bag is given away; a gift is never given to a
character who does not like it (a third of its worth lost), it waits for one who does.

Who first: the members of the current team (the stat bonus of the levels: ATK +6 / HP +55 every other level), then the
others with the lowest affinity first: their next level reward is the cheapest (尤尼 20000 at level 2, 5 纯澈的星脉结晶
at 4, 尤尼 60000 at 6, 5 纯粹的星脉结晶 at 8, a character item at 10). A character at level 10 takes nothing.
Per character, the liked gift worth the most first: the gifts a day are capped, not the gifts in the bag.

What to buy: the liked gifts of the characters of the account below level 10, the least coins per point of affinity
first (1000 for 120 is 8.3 a point, 8000 for 240 is 33, 24000 for 360 is 67), within one price the gifts of the team
first, never more of a gift than its characters still need to reach level 10.
"""
import math
from dataclasses import dataclass

from tasks.affinity.keywords import AFFINITY_STEPS, GIFTS_PER_CHARACTER, AffinityGift, AffinityHero
from tasks.shop.keywords import ShopGoods

# Affinity a level starts at: 0, 1000, 3000 ... 72000 (level 10)
LEVEL_START = tuple(sum(AFFINITY_STEPS[:i]) for i in range(len(AFFINITY_STEPS) + 1))
MAX_LEVEL = len(AFFINITY_STEPS)
MAX_AFFINITY = LEVEL_START[-1]
# 闪亮奇珍 - 礼物
GIFT_SHOP = 200025


def level_of(exp):
    """
    Args:
        exp (int): Affinity of a character, the left number of the badge "12862/16500"

    Returns:
        int: Its level, 0 to MAX_LEVEL
    """
    level = 0
    for i, start in enumerate(LEVEL_START):
        if exp >= start:
            level = i
    return level


def badge_exp(exp, total):
    """
    The badge of 赠礼 shows the affinity and where the next level starts, "12862/16500": the right number is one of
    LEVEL_START, the left one is between the level before and it.

    Args:
        exp (int):
        total (int):

    Returns:
        int: The affinity, -1 if the pair is no badge of the game (a misread)
    """
    if total not in LEVEL_START[1:]:
        return -1
    level = LEVEL_START.index(total)
    if total == MAX_AFFINITY and exp >= total:
        return total
    if LEVEL_START[level - 1] <= exp < total:
        return exp
    return -1


@dataclass
class HeroState:
    """A character of the account as far as Affinity knows it"""
    hero: int
    # Its affinity, -1 if not read yet
    exp: int = -1
    # Its slot in the current team 1..3, 0 if not in it
    team: int = 0
    # Gifts it still takes today
    slots: int = GIFTS_PER_CHARACTER

    @property
    def level(self):
        return level_of(max(self.exp, 0))

    @property
    def need(self):
        """Affinity to level 10"""
        return max(MAX_AFFINITY - max(self.exp, 0), 0)

    def order(self):
        """Team first in its slot order, then the lowest affinity"""
        if self.team:
            return 0, self.team, 0
        return 1, 0, max(self.exp, 0)


def liked_gifts(hero):
    """
    Returns:
        list[AffinityGift]: Gifts the character likes, the most affinity first
    """
    found = AffinityHero.instances.get(hero)
    if found is None:
        return []
    return found.liked


def plan_gifts(stock, heroes, day_left=None):
    """
    Args:
        stock (dict[int, int]): Gift id -> how many the bag has
        heroes (list[HeroState]): The characters of the account
        day_left (int | None): Gifts of all characters still allowed today, None for no cap. The game has none
            that shows: HERO_FAVORABILITY_ALL_GIFT_NUM is 20, 22 gifts to 5 characters were taken on 12-18

    Returns:
        dict[int, list[tuple[AffinityGift, int]]]: Hero id -> (gift, how many) in the order to give, only the
            characters that get something
    """
    stock = dict(stock)
    if day_left is None:
        day_left = GIFTS_PER_CHARACTER * max(len(heroes), 1)
    out = {}
    for state in sorted(heroes, key=HeroState.order):
        if day_left <= 0:
            break
        need = state.need
        slots = min(state.slots, day_left)
        given = []
        for gift in liked_gifts(state.hero):
            if slots <= 0 or need <= 0:
                break
            count = min(stock.get(gift.id, 0), slots, math.ceil(need / gift.favour))
            if count <= 0:
                continue
            given.append((gift, count))
            stock[gift.id] -= count
            slots -= count
            day_left -= count
            need -= count * gift.favour
        if given:
            out[state.hero] = given
    return out


def gift_goods(gift):
    """
    Returns:
        ShopGoods | None: The goods of 闪亮奇珍 - 礼物 that sells the gift
    """
    for goods in ShopGoods.instances.values():
        if goods.shop == GIFT_SHOP and goods.item[1] == gift.id:
            return goods
    return None


def plan_buy(heroes, stock, bought=None):
    """
    Args:
        heroes (list[HeroState]): The characters of the account
        stock (dict[int, int]): Gift id -> how many the bag has
        bought (dict[int, int] | None): Goods id -> how many were bought this week, goods at their weekly limit are
            left out (no walk through the shop for them)

    Returns:
        tuple[list[ShopGoods], dict[tuple, int]]: Goods in the order to buy them, and for each gift ('common_item', id)
            how many at most, for tasks.shop.planner.plan_purchase(filter_text=goods ids, caps=...)
    """
    rows = []
    caps = {}
    for gift in AffinityGift.instances.values():
        goods = gift_goods(gift)
        if goods is None or (bought or {}).get(goods.id, 0) >= goods.limit > 0:
            continue
        fans = [h for h in heroes if h.hero in gift.heroes and h.need > 0]
        if not fans:
            continue
        need = sum(math.ceil(h.need / gift.favour) for h in fans) - stock.get(gift.id, 0)
        if need <= 0:
            continue
        team = min((h.team for h in fans if h.team), default=9)
        rows.append(((goods.price / gift.favour, team, gift.id), goods))
        caps[('common_item', gift.id)] = need
    rows.sort(key=lambda row: row[0])
    return [goods for _, goods in rows], caps
