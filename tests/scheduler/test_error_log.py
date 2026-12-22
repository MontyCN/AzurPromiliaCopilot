import zipfile
from collections import deque
from datetime import datetime

import numpy as np
import pytest
from alasio.base.image.imfile import image_decode
from alasio.device.base import DeviceBase
from alasio.ext import env
from alasio.ext.path import PathStr

from module.exception import GameStuckError
from module.main import PRIVACY_AREAS, Scheduler, privacy_mask


class ErrorDevice:
    """
    The screenshot cache of a device and nothing else
    """
    screenshot_deque_iter = DeviceBase.screenshot_deque_iter

    def __init__(self, images):
        self.screenshot_deque = deque({'time': datetime.now(), 'image': image} for image in images)


class CrashScheduler(Scheduler):
    def Crash(self):
        raise ValueError('Synthetic crash')

    def Stuck(self):
        raise GameStuckError('Synthetic stuck')


def white_screenshot():
    return np.full((720, 1280, 3), 255, dtype=np.uint8)


def assert_masked(image):
    for x1, y1, x2, y2 in PRIVACY_AREAS:
        assert image[y1:y2, x1:x2].max() == 0
    # Around the areas the screenshot is kept
    assert image[700:720, 244:300].min() == 255
    assert image[86:108, 116:396].min() == 255
    assert image[310:340, 16:256].min() == 255
    assert image[590:620, 650:1175].min() == 255


def test_privacy_mask():
    image = white_screenshot()
    masked = privacy_mask(image)
    assert_masked(masked)
    assert image.min() == 255, 'the screenshot itself is untouched'


def run_error(tmp_path, monkeypatch, task):
    """
    Run a task that fails the way `task` does

    Returns:
        PathStr: The error zip
    """
    monkeypatch.setattr(env, 'PROJECT_ROOT', PathStr.new(str(tmp_path)))
    # The scheduler waits 10s before restarting the game after a stuck
    monkeypatch.setattr('alasio.base.scheduler.scheduler.interruptable_sleep', lambda second: True)
    scheduler = CrashScheduler('template')
    scheduler.__dict__['device'] = ErrorDevice([white_screenshot(), white_screenshot()])
    # Neither ends the scheduler, see test_pause.py
    assert scheduler._run_task(task) is False

    files = list(tmp_path.joinpath('log', 'error').glob('*_template.zip'))
    assert len(files) == 1
    return files[0]


@pytest.mark.parametrize('task', ['Crash', 'Stuck'])
def test_error_zip_is_masked(tmp_path, monkeypatch, task):
    file = run_error(tmp_path, monkeypatch, task)
    with zipfile.ZipFile(file) as archive:
        names = [name for name in archive.namelist() if name.endswith('.webp')]
        assert len(names) == 2
        for name in names:
            image = image_decode(np.frombuffer(archive.read(name), dtype=np.uint8))
            assert image.shape == (720, 1280, 3)
            assert_masked(image)
