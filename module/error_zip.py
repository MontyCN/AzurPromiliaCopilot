"""
log/error/<time>_<config>.zip, what players post when something fails.
"""
import io
import os
import platform
import zipfile

from alasio.ext.cache import cached_property_threadsafe
from alasio.logger.error import ErrorZipWriter, extract_last_task

from module.base.lang import game_lang
from module.base.private import hide_names
from module.pause import apc_version


def error_header(config):
    """
    Args:
        config (Config):

    Returns:
        str: 'APC 0.4.15 | client cn (auto) | ADB | Windows 11 AMD64': what a reader has to know first and nothing
            personal, no device address, path or name
    """
    game = config.Game
    if game.Platform == 'cloud_web':
        backend = f'cloud ({config.CloudGame.Provider})'
    else:
        backend = 'ADB'
    # PackageName is a choice from a list ('custom' for a package the player typed)
    return ' | '.join([
        f'APC {apc_version() or "unknown"}',
        f'client {game_lang()} ({game.PackageName})',
        backend,
        f'{platform.system()} {platform.release()} {platform.machine()}',
    ])


class ErrorZip(ErrorZipWriter):
    """
    Upstream compresses with LZMA, which unzip and the Windows Explorer can not open.
    """

    def __init__(self, file, header):
        super().__init__(file)
        self.header = header

    @cached_property_threadsafe
    def zipfile(self):
        os.makedirs(os.path.dirname(self.file), exist_ok=True)
        return zipfile.ZipFile(self.file, mode='w', compression=zipfile.ZIP_DEFLATED, compresslevel=6)

    def add_log(self, file, arcname='log.txt'):
        with self.zipfile.open(arcname, mode='w') as target_fd:
            target_fd.write(f'{self.header}\n'.encode())
            task = io.BytesIO()
            extract_last_task(file, task)
            target_fd.write(hide_names(task.getvalue()))
