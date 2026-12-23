"""
What APC remembers of a shop between two runs, so that a scan of its grid is not repeated for nothing:
config/<config>.shop_memory.json through ConfigFile, by shop and by the language of the game (each server has an account
of its own):

    {"version": 1, "shops": {"shiny": {"cn": {"key": ["5f0c...", ...], "sold": {"2030307": 1798000000.0}}}}}

`key` is a fingerprint() of what reads the shop, and the settings the memory was made with. With another one it is not
used: after an update that changed the shop code, the goods or the templates, or a change of the settings, the shop is
read in full again. Other updates leave it alone.
"""
import hashlib
import os
import re
import time

from module.base.lang import game_lang
from module.base.server_day import server_date, server_week
from module.config.config_file import ConfigFile
from tasks.shop.keywords import ShopGoods

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# What decides which cards are read, which goods they are and what is bought, for every shop with a memory
SHOP_CODE = (
    'tasks/shop/clerk.py', 'tasks/shop/memory.py', 'tasks/shop/planner.py', 'tasks/shop/ui.py',
    'tasks/shop/keywords/__init__.py', 'tasks/shop/keywords/classes.py', 'tasks/shop/keywords/goods.py',
    'tasks/shop/keywords/shop.py', 'module/base/number.py', 'module/ocr/keyword.py', 'module/ocr/ocr.py',
    'module/ui/draggable_list.py')


def template_files(template, lang):
    """
    Args:
        template (str): 'assets/event/shop/EVENT_SHOP_CHECK'
        lang (str): 'cn' or 'jp'

    Returns:
        list[str]: Files the client of this language is compared with, the CN ones where it has none of its own
    """
    folder, name = os.path.split(template)
    path = os.path.join(ROOT, folder)
    files = sorted(os.listdir(path)) if os.path.isdir(path) else []
    own = [f for f in files if re.fullmatch(rf'{name}\.{lang}(\.\d+)?\.webp', f)]
    return [f'{folder}/{f}' for f in own or files if own or re.fullmatch(rf'{name}(\.\d+)?\.webp', f)]


def fingerprint(code=(), templates=(), lang=None):
    """
    Args:
        code (tuple[str, ...]): Files of this shop next to SHOP_CODE, from the root of APC
        templates (tuple[str, ...]): template_files()
        lang (str): Default the language of the connected game

    Returns:
        str: Another one when any of the files changed
    """
    digest = hashlib.sha256()
    for file in (*SHOP_CODE, *code, *(f for t in templates for f in template_files(t, lang or game_lang()))):
        try:
            with open(os.path.join(ROOT, file), 'rb') as f:
                data = f.read()
        except OSError:
            data = b''
        digest.update(f'{file} {len(data)}\n'.encode() + data)
    return digest.hexdigest()[:16]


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


def game_days(since):
    """
    Args:
        since (float): Unix time

    Returns:
        int: Game days since then, 0 on the same one
    """
    return (server_date() - server_date(since)).days


class ShopMemory:
    # Files of the shop, see fingerprint()
    code = ()
    templates = ()

    def __init__(self, config, name, settings=()):
        """
        Args:
            config (Config):
            name (str): The shop, 'shiny'
            settings (tuple): What the memory depends on, JSON-serialisable
        """
        self.config = config
        self.name = name
        self.key = [fingerprint(self.code, self.templates), *(list(v) if isinstance(v, tuple) else v for v in settings)]
        file = self._file()
        shops = {} if config.is_template_config or not file.exists() else file.load().get('shops', {})
        data = shops.get(name, {}).get(game_lang(), {})
        # Whether the shop was read with this code and these settings before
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
    section without it. `gone` counts as `missed` again with another `key`.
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
