import re
from collections import Counter

from alasio.base.timer import Timer, getnow
from alasio.logger import logger

from assets.base.popup.asset import TRADE_ERROR_CHECK
from assets.home.order.asset import ORDER_MATERIAL, ORDER_REFRESH, ORDER_SUBMIT
from module.base.button import ClickButton
from module.base.lang import game_lang
from module.base.words import has_word
from module.ocr.ocr import Digit, DigitCounter, Ocr
from module.ui.draggable_list import DragList
from tasks.base.page import page_home_order
from tasks.home.base import CoinOcr, HomeUI, coin_plausible, home_coin_guide, known_player_level
from tasks.home.keywords import HomeOrder as OrderKeyword
from tasks.home.ocr import NeedCounter

# Home coins at the top right of the order board
OCR_ORDER_COIN = CoinOcr((1075, 24, 1173, 53), name='OCR_ORDER_COIN')
# "订单上限: 8/15", the number of orders on the board
OCR_ORDER_COUNT = DigitCounter((757, 62, 900, 86), name='OCR_ORDER_COUNT')
# "总刷新次数: 6" at the bottom right, the free refreshes of the cards left
OCR_ORDER_REFRESH = Digit((1212, 668, 1270, 692), name='OCR_ORDER_REFRESH')
# The part of the board where a whole card is visible, a submit button outside it is on a clipped card
ORDER_VIEW = (420, 100, 1250, 612)
# order_drag() moves it, by a finger that is always the same
ORDER_BOARD = DragList('ORDER_VIEW', ORDER_VIEW)
# Pitch of the cards on the board, in rows and columns; the label 提交材料 of the first card at the top
ORDER_ROW = 330
ORDER_COLUMN = 202
ORDER_FIRST = (502, 266)
# Drags from the top of the board to its end: 15 cards are 4 rows, a drag moves the board 75 to 255 px
ORDER_DRAGS = 8
# The refresh icon of a card from its label 提交材料
ORDER_REFRESH_OFFSET = (92, -114)
# Top-left of the CN submit label relative to the material label of the same card.
ORDER_SUBMIT_DY = 116
# Tier pill above the card title -> HomeOrder.level
ORDER_TIERS = {'普通': 1, '中级': 2, '高级': 3}
REGEX_ORDER_REWARD = re.compile(r'[Xx×]\s*(\d+)')
# Orders a week the battle pass asks (完成8个家园交易站订单), the weekly activity asks 5
ORDER_WEEKLY = 8
GUIDE_ORDER_UPGRADES = (29, 44)  # One level before the higher reward bracket opens.
GUIDE_EMPTY_BOARD_PLACES = 4  # One daily refresh adds four orders.


class OrderTitleOcr(Ocr):
    # 镜铁工艺特级委托 read as 竞铁 (live 2026-12-21), as close to 空铁工艺特级委托 as to its own title
    OCR_REPLACE = {'cn': [
        (r'竞铁', '镜铁'),
    ]}


def near(button, other, distance=40):
    """
    Returns:
        bool: If two 提交订单 buttons are at the same place of the board
    """
    x, y = button.area.center()
    ox, oy = other.area.center()
    return abs(ox - x) < distance and abs(oy - y) < distance


def guide_costly_order(order):
    refs = {need[:2] for need in order.needs}
    return (order.level == 2 and bool(refs & {('common_item', 303007), ('common_item', 353005)})) or (
        order.level == 3 and ('common_item', 1200008) in refs
    )


def order_candidates(title):
    """
    Return one representative `OrderKeyword` per distinct `(level, needs, reward)` signature
    matching `title` via OCR. The JP client gives some orders one name where CN has two: 軽羽の冠の大量依頼 is
    轻羽冠批量委托 (8) and 轻羽冠大量委托 (28), the counter of the card tells them apart.
    """
    matched = OrderKeyword.find_ocr(title)
    if matched is None:
        return []
    shown = 'jp' if game_lang() == 'jp' and matched.jp else 'cn'
    seen = {}
    for order in OrderKeyword.instances.values():
        if getattr(order, shown) != getattr(matched, shown):
            continue
        sig = (order.level, order.needs, order.reward)
        if sig not in seen or order.id < seen[sig].id:
            seen[sig] = order
    return [seen[sig] for sig in sorted(seen, key=lambda s: seen[s].id)]


def parse_order_reward(text, expected=()):
    """
    Parse the coin reward displayed on an order card (e.g. 'X40000', '0X16000W', '0X80001').
    When `expected` candidate rewards are provided, ignores trailing badge noise like the UP icon.
    """
    m = REGEX_ORDER_REWARD.search(text or '')
    digits = m.group(1) if m else re.sub(r'\D', '', text or '')
    if not digits:
        return 0
    val = int(digits)
    if not expected:
        return val
    valid = sorted({int(r) for r in expected if r > 0}, reverse=True)
    if val in valid:
        return val
    for r in valid:
        if digits.startswith(str(r)):
            return r
    return val


def split_counters(text, slot_needs):
    """
    Counters that OCR read as one text, "8/2511/83" for 8/25 and 11/83: each part between two slashes is the need of
    one counter followed by the owned amount of the next one, the need is one of the known ones of its slot.

    Args:
        text (str):
        slot_needs (list[list[int]]): Needed amounts each counter may show, in order

    Returns:
        list[str]: The counters, ["8/25", "11/83"]; [text] if it is not cut into known needs
    """
    parts = re.sub(r'\s', '', text).split('/')
    if len(parts) < 3 or not all(p.isdigit() for p in parts):
        return [text]
    out = []
    have = parts[0]
    for idx, part in enumerate(parts[1:-1]):
        needs = slot_needs[idx] if idx < len(slot_needs) else ()
        cut = [str(n) for n in needs if part.startswith(str(n)) and len(part) > len(str(n))]
        if len(cut) != 1:
            return [text]
        out.append(f'{have}/{cut[0]}')
        have = part[len(cut[0]):]
    out.append(f'{have}/{parts[-1]}')
    return out


def disambiguate_order(candidates, need_counts=None, reward=0, level=0, player_level=0):
    """
    Pick the matching order among distinct same-name candidates (e.g. 烟花工坊大采购 20/67 vs 25/83,
    迷你狼神石俑委托 Lv1 7000 vs Lv3 40000) using displayed required counts, tier badge, reward,
    and player level.
    """
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    pool = list(candidates)
    if need_counts:
        counts = tuple(int(c) for c in need_counts)
        exact = [o for o in pool if tuple(n[2] for n in o.needs) == counts]
        if exact:
            pool = exact
        else:
            partial = [o for o in pool if any(c in {n[2] for n in o.needs} for c in counts)]
            if partial:
                pool = partial
    if len(pool) > 1 and level in (1, 2, 3):
        by_level = [o for o in pool if o.level == level]
        if by_level:
            pool = by_level
    if len(pool) > 1 and reward > 0:
        by_reward = [o for o in pool if o.reward and o.reward[0][2] == reward]
        if by_reward:
            pool = by_reward
    if len(pool) == 1:
        return pool[0]
    if player_level and player_level >= 15:
        return max(pool, key=lambda o: (o.level, o.reward[0][2] if o.reward else 0, o.id))
    # Prefer standard repeatable orders (id >= 1100000) over one-off tutorial order (1000001)
    return max(pool, key=lambda o: (o.id >= 1100000, o.level, o.reward[0][2] if o.reward else 0))


def _format_order_demand(order, have, need):
    if isinstance(have, (tuple, list)) and isinstance(need, (tuple, list)):
        pairs = ', '.join(f'{h}/{n}' for h, n in zip(have, need))
        return f'{order.cn} {pairs}'
    return f'{order.cn} {have}/{need}'


class HomeOrder(HomeUI):
    def _read_order_tier(self, x, y):
        text = Ocr((x - 20, y - 62, x + 75, y - 38), name='OCR_ORDER_TIER').ocr_single_line(self.device.image)
        for name, level in ORDER_TIERS.items():
            if has_word(text, name):
                return level
        return 0

    def _read_order_reward(self, x, y, candidates):
        text = Ocr((x - 15, y + 84, x + 80, y + 112), name='OCR_ORDER_REWARD').ocr_single_line(self.device.image)
        expected = [o.reward[0][2] for o in candidates if o.reward]
        return parse_order_reward(text, expected=expected)

    def _read_order_counters(self, x, y, candidates):
        image = self.device.image
        max_needs = max(len(o.needs) for o in candidates)
        if max_needs <= 1:
            all_needs = sorted({o.needs[0][2] for o in candidates if o.needs})
            # the JP counter is wider (167/167)
            right = 95 if game_lang() == 'jp' else 70
            have, _, need = NeedCounter((x - 15, y + 60, x + right, y + 84), needs=all_needs,
                                        name='OCR_ORDER_COUNTER').ocr_single_line(image)
            return [(have, need)] if need in all_needs else []
        hits = sorted(
            Ocr((x - 55, y + 58, x + 115, y + 86), name='OCR_ORDER_COUNTERS').detect_and_ocr(image),
            key=lambda r: r.box[0],
        )
        slot_needs = [
            sorted({o.needs[idx][2] for o in candidates if len(o.needs) > idx})
            for idx in range(max_needs)
        ]
        all_need_vals = sorted({n[2] for o in candidates for n in o.needs})
        texts = [part for hit in hits for part in split_counters(hit.ocr_text, slot_needs)]
        parsed = []
        for idx, text in enumerate(texts):
            expected = slot_needs[idx] if idx < len(slot_needs) else all_need_vals
            have, _, need = NeedCounter((0, 0, 10, 10), needs=expected, name='OCR_ORDER_COUNTER').format_result(text)
            if need in expected:
                parsed.append((have, need))
        return parsed

    def order_cards(self):
        """
        The cards in view whose title and counter(s) are whole.

        Returns:
            list[tuple[int, int, OrderKeyword, int | tuple[int, ...], int | tuple[int, ...]]]:
                (x, y) of the label 提交材料, the order, have, need (int for 1-need orders, tuple for multi-need)
        """
        image = self.device.image
        cards = []
        for label in self.match_multi(ORDER_MATERIAL, search=ORDER_VIEW):
            x, y = label.area[:2]
            if y - 38 < ORDER_VIEW[1] or y + 84 > ORDER_VIEW[3]:
                continue
            title = OrderTitleOcr((x - 40, y - 38, x + 95, y - 14), name='OCR_ORDER_TITLE').ocr_single_line(image)
            candidates = order_candidates(title)
            if not candidates:
                logger.warning(f'Unknown order card at {(x, y)}: {title}')
                continue
            counters = self._read_order_counters(x, y, candidates)
            need_counts = [need for _, need in counters]
            if len(candidates) > 1:
                # Only do extra tier/reward OCR when required counts alone do not disambiguate
                exact = [o for o in candidates if tuple(n[2] for n in o.needs) == tuple(need_counts)]
                if len(exact) == 1:
                    order = exact[0]
                else:
                    level = self._read_order_tier(x, y)
                    reward = self._read_order_reward(x, y, candidates)
                    player_level = known_player_level(getattr(self, 'config', None), default=0)
                    order = disambiguate_order(
                        candidates, need_counts=need_counts, reward=reward, level=level, player_level=player_level
                    )
            else:
                order = candidates[0]
            if len(order.needs) == 1:
                if not counters or counters[0][1] != order.needs[0][2]:
                    logger.warning(f'Unreadable counter of {title} at {(x, y)}: {counters}')
                    continue
                have, need = counters[0]
                cards.append((x, y, order, have, need))
            else:
                if not counters:
                    logger.warning(f'Unreadable counters of {title} at {(x, y)}')
                    continue
                # Pair read counters to order.needs by required count (preserving order)
                remaining = list(counters)
                haves = []
                needs = []
                for req in (n[2] for n in order.needs):
                    match_idx = next((i for i, (_, n) in enumerate(remaining) if n == req), None)
                    if match_idx is not None:
                        h, n = remaining.pop(match_idx)
                        haves.append(h)
                        needs.append(n)
                    else:
                        haves.append(0)
                        needs.append(req)
                cards.append((x, y, order, tuple(haves), tuple(needs)))
        return cards

    def order_drag(self, down=True):
        """
        Drag the board by less than a row of cards, so the cards can be told apart after it.

        Args:
            down (bool): True to see the cards below, False to go back towards the top

        Returns:
            int: How far the cards moved, 0 at the end of the board
        """
        view = self.image_crop(ORDER_VIEW)
        before = [b.area[1] for b in self.match_multi(ORDER_MATERIAL, search=ORDER_VIEW)]
        if down:
            self.device.drag((980, 520), (980, 270), name='ORDER_DRAG')
        else:
            self.device.drag((980, 270), (980, 520), name='ORDER_DRAG_UP')
        ORDER_BOARD.wait_until_still(self, view)
        after = [b.area[1] for b in self.match_multi(ORDER_MATERIAL, search=ORDER_VIEW)]
        if not before or not after:
            return 0
        # the labels sit on a lattice of ORDER_ROW
        moved = (before[0] - after[0]) % ORDER_ROW
        if moved > ORDER_ROW - 10:
            moved = 0
        logger.attr('OrderDragged', moved)
        if moved:
            # a drag that moved the board is no stuck click; a traversal drags up and down a dozen times
            self.device.click_record_clear()
        return moved

    def order_top(self):
        """
        Drag the board back to its top; submitting orders leaves it where it was dragged to.
        """
        for _ in range(ORDER_DRAGS):
            if not self.order_drag(down=False):
                break

    # What order_submit_all() read on its way down, with nothing submitted: the board as it still is
    _order_board = None

    def _order_view_read(self, cards, offset):
        """
        Args:
            cards (dict): (row, column) of the board -> (order, have, need), gets the cards in view
            offset (int): px the board was dragged from its top
        """
        for x, y, order, have, need in self.order_cards():
            cell = (round((y + offset - ORDER_FIRST[1]) / ORDER_ROW), round((x - ORDER_FIRST[0]) / ORDER_COLUMN))
            cards[cell] = (order, have, need)

    def order_demands(self):
        """
        Every order of the board and what it still misses, read from the top of the board to its end, or by the
        order_submit_all() just before.

        Returns:
            list[tuple[OrderKeyword, int, int]]: (order, have, need)

        Pages:
            in: page_home_order
            out: page_home_order, at the end
        """
        cards, self._order_board = self._order_board, None
        if cards is None:
            self.order_top()
            cards = {}
            offset = 0
            for _ in range(ORDER_DRAGS):
                self._order_view_read(cards, offset)
                moved = self.order_drag()
                if not moved:
                    break
                offset += moved
        demands = [cards[cell] for cell in sorted(cards)]
        logger.attr('OrderDemands', [_format_order_demand(order, have, need) for order, have, need in demands])
        return demands

    def get_order_coin(self, record=True):
        """
        Returns:
            int: Coins there are at least: from a million on the page shows 1m, so two reads tell no income
        """
        coin = OCR_ORDER_COIN.ocr_single_line(self.device.image)
        if record:
            last = self.config.HomeCoin
            if coin_plausible(last.Value, last.Time, coin, getnow()):
                last.set(coin)
            else:
                logger.warning(f'Home coin {last.Value} -> {coin} is no read to trust, not noted')
        return coin

    def is_order_submit_at(self, button):
        """
        Returns:
            bool: If a 提交订单 button is still near the position of `button`
        """
        return any(near(button, other) for other in self.iter_order_submit())

    def iter_order_submit(self, guide=False):
        """
        Returns:
            list[ClickButton]: The gold 提交订单 buttons on whole cards, from top to bottom
        """
        buttons = []
        for result in self.match_multi(ORDER_SUBMIT, search=ORDER_VIEW):
            x1, y1, x2, y2 = result.area
            if y1 >= ORDER_VIEW[1] and y2 <= ORDER_VIEW[3]:
                buttons.append(result)
        if guide and buttons:
            eligible = [(x, y + ORDER_SUBMIT_DY) for x, y, order, _, _ in self.order_cards()
                        if not guide_costly_order(order)]
            buttons = [b for b in buttons if any(abs(b.area[0] - x) <= 12 and abs(b.area[1] - y) <= 12
                                                 for x, y in eligible)]
        return buttons

    def order_count(self):
        """
        Returns:
            int | None: Orders on the board, 订单上限 N/15, None if unread: 0/15 is a board that is done
        """
        current, _, total = OCR_ORDER_COUNT.ocr_single_line(self.device.image)
        return current if total > 0 else None

    def order_submit_one(self, button):
        """
        Submit the order of a 提交订单 button and wait until it is gone.
        A submitted order leaves the board (订单上限 N/15 one less) and pays its coins, either tells it.

        Returns:
            bool | None: If the order left the board, False for a button that was fading out with its card, None if
                the trading post refused it (交易站操作错误)

        Pages:
            in: page_home_order
            out: page_home_order
        """
        logger.info(f'Submit order at {button.area}')
        coin = self.get_order_coin(record=False)
        count = self.order_count()
        self.device.click(button)
        timeout = Timer(5, count=10).start()
        changed = False
        refused = False
        for _ in self.loop(skip_first=False):
            if timeout.reached():
                logger.warning('Order submit timeout')
                break
            # on_page() closes the message, the card stays on the board
            if self.appear(TRADE_ERROR_CHECK):
                refused = True
            if not self.on_page(page_home_order):
                continue
            if refused:
                logger.warning(f'Order at {button.area} refused by the trading post')
                break
            if not changed:
                new = self.get_order_coin(record=False)
                if new > coin > 0:
                    logger.info(f'Home coin {coin} -> {new}')
                    self.config.HomeCoin.set(new)
                    changed = True
                now = self.order_count()
                if None not in (now, count) and now < count:
                    logger.info(f'Orders on the board {count} -> {now}')
                    changed = True
            # the card fades out after the coins change
            if changed and not self.is_order_submit_at(button):
                break
        # Each card has its own button, the same position may be clicked again for another card
        self.device.click_record_clear()
        if refused and not changed:
            return None
        return changed

    def order_submit_all(self, read=False):
        """
        Submit every order whose materials are already there, up to HomeOrder.MaxSubmit, from the top of the board to
        its end (a ready card in the last row needs every drag).

        Args:
            read (bool): order_demands() comes next: read the cards on the way, so the board is gone through once

        Returns:
            int: Orders submitted

        Pages:
            in: Any
            out: page_home_order
        """
        logger.hr('Home order', level=1)
        # HomeProduce submits too, the setting is of Home
        limit = self.config.cross_get('Home', 'HomeOrder', 'MaxSubmit', default=15)
        self.ui_ensure(page_home_order)
        self.get_order_coin()
        current, _, total = OCR_ORDER_COUNT.ocr_single_line(self.device.image)
        logger.attr('OrderCount', f'{current}/{total}')
        guide = home_coin_guide(self.config)
        if guide and 0 < current <= total - GUIDE_EMPTY_BOARD_PLACES and (
                known_player_level(self.config, default=0) in GUIDE_ORDER_UPGRADES):
            logger.info('Save the orders until the next reward bracket, with room for the next daily orders')
            return 0
        self.order_top()

        submitted = 0
        drags = 0
        cards = {}
        offset = 0
        self._order_board = None
        # Cards the trading post refused in this view, not tapped again until the board moves
        refused = []
        for _ in self.loop(skip_first=False):
            if submitted >= limit:
                logger.info(f'Reached the submit limit {limit}')
                break
            if not self.on_page(page_home_order):
                continue
            buttons = self.iter_order_submit(guide=True) if guide else self.iter_order_submit()
            buttons = [b for b in buttons if not any(near(b, r) for r in refused)]
            if buttons:
                done = self.order_submit_one(buttons[0])
                if done:
                    submitted += 1
                elif done is None:
                    refused.append(buttons[0])
                continue
            # nothing to submit in this view, look further down
            if read and not submitted:
                self._order_view_read(cards, offset)
            moved = self.order_drag() if drags < ORDER_DRAGS else 0
            if not moved:
                if read and not submitted:
                    self._order_board = cards
                break
            offset += moved
            drags += 1
            refused = []

        logger.attr('OrderSubmitted', submitted)
        if submitted:
            record = self.config.HomeOrderWeek
            record.update()
            record.set(record.Value + submitted)
            logger.attr('OrderWeek', f'{record.Value}/{ORDER_WEEKLY}')
        return submitted

    def order_refresh_left(self):
        """
        Returns:
            int: Free refreshes of the cards left, 总刷新次数
        """
        return OCR_ORDER_REFRESH.ocr_single_line(self.device.image)

    def order_refresh_one(self, x, y):
        """
        Refresh the card whose label 提交材料 is at (x, y): another order replaces it, one of 总刷新次数 is spent.

        Returns:
            bool: If the card changed and a refresh was spent

        Pages:
            in: page_home_order
            out: page_home_order
        """
        dx, dy = ORDER_REFRESH_OFFSET
        icons = self.match_multi(ORDER_REFRESH, search=(x + dx - 25, y + dy - 25, x + dx + 25, y + dy + 25))
        if not icons:
            logger.warning(f'No refresh icon on the card at {(x, y)}')
            return False
        icon = icons[0]
        left = self.order_refresh_left()
        logger.info(f'Refresh order at {icon.area}, {left} refreshes left')
        # no confirm, no cost but the counter (live 2026-12-17: 6 -> 5, the card flips to another order at once); one
        # tap only, a second would spend another refresh
        self.device.click(icon)
        timeout = Timer(6, count=12).start()
        for _ in self.loop():
            if 0 <= self.order_refresh_left() < left:
                break
            if timeout.reached():
                logger.warning('Order refresh timeout')
                return False
        self.wait_until_stable(ClickButton(ORDER_VIEW, name='ORDER_VIEW'))
        self.device.click_record_clear()
        logger.info(f'Order refreshed, {left - 1} refreshes left')
        return True

    def order_refresh(self, hopeless, limit):
        """
        Refresh the cards of the hopeless orders, worst first, with the free refreshes.

        Args:
            hopeless (list[OrderAssess]): OrderPlan.hopeless
            limit (int): Refreshes to spend at most

        Returns:
            int: Cards refreshed

        Pages:
            in: page_home_order
            out: page_home_order
        """
        from tasks.home.order_plan import order_sig
        left = self.order_refresh_left()
        logger.attr('OrderRefreshLeft', left)
        budget = min(left, limit)
        if budget <= 0 or not hopeless:
            return 0
        want = Counter(order_sig(a.order) for a in hopeless[:budget])
        logger.info(f'Refresh {sum(want.values())} hopeless orders: {[str(a) for a in hopeless[:budget]]}')
        self.order_top()
        refreshed = 0
        for _ in range(ORDER_DRAGS + 1):
            again = True
            while again and refreshed < budget:
                again = False
                for x, y, order, have, need in self.order_cards():
                    sig = order_sig(order)
                    if want[sig] <= 0 or y + ORDER_REFRESH_OFFSET[1] - 13 < ORDER_VIEW[1]:
                        continue
                    if not self.order_refresh_one(x, y):
                        return refreshed
                    want[sig] -= 1
                    refreshed += 1
                    # the new card is in its place, read the view again
                    again = True
                    break
            if refreshed >= budget or not +want or not self.order_drag():
                break
        logger.attr('OrderRefreshed', refreshed)
        return refreshed
