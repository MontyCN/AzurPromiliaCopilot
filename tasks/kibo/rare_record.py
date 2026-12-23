"""
What APC did about the 珍迹 kibo of each map since its last refresh, for KiboRare and for the walks of all tasks.
"""
from datetime import timedelta

from module.base.server_day import RESET_HOUR, server_day, server_now
from module.config.config_file import ConfigFile
from tasks.kibo.keywords.rare_spot import RARE_SPOTS

# Tries at a kibo that was found, over the runs of a refresh
CATCH_TRIES = 3


def rare_refresh(days, now=None):
    """
    Args:
        days (tuple[int]): Weekdays of a new kibo, 1 is Monday
        now (float): Unix time

    Returns:
        float: Unix time of the last refresh
    """
    moment = server_now(now)
    day = moment.replace(hour=RESET_HOUR, minute=0, second=0, microsecond=0)
    if day > moment:
        day -= timedelta(days=1)
    while day.isoweekday() not in days:
        day -= timedelta(days=1)
    return day.timestamp()


class RareRecord:
    """
    config/<config>.kibo_rare.json: {plane: {'refresh', 'state', 'visited', 'failed', 'given_up', 'position',
    'tries'}}, of the current refresh.

    state: 'seen' (the notice, not looked for or not found yet), 'found', 'none' (every point looked at), 'done'
    tries: Of catching it, by any task, counted before each one: a try that ends in an error is one too
    """

    def __init__(self, file, readonly=False):
        self.file = file
        self.readonly = readonly
        data = file.load() if not readonly and file.exists() else {}
        self.planes = {int(k): v for k, v in (data.get('planes') or {}).items()}

    @classmethod
    def for_config(cls, config):
        return cls(ConfigFile(config, 'kibo_rare'), readonly=bool(getattr(config, 'is_template_config', False)))

    def row(self, plane, now=None):
        """
        Returns:
            dict: The row of the current refresh, an empty one if the saved one is older
        """
        refresh = int(rare_refresh(RARE_SPOTS[plane][1], now))
        row = self.planes.get(plane)
        if row is None or row.get('refresh') != refresh:
            row = {'refresh': refresh, 'state': '', 'visited': [], 'failed': [], 'position': None, 'tries': 0}
            self.planes[plane] = row
        return row

    def given_up(self, plane, now=None):
        """
        Returns:
            list[int]: Points a walk was given up to today, once for each, to be added to
        """
        row, day = self.row(plane, now), server_day(now)
        if row.get('given_up', {}).get('day') != day:
            row['given_up'] = {'day': day, 'points': []}
        return row['given_up']['points']

    def is_over(self, plane, now=None):
        """
        Returns:
            bool: If nothing is to be done with the kibo of a map until the next refresh
        """
        if plane not in RARE_SPOTS:
            return False
        row = self.row(plane, now)
        return row['state'] == 'done' or row.get('tries', 0) >= CATCH_TRIES

    def save(self):
        if not self.readonly:
            self.file.save({'planes': {str(k): v for k, v in sorted(self.planes.items())}})
