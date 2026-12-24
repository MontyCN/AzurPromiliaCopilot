import difflib

from alasio.base.scheduler.task_entry import alasio_task
from alasio.logger import logger

from alasio.base.timer import Timer

from module.base.button import ClickButton
from module.base.lang import game_lang
from module.ocr.keyword import names_of, normalize
from module.ocr.ocr import Digit, DigitCounter, Ocr
from tasks.base.page import page_weekly_remnant
from tasks.combat.combat import Combat
from tasks.combat.difficulty import DIFFICULTY_NAMES, CombatDifficulty, DifficultyBar
from tasks.combat.stamina import STAMINA_MINUTES
from tasks.combat.tiers import TierMemory
from tasks.planner.farm import unlock_player_level
from tasks.planner.model import plan_load
from tasks.weekly.boss import boss_pick
from tasks.weekly.keywords import WeeklyBoss

WEEKLY_DIFFICULTY = DifficultyBar('WeeklyDifficulty', first=(891, 268))
# Pill 本周剩余次数：N/3 left of the stamina, it moves with the digit count of the stamina
OCR_WEEKLY_REMAIN = (815, 26, 1008, 52)
# The same pill on the chest popup
OCR_WEEKLY_REMAIN_CHEST = (870, 30, 1080, 62)
# 领取奖励需消耗 [icon] 40
OCR_WEEKLY_COST = (960, 466, 1000, 494)
WEEKLY_TOTAL = 3
# Boss cards at the bottom left, two and the edge of the third are shown, the row is dragged for the others
OCR_WEEKLY_CARDS = (30, 560, 610, 665)
# Drags to the end of the row of three cards
CARD_DRAGS = 2
# Boss name in the detail panel
# the JP names are wider: シャドウブレイズ
OCR_WEEKLY_TITLE = (890, 150, 1170, 200)


def boss_named(title, boss):
    """
    Args:
        title (str): The title of the boss on screen, in the language of the game
        boss (WeeklyBoss):

    Returns:
        bool: If it is this boss. A JP title may lose a glyph to the OCR (シャドウブレイズ -> ャドウブレイ).
    """
    text = normalize(title)
    names = names_of(boss.cn)
    if text in names:
        return True
    return game_lang() == 'jp' and len(text) >= 4 and any(
        difflib.SequenceMatcher(None, text, name).ratio() >= 0.8 for name in names[1:])


class WeeklyRemainCounter(DigitCounter):
    def after_process(self, result):
        result = super().after_process(result)
        # 本周剩余次数：2/3, keep the counter only
        return result.replace(' ', '').split(':')[-1]


class Weekly(Combat, CombatDifficulty):
    # The boss and the difficulty fought, for combat_reopen()
    _weekly_selected = None

    def combat_reopen(self):
        if self._weekly_selected is None:
            return False
        boss, difficulty = self._weekly_selected
        self.ui_ensure(page_weekly_remnant)
        if not self.weekly_boss_set(boss):
            return False
        name = DIFFICULTY_NAMES[difficulty - 1]
        return self.difficulty_set(WEEKLY_DIFFICULTY, name) == name

    def weekly_remain_get(self, chest=False, skip_first_screenshot=True):
        """
        Pages:
            in: page_weekly_remnant, or the chest popup if chest=True

        Returns:
            int | None: Claims left this week
        """
        area = OCR_WEEKLY_REMAIN_CHEST if chest else OCR_WEEKLY_REMAIN
        ocr = WeeklyRemainCounter(area, name='WeeklyRemain')
        for _ in self.loop(skip_first=skip_first_screenshot, timeout=2):
            current, _, total = ocr.ocr_single_line(self.device.image)
            if total == WEEKLY_TOTAL and current <= total:
                logger.attr('WeeklyRemain', current)
                self.config.WeeklyRemnant.set(current, error='cap')
                return current
        logger.warning('Weekly remain not readable')
        return None

    def weekly_get_cost(self, boss, difficulty):
        expected = boss.stage(difficulty).cost[0][2]
        cost = Digit(OCR_WEEKLY_COST, name='WeeklyCost').ocr_single_line(self.device.image)
        if cost != expected:
            logger.warning(f'Weekly cost on screen is {cost}, the game data says {expected}')
            cost = expected
        logger.attr('WeeklyCost', cost)
        return cost

    def weekly_boss_set(self, boss, skip_first_screenshot=True):
        """
        Args:
            boss (WeeklyBoss):

        Returns:
            bool: If selected, False if the boss is not unlocked

        Pages:
            in: page_weekly_remnant
        """
        click_timer = Timer(2, count=3)
        drags = 0
        for _ in self.loop(skip_first=skip_first_screenshot, timeout=20):
            title = Ocr(OCR_WEEKLY_TITLE, name='WeeklyTitle').ocr_single_line(self.device.image)
            if boss_named(title, boss):
                logger.info(f'Boss selected: {boss.cn}')
                return True
            if click_timer.reached():
                cards = self.weekly_cards()
                if boss in cards:
                    self.device.click(cards[boss].button)
                elif cards:
                    if drags >= CARD_DRAGS:
                        break
                    self.weekly_cards_drag(right=boss.sort > max(card.sort for card in cards))
                    drags += 1
                click_timer.reset()
        logger.warning(f'Boss {boss.cn} not found')
        return False

    def weekly_cards(self):
        """
        Returns:
            dict[WeeklyBoss, BoxedResult]: Boss cards with a name on this screenshot
        """
        cards = {}
        for card in Ocr(OCR_WEEKLY_CARDS, name='WeeklyCards').detect_and_ocr(self.device.image):
            boss = WeeklyBoss.find_ocr(card.ocr_text)
            if boss is not None and boss not in cards:
                cards[boss] = card
        return cards

    def weekly_cards_drag(self, right=True):
        """
        Args:
            right (bool): Show the cards further right
        """
        p1, p2 = (500, 610), (200, 610)
        self.device.drag(*((p1, p2) if right else (p2, p1)), name='WEEKLY_CARDS_SWIPE')

    def weekly_bosses(self):
        """
        Returns:
            list[WeeklyBoss]: Bosses with a card

        Pages:
            in: page_weekly_remnant
        """
        bosses = []
        for drag in range(CARD_DRAGS + 1):
            if drag:
                self.weekly_cards_drag()
                self.device.screenshot()
            self.wait_until_stable(ClickButton(OCR_WEEKLY_CARDS, name='WEEKLY_CARDS'), timeout=Timer(3, count=6))
            cards = [boss for boss in self.weekly_cards() if boss not in bosses]
            bosses += cards
            if not bosses or len(bosses) == len(WeeklyBoss.all()):
                break
        logger.attr('WeeklyBosses', [boss.cn for boss in bosses])
        return bosses

    def weekly_boss_choose(self):
        """
        Returns:
            WeeklyBoss: Weekly.Boss, for auto the one of the material the growth plan lacks

        Pages:
            in: page_weekly_remnant
        """
        if self.config.Weekly.Boss != 'auto':
            return WeeklyBoss.find(self.config.Weekly.Boss)
        boss = boss_pick(plan_load(self.config), self.weekly_bosses())
        if boss is None:
            logger.warning('No boss card read, take the first boss')
            boss = WeeklyBoss.find('WeeklyBoss_1')
        logger.attr('WeeklyBoss', boss.cn)
        return boss

    def weekly_difficulty_set(self, tiers, key):
        """
        Args:
            tiers (TierMemory):
            key (str): The boss in it

        Returns:
            int: Difficulty selected, 1 is I; 0 if every one was lost

        Pages:
            in: page_weekly_remnant, boss selected
        """
        wanted = self.config.Weekly.Difficulty
        cap = tiers.cap(key, today=wanted != 'highest')
        if cap is not None:
            if cap <= 0:
                return 0
            if wanted == 'highest' or DIFFICULTY_NAMES.index(wanted) >= cap:
                logger.info(f'{DIFFICULTY_NAMES[cap]} was lost and the team is not stronger yet, '
                            f'at most {DIFFICULTY_NAMES[cap - 1]}')
                wanted = DIFFICULTY_NAMES[cap - 1]
        return DIFFICULTY_NAMES.index(self.difficulty_set(WEEKLY_DIFFICULTY, wanted)) + 1

    def weekly_climb(self, boss, difficulty, cap):
        """
        A win opens the next difficulty, without the chest and so without stamina or a claim: the claims of the week
        are made at the highest one.

        Args:
            boss (WeeklyBoss):
            difficulty (int): The highest unlocked one, 1 is I
            cap (int | None): TierMemory.cap()

        Returns:
            bool: If a win at `difficulty` should open the next one, by the 星识等级 of the growth plan
        """
        if self.config.Weekly.Difficulty != 'highest' or cap is not None or difficulty + 1 not in boss.difficulties:
            return False
        plan = plan_load(self.config)
        return plan is not None and unlock_player_level(boss.stage(difficulty + 1).unlock) <= plan.player_level

    def _combat_chest_decide(self):
        # Re-check the claims on the chest, a claim of another device may have used one
        remain = self.weekly_remain_get(chest=True)
        if remain == 0:
            logger.warning('No weekly claim left, leave the chest')
            self.combat_done += 1
            return False
        return super()._combat_chest_decide()

    def weekly_delay_monday(self):
        logger.info('No weekly claim left, wait for next week')
        self.config.task_delay(server_update='weekday1-04:00')

    @alasio_task('Weekly')
    def run(self):
        self.combat_leftover()
        self.ui_ensure(page_weekly_remnant)
        remain = self.weekly_remain_get()
        if remain == 0:
            self.weekly_delay_monday()
            return

        boss = self.weekly_boss_choose()
        tiers = TierMemory(self.config)
        key = f'weekly:{boss.id}'
        climbed = set()
        while 1:
            if not tiers.fights_left('weekly'):
                self.config.task_delay(server_update='04:00')
                return
            self.ui_ensure(page_weekly_remnant)
            if not self.weekly_boss_set(boss):
                if self.weekly_bosses():
                    # The page shows the other bosses: this one has no card yet
                    logger.error(f'Weekly boss {boss.cn} is not unlocked, please choose another one')
                    self.config.task_delay(server_update='04:00')
                else:
                    logger.warning('No boss card read, look again in an hour')
                    self.config.task_delay(minute=60, server_update='04:00')
                return
            difficulty = self.weekly_difficulty_set(tiers, key)
            if not difficulty:
                logger.error(f'Lost the fights of {boss.cn} on every difficulty')
                self.config.task_delay(server_update='04:00')
                return
            self._weekly_selected = boss, difficulty
            cost = self.weekly_get_cost(boss, difficulty)
            climb = difficulty not in climbed and self.weekly_climb(boss, difficulty, tiers.cap(key))
            if climb:
                climbed.add(difficulty)
                logger.info(f'Clear {boss.cn} {DIFFICULTY_NAMES[difficulty - 1]} without its chest for the next one')
                self.combat(cost=cost, limit=1, claim=False)
            elif self.combat(cost=cost, limit=remain or WEEKLY_TOTAL):
                self.combat_call_quests()
            # The one below was cleared, or this one would be locked
            tiers.mark(key, difficulty - 1)
            tiers.result(key, difficulty, self)
            if not self.combat_defeated:
                if climb:
                    continue
                break
            # The claims of the week are worth more a difficulty lower than not made
            logger.warning(f'Lost the fight of {boss.cn} {DIFFICULTY_NAMES[difficulty - 1]}')
            self.ui_ensure(page_weekly_remnant)
            remain = self.weekly_remain_get()
            if remain == 0:
                break

        self.ui_ensure(page_weekly_remnant)
        remain = self.weekly_remain_get()
        if remain == 0:
            self.weekly_delay_monday()
            return
        stamina = self.stamina_get()
        if stamina is None:
            stamina = 0
        need = max(cost - stamina, 1)
        logger.info(f'Stamina {stamina}, a weekly claim needs {cost}, wait {need * STAMINA_MINUTES} min')
        self.config.task_delay(minute=need * STAMINA_MINUTES, server_update='weekday1-04:00')
