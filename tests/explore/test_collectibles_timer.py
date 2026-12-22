"""Exercise the real Timer when exploration hands missing materials to Gather."""
import time
from types import SimpleNamespace

import pytest
from alasio.base.timer import Timer

from module.config.config_file import ConfigFile
from module.turns import TurnLimit
from tasks.explore.collectibles import WorldCollectibles
from tasks.gather import gather
from tasks.gather.keywords import GatherItem
from tasks.map.route.record import RouteRecord


@pytest.fixture
def material_farming(tmp_path, monkeypatch):
    wood = next(item for item in GatherItem.instances.values() if item.cn == '软木')
    record = RouteRecord(ConfigFile('timer_test', 'route', folder=str(tmp_path)))
    main = WorldCollectibles.__new__(WorldCollectibles)
    main.config = SimpleNamespace(config_name='timer_test', is_template_config=True)
    main.device = object()
    calls = []

    class GatherBoundary:
        def __init__(self, config, device):
            assert config is main.config
            assert device is main.device

        def gather_needs(self, needs, planes, actual_record, deadline):
            assert needs == {wood: 25}
            assert planes[0] == 100000
            assert actual_record is record
            # The object itself, a number worked out from it would not know of a stop
            assert isinstance(deadline, TurnLimit)
            calls.append(time.time() + deadline.limit - deadline.current_time())
            self.gather_amounts[wood] = 25

    monkeypatch.setattr(gather, 'Gather', GatherBoundary)
    return main, wood, record, calls


@pytest.mark.parametrize(('time_limit', 'elapsed', 'max_minutes', 'expected_seconds'), [
    (1200, 700, 12, 500),  # Only the unspent part of exploration's Timer is available.
    (1800, 10, 12, 720),  # A long exploration slice still respects the farming cap.
    (90, 80, 12, 60),     # Preserve the existing one-minute minimum for a final gathering pass.
    (None, 0, 2, 120),    # Standalone callers use max_minutes when no Timer is provided.
])
def test_facility_gathering_receives_remaining_time_budget(
    material_farming, clock, monkeypatch, time_limit, elapsed, max_minutes, expected_seconds,
):
    main, wood, record, calls = material_farming
    limit = Timer(time_limit).start() if time_limit is not None else None
    clock.tick(elapsed)
    monkeypatch.setattr(time, 'time', lambda: 1_800_000_000 + clock.now)
    now = time.time()
    main._facility_short_items = {wood.item: 10}

    result = main.farm_missing_facility_materials(100000, record, limit=limit, max_minutes=max_minutes)

    assert calls == [pytest.approx(now + expected_seconds)]
    assert result == {wood.cn: 25}
    assert main._facility_short_items == {}


def test_run_hands_its_timer_to_material_farming_after_collecting(
    material_farming, clock, monkeypatch,
):
    from tasks.explore import region_plan, report, reset

    main, wood, record, calls = material_farming
    monkeypatch.setattr(time, 'time', lambda: 1_800_000_000 + clock.now)
    monkeypatch.setattr(RouteRecord, 'for_config', lambda config: record)
    monkeypatch.setattr(region_plan.ExplorePanelStore, 'for_config', lambda config: None)
    monkeypatch.setattr(reset, 'consume_pending_region_reset', lambda *args, **kwargs: [])
    monkeypatch.setattr(region_plan, 'update_live_scanning_region', lambda *args, **kwargs: None)
    monkeypatch.setattr(report, 'export_explore_report', lambda **kwargs: None)
    main._run_options = lambda: ([100000], ('facility',), 2)
    main._minigame_mode = lambda: 'never'
    main._auto_calibrate_enabled = lambda: False
    main._region_options = lambda: ('auto', None, False)
    main.world_teleports_load = lambda: {}
    main.world_teleports_save = lambda teleports: None
    main.bigmap_plane_set = lambda plane: True
    main.explore_progress_summary = lambda *args: 'facility materials missing'
    main.update_explore_dashboard = lambda *args: None
    main.ui_goto_main = lambda: None
    delays = []
    main.config.task_delay = lambda **kwargs: delays.append(kwargs)
    passes = []

    def collect_plane(plane, actual_record, categories, limit, **kwargs):
        assert actual_record is record
        assert isinstance(limit, Timer)
        passes.append(categories)
        if len(passes) == 1:
            clock.tick(30)
            main._facility_short_items = {wood.item: 10}

    main.collect_plane = collect_plane
    started = time.time()
    main.run()

    assert calls == [pytest.approx(started + 120)]
    assert passes == [('facility',), ('facility',)]
    assert delays == [{'server_update': True}]
