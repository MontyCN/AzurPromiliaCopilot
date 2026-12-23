import pytest


@pytest.fixture(autouse=True)
def single_claim(request, monkeypatch):
    """
    Tests of the stages before the claim count one claim attempt. stronghold.claim_cleared retries a claim up to
    CLAIM_TRIES times (12-19 PL20320): tests of the retries are marked claim_retries and keep them.
    """
    if request.node.get_closest_marker('claim_retries') is None:
        from tasks.explore.minigames import stronghold

        monkeypatch.setattr(stronghold, 'CLAIM_TRIES', 1)


@pytest.fixture(autouse=True)
def measured_herd(request, monkeypatch):
    """The older 嘟噜回巢 tests cover the fixed order with its measured starts, HerdRound has test_dulu_herd."""
    if request.module.__name__.rsplit('.', 1)[-1] != 'test_dulu_herd':
        from tasks.explore.minigames import escort

        monkeypatch.setattr(escort, 'HERD_PLAN', False)


@pytest.fixture(autouse=True)
def quick_looks(request, monkeypatch):
    """The machine is quick enough for a race, the measuring before it has test_look_time"""
    if request.module.__name__.rsplit('.', 1)[-1] != 'test_look_time':
        from tasks.explore.minigames import look_time

        monkeypatch.setattr(look_time, 'quick_enough', lambda *args, **kwargs: True)
