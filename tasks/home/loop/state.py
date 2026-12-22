"""
What the homestead was when it was last read: the state record of 家园循环模式, config/<config>.home_state.json.

The readers of the chores fill it (tasks/home/loop/notes.py), the plan (tasks/home/loop/plan.py) only looks at it. A
number that does not fit the last one and what came in since is not used (None) until a second read says the same: a
lost digit must never sell, buy or refuse anything (12-21: the coins and a table of 29122/3070 were misread).
"""
import math
import time
from collections import deque
from dataclasses import dataclass, field
from functools import cache

from module.config.config_file import ConfigFile
from tasks.home.keywords import HomeProduct

# A count may differ from the last one by this much, whatever came in (small stocks are used up at once)
SLACK = 50
# A count from here on shows as 1.5万: read as 15000, right to half a step
ROUNDED, ROUNDED_ERROR = 10000, 500
# Part of the last count that may be gone without a use of ours seen: the player, the forge, the sale
DROP = 0.5
# What came in may be this many times the pace known
RISE = 3
# Part of the last count that may come on top while no pace is known
RISE_UNKNOWN = 0.5
# The pace is of about the last days
FLOW_WINDOW = 2 * 86400
# A pace needs this long between its reads
FLOW_MIN = 6 * 3600
# A technology adds a tenth to a batch
EXTRA_MOST = 1.1
# Visits kept, for the gaps between them
VISITS = 60
# Two reads this close belong to one visit
VISIT_GAP = 20 * 60


@dataclass
class Count:
    """An amount of something, `doubt` is a newer read that did not fit"""
    value: int
    time: int
    doubt: 'int | None' = None


@dataclass
class Station:
    """A building with a queue. The rows run one after the other"""
    # Unix seconds when its queue is empty
    until: int = 0
    # Rows free when it was left, None if not read
    free: 'int | None' = None
    # When it was read
    time: int = 0
    # Seconds a piece takes over the seconds of the game data, the work of its kibo
    speed: float = 1.
    # Started and not known to be done: (HomeProduct id, amount)
    queue: list = field(default_factory=list)


def count_error(value):
    """
    Returns:
        int: How far the amount may be off: 15000 was read of 1.5万, 14620 of a full number
    """
    return ROUNDED_ERROR if value >= ROUNDED and value % (2 * ROUNDED_ERROR) == 0 else 0


def fits(last, value, hours, flow=None, due=0):
    """
    Args:
        last (Count | None):
        value (int): The new read
        hours (float): Since the last read
        flow (float | None): Amount a day known to come in, None if not known
        due (int): Amount that queues may have finished since

    Returns:
        bool: If the read fits the last one
    """
    if value < 0:
        return False
    if last is None:
        return True
    low = last.value * (1 - DROP) - SLACK
    rise = last.value * RISE_UNKNOWN * max(hours / 24, 0.25) if flow is None else flow * hours / 24 * RISE
    error = count_error(value) + count_error(last.value)
    return low - error <= value <= last.value + rise + due + SLACK + error


class HomeState:
    def __init__(self, config, folder=None):
        self.file = ConfigFile(config, 'home_state', folder=folder)
        self.readonly = folder is None and bool(getattr(config, 'is_template_config', False))
        data = self.file.load() if not self.readonly and self.file.exists() else {}
        # key ('common_item:303007', 'seed:1', 'coin', 'satiety') -> Count
        self.counts = {k: Count(*v) for k, v in (data.get('counts') or {}).items()}
        # key -> (unix seconds, amount that came in since)
        self.flows = {k: tuple(v) for k, v in (data.get('flows') or {}).items()}
        # HomeBuilding id -> Station
        self.stations = {int(k): Station(**v) for k, v in (data.get('stations') or {}).items()}
        # key -> pieces started here since the last count of it
        self.pending = data.get('pending') or {}
        # [(HomeSeed id | 0, count)], free slots, when read
        self.seed_queue = [tuple(v) for v in data.get('seed_queue') or []]
        self.seed_free = data.get('seed_free')
        self.seed_time = int(data.get('seed_time') or 0)
        # [(HomeOrder id, have, need)] with a list of counters each, when read
        self.board = [tuple(v) for v in data.get('board') or []]
        self.board_time = int(data.get('board_time') or 0)
        # The plan of the game day (vars of economy.DayPlan and its 'day'), recipe key -> pieces behind its rate, when
        self.day_plan = data.get('day_plan') or {}
        self.credit = data.get('credit') or {}
        self.credit_time = int(data.get('credit_time') or 0)
        # Recipe key -> unix seconds the game showed it locked
        self.locked = data.get('locked') or {}
        # Game day the seeds of the plan were bought
        self.seeds_day = data.get('seeds_day') or ''
        # Most satiety the table was seen to hold
        self.table_max = int(data.get('table_max') or 0)
        # HomeBuilding id -> [unix seconds since, cause, key of what lacks], places without a queue that stand still:
        # the gathering buildings without a kibo, the hatcheries without an egg or a card
        self.empty = data.get('empty') or {}
        # Unix seconds of the last visits, each at its last note
        self.visits = deque(data.get('visits') or [], maxlen=VISITS)
        # key -> (amount that came in by itself, hours since the read before), of the reads of this visit, not kept
        self.came = {}
        # reading -> (seconds it takes on average, times measured)
        self.costs = {k: tuple(v) for k, v in (data.get('costs') or {}).items()}

    def save(self):
        if self.readonly:
            return
        self.file.save({
            'counts': {k: [c.value, c.time, c.doubt] for k, c in sorted(self.counts.items())},
            'flows': {k: list(v) for k, v in sorted(self.flows.items())},
            'stations': {str(k): vars(s) for k, s in sorted(self.stations.items())},
            'pending': self.pending,
            'seed_queue': self.seed_queue, 'seed_free': self.seed_free, 'seed_time': self.seed_time,
            'board': self.board, 'board_time': self.board_time,
            'day_plan': self.day_plan, 'credit': self.credit, 'credit_time': self.credit_time,
            'locked': self.locked, 'seeds_day': self.seeds_day, 'table_max': self.table_max,
            'empty': self.empty, 'visits': list(self.visits),
            'costs': {k: list(v) for k, v in sorted(self.costs.items())},
        })

    """
    Reads
    """

    def count(self, key):
        """
        Returns:
            int | None: The amount, None if never read or in doubt
        """
        count = self.counts.get(key)
        return None if count is None or count.doubt is not None else count.value

    def flow(self, key):
        """
        Returns:
            float | None: Amount a day that comes in by itself, None if not read long enough
        """
        since, came = self.flows.get(key, (0, 0))
        count = self.counts.get(key)
        if count is None or not since or count.time - since < FLOW_MIN:
            return None
        return came * 86400 / (count.time - since)

    def dried_up(self, keys, hours=24):
        """
        Args:
            keys (Iterable[str]): What the gathering places bring
            hours (float): Watched at least

        Returns:
            list[str]: The ones that did not rise at all: a mine without a worker, most likely
        """
        out = []
        for key in keys:
            since, came = self.flows.get(key, (0, 0))
            count = self.counts.get(key)
            if count is not None and since and not came and count.time - since >= hours * 3600:
                out.append(key)
        return out

    def gaps(self):
        """
        Returns:
            list[float]: Hours between the visits
        """
        visits = list(self.visits)
        return [(b - a) / 3600 for a, b in zip(visits, visits[1:])]

    """
    Notes
    """

    def note_visit(self, now=None):
        now = _now(now)
        if self.visits and now - self.visits[-1] < VISIT_GAP:
            self.visits[-1] = now
        else:
            self.visits.append(now)

    def note_count(self, key, value, now=None, due=0, comes=False):
        """
        Args:
            key (str):
            value (int): The amount read
            now (float):
            due (int): Amount that queues may have finished since the last read, beside the batches noted here
            comes (bool): What it grew beyond the batches noted here came in by itself (ores, crops, ranch goods)

        Returns:
            bool: If the read is trusted
        """
        now = _now(now)
        value = int(value)
        made = math.ceil(round(self.pending.get(key, 0) * EXTRA_MOST, 6))
        due += made
        last = self.counts.get(key)
        hours = max(now - last.time, 0) / 3600 if last else 0
        trusted = fits(last, value, hours, self.flow(key), due)
        if not trusted and last is not None and last.doubt is not None:
            # a second read of the same amount: the last one was wrong, or a use was not seen
            trusted = value >= 0 and abs(value - last.doubt) <= max(SLACK, last.doubt * 0.1)
            if trusted:
                self.flows.pop(key, None)
                last = None
        if not trusted:
            if last is not None:
                last.doubt = max(value, 0)
            return False
        # the steps of a rounded count are no pace
        if comes and last is not None and not count_error(value) and not count_error(last.value):
            since, came = self.flows.get(key, (last.time, 0))
            if now - since > 2 * FLOW_WINDOW:
                since, came = now - FLOW_WINDOW, came * FLOW_WINDOW // (now - since)
            gained = max(value - last.value - made, 0)
            self.flows[key] = (since, came + gained)
            before, span = self.came.get(key, (0, 0.))
            self.came[key] = (before + gained, span + hours)
        self.counts[key] = Count(value, now)
        self.pending.pop(key, None)
        # what the rows still make comes later
        queued = sum(amount for station in self.stations.values() if station.until > now
                     for product, amount in station.queue if output_key(product) == key)
        if queued:
            self.pending[key] = queued
        return True

    def note_used(self, key, amount):
        """An amount this run put to use: the next read is compared with what is left"""
        count = self.counts.get(key)
        if count is not None:
            count.value = max(count.value - int(amount), 0)

    def note_started(self, building, product, amount, seconds, now=None):
        """
        A batch started in a building.

        Args:
            building (int): HomeBuilding id
            product (int): HomeProduct id
            amount (int):
            seconds (int): Of a piece in the game data
            now (float):
        """
        now = _now(now)
        station = self.stations.setdefault(building, Station())
        if station.until <= now:
            station.queue.clear()
        station.until = max(station.until, now) + int(amount * seconds * station.speed)
        station.queue.append((product, amount))
        station.time = now
        key = output_key(product)
        if key:
            self.pending[key] = self.pending.get(key, 0) + amount
        if station.free:
            station.free -= 1

    def note_rows(self, building, seconds, rows, now=None):
        """
        The queue of a building.

        Args:
            building (int):
            seconds (list[int]): Of the rows in use. Only the one at work shows its own time, a waiting row reads as a
                minute, so the end counted by note_started() stays when there are several
            rows (int): Rows of the building
            now (float):
        """
        now = _now(now)
        station = self.stations.setdefault(building, Station())
        if not seconds:
            station.until = min(station.until, now) if station.until else now
            station.queue.clear()
        elif len(seconds) == 1:
            left = seconds[0]
            if len(station.queue) == 1 and station.until > now:
                # one batch, just started or at work: the time it shows tells the pace of the kibo
                station.speed = round(min(max(station.speed * left / (station.until - now), 0.1), 2.), 3)
            station.until = now + left
        else:
            station.until = max(station.until, now + max(seconds))
        station.free = max(rows - len(seconds), 0)
        station.time = now

    def note_empty(self, building, cause='', key='', now=None):
        """
        A place without a queue stands still, or works again (no cause). It counts from when it was first seen so.
        """
        ident = str(building)
        if not cause:
            self.empty.pop(ident, None)
            return
        since = self.empty.get(ident, (_now(now),))[0]
        self.empty[ident] = [int(since), cause, key]

    def note_seeds(self, queue, free, now=None):
        self.seed_queue = [(int(s), int(n)) for s, n in queue]
        self.seed_free = int(free)
        self.seed_time = _now(now)

    def note_board(self, board, now=None):
        self.board = [(int(o), list(h), list(n)) for o, h, n in board]
        self.board_time = _now(now)

    def note_cost(self, reading, seconds):
        """How long a reading took on the device, for the time budget of a visit"""
        mean, n = self.costs.get(reading, (0., 0))
        n = min(n + 1, 20)
        self.costs[reading] = (round(mean + (seconds - mean) / n, 1), n)


def _now(now):
    return int(time.time() if now is None else now)


@cache
def output_key(product):
    """
    Returns:
        str: Key of what a HomeProduct makes, '' for an unknown id
    """
    recipe = HomeProduct.find_or_none(product)
    return key_of(recipe.output) if recipe is not None else ''


def key_of(ref):
    """('common_item', 303007) -> 'common_item:303007'"""
    return f'{ref[0]}:{ref[1]}'
