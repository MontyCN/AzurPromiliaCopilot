"""
劳作管理, the kibo who work at home.

The labour pool (劳作管理手册, used/places of the home level) is what the game sends to the buildings: a kibo of the
pool works by itself (自由派驻) at a building of one of its work types. A tap on a kibo of the grid on the left adds
it to the pool and shows its card (work type, score, talent); the grid filtered by a work type lists the kibo of
that type, best score of the type first. A kibo of a riding or battle squad, or on the ranch (放牧中), is never taken.

The plan fills the free places of the pool: the work type whose buildings have the fewest kibo for them first.
A full pool takes a better kibo in for the last one of its type when a free one ranks above it (scores are fixed at
catch or hatch, better kibo only come new), unless the one taken out is needed for another of its work types.
A work type with fewer kibo than places while another has more than its places gets one of them exchanged
(HomeLabour.Balance): 空铁矿场 stood without a worker for four days with 8 耕作 kibo for 2 places (12-18 .. 12-22).
"""
import re
import os
import time
from collections import Counter

import cv2
import numpy as np
from alasio.ext import env
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.home.labour.asset import (
    LABOUR_ASSIGNED, LABOUR_FILTER, LABOUR_FILTER_CHECK, LABOUR_FILTER_CONFIRM, LABOUR_FILTERED)
from module.base.button import ClickButton
from module.base.server_day import server_day, server_now
from module.base.words import has_any_word, has_word
from module.config.config_file import ConfigFile
from module.ocr.ocr import Digit, DigitCounter, Ocr
from tasks.base.page import page_home_building, page_home_labour
from tasks.home.base import home_coin_guide
from tasks.home.building import HomeBuildingList
from tasks.home.keywords import HomeBuilding, HomeLaborType

# The work types in the order of the NUM column of the page and of the filter popup
WORK_TYPES = (1, 2, 3, 4, 5, 6, 7, 9, 11)
# NUM column: kibo of the pool with each work type
NUM_Y0, NUM_PITCH = 200, 39.2
# Rows of the filter popup, in the order of WORK_TYPES
FILTER_ROWS = ((450, 231), (850, 231), (450, 285), (850, 285), (450, 340), (850, 340), (450, 394), (850, 394),
               (450, 449))
# The text of a confirm dialog, 提示 with 取消 and 确认
OCR_LABOUR_DIALOG = Ocr((300, 320, 980, 410), name='OCR_LABOUR_DIALOG')
OCR_LABOUR_CARD = Ocr((595, 150, 770, 175), name='OCR_LABOUR_CARD')
# "工种 0/9" of the filter popup, the types ticked
OCR_FILTER_COUNT = DigitCounter((278, 172, 320, 192), name='OCR_FILTER_COUNT')
# "22/29" under 劳作管理手册
OCR_LABOUR_POOL = DigitCounter((1075, 165, 1150, 184), name='OCR_LABOUR_POOL')
# The grid on the left: 4 columns, a row of tiles every 97 px; the scores of a kibo stack above its base
LABOUR_GRID = (20, 90, 420, 640)
TILE_X0, TILE_DX = 71, 96
TILE_Y0, TILE_DY = 95, 97
TILE_COLUMNS, TILE_ROWS = 4, 5
# Work types a full pool upgrades, in the order they limit the homestead most (浇水 waters every crop, 锻造 sets the
# quality of the forged gear, 燃火 and 手工 run the order chains, 照料 the hatcheries)
UPGRADE_ORDER = (6, 11, 1, 2, 9, 4, 5, 7, 3)
# Work types with so few kibo that a kibo having them is never taken out for another type
SCARCE = (6, 11)
# Tags under a kibo that is busy elsewhere: 放牧中 (ranch), 骑乘小队, 战斗小队, see LabourTagOcr
BUSY_TAGS = ('放牧中', '骑乘小队', '战斗小队', '小队')


class LabourTagOcr(Ocr):
    # The tag under a kibo read as one of BUSY_TAGS; raw reads seen: 共放收中 and 牧中 for 放牧中
    OCR_REPLACE = {'cn': [
        (r'^.*(放牧|牧中|收中).*$', '放牧中'),
        (r'^.*骑乘.*$', '骑乘小队'),
        (r'^.*战斗.*$', '战斗小队'),
        (r'^.*小队.*$', '小队'),
    ]}

# The button of a mine's page: 待派驻奇波 while no kibo is stationed there
OCR_STATION = Ocr((820, 560, 1135, 598), name='OCR_LABOUR_STATION')
STATION_EMPTY = '待派驻奇波'
# Hour of the server from which the mines are looked for if no chore passed them
WATCH_HOUR = 12

# 耕作小屋, a tab of its own beside the building list
FARM_HOUSE = 2017
GUIDE_STAFFED_QUEUES = frozenset({3023, 2024})  # 孵化桩, 锻造铺
# Stations that produce without a kibo (products.isNeedPet false) and gain nothing worth a place of the pool from one
# (工作台, 磨坊): not counted in the demand. A kibo only shortens the time (home_labor_efficiency.TimeReduct); the mill
# is not limited by time (a full queue of 4 x 100 flours is done in 7-20 min, HomeMill comes back hours later, crops and
# satiety limit it), and the game sends a spare 手工 kibo of the pool there by itself (自由派驻, 49% seen live)
SKIP_LABOUR_BUILDINGS = frozenset({1000, 2014})
_LABOUR_PRIORITY_RANK = {labor: idx for idx, labor in enumerate(UPGRADE_ORDER)}


def tile_center(row, column):
    return TILE_X0 + TILE_DX * column, TILE_Y0 + TILE_DY * row


def labour_demand(buildings, guide=False):
    """
    Args:
        buildings (iterable[HomeBuilding]): Building instances of the homestead (multi-copy buildings counted per copy)

    Returns:
        Counter: Work type -> places at essential buildings (excluding SKIP_LABOUR_BUILDINGS)
    """
    # every homestead has its 耕作小屋, not in the building list
    demand = Counter()
    for building in [HomeBuilding.find(FARM_HOUSE)] + [b for b in buildings if b.id != FARM_HOUSE]:
        if building.id in SKIP_LABOUR_BUILDINGS:
            continue
        if guide and building.queues == 4 and building.id not in GUIDE_STAFFED_QUEUES:
            continue
        # a production building one kibo of its first work type, a gathering one of its type, the farm one per job
        for labor, places in building.labor_places:
            if labor in WORK_TYPES:
                demand[labor] += places
    return demand


def labour_swap(tiles, busy):
    """
    In the grid filtered by a work type (best score of the type first), a free kibo above the last one of the pool
    is better than it.

    Args:
        tiles (list[tuple[int, int, bool]]): See HomeLabour.labour_tiles()
        busy (callable): (row, column) -> if the kibo is in a squad or on the ranch. A look at its tag takes 0.4 s, so
            only the ones above the last of the pool are asked, up to the first free one

    Returns:
        tuple[tuple[int, int], tuple[int, int]] | None: (tile to take out of the pool, tile to put in)
    """
    pooled = [i for i, (_, _, p) in enumerate(tiles) if p]
    if not pooled:
        return None
    last = pooled[-1]
    for row, column, p in tiles[:last]:
        if not p and not busy(row, column):
            return tiles[last][:2], (row, column)
    return None


def labour_next(demand, counts):
    """
    Returns:
        int | None: The work type to add a kibo of: the one with the fewest kibo for its places,
            breaking ties by essential work-type priority (UPGRADE_ORDER)
    """
    short = [
        (counts.get(t, 0) - places, counts.get(t, 0) / places, _LABOUR_PRIORITY_RANK.get(t, 99), t)
        for t, places in demand.items() if places > 0
    ]
    if not short:
        return None
    return min(short)[3]


def labour_move(demand, counts, tried=()):
    """
    Which work type of a full pool gets a kibo, and which ones can give one.

    Args:
        demand (dict[int, int]): Work type -> places at all buildings (labour_demand without the coin guide: the
            workers of the benches are no surplus in it)
        counts (dict[int, int]): Work type -> kibo of the pool with it
        tried (Container[int]): Work types that got none already

    Returns:
        tuple[int, list[int]] | None: (type short of a kibo, types with more kibo than places, the most first)
    """
    short = {t: n for t, n in demand.items() if n > 0 and counts.get(t, 0) < n and t not in tried}
    spare = {t: counts[t] - demand.get(t, 0) for t in counts if counts[t] > demand.get(t, 0) and t not in SCARCE}
    if not short or not spare:
        return None
    return labour_next(short, counts), sorted(spare, key=lambda t: (-spare[t], -_LABOUR_PRIORITY_RANK.get(t, 99)))


# Texts of the confirm dialogs of 劳作管理 seen live and known to only move a kibo between work places at home.
# Empty until one is captured: every dialog is cancelled. Never added: the one of a kibo of a combat squad
# (战斗编队, the owner 2026-12-03: confirming it took 浮云 out of the squad).
SAFE_DIALOGS = ()
NEVER_DIALOGS = ('编队', '队伍', '小队', '轮盘', '牧场', '装备')
# 当前奇波在坐骑编队中，是否确认切换 (seen live, \"坐骑\" read as \"坐猜\"), 奇波正在装备中，是否确认派驻？ (game text)
SQUAD_DIALOG_WORDS = ('编队', '装备', '小队', '队伍')


def labour_tag_busy(text):
    """
    Args:
        text (str): Tag under a kibo of the grid

    Returns:
        bool: If it is one of a squad or of the ranch, in either language (JP: 騎乗チーム; the tag of the ranch has no
            text in the JP tables, 放牧 and 牧場 are taken)
    """
    return text in BUSY_TAGS or has_any_word(text, '小队') or any(word in text for word in ('放牧', '牧場'))


def labour_dialog_safe(text):
    """
    Args:
        text (str): Text of a confirm dialog of 劳作管理

    Returns:
        bool: If it is one of SAFE_DIALOGS
    """
    text = text.replace(' ', '')
    if has_any_word(text, *NEVER_DIALOGS):
        return False
    return any(safe in text for safe in SAFE_DIALOGS)


def save_labour(config, demand, counts, unstaffed=()):
    """
    The places of each work type at the buildings and the kibo of the pool with it, for the egg plan of the codex
    track: config/<config>.labour.json {"version": 1, "time": <unix seconds>, "types": {"6": {"name": "浇水",
    "places": 1, "pool": 2}, ...}, "unstaffed": ["空铁矿场"]}
    """
    if config.is_template_config:
        return
    types = {}
    for labor in WORK_TYPES:
        types[str(labor)] = {'name': HomeLaborType.find(labor).cn, 'places': int(demand.get(labor, 0)),
                             'pool': int(counts.get(labor, 0))}
    ConfigFile(config, 'labour').save({'time': int(time.time()), 'types': types, 'watched': server_day(),
                                       'unstaffed': [b.cn for b in unstaffed]})


class HomeLabour(HomeBuildingList):
    def labour_remember_equipped(self, tile, name):
        labor = next((t for t in WORK_TYPES if HomeLaborType.find(t).cn == name), 0)
        for _ in self.loop(skip_first=False, timeout=2):
            if not self.appear(POPUP_CONFIRM):
                break
        signature = self.labour_tile_signature(*tile)
        if not signature:
            return
        equipped = self.labour_equipped()
        equipped.add(f'{labor}:{signature}')
        self.config.HomeLabour.Equipped = ','.join(sorted(equipped))
        logger.info(f'The kibo of {name} at {tile} ({signature}) is in a squad, skipped from now on')

    def labour_dialog_capture(self):
        """
        Keep a screenshot of an unknown dialog, UID and nickname masked, to learn it: log/labour_dialog_<time>.webp
        """
        from alasio.base.image.imfile import image_save
        from module.base.private import privacy_mask
        file = os.path.join(str(env.PROJECT_ROOT), 'log', f'labour_dialog_{int(time.time())}.webp')
        image_save(file, privacy_mask(self.device.image))
        logger.info(f'Saved {file}')

    def labour_upgrade_due(self):
        """
        Returns:
            bool: If swapping is on and the full pool has not been checked for better kibo today.
                Off by default: the grid lists a type by its own order, not always by the score of the type, and
                kibo with several types were swapped out for one type and back for another (live 2026-12-03)
        """
        return self.config.HomeLabour.Swap and self.config.HomeLabour.UpgradeDay != server_day()

    def labour_pool(self):
        """
        Returns:
            tuple[int, int]: Kibo in the pool, places
        """
        used, _, total = OCR_LABOUR_POOL.ocr_single_line(self.device.image)
        return used, total

    def labour_counts(self):
        """
        Returns:
            dict[int, int]: Work type -> kibo of the pool with it (NUM column)
        """
        out = {}
        for i, labor in enumerate(WORK_TYPES):
            y = round(NUM_Y0 + NUM_PITCH * i)
            out[labor] = Digit((1222, y - 10, 1246, y + 10), name='OCR_LABOUR_NUM').ocr_single_line(self.device.image)
        return out

    def labour_tile_busy(self, row, column):
        """
        Args:
            row (int):
            column (int):

        Returns:
            bool: If the tag under a kibo says it rides, fights or is on the ranch. Read twice, a missed tag
                would take a kibo off the ranch.
        """
        x, top = tile_center(row, column)
        image = self.device.image
        texts = [LabourTagOcr((x - 34, top + 64, x + 34, top + 92), name='OCR_LABOUR_TAG').ocr_single_line(image)]
        wide = LabourTagOcr((x - 38, top + 50, x + 38, top + 96), name='OCR_LABOUR_TAG')
        texts += [r.ocr_text for r in wide.detect_and_ocr(image)]
        return any(labour_tag_busy(text) for text in texts)

    def labour_tile_signature(self, row, column):
        """
        Returns:
            str: The scores drawn on a tile, e.g. '30-30', to know a kibo again in later runs
        """
        x, top = tile_center(row, column)
        # the digits are 9 px high: at their own size nearly every single score was missed, enlarged all are read
        crop = self.device.image[top + 15:top + 95, x - 16:x + 22]
        crop = cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        crop = cv2.copyMakeBorder(crop, 20, 20, 30, 30, cv2.BORDER_REPLICATE)
        ocr = Ocr((x - 16, top + 15, x + 22, top + 95), name='OCR_LABOUR_SCORES')
        results = ocr.detect_and_ocr(crop, direct_ocr=True)
        digits = [re.sub(r'\D', '', r.ocr_text) for r in sorted(results, key=lambda r: r.box[1])]
        return '-'.join(d for d in digits if d)

    def labour_equipped(self):
        """
        Returns:
            set[str]: Signatures of kibo found in a squad (坐骑编队, 战斗编队 ...), skipped by every pick
        """
        return {s for s in self.config.HomeLabour.Equipped.split(',') if s}

    def labour_tiles(self):
        """
        The kibo in view of the grid, in its order.

        Returns:
            list[tuple[int, int, bool]]: (row, column, in the pool)
        """
        image = self.device.image
        gray = image.astype(np.int16).mean(axis=2)
        assigned = [b.area[:2] for b in self.match_multi(LABOUR_ASSIGNED, search=LABOUR_GRID)]
        tiles = []
        for row in range(TILE_ROWS):
            for column in range(TILE_COLUMNS):
                x, top = tile_center(row, column)
                # the dark score bars of a kibo
                band = gray[top + 25:top + 92, x - 30:x + 30]
                if (band < 100).mean() < 0.18:
                    continue
                pooled = any(abs(ax - (x - 44)) < 14 and abs(ay - (top + 3)) < 14 for ax, ay in assigned)
                tiles.append((row, column, pooled))
        return tiles

    def labour_filter(self, labor):
        """
        Show the kibo of a work type only.

        Pages:
            in: page_home_labour, no filter
            out: page_home_labour, the grid filtered
        """
        row = FILTER_ROWS[WORK_TYPES.index(labor)]
        tick = ClickButton((row[0] - 150, row[1] - 15, row[0] + 150, row[1] + 15), name=f'LABOUR_FILTER_{labor}')
        for _ in self.loop(skip_first=False):
            if self.appear(LABOUR_FILTERED):
                break
            if self.appear(LABOUR_FILTER_CHECK):
                # "工种 1/9" once the type is ticked; a tap while the popup slides in is lost
                ticked, _, _ = OCR_FILTER_COUNT.ocr_single_line(self.device.image)
                if ticked != 1:
                    self.click_interval(tick, interval=2)
                    continue
                if self.appear_then_click(LABOUR_FILTER_CONFIRM, interval=2):
                    continue
                continue
            if self.appear_then_click(LABOUR_FILTER, interval=3):
                continue
        self.wait_until_stable(ClickButton(LABOUR_GRID, name='LABOUR_GRID'))

    def labour_filter_clear(self):
        """
        Pages:
            in: page_home_labour
            out: page_home_labour, no filter
        """
        for _ in self.loop(skip_first=False):
            if not self.appear(LABOUR_FILTERED) and self.appear(LABOUR_FILTER):
                break
            if self.appear_then_click(LABOUR_FILTERED, interval=2):
                continue

    def labour_add(self, labor):
        """
        Add the best kibo of a work type that is free to the pool.

        Returns:
            bool: If one was added

        Pages:
            in: page_home_labour, no filter
            out: page_home_labour, no filter
        """
        name = HomeLaborType.find(labor).cn
        self.labour_filter(labor)
        used, total = self.labour_pool()
        free = self.labour_free(labor)
        added = False
        if not free:
            logger.info(f'No free kibo of {name}')
        # a kibo that is somewhere else asks to confirm (seen: a crowned 浇水 30 照料 30), the dialog is cancelled
        # unless known to be safe, then the next free one is tried
        for row, column in free:
            added = self.labour_tile_tap((row, column), 1, name)
            if added:
                card = OCR_LABOUR_CARD.ocr_single_line(self.device.image)
                logger.info(f'Labour pool {used + 1}/{total}: {card} for {name}')
                break
        self.labour_filter_clear()
        return added

    def labour_tile_tap(self, tile, change, name):
        """
        Tap a kibo of the grid, its minus to take it out of the pool, its body to put it in.

        Args:
            tile (tuple[int, int]): (row, column)
            change (int): The change of the pool counter the tap makes, -1 or 1

        Returns:
            bool: If the pool counter changed so
        """
        row, column = tile
        x, top = tile_center(row, column)
        if change < 0:
            # the minus at the top left of a pooled kibo, where LABOUR_ASSIGNED is found
            button = ClickButton((x - 44, top + 3, x - 30, top + 15), name=f'LABOUR_OUT_{row}_{column}')
        else:
            button = ClickButton((x - 30, top + 20, x + 30, top + 60), name=f'LABOUR_TILE_{row}_{column}')
        used = self.labour_pool()[0]
        timer = Timer(3, count=6).start()
        self.device.click(button)
        for _ in self.loop(skip_first=False):
            if self.labour_pool()[0] == used + change:
                return True
            # a dialog on the way: only the texts seen and known to be safe are confirmed, anything else is
            # cancelled (it may take a kibo out of a squad, a team, the ranch or the duel team)
            if self.appear(POPUP_CONFIRM):
                text = OCR_LABOUR_DIALOG.ocr_dialog(self.device.image)
                if labour_dialog_safe(text):
                    logger.info(f'Labour dialog, confirm: {text}')
                    if self.handle_popup_confirm():
                        timer.reset()
                        continue
                else:
                    logger.warning(f'Labour dialog not known to be safe, cancel: {text}')
                    if has_any_word(text, *SQUAD_DIALOG_WORDS):
                        # a kibo of a squad: skipped from now on, the next candidate takes the place
                        self.handle_popup_cancel()
                        self.labour_remember_equipped(tile, name)
                    else:
                        self.labour_dialog_capture()
                        self.handle_popup_cancel()
                    return False
            if timer.reached():
                logger.warning(f'{name}: the tap on {tile} did not change the pool')
                return False

    def labour_upgrade(self, labor, demand):
        """
        With the pool full: put a free kibo of a work type in for the last one of the pool it ranks above,
        unless the one taken out is needed for another of its work types.

        Args:
            labor (int): Work type
            demand (dict[int, int]): Work type -> places at the buildings

        Returns:
            bool: If swapped

        Pages:
            in: page_home_labour, no filter
            out: page_home_labour, no filter
        """
        name = HomeLaborType.find(labor).cn
        self.labour_filter(labor)
        swap = labour_swap(self.labour_tiles(), self.labour_tile_busy)
        done = False
        if swap is not None:
            out, new = swap
            logger.info(f'A free kibo of {name} at {new} ranks above {out} of the pool, swap them')
            before = self.labour_counts()
            if self.labour_tile_tap(out, -1, name):
                after = self.labour_counts()
                # the NUM column tells the other work types of the one taken out
                lost = [t for t in before if after.get(t, 0) < before[t] and t != labor]
                needed = [t for t in lost if after.get(t, 0) < demand.get(t, 0) or t in SCARCE]
                if needed:
                    logger.info(f'It is needed for {[HomeLaborType.find(t).cn for t in needed]}, keep it')
                    self.labour_tile_tap(out, 1, name)
                else:
                    done = self.labour_tile_tap(new, 1, name)
                    if not done:
                        # never leave the place empty: the one taken out goes back
                        self.labour_tile_tap(out, 1, name)
        self.labour_filter_clear()
        return done

    def labour_free(self, labor, limit=3):
        """
        Args:
            labor (int): Work type
            limit (int): Stop after so many, each one asked for its tag takes 0.4 s

        Returns:
            list[tuple[int, int]]: Tiles of the kibo of a work type that can join the pool, best score first

        Pages:
            in: page_home_labour, filtered by the type
        """
        equipped = self.labour_equipped()
        free = []
        for row, column, pooled in self.labour_tiles():
            if len(free) >= limit:
                break
            if pooled or self.labour_tile_busy(row, column):
                continue
            if equipped and f'{labor}:{self.labour_tile_signature(row, column)}' in equipped:
                continue
            free.append((row, column))
        return free

    def labour_exchange(self, short, spare, demand):
        """
        With the pool full: take the last kibo of a work type with more than its places out, one no other of its work
        types needs, and put a free one of the type that is short in.

        Args:
            short (int): Work type with fewer kibo than places
            spare (int): Work type with more
            demand (dict[int, int]): Work type -> places at all buildings

        Returns:
            bool: If exchanged; the pool is as before otherwise

        Pages:
            in: page_home_labour, no filter
            out: page_home_labour, no filter
        """
        name = HomeLaborType.find(spare).cn
        full = self.labour_pool()[0]
        self.labour_filter(spare)
        out = None
        pooled = [(r, c) for r, c, p in self.labour_tiles() if p]
        for tile in pooled[::-1][:3]:
            before = self.labour_counts()
            if not self.labour_tile_tap(tile, -1, name):
                break
            out = tile
            after = self.labour_counts()
            needed = [t for t in before if after.get(t, 0) < before[t] and after.get(t, 0) < demand.get(t, 0)]
            if not needed:
                break
            logger.info(f'It is needed for {[HomeLaborType.find(t).cn for t in needed]}, keep it')
            if not self.labour_tile_tap(tile, 1, name):
                break
            out = None
        else:
            needed = []
        self.labour_filter_clear()
        if out is not None and not needed and self.labour_add(short):
            logger.info(f'One kibo of {name} made place for one of {HomeLaborType.find(short).cn}')
            return True
        self.labour_put_back(out, spare, full)
        return False

    def labour_put_back(self, tile, labor, full):
        """
        Give a kibo taken out of the pool its place back, never leave the place empty: twice the same kibo, then any
        free one of its type.

        Args:
            tile (tuple[int, int] | None): Its tile in the grid filtered by `labor`
            labor (int): Work type
            full (int): Kibo of the pool before it was taken out

        Returns:
            bool: If the pool has as many kibo as before

        Pages:
            in: page_home_labour, no filter
            out: page_home_labour, no filter
        """
        name = HomeLaborType.find(labor).cn
        for _ in range(2):
            if tile is None or self.labour_pool()[0] >= full:
                break
            self.labour_filter(labor)
            self.labour_tile_tap(tile, 1, name)
            self.labour_filter_clear()
        if self.labour_pool()[0] < full:
            self.labour_add(labor)
        used, total = self.labour_pool()
        if used < full:
            logger.warning(f'Labour pool {used}/{total}, {full} before: a place of {name} stays empty, the next run '
                           f'fills it')
        return used >= full

    def labour_balance(self, demand):
        """
        With the pool full: exchange kibo of the work types with more than their places for the types that have fewer.

        Args:
            demand (dict[int, int]): Work type -> places at all buildings

        Returns:
            int: Kibo exchanged

        Pages:
            in: page_home_labour, no filter
            out: page_home_labour, no filter
        """
        done = 0
        tried = set()
        for _ in range(6):
            move = labour_move(demand, self.labour_counts(), tried)
            if move is None:
                break
            short, spare = move
            logger.attr('LabourShort', HomeLaborType.find(short).cn)
            self.labour_filter(short)
            free = self.labour_free(short)
            self.labour_filter_clear()
            if not free:
                logger.info(f'No free kibo of {HomeLaborType.find(short).cn}')
                tried.add(short)
                continue
            if any(self.labour_exchange(short, t, demand) for t in spare[:2]):
                done += 1
            else:
                tried.add(short)
        return done

    def labour(self):
        """
        Fill the free places of the labour pool, the work types the buildings are short of first.

        Returns:
            int: Kibo added

        Pages:
            in: Any
            out: page_home_labour
        """
        logger.hr('Home labour', level=1)
        buildings = self.building_inventory()
        guide = home_coin_guide(self.config)
        demand = labour_demand(buildings, guide=guide)
        logger.attr('LabourDemand', {HomeLaborType.find(t).cn: n for t, n in demand.items()})
        self.ui_ensure(page_home_labour)
        self.wait_until_stable(ClickButton(LABOUR_GRID, name='LABOUR_GRID'))
        if self.appear(LABOUR_FILTERED):
            self.labour_filter_clear()
        added = 0
        tried = set()
        for _ in range(12):
            used, total = self.labour_pool()
            if total <= 0 or used >= total:
                logger.info(f'Labour pool {used}/{total}')
                if total > 0 and self.config.HomeLabour.Balance:
                    added += self.labour_balance(labour_demand(buildings))
                # a full pool takes better kibo in for weaker ones, the most wanted work types first, once a day
                if self.labour_upgrade_due():
                    for labor in UPGRADE_ORDER:
                        if demand.get(labor):
                            added += self.labour_upgrade(labor, demand)
                    self.config.HomeLabour.UpgradeDay = server_day()
                break
            counts = self.labour_counts()
            logger.attr('LabourCounts', {HomeLaborType.find(t).cn: n for t, n in counts.items()})
            labor = labour_next({t: n for t, n in demand.items()
                                 if t not in tried and (not guide or counts.get(t, 0) < n)}, counts)
            if labor is None:
                break
            if self.labour_add(labor):
                added += 1
            else:
                tried.add(labor)
        counts = self.labour_counts()
        unstaffed = self.labour_unstaffed(self.building_idle)
        save_labour(self.config, demand, counts, unstaffed)
        return added

    def labour_watch_due(self):
        """
        Returns:
            bool: If the gathering buildings were not looked at today. labour() does not run with a full pool and Swap
                off, the very case that hid a mine without a kibo. The chores that go down the building list read
                their ribbons on the way, so it waits for them until WATCH_HOUR: a look of its own took 340 s on a
                slow host (12-22)
        """
        if self.config.is_template_config:
            return False
        if ConfigFile(self.config, 'labour').load().get('watched') == server_day():
            return False
        layout = self.building_layout()
        wanted = set(layout.gatherers())
        if wanted and not wanted - set(layout.gatherers_today()):
            return True
        return server_now().hour >= WATCH_HOUR

    def labour_watch(self):
        """
        Look for gathering buildings without a kibo, once a game day. Nothing is assigned.

        Returns:
            list[HomeBuilding]: See labour_unstaffed()

        Pages:
            in: Any
            out: page_home_building if it had to look, else unchanged
        """
        logger.hr('Home labour', level=2)
        idle = [HomeBuilding.find(ident) for ident, state in self.building_gatherers().items() if state]
        unstaffed = self.labour_unstaffed(idle)
        # the places and the pool stay as labour() wrote them
        file = ConfigFile(self.config, 'labour')
        file.save({**file.load(), 'watched': server_day(), 'unstaffed': [b.cn for b in unstaffed]})
        return unstaffed

    def labour_unstaffed(self, idle):
        """
        Look into the gathering buildings the list showed as 空闲中 and warn about the ones without a kibo: the pool
        is full or has nobody for them, and what they bring is missed (空铁矿 of 12-18 to 12-22). One with a kibo is
        idle because its store is full.

        Args:
            idle (iterable[HomeBuilding]):

        Returns:
            list[HomeBuilding]: The ones without a kibo

        Pages:
            in: Any
            out: page_home_building if it looked into one
        """
        empty = []
        for building in idle:
            self.building_list_open()
            tile = self.building_find(building)
            if tile is None:
                continue
            for _ in self.loop(skip_first=False, timeout=8):
                if self.ui_page_appear(page_home_building):
                    self.click_interval(tile, interval=3)
                    continue
                if has_word(OCR_STATION.ocr_single_line(self.device.image), STATION_EMPTY):
                    empty.append(building)
                    break
            else:
                logger.info(f'{building.cn} is idle with a kibo in it, its store may be full')
            self.ui_ensure(page_home_building)
        for building in empty:
            logger.warning(f'No kibo works in {building.cn}: it brings nothing until one is sent there '
                           f'(劳作管理, or HomeLabour.Balance)')
        return empty
