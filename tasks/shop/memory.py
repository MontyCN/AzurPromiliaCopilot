"""
What APC remembers of a shop between two runs, so that a scan of its grid is not repeated for nothing:
config/<config>.shop_memory.json through ConfigFile, by shop and by the language of the game (each server has an account
of its own):

    {"version": 1, "shops": {"shiny": {"cn": {"key": ["0.4.17", ...], "sold": {"2030307": 1798000000.0}}}}}

`key` is the version of APC and the settings the memory was made with. With another one it is not used: after an update
or a change of the settings the shop is read in full again.
"""
import time

from module.base.lang import game_lang
from module.base.server_day import server_date, server_week
from module.config.config_file import ConfigFile
from module.pause import apc_version
from tasks.shop.keywords import ShopGoods


def is_refreshed(goods, since):
    """
    Args:
        goods (ShopGoods):
        since (float): Unix time

    Returns:
        bool: If the limit of the goods was refreshed since then
    """
    then, now = server_date(since), server_date()
    if goods.period == 'daily':
        return then != now
    if goods.period == 'weekly':
        return server_week(since) != server_week()
    if goods.period == 'monthly':
        return (then.year, then.month) != (now.year, now.month)
    return False


class ShopMemory:
    def __init__(self, config, name, settings=()):
        """
        Args:
            config (Config):
            name (str): The shop, 'shiny'
            settings (tuple): What the memory depends on, JSON-serialisable
        """
        self.config = config
        self.name = name
        self.key = [apc_version(), *(list(v) if isinstance(v, tuple) else v for v in settings)]
        file = self._file()
        shops = {} if config.is_template_config or not file.exists() else file.load().get('shops', {})
        data = shops.get(name, {}).get(game_lang(), {})
        # Whether the shop was read with this version and these settings before
        self.known = data.get('key') == self.key
        self.data = data

    def _file(self):
        return ConfigFile(self.config, 'shop_memory')

    def save(self, **data):
        """
        Args:
            **data: Replaces what was remembered of this shop
        """
        self.known = True
        self.data = {**data, 'key': self.key}
        if self.config.is_template_config:
            return
        file = self._file()
        shops = file.load().get('shops', {}) if file.exists() else {}
        shops.setdefault(self.name, {})[game_lang()] = self.data
        file.save({'shops': shops})


class SoldOut(ShopMemory):
    """
    Goods there is no need to look for: sold out until their limit is refreshed, or for good with a permanent one, and
    goods above the 星识等级 of the account.

        "sold": {goods id: unix time it was seen}, "gone": [goods id], "missed": [goods id], "above": [goods id]

    A periodic goods stays in the grid with 0 left. A permanent one leaves it, and a drag that went too far or a name
    that was not read looks the same: it is `missed` after one scan and `gone` after the second one that passed its
    section without it. `gone` counts as `missed` again after an update.
    """

    def __init__(self, config, name, settings=(), level=0):
        """
        Args:
            level (int): 星识等级 of the account, 0 if not known. With another level the shop is read in full again
        """
        super().__init__(config, name, settings=(*settings, level))
        self.level = level

    def _ids(self, *names):
        return {ident for name in names for ident in self.data.get(name, ())}

    def goods(self):
        """
        Returns:
            list[ShopGoods]: Not to be looked for today
        """
        if not self.known:
            return []
        sold = [ShopGoods.instances[int(ident)] for ident, since in self.data.get('sold', {}).items()
                if int(ident) in ShopGoods.instances and not is_refreshed(ShopGoods.instances[int(ident)], since)]
        return sold + [ShopGoods.instances[ident] for ident in sorted(self._ids('gone', 'above'))
                       if ident in ShopGoods.instances]

    def learn(self, cards, unseen, sections):
        """
        Args:
            cards (dict[ShopGoods, ShopCard]): shop_scan()
            unseen (list[ShopGoods]): Goods that scan looked for and did not see
            sections (set[int]): Shops it saw goods of
        """
        now = time.time()
        sold = {str(goods.id): self.data['sold'][str(goods.id)] for goods in self.goods()
                if str(goods.id) in self.data.get('sold', {})}
        gone = self._ids('gone') if self.known else set()
        missed = self._ids('missed') if self.known else self._ids('missed', 'gone')
        above = self._ids('above') if self.known else set()
        for goods, card in cards.items():
            if card.others:
                # sold out, but it may be a namesake
                continue
            gone.discard(goods.id)
            missed.discard(goods.id)
            sold.pop(str(goods.id), None)
            if card.locked and 0 < self.level < goods.player_level:
                above.add(goods.id)
            elif card.left == 0 and not card.locked:
                sold[str(goods.id)] = now
        # A locked card tells more than the level read last
        lacking = min((g.player_level for g, card in cards.items() if card.locked and g.player_level), default=999)
        for goods in unseen:
            if not self.level or goods.shop not in sections:
                continue
            if goods.player_level > self.level:
                above.add(goods.id)
            elif goods.period == 'permanent' and goods.player_level < lacking:
                (gone if goods.id in missed else missed).add(goods.id)
        self.save(sold=sold, gone=sorted(gone), missed=sorted(missed - gone), above=sorted(above))
