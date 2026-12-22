import json

import pytest

from module.config.config import Config
from module.config.presets import (
    CASUAL_TASKS,
    FULL_AUTO_TASKS,
    PRESETS,
    SHINY_HUNTER_TASKS,
    apply_preset,
    list_presets,
    preset_changes,
    validate_preset_change,
)


def _has_chinese(text: str) -> bool:
    return any('\u4e00' <= ch <= '\u9fff' for ch in text)


class TestPresetDefinitions:
    def test_three_presets_defined_with_chinese_metadata(self):
        assert set(PRESETS.keys()) == {'casual', 'full_auto', 'shiny_hunter'}
        assert PRESETS['casual'].name == '佛系清日常'
        assert PRESETS['full_auto'].name == '全自动长草'
        assert PRESETS['shiny_hunter'].name == '通宵刷闪与刷奇波'
        for item in list_presets():
            assert _has_chinese(item['name'])
            assert _has_chinese(item['description'])

    def test_all_preset_tasks_exist_in_task_index(self):
        with open('module/config/_index/task.index.json', encoding='utf-8') as f:
            task_index = json.load(f)

        for name in PRESETS:
            changes = preset_changes(name)
            for task, group, _arg in changes:
                assert task in task_index, f'{task} missing from task.index.json'
                assert group in task_index[task]['group'], f'{task}.{group} missing from task.index.json'

    def test_exact_task_memberships(self):
        assert set(CASUAL_TASKS) == {
            'DataUpdate', 'Freebies', 'DailyQuest', 'BattlePass', 'Shop',
            'Home', 'HomeCook', 'HomeMill', 'HomeHatch', 'HomeProduce', 'Dungeon', 'Weekly', 'Crisis',
            'Planner', 'KiboPlanner', 'BagBox', 'Affinity', 'KiboCodex', 'KiboDuel', 'KiboCatch', 'KiboRare',
            'Chest', 'MainQuestClear', 'Oculus', 'Training',
        }
        assert set(FULL_AUTO_TASKS) == set(CASUAL_TASKS) | {'Explore', 'WorldExplore', 'Gather'}
        assert set(SHINY_HUNTER_TASKS) == set(FULL_AUTO_TASKS) | {'Stroll'}


class TestApplyPreset:
    def test_dry_run_computes_diff_without_mutating_config(self):
        cfg = Config('template', task='Dungeon')
        assert cfg.cross_get('Chest', 'Scheduler', 'Enable') is False

        diff = apply_preset(cfg, 'casual', dry_run=True)
        assert diff['Chest.Scheduler.Enable'] == {'old': False, 'new': True}
        assert diff['Chest.Chest.DailyOnly'] == {'old': False, 'new': True}
        # Config must be untouched after dry_run
        assert cfg.cross_get('Chest', 'Scheduler', 'Enable') is False
        assert cfg.cross_get('Chest', 'Chest', 'DailyOnly') is False

    def test_fresh_config_defaults_agree_with_casual(self):
        # Every task on in a fresh config is in the casual preset: applying it never turns a default off, and a
        # fresh config already runs the daily combat chain (Dungeon / Weekly / Crisis)
        from module.config.presets import FORBIDDEN_TASKS
        with open('module/config/_index/task.index.json', encoding='utf-8') as f:
            task_index = json.load(f)
        cfg = Config('template', task='Dungeon')
        for task in ('Dungeon', 'Weekly', 'Crisis', 'HomeProduce', 'SpecialExchange'):
            assert cfg.cross_get(task, 'Scheduler', 'Enable') is True, task
        enabled = {
            task for task, ref in task_index.items()
            if 'Scheduler' in ref['group'] and cfg.cross_get(task, 'Scheduler', 'Enable') is True
        }
        assert enabled - FORBIDDEN_TASKS <= set(CASUAL_TASKS)
        assert apply_preset(cfg, 'casual', dry_run=True) == {
            'Chest.Scheduler.Enable': {'old': False, 'new': True},
            'Chest.Chest.DailyOnly': {'old': False, 'new': True},
        }

    def test_apply_casual_is_idempotent(self):
        cfg = Config('template', task='Dungeon')
        diff1 = apply_preset(cfg, 'casual', dry_run=False)
        assert diff1
        for task in CASUAL_TASKS:
            assert cfg.cross_get(task, 'Scheduler', 'Enable') is True
        for task in ('Explore', 'WorldExplore', 'Gather', 'Stroll', 'WorldFight'):
            assert cfg.cross_get(task, 'Scheduler', 'Enable') is False
        assert cfg.cross_get('Chest', 'Chest', 'DailyOnly') is True

        # Re-applying returns empty diff
        diff2 = apply_preset(cfg, 'casual', dry_run=False)
        assert diff2 == {}

    def test_apply_full_auto_enables_extra_farming_tasks(self):
        cfg = Config('template', task='Dungeon')
        diff = apply_preset(cfg, 'full_auto')
        for task in FULL_AUTO_TASKS:
            assert cfg.cross_get(task, 'Scheduler', 'Enable') is True
        for task in ('Stroll', 'WorldFight'):
            assert cfg.cross_get(task, 'Scheduler', 'Enable') is False
        assert 'Explore.Scheduler.Enable' in diff
        assert 'Gather.Scheduler.Enable' in diff
        assert cfg.cross_get('Chest', 'Chest', 'DailyOnly') is False

    def test_no_preset_touches_the_special_kibo_setting_or_starts_world_fight(self):
        for name, spec in PRESETS.items():
            assert not [o for o in spec.options if o[0] in ('SpecialKibo', 'WorldFight')], name
            assert 'WorldFight' not in spec.enable_tasks, name
        cfg = Config('template', task='Dungeon')
        cfg.cross_set('WorldFight', 'Scheduler', 'Enable', True)
        assert 'WorldFight.Scheduler.Enable' not in apply_preset(cfg, 'shiny_hunter')

    def test_apply_shiny_hunter_enforces_strict_shiny_protection(self):
        cfg = Config('template', task='Dungeon')
        # Simulate user previously relaxing shiny action
        cfg.cross_set('KiboCatch', 'KiboCatch', 'ShinyBossAction', 'starlink_only')

        diff = apply_preset(cfg, 'shiny_hunter')
        for task in SHINY_HUNTER_TASKS:
            assert cfg.cross_get(task, 'Scheduler', 'Enable') is True
        assert cfg.cross_get('KiboCatch', 'KiboCatch', 'ShinyBossAction') == 'abort'
        assert diff['KiboCatch.KiboCatch.ShinyBossAction'] == {'old': 'starlink_only', 'new': 'abort'}

    def test_shiny_hunter_farms_the_chosen_species(self):
        cfg = Config('template', task='Dungeon')
        diff = apply_preset(cfg, 'shiny_hunter')
        catch = {arg: cfg.cross_get('KiboCatch', 'KiboCatch', arg)
                 for arg in ('Mode', 'FarmAction', 'TimeLimit', 'FarmCount', 'FarmSpecies')}
        # catch, never hunt: hunt attacks what it reads as plain
        assert catch == {'Mode': 'farm', 'FarmAction': 'catch', 'TimeLimit': 60, 'FarmCount': 200,
                         'FarmSpecies': 'KiboSpecies_500185'}
        assert 'KiboCatch.KiboCatch.FarmSpecies' not in diff

        assert apply_preset(cfg, 'shiny_hunter', species='KiboSpecies_500537') == {
            'KiboCatch.KiboCatch.FarmSpecies': {'old': 'KiboSpecies_500185', 'new': 'KiboSpecies_500537'},
        }
        # Back to the codex gaps, the species is left for the next night and is no matter of the other presets
        diff = apply_preset(cfg, 'casual', species='KiboSpecies_500042')
        assert diff['KiboCatch.KiboCatch.Mode'] == {'old': 'farm', 'new': 'codex'}
        assert cfg.cross_get('KiboCatch', 'KiboCatch', 'TimeLimit') == 20
        assert cfg.cross_get('KiboCatch', 'KiboCatch', 'FarmSpecies') == 'KiboSpecies_500537'

    def test_switching_from_shiny_hunter_to_casual_disables_heavy_tasks(self):
        cfg = Config('template', task='Dungeon')
        apply_preset(cfg, 'shiny_hunter')
        cfg.cross_set('WorldFight', 'Scheduler', 'Enable', True)
        diff = apply_preset(cfg, 'casual')
        for task in ('Explore', 'WorldExplore', 'Gather', 'Stroll', 'WorldFight'):
            assert cfg.cross_get(task, 'Scheduler', 'Enable') is False
            assert diff[f'{task}.Scheduler.Enable'] == {'old': True, 'new': False}
        assert cfg.cross_get('Chest', 'Scheduler', 'Enable') is True
        assert diff['Chest.Chest.DailyOnly'] == {'old': False, 'new': True}

    def test_never_touches_sensitive_or_spending_fields(self):
        cfg = Config('template', task='Dungeon')
        cfg.cross_set('Device', 'Emulator', 'Serial', '127.0.0.1:5555')
        cfg.cross_set('Device', 'Error', 'OnePushConfig', 'provider: telegram\ntoken: secret-xyz')
        cfg.cross_set('Alas', 'Game', 'PackageName', 'com.manjuu.promilia')
        cfg.cross_set('BattlePass', 'BattlePass', 'SoulChoice', False)
        cfg.cross_set('Shop', 'ShopShiny', 'WeeklySpend', 12345)
        cfg.cross_set('SpecialExchange', 'Scheduler', 'Enable', False)

        for preset_name in PRESETS:
            diff = apply_preset(cfg, preset_name)
            for key in diff:
                assert not key.startswith('Device.')
                assert not key.startswith('Alas.')
                assert not key.startswith('SpecialExchange.')
                assert 'OnePush' not in key
                assert 'Serial' not in key
                assert 'SoulChoice' not in key
                assert 'ShopShiny' not in key

        assert cfg.cross_get('Device', 'Emulator', 'Serial') == '127.0.0.1:5555'
        assert cfg.cross_get('Device', 'Error', 'OnePushConfig') == 'provider: telegram\ntoken: secret-xyz'
        assert cfg.cross_get('Alas', 'Game', 'PackageName') == 'com.manjuu.promilia'
        assert cfg.cross_get('BattlePass', 'BattlePass', 'SoulChoice') is False
        assert cfg.cross_get('Shop', 'ShopShiny', 'WeeklySpend') == 12345
        assert cfg.cross_get('SpecialExchange', 'Scheduler', 'Enable') is False

    def test_unknown_preset_raises(self):
        cfg = Config('template', task='Dungeon')
        with pytest.raises(ValueError, match='Unknown preset'):
            apply_preset(cfg, 'nonexistent')

    @pytest.mark.parametrize('task,group,arg,value', [
        ('Device', 'Emulator', 'Serial', '127.0.0.1:5555'),
        ('Device', 'Error', 'OnePushConfig', 'x'),
        ('Alas', 'Game', 'PackageName', 'com.manjuu.promilia'),
        ('SpecialExchange', 'Scheduler', 'Enable', True),
        ('Shop', 'ShopShiny', 'WeeklySpend', 999999),
        ('BattlePass', 'BattlePass', 'SoulChoice', True),
        ('Dungeon', 'Dungeon', 'ApiToken', 'secret'),
        ('Dungeon', 'Scheduler', 'Enable', 'yes'),
    ])
    def test_validate_preset_change_blocks_forbidden_targets(self, task, group, arg, value):
        with pytest.raises(ValueError):
            validate_preset_change(task, group, arg, value)
