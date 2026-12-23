"""
Difficulties that were lost, so that a fight the team cannot win is not tried again every day (日常委托, 往厄残影,
危机讨伐), and the limits of every loop that fights. config/<config>.tiers.json:
{"tiers": {key: {"won": highest one won, "open": highest one open, "open_level": 星识等级 then,
"lost": {tier: row}, "reached": row}},
"fights": {group: {"day", "calls", "unpaid"}},
"unproven": {key: {"day", "stages"}}}.

- lost (the enemy won): a tier never won before is given up after one loss, one that was won after two in a row; it and
  those above it wait until the team is stronger, or RETRY_DAYS.
- stalled (left without damage for a while, nobody won), or won by hand without reaching the chest: they count for the
  rest of the game day only, the cause may be the fight and not the team.
A win at the difficulty forgets its losses.
- cleared: tiers whose every stage has its first clear, with the number of stages: it never changes back, only more
  stages of a new game version open it again.
- open: the highest tier the page showed without a lock. The one above opens with a win.
- reached: where the limit of fights ended a run, before the losses told which tier the team wins. The next days go on
  from there, also with a difficulty the player chose, until the team is stronger or RETRY_DAYS.
- unproven: the stages that were left out that day as no fight has walked their way yet, for the daily report.
"""
from datetime import date

from alasio.logger import logger

from module.base.server_day import server_day
from module.config.config_file import ConfigFile

# What the strength must grow by before a lost difficulty is tried again: about one character raised by a level cap,
# or a piece of gear raised to its middle level
STRENGTH_STEP = 10
# A loss may have been bad luck and not everything that makes a team strong is read: once more after this
RETRY_DAYS = 14
# Losses in a row that give up a tier this team won before: one may be bad luck
LOSSES_WON = 2
# Calls of combat() for one group ('dungeon', 'weekly', 'crisis') in a run of its task and in a game day, all of them
# and those that claimed nothing. No rule needs that many, they end a loop whose rule is wrong.
FIGHTS_RUN, FIGHTS_DAY = 40, 120
UNPAID_RUN, UNPAID_DAY = 10, 20


def team_strength(config):
    """
    The team in one number that only grows as it is raised: the levels of the characters, their 灵子, kibo and gear,
    and the 星赐 ranks (ten a rank), of the growth plan; the levels of the squad without a plan.

    Returns:
        tuple[int, str]: (strength, what it was counted from), numbers of different sources are not compared.
            (0, '') if nothing was read yet
    """
    from tasks.combat.squad_record import squad_levels
    from tasks.planner.model import plan_load
    plan = plan_load(config)
    if plan is not None and plan.characters:
        total = 0
        for state in plan.characters:
            total += state.level + state.kibo
            if state.soul is not None:
                total += state.soul.level
            if state.star is not None:
                total += 10 * state.star.rank
            total += sum(piece.level for piece in state.gear)
        return total, 'plan ' + ' '.join(sorted(state.name for state in plan.characters))
    levels = squad_levels(config)
    if levels:
        return sum(levels), 'squad'
    return 0, ''


class TierMemory:
    def __init__(self, config, folder=None):
        self.config = config
        self.file = ConfigFile(config, 'tiers', folder=folder)
        # nothing of the template config is kept, unless a test gives a folder
        self.kept = folder is not None or not config.is_template_config
        data = self.file.load() if self.kept and self.file.exists() else {}
        self.tiers = dict(data.get('tiers') or {})
        self.fights = dict(data.get('fights') or {})
        self.unproven = dict(data.get('unproven') or {})
        # {group: [calls, calls that claimed nothing]} of this run
        self.run = {}

    def save(self):
        if self.kept:
            self.file.save({'tiers': self.tiers, 'fights': self.fights, 'unproven': self.unproven})

    def entry(self, key):
        return self.tiers.setdefault(key, {'won': 0, 'lost': {}})

    """
    Which difficulty
    """

    def counts(self, row):
        """
        Returns:
            bool: If the real losses of a row still hold: the team is not stronger and RETRY_DAYS are not over
        """
        if not row['losses']:
            return False
        if (date.fromisoformat(server_day()) - date.fromisoformat(row['lost_day'])).days >= RETRY_DAYS:
            return False
        strength, by = team_strength(self.config)
        return by == row['by'] and strength < row['strength'] + STRENGTH_STEP

    def cap(self, key, losses=1, today=False):
        """
        Args:
            key (str): What is fought, '<group>' or '<group>:<what>', e.g. 'crisis', 'dungeon:102'
            losses (int): Losses in a row at a difficulty before it is given up, LOSSES_WON at least for one won before
            today (bool): Only what happened today counts, for a difficulty the player chose

        Returns:
            int | None: The highest difficulty to try, 1 is I and 0 is none left; None without a loss that counts
        """
        entry = self.tiers.get(key)
        if not entry:
            return None
        given_up = []
        for tier, row in entry['lost'].items():
            tier = int(tier)
            need = max(losses, LOSSES_WON if tier <= entry['won'] else 1)
            if row['day'] == server_day() and row['today'] >= need \
                    or not today and row['losses'] >= need and self.counts(row):
                given_up.append(tier)
        reached = entry.get('reached')
        if reached and self.counts(reached):
            given_up.append(reached['tier'] + 1)
        return min(given_up) - 1 if given_up else None

    def lost(self, key, tier, result='lost'):
        """
        Args:
            key (str):
            tier (int): Difficulty fought, 1 is I
            result (str): 'lost', or 'stalled' for a fight that did not tell if the team can win
        """
        day = server_day()
        lost = self.entry(key)['lost']
        row = lost.setdefault(
            str(tier), {'losses': 0, 'lost_day': day, 'strength': 0, 'by': '', 'day': day, 'today': 0})
        if row['day'] != day:
            row.update(day=day, today=0)
        row['today'] += 1
        strength, by = team_strength(self.config)
        if result == 'lost':
            # In a row, unless the tier was opened again by a stronger team or the time
            row['losses'] = row['losses'] + 1 if self.counts(row) else 1
            row.update(lost_day=day, strength=strength, by=by)
        logger.info(f'Tier memory: {key} {tier} {result}, {row["losses"]} losses in a row, {row["today"]} today, '
                    f'team strength {strength} ({by or "not read"})')
        self.save()

    def mark(self, key, tier):
        """
        A tier the team won at some time, known from the page: a loss at it is not enough to give it up
        """
        entry = self.entry(key)
        if tier > entry['won']:
            entry['won'] = tier
            self.save()

    def mark_open(self, key, tier, level=0):
        """
        The highest tier the page shows without a lock, the last look counts, but one that was won is open

        Args:
            key (str):
            tier (int):
            level (int): 星识等级 at the look, 0 if not known
        """
        entry = self.entry(key)
        tier = max(tier, entry['won'])
        if (tier, level) != (entry.get('open'), entry.get('open_level')):
            entry.update(open=tier, open_level=level)
            self.save()

    def opened(self, key, level=0, unlocks=None):
        """
        Args:
            key (str):
            level (int): 星识等级 now
            unlocks (dict[int, int]): Tier -> 星识等级 it needs

        Returns:
            int | None: The highest tier open as far as the clears go (星识等级 may still lock it), None if the page
                was never looked at, or not since 星识等级 passed what the next tier needs: the lock seen may only
                have waited for that
        """
        entry = self.tiers.get(key, {})
        tier = entry.get('open')
        if tier is None:
            return None
        above = [need for d, need in (unlocks or {}).items() if d > tier]
        if above and entry.get('open_level', 0) < min(above) <= level:
            return None
        return tier

    def clear_opens(self, key):
        """
        Returns:
            bool: If a win at the highest open tier can open the next one. Not where that one was won and the page
                still shows the next one locked: it waits for something else
        """
        entry = self.tiers.get(key, {})
        return entry.get('open', 0) > entry.get('won', 0)

    def leave_unproven(self, key, stages):
        """
        Args:
            key (str):
            stages (list[str]): Names of stages left out today as no fight has walked their way yet
        """
        row = self.unproven.get(key, {})
        known = row.get('stages', []) if row.get('day') == server_day() else []
        names = known + [name for name in stages if name not in known]
        if names != known:
            self.unproven[key] = {'day': server_day(), 'stages': names}
            self.save()

    def cleared(self, key, tier, stages):
        """
        Args:
            key (str):
            tier (int):
            stages (int): Stages of the tier in the data

        Returns:
            bool: If each of them was seen cleared, on this day or before
        """
        return self.tiers.get(key, {}).get('cleared', {}).get(str(tier)) == stages

    def mark_cleared(self, key, tier, stages):
        if not self.cleared(key, tier, stages):
            self.entry(key).setdefault('cleared', {})[str(tier)] = stages
            self.save()

    def won(self, key, tier):
        """
        A win at a difficulty forgets the losses at it and at the lower ones
        """
        entry = self.entry(key)
        for lost in [t for t in entry['lost'] if int(t) <= tier]:
            logger.info(f'Tier memory: {key} {tier} won, the losses at {lost} are forgotten')
            del entry['lost'][lost]
        if tier >= entry.get('reached', {'tier': tier + 1})['tier']:
            del entry['reached']
        entry['won'] = max(entry['won'], tier)
        if 'open' in entry:
            entry['open'] = max(entry['open'], tier + 1)
        self.save()

    def result(self, key, tier, main):
        """
        Remember how the last combat() ended and count it for fights_left(). Every loop that fights calls it once
        after each combat(). Without a fight (the stamina was short) there is nothing to remember.

        Args:
            key (str):
            tier (int): Difficulty fought, 1 is I
            main (Combat):
        """
        if main.combat_result is None:
            return
        paid = main.combat_claimed > 0
        if paid or main.combat_result == 'won' and not main.combat_defeated:
            self.won(key, tier)
        elif main.combat_result == 'won':
            self.mark(key, tier)
        if main.combat_defeated:
            self.lost(key, tier, 'lost' if main.combat_result == 'lost' else 'stalled')

        group = key.split(':')[0]
        run = self.run.setdefault(group, [0, 0])
        row = self.fights.get(group)
        if row is None or row['day'] != server_day():
            row = self.fights[group] = {'day': server_day(), 'calls': 0, 'unpaid': 0}
        run[0] += 1
        row['calls'] += 1
        if not paid:
            run[1] += 1
            row['unpaid'] += 1
            if main.combat_defeated and (run[1] >= UNPAID_RUN or row['unpaid'] >= UNPAID_DAY):
                strength, by = team_strength(self.config)
                self.entry(key)['reached'] = {
                    'tier': tier, 'losses': 1, 'lost_day': server_day(), 'strength': strength, 'by': by}
                logger.info(f'Tier memory: {key} goes on from {tier} the next day')
        self.save()

    """
    How many fights
    """

    def fights_left(self, group):
        """
        Returns:
            bool: False once a run of the task or the game day had as many fights as no rule asks for: the task stops
                until the server update
        """
        calls, unpaid = self.run.get(group, (0, 0))
        row = self.fights.get(group)
        if row is None or row['day'] != server_day():
            row = {'calls': 0, 'unpaid': 0}
        if calls < FIGHTS_RUN and row['calls'] < FIGHTS_DAY and unpaid < UNPAID_RUN and row['unpaid'] < UNPAID_DAY:
            return True
        logger.error(f'{group}: {calls} fights in this run and {row["calls"]} today, {unpaid} and {row["unpaid"]} '
                     f'without a claim, no more until tomorrow')
        return False
