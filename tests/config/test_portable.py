"""Transfer tests use synthetic groups only, independent of any local profile."""
import importlib
import json
from pathlib import Path

import msgspec
import pytest

from module.config.portable import (
    _LATE_CARDS, _LOCAL_ARGS, _LOCAL_GROUPS, _declarations, _scheduled, _schema, export_document, import_document)


def _document(settings):
    return {'format': 'apc-config', 'version': 1, 'settings': settings}


def test_sparse_profile_exports_defaults_and_roundtrips_as_json():
    doc = export_document({})
    assert doc == _document(doc['settings'])
    rows, skipped = import_document(json.loads(json.dumps(doc, allow_nan=False)))
    assert skipped == 0
    assert rows['DataUpdate', 'Scheduler'] == {'Enable': True}
    assert rows['Dungeon', 'Scheduler'] == {'Enable': True}
    assert rows['Chest', 'Scheduler'] == {'Enable': False}
    assert rows['Dungeon', 'StaminaPotion']['ExpireHours'] == 24
    assert rows['Home', 'HomeBuild'] == {'Enable': False}
    assert rows['Planner', 'PlannerCharacter4']['Character'] == 'none'
    assert rows['KiboPlanner', 'KiboPlannerSlot5']['TargetDna'] == []
    assert rows['Stroll', 'Stroll']['Radius'] == 100
    # MountFeed is shown in several navs but has a single storage key.
    assert [key for key in rows if key[1] == 'MountFeed'] == [('WorldExplore', 'MountFeed')]
    assert export_document(rows) == doc
    # Neither the cached declaration nor a previous snapshot may be mutated.
    doc['settings']['HomeProduce']['HomeProduce']['Orders'].clear()
    assert rows['HomeProduce', 'HomeProduce']['Orders'] == ['high', 'middle', 'normal']
    assert export_document({})['settings']['HomeProduce']['HomeProduce']['Orders'] == ['high', 'middle', 'normal']


def test_default_values_match_the_actual_alasio_models():
    index = Path(__file__).resolve().parents[2] / 'module/config/_index/task.index.json'
    tasks = json.loads(index.read_text(encoding='utf-8'))
    rows, _ = import_document(export_document({}))
    for (task, group), args in rows.items():
        ref = tasks[task]['group'][group]
        module = ref['file'][:-3].replace('/', '.')
        prefix = 'alasio.config.' if module.startswith('alasio.') else 'module.config.'
        model = getattr(importlib.import_module(prefix + module), ref['cls'])
        msgspec.convert(args, type=model)
        defaults = model()
        for arg, value in args.items():
            expected = getattr(defaults, arg)
            assert value == (list(expected) if isinstance(expected, tuple) else expected)


def test_sparse_import_preserves_absent_fields_and_order():
    source = {
        ('Dungeon', 'Scheduler'): {'Enable': True},
        ('Dungeon', 'Dungeon'): {'ChestMultiplier': 2, 'MaxRuns': 99},
        ('Crisis', 'Crisis'): {'Stage': 'CrisisStage_10102'},
        ('WorldExplore', 'WorldExplore'): {
            'Categories': ('minigame', 'puzzle'), 'TimeLimit': 5, 'ChallengeOnly': True,
        },
        ('HomeProduce', 'HomeProduce'): {'Orders': ()},
    }
    doc = export_document(source)
    assert doc['settings']['WorldExplore']['WorldExplore']['Categories'] == ['minigame', 'puzzle']
    assert import_document(doc)[0]['WorldExplore', 'WorldExplore']['ChallengeOnly'] is True
    assert doc['settings']['HomeProduce']['HomeProduce']['Orders'] == []
    incoming = _document({'Dungeon': {'Scheduler': {'Enable': True}, 'Dungeon': {'MaxRuns': 99}}})
    rows, skipped = import_document(incoming)
    assert skipped == 0
    assert rows == {('Dungeon', 'Scheduler'): {'Enable': True}, ('Dungeon', 'Dungeon'): {'MaxRuns': 99}}


def test_tool_preferences_transfer_without_private_names_or_internal_actions():
    source = {
        ('GameSettings', 'GameSettings'): {'AutoCalibrate': False, 'HideDamageNumbers': True},
        ('PresetApply', 'PresetApply'): {
            'Profile': 'shiny_hunter', 'FarmSpecies': 'KiboSpecies_500185', 'DryRun': True},
        ('TeamSet', 'TeamSet'): {
            'Mode': 'custom', 'Squads': 2, 'Squad1': ' 塗山小玉、米砂， メイプル ',
            'Squad2': 'CharacterKit_109001,兰香子,莉莉', 'Squad3': '',
            'Exclude': 'ペイペイ,星臨者,ノノ,シャル', 'KiboMode': 'keep', 'KiboHome': 'use', 'ActiveSquad': 'keep',
            'DryRun': True,
            'Roster': 'private-test-marker',
        },
    }
    doc = export_document(source)
    assert 'private-test-marker' not in json.dumps(doc)
    rows, skipped = import_document(doc)
    assert skipped == 0
    game = rows['GameSettings', 'GameSettings']
    assert game['AutoCalibrate'] is False and game['HideDamageNumbers'] is True
    assert rows['PresetApply', 'PresetApply'] == source['PresetApply', 'PresetApply']
    assert rows['TeamSet', 'TeamSet'] == {
        'Action': 'plan', 'Mode': 'custom', 'Squads': 2, 'Squad1': '涂山小玉,米砂,枫糖', 'Squad2': '末音,兰香子,莉莉',
        'Squad3': '', 'Exclude': '佩佩,星临者,诺诺,夏儿', 'KiboMode': 'keep', 'KiboHome': 'use',
        'ActiveSquad': 'keep', 'DryRun': True,
    }
    assert export_document(rows) == doc


@pytest.mark.parametrize('arg,bad', [
    ('Squad1', 'private-test-marker,米砂,枫糖'),
    ('Squad2', '涂山小王,米砂,枫糖'),  # an OCR near match is not a catalog alias
    ('Squad3', '莉莉,リリィ,末音'),
    ('Squad1', '米砂,枫糖,莉莉,末音'),
    ('Exclude', '星临者，https://example.invalid/private-test-marker'),
    ('Exclude', ['莉莉']),
])
def test_invalid_local_names_omit_team_only_and_invalid_uploads_fail(arg, bad):
    team = {'Mode': 'custom', 'Squad1': '涂山小玉,米砂,枫糖', arg: bad}
    doc = export_document({('TeamSet', 'TeamSet'): team, ('Chest', 'Chest'): {'TimeLimit': 23}})
    assert 'TeamSet' not in doc['settings']
    assert 'private-test-marker' not in json.dumps(doc)
    assert doc['settings']['Chest']['Chest']['TimeLimit'] == 23
    assert doc['settings']['GameSettings'] and doc['settings']['PresetApply']
    with pytest.raises(ValueError) as exc:
        import_document(_document({'TeamSet': {'TeamSet': team}}))
    assert 'private-test-marker' not in str(exc.value)


@pytest.mark.parametrize('custom,expected', [
    ('光，暗，木，火', '光,暗,木,火'), ('木', '木'), ('', '火,风,地,木,冰,水,雷,光,暗'),
])
def test_partially_populated_puzzle_grid(custom, expected):
    doc = export_document({('WorldExplore', 'WorldExplore'): {'PuzzleGridOrder': custom}})
    rows, skipped = import_document(doc)
    assert skipped == 0
    assert rows['WorldExplore', 'WorldExplore']['PuzzleGridOrder'] == expected


def test_local_fields_are_never_transferred_even_in_an_editable_group():
    secret = 'private-test-marker'
    blocked = {
        'Alas': {
            'Game': {'CustomPackage': secret, 'Platform': 'cloud_web'},
            'CloudGame': {'BrowserPath': secret, 'CustomUrl': 'https://example.invalid/' + secret},
        },
        'Device': {'Emulator': {'Serial': secret}, 'Error': {'OnePushConfig': secret}},
        'CloudLogin': {'CloudLogin': {'Cookie': secret}},
        'TeamSet': {'TeamSet': {'Roster': secret}},
        'Notify': {'Notify': {'Channel': 'bark', 'Key': secret, 'Target': secret}},
        'Redeem': {'Redeem': {'Codes': secret, 'Record': secret}},
        'Dashboard': {'Stamina': {'Value': 123}},
        'RestartGame': {'Scheduler': {'Enable': True}},
        'Dungeon': {'Scheduler': {'NextRun': secret}, 'DungeonLossesToday': {'Value': 12}},
        'WorldExplore': {'WorldExplore': {'ResetRegions': ['MapRegion_100001']}, 'ExploreRegion100001': {'Value': 21}},
        'Chest': {'Chest': {'ResetRegions': ['MapRegion_100001']}},
        'ExploreReset': {'ExploreReset': {'Action': 'reset_offline'}},
        'Home': {'HomeBuild': {'Expanded': 1, 'ExpandTried': secret}},
        'KiboCatch': {'KiboCatch': {'ShinyBossAction': 'starlink_only'}},
        'KiboBox': {'KiboBox': {'AutoRelease': True, 'KeepPurpleGenes': False}, 'Scheduler': {'Enable': True}},
        'OldTask': {'OldGroup': {'OldArg': secret}},
    }
    source = {(task, group): args for task, groups in blocked.items() for group, args in groups.items()}
    snapshot = export_document(source)
    assert secret not in json.dumps(snapshot)
    for (task, group), args in source.items():
        assert not set(args).intersection(snapshot['settings'].get(task, {}).get(group, {}))
    expected_skips = sum(map(len, source.values()))
    blocked['Home']['HomeBuild']['Enable'] = True
    assert import_document(_document(blocked)) == ({('Home', 'HomeBuild'): {'Enable': True}}, expected_skips)


@pytest.mark.parametrize('bad', [
    None, [], {}, {'settings': {}}, {**_document({}), 'format': 'other'},
    *({**_document({}), 'version': version} for version in [0, 2, '1', True, 1.0]),
    _document([]), _document({'Dungeon': []}), _document({'Home': {'Home': False}}),
    _document({'Home': {'Home': {2: 'unknown'}}}), _document({'': {'Home': {}}}),
])
def test_invalid_structure(bad):
    with pytest.raises(ValueError):
        import_document(bad)


@pytest.mark.parametrize('task,group,arg,bad', [
    ('Dungeon', 'Scheduler', 'Enable', 1),
    ('Dungeon', 'Dungeon', 'Fallback', 'false'),
    ('Dungeon', 'Dungeon', 'MaxRuns', -1),
    ('Dungeon', 'Dungeon', 'MaxRuns', 100),
    ('Dungeon', 'Dungeon', 'MaxRuns', False),
    ('Dungeon', 'Dungeon', 'MaxRuns', 1.0),
    ('Dungeon', 'Dungeon', 'MaxRuns', float('nan')),
    ('Dungeon', 'Dungeon', 'MaxRuns', float('inf')),
    ('Dungeon', 'Dungeon', 'ChestMultiplier', True),
    ('Dungeon', 'Dungeon', 'ChestMultiplier', '1'),
    ('Dungeon', 'Dungeon', 'ChestMultiplier', 4),
    ('Crisis', 'Crisis', 'Stage', 'CrisisTier1'),
    ('HomeProduce', 'HomeProduce', 'Orders', 'high'),
    ('HomeProduce', 'HomeProduce', 'Orders', ['normal', 'normal']),
    ('HomeProduce', 'HomeProduce', 'Orders', [['normal']]),
    ('HomeProduce', 'HomeProduce', 'Orders', ['unknown']),
    ('HomeProduce', 'HomeProduce', 'Orders', ('high',)),
    ('WorldExplore', 'WorldExplore', 'PuzzleGridOrder', '火,风,地,木,冰,水,雷,光,火'),
    ('WorldExplore', 'WorldExplore', 'PuzzleGridOrder', '火,private-test-marker'),
    ('WorldExplore', 'WorldExplore', 'MinigameMode', 'private-test-marker'),
    ('PresetApply', 'PresetApply', 'Profile', 'private-test-marker'),
    ('GameSettings', 'GameSettings', 'AutoCalibrate', 1),
    ('TeamSet', 'TeamSet', 'Squads', 4),
    ('KiboPlanner', 'KiboPlannerSlot5', 'TargetDna', '全能|private-test-marker'),
])
def test_invalid_value_rejects_the_document_without_echoing_input(task, group, arg, bad):
    with pytest.raises(ValueError) as exc:
        import_document(_document({'Weekly': {'Scheduler': {'Enable': True}}, task: {group: {arg: bad}}}))
    assert 'private-test-marker' not in str(exc.value)


def test_legacy_rows_are_upgraded_before_validation():
    legacy = {
        'Home': {'HomeCook': {'Enable': False, 'TargetStock': 23}, 'HomeHatch': {'CardReserve': 33}},
        'WorldExplore': {'WorldExplore': {'MinigameMode': False, 'PuzzleGridOrder': '风 火，地 木 冰 水 雷 光 暗'}},
        'KiboCatch': {'KiboCatch': {'FarmSpecies': '森彩灵蝶'}},
        'KiboPlanner': {'KiboPlannerSlot2': {'TargetDna': '全能|无孔不入'}},
    }
    rows, skipped = import_document(_document(legacy))
    assert skipped == 0
    assert rows['HomeCook', 'Scheduler'] == {'Enable': False}
    assert rows['HomeCook', 'HomeCook'] == {'TargetStock': 23}
    assert rows['HomeHatch', 'HomeHatch'] == {'CardReserve': 33}
    assert rows['WorldExplore', 'WorldExplore'] == {
        'MinigameMode': 'off', 'PuzzleGridOrder': '风,火,地,木,冰,水,雷,光,暗',
    }
    assert rows['KiboCatch', 'KiboCatch']['FarmSpecies'] == 'KiboSpecies_500185'
    assert rows['KiboPlanner', 'KiboPlannerSlot2']['TargetDna'] == ['KiboDna_533821', 'KiboDna_533815']
    old_db = {(task, group): args for task, groups in legacy.items() for group, args in groups.items()}
    assert export_document(old_db) == export_document(rows)
    legacy['HomeCook'] = {'Scheduler': {'Enable': True}}
    with pytest.raises(ValueError):
        import_document(_document(legacy))


@pytest.mark.parametrize('runs, expected', [
    (3, {'DailyRuns': 3, 'KeyUse': 'fixed'}), (0, {'DailyRuns': 0, 'KeyUse': 'fixed'}),
    # The default of v0.4.13, which a file has as well: every key is spent now
    (1, {}),
])
def test_crisis_runs_of_an_old_file(runs, expected):
    rows, skipped = import_document(_document({'Crisis': {'Crisis': {'Stage': 'auto', 'Runs': runs}}}))
    assert rows['Crisis', 'Crisis'] == {'Stage': 'auto', **expected} and skipped == 0
    with pytest.raises(ValueError):
        import_document(_document({'Crisis': {'Crisis': {'Runs': 'many'}}}))


def test_a_typing_error_in_the_grid_does_not_stop_the_export():
    source = {('WorldExplore', 'WorldExplore'): {'PuzzleGridOrder': 'fire, water', 'TimeLimit': 50}}
    args = export_document(source)['settings']['WorldExplore']['WorldExplore']
    assert 'PuzzleGridOrder' not in args and args['TimeLimit'] == 50


def test_no_card_of_a_scheduled_task_is_forgotten():
    """
    A new card or option has to be named in module/config/portable.py: portable, or local with a reason. A card that is
    left out by accident arrives on the new PC with its defaults while the switch of its task is on.
    """
    declarations = _declarations()
    records = {(task, group) for task, group, arg in declarations if arg == 'Time'}
    forgotten = [
        '.'.join(key) for key in declarations
        if key not in _schema()
        and key[0] in _scheduled() and key[1] != 'Scheduler' and key[:2] not in records
        and key[1] not in _LOCAL_GROUPS and key[1:] not in _LOCAL_ARGS
    ]
    assert not forgotten
    # And no entry outlives what it names
    assert _LOCAL_GROUPS <= {group for _, group, _ in declarations}
    assert _LOCAL_ARGS <= {key[1:] for key in declarations}
    assert {(task, group) for task, groups in _LATE_CARDS.items() for group in groups} <= {k[:2] for k in _schema()}


def test_limits_travel_with_the_switch_of_their_task():
    source = {
        ('Affinity', 'Scheduler'): {'Enable': True},
        ('Affinity', 'Affinity'): {'CoinReserve': 5000000, 'WeeklySpend': 0},
        ('KiboGrow', 'KiboGrow'): {'UniReserve': 999},
        ('Home', 'HomeTotem'): {'CoinReserve': 777, 'Buy': False},
        ('Home', 'HomeRanch'): {'Protected': '森彩灵蝶 x2', 'KeepCurrent': True},
        ('WorldShop', 'WorldShop'): {'Filter': ('kibo',), 'UniReserve': 4},
    }
    rows, skipped = import_document(export_document(source))
    assert skipped == 0
    assert rows['Affinity', 'Scheduler'] == {'Enable': True}
    assert rows['Affinity', 'Affinity'] == {'Buy': True, 'CoinReserve': 5000000, 'WeeklySpend': 0}
    assert rows['KiboGrow', 'KiboGrow']['UniReserve'] == 999
    assert rows['Home', 'HomeTotem']['CoinReserve'] == 777 and rows['Home', 'HomeTotem']['Buy'] is False
    assert rows['Home', 'HomeRanch']['Protected'] == '森彩灵蝶 x2'
    assert 'KeepCurrent' not in rows['Home', 'HomeRanch']
    assert rows['WorldShop', 'WorldShop'] == {'Filter': ['kibo'], 'UniReserve': 4}


def test_an_old_export_never_switches_on_a_task_without_its_limits():
    # v0.4.11: the switch of every task, but no card of these
    doc = export_document({(task, 'Scheduler'): {'Enable': True} for task in _LATE_CARDS})
    for task, groups in _LATE_CARDS.items():
        for group in groups:
            del doc['settings'][task][group]
    rows, skipped = import_document(doc)
    assert skipped == len(_LATE_CARDS)
    for task, groups in _LATE_CARDS.items():
        assert (task, 'Scheduler') not in rows
        assert not any((task, group) in rows for group in groups)
    # The rest of the file is taken over, a task switched off as well
    assert rows['Home', 'HomeBuild'] == {'Enable': False}
    assert rows['DataUpdate', 'Scheduler'] == {'Enable': True}
    doc['settings']['Affinity']['Scheduler']['Enable'] = False
    assert import_document(doc)[0]['Affinity', 'Scheduler'] == {'Enable': False}


def test_no_file_switches_the_home_loop_on():
    doc = export_document({('Home', 'HomeLoop'): {'Mode': 'dry_run'}, ('Home', 'Scheduler'): {'Enable': True}})
    assert 'HomeLoop' not in doc['settings']['Home']
    assert not any(group == 'HomeLoop' for _, group in import_document(doc)[0])
    for mode in ('dry_run', 'run'):
        doc['settings']['Home']['HomeLoop'] = {'Mode': mode}
        rows, skipped = import_document(doc)
        assert skipped == 1 and not any(group == 'HomeLoop' for _, group in rows)
        assert rows['Home', 'Scheduler'] == {'Enable': True}


def test_an_unknown_name_keeps_the_ranch_card_local():
    text = '森彩灵蝶\nprivate-test-marker'
    doc = export_document({('Home', 'HomeRanch'): {'Protected': text}})
    assert 'HomeRanch' not in doc['settings']['Home'] and doc['settings']['Home']['HomeTotem']
    assert 'private-test-marker' not in json.dumps(doc)
    with pytest.raises(ValueError) as exc:
        import_document(_document({'Home': {'HomeRanch': {'Protected': text}}}))
    assert 'private-test-marker' not in str(exc.value)
