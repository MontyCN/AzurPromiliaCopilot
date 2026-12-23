"""
The plan in numbers for the dashboard and the log: per item owned / needed and the days of farming left, per character
its progress to its targets. No device here.

Progress is counted in stamina: an item is worth the stamina of its cheapest stage (farm.prices), so a plan of 90000
experience and 30 灵粹 weighs each by what it takes to farm. Items no stage gives are left out of the progress, the
log names them. The experience of the next 星识 cap (part 'next') is farmed last and not counted.
"""
from typing import Dict, List

from tasks.planner.farm import closed_text, eta_text, item_days, locked_text, prices, sources_of
from tasks.planner.model import EXP, FRUIT, UNI, Need, item_text

# Dashboard group of the items the plan shows, see module/config/grow/grow.args.yaml
ITEM_GROUPS = {'PlanExp': EXP, 'PlanUni': UNI, 'PlanFruit': FRUIT}
CHARACTER_GROUPS = ('PlanCharacter1', 'PlanCharacter2', 'PlanCharacter3', 'PlanCharacter4')


def counted(needs) -> List[Need]:
    """The needs of the targets, without the experience of the next cap"""
    return [need for need in needs if need.part != 'next']


def percent(have, need):
    """
    Returns:
        int: 0 to 100, 100 for nothing needed
    """
    if need <= 0:
        return 100
    return int(100 * min(have, need) // need)


def stamina_progress(needs, price):
    """
    Args:
        needs (list[Need]): After allocate()
        price (dict[tuple, float]): Stamina of one unit of each item, farm.prices()

    Returns:
        tuple[int, int]: (stamina already there, stamina of the whole) of the items a stage gives
    """
    done, total = 0., 0.
    for need in needs:
        cost = price.get(need.item)
        if cost is None:
            continue
        done += (need.amount - need.short) * cost
        total += need.amount * cost
    return int(done), int(total)


def max_eta(values):
    """Maximum days among farmable needs; -1 propagates if any could not close within the horizon."""
    if not values:
        return 0
    if any(v < 0 for v in values):
        return -1
    return max(values)


def dashboard_values(plan, sources, days):
    """
    Args:
        plan (Plan):
        sources (list[Source]): The sources the days were counted with
        days (list[float]): farm.farm_days() of plan.needs

    Returns:
        dict[str, dict]: Dashboard group -> its fields: Progress, Eta and Value / Total
    """
    price = prices(sources)
    needs = counted(plan.needs)
    known = [(need, day) for need, day in zip(plan.needs, days) if need.part != 'next']
    out = {}
    # The whole plan
    done, total = stamina_progress(needs, price)
    farmable = [day for need, day in known if need.item in price]
    out['PlanOverall'] = {'Progress': percent(done, total), 'Eta': eta_text(max_eta(farmable))}
    # Items
    eta = item_days([n for n, _ in known], [d for _, d in known])
    for group, item in ITEM_GROUPS.items():
        need = sum(n.amount for n in needs if n.item == item)
        short = sum(n.short for n in needs if n.item == item)
        have = need - short
        out[group] = {'Progress': percent(have, need), 'Eta': eta_text(eta.get(item, 0)), 'Value': have,
                      'Total': need}
    # Characters, in the order they are served
    for index, group in enumerate(CHARACTER_GROUPS):
        if index >= len(plan.characters):
            out[group] = {'Progress': 0, 'Eta': '', 'Value': 0, 'Total': 0}
            continue
        state = plan.characters[index]
        own = [(n, d) for n, d in known if n.owner == state.name]
        done, total = stamina_progress([n for n, _ in own], price)
        days_left = [d for n, d in own if n.item in price]
        out[group] = {'Progress': percent(done, total),
                      'Eta': f'{state.name} {eta_text(max_eta(days_left))}',
                      'Value': state.level, 'Total': plan.target_level(index)}
    return out


def plan_lines(plan, days):
    """
    Returns:
        list[str]: The plan for the log, a line per need still short: '末音 level 角色经验 short 40980/40980, 1.2d'
    """
    lines = []
    for need, day in zip(plan.needs, days):
        if need.short > 0:
            lines.append(f'{need.text()}, {eta_text(day)}')
    return lines


def unfarmable(plan, sources) -> Dict[str, int]:
    """
    Returns:
        dict[str, int]: Name -> amount short of the items no stage of the stamina gives
    """
    price = prices(sources)
    out = {}
    for need in counted(plan.needs):
        if need.short > 0 and need.item not in price:
            name = item_text(need.item)
            out[name] = out.get(name, 0) + need.short
    return out


def locked_lines(plan, sources):
    """
    Returns:
        list[str]: What has to be opened first, a line per item short that no open difficulty gives:
            '角斗尖刺·耀: 无惧之战砧 III (locked, clear II first)'
    """
    lines = []
    for item in dict.fromkeys(need.item for need in counted(plan.needs) if need.short > 0):
        found = sources_of(item, sources)
        if found:
            text = locked_text(found[0]) if found[0].through else ''
        else:
            text = closed_text(item, plan.player_level)
        if text:
            lines.append(f'{item_text(item)}: {text}')
    return lines
