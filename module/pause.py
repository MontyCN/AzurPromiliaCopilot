"""
Tasks that keep failing are paused, not the scheduler stopped.

Upstream ends the scheduler when one task failed three times in a row (game day 12-20: 日渡尘影 stuck three times, the
daily claims behind it never ran). Here the task that fails rests and the others go on:

- 1st failure: the task is retried at once, after the restart of the game;
- 2nd failure in a row: paused for 30 min, then for 2 h, then until the daily reset at 04:00, each time it fails again;
- a task that spends currency rests until the reset from its first failure. Only when the game went away under it
  (connection, maintenance, a picture that stays black) it is run once more: the shop shows what is
  bought already, see ShopReceipt.
- a guide of the game that waits for the player is still there at the second try: paused from the first failure.

The pause is the `Scheduler.NextRun` of the task, `Scheduler.Enable` is never touched. What was paused, why and until
when is in config/<config name>.pause.json, read by the GUI and the notifications:

    for entry in PauseRecord('apc').active():
        entry.task, entry.reason, entry.error, entry.until

A pause ends with a success of the task, when the player runs it earlier than `until`, or with another version of APC.
"""
import os
from datetime import datetime, timedelta

from alasio.base.timer import getnow
from alasio.ext import env
from alasio.logger import logger

from module.config.config_file import ConfigFile
from module.exception import (
    BrowserInUseError, EmulatorNotRunningError, GameBugError, GameMaintenanceError, GameNotRunningError,
    GamePageUnknownError, GameStuckError, GameTooManyClickError, GameUpdateError, GuideWaitsError, OtherDeviceError)

# Failures in a row that are retried at once
RETRY = 1
# Minutes of the 1st and 2nd pause, later ones last until the reset
PAUSE_MINUTES = (30, 120)
RESET = '04:00'
# Tasks that buy: a run that broke off is not repeated blindly, they rest until the reset
SPENDING_TASKS = frozenset({'Shop', 'SpecialExchange', 'WorldShop', 'Affinity'})
# Cuts of a spending task that are retried at once
RETRY_CUT = 1
# This close to the weekly reset one more try after the first pause: the goods of the week are lost otherwise
WEEKLY_RESET = 'weekday1-04:00'
WEEKLY_CLOSE_HOURS = 6
# Tasks that bring the game back. Nothing runs without them: they are waited for, see Scheduler._restart_wait()
RESTART_TASKS = frozenset({'RestartGame', 'RestartDevice'})
# Minutes to wait after the 1st, 2nd... failure of a restart in a row, the last one repeats
RESTART_MINUTES = (0, 1, 5, 10, 20, 30)
# Outages that end by themselves or by the player: waited for without a limit, stopping would not help.
# The maintenance of 12-17 took 5 h. To look if another APC still uses the cloud browser launches nothing. An update of
# the client is there after a restart, unless the player has to install a new version. The player on another device has
# the minutes of ErrorHandling.OtherDeviceMinutes. A guide over the main screen takes the player a minute: the game is
# looked at after these minutes and only restarted if the guide is gone, see Scheduler._guide_wait_over()
WAIT_MINUTES = {
    'maintenance': (5, 10, 20, 30), 'browser_in_use': (1, 2, 5), 'game_update': (0, 5, 10, 30), 'other_device': (30,),
    'guide_waits': (10, 30, 60)}
# Hours of other failed restarts in a row that end the scheduler
RESTART_GIVE_UP = 12
# Restarts in a row that end at a guide of the game, the next one ends the scheduler
GUIDE_RESTARTS = 3
# A failed restart this long after the last wait is a new outage
OUTAGE_GAP_MINUTES = 60
# The scheduler stops when nothing works any more: this many failed runs in a row, of this many tasks
STOP_FAILURES = 5
STOP_TASKS = 3

# Stable keys of PauseEntry.reason; readers fall back to a general text for a key they do not know
REASONS = (
    (GameMaintenanceError, 'maintenance'),
    (BrowserInUseError, 'browser_in_use'),
    (GameUpdateError, 'game_update'),
    (OtherDeviceError, 'other_device'),
    (GameNotRunningError, 'game_not_running'),
    (EmulatorNotRunningError, 'device_not_running'),
    (GameTooManyClickError, 'too_many_click'),
    (GuideWaitsError, 'guide_waits'),
    (GameStuckError, 'stuck'),
    (GameBugError, 'game_bug'),
    (GamePageUnknownError, 'page_unknown'),
)


def reason_of(error):
    """
    Args:
        error (BaseException):

    Returns:
        str:
    """
    for cls, reason in REASONS:
        if isinstance(error, cls):
            return reason
    return 'exception'


def apc_version():
    """
    Returns:
        str: '' if unknown
    """
    try:
        with open(os.path.join(str(env.PROJECT_ROOT), 'deploy', 'VERSION'), encoding='utf-8') as f:
            return f.read().strip()
    except OSError:
        return ''


class PauseEntry:
    """
    Attributes:
        task (str):
        reason (str): Key of REASONS or 'exception'
        error (str): Class name of the exception
        detail (str): Its text
        since (datetime): Start of this pause, None if the task is only counted
        until (datetime): End of this pause, None if the task is only counted
        failures (int): Failed runs in a row
        pauses (int): Pauses in a row
        cuts (int): Failures in a row because the game went away, of a spending task
        version (str): Version of APC that failed
        last (datetime): The last failure, of a restart task
        tries (dict[str, int]): Failures of this outage by reason, of a restart task
        lost (float): Minutes of this outage that ended in a reason that is not waited for without a limit
    """
    TIMES = ('since', 'until', 'last')
    FIELDS = ('task', 'reason', 'error', 'detail', 'since', 'until', 'failures', 'pauses', 'cuts', 'version', 'last',
              'tries', 'lost')

    def __init__(self, task, reason='', error='', detail='', since=None, until=None, failures=0, pauses=0,
                 cuts=0, version='', last=None, tries=None, lost=0.):
        self.task = task
        self.reason = reason
        self.error = error
        self.detail = detail
        self.since = since
        self.until = until
        self.failures = failures
        self.pauses = pauses
        self.cuts = cuts
        self.version = version
        self.last = last
        self.tries = tries or {}
        self.lost = lost

    def __str__(self):
        until = self.until.astimezone().strftime('%m-%d %H:%M') if self.until else None
        return f'{self.task} ({self.reason}, {self.failures} failures, until {until})'

    __repr__ = __str__

    def is_active(self, now=None):
        """
        Returns:
            bool: If the task rests now
        """
        return self.until is not None and self.until > (now or getnow())

    def to_dict(self):
        data = {field: getattr(self, field) for field in self.FIELDS}
        for field in self.TIMES:
            data[field] = data[field].isoformat() if data[field] else None
        return data

    @classmethod
    def from_dict(cls, data):
        """
        Raises:
            KeyError, TypeError, ValueError: If the data is broken
        """
        data = {field: data[field] for field in cls.FIELDS if field in data}
        for field in cls.TIMES:
            data[field] = datetime.fromisoformat(data[field]) if data.get(field) else None
        return cls(**data)


class PauseRecord:
    def __init__(self, config, folder=None):
        """
        Args:
            config (Config | str): The config, or its name
            folder (str): Where the configs are, default <project root>/config
        """
        self.file = ConfigFile(config, 'pause', folder=folder)

    def load(self):
        """
        Returns:
            dict[str, PauseEntry]: By task
        """
        if not self.file.exists():
            return {}
        entries = {}
        for data in self.file.load().get('tasks', []):
            try:
                entry = PauseEntry.from_dict(data)
            except (AttributeError, KeyError, TypeError, ValueError) as e:
                logger.warning(f'{self.file}: broken entry {data}: {e}')
                continue
            entries[entry.task] = entry
        return entries

    def save(self, entries):
        self.file.save({'tasks': [entry.to_dict() for entry in entries.values()]})

    def active(self, now=None):
        """
        Returns:
            list[PauseEntry]: Tasks that rest now, the one that comes back first at the head
        """
        return sorted((e for e in self.load().values() if e.is_active(now)), key=lambda e: e.until)

    def get(self, task):
        """
        Returns:
            PauseEntry | None:
        """
        return self.load().get(task)

    def put(self, entry):
        """
        Args:
            entry (PauseEntry): Saved instead of the one of its task
        """
        self.save({**self.load(), entry.task: entry})

    def clear(self, task):
        """
        Returns:
            PauseEntry | None: The entry that was removed
        """
        entries = self.load()
        entry = entries.pop(task, None)
        if entry is not None:
            self.save(entries)
        return entry

    def fail(self, task, error, reset, weekly_reset=None, now=None):
        """
        Count a failed run.

        Args:
            task (str):
            error (BaseException):
            reset (datetime): The next daily reset
            weekly_reset (datetime): The next weekly reset
            now (datetime):

        Returns:
            PauseEntry: `until` is set if the task has to rest, None if it is to be retried at once
        """
        now = now or getnow()
        entries = self.load()
        entry = entries.setdefault(task, PauseEntry(task))
        entry.reason = reason_of(error)
        entry.error = error.__class__.__name__
        entry.detail = (str(error).splitlines() or [''])[0][:200]
        entry.failures += 1
        entry.version = apc_version()
        entry.since = entry.until = None
        if task in SPENDING_TASKS:
            if isinstance(error, (GameNotRunningError, EmulatorNotRunningError)):
                entry.cuts += 1
            else:
                # Its own failure: no more tries today
                entry.cuts = RETRY_CUT + 2
            close = weekly_reset is not None and weekly_reset - now < timedelta(hours=WEEKLY_CLOSE_HOURS)
            if entry.cuts > RETRY_CUT:
                entry.since, entry.until = now, reset
                if entry.cuts == RETRY_CUT + 1 and close:
                    entry.until = min(reset, now + timedelta(minutes=PAUSE_MINUTES[0]))
        elif entry.failures > RETRY or entry.reason == 'guide_waits':
            entry.since, entry.until = now, reset
            if entry.pauses < len(PAUSE_MINUTES):
                entry.until = min(reset, now + timedelta(minutes=PAUSE_MINUTES[entry.pauses]))
        if entry.until is not None:
            entry.pauses += 1
        self.save(entries)
        return entry

    def fail_restart(self, task, error, seconds=0., now=None, minutes=None):
        """
        Count a failed restart of the game or the device. One entry is one outage: each reason has its own steps in it,
        so a reason that comes and goes does not start them anew.

        Args:
            task (str): One of RESTART_TASKS
            error (BaseException):
            seconds (float): How long the start took, a queue may take hours
            now (datetime):
            minutes (int): To wait, instead of the steps of the reason

        Returns:
            tuple[PauseEntry, bool]: The entry, `until` is when to try again; and if it is time to give up
        """
        now = now or getnow()
        entries = self.load()
        entry = entries.get(task)
        reason = reason_of(error)
        gap = timedelta(minutes=OUTAGE_GAP_MINUTES, seconds=seconds)
        if entry is None or entry.since is None or entry.until is None or now - entry.until > gap:
            # The player stopped APC meanwhile, or it is the first failure
            entry = entries[task] = PauseEntry(task, since=now)
        elif entry.last is not None:
            if entry.reason not in WAIT_MINUTES:
                entry.lost += (now - entry.last).total_seconds() / 60
            elif reason not in WAIT_MINUTES:
                # The wait itself was no loss
                entry.lost += max(0., (now - entry.until).total_seconds() / 60)
        entry.last = now
        entry.reason = reason
        entry.error = error.__class__.__name__
        entry.detail = (str(error).splitlines() or [''])[0][:200]
        entry.failures += 1
        entry.tries[reason] = entry.tries.get(reason, 0) + 1
        entry.version = apc_version()
        steps = WAIT_MINUTES.get(reason, RESTART_MINUTES) if minutes is None else (minutes,)
        entry.until = now + timedelta(minutes=steps[min(entry.tries[reason], len(steps)) - 1])
        give_up = reason not in WAIT_MINUTES and entry.lost > RESTART_GIVE_UP * 60 \
            or reason == 'guide_waits' and entry.tries[reason] > GUIDE_RESTARTS
        self.save(entries)
        return entry, give_up

    def end_wait(self, task, reason, now=None):
        """
        The player started APC again before the wait was over, or after a stop: the restart needs no other wait

        Args:
            task (str): One of RESTART_TASKS
            reason (str): What was waited for
            now (datetime):
        """
        now = now or getnow()
        entries = self.load()
        entry = entries.setdefault(task, PauseEntry(task))
        entry.reason = reason
        entry.since = entry.since or now
        entry.until = now
        self.save(entries)


class FailureStreak:
    """
    Failed runs in a row over all tasks, in memory: when nothing works the fault is not in a task
    """

    def __init__(self):
        self.tasks = []

    def add(self, task):
        """
        Returns:
            bool: If the scheduler has to stop
        """
        self.tasks.append(task)
        return len(self.tasks) >= STOP_FAILURES and len(set(self.tasks)) >= STOP_TASKS

    def clear(self):
        self.tasks = []
