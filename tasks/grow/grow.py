from alasio.base.scheduler.task_entry import alasio_task
from alasio.logger import logger

from tasks.daily.activity import ActivityUI
from tasks.daily.keywords import ActivityQuest_3, ActivityQuest_4, ActivityQuest_5
from tasks.grow.character import ROSTER_VISIBLE, UNI_PER_EXP
from tasks.grow.content import content_level
from tasks.grow.feed import grow_record
from tasks.grow.keywords import Gear, GrowLine
from tasks.grow.gear import GEAR_SLOT_IDS, GEAR_SLOTS
from tasks.grow.kibo import FEED_LIST_Y, GrowKibo
from tasks.grow.plan import Member, exp_plan, level_targets, plan_exp, spendable, stock_exp, team_target
from tasks.grow.soul import GrowSoul
from tasks.planner.gear import KEY_CARRY, gear_goals, gear_plan, is_carry
from tasks.planner.model import UNI
from tasks.planner.scan import PlannerScan

# The activity quests of a level-up: 提升1次角色等级, 提升1次灵子等级, 提升1次奇波等级
QUESTS = {'hero': ActivityQuest_3, 'soul': ActivityQuest_4, 'kibo': ActivityQuest_5}
# With the daily quests on, the team level-ups leave this many of the smallest item over the reserve: a week of
# daily level-ups, one 普通 / 淡味 levels a low character, 灵子 or kibo (Lv10 -> 11 took 100 exp live)
DAILY_KEEP = 7


class Grow(GrowKibo, PlannerScan, GrowSoul, ActivityUI):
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
            level, exp, _ = self.character_select(row)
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
            self.character_select(member.index)
            before, after = self.character_level_up(self.plan_fn(
                line, goal, self.config.Grow.CrystalReserve, self.config.Grow.UniReserve, keep_small=self.daily_keep),
                what=f'team character row {member.index}')
            member.level = after or member.level
            leveled |= after > before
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
            self.character_select(row)
            level = self.character_kibo_level()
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
        self.character_select(pick.index)
        before, after = self.character_level_up(self.plan_fn(
            line, pick.level + 1, self.config.Grow.CrystalReserve, self.config.Grow.UniReserve),
            what=f'daily character row {pick.index}')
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
            level, cap, exp, total = self.soul_peek(row)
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
        before, after = self.soul_level_up(row, fn)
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
            self.character_select(row)
            level = self.character_kibo_level()
            if 0 < level < cap:
                kibo[row] = level
        for row in sorted(kibo, key=lambda r: (kibo[r], r)):
            self.kibo_team_enter(row)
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
            dict[int, Stats]: HP / ATK / DEF of each team member (row -> stats)
        """
        self.character_enter()
        return {row: self.character_stats(row) for row in self.roster_team_rows()}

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
            level, _, name, _, _ = self.character_detail(row)
            if not level:
                continue
            _, gear = self.equip_peek()
            out[row] = name, gear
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
            levels[key] = level + self.gear_enhance(row, GEAR_SLOT_IDS.index(piece.slot), self.config.Grow.UniReserve,
                                                    goal=goal, gear=Gear.find(piece.gear))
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
        for row in rows:
            self.gear_equip(row)
        if self.config.Grow.GearOrder == 'guide':
            self.grow_gear_guide(rows, player_level)
            return
        reserve = self.config.Grow.UniReserve
        for row in rows:
            for slot in range(len(GEAR_SLOTS)):
                self.gear_enhance(row, slot, reserve)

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
            level, cap, exp, total = self.soul_peek(row)
            soul = self.soul_peeked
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
        logger.attr('SoulTargets', {souls[m.index].cn: f'{m.level} -> {targets[m.index]}' for m in members})
        if any(targets[m.index] < m.cap for m in uncapped):
            # the crystals above the reserves take them part of the way
            self.grow_short.add('crystal')
        leveled = False
        for member in members:
            goal = targets[member.index]
            if goal <= member.level:
                continue
            before, after = self.soul_level_up(member.index, self.plan_fn(
                member.line, goal, self.config.Grow.CrystalReserve, self.config.Grow.UniReserve,
                keep_small=self.daily_keep))
            leveled |= after > before
        return leveled

    def grow_team_star(self):
        """
        一键赐予 of 星赐 on every team member: the runes that can be given, each a skill level or stats.
        """
        logger.hr('Team 星赐', level=2)
        self.character_enter()
        for row in self.roster_team_rows():
            self.star_one_key(row, self.config.Grow.UniReserve)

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
            after = self.team_stats()
            for row, stats in after.items():
                logger.attr(f'Team row {row}', f'{before.get(row)} -> {stats}')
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
