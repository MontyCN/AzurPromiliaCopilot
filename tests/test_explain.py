import ast
from pathlib import Path

import pytest

from module.exception import (
    GameMaintenanceError, GameStuckError, GameTooManyClickError, NeedPlayerError, RequestHumanTakeover)
from module.explain import EXPLAIN, GENERAL, LANGS, explain
from module.pause import REASONS

ROOT = Path(__file__).resolve().parents[1]


def need_player_keys():
    """Every key a NeedPlayerError is raised with"""
    keys = {}
    for folder in ('module', 'tasks'):
        for path in (ROOT / folder).rglob('*.py'):
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                if isinstance(node, ast.Call) and getattr(node.func, 'id', '') == 'NeedPlayerError':
                    keys.setdefault(ast.literal_eval(node.args[0]), path.name)
    return keys


def test_every_reason_is_explained():
    keys = need_player_keys()
    assert len(keys) > 10
    assert not set(keys) - set(EXPLAIN), 'write an entry in module/explain.py'
    assert not {reason for _, reason in REASONS} - set(EXPLAIN)


@pytest.mark.parametrize('key', EXPLAIN)
def test_texts(key):
    entry = EXPLAIN[key]
    for part in (entry.titles, entry.causes, entry.steps):
        assert len(part) == len(LANGS) and all(part)
        assert any('\u4e00' <= c <= '\u9fff' for c in part[0])
    # A title fits one line of a phone
    assert len(entry.title('zh-CN')) <= 22


def test_explain():
    assert explain(NeedPlayerError('no_device', 'No device found')).key == 'no_device'
    assert explain(NeedPlayerError('not in the table')).key == 'need_player'
    assert explain(RequestHumanTakeover('No task waiting or pending, please enable at least on task')).key == 'no_task'
    assert explain(RequestHumanTakeover()).key == 'need_player'
    assert explain(GameMaintenanceError('x')).key == 'maintenance'
    assert explain(GameStuckError('x')).key == 'stuck'
    assert explain(GameTooManyClickError('x')).key == 'too_many_click'
    assert explain(KeyError('x')).key == explain('of a newer version').key == explain(None).key == GENERAL
