"""
Bookkeeping of route targets: when each was taken or failed, so a rerun skips what has not respawned.

The record is a small JSON file under config/, one per Alasio config (config/<config name>.route.json), next
to the config database.

It also learns which targets cannot be reached: one that fails on UNREACHABLE_DAYS different days (server days,
04:00 to 04:00) without being taken in between is unreachable for UNREACHABLE_SECONDS, or until the game data of
its plane changes (a node in a rock niche, a chest behind a wall); plans leave it out. Wild kibo are placed anew
every day, a spot reached without one is empty today: for them only the walks that did not get there count. A
target taken before counts more (weight()), so a time-limited run starts with the nodes known to work.

An exploration challenge lost SOLVER_TRIES times by its solver waits for another version of the solver, or a higher
星识等级 where it is a fight (tasks/explore/solver_versions.py): waits_for_solver().

    record = RouteRecord.for_config(self.config.config_name)
    targets = record.filter(select_targets(100000, items=[copper]))
    ...
    record.done(target)        # or record.failed(target)
    record.save()

Respawn rules are the spawnerReborn of the game (tasks/map/route/target.py RouteTarget.reborn):
'2' daily at 04:00 server time (UTC+8), '5|1|4' at the daily reset after it was taken, '1|<s>' <s> seconds after
it was taken, '6|<s>' monsters <s> seconds after the fight. Without a rule an object does not come back (chests,
puzzles, 星律), except wild kibo, which the game refreshes at 04:00 (pet.petDailyRefreshProb).
"""
import time
from datetime import datetime, timedelta

from alasio.logger import logger

from module.base.server_day import RESET_HOUR, SERVER_TZ
from module.config.config_file import ConfigFile
from tasks.explore.solver_versions import FIGHT_TYPES, solver_version

# Server cycle of the 1501/1502 wild nests. 12/17 before 04:00 was the 12/16 game day. Seen on CN only, JP is assumed
# to have the same phase: if not, its nests are visited up to two days after their refill.
WILD_EGG_CYCLE = 'wild_egg_cycle'
WILD_EGG_RESET = datetime(2026, 12, 16, RESET_HOUR, tzinfo=SERVER_TZ).timestamp()
WILD_EGG_CYCLE_SECONDS = 3 * 86400
# Days of a daily chest spot that are kept
SPOT_DAYS = 30
# A failed target is tried again after this many seconds; after MAX_FAILS failures in a row it waits until it
# would have respawned
FAILED_RETRY = 1800
# After MAX_FAILS in a row, for a target that does not respawn: the next day brings another look
FAILED_RETRY_LONG = 86400
# A skipped target (e.g. map puzzle needing a different element Kibo) rests this long before retry so
# marathon runs do not loop on it endlessly, without counting toward unreachable days
SKIPPED_RETRY = 3600
MAX_FAILS = 3
# Tries of one solver version at a challenge before the spot waits for another one
SOLVER_TRIES = 3
# Failed on this many server days without being taken in between: unreachable for UNREACHABLE_SECONDS
UNREACHABLE_DAYS = 2
UNREACHABLE_SECONDS = 14 * 86400
NEVER = float('inf')
# Categories that come back at the daily reset although their spawner has no rule, placed anew at random (wild kibo,
# pet.petDailyRefreshProb): one reached and not there is gone for today, that day does not make it unreachable
DAILY_WITHOUT_RULE = ('kibo',)
# Nodes with a 采集 row
GATHER_KINDS = ('flower', 'crop', 'herb', 'fruit', 'ore', 'tree', 'fibre', 'stone')
# A node with nothing there on this many days since it was last taken rests for EMPTY_SECONDS
EMPTY_DAYS = 3
EMPTY_SECONDS = 3 * 86400


def next_daily_reset(after):
    """
    Args:
        after (float): Unix time

    Returns:
        float: Unix time of the first daily reset (04:00 UTC+8) after `after`
    """
    moment = datetime.fromtimestamp(after, SERVER_TZ)
    reset = moment.replace(hour=RESET_HOUR, minute=0, second=0, microsecond=0)
    if reset <= moment:
        reset += timedelta(days=1)
    return reset.timestamp()


def server_day(moment):
    """
    Returns:
        int: Day number of the server, from one daily reset (04:00 UTC+8) to the next
    """
    return int((moment + (8 - RESET_HOUR) * 3600) // 86400)


def plane_data(plane):
    """Data version of the objects of a plane, '' if unknown"""
    from tasks.map.route.objects import load_objects
    try:
        return load_objects(plane).data
    except FileNotFoundError:
        return ''


def respawn_time(rule, taken, kind=''):
    """
    Args:
        rule (str): spawnerReborn, e.g. '2', '1|86400', '6|600', ''
        taken (float): Unix time the target was taken
        kind (str): Category of the target

    Returns:
        float: Unix time the target is back, NEVER if it does not come back
    """
    if kind == 'kibo_egg' and rule == WILD_EGG_CYCLE:
        cycle = (taken - WILD_EGG_RESET) // WILD_EGG_CYCLE_SECONDS + 1
        return WILD_EGG_RESET + cycle * WILD_EGG_CYCLE_SECONDS
    parts = [p for p in str(rule or '').split('|') if p]
    if not parts:
        return next_daily_reset(taken) if kind in DAILY_WITHOUT_RULE else NEVER
    if parts[0] in ('2', '5'):
        return next_daily_reset(taken)
    if parts[0] in ('1', '6') and len(parts) > 1 and parts[1].isdigit():
        return taken + int(parts[1])
    # Unknown rule: assume the daily reset rather than never visiting the target again
    return next_daily_reset(taken)


class RouteRecord:
    def __init__(self, file):
        """
        Args:
            file (ConfigFile): config/<config name>.route.json
        """
        self.file = file
        # target key -> {'status': 'done' | 'failed' | 'unreachable', 'time': unix time, 'until': unix time or None,
        # 'stars': stars of a scored challenge won below 3 (done),
        # 'fails': failures in a row, 'taken': times taken, 'days': server days it failed on since it was last taken,
        # 'data': objects.json data version an unreachable one was marked with,
        # 'empty': server days a node had nothing there since it was last taken,
        # 'seen': days a daily chest spot was looked at, 1 filled or 0 empty,
        # 'tries', 'solver', 'level': tries of a challenge its solver lost, with which version and 星识等级}
        self.entries = file.load().get('targets', {})
        # 星识等级 of the account, 0 if not known
        self.player_level = 0

    @classmethod
    def for_config(cls, config):
        """
        Args:
            config (Config | str): The config or its name
        """
        return cls(ConfigFile(config, 'route'))

    def __len__(self):
        return len(self.entries)

    def done(self, target, now=None, stars=None):
        """
        The target was taken: gathered, opened, defeated

        Args:
            stars: Stars of a scored challenge won below 3, kept so the 3 star phase comes back to it
        """
        now = time.time() if now is None else now
        until = respawn_time(target.reborn, now, target.kind)
        taken = self.entries.get(target.key, {}).get('taken', 0) + 1
        seen = self._spot_days(target, now, 1)
        self.entries[target.key] = {'status': 'done', 'time': int(now), 'until': None if until == NEVER else int(until),
                                    'fails': 0, 'taken': taken, **seen}
        if stars is not None:
            self.entries[target.key]['stars'] = int(stars)

    def _spot_days(self, target, now=0., found=None):
        """
        Which days a daily chest spot was filled: the server fills some spots of a group a day, a rotation would only
        show over days.

        Args:
            found (int | None): 1 opened, 0 looked at and empty, None to keep what is known

        Returns:
            dict: 'seen' of the entry, server day -> 1 or 0, the last SPOT_DAYS of them; {} for any other target
        """
        if target.kind != 'chest' or target.reborn != '2':
            return {}
        seen = dict(self.entries.get(target.key, {}).get('seen', {}))
        if found is not None:
            seen[str(server_day(now))] = found
        return {'seen': dict(sorted(seen.items())[-SPOT_DAYS:])} if seen else {}

    def below_three_stars(self, target):
        """
        Returns:
            bool: True for a challenge recorded done with fewer than 3 stars. A done entry without stars was
                written when DONE still required the gold chest (3 stars)
        """
        entry = self.entries.get(target.key, {})
        return entry.get('status') == 'done' and entry.get('stars', 3) < 3

    def failed(self, target, now=None, reached=False, tried=False):
        """
        The target could not be reached, or was not there or could not be used on arrival (reached=True)

        Args:
            tried (bool): The solver of a challenge played it and lost, not only a visit that ended before
        """
        now = time.time() if now is None else now
        entry = self.entries.get(target.key, {})
        fails = entry.get('fails', 0) + 1
        days = set(entry.get('days', []))
        daily_chest = target.kind == 'chest' and target.reborn == '2'
        if reached and (target.kind == 'minigame' or daily_chest):
            # Reaching the board disproves a blocked approach. A failed puzzle still gets the
            # ordinary retry delay below, but cannot make the location unreachable for 14 days.
            days.clear()
        elif not (reached and target.kind in DAILY_WITHOUT_RULE):
            days.add(server_day(now))
        days = sorted(days)
        out = {'status': 'failed', 'time': int(now), 'fails': fails}
        if target.kind == 'minigame':
            if 'rewards' in entry:
                out['rewards'] = entry['rewards']
            out.update(self._solver_tries(target, entry, tried))
        if days:
            out['days'] = days
        if entry.get('taken'):
            out['taken'] = entry['taken']
        if len(days) >= UNREACHABLE_DAYS:
            # Failed on separate days, nothing taken in between: it cannot be reached
            out.update(status='unreachable', until=int(now + UNREACHABLE_SECONDS), data=plane_data(target.plane))
            logger.warning(f'Route target {target.key} ({target.kind}) failed on {len(days)} days, '
                           f'unreachable for {UNREACHABLE_SECONDS // 86400} days or until the game data changes')
        elif fails >= MAX_FAILS:
            until = respawn_time(target.reborn, now, target.kind)
            out['until'] = int(now + FAILED_RETRY_LONG if until == NEVER else until)
        else:
            # 30 min, then an hour: a stop that keeps failing costs minutes of every pass
            out['until'] = int(now + FAILED_RETRY * 2 ** (fails - 1))
        out.update(self._spot_days(target))
        if daily_chest and out['status'] != 'unreachable':
            out['until'] = min(out['until'], int(next_daily_reset(now)))
        self.entries[target.key] = out

    def _solver_tries(self, target, entry, tried):
        """
        Returns:
            dict: 'tries', 'solver' and 'level' of the entry of a challenge after another failure
        """
        version = solver_version(target.spawner)
        same = entry.get('solver') == version and not self._stronger(target, entry)
        out = {'tries': (entry.get('tries', 0) if same else 0) + bool(tried), 'solver': version}
        level = self.player_level or entry.get('level', 0)
        if target.spawner in FIGHT_TYPES and level:
            out['level'] = level
        return out

    def _stronger(self, target, entry):
        """If a challenge with a fight was lost at a lower 星识等级"""
        return target.spawner in FIGHT_TYPES and 0 < entry.get('level', 0) < self.player_level

    def waits_for_solver(self, target):
        """
        Returns:
            bool: If the solver of a challenge lost it SOLVER_TRIES times and nothing changed since
        """
        entry = self.entries.get(target.key, {})
        return (target.kind == 'minigame' and entry.get('status') != 'done'
                and entry.get('tries', 0) >= SOLVER_TRIES and entry.get('solver') == solver_version(target.spawner)
                and not self._stronger(target, entry))

    def skipped(self, target, now=None, cooldown=None, seen=True):
        """
        The target was reached and intentionally skipped (e.g. a map puzzle requiring a different Kibo element,
        or a periodic wild Kibo egg nest that is empty today).
        Rests for `cooldown` seconds (default `SKIPPED_RETRY`, or until `04:00` server reset for empty respawning
        wild egg nests) without incrementing failure days or marking permanently unreachable.

        Args:
            cooldown (float): Seconds to rest; a node with one is not known to be empty, today does not count
            seen (bool): False if nobody looked at a daily chest spot, its group was finished
        """
        now = time.time() if now is None else now
        empty = set(self.entries.get(target.key, {}).get('empty', []))
        if cooldown is None:
            if getattr(target, 'kind', '') == 'chest' and getattr(target, 'reborn', '') == '2':
                # Empty daily spawn location. Revisit at reset, never count it as opened.
                until = int(next_daily_reset(now))
            elif target.kind == 'kibo_egg' and target.reborn == WILD_EGG_CYCLE:
                until = int(respawn_time(target.reborn, now, target.kind))
            elif getattr(target, 'kind', '') == 'kibo_egg' and getattr(target, 'reborn', ''):
                until = max(int(now + SKIPPED_RETRY), int(next_daily_reset(now)))
            elif target.kind in GATHER_KINDS and target.reborn:
                # A node somebody took, it is back when it would be after that
                until = max(int(now + SKIPPED_RETRY), int(respawn_time(target.reborn, now, target.kind)))
                empty.add(server_day(now))
                if len(empty) >= EMPTY_DAYS:
                    until = max(until, int(now + EMPTY_SECONDS))
            else:
                until = int(now + SKIPPED_RETRY)
        else:
            until = int(now + cooldown)
            empty.discard(server_day(now))
        entry = self.entries.get(target.key, {})
        out = {'status': 'skipped', 'time': int(now), 'until': until}
        if getattr(target, 'kind', '') == 'minigame':
            out.update({k: entry[k] for k in ('rewards', 'tries', 'solver', 'level') if k in entry})
        if entry.get('days'):
            out['days'] = list(entry['days'])
        if entry.get('taken'):
            out['taken'] = entry['taken']
        if empty:
            out['empty'] = sorted(empty)[-EMPTY_DAYS:]
        out.update(self._spot_days(target, now, 0 if seen else None))
        self.entries[target.key] = out

    def available(self, target, now=None):
        """
        Returns:
            bool: True if the target is not in the record or has respawned; an unreachable one again once the game
                data of its plane or the solver of the challenge changed; a challenge its solver keeps losing only
                once that changed
        """
        entry = self.entries.get(target.key)
        if entry is None:
            return True
        if self.waits_for_solver(target):
            return False
        if entry.get('status') == 'unreachable':
            if entry.get('data', '') != plane_data(target.plane):
                return True
            if target.kind == 'minigame' and entry.get('solver') != solver_version(target.spawner):
                return True
        until = entry.get('until')
        if target.kind == 'kibo_egg' and target.reborn == WILD_EGG_CYCLE and entry.get('status') in ('done', 'skipped'):
            recorded_at = entry.get('time')
            if isinstance(recorded_at, (int, float)) and recorded_at > 0:
                until = respawn_time(target.reborn, recorded_at, target.kind)
        if until is None:
            return False
        return (time.time() if now is None else now) >= until

    def filter(self, targets, now=None):
        """Targets that are available now"""
        now = time.time() if now is None else now
        return [t for t in targets if self.available(t, now)]

    def weight(self, target):
        """
        How much a target is worth planning for: 1.5 taken before, 1 unknown, 0.6 failed on a day since it was last
        taken (and not unreachable yet)
        """
        entry = self.entries.get(target.key, {})
        if entry.get('days'):
            return 0.6
        if entry.get('taken'):
            return 1.5
        return 1.

    def summary(self, targets, now=None):
        """
        Returns:
            dict: Counts of the targets: available, waiting (taken or failed, not back yet), unreachable, known
                (taken at least once before)
        """
        now = time.time() if now is None else now
        out = {'available': 0, 'waiting': 0, 'unreachable': 0, 'known': 0}
        for target in targets:
            entry = self.entries.get(target.key, {})
            if self.available(target, now):
                out['available'] += 1
            elif entry.get('status') == 'unreachable':
                out['unreachable'] += 1
            else:
                out['waiting'] += 1
            if entry.get('taken'):
                out['known'] += 1
        return out

    def prune(self, now=None):
        """
        Drop the entries of an older record that only said a target was taken; a target taken by this version keeps
        its entry when it is back (available again), its count makes weight()
        """
        now = time.time() if now is None else now
        for key in list(self.entries):
            entry = self.entries[key]
            if entry['status'] == 'done' and entry.get('until') is not None and now >= entry['until'] \
                    and not entry.get('taken'):
                del self.entries[key]

    def save(self, now=None):
        self.prune(now)
        self.file.save({'targets': dict(sorted(self.entries.items()))})
