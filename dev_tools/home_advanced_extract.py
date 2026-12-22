"""
Distill compact advanced homestead economy datasets from AzurPromiliaData into
``assets/home/advanced_data.json`` so packaged APC builds run with zero runtime
dependency on ``/root/AzurPromiliaData``.

Sources (``tables-3325092/tables/`` + optional ``apc-3325092/collection_buildings.json``):
- ``home_technology.json`` (99) + ``home_technology_tree.json`` (99) + ``home_technology_type.json`` (3)
- ``home_dnatree.json`` (15) enriched with ``home_seeds.json``
- ``home_collection_world.json`` (36) enriched with ``home_building_collection.json`` & projected coordinates
- ``home_totem.json`` (150)
- ``home_exchange_item.json`` (404), ``home_exchange_event.json`` (7), ``home_exchange_tag.json`` (15),
  ``home_exchange_sell_extrareward.json`` (4)
- ``home_building_collectionplan.json`` + ``home_drop.json`` (what the gathering buildings bring a day)

Usage::

    python -m dev_tools.home_advanced_extract \\
        --tables /root/AzurPromiliaData/output/tables-3325092/tables \\
        --projection /root/AzurPromiliaData/output/apc-3325092
"""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / 'assets' / 'home' / 'advanced_data.json'
DEFAULT_TABLES = Path('/root/AzurPromiliaData/output/tables-3325092/tables')
DEFAULT_PROJECTION = Path('/root/AzurPromiliaData/output/apc-3325092')

_TAG_RE = re.compile(r'<[^>]+>')
_REF_TABLES = {
    1: 'hero',
    3: 'common_item',
    5: 'pet',
    9: 'soulessence',
    10: 'currency',
    12: 'mount',
    13: 'home_building',
    14: 'pet_egg',
    15: 'accessory',
    20: 'task_item',
    25: 'mount_saddle',
}


def _strip_tags(text: str) -> str:
    return _TAG_RE.sub('', text or '').strip()


def _load_table(tables_dir: Path, name: str) -> dict[str, Any]:
    with open(tables_dir / f'{name}.json', encoding='utf-8') as f:
        return json.load(f)


def _text(table_data: dict[str, Any], key: Any, locale: str = 'zh-CN') -> str:
    if not key:
        return ''
    texts = table_data.get('texts', {}).get(locale, {})
    return _strip_tags(str(texts.get(str(key), '')))


def _int_list(raw: Any, sep: str = '|') -> list[int]:
    if not raw:
        return []
    out: list[int] = []
    for part in str(raw).split(sep):
        token = part.strip()
        if token and token.lstrip('-').isdigit():
            out.append(int(token))
    return out


def _parse_refs(raw: Any) -> list[list[Any]]:
    """Parse ``type#id#amount|...`` into ``[[table_name, item_id, amount], ...]``."""
    if not raw:
        return []
    out: list[list[Any]] = []
    for entry in str(raw).split('|'):
        parts = [p.strip() for p in entry.split('#') if p.strip()]
        if len(parts) >= 3 and all(p.lstrip('-').isdigit() for p in parts[:3]):
            ref_type, item_id, amount = int(parts[0]), int(parts[1]), int(parts[2])
            out.append([_REF_TABLES.get(ref_type, f'type_{ref_type}'), item_id, amount])
    return out


def _parse_condition_level(condition: str, prefix: str) -> int:
    for part in (condition or '').split('|'):
        head, _, val = part.partition('#')
        if head == prefix and val.isdigit():
            return int(val)
    return 0


def _grow_seconds(grow_param: str, pre_harvest_param: str) -> tuple[int, int]:
    stages = 0
    for part in (grow_param or '').split('|'):
        _, _, sec = part.partition('#')
        if sec.isdigit():
            stages += int(sec)
    regrow = 0
    if pre_harvest_param:
        parts = pre_harvest_param.split('|')
        if len(parts) >= 2 and parts[1].isdigit():
            regrow = int(parts[1])
    return stages + regrow, regrow


def extract_technologies(tables_dir: Path) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    tech = _load_table(tables_dir, 'home_technology')
    tree = _load_table(tables_dir, 'home_technology_tree')
    ttype = _load_table(tables_dir, 'home_technology_type')

    categories: dict[str, dict[str, Any]] = {}
    for row in ttype['rows']:
        cat_id = int(row['categroy'])
        categories[str(cat_id)] = {
            'id': cat_id,
            'name': _text(ttype, row.get('technologyName')),
            'currency_id': int(row.get('technologyCurrencyId') or 0),
            'exp_daily_cap': int(row.get('expUpperLimit') or 0),
        }

    tree_by_type = {int(row['id']): row for row in tree['rows']}
    out: list[dict[str, Any]] = []
    for row in sorted(tech['rows'], key=lambda r: int(r['id'])):
        tech_type = int(row['type'])
        node = tree_by_type.get(tech_type, {})
        cat_id = int(node.get('category') or 0)
        cond = str(row.get('unlockCondi1') or '')
        out.append({
            'id': int(row['id']),
            'type': tech_type,
            'name': _text(tech, row.get('objName')) or _text(tree, node.get('name')) or str(tech_type),
            'level': int(row.get('level') or 1),
            'category': cat_id,
            'currency_id': categories.get(str(cat_id), {}).get('currency_id', 0),
            'point': int(row.get('point') or 0),
            'player_level': _parse_condition_level(cond, '2004'),
            'home_level': _parse_condition_level(cond, '15017'),
            'condition': cond,
            'pre_types': _int_list(node.get('pretechnologyTypeId')),
            'post_types': _int_list(node.get('posttechnologyTypeId')),
            'is_recommend': bool(node.get('isRecommend')),
            'is_auto_unlock': bool(node.get('isAutoUnlock')),
            'new_products': _int_list(row.get('newTechnologyProduct')),
            'buffs': _int_list(row.get('buffId')),
            'buff_params': str(row.get('buffParams') or ''),
            'effect': _text(tech, row.get('effectDescription')),
        })
    return out, categories


def extract_dna_trees(tables_dir: Path) -> list[dict[str, Any]]:
    dna = _load_table(tables_dir, 'home_dnatree')
    seeds = _load_table(tables_dir, 'home_seeds')
    seed_by_id = {int(row['id']): row for row in seeds['rows']}
    dna_ids = {int(row['id']) for row in dna['rows']}

    prev_map: dict[int, int] = {}
    for row in dna['rows']:
        sid = int(row['id'])
        seed = seed_by_id.get(sid, {})
        nxt = int(seed.get('nextLevelSeedId') or 0)
        if nxt in dna_ids:
            prev_map[nxt] = sid

    out: list[dict[str, Any]] = []
    for row in sorted(dna['rows'], key=lambda r: int(r['id'])):
        sid = int(row['id'])
        seed = seed_by_id.get(sid, {})
        grow_sec, regrow_sec = _grow_seconds(
            str(seed.get('growParam') or ''),
            str(seed.get('preHarvestParam') or ''),
        )
        cancel_refs = _parse_refs(seed.get('cancelWithdraw'))
        seed_item_id = cancel_refs[0][1] if cancel_refs else 0
        nxt = int(seed.get('nextLevelSeedId') or 0)
        if nxt not in dna_ids:
            nxt = 0
        purple_steps = _int_list(row.get('harvestPurple'))
        out.append({
            'id': sid,
            'family': _text(seeds, seed.get('cropName')) or f'DNATree_{sid}',
            'crop_id': int(seed.get('cropID') or 0),
            'star': int(seed.get('cropStar') or 1),
            'tree_type': int(row.get('treeType') or 0),
            'pool_id': int(row.get('poolID') or 0),
            'num': int(row.get('num') or 1),
            'seed_item_id': seed_item_id,
            'prev_id': prev_map.get(sid, 0),
            'next_id': nxt,
            'grow_seconds': grow_sec,
            'regrow_seconds': regrow_sec,
            'field_types': _int_list(seed.get('fieldType')),
            'gold_rates': _int_list(row.get('harvestGold')),
            'purple_pity_steps': len(purple_steps),
        })
    return out


def extract_wild_stations(tables_dir: Path, projection_dir: Path | None) -> list[dict[str, Any]]:
    world_col = _load_table(tables_dir, 'home_collection_world')
    col_type = _load_table(tables_dir, 'home_building_collection_type')
    col_build = _load_table(tables_dir, 'home_building_collection')

    type_names = {int(r['id']): _text(col_type, r.get('name')) for r in col_type['rows']}
    levels_by_group: dict[int, list[dict[str, Any]]] = {}
    for row in col_build['rows']:
        gid = int(row['groupId'])
        levels_by_group.setdefault(gid, []).append({
            'id': int(row['id']),
            'level': int(row.get('level') or 1),
            'pet_capacity': int(row.get('petCapacity') or 0),
            'materials': _parse_refs(row.get('material')),
        })
    for rows in levels_by_group.values():
        rows.sort(key=lambda r: r['level'])

    projected_by_id: dict[int, dict[str, Any]] = {}
    if projection_dir is not None:
        proj_file = projection_dir / 'collection_buildings.json'
        if proj_file.exists():
            with open(proj_file, encoding='utf-8') as f:
                for rec in json.load(f):
                    projected_by_id[int(rec['id'])] = rec

    out: list[dict[str, Any]] = []
    for row in sorted(world_col['rows'], key=lambda r: int(r['id'])):
        sid = int(row['id'])
        proj = projected_by_id.get(sid, {})
        pos = proj.get('position') or []
        pos_list = [round(float(v), 3) for v in pos] if len(pos) == 3 else []
        gid = int(row.get('groupId') or 0)
        ctype = int(row.get('collectionType') or 0)
        out.append({
            'id': sid,
            'name': (proj.get('name') or {}).get('zh-CN') or _text(world_col, row.get('name')),
            'local_name': (proj.get('local_name') or {}).get('zh-CN') or _text(world_col, row.get('localName')),
            'collection_type': ctype,
            'collection_type_name': (
                (proj.get('collection_type_name') or {}).get('zh-CN') or type_names.get(ctype, '')
            ),
            'area_id': int(row.get('areaID') or 0),
            'region': int(proj.get('region') or row.get('areaID') or 0),
            'plane': int(proj.get('plane') or 0),
            'scene': int(proj.get('scene') or 0),
            'position': pos_list,
            'group_id': gid,
            'sort': int(row.get('sort') or 0),
            'marker': int(proj.get('marker') or 0),
            'levels': levels_by_group.get(gid, []),
        })
    return out


def extract_totems(tables_dir: Path) -> list[dict[str, Any]]:
    totem = _load_table(tables_dir, 'home_totem')
    out: list[dict[str, Any]] = []
    for row in sorted(totem['rows'], key=lambda r: int(r['id'])):
        battle_raw = str(row.get('battle_info') or '')
        stat_id, stat_val = 0, 0
        if '#' in battle_raw:
            a, _, b = battle_raw.partition('#')
            if a.isdigit() and b.lstrip('-').isdigit():
                stat_id, stat_val = int(a), int(b)
        out.append({
            'id': int(row['id']),
            'build_id': int(row['build_id']),
            'obj_id': int(row.get('objId') or 0),
            'lv': int(row['lv']),
            'desc': _text(totem, row.get('desc_battle_info_01')) or str(row.get('desc_battle_info') or ''),
            'battle_stat_id': stat_id,
            'battle_stat_val': stat_val,
            'buff_ids': _int_list(row.get('buff_Id')),
            'buff_val': str(row.get('buff_val') or ''),
            'materials': _parse_refs(row.get('material')),
        })
    return out


def extract_exchange(
    tables_dir: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    ex_item = _load_table(tables_dir, 'home_exchange_item')
    ex_event = _load_table(tables_dir, 'home_exchange_event')
    ex_tag = _load_table(tables_dir, 'home_exchange_tag')
    ex_extra = _load_table(tables_dir, 'home_exchange_sell_extrareward')
    common_item = _load_table(tables_dir, 'common_item')
    item_names = {
        int(r['id']): _text(common_item, r.get('name'))
        for r in common_item['rows']
    }

    items: list[dict[str, Any]] = []
    for row in sorted(ex_item['rows'], key=lambda r: int(r['id'])):
        iid = int(row['itemId'])
        items.append({
            'id': int(row['id']),
            'item_id': iid,
            'name': item_names.get(iid, ''),
            'item_type': int(row.get('type') or 3),
            'price': int(row.get('price') or 0),
            'tags': _int_list(row.get('Tag')),
            'sort': int(row.get('sortord') or 0),
        })

    events: list[dict[str, Any]] = []
    for row in sorted(ex_event['rows'], key=lambda r: int(r['EventId'])):
        events.append({
            'event_id': int(row['EventId']),
            'unlock': str(row.get('EventUnlock') or ''),
            'desc': _text(ex_event, row.get('EventDesc')),
            'foreshow_desc': _text(ex_event, row.get('EventForeshowDesc')),
            'surge_tags': _int_list(row.get('PriceIncreaseTag')),
        })

    tags: list[dict[str, Any]] = []
    for row in sorted(ex_tag['rows'], key=lambda r: int(r['TagID'])):
        tags.append({
            'tag_id': int(row['TagID']),
            'name': _text(ex_tag, row.get('TagName')),
            'desc': _text(ex_tag, row.get('TagDesc')),
        })

    extra_rewards: list[dict[str, Any]] = []
    for row in sorted(ex_extra['rows'], key=lambda r: int(r['RewardLevel'])):
        extra_rewards.append({
            'reward_level': int(row['RewardLevel']),
            'sell_num': int(row.get('SellNum') or 0),
            'yield_increases_bp': int(row.get('YieldIncreases') or 0),
            'rewards': _parse_refs(row.get('ItemReward')),
        })

    return items, events, tags, extra_rewards


def extract_gathering(tables_dir: Path) -> dict[str, dict[str, float]]:
    """
    What the gathering buildings of the homestead (林果园, the mines, 元素祭坛, 投食点) bring a day with a kibo of no
    speed: building group -> {'<table>:<id>': amount}. Its field stations, technologies and the kibo come on top.
    """
    drops = {row['id']: row for row in _load_table(tables_dir, 'home_drop')['rows']}
    out: dict[str, dict[str, float]] = {}
    for row in _load_table(tables_dir, 'home_building_collectionplan')['rows']:
        goods = out.setdefault(str(row['groupId']), {})
        for ident in _int_list(row['products']):
            drop = drops.get(ident)
            table = _REF_TABLES.get(drop['itemType']) if drop else None
            if table is None or not drop['dropTime']:
                continue
            key = f'{table}:{drop["itemId"]}'
            amount = 86400 / drop['dropTime'] * (drop['minValue'] + drop['maxValue']) / 2 * drop['rate'] / 10000
            goods[key] = round(goods.get(key, 0) + amount, 1)
    return out


def build_dataset(tables_dir: Path, projection_dir: Path | None) -> dict[str, Any]:
    technologies, tech_categories = extract_technologies(tables_dir)
    dna_trees = extract_dna_trees(tables_dir)
    wild_stations = extract_wild_stations(tables_dir, projection_dir)
    totems = extract_totems(tables_dir)
    exchange_items, exchange_events, exchange_tags, exchange_extra_rewards = extract_exchange(tables_dir)

    return {
        'meta': {
            'source': tables_dir.parent.name,
            'counts': {
                'technologies': len(technologies),
                'dna_trees': len(dna_trees),
                'wild_stations': len(wild_stations),
                'totems': len(totems),
                'exchange_items': len(exchange_items),
                'exchange_events': len(exchange_events),
                'exchange_tags': len(exchange_tags),
            },
        },
        'tech_categories': tech_categories,
        'technologies': technologies,
        'dna_trees': dna_trees,
        'wild_stations': wild_stations,
        'totems': totems,
        'exchange_items': exchange_items,
        'exchange_events': exchange_events,
        'exchange_tags': exchange_tags,
        'exchange_extra_rewards': exchange_extra_rewards,
        'gathering': extract_gathering(tables_dir),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description='Extract compact advanced homestead economy data for APC.')
    parser.add_argument('--tables', type=Path, default=DEFAULT_TABLES, help='Path to tables-*/tables directory')
    parser.add_argument('--projection', type=Path, default=DEFAULT_PROJECTION, help='Path to apc-* projection dir')
    parser.add_argument('--out', type=Path, default=DEFAULT_OUT, help='Output JSON path')
    args = parser.parse_args()

    projection = args.projection if args.projection and args.projection.exists() else None
    dataset = build_dataset(args.tables, projection)
    os.makedirs(args.out.parent, exist_ok=True)
    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump(dataset, f, ensure_ascii=False, separators=(',', ':'))
        f.write('\n')
    print(f'Wrote {args.out} ({args.out.stat().st_size} bytes): {dataset["meta"]["counts"]}')


if __name__ == '__main__':
    main()
