"""
角色好感 (Affinity): gifts to the characters and the rewards of their affinity levels.

The game: 角色 → 详情 → the affinity badge (the clover with the level, "04 12862/16500") opens 赠礼 of the selected
character. The badge on 赠礼 has a red dot while level rewards wait, a tap on it claims them (获得) and opens the
牵绊 panel of the levels. 送你份礼物！ opens the gift panel: one card a gift of the bag (a heart: she likes it,
+120 / +80: what one gives her), 今日可赠送礼物次数 7/10. A card tapped shows MIN − n + MAX ✓ above it; ✓ gives, a voice
line plays and the panel comes back. 10 gifts a character a day, counted per gift.
拜访 (the dorm of the homestead) is not done: its daily talk gives 10 affinity (home_dorm_scene.dailyStory), the
generic dorm furniture 0, a tenth of one gift, for a walk in the homestead scene.

What and to whom is tasks/affinity/plan.py. A run (ALAS-style: read the screen, act, nothing half-done kept):
1. buy the gifts the plan wants at 闪亮奇珍 - 礼物 (Affinity.Buy), with 闪亮的硬币 only: at most Affinity.WeeklySpend a
   week, keeping Affinity.CoinReserve plus what the Shop keeps (ShopShiny.CoinReserve and what is left of its weekly
   budget), like the totems (tasks/home/totem.py);
2. go down the roster of 角色 (the team first): each character the plan gives to, a character not seen yet, and every
   one once a week (the level rewards of affinity from elsewhere) is visited: rewards claimed, gifts given, the
   affinity before and after logged and kept in config/<config>.affinity.json for the next plans.
The first run knows no character yet, it buys after the roster and goes down it again for what it bought.
"""
from dataclasses import dataclass
from datetime import date

from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.affinity.asset import (
    AFFINITY_CHECK, AFFINITY_REWARD, BOND_CHECK, GIFT_CONFIRM, GIFT_HEART, GIFT_OPTION, GIFT_PANEL_CHECK)
from assets.base.page.asset import MENU_BACK, MENU_CLOSE
from assets.grow.character.asset import CHARACTER_CHECK
from module.base.button import ClickButton
from module.base.server_day import server_day, server_week
from module.config.config_file import ConfigFile
from module.base.words import has_word
from module.ocr.ocr import Digit, DigitCounter, Ocr
from tasks.affinity.keywords import GIFTS_PER_CHARACTER, AffinityGift, AffinityHero
from tasks.affinity.plan import HeroState, badge_exp, level_of, plan_buy, plan_gifts
from tasks.base.page import page_main
from tasks.combat.field import FieldCombat
from tasks.combat.keywords import CharacterKit
from tasks.item.icon import ItemIcon, item_find
from tasks.item.keywords import Item
from tasks.planner.scan import ROSTER_LIST, PlannerScan, find_roster_ys
from tasks.shop.clerk import plan_text
from tasks.shop.keywords import Shop_200025
from tasks.shop.shiny import SHINY_BALANCE, SHINY_DIALOG, SHINY_GRID, ShinyShop

# 详情 of 角色: the affinity badge of the selected character
AFFINITY_BADGE = ClickButton((715, 545, 800, 615), name='AFFINITY_BADGE')
# 赠礼: the badge, a tap claims the level rewards
AFFINITY_BADGE_GIFT = ClickButton((135, 425, 210, 490), name='AFFINITY_BADGE_GIFT')
# 赠礼: the affinity under the badge and where the next level starts, "12862/16500"
OCR_AFFINITY_EXP = DigitCounter((118, 488, 228, 507), name='OCR_AFFINITY_EXP')
# Gift panel: 今日可赠送礼物次数: 7/10
OCR_GIFTS_LEFT = DigitCounter((1163, 42, 1228, 64), name='OCR_GIFTS_LEFT')
# 角色: the toast of a badge tapped in combat, 战斗中无法赠送礼物 / 戦闘中はプレゼントを贈れません。(12-18 JP live)
OCR_COMBAT_TOAST = Ocr((300, 108, 980, 140), name='OCR_COMBAT_TOAST')
# Gift panel: the cards, centred in a row, 120 px apart; the icon of the gift is the centre of its card
GIFT_STRIP = (30, 555, 1250, 660)
# Screen pixels per source pixel of a gift icon on a card (measured 0.35-0.36)
SCALE_GIFT_STRIP = 0.355
GIFT_ICONS = [ItemIcon(Item.find(gift.id)) for gift in sorted(AffinityGift.instances.values(), key=lambda g: g.id)]
# A week without a visit, a character is visited again (rewards of affinity from elsewhere, a new character)
FULL_PASS_DAYS = 7


@dataclass
class GiftCard:
    """A card of the gift panel"""
    gift: AffinityGift
    count: int
    # The heart: the character likes it
    liked: bool
    # Centre x of the card
    x: int
    button: ClickButton

    def __str__(self):
        return f'{self.gift.cn} x{self.count}{" (liked)" if self.liked else ""}'


def card_count_ocr(x):
    """The count at the bottom of the card centred at x"""
    return Digit((x - 40, 655, x + 40, 676), name='OCR_GIFT_COUNT')


def card_quantity(x):
    """
    The quantity bar above the selected card centred at x: (its number, +, −)
    """
    return (Digit((x - 30, 514, x + 30, 541), name='OCR_GIFT_QUANTITY'),
            ClickButton((x + 40, 514, x + 84, 541), name='GIFT_PLUS'),
            ClickButton((x - 84, 514, x - 40, 541), name='GIFT_MINUS'))


class AffinityRecord:
    """
    config/<config>.affinity.json: what the last runs read, for the plans of the next ones
        heroes: {hero id: {"exp": affinity, "day": game day it was read, "left": gifts it still takes that day}}
        stock: {gift id: count}, the cards of the last gift panel
        day / given / refused: gifts given on that game day, all characters, and if the game refused one
        full: game day of the last pass over the whole roster
        week / bought: {goods id: count} bought at 闪亮奇珍 in that game week
    """

    def __init__(self, config):
        self.file = ConfigFile(config, 'affinity')
        data = self.file.load() if not config.is_template_config else {}
        self.heroes = {int(k): dict(v) for k, v in data.get('heroes', {}).items()}
        self.stock = {int(k): int(v) for k, v in data.get('stock', {}).items()}
        self.day = data.get('day', '')
        self.given = int(data.get('given', 0))
        self.full = data.get('full', '')
        # The game refused a gift today with room in the count of the character
        self.refused = bool(data.get('refused', False))
        self.week = data.get('week', '')
        self.bought = {int(k): int(v) for k, v in data.get('bought', {}).items()}
        if self.week != server_week():
            self.week = server_week()
            self.bought = {}
        today = server_day()
        if self.day != today:
            self.day = today
            self.given = 0
            self.refused = False

    def save(self):
        self.file.save({
            'heroes': {str(k): v for k, v in sorted(self.heroes.items())},
            'stock': {str(k): v for k, v in sorted(self.stock.items()) if v > 0},
            'day': self.day,
            'given': self.given,
            'full': self.full,
            'refused': self.refused,
            'week': self.week,
            'bought': {str(k): v for k, v in sorted(self.bought.items())},
        })

    def full_due(self):
        if not self.full:
            return True
        try:
            return (date.fromisoformat(self.day) - date.fromisoformat(self.full)).days >= FULL_PASS_DAYS
        except ValueError:
            return True

    def day_left(self):
        """
        Returns:
            int | None: Gifts still allowed today, None while the game took every gift today
        """
        return 0 if self.refused else None

    def states(self):
        out = {}
        for hero, row in self.heroes.items():
            # gifts it takes today, read on its panel today
            slots = int(row.get('left', GIFTS_PER_CHARACTER)) if row.get('day') == self.day else GIFTS_PER_CHARACTER
            out[hero] = HeroState(hero, exp=int(row.get('exp', -1)), slots=slots)
        return out


class AffinityInCombat(Exception):
    """战斗中无法赠送礼物: the toast of a badge tapped while the team fights in the field behind the menu"""


class Affinity(ShinyShop, PlannerScan, FieldCombat):
    """
    Gift panel
    """

    def affinity_exp_read(self):
        """
        Returns:
            int: Affinity of the character of 赠礼, -1 if unreadable

        Pages:
            in: 赠礼
        """
        last = None
        exp = -1
        for _ in self.loop(timeout=5):
            exp = badge_exp(*OCR_AFFINITY_EXP.ocr_single_line(self.device.image)[::2])
            if exp >= 0 and exp == last:
                break
            last = exp
        return exp

    def gift_slots_read(self):
        """
        Returns:
            int: Gifts the character still takes today, -1 if unreadable

        Pages:
            in: gift panel
        """
        last = None
        left = -1
        for _ in self.loop(timeout=5):
            left, _, total = OCR_GIFTS_LEFT.ocr_single_line(self.device.image)
            if total == 0 or left > total:
                left = -1
            if left >= 0 and left == last:
                break
            last = left
        return left

    def gift_cards_read(self):
        """
        Returns:
            list[GiftCard]: Cards of the gift panel on the current screenshot, left to right
        """
        image = self.device.image
        hearts = [(b.area[0] + b.area[2]) // 2 for b in self.match_multi(GIFT_HEART, search=None)]
        cards = []
        for icon, button in item_find(image, GIFT_ICONS, GIFT_STRIP, SCALE_GIFT_STRIP).items():
            x = (button.area[0] + button.area[2]) // 2
            count = card_count_ocr(x).ocr_single_line(image)
            liked = any(x - 60 <= h <= x for h in hearts)
            gift = AffinityGift.instances[icon.item.id]
            cards.append(GiftCard(gift=gift, count=count, liked=liked, x=x, button=button))
        cards.sort(key=lambda c: c.x)
        return cards

    def gift_cards(self):
        """
        The cards once they stand still (they slide in with the panel): two equal reads.

        Returns:
            list[GiftCard]:

        Pages:
            in: gift panel
        """
        last = None
        cards = []
        for _ in self.loop(timeout=5):
            cards = self.gift_cards_read()
            now = [(c.gift.id, c.count, c.liked, c.x // 10) for c in cards]
            if now == last:
                break
            last = now
        logger.attr('GiftCards', ', '.join(str(c) for c in cards) or 'none')
        return cards

    def is_gift_panel(self):
        """
        Returns:
            bool: The gift panel is open (its label 今日可赠送礼物次数; over a bright scene its count n/10)

        Pages:
            in: 赠礼
        """
        if self.appear(GIFT_PANEL_CHECK):
            return True
        if self.match_white(AFFINITY_CHECK) and not self.appear(GIFT_OPTION):
            _, _, total = OCR_GIFTS_LEFT.ocr_single_line(self.device.image)
            return total == GIFTS_PER_CHARACTER
        return False

    def affinity_enter(self):
        """
        Returns:
            bool: If 赠礼 opened

        Raises:
            AffinityInCombat: The game refused it, the team is in a fight of the field

        Pages:
            in: page_character, 详情, a character selected
            out: 赠礼
        """
        clicked = 0
        for _ in self.loop(timeout=15):
            if self.match_white(AFFINITY_CHECK):
                return True
            if self.appear(CHARACTER_CHECK):
                # the toast only after a tap that did not open it, a read of one line
                if clicked and has_word(OCR_COMBAT_TOAST.ocr_single_line(self.device.image), '无法赠送礼物'):
                    raise AffinityInCombat
                if clicked >= 3:
                    continue
                if self.click_interval(AFFINITY_BADGE, interval=3):
                    clicked += 1
                continue
        logger.warning('赠礼 did not open')
        return False

    def affinity_exit(self):
        """
        Pages:
            in: 赠礼 or its gift panel
            out: page_character
        """
        for _ in self.loop(timeout=20):
            # 赠礼 has the title icon of 角色 (on JP the check of 角色 was that icon, 12-18 live)
            if self.appear(CHARACTER_CHECK) and not self.match_white(AFFINITY_CHECK):
                break
            if self.match_template(BOND_CHECK) and self.appear_then_click(MENU_CLOSE, interval=2):
                continue
            if self.appear_then_click(MENU_BACK, interval=2):
                continue

    def affinity_claim(self):
        """
        Claim the level rewards of the badge if its red dot shows: the tap gives them (获得), the 牵绊 panel opens.

        Returns:
            bool: If claimed

        Pages:
            in: 赠礼, the gift panel closed
            out: 赠礼
        """
        if not self.appear(AFFINITY_REWARD):
            return False
        logger.info('Affinity level rewards to claim')
        opened = False
        for _ in self.loop(timeout=20):
            if self.handle_reward():
                opened = True
                continue
            if self.match_template(BOND_CHECK):
                opened = True
                self.appear_then_click(MENU_CLOSE, interval=2)
                continue
            if self.match_white(AFFINITY_CHECK):
                if opened:
                    break
                self.click_interval(AFFINITY_BADGE_GIFT, interval=3)
                continue
        return True

    def gift_panel_open(self):
        """
        Pages:
            in: 赠礼
            out: gift panel
        """
        for _ in self.loop(timeout=15):
            if self.is_gift_panel():
                break
            if self.appear_then_click(GIFT_OPTION, interval=3):
                continue

    def gift_panel_close(self):
        """
        Pages:
            in: gift panel
            out: 赠礼
        """
        for _ in self.loop(timeout=15):
            if self.appear(GIFT_OPTION):
                break
            if self.is_gift_panel() and self.appear_then_click(MENU_BACK, interval=2):
                continue

    def gift_give(self, card, count):
        """
        Give `count` of a card: select it, set the quantity, ✓, wait for the panel to come back.

        Args:
            card (GiftCard):
            count (int):

        Returns:
            int: Gifts taken, by the count of the day before and after; -1 if nothing was tried (the bar did not
                show, the quantity could not be set) or the count is unreadable

        Pages:
            in: gift panel
            out: gift panel
        """
        before = self.gift_slots_read()
        logger.info(f'Give {card.gift.cn} x{count}, {before} left today')
        # A tap again closes the bar: wait for it to fade in
        for _ in self.loop(timeout=10):
            if self.appear(GIFT_CONFIRM):
                break
            self.click_interval(card.button, interval=4)
        else:
            logger.warning(f'{card.gift.cn}: its quantity bar did not show')
            return -1
        letter, plus, minus = card_quantity(card.x)
        self.ui_ensure_index(count, letter=letter, next_button=plus, prev_button=minus)
        quantity = -1
        last = None
        for _ in self.loop(timeout=5):
            quantity = letter.ocr_single_line(self.device.image)
            if quantity > 0 and quantity == last:
                break
            last = quantity
        if not 0 < quantity <= count:
            logger.warning(f'{card.gift.cn}: quantity {quantity} is not the {count} planned, give nothing')
            # a tap on the card again closes its bar
            for _ in self.loop(timeout=10):
                if not self.appear(GIFT_CONFIRM):
                    break
                self.click_interval(card.button, interval=2)
            return -1

        # ✓: the count of the day goes down at once, then the panel goes while she speaks and comes back
        # (12-18 live: read right after the tap, the next read caught the hidden panel)
        lowered = False
        hidden = False
        back = Timer(3, count=6)
        for _ in self.loop(timeout=30):
            if self.is_gift_panel():
                # before the tap, or a tap not taken
                if not lowered and self.appear_then_click(GIFT_CONFIRM, interval=3):
                    continue
                left, _, total = OCR_GIFTS_LEFT.ocr_single_line(self.device.image)
                if total and left == before - quantity:
                    if not lowered:
                        lowered = True
                        back.start()
                    # the line was spoken, or a gift without one
                    if hidden or back.reached():
                        break
                continue
            if self.handle_reward():
                continue
            hidden = True
        else:
            logger.warning(f'{card.gift.cn}: the count of the day did not go down by {quantity}')
        if lowered:
            return quantity
        after = self.gift_slots_read()
        if before < 0 or after < 0:
            logger.warning(f'{card.gift.cn}: gave {quantity}, the count of the day unreadable ({before} -> {after})')
            return -1
        logger.warning(f'{card.gift.cn}: gave {quantity}, the count of the day went {before} -> {after}')
        return max(before - after, 0)

    def affinity_visit(self, state, plan_fn, record):
        """
        Claim, give what the plan asks for, claim again.

        Args:
            state (HeroState): The selected character
            plan_fn (callable): () -> dict[int, list[tuple[AffinityGift, int]]], the plan with what is known now
            record (AffinityRecord):

        Returns:
            dict[AffinityGift, int]: Given

        Pages:
            in: page_character, 详情, the character selected
            out: page_character
        """
        hero = AffinityHero.instances[state.hero]
        logger.hr(f'Affinity {hero.cn}', level=2)
        if not self.affinity_enter():
            return {}
        self.affinity_claim()
        before = self.affinity_exp_read()
        self.gift_panel_open()
        slots = self.gift_slots_read()
        if slots < 0:
            # Nothing is saved, a 0 would end her gifts for today: the next run reads it again
            logger.warning(f'{hero.cn}: gifts left today unreadable, skip her in this run')
            state.slots = 0
            self.gift_panel_close()
            self.affinity_exit()
            return {}
        state.slots = slots
        cards = self.gift_cards()
        record.stock = {c.gift.id: c.count for c in cards if c.count > 0}
        if before >= 0:
            state.exp = before
        logger.attr('Affinity', f'{hero.cn} {before} (Lv{level_of(max(before, 0))}), {state.slots} gifts left today')
        given = {}
        for gift, count in plan_fn().get(state.hero, []):
            card = next((c for c in self.gift_cards() if c.gift == gift), None)
            if card is None or card.count <= 0:
                logger.warning(f'{gift.cn}: no card')
                continue
            if not card.liked:
                # the data says she likes it, the card has no heart: not the character it is taken for
                logger.warning(f'{gift.cn}: {hero.cn} likes it in the data, its card has no heart, give nothing')
                continue
            taken = self.gift_give(card, min(count, card.count))
            if taken < 0:
                continue
            if taken == 0:
                # the game took none while the count of the day had room: no more gifts today
                logger.warning(f'{hero.cn} took no {gift.cn}, stop giving today')
                record.refused = True
                break
            given[gift] = given.get(gift, 0) + taken
            record.given += taken
            state.slots -= taken
            record.stock[gift.id] = max(record.stock.get(gift.id, 0) - taken, 0)
        after = self.affinity_exp_read() if given else before
        self.gift_panel_close()
        self.affinity_claim()
        if given:
            expected = sum(g.favour * n for g, n in given.items())
            logger.attr('AffinityGiven', f'{hero.cn}: {", ".join(f"{g.cn} x{n}" for g, n in given.items())}, '
                                         f'{before} -> {after} (Lv{level_of(max(before, 0))} -> '
                                         f'Lv{level_of(max(after, 0))})')
            if before >= 0 and after >= 0 and after - before != expected:
                logger.warning(f'{hero.cn}: affinity +{after - before}, the data says +{expected}')
        if after >= 0:
            state.exp = after
            record.heroes[state.hero] = {'exp': after, 'day': record.day, 'left': max(state.slots, 0)}
        self.affinity_exit()
        return given

    """
    Roster
    """

    def affinity_leave_combat(self):
        """
        Menus refuse what a fight of the field behind them forbids (战斗中无法赠送礼物, 12-18 JP live): out of it first.

        Pages:
            in: Any
            out: page_main
        """
        self.ui_ensure(page_main)
        return self.field_leave_combat()

    def affinity_pass(self, record, retry=True):
        """
        Go down the roster of 角色, visit the characters the plan gives to, the ones not seen yet and, once a week,
        every one.

        Args:
            record (AffinityRecord):
            retry (bool): Out of a fight and once more if the game refuses gifts in combat

        Returns:
            dict[int, dict[AffinityGift, int]]: Hero id -> given

        Pages:
            in: Any
            out: page_character
        """
        logger.hr('Affinity pass', level=1)
        full = record.full_due()
        states = record.states()
        logger.attr('AffinityFullPass', full)

        def plan():
            return plan_gifts(record.stock, list(states.values()), record.day_left())

        self.character_enter()
        ROSTER_LIST.drag_to_start(self)
        team = len(self.roster_team_rows())
        seen = []
        visited = set()
        out = {}
        for _ in range(12):
            for y in find_roster_ys(self.device.image):
                level, _, name, _, _ = self.character_detail_at(y)
                if not level or name in seen:
                    continue
                seen.append(name)
                kit = CharacterKit.find_or_none(name)
                hero = AffinityHero.instances.get(kit.id) if kit is not None else None
                if hero is None:
                    # the avatar, no affinity
                    continue
                state = states.setdefault(hero.id, HeroState(hero.id))
                if len(seen) <= team:
                    state.team = len(seen)
                planned = plan()
                if state.team or state.hero in planned or state.exp < 0 or full:
                    try:
                        given = self.affinity_visit(state, plan, record)
                    except AffinityInCombat:
                        logger.warning('No gifts in combat, out of the fight')
                        if not retry:
                            return out
                        self.affinity_leave_combat()
                        again = self.affinity_pass(record, retry=False)
                        for hero_id, row in again.items():
                            out.setdefault(hero_id, {}).update(row)
                        return out
                    visited.add(hero.id)
                    if given:
                        out[hero.id] = given
                    self.character_enter()
                if not full and len(seen) > team and not (set(plan()) - visited):
                    logger.info('Every character of the plan visited')
                    return out
            if not ROSTER_LIST.drag(self):
                break
        if full:
            record.full = record.day
        return out

    """
    Shop
    """

    def affinity_buy(self, record):
        """
        Buy the gifts the plan wants at 闪亮奇珍 - 礼物.

        Returns:
            list[tuple[ShopGoods, int]]: Bought

        Pages:
            in: Any
            out: page_home_rare_shop if the shop was looked at
        """
        logger.hr('Affinity buy', level=1)
        conf = self.config.Affinity
        week = self.config.AffinitySpent
        week.update()
        budget = max(conf.WeeklySpend - week.Value, 0)
        goods, caps = plan_buy(list(record.states().values()), record.stock, record.bought)
        logger.attr('GiftWanted', ', '.join(f'{g.cn} x{caps[("common_item", g.item[1])]}' for g in goods) or 'none')
        if not goods or budget <= 0:
            logger.info(f'Nothing to buy, {budget} of {conf.WeeklySpend} left this week')
            return []
        self.shiny_goto()
        balance = SHINY_BALANCE.ocr_single_line(self.device.image)
        if balance < 0:
            logger.warning('闪亮奇珍: balance not read, buy nothing')
            return []
        reserve = conf.CoinReserve + self.shop_reserve()
        logger.attr('GiftBudget', f'{budget} of {conf.WeeklySpend} this week, {balance} coins, keep {reserve}')

        def book(g, n):
            week.add(g.price * n)
            record.bought[g.id] = record.bought.get(g.id, 0) + n
            record.stock[g.item[1]] = record.stock.get(g.item[1], 0) + n * max(int(g.item[2] or 1), 1)
            record.save()

        bought = self.shop_trade(SHINY_GRID, SHINY_DIALOG, goods, balance, sections=(Shop_200025.id,),
                                 filter_text=' > '.join(str(g.id) for g in goods), reserve=reserve, budget=budget,
                                 caps=caps, kibo_wants=None, egg_priority=None, book=book,
                                 counter='affinity')
        logger.attr('GiftBought', plan_text(bought, self.shop_assumed))
        return bought

    @alasio_task('Affinity')
    def run(self):
        record = AffinityRecord(self.config)
        self.affinity_leave_combat()
        buy = self.config.Affinity.Buy
        # The first run knows no character to buy for
        bought = self.affinity_buy(record) if buy and record.heroes else None
        record.save()
        given = self.affinity_pass(record)
        record.save()
        if buy and bought is None and record.heroes:
            if self.affinity_buy(record):
                record.save()
                given.update(self.affinity_pass(record))
                record.save()
        total = sum(n for g in given.values() for n in g.values())
        logger.attr('AffinityGivenAll', f'{total} gifts to {len(given)} characters, {record.given} today')
        self.ui_goto(page_main)
        self.config.task_delay(server_update=True)
