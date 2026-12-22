"""Unit tests for the PresetApply Alasio tool, generated tool config, and `apc.py --preset` CLI."""
from __future__ import annotations

import json
import uuid

import pytest
from alasio.ext import env
from alasio.ext.path import PathStr
from alasio.logger import logger

import apc
from module.base.base import ModuleBase
from module.config.config import Config
from module.config.presets import (
    CASUAL_TASKS,
    FORBIDDEN_GROUPS,
    FORBIDDEN_TASKS,
    FULL_AUTO_TASKS,
    PRESETS,
    SHINY_HUNTER_TASKS,
    validate_preset_change,
)
from module.config.texts import task_name
from module.config.tool import tool_model
from module.main import Scheduler
from tasks.tool.preset import PresetApply, apply_and_log_preset


@pytest.fixture
def isolated_config(tmp_path, monkeypatch):
    """Create an isolated SQLite-backed APC config inside tmp_path without touching ./config."""
    monkeypatch.setattr(env, 'PROJECT_ROOT', PathStr.new(str(tmp_path)))
    name = f'test_preset_{uuid.uuid4().hex[:8]}'
    yield name
    Config._redirected.discard(name)


class TestPresetApplyTool:
    def test_inherits_module_base_without_device_init(self):
        cfg = Config('template', task='PresetApply')
        tool = PresetApply(config=cfg)
        assert isinstance(tool, ModuleBase)
        assert tool.device is None

    def test_dry_run_logs_chinese_preview_without_mutating_config(self):
        cfg = Config('template', task='PresetApply')
        cfg.PresetApply.Profile = 'casual'
        cfg.PresetApply.DryRun = True
        assert cfg.cross_get('Chest', 'Scheduler', 'Enable') is False

        with logger.mock_capture_writer() as capture:
            diff = PresetApply(config=cfg).run()

        output = capture.concat()
        assert diff['Chest.Scheduler.Enable'] == {'old': False, 'new': True}
        # Config must remain completely untouched in DryRun mode
        assert cfg.cross_get('Chest', 'Scheduler', 'Enable') is False
        assert cfg.cross_get('Chest', 'Chest', 'DailyOnly') is False
        # Tool card log must show Chinese summary, preview notice, diff keys, the Grow hint and safety reminder
        assert '佛系清日常' in output
        assert '野外宝箱：关闭 -> 开启' in output
        assert '刷种目标' not in output
        assert '仅预览' in output
        assert 'Chest.Scheduler.Enable' in output
        assert '养成默认关闭' in output
        assert '未改动设备连接' in output

    def test_live_apply_profiles_and_idempotent_rerun(self):
        cfg = Config('template', task='PresetApply')
        cfg.PresetApply.Profile = 'casual'
        cfg.PresetApply.DryRun = False

        with logger.mock_capture_writer() as capture:
            diff_casual = PresetApply(config=cfg).run()
        output = capture.concat()
        assert diff_casual
        assert '已正式生效' in output
        for task in CASUAL_TASKS:
            assert cfg.cross_get(task, 'Scheduler', 'Enable') is True
        for task in ('Explore', 'WorldExplore', 'Gather', 'Stroll', 'WorldFight'):
            assert cfg.cross_get(task, 'Scheduler', 'Enable') is False

        # Re-running the same profile produces 0 changes and logs an up-to-date message
        with logger.mock_capture_writer() as capture:
            diff_repeat = PresetApply(config=cfg).run()
        assert diff_repeat == {}
        assert '无需修改任何选项' in capture.concat()

        # Upgrade to full_auto
        cfg.PresetApply.Profile = 'full_auto'
        diff_full = PresetApply(config=cfg).run()
        assert set(diff_full.keys()) == {
            'Explore.Scheduler.Enable',
            'WorldExplore.Scheduler.Enable',
            'Gather.Scheduler.Enable',
            'Chest.Chest.DailyOnly',
        }
        for task in FULL_AUTO_TASKS:
            assert cfg.cross_get(task, 'Scheduler', 'Enable') is True
        for task in ('Stroll', 'WorldFight'):
            assert cfg.cross_get(task, 'Scheduler', 'Enable') is False

        # Upgrade to shiny_hunter with relaxed shiny actions -> forces strict abort
        cfg.cross_set('KiboCatch', 'KiboCatch', 'ShinyBossAction', 'starlink_only')
        cfg.cross_set('WorldFight', 'WorldFight', 'ShinyBossAction', 'starlink_only')
        cfg.PresetApply.Profile = 'shiny_hunter'
        with logger.mock_capture_writer() as capture:
            diff_shiny = PresetApply(config=cfg).run()
        shiny_output = capture.concat()
        for task in SHINY_HUNTER_TASKS:
            assert cfg.cross_get(task, 'Scheduler', 'Enable') is True
        assert cfg.cross_get('KiboCatch', 'KiboCatch', 'ShinyBossAction') == 'abort'
        assert cfg.cross_get('WorldFight', 'WorldFight', 'ShinyBossAction') == 'abort'
        assert diff_shiny['KiboCatch.KiboCatch.ShinyBossAction'] == {'old': 'starlink_only', 'new': 'abort'}
        assert diff_shiny['WorldFight.WorldFight.ShinyBossAction'] == {'old': 'starlink_only', 'new': 'abort'}
        assert '安全与参数选项' in shiny_output
        # Settings as the GUI names them, what is farmed and what it needs
        assert '星结奇波 · 运行模式：图鉴补漏' in shiny_output
        assert '刷种目标：森彩灵蝶' in shiny_output
        assert '星结卡' in shiny_output

        # Downgrade back to casual -> logs disabled tasks cleanly
        cfg.PresetApply.Profile = 'casual'
        with logger.mock_capture_writer() as capture:
            diff_down = PresetApply(config=cfg).run()
        down_output = capture.concat()
        assert '关闭任务' in down_output
        for task in ('Explore', 'WorldExplore', 'Gather', 'Stroll', 'WorldFight'):
            assert diff_down[f'{task}.Scheduler.Enable'] == {'old': True, 'new': False}
            assert cfg.cross_get(task, 'Scheduler', 'Enable') is False

    def test_never_touches_credentials_or_spending_options(self):
        cfg = Config('template', task='PresetApply')
        cfg.cross_set('Device', 'Emulator', 'Serial', '127.0.0.1:16384')
        cfg.cross_set('Device', 'Error', 'OnePushConfig', 'provider: telegram\ntoken: secret-token')
        cfg.cross_set('Alas', 'Game', 'PackageName', 'com.manjuu.promilia')
        cfg.cross_set('BattlePass', 'BattlePass', 'SoulChoice', False)
        cfg.cross_set('Shop', 'ShopShiny', 'WeeklySpend', 54321)
        cfg.cross_set('SpecialExchange', 'Scheduler', 'Enable', False)

        for profile in PRESETS:
            cfg.PresetApply.Profile = profile
            cfg.PresetApply.DryRun = False
            diff = PresetApply(config=cfg).run()
            for key in diff:
                assert not key.startswith('Device.')
                assert not key.startswith('Alas.')
                assert not key.startswith('Dashboard.')
                assert not key.startswith('SpecialExchange.')
                assert not key.startswith('PresetApply.')
                assert 'OnePush' not in key
                assert 'SoulChoice' not in key

        assert cfg.cross_get('Device', 'Emulator', 'Serial') == '127.0.0.1:16384'
        assert cfg.cross_get('Device', 'Error', 'OnePushConfig') == 'provider: telegram\ntoken: secret-token'
        assert cfg.cross_get('Alas', 'Game', 'PackageName') == 'com.manjuu.promilia'
        assert cfg.cross_get('BattlePass', 'BattlePass', 'SoulChoice') is False
        assert cfg.cross_get('Shop', 'ShopShiny', 'WeeklySpend') == 54321
        assert cfg.cross_get('SpecialExchange', 'Scheduler', 'Enable') is False

    def test_invalid_profile_raises(self):
        cfg = Config('template', task='PresetApply')
        cfg.PresetApply.Profile = 'nonexistent'
        with pytest.raises(ValueError, match='Unknown preset'):
            PresetApply(config=cfg).run()

    def test_scheduler_run_task_persists_without_device(self, isolated_config, monkeypatch):
        def _forbid_device(self):
            raise AssertionError('PresetApply must never instantiate a live device')

        monkeypatch.setattr(Scheduler, 'create_device', _forbid_device)

        # Dry run via Scheduler.run_task leaves SQLite config unmodified
        setup_cfg = Config(isolated_config, task='PresetApply')
        setup_cfg.PresetApply.Profile = 'full_auto'
        setup_cfg.PresetApply.DryRun = True

        sched_dry = Scheduler(isolated_config)
        assert sched_dry.run_task('PresetApply') is True
        assert 'device' not in sched_dry.__dict__
        assert Config(isolated_config, task='Explore').Scheduler.Enable is False

        # Live apply via Scheduler.run_task persists changes to SQLite DB
        setup_cfg2 = Config(isolated_config, task='PresetApply')
        setup_cfg2.PresetApply.Profile = 'full_auto'
        setup_cfg2.PresetApply.DryRun = False

        sched_live = Scheduler(isolated_config)
        assert sched_live.run_task('PresetApply') is True
        assert 'device' not in sched_live.__dict__

        reloaded = Config(isolated_config)
        for task in FULL_AUTO_TASKS:
            assert reloaded.cross_get(task, 'Scheduler', 'Enable') is True
        for task in ('Stroll', 'WorldFight'):
            assert reloaded.cross_get(task, 'Scheduler', 'Enable') is False


    @pytest.mark.parametrize('profile', ['casual', 'full_auto'])
    @pytest.mark.parametrize('dry_run', [True, False])
    def test_overwritten_farm_settings_are_named(self, profile, dry_run):
        # A player's own farm goes back to the codex gaps: the summary says so, the preview before it happens
        cfg = Config('template', task='PresetApply')
        cfg.cross_set('KiboCatch', 'KiboCatch', 'Mode', 'farm')
        cfg.cross_set('KiboCatch', 'KiboCatch', 'TimeLimit', 90)
        with logger.mock_capture_writer() as capture:
            apply_and_log_preset(cfg, profile, dry_run=dry_run)
        output = capture.concat()
        assert '星结奇波 · 运行模式：定点刷种（连续刷指定奇波 / 首领） -> 图鉴补漏' in output
        assert '星结奇波 · 每次运行时长（分钟）：90 -> 20' in output
        assert cfg.cross_get('KiboCatch', 'KiboCatch', 'Mode') == ('farm' if dry_run else 'codex')

    def test_every_preset_task_has_a_chinese_name(self):
        for task in SHINY_HUNTER_TASKS:
            assert task_name(task) != task


class TestPresetConfigGeneration:
    def test_tool_config_and_model_integrity(self):
        with open('module/config/tool/tool_config.json', encoding='utf-8') as f:
            tool_cfg = json.load(f)

        card = tool_cfg['card-PresetApply-PresetApply']
        assert card['_info'] == {
            'group': 'PresetApply',
            'arg': '_info',
            'card': 'card-PresetApply-PresetApply',
            'tool': 'PresetApply',
        }
        group = card['PresetApply']
        assert group['Profile']['dt'] == 'select'
        assert group['Profile']['value'] == 'casual'
        assert group['Profile']['option'] == ['casual', 'full_auto', 'shiny_hunter']
        assert set(group['Profile']['option']) == set(PRESETS.keys())
        with open('module/config/kibo/kibo_config.json', encoding='utf-8') as f:
            farm = json.load(f)['card-KiboCatch-KiboCatch']['KiboCatch']['FarmSpecies']
        assert group['FarmSpecies']['value'] == 'keep'
        assert group['FarmSpecies']['option'] == ['keep'] + farm['option']
        assert group['DryRun']['dt'] == 'checkbox'
        assert group['DryRun']['value'] is False
        # Pure tool card without Scheduler switch
        assert 'Scheduler' not in card

        model = tool_model.PresetApply()
        assert model.Profile == 'casual'
        assert model.FarmSpecies == 'keep'
        assert model.DryRun is False

    def test_tool_i18n_bilingual_labels(self):
        with open('module/config/tool/tool_i18n.json', encoding='utf-8') as f:
            i18n = json.load(f)

        entry = i18n['PresetApply']
        for lang in ('zh-CN', 'en-US'):
            assert entry['_info'][lang]['name']
            assert entry['_info'][lang]['help']
            assert entry['Profile'][lang]['name']
            assert entry['Profile'][lang]['help']
            assert set(entry['Profile'][lang]['option_i18n'].keys()) == set(PRESETS.keys())
            assert entry['DryRun'][lang]['name']
            assert entry['DryRun'][lang]['help']

        zh_opts = entry['Profile']['zh-CN']['option_i18n']
        assert zh_opts == {
            'casual': '佛系清日常',
            'full_auto': '全自动长草',
            'shiny_hunter': '通宵刷闪与刷奇波',
        }

    def test_index_files_and_safety_guards(self):
        with open('module/config/_index/task.index.json', encoding='utf-8') as f:
            task_index = json.load(f)
        assert 'PresetApply' in task_index
        assert set(task_index['PresetApply']['group'].keys()) == {'PresetApply'}
        assert 'Scheduler' not in task_index['PresetApply']['group']

        with open('module/config/_index/nav.index.json', encoding='utf-8') as f:
            nav_index = json.load(f)
        nav_card = nav_index['tool']['card-PresetApply-PresetApply']
        assert nav_card['i18n']['zh-CN'] == '一键方案配置'
        assert nav_card['i18n']['en-US'] == 'One-Click Presets'
        assert not nav_card.get('scheduler', False)

        with open('module/config/_index/queue.index.json', encoding='utf-8') as f:
            queue_index = json.load(f)
        assert queue_index['PresetApply']['zh-CN'] == '一键方案配置'
        assert queue_index['PresetApply']['en-US'] == 'One-Click Presets'

        assert hasattr(Scheduler, 'PresetApply')
        assert 'PresetApply' in FORBIDDEN_TASKS
        assert 'PresetApply' in FORBIDDEN_GROUPS
        with pytest.raises(ValueError):
            validate_preset_change('PresetApply', 'PresetApply', 'Profile', 'casual')


class TestApcPresetCli:
    def test_parser_accepts_valid_preset_flags(self):
        parser = apc.build_parser()
        args = parser.parse_args(['-c', 'main', '--preset', 'shiny_hunter', '--preset-dry-run'])
        assert args.config == 'main'
        assert args.preset == 'shiny_hunter'
        assert args.preset_dry_run is True
        assert args.task == ''

        for profile in PRESETS:
            parsed = parser.parse_args(['--preset', profile])
            assert parsed.preset == profile
            assert parsed.preset_dry_run is False

    def test_parser_rejects_invalid_preset_choice(self):
        parser = apc.build_parser()
        with pytest.raises(SystemExit) as exc:
            parser.parse_args(['--preset', 'invalid_profile'])
        assert exc.value.code != 0

    def test_main_rejects_dry_run_without_preset(self):
        with pytest.raises(SystemExit) as exc:
            apc.main(['--preset-dry-run'])
        assert exc.value.code == 2

    def test_main_rejects_preset_combined_with_task(self):
        with pytest.raises(SystemExit) as exc:
            apc.main(['--preset', 'casual', '-t', 'DailyQuest'])
        assert exc.value.code == 2

    def test_run_preset_cli_dry_run_and_live_apply_isolated_db(self, isolated_config):
        init_cfg = Config(isolated_config)
        init_cfg.cross_set('Device', 'Emulator', 'Serial', '127.0.0.1:16384')
        init_cfg.cross_set('KiboCatch', 'KiboCatch', 'ShinyBossAction', 'starlink_only')

        # Dry run computes diff without touching DB
        diff_dry = apc.run_preset_cli(isolated_config, 'shiny_hunter', dry_run=True)
        assert 'Stroll.Scheduler.Enable' in diff_dry
        assert 'KiboCatch.KiboCatch.ShinyBossAction' in diff_dry
        reloaded_dry = Config(isolated_config)
        assert reloaded_dry.cross_get('Stroll', 'Scheduler', 'Enable') is False
        assert reloaded_dry.cross_get('KiboCatch', 'KiboCatch', 'ShinyBossAction') == 'starlink_only'

        # Live apply writes to DB and preserves Device.Emulator.Serial
        diff_live = apc.run_preset_cli(isolated_config, 'shiny_hunter', dry_run=False)
        assert diff_live == diff_dry
        reloaded_live = Config(isolated_config)
        for task in SHINY_HUNTER_TASKS:
            assert reloaded_live.cross_get(task, 'Scheduler', 'Enable') is True
        assert reloaded_live.cross_get('KiboCatch', 'KiboCatch', 'ShinyBossAction') == 'abort'
        assert reloaded_live.cross_get('WorldFight', 'WorldFight', 'ShinyBossAction') == 'abort'
        assert reloaded_live.cross_get('Device', 'Emulator', 'Serial') == '127.0.0.1:16384'

    def test_main_preset_dispatches_without_starting_scheduler(self, monkeypatch):
        called = {}

        def _fake_run(config_name, profile, dry_run=False):
            called['args'] = (config_name, profile, dry_run)
            return {}

        def _forbid_scheduler(*_args, **_kwargs):
            raise AssertionError('Scheduler must not be instantiated when using --preset')

        monkeypatch.setattr(env, 'set_project_root', lambda *_a, **_kw: None)
        monkeypatch.setattr(logger, 'set_log_name', lambda *_a, **_kw: None)
        monkeypatch.setattr(apc, 'run_preset_cli', _fake_run)
        monkeypatch.setattr('module.main.Scheduler', _forbid_scheduler)

        rc = apc.main(['-c', 'demo', '--preset', 'full_auto', '--preset-dry-run'])
        assert rc == 0
        assert called['args'] == ('demo', 'full_auto', True)
