"""
A new player: an empty config, no side file. Every task reads its settings and records and comes to the first look at
the game, or ends by itself and is not due again at once.
"""
import uuid
from pathlib import Path

import pytest
from alasio.config.table.key import AlasioKeyTable
from alasio.db.conn import SQLITE_POOL
from alasio.ext import env

from module.base.lang import game_lang, set_game_lang
from module.config.portable import _declarations
from module.main import Scheduler
from module.turns import OPEN_ENDED

ENABLED = {key[0]: field['value'] for key, field in _declarations().items() if key[1:] == ('Scheduler', 'Enable')}


class FirstLook(BaseException):
    """No Exception, a task that handles errors does not take it for one"""


class NoGame:
    """A device that ends the task at the first thing it wants of the game"""
    image = None
    RECORDS = ('stuck_record_clear', 'stuck_record_add', 'click_record_clear', 'click_record_remove')

    def __init__(self):
        self.screenshot_deque, self.dialog_deque = [], []

    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)

        def call(*args, **kwargs):
            if name not in self.RECORDS:
                raise FirstLook(name)
        return call


@pytest.fixture(params=['cn', 'jp'])
def scheduler(request):
    before = game_lang()
    set_game_lang(request.param)
    name = f'ut_first_{uuid.uuid4().hex[:8]}'
    AlasioKeyTable(name).mod_set('apc')
    out = Scheduler(name)
    out.__dict__['device'] = NoGame()
    yield out
    set_game_lang(before)
    SQLITE_POOL.release_all()
    for file in Path(env.PROJECT_ROOT, 'config').glob(f'{name}.*'):
        file.unlink()


def test_every_task(scheduler, monkeypatch, clock):
    config = scheduler.config
    pending, waiting = config.get_task_schedule()
    due = {item.TaskName for item in pending}
    assert {task for task, enabled in ENABLED.items() if enabled} <= due and not waiting
    assert not due & {task for task, enabled in ENABLED.items() if not enabled}
    ended = []
    for task in ENABLED:
        config.init_task(task)
        try:
            getattr(scheduler, task)()
        except FirstLook:
            continue
        ended.append(task)
        # Nothing to do on a new account: later, or in its turn after the others
        config.release()
        pending, _ = config.get_task_schedule()
        assert task in OPEN_ENDED or task not in [item.TaskName for item in pending], f'{task} is due again at once'
    assert len(ended) < 8, ended
