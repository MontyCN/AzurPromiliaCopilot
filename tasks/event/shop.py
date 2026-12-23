"""
星光商店, the shop of 祖灵战歌 for its points (流光棱片): one list of three sections, 阶段一 to 阶段三, four cards
a row. It closes with the event, and a player gets about half of what all of it costs: the purchase plan
(tasks/shop/planner.py) buys the goods of ShopEvent.First, then goes down the classes of ShopEvent.Filter, gacha tickets
first, and saves for the next goods it cannot pay yet. In the last days it spends what is left on what it can pay.
The first visit buys the goods of ShopEvent.First only, the player chose them, and lists the rest.
Goods that are locked (青华幼狐的回响: 花会缘结之约4种结局) are not saved for, unless ShopEvent.First names them.
"""
import re
import time
from datetime import timedelta

from alasio.base.timer import getnow
from alasio.logger import logger

from assets.freebies.asset import SHOP_DIALOG_CLOSE
from module.base.button import ClickButton
from module.base.server_day import server_day
from module.ocr.ocr import Digit, Ocr
from module.ui.draggable_list import DragList
from tasks.base.page import page_event_shop
from tasks.event.page import EventPage
from tasks.event.record import event_record_set, event_records, event_window
from tasks.shop.clerk import (
    ShopClerk, ShopDialog, ShopReceipt, limit_read, plan_decided, plan_text, plan_unlocked, shop_hold)
from tasks.shop.keywords import Shop
from tasks.shop.memory import ShopMemory, game_days
from tasks.shop.planner import ShopFilter, filter_wanted, plan_purchase
from tasks.shop.ui import CardGrid, PriceBarOcr, PriceOcr, ShopCard, shop_offers

# Nothing is saved for later goods this long before the end
SPEND_ALL = timedelta(days=2)
# Game days a reading of the shop counts: points spent by hand and earned again do not show in the balance
READING_DAYS = 3
# Four columns of cards; a drag starts in the gap between the second and the third
EVENT_SHOP_GRID = CardGrid(
    'EVENT_SHOP_GRID', area=(548, 76, 1226, 656),
    drag=DragList('EVENT_SHOP_GRID', area=(548, 76, 1226, 656), direction='down', drag_vector=(0.45, 0.55),
                  drag_area=(882, 120, 893, 640)))
# The headers 阶段一 .. 阶段三 of the sections: the text at the left of the grid
EVENT_SECTIONS = {'阶段一': 0, '阶段二': 1, '阶段三': 2, '第1段階': 0, '第2段階': 1, '第3段階': 2}
# The dialog of a card is the one of the 商城
EVENT_SHOP_DIALOG = ShopDialog(
    name='EVENT_SHOP_DIALOG',
    check=SHOP_DIALOG_CLOSE,
    title=Ocr((265, 195, 700, 240), name='OCR_EVENT_SHOP_DIALOG_TITLE'),
    quantity=Digit((716, 418, 956, 442), name='OCR_EVENT_SHOP_DIALOG_QUANTITY'),
    plus=ClickButton((962, 416, 1004, 444), name='EVENT_SHOP_DIALOG_PLUS'),
    minus=ClickButton((666, 416, 708, 444), name='EVENT_SHOP_DIALOG_MINUS'),
    price=PriceOcr((705, 458, 808, 494), name='OCR_EVENT_SHOP_DIALOG_PRICE'),
    confirm=ClickButton((690, 458, 980, 494), name='EVENT_SHOP_DIALOG_CONFIRM'),
    close=SHOP_DIALOG_CLOSE,
)
OCR_EVENT_POINTS = PriceBarOcr((996, 24, 1094, 52), name='OCR_EVENT_POINTS')


class EventShopMemory(ShopMemory):
    code = ('tasks/event/shop.py',)
    templates = ('assets/event/shop/EVENT_SHOP_CHECK', 'assets/freebies/SHOP_DIALOG_CLOSE')


class EventShop(ShopClerk, EventPage):
    @staticmethod
    def event_shops(event):
        """
        Returns:
            list[Shop]: Sections of the shop that sells for the points of an event, in the order of the page
        """
        return sorted((s for s in Shop.all() if s.currency == ('currency', event.points)), key=lambda s: s.id)

    def event_shop_open(self):
        """
        Returns:
            GameEvent | None: An event with a shop, not known to be over or to be missing on the events page today
        """
        records = event_records(self.config)
        for event in self.event_stage_events():
            _, end = event_window(self.config, event.id)
            if end is not None and getnow() > end or not self.event_shops(event):
                continue
            record = records.get(str(event.id), {})
            if record.get('day') == server_day() and record.get('tab') is False:
                continue
            return event
        return None

    def _read_cards(self, grid, candidates, wanted_names=None, skip_goods=None, read_unique_price=True):
        """
        The sections sell some goods twice, same name, price and limit (传奇星赐启辉礼盒): such a card is the one of
        its section, told by the header above it or by the goods of the section around it.
        """
        cards, matched = super()._read_cards(
            grid, candidates, wanted_names=wanted_names, skip_goods=skip_goods, read_unique_price=read_unique_price)
        if grid is not EVENT_SHOP_GRID:
            return cards, matched
        results = self._shop_det_cache[2]
        shops = sorted({g.shop for g in candidates})
        headers = sorted((r.box[1], EVENT_SECTIONS[text]) for r in results
                         if (text := r.ocr_text.replace(' ', '')) in EVENT_SECTIONS)  # cn-only: no header, no matter
        names = {}
        for goods in candidates:
            names.setdefault(goods.cn, set()).add(goods.shop)

        def total(card):
            # The limit in 限购：2/4: goods with two limits in one section (青华幼狐的回响, 3 and 4)
            x1, y1, x2, y2 = card.button.area
            for r in results:
                x, y = (r.box[0] + r.box[2]) / 2, (r.box[1] + r.box[3]) / 2
                res = re.search(r'\d/(\d+)$', r.ocr_text.replace(' ', ''))
                if res and x1 <= x <= x2 and y1 <= y <= y2:
                    return int(res[1])
            return 0

        def section(y):
            above = [index for top, index in headers if top < y]
            if above:
                return shops[above[-1]]
            if headers:
                return shops[max(headers[0][1] - 1, 0)]
            # No header in view, everything in it is of one section
            for keyword in matched:
                if len(names[keyword.cn]) == 1:
                    return keyword.shop
            return None

        for card in cards:
            twins = [g for g in candidates if g.shop == card.goods.shop and g.cn == card.goods.cn
                     and g.price == card.goods.price]
            if len({g.limit for g in twins}) > 1:
                limit = total(card)
                exact = [g for g in twins if g.limit == limit]
                if exact:
                    card.goods, card.others = exact[0], ()
                elif card.left > card.goods.limit > 0:
                    card.goods = next((g for g in twins if g.limit >= card.left), card.goods)
            if len(names[card.goods.cn]) == 1:
                continue
            known = section(card.button.area[1])
            shop = known or card.goods.shop
            twins = [g for g in candidates if g.shop == shop and g.cn == card.goods.cn and g.price == card.goods.price]
            if twins:
                card.goods = twins[0]
                if known and len(twins) == 1:
                    # Sold out, and no namesake of another section
                    card.others = ()
        return cards, matched

    def shop_scan(self, grid, candidates, wanted=None, sections=None, enough=None):
        """
        A drag or two that a slow phone missed look like the end of the list (JP 12-22: one section of three listed).
        The last section is always there, so a scan without it is done again, unless what was read is `enough`.
        """
        kwargs = dict(wanted=wanted, sections=sections, enough=enough)
        seen = super().shop_scan(grid, candidates, **kwargs)
        last = max(g.shop for g in (wanted or candidates))
        if grid is EVENT_SHOP_GRID and not any(g.shop == last for g in seen) and not (enough and enough(seen)):
            logger.warning('The scan ended before the last section of the event shop, scan again')
            seen = {**seen, **super().shop_scan(grid, candidates, **kwargs)}
        locked = [g for g, card in seen.items() if card.locked and (wanted is None or g in wanted)]
        if locked:
            logger.info(f'Locked, not for sale yet: {", ".join(f"{g.cn}({g.id}) {g.unlock_text}" for g in locked)}')
        return seen

    def event_points(self):
        """
        Returns:
            int: Points owned, -1 if not read
        """
        return OCR_EVENT_POINTS.ocr_single_line(self.device.image)

    @staticmethod
    def event_shop_order(conf):
        """
        Returns:
            tuple[str, ...]: Filter of the purchase plan, the goods the player wants first in front of the classes
        """
        return (*conf.First, *conf.Filter)

    @staticmethod
    def event_shop_named(goods, conf):
        """
        Returns:
            list[ShopGoods]: The goods the player named in ShopEvent.First, points are kept for them while locked
        """
        named = ShopFilter(conf.First)
        return [g for g in goods if conf.First and named.matches(g)]

    def event_shop_kept(self, event, named):
        """
        Args:
            event (GameEvent):
            named (list[ShopGoods]): event_shop_named()

        Returns:
            list[ShopGoods]: Locked goods the points are kept for. The scan may have stopped before one of them, what
                the record says of it still holds then
        """
        told = event_records(self.config).get(str(event.id), {}).get('shop_locked') or []
        read = self.shop_read or {}
        return list(self.shop_held) + [
            g for g in named if g.id in told and g not in read and g not in self.shop_held]

    def event_shop_locked(self, event, held):
        """
        Say what unlocks the goods the points are kept for, and leave it in the record for the message (module/main.py)

        Args:
            event (GameEvent):
            held (list[ShopGoods]): shop_hold()
        """
        for goods in held:
            logger.warning(f'Points are kept for {goods.cn}({goods.id}) as it is in ShopEvent.First, but it is locked: '
                           f'{goods.unlock_text}')
        event_record_set(self.config, event.id, shop_locked=[g.id for g in held])

    def event_shop_memory(self, event, conf):
        """
        The last reading of the shop: {"time": 1798000000, "points": 1035, "goods": {"1001513": [2, false]}}, purchases
        left and if locked. `points` are those of the last visit, `time` is when the goods were read.
        `goods` is empty after a purchase.

        Returns:
            EventShopMemory:
        """
        return EventShopMemory(self.config, f'event_{event.id}', (conf.First, conf.Filter))

    @staticmethod
    def event_shop_learn(memory, cards, balance):
        """
        Args:
            memory (ShopMemory): event_shop_memory()
            cards (dict[ShopGoods, ShopCard]): shop_scan(), {} if they do not hold any more
            balance (int):
        """
        read = {g: card for g, card in cards.items() if not card.others and limit_read(card, cards)}
        memory.save(time=int(time.time()), points=balance,
                    goods={str(g.id): [card.left, card.locked] for g, card in read.items()})

    def event_shop_waits(self, memory, goods, balance, conf):
        """
        Points only come in between two visits: with the last reading and the points of now, does the plan still save
        for goods it can not pay one of? Goods that are locked may be on sale by now, so with one of them in reach the
        shop is read.

        Args:
            memory (ShopMemory): event_shop_memory()
            goods (list[ShopGoods]): All of the shop
            balance (int):
            conf: The config group ShopEvent

        Returns:
            bool: True if there is nothing to buy, whatever a scan would read
        """
        if not memory.known or not memory.data.get('goods'):
            return False
        if balance < memory.data.get('points', 0):
            logger.info('Points were spent since the event shop was read last')
            return False
        if game_days(memory.data.get('time', 0)) >= READING_DAYS:
            logger.info(f'The event shop was read last {READING_DAYS} days ago or more')
            return False
        left = memory.data['goods']
        cards = {g: ShopCard(goods=g, button=None, left=left[str(g.id)][0], price=g.price, locked=left[str(g.id)][1])
                 for g in goods if str(g.id) in left}
        wants, eggs = self._kibo_planner_shop_hints()
        order = self.event_shop_order(conf)
        wanted = filter_wanted(goods, order, kibo_wants=wants)
        for hold in (self.event_shop_named(goods, conf), goods):
            shop_hold(cards, hold)
            plan, decided = plan_decided(
                cards, wanted, balance, filter_text=order, record=self.shop_codex, labour=self.shop_labour,
                kibo_wants=wants, egg_priority=eggs, save=True)
            if plan or not decided:
                return False
        return True

    def event_shop_first(self, goods, balance, conf):
        """
        The first visit buys what the player named, that choice is made. The normal purchase, narrowed to those goods.

        Args:
            goods (list[ShopGoods]): All of the shop
            balance (int):
            conf: The config group ShopEvent

        Returns:
            tuple[list[tuple[ShopGoods, int]], int]: Bought, and the points left

        Pages:
            in: page_event_shop
            out: page_event_shop
        """
        named = self.event_shop_named(goods, conf)
        if not named:
            return [], balance
        bought = self.shop_trade(EVENT_SHOP_GRID, EVENT_SHOP_DIALOG, goods, balance, buyable=named,
                                 filter_text=self.event_shop_order(conf), record=self.shop_codex,
                                 labour=self.shop_labour, save=True, hold=named, early=True)
        if bought or self.shop_untold:
            after = self.shop_balance(self.event_points)
            logger.attr('Balance', f'{balance} -> {after}, spent {self.shop_spent}')
            balance = after if after >= 0 else balance - self.shop_spent
        return bought, balance

    def event_shop_preview(self, event, goods, balance, conf):
        """
        The points of an event come once. Its first visit only says what will be bought next to the goods of
        ShopEvent.First, the next daily run buys: the player can still change the order.

        Pages:
            in: page_event_shop
            out: page_event_shop
        """
        wants, eggs = self._kibo_planner_shop_hints()
        cards = self.shop_scan(EVENT_SHOP_GRID, goods)
        held = shop_hold(cards, self.event_shop_named(goods, conf))
        offers = shop_offers(cards)
        if not offers:
            logger.warning('No goods of the event shop read, look again the next day')
            return
        plan_kwargs = dict(filter_text=self.event_shop_order(conf), record=self.shop_codex, labour=self.shop_labour,
                           kibo_wants=wants, egg_priority=eggs)
        self.event_shop_locked(event, held)
        self.event_shop_learn(self.event_shop_memory(event, conf), cards, balance)
        plan = plan_unlocked(plan_purchase(offers, balance, save=True, **plan_kwargs), cards)
        everything = plan_purchase(offers, sum(o.goods.price * max(o.left, 0) for o in offers), **plan_kwargs)
        logger.info(f'First visit to this shop, today only ShopEvent.First is bought. The next run will buy for '
                    f'{balance} points: {plan_text(plan)}')
        logger.info(f'The whole order, change it in the settings: {plan_text(everything)}')
        event_record_set(self.config, event.id, shop_seen=server_day(),
                         shop_plan=[[g.id, n] for g, n in (
                             plan or [(g, n) for g, n in everything if not cards[g].locked][:3])])

    def event_shop_trade(self, conf):
        """
        Buy what the plan asks for, from the second day this shop is visited on, at once in its last days. The goods of
        ShopEvent.First are bought on the first day too.

        Args:
            conf: The config group ShopEvent

        Returns:
            list[tuple[ShopGoods, int]]: Bought

        Pages:
            in: Any
            out: page_event_shop, or untouched without an event
        """
        event = self.event_shop_open()
        if event is None:
            return []
        logger.hr(f'Event shop {event.cn}', level=2)
        if not self.event_stage_enter(event):
            event_record_set(self.config, event.id, day=server_day(), bonus=0, tab=False)
            return []
        self.event_read_left(event)
        self.ui_goto(page_event_shop)
        balance = self.shop_balance(self.event_points)
        if balance < 0:
            logger.warning('The points of the event are not read, buy nothing')
            return []
        _, end = event_window(self.config, event.id)
        save = end is None or end - getnow() > SPEND_ALL
        goods = [g for shop in self.event_shops(event) for g in shop.goods]
        seen = event_records(self.config).get(str(event.id), {}).get('shop_seen')
        if save and seen in (None, server_day()):
            bought = []
            if seen is None:
                bought, balance = self.event_shop_first(goods, balance, conf)
                self.event_shop_preview(event, goods, balance, conf)
            return bought
        # In the last days nothing is kept, not for locked goods either
        named = self.event_shop_named(goods, conf) if save else []
        memory = self.event_shop_memory(event, conf)
        # a purchase that was cut off is looked up on the page first
        pending = ShopReceipt(self.config, f'shop_{goods[0].shop}').pending()
        if save and not pending and self.event_shop_waits(memory, goods, balance, conf):
            logger.info(f'Skip grid scan: {balance} points do not pay what the event shop is saved for')
            logger.attr('ShopPlan', 'nothing')
            memory.save(**{**memory.data, 'points': balance})
            return []
        bought = self.shop_trade(EVENT_SHOP_GRID, EVENT_SHOP_DIALOG, goods, balance,
                                 filter_text=self.event_shop_order(conf),
                                 record=self.shop_codex, labour=self.shop_labour, save=save, hold=named,
                                 early=memory.known)
        self.event_shop_locked(event, self.event_shop_kept(event, named))
        if self.shop_read is not None:
            self.event_shop_learn(memory, {} if bought else self.shop_read, balance)
        if bought:
            after = self.shop_balance(self.event_points)
            logger.attr('Balance', f'{balance} -> {after}, spent {self.shop_spent}')
        return bought
