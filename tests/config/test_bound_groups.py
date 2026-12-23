"""
A task reads the settings of its own card and of no other through `config.<Group>`.

`config.<Group>` of a group the running task does not have answers with the DEFAULTS of the group, without a word:
Dungeon called Grow after 3 hours whatever Grow.DungeonInterval said, MainQuestClear put the first character on the
field for a player who had chosen the second. Settings of another task are read with cross_get(task, group, arg).
"""
import ast
import importlib
import inspect
import textwrap
import uuid
from pathlib import Path
from types import ModuleType, SimpleNamespace

import msgspec
import pytest
from alasio.config.table.config import AlasioConfigTable, ConfigRow

from module import notify
from module.config._index import task_entry
from module.config._index.config_generated import ConfigGenerated
from module.config.config import Config
from tasks.map.control.snack import MountSnackMixin
from tasks.tool import game_settings

ROOT = Path(__file__).resolve().parents[2]
GROUPS = {name for name in ConfigGenerated.__annotations__ if name[0].isupper()}
# (function, group) that is not reached in the tasks without the group
NOT_REACHED = {
    # Only within kibo_hunt() of KiboCatch, which switches kibo_on_way on
    ('kibo_try_here', 'KiboCatch'), ('_kibo_catch_plateless', 'KiboCatch'),
    # Reads cross_get() first, config.Notify is for a config of a test
    ('_setting', 'Notify'),
    # Only for a config without WorldExplore
    ('_run_options', 'Explore'),
    # Chest gives sweep_minigame_types() its own regions, and comes to no puzzle of the kibo grid
    ('_region_options', 'WorldExplore'), ('_puzzle_grid_mode', 'WorldExplore'), ('_puzzle_grid_order', 'WorldExplore'),
    # Chest plays all of its guarded chests, ChallengeOnly is for the minigames of WorldExplore
    ('_challenges_only', 'WorldExplore'),
}


def is_ours(obj):
    return (getattr(obj, '__module__', '') or '').startswith(('tasks.', 'module.'))


def is_getattr(node, name=None):
    """If it is getattr() of `name`, of any constant name if None"""
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'getattr' \
        and isinstance(node.args[1], ast.Constant) and name in (None, node.args[1].value)


def is_config(node, names=('config', 'cfg')):
    return isinstance(node, ast.Attribute) and node.attr == 'config' \
        or isinstance(node, ast.Name) and node.id in names \
        or is_getattr(node, 'config')


def functions(attr):
    """The functions behind an attribute of a class"""
    if isinstance(attr, (staticmethod, classmethod)):
        attr = attr.__func__
    if isinstance(attr, property):
        return [inspect.unwrap(f) for f in (attr.fget, attr.fset) if f]
    attr = getattr(attr, 'func', attr)
    attr = inspect.unwrap(attr) if callable(attr) else attr
    return [attr] if inspect.isfunction(attr) else []


class Source:
    """What a function reads and calls"""
    cache = {}

    def __init__(self, func):
        tree = ast.parse(textwrap.dedent(inspect.getsource(func)))
        names = dict(func.__globals__)
        self.name = func.__name__
        self.groups, self.own, self.others, self.calls = set(), set(), {'__init__'}, []
        self.is_super = 'super()' in ast.unparse(tree)
        # conf = self.config
        configs = {'config', 'cfg'} | {
            node.targets[0].id for node in ast.walk(tree)
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and is_config(node.value)}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or '').startswith(('tasks.', 'module.')):
                imported = importlib.import_module(node.module)
                names.update({a.asname or a.name: getattr(imported, a.name, None) for a in node.names})
            elif is_getattr(node) and is_config(node.args[0], configs) and node.args[1].value in GROUPS:
                self.groups.add(node.args[1].value)
            elif isinstance(node, ast.Attribute):
                if is_config(node.value, configs) and node.attr in GROUPS:
                    self.groups.add(node.attr)
                own = isinstance(node.value, ast.Name) and node.value.id == 'self'
                (self.own if own else self.others).add(node.attr)
        for node in ast.walk(tree):
            obj = names.get(node.id) if isinstance(node, ast.Name) else None
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
                    and isinstance(names.get(node.value.id), ModuleType):
                # camp_catch.catch_camp_guards()
                obj = getattr(names[node.value.id], node.attr, None)
            if (inspect.isfunction(obj) or inspect.isclass(obj)) and is_ours(obj):
                self.calls.append(inspect.unwrap(obj))

    @classmethod
    def of(cls, func):
        if func not in cls.cache:
            try:
                cls.cache[func] = cls(func)
            except (OSError, SyntaxError):
                # Made by a decorator or a dataclass, there is no source of it
                cls.cache[func] = None
        return cls.cache[func]


def groups_read(cls, method):
    """
    Follows every function the method can call, by name.

    Returns:
        set[tuple[str, str]]: (function, group)
    """
    found, seen, todo = set(), set(), [(cls, method)]
    while todo:
        owner, target = todo.pop()
        if (owner, target) in seen:
            continue
        seen.add((owner, target))
        if owner is None:
            sources = [Source.of(target)]
        else:
            sources = []
            for base in owner.__mro__:
                if target in base.__dict__ and is_ours(base):
                    new = [Source.of(func) for func in functions(base.__dict__[target])]
                    sources += new
                    if not any(source and source.is_super for source in new):
                        break
        for source in filter(None, sources):
            found |= {(source.name, group) for group in source.groups}
            if owner is not None:
                todo += [(owner, name) for name in source.own]
            for obj in source.calls:
                if inspect.isfunction(obj):
                    todo.append((None, obj))
                elif owner is None or not issubclass(owner, obj):
                    todo += [(obj, name) for name in source.others if hasattr(obj, name)]
    return found


def entries():
    """
    Yields:
        tuple[str, type, str]: Task, its class and method, of the generated entry
    """
    for node in ast.parse(inspect.getsource(task_entry)).body[-1].body:
        if isinstance(node, ast.FunctionDef):
            source = next(n for n in node.body if isinstance(n, ast.ImportFrom))
            yield node.name, getattr(importlib.import_module(source.module), source.names[0].name), \
                node.body[-1].value.func.attr


def test_no_task_reads_the_defaults_of_another_card():
    index = Config('template').mod.task_index_data()
    common = set(index['_global_bind'].group)
    tasks = [entry for entry in entries() if entry[0] in index]
    assert len(tasks) > 40
    wrong, reads = set(), 0
    for task, cls, method in tasks:
        for function, group in groups_read(cls, method):
            reads += 1
            if group not in common and group not in index[task].group and (function, group) not in NOT_REACHED:
                wrong.add(f'{task}: {function}() reads config.{group}, use cross_get()')
    assert reads > 300, 'the scan follows the calls'
    assert not wrong, '\n'.join(sorted(wrong))


def reads_all_ways(ui, config):
    conf = ui.config
    here = getattr(ui, 'config', None)
    return (ui.config.Grow, config.Dungeon, conf.Chest, here.Gather, getattr(ui.config, 'KiboCatch', None),
            getattr(getattr(ui, 'config', None), 'Stroll', None), ui.config.cross_get('Crisis', 'Crisis', 'Runs'),
            notify.send)


def test_the_ways_to_read_a_group():
    source = Source.of(reads_all_ways)
    assert source.groups == {'Grow', 'Dungeon', 'Chest', 'Gather', 'KiboCatch', 'Stroll'}
    assert source.calls == [notify.send]


def test_every_setting_that_is_read_exists():
    """config.<Group>.<arg> is an error in the middle of a run when the arg was renamed"""
    models = {}
    for name in GROUPS:
        nav, cls = ConfigGenerated.__annotations__[name].split('.')
        models[name] = getattr(importlib.import_module(f'module.config.{nav}.{nav}_model'), cls)
    wrong, seen = [], 0
    for folder in ('module', 'tasks'):
        for file in sorted((ROOT / folder).rglob('*.py')):
            for node in ast.walk(ast.parse(file.read_text(encoding='utf-8'))):
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute) \
                        and is_config(node.value.value) and node.value.attr in GROUPS:
                    seen += 1
                    if not hasattr(models[node.value.attr], node.attr):
                        wrong.append(f'{file.relative_to(ROOT)}:{node.lineno} {node.value.attr}.{node.attr}')
    assert seen > 300
    assert not wrong, '\n'.join(wrong)


@pytest.fixture
def saved():
    """
    Yields:
        callable: (rows) -> the name of a config with these settings, rows are (task, group, values)
    """
    name = f'ut_bound_{uuid.uuid4().hex[:10]}'

    def save(*rows):
        AlasioConfigTable(name).insert_row([
            ConfigRow(task=task, group=group, value=msgspec.msgpack.encode(values)) for task, group, values in rows])
        return name

    yield save
    Config._redirected.discard(name)
    for suffix in ('', '-wal', '-shm'):
        (ROOT / 'config' / f'{name}.db{suffix}').unlink(missing_ok=True)


@pytest.mark.parametrize('group, arg', [('Grow', 'DungeonInterval'), ('KiboCatch', 'CardReserve')])
def test_a_group_of_another_task_is_the_default(saved, group, arg):
    """The reason of the tests above. If this fails, the config answers with the settings and they may go"""
    name = saved((group, group, {arg: 7}))
    assert getattr(getattr(Config(name, task=group), group), arg) == 7
    config = Config(name, task='Dungeon')
    assert config.cross_get(group, group, arg) == 7
    assert getattr(getattr(config, group), arg) != 7


@pytest.mark.parametrize('task', ['WorldExplore', 'Chest', 'KiboCatch', 'ParticleFarm', 'StoryQuest'])
def test_no_task_feeds_the_mount_if_that_is_off(saved, task):
    main = MountSnackMixin()
    main.config = Config(saved(('WorldExplore', 'MountFeed', {'Enable': False, 'SatietyThreshold': 50})), task=task)
    assert main._nav_mount_feed_config() == (False, 0.5, True)


@pytest.mark.parametrize('settings, calls', [
    ({'AutoCalibrate': False}, []),
    # A new device: with the options of the player
    ({'LockMinimapDirection': False}, [{'hide_damage': False, 'disable_boss_intro': True, 'lock_minimap': False}]),
])
def test_the_login_calibrates_as_the_player_set_it(saved, monkeypatch, tmp_path, settings, calls):
    state = game_settings.settings_state_file
    monkeypatch.setattr(game_settings, 'settings_state_file', lambda name: state(name, folder=str(tmp_path)))
    done = []
    monkeypatch.setattr(game_settings.GameSettings, 'calibrate_in_game_settings',
                        lambda self, return_to_main, **options: done.append(options) or {'a': True})
    device = SimpleNamespace(is_cloud_web=False, serial='s', package='p', stuck_record_add=None, swipe=None)
    config = Config(saved(('GameSettings', 'GameSettings', settings)), task='RestartGame')
    game_settings.ensure_game_settings_calibrated_once(SimpleNamespace(config=config, device=device))
    assert done == calls
