"""
Generate tasks/<feature>/keywords/*.py, assets/item/icons/, assets/map/icons/, assets/map/<plane>/objects.json
and assets/story/quest/quest_nodes.json from game data.

The input is a projection made by AzurPromiliaData (`promilia-data project-current`), the
data repo is not a runtime dependency of APC. See docs/DATA.md.

    python -m dev_tools.keyword_extract --data /path/to/AzurPromiliaData/output/apc-3292500
    APC_DATA=/path/to/apc-3292500 python -m dev_tools.keyword_extract
    python -m dev_tools.keyword_extract --check     # exit 1 if generated files are outdated
"""
import argparse
import hashlib
import io
import json
import os
import re
import sys
import unicodedata
import zlib
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ICON_DIR = 'assets/item/icons'
ICON_SIZE = 128
# Map icons (MapNode / MapFilter) used by the map, world and gather keywords, same format as the item icons
MAP_ICON_DIR = 'assets/map/icons'
# Combat textures (skill battle icons, battle HUD portraits), same format as the map icons
COMBAT_ICON_DIR = 'assets/combat/icons'
# Homestead building pixel-art sprites for 建筑管理 matching, lossless WebP at source resolution
HOME_ICON_DIR = 'assets/home/icons'
# Keyword modules written by another generator than this one: tasks/home/keywords/saddle_recipe.py (HomeSaddleRecipe)
# was made from the tables (products, mount_saddle, mount) by HomeProduce's saddle crafting (9cd82849); the
# projection has no saddle dataset yet. tasks/grow/keywords/gear_advice.py comes from dev_tools/gear_extract.py. Their
# package __init__ keeps importing them.
KEPT_MODULES = {'home': ('saddle_recipe',), 'grow': ('gear_advice',)}
TELEPORT_KINDS = {2: 'star_node', 44: 'simple_node', 201: 'tower', 16: 'gate'}
# Columns of assets/map/<plane>/objects.json, `ref` depends on the category, see OBJECT_REFS
OBJECT_COLUMNS = ('x', 'z', 'y', 'id', 'spawner', 'region', 'ref')
OBJECT_REFS = {
    'enemy_fixed': 'world_enemy_group id', 'enemy_random': 'world_enemy_group id', 'boss': 'world_enemy_group id',
    'kibo': 'KiboSpecies id', 'kibo_egg': 'KiboEgg id, 0 where the egg model is shared by several eggs',
    'other categories': 'world_filter_mark id of the object (Teleport, CollectionBuilding marker ...), 0 if none',
}
# spawnerReborn: '<type>|<params>', types of the client enum WorldObjRefreshType; no rule = does not come back
REBORN_RULES = {
    '1|<s>': 'back <s> seconds after it was taken (WORT_FINISH)',
    '2': 'back at the daily reset, 04:00 server time (WORT_DAILY)',
    '5|1|<h>': 'back at the daily reset after it was taken (WORT_FINISH_DAILY)',
    '6|<s>': 'monsters: back <s> seconds after they were defeated',
}


def _cn(record, field='name'):
    return (record.get(field) or {}).get('zh-CN', '') or ''


def _int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _ref(entry):
    """Projection reference -> (table, id, amount)"""
    return entry.get('table') or str(entry.get('type')), _int(entry.get('id')), _int(entry.get('amount'), None)


# Shop groups of the 栗栗花商店 (shop.groupId), their goods become HomeShopGoods
HOME_SHOP_GROUPS = (20000, 20001)
# Shops that sell for a soft currency and refresh their limits, their goods become ShopGoods: 特殊兑换, 危机讨伐 and
# 日渡尘影 (商城 > 资源交换), the 家园商店 tabs of 闪亮奇珍, 星轨兑换 (商城), 星光商店 (an event), and the NPC
# shops of the world that sell for 尤尼 (tasks/shop/world.py): 城镇商店 of 新芽山谷 / 弗利斯, the 百炼 and 杂货
# tabs of the two 云游商店, 水果商店 of 夏露露村, 伊冬书铺
SHOP_PLAN_SHOPS = (130100, 502, 504, 200021, 200022, 200023, 200024, 200025, 200026, 401, 402, 403,
                   100101, 100102, 100103, 1110, 1120, 1212, 1211, 1222, 1221, 1000, 130200)
# Texts of pet_egg that name the species it hatches, '、' between several: (pattern, the egg always hatches one)
EGG_HATCH_TEXTS = (
    (re.compile(r'可以孵化出(.+?)的蛋'), True),  # 小雪狼蛋; 曦光之蛋 lists six
    (re.compile(r'必定孵化获得(.+?)。'), True),  # 恒光的星云伊欧蛋
    (re.compile(r'必定在六次孵化(?:之内)?获得(.+?)。'), False),  # 冰鳞之蛋: at the latest in the sixth hatch
    (re.compile(r'似乎含有(.+?)的气息'), False),  # 闪耀的奇波蛋·火: a hint, the element decides
    (re.compile(r'有概率孵化出(.+?)。'), False),  # the same hint since the 12-17 update (灼华之蛋)
)


def _work(work):
    """KiboWork arguments of a labour of kibo_species, the score upper limit only where the table has one"""
    out = dict(labour=work['type'], score=tuple(work['score'] or ()))
    if work.get('score_upper'):
        out['score_upper'] = tuple(work['score_upper'])
    return out


def _unlock_fields(unlock, technologies):
    """Parse unlock string into unlock / technology id / player_level fields."""
    unlock = unlock or ''
    fields = {'unlock': unlock}
    parts = unlock.split('#')
    if parts[0] == '11012' and len(parts) > 2:
        fields['technology'] = technologies.get((_int(parts[1]), _int(parts[2])), 0)
    elif parts[0] == '2004' and len(parts) > 1:
        fields['player_level'] = _int(parts[1])
    return fields


def _snake(name):
    """TimeReduct -> time_reduct"""
    return ''.join(f'_{c.lower()}' if c.isupper() else c for c in name).lstrip('_')


def _refs(entries, tables=('common_item', 'currency')):
    return tuple(_ref(e) for e in entries or () if e.get('parsed', True) and e.get('table') in tables)


def _xz(position):
    """[x, y, z] or [x, z] -> (x, z) metres, () if absent"""
    if not position:
        return ()
    return (position[0], position[2]) if len(position) == 3 else (position[0], position[1])


def _round(value, digits=1):
    value = round(value, digits)
    return int(value) if value == int(value) else value


class Data:
    def __init__(self, folder):
        self.folder = os.path.abspath(folder)
        self.manifest = self.load('manifest')
        if self.manifest.get('kind') != 'apc_projection' or self.manifest.get('source_kind') != 'local_client':
            raise SystemExit(f'Not a current-client APC projection: {folder}')
        self.locales = self.manifest.get('locales', [])

    def load(self, name):
        with open(os.path.join(self.folder, f'{name}.json'), encoding='utf-8') as f:
            return json.load(f)

    def table(self, name):
        """
        A table of the CN client, for a column the projection does not have. The tables lie next to the projection

        Returns:
            dict: {id: row}
        """
        path = os.path.join(os.path.dirname(self.folder), 'CN', 'tables', f'{name}.json')
        if not os.path.exists(path):
            raise SystemExit(f'No {path}, the client tables have to lie next to the projection')
        with open(path, encoding='utf-8') as f:
            return {_int(row['id']): row for row in json.load(f)['rows']}

    @property
    def version(self):
        resources = self.manifest['resource_versions']
        order = ('static_package', 'default_package', 'raw_base_package', 'raw_nostreaming_package',
                 'raw_streaming_package')
        text = f'client {self.manifest["client_version"]}, resources ' + '.'.join(resources[k] for k in order)
        for extra in self.manifest.get('extra_texts') or []:
            # A client read without its APK (the JP Android one) has no static package
            text += (f'\n# Data: {"/".join(extra["locales"])} texts from client {extra["client_version"]}, resources '
                     + '.'.join(extra['resource_versions'][k] for k in order if k in extra['resource_versions']))
        return text

    def texts(self, record, field='name'):
        """{lang: text} for Keyword fields"""
        values = record.get(field) or {}
        return {'cn': values.get('zh-CN', ''), 'en': values.get('en-US', ''), 'jp': values.get('ja-JP', '')}


class Module:
    """One generated python file"""

    def __init__(self, path, classes_import, version):
        self.path = path
        self.imports = classes_import
        self.version = version
        self.objects = []

    def add(self, cls, variable, comment=None, **kwargs):
        self.objects.append((cls, variable, comment, kwargs))

    def render(self):
        lines = [f'from .classes import {", ".join(sorted(self.imports))}', '',
                 '# This file was auto-generated, do not modify it manually. To generate:',
                 '# ``` python -m dev_tools.keyword_extract --data <AzurPromiliaData projection> ```',
                 f'# Data: {self.version}', '']
        for cls, variable, comment, kwargs in self.objects:
            if comment:
                lines.append(f'# {comment}')
            lines.append(f'{variable} = {render(_Call(cls, kwargs), 0, force=True)}')
        return '\n'.join(lines) + '\n'


WIDTH = 120


class _Call:
    """A constructor call rendered as python code"""

    def __init__(self, name, kwargs):
        self.name = name
        self.kwargs = kwargs


def render(value, indent, prefix='', force=False):
    """Python code of `value`, wrapped to stay within WIDTH when written after `prefix` at `indent`"""
    if isinstance(value, _Call):
        flat = f'{value.name}(' + ', '.join(f'{k}={render(v, 0)}' for k, v in value.kwargs.items()) + ')'
        if not force and indent + len(prefix) + _width(flat) + 1 <= WIDTH:
            return flat
        pad = ' ' * (indent + 4)
        body = ''.join(f'{pad}{k}={render(v, indent + 4, prefix=f"{k}=")},\n' for k, v in value.kwargs.items())
        return f'{value.name}(\n{body}{" " * indent})'
    if isinstance(value, tuple):
        flat = '(' + ', '.join(render(v, 0) for v in value) + (',)' if len(value) == 1 else ')')
        if indent + len(prefix) + _width(flat) + 1 <= WIDTH or not value:
            return flat
        pad = ' ' * (indent + 4)
        body = ''.join(f'{pad}{render(v, indent + 4)},\n' for v in value)
        return f'(\n{body}{" " * indent})'
    if isinstance(value, str) and indent + len(prefix) + _width(repr(value)) + 1 > WIDTH:
        # A long text (quest step descriptions): adjacent literals in parentheses, one line each
        pad = ' ' * (indent + 4)
        parts, current = [], ''
        for char in value:
            if current and len(pad) + _width(repr(current + char)) > WIDTH:
                parts.append(current)
                current = ''
            current += char
        parts.append(current)
        body = ''.join(f'{pad}{part!r}\n' for part in parts)
        return f'(\n{body}{" " * indent})'
    return repr(value)


def _width(text):
    """Display width of a line as ruff counts it, wide (CJK) characters count 2"""
    return sum(2 if unicodedata.east_asian_width(c) in 'WF' else 1 for c in text)


# QuestType icons (quest_types icons) -> QuestType.<name>_file
QUEST_TYPE_ICONS = ('icon', 'task_icon', 'map_icon', 'map_icon_bg', 'optional_map_icon', 'optional_map_icon_bg',
                    'optional_main_city_icon', 'pending_map_icon', 'pending_map_icon_bg', 'interactive_icon')


def _xyz(position):
    return tuple(round(v, 2) for v in position) if position else ()


def _objective(c):
    """A condition of quest_graphs.json -> QuestObjective fields, defaults left out"""
    track = c.get('track') or {}
    point = track.get('transfer_point') or {}
    npc = c.get('npc_data') or {}
    position = track.get('position') or track.get('object_position')
    if not position and track.get('object') and track['object'] == (c.get('npc') or npc.get('npc')):
        # The tracked object is the objective's NPC
        position = npc.get('position')
    out = {
        'kind': c.get('kind') or str(c.get('handler')), 'form': c.get('class') or 0, 'step': c.get('step') or 0,
        'plane': track.get('plane') or 0,
        'position': _xyz(position),
        'landing_plane': point.get('plane') or 0,
        'landing': _xyz(point.get('position')), 'scene': c.get('scene') or 0, 'scene_plane': c.get('scene_plane') or 0,
        'npc': c.get('npc') or npc.get('npc') or 0,
        'unit': npc.get('unit') or 0, 'npc_plane': npc.get('plane') or 0, 'npc_position': _xyz(npc.get('position')),
        'range': c.get('range') or 0, 'story': c.get('story') or 0,
        'enemies': tuple((e.get('spawner') or 0, e.get('plane') or 0, _xyz(e.get('position')))
                         for e in c.get('enemies') or () if e),
        'items': tuple((i['item'], i['count']) for i in c.get('items') or ()),
        'time': (c['start'], c['end']) if c.get('start') is not None or c.get('end') is not None else (),
        'next_day': bool(c.get('next_day')),
        'condition': c.get('achievement_condition') or '', 'level': c.get('level') or 0,
        'quest': c.get('task') or 0, 'dungeon': c.get('dungeon') or 0,
        'path': (c.get('path') or {}).get('id') or 0,
        'path_points': tuple(_xyz(p) for p in (c.get('path') or {}).get('points') or ())}
    return {k: v for k, v in out.items() if k == 'kind' or v not in (0, '', (), False)}


def _action(a):
    out = {'kind': a.get('kind') or '', 'story': a.get('story') or 0, 'page': a.get('page') or '',
           'transfer': a.get('transfer') or 0}
    return {k: v for k, v in out.items() if k == 'kind' or v not in (0, '')}


def quest_graph(record):
    """A record of quest_graphs.json -> a row of assets/story/quest/quest_nodes.json, nodes in play order"""
    nodes = {n['id']: n for n in record['nodes']}
    rows = []
    for ident in record['order']:
        n = nodes[ident]
        rows.append({'id': ident, 'type': n.get('type_name') or str(n['type']), 'prev': n['prev'], 'next': n['next'],
                     'objectives': [_objective(c) for c in n['conditions']],
                     'before': [_action(a) for a in n['before']], 'after': [_action(a) for a in n['after']]})
    return {'quest': _int(record['id']), 'root': record['root'], 'end': record['end'], 'nodes': rows}


class Generator:
    def __init__(self, data: Data):
        self.data = data
        self.files = {}  # path -> content (str or bytes)
        self.items_used = set()  # (table, id)
        self.icon_index = {}
        self.map_icon_index = {}
        self._map_textures = None
        self.combat_icon_index = {}
        self.home_icon_index = {}
        self._item_icons = None
        self._stage_elements = None

    def module(self, feature, name, classes):
        return Module(f'tasks/{feature}/keywords/{name}.py', classes, self.data.version)

    def kw(self, record, cls, ident, field='name'):
        return dict(id=ident, name=f'{cls}_{ident}', **self.data.texts(record, field))

    def use(self, refs):
        for ref in refs:
            if ref[0] in ('common_item', 'currency'):
                self.items_used.add((ref[0], ref[1]))
        return refs

    def finish(self, feature, modules):
        names = []
        for module in modules:
            self.files[module.path] = module.render()
            names.append(os.path.basename(module.path)[:-3])
        init = ['# This file was auto-generated, do not modify it manually. To generate:',
                '# ``` python -m dev_tools.keyword_extract --data <AzurPromiliaData projection> ```',
                'from .classes import *']
        init += [f'from .{name} import *' for name in names]
        # Modules of the package that are not made here keep their import (the generated __init__ dropped them)
        init += [f'from .{name} import *' for name in KEPT_MODULES.get(feature, ()) if name not in names]
        self.files[f'tasks/{feature}/keywords/__init__.py'] = '\n'.join(init) + '\n'

    def optional(self, name):
        """Records of a dataset the projection may not have yet, [] then"""
        return self.data.load(name) if os.path.exists(os.path.join(self.data.folder, f'{name}.json')) else []

    def stage_elements(self, dungeon_id):
        """Elements of a stage's enemies (stage_enemies), the boss first, () if the projection has none"""
        if self._stage_elements is None:
            path = os.path.join(self.data.folder, 'stage_enemies.json')
            self._stage_elements = {_int(r['id']): tuple(r['elements']) for r in self.data.load('stage_enemies')} \
                if os.path.exists(path) else {}
        return self._stage_elements.get(_int(dungeon_id), ())

    def stage_drops(self, kwargs, preview, customs=None):
        """Add the rewards of a stage's claim (its rewardShow) and the gear it gives one of to its arguments"""
        rewards = self.use(_refs(preview))
        if rewards:
            kwargs['rewards'] = rewards
        gear = tuple(customs[_int(e['id'])] for e in preview or ()
                     if customs and e.get('table') == 'accessory_customed' and _int(e['id']) in customs)
        if gear:
            kwargs['gear'] = gear
        return kwargs

    @staticmethod
    def with_elements(kwargs, elements):
        """Add enemy_elements to keyword / tuple arguments where the stage has them (left out at its default ())"""
        if elements:
            kwargs['enemy_elements'] = tuple(elements)
        return kwargs

    """
    Features
    """

    def gen_dungeon(self):
        rows = self.data.load('daily_stages')
        # Reward type 33 (accessory_customed) -> the gear it gives
        customs = {_int(r['id']): r['gear'] for r in self.optional('gear_customs')}
        tabs, families = {}, defaultdict(list)
        for row in rows:
            tabs[_int(row['tab'])] = row
            families[_int(row['family'])].append(row)
        tab_module = self.module('dungeon', 'tab', ['DailyDungeonTab'])
        for tab, row in sorted(tabs.items(), key=lambda x: (x[1]['tab_sort'] or 0, x[0])):
            tab_module.add('DailyDungeonTab', f'DailyDungeonTab_{tab}', id=tab, name=f'DailyDungeonTab_{tab}',
                           **self.data.texts(row, 'tab_name'), sort=row['tab_sort'] or 0)
        module = self.module('dungeon', 'dungeon', ['DailyDungeon', 'DailyStage'])
        for family, stages in sorted(families.items(), key=lambda x: (x[1][0]['tab_sort'] or 0,
                                                                         x[1][0]['family_sort'] or 0, x[0])):
            stages.sort(key=lambda r: r['difficulty'])
            top = stages[-1]
            kwargs = self.kw(top, 'DailyDungeon', family)
            kwargs.update(
                tab=_int(top['tab']), sort=top['family_sort'] or 0,
                difficulties=tuple(r['difficulty'] for r in stages),
                stages=tuple(_Call('DailyStage', self.stage_drops(self.with_elements(dict(
                    difficulty=r['difficulty'], stage_id=_int(r['id']), dungeon_id=_int(r['dungeon_id']),
                    stamina=_int(r['cost'][0]['amount']), recommended_level=r['recommended_level'],
                    unlock=r['unlock']), self.stage_elements(r['dungeon_id'])), r['reward_preview'], customs))
                    for r in stages),
                reward_preview=self.use(_refs(top['reward_preview'])),
            )
            module.add('DailyDungeon', kwargs['name'], comment=f'{kwargs["cn"]} / {_cn(top, "tab_name")}', **kwargs)
        # 主线委托: chapters and stages
        quest = self.module('dungeon', 'main_quest', ['MainQuestChapter', 'MainQuestStage', 'MainQuestStar'])
        for row in sorted(self.data.load('main_quest_chapters'), key=lambda r: (r['sort'], _int(r['id']))):
            kwargs = self.kw(row, 'MainQuestChapter', _int(row['id']))
            kwargs.update(label=(row['label'] or {}).get('zh-CN', ''), sort=row['sort'],
                          stages=tuple(_int(s) for s in row['stages']), unlock=row['unlock'] or '')
            quest.add('MainQuestChapter', kwargs['name'], comment=kwargs['cn'], **kwargs)
        for row in sorted(self.data.load('main_quest_stages'), key=lambda r: (r['chapter'], r['sort'], _int(r['id']))):
            kwargs = self.kw(row, 'MainQuestStage', _int(row['id']))
            kwargs.update(code=row['code'], chapter=row['chapter'], sort=row['sort'], level=row['recommended_level'],
                          stamina=_int(row['cost'][0]['amount']), dungeon_id=_int(row['dungeon_id']),
                          unlock=row['unlock'] or '')
            self.with_elements(kwargs, self.stage_elements(row['dungeon_id']))
            rewards = row.get('star_rewards') or []
            kwargs['stars'] = tuple(
                _Call('MainQuestStar', dict(condition=task['condition'], text=_cn(task, 'text'),
                                            reward=self.use(_refs(rewards[n] if n < len(rewards) else ()))))
                for n, task in enumerate(row.get('star_tasks') or ()))
            quest.add('MainQuestStage', kwargs['name'], comment=f'{row["code"]} {kwargs["cn"]}', **kwargs)
        self.finish('dungeon', [tab_module, module, quest])

    def gen_crisis(self):
        rows = self.data.load('crisis_stages')
        levels = {}
        module = self.module('crisis', 'crisis', ['CrisisStage'])
        for row in sorted(rows, key=lambda r: (r['difficulty'], r['sort'], _int(r['id']))):
            levels.setdefault(row['difficulty'], row)
            kwargs = self.kw(row, 'CrisisStage', _int(row['id']))
            kwargs.update(kind=row['kind'], difficulty=row['difficulty'], recommended_level=row['recommended_level'],
                          dungeon_id=_int(row['dungeon_id']), sort=row['sort'],
                          cost=self.use(_refs(row['cost'])), reward_preview=self.use(_refs(row['reward_preview'])),
                          unlock=row['unlock'])
            self.with_elements(kwargs, self.stage_elements(row['dungeon_id']))
            module.add('CrisisStage', kwargs['name'], comment=kwargs['cn'], **kwargs)
        diff = self.module('crisis', 'difficulty', ['CrisisDifficulty'])
        for level, row in sorted(levels.items()):
            diff.add('CrisisDifficulty', f'CrisisDifficulty_{level}', id=level, name=f'CrisisDifficulty_{level}',
                     cn='', en='', jp='', difficulty=level, unlock_level=row['difficulty_unlock_level'] or 0)
        self.finish('crisis', [diff, module])

    def gen_weekly(self):
        groups = defaultdict(list)
        for row in self.data.load('weekly_stages'):
            groups[_int(row['group'])].append(row)
        module = self.module('weekly', 'weekly', ['WeeklyBoss', 'WeeklyStage'])
        for group, stages in sorted(groups.items()):
            stages.sort(key=lambda r: r['difficulty'])
            top = stages[-1]
            kwargs = self.kw(stages[0], 'WeeklyBoss', group)
            body = tuple(_Call('WeeklyStage', self.stage_drops(self.with_elements(dict(
                difficulty=r['difficulty'], stage_id=_int(r['id']), dungeon_id=_int(r['dungeon_id']),
                cost=self.use(_refs(r['cost'])), recommended_level=r['recommended_level'] or 0,
                unlock=r['unlock']), self.stage_elements(r['dungeon_id'])), r['reward_preview'])) for r in stages)
            kwargs.update(sort=stages[0]['sort'], difficulties=tuple(r['difficulty'] for r in stages),
                          stages=body, reward_preview=self.use(_refs(top['reward_preview'])))
            module.add('WeeklyBoss', kwargs['name'], comment=kwargs['cn'], **kwargs)
        self.finish('weekly', [module])

    def gen_abyss(self):
        """日渡尘影: modes, stages with a room per team, star milestones, 汐变 rotations, buffs, the page texts"""
        texts = {row['id']: row for row in self.data.load('abyss_texts')}
        stages = sorted(self.data.load('abyss_stages'),
                        key=lambda r: (r['mode'], _int(r['rotation']), r['index'] or 0, _int(r['id'])))
        teams = {_int(r['id']): r['teams'] for r in stages}
        milestones = sorted(self.data.load('abyss_milestones'), key=lambda r: (r['group'], r['stars'], _int(r['id'])))
        stars = defaultdict(list)
        for row in milestones:
            stars[row['group']].append(row['stars'])
        rotations = sorted(self.data.load('abyss_rotations'), key=lambda r: _int(r['id']))

        mode_module = self.module('abyss', 'mode', ['AbyssMode'])
        modes = sorted(self.data.load('abyss_modes'), key=lambda r: _int(r['id']))
        for row in modes:
            kwargs = self.kw(row, 'AbyssMode', _int(row['id']))
            own = [_int(i) for i in row['stages']]
            rotating = not own
            listed = own or [_int(i) for r in rotations for i in r['stages']]
            group = row['milestone_group'] or 0
            kwargs.update(type=row['type'], teams=max((teams.get(i, 0) for i in listed), default=0),
                          stages=tuple(own), rotations=tuple(_int(r['id']) for r in rotations) if rotating else (),
                          milestone_group=group, milestones=tuple(stars.get(group, ())), unlock=row['unlock'] or '')
            if row['direct_pass']:
                kwargs['direct_pass'] = tuple((d['best'], d['skip']) for d in row['direct_pass'])
            mode_module.add('AbyssMode', kwargs['name'], comment=kwargs['cn'], **kwargs)

        stage_module = self.module('abyss', 'stage', ['AbyssRoom', 'AbyssStage', 'AbyssStarTask'])
        for row in stages:
            rooms = []
            for room in row['rooms']:
                args = dict(dungeon_id=_int(room['dungeon']), level=room['monster_level'] or 0,
                            time_limit=room['time_limit'] or 0, stamina=room['need_power'] or 0,
                            elements=tuple(room['elements']))
                if room['buff_choices']:
                    args['buff_choices'] = tuple(_int(b) for b in room['buff_choices'])
                if room.get('enemy_elements'):
                    args['enemy_elements'] = tuple(room['enemy_elements'])
                if room.get('boss'):
                    args['boss'] = _int(room['boss'])
                rooms.append(_Call('AbyssRoom', args))
            kwargs = self.kw(row, 'AbyssStage', _int(row['id']))
            kwargs.update(mode=row['mode'], index=row['index'] or 0, rotation=_int(row['rotation']),
                          teams=row['teams'], rooms=tuple(rooms), max_stars=row['stars'],
                          star_tasks=tuple(_Call('AbyssStarTask', dict(condition=t['condition'], text=_cn(t, 'text')))
                                           for t in row['star_tasks']),
                          first_clear=self.use(_refs(row['first_clear_reward'])), unlock=row['unlock'] or '',
                          environment_buff=_int(row['environment_buff']))
            stage_module.add('AbyssStage', kwargs['name'], comment=kwargs['cn'], **kwargs)

        # A milestone is named as the page names it, 获得{0}颗星星 (ui_abbys_rewardname)
        label = texts.get('ui_abbys_rewardname', {}).get('name') or {}
        milestone_module = self.module('abyss', 'milestone', ['AbyssMilestone'])
        for row in milestones:
            ident = _int(row['id'])
            names = {}
            for lang, locale in (('cn', 'zh-CN'), ('en', 'en-US'), ('jp', 'ja-JP')):
                text = label.get(locale) or ('{0}' if lang == 'cn' else '')
                names[lang] = text.replace('{0}', str(row['stars']))
            milestone_module.add('AbyssMilestone', f'AbyssMilestone_{ident}', comment=f'{row["group"]}: {names["cn"]}',
                                 id=ident, name=f'AbyssMilestone_{ident}', **names, group=row['group'],
                                 stars=row['stars'], reward=self.use(_refs(row['reward'])))

        # A rotation is named after the rotating mode (汐变圜影)
        rotating = next((m for m in modes if not m['stages']), {})
        rotation_module = self.module('abyss', 'rotation', ['AbyssRotation'])
        for row in rotations:
            ident = _int(row['id'])
            group = row['milestone_group'] or 0
            rotation_module.add('AbyssRotation', f'AbyssRotation_{ident}', comment=f'{row["start"]} - {row["end"]}',
                                id=ident, name=f'AbyssRotation_{ident}', **self.data.texts(rotating),
                                start=row['start'], end=row['end'], stages=tuple(_int(i) for i in row['stages']),
                                milestone_group=group, milestones=tuple(stars.get(group, ())),
                                environment_buff=_int(row['environment_buff']))

        buff_module = self.module('abyss', 'buff', ['AbyssBuff'])
        for row in sorted(self.data.load('abyss_buffs'), key=lambda r: _int(r['id'])):
            kwargs = self.kw(row, 'AbyssBuff', _int(row['id']))
            kwargs.update(desc=_cn(row, 'desc'), desc_choice=_cn(row, 'desc_choice'))
            buff_module.add('AbyssBuff', kwargs['name'], comment=kwargs['cn'], **kwargs)

        # Texts of the words table are keyed by their title: the id is its CRC-32, the name the title
        text_module = self.module('abyss', 'text', ['AbyssText'])
        for key, row in sorted(texts.items()):
            ident = zlib.crc32(key.encode('utf-8')) & 0x7FFFFFFF
            text_module.add('AbyssText', f'AbyssText_{key}', id=ident, name=f'AbyssText_{key}',
                            **self.data.texts(row), key=key)
        self.finish('abyss', [mode_module, stage_module, milestone_module, rotation_module, buff_module,
                              text_module])

    def gen_combat(self):
        """Combat kits of the playable characters, their skills and the kibo specials (logic, texts, battle icons),
        the elements and the element marks"""
        rows = {_int(r['id']): r for r in self.data.load('combat_skills')}
        specials = sorted(self.data.load('kibo_specials'), key=lambda r: _int(r['id']))
        kibo = {_int(i) for r in specials for i in r['signature']} | {_int(j['skill']) for r in specials
                                                                        for j in r['joint']}
        kibo |= {_int(i) for r in specials for i in r.get('traits') or ()}
        kit_skills = {_int(s['skill']) for r in self.data.load('combat_characters') for s in r['slots']}
        modules = []
        for name, wanted in (('skill', kit_skills), ('kibo_skill', kibo - kit_skills)):
            module = self.module('combat', name, ['CombatSkill', 'SkillLevel'])
            for ident in sorted(wanted & set(rows)):
                row = rows[ident]
                logic = row['logic'] or {}
                icon = row['battle_icon'] or row['icon'] or ''
                kwargs = self.kw(row, 'CombatSkill', ident)
                kwargs.update(
                    skill_type=row['skill_type'] or 0, display_type=row['display_type'] or 0,
                    element=_int(row['element']), parent=_int(row['parent']), icon=icon,
                    icon_file=self.combat_icon(icon, kwargs['name']),
                    **{k: logic.get(k) or 0 for k in (
                        'cool_down', 'cool_down_count', 'cool_down_count_default', 'cool_down_default',
                        'cool_down_hint', 'sp_cost', 'input_trigger_type', 'hold_trigger_time', 'priority',
                        'logic_type')},
                    tag=str(logic.get('tag') or ''),
                    levels=tuple(_Call('SkillLevel', dict(
                        level=lv['level'], cool_down=lv['cool_down'] or 0, sp_cost=lv['sp_cost'] or 0,
                        value=lv['value'] or '', text_level=lv['text_level'] or 0)) for lv in row['levels']),
                    descriptions=tuple((int(level), _cn(text, 'description')) for level, text in
                                       sorted(row['texts'].items(), key=lambda kv: int(kv[0]))))
                module.add('CombatSkill', kwargs['name'], comment=kwargs['cn'] or None, **kwargs)
            modules.append(module)

        kit = self.module('combat', 'kit', ['CharacterKit', 'KitSlot'])
        for row in sorted(self.data.load('combat_characters'), key=lambda r: _int(r['id'])):
            ident = _int(row['id'])
            kwargs = self.kw(row, 'CharacterKit', ident)
            kwargs.update(
                element=row['element'] or 0, sub_element=row['sub_element'] or 0, position=row['position'] or 0,
                position_name=_cn(row, 'position_name'), gender=row['gender'] or '', rarity=row['rarity'] or 0,
                battle_info=_int(row['battle_info']),
                battle_info_variants=tuple(_int(v) for v in row['battle_info_variants']),
                slots=tuple(_Call('KitSlot', dict(slot=s['slot'], role=s['role'] or '', skill=_int(s['skill'])))
                            for s in row['slots']),
                swap=row['swap'] or '', limit_evade=_int(row['limit_evade']))
            portraits = tuple((_int(p['clothing']), self.combat_icon(p['texture'], kwargs['name']))
                              for p in row['portraits'])
            portraits = tuple(p for p in portraits if p[1])
            if portraits:
                kwargs['portraits'] = portraits
            kit.add('CharacterKit', kwargs['name'], comment=kwargs['cn'], **kwargs)

        special = self.module('combat', 'kibo', ['KiboSpecial'])
        for row in specials:
            ident = _int(row['id'])
            kwargs = self.kw(row, 'KiboSpecial', ident)
            kwargs.update(signature=tuple(_int(i) for i in row['signature']),
                          joint=tuple(_int(j['skill']) for j in row['joint']),
                          traits=tuple(_int(i) for i in row.get('traits') or ()),
                          button_icon=row['button_icon'] or '',
                          button_icon_file=self.combat_icon(row['button_icon'], kwargs['name']),
                          joint_icon=row['joint_icon'] or '')
            special.add('KiboSpecial', kwargs['name'], comment=kwargs['cn'], **kwargs)

        element = self.module('combat', 'element', ['Element', 'ElementMark'])
        for row in sorted(self.data.load('elements'), key=lambda r: _int(r['id'])):
            ident = _int(row['id'])
            kwargs = self.kw(row, 'Element', ident)
            kwargs.update(abbr=_cn(row, 'abbr'),
                          restraint=tuple(sorted((_int(k), v) for k, v in row['restraint'].items())),
                          kibo_restraint=tuple(sorted((_int(k), v) for k, v in row['kibo_restraint'].items())))
            element.add('Element', kwargs['name'], comment=kwargs['cn'], **kwargs)
        for row in sorted(self.data.load('element_marks'), key=lambda r: _int(r['id'])):
            ident = _int(row['id'])
            kwargs = self.kw(row, 'ElementMark', ident)
            kwargs.update(element=row['element'] or 0, held=_cn(row, 'held'), spent=_cn(row, 'spent'),
                          color=row['color'] or '')
            element.add('ElementMark', kwargs['name'], comment=kwargs['cn'], **kwargs)
        objective = self.module('combat', 'objective', ['DungeonObjective'])
        # Texts of the words table are keyed by their title: the id is its CRC-32, the name the title
        for row in sorted(self.optional('dungeon_objectives'), key=lambda r: _int(r['id'].rsplit('_', 1)[-1])):
            key = row['id']
            ident = zlib.crc32(key.encode('utf-8')) & 0x7FFFFFFF
            texts = self.data.texts(row)
            if not texts['jp']:
                # The words rows of the two clients do not share row ids, the projection joins no JP text to them;
                # words_jp.json pairs the texts of the two words tables by their title
                texts['jp'] = words_jp().get(texts['cn'], [''])[0]
            objective.add('DungeonObjective', f'DungeonObjective_{key}', id=ident, name=f'DungeonObjective_{key}',
                          **texts, key=key)
        self.finish('combat', [kit, *modules, special, element, objective])

    def gen_training(self):
        """入门训练: the lessons of its three tabs"""
        rows = self.optional('training_lessons')
        if not rows:
            return
        module = self.module('training', 'lesson', ['TrainingLesson'])
        for row in sorted(rows, key=lambda r: (r['group'], r['sort'], _int(r['id']))):
            ident = _int(row['id'])
            kwargs = self.kw(row, 'TrainingLesson', ident)
            kwargs.update(group=row['group'], kind=row['kind'], dungeon_id=_int(row['dungeon_id']), sort=row['sort'],
                          team=tuple(_int(v) for v in row['team']), hero=_int(row['hero']), sex=row['sex'] or 0,
                          unlock=row['unlock'] or '')
            module.add('TrainingLesson', kwargs['name'], comment=f'{_cn(row, "group_name")}: {kwargs["cn"]}',
                       **kwargs)
        self.finish('training', [module])

    def gen_daily(self):
        module = self.module('daily', 'activity', ['ActivityQuest'])
        for row in sorted(self.data.load('activity_quests'), key=lambda r: _int(r['id'])):
            kwargs = self.kw(row, 'ActivityQuest', _int(row['id']))
            kwargs.update(tab=row['tab'], target=row['target'], points=row['points'], jump=row['jump'] or 0,
                          condition=row['finish_condition'])
            module.add('ActivityQuest', kwargs['name'], comment=kwargs['cn'], **kwargs)
        self.finish('daily', [module])

    def gen_battle_pass(self):
        module = self.module('battle_pass', 'task', ['BattlePassTask'])
        for row in sorted(self.data.load('battle_pass_tasks'), key=lambda r: _int(r['id'])):
            kwargs = self.kw(row, 'BattlePassTask', _int(row['id']))
            exp = _refs(row['exp'])
            kwargs.update(tab=row['tab'], target=row['target'], exp=exp[0][2] if exp else 0, jump=row['jump'] or 0,
                          condition=row['condition'])
            module.add('BattlePassTask', kwargs['name'], comment=kwargs['cn'], **kwargs)
        self.finish('battle_pass', [module])

    def gen_home(self):
        items = {(i['table'], _int(i['id'])): i for i in self.data.load('items')}
        modules = []
        # Buildings, by group
        groups = defaultdict(list)
        for row in self.data.load('home_buildings'):
            groups[_int(row['group'])].append(row)
        production = {_int(r['id']): r for r in self.data.load('home_production_buildings')}
        gathering = {_int(r['building_group']): r for r in self.data.load('home_gathering_buildings')}
        # The farm's jobs: the ones with a behaviour of their own (播种, 灌溉, 收获; the others run the generic one, 4),
        # at the building their work types name (耕作小屋)
        farm_jobs = [r for r in self.data.load('home_labor_jobs')
                     if r['labor_type'] and r.get('behaviour') in (1, 2, 3)]
        type_buildings = {_int(r['id']): {n.get('zh-CN') for names in (r.get('buildings_by_size') or {}).values()
                                          for n in names}
                          for r in self.data.load('home_labor_types')}
        limits = defaultdict(list)
        for row in self.data.load('home_building_limits'):
            if row['home_level'] is not None:
                limits[row['group']].append((row['home_level'], row['add']))
        building = self.module('home', 'building', ['HomeBuilding'])
        for group, rows in sorted(groups.items()):
            rows.sort(key=lambda r: (r['level'], _int(r['id'])))
            kwargs = self.kw(rows[0], 'HomeBuilding', group, field='group_name')
            if not kwargs['cn']:
                kwargs.update(self.data.texts(rows[0]))
            tabs = tuple(sorted({t for r in rows for t in r['production_tabs']}, key=_int))
            work = next((production[_int(r['id'])] for r in rows if _int(r['id']) in production), None)
            kwargs.update(type=rows[0]['type'] or 0, levels=tuple(_int(r['id']) for r in rows), tabs=tabs)
            if work:
                kwargs.update(production_group=work['production_group'] or 0, queues=work['queues'] or 0,
                              job=work['job'] or 0, labor_types=tuple(work['labor_types']),
                              pet_sizes=tuple(work['pet_sizes']), list_type=work.get('list_type') or 0)
                if work['labor_types']:
                    kwargs.update(labor_places=((work['labor_types'][0], 1),))
            elif group in gathering and gathering[group]['labor_type']:
                kwargs.update(labor_places=((gathering[group]['labor_type'], 1),))
            else:
                places = Counter(r['labor_type'] for r in farm_jobs
                                 if kwargs['cn'] in type_buildings.get(r['labor_type'], ()))
                if places:
                    kwargs.update(labor_places=tuple(sorted(places.items())))
            if limits.get(group):
                kwargs.update(limits=tuple(sorted(limits[group])))
            if rows[0].get('size'):
                kwargs.update(size=tuple(rows[0]['size']))
            pixel_icon = next((r.get('pixel_icon') or '' for r in rows if r.get('pixel_icon')), '')
            if pixel_icon:
                kwargs.update(pixel_icon=pixel_icon, pixel_icon_file=self.home_icon(pixel_icon, kwargs['name']))
            building.add('HomeBuilding', kwargs['name'], comment=kwargs['cn'], **kwargs)
        modules.append(building)
        block = self.module('home', 'block', ['HomeBlock'])
        for row in sorted(self.data.load('home_blocks'), key=lambda r: _int(r['id'])):
            kwargs = self.kw(row, 'HomeBlock', _int(row['id']))
            kwargs.update(group=row['group'], level=row['level'], sequence=row['sequence'],
                          block_type=row['block_type'], start=tuple(row['start'] or ()), end=tuple(row['end'] or ()),
                          size=tuple(row['size'] or ()), unlock=row['unlock'] or '')
            block.add('HomeBlock', kwargs['name'], comment=kwargs['cn'], **kwargs)
        modules.append(block)
        # Production recipes
        technologies = {(r['type'], r['level']): _int(r['id']) for r in self.data.load('home_technologies')}
        product = self.module('home', 'product', ['HomeProduct'])
        for row in sorted(self.data.load('home_recipes'), key=lambda r: _int(r['id'])):
            output = _refs(row['output'])
            if not output:
                continue
            kwargs = self.kw(row, 'HomeProduct', _int(row['id']))
            # one material of each choice slot, e.g. 木炭 from 软木 or 硬木
            choices = tuple(self.use(_refs(options)) for _, options in sorted(
                (row.get('material_choices') or {}).items(), key=lambda kv: _int(kv[0])))
            kwargs.update(output=self.use(output)[0], materials=self.use(_refs(row['materials'])),
                          time=row['time_seconds'] or 0, tab=row['tab'], type=row['type'],
                          group=tuple(_int(g) for g in str(row.get('group') or '').split('|') if _int(g)),
                          choices=tuple(c for c in choices if c), limit=_int(row.get('queue_limit')),
                          satiety=row.get('satiety_cost') or 0)
            kwargs.update(_unlock_fields(row.get('unlock'), technologies))
            if row.get('is_quick_product'):
                kwargs['is_quick_product'] = True
            product.add('HomeProduct', kwargs['name'], comment=kwargs['cn'], **kwargs)
        modules.append(product)
        # Cooking
        cooking = self.module('home', 'cooking', ['HomeCooking', 'Material'])
        for row in sorted(self.data.load('home_cooking'), key=lambda r: _int(r['id'])):
            kwargs = self.kw(row, 'HomeCooking', _int(row['id']))
            materials = []
            for m in row['materials']:
                ids = tuple(_int(o['id']) for o in m['options'])
                self.use(tuple(('common_item', i, None) for i in ids))
                material = dict(amount=_int(m['amount']), items=ids)
                if not m.get('counts_for_quality', True):
                    material['quality'] = False
                materials.append(_Call('Material', material))
            variants = []
            for v in row['variants']:
                out = _refs(v['output'])
                self.use(out)
                variants.append((v['quality'], _int(v['recipe'].split(':')[1]), out[0][1] if out else 0))
            time = next((v['time_seconds'] for v in row['variants'] if v['quality'] == 1), 0) or 0
            kwargs.update(materials=tuple(materials),
                          variants=tuple(variants), time=time)
            cooking.add('HomeCooking', kwargs['name'], comment=kwargs['cn'], **kwargs)
        modules.append(cooking)
        # Seeds, named after the seed item
        seed = self.module('home', 'seed', ['HomeSeed'])
        for row in sorted(self.data.load('home_seeds'), key=lambda r: _int(r['id'])):
            seed_item = _int((row['seed_item'] or ':0').split(':')[1])
            item = items.get(('common_item', seed_item))
            kwargs = self.kw(item or row, 'HomeSeed', _int(row['id']))
            harvest = row['harvest'][0] if row['harvest'] else None
            self.use((('common_item', seed_item, None),))
            if harvest:
                self.use((('common_item', _int(harvest['id']), None),))
            odds = row.get('seed_odds') or {}
            kwargs.update(crop=_cn(row), crop_id=_int(row['crop_id']), star=row['star'], seed_item=seed_item,
                          harvest=(_int(harvest['id']), harvest['min']) if harvest else (0, 0),
                          grow_seconds=row['grow_seconds'] or 0, need_water=row['need_water'] or 0,
                          regrow_seconds=row.get('regrow_seconds') or 0, crop_type=row.get('crop_type_id') or 0,
                          seed_odds=(odds['next_seed'], odds['seed'], odds['none']) if odds else (),
                          next_star=_int(row.get('next_star_seed')) or 0,
                          size=tuple(row.get('size') or (0, 0)),
                          field_types=tuple(_int(f) for f in str(row.get('field_types') or '').split('|') if _int(f)))
            seed.add('HomeSeed', kwargs['name'], comment=kwargs['cn'], **kwargs)
        modules.append(seed)
        # Foods
        food = self.module('home', 'food', ['HomeFood'])
        for row in sorted(self.data.load('home_foods'), key=lambda r: _int(r['id'])):
            kwargs = self.kw(row, 'HomeFood', _int(row['id']))
            self.use((('common_item', _int(row['id']), None),))
            kwargs.update(food_type=row['food_type'] or 0, pet_satiety=row['pet_satiety'] or 0)
            food.add('HomeFood', kwargs['name'], comment=kwargs['cn'], **kwargs)
        modules.append(food)
        # Orders
        order = self.module('home', 'order', ['HomeOrder'])
        for row in sorted(self.data.load('home_orders'), key=lambda r: _int(r['id'])):
            kwargs = self.kw(row, 'HomeOrder', _int(row['id']))
            # 2004#45|2004#999: the 星识等级 it comes at
            kwargs.update(level=row['level'], faction=row['faction'], needs=self.use(_refs(row['needs'])),
                          reward=self.use(_refs(row['reward'])),
                          player_levels=tuple(_int(part.split('#')[1]) for part in (row['unlock'] or '').split('|')
                                              if part.startswith('2004#')))
            order.add('HomeOrder', kwargs['name'], comment=kwargs['cn'], **kwargs)
        modules.append(order)
        modules += self.gen_home_economy(items, technologies)
        self.finish('home', modules)

    def gen_home_economy(self, items, technologies=None):
        """Home levels, kibo labour, talents, prices, the 栗栗花商店 goods, technologies, forging, ranch"""
        if technologies is None:
            technologies = {(r['type'], r['level']): _int(r['id']) for r in self.data.load('home_technologies')}
        modules = []
        level = self.module('home', 'level', ['HomeLevel'])
        rows = sorted(self.data.load('home_levels'), key=lambda r: r['level'])
        # The field groups (旱田, 良田): the groups of the buildings of home_field_types
        group_of = {_int(r['id']): _int(r['group']) for r in self.data.load('home_buildings')}
        fields = sorted({group_of[f['building']] for f in self.data.load('home_field_types')
                         if f['building'] in group_of})
        # Only the groups whose limit changes with the level, the others are HomeBuilding.limits
        varying = {g for g in rows[0]['building_caps'] if len({r['building_caps'][g] for r in rows}) > 1}
        for row in rows:
            kwargs = self.kw(row, 'HomeLevel', row['level'])
            caps = sorted((_int(g), n) for g, n in row['building_caps'].items() if g in varying)
            kwargs.update(level=row['level'], exp=row['exp'], worker_max=row['worker_max'],
                          dispatch_worker_max=row['dispatch_worker_max'], pasture_worker_max=row['pasture_worker_max'],
                          table_food_max=row['table_food_max'], caps=tuple(caps), reward=self.use(_refs(row['reward'])),
                          plots=sum(row['building_caps'].get(str(g), 0) for g in fields))
            level.add('HomeLevel', kwargs['name'], **kwargs)
        modules.append(level)
        labor = self.module('home', 'labor', ['HomeLaborEfficiency', 'HomeLaborJob', 'HomeLaborType'])
        for row in sorted(self.data.load('home_labor_types'), key=lambda r: _int(r['id'])):
            kwargs = self.kw(row, 'HomeLaborType', _int(row['id']))
            kwargs.update(effects=tuple(row['effects']), parameter=row['parameter'] or 0)
            labor.add('HomeLaborType', kwargs['name'], comment=kwargs['cn'], **kwargs)
        for row in sorted(self.data.load('home_labor_jobs'), key=lambda r: _int(r['id'])):
            kwargs = self.kw(row, 'HomeLaborJob', _int(row['id']))
            satiety = row['satiety']
            kwargs.update(labor_type=row['labor_type'] or 0,
                          satiety=(satiety['seconds'], satiety['amount']) if satiety else ())
            labor.add('HomeLaborJob', kwargs['name'], comment=kwargs['cn'], **kwargs)
        for row in sorted(self.data.load('home_labor_efficiency'), key=lambda r: r['score']):
            kwargs = self.kw(row, 'HomeLaborEfficiency', row['score'])
            effects = row['effects']
            kwargs.update(score=row['score'], **{_snake(name): value for name, value in effects.items()})
            labor.add('HomeLaborEfficiency', kwargs['name'], **kwargs)
        modules.append(labor)
        talent = self.module('home', 'talent', ['HomeTalent'])
        for row in sorted(self.data.load('home_talents'), key=lambda r: _int(r['id'])):
            kwargs = self.kw(row, 'HomeTalent', _int(row['id']))
            kwargs.update(group=row['group'], level=row['level'], labor_type=row['labor_type'] or 0,
                          job=row['job'] or 0, buffs=tuple(row['buffs']), buff_params=row['buff_params'] or '')
            talent.add('HomeTalent', kwargs['name'], comment=kwargs['cn'], **kwargs)
        modules.append(talent)
        price = self.module('home', 'price', ['HomeSellPrice'])
        for row in sorted(self.data.load('home_sell_prices'), key=lambda r: _int(r['id'])):
            if not row['item']:
                continue
            table, _, ident = row['item'].partition(':')
            item = items.get((table, _int(ident)))
            kwargs = self.kw(item or row, 'HomeSellPrice', _int(row['id']))
            kwargs.update(item=(table, _int(ident)), price=row['price'])
            self.use(((table, _int(ident), None),))
            price.add('HomeSellPrice', kwargs['name'], comment=kwargs['cn'], **kwargs)
        modules.append(price)
        shops = {_int(r['id']) for r in self.data.load('shops') if r['group'] in HOME_SHOP_GROUPS}
        goods = self.module('home', 'shop', ['HomeShopGoods'])
        for row in sorted(self.data.load('shop_goods'), key=lambda r: (r['shop'] or 0, r['order'] or 0, _int(r['id']))):
            if row['shop'] not in shops or row['deleted']:
                continue
            item, cost = _refs(row['item']), _refs(row['cost'])
            if not item or not cost:
                continue
            kwargs = self.kw(row, 'HomeShopGoods', _int(row['id']))
            kwargs.update(shop=row['shop'], item=self.use(item)[0], cost=self.use(cost)[0], limit=row['limit'] or 0,
                          refresh=(row['refresh_type'] or 0, row['refresh_param'] or ''),
                          player_level=row['player_level'] or 0, order=row['order'] or 0)
            goods.add('HomeShopGoods', kwargs['name'], comment=kwargs['cn'], **kwargs)
        modules.append(goods)
        technology = self.module('home', 'technology', ['HomeTechnology'])
        for row in sorted(self.data.load('home_technologies'), key=lambda r: _int(r['id'])):
            kwargs = self.kw(row, 'HomeTechnology', _int(row['id']))
            kwargs.update(level=row['level'], type=row['type'], point=row['point'],
                          player_level=row['player_level'] or 0, home_level=row['home_level'] or 0,
                          new_products=tuple(row['new_products']), buffs=tuple(row['buffs']),
                          buff_params=row['buff_params'] or '')
            technology.add('HomeTechnology', kwargs['name'], comment=kwargs['cn'], **kwargs)
        modules.append(technology)
        forging = self.module('home', 'forging', ['HomeForging'])
        for row in sorted(self.data.load('home_forging'), key=lambda r: _int(r['id'])):
            kwargs = self.kw(row, 'HomeForging', _int(row['id']))
            choices = tuple(self.use(_refs(options)) for _, options in sorted(
                (row.get('material_choices') or {}).items(), key=lambda kv: _int(kv[0])))
            kwargs.update(materials=self.use(_refs(row['materials'])), choices=tuple(c for c in choices if c),
                          time=row['time'] or 0, limit=row['queue_limit'] or 0, satiety=row['satiety_cost'] or 0,
                          condition=row['condition'] or '', dungeon=row['dungeon'] or 0,
                          difficulty=row['difficulty'] or 0, drop=row['drop'] or 0)
            forging.add('HomeForging', kwargs['name'], comment=kwargs['cn'], **kwargs)
        modules.append(forging)
        # The 工作台 makes buildings and decorations (output home_building:<level id>, tabs 301 and 303)
        group_of = {_int(r['id']): _int(r['group']) for r in self.data.load('home_buildings')}
        recipe = self.module('home', 'building_recipe', ['HomeBuildingRecipe'])
        for row in sorted(self.data.load('home_recipes'), key=lambda r: _int(r['id'])):
            output = [o for o in row['output'] if o.get('table') == 'home_building']
            if not output or _int(output[0]['id']) not in group_of:
                continue
            level = _int(output[0]['id'])
            kwargs = self.kw(row, 'HomeBuildingRecipe', _int(row['id']))
            choices = tuple(self.use(_refs(options)) for _, options in sorted(
                (row.get('material_choices') or {}).items(), key=lambda kv: _int(kv[0])))
            kwargs.update(building=group_of[level], level=level, tab=row['tab'],
                          materials=self.use(_refs(row['materials'])),
                          choices=tuple(c for c in choices if c), time=row['time_seconds'] or 0,
                          limit=_int(row.get('queue_limit')), satiety=row['satiety_cost'] or 0,
                          group=tuple(_int(g) for g in str(row.get('group') or '').split('|') if _int(g)))
            kwargs.update(_unlock_fields(row.get('unlock'), technologies))
            recipe.add('HomeBuildingRecipe', kwargs['name'], comment=kwargs['cn'], **kwargs)
        modules.append(recipe)
        ranch = self.module('home', 'ranch', ['HomeRanchDrop'])
        for row in sorted(self.data.load('home_ranch_drops'), key=lambda r: _int(r['id'])):
            if not row['item'] or not row['item'].startswith('common_item:'):
                continue
            ident = _int(row['item'].split(':')[1])
            kwargs = self.kw(items.get(('common_item', ident)) or row, 'HomeRanchDrop', _int(row['id']))
            self.use((('common_item', ident, None),))
            kwargs.update(item=ident, min=row['min'], max=row['max'], rate=row['rate'], drop_time=row['drop_time'],
                          species=tuple(row['species']))
            ranch.add('HomeRanchDrop', kwargs['name'], comment=kwargs['cn'], **kwargs)
        modules.append(ranch)
        return modules

    """
    Open world
    """

    @property
    def map_textures(self):
        """Exported map textures of the projection (map_textures.json) by asset path"""
        if self._map_textures is None:
            path = os.path.join(self.data.folder, 'map_textures.json')
            if not os.path.exists(path):
                raise SystemExit(f'No map_textures.json in {self.data.folder}, '
                                 f'make the projection with project-current --map-textures')
            self._map_textures = {r['asset_path']: r for r in self.data.load('map_textures')
                                  if r['status'] == 'exported'}
        return self._map_textures

    def map_icon(self, icon, user):
        """Convert an exported map icon to a content-addressed webp template (longest side ICON_SIZE), returns its
        repo path or ''"""
        return self.texture_icon(icon, user, MAP_ICON_DIR, self.map_icon_index)

    def combat_icon(self, icon, user):
        """The same for the combat textures (skill battle icons, battle HUD portraits), in COMBAT_ICON_DIR"""
        return self.texture_icon(icon, user, COMBAT_ICON_DIR, self.combat_icon_index)

    @property
    def item_icons(self):
        """Exported UI icons of the projection (icons.json) keyed by icon path"""
        if self._item_icons is None:
            path = os.path.join(self.data.folder, 'icons.json')
            if os.path.exists(path):
                self._item_icons = {i['icon']: i for i in self.data.load('icons') if i['status'] == 'exported'}
            else:
                self._item_icons = {}
        return self._item_icons

    def home_icon(self, icon, user):
        """Export a building pixel sprite cleanly at its native source resolution into HOME_ICON_DIR"""
        if not icon:
            return ''
        return self._save_icon(self.item_icons.get(icon), icon, user, HOME_ICON_DIR, self.home_icon_index,
                               resize=False)

    def _save_icon(self, record, key, user, folder, index, resize=True):
        if record is None:
            return ''
        source = os.path.join(self.data.folder, record['file'])
        if not os.path.exists(source):
            return ''
        name = record['sha256'][:16] + '.webp'
        path = f'{folder}/{name}'
        entry = index.get(key)
        if entry is None:
            from PIL import Image
            with Image.open(source) as image:
                image = image.convert('RGBA')
                if resize:
                    image.thumbnail((ICON_SIZE, ICON_SIZE), Image.LANCZOS)
                buffer = io.BytesIO()
                image.save(buffer, format='WEBP', lossless=True, exact=True)
                size = image.size
            self.files[path] = buffer.getvalue()
            entry = index[key] = {
                'file': name, 'source_sha256': record['sha256'], 'source_size': [record['width'], record['height']],
                'size': list(size), 'used_by': []}
        if user not in entry['used_by']:
            entry['used_by'].append(user)
        return path

    def texture_icon(self, icon, user, folder, index):
        if not icon:
            return ''
        record = self.map_textures.get('Assets/Arts/' + icon) or self.map_textures.get('Assets/ResourcesAssets/' + icon)
        return self._save_icon(record, icon, user, folder, index, resize=True)

    def gen_map(self):
        planes = {}
        module = self.module('map', 'plane', ['MapPlane'])
        for row in sorted(self.data.load('world_planes'), key=lambda r: _int(r['id'])):
            if not row['texture_size']:
                # The texture is missing in the client (6400001 ...)
                continue
            ident = _int(row['id'])
            kwargs = self.kw(row, 'MapPlane', ident)
            tiles = row['tiles']
            kwargs.update(
                scene=row['scene'], parent_id=row['parent'] or 0, texture=row['texture'],
                tiles=(tiles['rows'], tiles['cols'], row['texture_size'][0] // tiles['cols']) if tiles else (),
                texture_size=tuple(row['texture_size']), map_size=tuple(_int(v) for v in row['map_size']),
                centre=tuple(row['map_offset']), scene_size=tuple(row['scene_size']),
                rotation=round(row['rotation'], 4), north=row['north_angle'], border=row['border'] or '',
                enter_scale=round(row['enter_scale'], 4))
            planes[ident] = row
            module.add('MapPlane', kwargs['name'], comment=kwargs['cn'] or row['texture'], **kwargs)
        modules = [module]

        # Regions, zones and places
        region = self.module('map', 'region', ['MapPlace', 'MapRegion', 'MapZone'])
        classes = {'region': 'MapRegion', 'zone': 'MapZone', 'place': 'MapPlace'}
        rows = [r for r in self.data.load('world_regions') if r['kind'] in classes and r['plane'] in planes]
        for kind in ('region', 'zone', 'place'):
            for row in sorted((r for r in rows if r['kind'] == kind), key=lambda r: _int(r['id'])):
                cls = classes[kind]
                kwargs = self.kw(row, cls, _int(row['id']))
                kwargs.update(plane_id=row['plane'], parent_id=row['parent'] or 0,
                              polygon=tuple(tuple(p) for p in row['polygon']))
                if kind == 'region':
                    kwargs.update(exp=row['exp'] or 0, area_pos=_xz(row.get('area_pos')))
                elif kind == 'zone':
                    kwargs.update(city=row['city'])
                else:
                    kwargs.update(label_id=_int(row['label']) or 0)
                region.add(cls, kwargs['name'], comment=kwargs['cn'], **kwargs)
        modules.append(region)

        # Big-map area labels
        label = self.module('map', 'label', ['MapLabel'])
        for row in sorted(self.data.load('world_labels'), key=lambda r: _int(r['id'])):
            if row['plane'] not in planes:
                continue
            kwargs = self.kw(row, 'MapLabel', _int(row['id']))
            kwargs.update(plane_id=row['plane'], position=_xz(row['position']), place_id=row['place'] or 0,
                          region_id=row['region'] or 0)
            label.add('MapLabel', kwargs['name'], comment=kwargs['cn'], **kwargs)
        modules.append(label)

        # Teleports and gates. A gate has no landing, it leads to the map of the scene it is named after.
        markers = self.data.load('world_markers')
        by_scene_name = defaultdict(list)
        for ident, row in planes.items():
            if not row['parent']:
                by_scene_name[_cn(row, 'scene_name')].append(ident)
        teleport = self.module('map', 'teleport', ['Teleport'])
        for row in sorted(markers, key=lambda r: _int(r['id'])):
            kind = TELEPORT_KINDS.get(row['type'])
            if kind is None or row['plane'] not in planes or not row['position']:
                continue
            ident = _int(row['id'])
            kwargs = self.kw(row, 'Teleport', ident)
            landing = row['landing']
            if kind == 'gate':
                arrival = by_scene_name.get(kwargs['cn'], [])
                arrival = arrival[0] if len(arrival) == 1 else 0
            else:
                arrival = landing['plane'] if landing else 0
            kwargs.update(kind=kind, plane_id=row['plane'], region_id=row['region'] or 0,
                          position=_xz(row['position']), landing=_xz(landing['position']) if landing else (),
                          arrival_plane_id=arrival or 0, unlock=row['unlock'] or '', icon=row['icon'] or '',
                          icon_file=self.map_icon(row['icon'], f'Teleport_{ident}'), fog_mask=row['fog_mask'] or '',
                          object=row['object'] or 0, height=_round(row['position'][1], 2),
                          landing_height=_round(landing['position'][1], 2) if landing else 0.,
                          fog_hidden=bool(row.get('fog_mask_unlocked')))
            teleport.add('Teleport', kwargs['name'], comment=f'{kwargs["cn"]} / {kind}', **kwargs)
        modules.append(teleport)

        # Marker types of the big-map filter, with the icons of their markers
        icons = defaultdict(list)
        for row in sorted(markers, key=lambda r: _int(r['id'])):
            if row['icon'] and row['icon'] not in icons[row['type']]:
                icons[row['type']].append(row['icon'])
        marker = self.module('map', 'marker', ['MapMarkerType'])
        for row in sorted(self.data.load('world_marker_types'), key=lambda r: _int(r['id'])):
            ident = _int(row['id'])
            kwargs = self.kw(row, 'MapMarkerType', ident)
            user = f'MapMarkerType_{ident}'
            paths = tuple(icons.get(ident, ()))
            kwargs.update(icons=paths, icon_files=tuple(self.map_icon(p, user) for p in paths),
                          filter_icon=row['filter_icon'] or '',
                          filter_icon_file=self.map_icon(row['filter_icon'], user),
                          filter=row['filter_show'], dynamic=row['dynamic'], zoom=tuple(row['zoom'] or ()))
            marker.add('MapMarkerType', kwargs['name'], comment=kwargs['cn'], **kwargs)
        modules.append(marker)
        # The rows of the world HUD, those with a text
        interaction = self.module('map', 'interaction', ['WorldInteraction'])
        for row in sorted(self.data.load('world_interactions'), key=lambda r: _int(r['id'])):
            if not (row['name'] or {}).get('zh-CN'):
                continue
            kwargs = self.kw(row, 'WorldInteraction', _int(row['id']))
            kwargs.update(action=row['action'] or 0, ability=row['ability'] or '', priority=row['priority'] or 0,
                          range=row['range'] or 0., icon=row['icon'] or '')
            interaction.add('WorldInteraction', kwargs['name'], comment=kwargs['cn'], **kwargs)
        modules.append(interaction)
        if os.path.exists(os.path.join(self.data.folder, 'world_gates.json')):
            modules.append(self.gen_gates())
        if os.path.exists(os.path.join(self.data.folder, 'scene_doors.json')):
            modules += self.gen_doors()
        self.finish('map', modules)
        self.gen_objects(planes)

    def gen_objects(self, planes):
        """assets/map/<plane>/objects.json: placed objects by category, one row per line"""
        for block in self.data.load('world_objects'):
            if block['plane'] not in planes:
                continue
            cols = {name: i for i, name in enumerate(block['columns'])}
            categories = defaultdict(list)
            reborn, appear = {}, {}
            for row in block['rows']:
                category = row[cols['category']]
                if row[cols['reborn']]:
                    reborn[row[cols['spawner']]] = row[cols['reborn']]
                if row[cols['appear']]:
                    appear[row[cols['id']]] = row[cols['appear']]
                if category in ('enemy_fixed', 'enemy_random', 'boss'):
                    ref = row[cols['group']]
                elif category == 'kibo':
                    ref = row[cols['pet']]
                elif category == 'kibo_egg':
                    ref = row[cols['egg']]
                else:
                    ref = row[cols['marker']]
                if row[cols['x']] is None:
                    continue
                categories[category].append([
                    _round(row[cols['x']]), _round(row[cols['z']]), _round(row[cols['y']]), row[cols['id']],
                    row[cols['spawner']], row[cols['region']] or 0, ref or 0])
            header = {'plane': block['plane'], 'scene': block['scene'],
                      'data': self.data.version.replace('\n# Data: ', '; '),
                      'columns': list(OBJECT_COLUMNS), 'ref': OBJECT_REFS,
                      'counts': {k: len(v) for k, v in sorted(categories.items())},
                      # Respawn rule of a spawner (spawnerReborn) and story condition of an object (appearCond)
                      'reborn_rules': REBORN_RULES,
                      'reborn': {str(k): v for k, v in sorted(reborn.items())},
                      'appear': {str(k): v for k, v in sorted(appear.items())}}
            lines = ['{']
            for key, value in header.items():
                lines.append(f' {json.dumps(key)}: {json.dumps(value, ensure_ascii=False)},')
            lines.append(' "objects": {')
            names = sorted(categories)
            for i, category in enumerate(names):
                lines.append(f'  {json.dumps(category)}: [')
                rows = categories[category]
                for j, row in enumerate(rows):
                    lines.append('   ' + json.dumps(row, separators=(',', ':')) + (',' if j < len(rows) - 1 else ''))
                lines.append('  ]' + (',' if i < len(names) - 1 else ''))
            lines.append(' }')
            lines.append('}')
            self.files[f'assets/map/{block["plane"]}/objects.json'] = '\n'.join(lines) + '\n'

    def gen_world(self):
        module = self.module('world', 'boss', ['WorldBoss'])
        enemies = self.data.table('enemy')
        for row in sorted(self.data.load('world_bosses'), key=lambda r: _int(r['id'])):
            ident = _int(row['id'])
            kwargs = self.kw(row, 'WorldBoss', ident)
            chest = row['first_chest']
            bars = tuple(_int(share) for share in enemies[_int(row['enemy'])]['hpIndex'].split('|') if share)
            kwargs.update(
                kind=row['kind'], plane_id=row['plane'], region_id=row['region'] or 0, zone_id=row['zone'] or 0,
                position=_xz(row['position']), landing=_xz(row['landing']['position']) if row['landing'] else (),
                enemy_group=row['enemy_group'] or 0, enemies=tuple(row['enemies']), enemy=row['enemy'] or 0,
                pet=row['pet'] or 0, element=tuple(row['element']), appear=row['appear'] or '',
                unlock=row['unlock'] or '', first_chest=chest['id'] if chest else 0,
                first_chest_reward=self.use(_refs(chest['reward_display'])) if chest else (),
                reborn=row['reborn'] or '', icon=row['icon'] or '',
                icon_file=self.map_icon(row['icon'], f'WorldBoss_{ident}'),
                levels=tuple(tuple(lv) for lv in row.get('levels') or ()), catch_hp=row.get('catch_hp') or 0,
                hp_bars=bars if len(bars) > 1 else (),
                group_type=row.get('group_type') or 0, battle_radius=row.get('battle_radius') or 0)
            module.add('WorldBoss', kwargs['name'], comment=f'{kwargs["cn"]} / {row["kind"]}', **kwargs)
        self.finish('world', [module])

    def gen_gather(self):
        scene_planes = {r['scene']: _int(r['id']) for r in self.data.load('world_planes') if not r['parent']}
        rows = sorted(self.data.load('gather_items'), key=lambda r: _int(r['id']))
        category = self.module('gather', 'category', ['GatherCategory'])
        seen = set()
        for row in sorted(rows, key=lambda r: r['category']):
            if row['category'] in seen:
                continue
            seen.add(row['category'])
            kwargs = dict(id=row['category'], name=f'GatherCategory_{row["category"]}',
                          **self.data.texts(row, 'category_name'))
            category.add('GatherCategory', kwargs['name'], comment=kwargs['cn'], **kwargs)
        item = self.module('gather', 'item', ['GatherItem'])
        for row in rows:
            ident = _int(row['id'])
            kwargs = self.kw(row, 'GatherItem', ident)
            table, item_id = row['item'].split(':')
            self.use(((table, _int(item_id), None),))
            kwargs.update(category=row['category'], item=_int(item_id), spawners=tuple(row['spawners']),
                          planes=tuple((scene_planes[_int(s)], n) for s, n in row['placed'].items()
                                       if _int(s) in scene_planes))
            item.add('GatherItem', kwargs['name'], comment=kwargs['cn'], **kwargs)
        building = self.module('gather', 'building', ['CollectionBuilding'])
        markers = {_int(m['id']): m for m in self.data.load('world_markers')}
        for row in sorted(self.data.load('collection_buildings'), key=lambda r: _int(r['id'])):
            if not row['object_found']:
                continue
            ident = _int(row['id'])
            marker = markers.get(row['marker'])
            # The marker title (狼嚎平原伐木场) is unique, the building name (伐木场) is not
            kwargs = self.kw(marker or row, 'CollectionBuilding', ident)
            kwargs.update(collection_type=row['collection_type'], plane_id=row['plane'], region_id=row['region'] or 0,
                          position=_xz(row['position']), object=row['object'],
                          levels=tuple(lv['id'] for lv in row['levels']), marker=row['marker'] or 0,
                          icon=row['icon'] or '', icon_file=self.map_icon(row['icon'], f'CollectionBuilding_{ident}'))
            building.add('CollectionBuilding', kwargs['name'], comment=kwargs['cn'], **kwargs)
        self.finish('gather', [category, item, building])

    def gen_kibo(self):
        scene_planes = {r['scene']: _int(r['id']) for r in self.data.load('world_planes') if not r['parent']}
        rows = sorted(self.data.load('kibo_species'), key=lambda r: _int(r['id']))
        labours = {}
        for row in rows:
            for work in (row['labour'] or {}).get('types', []):
                labours.setdefault(work['type'], work)
        labour = self.module('kibo', 'labour', ['KiboLabour'])
        for ident, work in sorted(labours.items()):
            kwargs = dict(id=ident, name=f'KiboLabour_{ident}', **self.data.texts(work))
            labour.add('KiboLabour', kwargs['name'], comment=kwargs['cn'], **kwargs)
        species = self.module('kibo', 'species', ['Habitat', 'KiboEgg', 'KiboSpecies', 'KiboWork'])
        for row in rows:
            kwargs = self.kw(row, 'KiboSpecies', _int(row['id']))
            work = row['labour'] or {}
            kwargs.update(
                element=tuple(row['element']), rarity=row['rarity'], catchable=row['catchable'],
                catch_hp=row['catch_hp'] or 0, catch_modulus=row['catch_modulus'] or 0, icon=row['icon'] or '',
                habitat=tuple(_Call('Habitat', dict(point=h['id'], plane=h['plane'] or 0, position=tuple(h['position']),
                                                    place=h['place'] or 0, region=h['region'] or 0))
                              for h in row['habitat'] if h.get('found')),
                labour=tuple(_Call('KiboWork', _work(w)) for w in work.get('types', [])),
                size=work.get('size') or 0,
                wild=tuple((scene_planes[_int(s)], n) for s, n in row['wild'].items() if _int(s) in scene_planes),
                enemies=tuple(row['enemies']),
                talents=tuple((g['group'], g['min_level'], g['max_level']) for g in work.get('talent_groups', [])),
                satiety=work.get('satiety') or 0, water_speed=work.get('water_speed') or 0,
                feed_speed=work.get('feed_speed') or 0)
            evo_items = self.use(_refs(row.get('evo_items')))
            starsoul_item = row.get('starsoul_item') or 0
            if starsoul_item:
                self.use((('common_item', starsoul_item, None),))
            for key, value in (
                ('pet_group', row.get('pet_group') or 0),
                ('pet_group_name', _cn(row, 'pet_group_name')),
                ('evo_from', row.get('evo_from') or 0),
                ('evo_next', row.get('evo_next') or 0),
                ('evo_level_need', row.get('evo_level_need') or 0),
                ('evo_items', evo_items),
                ('starsoul_id', row.get('starsoul_id') or 0),
                ('starsoul_item', starsoul_item),
                ('innate_dna', tuple(row.get('innate_dna') or ())),
                ('special_dna', tuple(row.get('special_dna') or ())),
                ('attr_recommend', tuple(row.get('attr_recommend') or ())),
                ('dna_recommend', tuple(row.get('dna_recommend') or ())),
                ('is_mutation', bool(row.get('is_mutation'))),
            ):
                if value:
                    kwargs[key] = value
            species.add('KiboSpecies', kwargs['name'], comment=kwargs['cn'], **kwargs)
        for row in sorted(self.data.load('kibo_eggs'), key=lambda r: _int(r['id'])):
            kwargs = self.kw(row, 'KiboEgg', _int(row['id']))
            kwargs.update(rarity=row['rarity'], element=row['element'], icon=row['icon'] or '', pet=row['pet'] or 0,
                          hatch_seconds=row['hatch_seconds'] or 0, world_item=row['world_item'] or 0)
            species.add('KiboEgg', kwargs['name'], comment=kwargs['cn'], **kwargs)
        # 星结卡, named after their items; the fixed card has none
        card = self.module('kibo', 'card', ['StarlinkCardKind'])
        for row in sorted(self.data.load('starlink_cards'), key=lambda r: (r['rarity_order'], _int(r['id']))):
            if not row['item']:
                continue
            item = _int(row['item'].split(':')[1])
            self.use((('common_item', item, None),))
            kwargs = self.kw(row, 'StarlinkCardKind', _int(row['id']))
            kwargs.update(item=item, power=row['catch_value'], quality=row['quality'] or 0,
                          rarity_order=row['rarity_order'], fixed=row['fixed'],
                          boss_start_num=tuple(row.get('boss_start_num') or ()),
                          boss_up_rate=tuple(row.get('boss_up_rate') or ()))
            card.add('StarlinkCardKind', kwargs['name'], comment=kwargs['cn'], **kwargs)
        # Where each codex species is obtained
        source = self.module('kibo', 'source', ['KiboSource'])
        eggs = {_int(r['id']) for r in self.data.load('kibo_eggs')}
        regions = {_int(r['id']): r for r in self.data.load('world_regions')}
        for row in sorted(self.data.load('kibo_sources'), key=lambda r: (r['codex'], _int(r['id']))):
            kwargs = self.kw(row, 'KiboSource', _int(row['id']))
            region = regions.get((row['hint_place'] or {}).get('region_id') or 0)
            kwargs.update(
                codex=row['codex'], codex_suffix=row['codex_suffix'] or '', rarity=row['rarity'] or 0,
                catchable=row['catchable'],
                wild=tuple((w['plane'], _round(w['position'][0]), _round(w['position'][1])) for w in row['wild']),
                fights=tuple((f['plane'], _round(f['position'][0]), _round(f['position'][1]), f['kind'], f['group'])
                             for f in row['fights']),
                bosses=tuple(row['bosses']), eggs=tuple(e['egg'] for e in row['eggs'] if e['egg'] in eggs),
                egg_shops=tuple((e['egg'], s['good'], s['shop']) for e in row['eggs'] for s in e['shops']),
                egg_wild=tuple((e['egg'], w['plane'], _round(w['position'][0]), _round(w['position'][1]))
                               for e in row['eggs'] for w in e['wild']),
                habitat=tuple(row['habitat']), hint=(row['hint'] or {}).get('zh-CN', ''),
                hint_plane=region['plane'] if region else 0, hint_region=region and _int(region['id']) or 0,
                refresh=(row['refresh'] or {}).get('daily') or '')
            source.add('KiboSource', kwargs['name'], comment=kwargs['cn'], **kwargs)
        modules = [labour, species, card, source]
        if starsoul_rows := self.optional('kibo_starsoul'):
            grouped = defaultdict(list)
            for row in starsoul_rows:
                grouped[row['starsoul_id']].append(row)
            starsoul = self.module('kibo', 'starsoul', ['KiboStarSoul', 'StarSoulNode'])
            for ss_id, nodes in sorted(grouped.items()):
                nodes.sort(key=lambda r: (r['group'], r['node'], _int(r['id'])))
                built = []
                for r in nodes:
                    args = dict(id=_int(r['id']), group=r['group'], node=r['node'], type=r['type'],
                                unlock_level=r['unlock_level'] or 0, echo_count=r['echo_count'] or 0)
                    cost = self.use(_refs(r.get('cost')))
                    ret_items = self.use(_refs(r.get('return_items')))
                    if cost:
                        args['cost'] = cost
                    if r.get('return_echo'):
                        args['return_echo'] = r['return_echo']
                    if ret_items:
                        args['return_items'] = ret_items
                    if r.get('skill_gain'):
                        args['skill_gain'] = r['skill_gain']
                    if r.get('attributes'):
                        args['attributes'] = r['attributes']
                    built.append(_Call('StarSoulNode', args))
                starsoul.add('KiboStarSoul', f'KiboStarSoul_{ss_id}', comment=f'星魂 {ss_id}',
                             id=ss_id, name=f'KiboStarSoul_{ss_id}', cn=f'星魂{ss_id}', en='', jp='',
                             nodes=tuple(built))
            modules.append(starsoul)
        if dna_rows := self.optional('kibo_dna'):
            dna = self.module('kibo', 'dna', ['KiboDna'])
            for row in sorted(dna_rows, key=lambda r: _int(r['id'])):
                kwargs = self.kw(row, 'KiboDna', _int(row['id']))
                fruit_str = row.get('fruit_item') or ''
                fruit_item = _int(fruit_str.partition(':')[2]) if ':' in fruit_str else 0
                if fruit_item:
                    self.use((('common_item', fruit_item, None),))
                for key, value in (
                    ('rarity', row.get('rarity') or 0),
                    ('grade_score', row.get('grade_score') or 0),
                    ('type', row.get('type') or 0),
                    ('talent_type', row.get('talent_type') or 0),
                    ('evo_dna', row.get('evo_dna') or 0),
                    ('element', row.get('element') or 0),
                    ('fruit_item', fruit_item),
                    ('is_rarity', bool(row.get('is_rarity'))),
                ):
                    if value:
                        kwargs[key] = value
                dna.add('KiboDna', kwargs['name'], comment=kwargs['cn'], **kwargs)
            modules.append(dna)
        if train_rows := self.optional('kibo_train_cost'):
            train = self.module('kibo', 'train', ['KiboTrainCost', 'TrainLevel'])
            for row in sorted(train_rows, key=lambda r: _int(r['id'])):
                ident = _int(row['id'])
                rec = self.use(_refs(row.get('recommend_cost')))
                nrec = self.use(_refs(row.get('not_recommend_cost')))
                levels = tuple(_Call('TrainLevel', dict(level=lv['level'], weights=tuple(lv['weights'])))
                               for lv in row.get('levels') or ())
                train.add('KiboTrainCost', f'KiboTrainCost_{ident}', comment=f'阶别 {row["rarity"]}',
                          id=ident, name=f'KiboTrainCost_{ident}', cn=f'阶别{row["rarity"]}', en='', jp='',
                          rarity=row['rarity'], recommend_cost=rec, not_recommend_cost=nrec, levels=levels)
            modules.append(train)
        if pot_rows := self.optional('kibo_potentials'):
            potential = self.module('kibo', 'potential', ['KiboPotential', 'PotentialLevel'])
            for row in sorted(pot_rows, key=lambda r: (r.get('order') or 0, _int(r['id']))):
                ident = _int(row['id'])
                fruit_str = row.get('fruit_item') or ''
                fruit_item = _int(fruit_str.partition(':')[2]) if ':' in fruit_str else 0
                if fruit_item:
                    self.use((('common_item', fruit_item, None),))
                levels = tuple(_Call('PotentialLevel', dict(
                    level=lv['level'], next_exp=lv['next_exp'], min=lv['min'], max=lv['max'],
                    next_value=lv['next_value'])) for lv in row.get('levels') or ())
                kwargs = self.kw(row, 'KiboPotential', ident)
                kwargs.update(attribute=row['attribute'], order=row.get('order') or 0,
                              fruit_item=fruit_item, fruit_exp=row.get('fruit_exp') or 0, levels=levels)
                potential.add('KiboPotential', kwargs['name'], comment=kwargs['cn'], **kwargs)
            modules.append(potential)
        self.finish('kibo', modules)

    def gen_codex(self):
        """
        星临图志 (the kibo codex): its cards, what each egg hatches, the eggs of the 特殊兑换 shop
        """
        rows = sorted(self.data.load('kibo_species'), key=lambda r: _int(r['id']))
        entry = self.module('codex', 'entry', ['CodexEntry'])
        cards = sorted((r for r in rows if r.get('iconography_show') and r.get('iconography')),
                       key=lambda r: (r['iconography'], r.get('iconography_suffix') or '', _int(r['id'])))
        for order, row in enumerate(cards):
            ident = _int(row['id'])
            kwargs = self.kw(row, 'CodexEntry', ident)
            suffix = row.get('iconography_suffix') or ''
            kwargs.update(number=row['iconography'], suffix=suffix, species=ident, order=order,
                          special=bool(row.get('special')))
            entry.add('CodexEntry', kwargs['name'], comment=f'NO.{row["iconography"]}{suffix} {kwargs["cn"]}',
                      **kwargs)
        # A name of several species (苗鸡, the plain one and its special one) is the plain one
        by_name = {}
        for row in sorted(rows, key=lambda r: (bool(r.get('special')), _int(r['id']))):
            by_name.setdefault(_cn(row), _int(row['id']))
        hatch = self.module('codex', 'egg', ['EggHatch'])
        for row in sorted(self.data.load('kibo_eggs'), key=lambda r: _int(r['id'])):
            text = _cn(row, 'description')
            species, sure = [], False
            for pattern, always in EGG_HATCH_TEXTS:
                for found in pattern.findall(text):
                    named = [by_name[name] for name in found.split('、') if name in by_name]
                    if named:
                        sure = sure or always
                        species += [s for s in named if s not in species]
            kwargs = self.kw(row, 'EggHatch', _int(row['id']))
            kwargs.update(egg=_int(row['id']), species=tuple(species), sure=sure and bool(species))
            hatch.add('EggHatch', kwargs['name'], comment=kwargs['cn'], **kwargs)
        self.finish('codex', [entry, hatch])

    def gen_shop(self):
        """
        The shops of the purchase plan (tasks/shop): every good with its item, price, limit and refresh
        """
        shops = {_int(r['id']): r for r in self.data.load('shops') if _int(r['id']) in SHOP_PLAN_SHOPS}
        shop_module = self.module('shop', 'shop', ['Shop'])
        goods_module = self.module('shop', 'goods', ['ShopGoods'])
        currencies = defaultdict(list)
        rows = sorted((r for r in self.data.load('shop_goods') if r['shop'] in shops and not r['deleted']),
                      key=lambda r: (SHOP_PLAN_SHOPS.index(r['shop']), r['order'] or 0, _int(r['id'])))
        for row in rows:
            item = tuple(_ref(e) for e in row['item'])
            cost = tuple(_ref(e) for e in row['cost'])
            if not item or not cost:
                continue
            self.use(item + cost)
            currencies[row['shop']].append(cost[0][:2])
            condition = row.get('condition') or ''
            level = _int(condition.split('#')[1]) if condition.startswith('2004#') else 0
            kwargs = self.kw(row, 'ShopGoods', _int(row['id']))
            kwargs.update(shop=row['shop'], item=item[0], cost=cost[0],
                          limit=row['limit'] if row['limit'] not in (None, 0) else -1,
                          refresh=(row['refresh_type'] or 0, str(row['refresh_param'] or '')),
                          player_level=level, order=row['order'] or 0, rarity=row.get('rarity') or 0)
            texts = row.get('unlock_description') or {}
            if texts.get('zh-CN'):
                kwargs['unlock'] = (texts['zh-CN'], texts.get('ja-JP') or '')
            goods_module.add('ShopGoods', kwargs['name'], comment=kwargs['cn'], **kwargs)
        for ident in SHOP_PLAN_SHOPS:
            row = shops.get(ident)
            if row is None:
                continue
            costs = currencies.get(ident) or [('', 0)]
            currency = max(set(costs), key=costs.count)
            kwargs = self.kw(row, 'Shop', ident)
            kwargs.update(currency=currency, group=_int(row.get('group')),
                          mall=(row.get('source') or {}).get('table') == 'mall_shop')
            shop_module.add('Shop', kwargs['name'], comment=kwargs['cn'], **kwargs)
        self.finish('shop', [shop_module, goods_module])

    def gen_grow(self):
        """Level curves of characters, kibo and 灵子, the 灵子 breakthrough ranks, experience items, world levels"""
        def condition(text, kind):
            # '2004|20' -> 20 for kind 2004 (星识等级), '2009|3' -> 3 for kind 2009 (世界等级, world_difficulty)
            parts = str(text or '').split('|')
            return _int(parts[1]) if len(parts) > 1 and _int(parts[0]) == kind else 0

        def levels(rows):
            return tuple(_Call('LevelStep', dict(level=r['level'], exp=r['exp'], player_level=condition(
                r.get('condition'), 2004))) for r in sorted(rows, key=lambda r: r['level']))

        def ranks(rows):
            return tuple(_Call('RankStep', dict(
                rank=r['rank'], level_cap=r['level_cap'], cost=self.use(_refs(r['cost'])),
                world_difficulty=condition(r['condition'], 2009), player_level=condition(r['condition'], 2004)))
                for r in sorted(rows, key=lambda r: r['rank']))

        def same(records, what):
            # The game gives every 灵子 of a rarity the same ranks, one line stands for all
            signatures = {json.dumps(r['ranks'], sort_keys=True) for r in records}
            if len(signatures) != 1:
                raise SystemExit(f'{what}: ranks differ between rows, GrowLine needs one line per row')
            return records[0]['ranks']

        constants = {r['id']: r['value'] for r in self.optional('grow_constants')}

        def gold(name):
            # 尤尼 per experience point of a level-up, the constant is in ‱; left out where the projection has none
            value = constants.get(name)
            return {} if value is None else {'gold_per_exp': _round(value / 10000, 4)}

        module = self.module('grow', 'line', ['GrowLine', 'LevelStep', 'RankStep'])
        # A character's level cap is the 星识 condition of its levels alone: the client never reads hero_rank (the
        # projection leaves it out) and its rank pages (临阶, talent_rank) need a level but cap none
        module.add('GrowLine', 'GrowLine_1', comment='角色', id=1, name='GrowLine_1', cn='角色', en='',
                   jp='キャラクター', kind='hero', rarity=0, levels=levels(self.data.load('hero_levels')), ranks=(),
                   **gold('HERO_LEVELUP_GOLD'))
        module.add('GrowLine', 'GrowLine_2', comment='奇波', id=2, name='GrowLine_2', cn='奇波', en='', jp='キボ',
                   kind='kibo', rarity=0, levels=levels(self.data.load('kibo_levels')), ranks=(),
                   **gold('PET_LEVELUP_GOLD'))
        souls = defaultdict(list)
        for row in self.data.load('soulessences'):
            souls[row['rarity']].append(row)
        soul_levels = defaultdict(list)
        for row in self.data.load('soulessence_levels'):
            soul_levels[row['rarity']].append(row)
        for rarity in sorted(soul_levels):
            ident = 10 + rarity
            module.add('GrowLine', f'GrowLine_{ident}', comment=f'灵子, rarity {rarity}', id=ident,
                       name=f'GrowLine_{ident}', cn='灵子', en='', jp='アニマ', kind='soul', rarity=rarity,
                       levels=levels(soul_levels[rarity]),
                       ranks=ranks(same(souls[rarity], f'灵子 rarity {rarity}')) if souls[rarity] else (),
                       **gold('WEAPON_LEVELUP_GOLD'))
        soul = self.module('grow', 'soul', ['Soul'])
        for row in sorted(self.data.load('soulessences'), key=lambda r: _int(r['id'])):
            kwargs = self.kw(row, 'Soul', _int(row['id']))
            kwargs.update(rarity=row['rarity'], profession=row['profession'] or 0, fodder_exp=row['fodder_exp'] or 0)
            soul.add('Soul', kwargs['name'], comment=kwargs['cn'], **kwargs)
        items = {(i['table'], _int(i['id'])): i for i in self.data.load('items')}
        exp = self.module('grow', 'exp', ['ExpItem'])
        for row in sorted(self.data.load('exp_items'), key=lambda r: (r['target'], r['exp'])):
            table, _, ident = row['item'].partition(':')
            ident = _int(ident)
            self.use(((table, ident, None),))
            kwargs = self.kw(items[(table, ident)], 'ExpItem', ident)
            kwargs.update(item=ident, exp=row['exp'], target=row['target'], quality=row['quality'] or 0)
            exp.add('ExpItem', kwargs['name'], comment=kwargs['cn'], **kwargs)
        difficulty = self.module('grow', 'difficulty', ['WorldDifficulty'])
        for row in sorted(self.data.load('world_difficulties'), key=lambda r: _int(r['id'])):
            kwargs = self.kw(row, 'WorldDifficulty', _int(row['id']))
            kwargs.update(note=_cn(row, 'note'), task=row['task'] or 0)
            difficulty.add('WorldDifficulty', kwargs['name'], comment=kwargs['cn'], **kwargs)
        modules = [module, soul, exp, difficulty]
        if raw_constants := self.optional('grow_constants'):
            constant = self.module('grow', 'constant', ['GrowConstant'])
            for row in sorted(raw_constants, key=lambda r: r['id']):
                key = row['id']
                ident = zlib.crc32(key.encode('utf-8')) & 0x7FFFFFFF
                constant.add('GrowConstant', f'GrowConstant_{key}', id=ident, name=f'GrowConstant_{key}',
                             cn=key, en='', jp='', key=key, value=row['value'])
            modules.append(constant)
        if os.path.exists(os.path.join(self.data.folder, 'talent_ranks.json')):
            modules += self.gen_talent(items)
        self.finish('grow', modules)

    def gen_talent(self, items):
        """星赐临阶 ranks and runes, rune recipes and boxes, gear with its level costs, gear qualities"""
        def item_kw(cls, ident, record):
            # Named after the item, as the game names runes and boxes
            row = items.get(('common_item', ident)) or record
            self.use((('common_item', ident, None),))
            return dict(id=ident, name=f'{cls}_{ident}', **self.data.texts(row))

        heroes = {_int(r['id']): r for r in self.data.load('heroes')}
        talent = self.module('grow', 'talent', ['RuneBox', 'RuneRecipe', 'TalentRank', 'TalentRune'])
        for row in sorted(self.data.load('talent_ranks'), key=lambda r: (r['hero'], r['rank'])):
            ident = _int(row['id'])
            hero = heroes.get(row['hero'])
            texts = self.data.texts(hero) if hero else {'cn': '', 'en': '', 'jp': ''}
            kwargs = dict(id=ident, name=f'TalentRank_{ident}', **texts, hero=row['hero'], rank=row['rank'],
                          runes=tuple(row['runes']), cost=self.use(_refs(row['cost'])), level=row['level'] or 0,
                          condition=row['condition'] or '', attributes=row['attributes'] or '')
            if not row['visible']:
                kwargs['visible'] = False
            talent.add('TalentRank', kwargs['name'], comment=f'{texts["cn"]} {row["rank"]}', **kwargs)
        for row in sorted(self.data.load('talent_runes'), key=lambda r: _int(r['id'])):
            ident = _int(row['id'])
            item = _int(row['item'].partition(':')[2])
            self.use((('common_item', item, None),))
            kwargs = dict(self.kw(row, 'TalentRune', ident), item=item, quality=row['quality'] or 0,
                          tier=row['tier'] or '', uni=row['uni'] or 0, cost=self.use(_refs(row['cost'])),
                          skill=tuple(row['skill']), attributes=row['attributes'] or '', type=row['type'] or '',
                          drop=bool(row['drop']))
            talent.add('TalentRune', kwargs['name'], comment=kwargs['cn'], **kwargs)
        for row in sorted(self.data.load('rune_recipes'), key=lambda r: _int(r['id'])):
            kwargs = item_kw('RuneRecipe', _int(row['id']), row)
            kwargs.update(materials=self.use(_refs(row['materials'])), condition=row['condition'] or '')
            talent.add('RuneRecipe', kwargs['name'], comment=kwargs['cn'], **kwargs)
        for row in sorted(self.data.load('rune_boxes'), key=lambda r: _int(r['id'])):
            kwargs = item_kw('RuneBox', _int(row['id']), row)
            kwargs.update(contents=self.use(_refs(row['contents'])), use_type=row['use_type'] or 0)
            talent.add('RuneBox', kwargs['name'], comment=kwargs['cn'], **kwargs)
        gear = self.module('grow', 'gear', ['Gear', 'GearQuality'])
        for row in sorted(self.data.load('gear'), key=lambda r: _int(r['id'])):
            kwargs = self.kw(row, 'Gear', _int(row['id']))
            kwargs.update(rarity=row['rarity'] or 0, slot=row['slot'] or 0, set=row['set'] or 0,
                          position=row['position'] or 0,
                          levels=tuple(self.use(_refs(level['cost'])) for level in row['levels']))
            if row['element']:
                kwargs['element'] = row['element']
            gear.add('Gear', kwargs['name'], comment=kwargs['cn'], **kwargs)
        for row in sorted(self.data.load('gear_qualities'), key=lambda r: _int(r['id'])):
            kwargs = self.kw(row, 'GearQuality', _int(row['id']))
            kwargs.update(value=row['value'] or 0)
            gear.add('GearQuality', kwargs['name'], comment=kwargs['cn'], **kwargs)
        return [talent, gear]

    def gen_bag(self):
        """The boxes the bag opens (tasks/bag): their item type, use type, bag tab and what each gives"""
        module = self.module('bag', 'box', ['GiftBox'])
        for row in sorted(self.optional('gift_boxes'), key=lambda r: _int(r['id'])):
            ident = _int(row['id'])
            contents = tuple(_ref(e) for e in row['contents'] if e.get('parsed', True))
            self.use(contents + (('common_item', ident, None),))
            kwargs = self.kw(row, 'GiftBox', ident)
            kwargs.update(type=row['type'] or 0, use_type=row['use_type'] or 0, bag=row['bag'] or 0,
                          sub_tab=row['sub_tab'] or 0, contents=contents)
            module.add('GiftBox', kwargs['name'], comment=kwargs['cn'], **kwargs)
        self.finish('bag', [module])

    def gen_doors(self):
        """Doors between scenes (scene_doors) and the points quests and doors move the player to (scene_points)"""
        planes = {_int(r['id']): r for r in self.data.load('world_planes')}
        points = self.module('map', 'point', ['ScenePoint'])
        for row in sorted(self.data.load('scene_points'), key=lambda r: _int(r['id'])):
            ident = _int(row['id'])
            pos, rot = row['position'] or [0, 0, 0], row['rotation'] or [0, 0, 0]
            kwargs = self.kw(row, 'ScenePoint', ident)
            kwargs.update(scene=row['scene'], plane_id=row['plane'] or 0,
                          position=(_round(pos[0], 3), _round(pos[2], 3)), height=_round(pos[1], 3),
                          yaw=_round(rot[1] / 100, 2) if len(rot) > 1 else 0, type=row['type'] or 0)
            points.add('ScenePoint', kwargs['name'], comment=kwargs['cn'] or None, **kwargs)
        doors = self.module('map', 'door', ['SceneDoor'])
        for row in sorted(self.data.load('scene_doors'), key=lambda r: (r['scene'], r['object'])):
            # Object ids are per scene: the scene keeps the keyword ids apart
            ident = row['scene'] * 10_000_000 + row['object']
            landing = row['landing']
            arrival = planes.get(landing['plane'] or 0)
            texts = self.data.texts(arrival) if arrival else {'cn': '', 'en': '', 'jp': ''}
            pos, there = row['position'], landing['position']
            kwargs = dict(id=ident, name=f'SceneDoor_{ident}', **texts, scene=row['scene'], plane_id=row['plane'] or 0,
                          region_id=row['region'] or 0, position=(_round(pos[0], 3), _round(pos[2], 3)),
                          height=_round(pos[1], 3), object=row['object'], action=_cn(row, 'action'),
                          interact=row['interact'] or 0, target=landing['id'], arrival_scene=landing['scene'],
                          arrival_plane_id=landing['plane'] or 0, landing=(_round(there[0], 3), _round(there[2], 3)),
                          landing_height=_round(there[1], 3))
            if row['appear']:
                kwargs['appear'] = row['appear']
            if row['disappear']:
                kwargs['disappear'] = row['disappear']
            comment = f'{row["scene"]} -> {landing["scene"]} {texts["cn"]}'.strip()
            doors.add('SceneDoor', kwargs['name'], comment=comment, **kwargs)
        return [points, doors]

    def gen_gates(self):
        """World gates: air walls, buff zones and weather with the conditions that place and remove them"""
        module = self.module('map', 'gate', ['WorldGate'])
        for row in sorted(self.data.load('world_gates'), key=lambda r: _int(r['id'])):
            if not row['plane']:
                continue
            ident = _int(row['id'])
            line = next((line['text'] for line in row.get('lines') or () if line.get('text')), {})
            shape = row.get('shape') or {}
            boxes = shape.get('boxes') or ()
            # A box around the map's arrival point is the map's own space (border box, height limit): no footprint
            footprint = (tuple(tuple(p) for p in boxes[0]['corners'])
                         if boxes and len(boxes) == 1 and not row.get('holds_arrival') else ())
            position = row['position'] or [0, 0, 0]
            kwargs = dict(id=ident, name=f'WorldGate_{ident}', cn=line.get('zh-CN', ''), en=line.get('en-US', ''),
                          jp=line.get('ja-JP', ''), kind=row['kind'], plane_id=row['plane'],
                          position=_xz(position), height=position[1], regions=tuple(row.get('encloses') or ()),
                          appear=row['appear'] or '', disappear=row['disappear'] or '',
                          initially_off=row['initially_off'], footprint=footprint if row['kind'] != 'weather' else (),
                          buff=row['buff'] or 0, trigger=(row['trigger_config'] or '').rsplit('/', 1)[-1],
                          resource=row['resource'] or '')
            lines, holds = shape.get('lines') or (), row.get('lines_hold_arrival') or ()
            if row.get('border_reach') is not None and len(lines) == 1 and holds:
                kwargs.update(loop=tuple(tuple(p) for p in lines[0]), keeps_inside=bool(holds[0]),
                              region_reach=tuple((_int(k), v) for k, v in sorted(row['border_reach'].items(),
                                                                                   key=lambda kv: _int(kv[0]))))
            module.add('WorldGate', kwargs['name'], comment=f'{row["kind"]} {row["resource"]}', **kwargs)
        return module

    def gen_story(self):
        """Quests with their steps and HUD lines, the quest types with their icons, the quest graphs"""
        if not os.path.exists(os.path.join(self.data.folder, 'quests.json')):
            return
        quests = sorted(self.data.load('quests'), key=lambda r: _int(r['id']))
        quest_ids = {_int(r['id']) for r in quests}
        steps = sorted((r for r in self.data.load('quest_steps') if r['quest'] in quest_ids),
                       key=lambda r: _int(r['id']))
        step_quest = {_int(r['id']): r['quest'] for r in steps}
        targets = sorted((r for r in self.data.load('quest_targets') if r['step'] in step_quest),
                         key=lambda r: _int(r['id']))
        targets_of = defaultdict(list)
        for row in targets:
            targets_of[row['step']].append(_int(row['id']))

        types = self.module('story', 'quest_type', ['QuestType'])
        for row in sorted(self.data.load('quest_types'), key=lambda r: _int(r['id'])):
            ident = _int(row['id'])
            kwargs = self.kw(row, 'QuestType', ident)
            kwargs.update(english=row['english'] or '', order=row['order'] or 0, color=row['color'] or '')
            for icon in QUEST_TYPE_ICONS:
                kwargs[f'{icon}_file'] = self.map_icon(row['icons'].get(icon), f'QuestType_{ident}')
            types.add('QuestType', kwargs['name'], comment=kwargs['cn'], **kwargs)

        module = self.module('story', 'quest', ['Quest'])
        for row in quests:
            ident = _int(row['id'])
            kwargs = self.kw(row, 'Quest', ident)
            part = row.get('dungeon_part') or {}
            kwargs.update(type=row['type'], tab=row['tab'], prev=tuple(row['prev']), level=row['level'] or 0,
                          condition=row['unlock'] or '', trigger=row['trigger'] or '', auto_accept=row['auto_accept'],
                          exp=row['exp'] or 0, rewards=self.use(_refs(row['rewards'])), steps=tuple(row['steps']),
                          dungeon=part.get('dungeon') or 0, parent=part.get('parent') or 0,
                          parent_step=part.get('parent_step') or 0)
            module.add('Quest', kwargs['name'], comment=kwargs['cn'] or None, **kwargs)

        step_module = self.module('story', 'step', ['QuestStep'])
        for row in steps:
            ident = _int(row['id'])
            kwargs = self.kw(row, 'QuestStep', ident, field='desc')
            kwargs.update(quest=row['quest'], node=row['node'], targets=tuple(targets_of.get(ident, ())),
                          reward_drop=row['reward_drop'] or 0,
                          reward=tuple((r['table'] or '', r['id'], r['min'], r['max']) for r in row['reward']),
                          mutex_spawners=tuple(row['mutex_spawners']))
            step_module.add('QuestStep', kwargs['name'], **kwargs)

        target_module = self.module('story', 'target', ['QuestTarget'])
        for row in targets:
            ident = _int(row['id'])
            kwargs = self.kw(row, 'QuestTarget', ident, field='desc')
            kwargs.update(step=row['step'], quest=step_quest[row['step']], button=_cn(row, 'btn'),
                          deliver=_cn(row, 'deliver'), counted=bool(row['counted']))
            target_module.add('QuestTarget', kwargs['name'], **kwargs)
        self.finish('story', [types, module, step_module, target_module])

        if os.path.exists(os.path.join(self.data.folder, 'quest_graphs.json')):
            graphs = [quest_graph(r) for r in self.data.load('quest_graphs') if _int(r['id']) in quest_ids]
            lines = ['{', f' "source": {json.dumps(self.data.version, ensure_ascii=False)},', ' "quests": [']
            for i, graph in enumerate(sorted(graphs, key=lambda g: g['quest'])):
                end = ',' if i < len(graphs) - 1 else ''
                lines.append('  ' + json.dumps(graph, ensure_ascii=False, separators=(',', ':')) + end)
            lines += [' ]', '}']
            self.files['assets/story/quest/quest_nodes.json'] = '\n'.join(lines) + '\n'

    def gen_items(self):
        """Items referenced by the other features, plus the stamina items"""
        icons = self.item_icons
        for row in self.data.load('stamina'):
            if row['key'].split(':')[0] in ('common_item', 'currency'):
                self.items_used.add((row['key'].split(':')[0], _int(row['id'])))
        rows = {(i['table'], _int(i['id'])): i for i in self.data.load('items')}
        modules = {'common_item': self.module('item', 'item', ['Item']),
                   'currency': self.module('item', 'currency', ['Currency'])}
        for key in sorted(self.items_used):
            row = rows.get(key)
            if row is None:
                continue
            table, ident = key
            cls = 'Item' if table == 'common_item' else 'Currency'
            kwargs = self.kw(row, cls, ident)
            icon_file = self.icon(icons.get(row['icon']), key) if row['icon'] else ''
            kwargs.update(quality=row['quality'] or 0, type=row['type'] or 0, icon=row['icon'] or '',
                          icon_file=icon_file)
            modules[table].add(cls, kwargs['name'], comment=kwargs['cn'], **kwargs)
        self.finish('item', [modules['currency'], modules['common_item']])
        index = {'source': self.data.version, 'size': ICON_SIZE, 'icons': dict(sorted(self.icon_index.items()))}
        self.files[f'{ICON_DIR}/index.json'] = json.dumps(index, ensure_ascii=False, indent=1, sort_keys=True) + '\n'

    def icon(self, record, key):
        """Convert an exported game icon to a content-addressed webp template"""
        if record is None:
            return ''
        source = os.path.join(self.data.folder, record['file'])
        if not os.path.exists(source):
            return ''
        name = record['sha256'][:16] + '.webp'
        path = f'{ICON_DIR}/{name}'
        entry = self.icon_index.get(record['icon'])
        if entry is None:
            from PIL import Image
            with Image.open(source) as image:
                image = image.convert('RGBA')
                image.thumbnail((ICON_SIZE, ICON_SIZE), Image.LANCZOS)
                buffer = io.BytesIO()
                image.save(buffer, format='WEBP', lossless=True, exact=True)
                size = image.size
            self.files[path] = buffer.getvalue()
            entry = self.icon_index[record['icon']] = {
                'file': name, 'source_sha256': record['sha256'], 'source_size': [record['width'], record['height']],
                'size': list(size), 'items': []}
        entry['items'].append(f'{key[0]}:{key[1]}')
        return path

    def generate(self):
        # Items last: they collect the references of the other features
        self.gen_dungeon()
        self.gen_crisis()
        self.gen_weekly()
        self.gen_abyss()
        self.gen_combat()
        self.gen_training()
        self.gen_daily()
        self.gen_battle_pass()
        self.gen_home()
        self.gen_map()
        self.gen_world()
        self.gen_gather()
        self.gen_kibo()
        self.gen_codex()
        self.gen_shop()
        self.gen_grow()
        self.gen_bag()
        self.gen_story()
        self.gen_items()
        index = {'source': self.data.version, 'icons': dict(sorted(self.map_icon_index.items()))}
        self.files[f'{MAP_ICON_DIR}/index.json'] = json.dumps(
            index, ensure_ascii=False, indent=1, sort_keys=True) + '\n'
        combat = {'source': self.data.version, 'icons': dict(sorted(self.combat_icon_index.items()))}
        self.files[f'{COMBAT_ICON_DIR}/index.json'] = json.dumps(
            combat, ensure_ascii=False, indent=1, sort_keys=True) + '\n'
        home_icons = {'source': self.data.version, 'icons': dict(sorted(self.home_icon_index.items()))}
        self.files[f'{HOME_ICON_DIR}/index.json'] = json.dumps(
            home_icons, ensure_ascii=False, indent=1, sort_keys=True) + '\n'
        return self.files


def write(files, root=ROOT, check=False):
    """Write changed files only, remove stale icons. Returns the list of changed paths."""
    changed = []
    for path, content in sorted(files.items()):
        full = os.path.join(root, path)
        data = content.encode('utf-8') if isinstance(content, str) else content
        old = None
        if os.path.exists(full):
            with open(full, 'rb') as f:
                old = f.read()
        if old == data:
            continue
        changed.append(path)
        if not check:
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, 'wb') as f:
                f.write(data)
    for folder in (ICON_DIR, MAP_ICON_DIR, COMBAT_ICON_DIR, HOME_ICON_DIR):
        icon_dir = os.path.join(root, folder)
        if not os.path.isdir(icon_dir):
            continue
        for name in sorted(os.listdir(icon_dir)):
            path = f'{folder}/{name}'
            if name.endswith('.webp') and path not in files:
                changed.append(path)
                if not check:
                    os.remove(os.path.join(root, path))
    return changed


_WORDS_JP = {}


def words_jp():
    """
    Returns:
        dict[str, list[str]]: CN text -> JP texts of the game's words (module/base/words_jp.json)
    """
    if not _WORDS_JP:
        with open(os.path.join(ROOT, 'module/base/words_jp.json'), encoding='utf-8') as f:
            _WORDS_JP.update(json.load(f))
    return _WORDS_JP


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--data', default=os.environ.get('APC_DATA'),
                        help='AzurPromiliaData project-current output, default $APC_DATA')
    parser.add_argument('--check', action='store_true', help='only report outdated files')
    args = parser.parse_args(argv)
    if not args.data:
        parser.error('--data or APC_DATA is required')
    files = Generator(Data(args.data)).generate()
    changed = write(files, check=args.check)
    for path in changed:
        print(('outdated: ' if args.check else 'updated: ') + path)
    digest = hashlib.sha256(''.join(sorted(files)).encode()).hexdigest()[:12]
    print(f'{len(files)} files, {len(changed)} changed, index {digest}')
    return 1 if args.check and changed else 0


if __name__ == '__main__':
    sys.exit(main())
