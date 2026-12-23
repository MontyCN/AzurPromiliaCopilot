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
from assets.codex.shop.asset import SHOP_CHECK as CODEX_SHOP_CHECK
from assets.event.shop.asset import EVENT_SHOP_CHECK
from assets.freebies.asset import SHOP_CHECK
from assets.home.scene.asset import RARE_SHOP_CHECK
from assets.shop.world.asset import WORLD_SHOP_CHECK
from module.base.server_day import server_day, server_week
from module.config.config_file import ConfigFile
from module.ocr.ocr import Digit, Ocr
from tasks.codex.plan import labour_order
from tasks.codex.record import CodexRecord
from tasks.shop.keywords import ShopGoods
from tasks.shop.memory import is_refreshed
from tasks.shop.planner import FILTER_DEFAULT, GACHA, Offer, filter_wanted, goods_class, plan_purchase
from tasks.shop.ui import PriceOcr, ShopCard, ShopUI, parse_price, same_goods, shop_offers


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


def plan_text(plan, assumed=()):
    """
    Args:
        plan (list[tuple[ShopGoods, int]]):
        assumed (list[tuple[ShopGoods, int]]): Those of them nothing proves, see shop_settle_receipt()
    """
    return ', '.join(f'{g.cn}({g.id}) x{n}{" (assumed)" if (g, n) in assumed else ""}' for g, n in plan) or 'nothing'


class ShopReceipt:
    """
    The purchases that were confirmed and not read yet, by counter and goods, config/<config name>.shop_receipt.json.
    When the connection breaks in between, the next trade of the same counter has to find out whether they were made.
    The trades of other counters leave them alone: 礼物 of 闪亮奇珍 are counted by Affinity, everything else there by
    Shop.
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

    def _save(self, notes):
        """
        Args:
            notes (list[dict]):
        """
        data = self._load()
        data.pop(self.counter, None)
        if notes:
            data[self.counter] = {str(note['id']): note for note in notes}
        self.file.save(data)

    def open(self, card, count):
        """
        Args:
            card (ShopCard): Before the purchase
            count (int):

        Returns:
            dict: The note of the purchase
        """
        note = {'id': card.goods.id, 'count': count, 'left': card.left, 'time': int(time.time())}
        self._save([n for n in self.pending() if n['id'] != note['id']] + [note])
        return note

    def result(self, goods, bought):
        """
        Args:
            goods (ShopGoods):
            bought (int): What a look at the page says, UNMOVED or UNTOLD. The note stays then, with the mark
                `unmoved`: if the limit is refreshed before the next look, that says that nothing was bought
        """
        notes = self.pending()
        if bought >= 0:
            notes = [n for n in notes if n['id'] != goods.id]
        elif bought == UNMOVED:
            notes = [{**n, 'unmoved': True} if n['id'] == goods.id else n for n in notes]
        self._save(notes)

    def pending(self):
        """
        Returns:
            list[dict]: {'id', 'count', 'left', 'time'} of the open purchases, the oldest first. What was spent counts
                for its game week, one of an earlier week is over
        """
        data = self._load().get(self.counter)
        notes = list(data.values()) if isinstance(data, dict) else []
        notes = [n for n in notes if isinstance(n, dict) and all(
            isinstance(n.get(k), int) for k in ('id', 'count', 'left', 'time')) and n['id'] in ShopGoods.instances]
        return sorted((n for n in notes if server_week(n['time']) == server_week()), key=lambda n: n['time'])


# A shop that was not reached or not read is tried again after this many minutes, and after this many failures of a
# day the next day only: the village may not be open to the account yet
RETRY_MINUTES = 120
RETRY_TRIES = 3
# After a purchase: the limit on its card did not go down; nothing on the page tells if something was bought
UNMOVED, UNTOLD = -1, -2
# What shows a page of a shop, none of it is seen through a dialog or a popup
SHOP_PAGES = (RARE_SHOP_CHECK, SHOP_CHECK, CODEX_SHOP_CHECK, WORLD_SHOP_CHECK, EVENT_SHOP_CHECK)


class ShopClerk(ShopUI):
    # Of the last shop_trade(): what it planned, what is not told yet (its notes stay for the next trade), and the
    # currency it spent itself
    shop_plan = ()
    shop_untold = ()
    shop_spent = 0
    # Purchases of earlier runs taken for made without a proof, of all trades since it was cleared
    shop_assumed = ()
    # Locked goods the last shop_trade() kept the currency for, over all its scans
    shop_held = ()
    # What the last shop_trade() read before it bought, None without a scan, the goods it looked for in vain, and if the
    # scan proves that they are not in the list, see shop_scan_whole()
    shop_read = None
    shop_unseen = ()
    shop_whole = False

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

        Pages:
            in: the page of the grid, the card in view
            out: the page of the grid
        """
        goods = card.goods
        logger.hr(f'Buy {goods.cn}({goods.id}) x{count}', level=3)
        page = self.shop_page()
        # The grid does not scroll by a purchase, only the card of goods sold out goes elsewhere
        others = self.shop_names(grid) - {goods.cn}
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
        bought = self.shop_bought(grid, dialog, card, quantity, candidates, page=page, others=others)
        if receipt is not None:
            receipt.result(goods, bought)
        return bought

    def shop_page(self):
        """
        Returns:
            Asset | None: What shows the page of the shop on the screen, None if it is none known
        """
        return next((button for button in SHOP_PAGES if self.appear(button)), None)

    def shop_names(self, grid):
        """
        Returns:
            set[str]: Names of all goods whose cards are whole in view, of whatever section
        """
        everything = list(ShopGoods.instances.values())
        return {goods.cn for goods in self._read_cards(grid, everything, wanted_names=set())[1]}

    def shop_page_shown(self, grid, page=None, others=()):
        """
        No dialog on the screen says nothing about a purchase: with the connection gone the picture of the cloud game
        is black (live 12-22, cut right after the tap: counted as bought without a look at the card).

        Args:
            grid (ShopGrid):
            page (Asset | None): shop_page() before the purchase
            others (set[str]): Names of the goods in view that were not bought, they are still there

        Returns:
            bool: If the page of the shop is on the screen with nothing over it
        """
        if self.appear(GET_REWARD) or page is not None and not self.appear(page):
            return False
        if others:
            return len(self.shop_names(grid) & set(others)) >= min(2, len(others))
        # The last goods of a small shop: once sold out there may be no card at all
        return page is not None or bool(self.shop_names(grid))

    def shop_card_tells(self, grid, card, quantity, candidates):
        """
        Args:
            grid (ShopGrid):
            card (ShopCard): Before the purchase
            quantity (int):
            candidates (list[ShopGoods]): Goods of the shop

        Returns:
            int | None: What was bought as this view of the page says, 0 if the limit did not go down, None if it does
                not tell: no limit on the card, an equal twin, the card is gone with some left to buy, or its limit
                went down by more than was bought, a misread
        """
        goods = card.goods
        if card.left < 0 or has_twin(goods, candidates):
            return None
        after = next((c for c in self.shop_cards(grid, candidates, wanted_names={goods.cn}, read_unique_price=False)
                      if c.goods == goods and not c.others), None)
        if after is None:
            # All there was: the card leaves its place
            return quantity if card.left <= quantity else None
        if after.left < 0 or card.left - after.left > quantity:
            return None
        return max(card.left - after.left, 0)

    def shop_bought(self, grid, dialog, card, quantity, candidates, page=None, others=(), timeout=30):
        """
        What came of a purchase. The page alone proves nothing, it may be an old frame: the limit on the card has to go
        down, the card has to be gone after its last piece, or the game shows 获得. The popup may come late, over a page
        that was there already.

        Args:
            grid (ShopGrid):
            dialog (ShopDialog):
            card (ShopCard): Before the purchase
            quantity (int):
            candidates (list[ShopGoods]): Goods of the shop
            page (Asset | None): shop_page() before the purchase
            others (set[str]): Names of the other goods in view before it
            timeout (int): Seconds

        Returns:
            int: How many were bought. UNMOVED if the limit did not go down, UNTOLD if nothing tells

        Pages:
            in: the dialog, its buy button tapped
            out: the page of the grid
        """
        goods = card.goods
        shown = False
        last = result = None
        # The page is back: without 获得 yet, and with a card that says nothing new
        popup, unmoved = Timer(2), Timer(4, count=2)
        for _ in self.loop(timeout=(timeout, 10), skip_first=False):
            if self.handle_reward():
                shown = True
                unmoved.clear()
                continue
            # The client of a phone says that the connection is gone, with the page behind it
            self._rescue_notice()
            open_ = dialog.close is not None and self.appear(dialog.check)
            if open_ or not self.shop_page_shown(grid, page, others):
                unmoved.clear()
                if not open_:
                    # the showcase of a 灵子 (live: 耕种之时, no 获得 popup)
                    self.ui_additional()
                elif shown:
                    # a dialog that stays open after its purchase
                    self.click_interval(dialog.close, interval=2)
                continue
            if not unmoved.started():
                self.shop_settle(grid)
                last = None
                popup.reset()
                unmoved.reset()
                continue
            tells = self.shop_card_tells(grid, card, quantity, candidates)
            if tells is None and shown:
                tells = quantity
            # Two frames, one may be misread
            if tells and tells == last and (shown or popup.reached()):
                result = tells
                break
            if not tells and tells == last and unmoved.reached():
                result = UNTOLD if tells is None else UNMOVED
                break
            last = tells
        else:
            logger.warning(f'{goods.cn}: the page of the shop did not come back after the purchase')
            self.shop_dialog_close(dialog)
            result = quantity if shown else UNTOLD
        if result == UNMOVED:
            logger.warning(f'{goods.cn}: x{quantity} not bought by its card, left {card.left}')
        elif result == UNTOLD:
            logger.warning(f'{goods.cn}: nothing tells if x{quantity} was bought')
        else:
            logger.attr('Bought', f'{goods.cn} x{result} of x{quantity}, left {card.left} before, '
                                  f'获得 {"shown" if shown else "not seen"}')
        return result

    def shop_look_again(self, grid, note, candidates, sections=None, page=None):
        """
        A purchase that nothing told: one more look, now at the whole grid. The grid that moves is no old frame.

        Args:
            grid (ShopGrid):
            note (dict): Of ShopReceipt
            candidates (list[ShopGoods]): Goods of the shop
            sections (tuple[int, ...] | list[int] | None): shop_scan()
            page (Asset | None): shop_page() before the purchase

        Returns:
            int: How many were bought, UNMOVED or UNTOLD

        Pages:
            in: the page of the grid
            out: the page of the grid
        """
        goods = ShopGoods.instances[note['id']]
        logger.info(f'{goods.cn}({goods.id}): look at the page again')
        shown = False
        for _ in self.loop(timeout=(5, 5), skip_first=False):
            if self.handle_reward():
                shown = True
                continue
            self._rescue_notice()
            if self.shop_page_shown(grid, page):
                break
            self.ui_additional()
        else:
            return note['count'] if shown else UNTOLD
        told = UNTOLD
        if note['left'] >= 0 and not has_twin(goods, candidates):
            cards = self.shop_scan(grid, candidates, wanted=[goods], sections=sections)
            told = self.shop_told(note, cards, candidates, self.shop_page_shown(grid, page))
            card = cards.get(goods)
            if card is not None and not card.others and 0 <= card.left < note['left'] - note['count']:
                # Seconds after the purchase nobody else bought any: a misread
                told = UNTOLD
        if told == UNTOLD and shown:
            told = note['count']
        logger.attr('LookAgain', {UNMOVED: 'not bought, the limit is the same', UNTOLD: 'nothing tells'}.get(
            told, f'{goods.cn} x{told} bought'))
        return told

    @staticmethod
    def shop_told(note, cards, candidates, page_shown):
        """
        What the whole grid tells about a purchase.

        Args:
            note (dict): Of ShopReceipt
            cards (dict[ShopGoods, ShopCard]): shop_scan()
            candidates (list[ShopGoods]): Goods of the shop
            page_shown (bool): If the page of the shop is on the screen after the scan

        Returns:
            int: How many were bought, UNMOVED or UNTOLD
        """
        goods, count, left = ShopGoods.instances[note['id']], note['count'], note['left']
        if left < 0 or has_twin(goods, candidates):
            return UNTOLD
        card = cards.get(goods)
        if card is None or card.others:
            # Sold out by this purchase: goods of a permanent limit leave the grid, of the others no card is on sale
            sold = goods.period == 'permanent' if card is None else True
            return count if sold and count >= left and page_shown else UNTOLD
        if card.left < 0:
            return UNTOLD
        logger.info(f'{goods.cn}: left {left} -> {card.left}')
        return min(left - card.left, count) if card.left < left else UNMOVED

    def shop_settle_receipt(self, note, cards, candidates, page_shown):
        """
        A purchase of an earlier run whose result was never read.

        Args:
            note (dict): Of ShopReceipt
            cards (dict[ShopGoods, ShopCard]): shop_scan()
            candidates (list[ShopGoods]): Goods of the shop
            page_shown (bool): If the page of the shop is on the screen after the scan

        Returns:
            tuple[int, bool, bool]: What was bought then, UNTOLD if the page was not there to tell; if that is only
                assumed, which errs towards spending less; and if more may be bought now
        """
        goods, count = ShopGoods.instances[note['id']], note['count']
        if is_refreshed(goods, note['time']):
            if note.get('unmoved') is True:
                logger.info(f'{goods.cn}: a purchase of x{count} did not move its limit, which is new since: not made')
                return 0, False, True
            logger.warning(f'{goods.cn}: a purchase of x{count} was cut off and its limit is new since. '
                           f'Nothing proves it, it is assumed to be made and counted')
            return count, True, True
        told = self.shop_told(note, cards, candidates, page_shown)
        if told == UNTOLD and not page_shown:
            logger.warning(f'{goods.cn}: a purchase of x{count} was cut off and the page is not there to tell')
            return UNTOLD, False, False
        if told == UNTOLD:
            logger.warning(f'{goods.cn}: a purchase of x{count} was cut off and no limit tells if it was made. '
                           f'Nothing proves it, it is assumed to be made and counted, none is bought now')
            return count, True, False
        logger.info(f'{goods.cn}: a purchase of x{count} was cut off, bought x{max(told, 0)}')
        # Sold out by a card that is missing, the scan may have missed it
        return max(told, 0), told > 0 and goods not in cards, True

    def _kibo_planner_shop_hints(self):
        from tasks.kibo_planner.model import kibo_plan_hints

        data = kibo_plan_hints(self.config)
        wants = {int(k): int(v) for k, v in (data.get('shop_wants') or {}).items() if int(v) > 0}
        eggs = {int(k): float(v) for k, v in (data.get('egg_priority') or {}).items() if float(v) > 0}
        return wants or None, eggs or None

    def shop_scan_whole(self, grid):
        """
        Args:
            grid (ShopGrid):

        Returns:
            bool: If the last scan provably saw the list from its first to its last goods. Not known for a shop that
                does not tell
        """
        return False

    def shop_trade(self, grid, dialog, candidates, balance, sections=None, buyable=None, hold=(), book=None, counter='',
                   sold=(), early=False, **plan_kwargs):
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
            hold (list[ShopGoods]): Goods the currency is kept for while they are locked, see shop_hold()
            sold (list[ShopGoods]): Goods known to be sold out or out of reach, they are not looked for
            early (bool): With `save`, stop the scan once what is bought and saved for is read
            **plan_kwargs: plan_purchase()

        Returns:
            list[tuple[ShopGoods, int]]: What was bought, with the purchases of earlier runs that were settled now.
                What it spent itself is `shop_spent`

        Pages:
            in: the page of the grid
            out: the page of the grid
        """
        self.shop_plan = self.shop_untold = ()
        self.shop_spent = 0
        self.shop_held = []
        self.shop_read = None
        self.shop_unseen = []
        self.shop_whole = False
        if 'kibo_wants' not in plan_kwargs or 'egg_priority' not in plan_kwargs:
            wants, eggs = self._kibo_planner_shop_hints()
            plan_kwargs.setdefault('kibo_wants', wants)
            plan_kwargs.setdefault('egg_priority', eggs)
        filter_text = plan_kwargs.get('filter_text', FILTER_DEFAULT)
        if buyable is None:
            buyable = candidates
        wanted = filter_wanted(buyable, filter_text, kibo_wants=plan_kwargs.get('kibo_wants'))
        wanted = [g for g in wanted if g not in sold]
        reserve = plan_kwargs.get('reserve', 0)
        budget = plan_kwargs.get('budget', None)
        spendable = max(balance - reserve, 0)
        affordable = [
            g for g in wanted
            if g.price <= spendable and (budget is None or goods_class(g) == GACHA or g.price <= budget)
        ]
        # A purchase nobody has read yet is looked up before anything is bought, also when nothing can be bought
        receipt = ShopReceipt(self.config, counter or f'shop_{candidates[0].shop}')
        notes = receipt.pending()
        if not affordable and not notes:
            logger.info(f'Skip grid scan: balance {balance} (reserve {reserve}, budget {budget}) affords nothing')
            logger.attr('ShopPlan', 'nothing')
            logger.attr('ShopPlanned', 'nothing')
            logger.attr('ShopBought', 'nothing')
            return []
        opened = [ShopGoods.instances[note['id']] for note in notes]
        # the candidates of gifts are the ones wanted today
        candidates = list(candidates) + [g for g in opened if g not in candidates]
        # What is saved for has to be seen too, or the plan spends the balance on what comes after it
        save = plan_kwargs.get('save', False)
        looked = wanted if save else affordable

        def missed():
            page = remembered(cards, sold)
            if save:
                return unseen_before(page, looked, balance, buyable=buyable, **plan_kwargs)
            return unseen_first(page, looked, balance, buyable=buyable, **plan_kwargs)

        scanned = looked + [g for g in opened if g not in looked]

        def enough(seen):
            shop_hold(seen, hold)
            return plan_decided(seen, looked, balance, buyable=buyable, **plan_kwargs)[1]

        scan_kwargs = dict(wanted=scanned, sections=sections)
        # a purchase that is looked up has to be on a card, wherever it is
        if save and early and not notes:
            scan_kwargs['enough'] = enough
        cards = self.shop_scan(grid, candidates, **scan_kwargs)
        self.shop_held = shop_hold(cards, hold)
        cur_view = getattr(self, '_shop_scan_view', 0)
        first = missed()
        if first is not None:
            # a scan that missed a part of the grid plans the wrong goods (live: 危机讨伐 read from its end)
            logger.warning(f'{first.cn}({first.id}) would come first and was not seen or its limit not read, '
                           f'scan again')
            again = self.shop_scan(grid, candidates, **scan_kwargs)
            cur_view = getattr(self, '_shop_scan_view', cur_view)
            for goods, card in again.items():
                old = cards.get(goods)
                if old is None or old.left < 0 <= card.left or (old.others and not card.others):
                    cards[goods] = card
            self.shop_held = shop_hold(cards, hold)
            first = missed()
            if first is not None:
                logger.info(f'{first.cn}({first.id}) is not on the page, or its limit is not readable')
        self.shop_read = dict(cards)
        self.shop_unseen = [g for g in looked if g not in cards]
        self.shop_whole = bool(self.shop_unseen) and self.shop_scan_whole(grid)
        settled, assumed, untold = [], [], []
        # Goods nobody can tell the purchases left of: with `save` nothing that comes after them is bought
        unclear = [first] if first is not None else []
        orderable = buyable
        page = self.shop_page()
        for note in notes:
            goods = ShopGoods.instances[note['id']]
            count, guess, more = self.shop_settle_receipt(
                note, cards, candidates, page_shown=self.shop_page_shown(grid, page))
            receipt.result(goods, count)
            if not more:
                buyable = [g for g in buyable if g != goods]
                unclear.append(goods)
            if count == UNTOLD:
                untold.append(goods)
            if count <= 0:
                continue
            settled.append((goods, count))
            if guess:
                assumed.append((goods, count))
            if book is not None:
                book(goods, count)
            if budget is not None and goods_class(goods) != GACHA:
                budget = max(budget - goods.price * count, 0)
                plan_kwargs['budget'] = budget
            caps = plan_kwargs.get('caps')
            if caps and tuple(goods.item[:2]) in caps:
                item = tuple(goods.item[:2])
                plan_kwargs['caps'] = {**caps, item: max(caps[item] - count * max(int(goods.item[2] or 1), 1), 0)}
        cards = remembered(cards, sold)
        plan = plan_purchase(shop_offers(cards, buyable), balance, **plan_kwargs)
        if save and unclear:
            order = purchase_order(cards, looked, buyable=orderable, **plan_kwargs)
            stop = min((order.index(g) for g in unclear if g in order), default=None)
            if stop is not None:
                logger.warning(f'Buy nothing that comes after {order[stop].cn}({order[stop].id}) today')
                plan = [(g, n) for g, n in plan if g in order[:stop]]
        plan = plan_unlocked(plan, cards)
        self.shop_plan = tuple(plan)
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
                note = next((n for n in receipt.pending() if n['id'] == card.goods.id), None)
                if note is not None:
                    count = self.shop_look_again(grid, note, candidates, sections=sections, page=page)
                    receipt.result(card.goods, count)
                    # the grid is where that look ended
                    cur_view = getattr(self, '_shop_scan_view', cur_view)
            if count < 0:
                # Nothing is counted, the next trade looks it up first
                untold.append(goods)
                bought.append((goods, 0))
                if count == UNMOVED:
                    logger.warning(f'{goods.cn}({goods.id}): not bought as far as its limit tells, go on')
                    continue
                logger.warning(f'{goods.cn}({goods.id}): not told if it was bought, no more purchases in this shop now')
                break
            bought.append((goods, count))
            self.shop_spent += goods.price * count
            if count > 0 and book is not None:
                book(goods, count)
        planned = {g: n for g, n in plan}
        logger.attr('ShopPlanned', plan_text(plan))
        logger.attr('ShopBought', plan_text(bought))
        for goods, n in bought:
            if n != planned.get(goods, 0):
                logger.warning(f'{goods.cn}({goods.id}): planned x{planned.get(goods, 0)}, bought x{n}')
        if settled:
            logger.attr('ShopSettled', plan_text(settled, assumed))
        if untold:
            logger.attr('ShopUntold', ', '.join(f'{g.cn}({g.id})' for g in untold))
        self.shop_untold = tuple(untold)
        self.shop_assumed = (*self.shop_assumed, *assumed)
        return settled + [(g, n) for g, n in bought if n > 0]


def remembered(cards, sold):
    """
    Goods that were not looked for because they are known to be sold out: with 0 left they still tell the plan that
    there is a cheaper tier (cheapest_tiers()). A permanent goods leaves the grid.

    Args:
        cards (dict[ShopGoods, ShopCard]): shop_scan()
        sold (list[ShopGoods]): shop_trade()

    Returns:
        dict[ShopGoods, ShopCard]: With a card for each of them
    """
    return {**cards, **{goods: ShopCard(goods=goods, button=None, left=0, price=goods.price)
                        for goods in sold if goods not in cards and goods.period != 'permanent'}}


def shop_hold(cards, hold):
    """
    Mark the locked cards of goods the player wants first: the plan counts them as on sale, so their price is not spent
    on what comes after them, and plan_unlocked() takes them out before anything is bought.

    Args:
        cards (dict[ShopGoods, ShopCard]): shop_scan()
        hold (list[ShopGoods]):

    Returns:
        list[ShopGoods]: Locked goods the currency is kept for
    """
    for card in cards.values():
        card.held = card.locked and card.left != 0 and card.goods in hold
    return [goods for goods, card in cards.items() if card.held]


def plan_unlocked(plan, cards):
    """
    Returns:
        list[tuple[ShopGoods, int]]: The plan without the locked goods the currency is kept for
    """
    kept = [(goods, count) for goods, count in plan if goods in cards and cards[goods].locked]
    if kept:
        logger.info(f'Kept {spent(kept)} for locked goods: {plan_text(kept)}')
    return [(goods, count) for goods, count in plan if (goods, count) not in kept]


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


def has_twin(goods, candidates):
    """
    Goods with an equal twin (纯粹忆痕 2030101 and 2030201) are not told apart once one sold out and moved to the end of
    its section (live: the twin read 2 -> 2 at the place of the one bought).
    """
    return any(g != goods and same_goods(g, goods) for g in candidates)


def limit_read(card, cards):
    """
    Args:
        card (ShopCard):
        cards (dict[ShopGoods, ShopCard]): shop_scan()

    Returns:
        bool: Whether the card tells the purchases left of its goods. It does not with a limit line that was not read,
            nor sold out when a namesake not seen may be the sold out one (青华幼狐的回响 is there twice)
    """
    if any(goods not in cards or cards[goods].others for goods in card.others):
        return False
    return card.locked or card.left >= 0 or card.goods.limit < 0


def purchase_order(cards, wanted, buyable=None, **plan_kwargs):
    """
    Args:
        cards (dict[ShopGoods, ShopCard]): shop_scan()
        wanted (list[ShopGoods]): What the filter may buy, goods without a card or a limit read (limit_read()) count as
            on sale with their whole limit
        buyable (list[ShopGoods] | None): shop_trade()
        **plan_kwargs: plan_purchase()

    Returns:
        list[ShopGoods]: Everything the plan would buy with money enough, in its order
    """
    cards = {goods: card for goods, card in cards.items() if limit_read(card, cards)}
    unseen = [Offer(goods=g, left=g.limit) for g in wanted if g not in cards and g.limit > 0]
    offers = shop_offers(cards, buyable) + unseen
    plan_kwargs = {**plan_kwargs, 'save': False, 'budget': None}
    price = sum(o.goods.price * max(o.left, 0) for o in offers) + plan_kwargs.get('reserve', 0)
    return [goods for goods, _ in plan_purchase(offers, price, **plan_kwargs)]


def unseen_before(cards, wanted, balance, buyable=None, **plan_kwargs):
    """
    For a shop that is saved for (`save` of plan_purchase()): its sold out goods stay on the page, so goods without a
    card were missed by the scan, whatever their limit. So were goods whose card does not tell what is left of them.

    Args:
        cards (dict[ShopGoods, ShopCard]): shop_scan()
        wanted (list[ShopGoods]):
        balance (int):
        buyable (list[ShopGoods] | None): shop_trade()
        **plan_kwargs: plan_purchase()

    Returns:
        ShopGoods | None: The first goods missed, if the plan would buy something that comes after them
    """
    order = purchase_order(cards, wanted, buyable=buyable, **plan_kwargs)
    missed = next((i for i, goods in enumerate(order)
                   if goods not in cards or not limit_read(cards[goods], cards)), None)
    if missed is None:
        return None
    plan = plan_purchase(shop_offers(cards, buyable), balance, **plan_kwargs)
    return order[missed] if any(order.index(goods) > missed for goods, _ in plan) else None


def plan_decided(cards, wanted, balance, buyable=None, **plan_kwargs):
    """
    For a shop that is saved for (`save` of plan_purchase()): goods that were not read count as on sale with their whole
    limit. If the plan then only holds goods that were read, up to the one it saves for, the others do not change it.

    Args:
        cards (dict[ShopGoods, ShopCard]): What was read so far, after shop_hold()
        wanted (list[ShopGoods]):
        balance (int):
        buyable (list[ShopGoods] | None): shop_trade()
        **plan_kwargs: plan_purchase()

    Returns:
        tuple[list[tuple[ShopGoods, int]], bool]: The plan, and if it is final
    """
    cards = {goods: card for goods, card in cards.items() if limit_read(card, cards)}
    unseen = [Offer(goods=g, left=g.limit) for g in wanted if g not in cards and g.limit > 0]
    stop = []
    plan = plan_purchase(shop_offers(cards, buyable) + unseen, balance, stop=stop, **plan_kwargs)
    return plan, all(goods in cards for goods in [*(goods for goods, _ in plan), *stop])


def spent(bought):
    """
    Returns:
        int: The currency spent on what was bought
    """
    return sum(goods.price * n for goods, n in bought)
