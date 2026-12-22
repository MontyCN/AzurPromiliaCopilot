"""
The newest version of APC the updater has seen, for the words of a failure: a player on an old version is told to
update before anything else.

The updater runs in the backend and knows versions as commits of the release line only. module/gui/update_watch.py looks
the number up and writes config/update.json, a worker reads it here. No updater (a checkout, Docker, updates switched
off): no file, nothing is said.
"""
import json
import os
import re

from alasio.ext import env

from module.pause import apc_version


def version_tuple(version):
    """
    Args:
        version (str): '0.4.15' or 'v0.4.15'

    Returns:
        tuple[int, ...]: () for anything but a release, e.g. 'v0.4.15+1a2b3c4' of a test build
    """
    match = re.fullmatch(r'v?(\d+(?:\.\d+)+)', str(version).strip())
    return tuple(int(part) for part in match.group(1).split('.')) if match else ()


def update_file():
    return os.path.join(str(env.PROJECT_ROOT), 'config', 'update.json')


def save_newest(version):
    """
    Args:
        version (str): '0.4.16'
    """
    file = update_file()
    temp = f'{file}.tmp'
    with open(temp, 'w', encoding='utf-8') as f:
        json.dump({'newest': version}, f)
    os.replace(temp, file)


def newer_version():
    """
    Returns:
        str: '0.4.16', '' if this is the newest version or nobody knows. The file of before an update says nothing any
            more, the number in it is not above the own one then
    """
    try:
        with open(update_file(), encoding='utf-8') as f:
            newest = json.load(f)['newest']
    except (OSError, ValueError, KeyError, TypeError):
        return ''
    own = version_tuple(apc_version())
    if own and version_tuple(newest) > own:
        return newest
    return ''
