import time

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
