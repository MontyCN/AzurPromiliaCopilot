"""When DailyQuest and BattlePass claim (tasks/daily/calls.py)"""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from tasks.daily.calls import quests_call, quests_delay


class ServerTime:
    def __init__(self, now):
        self.now = now

    def get_next_update(self, update):
        hour, minute = (int(part) for part in update.split(':'))
        at = self.now.replace(hour=hour, minute=minute)
        return at if at > self.now else at + timedelta(days=1)


def config(points=0, now=datetime(2026, 12, 22, 12, 0)):
    calls, delays = [], []
    return SimpleNamespace(
        DailyActivity=SimpleNamespace(Value=points, update=lambda: None), servertime=ServerTime(now),
        task_call=lambda task, force_call=True: calls.append((task, force_call)),
        task_delay=lambda minute=None, server_update=None: delays.append((minute, server_update)),
        calls=calls, delays=delays)


@pytest.mark.parametrize('points,called', [(0, True), (95, True), (100, False)])
def test_call(points, called):
    c = config(points)
    quests_call(c)
    assert c.calls == ([('DailyQuest', False), ('BattlePass', False)] if called else [])


def test_delay():
    # Always once before the reset
    c = config()
    quests_delay(c)
    quests_delay(c, retry=True)
    assert c.delays == [(None, ['02:30', '06:00']), (120, ['02:30', '06:00'])]


@pytest.mark.parametrize('hour,minute,wait', [(2, 0, 120), (2, 31, 30), (3, 59, 30), (4, 0, 120), (23, 0, 120)])
def test_retry_late(hour, minute, wait):
    c = config(now=datetime(2026, 12, 22, hour, minute))
    quests_delay(c, retry=True)
    assert c.delays[0][0] == wait
