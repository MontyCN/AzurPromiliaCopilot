"""
What a game day brought, for the daily report: 04:00 to 04:00 server time, as the counters of the dashboard.

After every task the scheduler calls DayHistory.task_done(). It reads the values the tasks keep anyway (no OCR of its
own), so a day has the points, the runs, what was earned and spent, and which tasks failed why.

- config/<config>.today.json: the day that runs;
- config/<config>.history.jsonl: one line per finished day, only ever appended to. A day is closed by the first task
  after the reset, or by the next start of APC.
"""
import json
import os
import sys
from datetime import datetime, timedelta

from alasio.logger import logger

from module.base.server_day import RESET_HOUR, SERVER_TZ, server_day
from module.config.config_file import ConfigFile
from module.explain import explain

RESET = '04:00'
# name of the counter -> (task, group). They start again at their ServerUpdate, or never
COUNTERS = {
    'dungeon': ('Dungeon', 'DungeonRunsToday'),
    'crisis': ('Crisis', 'CrisisRunsToday'),
    'boss': ('WorldFight', 'WorldFightToday'),
    'potion': ('Dungeon', 'PotionUsedToday'),
    'order': ('Dashboard', 'HomeOrderWeek'),
    'forge': ('Dashboard', 'HomeForgedWeek'),
    'kibo': ('Dashboard', 'KiboCaughtToday'),
    'shiny_seen': ('Dashboard', 'KiboShinySeen'),
    'shiny_caught': ('Dashboard', 'KiboShinyCaught'),
    'duel': ('Dashboard', 'KiboDuelToday'),
    'egg': ('Dashboard', 'KiboEggWeek'),
    'ticket': ('Shop', 'ShopTickets'),
    'particle': ('ParticleFarm', 'ParticleFarmToday'),
}
# What the account owns: the day keeps the first and the last value. 0 is an unread one
AMOUNTS = {
    'uni': ('Dashboard', 'Uni'),
    'coin': ('Dashboard', 'HomeCoin'),
    'crystal': ('Dashboard', 'Crystal'),
}
# Where things stand: the day keeps the last value
LEVELS = {
    'daily': ('Dashboard', 'DailyActivity'),
    'weekly': ('Dashboard', 'WeeklyActivity'),
    'battle_pass': ('Dashboard', 'BattlePassLevel'),
    'stamina': ('Dashboard', 'Stamina'),
    'remnant': ('Dashboard', 'WeeklyRemnant'),
    'box': ('Dashboard', 'KiboBoxFill'),
}


def day_start(day):
    """
    Returns:
        datetime: Aware, the reset that began a game day
    """
    return datetime.strptime(day, '%Y-%m-%d').replace(hour=RESET_HOUR, tzinfo=SERVER_TZ)


def week_start(day):
    start = day_start(day)
    return start - timedelta(days=start.weekday())


def _time(text):
    return datetime.fromisoformat(text)


class DayHistory:
    def __init__(self, config, folder=None):
        """
        Args:
            config (Config):
            folder (str): Where the configs are, default <project root>/config
        """
        self.config = config
        self.file = ConfigFile(config, 'today', folder=folder)
        self.log_file = f'{self.file.file[:-len(".today.json")]}.history.jsonl'

    def _new(self, day, last=None):
        return {'day': day, 'tasks': {}, 'gain': {}, 'amount': {}, 'level': {}, 'quests': {}, 'told': [],
                'last': last or {}}

    def today(self, now=None):
        """
        Returns:
            dict: The row of the running game day, a new one if it has none. A row of an earlier day is closed
        """
        day = server_day(now)
        row = self.file.load() if self.file.exists() else {}
        if not isinstance(row.get('day'), str):
            return self._new(day)
        if row['day'] != day:
            if row['day'] < day:
                self._close(row)
            row = self._new(day, last=row.get('last'))
            self.file.save(row)
        return {**self._new(day), **row}

    def _close(self, row):
        row = {k: v for k, v in row.items() if k not in ('last', 'told', 'version')}
        os.makedirs(os.path.dirname(self.log_file) or '.', exist_ok=True)
        with open(self.log_file, 'a', encoding='utf-8') as f:
            f.write(json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n')

    def days(self, count=7):
        """
        Returns:
            list[dict]: The last finished days, oldest first. A broken line is skipped
        """
        rows = []
        try:
            with open(self.log_file, encoding='utf-8') as f:
                lines = f.readlines()
        except FileNotFoundError:
            return []
        for line in lines[-count:]:
            try:
                rows.append(json.loads(line))
            except ValueError:
                logger.warning(f'Broken line in {os.path.basename(self.log_file)}')
        return rows

    def task_done(self, task, success, error=None, seconds=0., now=None):
        """
        Count a run and read the counters.

        Args:
            task (str):
            success (bool):
            error (BaseException | None): Why it failed
            seconds (float): How long it ran

        Returns:
            dict: The row of today
        """
        row = self.today(now)
        entry = row['tasks'].setdefault(task, {'runs': 0, 'failed': 0, 'seconds': 0, 'error': ''})
        entry['runs'] += 1
        entry['seconds'] += round(seconds)
        if success:
            entry['error'] = ''
        else:
            entry['failed'] += 1
            entry['error'] = explain(error).key
        self._read_counters(row)
        if task == 'DailyQuest' and success:
            self._read_quests(row)
        self.file.save(row)
        return row

    def tell(self, key, send, now=None):
        """
        Send a message at most once a game day.

        Args:
            key (str): What it is about
            send (callable): Returns if it was sent, it is tried again after the next task if not

        Returns:
            bool: If sent now
        """
        row = self.today(now)
        if key in row['told'] or not send():
            return False
        row['told'].append(key)
        self.file.save(row)
        return True

    def _get(self, task, group):
        """
        Returns:
            tuple[int, datetime, str]: Value, when it was read, when it starts again ('' for never)
        """
        value, time, update = (self.config.cross_get(task, group, arg) for arg in ('Value', 'Time', 'ServerUpdate'))
        return value, time, update or ''

    def _read_counters(self, row):
        start, week, last = day_start(row['day']), week_start(row['day']), row['last']
        for name, key in {**COUNTERS, **AMOUNTS, **LEVELS}.items():
            value, time, update = self._get(*key)
            if value is None or time is None:
                continue
            before = last.get(name)
            if name in LEVELS:
                if time >= (week if update.startswith('weekday') else start):
                    total = self.config.cross_get(*key, 'Total')
                    row['level'][name] = [value, total] if total else [value]
                continue
            if name in AMOUNTS and not value:
                continue
            last[name] = [value, time.isoformat()]
            if time < start:
                continue
            if name in AMOUNTS:
                if name not in row['amount']:
                    # What was there at the reset, if it was read the day before
                    fresh = before is not None and _time(before[1]) >= start - timedelta(days=1)
                    row['amount'][name] = [before[0] if fresh else value, value]
                row['amount'][name][1] = value
                continue
            base = self._counter_base(before, start, week, update)
            gain = value if base is not None and value < base else value - (value if base is None else base)
            if gain:
                row['gain'][name] = row['gain'].get(name, 0) + gain

    @staticmethod
    def _counter_base(before, start, week, update):
        """
        Returns:
            int | None: What a counter stood at when this day last looked at it, None if it was never seen: how much of
                it is of today is unknown then
        """
        begin = {'': None, RESET: start}.get(update, week)
        if before is None:
            return 0 if update == RESET else None
        return before[0] if begin is None or _time(before[1]) >= begin else 0

    @staticmethod
    def _read_quests(row):
        module = sys.modules.get('tasks.daily.daily_quest')
        quests = module.DailyQuest.quests if module is not None else {}
        for tab, rows in quests.items():
            row['quests'][tab] = [
                [r.quest.cn if r.quest is not None else r.title, r.current, r.total]
                for r in rows if r.state in ('goto', 'in_progress')]
