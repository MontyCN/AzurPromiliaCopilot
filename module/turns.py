"""
Turns between the open-ended tasks.

Some tasks have no end of their own for weeks: 大世界探索, 采集, 宝箱, 刷微粒, 全图逛街, 养成活动, 主线剧情, 支线,
奇波收集, farming a kibo.
In a fixed order the first of them that is due keeps all others from running (12-2026: Chest not once in the month).
Here they come after every ordinary task and share the time that is left:

- a run is a slice, it ends at the time limit of the task and then calls `turn_delay()`;
- the next slice goes to the task that had the least time today for its share, on a tie in the order of OPEN_ENDED;
- StoryQuest only runs when none of the others is due, whatever time they had;
- WorldExplore gets twice the time of another one by default (setting TaskTurns.ExploreShare).

The time each task had today is measured by the scheduler, config/<config name>.turns.json.

A stop of the scheduler waits for the running task. An open-ended one does not make the player wait for the rest of
its slice: its time limit is a `TurnLimit`, which is up as soon as a stop is requested. So the task ends where it
looks at its time anyway, between two stops of a route and never in a fight, a claim or a catch, and the scheduler
keeps it due for its next turn. The other tasks run to their end.
"""
import math
import time
from datetime import timedelta

from alasio.backend.worker.bridge import BackendBridge
from alasio.base.timer import Timer, getnow
from alasio.logger import logger

from module.config.config_file import ConfigFile

# The short ones first: what is left of them after a slice is little
OPEN_ENDED = ('Chest', 'Gather', 'WorldExplore', 'KiboRare', 'ParticleFarm', 'Stroll', 'KiboCatch', 'KiboCollect',
              'EventSim', 'SideQuest', 'StoryQuest')
# Of these, the one that waits for all others
LAST = 'StoryQuest'
RESET = '04:00'
# A running task is not interrupted by another open-ended one before this many minutes, see Config.task_switched()
SLICE_MINUTES = 30
# A slice shorter than this that wants another one at once found nothing to do
SHORT_SLICE_SECONDS = 60
SHORT_SLICE_DELAY = 5


class TurnRecord:
    """Seconds each open-ended task ran since the last reset"""

    def __init__(self, config):
        self.config = config
        self.file = ConfigFile(config, 'turns')

    def load(self):
        """
        Returns:
            dict[str, float]:
        """
        if not self.file.exists():
            return {}
        data = self.file.load()
        used = data.get('used')
        if data.get('day') != self._day() or not isinstance(used, dict):
            return {}
        return {k: float(v) for k, v in used.items() if isinstance(v, (int, float))}

    def add(self, task, seconds):
        used = self.load()
        used[task] = round(used.get(task, 0) + seconds, 1)
        self.file.save({'day': self._day(), 'used': used})

    def _day(self):
        return self.config.servertime.get_last_update(RESET).isoformat()


class Turn:
    """The open-ended task that runs now, None between two tasks"""

    def __init__(self, task):
        self.task = task
        self.start = time.perf_counter()
        # If the task was told to end because of a stop, see stop_requested()
        self.stopped = False

    def is_kept(self):
        return time.perf_counter() - self.start < SLICE_MINUTES * 60

    def stop_requested(self):
        """
        For the task, at a point where it may end. The first yes holds until the end of the turn, also if the player
        takes the stop back: the task may be on its way out already.

        Returns:
            bool: If the player asked the scheduler to stop
        """
        if not self.stopped and BackendBridge().scheduler_stopping.is_set():
            self.stopped = True
            logger.info(f'{self.task} ends here: a stop was requested. It goes on in its next turn')
        return self.stopped


def turn_stopped(config):
    """
    Args:
        config (Config):

    Returns:
        bool: If an open-ended task runs and has to end now because of a stop, False in any other task
    """
    turn = getattr(config, 'turn', None)
    return turn is not None and turn.stop_requested()


class TurnLimit(Timer):
    """
    Time limit of an open-ended task, up as well when a stop is requested. Pass the object on, a number worked out
    from it does not know of the stop.
    """

    def __init__(self, config, seconds=math.inf):
        """
        Args:
            config (Config):
            seconds (float): Default no limit, only a stop ends the task
        """
        super().__init__(seconds)
        self.config = config

    def reached(self):
        return turn_stopped(self.config) or super().reached()

    def part(self, seconds):
        """
        Returns:
            TurnLimit: Started, for a part of the task: `seconds` from now, at most what is left of this one
        """
        return TurnLimit(self.config, min(seconds, self.limit - self.current_time())).start()


def time_up(limit):
    """
    Args:
        limit (Timer | float | None): A float is a time.time()

    Returns:
        bool:
    """
    if limit is None:
        return False
    return limit.reached() if isinstance(limit, Timer) else time.time() >= limit


def open_ended_tasks(config, used):
    """
    Args:
        config (Config):
        used (dict[str, float]): TurnRecord.load()

    Returns:
        list[str]: OPEN_ENDED without a KiboCatch that is an ordinary task now: outside of its farm mode it ends with
            the target of the day, and in farm mode the first round after 04:00 has better odds for 异色
    """
    out = list(OPEN_ENDED)
    if config.cross_get('KiboCatch', 'KiboCatch', 'Mode', default='codex') != 'farm' or not used.get('KiboCatch'):
        out.remove('KiboCatch')
    return out


def sort_turns(config, tasks, turn=None):
    """
    Args:
        config (Config):
        tasks (list[TaskItem]): Tasks that are due, by priority
        turn (Turn): The open-ended task that runs now

    Returns:
        list[TaskItem]: The ordinary tasks as they were, then the open-ended ones by turn
    """
    if not any(t.TaskName in OPEN_ENDED for t in tasks):
        return tasks
    used = TurnRecord(config).load()
    names = open_ended_tasks(config, used)
    explore = max(config.cross_get('Alas', 'TaskTurns', 'ExploreShare', default=2), 1)

    def key(item):
        name = item.TaskName
        kept = turn is not None and turn.task == name and turn.is_kept()
        share = explore if name == 'WorldExplore' else 1
        return name == LAST, not kept, used.get(name, 0) / share, names.index(name)

    ordinary = [t for t in tasks if t.TaskName not in names]
    return ordinary + sorted((t for t in tasks if t.TaskName in names), key=key)


def turn_delay(config, more):
    """
    End of a slice of an open-ended task, instead of task_delay().

    Args:
        config (Config):
        more (bool): True if there is more to do: the task stays due and gets its next turn. Not "in a minute": with
            nothing else to do the scheduler would close the cloud game for that minute.
            False if it is done for today.
    """
    if more:
        config.task_delay(target=getnow())
    else:
        config.task_delay(server_update=True)


def turn_keep_due(config, task):
    """
    After a turn that a stop ended: whatever delay the task has set, there is more to do. A delay of a few minutes
    stays, it has its reason (a challenge that is still on the screen).

    Args:
        config (Config):
        task (str):
    """
    next_run = config.cross_get(task, 'Scheduler', 'NextRun')
    if next_run is None or next_run > getnow() + timedelta(minutes=SHORT_SLICE_DELAY):
        config.task_delay(target=getnow(), task=task)


def other_task_due(config):
    """
    Args:
        config (Config):

    Returns:
        str: Name of the task that would run next if the running one ended now and had nothing more to do, '' if none
            is due. A tool that runs on its own has no queue behind it: ''
    """
    if config.single_task:
        return ''
    pending, _ = config.get_task_schedule()
    return next((t.TaskName for t in pending if t.TaskName != config.task), '')
