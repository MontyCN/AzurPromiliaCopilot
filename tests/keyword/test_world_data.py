"""
Golden tests of the generated world bosses, gathering and kibo keywords (tasks/{world,gather,kibo}/keywords).
"""
import json
import os

from dev_tools.keyword_extract import ROOT
from tasks.gather.keywords import CollectionBuilding, GatherCategory, GatherItem
from tasks.item.keywords import resolve_item
from tasks.kibo.keywords import KiboEgg, KiboLabour, KiboSpecies
from tasks.map.keywords import MapPlace, MapPlane, point_in_polygon
from tasks.world.keywords import WorldBoss


def load_objects(plane):
    with open(os.path.join(ROOT, 'assets', 'map', str(plane), 'objects.json'), encoding='utf-8') as f:
        return json.load(f)


def test_counts():
    assert len(WorldBoss.instances) == 27
    assert (len(GatherCategory.instances), len(GatherItem.instances), len(CollectionBuilding.instances)) == (5, 48, 36)
    assert (len(KiboSpecies.instances), len(KiboEgg.instances), len(KiboLabour.instances)) == (259, 94, 9)


def test_gather_items():
    berry = GatherItem.find('红果')
    assert berry.category_keyword.cn == '浆果' and berry.item_keyword.cn == '红果'
    assert os.path.exists(os.path.join(ROOT, berry.item_keyword.icon_file))
    assert berry.spawners == (11000, 11001, 11002, 11003) and dict(berry.planes) == {100000: 75, 101000: 42}
    copper = GatherItem.find('风铜矿')
    assert copper.category_keyword.cn == '建材' and copper.item == 303000
    # Every node of a gather item is in objects.json under a gathering category
    data = load_objects(100000)['objects']
    spawners = {row[4]: category for category, rows in data.items() for row in rows}
    assert spawners[11000] == 'fruit' and spawners[10650] == 'ore' and spawners[11510] == 'fibre'
    placed = sum(1 for category in ('stone', 'ore', 'fruit', 'herb', 'crop', 'tree', 'flower', 'fibre')
                 for row in data[category] if row[4] in copper.spawners)
    assert placed == dict(copper.planes)[100000]


def test_collection_buildings():
    mill = CollectionBuilding.find('狼嚎平原伐木场')
    assert mill.collection_type == 1 and mill.region.cn == '狼嚎平原' and mill.marker == 1002001
    assert mill.position == (-222.25, -629.21) and mill.levels[0] == 1110101
    assert os.path.exists(os.path.join(ROOT, mill.icon_file))


"""
Bosses and kibo
"""


def test_world_bosses():
    kinds = {}
    for boss in WorldBoss.instances.values():
        kinds[(boss.plane_id, boss.kind)] = kinds.get((boss.plane_id, boss.kind), 0) + 1
    assert kinds == {(100000, 'boss'): 5, (100000, 'elite'): 10, (101000, 'boss'): 2, (101000, 'phantom'): 2,
                     (101000, 'elite'): 8}
    boar = WorldBoss.find('铁鬃霸主')
    assert boar.enemy_group == 102 and boar.enemies == (400062,) and boar.position == (-154.11, -326.54)
    assert boar.landing == (-161.681, -367.974) and boar.appear == '2007#106013' and boar.reborn == '6|60'
    assert boar.region.cn == '狼嚎平原' and boar.pet_keyword.cn == '铁鬃霸主'
    assert boar.first_chest == 101 and resolve_item(boar.first_chest_reward[0]) is not None
    assert (boar.group_type, boar.battle_radius) == (0, 30)
    assert WorldBoss.find('巨刺凶鸟').group_type == 1
    assert boar.hp_bars == (4, 7) and WorldBoss.find('钻山蜥').hp_bars == ()
    assert WorldBoss.find('幻域兽·柯瑞夏').kind == 'phantom'
    assert all(b.landing == () for b in WorldBoss.instances.values() if b.kind == 'elite')


def test_kibo():
    wolf = KiboSpecies.find('迅狼')
    assert wolf.catchable and wolf.element == (2,)
    assert MapPlace.find('猎影丘陵') in wolf.habitat_places
    assert [(KiboLabour.find(w.labour).cn, w.score) for w in wolf.labour] == [('伐木', (20, 35))]
    assert dict(wolf.wild)[100000] > 0
    assert KiboEgg.find('火花雀蛋').pet_keyword.cn == '火花雀'
    assert KiboEgg.find('普通的恩赞奇波蛋').pet == 0
    assert all(e.hatch_seconds == 18000 for e in KiboEgg.instances.values())
    for species in KiboSpecies.instances.values():
        for habitat in species.habitat:
            plane = MapPlane.find(habitat.plane)
            if habitat.place:
                place = MapPlace.find(habitat.place)
                assert place.plane_id == plane.id
            assert point_in_polygon(*habitat.position, ((-1e4, -1e4), (1e4, -1e4), (1e4, 1e4), (-1e4, 1e4)))
