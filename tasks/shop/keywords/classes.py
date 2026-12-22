from dataclasses import dataclass

from module.base.lang import game_lang
from module.ocr.keyword import Keyword

# shop_goods.refreshType: 4 daily, 5 weekly (param 1: Monday), 3 monthly (param 1: the first), 1 none
REFRESH_PERIODS = {4: 'daily', 5: 'weekly', 3: 'monthly'}


@dataclass(repr=False, eq=False)
class Shop(Keyword):
    """A shop of the purchase plan (shop, mall_shop), e.g. 特殊兑换, 危机讨伐, 角色养成 (a tab of 闪亮奇珍)"""

    # (table, id) of the currency most of its goods cost, e.g. ('common_item', 502002) 精致的贝壳
    currency: tuple
    # shop_group / mall_shop_group id
    group: int
    # A tab of the 商城 (mall_shop)
    mall: bool

    @property
    def goods(self):
        """
        Returns:
            list[ShopGoods]: In the order of the shop
        """
        return sorted((g for g in ShopGoods.instances.values() if g.shop == self.id), key=lambda g: (g.order, g.id))


@dataclass(repr=False, eq=False)
class ShopGoods(Keyword):
    """A good of a shop (shop_goods, mall_goods), e.g. 纯粹忆痕 for 3000 闪亮的硬币"""

    shop: int
    # (table, id, amount) one purchase gives, e.g. ('common_item', 501000, 1); ('pet_egg', 30004004, 1)
    item: tuple
    # (table, id, amount) one purchase costs, e.g. ('common_item', 502002, 75)
    cost: tuple
    # Purchases until the refresh, -1 for no limit
    limit: int
    # (refreshType, refreshTypeParam) of the table, see REFRESH_PERIODS
    refresh: tuple
    # 星识等级 the good needs, 0 if none
    player_level: int
    order: int
    # Quality frame of the good in the shop, 0 (white) to 5
    rarity: int = 0
    # What a locked card says in CN and JP, () if it is never locked:
    # ('花会缘结之约4种结局', 'エンディングを4つ達成する')
    unlock: tuple = ()

    @property
    def unlock_text(self):
        """
        Returns:
            str: What unlocks it in the words of the connected game, '' without a lock
        """
        return self.unlock[game_lang() == 'jp'] if self.unlock else ''

    @property
    def price(self):
        return self.cost[2]

    @property
    def period(self):
        """
        Returns:
            str: 'daily', 'weekly', 'monthly', 'permanent' (a limit that never refreshes) or 'none' (no limit)
        """
        if self.limit < 0:
            return 'none'
        return REFRESH_PERIODS.get(self.refresh[0], 'permanent')
