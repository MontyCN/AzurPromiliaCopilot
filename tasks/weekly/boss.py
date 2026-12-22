"""
The boss of 往厄残影 for Weekly.Boss = auto: no device here, the growth plan and the unlocked bosses decide.
"""
from tasks.planner.farm import unlock_player_level
from tasks.planner.model import plan_load
from tasks.weekly.keywords import WeeklyBoss


def boss_material(boss):
    """
    Returns:
        tuple: (table, id) of the 星赐临阶 material only this boss gives, the first of its rewards
    """
    return tuple(boss.stages[0].rewards[0][:2])


def boss_pick(plan, unlocked):
    """
    Weekly.Boss = auto.

    Args:
        plan (Plan | None): The growth plan, its needs in the order of the characters
        unlocked (list[WeeklyBoss]): Bosses with a card on the page

    Returns:
        WeeklyBoss | None: The boss of the first character of the plan that is short of a boss material, else the one
            whose material the bag holds least of, the first one without a plan
    """
    bosses = {boss_material(boss): boss for boss in sorted(unlocked, key=lambda b: b.sort)}
    if not bosses:
        return None
    if plan is None:
        return next(iter(bosses.values()))
    for need in plan.needs:
        if need.short > 0 and tuple(need.item) in bosses:
            return bosses[tuple(need.item)]
    return bosses[min(bosses, key=lambda item: plan.stock.get(item, 0))]


def boss_planned(config):
    """
    Returns:
        WeeklyBoss | None: The boss of Weekly.Boss, for auto the one the next Weekly run should take by the growth plan
            and its 星识等级; None if the setting names no boss
    """
    name = config.cross_get('Weekly', 'Weekly', 'Boss', '')
    if name != 'auto':
        return WeeklyBoss.find_or_none(name)
    plan = plan_load(config)
    level = plan.player_level if plan is not None else 0
    return boss_pick(plan, [boss for boss in WeeklyBoss.all()
                            if not level or unlock_player_level(boss.stages[0].unlock) <= level])
