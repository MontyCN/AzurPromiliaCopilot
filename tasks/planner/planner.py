import time

from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import getnow
from alasio.logger import logger

from tasks.combat.keywords import CharacterKit
from tasks.planner.farm import daily_sources, farm_days, source_of
from tasks.planner.model import (
    AVATAR, PLANNER_SLOTS, Plan, Targets, auto_order, character_bill, item_text, level_text, plan_needs, plan_save,
    stock_text)
from tasks.planner.particle import particle_amounts
from tasks.planner.report import dashboard_values, plan_lines, unfarmable
from tasks.planner.scan import ROSTER_LIST, PlannerScan
from tasks.planner.stock import PlannerStock, kibo_scan_items, stock_needs_boxes, stock_scan_items
from tasks.weekly.boss import boss_planned


def plan_sources(config, player_level):
    """
    The stages the stamina goes to: the daily commissions at the difficulty of Dungeon.Difficulty, and what is claimed
    every week anyway (the weekly boss, the weekly runs of the battle pass).

    Returns:
        tuple[list[Source], list[tuple[Source, int]], int]: Daily sources, weekly ones with their claims a week, the
            stamina a day left for the daily ones
    """
    from tasks.dungeon.keywords import DailyDungeon
    from tasks.planner.farm import STAMINA_DAY, fight_difficulty
    difficulty = config.cross_get('Dungeon', 'Dungeon', 'Difficulty', 'highest')
    daily = daily_sources(player_level, difficulty)
    weekly = []
    if config.cross_get('Weekly', 'Scheduler', 'Enable', False):
        boss = boss_planned(config)
        if boss is not None:
            level = fight_difficulty(boss, player_level, config.cross_get('Weekly', 'Weekly', 'Difficulty', 'highest'))
            if level is not None:
                weekly.append((source_of(boss, level), 3))
    if config.cross_get('Dungeon', 'Scheduler', 'Enable', False):
        runs = config.cross_get('Dungeon', 'Dungeon', 'WeeklyRuns', 0)
        for key in ('WeeklyWeapon', 'WeeklyMaterial'):
            stage = DailyDungeon.find_or_none(config.cross_get('Dungeon', 'Dungeon', key, 'none'))
            level = fight_difficulty(stage, player_level) if stage is not None else None
            if level is not None and runs:
                weekly.append((source_of(stage, level), runs))
    week = sum(source.cost * times for source, times in weekly)
    return daily, weekly, max(STAMINA_DAY - week // 7, 0)


class Planner(PlannerStock, PlannerScan):
    def planner_characters(self):
        """
        Returns:
            tuple[list[CharacterState], list[Targets]]: The planned characters and their targets, in the order they
                are served

        Pages:
            out: page_character
        """
        conf = self.config.Planner
        if conf.Mode == 'auto':
            states = auto_order(self.planner_team())
            targets = [Targets(next_cap=conf.NextCap) for _ in states]
            self.planner_abyss_focus(states, targets)
            return states, targets
        team = None
        names = {}
        seen = set()
        scrolled = False
        states, targets = [], []
        for group in PLANNER_SLOTS:
            slot = getattr(self.config, group)
            option = slot.Character
            if option == 'none':
                continue
            if option.startswith('team'):
                if scrolled:
                    self.character_enter()
                    ROSTER_LIST.drag_to_start(self)
                    scrolled = False
                if team is None:
                    self.character_enter()
                    team = self.roster_team_rows()
                index = int(option[4:]) - 1
                if index >= len(team):
                    logger.warning(f'{group}: the team has no slot {index + 1}')
                    continue
                row = team[index]
                if row in names and names[row] in seen:
                    continue
                state = self.planner_character(row)
            else:
                name = AVATAR if option == 'avatar' else CharacterKit.find(option).cn
                if name in seen:
                    continue
                state, scrolled = self.planner_find_character(name, names, reset_scroll=scrolled)
            if state is None or state.name in seen:
                continue
            seen.add(state.name)
            if state.row >= 0:
                names[state.row] = state.name
            states.append(state)
            targets.append(Targets(level=slot.Level, soul=slot.Soul, gear=slot.Gear, star=slot.Star,
                                   kibo=slot.Kibo, next_cap=conf.NextCap and not slot.Level))
        self.planner_abyss_focus(states, targets)
        return states, targets

    def planner_abyss_focus(self, states, targets):
        """
        While 汐变圜影 is open to the account (a rotation running, 恒溯圜影 VII cleared), the second team of its two
        (tasks/tool/team.py abyss_second_team) is raised after the characters planned: its stars come back every
        rotation, and its weaker team decides them. Added in place, after what the plan already serves.

        Pages:
            in: page_character
            out: page_character
        """
        from tasks.tool.team import abyss_second_team
        seen = {state.name for state in states}
        for name in abyss_second_team(self.config.config_name):
            if name in seen:
                continue
            state, _ = self.planner_find_character(name, {}, reset_scroll=True)
            if state is None or state.name in seen:
                continue
            logger.info(f'汐变圜影 open: {name} of its second team planned')
            seen.add(state.name)
            states.append(state)
            targets.append(Targets(next_cap=self.config.Planner.NextCap))

    def planner_dashboard(self, values):
        """
        Args:
            values (dict[str, dict]): report.dashboard_values()
        """
        now = getnow()
        with self.config.batch_set():
            for group, fields in values.items():
                record = getattr(self.config, group)
                for key, value in fields.items():
                    setattr(record, key, value)
                record.Time = now

    @alasio_task('Planner')
    def run(self):
        player_level = self.player_level_get()
        states, targets = self.planner_characters()
        bills = [character_bill(state, target, player_level) for state, target in zip(states, targets)]
        stock = self.planner_stock(stock_scan_items(bills) + kibo_scan_items(self.config),
                                   boxes=stock_needs_boxes(bills))
        for currency, amount in (particle_amounts(self.config) or {}).items():
            stock['currency', currency] = amount
        needs = plan_needs(states, targets, player_level, self.config.Planner.Mode, stock)
        plan = Plan(time=int(time.time()), player_level=player_level, mode=self.config.Planner.Mode,
                    characters=states, targets=targets, needs=needs, stock=stock)
        plan_save(self.config, plan)

        daily, weekly, stamina = plan_sources(self.config, player_level)
        days = farm_days(daily, plan.needs, stamina_day=stamina, weekly=weekly)
        self.planner_dashboard(dashboard_values(plan, daily + [s for s, _ in weekly], days))
        logger.hr('Growth plan', level=2)
        for state, target in zip(states, targets):
            logger.info(level_text(state, target, player_level))
        logger.attr('PlanStock', stock_text(stock))
        for line in plan_lines(plan, days):
            logger.info(line)
        missing = unfarmable(plan, daily + [s for s, _ in weekly])
        if missing:
            logger.info(f'No stage of the stamina gives: {missing}')
        logger.attr('PlanShort', {item_text(item): n for item, n in plan.shortfall().items()})

        self.ui_goto_main()
        self.config.task_delay(server_update=True)
