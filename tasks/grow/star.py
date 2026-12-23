"""
星赐 of the team: the runes of the rank a character is at and, with Grow.TeamRankUp, 临阶 to the next one.

临阶 cannot be undone. It costs 尤尼 and, from VI on, a material only one boss of 往厄残影 gives, a few a week, so the
whole cost of the rank is in the log before anything is given for it, and the material the next 临阶 of a character
planned before this one needs is left for it.

Every check has to have read something: with the name, the level, the rank, the cost or the stock not read, or two
reads against each other, 临阶 is not pressed, the log says why and the next run tries again.
"""
from collections import Counter

from alasio.ext.cache import cached_property
from alasio.logger import logger

from assets.grow.gear.asset import STAR_RANK_UP
from tasks.combat.keywords import CharacterKit
from tasks.grow.gear import UNI_ABBREVIATED
from tasks.grow.keywords import TalentRank
from tasks.planner.model import (
    AVATAR, UNI, CharacterState, StarState, Targets, bill_star, item_key, item_text, level_cap, plan_load, plan_save)
from tasks.planner.particle import particle_amounts
from tasks.planner.scan import OCR_CHAR_NAME, STAR_TABLE_ORDER, PlannerScan, parse_star_state, star_key

# 临阶 goes up to XII
STAR_RANKS = 12
# Runes of the tab in their place that prove the rank read: two ranks of a character share at most 2, and in Japanese 3
# of the 5 names are read with their grade
RUNES_SURE = 3


def rank_step(name, rank):
    """
    Args:
        name (str): CharacterKit cn
        rank (int): The rank it is at

    Returns:
        TalentRank | None: The runes of the rank and the cost of the 临阶 out of it, None if not known
    """
    kit = CharacterKit.find_or_none(name) if name else None
    return next((r for r in TalentRank.of(kit.id) if r.rank == rank), None) if kit is not None else None


def rank_materials(name, rank):
    """
    Returns:
        dict[tuple, int]: Item -> amount the 临阶 out of the rank asks beside 尤尼. {} below VI, but also for a name or
            rank not known: whoever presses asks rank_blocked()
    """
    step = rank_step(name, rank)
    return {item_key(ref): ref[2] for ref in step.cost if item_key(ref) != UNI} if step is not None else {}


def rank_uni(name, rank):
    """
    Returns:
        int: 尤尼 the 临阶 out of the rank costs, 0 if not known
    """
    step = rank_step(name, rank)
    return sum(ref[2] for ref in step.cost if item_key(ref) == UNI) if step is not None else 0


def rank_kept(plan, name, items):
    """
    What the next 临阶 of the characters planned before this one needs, of all planned ones if it is not planned
    itself. Only of those the plan raises the 星赐 of, to a level that allows the 临阶 and that 星识等级 allows.

    Args:
        plan (Plan): The growth plan, its characters in the order they are served
        name (str): Who is to rise
        items (Iterable[tuple]): The materials of its 临阶

    Returns:
        list[tuple[str, tuple, int | None]]: (character, item, amount), the amount None if its 星赐 was not read
    """
    kept = []
    for index, state in enumerate(plan.characters):
        if state.name == name:
            break
        targets = plan.targets[index] if index < len(plan.targets) else Targets()
        if not targets.star:
            continue
        if state.star is None:
            uses = {item for rank in range(1, STAR_RANKS) for item in rank_materials(state.name, rank)}
            kept += [(state.name, item, None) for item in items if item in uses]
            continue
        above = rank_step(state.name, state.star.rank + 1)
        if above is None or above.level > min(plan.target_level(index), level_cap(plan.player_level)):
            continue
        needs = rank_materials(state.name, state.star.rank)
        kept += [(state.name, item, needs[item]) for item in items if item in needs]
    return kept


def kept_text(kept):
    """'源千代 林间的迷梦 2, 莉莉 林间的迷梦 (星赐 not read)' for the log"""
    return ', '.join(f'{name} {item_text(item)} ' + (str(amount) if amount is not None else '(星赐 not read)')
                     for name, item, amount in kept) or 'nothing'


def rank_blocked(plan, name, rank):
    """
    Args:
        plan (Plan | None):
        name (str):
        rank (int): The rank it is at

    Returns:
        str: Why the 临阶 out of the rank is not pressed, '' if it may be
    """
    if not rank_uni(name, rank):
        return 'the cost of its 临阶 is not known'
    own = next((c for c in plan.characters if c.name == name), None) if plan is not None else None
    if own is not None and own.star is not None and own.star.rank > rank:
        return f'the growth plan has it at {own.star.rank}, one of the two is misread'
    needs = rank_materials(name, rank)
    if not needs:
        return ''
    if plan is None:
        return 'no growth plan (task Planner), the boss materials owned are not known'
    kept = rank_kept(plan, name, needs)
    for item, amount in needs.items():
        have = plan.stock.get(item)
        if have is None:
            return f'{item_text(item)} is not in the bag the Planner read' + (
                '' if own is not None else f', {name} has to be in the growth plan for that')
        amounts = [n for _, i, n in kept if i == item]
        if None in amounts or have - amount < sum(amounts):
            return f'{item_text(item)} {have} owned, {amount} needed, kept for {kept_text(kept)}'
    return ''


def runes_open(name, state):
    """
    Returns:
        Counter[TalentRune]: The runes of the rank not given yet
    """
    step = rank_step(name, state.rank)
    return Counter(rune for rune, given in zip(step.rune_keywords, state.slotted) if not given) if step else Counter()


def rank_short(name, state, level, stock):
    """
    What keeps the 临阶 out of a rank away, by name, once 一键赐予 gave all it could.

    Args:
        name (str): CharacterKit cn
        state (StarState): As the tab shows it now
        level (int): Level of the character
        stock (dict[tuple, int]): What is owned, see star_stock()

    Returns:
        list[str]: '轰鸣雷霆·烁 (not in the bag the Planner read)', '雷元素微粒 (20 owned of 40)', 'level 60 of 70';
            [] if nothing is
    """
    short = []
    for rune, n in runes_open(name, state).items():
        needs = {('common_item', rune.item): n, **{item_key(ref): ref[2] * n for ref in rune.cost}}
        lacks = [f'{item_text(item)} ({stock[item]} owned of {amount})' for item, amount in needs.items()
                 if stock.get(item, amount) < amount]
        if ('common_item', rune.item) not in stock:
            lacks.insert(0, f'{rune.cn} (not in the bag the Planner read)')
        short += lacks or [f'{rune.cn} (owned by the last reads, but not given)']
    above = rank_step(name, state.rank + 1)
    if above is None:
        short.append(f'no rank above {state.rank}')
    elif above.level > level:
        short.append(f'level {level} of {above.level}')
    return short


class GrowStar(PlannerScan):
    @cached_property
    def star_given(self):
        """
        Counter[tuple]: Runes and particles this run gave, the stocks the plan and the 元素石炉 saved are older
        """
        return Counter()

    def star_stock(self, plan):
        """
        Returns:
            dict[tuple, int]: What the Planner and the 元素石炉 read last, without what this run spent since
        """
        stock = dict(plan.stock) if plan is not None else {}
        for currency, amount in (particle_amounts(self.config) or {}).items():
            stock['currency', currency] = amount
        for item, amount in [*self.star_given.items(), (UNI, self.spending.uni)]:
            if item in stock:
                stock[item] = max(stock[item] - amount, 0)
        return stock

    def star_take(self, name, before, after, cost):
        """
        Args:
            name (str): CharacterKit cn
            before (StarState): The runes before 一键赐予
            after (StarState): and after it
            cost (int): 尤尼 its confirm said
        """
        given = runes_open(name, before) - runes_open(name, after)
        for rune, n in given.items():
            self.star_given['common_item', rune.item] += n
            for ref in rune.cost:
                self.star_given[item_key(ref)] += ref[2] * n
        uni = sum(rune.uni * n for rune, n in given.items())
        logger.attr('StarGiven', f'{", ".join(rune.cn for rune in given.elements()) or "nothing"}: {uni} 尤尼')
        if uni != cost:
            logger.warning(f'The runes given to {name} cost {uni} 尤尼 by the game data, {cost} on the page')

    def star_name(self, row, plan):
        """
        Who stands at a row, for a step that cannot be undone. A name of no character is the avatar only where the plan
        has it too: the avatar's name is the player's, so a name misread looks the same.

        Returns:
            tuple[str, int]: CharacterKit cn and level, ('', 0) if not sure

        Pages:
            in: Any
            out: page_character, tab 详情, the character selected
        """
        level, _, name, hp, _ = self.character_detail(row)
        if not level or not name or not hp:
            logger.warning(f'Character {row} not read, only its runes are given')
            return '', 0
        planned = [c.name for c in plan.characters if c.row == row] if plan is not None else []
        if planned != [name] and (planned or name == AVATAR):
            logger.warning(f'Character {row} reads as {name}, the growth plan has {planned} there, only its runes are '
                           f'given until the Planner has read the roster again')
            return '', 0
        if name == AVATAR and OCR_CHAR_NAME.like_kit:
            logger.warning(f'The name of character {row} is close to that of another character and may be a misread, '
                           f'only its runes are given')
            return '', 0
        return name, level

    def star_state(self, name):
        """
        star_peek() for a step that cannot be undone: the rank counts only with the runes of it on the tab. After a
        临阶 the new runes come some seconds before the new rank.

        Args:
            name (str): CharacterKit cn of the selected character

        Returns:
            StarState | None:

        Pages:
            in: page_character, tab 星赐
        """
        state = self.star_peek()
        if state is None:
            return None
        last = state.rank
        for _ in self.loop(timeout=4):
            rank, runes = self.star_read()
            step = rank_step(name, rank)
            if step is None or rank != last:
                last = rank
                continue
            ids = star_key(rank, runes)[1]
            sure = sum(ids[STAR_TABLE_ORDER[i]] == rune.id for i, rune in enumerate(step.rune_keywords))
            if sure >= RUNES_SURE:
                return parse_star_state(rank, runes)
            # The runes of the rank before may still be on their way out
            self.star_names.clear()
        logger.warning(f'临阶度 {last} of {name} does not go with the runes on the tab')
        return None

    def star_rank_cost(self, name, state, level, plan, uni_reserve=0):
        """
        Log the whole cost of the rank: the runes not given yet and the 临阶, what is owned and what is left after it.

        Args:
            name (str): CharacterKit cn
            state (StarState): As the tab shows it
            level (int): Level of the character
            plan (Plan | None): Its stock, not older than the Planner's run of the day, its 尤尼 without the reserve
            uni_reserve (int): 尤尼 kept
        """
        bill = dict(bill_star(CharacterState(name=name, level=level, exp=0, star=state), level, one_rank=True))
        stock = self.star_stock(plan)
        parts = []
        for item, amount in bill.items():
            have = stock.get(item)
            above = ''
            if item == UNI and have is not None:
                above = ' or more' if plan.stock[UNI] + uni_reserve >= UNI_ABBREVIATED else ''
                above += f' beside the reserve of {uni_reserve}' if uni_reserve else ''
            parts.append(f'{item_text(item)} {amount}' + (
                f' (owned {have}{above}, left {have - amount})' if have is not None else ' (owned: not known)'))
        logger.attr('StarRankCost', f'{name} at {state.rank}: ' + (', '.join(parts) or 'nothing'))
        needs = rank_materials(name, state.rank)
        if needs and plan is not None:
            logger.attr('StarRankKept', kept_text(rank_kept(plan, name, needs)))

    def star_raise(self, row, uni_reserve, rank_up=False, boss=False, ranks=STAR_RANKS):
        """
        星赐 of a character as far as its runes, its level and the 尤尼 go: 一键赐予, and with `rank_up` 临阶 once the
        rank is full, the reward of the new rank, and again on the runes of that one.

        Args:
            row (int): Roster row of the character
            uni_reserve (int): 尤尼 kept
            rank_up (bool): Grow.TeamRankUp
            boss (bool): Grow.RankUpBoss, also the ranks that take a boss material
            ranks (int): Stop after this many 临阶, the runes of the rank reached are then left

        Returns:
            int: 临阶 ranks gained

        Pages:
            in: Any
            out: page_character, tab 星赐
        """
        logger.hr(f'星赐: character {row}', level=3)
        plan = plan_load(self.config) if rank_up else None
        name, level = self.star_name(row, plan) if rank_up else ('', 0)
        self.star_tab_enter(row)
        self.star_reward_claim()
        if not name:
            self.star_one_key(row, uni_reserve)
            return 0
        gained = 0
        state = self.star_state(name)
        while gained < ranks:
            if state is None:
                logger.warning(f'星赐 of {name} not read, only its runes are given')
                self.star_one_key(row, uni_reserve)
                break
            self.star_plan_sync(plan, name, state.rank)
            self.star_rank_cost(name, state, level, plan, uni_reserve)
            spent = self.star_one_key(row, uni_reserve)
            ready = self.appear(STAR_RANK_UP)
            if spent:
                # 临阶 takes the place of 一键赐予 only with all five given
                after = StarState(rank=state.rank, slotted=(True,) * 5) if ready else self.star_state(name)
                if after is None or after.rank != state.rank:
                    logger.warning(f'星赐 of {name} not read after 一键赐予')
                    break
                self.star_take(name, state, after, spent)
                state = after
            if not ready:
                short = rank_short(name, state, level, self.star_stock(plan))
                if spent is None:
                    short.insert(0, f'尤尼 for its runes beside the reserve of {uni_reserve}')
                logger.info(f'{name} stays at 临阶度 {state.rank}, short of: ' + (
                    ', '.join(short) or 'nothing known, its 临阶 is not on the page'))
                break
            blocked = rank_blocked(plan, name, state.rank)
            if not blocked and not boss and rank_materials(name, state.rank):
                blocked = 'it takes a boss material, Grow.RankUpBoss is off'
            if blocked:
                logger.info(f'{name} stays at 临阶度 {state.rank}: {blocked}')
                break
            cost = self.star_rank_up(row, uni_reserve, state.rank, rank_uni(name, state.rank))
            if not cost:
                break
            before, state = state.rank, self.star_state(name)
            if state is not None and state.rank == before + 1:
                logger.info(f'{name} rose to 临阶度 {state.rank}')
                self.spending.add(f'临阶 character row {row}', 0, 1, {}, cost)
                gained += 1
                self.star_plan_risen(plan, name, before)
                self.star_reward_claim()
                continue
            if state is not None and state.rank == before and self.appear(STAR_RANK_UP):
                logger.warning(f'{name} is still at 临阶度 {before}, its 临阶 was not taken')
                break
            logger.warning(f'临阶 of {name} pressed, its 临阶度 not read: counted as paid until the next Planner')
            self.star_plan_unsure(plan, name, before)
            break
        return gained

    def star_plan_sync(self, plan, name, rank):
        """
        Bring the saved plan to the rank on the tab before anything is pressed: the boss materials of the 临阶 since
        its read are gone, whether a run cut off or the player made them.

        Args:
            plan (Plan | None):
            name (str):
            rank (int): The rank it is at
        """
        for state in plan.characters if plan is not None else ():
            if state.name != name or state.star is None or state.star.rank >= rank:
                continue
            for risen in range(state.star.rank, rank):
                self.star_plan_take(plan, name, risen)
            state.star = StarState(rank=rank, slotted=(False,) * 5)
            plan_save(self.config, plan)

    def star_plan_risen(self, plan, name, rank):
        """A 临阶 out of the rank was taken: its material is gone, also for a character not planned or planned unread"""
        if plan is None:
            return
        self.star_plan_take(plan, name, rank)
        for state in plan.characters:
            if state.name == name:
                state.star = StarState(rank=rank + 1, slotted=(False,) * 5)
        plan_save(self.config, plan)

    def star_plan_unsure(self, plan, name, rank):
        """A 临阶 pressed that may or may not have been taken: its material counts as gone, its 星赐 as not read"""
        if plan is None:
            return
        self.star_plan_take(plan, name, rank)
        for state in plan.characters:
            if state.name == name:
                state.star = None
        plan_save(self.config, plan)

    @staticmethod
    def star_plan_take(plan, name, rank):
        for item, amount in rank_materials(name, rank).items():
            if item in plan.stock:
                plan.stock[item] = max(plan.stock[item] - amount, 0)
