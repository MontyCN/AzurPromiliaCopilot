import importlib
import json
import os

from PIL import Image

from dev_tools import keyword_extract

VERSIONS = {'static_package': '1', 'default_package': '2', 'raw_base_package': '2',
            'raw_nostreaming_package': '2', 'raw_streaming_package': '2'}


def zh(text):
    return {'zh-CN': text}


def ref(table, ident, amount):
    return {'type': 3 if table == 'common_item' else 10, 'table': table, 'id': str(ident),
            'ref': f'{table}:{ident}', 'amount': str(amount), 'extra': [], 'raw': ''}


def make_projection(folder):
    os.makedirs(os.path.join(folder, 'icons'))
    Image.new('RGBA', (252, 252), (200, 180, 90, 255)).save(os.path.join(folder, 'icons', 'abc.png'))
    Image.new('RGBA', (64, 98), (180, 140, 80, 255)).save(os.path.join(folder, 'icons', 'wb.png'))
    data = {
        'manifest': {'kind': 'apc_projection', 'source_kind': 'local_client', 'client_version': '1.0.1',
                     'resource_versions': VERSIONS, 'locales': ['zh-CN']},
        'items': [
            {'key': 'common_item:310001', 'id': '310001', 'table': 'common_item', 'name': zh('普通金麦种子'),
             'quality': 1, 'type': 310, 'icon': 'UI/Icon/Item/seed.png'},
            {'key': 'common_item:400101', 'id': '400101', 'table': 'common_item', 'name': zh('普通金麦'),
             'quality': 1, 'type': 305, 'icon': ''},
            {'key': 'currency:3', 'id': '3', 'table': 'currency', 'name': zh('原初之流'), 'quality': 2, 'type': None,
             'icon': ''},
            {'key': 'common_item:999', 'id': '999', 'table': 'common_item', 'name': zh('未引用'), 'quality': 1,
             'type': 1, 'icon': ''},
        ],
        'icons': [{'icon': 'UI/Icon/Item/seed.png', 'status': 'exported', 'file': 'icons/abc.png',
                   'sha256': 'ab' * 32, 'width': 252, 'height': 252},
                  {'icon': 'UI/Icon/HomeBuilding/wb.png', 'status': 'exported', 'file': 'icons/wb.png',
                   'sha256': 'cd' * 32, 'width': 64, 'height': 98}],
        'daily_stages': [{'id': str(10100 + d), 'name': zh('银光闪闪'), 'family': '101', 'family_sort': 101,
                          'tab': '1', 'tab_name': zh('基础材料'), 'tab_sort': 30, 'difficulty': d,
                          'dungeon_id': '3580', 'recommended_level': 15, 'cost': [ref('currency', 3, 30)],
                          'unlock': '2004#1',
                          'reward_preview': [ref('currency', 3, d), {'type': 33, 'table': 'accessory_customed',
                                                                     'id': '50017', 'amount': '-1'}]}
                         for d in (2, 1)],
        'main_quest_chapters': [{'id': '1', 'label': zh('Chp.Ⅰ'), 'name': zh('萨满手札'), 'sort': 1, 'unlock': '2004#1',
                                 'stages': ['2', '1']}],
        'main_quest_stages': [{'id': str(i), 'code': f'1-{i}', 'name': zh(name), 'chapter': 1, 'sort': i,
                               'dungeon_id': str(3589 + i), 'recommended_level': level,
                               'cost': [ref('currency', 3, 30)], 'unlock': f'2004#{i}'}
                              for i, name, level in ((2, '寻生机', 15), (1, '离故土', 10))],
        'crisis_stages': [{'id': '10201', 'name': zh('管管奇波，救救草药'), 'kind': 'regular', 'difficulty': 2,
                           'difficulty_unlock_level': 15, 'recommended_level': 30, 'dungeon_id': '3001', 'sort': 1,
                           'cost': [ref('currency', 3, 1)], 'reward_preview': [], 'unlock': ''}],
        'weekly_stages': [{'id': '101', 'name': zh('暗焰兽'), 'group': '1', 'difficulty': 1, 'recommended_level': 20,
                           'dungeon_id': '35750', 'sort': 101, 'cost': [ref('currency', 3, 40)], 'unlock': '',
                           'reward_preview': [ref('common_item', 400101, 3)]}],
        'stamina': [{'key': 'currency:3', 'id': '3'}],
        'activity_quests': [{'id': '1', 'name': zh('每日登录'), 'tab': 'daily', 'target': 1, 'points': 20,
                             'jump': None, 'finish_condition': '12001#1'}],
        'battle_pass_tasks': [{'id': '1001101', 'name': zh('登录游戏'), 'tab': 'daily', 'target': 1,
                               'exp': [ref('currency', 50, 300)], 'jump': None, 'condition': '12001|1'}],
        'home_buildings': [{'id': '10000', 'name': zh('工作台'), 'group': '1000', 'group_name': zh('工作台'),
                            'type': 2, 'level': 1, 'production_tabs': ['301'],
                            'pixel_icon': 'UI/Icon/HomeBuilding/wb.png'},
                           {'id': '130011', 'name': zh('林果园'), 'group': '13001', 'group_name': zh('林果园'),
                            'type': 9, 'level': 1, 'production_tabs': []},
                           {'id': '30011', 'name': zh('耕作小屋'), 'group': '3001', 'group_name': zh('耕作小屋'),
                            'type': 3, 'level': 1, 'production_tabs': []},
                           {'id': '20161', 'name': zh('旱田'), 'group': '2016', 'group_name': zh('旱田'),
                            'type': 4, 'level': 1, 'production_tabs': []}],
        'home_gathering_buildings': [{'id': '130011', 'building': 130011, 'building_group': 13001, 'labor_type': 3,
                                      'job': 2001}],
        'home_blocks': [{'id': '101', 'name': zh('1号建筑区'), 'group': 1, 'level': 1, 'sequence': 1, 'block_type': 0,
                         'start': [-64.0, -30.0], 'end': [-24.0, -5.0], 'size': [40, 25], 'unlock': None},
                        {'id': '201', 'name': zh('1级牧场'), 'group': 4, 'level': 1, 'sequence': 1, 'block_type': 2,
                         'start': None, 'end': None, 'size': None, 'unlock': '2004|5'}],
        'home_field_types': [{'id': '1', 'name': zh('旱田'), 'building': 20161}],
        'home_recipes': [{'id': '306001', 'name': zh('尘石砖'), 'output': [ref('common_item', 400101, 1)],
                          'materials': [ref('common_item', 310001, 3)], 'time_seconds': 3, 'tab': '301', 'type': 2,
                          'unlock': '11012#10024#1', 'is_quick_product': True}],
        'home_cooking': [{'id': '1051', 'name': zh('小份波波饼'),
                          'materials': [{'amount': '4', 'options': [{'id': '400101', 'quality': 1}]}],
                          'variants': [{'quality': 1, 'recipe': 'home_recipe:9102001',
                                        'output': [ref('common_item', 400101, 1)], 'time_seconds': 10}]}],
        'home_seeds': [{'id': '1', 'name': zh('金麦'), 'crop_id': '1', 'star': 1, 'seed_item': 'common_item:310001',
                        'harvest': [{'id': '400101', 'min': 4}], 'grow_seconds': 900, 'need_water': 60}],
        'home_foods': [],
        'home_orders': [{'id': '1101042', 'name': zh('浮音风铃委托'), 'level': 3, 'faction': 10,
                         'unlock': '2004#45|2004#999',
                         'needs': [ref('common_item', 400101, 5)], 'reward': [ref('currency', 3, 1)]}],
        # The homestead economy
        'home_production_buildings': [{'id': '10000', 'production_group': 1, 'queues': 4, 'job': 4001,
                                       'labor_types': [2, 10], 'pet_sizes': [1, 2], 'list_type': 2}],
        'home_building_limits': [{'id': '1', 'group': 1000, 'home_level': 1, 'add': 1},
                                 {'id': '2', 'group': 1000, 'home_level': 15, 'add': 1}],
        'home_levels': [{'level': level, 'id': str(level), 'exp': 100, 'worker_max': 4, 'dispatch_worker_max': 0,
                         'pasture_worker_max': 12, 'table_food_max': 900, 'reward': [ref('currency', 3, 1)],
                         'building_caps': {'1000': 1 if level < 15 else 2, '2016': 4 if level < 15 else 6}}
                        for level in (1, 15)],
        'home_labor_types': [{'id': '5', 'name': zh('耕作'), 'effects': ['SeedRecycle', 'SeedHarvest'],
                              'parameter': 0, 'buildings_by_size': {'1': [zh('耕作小屋')]}},
                             {'id': '6', 'name': zh('浇水'), 'effects': ['WaterTimeReduct'], 'parameter': 0,
                              'buildings_by_size': {'1': [zh('耕作小屋')]}}],
        'home_labor_jobs': [{'id': '2001', 'name': zh('林果园'), 'labor_type': 3, 'behaviour': 4,
                             'satiety': {'seconds': 576, 'amount': 1}},
                            {'id': '1001', 'name': zh('播种'), 'labor_type': 5, 'behaviour': 1, 'satiety': None},
                            {'id': '1002', 'name': zh('灌溉'), 'labor_type': 6, 'behaviour': 2, 'satiety': None},
                            {'id': '1003', 'name': zh('收获'), 'labor_type': 5, 'behaviour': 3, 'satiety': None},
                            {'id': '2006', 'name': zh('采集小屋'), 'labor_type': 5, 'behaviour': 4, 'satiety': None}],
        'home_labor_efficiency': [{'id': '100', 'score': 100, 'effects': {
            'TimeReduct': 9000, 'SeedRecycle': 2000, 'SeedHarvest': 2000, 'WaterTimeReduct': 2000,
            'AccessoryTimeReduct': 8000, 'GatherTimeReduct': 3182, 'EggTimeReduct': 7222,
            'PastureTimeReduct': 3182}}],
        'home_talents': [{'id': '10020310', 'name': zh('浇水先锋'), 'group': 100203, 'level': 1, 'labor_type': 6,
                          'job': 1002, 'buffs': [1023], 'buff_params': '300'}],
        'home_sell_prices': [{'id': '1', 'item': 'common_item:400101', 'price': 28}],
        'shops': [{'id': '200001', 'name': zh('栗栗花商店-种子商店'), 'group': 20000}],
        'shop_goods': [{'id': '2010102', 'shop': 200001, 'name': zh('金麦种子*10'), 'deleted': False, 'order': 2,
                        'item': [ref('common_item', 310001, 10)], 'cost': [ref('currency', 3, 10)], 'limit': 25,
                        'refresh_type': 4, 'refresh_param': '040000', 'player_level': 5}],
        'home_technologies': [{'id': '1002401', 'name': zh('精炼工艺'), 'level': 1, 'type': 10024, 'point': 1,
                               'player_level': 35, 'home_level': None, 'new_products': [], 'buffs': [2022],
                               'buff_params': '1000#1'}],
        'home_forging': [{'id': '4', 'name': zh('苍雷之卫'), 'materials': [ref('currency', 3, 400)],
                          'material_choices': {'10113': [ref('common_item', 400101, 24)]}, 'time': 1,
                          'queue_limit': 1, 'satiety_cost': 20, 'condition': '13112#30104#1', 'dungeon': 30104,
                          'difficulty': 4, 'drop': 660004}],
        'home_ranch_drops': [{'id': '10001', 'item': 'common_item:400101', 'min': 3, 'max': 3, 'rate': 10000,
                              'drop_time': 1800, 'species': [500023]}],
    }
    data.update(world_projection(folder))
    data.update(grow_projection())
    data.update(abyss_projection())
    data.update(combat_projection())
    data.update(talent_projection())
    # The elements of the stages' enemies, the boss first
    data['stage_enemies'] = [{'id': '3580', 'elements': [3, 5], 'boss': 310024},
                             {'id': '3591', 'elements': [4], 'boss': None},
                             {'id': '3001', 'elements': [9, 2], 'boss': 400070},
                             {'id': '35750', 'elements': [1], 'boss': 400106}]
    # A door of 弗利斯城邦 that leads to 新芽山谷, a point a quest moves the player to
    data['scene_doors'] = [{'id': '101:600877', 'scene': 101, 'plane': 101000, 'object': 600877,
                            'position': [188.045, 267.164, 622.635], 'region': 101001, 'interact': 8,
                            'action': zh('传送'), 'name': zh('传送点'), 'appear': '2004#25', 'disappear': None,
                            'landing': {'id': 10045, 'scene': 100, 'plane': 100000, 'type': 2,
                                        'position': [-89.28, 238.382, -966.04], 'rotation': [0, 0, 0]}}]
    data['scene_points'] = [{'id': '1013904', 'name': {}, 'scene': 263, 'plane': 263000, 'type': 2,
                             'position': [119.9, 17.86, 86.32], 'rotation': [0.0, 1000.0, 0.0]}]
    # A skill battle icon among the exported textures
    data['map_textures'].append({'asset_path': 'Assets/Arts/UI/Icon/SkillIcon/a_battle.png', 'kind': 'skill_icon',
                                 'status': 'exported', 'file': 'map_textures/csd.webp', 'sha256': 'ef' * 32,
                                 'width': 40, 'height': 40})
    for name, value in data.items():
        with open(os.path.join(folder, f'{name}.json'), 'w', encoding='utf-8') as f:
            json.dump(value, f, ensure_ascii=False)
    # The client table next to the projection
    tables = os.path.join(os.path.dirname(folder), 'CN', 'tables')
    os.makedirs(tables, exist_ok=True)
    with open(os.path.join(tables, 'enemy.json'), 'w', encoding='utf-8') as f:
        json.dump({'rows': [{'id': 400062, 'hpIndex': '4|7'}]}, f)


def grow_projection():
    """Minimal progression datasets: two heroes, a 灵子 with a rank, level curves, an experience item"""
    return {
        'heroes': [{'id': str(i), 'name': zh(n)} for i, n in ((199001, '星临者'), (101010, '涂山小玉'))],
        'hero_levels': [{'level': 1, 'exp': 10, 'condition': '2004|1'},
                        {'level': 2, 'exp': 15, 'condition': '2004|20'}],
        'kibo_levels': [{'level': 1, 'exp': 10, 'condition': '2004|1'},
                        {'level': 2, 'exp': 0, 'condition': '2004|1'}],
        'soulessences': [{'id': '10055', 'name': zh('远古秘钥'), 'rarity': 2, 'profession': 0, 'fodder_exp': 200,
                          'ranks': [
            {'rank': 1, 'level_cap': 30, 'condition': '2004|20', 'cost': [ref('currency', 2, 10000)]}]}],
        'soulessence_levels': [{'rarity': 2, 'level': 1, 'exp': 10, 'exp_all': 0},
                               {'rarity': 2, 'level': 2, 'exp': 15, 'exp_all': 10}],
        'exp_items': [{'item': 'common_item:400101', 'exp': 100, 'target': 'hero_soul', 'quality': 0}],
        'world_difficulties': [{'id': '3', 'name': zh('进阶'), 'note': zh('lv.11-lv.60'), 'task': 991030}],
    }


def abyss_projection():
    """Minimal 日渡尘影 datasets: a fixed mode of two stages, the rotating mode, a rotation of a two-team stage"""
    room = {'dungeon': '34760', 'monster_level': 40, 'time_limit': 300, 'fail_condition': '2901#300||3009#1',
            'need_power': 20, 'elements': [2], 'buff_group': None, 'buff_choices': [], 'enemy_elements': [5, 3],
            'boss': 310086}
    tasks = [{'condition': '3006#99999', 'text': zh('击败所有敌人')},
             {'condition': '60007#0#1', 'text': zh('无人倒地')}]
    stage = {'id': '10001', 'name': zh('塑流圜影Ⅰ'), 'mode': 1, 'index': 1, 'rotation': None, 'teams': 1,
             'rooms': [room], 'stars': 3, 'star_tasks': tasks, 'first_clear_reward': [ref('currency', 3, 40)],
             'unlock': None, 'environment_buff': '1010001'}
    rotating_room = dict(room, time_limit=600, buff_group=101001, buff_choices=['2101001', '2101002'])
    return {
        'abyss_modes': [
            {'id': '1', 'name': zh('塑流圜影'), 'type': 1, 'unlock': None, 'stages': ['10001', '10002'],
             'milestone_group': 10001, 'direct_pass': []},
            {'id': '3', 'name': zh('汐变圜影'), 'type': 2, 'unlock': '13111#10002', 'stages': [],
             'milestone_group': None, 'direct_pass': [{'best': 7, 'skip': 4}, {'best': 6, 'skip': 3}]}],
        'abyss_stages': [
            dict(stage, id='10002', name=zh('塑流圜影Ⅱ'), index=2, unlock='13111#10001',
                 rooms=[dict(room, dungeon='34770', monster_level=45)]),
            stage,
            dict(stage, id='101001', name=zh('汐变圜影Ⅰ'), mode=3, rotation=1, teams=2, environment_buff=None,
                 rooms=[dict(rotating_room, dungeon='35120', monster_level=70, elements=[2, 1]),
                        dict(rotating_room, dungeon='35130', monster_level=72, elements=[8])])],
        'abyss_milestones': [{'id': '10002', 'group': 10001, 'stars': 6, 'reward': [ref('currency', 3, 10)]},
                             {'id': '10001', 'group': 10001, 'stars': 3, 'reward': [ref('currency', 3, 10)]},
                             {'id': '101001', 'group': 101001, 'stars': 3, 'reward': [ref('currency', 3, 10)]}],
        'abyss_rotations': [{'id': '1', 'start': '2026-11-26 04:00:00', 'end': '2026-12-22 04:00:00',
                             'stages': ['101001'], 'milestone_group': 101001, 'environment_buff': '1101001'}],
        'abyss_buffs': [{'id': '2101001', 'name': zh('破限'), 'desc': zh('全队伤害提升'),
                         'desc_choice': zh('全队伤害提升')}],
        'abyss_texts': [{'id': 'notice_ui_abyys_3', 'name': zh('需要通关上一难度才能解锁')},
                        {'id': 'ui_abbys_rewardname', 'name': zh('获得{0}颗星星')}],
    }


def combat_projection():
    """Minimal combat datasets: a kit whose skill has two levels (the second shows the first one's text), a kibo
    special, an element and its mark"""
    level = {'level': 1, 'cool_down': 24000, 'sp_cost': 0, 'value': '100%', 'text_level': 1}
    logic = {'cool_down': 24000, 'cool_down_count': 0, 'cool_down_count_default': 0, 'cool_down_default': 0,
             'cool_down_hint': 0, 'sp_cost': 0, 'input_trigger_type': 0, 'hold_trigger_time': 0, 'priority': 7,
             'logic_type': 0, 'tag': '3'}
    skill = {'id': '10100312', 'name': zh('花照夜'), 'skill_type': 1, 'display_type': 1, 'element': '1',
             'parent': None, 'icon': 'UI/Icon/SkillIcon/a.png', 'battle_icon': 'UI/Icon/SkillIcon/a_battle.png',
             'logic': logic, 'levels': [level, dict(level, level=2, value='110%')],
             'texts': {'1': {'description': zh('【星鸣技】造成{0}攻击力的伤害')}}}
    return {
        'combat_skills': [skill, dict(skill, id='50011502', name=zh('冰灵寒气'), battle_icon='UI/Icon/SkillIcon/p.png',
                                      levels=[dict(level, text_level=None)], texts={})],
        'combat_characters': [{'id': '101003', 'name': zh('寒悠悠'), 'element': 1, 'sub_element': 4, 'position': 4,
                               'position_name': zh('增幅'), 'gender': None, 'rarity': 3, 'battle_info': '10100300',
                               'battle_info_variants': [], 'swap': 'exit', 'limit_evade': '10100348',
                               'slots': [{'slot': 3, 'role': 'skill', 'skill': '10100312'}],
                               'portraits': [{'clothing': '101003', 'texture': 'UI/Icon/HeroM/m.png'}]}],
        'kibo_specials': [{'id': '500115', 'name': zh('冰灵偶'), 'signature': ['50011502'], 'joint': [],
                           'button_icon': 'UI/Icon/SkillIcon/p.png', 'joint_icon': None}],
        'elements': [{'id': '1', 'name': zh('火属性'), 'abbr': zh('火'), 'restraint': {'6': -2500, '5': 2500},
                      'kibo_restraint': {}}],
        'element_marks': [{'id': '3', 'name': zh('火印记'), 'element': 1, 'held': zh('提高攻击力'),
                           'spent': zh('造成火超限伤害'), 'color': 'd25556'}],
    }


def talent_projection():
    """Minimal 星赐临阶 and gear datasets: a rank, a rune, a recipe, a box, a ring of two levels, a quality, a custom
    gear row, the level-up gold constants"""
    rune_item = 'common_item:400101'
    return {
        'talent_ranks': [{'id': '6', 'hero': 199001, 'rank': 6, 'runes': [29, 27, 37, 52, 52],
                          'cost': [ref('currency', 3, 20000), ref('common_item', 400101, 1)], 'level': 70,
                          'condition': '2009|2', 'attributes': '1#8', 'visible': True}],
        'talent_runes': [{'id': '22', 'item': rune_item, 'name': zh('铁鬃统御·烁'), 'quality': 1, 'tier': '烁',
                          'uni': 2000, 'cost': [ref('currency', 3, 20)], 'skill': [2, 1], 'attributes': '229#13',
                          'type': 'SKILLGIFT', 'drop': False}],
        'rune_recipes': [{'id': '400101', 'item': rune_item, 'name': zh('普通金麦'),
                          'materials': [ref('common_item', 310001, 5)], 'condition': '13044#1#1'}],
        'rune_boxes': [{'id': '310001', 'item': 'common_item:310001', 'name': zh('普通金麦种子'),
                        'contents': [ref('common_item', 400101, 1)], 'use_type': 3}],
        'gear': [{'id': '1250211', 'name': zh('卓行先锋之戒'), 'rarity': 2, 'slot': 5, 'set': None, 'position': 0,
                  'element': None, 'levels': [{'level': 0, 'cost': [ref('currency', 3, 500)]},
                                              {'level': 1, 'cost': []}]}],
        'gear_qualities': [{'id': '1', 'name': zh('新手'), 'value': 6000}],
        'gear_customs': [{'id': '50017', 'gear': 1250211}],
        'grow_constants': [{'id': 'HERO_LEVELUP_GOLD', 'value': 2000}, {'id': 'PET_LEVELUP_GOLD', 'value': 0}],
    }


def world_projection(folder):
    """Minimal open-world datasets: one plane with a region, a zone, a place, a teleport and a boss"""
    os.makedirs(os.path.join(folder, 'map_textures'))
    Image.new('RGBA', (40, 40), (90, 180, 250, 255)).save(os.path.join(folder, 'map_textures', 'csd.webp'),
                                                          lossless=True)
    icon = 'UI/Icon/MapNode/tex_icon_mapnode_csd.png'
    square = [[-300, -600], [-100, -600], [-100, -400], [-300, -400]]
    landing = {'id': 10050, 'scene': 100, 'plane': 100000, 'position': [-220.018, 137.31, -611.864]}
    return {
        'map_textures': [{'asset_path': 'Assets/Arts/' + icon, 'kind': 'icon', 'status': 'exported',
                          'file': 'map_textures/csd.webp', 'sha256': 'cd' * 32, 'width': 40, 'height': 40}],
        'world_planes': [{'id': '100000', 'name': zh('新芽山谷'), 'scene': 100, 'scene_name': zh('新芽山谷'),
                          'parent': None, 'texture': 'UI/Texture/MiniMap/tex_miniMap_100000.png',
                          'tiles': {'rows': 8, 'cols': 8, 'cell': 1024}, 'texture_size': [8192, 8192],
                          'map_size': [8192.0, 8192.0], 'map_offset': [11.0, -44.0], 'scene_size': [2100.0, 2100.0],
                          'rotation': 0.0, 'north_angle': 0, 'border': None, 'enter_scale': 0.5},
                         {'id': '6400001', 'name': {}, 'scene': 6400, 'scene_name': {}, 'parent': None,
                          'texture': 'UI/Texture/MiniMap/tex_miniMap_6400001.png', 'tiles': None,
                          'texture_size': None, 'map_size': [2048, 2048], 'map_offset': [0, 0],
                          'scene_size': [100, 100], 'rotation': 0.0, 'north_angle': 0, 'border': None,
                          'enter_scale': 1.0}],
        'world_regions': [
            {'id': '100004', 'name': zh('狼嚎平原'), 'kind': 'region', 'city': False, 'plane': 100000,
             'parent': 100000, 'exp': 1865, 'polygon': square, 'label': None},
            {'id': '100013', 'name': zh('1-2'), 'kind': 'zone', 'city': False, 'plane': 100000, 'parent': 100004,
             'exp': 0, 'polygon': [[-300, -600], [-200, -600], [-200, -500]], 'label': None},
            {'id': '100055', 'name': zh('猎影丘陵'), 'kind': 'place', 'city': False, 'plane': 100000,
             'parent': 100004, 'exp': 0, 'polygon': square, 'label': 10063},
            {'id': '101010', 'name': {}, 'kind': 'other', 'city': False, 'plane': 101000, 'parent': None, 'exp': 0,
             'polygon': square, 'label': None}],
        'world_labels': [{'id': '10063', 'name': zh('猎影丘陵'), 'plane': 100000,
                          'position': [-74.875, 119.172, -510.392], 'place': 100055, 'region': 100004}],
        'world_markers': [
            {'id': '1000001', 'name': zh('狼嚎平原·星脉节点'), 'type': 2, 'plane': 100000, 'region': 100004,
             'position': [-227.322, 137.31, -602.819], 'landing': landing, 'unlock': None, 'icon': icon,
             'fog_mask': 'UI/MapMask/Sdf/tex_map_sdf_001_a1__ig.png', 'fog_mask_unlocked': True, 'object': 200128},
            {'id': '1004003', 'name': zh('新芽山谷'), 'type': 16, 'plane': 100000, 'region': 100004,
             'position': [-126.6, 200, -1036.4], 'landing': None, 'unlock': None, 'icon': None, 'fog_mask': None,
             'object': 200029}],
        'world_marker_types': [{'id': '2', 'name': zh('星脉节点'), 'filter_icon': None, 'filter_show': True,
                                'dynamic': False, 'zoom': [10, 100]}],
        'world_objects': [{'scene': 100, 'plane': 100000,
                           'columns': ['id', 'category', 'spawner', 'x', 'z', 'y', 'area', 'region', 'items', 'pet',
                                       'egg', 'group', 'marker', 'appear', 'reborn'],
                           'rows': [[200128, 'star_node', 26004, -227.322, -602.819, 137.31, 100004, 100004, [], None,
                                     None, None, 1000001, None, None],
                                    [300001, 'enemy_fixed', 99010, -260.04, -560.0, 100.0, 100013, 100004, [], None,
                                     None, 3282, None, None, '6|600']]}],
        'world_bosses': [{'id': '1001002', 'name': zh('铁鬃霸主'), 'kind': 'boss', 'plane': 100000, 'region': 100004,
                          'zone': 100013, 'position': [-154.11, 103.613, -326.54],
                          'landing': {'position': [-161.681, 107.156, -367.974]}, 'enemy_group': 102,
                          'enemies': [400062], 'enemy': 400062, 'pet': 0, 'element': [7, 3], 'appear': '2007#106013',
                          'unlock': None, 'reborn': '6|60', 'icon': None, 'levels': [[1, 30], [2, 48]],
                          'catch_hp': 2100, 'group_type': 0, 'battle_radius': 30,
                          'first_chest': {'id': 101, 'reward_display': [ref('currency', 3, 1)]}}],
        'gather_items': [{'id': '1001', 'name': zh('红果'), 'category': 1, 'category_name': zh('浆果'),
                          'item': 'common_item:400101', 'spawners': [11000], 'placed': {'100': 75}}],
        'collection_buildings': [{'id': '1', 'name': zh('伐木场'), 'collection_type': 1, 'plane': 100000,
                                  'region': 100004, 'position': [-222.25, 138.346, -629.21], 'object': 900377,
                                  'object_found': True, 'levels': [{'id': 1110101}], 'marker': 1002001,
                                  'icon': icon}],
        'kibo_species': [{'id': '500001', 'name': zh('迅狼'), 'element': [2], 'rarity': 3, 'catchable': True,
                          'catch_hp': 10000, 'catch_modulus': 15000, 'icon': '',
                          'habitat': [{'id': 10063, 'found': True, 'plane': 100000, 'position': [-74.875, -510.392],
                                       'place': 100055, 'region': 100004}],
                          'labour': {'types': [{'type': 3, 'name': zh('伐木'), 'score': [20, 35]}], 'size': 1},
                          'wild': {'100': 36}, 'enemies': [300032]}],
        'kibo_eggs': [{'id': '20004001', 'name': zh('苗鸡蛋'), 'rarity': 2, 'element': 4, 'icon': '', 'pet': None,
                       'hatch_seconds': 18000, 'world_item': 551100}],
        'starlink_cards': [{'id': '1', 'item': 'common_item:1000001', 'name': zh('普通的星结卡'), 'quality': 0,
                            'rarity_order': 1, 'catch_value': 20, 'fixed': False,
                            'boss_start_num': [9999], 'boss_up_rate': [10000]},
                           {'id': '10', 'item': None, 'name': {}, 'quality': None, 'rarity_order': 10,
                            'catch_value': 9999, 'fixed': True}],
        'kibo_sources': [{'id': '500001', 'name': zh('迅狼'), 'codex': 1, 'codex_suffix': '', 'rarity': 3,
                          'catchable': True, 'hint': zh('暂未发现该奇波，可前往新芽山谷-狼嚎平原寻找'),
                          'hint_place': {'map': '新芽山谷', 'region': '狼嚎平原', 'map_id': 100000,
                                         'region_id': 100004},
                          'wild': [{'plane': 100000, 'position': [-74.88, -510.39, 119.2]}],
                          'fights': [{'plane': 100000, 'position': [-260.04, -560.0, 100.0], 'kind': 'enemy_fixed',
                                      'group': 3282}],
                          'bosses': [], 'eggs': [{'egg': 20004001, 'shops': [{'good': 30001, 'shop': 130100}],
                                                  'wild': []}],
                          'shops': [], 'habitat': [10063], 'refresh': {'daily': '0#996762|1#1000'}}],
        'world_interactions': [{'id': '31', 'name': zh('激活星脉节点'), 'action': 13, 'ability': 'conversation',
                                'priority': 0, 'range': 2.0, 'icon': 'UI/Icon/Interact/tex_dungeon_btn_dianji.png'},
                               {'id': '11', 'name': {}, 'action': 1, 'ability': '', 'priority': 0, 'range': 2.0,
                                'icon': None}],
        'world_gates': [
            {'id': '200135', 'scene': 101, 'plane': 101000, 'kind': 'air_wall',
             'resource': 'pre_airwall_neutralfield_02.prefab', 'position': [0.01, 0.0, 0.0], 'rotation': [0, 0, 0],
             'scale': 0.0, 'regions': [], 'appear': None, 'disappear': None, 'initially_off': False, 'story': None,
             'lines': [], 'trigger': None, 'trigger_config': None, 'buff': None,
             'shape': {'lines': [[[0, 0], [1000, 0], [1000, 1000], [0, 1000], [0, 0]]], 'boxes': [], 'spheres': []},
             'border_reach': {'101004': 0.073, '101001': 0.88}, 'lines_hold_arrival': [True]},
            {'id': '200943', 'scene': 100, 'plane': 100000, 'kind': 'air_wall',
             'resource': 'pre_airwall_forestfield_01_storm.prefab', 'position': [0.01, 0.0, 0.0],
             'rotation': [0, 0, 0], 'scale': 0.0, 'regions': [100000], 'appear': None,
             'disappear': '12045#106019#4', 'initially_off': False, 'story': 111001,
             'lines': [{'speaker': zh('露米'), 'text': zh('呜哇…那边看起来很不妙，我们还是…不要过去吧…')}],
             'trigger': None, 'trigger_config': None, 'buff': None, 'encloses': [100005],
             'shape': {'lines': [[[0, 0], [10, 0]]], 'boxes': [], 'spheres': []}},
            {'id': '1800010', 'scene': 100, 'plane': 100000, 'kind': 'buff_zone',
             'resource': 'pre_box_buff_trigger.prefab', 'position': [-372.0, -12.0, 394.0], 'rotation': [0, 40, 0],
             'scale': 27.0, 'regions': [100005], 'appear': None, 'disappear': '12045#106020#11',
             'initially_off': False, 'story': None, 'lines': [], 'trigger': 4001, 'trigger_config': None,
             'buff': 4001, 'shape': {'lines': [], 'spheres': [], 'boxes': [
                 {'corners': [[-500, 300], [-300, 200], [-250, 450], [-450, 550]], 'trigger': True}]}}],
        'quest_types': [{'id': '1', 'name': zh('星之旅谣'), 'english': 'MAIN', 'order': 1, 'color': '#EFC600',
                         'icons': {'map_icon': 'UI/Icon/MapNode/tex_icon_mapnode_csd.png', 'icon': None}}],
        'quests': [{'id': '106010', 'name': zh('初见新芽山谷'), 'type': 1, 'tab': 1, 'prev': [106009], 'level': 15,
                    'unlock': '2007#106009|2004#15', 'trigger': None, 'auto_accept': True, 'exp': 1800,
                    'rewards': [ref('currency', 3, 60)], 'steps': [1108, 1109], 'dungeon_part': None},
                   {'id': '500017', 'name': zh('于百约前祈愿'), 'type': 11, 'tab': 0, 'prev': [], 'level': None,
                    'unlock': None, 'trigger': None, 'auto_accept': True, 'exp': None, 'rewards': [], 'steps': [],
                    'dungeon_part': {'dungeon': 10067, 'order': 0, 'parent': 106018, 'parent_node': 5,
                                     'parent_step': 1821}}],
        'quest_steps': [{'id': '1108', 'quest': 106010, 'node': 74, 'desc': zh('离开村子'), 'reward_drop': 16001,
                         'reward': [{'table': 'common_item', 'id': 1000001, 'min': 1, 'max': 1}],
                         'mutex_spawners': [70100]},
                        {'id': '99', 'quest': 100000, 'node': 1, 'desc': zh('别的任务'), 'reward_drop': None,
                         'reward': [], 'mutex_spawners': []}],
        'quest_targets': [{'id': '1108', 'step': 1108, 'desc': zh('调查周围环境'), 'btn': zh('交谈'), 'deliver': {},
                           'counted': 0}],
        'quest_graphs': [{'id': '106010', 'root': 3, 'end': 142, 'order': [3, 74, 142, 35], 'nodes': [
            {'id': 74, 'type': 30, 'type_name': 'step', 'prev': [3], 'next': [142], 'conditions': [
                {'handler': 2519, 'kind': 'TaskAliveNpcInteractive', 'class': 15950, 'step': 1108,
                 'track': {'transfer': 10050, 'scene': 100, 'plane': 100000, 'object': 10601006,
                           'position': [-98.105, 199.191, -854.409],
                           'transfer_point': {'city': 100, 'plane': 100000, 'position': [-220.018, 137.31, -611.864]}},
                 'npc': 10601006, 'npc_data': {'unit': 600025, 'npc': 10601006, 'scene': 100, 'plane': 100000,
                                               'position': [-106.62, 202.15, -847.87]}, 'range': 3, 'story': 0}],
             'before': [{'handler': 2710, 'kind': 'TaskActionOpenPage', 'page': 'pageTaskBase'}],
             'after': [{'handler': 0, 'kind': None, 'story': 101015}]},
            {'id': 35, 'type': 30, 'type_name': 'step', 'prev': [], 'next': [], 'conditions': [
                {'handler': 2519, 'kind': 'TaskAliveNpcInteractive', 'class': 16400, 'step': 10201001, 'scene': 101,
                 'scene_plane': 101000, 'track': {'transfer': 10001, 'scene': 100, 'plane': 100000, 'object': 201035,
                                                  'position': None, 'object_position': [289.65, 204.378, -683.8]}},
                {'handler': 2519, 'kind': 'TaskAliveNpcInteractive', 'class': 16100, 'step': 1621,
                 'track': {'object': 106016030, 'object_position': [601.85, 205.5, -245.67], 'plane': 100000},
                 'path': {'id': 100100, 'ai': 100575, 'points': [[601.85, 205.49, -245.67], [599.2, 207.67, -255.45]]}},
                {'handler': 2519, 'kind': 'TaskAliveNpcInteractive', 'class': 15950, 'step': 1601, 'npc': 106016002,
                 'start': 10, 'end': 14,
                 'track': {'scene': 100, 'plane': 100000, 'object': 106016002, 'position': None},
                 'npc_data': {'unit': 600622, 'npc': 106016002, 'scene': 100, 'plane': 100000,
                              'position': [-405.09, 148.1, 141.81]}}],
             'before': [], 'after': []},
            {'id': 3, 'type': 10, 'type_name': 'start', 'prev': [], 'next': [74], 'conditions': [
                {'handler': 1100, 'kind': 'ClientTriggerTime', 'class': 15600, 'step': 1514, 'start': 6, 'end': 18,
                 'next_day': 1}], 'before': [], 'after': []},
            {'id': 142, 'type': 50, 'type_name': 'end', 'prev': [74], 'next': [], 'conditions': [
                {'handler': 2520, 'kind': 'TaskEnemiesGroupCreateBattle', 'class': 16000, 'step': None,
                 'enemies': [{'spawner': 40005, 'plane': 100000, 'position': [46.43, 124.49, -354.87]}]}],
             'before': [], 'after': []}]}],
    }


def test_generation_idempotent(tmp_path):
    source = tmp_path / 'data'
    make_projection(str(source))
    files = keyword_extract.Generator(keyword_extract.Data(str(source))).generate()
    again = keyword_extract.Generator(keyword_extract.Data(str(source))).generate()
    assert files == again
    root = tmp_path / 'repo'
    assert keyword_extract.write(files, root=str(root))
    assert keyword_extract.write(again, root=str(root)) == []
    assert keyword_extract.write(again, root=str(root), check=True) == []

    dungeon = files['tasks/dungeon/keywords/dungeon.py']
    assert dungeon.startswith('from .classes import DailyDungeon, DailyStage\n')
    assert 'auto-generated' in dungeon and 'client 1.0.1, resources 1.2.2.2.2' in dungeon
    assert 'difficulties=(1, 2)' in dungeon and 'stamina=30' in dungeon
    # Only referenced items are generated, with their icon template
    item = files['tasks/item/keywords/item.py']
    assert 'Item_310001' in item and 'Item_999' not in item
    assert "icon_file='assets/item/icons/abababababababab.webp'" in item
    index = json.loads(files['assets/item/icons/index.json'])
    assert index['icons']['UI/Icon/Item/seed.png']['items'] == ['common_item:310001']
    with Image.open(root / 'assets/item/icons/abababababababab.webp') as image:
        assert image.size == (128, 128)
    # The homestead economy: level-dependent caps, the shop goods, the efficiency table
    level = files['tasks/home/keywords/level.py']
    assert 'caps=((1000, 1), (2016, 4))' in level and 'caps=((1000, 2), (2016, 6))' in level
    assert "refresh=(4, '040000')" in files['tasks/home/keywords/shop.py']
    assert 'time_reduct=9000' in files['tasks/home/keywords/labor.py']
    assert 'limits=((1, 1), (15, 1))' in files['tasks/home/keywords/building.py']
    # Progression: one line for all heroes, capped by the 星识等级 of a level only (no breakthrough), 灵子 ranks
    line = files['tasks/grow/keywords/line.py']
    assert 'LevelStep(level=2, exp=15, player_level=20)' in line
    assert 'ranks=()' in line[line.index('GrowLine_1 ='):line.index('GrowLine_2 =')]
    assert ("RankStep(rank=1, level_cap=30, cost=(('currency', 2, 10000),), world_difficulty=0, player_level=20)"
            in line)
    assert 'GrowLine_12' in line
    assert 'exp=100' in files['tasks/grow/keywords/exp.py'] and 'Item_400101' in item
    assert "note='lv.11-lv.60'" in files['tasks/grow/keywords/difficulty.py']
    soul = files['tasks/grow/keywords/soul.py']
    assert "cn='远古秘钥'" in soul and 'rarity=2' in soul
    # 日渡尘影: teams, rotations and milestone stars of the modes; a room per team, in unlock order
    mode = files['tasks/abyss/keywords/mode.py']
    assert 'milestones=(3, 6)' in mode and 'rotations=(1,)' in mode and 'direct_pass=((7, 4), (6, 3))' in mode
    assert 'teams=2' in mode[mode.index('AbyssMode_3 ='):]
    stage = files['tasks/abyss/keywords/stage.py']
    assert stage.index('AbyssStage_10001 =') < stage.index('AbyssStage_10002 =') < stage.index('AbyssStage_101001 =')
    assert 'dungeon_id=35120' in stage and 'buff_choices=(2101001, 2101002)' in stage and 'max_stars=3' in stage
    assert "AbyssStarTask(condition='60007#0#1', text='无人倒地')" in stage
    assert "first_clear=(('currency', 3, 40),)" in stage
    assert "cn='获得6颗星星'" in files['tasks/abyss/keywords/milestone.py']
    rotation = files['tasks/abyss/keywords/rotation.py']
    assert "start='2026-11-26 04:00:00'" in rotation and "cn='汐变圜影'" in rotation and 'milestones=(3,)' in rotation
    text = files['tasks/abyss/keywords/text.py']
    assert 'AbyssText_notice_ui_abyys_3 = ' in text and "key='notice_ui_abyys_3'" in text
    assert "desc='全队伤害提升'" in files['tasks/abyss/keywords/buff.py']
    # Combat: kit slots, skills with their logic, levels and descriptions, battle icons as templates
    kit = files['tasks/combat/keywords/kit.py']
    assert "KitSlot(slot=3, role='skill', skill=10100312)" in kit and "swap='exit'" in kit
    assert 'limit_evade=10100348' in kit and 'portraits' not in kit
    skill = files['tasks/combat/keywords/skill.py']
    assert 'cool_down=24000' in skill and "icon_file='assets/combat/icons/efefefefefefefef.webp'" in skill
    assert "SkillLevel(level=2, cool_down=24000, sp_cost=0, value='110%', text_level=1)" in skill
    assert "(1, '【星鸣技】造成{0}攻击力的伤害')" in skill
    assert 'CombatSkill_50011502' in files['tasks/combat/keywords/kibo_skill.py']
    assert "button_icon='UI/Icon/SkillIcon/p.png'" in files['tasks/combat/keywords/kibo.py']
    element = files['tasks/combat/keywords/element.py']
    assert 'restraint=((5, 2500), (6, -2500))' in element and "held='提高攻击力'" in element
    combat_index = json.loads(files['assets/combat/icons/index.json'])
    assert combat_index['icons']['UI/Icon/SkillIcon/a_battle.png']['used_by'] == ['CombatSkill_10100312']
    assert 'assets/combat/icons/efefefefefefefef.webp' in files
    # Doors between scenes, named after where they lead; the points quests move the player to
    door = files['tasks/map/keywords/door.py']
    assert 'SceneDoor_1010600877 = ' in door and "cn='新芽山谷'" in door and "action='传送'" in door
    assert 'landing=(-89.28, -966.04)' in door and "appear='2004#25'" in door and 'disappear' not in door
    point = files['tasks/map/keywords/point.py']
    assert 'plane_id=263000' in point and 'position=(119.9, 86.32)' in point and 'yaw=10' in point
    # The elements of the stages' enemies, the boss first
    assert 'enemy_elements=(3, 5)' in files['tasks/dungeon/keywords/dungeon.py']
    assert 'enemy_elements=(4,)' in files['tasks/dungeon/keywords/main_quest.py']
    assert 'enemy_elements=(9, 2)' in files['tasks/crisis/keywords/crisis.py']
    assert 'enemy_elements=(1,)' in files['tasks/weekly/keywords/weekly.py']
    assert 'enemy_elements=(5, 3)' in stage and 'boss=310086' in stage
    # Stage drops per difficulty, the gear a claim gives one of; 星赐临阶, runes, gear and their costs
    dungeon = files['tasks/dungeon/keywords/dungeon.py']
    assert "rewards=(('currency', 3, 1),)" in dungeon and 'gear=(1250211,)' in dungeon
    assert "rewards=(('common_item', 400101, 3),)" in files['tasks/weekly/keywords/weekly.py']
    talent = files['tasks/grow/keywords/talent.py']
    assert 'runes=(29, 27, 37, 52, 52)' in talent and 'level=70' in talent and "cn='星临者'" in talent
    assert "tier='烁'" in talent and 'skill=(2, 1)' in talent and 'drop=False' in talent
    assert "materials=(('common_item', 310001, 5),)" in talent and 'use_type=3' in talent
    gear = files['tasks/grow/keywords/gear.py']
    assert "cn='卓行先锋之戒'" in gear and "levels=((('currency', 3, 500),), ())" in gear and 'value=6000' in gear
    line = files['tasks/grow/keywords/line.py']
    assert 'gold_per_exp=0.2' in line and 'gold_per_exp=0,' in line
    # Generated code is valid python
    for path, content in files.items():
        if path.endswith('.py'):
            compile(content, path, 'exec')
    # Open world: planes without a decoded texture are skipped, gates lead to the plane named after them
    plane = files['tasks/map/keywords/plane.py']
    assert 'MapPlane_100000' in plane and 'MapPlane_6400001' not in plane
    assert 'texture_size=(8192, 8192)' in plane and 'tiles=(8, 8, 1024)' in plane
    teleport = files['tasks/map/keywords/teleport.py']
    assert "kind='star_node'" in teleport and 'landing=(-220.018, -611.864)' in teleport
    assert 'height=137.31' in teleport and 'landing_height=137.31' in teleport
    assert "kind='gate'" in teleport and 'arrival_plane_id=100000' in teleport
    assert "icon_file='assets/map/icons/cdcdcdcdcdcdcdcd.webp'" in teleport
    assert 'MapZone_100013' in files['tasks/map/keywords/region.py']
    assert 'MapRegion_101010' not in files['tasks/map/keywords/region.py']
    objects = json.loads(files['assets/map/100000/objects.json'])
    assert objects['columns'] == ['x', 'z', 'y', 'id', 'spawner', 'region', 'ref']
    assert objects['objects']['enemy_fixed'] == [[-260, -560, 100, 300001, 99010, 100004, 3282]]
    assert objects['objects']['star_node'][0][-1] == 1000001
    assert 'first_chest_reward=((' in files['tasks/world/keywords/boss.py']
    assert 'levels=((1, 30), (2, 48))' in files['tasks/world/keywords/boss.py']
    assert 'catch_hp=2100' in files['tasks/world/keywords/boss.py']
    assert 'hp_bars=(4, 7)' in files['tasks/world/keywords/boss.py']
    assert 'battle_radius=30' in files['tasks/world/keywords/boss.py']
    assert 'fog_hidden=True' in teleport
    # Gather items register their item, so the icon template comes along
    assert 'Item_400101' in files['tasks/item/keywords/item.py']
    species = files['tasks/kibo/keywords/species.py']
    assert 'Habitat(point=10063, plane=100000' in species and 'KiboWork(labour=3, score=(20, 35))' in species
    users = json.loads(files['assets/map/icons/index.json'])['icons']['UI/Icon/MapNode/tex_icon_mapnode_csd.png']
    assert users['used_by'] == ['Teleport_1000001', 'MapMarkerType_2', 'CollectionBuilding_1', 'QuestType_1']
    # 主线委托, in the order of the chapter and the stage
    quest = files['tasks/dungeon/keywords/main_quest.py']
    assert "label='Chp.Ⅰ'" in quest and 'stages=(2, 1)' in quest
    assert quest.index("code='1-1'") < quest.index("code='1-2'") and 'level=15' in quest and 'stamina=30' in quest
    # The homestead's places for kibo: a production building one of its first type, a gathering building one, the
    # farm one per job (耕作 sowing and harvest, 浇水 watering); the plots the fields allow
    assert 'technology=1002401' in files['tasks/home/keywords/product.py']
    assert 'is_quick_product=True' in files['tasks/home/keywords/product.py']
    building = files['tasks/home/keywords/building.py']
    assert "pixel_icon='UI/Icon/HomeBuilding/wb.png'" in building
    assert "pixel_icon_file='assets/home/icons/" in building
    assert 'list_type=2' in building and 'labor_places=((2, 1),)' in building
    assert 'labor_places=((3, 1),)' in building and 'labor_places=((5, 2), (6, 1))' in building
    assert 'plots=4' in level and 'plots=6' in level
    # 星结卡 with an item, the HUD rows with a text
    card = files['tasks/kibo/keywords/card.py']
    assert 'StarlinkCardKind_1' in card and 'power=20' in card and 'boss_start_num=(9999,)' in card
    assert 'StarlinkCardKind_10' not in card
    # Where species come from, the homestead's areas
    source = files['tasks/kibo/keywords/source.py']
    assert 'wild=((100000, -74.9, -510.4),)' in source
    assert "fights=((100000, -260, -560, 'enemy_fixed', 3282),)" in source
    assert 'eggs=(20004001,)' in source and 'egg_shops=((20004001, 30001, 130100),)' in source
    assert 'hint_plane=100000' in source and 'hint_region=100004' in source
    block = files['tasks/home/keywords/block.py']
    assert 'start=(-64.0, -30.0)' in block and 'size=(40, 25)' in block and "unlock='2004|5'" in block
    interaction = files['tasks/map/keywords/interaction.py']
    assert 'WorldInteraction_31' in interaction and 'WorldInteraction_11' not in interaction
    # Quests: the steps and HUD lines of the projected quests only, the graph in play order
    quest = files['tasks/story/keywords/quest.py']
    assert 'prev=(106009,)' in quest and 'level=15' in quest and "condition='2007#106009|2004#15'" in quest
    assert 'steps=(1108, 1109)' in quest and 'exp=1800' in quest
    assert 'dungeon=10067' in quest and 'parent=106018' in quest and 'parent_step=1821' in quest
    step = files['tasks/story/keywords/step.py']
    assert 'QuestStep_1108' in step and 'QuestStep_99' not in step
    assert 'targets=(1108,)' in step and "reward=(('common_item', 1000001, 1, 1),)" in step
    target = files['tasks/story/keywords/target.py']
    assert "button='交谈'" in target and 'quest=106010' in target and 'counted=False' in target
    assert "map_icon_file='assets/map/icons/" in files['tasks/story/keywords/quest_type.py']
    graph = json.loads(files['assets/story/quest/quest_nodes.json'])['quests'][0]
    assert [n['id'] for n in graph['nodes']] == [3, 74, 142, 35]
    goto = graph['nodes'][3]['objectives'][0]
    assert goto['scene'] == 101 and goto['scene_plane'] == 101000 and goto['position'] == [289.65, 204.38, -683.8]
    # a talk window, the tracked NPC's position as the target
    follow = graph['nodes'][3]['objectives'][1]
    assert follow['path'] == 100100 and follow['path_points'] == [[601.85, 205.49, -245.67], [599.2, 207.67, -255.45]]
    timed = graph['nodes'][3]['objectives'][2]
    assert timed['time'] == [10, 14] and timed['position'] == [-405.09, 148.1, 141.81]
    talk = graph['nodes'][1]['objectives'][0]
    assert talk['kind'] == 'TaskAliveNpcInteractive' and talk['unit'] == 600025 and talk['range'] == 3
    assert talk['form'] == 15950 and 'next_day' not in talk
    assert graph['nodes'][0]['objectives'][0] == {'kind': 'ClientTriggerTime', 'form': 15600, 'step': 1514,
                                                  'time': [6, 18], 'next_day': True}
    assert talk['landing'] == [-220.02, 137.31, -611.86] and talk['npc_position'] == [-106.62, 202.15, -847.87]
    assert graph['nodes'][1]['after'] == [{'kind': '', 'story': 101015}]
    assert graph['nodes'][2]['objectives'][0]['enemies'] == [[40005, 100000, [46.43, 124.49, -354.87]]]
    # The rows build the runtime classes
    from tasks.story.keywords.classes import _graph
    built = _graph(graph)
    assert built.node_of_step(1108).objectives[0].npc_position == (-106.62, 202.15, -847.87)
    assert built.node(142).objectives[0].enemies == ((40005, 100000, (46.43, 124.49, -354.87)),)
    assert built.node(35).objectives[1].path_points[0] == (601.85, 205.49, -245.67)
    # World gates: the storm wall with the regions it closes and the step that removes it, the poison box
    gate = files['tasks/map/keywords/gate.py']
    assert 'WorldGate_200943' in gate and 'regions=(100005,)' in gate and "disappear='12045#106019#4'" in gate
    assert "cn='呜哇…那边看起来很不妙，我们还是…不要过去吧…'" in gate
    assert 'footprint=((-500, 300), (-300, 200), (-250, 450), (-450, 550))' in gate and 'buff=4001' in gate
    # the permanent border: its loop, the arrival inside, each region's reachable share
    assert 'keeps_inside=True' in gate and 'region_reach=((101001, 0.88), (101004, 0.073))' in gate
    assert 'loop=((0, 0), (1000, 0), (1000, 1000), (0, 1000), (0, 0))' in gate


def test_stale_icon_removed(tmp_path):
    root = tmp_path / 'repo'
    stale = root / 'assets/item/icons/0000000000000000.webp'
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b'x')
    assert keyword_extract.write({}, root=str(root), check=True) == ['assets/item/icons/0000000000000000.webp']
    assert stale.exists()
    keyword_extract.write({}, root=str(root))
    assert not stale.exists()


def test_committed_keywords_load():
    dungeon = importlib.import_module('tasks.dungeon.keywords')
    item = importlib.import_module('tasks.item.keywords')
    silver = dungeon.DailyDungeon.find('银光闪闪')
    assert silver.stage(2).stamina == 30
    assert silver.tab_keyword.cn == '基础材料'
    for _, ident, _ in silver.reward_preview:
        assert item.Currency.instances.get(ident) or item.Item.instances.get(ident)
    crisis = importlib.import_module('tasks.crisis.keywords')
    herbs = crisis.CrisisStage.find('管管奇波，救救草药')
    assert item.resolve_item(herbs.cost[0]).cn == '晶钥石'
    home = importlib.import_module('tasks.home.keywords')
    seed = home.HomeSeed.find('普通金麦种子')
    assert seed.grow_seconds == 900 and seed.harvest == (400101, 4)
    icon = item.Item.find(seed.seed_item).icon_file
    assert icon and os.path.exists(os.path.join(keyword_extract.ROOT, icon))

    kibo = importlib.import_module('tasks.kibo.keywords')
    grow = importlib.import_module('tasks.grow.keywords')
    butterfly = kibo.KiboSpecies.instances[500185]
    assert butterfly.pet_group == 168
    assert butterfly.evo_from == 500045
    assert butterfly.starsoul_id == 2100 and butterfly.starsoul_item == 2200008
    assert len(kibo.KiboStarSoul.instances[2100].nodes) == 21
    assert kibo.KiboDna.instances[533821].cn == '全能'
    assert kibo.KiboTrainCost.instances[6].recommend_cost == (('common_item', 1760000, 640),)
    assert len(kibo.KiboPotential.instances) == 6
    assert grow.GrowConstant.get('KIBO_DNA_MUTATION_TIMES_LIMIT') == 100
    assert item.Item.instances[499002].cn == '蝶变映镜'
    assert item.Item.instances[2200008].cn == '小浮蝶的回响'


def test_kibo_planner_optional_datasets_extraction(tmp_path):
    projection = tmp_path / 'proj'
    make_projection(str(projection))
    # Add mock kibo planner datasets on top of base projection
    with open(projection / 'items.json', encoding='utf-8') as f:
        items = json.load(f)
    items.extend([
        {'key': 'common_item:499002', 'id': '499002', 'table': 'common_item', 'name': zh('蝶变映镜'),
         'quality': 4, 'type': 1, 'icon': ''},
        {'key': 'common_item:2200008', 'id': '2200008', 'table': 'common_item', 'name': zh('小浮蝶的回响'),
         'quality': 3, 'type': 1, 'icon': ''},
        {'key': 'common_item:1720001', 'id': '1720001', 'table': 'common_item', 'name': zh('初级源脉果'),
         'quality': 1, 'type': 1, 'icon': ''},
        {'key': 'common_item:1760000', 'id': '1760000', 'table': 'common_item', 'name': zh('潜能训练补给'),
         'quality': 2, 'type': 1, 'icon': ''},
        {'key': 'common_item:1700001', 'id': '1700001', 'table': 'common_item', 'name': zh('力量潜能果'),
         'quality': 2, 'type': 1, 'icon': ''},
        {'key': 'common_item:1750001', 'id': '1750001', 'table': 'common_item', 'name': zh('机敏果'),
         'quality': 2, 'type': 1, 'icon': ''},
    ])
    (projection / 'items.json').write_text(json.dumps(items, ensure_ascii=False), encoding='utf-8')
    with open(projection / 'kibo_species.json', encoding='utf-8') as f:
        sp = json.load(f)
    sp[0].update({
        'pet_group': 168, 'pet_group_name': zh('森彩灵蝶系'), 'evo_from': 500045,
        'evo_items': [ref('common_item', 499002, 1)],
        'starsoul_id': 2100, 'starsoul_item': 2200008, 'innate_dna': [536026], 'special_dna': [533821],
        'attr_recommend': [1, 229], 'dna_recommend': [533821], 'is_mutation': True,
    })
    (projection / 'kibo_species.json').write_text(json.dumps(sp, ensure_ascii=False), encoding='utf-8')
    (projection / 'kibo_starsoul.json').write_text(json.dumps([{
        'id': '210101', 'starsoul_id': 2100, 'group': 1, 'node': 1, 'type': 1, 'unlock_level': 0,
        'echo_count': 1, 'cost': [ref('common_item', 1720001, 10)], 'return_echo': 0, 'return_items': [],
    }], ensure_ascii=False), encoding='utf-8')
    (projection / 'kibo_dna.json').write_text(json.dumps([{
        'id': '533821', 'name': zh('全能'), 'rarity': 6, 'grade_score': 639, 'type': 1, 'talent_type': 2,
        'evo_dna': None, 'element': None, 'fruit_item': 'common_item:1750001', 'is_rarity': False,
    }], ensure_ascii=False), encoding='utf-8')
    (projection / 'kibo_train_cost.json').write_text(json.dumps([{
        'id': '6', 'rarity': 6, 'recommend_cost': [ref('common_item', 1760000, 640)],
        'not_recommend_cost': [ref('common_item', 1760000, 320)], 'levels': [{'level': 1, 'weights': [0, 50]}],
    }], ensure_ascii=False), encoding='utf-8')
    (projection / 'kibo_potentials.json').write_text(json.dumps([{
        'id': '1', 'name': zh('攻击'), 'attribute': 1, 'order': 2, 'fruit_item': 'common_item:1700001',
        'fruit_exp': 100, 'levels': [{'level': 1, 'next_exp': 100, 'min': 80, 'max': 80, 'next_value': 90}],
    }], ensure_ascii=False), encoding='utf-8')

    files = keyword_extract.Generator(keyword_extract.Data(str(projection))).generate()
    assert 'KiboStarSoul_2100' in files['tasks/kibo/keywords/starsoul.py']
    assert 'KiboDna_533821' in files['tasks/kibo/keywords/dna.py']
    assert 'KiboTrainCost_6' in files['tasks/kibo/keywords/train.py']
    assert 'KiboPotential_1' in files['tasks/kibo/keywords/potential.py']
    assert 'GrowConstant_KIBO_DNA_MUTATION_TIMES_LIMIT' not in files['tasks/grow/keywords/constant.py']
    assert 'GrowConstant_HERO_LEVELUP_GOLD' in files['tasks/grow/keywords/constant.py']
    assert 'Item_499002' in files['tasks/item/keywords/item.py']
    assert 'Item_2200008' in files['tasks/item/keywords/item.py']
