import time
from types import SimpleNamespace

import pytest


def _uid_line():
    """PROBE, not for main: every frame of a test gets the line a live screen has at the bottom left"""
    import cv2
    import numpy as np
    from alasio.base.image import imfile
    load, read = imfile.image_load, cv2.imread

    def image_load(file, *args, **kwargs):
        return line(file, load(file, *args, **kwargs))

    def imread(file, *args, **kwargs):
        return line(file, read(file, *args, **kwargs))

    def line(file, out):
        path = str(file).replace('\\', '/')
        if getattr(out, 'shape', None) != (720, 1280, 3) or '/assets/' in path or path.startswith('assets/'):
            return out
        out = np.ascontiguousarray(out).copy()
        box = out[694:720, 100:240]
        if not box.any():
            box[:] = out[693:694, 100:240]
        text = '44ms UID:' + '0' * 9
        cv2.putText(out, text, (36, 712), cv2.FONT_HERSHEY_SIMPLEX, .55, (235, 235, 235), 1, cv2.LINE_AA)
        return out

    imfile.image_load, cv2.imread = image_load, imread


_uid_line()

from tests.sim import FakeClock  # noqa: E402


@pytest.fixture
def clock(monkeypatch):
    """
    Fake time for the loops of a test: Timers read time.perf_counter(), each screenshot of a SimDevice moves it on,
    time.sleep() moves it on without waiting. See tests/sim.py.
    """
    fake = FakeClock()
    monkeypatch.setattr(time, 'perf_counter', fake.perf_counter)
    monkeypatch.setattr(time, 'sleep', fake.sleep)
    return fake


@pytest.fixture
def activity_unread(monkeypatch):
    """quests_call() on a template config: DailyActivity is not read today, its expiry needs the servertime of a task"""
    from module.config.dashboard.dashboard_model import DailyActivity
    monkeypatch.setattr(DailyActivity, 'update', lambda self: None)


@pytest.fixture(autouse=True)
def drag_list_speed(monkeypatch):
    """What a test taught DragList about its device is not for the next one"""
    from alasio.base.timer import Timer

    from module.ui.draggable_list import DragList
    monkeypatch.setattr(DragList, 'slow', Timer(1800))


class PlannerClock:
    """The clock of tasks/map/route/planner.py: stands still, or moves on by `step` with every look at it"""

    def __init__(self):
        self.now = 0.
        self.step = 0.

    def time(self):
        self.now += self.step
        return self.now


@pytest.fixture
def planner_clock(monkeypatch):
    """
    plan_route() refines its tours until a time limit, on a busy machine the same plan came out longer or was refused
    by a test for its seconds. With this clock the limit is never reached: the same plan on every machine.
    """
    from tasks.map.route import planner
    fake = PlannerClock()
    monkeypatch.setattr(planner, 'time', SimpleNamespace(time=fake.time, thread_time=fake.time))
    return fake


@pytest.fixture(scope='session', autouse=True)
def mod_loader():
    """
    The mods are read once per process, from the project folder of that moment. Read them before a test sets another
    folder, else the mod is missing for every test after it.
    """
    from alasio.config.entry.loader import MOD_LOADER
    assert MOD_LOADER.dict_mod


@pytest.fixture(scope='session', autouse=True)
def log_file():
    """
    The log file is opened with the first line, in the project folder of that moment. A test that moved the folder to a
    plain Path failed if no test of its process had logged before it.
    """
    from alasio.logger import logger
    logger.info('Tests')


@pytest.fixture(scope='session', autouse=True)
def result_plate_templates():
    """Every kept frame is checked for a nickname: the templates are loaded before a test moves PROJECT_ROOT"""
    import numpy as np

    from module.base.private import result_plate
    result_plate(np.zeros((720, 1280, 3), dtype=np.uint8))
