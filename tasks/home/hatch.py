import re

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CANCEL, POPUP_CONFIRM
from assets.home.hatch.asset import (
    HATCH_CARD_SHORT, HATCH_CARDS_CHECK, HATCH_CARDS_USE, HATCH_COLLECT, HATCH_EGG, HATCH_IDLE, HATCH_NEST,
    HATCH_READY, HATCH_SLOTTED, HATCH_START, HATCH_TILE, SHOWCASE_CLOSE)
from module.base.button import ClickButton
from module.base.lang import game_lang
from module.base.words import has_word
from module.ocr.keyword import normalize
from module.ocr.ocr import Digit, Ocr
from tasks.base.page import HATCH_CARDS_CLOSE, page_home_building, page_home_hatch
from tasks.codex.keywords import CodexEntry
from tasks.codex.plan import egg_rank, hatch_card, labour_order
from tasks.codex.record import CodexRecord
from tasks.home.building import BUILDING_LIST, HomeBuildingList
from tasks.home.keywords import HomeBuilding
from tasks.kibo.card import CARDS
from tasks.kibo.keywords import KiboEgg, KiboSpecies
from tasks.kibo.shiny import ShinyRecord, is_shiny_name
from tasks.kibo.stock import CardStockRecord

# 孵化桩. A 高级孵化桩 has a name that ends the same
HATCHERY = HomeBuilding.find(3023)
# Name of the building on its panel, "孵化桩"
OCR_HATCH_NAME = Ocr((100, 122, 330, 156), name='OCR_HATCH_NAME')
# A full or locked kibo house refuses collection with a short toast above the queue.
OCR_HATCH_TOAST = Ocr((395, 107, 885, 142), name='OCR_HATCH_TOAST')
# Question of a 提示 dialog
# The JP text wraps to a second line, 今回の孵化には…消費します。孵化を確定しますか？
OCR_POPUP_TEXT = Ocr((280, 315, 1000, 376), name='OCR_POPUP_TEXT')
# Name of the selected egg on the card at the right, e.g. 普通奇波蛋·火
OCR_EGG_TITLE = Ocr((862, 144, 1010, 172), name='OCR_EGG_TITLE')
# Name of a hatched kibo on its showcase, e.g. 火花雀
OCR_SHOWCASE_NAME = Ocr((128, 64, 330, 100), name='OCR_SHOWCASE_NAME')
# Rows of the hatching queue of one hatchery
HATCH_ROWS = 4
# Tiles of the building list: three columns, numbered row by row; the NO.x labels 289 px and 255 px apart
LIST_COLUMNS = 3
LIST_COLUMN_DX, LIST_ROW_DY = 289, 255
# A NO.x label, NU.8 / N0.8 are misreads of it
LABEL_NUMBER = re.compile(r'^N[OU0]\.?(\d+)$')
# The queue rows of a hatchery, its fingerprint
OCR_HATCH_QUEUE = Ocr((150, 370, 345, 645), name='OCR_HATCH_QUEUE')
# Rank of an egg whose label cannot be read: after every egg that can
UNKNOWN_EGG = (9,)
# The pill over the nest of an egg in the queue of a hatchery: green 孵化中 (the one hatching, a hatchery hatches
# one egg at a time) and orange 队列中 (waiting). Their colours: the text is too thin to match as a template, a
# sub-pixel shift of the pill drops it to 0.74 (live)
BADGE_COLORS = ((100, 145, 55), (240, 165, 75))
# The card on the egg card at the right: a tap opens the card chooser 选择使用的星结卡
HATCH_CARD_SWAP = ClickButton((906, 206, 946, 266), name='HATCH_CARD_SWAP')
# 去调整 of the dialog 原本选定的星结卡已在游戏中被用尽, where the 确认 of other dialogs is
POPUP_ADJUST = ClickButton((765, 447, 990, 477), name='POPUP_ADJUST')
# Card chooser: the kinds weakest first (tasks/kibo/card.CARDS), a tile every 121.5 px with the count under it;
# white, green and blue are the first five and always in view
CARD_TILE_X0, CARD_TILE_DX = 357, 121.5
CARD_TILES = 5
# Name of the card selected in the chooser, e.g. 奇特的星结卡 (every name has six characters, a magnifier follows)
OCR_CARD_NAME = Ocr((234, 356, 360, 390), name='OCR_CARD_NAME')


def card_tile(index):
    """
    Returns:
        tuple[ClickButton, tuple]: The tile of the card kind at `index` in the chooser and the area of its count
    """
    x = round(CARD_TILE_X0 + CARD_TILE_DX * index)
    return ClickButton((x - 40, 230, x + 40, 300), name=f'HATCH_CARD_{index}'), (x - 35, 309, x + 35, 333)


def area_overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def egg_candidates(text):
    """
    Eggs a label of the egg grid can be. The grid cuts a long name to five characters (普通的恩赞...): a cut
    label is every egg whose name starts with it, eggs of one family that rank alike.

    Args:
        text (str): OCR of the label, the decoration in front of it reads as dots

    Returns:
        list[KiboEgg]:
    """
    text = text.strip()
    name = normalize(text)
    if not name:
        return []
    if text.endswith(('..', '…')):
        return [e for e in KiboEgg.instances.values()
                if any(normalize(n).startswith(name) for n in (e.cn, e.jp) if n)]
    found = KiboEgg.find_all(text)
    if found:
        return found
    egg = KiboEgg.find_ocr(text)
    return KiboEgg.find_all(egg.cn) if egg is not None else []


class HomeHatch(HomeBuildingList):
    # Set for the rest of the run when the default 星结卡 is used up or no egg is left to start
    hatch_cards_out = False
    hatch_collect_blocked = False
    hatch_eggs_out = False
    # The codex record of this run: which species the account lacks (tasks/codex)
    _hatch_codex = None
    # Work types by need, from the labour file of HomeLabour (tasks/codex/plan.labour_order)
    _hatch_labour = None
    _hatch_card_stock = None
    _hatch_egg_priority = None

    def hatch_egg_priority(self):
        if self._hatch_egg_priority is None:
            from tasks.kibo_planner.model import kibo_plan_hints

            raw = kibo_plan_hints(self.config).get('egg_priority') or {}
            self._hatch_egg_priority = {int(k): float(v) for k, v in raw.items() if float(v) > 0}
        return self._hatch_egg_priority or None

    def hatch_card_stock(self):
        if self._hatch_card_stock is None:
            self._hatch_card_stock = CardStockRecord.for_config(self.config)
        return self._hatch_card_stock

    def hatch_codex(self):
        """
        Returns:
            CodexRecord: Loaded once a run
        """
        if self._hatch_codex is None:
            self._hatch_codex = CodexRecord.for_config(self.config.config_name)
        return self._hatch_codex

    def hatch_labour(self):
        """
        Returns:
            tuple[int, ...]: Work types by need, loaded once a run
        """
        if self._hatch_labour is None:
            self._hatch_labour = labour_order(self.config.config_name)
        return self._hatch_labour

    def hatch_showcase_note(self):
        """
        The showcase of a hatched kibo: put its species into the codex record, the codex shows it now
        (a new one says 该奇波图鉴已解锁). A special one (异色 / 闪光 / 星彩, about one egg in 130) is recorded and
        announced.

        Returns:
            KiboSpecies | None:
        """
        name = OCR_SHOWCASE_NAME.ocr_single_line(self.device.image)
        if is_shiny_name(name):
            self.hatch_special(name)
        species = KiboSpecies.find_ocr(name, candidates=[e.species_keyword for e in CodexEntry.instances.values()])
        if species is None:
            return None
        record = self.hatch_codex()
        if record.add(species):
            logger.info(f'New in the codex: {species.cn}')
            record.save()
            self.config.KiboCodex.set(len(record.collected), len(CodexEntry.instances))
        return species

    def hatch_special(self, name):
        """
        A special kibo came out of an egg: kept in the record of the special kibo, on the dashboard, sent as a push.

        Args:
            name (str): Its name as read, 异色火花雀
        """
        from module.notify import notify_shiny
        from tasks.combat.boss_catch import mask_and_save_boss_screenshot
        screenshot = mask_and_save_boss_screenshot(self.device.image, prefix='shiny_hatched')
        record = ShinyRecord.for_config(self.config)
        record.add('hatched', name, screenshot=screenshot)
        record.save()
        self.config.KiboShinyCaught.add()
        notify_shiny(self.config, label=name, plane='孵化桩', action='已孵出并放入奇波小屋', screenshot=screenshot)

    def hatch_tiles(self):
        """
        The hatcheries in view: by the egg on their nest, the name is hidden under a bubble when eggs
        have hatched; and by the name, for a hatchery the template does not know.

        Returns:
            list[tuple[ClickButton, str]]: Tiles and the text of their state ribbon (待收取, 空闲中, ...),
                from top to bottom

        Pages:
            in: page_home_building
        """
        tiles = [ClickButton(result.area, name='HATCH_TILE')
                 for result in self.match_multi(HATCH_TILE, search=BUILDING_LIST)]
        target = normalize(HATCHERY.cn)
        names = self.building_names()
        # the NO.x labels of the view, for a hatchery whose own label is hidden
        self.hatch_list_labels = []
        for result in names:
            found = LABEL_NUMBER.match(result.ocr_text.replace(' ', ''))
            if found:
                self.hatch_list_labels.append((int(found.group(1)), result.box[:2]))
        for result in names:
            if not normalize(result.ocr_text).endswith(target):
                continue
            # the building is drawn under its name
            x1, y1 = result.box[:2]
            sprite = (x1 + 55, y1 + 67, x1 + 104, y1 + 116)
            if sprite[3] < BUILDING_LIST[3] and not any(area_overlap(sprite, t.area) for t in tiles):
                tiles.append(ClickButton(sprite, name='HATCH_TILE'))
        out = []
        for tile in sorted(tiles, key=lambda t: t.area[1]):
            x1, y1 = tile.area[:2]
            if y1 + 86 > BUILDING_LIST[3]:
                # ribbon cut by the end of the view, the tile is whole after the next drag
                continue
            if y1 - 96 < BUILDING_LIST[1]:
                # its NO.x is above the view: the list went down past it, it was whole in the view before
                # (production 12-03: read as NO.0, NO.11 visited twice)
                continue
            state = Ocr((x1 - 10, y1 + 56, x1 + 85, y1 + 86), name='OCR_HATCH_STATE').ocr_single_line(
                self.device.image)
            out.append((tile, state))
        return out

    def hatch_tile_number(self, tile):
        """
        The number of a hatchery in the building list, NO.11 above its name. A label hidden under a bubble (NO.18 on
        12-04: neither its NO.x nor its name read) is told by its place in the list: the tiles are numbered row by
        row in three columns, a readable label of the view gives the others.

        Returns:
            int: The number, 0 if neither its label nor any label of the view can be read
        """
        x1, y1 = tile.area[:2]
        text = Ocr((x1 - 62, y1 - 96, x1 + 24, y1 - 60), name='OCR_HATCH_NUMBER').ocr_single_line(self.device.image)
        # a NO.x, not a digit of the bubble over it
        found = LABEL_NUMBER.match(text.replace(' ', ''))
        if found:
            return int(found.group(1))
        # where the label of this tile would start
        x, y = x1 - 52, y1 - 86
        best = None
        for number, (lx, ly) in getattr(self, 'hatch_list_labels', []):
            col = round((x - lx) / LIST_COLUMN_DX)
            row = round((y - ly) / LIST_ROW_DY)
            column = (number - 1) % LIST_COLUMNS + col
            if not 0 <= column < LIST_COLUMNS:
                continue
            guess = number + LIST_COLUMNS * row + col
            if best is None or abs(row) < best[0]:
                best = (abs(row), guess)
        if best is None:
            return 0
        logger.info(f'Hatchery label hidden, NO.{best[1]} by its place in the list')
        return best[1]

    def hatch_ready_rows(self):
        return len(self.match_multi(HATCH_READY, search=None))

    def hatch_idle_rows(self):
        return len(self.match_multi(HATCH_IDLE, search=None))

    def hatch_open(self, tile):
        """
        Pages:
            in: page_home_building
            out: page_home_hatch, the queue settled
        """
        for _ in self.loop(skip_first=False):
            if self.ui_page_appear(page_home_hatch):
                break
            if self.ui_page_appear(page_home_building):
                timer = self.get_interval_timer(tile, interval=3)
                if timer.reached():
                    self.device.click(tile)
                    timer.reset()
                continue
            if self.ui_additional():
                continue
        # the rows fade in with the panel
        self.wait_until_stable(ClickButton((150, 370, 345, 645), name='HATCH_QUEUE'))
        logger.attr('Hatchery', OCR_HATCH_NAME.ocr_single_line(self.device.image))

    def hatch_collect(self):
        """
        Take every hatched kibo: 完成孵化, then close the showcase of the kibo.
        The panel selects a hatched egg by itself, the one taken next.

        Returns:
            int: Kibo taken

        Pages:
            in: page_home_hatch
            out: page_home_hatch
        """
        logger.hr('Hatch collect', level=2)
        taken = 0
        showcase = False
        ready_last = -1
        attempts = 0
        # no 孵化完成! row on a few settled frames, the rows fade in after the showcase
        empty = Timer(1.5, count=3)
        for _ in self.loop(skip_first=False):
            if self.appear(SHOWCASE_CLOSE):
                if not showcase:
                    self.hatch_showcase_note()
                # the new kibo; a click on the blank bottom, away from 一键放生
                showcase = True
                self.appear_then_click(SHOWCASE_CLOSE, interval=2)
                empty.clear()
                continue
            if not self.on_page(page_home_hatch):
                # the animation of the hatching
                empty.clear()
                continue
            if showcase:
                showcase = False
                taken += 1
                attempts = 0
                logger.info(f'Took kibo {taken}')
            if attempts:
                # The ready count can flicker under the toast. Only a showcase confirms collection.
                text = OCR_HATCH_TOAST.ocr_single_line(self.device.image).replace(' ', '')
                if has_word(text, '无法领取') and (has_word(text, '已满') or has_word(text, '上锁')):
                    logger.warning(f'Hatch collection blocked: {text}')
                    self.hatch_collect_blocked = True
                    break
                if not self.interval_is_reached(HATCH_COLLECT, interval=3):
                    continue
                # Allow two retries for a missed tap, then leave unconfirmed eggs for the next visit.
                if attempts >= 3:
                    logger.warning('Hatch collection unconfirmed after three attempts, leaving the queue intact')
                    self.hatch_collect_blocked = True
                    break
            ready = self.hatch_ready_rows()
            if ready != ready_last:
                logger.attr('HatchReady', ready)
                ready_last = ready
            if not ready:
                if not empty.started():
                    empty.start()
                if empty.reached():
                    break
                continue
            empty.clear()
            if self.appear(HATCH_COLLECT):
                # waits out its interval while the hatching starts
                if self.appear_then_click(HATCH_COLLECT, interval=3):
                    attempts += 1
                continue
            # the egg of the card has not hatched yet, select the slot of a hatched one
            row = self.match_multi(HATCH_READY, search=None)[0]
            timer = self.get_interval_timer(HATCH_READY, interval=3)
            if timer.reached():
                logger.info('Select a hatched slot')
                self.device.click(row)
                timer.reset()
        return taken

    def handle_hatch_popup(self):
        """
        The 提示 dialogs of 开始孵化: the hatching cost is confirmed; a used up 星结卡 goes to the card
        chooser (去调整), unless no card can be spared any more; any other question is cancelled.

        Returns:
            bool: If clicked
        """
        if not self.appear(POPUP_CANCEL):
            return False
        # OCR can take longer than the retry interval. Reject a stale dialog before reading it.
        if not self.interval_is_reached(POPUP_CONFIRM, interval=2):
            return False
        text = ''.join(result.ocr_text for result in OCR_POPUP_TEXT.detect_and_ocr(self.device.image))
        if has_word(text, '用尽'):
            # 原本选定的星结卡已在游戏中被用尽，是否调整本次孵化使用的星结卡？ 取消 / 去调整
            if self.hatch_cards_out:
                return self.appear_then_click(POPUP_CANCEL, interval=2)
            timer = self.get_interval_timer(POPUP_ADJUST, interval=2)
            if timer.reached():
                logger.info('The card of this egg is used up, choose another')
                self.device.click(POPUP_ADJUST)
                timer.reset()
            return True
        if (
            '幻彩' not in text
            and '秘虹' not in text
            and ('孵化' in text or has_word(text, '本次孵'))
            and (has_word(text, '消耗') or has_word(text, '将消'))
        ):
            # 本次孵化将消耗... (on CloudWeb the inline card icon can overlap 耗 -> '本次孵化将消 C普通的星卡1')
            return self.appear_then_click(POPUP_CONFIRM, interval=2)
        logger.warning(f'Unexpected dialog, cancel it: {text}')
        return self.appear_then_click(POPUP_CANCEL, interval=2)

    def hatch_free_eggs(self):
        """
        The eggs of the grid that are in no slot: a nest without the tick of a hatched egg, the 孵化中 of the
        hatching one or the 队列中 of one waiting in the queue (a hatchery hatches one egg at a time, the rows are
        its queue). The rim of the nest shows under any egg, a dark 曦光之蛋 too; the selected egg is one of them.

        Returns:
            list[ClickButton]: The rims of their nests, from top to bottom

        Pages:
            in: page_home_hatch
        """
        ticks = [((t.area[0] + t.area[2]) // 2, (t.area[1] + t.area[3]) // 2)
                 for t in self.match_multi(HATCH_SLOTTED, search=None)]
        out = []
        for nest in self.match_multi(HATCH_NEST, search=None):
            x1, y1, x2, y2 = nest.area
            center = (x1 + x2) // 2
            # the tick sits at the top left of its egg, 50 px above the rim
            if any(center - 30 <= x <= center and y1 - 70 <= y <= y1 - 30 for x, y in ticks):
                continue
            # the pill right above the rim, its centre 11 px right of the rim's
            pill = (center - 12, y1 - 11, center + 34, y1 - 1)
            if any(self.image_color_count(pill, color, threshold=221, count=60) for color in BADGE_COLORS):
                continue
            out.append(nest)
        return out

    def hatch_egg_options(self, skip=()):
        """
        Args:
            skip (iterable[tuple]): Nest areas of eggs found in a slot of another hatchery in this visit

        Returns:
            list[tuple[tuple, ClickButton, list[KiboEgg]]]: (rank, the egg to tap, the eggs it can be) of the
                eggs in no slot of this hatchery, the best first. An egg in a slot of another hatchery looks free
                here, it shows no 开始孵化 once selected

        Pages:
            in: page_home_hatch
        """
        record, order = self.hatch_codex(), self.hatch_labour()
        priority = self.hatch_egg_priority()
        out = []
        for nest in self.hatch_free_eggs():
            if tuple(nest.area) in skip:
                continue
            x1, y1, x2, y2 = nest.area
            center = (x1 + x2) // 2
            text = Ocr((center - 46, y2 + 1, center + 46, y2 + 19), name='OCR_EGG_LABEL').ocr_single_line(
                self.device.image)
            eggs = egg_candidates(text)
            # Busy eggs look free until selected. Count repeated taps per nest, not across the whole grid.
            button = ClickButton((center - 20, y1 - 48, center + 20, y1 - 8), name=f'HATCH_EGG_{x1}_{y1}')
            button.nest = tuple(nest.area)
            out.append((
                min((egg_rank(egg, record, order, priority=priority) for egg in eggs), default=UNKNOWN_EGG),
                button,
                eggs,
            ))
        out.sort(key=lambda option: option[0])
        return out

    def hatch_card_counts(self):
        """
        Returns:
            dict[StarlinkCardKind, int]: The white, green and blue cards of the chooser and how many the account has

        Pages:
            in: the card chooser
        """
        out = {}
        for index, card in enumerate(CARDS[:CARD_TILES]):
            _, area = card_tile(index)
            out[card] = Digit(area, name='OCR_CARD_COUNT').ocr_single_line(self.device.image)
        stock = self.hatch_card_stock()
        stock.update_counts(out, full=False)
        stock.save()
        return out

    def hatch_card_choose(self):
        """
        In the card chooser 选择使用的星结卡: select the weakest white, green or blue card with more than
        HomeHatch.CardReserve left and 使用 it for this egg (tasks/codex/plan.hatch_card: the card changes nothing
        about the kibo, catching keeps the reserve). 设为默认 is never pressed, the default card stays the player's.

        Returns:
            bool: If a card is set, False if none can be spared: the chooser is closed, no more eggs this run

        Pages:
            in: the card chooser
            out: page_home_hatch
        """
        reserve = self.config.HomeHatch.CardReserve
        counts = self.hatch_card_counts()
        logger.attr('HatchCards', ', '.join(f'{c.cn} {n}' for c, n in counts.items()))
        card = hatch_card(counts, reserve)
        if card is None:
            logger.warning(f'No white, green or blue star bond card above the reserve of {reserve}, '
                           f'no more eggs are started in this run')
            self.hatch_cards_out = True
            for _ in self.loop():
                if not self.appear(HATCH_CARDS_CHECK):
                    if self.on_page(page_home_hatch):
                        return False
                    continue
                timer = self.get_interval_timer(HATCH_CARDS_CLOSE, interval=2)
                if timer.reached():
                    self.device.click(HATCH_CARDS_CLOSE)
                    timer.reset()
        tile, _ = card_tile(CARDS.index(card))
        # The head of the name: a JP name is longer than the read (特殊なステラカード, the area holds six characters)
        target = normalize(card.text(game_lang()))[:5]
        used = False
        for _ in self.loop():
            if not self.appear(HATCH_CARDS_CHECK):
                if self.on_page(page_home_hatch):
                    if used:
                        stock = self.hatch_card_stock()
                        stock.consume(card, 1)
                        stock.save()
                    return True
                continue
            if target in normalize(OCR_CARD_NAME.ocr_single_line(self.device.image)):
                if self.appear_then_click(HATCH_CARDS_USE, interval=2):
                    used = True
                    logger.info(f'Hatch card: {card.cn} ({counts[card]} left before this egg)')
                continue
            timer = self.get_interval_timer(tile, interval=2)
            if timer.reached():
                self.device.click(tile)
                timer.reset()

    def hatch_selected(self):
        """
        Returns:
            tuple[tuple, list[KiboEgg]]: Rank and the eggs it can be of the egg on the card at the right
        """
        eggs = egg_candidates(OCR_EGG_TITLE.ocr_single_line(self.device.image))
        record, order = self.hatch_codex(), self.hatch_labour()
        priority = self.hatch_egg_priority()
        return min((egg_rank(egg, record, order, priority=priority) for egg in eggs), default=UNKNOWN_EGG), eggs

    def hatch_selected_is(self, button, eggs):
        """
        If the egg card at the right shows the egg of a button of the grid: its nest lost the look of an egg that is
        not selected (HATCH_EGG, a selected egg is drawn brighter; a dark 曦光之蛋 never has that look) and the title
        of the card is one of the eggs its label can be.

        Args:
            button (ClickButton): The egg, from hatch_egg_options()
            eggs (list[KiboEgg]): The eggs its label can be, [] if not read

        Pages:
            in: page_home_hatch
        """
        x1, y1 = button.nest[:2]
        for result in self.match_multi(HATCH_EGG, search=None):
            ex, ey = result.area[:2]
            # the template sits 8 px right of the rim and 11 px above it
            if abs(ex - x1 - 8) <= 12 and abs(ey - y1 + 11) <= 12:
                return False
        title = egg_candidates(OCR_EGG_TITLE.ocr_single_line(self.device.image))
        return not eggs or any(egg in eggs for egg in title)

    def hatch_select(self, option):
        """
        Tap an egg until the egg card shows it.

        Args:
            option (tuple): (rank, button, eggs) of hatch_egg_options()

        Returns:
            bool: If it can be started (开始孵化). False if it is in a slot of another hatchery, or the card did
                not show it

        Pages:
            in: page_home_hatch
            out: page_home_hatch
        """
        rank, button, eggs = option
        name = eggs[0].cn if eggs else 'an unreadable egg'
        for _ in self.loop(skip_first=False, timeout=8):
            if self.hatch_selected_is(button, eggs):
                break
            if self.click_interval(button, interval=2):
                logger.info(f'Hatch select: {name} {rank}')
        else:
            logger.warning(f'Hatch: {name} at {button.nest} is not selected')
            return False
        # 开始孵化 follows the selection; an egg of another hatchery's queue shows 取消孵化
        for _ in self.loop(skip_first=False, timeout=(1.5, 4)):
            if self.appear(HATCH_START):
                return True
        logger.info(f'Hatch: {name} at {button.nest} is in a slot')
        return False

    def hatch_start(self):
        """
        Start the selected egg: its card first when the default card is used up (当前选择的星结卡不足), 开始孵化,
        the dialog of the cost. A tap on another egg meanwhile would void the start (live), there is none here.

        Returns:
            bool: If a row went from 空闲中 to the egg. False if no card can be spared (hatch_cards_out)

        Pages:
            in: page_home_hatch, the egg selected
            out: page_home_hatch
        """
        idle = self.hatch_idle_rows()
        started = False
        # the button turns into 孵化キャンセル a moment after the cost is confirmed: another tap on it
        # within that moment asks to cancel the egg just started (JP live)
        settle = Timer(8)
        for _ in self.loop(skip_first=False, timeout=30):
            if self.handle_hatch_popup():
                settle.reset()
                continue
            # the card chooser covers the panel, its check does not match under it (live)
            if self.appear(HATCH_CARDS_CHECK):
                if not self.hatch_card_choose():
                    return False
                continue
            if not self.on_page(page_home_hatch):
                continue
            if self.hatch_idle_rows() < idle:
                return True
            if self.appear(HATCH_CARD_SHORT):
                self.click_interval(HATCH_CARD_SWAP, interval=3)
                continue
            if settle.started() and not settle.reached():
                continue
            if self.appear_then_click(HATCH_START, interval=3):
                if not started:
                    started = True
                    eggs = self.hatch_selected()[1]
                    logger.info(f'Hatch start: {eggs[0].cn if eggs else "an unreadable egg"}')
                continue
        logger.warning('Hatch: the egg did not start')
        return False

    def hatch_incubate(self):
        """
        Start an egg in each free row, the best one first (tasks/codex/plan.egg_rank): eggs of species the codex
        lacks, then of species with a strong labour score, random eggs last (SRC-style: select, then start, each a
        loop of its own).

        Returns:
            int: Eggs started

        Pages:
            in: page_home_hatch
            out: page_home_hatch
        """
        logger.hr('Hatch incubate', level=2)
        started = 0
        # eggs found in a slot of another hatchery in this visit
        busy = set()
        for _ in range(HATCH_ROWS):
            if self.hatch_cards_out:
                break
            self.device.screenshot()
            idle = self.hatch_idle_rows()
            logger.attr('HatchIdle', idle)
            if not idle:
                break
            option = None
            for candidate in self.hatch_egg_options(skip=busy):
                if self.hatch_select(candidate):
                    option = candidate
                    break
                busy.add(candidate[1].nest)
            if option is None:
                logger.info('No egg left to start')
                self.hatch_eggs_out = True
                break
            if not self.hatch_start():
                break
            started += 1
        return started

    def hatch_record(self):
        """
        Returns:
            tuple[int, int]: Eggs in no slot, rows in use (hatching or hatched)

        Pages:
            in: page_home_hatch
        """
        eggs = len(self.hatch_free_eggs())
        busy = HATCH_ROWS - self.hatch_idle_rows()
        logger.attr('HatchEggs', eggs)
        logger.attr('HatchBusy', f'{busy}/{HATCH_ROWS}')
        return eggs, busy

    def hatch_queue_text(self):
        """
        Returns:
            str: The texts of the queue rows without their digits (the countdown of the hatching egg moves), what
                tells two hatcheries apart when their numbers are not known
        """
        texts = [re.sub(r'\d', '', normalize(r.ocr_text)) for r in OCR_HATCH_QUEUE.detect_and_ocr(self.device.image)]
        return '|'.join(texts)

    def hatchery_visit(self, tile):
        """
        Returns:
            tuple[int, int, int, str]: Kibo taken, eggs of the grid (in a slot or not), rows in use, the text of its
                queue when it was left

        Pages:
            in: page_home_building
            out: page_home_building, the list where it was
        """
        self.hatch_open(tile)
        taken = self.hatch_collect()
        if self.config.HomeHatch.Incubate and not self.hatch_cards_out and not self.hatch_collect_blocked:
            self.hatch_incubate()
        self.hatch_record()
        self.device.screenshot()
        eggs = len(self.match_multi(HATCH_NEST, search=None))
        busy = HATCH_ROWS - self.hatch_idle_rows()
        queue = self.hatch_queue_text()
        self.ui_goto(page_home_building)
        return taken, eggs, busy, queue

    def hatch(self):
        """
        Take the kibo of every hatchery and, if enabled, start new eggs.

        Returns:
            int: Kibo taken

        Pages:
            in: Any
            out: page_home_building
        """
        logger.hr('Home hatch', level=1)
        incubate = self.config.HomeHatch.Incubate
        self.hatch_cards_out = False
        self.hatch_collect_blocked = False
        self.hatch_eggs_out = False
        self.building_list_enter()

        taken = 0
        eggs = None
        busy = rows = 0
        visits = 0
        # a hatchery stays in view across a drag of the list, it is visited once (by its number, told by its place
        # in the list when its label is hidden); the rows of its queue keep one without any number from being
        # counted twice
        visited = set()
        queues = set()
        for _ in range(12):
            for tile, state in self.hatch_tiles():
                number = self.hatch_tile_number(tile)
                if number and number in visited:
                    continue
                logger.attr('HatchState', f'NO.{number} {state}')
                # 待收取: kibo to take; 空闲中: free rows for new eggs; 工作中: an egg hatches, the other rows may be
                # free (live: 1 of 4 rows busy shows 工作中), the visit ends at once if none is
                fill = (incubate and (has_word(state, '空闲') or has_word(state, '工作'))
                        and not self.hatch_cards_out and not self.hatch_eggs_out)
                if has_word(state, '待收取') or fill:
                    got, eggs, used, queue = self.hatchery_visit(tile)
                    taken += got
                    if self.hatch_collect_blocked:
                        # The house is shared. Do not replace dashboard totals with a partial scan.
                        logger.attr('HatchTaken', taken)
                        return taken
                    if not number and queue in queues:
                        # no number in its view, its queue is the one of a hatchery visited before: not counted twice
                        logger.info('A hatchery visited before, by its queue')
                        continue
                    busy += used
                    rows += HATCH_ROWS
                    visits += 1
                    visited.add(number)
                    queues.add(queue)
            if not self.building_scroll(down=True):
                break

        logger.attr('HatchTaken', taken)
        if eggs is not None:
            # the grid shows every egg, those in a row of any hatchery too: the free ones are the rest. None is
            # free when no egg could be started, the hatcheries not visited after that hold no free egg either
            free = 0 if self.hatch_eggs_out else max(eggs - busy, 0)
            logger.attr('HatchFreeEggs', f'{free} of {eggs}, {busy} in {visits} hatcheries')
            with self.config.batch_set():
                self.config.HomeEgg.set(free)
                self.config.HomeHatching.set(busy, rows)
        return taken
