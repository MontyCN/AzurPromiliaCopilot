"""
Hours the stations of the homestead stood still, a game day and station: config/<config>.home_loop.json, read by the
daily report.

    {"days": {"2026-12-23": {"stations": {"2020": {"name": "熔炼铺", "stopped_h": 3.5, "causes": {"material": 3.5},
                                          "lacks": {"common_item:303007": 3.5}}},
                             "table_empty_h": 0.0, "income": 326000, "planned": 1430000, "hours": 24.0}},
     "now": {"2020": {"name": "熔炼铺", "until": 1797984000, "stops_by": "common_item:303007"}}}

The key of a day is the game day, from 04:00 to 04:00. `income` is what the
orders and sales of the home paid, not the balance. `planned` is what the day plan
would have brought in the `hours` of the day that were counted.
"""
from datetime import timedelta

from module.base.server_day import RESET_HOUR, server_date, server_now
from module.config.config_file import ConfigFile

DAYS_KEPT = 30


def game_days(start, end):
    """
    Args:
        start (float): Unix seconds
        end (float):

    Returns:
        list[tuple[str, float]]: (game day, hours of it between the two)
    """
    out = []
    at = server_now(float(start))
    stop = server_now(float(end))
    while at < stop:
        day = server_date(at)
        turn = at.replace(year=day.year, month=day.month, day=day.day, hour=RESET_HOUR, minute=0, second=0,
                          microsecond=0) + timedelta(days=1)
        upto = min(stop, turn)
        out.append((day.isoformat(), (upto - at).total_seconds() / 3600))
        at = upto
    return out


class HomeDaily:
    def __init__(self, config, folder=None):
        self.file = ConfigFile(config, 'home_loop', folder=folder)
        self.readonly = folder is None and bool(getattr(config, 'is_template_config', False))
        data = self.file.load() if not self.readonly and self.file.exists() else {}
        self.days = data.get('days') or {}
        self.now = data.get('now') or {}
        # When the hours were counted last
        self.time = int(data.get('time') or 0)
        # On the table then, None if unknown
        self.satiety = data.get('satiety')

    def day(self, name):
        return self.days.setdefault(name, {'stations': {}, 'table_empty_h': 0., 'income': 0, 'planned': 0, 'hours': 0.})

    def count(self, now, before, table_empty=False, income=0, planned=0):
        """
        Add the hours since the last count.

        Args:
            now (int): Unix seconds
            before (dict[int, tuple]): HomeBuilding id -> (name, unix seconds its queue was empty, cause, key of what
                lacked), as the last visit left it
            table_empty (bool): If the table was read at 0 when the last visit left and when this one came. Between
                a read above 0 and one of 0 the moment is not known (the drain went from 150 to 3255 an hour), so
                the hours are the least they can be
            income (int): Home coins of the orders and sales of this visit
            planned (float): Coins a day of the day plan
        """
        if self.time and self.time < now:
            for day, hours in game_days(self.time, now):
                entry = self.day(day)
                entry['hours'] = round(entry.get('hours', 0.) + hours, 3)
                entry['planned'] = round(entry.get('planned', 0) + planned * hours / 24)
            for building, (name, until, cause, *lacks) in before.items():
                for day, hours in game_days(max(until, self.time), now):
                    entry = self.day(day)['stations'].setdefault(
                        str(building), {'name': name, 'stopped_h': 0., 'causes': {}})
                    entry['stopped_h'] = round(entry['stopped_h'] + hours, 3)
                    entry['causes'][cause] = round(entry['causes'].get(cause, 0.) + hours, 3)
                    if lacks and lacks[0]:
                        known = entry.setdefault('lacks', {})
                        known[lacks[0]] = round(known.get(lacks[0], 0.) + hours, 3)
            if table_empty:
                for day, hours in game_days(self.time, now):
                    entry = self.day(day)
                    entry['table_empty_h'] = round(entry['table_empty_h'] + hours, 3)
        if income > 0:
            self.day(game_days(now, now + 1)[0][0])['income'] += income
        self.time = int(now)

    def save(self, plan):
        """
        Args:
            plan (LoopPlan): Of this visit
        """
        self.now = {str(o.building): {'name': o.name, 'until': o.until, 'stops_by': o.stops_by, 'cause': o.cause}
                    for o in plan.outlooks if o.until is not None}
        self.days = {k: self.days[k] for k in sorted(self.days)[-DAYS_KEPT:]}
        if self.readonly:
            return
        self.file.save({'days': self.days, 'now': self.now, 'time': self.time,
                        'satiety': self.satiety})
