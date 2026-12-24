import pytest


@pytest.fixture(autouse=True)
def fly_stands(monkeypatch):
    """The landing of a flyer that stands without the stick is off in 0.4.18, its tests go on"""
    from tasks.map.control.control import MapControl
    monkeypatch.setattr(MapControl, 'FLY_STANDS', True)
