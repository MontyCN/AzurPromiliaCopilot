"""
Side files of a config: JSON next to the config database, config/<config name>.<name>.json, for state too large
or too structured for a config arg (a record per teleport, per route target). ALAS keeps such state in the config
(cross_get / cross_set on stored args, ALAS module/island/production.py:569-593); Alasio has no dict arg.

    file = ConfigFile(self.config, 'teleports')
    data = file.load()               # {} if there is none yet (with a warning), else the data and its version
    file.save({'locked': {...}})     # with the version, atomically: a tmp file replaces the old one
"""
import json
import os

from alasio.ext import env
from alasio.logger import logger


class ConfigFile:
    def __init__(self, config, name, version=1, folder=None):
        """
        Args:
            config (Config | str): The config, or its name
            name (str): What the file holds, 'teleports' is config/<config name>.teleports.json
            version (int): Format of the data, a file of another version is not read. A file without a version
                (written before ConfigFile) is version 1
            folder (str): Where the configs are, default <project root>/config
        """
        self.config_name = config if isinstance(config, str) else config.config_name
        self.name = name
        self.version = version
        if folder is None:
            folder = os.path.join(str(env.PROJECT_ROOT), 'config')
        self.file = os.path.join(folder, f'{self.config_name}.{name}.json')

    def __str__(self):
        return f'ConfigFile({self.config_name}.{self.name})'

    __repr__ = __str__

    def exists(self):
        return os.path.exists(self.file)

    def load(self):
        """
        Returns:
            dict: The data with its version. {} with a warning if there is no file (its writer has not run on this
                config yet, or does not exist), it can not be read, or it is of another version
        """
        if not self.exists():
            logger.warning(f'{self} not found: {self.file}')
            return {}
        try:
            with open(self.file, encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            logger.warning(f'{self} can not be read: {e}')
            return {}
        if not isinstance(data, dict):
            logger.warning(f'{self} is no JSON object')
            return {}
        version = data.get('version', 1)
        if version != self.version:
            logger.warning(f'{self} is of version {version}, not {self.version}, not read')
            return {}
        return data

    def save(self, data):
        """
        Write the data with the version. The old file stays whole until the new one replaces it.

        Args:
            data (dict): JSON-serialisable
        """
        data = {'version': self.version, **{k: v for k, v in data.items() if k != 'version'}}
        os.makedirs(os.path.dirname(self.file) or '.', exist_ok=True)
        # One name per process: the web UI and the worker may save the same file at the same moment
        temp = f'{self.file}.{os.getpid()}.tmp'
        with open(temp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
        os.replace(temp, self.file)
