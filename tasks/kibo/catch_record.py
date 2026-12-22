"""
Star-link catches of every species, config/<config name>.kibo_catch.json: how many of the LIMIT catches that pay
星识经验 are done (0 to 5), the same number the panel 星结奇波 of 探索度 asks for (it wants one).

The game shows the number in three places and each of them is the truth when it is read: the codex page of the species
(tasks/codex/detail.py), the lock panel of star-link mode (lock_progress) and the notice after a catch. The record only
keeps the last one seen, so a route can leave out the species that need nothing.

    record = KiboCatchRecord.for_config(self.config)
    if record.count(500128) == 0: ...      # None: never read
"""
import time

from module.config.config_file import ConfigFile
from tasks.kibo.progress import LIMIT


class KiboCatchRecord:
    def __init__(self, file):
        """
        Args:
            file (ConfigFile):
        """
        self.file = file
        data = file.load()
        # KiboSpecies id -> catches, 0 to LIMIT
        self.counts = {int(k): int(v) for k, v in (data.get('counts') or {}).items()}
        # Unix time of the last complete read of the codex pages, 0 if never
        self.time = data.get('time', 0)

    @classmethod
    def for_config(cls, config):
        return cls(ConfigFile(config, 'kibo_catch'))

    def count(self, species):
        """
        Returns:
            int | None: Star-link catches of the species, None if never read
        """
        return self.counts.get(int(getattr(species, 'id', species)))

    def set(self, species, count):
        """
        A number the game showed. It never goes down, so a lower one than before is a misread and is left out.

        Returns:
            bool: If the record changed
        """
        ident = int(getattr(species, 'id', species))
        count = max(0, min(int(count), LIMIT))
        if count <= self.counts.get(ident, -1):
            return False
        self.counts[ident] = count
        return True

    def caught(self, species):
        """A catch whose number was not read"""
        return self.set(species, (self.count(species) or 0) + 1)

    def finish_read(self, now=None):
        self.time = int(time.time() if now is None else now)

    def save(self):
        self.file.save({'time': self.time, 'counts': {str(k): v for k, v in sorted(self.counts.items())}})
