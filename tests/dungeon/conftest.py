import pytest


@pytest.fixture(autouse=True)
def no_event(monkeypatch):
    """
    Tests of the commissions run without an event, tests/event/test_stage.py has the runs with one
    """
    from tasks.event.stage import EventStageRun

    monkeypatch.setattr(EventStageRun, 'event_stage_open', lambda self, every=False: None)
