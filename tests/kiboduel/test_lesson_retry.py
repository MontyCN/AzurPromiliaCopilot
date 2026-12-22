from types import SimpleNamespace

import pytest

from module.config.config import Config
from tasks.kiboduel import record as module
from tasks.kiboduel.kiboduel import KiboDuel
from tasks.kiboduel.record import DuelRecord

DAY = 86400
NOW = 1000 * DAY
ALL = ['ROLE', 'SKILL', 'ELEMENT', 'RESONANCE']


class FakeFile:
    def __init__(self, data=None):
        self.data = data or {}

    def load(self):
        return self.data

    def save(self, data):
        self.data = data


def days_started(record, names, days):
    """The days on which a lesson is started that is never cleared, one run a day"""
    out = []
    for day in range(days):
        name = record.lesson_next(names, now=NOW + day * DAY)
        if name:
            record.lesson_start(name, now=NOW + day * DAY)
            out.append(day)
    return out


class TestRecord:
    def test_waits_longer_after_each_start(self):
        assert days_started(DuelRecord(FakeFile()), ['ROLE'], 200) == [0, 1, 8, 22, 50, 106, 162]

    def test_new_lessons_first_then_one_retry_a_day(self):
        record = DuelRecord(FakeFile())
        started = []
        while (name := record.lesson_next(ALL, now=NOW)) is not None:
            record.lesson_start(name, now=NOW)
            started.append(name)
        assert started == [*ALL, 'ROLE']
        # the run after a crash on the same day starts none, the next day has the next lesson
        assert DuelRecord(record.file).lesson_next(ALL, now=NOW + 3600) is None
        assert record.lesson_next(ALL, now=NOW + DAY) == 'SKILL'

    def test_a_record_without_times_is_old(self):
        # three lessons given up for good by the limit of before
        tries = {'ROLE': 2, 'ELEMENT': 2, 'RESONANCE': 2}
        record = DuelRecord(FakeFile({'lesson_tries': tries}))
        names = list(tries)
        order = []
        for day in range(4):
            name = record.lesson_next(names, now=NOW + day * DAY)
            if name:
                record.lesson_start(name, now=NOW + day * DAY)
            order.append(name)
        assert order == ['ROLE', 'ELEMENT', 'RESONANCE', None]
        assert record.lesson_wait('ROLE', now=NOW + 3 * DAY) == 11 * DAY

    def test_a_better_apc_tries_at_once(self, monkeypatch):
        record = DuelRecord(FakeFile())
        days_started(record, ['ROLE'], 2)
        assert record.lesson_next(['ROLE'], now=NOW + 3 * DAY) is None
        monkeypatch.setattr(module, 'LESSON_VERSION', module.LESSON_VERSION + 1)
        assert record.lesson_next(['ROLE'], now=NOW + 3 * DAY) == 'ROLE'

    def test_saved(self):
        record = DuelRecord(FakeFile())
        record.lesson_start('ROLE', now=NOW)
        again = DuelRecord(record.file)
        assert again.lesson_tries == {'ROLE': 1} and again.lesson_times == {'ROLE': [NOW, module.LESSON_VERSION]}


@pytest.fixture
def duel(monkeypatch):
    main = KiboDuel.__new__(KiboDuel)
    main.config = Config('template', task='KiboDuel')
    main.calls = []
    monkeypatch.setattr(type(main.config), 'task_delay', lambda self, **kw: None, raising=False)
    monkeypatch.setattr('tasks.kiboduel.kiboduel.quests_call', lambda config: main.calls.append('quests'))
    main.record = DuelRecord(FakeFile())
    monkeypatch.setattr(DuelRecord, 'for_config', classmethod(lambda cls, config: main.record))
    main.duel_leftover = lambda: False
    main.ui_goto_main = lambda: None
    main.duel_joined = lambda: None
    return main


def test_lessons_come_after_the_duels_of_the_day(duel):
    duel.duel_challenges = lambda: duel.calls.append('challenges') or 1
    duel.duel_need = lambda: 1
    duel.duel_once = lambda: duel.calls.append('duel') or True
    duel.duel_lessons = lambda record: duel.calls.append('lessons')
    duel.run()
    assert duel.calls == ['challenges', 'duel', 'lessons', 'quests']
    duel.calls.clear()
    duel.record.lessons = True
    duel.run()
    assert 'lessons' not in duel.calls


def test_lost_lessons_end_the_run(duel):
    # Every lesson is lost: each is started once, one a second time, then the run ends
    cards = [SimpleNamespace(name=name) for name in ALL]
    duel.device = SimpleNamespace(stuck_record_clear=lambda: None)
    duel.lesson_tab = lambda: True
    duel.lesson_read = lambda: cards
    duel.lesson_claim = lambda: duel.calls.append('claim')
    duel.loop = lambda **kwargs: iter(())
    duel.duel_start = lambda: True
    duel.duel_play = lambda **kwargs: duel.calls.append('play') or 'defeat'
    duel.duel_exit = lambda: None
    duel.duel_lessons(duel.record)
    assert duel.calls == ['play'] * 5 + ['claim'] and not duel.record.lessons
    duel.lesson_read = lambda: []
    duel.duel_lessons(duel.record)
    assert duel.record.lessons
