"""
奇波牧场, the kibo on the ranch and what they make.

A kibo on the ranch makes the goods of its species (pet_home_talent.farmProducts -> home_drop, HomeRanchDrop): a
material of its race every 12-18 minutes (磨损部件 of the 机偶族, 元素凝质 of the 元素族, 星质原液 of the 普生类 ...),
a rarer one beside it, some eggs, milk or honey. They pile up in the basket that HomeCollect takes. The home level
gives the places (home_level.pasture_worker_max, 30 at level 59); the hub shows the free ones (未放养:18).

The goods are wanted by the orders of the board (磨损部件大批收购 asks 300 at once), by the gear plan of Planner and
by the needs file. A good nobody makes on the ranch comes at a few a day, so its orders are refreshed away as
hopeless (tasks/home/order_plan.py). The plan, like a player:
- want = Planner's shortfall + the needs file + one full order of each good the board asked for, beyond the stock;
- supply = the kibo on the ranch at the rates of the data, over RANCH_DAYS;
- the free places go to the idle kibo whose goods cover the most of what is still wanted, a species making two
  wanted goods first; a kibo of the labour pool (派驻中), of a squad or busy otherwise is never taken.
- with no free place left, a kibo on the ranch whose goods nobody wants any more makes way for a wanted one, as far as
  HomeRanch.Replace allows: empty_only never takes one off, mine_only only the kibo APC put there (RanchRecord.mine),
  any every kibo; auto is mine_only, and empty_only in the coin guide (which fills the places with its guide kibo).

The kibo the player keeps (HomeRanch.Protected) never make way under any policy. One line a species, `加多利` keeps
every 加多利 on the ranch, `加多利 x2` keeps two of them. HomeRanch.KeepCurrent writes the kibo on the ranch now into
it, as many of each species as are there, and is then turned off. The grids tell kibo apart by species only (no level,
no name: the card only shows on a tap, which puts a kibo on the ranch or takes it off), so a count is what can be
kept: with 3 加多利 kept and 4 on the ranch, the policy may take one off, never a second. Species drawn with the same
sprite (木钉 and 加多利) count as one.

牧场管理 (from 奇波牧场): the boxes of 奇波小屋 on the left, one box at a time (< >, 4 columns, the same grid as
劳作管理), the ranch on the right (牧场管理手册 12/30). A tap on a kibo puts it on the ranch at once and shows its card
(name, 产出列表), the minus at its top left takes it off. The kibo are told apart by their pixel sprites
(assets/home/ranch/kibo, dev_tools/ranch_sprites.py), checked by the name on the card once tapped.
"""
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from functools import cache

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.ext import env
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.home.labour.asset import LABOUR_ASSIGNED
from assets.home.ranch.asset import RANCH_CARD
from module.base.button import ClickButton
from module.base.server_day import server_day
from module.base.lang import game_lang
from module.config.config_file import ConfigFile
from module.ocr.ocr import DigitCounter, Ocr
from module.ui.draggable_list import DragList
from tasks.base.page import page_home_ranch_manage
from tasks.home.base import HomeUI, home_coin_guide
from tasks.home.keywords import HomeOrder, HomeRanchDrop
from tasks.home.labour import LABOUR_GRID, OCR_LABOUR_DIALOG, LabourTagOcr, labour_tag_busy, tile_center
from tasks.home.needs import needs_load
from tasks.kibo.keywords import KiboSpecies

# Days of output a plan counts on
RANCH_DAYS = 7
# 尾火羊、炎灼角羊、松野鹿、森境鹿、加杜 all produce the same guide materials.
GUIDE_RANCH_SPECIES = frozenset({500038, 500039, 500208, 500209, 500134})
# The sprites of the grids are drawn at this scale of the textures
SPRITE_SCALES = (0.7,)
# A sprite match at least this good, and this far above another species, names the kibo
SPRITE_SIMILARITY = 0.7
SPRITE_MARGIN = 0.03
# Sprites looked at in full size, the best ones at half of it
SPRITE_SHORTLIST = 12
SPRITE_FOLDER = 'assets/home/ranch/kibo'
# Boxes of 奇波小屋: 20 in 1.0, 80 are announced for 1.1. After the last one the first comes back
BOXES = 20
BOXES_MAX = 99
# Rows of a box in view at its top; its last rows come into view dragged to the end, bottom aligned
TOP_ROWS = 5
BOTTOM_ROWS = 3
# Top of the last row of a box dragged to its end (live 2026-12-17)
BOTTOM_TOP = 510
RANCH_BOX_NEXT = ClickButton((405, 345, 432, 378), name='RANCH_BOX_NEXT')
OCR_RANCH_BOX = Ocr((60, 655, 260, 690), name='OCR_RANCH_BOX')
# 牧场管理手册 12/30
OCR_RANCH_POOL = DigitCounter((1171, 141, 1212, 161), name='OCR_RANCH_POOL')
# The card of a tapped kibo: its name
OCR_RANCH_CARD = Ocr((645, 113, 815, 140), name='OCR_RANCH_CARD')
RANCH_GRID_DRAG = DragList('RANCH_GRID', LABOUR_GRID, drag_vector=(0.75, 0.85))
# HomeRanch.Replace, besides auto
REPLACE_POLICIES = ('empty_only', 'mine_only', 'any')
# HomeRanch.Protected: entries split by lines or commas, `name x2` keeps two
PROTECT_SPLIT = re.compile(r'[\n,，、;；]+')
PROTECT_COUNT = re.compile(r'^(.*?)\s*[x×*]\s*(\d+)$', re.IGNORECASE)


@cache
def species_products():
    """
    Returns:
        dict[int, dict[tuple[str, int], float]]: KiboSpecies id -> (table, id) of a good -> amount a day
    """
    out = defaultdict(dict)
    for drop in HomeRanchDrop.instances.values():
        if drop.drop_time <= 0:
            continue
        per_day = 86400 / drop.drop_time * (drop.min + drop.max) / 2 * drop.rate / 10000
        key = ('common_item', drop.item)
        for species in drop.species:
            out[species][key] = out[species].get(key, 0) + per_day
    return dict(out)


@cache
def ranch_goods():
    """
    Returns:
        set[tuple[str, int]]: Every good a kibo makes on the ranch
    """
    return {good for products in species_products().values() for good in products}


@cache
def order_sizes():
    """
    Returns:
        dict[tuple[str, int], int]: Ranch good -> the most one order of the board asks of it
    """
    goods = ranch_goods()
    out = {}
    for order in HomeOrder.instances.values():
        for table, ident, amount in order.needs:
            key = (table, ident)
            if key in goods:
                out[key] = max(out.get(key, 0), amount)
    return out


def ranch_wants(shortfall, needs, stock):
    """
    Args:
        shortfall (dict[tuple[str, int], int]): What Planner still lacks
        needs (dict[tuple[str, int], int]): The needs file of the homestead
        stock (dict[tuple[str, int], int]): Amounts owned, as read last on the order board and by Planner

    Returns:
        dict[tuple[str, int], int]: Ranch good -> amount wanted beyond the stock
    """
    out = defaultdict(int)
    goods = ranch_goods()
    for part in (shortfall, needs):
        for key, amount in part.items():
            if key in goods and amount > 0:
                out[key] += int(amount)
    for key, amount in order_sizes().items():
        # a good never read on the board nor in the bag was not asked for lately
        if key not in stock:
            continue
        short = amount - stock[key]
        if short > 0:
            out[key] += short
    return dict(out)


@dataclass
class RanchKibo:
    species: int
    box: int
    tile: tuple
    # where the tile is: 'top' or 'bottom' of the box
    view: str = 'top'

    @property
    def name(self):
        species = KiboSpecies.find_or_none(self.species)
        return species.cn if species is not None else str(self.species)


@dataclass
class RanchPlan:
    # Kibo to put on the ranch, in order
    add: list = field(default_factory=list)
    # Kibo APC put there that make way
    remove: list = field(default_factory=list)
    # Good -> amount still wanted after the plan
    left: dict = field(default_factory=dict)


def kibo_value(species, left, days=RANCH_DAYS):
    """
    Returns:
        float: Amount of what is still wanted a kibo of `species` makes in `days`
    """
    return sum(min(rate * days, left.get(good, 0)) for good, rate in species_products().get(species, {}).items())


def ranch_policy(replace, guide):
    """
    Args:
        replace (str): HomeRanch.Replace
        guide (bool): If in the coin guide

    Returns:
        str: One of REPLACE_POLICIES
    """
    if replace in REPLACE_POLICIES:
        return replace
    return 'empty_only' if guide else 'mine_only'


def sprite_group(species):
    """
    Returns:
        tuple[int, ...]: The species drawn with the sprite of `species`, which the grids can not tell apart
    """
    return sprite_twins().get(species, (species,))


def protect_merge(a, b):
    """
    Returns:
        int | None: The larger of two kept counts, None (every kibo) above any
    """
    if a is None or b is None:
        return None
    return max(a, b)


def ranch_protected(text):
    """
    Args:
        text (str): HomeRanch.Protected

    Returns:
        dict[int, int | None]: Species -> kibo of it kept on the ranch, None for every one
    """
    out = {}
    for part in PROTECT_SPLIT.split(text or ''):
        part = part.strip()
        if not part:
            continue
        match = PROTECT_COUNT.match(part)
        name, count = (match.group(1).strip(), int(match.group(2))) if match else (part, None)
        species = KiboSpecies.find_or_none(name)
        if species is None:
            logger.warning(f'HomeRanch.Protected: no kibo named {name!r}, ignored')
            continue
        out[species.id] = protect_merge(out.get(species.id, 0), count)
    return out


def protect_text(protected):
    """
    Args:
        protected (dict[int, int | None]): See ranch_protected()

    Returns:
        str: HomeRanch.Protected, one species a line in the language of the game
    """
    lines = []
    for ident, count in protected.items():
        species = KiboSpecies.find_or_none(ident)
        name = species.text(game_lang()) if species is not None else str(ident)
        lines.append(name if count is None else f'{name} x{count}')
    return '\n'.join(lines)


def protect_snapshot(protected, ranch):
    """
    Keep the kibo on the ranch now, as many of each species as are there.

    Args:
        protected (dict[int, int | None]): See ranch_protected()
        ranch (list[RanchKibo]): Kibo on the ranch

    Returns:
        dict[int, int | None]: `protected` with the kibo on the ranch, the larger count of a species kept
    """
    out = dict(protected)
    for species, count in Counter(k.species for k in ranch).items():
        out[species] = protect_merge(out.get(species, 0), count)
    return out


def mine_on_ranch(mine, ranch):
    """
    Args:
        mine (Iterable[int]): RanchRecord.mine
        ranch (list[RanchKibo]): Kibo on the ranch

    Returns:
        list[int]: The entries of `mine` still on the ranch, no more of a species than there are (the player took
            some off by hand)
    """
    left = Counter(sprite_group(k.species) for k in ranch)
    out = []
    for species in mine:
        group = sprite_group(species)
        if left[group] > 0:
            left[group] -= 1
            out.append(species)
    return out


def ranch_removable(ranch, policy, mine=(), protected=None):
    """
    Args:
        ranch (list[RanchKibo]): Kibo on the ranch
        policy (str): One of REPLACE_POLICIES
        mine (Iterable[int]): Species of the kibo APC put there, one entry a kibo
        protected (dict[int, int | None]): See ranch_protected()

    Returns:
        list[RanchKibo]: The kibo on the ranch the policy lets make way, the last ones of a species
    """
    if policy == 'empty_only':
        return []
    on = defaultdict(list)
    for kibo in ranch:
        on[sprite_group(kibo.species)].append(kibo)
    kept = {}
    for species, count in (protected or {}).items():
        group = sprite_group(species)
        kept[group] = protect_merge(kept.get(group, 0), count)
    own = Counter(sprite_group(s) for s in mine)
    out = []
    for group, kibo in on.items():
        count = kept.get(group, 0)
        if count is None:
            continue
        n = len(kibo) - count
        if policy == 'mine_only':
            n = min(n, own[group])
        if n > 0:
            out += kibo[-n:]
    return out


def plan_guide(candidates, free, removable=()):
    """
    The coin guide: its guide kibo on the free places, then in place of the kibo that may make way and are not guide
    kibo.

    Args:
        candidates (list[RanchKibo]): Idle guide kibo
        free (int): Free places of the ranch
        removable (list[RanchKibo]): See ranch_removable()

    Returns:
        RanchPlan:
    """
    plan = RanchPlan(add=list(candidates[:max(free, 0)]))
    idle = [k for k in removable if k.species not in GUIDE_RANCH_SPECIES]
    for kibo in candidates[len(plan.add):]:
        if not idle:
            break
        plan.remove.append(idle.pop(0))
        plan.add.append(kibo)
    return plan


def plan_ranch(wants, ranch, candidates, free, removable=(), days=RANCH_DAYS):
    """
    Args:
        wants (dict[tuple[str, int], int]): Good -> amount wanted, see ranch_wants()
        ranch (list[RanchKibo]): Kibo on the ranch
        candidates (list[RanchKibo]): Idle kibo
        free (int): Free places of the ranch
        removable (list[RanchKibo]): The kibo on the ranch that may make way, see ranch_removable(); the ones of
            them that make nothing wanted do
        days (int):

    Returns:
        RanchPlan:
    """
    left = dict(wants)
    for kibo in ranch:
        for good, rate in species_products().get(kibo.species, {}).items():
            if good in left:
                left[good] = max(left[good] - rate * days, 0)
    plan = RanchPlan()
    pool = list(candidates)
    # the kibo that may make way and make nothing wanted
    idle = [k for k in removable if kibo_value(k.species, wants, days) <= 0]
    while pool:
        best = max(pool, key=lambda k: (kibo_value(k.species, left, days),
                                        sum(species_products().get(k.species, {}).values())))
        if kibo_value(best.species, left, days) <= 0:
            break
        if free <= 0:
            if not idle:
                break
            plan.remove.append(idle.pop(0))
            free += 1
        pool.remove(best)
        # one kibo of a species is enough as long as its goods are not wanted any more
        plan.add.append(best)
        free -= 1
        for good, rate in species_products().get(best.species, {}).items():
            if good in left:
                left[good] = max(left[good] - rate * days, 0)
    plan.left = {k: v for k, v in left.items() if v > 0}
    return plan


@cache
def sprite(species):
    """
    Returns:
        np.ndarray | None: The RGBA pixel sprite of a species
    """
    file = os.path.join(str(env.PROJECT_ROOT), SPRITE_FOLDER, f'{species}.webp')
    if not os.path.exists(file):
        return None
    image = cv2.imdecode(np.fromfile(file, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    return cv2.cvtColor(image, cv2.COLOR_BGRA2RGBA)


@cache
def sprite_templates(species, half=False):
    """
    Args:
        species (int):
        half (bool): At half the size, for a first look

    Returns:
        list[tuple[np.ndarray, np.ndarray]]: (RGB, mask) of the sprite at SPRITE_SCALES
    """
    image = sprite(species)
    if image is None:
        return []
    out = []
    for scale in SPRITE_SCALES:
        scale = scale / 2 if half else scale
        w, h = round(image.shape[1] * scale), round(image.shape[0] * scale)
        rgb = cv2.resize(image[:, :, :3], (w, h), interpolation=cv2.INTER_AREA)
        mask = (cv2.resize(image[:, :, 3], (w, h), interpolation=cv2.INTER_AREA) > 200).astype(np.uint8)
        out.append((rgb, cv2.merge([mask, mask, mask])))
    return out


@cache
def sprite_twins():
    """
    Returns:
        dict[int, tuple[int, ...]]: Species -> the species drawn with its sprite (木钉 and 加多利, 小火球 and 火花雀)
    """
    import hashlib
    groups = {}
    for ident in species_products():
        file = os.path.join(str(env.PROJECT_ROOT), SPRITE_FOLDER, f'{ident}.webp')
        if os.path.exists(file):
            with open(file, 'rb') as f:
                groups.setdefault(hashlib.md5(f.read()).hexdigest(), []).append(ident)
    return {ident: tuple(group) for group in groups.values() for ident in group}


def sprite_score(window, species, half=False):
    """
    Returns:
        float: 0 to 1, how well the sprite of a species is found in a window
    """
    best = 0.
    for rgb, mask in sprite_templates(species, half):
        if rgb.shape[0] >= window.shape[0] or rgb.shape[1] >= window.shape[1]:
            continue
        result = cv2.matchTemplate(window, rgb, cv2.TM_CCOEFF_NORMED, mask=mask)
        result[~np.isfinite(result)] = 0
        best = max(best, float(result.max()))
    return best


def tile_species(image, x, top, species):
    """
    Args:
        image (np.ndarray): Screenshot
        x (int): Middle of the tile
        top (int): Top of the tile
        species (Iterable[int]): Species it may be

    Returns:
        tuple[int, ...]: The species whose sprite stands on the tile (several share one), () if unsure
    """
    window = image[max(top - 15, 0):top + 85, x - 50:x + 50]
    twins = sprite_twins()
    scores = {}
    groups = {twins.get(ident, (ident,)): ident for ident in species}
    if len(groups) > SPRITE_SHORTLIST:
        # 216 sprites at full size took 2.4 s a tile on a busy host: at half the size first, the best of them again
        half = cv2.resize(window, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        coarse = {group: sprite_score(half, ident, half=True) for group, ident in groups.items()}
        groups = {group: groups[group] for group in sorted(coarse, key=coarse.get)[-SPRITE_SHORTLIST:]}
    for group, ident in groups.items():
        scores[group] = sprite_score(window, ident)
    if not scores:
        return ()
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    group, score = ranked[0]
    # a close second that makes the same goods (the two 苗鸡) tells nothing apart that matters
    goods = set(species_products().get(group[0], {}))
    second = next((v for g, v in ranked[1:] if set(species_products().get(g[0], {})) != goods), 0)
    if score < SPRITE_SIMILARITY or score - second < SPRITE_MARGIN:
        return ()
    return group


class RanchRecord:
    """
    config/<config>.ranch.json: the species of the kibo APC put on the ranch (one entry a kibo) and what the last
    plan wanted.

        {"mine": [500431, 500147], "wants": {"common_item:302017": 300}, "day": "2026-12-17"}
    """

    def __init__(self, config):
        self.file = ConfigFile(config, 'ranch')
        self.readonly = bool(getattr(config, 'is_template_config', False))
        data = self.file.load() if (not self.readonly and self.file.exists()) else {}
        self.mine = [int(s) for s in data.get('mine', [])]
        self.wants = dict(data.get('wants', {}))
        self.day = data.get('day', '')

    @staticmethod
    def signature(wants):
        return {f'{t}:{i}': int(n) for (t, i), n in sorted(wants.items())}

    def due(self, wants, free, swap):
        """
        Args:
            wants (dict[tuple[str, int], int]):
            free (int): Free places of the ranch
            swap (bool): If a kibo on the ranch may make way under HomeRanch.Replace

        Returns:
            bool: If the ranch is planned this run: once a game day while a place is free or a kibo may make way,
                at once when the goods wanted are other ones
        """
        if not wants:
            return False
        if set(self.signature(wants)) != set(self.wants):
            return True
        return self.day != server_day() and (free > 0 or swap)

    def forget(self, species):
        """
        A kibo APC put there was taken off.
        """
        group = sprite_group(species)
        for ident in self.mine:
            if sprite_group(ident) == group:
                self.mine.remove(ident)
                return

    def save(self, wants):
        if self.readonly:
            return
        self.wants = self.signature(wants)
        self.day = server_day()
        self.file.save({'mine': self.mine, 'wants': self.wants, 'day': self.day})


class HomeRanch(HomeUI):
    # Good -> amount wanted, of this run
    ranch_wanted = {}
    # Boxes counted by ranch_scan()
    ranch_boxes = BOXES

    def ranch_codex(self):
        """
        Returns:
            set[int]: Species the codex has (config/<config>.codex.json), every one if it was never read
        """
        if getattr(self, '_ranch_codex', None) is None:
            data = ConfigFile(self.config, 'codex').load() if not self.config.is_template_config else {}
            self._ranch_codex = set(data.get('collected', [])) or set(species_products())
        return self._ranch_codex

    def ranch_stock(self):
        """
        Returns:
            dict[tuple[str, int], int]: What the homestead has of the ranch goods, the latest read of the order board
                and of Planner
        """
        from tasks.home.order_plan import OrderRecord
        from tasks.planner.model import plan_load
        stock = {}
        plan = plan_load(self.config)
        if plan is not None:
            stock.update({tuple(k): v for k, v in plan.stock.items() if tuple(k) in ranch_goods()})
        for key, amount in OrderRecord(self.config).amounts().items():
            if key in ranch_goods():
                stock[key] = amount
        return stock

    def ranch_wants(self):
        from tasks.planner.model import plan_load
        plan = plan_load(self.config)
        shortfall = {tuple(k): v for k, v in plan.shortfall().items()} if plan is not None else {}
        return ranch_wants(shortfall, needs_load(self.config), self.ranch_stock())

    def ranch_pool(self):
        """
        Returns:
            tuple[int, int]: Kibo on the ranch, places

        Pages:
            in: page_home_ranch_manage
        """
        used, _, total = OCR_RANCH_POOL.ocr_single_line(self.device.image)
        return used, total

    def ranch_box(self):
        """
        Returns:
            str: Name of the box in view, 奇波小屋1号
        """
        return OCR_RANCH_BOX.ocr_single_line(self.device.image)

    def ranch_box_next(self):
        """
        Show the next box of 奇波小屋.

        Pages:
            in: page_home_ranch_manage
            out: page_home_ranch_manage, the next box at its top
        """
        before = self.ranch_box()
        for _ in self.loop(timeout=10):
            if self.ranch_box() != before:
                # a look through the 20 boxes taps it 20 times on purpose, see DragList.drag()
                self.device.click_record_remove('RANCH_BOX_NEXT')
                break
            self.click_interval(RANCH_BOX_NEXT, interval=2)
        self.wait_until_stable(ClickButton(LABOUR_GRID, name='RANCH_GRID'))

    def ranch_tiles(self, view, species, on=True):
        """
        The kibo of the box in view.

        Args:
            view (str): 'top' or 'bottom'
            species (Iterable[int]): Species the free ones may be (the useful ones)
            on (bool): If the kibo on the ranch are asked for

        Returns:
            tuple[list[tuple[tuple[int, int], int]], list[tuple[tuple[int, int], int]]]:
                ((x, top), species) of the kibo on the ranch, of the free kibo of `species`
        """
        image = self.device.image
        assigned = [b.area[:2] for b in self.match_multi(LABOUR_ASSIGNED, search=LABOUR_GRID)]
        every = list(species_products())
        on_ranch, free = [], []
        rows = range(TOP_ROWS) if view == 'top' else range(BOTTOM_ROWS)
        for row in rows:
            for column in range(4):
                x, top = tile_center(row, column)
                if view == 'bottom':
                    top = BOTTOM_TOP - 97 * (BOTTOM_ROWS - 1 - row)
                if top + 92 > LABOUR_GRID[3] + 40:
                    continue
                pooled = any(abs(ax - (x - 44)) < 14 and abs(ay - (top + 3)) < 14 for ax, ay in assigned)
                if pooled and not on:
                    continue
                if pooled:
                    group = tile_species(image, x, top, every)
                    if group:
                        # of a sprite shared, the species the codex has
                        owned = [s for s in group if s in self.ranch_codex()]
                        on_ranch.append(((x, top), (owned or group)[0]))
                    continue
                # only the kibo on the ranch are wanted (HomeRanch.KeepCurrent on a full ranch)
                if not species:
                    continue
                # the sprite first, the tag only of a kibo that is asked for: 609 tags were read for one of them (12-23)
                group = [s for s in tile_species(image, x, top, species) if s in species]
                if group and not self.ranch_tile_busy(x, top):
                    free.append(((x, top), max(group, key=lambda s: kibo_value(s, self.ranch_wanted))))
        return on_ranch, free

    def ranch_tile_busy(self, x, top):
        """
        Returns:
            bool: If the tag under a kibo says it works (派驻中, JP 派遣中) or is in a squad
        """
        ocr = LabourTagOcr((x - 38, top + 64, x + 38, top + 92), name='OCR_RANCH_TAG')
        tag = ocr.ocr_single_line(self.device.image)
        return labour_tag_busy(tag) or any(word in tag for word in ('派驻', '派遣', '队'))  # cn-only: JP 派遣中

    def ranch_box_end(self):
        """
        Show the last rows of the box, bottom aligned. A box is shorter than two views: one drag that moves it is
        enough, the second is for one the game did not take.

        Pages:
            in: page_home_ranch_manage
        """
        for _ in range(2):
            if RANCH_GRID_DRAG.drag(self):
                break

    def ranch_scan(self, species, on=True):
        """
        Look through every box.

        Args:
            species (Iterable[int]): Species the free ones may be (the useful ones)
            on (bool): If the kibo on the ranch are asked for

        Returns:
            tuple[list[RanchKibo], list[RanchKibo]]: Kibo on the ranch, free kibo of `species`

        Pages:
            in: page_home_ranch_manage
            out: page_home_ranch_manage, the box it started at
        """
        ranch, free = [], []
        first = self.ranch_box()
        for box in range(BOXES_MAX):
            for view in ('top', 'bottom'):
                if view == 'bottom':
                    self.ranch_box_end()
                there, idle = self.ranch_tiles(view, species, on=on)
                ranch += [RanchKibo(s, box, tile, view) for tile, s in there]
                free += [RanchKibo(s, box, tile, view) for tile, s in idle]
            logger.attr('RanchBox', f'{box + 1}: {len(ranch)} on the ranch, {len(free)} free useful')
            self.ranch_box_next()
            self.ranch_boxes = box + 1
            # a name that is not read ends it at the number of 1.0
            if self.ranch_boxes >= BOXES and self.ranch_box() in (first, ''):
                break
        return ranch, free

    def ranch_goto(self, kibo, box):
        """
        Show the box and the part of it a kibo is in.

        Args:
            kibo (RanchKibo):
            box (int): Box in view

        Returns:
            int: Box in view
        """
        while box != kibo.box:
            self.ranch_box_next()
            box = (box + 1) % self.ranch_boxes
        if kibo.view == 'bottom':
            self.ranch_box_end()
        return box

    def ranch_card(self):
        """
        Returns:
            KiboSpecies | None: The kibo of the card shown
        """
        for _ in self.loop(timeout=3):
            if self.appear(RANCH_CARD):
                break
        else:
            return None
        text = OCR_RANCH_CARD.ocr_single_line(self.device.image).strip('·• ')
        return KiboSpecies.find_or_none(text)

    def ranch_tap(self, kibo, change):
        """
        Put a kibo on the ranch (change 1) or take it off (-1).

        Returns:
            bool: If the count of the ranch changed so
        """
        x, top = kibo.tile
        if change < 0:
            button = ClickButton((x - 44, top + 3, x - 30, top + 15), name='RANCH_OUT')
        else:
            button = ClickButton((x - 30, top + 20, x + 30, top + 60), name='RANCH_IN')
        used = self.ranch_pool()[0]
        timer = Timer(3, count=6).start()
        self.device.click(button)
        for _ in self.loop(skip_first=False):
            if self.ranch_pool()[0] == used + change:
                # A tap that changed the count is no click repeated on a stuck screen: a ranch filled with 13 kibo
                # left 13 RANCH_IN in the record and the next click of the task raised GameTooManyClickError (12-21)
                self.device.click_record_remove(button)
                return True
            # a kibo that is somewhere else asks first: never confirmed
            if self.appear(POPUP_CONFIRM):
                logger.warning(f'Ranch dialog, cancel: {OCR_LABOUR_DIALOG.ocr_dialog(self.device.image)}')
                self.handle_popup_cancel()
                return False
            if timer.reached():
                logger.warning(f'The tap on {kibo.name} did not change the ranch')
                return False

    def ranch_policy(self):
        """
        Returns:
            str: One of REPLACE_POLICIES, of this run
        """
        return ranch_policy(self.config.HomeRanch.Replace, home_coin_guide(self.config))

    def ranch_keep(self, ranch, record):
        """
        HomeRanch.KeepCurrent: keep the kibo on the ranch now as the player's, then turn it off.

        Args:
            ranch (list[RanchKibo]): Kibo on the ranch, read by ranch_scan()
            record (RanchRecord):
        """
        protected = protect_snapshot(ranch_protected(self.config.HomeRanch.Protected), ranch)
        text = protect_text(protected)
        logger.info(f'Kept on the ranch: {text!r}')
        self.config.HomeRanch.Protected = text
        # they are the player's now, not the ones APC put there
        record.mine = []
        self.config.HomeRanch.KeepCurrent = False

    def ranch(self):
        """
        Put idle kibo on the free places of the ranch for the goods wanted, see the module docstring.

        Returns:
            int: Kibo put on the ranch

        Pages:
            in: Any
            out: page_home_ranch_manage if the ranch was planned, else unchanged
        """
        record = RanchRecord(self.config)
        free = self.hub_chips.get('pasture', 0)
        guide = home_coin_guide(self.config)
        policy = self.ranch_policy()
        keep = bool(self.config.HomeRanch.KeepCurrent)
        swap = policy == 'any' or (policy == 'mine_only' and bool(record.mine))
        wants = self.ranch_wanted = {} if guide else self.ranch_wants()
        if guide:
            due = (free > 0 or swap) and record.day != server_day()
        else:
            due = record.due(wants, free, swap)
        # the kibo to keep are read at once
        if not due and not keep:
            return 0
        logger.attr('RanchWants', {k[1]: v for k, v in wants.items()})
        logger.attr('RanchReplace', policy)
        logger.hr('Home ranch', level=1)
        self.ui_ensure(page_home_ranch_manage)
        self.wait_until_stable(ClickButton(LABOUR_GRID, name='RANCH_GRID'))
        used, total = self.ranch_pool()
        logger.attr('RanchPool', f'{used}/{total}')
        if not keep and not swap and not 0 <= used < total:
            return 0
        useful = GUIDE_RANCH_SPECIES if guide else [s for s in species_products() if kibo_value(s, wants) > 0]
        # the coin guide fills free places with its own kibo: who is on the ranch matters to it if one may make way
        on = keep or not guide or policy != 'empty_only'
        ranch, candidates = self.ranch_scan(useful, on=on)
        logger.attr('Ranch', sorted(k.name for k in ranch))
        if on and len(ranch) < used:
            # a kibo whose sprite is not sure is never taken off, nor kept: it is not in `ranch`
            logger.warning(f'{used - len(ranch)} kibo on the ranch not recognised, they stay')
        if keep:
            self.ranch_keep(ranch, record)
        if on:
            record.mine = mine_on_ranch(record.mine, ranch)
        protected = ranch_protected(self.config.HomeRanch.Protected)
        removable = ranch_removable(ranch, policy, record.mine, protected)
        logger.attr('RanchProtected', {KiboSpecies.find(s).cn: n for s, n in protected.items()})
        if guide:
            plan = plan_guide(candidates, total - used, removable)
        else:
            plan = plan_ranch(wants, ranch, candidates, free=total - used, removable=removable)
        logger.attr('RanchAdd', [k.name for k in plan.add])
        logger.attr('RanchRemove', [k.name for k in plan.remove])
        added = 0
        box = 0
        for kibo in plan.remove:
            box = self.ranch_goto(kibo, box)
            if self.ranch_tap(kibo, -1):
                record.forget(kibo.species)
                ranch.remove(kibo)
            RANCH_GRID_DRAG.drag_to_start(self)
        # one at a time, planned again after each: a kibo that can not go (a squad asks to confirm, the card shows
        # another species) leaves its place to the next best one
        for _ in range(total):
            used = self.ranch_pool()[0]
            if guide:
                if not 0 <= used < total:
                    break
                plan = RanchPlan(add=candidates[:1])
            else:
                plan = plan_ranch(wants, ranch, candidates, free=total - used)
            if not plan.add:
                break
            kibo = plan.add[0]
            candidates.remove(kibo)
            box = self.ranch_goto(kibo, box)
            if self.ranch_tap(kibo, 1):
                species = self.ranch_card()
                if guide and (species is None or species.id not in GUIDE_RANCH_SPECIES):
                    logger.warning(f'Guide ranch placement could not verify {kibo.name}, undo the new placement')
                    if not self.ranch_tap(kibo, -1):
                        logger.error(f'New ranch placement at {kibo.tile} remains unconfirmed')
                        break
                elif not guide and species is not None and species.id != kibo.species and (
                        kibo_value(species.id, wants) <= 0):
                    # not the kibo the sprite said, and nothing wanted of it
                    logger.info(f'The card says {species.cn}, not {kibo.name}: take it off')
                    self.ranch_tap(kibo, -1)
                else:
                    if species is not None:
                        kibo.species = species.id
                    logger.info(f'On the ranch: {kibo.name}')
                    added += 1
                    ranch.append(kibo)
                    record.mine.append(kibo.species)
            RANCH_GRID_DRAG.drag_to_start(self)
        record.save(wants)
        logger.attr('RanchAdded', added)
        return added
