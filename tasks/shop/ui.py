"""
The goods grids of the shops that sell for a soft currency, read the same way in every shop
(ALAS module/shop/base.py ShopBase, ShopItemGrid): the cards on screen are found by their names, the ShopGoods
keywords of the shop (detect_and_ocr); under each name the card shows what is left of its limit
(本周限购:1/1, 永久限购:2) and its price, a card above the 星识等级 of the account says 星识等级25级解锁.
The grid is dragged (DragList) until every wanted card or section was seen.

Goods of one name are told apart by the price read and the period of the limit (追忆的丝绪 for 1000, 2000 and
4000 闪亮的硬币); goods equal in all of it (纯粹忆痕 2030101 and 2030201: 3000, 永久限购 2) are the same to the
plan, the cards of a view take them in the order of the data.
"""
import difflib
import re
from dataclasses import dataclass, replace

import cv2
import numpy as np

from alasio.base.image.imfile import crop
from alasio.logger import logger

from assets.base.popup.asset import GET_REWARD
from assets.freebies.asset import SHOP_DIALOG_CLOSE
from module.base.button import ClickButton
from module.base.number import AMOUNT, scale
from module.ocr.ocr import Ocr, OcrResultButton, to_halfwidth
from module.ui.draggable_list import VIEW_PLAIN, view_edges
from tasks.base.ui import UI
from tasks.shop.keywords import ShopGoods
from tasks.shop.planner import Offer

# The word before 限购 says which limit it is; 本期 is the limit of a period with its countdown on the card
LIMIT_PERIODS = {'本日': 'daily', '每日': 'daily', '本周': 'weekly', '每周': 'weekly', '本月': 'monthly',
                 '本期': 'monthly', '永久': 'permanent'}
# Texts of a card besides its name: its limit line (本周限购:1/1), 星识等级25级解锁 over the picture of goods above
# the 星识等级 of the account, 已售罄 over sold-out goods
LIMIT_TEXT = '限购'
LOCK_TEXT = '解锁'
SOLD_TEXT = '售罄'
# A lock that names what to do without 解锁 (花会缘结之约4种结局) is told by the text of its goods, read this alike
LOCK_SIMILAR = 0.7
# Views of a grid read at most: 闪亮奇珍 is the longest, 111 goods in 20 rows and 5 sections, about 17 views
SCAN_VIEWS = 24
# What two views of a grid share is this long at least, a whole row of cards, and this alike. 闪亮奇珍 recorded live
# (2026-12-23): 0.954 and more after a drag, which leaves 256 px; the rows of 星结卡, one like the other, 0.888, and
# 0.925 over half a row
VIEW_OVERLAP = 240
VIEW_OVERLAP_SIMILARITY = 0.92
# Unlocked, unsold card pictures sit over a light halo (mean >= 157, p95 >= 246); locked/sold dim below 108/203
_STATE_BRIGHT_MEAN = 135.0
_STATE_BRIGHT_P95 = 225.0


# The texts of the cards in JP, said in CN: the rest of this module reads CN. Every JP form of a limit line is there
# (the words table of the game, and 今週残り:20 of the 闪亮奇珍 cards, JP 12-18), 売り切れ for a sold out card
# is the usual JP word and could not be seen yet
_SHOP_JP = (
    ('購入制限（通算）', '永久限购'), ('通算購入制限', '永久限购'), ('累計購入制限', '永久限购'),
    ('本日の購入制限', '本日限购'), ('今日の購入制限', '本日限购'), ('今週の購入制限', '本周限购'),
    ('毎週購入制限', '本周限购'), ('今月の購入制限', '本月限购'), ('毎月購入制限', '本月限购'),
    ('今期の購入制限', '本期限购'), ('今週残り', '本周限购'), ('週残り', '本周限购'), ('本日残り', '本日限购'),
    ('今日残り', '本日限购'), ('今月残り', '本月限购'), ('購入制限', '限购'), ('無料', '免费'), ('解放', '解锁'),
    ('売り切れ', '售罄'), ('完売', '售罄'), ('売切', '售罄'), ('品切れ', '售罄'),
    # the shop of an event says it this way
    ('受取済み', '售罄'), ('已领取', '售罄'),
)


def shop_cn(text):
    """
    Args:
        text (str): OCR text of a card of the shop, in any language of the game

    Returns:
        str: The same with the JP words of a limit, a lock, a sold out and a free price in CN
    """
    for jp, cn in _SHOP_JP:
        text = text.replace(jp, cn)
    return text


def parse_price(text):
    """
    Args:
        text (str): '3000', '2.5万', '10万', '免费'; '3000 30万' the price and the struck-through one before the
            discount (闪亮奇珍), the first is the price

    Returns:
        int: The price, 0 if free, -1 without a number
    """
    text = shop_cn(text)
    if '免费' in text:
        return 0
    text = next((token for token in text.replace(',', '').split() if re.search(r'\d', token)), '')
    res = re.search(AMOUNT, text)
    if not res:
        return -1
    return int(round(float(res.group(1)) * scale(res.group(2))))


def parse_limit(text):
    """
    Args:
        text (str): '本周限购:1/1' (left / limit), '永久限购:2' (left), '已售罄'

    Returns:
        tuple[str, int]: The period of the limit ('' if not read) and the purchases left, -1 if no limit is read
    """
    text = shop_cn(text).replace(' ', '').replace('：', ':')
    if '售罄' in text:
        return '', 0
    if '限购' not in text:
        return '', -1
    period = next((p for word, p in LIMIT_PERIODS.items() if word in text), '')
    res = re.search(r'限购:?(\d+)', text)
    return period, int(res.group(1)) if res else -1


class PriceOcr(Ocr):
    """A price, e.g. on the buy button of a dialog: "3000" -> 3000, "2.5万" -> 25000, see parse_price()"""

    def format_result(self, result):
        return parse_price(result)


class PriceBarOcr(PriceOcr):
    """
    A price or a balance on a dark bar, white, red while the currency is short. The currency icon left of the price
    is cut off (the last column of coloured pixels that are not red: its highlights read as digits, live 80 -> 580),
    the grey struck-through price before the discount (闪亮奇珍: 3000 30万) is left out: only white and red pixels
    are read.
    """

    def pre_process(self, image):
        image = image.astype(np.int16)
        high, low = image.max(axis=2), image.min(axis=2)
        red = (image[..., 0] > 100) & (image[..., 0] - image[..., 1] > 40) & (image[..., 0] - image[..., 2] > 40)
        icon = ((high - low) > 60) & (high > 100) & ~red
        columns = np.where(icon.sum(axis=0) >= 2)[0]
        if len(columns) and int(columns.max()) + 10 < image.shape[1]:
            start = int(columns.max()) + 2
            red, low = red[:, start:], low[:, start:]
        text = (low > 170) | red
        return cv2.cvtColor(np.where(text, 0, 255).astype(np.uint8), cv2.COLOR_GRAY2RGB)


class LimitOcr(Ocr):
    """The limit line of a card, see parse_limit()"""
    OCR_REPLACE = {'cn': [
        # 本月限购:2/2 -> 本月限胞:2/2, 本目限购:2/2 (星辉重聚, a line read 8 px too high)
        ('限胞', '限购'),
        ('本目', '本月'),
    ]}


def _boxes_in(det_results, area, pad_x=4, pad_y=2):
    x1, y1, x2, y2 = area[0] - pad_x, area[1] - pad_y, area[2] + pad_x, area[3] + pad_y
    hits = [r for r in det_results if x1 <= (r.box[0] + r.box[2]) * 0.5 <= x2
            and y1 <= (r.box[1] + r.box[3]) * 0.5 <= y2]
    hits.sort(key=lambda r: r.box[0])
    return hits


def _apply_limit_replace(text):
    text = shop_cn(to_halfwidth(text)).strip()
    for pat, rep in LimitOcr.OCR_REPLACE['cn']:
        text = re.sub(pat, rep, text)
    return text


def _det_limit(det_results, limit_areas):
    """Try parsing a limit line from already-detected grid boxes before cropping."""
    for area in limit_areas:
        boxes = _boxes_in(det_results, area, pad_x=4, pad_y=1)
        if not boxes:
            continue
        text = _apply_limit_replace(' '.join(r.ocr_text for r in boxes))
        if LIMIT_TEXT in text:
            period, left = parse_limit(text)
            if left >= 0 and (period or SOLD_TEXT in text):
                return period, left
    return None


def _is_bright_empty(image, area):
    patch = crop(image, area, copy=False)
    if patch.size == 0:
        return False
    gray = patch.mean(axis=2)
    return float(gray.mean()) >= _STATE_BRIGHT_MEAN and float(np.percentile(gray, 95)) >= _STATE_BRIGHT_P95


def _det_state(det_results, image, state_area):
    """Reuse grid detections or bright-background check for card state, falling back to single-line OCR."""
    if state_area is None:
        return ''
    boxes = _boxes_in(det_results, state_area, pad_x=4, pad_y=4)
    if boxes:
        text = shop_cn(' '.join(r.ocr_text for r in boxes))
        if LOCK_TEXT in text or SOLD_TEXT in text:
            return text
    if _is_bright_empty(image, state_area):
        return ''
    return shop_cn(Ocr(state_area, name='OCR_SHOP_STATE').ocr_single_line(image))


def lock_read(state, goods):
    """
    Args:
        state (str): Text over the picture of a card, shop_cn()
        goods (list[ShopGoods]): What the card may be

    Returns:
        bool: If it says what unlocks the goods
    """
    if LOCK_TEXT in state:
        return True
    if SOLD_TEXT in state:
        return False
    text = state.replace(' ', '')
    return any(difflib.SequenceMatcher(None, text, shop_cn(g.unlock_text), autojunk=False).ratio() >= LOCK_SIMILAR
               for g in goods if g.unlock)


@dataclass
class ShopCard:
    goods: ShopGoods
    # The card, a tap opens its dialog (selects it in 特殊兑换)
    button: ClickButton
    # Purchases left this period, 0 when sold out, -1 without a limit (no limit line) or when not read
    left: int
    # The price read, -1 if not read
    price: int
    # Not for sale yet: above the 星识等级 of the account, or something is to be done first (ShopGoods.unlock)
    locked: bool = False
    # Locked, but the player wants it first: the plan keeps the currency for it
    held: bool = False
    # Scan view index where the card was seen, -1 if unknown
    view: int = -1
    # Goods of the same name a sold out card may be as well: it shows no price to tell them apart
    others: tuple = ()
    # 已售罄 was read on it, not only a limit of 0
    sold_out: bool = False

    def __str__(self):
        state = 'locked' if self.locked else f'left {self.left}'
        return f'{self.goods.cn}({self.goods.id}) {self.price} {state}'


class ShopGrid:
    """
    Where a shop page shows its cards: the view, a card around the box of each name, the limit line, the state
    over the picture (星识等级25级解锁, 已售罄) and the price bar of the card, and the DragList that moves the grid.
    Subclasses place the parts of a card. The OCR of the whole view finds the names; the small texts of a card are
    reused from view detection when clear and read line by line on fallback.
    """

    def __init__(self, name, area, drag):
        """
        Args:
            name (str):
            area (tuple[int, int, int, int]): The view of the cards, a card is read when it is whole in it
            drag (DragList):
        """
        self.name = name
        self.area = area
        self.drag = drag
        self.ocr = Ocr(area, name=f'OCR_{name}')

    def card(self, box):
        """
        Args:
            box (tuple[int, int, int, int]): The name of the card

        Returns:
            tuple[int, int, int, int]: The card
        """
        raise NotImplementedError

    def limits(self, box, card):
        """
        Returns:
            list[tuple[int, int, int, int]]: Where the limit line may be, the most common place first
        """
        raise NotImplementedError

    def state(self, box, card):
        """
        Returns:
            tuple[int, int, int, int] | None: Where a card says 星识等级25级解锁 or 已售罄, None if it never does
        """
        return None

    def price(self, box, card):
        raise NotImplementedError

    def inside(self, card):
        """If the card is whole in the view"""
        x1, y1, x2, y2 = self.area
        return card[0] >= x1 - 4 and card[1] >= y1 - 4 and card[2] <= x2 + 4 and card[3] <= y2 + 4


class CardGrid(ShopGrid):
    """
    Cards 152 px wide with the name right-aligned above the price bar (商城 exchanges, 闪亮奇珍): the picture and
    the limit line above the name, the price bar under it. The limit line sits 21 px above the name under a
    countdown (本期限购 of the monthly goods; all goods of the 商城), else 29 px.
    """

    def __init__(self, name, area, drag, countdown=True):
        """
        Args:
            countdown (bool): If most cards show a countdown
        """
        super().__init__(name, area, drag)
        self.countdown = countdown

    def card(self, box):
        x2, y1 = box[2] + 8, box[1]
        return x2 - 152, y1 - 158, x2, y1 + 70

    def limits(self, box, card):
        low = card[0] + 8, box[1] - 21, card[2] - 4, box[1]
        high = card[0] + 8, box[1] - 29, card[2] - 4, box[1] - 8
        return [low, high] if self.countdown else [high, low]

    def state(self, box, card):
        return card[0] + 4, box[1] - 72, card[2] - 4, box[1] - 38

    def price(self, box, card):
        return card[0] + 2, box[1] + 36, card[2] - 2, box[1] + 66


class PanelGrid(ShopGrid):
    """
    Cards 136 px wide with the name centred at the top (特殊兑换): the picture, the limit pill and the price bar
    under the name. A tap selects the card for the purchase panel at the side.
    """

    def card(self, box):
        x = (box[0] + box[2]) // 2
        return x - 68, box[1] - 8, x + 68, box[1] + 180

    def limits(self, box, card):
        return [(card[0] + 8, box[1] + 104, card[2] - 8, box[1] + 134)]

    def state(self, box, card):
        # 售罄 and the time to the refresh over the picture of a card sold out until its refresh (the NPC shops of
        # the world, live 2026-12-17); a permanent limit sold out leaves the grid
        return card[0] + 8, box[1] + 40, card[2] - 8, box[1] + 100

    def price(self, box, card):
        return card[0] + 8, box[1] + 150, card[2] - 8, box[1] + 180


def reading_order(results, tolerance=20):
    """
    Args:
        results (list[BoxedResult]):
        tolerance (int): Boxes whose tops are this close are on one row

    Returns:
        list[BoxedResult]: Row by row from the top, left to right
    """
    rows = []
    for result in sorted(results, key=lambda r: r.box[1]):
        if rows and result.box[1] - rows[-1][0].box[1] <= tolerance:
            rows[-1].append(result)
        else:
            rows.append([result])
    return [r for row in rows for r in sorted(row, key=lambda r: r.box[0])]


def match_goods(keyword, candidates, price, period, left, taken):
    """
    The goods of a card among those of its name, see match_card().
    """
    return match_card(keyword, candidates, price, period, left, taken)[0]


def match_card(keyword, candidates, price, period, left, taken):
    """
    The goods of a card among those of its name, and those it may be as well if it is sold out: 已售罄 hides the price.

    Args:
        keyword (ShopGoods): What its name matched
        candidates (list[ShopGoods]): Goods of the shop
        price (int): The price read, -1 if not read
        period (str): The period of the limit line, '' if not read
        left (int): Purchases left read, -1 without a limit line
        taken (dict[tuple, int]): Cards of the view so far by group of equal goods, the next one takes the next

    Returns:
        tuple[ShopGoods, tuple[ShopGoods, ...]]:
    """
    same = [g for g in candidates if g.cn == keyword.cn] or [keyword]
    # one after the other, each on what the one before left
    rules = []
    if price >= 0:
        rules.append(lambda g: g.price == price)
    if period:
        rules.append(lambda g: g.period == period)
    if left < 0 and not period:
        rules.append(lambda g: g.limit < 0)
    for rule in rules:
        narrow = [g for g in same if rule(g)]
        if narrow:
            same = narrow
    same = tuple(sorted(same, key=lambda g: (g.order, g.id)))
    index = taken.get(same, 0)
    taken[same] = index + 1
    goods = same[min(index, len(same) - 1)]
    if left == 0 and price < 0:
        return goods, tuple(g for g in same if g != goods and not same_goods(g, goods))
    return goods, ()


def views_overlap(before, after, vertical=True):
    """
    Whether nothing between two views of a grid was missed: the end of the first one is the start of the second. Rows of
    cards look alike, so the distance DragList measures is no proof: with a row skipped it finds one in every case.

    Args:
        before (np.ndarray): Crop of the grid
        after (np.ndarray): The same crop, the grid as far on as it may be
        vertical (bool): If the grid moves up and down

    Returns:
        bool: False if they share nothing, or too little to be sure
    """
    # The list rests between two pixels as well, half a pixel off sharp edges have little in common (live: 0.757 without
    # this, 0.956 with it)
    before, after = ((e[:-2] + 2 * e[1:-1] + e[2:]) / 4 for e in (view_edges(before, vertical),
                                                                 view_edges(after, vertical)))
    after = after[:-1]
    length = len(after)
    for part in (0, 0.25, 0.5, 0.75):
        moved = (1 - part) * before[:-1] + part * before[1:]
        for distance in range(length - VIEW_OVERLAP + 1):
            a, b = moved[distance:], after[:length - distance]
            power = np.sqrt(np.vdot(a, a) * np.vdot(b, b))
            if power > VIEW_PLAIN ** 2 * a.size and np.vdot(a, b) >= VIEW_OVERLAP_SIMILARITY * power:
                return True
    return False


class ShopUI(UI):
    # Of the last shop_scan(): the goods in each view, and how many views may not go on where the one before ended
    _shop_scan_views = ()
    _shop_scan_gaps = 0

    def ui_additional(self):
        if super().ui_additional():
            return True
        # the dialog of a card, left open by a run that stopped, hides the page under it
        if self.appear_then_click(SHOP_DIALOG_CLOSE, interval=2):
            return True
        return False

    def _read_cards(self, grid, candidates, wanted_names=None, skip_goods=None, read_unique_price=True):
        """
        Read cards whole in view, optionally skipping non-wanted names, already-seen unique cards,
        and PriceBarOcr on unique-name cards.

        Returns:
            tuple[list[ShopCard], list[ShopGoods]]: (cards, matched keywords inside view)
        """
        image = self.device.image
        cache = getattr(self, '_shop_det_cache', None)
        if cache is not None and cache[0] == grid.name and cache[1] is image:
            det_results = cache[2]
        else:
            det_results = grid.ocr.detect_and_ocr(image)
            self._shop_det_cache = (grid.name, image, det_results)
        names = []
        for result in det_results:
            keyword = grid.ocr._match_result(result.ocr_text, [ShopGoods], candidates=candidates)
            if keyword is not None:
                names.append(OcrResultButton(result, keyword))
        logger.attr(f'{grid.ocr.name} matched', [str(r.matched_keyword) for r in names])

        by_name = {}
        for g in candidates:
            by_name.setdefault(g.cn, []).append(g)

        cards = []
        settled = []
        matched_keywords = []
        taken = {}
        for result in reading_order(names):
            box = result.box
            card = grid.card(box)
            if not grid.inside(card):
                continue
            keyword = result.matched_keyword
            matched_keywords.append(keyword)
            if wanted_names is not None and keyword.cn not in wanted_names:
                continue
            same = by_name.get(keyword.cn, [])
            if skip_goods is not None and len(same) == 1:
                cand = same[0]
                prev = skip_goods.get(cand)
                if prev is not None and prev.left >= 0:
                    cards.append(ShopCard(goods=cand, button=ClickButton(card, name=f'SHOP_CARD_{cand.id}'),
                                          left=prev.left, price=prev.price, locked=prev.locked, view=prev.view,
                                          sold_out=prev.sold_out))
                    continue

            limit_areas = grid.limits(box, card)
            det_limit = _det_limit(det_results, limit_areas)
            if det_limit is not None:
                period, left = det_limit
            else:
                period, left = '', -1
                for area in limit_areas:
                    text = shop_cn(LimitOcr(area, name='OCR_SHOP_LIMIT').ocr_single_line(image))
                    if LIMIT_TEXT in text:
                        period, left = parse_limit(text)
                        break

            state = _det_state(det_results, image, grid.state(box, card))
            sold_out = SOLD_TEXT in state
            if sold_out:
                left = 0
            locked = lock_read(state, same or [keyword])
            if sold_out and len(same) > 1:
                # 已售罄 hides the price, a number read there would tell the wrong one of the name
                price = -1
            elif not read_unique_price and (len(same) == 1 or locked):
                price = -1 if locked else same[0].price
            else:
                price = PriceBarOcr(grid.price(box, card), name='OCR_SHOP_PRICE').ocr_single_line(image)
            goods, others = match_card(keyword, candidates, price, period, left, taken)
            cards.append(ShopCard(goods=goods, button=ClickButton(card, name=f'SHOP_CARD_{goods.id}'),
                                  left=left, price=price, locked=locked, others=others, sold_out=sold_out))
        for card in [card for card in cards if card.others]:
            # both tiers of a name sold out, side by side: no doubt is left which one is. A name found twice on one card
            # is one card
            same = {card.goods, *card.others}
            group = [c for c in cards if c.left == 0 and {c.goods, *c.others} == same]
            places = []
            for c in group:
                x1, y1, x2, y2 = c.button.area
                x, y = (x1 + x2) / 2, (y1 + y2) / 2
                if not any(a[0] < x < a[2] and a[1] < y < a[3] for a in places):
                    places.append(c.button.area)
            if same <= {c.goods for c in group} and len(places) >= len(same):
                settled.append(card)
        for card in settled:
            card.others = ()
        logger.attr(grid.name, ', '.join(str(c) for c in cards) or 'no card')
        return cards, matched_keywords

    def shop_cards(self, grid, candidates, wanted_names=None, skip_goods=None, read_unique_price=True):
        """
        The cards whole in view.

        Args:
            grid (ShopGrid):
            candidates (list[ShopGoods]): Goods of the shop(s) of the page
            wanted_names (set[str] | None): If set, skip limit/state/price OCR for other card names
            skip_goods (dict[ShopGoods, ShopCard] | None): Reuse unique-name cards already read with left >= 0
            read_unique_price (bool): If False, skip PriceBarOcr for cards whose cn is unique in candidates

        Returns:
            list[ShopCard]: Row by row from the top, left to right
        """
        cards, _ = self._read_cards(grid, candidates, wanted_names=wanted_names, skip_goods=skip_goods,
                                    read_unique_price=read_unique_price)
        return cards

    def shop_settle(self, grid):
        """The cards fade in with the page and after a tab, read them once they stand still"""
        self.wait_until_stable(ClickButton(grid.area, name=grid.name))

    def shop_drag_to_start(self, grid):
        """Drag backward until the grid does not move."""
        logger.info(f'{grid.drag} drag to start')
        for _ in range(SCAN_VIEWS):
            if not grid.drag.drag(self, forward=False):
                break

    def shop_insight(self, grid, find, forward=True):
        """Drag in `forward` direction and check `find()` only when the grid moved; stop at its end."""
        logger.info(f'Insight {grid.drag}, forward={forward}')
        for _ in range(SCAN_VIEWS):
            if not grid.drag.drag(self, forward=forward):
                logger.info(f'{grid.drag} ended without a find')
                return None
            card = find()
            if card is not None:
                return card
        return None

    def shop_scan_start(self, grid):
        """
        Hook of shop_scan() at the start of the grid, before the first view is read
        """

    def shop_scan(self, grid, candidates, wanted=None, sections=None, enough=None):
        """
        Every card of the grid: read the view, drag on until every wanted item/section is seen or the grid stops.

        Args:
            grid (ShopGrid):
            candidates (list[ShopGoods]):
            wanted (list[ShopGoods]): The scan ends once these were seen, e.g. the goods the filter may buy;
                None for every candidate
            sections (tuple[int, ...] | list[int] | None): Ordered shop section IDs; stops once a later section
                past the last wanted section enters view
            enough (callable | None): (cards seen so far) -> bool, ends the scan as well

        Returns:
            dict[ShopGoods, ShopCard]: In the order seen

        Pages:
            in: the page of the grid
            out: the page of the grid, where the scan ended
        """
        logger.hr(f'Shop scan {grid.name}', level=3)
        if wanted is None:
            wanted = candidates
        wanted_names = {g.cn for g in wanted}
        section_idx = {shop_id: i for i, shop_id in enumerate(sections)} if sections else {}
        wanted_secs = [section_idx[g.shop] for g in wanted if g.shop in section_idx]
        last_section = max(wanted_secs) if wanted_secs else None

        # a grid stays where it was left, a tab opened again does not move it back (live: a scan from the end of
        # 危机讨伐 saw only its last goods and the plan spent everything on them)
        self.shop_settle(grid)
        self.shop_drag_to_start(grid)
        seen = {}
        view_idx = 0
        self._shop_scan_views = views = []
        self._shop_scan_gaps = 0
        last_view = None
        self.shop_scan_start(grid)
        for _ in range(SCAN_VIEWS):
            past_wanted = False
            cards, matched_keywords = self._read_cards(
                grid, candidates, wanted_names=wanted_names, skip_goods=seen, read_unique_price=False)
            for card in cards:
                if card.others:
                    # sold out, it is one of these: the ones not seen on sale
                    for goods in (card.goods, *card.others):
                        if goods not in seen:
                            seen[goods] = replace(card, goods=goods, view=view_idx)
                    continue
                if card.goods in seen and seen[card.goods].others:
                    # on sale after all, another one of its name was sold out
                    del seen[card.goods]
                # a limit line misread in one view is read in the next (live: 潜能训练补给 left -1, then 5)
                if card.goods not in seen or (seen[card.goods].left < 0 <= card.left):
                    card.view = view_idx
                    seen[card.goods] = card
            views.append(set(matched_keywords))
            view = self.image_crop(grid.area)
            if last_view is not None and not views_overlap(last_view, view, vertical=grid.drag.vertical):
                self._shop_scan_gaps += 1
            last_view = view
            if last_section is not None:
                past_wanted = any(section_idx.get(kw.shop, -1) > last_section for kw in matched_keywords)
            if all(goods in seen and not seen[goods].others for goods in wanted):
                logger.info('Every goods that may be bought is seen')
                break
            if enough is not None and enough(seen):
                logger.info('The goods the plan buys and saves for are seen, stop scan')
                self._shop_scan_view = view_idx
                return seen
            if past_wanted:
                logger.info('Reached section past wanted goods, stop scan')
                break
            if not grid.drag.drag(self):
                break
            view_idx += 1
        self._shop_scan_view = view_idx
        missing = [g for g in wanted if g not in seen]
        if missing:
            logger.info(f'Not on the page: {", ".join(f"{g.cn}({g.id})" for g in missing)}')
        return seen

    def shop_find(self, grid, goods, candidates, forward=False):
        """
        The card of some goods, dragging the grid until it is whole in view.

        Args:
            grid (ShopGrid):
            goods (ShopGoods):
            candidates (list[ShopGoods]):
            forward (bool): Where to look first, towards the end of the grid or (False) its start

        Returns:
            ShopCard | None:
        """
        wanted_names = {goods.cn}

        def find():
            for card in self.shop_cards(grid, candidates, wanted_names=wanted_names, read_unique_price=False):
                # a sold out namesake is not the goods looked for (live 12-22: 清莹的星脉结晶*10 for 3000 was sold out,
                # the one for 1000 with 40 left was given up for it)
                if not card.others and (card.goods == goods or same_goods(card.goods, goods)):
                    return card
            return None

        for _ in self.loop(timeout=5):
            # the 获得 of the purchase before, come late
            if not self.handle_reward() and not self.appear(GET_REWARD):
                break
        card = find()
        if card is None:
            card = self.shop_insight(grid, find, forward=forward)
        if card is None:
            card = self.shop_insight(grid, find, forward=not forward)
        if card is None:
            logger.warning(f'{goods.cn}({goods.id}) not found')
        return card


def same_goods(a, b):
    """Goods equal for the plan: the same item for the same price under the same limit"""
    return (a.shop == b.shop and a.item == b.item and a.cost == b.cost and a.limit == b.limit
            and a.period == b.period)


def shop_offers(cards, buyable=None):
    """
    Args:
        cards (dict[ShopGoods, ShopCard]): shop_scan()
        buyable (list[ShopGoods] | None): The goods the plan may buy, None for every card

    Returns:
        list[Offer]: The goods on sale to the account, locked ones left out unless the currency is kept for them
    """
    return [Offer(goods=card.goods, left=card.goods.limit if card.held and card.left < 0 else card.left)
            for card in cards.values()
            if (not card.locked or card.held) and (buyable is None or card.goods in buyable)]
