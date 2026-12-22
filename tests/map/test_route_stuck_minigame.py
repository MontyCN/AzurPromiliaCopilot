"""A minigame stop whose walk ended stuck close by counts as arrived; every other stop kind keeps the stuck failure."""
from types import SimpleNamespace

import pytest

from tasks.map.route.planner import RouteStop
from tasks.map.world.world import World


def _world(here):
    world = World.__new__(World)
    world.minimap = SimpleNamespace(position=here)
    return world


@pytest.mark.parametrize('kind,here,arrived', [
    # PL11021 12-20 07:42:57: 1.77 m off the minigame stop
    ('minigame', (-490.77, 129.9), True),
    ('minigame', (-490.0, 131.1), True),
    ('minigame', (-490.0, 132.1), False),
    ('minigame', None, False),
    # Every other stop kind keeps the stuck failure, however close
    ('chest', (-490.77, 129.9), False),
    ('gather', (-490.2, 128.0), False),
    ('teleport', (-490.2, 128.0), False),
    ('npc', (-490.2, 128.0), False),
])
def test_only_a_minigame_stop_stuck_within_4_m_counts_as_arrived(kind, here, arrived):
    stop = RouteStop(position=(-490.0, 127.9), kind=kind)
    assert World.route_stuck_arrived(_world(here), stop) is arrived
