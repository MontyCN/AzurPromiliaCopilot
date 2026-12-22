"""
Buying what the plan asks for (ALAS module/shop/clerk.py ShopClerk): the card is found, its dialog (its panel in
特殊兑换) must show the goods, the quantity is set with ui_ensure_index, and the price on the button must be the
price of the data times the quantity; only then the button is tapped. After the 获得 popup the card is read again:
what is left of its limit went down by what was bought. Planned and bought are logged for every shop.
"""
import time
from dataclasses import dataclass

from alasio.base.timer import Timer
from alasio.ext.cache import cached_property
from alasio.logger import logger

from assets.base.popup.asset import GET_REWARD
from module.base.server_day import server_date, server_day, server_week
from module.config.config_file import ConfigFile
from module.exception import GameNotRunningError
from module.ocr.ocr import Digit, Ocr
from tasks.codex.plan import labour_order
from tasks.codex.record import CodexRecord
from tasks.shop.keywords import ShopGoods
from tasks.shop.planner import FILTER_DEFAULT, GACHA, Offer, filter_wanted, goods_class, plan_purchase
from tasks.shop.ui import PriceOcr, ShopUI, parse_price, same_goods, shop_offers


@dataclass
class ShopDialog:
    """The dialog (or panel) a card opens: where it shows the goods, the quantity and the price"""
    name: str
    # Shows while the dialog is open (its X; the buy button of a panel)
    check: object
    # The goods
    title: Ocr
    # The quantity and its + / -
    quantity: Digit
    plus: object
    minus: object
    # The price on the buy button, the quantity times the price of one
    price: PriceOcr
    # The buy button
    confirm: object
    # Closes the dialog, None for a panel
    close: object = None


def plan_text(plan):
    return ', '.join(f'{g.cn}({g.id}) x{n}' for g, n in plan) or 'nothing'


class ShopReceipt:
    """
    The purchases that were confirmed and not read yet, one per counter, config/<config name>.shop_receipt.json. When
    the connection breaks in between, the next trade of the same counter has to find out whether it was made. The
    trades of other counters leave it alone: 礼物 of 闪亮奇珍 are counted by Affinity, everything else there by Shop.
    """

    def __init__(self, config, counter):
        """
        Args:
            config (Config):
            counter (str): What the purchases are counted for
        """
        self.file = ConfigFile(config, 'shop_receipt')
        self.counter = counter

    def _load(self):
        data = self.file.load() if self.file.exists() else {}
        return data if isinstance(data, dict) else {}

    def open(self, card, count):
        self.file.save({**self._load(), self.counter: {
            'id': card.goods.id, 'count': count, 'left': card.left, 'time': int(time.time())}})

    def unmoved(self):
        """
        The limit was read after the purchase and had not moved: if it is refreshed before the next look, that says
        that nothing was bought
        """
        data = self._load()
        if isinstance(data.get(self.counter), dict):
            data[self.counter]['unmoved'] = True
            self.file.save(data)

    def close(self):
        data = self._load()
        if data.pop(self.counter, None) is not None:
            self.file.save(data)

    def pending(self):
        """
        Returns:
            dict: {'id', 'count', 'left', 'time'} of the open purchase, {} if there is none. What was spent counts for
                its game week, one of an earlier week is over
        """
        data = self._load().get(self.counter)
        if not isinstance(data, dict) or not all(isinstance(data.get(k), int) for k in ('id', 'count', 'left', 'time')):
            return {}
        return data if server_week(data['time']) == server_week() else {}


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


# A shop that was not reached or not read is tried again after this many minutes, and after this many failures of a
# day the next day only: the village may not be open to the account yet
RETRY_MINUTES = 120
RETRY_TRIES = 3
# shop_bought(): the limit on the card did not go down; nothing on the page tells if something was bought
UNMOVED, UNTOLD = -1, -2


class ShopClerk(ShopUI):
    def shop_balance(self, read, timeout=4):
        """
        A balance as two frames in a row show it: the bar fades in with the page and one frame may be misread, and a
        balance not read is a shop without purchases until the next run.

        Args:
            read: Callable, the balance on the current frame, -1 if not read

        Returns:
            int: -1 if not read
        """
        last = -1
        for _ in self.loop(timeout=timeout):
            balance = read()
            if balance >= 0 and balance == last:
                break
            last = balance
        return last

    def shop_retry(self, name):
        """
        Call the current task again later today, or the next day if it failed RETRY_TRIES times today.

        Args:
            name (str): The shop that was not reached or not read
        """
        record = ConfigFile(self.config, 'shop_retry')
        data = record.load() if record.exists() else {}
        day = server_day()
        tries = data.get(name, {})
        count = tries.get('count', 0) + 1 if tries.get('day') == day else 1
        data[name] = {'day': day, 'count': count}
        record.save(data)
        if count >= RETRY_TRIES:
            logger.warning(f'{name}: failed {count} times today, next try tomorrow')
            self.config.task_delay(server_update=True)
        else:
            logger.info(f'{name}: failed {count} of {RETRY_TRIES} times today, next try in {RETRY_MINUTES} minutes')
            self.config.task_delay(minute=RETRY_MINUTES)

    @cached_property
    def shop_codex(self):
        """
        Returns:
            CodexRecord: What the kibo codex lacks, for the order of the eggs
        """
        return CodexRecord.for_config(self.config.config_name)

    @cached_property
    def shop_labour(self):
        """
        Returns:
            tuple[int, ...]: Work types by need, for the order of the eggs
        """
        return labour_order(self.config.config_name)

    def shop_dialog_goods(self, dialog, candidates):
        """
        Returns:
            ShopGoods | None: The goods the dialog shows, by its name among the goods of the shop
        """
        text = dialog.title.ocr_single_line(self.device.image)
        return ShopGoods.find_ocr(text, candidates=candidates)

    def shop_dialog_open(self, dialog, card, candidates):
        """
        Tap the card until its dialog shows its goods.

        Returns:
            bool:

        Pages:
            in: the page of the grid
            out: the dialog of the card
        """
        goods = card.goods
        for _ in self.loop(timeout=10):
            if self.appear(dialog.check):
                shown = self.shop_dialog_goods(dialog, candidates)
                if shown is not None and shown.cn == goods.cn:
                    return True
                if shown is None:
                    # the name fades in with the dialog
                    continue
                if dialog.close is None:
                    # a panel shows the card selected before, select this one
                    self.click_interval(card.button, interval=2)
                    continue
                # another dialog, close it
                logger.info(f'{dialog.name} shows {shown}, not {goods.cn}')
                self.click_interval(dialog.close, interval=2)
                continue
            if self.handle_reward():
                continue
            # A dialog slow to fade in takes a second tap on its item picture, which opens the item's detail over it
            # (JP 12-18, load 13: 2 s after the tap the 闪亮奇珍 dialog was still coming)
            self.click_interval(card.button, interval=3.5)
        logger.warning(f'{dialog.name}: the dialog of {goods.cn} did not open')
        return False

    def shop_dialog_close(self, dialog):
        """
        Pages:
            in: the dialog
            out: the page of the grid
        """
        if dialog.close is None:
            return
        for _ in self.loop(timeout=10):
            if not self.appear(dialog.check):
                return
            self.click_interval(dialog.close, interval=2)

    def shop_dialog_price(self, dialog):
        """
        Returns:
            int: The price on the buy button, -1 if not read. The texts of the button from the left: the currency
                icon reads as nothing or a leading 0 / O, a discount adds the struck-through price after the price
                (闪亮奇珍: [coin] 3000 30万 | 购买), the first number is the price
        """
        results = sorted(dialog.price.detect_and_ocr(self.device.image), key=lambda r: r.box[0])
        return parse_price(' '.join(r.ocr_text for r in results))

    def shop_dialog_quantity(self, dialog, goods, count):
        """
        Set the quantity and read it with the price on the button, once both stand.

        Returns:
            int: The quantity to buy, 0 if the dialog shows another quantity or another price than the data says

        Pages:
            in: the dialog of the goods
        """
        self.ui_ensure_index(count, letter=dialog.quantity, next_button=dialog.plus, prev_button=dialog.minus,
                             skip_first_screenshot=True)
        quantity = price = 0
        for _ in self.loop(skip_first=False, timeout=(2, 4)):
            quantity = dialog.quantity.ocr_single_line(self.device.image)
            price = self.shop_dialog_price(dialog)
            if 0 < quantity <= count and price == goods.price * quantity:
                if quantity < count:
                    # the game allows less: the limit or the currency is lower than read
                    logger.warning(f'{goods.cn}: x{quantity} allowed of x{count}')
                return quantity
        logger.warning(f'{dialog.name} shows {goods.cn} x{quantity} for {price}, '
                       f'not x{count} for {goods.price * count}, buy nothing')
        return 0

    def shop_buy(self, grid, dialog, card, count, candidates, receipt=None):
        """
        Buy `count` of the goods of a card. The buy button is tapped once: no second tap while the game is
        slow to answer, what was bought is read on the card after.

        Args:
            grid (ShopGrid):
            dialog (ShopDialog):
            card (ShopCard):
            count (int):
            candidates (list[ShopGoods]): Goods of the shop
            receipt (ShopReceipt | None): Keeps the purchase until it is read

        Returns:
            int: How many were bought, read on the card after. UNMOVED or UNTOLD if nothing tells that they were, the
                receipt stays open then

        Raises:
            GameNotRunningError: If the game went away meanwhile, the receipt stays open for the next run

        Pages:
            in: the page of the grid, the card in view
            out: the page of the grid
        """
        goods = card.goods
        logger.hr(f'Buy {goods.cn}({goods.id}) x{count}', level=3)
        view = self.shop_names(grid)
        if not self.shop_dialog_open(dialog, card, candidates):
            return 0
        quantity = self.shop_dialog_quantity(dialog, goods, count)
        if not quantity:
            self.shop_dialog_close(dialog)
            return 0
        logger.info(f'Buy {goods.cn} x{quantity} for {goods.price * quantity}')
        if receipt is not None:
            receipt.open(card, quantity)
        self.device.click(dialog.confirm)
        # it is over once the game takes the dialog away or shows what was bought: 获得, or the showcase of a 灵子
        # (live: 耕种之时, no 获得 popup). If something was bought is read after it
        done = shown = False
        back = Timer(2, count=4)
        for _ in self.loop(timeout=15):
            if self.handle_reward():
                done = shown = True
                back.clear()
                continue
            if self.appear(GET_REWARD):
                # the popup closes a moment after its tap (live: still up on the next screenshot)
                back.clear()
                continue
            if self.appear(dialog.check):
                back.clear()
                if done:
                    if dialog.close is None:
                        # the panel of 特殊兑换 stays
                        break
                    # a dialog that stays open after its purchase
                    self.click_interval(dialog.close, interval=2)
                continue
            done = True
            if not back.started():
                back.start()
            if back.reached():
                break
            self.ui_additional()
        else:
            logger.warning(f'{goods.cn}: the purchase did not end')
            self.shop_dialog_close(dialog)
            if dialog.close is not None and self.appear(dialog.check):
                raise GameNotRunningError(f'{goods.cn}: the dialog does not answer after the purchase')
        self.shop_page_back(grid, goods, view)
        bought = self.shop_bought(grid, card, quantity, candidates, shown=shown)
        if receipt is not None and bought >= 0:
            receipt.close()
        elif receipt is not None and bought == UNMOVED:
            receipt.unmoved()
        return bought

    def shop_names(self, grid):
        """
        Returns:
            set[str]: Names of all goods whose cards are whole in view, of whatever section
        """
        everything = list(ShopGoods.instances.values())
        return {goods.cn for goods in self._read_cards(grid, everything, wanted_names=set())[1]}

    def shop_page_back(self, grid, goods, view, timeout=10):
        """
        No dialog on the screen says nothing about a purchase: with the connection gone the picture of the cloud game
        is black (live 12-22, cut right after the tap: counted as bought without a look at the card).

        Args:
            grid (ShopGrid):
            goods (ShopGoods): What was bought
            view (set[str]): shop_names() before the purchase. The grid does not scroll by it, only the card of goods
                sold out goes elsewhere
            timeout (int): Seconds

        Raises:
            GameNotRunningError: If this page of the shop does not come back
        """
        for _ in self.loop(timeout=timeout, skip_first=False):
            # The client of a phone says so, with the page behind it
            self._rescue_notice()
            self.shop_settle(grid)
            names = self.shop_names(grid)
            if names and len(names & view) >= min(2, len(view)):
                return
        raise GameNotRunningError(f'{goods.cn}: the page of the shop is gone after the purchase')

    def shop_settle_receipt(self, receipt, cards, candidates):
        """
        A purchase of an earlier run whose result was never read: what is left on the card tells if it was made.

        Args:
            receipt (ShopReceipt):
            cards (dict[ShopGoods, ShopCard]): shop_scan()
            candidates (list[ShopGoods]): Goods of the shop

        Returns:
            tuple[ShopGoods, int, bool]: What was bought then, 0 if the purchase was not made, and if more may be bought
                now. A purchase nothing tells about counts as made and is not repeated now. None if there is none
        """
        data = receipt.pending()
        receipt.close()
        goods = ShopGoods.instances.get(data.get('id'))
        if goods is None:
            return None
        count = data['count']
        if is_refreshed(goods, data['time']) and data.get('unmoved') is True:
            logger.info(f'{goods.cn}: a purchase of x{count} did not move its limit, which is new since: not made')
            return goods, 0, True
        if is_refreshed(goods, data['time']):
            logger.warning(f'{goods.cn}: a purchase of x{count} was cut off and its limit is new since, count it')
            return goods, count, True
        card = cards.get(goods)
        # A twin may be the card that was read, see shop_bought()
        twins = any(g != goods and same_goods(g, goods) for g in candidates)
        if card is None or card.left < 0 or data['left'] < 0 or twins:
            logger.warning(f'{goods.cn}: a purchase of x{count} was cut off, no limit tells if it was made, '
                           f'count it and buy none now')
            return goods, count, False
        made = min(max(data['left'] - card.left, 0), count)
        logger.info(f'{goods.cn}: a purchase of x{count} was cut off, left {data["left"]} -> {card.left}, '
                    f'bought x{made}')
        return goods, made, True

    def shop_bought(self, grid, card, quantity, candidates, shown=False, timeout=4):
        """
        Read the card again after a purchase. That the page is there proves nothing, it may be an old frame.

        Args:
            grid (ShopGrid):
            card (ShopCard): Before the purchase
            quantity (int):
            candidates (list[ShopGoods]): Goods of the shop
            shown (bool): If the game showed 获得
            timeout (int): Seconds for the limit to go down

        Returns:
            int: What is left on the card went down by. If no limit tells it (none on the card, an equal twin, the
                card is gone): `quantity` if the game showed it, or if it was all there was and the card left its
                place. UNMOVED if the limit did not go down, UNTOLD if nothing tells
        """
        goods = card.goods
        # goods with an equal twin (纯粹忆痕 2030101 and 2030201) are not told apart once one sold out and moved to the
        # end of its section (live: the twin read 2 -> 2 at the place of the one bought)
        twins = any(g != goods and same_goods(g, goods) for g in candidates)
        after = None
        gone = 0
        if not twins:
            for _ in self.loop(timeout=timeout, skip_first=False):
                after = next((c for c in self.shop_cards(grid, candidates, wanted_names={goods.cn},
                                                         read_unique_price=False)
                              if c.goods == goods and not c.others), None)
                if after is None or card.left < 0 or after.left < 0:
                    # Two frames, one may be misread
                    gone += 1
                    if gone >= 2:
                        break
                    continue
                gone = 0
                if after.left < card.left:
                    break
        if not twins and after is not None and card.left >= 0 and after.left >= 0:
            bought = card.left - after.left
            if bought <= 0:
                logger.warning(f'{goods.cn}: x{quantity} not bought by its card, left {card.left} -> {after.left}')
                return UNMOVED
            logger.attr('Bought', f'{goods.cn} x{bought}, left {card.left} -> {after.left}')
            if bought != quantity:
                logger.warning(f'{goods.cn}: bought x{quantity}, the card says x{bought}')
            return bought
        if shown or not twins and after is None and 0 < card.left <= quantity:
            logger.attr('Bought', f'{goods.cn} x{quantity}, left not read again')
            return quantity
        logger.warning(f'{goods.cn}: nothing tells if x{quantity} was bought')
        return UNTOLD

    def _kibo_planner_shop_hints(self):
        from tasks.kibo_planner.model import kibo_plan_hints

        data = kibo_plan_hints(self.config)
        wants = {int(k): int(v) for k, v in (data.get('shop_wants') or {}).items() if int(v) > 0}
        eggs = {int(k): float(v) for k, v in (data.get('egg_priority') or {}).items() if float(v) > 0}
        return wants or None, eggs or None

    def shop_trade(self, grid, dialog, candidates, balance, sections=None, buyable=None, book=None, counter='',
                   **plan_kwargs):
        """
        Read the grid, plan, buy, check (ALAS GeneralShop.run).

        Args:
            grid (ShopGrid):
            dialog (ShopDialog):
            candidates (list[ShopGoods]): Every goods of the shop(s) of the page: a card is told from its namesakes by
                price and period, so a narrowed list puts a card on the wrong goods (live 12-21: 清莹的星脉结晶*10 for
                300 taken for the weekly one for 1000)
            balance (int): The currency owned
            buyable (list[ShopGoods] | None): The goods the plan may buy, None for every candidate
            book (callable | None): (goods, count), called after each purchase to count it. Not once at the end: a run
                that is cut off would forget what it spent
            counter (str): Name of what `book` counts for, a purchase that was cut off is counted there by the next
                trade of this name. Default the shop of the candidates
            sections (tuple[int, ...] | list[int] | None): Ordered shop sections for early-stop scanning
            **plan_kwargs: plan_purchase()

        Returns:
            list[tuple[ShopGoods, int]]: What was bought

        Pages:
            in: the page of the grid
            out: the page of the grid
        """
        if 'kibo_wants' not in plan_kwargs or 'egg_priority' not in plan_kwargs:
            wants, eggs = self._kibo_planner_shop_hints()
            plan_kwargs.setdefault('kibo_wants', wants)
            plan_kwargs.setdefault('egg_priority', eggs)
        filter_text = plan_kwargs.get('filter_text', FILTER_DEFAULT)
        if buyable is None:
            buyable = candidates
        wanted = filter_wanted(buyable, filter_text, kibo_wants=plan_kwargs.get('kibo_wants'))
        reserve = plan_kwargs.get('reserve', 0)
        budget = plan_kwargs.get('budget', None)
        spendable = max(balance - reserve, 0)
        affordable = [
            g for g in wanted
            if g.price <= spendable and (budget is None or goods_class(g) == GACHA or g.price <= budget)
        ]
        if not affordable:
            logger.info(f'Skip grid scan: balance {balance} (reserve {reserve}, budget {budget}) affords nothing')
            logger.attr('ShopPlan', 'nothing')
            logger.attr('ShopPlanned', 'nothing')
            logger.attr('ShopBought', 'nothing')
            return []
        # A purchase nobody has read yet is looked up before anything is bought
        receipt = ShopReceipt(self.config, counter or f'shop_{candidates[0].shop}')
        scanned = affordable + [
            g for g in candidates if g.id == receipt.pending().get('id') and g not in affordable]
        cards = self.shop_scan(grid, candidates, wanted=scanned, sections=sections)
        cur_view = getattr(self, '_shop_scan_view', 0)
        first = unseen_first(cards, affordable, balance, buyable=buyable, **plan_kwargs)
        if first is not None:
            # a scan that missed a part of the grid plans the wrong goods (live: 危机讨伐 read from its end)
            logger.warning(f'{first.cn}({first.id}) would come first and was not seen, scan again')
            again = self.shop_scan(grid, candidates, wanted=scanned, sections=sections)
            cur_view = getattr(self, '_shop_scan_view', cur_view)
            for goods, card in again.items():
                if goods not in cards or (cards[goods].left < 0 <= card.left):
                    cards[goods] = card
            first = unseen_first(cards, affordable, balance, buyable=buyable, **plan_kwargs)
            if first is not None:
                logger.info(f'{first.cn}({first.id}) is not on the page')
        settled = self.shop_settle_receipt(receipt, cards, candidates)
        if settled is not None:
            goods, count, known = settled
            if count and book is not None:
                book(goods, count)
            if budget is not None and goods_class(goods) != GACHA:
                plan_kwargs['budget'] = max(budget - goods.price * count, 0)
            caps = plan_kwargs.get('caps')
            if caps and tuple(goods.item[:2]) in caps:
                item = tuple(goods.item[:2])
                plan_kwargs['caps'] = {**caps, item: max(caps[item] - count * max(int(goods.item[2] or 1), 1), 0)}
            if not known:
                buyable = [g for g in buyable if g != goods]
        plan = plan_purchase(shop_offers(cards, buyable), balance, **plan_kwargs)
        logger.attr('ShopPlan', plan_text(plan))
        bought = []
        # the grid is where the scan stopped, buy from the end back
        order = list(cards)
        plan.sort(key=lambda p: -order.index(p[0]) if p[0] in order else 0)
        for goods, count in plan:
            target = cards[goods].view if goods in cards and cards[goods].view >= 0 else -1
            forward = target > cur_view if target >= 0 else False
            card = self.shop_find(grid, goods, candidates, forward=forward)
            if card is None or card.locked or card.left == 0:
                bought.append((goods, 0))
                continue
            if target >= 0:
                cur_view = target
            if card.left > 0:
                count = min(count, card.left)
            count = self.shop_buy(grid, dialog, card, count, candidates, receipt=receipt)
            if count < 0:
                # The next purchase would take the place of the receipt
                logger.warning(f'{goods.cn}({goods.id}): not told if it was bought, no more purchases in this run')
                bought.append((goods, 0))
                break
            bought.append((goods, count))
            if count > 0 and book is not None:
                book(goods, count)
        planned = {g: n for g, n in plan}
        logger.attr('ShopPlanned', plan_text(plan))
        logger.attr('ShopBought', plan_text(bought))
        for goods, n in bought:
            if n != planned.get(goods, 0):
                logger.warning(f'{goods.cn}({goods.id}): planned x{planned.get(goods, 0)}, bought x{n}')
        return [(g, n) for g, n in bought if n > 0]


def unseen_first(cards, wanted, balance, buyable=None, **plan_kwargs):
    """
    What a full view of the grid would buy first, if the scan did not see it. Every goods with a periodic limit
    that the filter may buy and that was not seen counts as on sale with its whole limit, unless it needs a 星识等级
    that a locked card shows the account lacks (the game leaves goods far above the level out of the grid). Goods
    of a permanent limit leave the grid once sold out (live: 纯粹忆痕 after both were bought), a periodic one stays
    with 0 left until its refresh.

    Args:
        cards (dict[ShopGoods, ShopCard]): shop_scan()
        wanted (list[ShopGoods]):
        balance (int):
        buyable (list[ShopGoods] | None): shop_trade()
        **plan_kwargs: plan_purchase()

    Returns:
        ShopGoods | None:
    """
    locked = [card.goods.player_level for card in cards.values() if card.locked and card.goods.player_level]
    lacking = min(locked) if locked else None
    unseen = [Offer(goods=g, left=g.limit) for g in wanted if g not in cards and g.limit > 0
              and g.period in ('daily', 'weekly', 'monthly') and (lacking is None or g.player_level < lacking)]
    if not unseen:
        return None
    ideal = plan_purchase(shop_offers(cards, buyable) + unseen, balance, **plan_kwargs)
    if ideal and ideal[0][0] not in cards:
        return ideal[0][0]
    return None


def spent(bought):
    """
    Returns:
        int: The currency spent on what was bought
    """
    return sum(goods.price * n for goods, n in bought)
