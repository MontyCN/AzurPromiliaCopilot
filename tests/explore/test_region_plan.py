from types import SimpleNamespace

from module.config.config_file import ConfigFile
from tasks.explore.panel import RegionExploreStats
from tasks.explore.region_plan import (
    ALL_REGION_TOKENS,
    ExplorePanelStore,
    active_focus_text,
    build_region_plan,
    filter_targets_by_regions,
    parse_region_tokens,
    resolve_active_planes,
    sync_explore_dashboard,
)
from tasks.map.route.extra import story_object_ids
from tasks.map.route.planner import RouteLeg, RouteStop
from tasks.map.route.record import RouteRecord
from tasks.map.route.target import RouteTarget, select_targets


def test_non_story_totals_match_official_explore_panel():
    # Official 探索度 panel sums:
    # 100000 新芽山谷: 59 星律, 23 乌咪, 90 解谜
    # 101000 弗利斯城邦: 46 星律, 33 乌咪, 75 解谜
    s100 = story_object_ids(100000)
    s101 = story_object_ids(101000)
    assert len([t for t in select_targets(100000, categories=['wumi']) if t.object_id not in s100]) == 23
    assert len([t for t in select_targets(101000, categories=['wumi']) if t.object_id not in s101]) == 33
    puz_kinds = ['kibo_puzzle', 'spirit_puzzle', 'creature_puzzle']
    assert len([t for t in select_targets(100000, categories=puz_kinds) if t.object_id not in s100]) == 90
    assert len([t for t in select_targets(101000, categories=puz_kinds) if t.object_id not in s101]) == 75


def test_parse_and_resolve_specifiable_subregions():
    parsed = parse_region_tokens(ALL_REGION_TOKENS)
    assert len(parsed) == 10
    assert parsed[0] == (100000, 100001, '倚风林地')
    assert parsed[-1] == (200000, 0, '夏露露村')

    # Custom mode derives plane order directly from user's selected sub-regions
    planes = resolve_active_planes(
        ('MapPlane_100000', 'MapPlane_101000', 'MapPlane_200000'),
        region_mode='custom',
        configured_regions=('MapRegion_101002', 'MapRegion_100005'),
    )
    assert planes == [101000, 100000]

    # Auto mode skips planes that have zero enabled sub-regions
    planes_auto = resolve_active_planes(
        ('MapPlane_100000', 'MapPlane_101000', 'MapPlane_200000'),
        region_mode='auto',
        configured_regions=('MapRegion_101003',),
    )
    assert planes_auto == [101000]


def test_ending_scan_keeps_the_challenge_counts_from_the_post_sweep_audit(tmp_path):
    file = ConfigFile('apc', 'explore_panel', folder=str(tmp_path))
    owner = ExplorePanelStore(file)
    owner.save_plane_stats(100000, [
        RegionExploreStats(100000, 100003, '缘岩山地', challenge=(14, 26)),
        RegionExploreStats(100000, 100005, '迹影崖谷', challenge=(18, 34)),
    ])
    # WorldExplore retains the owner while both plane audits and the
    # nested minigame sweep open their own handles on the same file.
    first = ExplorePanelStore(file)
    second = ExplorePanelStore(file)
    owner.set_active_scan(100000, 100005, '迹影崖谷', 'minigame')
    first.save_plane_stats(100000, [
        RegionExploreStats(100000, 100003, '缘岩山地', challenge=(15, 26)),
        RegionExploreStats(100000, 100005, '迹影崖谷', challenge=(19, 34)),
    ])
    second.save_plane_stats(101000, [RegionExploreStats(101000, 101003, '迷迹森林', challenge=(15, 33))])
    assert ExplorePanelStore(file).get_active_scan()['category'] == 'minigame'
    owner.set_active_scan(100000, 100005, '迹影崖谷', active=False)
    for store in (owner, ExplorePanelStore(file)):
        assert store.region_stats(100000, 100003).challenge == (15, 26)
        assert store.region_stats(100000, 100005).challenge == (19, 34)
        assert store.region_stats(101000, 101003).challenge == (15, 33)
        assert not store.get_active_scan()['active']


def test_partial_reaudit_with_old_handle_keeps_the_most_recent_unread_count(tmp_path):
    file = ConfigFile('apc', 'explore_panel', folder=str(tmp_path))
    first = ExplorePanelStore(file)
    first.save_plane_stats(100000, [RegionExploreStats(100000, 100003, '缘岩山地', challenge=(14, 26))])
    newer = ExplorePanelStore(file)
    newer.save_plane_stats(100000, [RegionExploreStats(100000, 100003, '缘岩山地', challenge=(15, 26))])
    first.save_plane_stats(100000, [RegionExploreStats(100000, 100003, '缘岩山地', puzzle=(9, 12))])
    fresh = ExplorePanelStore(file)
    assert fresh.region_stats(100000, 100003).challenge == (15, 26)
    assert fresh.region_stats(100000, 100003).puzzle == (9, 12)
    assert fresh.plane_updated_at(100000) == newer.plane_updated_at(100000)


def test_smart_auto_and_custom_region_plan_and_leg_ordering(tmp_path):
    store = ExplorePanelStore(ConfigFile('apc', 'explore_panel', folder=str(tmp_path)))
    store.save_plane_stats(
        100000,
        [
            RegionExploreStats(100000, 100001, '倚风林地', percent=64, astraxiom=(13, 14)),
            RegionExploreStats(100000, 100002, '雾叶密林', percent=49, astraxiom=(6, 9)),
            RegionExploreStats(100000, 100003, '缘岩山地', percent=100, astraxiom=(11, 11)),
            RegionExploreStats(100000, 100004, '狼嚎平原', percent=62, astraxiom=(9, 12)),
            RegionExploreStats(100000, 100005, '迹影崖谷', percent=31, astraxiom=(6, 13)),
        ],
    )

    t_yifeng = RouteTarget((0.0, 0.0), 'astraxiom', 1, 8001700, 100000, region=100001)
    t_wuye_1 = RouteTarget((1.0, 0.0), 'astraxiom', 2, 8001700, 100000, region=100002)
    t_wuye_2 = RouteTarget((2.0, 0.0), 'wumi', 3, 6021230, 100000, region=100002)
    t_jiying_1 = RouteTarget((3.0, 0.0), 'astraxiom', 4, 8001700, 100000, region=100005)
    t_jiying_2 = RouteTarget((4.0, 0.0), 'astraxiom', 5, 8001700, 100000, region=100005)
    t_jiying_3 = RouteTarget((5.0, 0.0), 'kibo_puzzle', 6, 6021110, 100000, region=100005)
    targets = [t_jiying_1, t_jiying_2, t_jiying_3, t_wuye_1, t_wuye_2, t_yifeng]

    # 1. Smart Auto: skips 100% regions (缘岩山地, 狼嚎平原) and ranks
    #    倚风林地 (1 left, 64%) -> 雾叶密林 (2 left) -> 迹影崖谷 (3 left)
    auto_plan = build_region_plan(100000, targets, panel_store=store, region_mode='auto')
    selected = [d for d in auto_plan if d.status == 'selected']
    done_100 = [d.region_cn for d in auto_plan if d.status == 'done_100']
    assert [d.region_cn for d in selected] == ['倚风林地', '雾叶密林', '迹影崖谷']
    assert set(done_100) == {'缘岩山地', '狼嚎平原'}
    assert '倚风林地(64% 剩1项)' in active_focus_text(100000, auto_plan)

    # 2. Custom sub-region selection: strictly respects user's order 迹影崖谷 -> 雾叶密林 and excludes 倚风林地
    filtered = filter_targets_by_regions(
        100000, targets, region_mode='custom', configured_regions=('MapRegion_100005', 'MapRegion_100002')
    )
    assert {t.region for t in filtered} == {100005, 100002}
    custom_plan = build_region_plan(
        100000, filtered, panel_store=store, region_mode='custom',
        configured_regions=('MapRegion_100005', 'MapRegion_100002'),
    )
    assert [d.region_cn for d in custom_plan if d.status == 'selected'] == ['迹影崖谷', '雾叶密林']
    assert '倚风林地' in {d.region_cn for d in custom_plan if d.status == 'excluded'}


def test_lowest_percentage_first(tmp_path):
    store = ExplorePanelStore(ConfigFile('lowest', 'explore_panel', folder=str(tmp_path)))
    planes = (100000, 101000, 200000)
    # No panel read yet: the order the player gave
    assert resolve_active_planes(planes, region_mode='lowest', panel_store=store) == [100000, 101000, 200000]
    percent = {100001: 100, 100002: 71, 100003: 64, 100004: 90, 100005: 64, 101001: 58, 101002: 40, 101003: 77}
    for plane in (100000, 101000):
        store.save_plane_stats(plane, [
            RegionExploreStats(plane=plane, region_id=rid, region_cn='', percent=value)
            for rid, value in percent.items() if rid // 1000 * 1000 == plane
        ])
    assert resolve_active_planes(planes, region_mode='lowest', panel_store=store) == [101000, 100000, 200000]
    assert resolve_active_planes(planes, region_mode='auto', panel_store=store) == [100000, 101000, 200000]
    # Only the sub-regions the player chose count
    chosen = ['MapRegion_100003', 'MapRegion_101003']
    assert resolve_active_planes(planes, 'lowest', chosen, panel_store=store) == [100000, 101000]

    first = [d for d in build_region_plan(100000, select_targets(100000, categories=['chest']),
                                                panel_store=store, region_mode='lowest') if d.status == 'selected']
    assert [d.official_pct for d in first] == sorted(d.official_pct for d in first)
    assert first[0].official_pct == 64 and '最低优先' in first[0].reason
    # 融冬湖 has no fixed chest left to plan, 终战之痕 (101004) was not read: after the ones known
    second = [d.region_id for d in build_region_plan(101000, select_targets(101000, categories=['chest']),
                                                     panel_store=store, region_mode='lowest') if d.status == 'selected']
    assert second[:2] == [101001, 101003] and set(second[2:]) <= {101004}


def test_sync_explore_dashboard_uses_official_panel_and_live_focus(tmp_path):
    class _DynCard:
        def __init__(self):
            self.pair = None

        def set(self, v, t):
            self.pair = (v, t)

    class _PlannerCard:
        Progress = 0
        Eta = ''
        Value = 0
        Total = 0
        Time = None

    store = ExplorePanelStore(ConfigFile('apc', 'explore_panel', folder=str(tmp_path)))
    store.save_plane_stats(
        100000,
        [
            RegionExploreStats(
                100000, 100001, '倚风林地', percent=64, astraxiom=(13, 14), facilities=(5, 5), scenic=(2, 2)
            ),
            RegionExploreStats(
                100000, 100002, '雾叶密林', percent=49, astraxiom=(6, 9), facilities=(4, 4), scenic=(2, 2)
            ),
            RegionExploreStats(
                100000, 100003, '缘岩山地', percent=44, astraxiom=(6, 11), facilities=(3, 3), scenic=(1, 1)
            ),
            RegionExploreStats(
                100000, 100004, '狼嚎平原', percent=62, astraxiom=(9, 12), facilities=(4, 4), scenic=(2, 2)
            ),
            RegionExploreStats(
                100000, 100005, '迹影崖谷', percent=31, astraxiom=(6, 13), facilities=(3, 3), scenic=(2, 3)
            ),
        ],
    )
    rec = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
    s100 = story_object_ids(100000)
    first_chest = next(t for t in select_targets(100000, categories=['chest']) if t.object_id not in s100)
    rec.done(first_chest)

    cfg = SimpleNamespace(
        is_template_config=True,
        ExploreOverall=_PlannerCard(),
        ExploreChest=_DynCard(),
        ExploreFacility=_DynCard(),
        ExploreBoss=_DynCard(),
        ExploreAstraxiom=_DynCard(),
        ExploreWumi=_DynCard(),
        ExploreScenic=_DynCard(),
        ExplorePuzzle=_DynCard(),
        ExploreChallenge=_DynCard(),
    )
    summary = sync_explore_dashboard(cfg, rec, panel_store=store, focus_text='进行中: 雾叶密林(49% 剩6项)')
    # Plane 100000 official astraxiom = 40/59, plus cold 101000 = 0/46 -> 40/105
    assert summary['astraxiom'] == (40, 105)
    assert summary['facility'] == (19, 35)
    assert summary['scenic'] == (9, 18)
    assert summary['chest'] == (1, 83)
    assert summary['challenge'][1] == 292
    assert cfg.ExploreChest.pair == (1, 83)
    assert cfg.ExploreFacility.pair == (19, 35)
    assert cfg.ExploreChallenge.pair[1] == 292
    assert cfg.ExploreOverall.Eta == '进行中: 雾叶密林(49% 剩6项)'
    assert cfg.ExploreOverall.Value > 0 and cfg.ExploreOverall.Total > 0


def test_per_subregion_route_isolation_and_recessed_overhang_detection(monkeypatch):
    from tasks.explore import collectibles as col
    from tasks.explore.collectibles import WorldCollectibles
    from tasks.explore.region_plan import build_region_plan, group_targets_by_decisions
    from tasks.map.control.control import MapControl
    from tasks.map.route.planner import RoutePlan
    from tasks.map.route.target import RouteTarget

    # 1. Sub-region route planning strictly isolates buckets so #1 never bleeds into #3 across borders
    t_mylin = RouteTarget((-460.0, 120.0), 'wumi', 11, 6021230, 100000, region=100002, height=123.0)
    t_yifeng_a = RouteTarget((80.0, -340.0), 'astraxiom', 12, 8001700, 100000, region=100001, height=130.0)
    t_yifeng_b = RouteTarget((90.0, -350.0), 'astraxiom', 13, 8001700, 100000, region=100001, height=132.0)
    t_jiying = RouteTarget((-260.0, 376.0), 'astraxiom', 14, 8001700, 100000, region=100005, height=210.0)
    all_targets = [t_jiying, t_yifeng_a, t_mylin, t_yifeng_b]

    decisions = build_region_plan(100000, all_targets, region_mode='custom',
                                  configured_regions=[100002, 100005, 100001])
    buckets = group_targets_by_decisions(100000, all_targets, decisions)
    assert [d.region_id for d, _ in buckets] == [100002, 100005, 100001]
    assert [[t.object_id for t in ts] for _, ts in buckets] == [[11], [14], [12, 13]]

    planned_batches = []

    def fake_plan_route(targets, teleports, plane=None, walk=None, roads=True):
        rids = [t.region for t in targets]
        planned_batches.append((rids, walk))
        leg = RouteLeg(
            teleport=None,
            stops=[RouteStop(position=t.position, kind=t.kind, target=t) for t in targets],
            length=10.0,
        )
        return RoutePlan(plane=plane or 100000, legs=[leg], unreachable=[])

    captured_legs = []
    wc = WorldCollectibles.__new__(WorldCollectibles)
    wc.world_teleports = lambda pid: ['tp']
    wc.world_open_sky_teleports = lambda pid, tps=None: ['tp']
    wc.collectible_targets = lambda pid, rec, categories=None, allow_flight=True, **kw: all_targets
    wc.nav_has_roof_above = lambda pid, pos, h: False
    wc.nav_walk = lambda pid: 'WALK'
    wc.route_run = lambda plan, cb, **kw: captured_legs.extend(plan.legs) or None
    wc.update_explore_dashboard = lambda rec, **kw: None
    wc._collect_aerial_pass = False

    monkeypatch.setattr(col, 'plan_route', fake_plan_route)
    wc.collect_plane(100000, record=None, categories=('astraxiom', 'wumi'),
                     allow_flight=True, region_mode='custom', regions=[100002, 100005, 100001])
    assert planned_batches == [([100002], False), ([100005], False), ([100001, 100001], False)]
    assert [[s.target.region for s in leg.stops] for leg in captured_legs] == [
        [100002], [100005], [100001, 100001]
    ]

    # 2. Recessed under-overhang Wumi 2610144 (-697.1, -34.9, y=126.2 under y=131.6 shelf) is roof-covered,
    #    whereas open clifftop Scenic 400339 (-258.4, 309.2, y=196.9) remains open-air.
    mc = MapControl.__new__(MapControl)
    assert mc.nav_has_roof_above(100000, (-697.1, -34.9), 126.2) is True
    assert mc.nav_has_roof_above(100000, (-258.4, 309.2), 196.9) is False

