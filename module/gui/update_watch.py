"""
Finds the version number of an update the updater reports, see module/update.py. Runs in the backend.

The check of Alasio (every 5 min, none if updates are switched off) ends with the commit of the newest release. Its
number is `label` in manifest.json beside the update packs (deploy/build_packs.py). It is asked for once per release,
at the server the updater just used.
"""
import json
import threading
import urllib.request

from alasio.logger import logger

from module.update import save_newest, version_tuple

MOD = 'apc'
# Seconds between two looks at the state of the updater
INTERVAL = 60
TIMEOUT = 10


def mirror_urls():
    """
    Returns:
        list[str]: Update servers of the mod, each ends with /packrepo
    """
    from alasio.config.entry.loader import MOD_LOADER
    mirrors = MOD_LOADER.dict_mod[MOD].entry.mirrors
    return list(mirrors.urls.values()) if mirrors else []


def updater_version():
    """
    Returns:
        str: Commit of the newest release if the last check found an update, else ''
    """
    from alasio.backend.topic.update import UpdateSource
    source = UpdateSource.singleton_instance()
    info = source.data.get(MOD) if source is not None else None
    if info is None or not info.latest_version or info.latest_version == info.current_version:
        return ''
    return info.latest_version


def release_label(url, commit):
    """
    Args:
        url (str): One of mirror_urls()
        commit (str):

    Returns:
        str: '0.4.16', '' if the server does not name this release
    """
    with urllib.request.urlopen(f'{url.rstrip("/").rpartition("/")[0]}/manifest.json', timeout=TIMEOUT) as response:
        manifest = json.load(response)
    label = manifest.get('label', '')
    if manifest.get('version') != commit or not version_tuple(label):
        return ''
    return label.removeprefix('v')


class UpdateWatch:
    def __init__(self):
        self._stop = threading.Event()
        self._thread = None
        # Commit whose number was found
        self.known = ''

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name='UpdateWatch', daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        failed = 0
        while not self._stop.wait(INTERVAL * min(2 ** failed, 60)):
            try:
                failed = 0 if self.look() else failed + 1
            except Exception as e:
                failed += 1
                logger.info(f'The number of the newest APC version is not known: {type(e).__name__}')

    def look(self):
        """
        Returns:
            bool: False to look again later than usual: the server did not name the release
        """
        commit = updater_version()
        if not commit or commit == self.known:
            return True
        for url in mirror_urls():
            try:
                label = release_label(url, commit)
            except (OSError, ValueError, AttributeError):
                continue
            if label:
                save_newest(label)
                self.known = commit
                logger.info(f'Newest APC version: {label}')
                return True
        return False


UPDATE_WATCH = UpdateWatch()
