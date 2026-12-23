"""
Gather settings and the plan of a run, offline: options, selection, the order of the legs.
"""
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from alasio.testing.screenshot import image

from module.config.config_file import ConfigFile
from tasks.gather.gather import (GATHER_PLANES, OPTION_EGG, OPTION_NEEDS, Gather, egg_worth, gather_groups,
                                 gather_options, gather_selection, leg_value)
from tasks.gather.keywords import GatherCategory, GatherItem
from tasks.gather.needs import load_needs
from tasks.home.needs import needs_save
from tasks.map.keywords import Teleport
from tasks.map.route.planner import RouteStop, plan_route
from tasks.map.route.record import WILD_EGG_CYCLE
from tasks.map.route.target import select_targets
from tasks.map.route.walk import ROAD, load_walk


def test_options():
    options = gather_options()
    names = [k.name for k in options]
    assert len(names) == len(set(names)) == 5 + 48
    assert all(isinstance(k, GatherCategory) for k in options[:5])
    items = options[5:]
    assert [i.category for i in items] == sorted(i.category for i in items)
    # The generated settings carry the same options, after 订单所需 and 野外的奇波蛋
    config = json.loads(Path(__file__).parents[2].joinpath('module/config/explore/explore_config.json').read_text())
    args = config['card-Gather-Gather']['Gather']
    assert args['Targets']['option'] == [OPTION_NEEDS, OPTION_EGG] + names
    assert args['Planes']['option'] == [f'MapPlane_{p}' for p in GATHER_PLANES]
    assert args['EggTimeLimit']['value'] == 10


def test_selection():
    chosen = gather_selection(['GatherCategory_5', 'GatherItem_3002', 'MapPlane_100000'])
    assert chosen.items == [GatherItem.find(3002)] and chosen.categories == [GatherCategory.find(5)]
    assert chosen.items[0].cn == '岚灵花' and not chosen.eggs and not chosen.needs and chosen
    chosen = gather_selection([OPTION_EGG, OPTION_NEEDS])
    assert chosen.eggs and chosen.needs and not chosen.items and chosen
    assert not gather_selection([])


def test_groups():
    names = ['GatherItem_5003', 'GatherEgg', 'GatherCategory_1']
    together, = gather_groups(names)
    assert together == gather_selection(names)
    # Gather.Order 'listed': one after the other, as the player has them
    stone, egg, berries = gather_groups(names, listed=True)
    assert [item.cn for item in stone.items] == ['尘石'] and not stone.eggs
    assert egg.eggs and not egg.items and not egg.categories
    assert len(berries.categories) == 1 and not berries.eggs


@pytest.mark.parametrize('order, expected', [
    ('efficient', ['eggs', '尘石+浆果']), ('listed', ['尘石', 'eggs', '浆果'])])
def test_run_order(monkeypatch, order, expected):
    from tasks.gather import gather
    calls = []
    config = SimpleNamespace(
        config_name='template', task_delay=lambda **kwargs: None, task_call=lambda task: None,
        Gather=SimpleNamespace(Targets=('GatherItem_5003', 'GatherEgg', 'GatherCategory_1'), Order=order,
                               Planes=('MapPlane_100000',), TimeLimit=30, EggTimeLimit=10))
    monkeypatch.setattr(gather, 'home_coin_guide', lambda config: False)
    monkeypatch.setattr(gather, 'TurnLimit', lambda config, seconds: SimpleNamespace(
        start=lambda: SimpleNamespace(part=lambda seconds: None)))
    monkeypatch.setattr(gather, 'select_targets', lambda plane, items=(), item_categories=(): '+'.join(
        row.cn for row in [*items, *item_categories]))
    main = Gather.__new__(Gather)
    main.config = config
    main.world_teleports_load = lambda: {}
    main.world_teleports_save = lambda teleports: None
    main.ui_goto_main = lambda: None
    main.gather_eggs = lambda *args, **kwargs: calls.append('eggs') or 0
    main.gather_targets = lambda plane, targets, record, deadline: calls.append(targets)
    main.run()
    assert calls == expected


def test_plan_near_landing(planner_clock):
    # The live test route: the 岚灵花 around 狼嚎平原·星脉节点, one leg from that landing
    wolf = Teleport.find(1000001)
    targets = select_targets(100000, items=[GatherItem.find(3002)])
    assert len(targets) == 234 and all(t.kind == 'flower' and t.reborn == '2' for t in targets)
    near = sorted(targets, key=lambda t: (t.position[0] - wolf.landing[0]) ** 2
                  + (t.position[1] - wolf.landing[1]) ** 2)[:10]
    plan = plan_route(near, [wolf], plane=100000)
    assert len(plan.legs) == 1 and len(plan.legs[0].targets) == 10 and not plan.unreachable
    # A little longer than straight (552 m): the shortest ways of the navigation mesh, around the rocks it knows and
    # the bushes, ores and trees of the grid (none crossed but where a stop stands in one), a third on road ground
    assert plan.stats()['metres'] < 552 * 1.2
    walk = load_walk(100000)
    obstacles = walk.mesh_obstacles()
    on_road, here = 0., plan.legs[0].start
    stops = [stop.position for stop in plan.legs[0].stops]
    for point in stops:
        i, j, step, _ = walk._samples(here, point)
        on_road += float((walk.classes[j, i] == ROAD).sum() * step)
        assert not walk._crossings(here, point, obstacles, {here, point})
        here = point
    assert on_road > 0.25 * plan.length


def test_leg_value(planner_clock):
    wolf = Teleport.find(1000001)
    targets = select_targets(100000, items=[GatherItem.find(3002)])
    plan = plan_route(targets, [t for t in Teleport.instances.values() if t.arrival_plane_id == 100000
                                and t.landing and not t.is_gate], plane=100000)
    values = sorted((leg_value(leg) for leg in plan.legs), reverse=True)
    assert values[0] > values[-1] > 0
    assert wolf.cn == '狼嚎平原·星脉节点'


def test_egg_worth(tmp_path):
    from tasks.map.route.extra import reborn_egg_targets
    from tasks.map.route.record import RouteRecord

    record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
    first, fris = reborn_egg_targets(100000)[0], reborn_egg_targets(101000)[0]
    # 20 of 51 nests hold an egg, 30 of 47 on 弗利斯城邦; a placed egg is there
    assert egg_worth(first, record) == 20 / 51 < egg_worth(fris, record) == 30 / 47
    placed = select_targets(100000, categories=['kibo_egg'])[0]
    assert egg_worth(placed) == 1
    # A nest that had an egg is drawn anew like the others
    record.done(first, now=0)
    assert egg_worth(first, record) == 20 / 51


def test_needs(tmp_path, monkeypatch):
    file = str(tmp_path / 'apc.needs.json')
    assert load_needs('apc', file=file) == {}
    # As the homestead writes it: raw materials by (table, id), a currency among them
    monkeypatch.setattr('tasks.home.needs.needs_file', lambda config: ConfigFile('apc', 'needs', folder=str(tmp_path)))
    needs_save(SimpleNamespace(is_template_config=False), 'orders', {
        ('common_item', 303000): 40, ('common_item', 301000): 12, ('currency', 700): 25, ('common_item', 999999): 3,
        ('common_item', 300000): 0})
    data = json.loads(Path(file).read_text())
    assert data['items'] == {'common_item:301000': 12, 'common_item:303000': 40, 'common_item:999999': 3,
                             'currency:700': 25}
    # Gather keeps what is gathered in the field
    assert load_needs('apc', file=file) == {GatherItem.find('风铜矿'): 40, GatherItem.find('尘石'): 12}


class TestGatherRun:
    @image('base/world_day.webp')
    def test_amounts_and_needs(self, main: Gather):
        main.gather_amounts = {}
        main.gather_unreachable = set()
        stone = next(t for t in select_targets(100000, categories=['stone']) if t.object_id == 401032)
        stop = RouteStop(position=stone.position, kind=stone.kind, object_id=stone.object_id, target=stone)

        def interact(stop):
            main.gather_toast_text = '尘石x10'
            return 'done'

        main.gather_interact = interact
        assert main.gather_stop(stop) == 'done' and main.gather_amounts == {GatherItem.find('尘石'): 10}
        # The JP client shows the JP name
        main.gather_interact = lambda stop: setattr(main, 'gather_toast_text', '片塵石X4') or 'done'
        assert main.gather_stop(stop) == 'done' and main.gather_amounts == {GatherItem.find('尘石'): 14}
        main.gather_amounts = {}
        # Item by item, a plane is not visited once the amount is there
        calls = []

        def gather_targets(plane, targets, record, deadline, enough=None, label=''):
            calls.append((label, plane, enough()))
            main.gather_amounts[GatherItem.find(label)] = 99

        main.gather_targets = gather_targets
        needs = {GatherItem.find('尘石'): 30, GatherItem.find('风铜矿'): 5}
        main.gather_needs(needs, [100000, 101000], record=None, deadline=time.time() + 60)
        assert calls == [('尘石', 100000, False), ('风铜矿', 100000, False)]

    @image('base/world_day.webp')
    def test_gather_targets_1451_closed_gates(self, main: Gather, tmp_path, planner_clock):
        from module.config.config_file import ConfigFile
        from tasks.map.route.record import RouteRecord

        main.gather_amounts = {}
        main.gather_unreachable = set()
        main.nav_condition = lambda condition: None
        main.bigmap_plane_set = lambda plane: True
        captured = []
        main.route_run = lambda plan, *args, **kwargs: captured.append(plan)

        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        targets = select_targets(100000, item_categories=[GatherCategory.find(5)])
        assert len(targets) == 1451
        main.gather_targets(100000, targets, record, deadline=time.time() + 60)
        assert len(captured) == 1
        plan = captured[0]
        gates = main.nav_gates_closed(100000)
        open_ids = {t.id for t in main.world_teleports(100000)}
        assert plan.legs and {leg.teleport.id for leg in plan.legs} <= open_ids
        assert all(not any(g.covers(*t.position) for g in gates) for t in plan.targets)
        values = [leg_value(leg, record) for leg in plan.legs]
        assert values == sorted(values, reverse=True)
        # Resolving the top-valued leg produces valid stops cleanly
        assert plan.legs[0].stops
        del main.nav_condition, main.bigmap_plane_set, main.route_run

    @image('base/world_day.webp')
    def test_extra_reborn_eggs_chests_scenic_puzzles_and_gather_eggs(self, main: Gather):
        from tasks.map.route.extra import (
            puzzle_spawner_meta,
            reborn_chest_targets,
            reborn_egg_targets,
            scenic_targets,
            snap_egg_height,
        )

        # 98 respawning wild Kibo Egg nests (51 新芽山谷 + 47 弗利斯城邦)
        e100 = reborn_egg_targets(100000)
        e101 = reborn_egg_targets(101000)
        assert len(e100) == 51 and len(e101) == 47
        assert all(t.kind == 'kibo_egg' and t.height > 0 and t.reborn == WILD_EGG_CYCLE for t in e100 + e101)

        # Snapping a dynamic bigmap marker near a known nest inherits its exact 3D height
        first_egg = e100[0]
        snapped_h = snap_egg_height(100000, (first_egg.position[0] + 1.5, first_egg.position[1] - 1.0))
        assert snapped_h == first_egg.height
        assert snap_egg_height(100000, (99999.0, 99999.0)) == 0.0

        # Gather.gather_egg_targets merges static (6) + bigmap dynamic (with snapped height) + 51 reborn nests
        main.bigmap_egg_markers = lambda _plane: [
            (first_egg.position[0] + 1.0, first_egg.position[1] + 1.0),
            (500.0, 500.0),
        ]
        merged = main.gather_egg_targets(100000, include_reborn=True)
        # 6 static + 2 bigmap + 50 non-overlapping reborn nests = 58
        assert len(merged) >= 57
        snapped_target = next(t for t in merged if abs(t.position[0] - first_egg.position[0]) < 2.0)
        assert snapped_target.height == first_egg.height

        # An egg is looked for from close by, facing it, then after a step away
        egg_stop = RouteStop(
            position=first_egg.position, kind='kibo_egg', object_id=first_egg.object_id, target=first_egg
        )
        faced = []
        main.world_face_spot = lambda position, **kwargs: faced.append((position, kwargs)) or True
        assert main.gather_look_again(egg_stop, 1) and main.gather_look_again(egg_stop, 2)
        assert faced == [(first_egg.position, dict(close=0.3, step_off=off, height=first_egg.height))
                         for off in (False, True)]
        # Direct nest mode (scan_bigmap=False) skips slow bigmap_scan cleanly
        direct = main.gather_egg_targets(100000, include_reborn=True, scan_bigmap=False)
        assert len(direct) == 57

        # 97 daily-respawning Silver Chest spots + 18 Scenic Photo Points + puzzle element metadata
        assert len(reborn_chest_targets(100000)) == 46
        assert len(reborn_chest_targets(101000)) == 48
        assert len(reborn_chest_targets(200000)) == 3
        assert len(scenic_targets(100000)) == 10
        assert len(scenic_targets(101000)) == 8
        meta = puzzle_spawner_meta(6021110)
        assert meta is not None and meta['name'] == '菜鸡喷泉' and meta['element'] == '冰'
        meta_fire = puzzle_spawner_meta(6020270)
        assert meta_fire is not None and meta_fire['name'] == '缠绕石碑' and meta_fire['element'] == '火'

    @image('base/world_day.webp')
    def test_eggs_of_both_maps(self, main: Gather, tmp_path):
        from module.config.config_file import ConfigFile
        from tasks.map.route.record import RouteRecord
        from tasks.map.world.world import RouteRun

        main.gather_unreachable = set()
        main.nav_condition = lambda condition: None
        main.bigmap_plane_set = lambda plane: True
        ran = []
        aborted = {}

        def route_run(plan, handler, record=None, deadline=None, enough=None):
            ran.append(plan)
            run = RouteRun()
            run.done = 1
            run.aborted = aborted.get(plan.plane, '')
            return run

        main.route_run = route_run
        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        assert main.gather_eggs([100000, 101000], record, time.time() + 60) == len(ran)
        # The best leg first, whatever its map: 弗利斯城邦 has more filled nests, it gets its turn
        legs = [leg for plan in ran for leg in plan.legs]
        values = [leg_value(leg, record, egg_worth) for leg in legs]
        assert values == sorted(values, reverse=True)
        assert ran[0].plane == 101000 and {plan.plane for plan in ran} == {100000, 101000}
        assert all(a.plane != b.plane for a, b in zip(ran, ran[1:]))
        # A map that gave up does not end the other one, the time does
        ran.clear()
        aborted[101000] = 'failures'
        main.gather_eggs([100000, 101000], record, time.time() + 60)
        assert [plan.plane for plan in ran].count(101000) == 1 and ran[-1].plane == 100000
        ran.clear()
        aborted[101000] = 'time'
        main.gather_eggs([100000, 101000], record, time.time() + 60)
        assert len(ran) == 1
        # 家园币攻略模式: map by map in the player's order, the legs by leg_value as before
        ran.clear()
        assert main.gather_eggs([100000, 101000], record, time.time() + 60, guide=True) == 2
        assert [plan.plane for plan in ran] == [100000, 101000]
        for plan in ran:
            values = [leg_value(leg, record) for leg in plan.legs]
            assert values == sorted(values, reverse=True)
        del main.nav_condition, main.bigmap_plane_set, main.route_run

    def test_gather_lazy_state_without_run(self):
        from tasks.gather.gather import Gather
        g = Gather.__new__(Gather)
        assert g.gather_amounts == {}
        assert g.gather_unreachable == set()
        g.gather_unreachable.add(999999)
        assert 999999 in g.gather_unreachable
