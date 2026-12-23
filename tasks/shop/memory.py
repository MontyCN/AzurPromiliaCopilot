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
import importlib.metadata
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
    'tasks/shop/keywords/shop.py', 'module/base/lang.py', 'module/base/number.py', 'module/base/server_day.py',
    'module/ocr/keyword.py', 'module/ocr/models.py', 'module/ocr/ocr.py', 'module/ui/draggable_list.py')


def ocr_version():
    """
    Returns:
        str: Of the package that brings the OCR models, '' if not installed
    """
    try:
        return importlib.metadata.version('rapidocr')
    except importlib.metadata.PackageNotFoundError:
        return ''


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
        str: Another one when any of the files or the OCR models changed
    """
    digest = hashlib.sha256(ocr_version().encode())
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
    Goods there is no need to look for: sold out until their limit is refreshed, and goods above the 星识等级 of the
    account.

        "full": unix time, "sold": {goods id: unix time}, "gone": [goods id], "missed": {goods id: unix time},
        "above": [goods id]

    `sold` is a periodic goods with 已售罄 on its card. Every other sign may be a misreading: a permanent goods with 0
    left, one that is not in the list (the usual end of a permanent one), a limit of 0 without 已售罄. That is `missed`
    on the first day and `gone`, or `sold` for a periodic one, when another game day shows it again.
    `above` are goods that were locked or not in the list, above the level. They are left out only on a day the level
    was read, it may have risen since.

    Never buying a goods is worse than a scan too many: the first scan of a game week, or with another `key`, looks for
    everything (`full` is its time), `gone` counts as `missed` until then.
    """

    def __init__(self, config, name, settings=(), level=0, today=0):
        """
        Args:
            level (int): The last 星识等级 of the account read, 0 if not known. It never falls
            today (int): The one read on this game day, 0 if none was
        """
        super().__init__(config, name, settings=settings)
        self.level = level
        self.today = today
        self.known = self.known and server_week(self.data.get('full', 0)) == server_week()

    def _sold(self):
        """
        Returns:
            dict[ShopGoods, float]: `sold`, those that still hold
        """
        sold = {ShopGoods.instances[int(ident)]: since for ident, since in self.data.get('sold', {}).items()
                if int(ident) in ShopGoods.instances} if self.known else {}
        return {goods: since for goods, since in sold.items() if not is_refreshed(goods, since)}

    def goods(self):
        """
        Returns:
            list[ShopGoods]: Not to be looked for today
        """
        if not self.known:
            return []
        gone, above = ([ShopGoods.instances[ident] for ident in self.data.get(name, ()) if ident in ShopGoods.instances]
                       for name in ('gone', 'above'))
        return [*self._sold(), *gone, *(g for g in above if 0 < self.today < g.player_level)]

    def learn(self, cards, absent):
        """
        Args:
            cards (dict[ShopGoods, ShopCard]): shop_scan()
            absent (list[ShopGoods]): Goods that are provably not in the list
        """
        now = time.time()
        sold = self._sold()
        gone, above = (set(self.data.get(name, ())) for name in ('gone', 'above'))
        missed = {int(ident): since for ident, since in self.data.get('missed', {}).items()}
        if not self.known:
            missed.update({ident: self.data.get('full', 0) for ident in gone})
            gone, above = set(), set()
        signs = []
        for goods, card in cards.items():
            if card.others or card.left < 0 and not card.locked:
                # sold out, but it may be a namesake; or nothing read
                continue
            if card.left == 0 and not card.locked:
                if card.sold_out and goods.period != 'permanent':
                    sold[goods] = now
                else:
                    signs.append(goods)
                continue
            sold.pop(goods, None)
            for ids in (gone, above):
                ids.discard(goods.id)
            missed.pop(goods.id, None)
            if card.locked and self.level < goods.player_level:
                above.add(goods.id)
        # A locked card tells more than the level read last
        lacking = min((g.player_level for g, card in cards.items() if card.locked and g.player_level), default=999)
        for goods in absent:
            if goods.player_level > self.level:
                above.add(goods.id)
            elif goods.period == 'permanent' and goods.player_level < lacking:
                signs.append(goods)
        for goods in signs:
            since = missed.get(goods.id)
            if since is None or is_refreshed(goods, since):
                missed[goods.id] = now
            elif game_days(since) > 0:
                del missed[goods.id]
                if goods.period == 'permanent':
                    gone.add(goods.id)
                else:
                    sold[goods] = now
        self.save(full=self.data['full'] if self.known else now, sold={str(g.id): t for g, t in sold.items()},
                  gone=sorted(gone), missed={str(ident): t for ident, t in missed.items()}, above=sorted(above))
