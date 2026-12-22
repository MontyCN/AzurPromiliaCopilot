"""Tests for the Home Advanced Economy Brain (tasks/home/advanced_planner.py)."""
from __future__ import annotations


from tasks.home.advanced_planner import (
    all_technologies,
    all_totems,
    load_advanced_data,
    plan_tech_tree,
    plan_totem_upgrades,
)


def test_distilled_dataset_counts():
    data = load_advanced_data()
    counts = data['meta']['counts']
    assert counts['technologies'] == 99
    assert counts['dna_trees'] == 15
    assert counts['wild_stations'] == 36
    assert counts['totems'] == 150
    assert counts['exchange_items'] == 404
    assert counts['exchange_events'] == 7
    assert len(all_technologies()) == 99
    assert len(all_totems()) == 150


def test_plan_tech_tree_topological_order_all_99():
    plan = plan_tech_tree(unlocked_ids=[], inventory=None, home_level=60)
    assert len(plan) == 99

    seen_types: set[int] = set()
    for item in plan:
        for pre in item.node.pre_types:
            assert pre in seen_types, f'Tech {item.node.id} scheduled before prerequisite {pre}'
        seen_types.add(item.node.type)
        assert item.level_met
        assert item.affordable


def test_plan_tech_tree_respects_level_category_and_budget():
    # Low level restricts higher-tier techs
    lv10 = plan_tech_tree(unlocked_ids=[], inventory={201: 2, 202: 1, 204: 0}, home_level=10)
    assert len(lv10) > 0
    assert all(item.node.player_level <= 10 for item in lv10)
    assert all(item.node.home_level <= 10 for item in lv10)

    # Category 1 (工业) budget: root 1000201 costs 0 pts, plus 2 paid nodes = 3 affordable
    cat1 = plan_tech_tree(unlocked_ids=[], inventory={('currency', 201): 2}, home_level=15, category=1)
    assert all(item.node.category == 1 for item in cat1)
    affordable_paid = [item for item in cat1 if item.affordable and item.cost_points > 0]
    assert sum(item.cost_points for item in affordable_paid) == 2

    # Already-unlocked nodes (by tech id or type id) are excluded
    unlocked = [1000201, 11005]
    after = plan_tech_tree(unlocked_ids=unlocked, inventory=None, home_level=15, category=1)
    returned_ids = {item.node.id for item in after}
    assert 1000201 not in returned_ids
    assert 1100501 not in returned_ids
    # Dependent of 11005 (1101001) must still be reachable
    assert 1101001 in returned_ids


def test_plan_tech_tree_roi_priorities():
    # With roots unlocked, production unlocks & harvest yield outrank stamina-only buffs
    roots = [1000201, 2000101, 3000101]
    plan = plan_tech_tree(unlocked_ids=roots, inventory=None, home_level=60)
    by_id = {item.node.id: item for item in plan}
    # 基础工业I (production unlock) vs 采矿减耗I (stamina_efficiency)
    assert by_id[1100501].intrinsic_score > by_id[1010201].intrinsic_score
    # 土壤活性化II (harvest_yield) vs 采矿减耗I (stamina_efficiency)
    assert by_id[2007501].intrinsic_score > by_id[1010201].intrinsic_score
    # 作坊丰产I (all collection stations) vs 采矿减耗I (stamina_efficiency)
    assert by_id[1002501].intrinsic_score > by_id[1010201].intrinsic_score


def test_plan_totem_upgrades():
    recs = plan_totem_upgrades(current_levels={140001: 1}, inventory={103: 15000}, preferred_stat_ids=[52])
    assert len(recs) == 10
    fire = next(r for r in recs if r.node.build_id == 140001)
    assert fire.node.lv == 2
    assert fire.coin_cost == 20000
    assert fire.affordable is False
    hp_totem = next(r for r in recs if r.node.build_id == 140010)
    assert hp_totem.node.lv == 1
    assert hp_totem.affordable is True
