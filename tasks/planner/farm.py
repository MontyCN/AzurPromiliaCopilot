"""
Where the plan's items come from and what the stamina goes to: the stages of 日常委托 at the difficulty the team
fights, with what one claim gives (DailyStage.rewards, the chest the game shows: 银光闪闪 II gave its 15500 尤尼 live),
and the weekly bosses of 往厄残影 for the time to the targets. Dungeon.Stage = auto asks farm_next().

Every claim goes where it closes the most of what the plan lacks, weighted by the order of the needs
(model.Need.weight): an item is worth the stamina of its cheapest stage, so a stage whose whole drop is needed scores
1 per stamina at the weight of its need, and the first needs of the plan are closed before the later ones.
"""
from dataclasses import dataclass, replace
from typing import Dict, List, Tuple

from tasks.dungeon.keywords import DailyDungeon
from tasks.grow.content import unlock_player_level
from tasks.planner.model import item_amount, item_key, item_text

ROMAN = ('I', 'II', 'III', 'IV', 'V', 'VI')
# Stamina regenerated a day, 1 per 6 minutes
STAMINA_DAY = 240
# Days the time to the targets is counted for at most
HORIZON = 365


@dataclass(frozen=True)
class Source:
    """A stage at a difficulty, and what one claim of it gives in plan items"""
    stage: object
    difficulty: int
    # Stamina of one claim
    cost: int
    drops: Tuple[Tuple[tuple, int], ...]
    # Gear keyword ids dropped randomly by 武备获取 (DailyStage.gear)
    gear: Tuple[int, ...] = ()
    # The open difficulty to clear first where this one is still locked, 0 for an open one. cost has the claims of all
    # the difficulties on the way
    through: int = 0

    @property
    def text(self):
        return f'{self.stage.cn} {ROMAN[self.difficulty - 1]}'

    @property
    def fight(self):
        """The difficulty to fight now, 1 is I"""
        return self.through or self.difficulty

    def drop(self, item):
        return dict(self.drops).get(item, 0)


def source_of(stage, difficulty):
    """
    Args:
        stage (DailyDungeon | WeeklyBoss):
        difficulty (int): 1 is I

    Returns:
        Source: What one claim gives (fixed rewards + DailyStage.gear metadata)
    """
    step = stage.stage(difficulty)
    drops = {}
    for ref in step.rewards:
        if ref[2] is None or ref[2] <= 0:
            continue
        item = item_key(ref)
        drops[item] = drops.get(item, 0) + item_amount(ref)
    cost = getattr(step, 'stamina', 0) or sum(amount for table, ident, amount in getattr(step, 'cost', ())
                                              if (table, ident) == ('currency', 3))
    gear = tuple(getattr(step, 'gear', ()))
    return Source(stage=stage, difficulty=difficulty, cost=cost, drops=tuple(drops.items()), gear=gear)


def fight_difficulty(stage, player_level, difficulty='highest', cap=None, top=None):
    """
    The difficulty the Dungeon task fights a stage at: the configured one, at most the highest one 星识等级 opens and
    the catalog showed open (a difficulty also needs the one before it cleared), below those the team lost.

    Args:
        stage (DailyDungeon):
        player_level (int): 星识等级
        difficulty (str): Dungeon.Difficulty, 'highest' or I .. VI
        cap (int | None): The highest one to try after lost fights, 0 for none (TierMemory.cap)
        top (int | None): The highest one open on the catalog, None if it was not looked at yet (TierMemory.opened)

    Returns:
        int | None: 1 is I, None if 星识等级 opens none or every one was lost
    """
    opened = [d for d in stage.difficulties if unlock_player_level(stage.stage(d).unlock) <= player_level]
    if not opened:
        if player_level > 0 or not stage.difficulties:
            return None
        opened = [min(stage.difficulties)]
    if difficulty != 'highest':
        wanted = ROMAN.index(difficulty) + 1
        opened = [d for d in opened if d <= wanted] or opened[:1]
    if cap is not None:
        opened = [d for d in opened if d <= cap]
    if top is not None:
        opened = [d for d in opened if d <= top]
    return opened[-1] if opened else None


def stage_opened(tiers, stage, player_level):
    """
    Args:
        tiers (TierMemory):
        stage (DailyDungeon):
        player_level (int): 星识等级

    Returns:
        int | None: As TierMemory.opened()
    """
    unlocks = {d: unlock_player_level(stage.stage(d).unlock) for d in stage.difficulties}
    return tiers.opened(f'dungeon:{stage.id}', player_level, unlocks)


def locked_sources(stage, player_level, difficulty, cap, level):
    """
    Args:
        stage (DailyDungeon):
        player_level, difficulty, cap: As fight_difficulty()
        level (int): The highest open difficulty, from fight_difficulty()

    Returns:
        list[Source]: The difficulties above it that only wait for the ones below them to be cleared
    """
    out = []
    cost = 0
    for d in range(level, (fight_difficulty(stage, player_level, difficulty, cap) or level) + 1):
        source = source_of(stage, d)
        cost += source.cost
        if d > level:
            out.append(replace(source, cost=cost, through=level))
    return out


def daily_sources(player_level, difficulty='highest', cap=None, top=None, way=None):
    """
    Args:
        player_level (int): 星识等级
        difficulty (str): Dungeon.Difficulty
        cap (callable): DailyDungeon -> cap of fight_difficulty(), None for no limit
        top (callable): DailyDungeon -> top of fight_difficulty(), None if nothing is known of the catalog
        way (callable): DailyDungeon -> if a clear of its highest open difficulty can open the next one

    Returns:
        list[Source]: Every stage of 日常委托 at the difficulty it would be fought (plus the highest unlocked lower
            difficulty for any lower-tier material that ceases dropping at `level`, e.g. `普通的灵粹` on `千锤百炼 II`
            and `·烁` on `首领挑战 I`), in the order of the catalog. Then the locked ones (Source.through), with only
            what no open difficulty gives
    """
    out = []
    locked = []
    for stage in sorted(DailyDungeon.all(), key=lambda d: (d.tab_keyword.sort, d.sort)):
        stage_cap = cap(stage) if cap else None
        level = fight_difficulty(stage, player_level, difficulty, stage_cap, top(stage) if top else None)
        if level is None:
            continue
        if way is None or way(stage):
            locked += locked_sources(stage, player_level, difficulty, stage_cap, level)
        top_src = source_of(stage, level)
        out.append(top_src)
        covered = {item for item, amt in top_src.drops if amt > 0}
        opened = [
            d for d in stage.difficulties
            if d < level and (player_level <= 0 or unlock_player_level(stage.stage(d).unlock) <= player_level)
        ]
        for d in reversed(opened):
            src = source_of(stage, d)
            new_items = {item for item, amt in src.drops if amt > 0} - covered
            if new_items:
                out.append(src)
                covered |= new_items
    given = set(prices(out))
    for source in locked:
        drops = tuple((item, amount) for item, amount in source.drops if amount > 0 and item not in given)
        if drops:
            out.append(replace(source, drops=drops))
    return out


def locked_text(source):
    """
    Returns:
        str: '无惧之战砧 III (locked, clear II first)'
    """
    if not source.through:
        return source.text
    return f'{source.text} (locked, clear {ROMAN[source.through - 1]} first)'


def closed_text(item, player_level):
    """
    Args:
        item (tuple):
        player_level (int): 星识等级

    Returns:
        str: The easiest difficulty of 日常委托 that gives an item no stage of the plan gives, and what it waits for:
            '无惧之战砧 V (星识等级 60)'. '' if none gives it
    """
    found = [(d, source_of(stage, d)) for stage in DailyDungeon.all() for d in stage.difficulties]
    found = [(d, source) for d, source in found if source.drop(item) > 0]
    if not found:
        return ''
    d, source = min(found, key=lambda row: (row[0], row[1].stage.sort))
    needed = unlock_player_level(source.stage.stage(d).unlock)
    return f'{source.text} ({f"星识等级 {needed}" if needed > player_level else "not open"})'


def prices(sources):
    """
    Returns:
        dict[tuple, float]: Item -> stamina one unit of it costs at its cheapest source
    """
    out = {}
    for source in sources:
        for item, amount in source.drops:
            if amount > 0:
                price = source.cost / amount
                if price < out.get(item, float('inf')):
                    out[item] = price
    return out


def closes(source, needs):
    """
    Args:
        source (Source):
        needs (list[Need]): In their order

    Returns:
        list[tuple[Need, int]]: The needs one claim closes and by how much, the first ones first
    """
    left = dict(source.drops)
    out = []
    for need in needs:
        if need.short <= 0:
            continue
        amount = min(left.get(need.item, 0), need.short)
        if amount > 0:
            out.append((need, amount))
            left[need.item] -= amount
    return out


# Sequential gear enhancement essences (普通的灵粹 -> 凝聚 -> 涌动 -> 萦光 -> 幻彩): higher tiers cannot be spent while
# equipped gear is still gated on a lower tier
GEAR_ESSENCE_IDS = (1600031, 1600032, 1600033, 1600034, 1600035)


def _prereq_factor(need, short_items):
    """Decay higher-tier gear essences while any lower-tier prerequisite essence is still short in `needs`."""
    item = need.item
    if isinstance(item, tuple) and len(item) == 2 and item[0] == 'common_item' and item[1] in GEAR_ESSENCE_IDS:
        lower_short = sum(1 for eid in GEAR_ESSENCE_IDS if eid < item[1] and ('common_item', eid) in short_items)
        if lower_short:
            return 0.4 ** lower_short
    return 1.0


def score(source, needs, price):
    """
    Returns:
        float: The needs one claim closes, in stamina of their cheapest stage and weighted, per stamina it costs
    """
    if source.cost <= 0:
        return 0.
    short_items = {n.item for n in needs if n.short > 0}
    return (
        sum(
            amount * price[need.item] * need.weight * _prereq_factor(need, short_items)
            for need, amount in closes(source, needs)
        )
        / source.cost
    )


def best_source(sources, needs, price=None):
    """
    Returns:
        tuple[Source, float] | None: The source whose claim is worth the most, the first of the catalog on a tie,
            None if no source gives anything the needs lack
    """
    if price is None:
        price = prices(sources)
    best = None
    for source in sources:
        value = score(source, needs, price)
        # In parts of the value: the weights of a long plan go down to 1e-8
        if value > 0 and (best is None or value > best[1] * (1 + 1e-9)):
            best = (source, value)
    return best


def claim(source, needs, times=1):
    """Count claims of a source against the needs"""
    for _ in range(times):
        for need, amount in closes(source, needs):
            need.short -= amount


def copy_needs(needs):
    return [replace(need) for need in needs]


def farm_next(sources, needs, stamina, limit=0):
    """
    The source to farm now and how many claims it stays the best for.

    Args:
        sources (list[Source]):
        needs (list[Need]): Not changed
        stamina (int): Stamina to spend, the claims are counted until it runs out
        limit (int): At most this many claims, 0 for no limit

    Returns:
        tuple[Source, int, list[tuple[Need, int]]] | None: The source, its claims, and what its first claim closes;
            None if no source gives anything the needs lack
    """
    needs = copy_needs(needs)
    price = prices(sources)
    found = best_source(sources, needs, price)
    if found is None:
        return None
    source = found[0]
    # As they are before the claims below
    first = [(replace(need), amount) for need, amount in closes(source, needs)]
    runs = 0
    while stamina >= source.cost and (not limit or runs < limit):
        found = best_source(sources, needs, price)
        if found is None or found[0] != source:
            break
        claim(source, needs)
        stamina -= source.cost
        runs += 1
    return source, max(runs, 1), first


def farm_days(sources, needs, stamina_day=STAMINA_DAY, weekly=(), horizon=HORIZON):
    """
    Days of farming until each need is closed: the daily stamina claim after claim to the best source, the weekly
    claims at the start of each week.

    Args:
        sources (list[Source]): Daily sources
        needs (list[Need]): Not changed
        stamina_day (int): Stamina a day for the daily sources
        weekly (list[tuple[Source, int]]): Sources claimed a number of times each week (往厄残影, the weekly runs of
            the battle pass), their stamina already out of stamina_day
        horizon (int): Days counted at most

    Returns:
        list[float]: Days of each need in the order of the needs, 0 if the bag covers it, -1 if no source gives it or
            not within the horizon
    """
    needs = copy_needs(needs)
    days = [0. if need.short <= 0 else -1. for need in needs]
    price = prices(list(sources) + [s for s, _ in weekly])

    def settle(now):
        for index, need in enumerate(needs):
            if need.short <= 0 and days[index] < 0:
                days[index] = round(now, 1)

    for day in range(horizon):
        for source, times in weekly:
            if day % 7 == 0:
                claim(source, needs, times)
        settle(day)
        if all(need.short <= 0 for need in needs):
            break
        budget = stamina_day
        while True:
            found = best_source(sources, needs, price)
            if found is None or found[0].cost > budget:
                break
            source = found[0]
            claim(source, needs)
            budget -= source.cost
            settle(day + (stamina_day - budget) / stamina_day)
        # Nothing short that a source gives: the rest never comes
        if not any(need.short > 0 and need.item in price for need in needs):
            break
    return days


def eta_text(days):
    """'2.3d', '0d', '-' for none"""
    if days < 0:
        return '-'
    return f'{days:g}d'


def need_reason(source, first):
    """
    Args:
        source (Source):
        first (list[tuple[Need, int]]): What its first claim closes

    Returns:
        str: '结晶萃取 III: 末音 level 角色经验 short 41000 (10400 a claim)'
    """
    parts = [f'{need.owner} {need.part} {item_text(need.item)} short {need.short} ({amount} a claim)'
             for need, amount in first[:3]]
    return f'{locked_text(source)}: ' + '; '.join(parts)


def item_days(needs, days):
    """
    Returns:
        dict[tuple, float]: Item -> days until all its needs are closed, -1 if one has no source
    """
    out: Dict[tuple, float] = {}
    for need, day in zip(needs, days):
        if day < 0:
            out[need.item] = -1
        elif out.get(need.item, 0) >= 0:
            out[need.item] = max(out.get(need.item, 0), day)
    return out


def sources_of(item, sources) -> List[Source]:
    """Sources that drop an item, the cheapest first"""
    found = [s for s in sources if s.drop(item) > 0]
    return sorted(found, key=lambda s: s.cost / s.drop(item))
