"""
Pages of the training sims on the CN client, frames of 2026-12-23
"""
from alasio.testing.screenshot import image

from assets.event.sim.asset import SIM_BACK, SIM_EARLY_CHECK
from tasks.event.sim.sim import EventSim


@image('event/sim/sim_memory_60001.webp')
def test_memories(main: EventSim):
    main.sim_load(60001)
    assert main.appear(SIM_BACK) and main.sim_page() == ''
    assert main.sim_memories_shown() == {101, 102, 103, 104}


@image('event/sim/sim_early_60002.webp')
def test_early(main: EventSim, monkeypatch):
    main.sim_load(60002)
    assert main.appear(SIM_EARLY_CHECK) and main.sim_page() == ''
    main.config.EventSim.EarlyUnlock = False
    assert not main.sim_early_wanted()
    main.config.EventSim.EarlyUnlock = True
    monkeypatch.setattr(main, 'sim_map_open', lambda: False)
    assert not main.sim_early_wanted()
    monkeypatch.setattr(main, 'sim_map_open', lambda: True)
    assert main.sim_early_wanted()
