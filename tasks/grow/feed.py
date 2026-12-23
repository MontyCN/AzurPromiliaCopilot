"""
What 日常委托 feeds Grow, and whether a run of it is worth a Grow run.

Grow spends 星脉结晶 (item type 400: characters and 灵子), 灵粹 (type 401) and pieces of gear (一键装备, then their
enhancement), 尤尼, and 星语果 / runes no commission gives. A claim of a commission gives what its rewardShow lists:
结晶萃取 the crystals, 千锤百炼 the 灵粹, 银光闪闪 尤尼, the boss stages 尤尼 and a crystal next to ascension materials
Grow never spends, 武备获取 gear. Grow notes what it ran short of (config/<name>.grow.json); a commission run calls it
only for drops of that, at most once in Grow.DungeonInterval hours (12-22: four Grow runs of 6 min each after the
runs of 结晶萃取 between 04:53 and 07:08 pushed DailyQuest past the slot after the server update).
"""
import time

from alasio.logger import logger

from module.config.config_file import ConfigFile

# Item types of the bag (item.type)
CRYSTAL_TYPE = 400
ESSENCE_TYPE = 401
UNI = ('currency', 2)
# What Grow can run short of: crystal (characters, 灵子), gear (灵粹, the pieces), uni, fruit (kibo, no commission gives
# it)
KINDS = ('crystal', 'gear', 'uni', 'fruit')


def stage_drops(stage):
    """
    Args:
        stage (DailyStage | EventStage): A difficulty of a 日常委托 stage, a stage of an event

    Returns:
        set[str]: What Grow spends among what a claim gives, kinds of KINDS
    """
    from tasks.item.keywords import Item
    kinds = set()
    for reward in stage.rewards:
        table, item_id = reward[0], reward[1]
        if (table, item_id) == UNI:
            kinds.add('uni')
        elif table == 'common_item':
            item = Item.find_or_none(item_id)
            if item is None:
                continue
            if item.type == CRYSTAL_TYPE:
                kinds.add('crystal')
            elif item.type == ESSENCE_TYPE:
                kinds.add('gear')
    if getattr(stage, 'gear', None):
        kinds.add('gear')
    return kinds


def grow_file(config):
    return ConfigFile(config, 'grow')


def grow_record(config, short, now=None):
    """
    Note the end of a Grow run and what it ran short of.

    Args:
        config:
        short (set[str]): Kinds of KINDS
        now (float): Epoch seconds
    """
    now = time.time() if now is None else now
    logger.attr('GrowShort', sorted(short))
    grow_file(config).save({'time': int(now), 'short': sorted(short)})


def grow_wanted(config, drops, now=None):
    """
    Args:
        config:
        drops (set[str] | None): What the commission runs gave, kinds of KINDS; None if not known (a main quest stage)
        now (float): Epoch seconds

    Returns:
        bool: If Grow is worth a run for them
    """
    record = grow_file(config).load()
    if not record or 'time' not in record:
        # Never noted: Grow has not run since this came in
        return True
    if drops is not None:
        short = set(record.get('short') or ())
        useful = drops & short
        if not useful:
            logger.info(f'Commission drops {sorted(drops)}, Grow was short of {sorted(short)}: no Grow run')
            return False
    # Dungeon asks, which does not have this group: as an attribute it is the default
    hours = config.cross_get('Grow', 'Grow', 'DungeonInterval', default=3)
    now = time.time() if now is None else now
    age = now - int(record['time'])
    if hours and age < hours * 3600:
        logger.info(f'Grow ran {age / 3600:.1f} h ago, under Grow.DungeonInterval {hours} h: no Grow run')
        return False
    return True
