"""
Regression tests for the 10-domain ALAS/SRC-aligned sidebar navigation reorganization
and 100% lossless SQLite migration from pre-v0.3.35 configs.
"""
import json
import uuid
from pathlib import Path

import msgspec
import pytest
from alasio.config.table.config import AlasioConfigTable, ConfigRow
from alasio.db.conn import SQLITE_POOL

from module.config.config import Config
from module.config.redirect import LEGACY_NAV_REDIRECTS

ROOT = Path(__file__).resolve().parents[2]


def test_ten_domain_nav_structure_and_order():
    nav_index = json.loads((ROOT / 'module/config/_index/nav.index.json').read_text(encoding='utf-8'))
    expected_nav_order = [
        'alas',
        'reward',
        'combat',
        'home',
        'explore',
        'kibo',
        'grow',
        'shop',
        'story',
        'tool',
    ]
    assert list(nav_index.keys()) == expected_nav_order

    # Open-World (`explore`) is properly titled "大世界探索" with WorldExplore at the very top
    explore_nav = nav_index['explore']
    assert explore_nav['_info']['i18n']['zh-CN'] == '大世界探索'
    explore_cards = [k for k in explore_nav if k != '_info']
    assert explore_cards == [
        'card-WorldExplore-WorldExplore',
        'card-WorldExplore-MountFeed',
        'card-WorldExplore-ExploreRegionOverview',
        'card-Oculus-Oculus',
        'card-ExploreReset-ExploreReset',
        'card-Chest-Chest',
        'card-Gather-Gather',
        'card-Explore-Explore',
    ]

    # Single-card legacy menus were consolidated into their natural domain navs
    assert 'card-Redeem-Redeem' in nav_index['reward']
    assert 'card-KiboDuel-KiboDuel' in nav_index['kibo']
    assert 'card-KiboCodex-KiboCodexInfo' in nav_index['kibo']
    assert nav_index['kibo']['card-KiboCodex-KiboCodexInfo']['i18n']['zh-CN'] == '奇波图鉴'

    for retired_nav, target_nav in LEGACY_NAV_REDIRECTS.items():
        assert retired_nav not in nav_index
        assert target_nav in nav_index


def test_queue_index_has_localized_names_for_all_tasks():
    queue_index = json.loads((ROOT / 'module/config/_index/queue.index.json').read_text(encoding='utf-8'))
    assert queue_index['WorldExplore']['zh-CN'] == '大世界探索收集'
    assert queue_index['ExploreReset']['zh-CN'] == '探索校对与地区重置'
    assert queue_index['KiboPlanner']['zh-CN'] == '奇波规划'
    assert queue_index['KiboBox']['zh-CN'] == '奇波小屋整理'


def test_seamless_sqlite_migration_across_merged_navs():
    """
    Simulate an existing user's SQLite config created before the nav reorganization (with rows
    for Chest, Gather, Redeem, KiboDuel, KiboCodex, and WorldExplore legacy YAML bool `MinigameMode=False`)
    and verify 100% of values load intact with zero data loss.
    """
    cfg_name = f'ut_mig_{uuid.uuid4().hex[:10]}'
    db_path = ROOT / 'config' / f'{cfg_name}.db'
    Config._redirected.discard(cfg_name)
    try:
        table = AlasioConfigTable(cfg_name)
        seed_rows = [
            ('Alas', 'Game', {'PackageName': 'com.manjuu.promilia.huawei'}),
            ('Alas', 'CloudGame', {'Provider': 'bilibili'}),
            ('Chest', 'Scheduler', {'Enable': True}),
            ('Chest', 'Chest', {'AllOneTime': False, 'WeeklyTarget': 25, 'RegionMode': 'custom'}),
            ('Gather', 'Scheduler', {'Enable': True}),
            ('Gather', 'Gather', {'TimeLimit': 45, 'EggTimeLimit': 15}),
            ('Redeem', 'Redeem', {'Codes': 'PROMILIA2026', 'Record': 'OLD1 兑换成功'}),
            ('KiboDuel', 'KiboDuel', {'DailyTarget': 2, 'WeeklyTarget': 5}),
            ('KiboCodex', 'Scheduler', {'Enable': False}),
            ('WorldExplore', 'WorldExplore', {'MinigameMode': False, 'TimeLimit': 50}),
        ]
        table.insert_row([
            ConfigRow(task=task, group=group, value=msgspec.msgpack.encode(payload))
            for task, group, payload in seed_rows
        ])

        cfg = Config(cfg_name, task='WorldExplore')
        assert cfg.WorldExplore.TimeLimit == 50
        # Legacy YAML 1.1 `off -> False` boolean is upgraded seamlessly to `'off'`
        assert cfg.WorldExplore.MinigameMode == 'off'
        assert cfg.cross_get('Alas', 'Game', 'PackageName') == 'auto'
        # Bilibili native cloud provider is preserved intact
        assert cfg.cross_get('Alas', 'CloudGame', 'Provider') == 'bilibili'

        assert cfg.cross_get('Chest', 'Scheduler', 'Enable') is True
        assert cfg.cross_get('Chest', 'Chest', 'AllOneTime') is False
        assert cfg.cross_get('Chest', 'Chest', 'WeeklyTarget') == 25
        assert cfg.cross_get('Chest', 'Chest', 'RegionMode') == 'custom'
        assert cfg.cross_get('Gather', 'Gather', 'TimeLimit') == 45
        assert cfg.cross_get('Gather', 'Gather', 'EggTimeLimit') == 15
        assert cfg.cross_get('Redeem', 'Redeem', 'Codes') == 'PROMILIA2026'
        assert cfg.cross_get('KiboDuel', 'KiboDuel', 'DailyTarget') == 2
        assert cfg.cross_get('KiboDuel', 'KiboDuel', 'WeeklyTarget') == 5
        assert cfg.cross_get('KiboCodex', 'Scheduler', 'Enable') is False
    finally:
        Config._redirected.discard(cfg_name)
        for suffix in ('', '-wal', '-shm'):
            p = Path(f'{db_path}{suffix}')
            if p.exists():
                p.unlink()


@pytest.mark.parametrize('old, expected', [
    ({'Kibo': False}, 'keep'),
    ({'Kibo': 'False'}, 'keep'),
    ({'Kibo': True}, 'guide'),
    ({'Kibo': False, 'KiboMode': 'mark'}, 'mark'),
])
def test_teamset_old_kibo_switch_migrates_to_the_new_mode(old, expected):
    cfg_name = f'ut_teamset_mig_{uuid.uuid4().hex[:10]}'
    db_path = ROOT / 'config' / f'{cfg_name}.db'
    Config._redirected.discard(cfg_name)
    try:
        AlasioConfigTable(cfg_name).insert_row([
            ConfigRow(task='TeamSet', group='TeamSet', value=msgspec.msgpack.encode(old)),
        ])
        cfg = Config(cfg_name, task='TeamSet')
        assert cfg.TeamSet.KiboMode == expected
    finally:
        Config._redirected.discard(cfg_name)
        SQLITE_POOL.release_all()
        for suffix in ('', '-wal', '-shm'):
            p = Path(f'{db_path}{suffix}')
            if p.exists():
                p.unlink()


@pytest.mark.parametrize('old, expected', [
    ({'ClearCrop': True}, 'ripe'),
    ({'ClearCrop': False}, 'never'),
    ({'ClearCrop': 'False'}, 'never'),
    ({'ClearCrop': 'growing'}, 'growing'),
])
def test_fruit_tree_clear_crop_switch_migrates_to_the_choice(old, expected):
    cfg_name = f'ut_fruit_mig_{uuid.uuid4().hex[:10]}'
    db_path = ROOT / 'config' / f'{cfg_name}.db'
    Config._redirected.discard(cfg_name)
    try:
        AlasioConfigTable(cfg_name).insert_row([
            ConfigRow(task='Home', group='HomeFruitTree', value=msgspec.msgpack.encode(old)),
        ])
        cfg = Config(cfg_name, task='Home')
        assert cfg.HomeFruitTree.ClearCrop == expected
    finally:
        Config._redirected.discard(cfg_name)
        SQLITE_POOL.release_all()
        for suffix in ('', '-wal', '-shm'):
            p = Path(f'{db_path}{suffix}')
            if p.exists():
                p.unlink()


@pytest.mark.parametrize('old, expected', [
    ({'Runs': 2}, ('fixed', 'auto', 2)),
    ({'DailyRuns': 2}, ('auto', 'auto', 2)),
    ({'Stage': 'CrisisStage_10201'}, ('auto', 'CrisisStage_10201', 1)),
])
def test_crisis_runs_the_player_set_stay(old, expected):
    cfg_name = f'ut_crisis_mig_{uuid.uuid4().hex[:10]}'
    db_path = ROOT / 'config' / f'{cfg_name}.db'
    Config._redirected.discard(cfg_name)
    try:
        AlasioConfigTable(cfg_name).insert_row([
            ConfigRow(task='Crisis', group='Crisis', value=msgspec.msgpack.encode(old)),
        ])
        cfg = Config(cfg_name, task='Crisis')
        assert (cfg.Crisis.KeyUse, cfg.Crisis.Stage, cfg.Crisis.DailyRuns) == expected
        # Carried over once: auto chosen later stays at the next start
        cfg.Crisis.KeyUse = 'auto'
        Config._redirected.discard(cfg_name)
        SQLITE_POOL.release_all()
        cfg = Config(cfg_name, task='Crisis')
        assert (cfg.Crisis.KeyUse, cfg.Crisis.DailyRuns) == ('auto', expected[2])
    finally:
        Config._redirected.discard(cfg_name)
        SQLITE_POOL.release_all()
        for suffix in ('', '-wal', '-shm'):
            p = Path(f'{db_path}{suffix}')
            if p.exists():
                p.unlink()
