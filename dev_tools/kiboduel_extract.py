"""
Generate tasks/kiboduel/keywords/stage.py: the kibo duel stages of the duelists in the world and the region levels.

kibo_duel rows 1001-1100 are the region challenges of 新芽山谷 (areaType 1) and 弗利斯城邦 (areaType 2): a duelist
(world_spawner, its name is the duelist's) stands in a map and offers his stage once the region level reaches
areaLevel. Rows 2001-2090 are the 挑战委托 chapters (kibo_duel_group, same ids). The position of a duelist is its
worldmap row (spawnerId); scenes without a map plane of their own are layers of the plane below (SCENE_PLANE).
kibo_duel_area_level: region exp to the next level, the level reward and the side quest that opens the next level.

    python -m dev_tools.kiboduel_extract --data /path/to/AzurPromiliaData
    python -m dev_tools.kiboduel_extract --data ... --check      # exit 1 if stage.py is outdated
"""
import argparse
import glob
import json
import os
import sys

from dev_tools.keyword_extract import Module

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT = 'tasks/kiboduel/keywords/stage.py'
# worldmap scene -> map plane; 944 is a layer of 新芽山谷 (same coordinates), 201 one of 夏露露村
SCENE_PLANE = {100: 100000, 944: 100000, 101: 101000, 200: 200000, 201: 200000, 701: 701001}
# Prefer the base scene of a plane when a duelist is placed in several
SCENE_ORDER = (100, 101, 200, 944, 201, 701)
# firstLoot currencies: 14 奇波经验, 501 / 502 region duel exp of 新芽山谷 / 弗利斯
KIBO_EXP = 14
REGION_EXP = (501, 502)


def load(folder, lang, name):
    with open(os.path.join(folder, lang, 'tables', f'{name}.json'), encoding='utf-8') as f:
        data = json.load(f)
    texts = data.get('texts', {})
    texts = next(iter(texts.values()), {}) if texts else {}
    return data['rows'], texts


def split_ints(text, sep='|'):
    return tuple(int(x) for x in str(text or '').split(sep) if x.strip().lstrip('-').isdigit())


def loot(text):
    """'10#14#700|3#402000#14' -> {(10, 14): 700, (3, 402000): 14}"""
    out = {}
    for part in str(text or '').split('|'):
        values = split_ints(part, '#')
        if len(values) == 3:
            out[values[:2]] = values[2]
    return out


def version(folder):
    path = os.path.join(folder, 'apc', 'manifest.json')
    if not os.path.exists(path):
        return 'CN tables'
    with open(path, encoding='utf-8') as f:
        manifest = json.load(f)
    return f"client {manifest.get('client_version', '')}, data {manifest.get('data_version', '')}"


def positions(folder, spawners):
    """
    Returns:
        dict[int, tuple[int, tuple[tuple[float, float], ...], bool, float]]: spawner id -> (plane, its
            placements in that plane in SCENE_ORDER, if it walks around (aiTree 14, 尼多 strolls about his boat),
            the height (y) of the first placement)
    """
    found = {}
    for path in glob.glob(os.path.join(folder, 'CN', 'tables', 'worldmap_*.json')):
        scene = os.path.basename(path)[9:-5]
        if not scene.isdigit() or int(scene) not in SCENE_PLANE:
            continue
        with open(path, encoding='utf-8') as f:
            rows = json.load(f)['rows']
        for row in rows:
            if row.get('spawnerId') in spawners:
                x, y, z = (float(v) for v in row['position'].split('|'))
                found.setdefault(row['spawnerId'], []).append(
                    (SCENE_ORDER.index(int(scene)), int(scene), round(x, 2), round(z, 2), row.get('aiTree') == 14,
                     round(y, 2)))
    out = {}
    for spawner, rows in found.items():
        rows.sort()
        plane = SCENE_PLANE[rows[0][1]]
        places = tuple(dict.fromkeys((r[2], r[3]) for r in rows if SCENE_PLANE[r[1]] == plane))
        out[spawner] = (plane, places, any(r[4] for r in rows), rows[0][5])
    return out


def generate(folder):
    stages, stage_text = load(folder, 'CN', 'kibo_duel')
    _, stage_text_jp = load(folder, 'JP', 'kibo_duel')
    spawner_rows, spawner_text = load(folder, 'CN', 'world_spawner')
    _, spawner_text_jp = load(folder, 'JP', 'world_spawner')
    spawner_names = {r['id']: r['name'] for r in spawner_rows}
    levels, level_text = load(folder, 'CN', 'kibo_duel_area_level')
    _, level_text_jp = load(folder, 'JP', 'kibo_duel_area_level')

    quests, quest_text = load(folder, 'CN', 'task')
    _, quest_text_jp = load(folder, 'JP', 'task')
    quest_names = {r['id']: r['name'] for r in quests}

    duel = [r for r in stages if r['areaType'] in (1, 2) and 1001 <= r['id'] <= 2999]
    where = positions(folder, {r['worldSpawnerId'] for r in duel})
    module = Module(OUTPUT, ['DuelArea', 'DuelStage'], version(folder))
    count = 0
    for r in sorted(levels, key=lambda r: r['Id']):
        reward = loot(r['reward'])
        module.add('DuelArea', f'DuelArea_{r["Id"]}', **dict(
            id=r['Id'], name=f'DuelArea_{r["Id"]}', cn=level_text.get(r['name'], ''), en='',
            jp=level_text_jp.get(r['name'], ''),
            area=r['areaType'], level=r['level'], exp=r['exp'],
            # 10#1 = 秘虹晶 (currency 1), 100 a level
            crystals=reward.get((10, 1), 0),
            reward=tuple((k[0], k[1], v) for k, v in reward.items()),
            quest=r['taskId'], quest_cn=quest_text.get(quest_names.get(r['taskId']), ''),
            quest_jp=quest_text_jp.get(quest_names.get(r['taskId']), ''),
        ))
    for r in sorted(duel, key=lambda r: r['id']):
        name_key = spawner_names.get(r['worldSpawnerId'], '')
        plane, places, wanders, height = where.get(r['worldSpawnerId'], (0, ((0., 0.),), False, 0.))
        first = loot(r['firstLoot'])
        auto = split_ints(r['autoCondition'])
        cn = spawner_text.get(name_key, '')
        module.add('DuelStage', f'DuelStage_{r["id"]}', comment=f'{cn} {stage_text.get(r["levelName"], "")}'.strip(),
                   **dict(
            id=r['id'], name=f'DuelStage_{r["id"]}', cn=cn, en='', jp=spawner_text_jp.get(name_key, ''),
            kind='region' if r['id'] < 2000 else 'commission',
            area=r['areaType'], tier=r['areaLevel'], recommend_level=r['recommendLevel'],
            difficulty=stage_text.get(r['levelName'], ''), difficulty_jp=stage_text_jp.get(r['levelName'], ''),
            spawner=r['worldSpawnerId'], plane=plane, position=places[0], positions=places, wanders=wanders,
            height=height,
            trial=bool(r['kiboList'] and r['kiboLock']),
            kibo_exp=first.get((10, KIBO_EXP), 0),
            region_exp=sum(first.get((10, c), 0) for c in REGION_EXP),
            auto_tier=auto[2] if len(auto) == 3 else 0,
            enemies=split_ints(r['enemy']),
        ))
        count += 1
    content = module.render().replace(
        '# ``` python -m dev_tools.keyword_extract --data <AzurPromiliaData projection> ```',
        '# ``` python -m dev_tools.kiboduel_extract --data <AzurPromiliaData> ```')
    return content, count


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--data', default=os.environ.get('APC_DATA_RAW'),
                        help='AzurPromiliaData root with CN/tables and JP/tables, default $APC_DATA_RAW')
    parser.add_argument('--check', action='store_true', help='only report if the generated file is outdated')
    args = parser.parse_args(argv)
    if not args.data:
        parser.error('--data is required')
    content, count = generate(args.data)
    path = os.path.join(ROOT, OUTPUT)
    old = open(path, encoding='utf-8').read() if os.path.exists(path) else None
    if old == content:
        print(f'{OUTPUT}: up to date, {count} stages')
        return 0
    if args.check:
        print(f'{OUTPUT}: outdated')
        return 1
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(content)
    print(f'{OUTPUT}: written, {count} stages')
    return 0


if __name__ == '__main__':
    sys.exit(main())
