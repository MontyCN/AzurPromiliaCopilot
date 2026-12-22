"""
Every task, group and setting that the code names in a string exists in the config index.

cross_get() answers its default for a name that does not exist and only logs a warning: gifts and totems asked for
the task `ShopShiny` (a group of the task Shop) from 12-17 to 12-22 and spent without the coin reserve of the player.
"""
import ast
from pathlib import Path

import pytest
from msgspec import NODEFAULT

from module.config.config import Config

ROOT = Path(__file__).resolve().parents[2]
# Function name -> position of the task name, keyword of the task name
TASK_ARG = {'task_call': 0, 'is_task_enabled': 0, 'task_delay': None, 'cross_get': 0, 'cross_set': 0}


def literal(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def named_calls():
    """
    Yields:
        tuple[str, str, tuple]: Place, function name, (task, group, arg), None for what is no literal
    """
    for folder in ('module', 'tasks'):
        for file in sorted((ROOT / folder).rglob('*.py')):
            for node in ast.walk(ast.parse(file.read_text(encoding='utf-8'))):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                    continue
                name = node.func.attr
                if name not in TASK_ARG:
                    continue
                args = [literal(a) for a in node.args]
                keywords = {k.arg: literal(k.value) for k in node.keywords}
                if name in ('cross_get', 'cross_set'):
                    args += [None] * 3
                    names = tuple(keywords.get(key) or args[i] for i, key in enumerate(('task', 'group', 'arg')))
                elif TASK_ARG[name] is None:
                    names = (keywords.get('task'), None, None)
                else:
                    names = (keywords.get('task') or (args + [None])[TASK_ARG[name]], None, None)
                if names[0] is not None:
                    yield f'{file.relative_to(ROOT)}:{node.lineno}', name, names


def unknown_name(config, names):
    """
    Returns:
        str: What does not exist, '' if all of it does
    """
    task, group, arg = names
    if task not in config.mod.task_index_data():
        return f'task {task}'
    if group is None:
        return ''
    obj = config._cross_get_group(task, group)
    if obj is NODEFAULT:
        return f'group {task}.{group}'
    if arg is not None and not hasattr(obj, arg):
        return f'setting {task}.{group}.{arg}'
    return ''


@pytest.fixture(scope='module')
def config():
    return Config('template')


def test_names_exist(config):
    calls = list(named_calls())
    assert len(calls) > 80, 'the scan finds the calls'
    wrong = [f'{place} {name}: no {missing}' for place, name, names in calls
             if (missing := unknown_name(config, names))]
    assert not wrong, '\n'.join(wrong)


def test_wrong_names_are_found(config):
    assert unknown_name(config, ('ShopShiny', 'ShopShiny', 'CoinReserve')) == 'task ShopShiny'
    assert unknown_name(config, ('Shop', 'ShopSun', 'CoinReserve')) == 'group Shop.ShopSun'
    assert unknown_name(config, ('Shop', 'ShopShiny', 'Reserve')) == 'setting Shop.ShopShiny.Reserve'
    assert unknown_name(config, ('Shop', 'ShopShiny', 'CoinReserve')) == ''
