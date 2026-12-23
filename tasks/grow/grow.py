from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from alasio.base.scheduler.task_entry import alasio_task
from alasio.ext.cache import cached_property
from alasio.logger import logger

from tasks.daily.activity import ActivityUI
from tasks.daily.keywords import ActivityQuest_3, ActivityQuest_4, ActivityQuest_5
from tasks.grow.character import ROSTER_VISIBLE, UNI_PER_EXP, Stats
from tasks.grow.content import content_level
from tasks.grow.feed import grow_record
from tasks.grow.keywords import Gear, GrowLine, Soul
from tasks.grow.gear import GEAR_SLOT_IDS, GEAR_SLOTS
from tasks.grow.kibo import FEED_LIST_Y, GrowKibo
from tasks.grow.plan import Member, exp_plan, level_targets, plan_exp, spendable, stock_exp, team_target
from tasks.grow.soul import GrowSoul
from tasks.grow.star import GrowStar
from tasks.planner.gear import KEY_CARRY, gear_goals, gear_plan, is_carry
from tasks.planner.model import UNI, item_text

# The activity quests of a level-up: 提升1次角色等级, 提升1次灵子等级, 提升1次奇波等级
QUESTS = {'hero': ActivityQuest_3, 'soul': ActivityQuest_4, 'kibo': ActivityQuest_5}
# With the daily quests on, the team level-ups leave this many of the smallest item over the reserve: a week of
# daily level-ups, one 普通 / 淡味 levels a low character, 灵子 or kibo (Lv10 -> 11 took 100 exp live)
DAILY_KEEP = 7


@dataclass
class Seen:
    """What this run knows of a team member, None for what it has not read or has changed since"""
    name: Optional[str] = None
    stats: Optional[Stats] = None
    # (level, exp)
    level: Optional[Tuple[int, int]] = None
    # Level of its kibo
    kibo: Optional[int] = None
    # Its 灵子: ((level, cap, exp, exp to the next level), Soul)
    soul: Optional[Tuple[Tuple[int, int, int, int], Soul]] = None


class Grow(GrowKibo, GrowStar, GrowSoul, ActivityUI):
    """
    Each part of a team member is read once a run (seen) and again only after the run changed it. On 12-23 a run of 16
    minutes read the level of three members at Lv80 fifteen times each.
    """

    @cached_property
    def seen(self) -> Dict[int, Seen]:
        """Roster row -> what is known of the team member there"""
        return {}

    @cached_property
    def raised(self):
        """
        Returns:
            set[int]: Roster rows of the team members this run made stronger
        """
        return set()

    def member(self, row) -> Seen:
        return self.seen.setdefault(row, Seen())

    def member_look(self, row):
        """
        Read all of the tab 详情 of a team member at once.

        Pages:
            in: Any
            out: page_character, tab 详情, the character selected
        """
        level, exp, name, _, kibo = self.character_detail(row)
        seen = self.member(row)
        if level:
            seen.name, seen.level, seen.kibo = name, (level, exp), kibo
        seen.stats = self.character_stats_read()
        logger.attr(f'Stats {row}', seen.stats)
        return seen

    def member_level(self, row):
        """
        Returns:
            tuple[int, int]: Level and exp of a team member, level 0 if unreadable

        Pages:
            in: page_character
            out: page_character
        """
        seen = self.member(row)
        if seen.level is None:
            self.character_enter()
            level, exp, _ = self.character_select(row)
            if not level:
                return 0, 0
            seen.level = level, exp
        return seen.level

    def member_kibo(self, row):
        """
        Returns:
            int: Level of the kibo of a team member, 0 if none

        Pages:
            in: page_character
            out: page_character
        """
        seen = self.member(row)
        if seen.kibo is None:
            self.character_enter()
            self.character_select(row)
            seen.kibo = self.character_kibo_level()
        return seen.kibo

    def member_soul(self, row):
        """
        Returns:
            tuple[tuple[int, int, int, int], Soul | None]: Level, cap, exp and exp to the next level of the 灵子 of a
                team member, and which one it is

        Pages:
            in: page_character
            out: page_character
        """
        seen = self.member(row)
        if seen.soul is None:
            read, soul = self.soul_peek(row), self.soul_peeked
            if not read[0] or soul is None:
                return read, soul
            seen.soul = read, soul
        return seen.soul

    def soul_expected(self, row):
        """
        Returns:
            tuple | None: What 装备替换 has to show before the 灵子 of a team member is levelled, as member_soul().
                None if another member has the same one: the page cannot tell them apart
        """
        own = self.member_soul(row)
        if any(other != row and seen.soul == own for other, seen in self.seen.items()):
            return None
        return own

    def plan_fn(self, line, goal, reserve, uni_reserve=None, keep_small=0):
        """
        Args:
            line (GrowLine): Level curve of what is levelled
            goal (int): Level to reach
            reserve (int): Count of each item kept
            uni_reserve (int): 尤尼 kept, None if levelling costs none
            keep_small (int): More of the smallest item kept, for the daily level-ups

        Returns:
            callable: Panel -> dict[ExpItem, int], the items for the exp still missing to `goal`
        """
        def fn(panel):
            need = line.exp_to(panel.level, panel.exp, goal)
            if need <= 0:
                return {}
            available = spendable(panel.stock, reserve)
            if keep_small and available:
                small = min(available, key=lambda item: item.exp)
                available[small] = max(available[small] - keep_small, 0)
            if uni_reserve is not None:
                budget = int((panel.uni - uni_reserve) / UNI_PER_EXP)
                if budget <= 0:
                    logger.info(f'尤尼 {panel.uni} at the reserve {uni_reserve}')
                    self.grow_short.add('uni')
                    return {}
                if budget < need:
                    self.grow_short.add('uni')
                need = min(need, budget)
            plan = exp_plan(need, available)
            if plan_exp(plan) < need:
                # the items above the reserve do not reach the goal
                self.grow_short.add('fruit' if line.kind == 'kibo' else 'crystal')
            if uni_reserve is not None:
                # exp_plan may go over the need by part of an item, stay in the budget
                while plan and plan_exp(plan) * UNI_PER_EXP > panel.uni - uni_reserve:
                    need -= 500
                    plan = exp_plan(need, available) if need > 0 else {}
            logger.info(f'Lv{panel.level} {panel.exp} -> Lv{goal}: need {need}, plan {plan_exp(plan)} exp')
            return plan

        return fn

    @property
    def daily_keep(self):
        return DAILY_KEEP if self.config.Grow.DailyQuest else 0

    """
    The account
    """

    def grow_quests_done(self):
        """
        Returns:
            dict[str, bool]: hero, soul, kibo: if the activity quest of that level-up is done today

        Pages:
            out: page_activity
        """
        self.activity_tab_set('daily')
        rows = self.activity_sweep('daily')
        done = {}
        for kind, quest in QUESTS.items():
            for row in rows:
                if row.quest == quest:
                    done[kind] = row.state in ('claimable', 'claimed')
        logger.attr('LevelQuestsDone', done)
        return done

    def team_members(self, line, player_level):
        """
        Returns:
            list[Member]: The team on 角色 with their levels

        Pages:
            in: page_character
        """
        members = []
        for row in self.roster_team_rows():
            level, exp = self.member_level(row)
            if level:
                cap = line.level_limit(player_level) if player_level else line.max_level
                members.append(Member(line=line, level=level, exp=exp, cap=cap, index=row, team=True))
        if members:
            from tasks.combat.squad_record import squad_save

            squad_save(self.config, [m.level for m in members])
        return members

    """
    Team strength
    """

    def grow_team(self, player_level):
        """
        Raise the characters of the team, the lowest first, towards the highest one and the recommended level of the
        stages the config runs.

        Returns:
            bool: If a level went up

        Pages:
            out: page_character
        """
        logger.hr('Team level', level=2)
        line = GrowLine.hero()
        self.character_enter()
        members = self.team_members(line, player_level)
        if not members:
            logger.warning('No team found on 角色')
            return False
        target = team_target([m.level for m in members], recommended=content_level(self.config, player_level),
                             target=self.config.Grow.TargetLevel)
        target = min(target, max(m.cap for m in members))
        logger.attr('TeamTarget', f'{[m.level for m in members]} -> {target}')
        leveled = False
        for member in sorted(members, key=lambda m: (m.level, m.index)):
            goal = min(target, member.cap)
            if member.level >= goal:
                continue
            logger.info(f'Character {member.index}: Lv{member.level} -> Lv{goal}')
            self.character_show(member.index)
            self.character_enter()
            self.member(member.index).level = None
            before, after = self.character_level_up(self.plan_fn(
                line, goal, self.config.Grow.CrystalReserve, self.config.Grow.UniReserve, keep_small=self.daily_keep),
                what=f'team character row {member.index}')
            member.level = after or member.level
            if after > before:
                leveled = True
                self.raised.add(member.index)
            if after < goal:
                # Out of items or 尤尼, the next member gets nothing either
                break
        self.config.GrowTeamLevel.set(min(m.level for m in members), target)
        return leveled

    def grow_team_kibo(self, player_level):
        """
        Raise the kibo of the team, the lowest first, towards the highest one.

        Returns:
            bool: If a level went up
        """
        logger.hr('Team kibo', level=2)
        line = GrowLine.kibo()
        self.character_enter()
        kibo = {}
        for row in self.roster_team_rows():
            level = self.member_kibo(row)
            if level:
                kibo[row] = level
        if not kibo:
            return False
        cap = line.level_limit(player_level) if player_level else line.max_level
        target = team_target(
            list(kibo.values()),
            recommended=content_level(self.config, player_level),
            target=self.config.Grow.TargetLevel,
        )
        target = min(target, cap)
        logger.attr('TeamKibo', f'{kibo} -> {target}')
        leveled = False
        for row, level in sorted(kibo.items(), key=lambda x: (x[1], x[0])):
            if level >= target:
                continue
            self.kibo_team_enter(row)
            self.member(row).kibo = None
            before, after = self.kibo_feed(self.plan_fn(line, target, self.config.Grow.FruitReserve,
                                                        keep_small=self.daily_keep),
                                           what=f'team kibo of character row {row}')
            self.kibo_leave()
            leveled |= after > before
            if after < target:
                break
        return leveled

    """
    Daily quests: one cheap level-up each
    """

    def grow_daily_hero(self, player_level):
        """
        One level-up of a character: a team member below its cap first, else the one of the roster whose next
        level is the cheapest.

        Returns:
            bool: If a level went up
        """
        logger.hr('Daily character level-up', level=2)
        line = GrowLine.hero()
        self.character_enter()
        candidates = [m for m in self.team_members(line, player_level) if not m.capped]
        if not candidates:
            team = set(self.roster_team_rows())
            for row in range(ROSTER_VISIBLE):
                if row in team:
                    continue
                level, exp, _ = self.character_select(row)
                cap = line.level_limit(player_level) if player_level else line.max_level
                if level and level < cap:
                    candidates.append(Member(line=line, level=level, exp=exp, cap=cap, index=row))
        if not candidates:
            logger.info('No character can level up')
            return False
        pick = min(candidates, key=lambda m: (m.exp_to_next, m.index))
        logger.info(f'Character {pick.index}: Lv{pick.level} -> Lv{pick.level + 1}, {pick.exp_to_next} exp')
        self.character_show(pick.index)
        self.character_enter()
        self.member(pick.index).level = None
        plan_fn = self.plan_fn(line, pick.level + 1, self.config.Grow.CrystalReserve, self.config.Grow.UniReserve)

        def one_level(panel):
            if panel.level < pick.level:
                logger.warning(f'Lv{panel.level} on the panel, Lv{pick.level} read before: another character, stop')
                return {}
            return plan_fn(panel)

        before, after = self.character_level_up(one_level, what=f'daily character row {pick.index}')
        return after > before

    def grow_daily_soul(self):
        """
        One level-up of a 灵子: the 灵子 of the team whose next level is the cheapest.

        Returns:
            bool: If a level went up
        """
        logger.hr('Daily 灵子 level-up', level=2)
        self.character_enter()
        need = {}
        for row in self.roster_team_rows():
            (level, cap, exp, total), _ = self.member_soul(row)
            if level and level < cap and total:
                need[row] = total - exp
        logger.attr('SoulNextLevel', need)
        if not need:
            logger.info('No 灵子 of the team can level up')
            return False

        def fn(panel):
            line = GrowLine.soul(panel_rarity(panel))
            return self.plan_fn(line, panel.level + 1, self.config.Grow.CrystalReserve,
                                self.config.Grow.UniReserve)(panel)

        row = min(need, key=lambda r: (need[r], r))
        expected = self.soul_expected(row)
        self.member(row).soul = None
        before, after = self.soul_level_up(row, fn, expected=expected)
        return after > before

    def grow_queue_kibo(self, player_level) -> bool:
        """
        Raise the kibo on TeamSet's leveling queue (team.json kibo_targets: the guide's pick for a character that
        waits below the level of the kibo it carries), from 奇波小屋, after the team's own kibo and with the same
        fruit rules, up to that level: TeamSet's next kibo run swaps it in.

        Returns:
            bool: If a level went up
        """
        from module.config.config_file import ConfigFile
        file = ConfigFile(self.config, 'team')
        state = file.load()
        rows = state.get('kibo_targets') or []
        if not rows:
            return False
        logger.hr('Queued kibo', level=2)
        line = GrowLine.kibo()
        cap = line.level_limit(player_level) if player_level else line.max_level
        leveled = False
        for row in rows:
            target = min(int(row.get('current_level') or 0), cap)
            if int(row.get('level') or 0) >= target:
                continue
            if not self.kibo_queue_enter(row):
                continue
            before, after = self.kibo_feed(self.plan_fn(line, target, self.config.Grow.FruitReserve,
                                                        keep_small=self.daily_keep),
                                           what=f'queued kibo {row.get("kibo")}')
            self.kibo_leave()
            logger.info(f'Queued kibo {row.get("kibo")} for {row.get("member")}: Lv{before} -> Lv{after} / {target}')
            row['level'] = max(int(row.get('level') or 0), after)
            leveled |= after > before
            if after < target:
                # out of fruit above the reserve: the next one would get nothing either
                break
        state['kibo_targets'] = rows
        file.save(state)
        return leveled

    def grow_daily_kibo(self, player_level):
        """
        One level-up of a kibo: the one of a team member below its cap first, else the first kibo of the box that
        can level up.

        Returns:
            bool: If a level went up
        """
        logger.hr('Daily kibo level-up', level=2)
        line = GrowLine.kibo()
        cap = line.level_limit(player_level) if player_level else line.max_level
        self.character_enter()
        kibo = {}
        for row in self.roster_team_rows():
            level = self.member_kibo(row)
            if 0 < level < cap:
                kibo[row] = level
        for row in sorted(kibo, key=lambda r: (kibo[r], r)):
            self.kibo_team_enter(row)
            self.member(row).kibo = None
            before, after = self.kibo_feed(self.daily_kibo_plan(line), what=f'daily kibo of character row {row}')
            self.kibo_leave()
            if after > before:
                return True
        self.kibo_box_enter()
        for index in range(len(FEED_LIST_Y)):
            panel, _ = self.kibo_box_select(index)
            if panel.level and not panel.capped:
                before, after = self.kibo_feed(self.daily_kibo_plan(line), what=f'daily kibo {index} of the box')
                self.kibo_leave()
                return after > before
        self.kibo_leave()
        logger.info('No kibo can level up')
        return False

    def daily_kibo_plan(self, line):
        """The fruits for the next level of the kibo selected when the plan is made"""
        goal = {}

        def fn(panel):
            goal.setdefault('level', panel.level + 1)
            return self.plan_fn(line, goal['level'], self.config.Grow.FruitReserve)(panel)

        return fn

    """
    Gear, 灵子, 星赐: what makes the team win (round 2, owner: "养成拉满")
    """

    def team_stats(self):
        """
        Returns:
            dict[int, Stats]: HP / ATK / DEF of each team member (row -> stats), with the rest of 详情 in seen
        """
        self.character_enter()
        return {row: self.member_look(row).stats for row in self.roster_team_rows()}

    @cached_property
    def gear_worn(self):
        """
        Returns:
            dict[int, tuple[GearState, ...]]: Roster row -> the pieces the character wears, as far as read
        """
        return {}

    def gear_worn_read(self, row):
        """
        Read what a team member wears, its 灵子 is on the same page.

        Pages:
            in: page_character
            out: page_character
        """
        self.character_show(row)
        gear = self.equip_peek()[1]
        if self.soul_worn is None and not gear:
            # 装备替换 did not open: nothing is known, not that nothing is worn
            return
        self.gear_worn[row] = gear
        self.member(row).soul = self.soul_worn

    def grow_gear_read(self, rows):
        """
        Returns:
            dict[int, tuple[str, tuple[GearState, ...]]]: Roster row -> (name, the pieces it wears)

        Pages:
            in: Any
            out: page_character
        """
        out = {}
        for row in rows:
            name = self.member(row).name or self.member_look(row).name
            if name is None:
                continue
            if row not in self.gear_worn:
                self.gear_worn_read(row)
            out[row] = name, self.gear_worn.get(row, ())
        return out

    def grow_gear_plan(self, rows, player_level):
        """
        GearOrder guide, the decision: the pieces that carry the damage first (gear_goals()), the damage dealer before
        the others. Reads only, the goals are in the log before anything is raised.

        Args:
            rows (list[int]): Roster rows of the team
            player_level (int): 星识等级

        Returns:
            list[tuple[int, GearState, int]]: (roster row, piece, level to raise it to) in their order, a piece once per
                step it has a part in

        Pages:
            in: Any
            out: page_character
        """
        members = self.grow_gear_read(rows)
        squad = [name for name, _ in members.values()]
        carries = [row for row, (name, _) in members.items() if is_carry(name, squad)]
        order = []
        for row, (name, gear) in members.items():
            plan = gear_plan(name, squad, player_level)
            goals = gear_goals(gear, plan, row in carries)
            missing = [piece.cn for piece in plan.missing(gear)] if plan is not None else []
            logger.attr('GearPlan', f'{name}{" (damage)" if row in carries else ""}: '
                                    f'{plan.text() if plan is not None else "none"}, not worn: {missing}')
            for piece in gear:
                keyword = Gear.find_or_none(piece.gear) if piece.gear else None
                if keyword is None:
                    # Not read, gear_goals() has no goal for it
                    logger.attr('GearGoal', f'{name} slot {piece.slot} not known, stays')
                    continue
                steps = [own[piece.slot] for own in goals if own.get(piece.slot, 0) > piece.level]
                logger.attr('GearGoal', f'{name} {keyword.cn} +{piece.level} -> {steps or "stays"}')
                order += [((step, row not in carries, piece.slot not in KEY_CARRY, rows.index(row), piece.slot),
                           (row, piece, own[piece.slot]))
                          for step, own in enumerate(goals) if own.get(piece.slot, 0) > piece.level]
        return [entry for _, entry in sorted(order, key=lambda o: o[0])]

    def gear_same(self, row, piece, level, levels):
        """
        Args:
            row (int): Roster row of another team member
            piece (GearState):
            level (int): Its level now
            levels (dict[tuple[int, int], int]): (roster row, Gear.slot) -> level of the pieces this run raised

        Returns:
            bool: If that member wears the same piece at the same level, or it is not known what: 装备替换 cannot tell
                then whose piece it shows
        """
        for own in self.gear_worn.get(row, ()):
            if own.slot == piece.slot:
                return not own.gear or own.gear == piece.gear and levels.get((row, own.slot), own.level) == level
        return True

    def grow_gear_guide(self, rows, player_level):
        """
        GearOrder guide: raise the pieces in the order of grow_gear_plan(). What a piece is short of is not spent on
        the pieces behind it.

        Args:
            rows (list[int]): Roster rows of the team
            player_level (int): 星识等级
        """
        levels = {}
        # Pieces that stopped below a goal: what they lack does not come back within the run
        stopped = set()
        for row, piece, goal in self.grow_gear_plan(rows, player_level):
            key = row, piece.slot
            level = levels.get(key, piece.level)
            if level >= goal or key in stopped:
                continue
            gear = Gear.find(piece.gear)
            kept = self.gear_items_short.intersection(self.gear_level_items(gear, level))
            if kept:
                logger.info(f'Character {row} {gear.cn} +{level} stays, kept for a piece before it: '
                            f'{[item_text(item) for item in kept]}')
                stopped.add(key)
                continue
            twin = any(self.gear_same(other, piece, level, levels) for other in rows if other != row)
            gained = self.gear_enhance(row, GEAR_SLOT_IDS.index(piece.slot), self.config.Grow.UniReserve,
                                       goal=goal, gear=gear, level=level, twin=twin)
            levels[key] = level + gained
            if gained:
                self.raised.add(row)
            if UNI in self.gear_items_short:
                return
            if levels[key] < goal:
                stopped.add(key)

    def grow_team_gear(self, player_level):
        """
        一键装备 where the setting GearEquip allows it (free), then the pieces raised with their materials and 尤尼 in
        the order of the setting GearOrder; all: every piece of a member as far as it goes, then the next member.

        Args:
            player_level (int): 星识等级
        """
        logger.hr('Team gear', level=2)
        self.character_enter()
        rows = self.roster_team_rows()
        guide = self.config.Grow.GearOrder == 'guide'
        for row in rows:
            if self.gear_equip(row):
                # What the others wear may have moved too
                self.gear_worn.clear()
                for seen in self.seen.values():
                    seen.soul = None
                self.raised.add(row)
            if guide:
                self.gear_worn_read(row)
        if guide:
            self.grow_gear_guide(rows, player_level)
            return
        reserve = self.config.Grow.UniReserve
        for row in rows:
            for slot in range(len(GEAR_SLOTS)):
                if self.gear_enhance(row, slot, reserve):
                    self.raised.add(row)

    def grow_team_soul(self, hp=None):
        """
        The 灵子 of the team levelled with the 星脉结晶 above the reserves (characters are capped by 星识等级, the
        crystals have nothing better to do): the 灵子 of the member with the lowest HP first, each to its cap, then
        the next. Without the HP the cheapest next levels first.

        Args:
            hp (dict[int, int]): Roster row -> HP of the team members
        """
        logger.hr('Team 灵子', level=2)
        self.character_enter()
        members = []
        souls = {}
        for row in self.roster_team_rows():
            (level, cap, exp, _), soul = self.member_soul(row)
            if not level or soul is None:
                continue
            souls[row] = soul
            members.append(Member(line=soul.line, level=level, exp=exp, cap=cap or soul.line.max_level, index=row,
                                  team=True))
        if not members:
            return False
        uncapped = [m for m in members if m.level < m.cap]
        if not uncapped:
            logger.info('All team 灵子 are already at their level cap')
            return False
        stock = self.soul_stock(uncapped[0].index)
        self.config.GrowCrystalExp.set(stock_exp(stock))
        available = spendable(stock, self.config.Grow.CrystalReserve)
        small = min(available, key=lambda item: item.exp) if available else None
        if small is not None:
            available[small] = max(available[small] - self.daily_keep, 0)
        budget = stock_exp(available)
        priority = sorted(hp, key=lambda row: (hp[row], row)) if hp else None
        targets = level_targets(members, budget, priority=priority)
        expected = {member.index: self.soul_expected(member.index) for member in members}
        logger.attr('SoulTargets', {souls[m.index].cn: f'{m.level} -> {targets[m.index]}' for m in members})
        if any(targets[m.index] < m.cap for m in uncapped):
            # the crystals above the reserves take them part of the way
            self.grow_short.add('crystal')
        leveled = False
        for member in members:
            goal = targets[member.index]
            if goal <= member.level:
                continue
            self.member(member.index).soul = None
            before, after = self.soul_level_up(member.index, self.plan_fn(
                member.line, goal, self.config.Grow.CrystalReserve, self.config.Grow.UniReserve,
                keep_small=self.daily_keep), expected=expected[member.index])
            if after > before:
                leveled = True
                self.raised.add(member.index)
        return leveled

    def grow_team_star(self):
        """
        星赐 of every team member: the runes that can be given, each a skill level or stats, and with the setting
        TeamRankUp 临阶 to the next rank where all five are in.
        """
        logger.hr('Team 星赐', level=2)
        self.character_enter()
        for row in self.roster_team_rows():
            changes = len(self.spending.changes)
            self.star_raise(row, self.config.Grow.UniReserve, rank_up=self.config.Grow.TeamRankUp,
                            boss=self.config.Grow.RankUpBoss)
            if len(self.spending.changes) > changes:
                self.raised.add(row)

    @alasio_task('Grow')
    def run(self):
        done = self.grow_quests_done() if self.config.Grow.DailyQuest else {}
        player_level = self.player_level_get()
        strength = self.config.Grow.TeamGear or self.config.Grow.TeamSoul or self.config.Grow.TeamStar
        before = self.team_stats() if strength else {}
        leveled = set()
        if self.config.Grow.TeamLevel and self.grow_team(player_level):
            leveled.add('hero')
        if self.config.Grow.TeamGear:
            self.grow_team_gear(player_level)
        if self.config.Grow.TeamSoul and self.grow_team_soul({row: stats.hp for row, stats in before.items()}):
            leveled.add('soul')
        if self.config.Grow.TeamStar:
            self.grow_team_star()
        if self.config.Grow.TeamKibo and self.grow_team_kibo(player_level):
            leveled.add('kibo')
        if self.config.Grow.QueueKibo and self.grow_queue_kibo(player_level):
            leveled.add('kibo')
        if strength:
            for row, stats in before.items():
                after = self.character_stats(row) if row in self.raised else 'as before'
                logger.attr(f'Team row {row}', f'{stats} -> {after}')
        if self.config.Grow.DailyQuest:
            if not done.get('hero') and 'hero' not in leveled:
                self.grow_daily_hero(player_level)
            if not done.get('soul') and 'soul' not in leveled:
                self.grow_daily_soul()
            if not done.get('kibo') and 'kibo' not in leveled:
                self.grow_daily_kibo(player_level)
        self.spending.log()
        grow_record(self.config, self.grow_short)
        self.ui_goto_main()
        self.config.task_call('DailyQuest')
        self.config.task_call('BattlePass')
        self.config.task_delay(server_update=True)


def panel_rarity(panel):
    """
    Rarity of the 灵子 on its level-up page, from the exp its next level needs (the curves of the rarities differ
    from level 6 on; below that they are the same, any rarity gives the same plan)
    """
    for rarity in (2, 3, 4):
        if GrowLine.soul(rarity).step(panel.level).exp == panel.total:
            return rarity
    return 2
