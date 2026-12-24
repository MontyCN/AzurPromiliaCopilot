"""
Screenshots and records APC keeps for a later look, all of them in the log folder of the project.

Players attach these files to issues, so UID and nickname are blacked out, and nothing grows without a limit.
"""
import os
import re
import time
from pathlib import Path

from alasio.logger import logger

from module.base.private import masked_sheet, privacy_mask

# Frames only a developer needs (every failed minigame, ...) are kept with this environment variable set to 1
DEBUG_FRAMES = 'APC_DEBUG_FRAMES'
# Files a folder keeps at least, and the days any file is kept
KEEP_FILES = 200
KEEP_DAYS = 30
# Folders below log/ with one file per fight, plan or problem. log/error is handled by Alasio
RECORD_FOLDERS = ('bug', 'combat', 'duel', 'minigames', 'particle', 'plates', 'rescue', 'story', 'stroll', 'team')
RECORD_SUFFIXES = ('.csv', '.png', '.webp')
# v0.4.7 - v0.4.11 wrote the frames of failed minigames here on every machine, unmasked:
# <day>/T<type>_pl<id>_<tag>_<time>.png
STRAY_ROOT = '/root/apc-captures'
STRAY_DAY = re.compile(r'20\d{6}')
STRAY_FRAME = re.compile(r'T\d{2}_pl\d+_[a-z_]+_\d{6}\.png')


def debug_frames():
    """
    Returns:
        bool: If the frames only a developer needs are kept
    """
    return os.environ.get(DEBUG_FRAMES, '') == '1'


def log_folder(name):
    from alasio.ext import env
    return Path(str(env.PROJECT_ROOT)) / 'log' / name


def _files(folder, suffixes=RECORD_SUFFIXES):
    """
    Returns:
        list[tuple[float, Path]]: Modification time and path of the files directly in the folder, newest first
    """
    rows = []
    try:
        for path in folder.iterdir():
            if path.suffix in suffixes and path.is_file() and not path.is_symlink():
                rows.append((path.stat().st_mtime, path))
    except OSError:
        pass
    return sorted(rows, reverse=True)


def _remove(paths):
    removed = 0
    for path in paths:
        try:
            path.unlink()
            removed += 1
        except OSError as e:
            logger.warning(f'Not removed: {path}: {e}')
    return removed


def save_frame(image, folder, name, keep=KEEP_FILES, *, playing=False):
    """
    Keep a masked copy of a screenshot, log/<folder>/<time>_<name>.png, and the newest `keep` images of the folder

    Args:
        image (np.ndarray):
        folder (str): Folder below log/
        name (str):
        keep (int):
        playing (bool): True if a minigame is seen running, see privacy_mask()

    Returns:
        str: The file, '' if it could not be written: a frame for later never breaks the run
    """
    from alasio.base.image.imfile import image_save
    path = log_folder(folder) / f'{time.strftime("%Y%m%d_%H%M%S")}_{name}.png'
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        image_save(str(path), privacy_mask(image, playing=playing))
    except OSError as e:
        logger.warning(f'Frame not kept: {e}')
        return ''
    _remove(file for _, file in _files(path.parent, suffixes=('.png', '.webp'))[keep:])
    return str(path)


def save_sheet(sheet, folder, name, keep):
    """
    Keep a sheet of cut-outs, log/<folder>/<time>_<name>.webp, and the newest `keep` images of the folder

    Args:
        sheet (PrivateSheet): With one cut-out at least
        folder (str): Folder below log/
        name (str):
        keep (int):

    Returns:
        str: The file, '' if it could not be written
    """
    from alasio.base.image.imfile import image_save
    path = log_folder(folder) / f'{time.strftime("%Y%m%d_%H%M%S")}_{name}.webp'
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        image_save(str(path), masked_sheet(sheet))
    except OSError as e:
        logger.warning(f'Sheet not kept: {e}')
        return ''
    _remove(file for _, file in _files(path.parent, suffixes=('.png', '.webp'))[keep:])
    return str(path)


def prune_records(now=None):
    """
    Remove the records older than KEEP_DAYS, but for the newest KEEP_FILES of each folder

    Returns:
        int: Files removed
    """
    limit = (time.time() if now is None else now) - KEEP_DAYS * 86400
    removed = 0
    for name in RECORD_FOLDERS:
        removed += _remove(path for mtime, path in _files(log_folder(name))[KEEP_FILES:] if mtime < limit)
    if removed:
        logger.info(f'Removed {removed} records older than {KEEP_DAYS} days from the log folder')
    return removed


def remove_stray_frames(root=STRAY_ROOT):
    """
    Remove the unmasked frames older versions left outside the project, once: the folder is gone afterwards.
    Only if everything below `root` is what those versions wrote. A folder with anything else in it is somebody's own
    and is left as it is.

    Returns:
        int: Files removed
    """
    root = Path(root)
    frames, folders = [], []
    try:
        if root.is_symlink() or not root.is_dir() or [p.name for p in root.iterdir()] != ['mg_fail']:
            return 0
        top = root / 'mg_fail'
        if top.is_symlink() or not top.is_dir():
            return 0
        for day in top.iterdir():
            if day.is_symlink() or not day.is_dir() or not STRAY_DAY.fullmatch(day.name):
                return 0
            for path in day.iterdir():
                if path.is_symlink() or not path.is_file() or not STRAY_FRAME.fullmatch(path.name):
                    return 0
                frames.append(path)
            folders.append(day)
        removed = _remove(frames)
        # rmdir() takes empty folders only
        for folder in (*folders, top, root):
            folder.rmdir()
    except OSError as e:
        # No access to /root is the normal case on Linux without root
        logger.debug(f'Stray frames: {e}')
        return 0
    logger.info(f'Removed {removed} screenshots of failed minigames an older version left in {root}')
    return removed


def tidy():
    """
    Housekeeping at the start of a scheduler
    """
    if not debug_frames():
        remove_stray_frames()
    prune_records()
