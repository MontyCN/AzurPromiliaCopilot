"""
Config values of groups that moved to another task, carried over once when a config is loaded (ALAS
module/config/config_updater.py ConfigUpdater.redirection; Alasio has none).

A moved group keeps its name: the row (old task, group) of the user's config is read, its args are written to
(new task, group) through the validation of the config, an arg that became the switch of the new task to
(new task, Scheduler), then the old row is deleted, so a value is carried over once and a later change stays.
"""
import msgspec
from alasio.config.entry.model import ConfigSetEvent
from alasio.config.table.config import AlasioConfigTable
from alasio.logger import logger

# (old task, group) -> new task
REDIRECT_GROUPS = {
    # 2026-12-03: the chores of the homestead with a timing of their own became tasks
    ('Home', 'HomeCook'): 'HomeCook',
    ('Home', 'HomeHatch'): 'HomeHatch',
    ('Home', 'HomeProduce'): 'HomeProduce',
}
# 2026-12-07: single-card sidebar menus merged into ALAS/SRC-aligned domain navs.
# Alasio stores user SQLite config strictly by (task, group, arg), so task/group/arg values
# migrate 100% automatically with zero row rewrites; this map documents & resolves legacy nav keys.
LEGACY_NAV_REDIRECTS = {
    'chest': 'explore',
    'gather': 'explore',
    'codex': 'kibo',
    'kiboduel': 'kibo',
    'redeem': 'reward',
}
# The arg of a moved group that became the Scheduler.Enable of its new task
REDIRECT_SWITCH = 'Enable'
KIBO_PLANNER_SLOT_GROUPS = frozenset(f'KiboPlannerSlot{i}' for i in range(1, 6))


VALID_GAME_PACKAGE_OPTIONS = frozenset({
    'auto',
    'com.manjuu.promilia',
    'com.manjuu.promilia.bilibili',
    'cn_bilibili_cloud',
    'com.Yostar.AzurpromiliaJP',
    'custom',
})


def _upgrade_arg_events(task, group, values):
    """
    Upgrade legacy hand-typed string values in-place when an arg becomes a typed select / filter-order.
    """
    events = []
    if task == 'Alas' and group == 'Game':
        pkg = values.get('PackageName')
        if isinstance(pkg, str) and pkg not in VALID_GAME_PACKAGE_OPTIONS:
            events.append(ConfigSetEvent(task=task, group=group, arg='PackageName', value='auto'))
    elif task == 'WorldExplore' and group == 'WorldExplore':
        mg = values.get('MinigameMode')
        if mg is False or mg == 'False':
            events.append(ConfigSetEvent(task=task, group=group, arg='MinigameMode', value='off'))
    elif task == 'KiboCatch' and group == 'KiboCatch':
        farm = values.get('FarmSpecies')
        if isinstance(farm, str) and farm.strip() and not farm.startswith('KiboSpecies_'):
            from tasks.kibo.farm import resolve_species
            sp = resolve_species(farm)
            if sp is not None:
                events.append(ConfigSetEvent(task=task, group=group, arg='FarmSpecies', value=sp.name))
    elif task == 'Home' and group == 'HomeFruitTree':
        # 2026-12-21: the switch ClearCrop became a choice; on meant ripe crops, off only empty 良田
        clear = values.get('ClearCrop')
        if clear is True or clear == 'True':
            events.append(ConfigSetEvent(task=task, group=group, arg='ClearCrop', value='ripe'))
        elif clear is False or clear == 'False':
            events.append(ConfigSetEvent(task=task, group=group, arg='ClearCrop', value='never'))
    elif task == 'Crisis' and group == 'Crisis':
        # 2026-12-22: every key is spent within the week by default, a number of runs the player set stays. The new
        # name of the arg says it was carried over: a KeyUse=auto chosen later is not stored, it is the default
        if 'Runs' in values:
            events.append(ConfigSetEvent(task=task, group=group, arg='DailyRuns', value=values['Runs']))
            events.append(ConfigSetEvent(task=task, group=group, arg='KeyUse', value='fixed'))
    elif task == 'TeamSet' and group == 'TeamSet':
        # 2026-12-21: the old boolean Kibo became KiboMode. Preserve the explicit opt-out; an old or default true
        # follows the new guide default instead of keeping the retired mark-only algorithm.
        kibo = values.get('Kibo')
        if 'KiboMode' not in values and (kibo is False or kibo == 'False'):
            events.append(ConfigSetEvent(task=task, group=group, arg='KiboMode', value='keep'))
    elif group in KIBO_PLANNER_SLOT_GROUPS:
        dna = values.get('TargetDna')
        if isinstance(dna, str):
            from tasks.kibo_planner.catalog import resolve_dna_filter
            _terms, dna_ids = resolve_dna_filter(dna)
            events.append(
                ConfigSetEvent(
                    task=task,
                    group=group,
                    arg='TargetDna',
                    value=[f'KiboDna_{i}' for i in dna_ids],
                )
            )
    return events


def redirect_events(rows):
    """
    Args:
        rows (list[ConfigRow]): Rows of a config

    Returns:
        tuple[list[ConfigSetEvent], list[tuple[str, str]]]: The values to set, the (task, group) of the old rows
    """
    events = []
    old = []
    for row in rows:
        values = msgspec.msgpack.decode(row.value)
        task = REDIRECT_GROUPS.get((row.task, row.group))
        if task is None:
            if isinstance(values, dict):
                events.extend(_upgrade_arg_events(row.task, row.group, values))
            continue
        old.append((row.task, row.group))
        for arg, value in values.items():
            if arg == REDIRECT_SWITCH:
                events.append(ConfigSetEvent(task=task, group='Scheduler', arg='Enable', value=value))
            else:
                events.append(ConfigSetEvent(task=task, group=row.group, arg=arg, value=value))
    return events, old


def config_redirect(config):
    """
    Carry the values of the moved groups of a config over to their new tasks, once,
    and upgrade legacy hand-typed entity strings to typed select / filter-order values.

    Args:
        config (Config): Before its rows are cached

    Returns:
        int: Values carried over / upgraded
    """
    if config.is_template_config:
        return 0
    table = AlasioConfigTable(config.config_name)
    events, old = redirect_events(table.select())
    if not events and not old:
        return 0
    done = 0
    for event in events:
        success, responses = config.mod.config_set(config.config_name, event)
        if success:
            done += 1
            logger.info(f'Config redirect: {event.task}.{event.group}.{event.arg} = {event.value}')
        else:
            logger.warning(f'Config redirect: {event.task}.{event.group}.{event.arg} = {event.value} not taken, '
                           f'{responses[0].error if responses else ""}')
    for task, group in old:
        table.delete(task=task, group=group)
    logger.info(f'Config "{config.config_name}": {done} values of moved groups carried over')
    return done
