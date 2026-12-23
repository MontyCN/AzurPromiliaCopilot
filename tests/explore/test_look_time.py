"""How long a look takes, measured before a challenge that needs its looks."""
from types import SimpleNamespace

import pytest

from tasks.explore.minigames import look_time, race
from tasks.explore.minigames.data import minigame_spec
from tasks.map.world.world import SKIP


class Machine:
    """A device whose looks take the seconds of `cost(now)`"""
    GOTO_SCREENSHOT_INTERVAL = .1

    def __init__(self, clock, cost):
        self.clock, self.cost, self.start = clock, cost, clock.now
        self.intervals = []
        self.reads = 0
        self.device = SimpleNamespace(image=object(), stuck_record_clear=lambda: None,
                                      screenshot_interval_set=lambda interval=None: self.intervals.append(interval))
        self.minimap = SimpleNamespace(update=lambda image, rotation: None)

    def loop(self, skip_first=False, timeout=None):
        timeout.start()
        while not timeout.reached():
            yield
            self.clock.tick(self.cost(self.clock.now - self.start))

    def read(self, image):
        self.reads += 1


def test_a_quick_machine_starts_after_ten_looks(clock):
    ui = Machine(clock, lambda now: .45)
    assert look_time.quick_enough(ui, 'T02', look_time.RACE_LOOK, ui.read)
    assert clock.now - ui.start == pytest.approx(4.5)
    assert ui.reads == look_time.LOOKS
    assert ui.intervals == [.1, None]


def test_one_slow_look_does_not_stop_a_start(clock):
    ui = Machine(clock, lambda now: 2. if 1. < now < 1.6 else .4)
    assert look_time.quick_enough(ui, 'T02', look_time.RACE_LOOK, ui.read)
    assert clock.now - ui.start < 7.


def test_a_busy_machine_is_waited_for(clock):
    ui = Machine(clock, lambda now: 1.4 if now < 25. else .5)
    assert look_time.quick_enough(ui, 'T02', look_time.RACE_LOOK, ui.read)
    assert 25. < clock.now - ui.start < 45.


def test_a_machine_that_stays_busy_leaves_the_challenge_for_later(clock):
    ui = Machine(clock, lambda now: 1.4)
    assert not look_time.quick_enough(ui, 'T02', look_time.RACE_LOOK, ui.read)
    assert look_time.WAIT <= clock.now - ui.start < look_time.WAIT + 20.
    assert ui.intervals[-1] is None


def test_a_race_is_not_started_on_a_busy_machine(monkeypatch):
    asked = []
    monkeypatch.setattr(look_time, 'quick_enough', lambda ui, name, limit, read: asked.append((name, limit)))
    monkeypatch.setattr('tasks.explore.minigames.race_finish.pending_finish', lambda ui, spec: None)
    monkeypatch.setattr(race, '_start', lambda *args: pytest.fail('started'))
    assert race.mount_race(SimpleNamespace(), minigame_spec(10041)) == SKIP
    assert asked == [('T02 pl=10041', look_time.RACE_LOOK)]


def test_an_earned_finish_is_collected_on_a_busy_machine_too(monkeypatch):
    monkeypatch.setattr(look_time, 'quick_enough', lambda *args: False)
    monkeypatch.setattr('tasks.explore.minigames.race_finish.pending_finish', lambda ui, spec: {'gold': True})
    monkeypatch.setattr('tasks.explore.minigames.race_finish.resume_finish', lambda ui, spec, pending: 'collected')
    assert race.mount_race(SimpleNamespace(), minigame_spec(10041)) == 'collected'
