import time
from types import SimpleNamespace

import pytest

from tests.sim import FakeClock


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
