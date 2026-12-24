"""
主线委托 first clears and three stars (dungeon_entrust, 32 stages in 4 chapters).

What a stage gives once: the first claim of its chest is free (首次领取不消耗原初之流) and each of its three stars
gives its reward the first time (MainQuestStage.stars: 完成委托 an item, 未有角色处于倒地状态 an item,
90秒内完成挑战 50 秘虹晶, 60 in chapter 4). Stages unlock one after the other (taskUnlock 13044#<previous>),
the chapters by 星识等级.

Live 12-16 (3-1, team Lv.70, recommended Lv.44): a stage never cleared has no auto battle; won by hand in 15 s and
left at its chest goal, the card showed three stars and 3-2 unlocked. Its next run had auto battle (47 s) and claimed
the free chest: stamina 200 -> 201. Since 12-22 a fight won by hand walks to the chest itself
(tasks/combat/chest_goal.py). A star is earned when the stage is won, the chest does not matter, so a run for a
missing star leaves a chest that is not free: no stamina is ever spent.

Decision (like a player):
- which stage: the next stage to clear first (it unlocks the next one), then cleared stages missing stars, the
  most 秘虹晶 of their missing stars first, then the easiest for the team;
- the team against the stage: its recommended level (dungeon_entrust.level) against the team level read on 角色
  (GrowTeamLevel, else the squad record); a stage more than LEVEL_MARGIN above the team waits;
- a lost fight, or a won one that still misses stars, puts the stage aside until the team is stronger or 14 days are
  over (tasks/combat/tiers.py; the level alone never grows again at its cap), and a loss ends the run. A stage left
  as stalled waits for the next day.

Follows SRC tasks/dungeon (stage list -> combat()) and ALAS campaign_run star farming (the stars on the stage cards
are the state; reading them is the only bookkeeping, MainQuestClear.Stars is a cache that saves the look).
"""
from alasio.base.scheduler.task_entry import alasio_task
from alasio.ext.cache import cached_property
from alasio.logger import logger

from assets.combat.prepare.asset import SETUP_CHECK
from module.base.words import has_word
from module.ocr.ocr import Ocr
from tasks.abyss.abyss import gold_pixels
from tasks.base.page import page_main, page_main_quest
from tasks.combat.squad_record import squad_levels
from tasks.combat.stamina import OCR_CHEST_COST
from tasks.combat.team import CombatTeam
from tasks.combat.tiers import TierMemory
from tasks.dungeon.keywords import MainQuestStage
from tasks.dungeon.main_quest import MAIN_QUEST_CARD_LIST, MainQuest

# A stage this many levels above the team waits until the team grows (the first clears of 3-1 and the stages after
# it were won far above their level; Lv.44 by Lv.70 took 15 s by hand)
LEVEL_MARGIN = 5
# The three star rows of the setup page (完成委托 / 未有角色处于倒地状态 / 90秒内完成挑战), the star icon at their left:
# gold once earned, white before (live 12-16)
SETUP_STARS = ((105, 241, 127, 262), (105, 284, 127, 305), (105, 327, 127, 349))
SETUP_STAR_GOLD = 30
# Days without a look when every stage known has three stars: new stages come with a chapter (星识等级) or an update
ALL_DONE_DAYS = 7


def parse_stars(text):
    """
    Args:
        text (str): MainQuestClear.Stars, "1-1:3;1-2:3"

    Returns:
        dict[str, int]: Stage code to the stars last read on its card
    """
    out = {}
    for item in str(text or '').split(';'):
        code, _, stars = item.partition(':')
        if code and stars.isdigit():
            out[code] = int(stars)
    return out


def dump_stars(stars):
    return ';'.join(f'{code}:{n}' for code, n in sorted(stars.items(), key=lambda kv: stage_order(kv[0])))


def stage_order(code):
    chapter, _, index = code.partition('-')
    return int(chapter or 0), int(index or 0)


def star_crystals(stage, earned):
    """
    Returns:
        int: 秘虹晶 the stars after the `earned` first ones give, the order of the setup page
    """
    return sum(amount or 0 for star in stage.stars[earned:] for table, ident, amount in star.reward
               if (table, ident) == ('currency', 1))


def plan_stages(stars, waits, team_level, three_stars=True, margin=LEVEL_MARGIN):
    """
    The stages to look at, in the order to fight them.

    Args:
        stars (dict[str, int]): Stars last read on the cards, a stage never seen is missing
        waits (Collection[str]): Codes of the stages put aside (main_quest_waits)
        team_level (int | None): Level of the team, None if never read
        three_stars (bool): Also the cleared stages missing stars
        margin (int): Levels a stage may be above the team

    Returns:
        list[MainQuestStage]: The next stage to clear first (or every stage never seen, in order), then the cleared
            stages missing stars, most 秘虹晶 first, then the easiest for the team
    """
    first, more = [], []
    for stage in sorted(MainQuestStage.instances.values(), key=lambda s: (s.chapter, s.sort)):
        n = stars.get(stage.code)
        if n is not None and n >= len(stage.stars or (0, 0, 0)):
            continue
        if stage.code in waits:
            continue
        if team_level is not None and stage.level > team_level + margin:
            continue
        if not n:
            first.append(stage)
        elif three_stars:
            more.append(stage)
    more.sort(key=lambda s: (-star_crystals(s, stars[s.code]), s.level, s.chapter, s.sort))
    return first + more


class MainQuestClear(MainQuest, CombatTeam):
    # The stage of the fight, its card is clicked again when a fight comes back to the chapter page
    main_quest_code = None
    # Auto battle of Chp.IV walks long between its waves and the damage counter is not read meanwhile (live 12-17:
    # 4-7 to 4-10 left as stalled after 120 s while auto battle was winning); the stages give 6 minutes
    combat_stall = 300
    combat_auto_patience = None

    def main_quest_team_level(self):
        """
        Returns:
            int | None: Level of the team: the weakest member read on 角色 by Grow, else the squad record
        """
        self.config.GrowTeamLevel.update()
        if self.config.GrowTeamLevel.Value:
            return int(self.config.GrowTeamLevel.Value)
        levels = squad_levels(self.config)
        return min(levels) if levels else None

    def main_quest_setup_stars(self):
        """
        Returns:
            list[bool]: Stars of the setup page earned, in its order

        Pages:
            in: setup page of a stage
        """
        return [gold_pixels(self.device.image, area) >= SETUP_STAR_GOLD for area in SETUP_STARS]

    """
    Hooks of Combat
    """

    def handle_combat_ready(self, interval=5):
        # A fight won by hand comes back to the chapter page (left at its chest goal): the card again, then 开始委托
        if self.main_quest_code and self.ui_page_appear(page_main_quest):
            stages = self.main_quest_stages()
            if self.main_quest_code in stages:
                self.click_interval(stages[self.main_quest_code].button, interval=2)
                return True
            return False
        return super().handle_combat_ready(interval=interval)

    def main_quest_reopen(self):
        # The page may open on another chapter, or the list at its start
        return self.main_quest_code is not None and self.main_quest_stage_set(self.main_quest_code)

    def chest_is_free(self):
        """
        Returns:
            bool: If the chest popup says 首次领取不消耗原初之流
        """
        text = Ocr(OCR_CHEST_COST, name='ChestCost').ocr_single_line(self.device.image)
        return has_word(text.replace(' ', ''), '首次领取')

    def _combat_chest_decide(self):
        # The first claim is free, a later one costs stamina and the stars do not need it
        self.combat_done += 1
        if self.chest_is_free():
            logger.info('The first claim of the chest is free, claim it')
            self.combat_claimed += 1
            return True
        logger.info('The chest costs stamina, leave it: the stars are earned already')
        return False

    """
    Cards
    """

    def main_quest_record(self, cards):
        """
        Remember the stars of the cards on screen
        """
        stars = parse_stars(self.config.MainQuestClear.Stars)
        changed = False
        for code, card in cards.items():
            stage = MainQuestStage.find_code(code)
            if card.locked or stage is None:
                continue
            if stars.get(code) != card.stars:
                stars[code] = card.stars
                changed = True
        if changed:
            self.config.MainQuestClear.Stars = dump_stars(stars)

    def main_quest_card(self, stage, skip_first_screenshot=True):
        """
        Find the card of a stage, recording the cards seen on the way.

        Returns:
            MainQuestCard | None: None if the chapter does not open (locked) or the card is not found

        Pages:
            in: page_main_quest
            out: page_main_quest, the card on screen
        """
        if not self.main_quest_chapter_set(stage.chapter, skip_first_screenshot=skip_first_screenshot):
            return None
        before = None
        # The card as read on the screenshot before: stars light up one by one after a fight, read until two agree
        last = None
        stuck = 0
        for _ in self.loop(timeout=40):
            cards = self.main_quest_cards()
            card = cards.get(stage.code)
            if card is not None:
                if last is None or (last.stars, last.locked) != (card.stars, card.locked):
                    last = card
                    continue
                self.main_quest_record(cards)
                self.device.click_record_clear()
                return card
            last = None
            self.main_quest_record(cards)
            shown = [stage_order(c)[1] for c in cards if stage_order(c)[0] == stage.chapter]
            if not shown:
                continue
            if before is not None and set(cards) == before:
                # A drag that did not take (JP 12-19: the list stood at 3-1..3-3 after a forward drag) is tried
                # once more before the end of the list is assumed
                stuck += 1
                if stuck >= 2:
                    break
            else:
                stuck = 0
            before = set(cards)
            MAIN_QUEST_CARD_LIST.drag(self, forward=stage.sort > max(shown))
        logger.warning(f'Main quest card {stage.code} not found')
        return None

    def main_quest_open(self, card, skip_first_screenshot=True):
        """
        Pages:
            in: page_main_quest, the card on screen
            out: setup page of the stage
        """
        for _ in self.loop(skip_first=skip_first_screenshot, timeout=20):
            if self.appear(SETUP_CHECK):
                return True
            if self.ui_page_appear(page_main_quest):
                self.click_interval(card.button, interval=2)
        return False

    """
    Fight
    """

    def main_quest_fight(self, stage, card):
        """
        One run of a stage for its first clear or its missing stars.

        Returns:
            int | str: Stars of the card after the run, 'lost', 'error' if the stage did not open

        Pages:
            in: page_main_quest, the card on screen
            out: page_main_quest
        """
        logger.hr(f'Main quest {stage.code} {stage.cn}', level=1)
        logger.info(f'{stage.code}: {card.stars} stars, recommended Lv.{stage.level}, '
                    f'stars: {", ".join(s.text for s in stage.stars)}')
        if not self.main_quest_open(card):
            logger.warning(f'{stage.code} did not open')
            return 'error'
        earned = self.main_quest_setup_stars()
        logger.attr('StarsEarned', earned)
        self.combat_enemies = stage.enemy_elements
        self.main_quest_running = True
        self.main_quest_code = stage.code
        try:
            self.combat(cost=0, limit=1)
        finally:
            self.main_quest_running = False
            self.main_quest_code = None
        self.main_quest_leave()
        if self.combat_defeated and not self.combat_cleared_by_hand:
            return 'lost'
        if self.combat_defeated:
            # Won by hand, the stars are earned; the run with auto battle for the free chest did not finish (live
            # 12-17: 4-7, its auto battle dealt no damage for 120 s). The chest stays for a later run of the player
            logger.warning(f'{stage.code} was cleared by hand, its run with auto battle did not finish')
        after = self.main_quest_card(stage)
        stars = after.stars if after is not None else card.stars
        logger.info(f'{stage.code}: {card.stars} -> {stars} stars')
        return stars

    @cached_property
    def main_quest_tiers(self):
        """
        Returns:
            TierMemory: A stage is a key 'main_quest:3-4' with one difficulty: lost while it waits
        """
        return TierMemory(self.config)

    def main_quest_waits(self):
        """
        Returns:
            set[str]: Codes of the stages put aside: lost or without a new star, and neither is the team stronger since
                then nor are RETRY_DAYS over
        """
        return {code for code in (s.code for s in MainQuestStage.instances.values())
                if self.main_quest_tiers.cap(f'main_quest:{code}') == 0}

    def main_quest_wait(self, stage, result='lost'):
        self.main_quest_tiers.lost(f'main_quest:{stage.code}', 1, result)

    def main_quest_clear(self):
        """
        Returns:
            int: Fights done

        Pages:
            in: Any
            out: page_main_quest
        """
        conf = self.config.MainQuestClear
        team_level = self.main_quest_team_level()
        logger.attr('TeamLevel', team_level)
        # A group of another task: read as an attribute it has its defaults, not what the player set
        slot = self.config.cross_get('Dungeon', 'Dungeon', 'ActiveSlot', default=1)
        if slot:
            self.ui_ensure(page_main)
            self.team_active_set(slot)
        self.ui_ensure(page_main_quest)
        fights = 0
        # Stages looked at in this run: a locked card ends the first clears, a missing card is not looked for again
        seen = set()
        first_blocked = False
        while 1:
            stars = parse_stars(conf.Stars)
            waits = self.main_quest_waits()
            plan = [s for s in plan_stages(stars, waits, team_level, three_stars=conf.ThreeStars)
                    if s.code not in seen and not (first_blocked and not stars.get(s.code))]
            if not plan:
                break
            stage = plan[0]
            seen.add(stage.code)
            card = self.main_quest_card(stage)
            if card is None:
                # The chapter is locked (星识等级) or its card did not show: the stages after it are locked too
                if not stars.get(stage.code):
                    first_blocked = True
                continue
            if card.locked:
                logger.info(f'{stage.code} is not unlocked yet, the first clears stop here')
                first_blocked = True
                continue
            if card.stars >= len(stage.stars):
                continue
            result = self.main_quest_fight(stage, card)
            if result == 'error':
                continue
            fights += 1
            if result == 'lost':
                logger.warning(f'Lost {stage.code} (recommended Lv.{stage.level}, team Lv.{team_level}), '
                               f'it waits until the team is stronger')
                self.main_quest_wait(stage, self.combat_result or 'lost')
                break
            if result < len(stage.stars):
                # The run fought by hand and the one with auto battle after it missed stars: the same team would not
                # do better now
                logger.info(f'{stage.code} has {result} stars, it waits until the team is stronger')
                self.main_quest_wait(stage)
        return fights

    def main_quest_all_done(self):
        stars = parse_stars(self.config.MainQuestClear.Stars)
        return all(stars.get(s.code, 0) >= len(s.stars) for s in MainQuestStage.instances.values())

    @alasio_task('MainQuestClear')
    def run(self):
        self.combat_leftover()
        fights = self.main_quest_clear()
        if fights:
            self.combat_call_quests()
        if self.main_quest_all_done():
            logger.info('Every stage of 主线委托 has three stars')
            self.config.task_delay(minute=ALL_DONE_DAYS * 24 * 60)
        else:
            self.config.task_delay(server_update=True)
