"""
The growth plan (养成规划): what the planned characters still need to reach their targets, from the game data and the
account state the Planner task reads. No device here: tasks/planner/scan.py reads, these functions decide.

Items are (table, id) like the refs of the game data, e.g. ('currency', 2) 尤尼, ('common_item', 1600031) 普通的灵粹.
Experience is one pool per target whatever item it comes in: EXP (characters and 灵子, the 星脉结晶) and FRUIT (kibo,
the 星语果), counted in experience points, so a stage dropping 4 纯澈 + 4 清莹 + 4 普通 gives EXP 10400.

The same plan serves three tasks: Planner writes it (config/<config>.planner.json), Dungeon farms what it lacks
(Dungeon.Stage = auto, tasks/planner/farm.py), Grow spends on its characters.
"""
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional, Tuple

from module.config.config_file import ConfigFile
from tasks.combat.keywords import CharacterKit
from tasks.grow.keywords import ExpItem, Gear, GearQuality, GrowLine, RuneBox, RuneRecipe, Soul, TalentRank
from tasks.planner.gear import gear_goals, gear_plan, is_carry

EXP = ('exp', 'hero_soul')
FRUIT = ('exp', 'kibo')
UNI = ('currency', 2)
# The parts of a character the plan raises, in the order a player raises them: the level gates the content and the
# 临阶 ranks, it is the most strength per stamina
PARTS = ('level', 'soul', 'gear', 'star', 'kibo', 'next')
# The order of Grow.GearOrder = guide, each a step of one of the PARTS: what gives the most strength for its cost comes
# first instead of one part to its end (灵子 70 -> 80 is 231 stamina for 4 % ATK, one gold ring +0 -> +8 is 150 stamina
# for 2.6 times its main stat). star_rank: the 星赐 rank a character is at and its 临阶; gear_*: gear_goals()
STEPS = ('level', 'star_rank', 'soul_first', 'gear_first', 'star', 'soul', 'gear_carry', 'kibo', 'gear')
# Steps behind those of every character, also in the custom plan that serves one character after the other
STEPS_LAST = ('gear',)
# Level of the step soul_first
SOUL_FIRST = 60
# The avatar's name on 详情 is the player's: it is never read into the plan, the avatar is this
AVATAR = '星临者'
# The groups of the characters of the custom plan, the first one is served first
PLANNER_SLOTS = ('PlannerCharacter1', 'PlannerCharacter2', 'PlannerCharacter3', 'PlannerCharacter4')
# Options of their Character besides the characters by name: nobody, the members of the current team, the avatar
SLOT_I18N = {
    'none': ('不规划', 'Not planned'),
    'team1': ('当前编队第 1 位', 'Current team, slot 1'),
    'team2': ('当前编队第 2 位', 'Current team, slot 2'),
    'team3': ('当前编队第 3 位', 'Current team, slot 3'),
    'avatar': ('星临者（主角）', 'Avatar (星临者)'),
}


def character_options():
    """
    Returns:
        list[str]: Options of PlannerCharacter*.Character: SLOT_I18N, then every character of the game data by its
            CharacterKit name, the avatar left out (it is 'avatar')
    """
    from tasks.combat.keywords import CharacterKit
    kits = sorted((k for k in CharacterKit.all() if k.cn != AVATAR), key=lambda k: k.id)
    return list(SLOT_I18N) + [k.name for k in kits]


def item_key(ref):
    """
    Args:
        ref: (table, id, ...) of the game data, or a plan item

    Returns:
        tuple: (table, id) of a game item, the experience pool of an experience item
    """
    table, ident = ref[0], ref[1]
    if table == 'common_item':
        exp = ExpItem.find_or_none(ident)
        if exp is not None:
            return EXP if exp.target == 'hero_soul' else FRUIT
    return table, ident


def item_amount(ref):
    """
    Args:
        ref: (table, id, amount) of the game data

    Returns:
        int: The amount in the unit of its plan item, the experience of an experience item
    """
    table, ident, amount = ref[0], ref[1], ref[2]
    if table == 'common_item':
        exp = ExpItem.find_or_none(ident)
        if exp is not None:
            return exp.exp * amount
    return amount


def item_text(item):
    """Name of a plan item for the log"""
    if item == EXP:
        return '角色经验'
    if item == FRUIT:
        return '奇波经验'
    from tasks.item.keywords import resolve_item
    keyword = resolve_item(item)
    return keyword.cn if keyword is not None else f'{item[0]}:{item[1]}'


def key_text(item):
    """'table:id' of a plan item, the key in the plan file"""
    return f'{item[0]}:{item[1]}'


def key_item(text):
    """Plan item of a 'table:id' key"""
    table, _, ident = text.partition(':')
    return table, int(ident) if ident.isdigit() else ident


"""
What is read
"""


@dataclass
class SoulState:
    """The 灵子 a character carries"""
    # Soul keyword id, 0 if its name was not read
    soul: int
    level: int
    exp: int
    # Highest level at its rank, "6 / 50"
    cap: int


@dataclass
class StarState:
    """The 星赐 rank of a character and whether each of its five runes is already slotted"""
    rank: int
    slotted: Tuple[bool, ...] = ()


@dataclass
class GearState:
    """One equipped piece of gear on a character"""
    slot: int
    # Gear keyword id, 0 if empty or unreadable
    gear: int
    level: int = 0
    # GearQuality id (1 新手 .. 5 传奇), 0 if unread
    quality: int = 0


@dataclass
class CharacterState:
    """A planned character as the screen shows it"""
    # CharacterKit cn, AVATAR for the avatar
    name: str
    level: int
    exp: int
    # Level of its kibo, 0 if none
    kibo: int = 0
    soul: Optional[SoulState] = None
    star: Optional[StarState] = None
    gear: Tuple[GearState, ...] = ()
    # HP with gear and 灵子 (详情), the weakest of the team is raised first
    hp: int = 0
    # Roster row where it was read, -1 if not in sight
    row: int = -1


@dataclass
class Targets:
    """What a character is raised to"""
    # Level to reach, 0 for the cap of the account's 星识等级
    level: int = 0
    # 灵子 to the highest level 星识等级 allows (with its breakthroughs)
    soul: bool = True
    # Equipped gear to each piece's max level
    gear: bool = True
    # 星赐 runes and 临阶 breakthroughs up to the character's target level
    star: bool = True
    # The kibo of the character to its cap
    kibo: bool = True
    # Experience of the levels of the next 星识 cap, ahead of time and after everything else
    next_cap: bool = True
    # Names of the squad it fights in, itself included, () if it is planned alone: who deals the damage, which set
    squad: Tuple[str, ...] = ()


"""
The bill
"""


@dataclass
class Need:
    """An amount of one item that one part of one character needs"""
    item: tuple
    amount: int
    # Character and part, e.g. '末音', 'level'
    owner: str
    part: str
    # Weight in the farming, 1 for the first need of the plan, lower further down
    weight: float = 1.0
    # Left to get after the bag, see allocate()
    short: int = 0

    def text(self):
        return f'{self.owner} {self.part} {item_text(self.item)} {self.short}/{self.amount}'


def level_cap(player_level, line=None):
    """
    Returns:
        int: Highest level a character (or kibo, with line=GrowLine.kibo()) reaches at this 星识等级
    """
    line = line or GrowLine.hero()
    return line.level_limit(player_level) if player_level else line.max_level


def next_level_cap(player_level, line=None):
    """
    Returns:
        int: The cap of the next 星识 step above the current cap, the current cap if there is none
    """
    line = line or GrowLine.hero()
    cap = level_cap(player_level, line)
    above = [step.player_level for step in line.levels if step.player_level > player_level]
    return line.level_limit(min(above)) if above else cap


def bill_level(state, target):
    """
    Args:
        state (CharacterState):
        target (int): Level to reach

    Returns:
        list[tuple[tuple, int]]: (item, amount): the experience and its 尤尼
    """
    line = GrowLine.hero()
    exp = line.exp_to(state.level, state.exp, target)
    if exp <= 0:
        return []
    uni = int(exp * line.gold_per_exp)
    return [(EXP, exp), (UNI, uni)] if uni > 0 else [(EXP, exp)]


def soul_target(soul, cap, player_level, goal=0):
    """
    The highest level a 灵子 reaches at this 星识等级, with the breakthroughs it allows.

    Args:
        soul (Soul):
        cap (int): Its cap now, "6 / 50"
        player_level (int): 星识等级
        goal (int): No further than this level, 0 for the highest

    Returns:
        tuple[int, int]: (level, 尤尼 of the breakthroughs on the way)
    """
    line = soul.line
    step = line.rank_of_cap(cap)
    if step is None:
        return min(cap, goal or cap), 0
    uni = 0
    for rank in line.ranks:
        if rank.rank < step.rank:
            continue
        # The breakthrough to the next rank: its cost, its 星识等级
        if not rank.cost or rank.player_level > player_level or (goal and cap >= goal):
            break
        uni += sum(amount for table, ident, amount in rank.cost if (table, ident) == UNI)
        cap = line.rank_cap(rank.rank + 1)
    return min(cap, goal or cap), uni


def bill_soul(state, player_level, goal=0):
    """
    Args:
        state (CharacterState):
        player_level (int): 星识等级
        goal (int): Level to stop at, 0 for the highest

    Returns:
        list[tuple[tuple, int]]: The experience of the 灵子 to its highest level, the 尤尼 of it and its breakthroughs
    """
    if state.soul is None or not state.soul.soul:
        return []
    soul = Soul.find(state.soul.soul)
    target, uni = soul_target(soul, state.soul.cap, player_level, goal)
    exp = soul.line.exp_to(state.soul.level, state.soul.exp, target)
    uni += int(exp * soul.line.gold_per_exp)
    out = []
    if exp > 0:
        out.append((EXP, exp))
    if uni > 0:
        out.append((UNI, uni))
    return out


def gear_quality_value(piece):
    """Share value from GearQuality (6000 新手 .. 10000 传奇) for a GearState"""
    quality = GearQuality.find_or_none(piece.quality) if piece.quality else None
    if quality is not None:
        return quality.value
    gear = Gear.find_or_none(piece.gear)
    if gear is not None:
        quality = GearQuality.find_or_none(gear.rarity + 1)
        if quality is not None:
            return quality.value
    return 0


def bill_gear(state, goals=None):
    """
    Costs to upgrade every equipped piece of gear to its max level (Gear.cost).

    Args:
        state (CharacterState):
        goals (dict[int, int]): Slot -> level to stop at, a slot that is not in it is left as it is; None for the
            highest level of every piece

    Returns:
        list[tuple[tuple, int]]: (material / 尤尼, amount), summed over all equipped pieces
    """
    if not state.gear:
        return []
    totals = {}
    pieces = sorted(
        (p for p in state.gear if p.gear),
        key=lambda p: (-gear_quality_value(p), p.slot),
    )
    for piece in pieces:
        gear = Gear.find_or_none(piece.gear)
        if gear is None or (goals is not None and piece.slot not in goals):
            continue
        for ref_item, amount in gear.cost(piece.level, goals and goals[piece.slot]).items():
            if amount > 0:
                key = item_key(ref_item)
                totals[key] = totals.get(key, 0) + amount
    return list(totals.items())


def bill_star(state, target_level, one_rank=False):
    """
    Costs of unslotted 星赐 runes and 临阶 breakthroughs from `state.star.rank` up to the highest rank whose
    level requirement `rank.level` is at most `target_level`; `one_rank`: only the rank it is at and the 临阶 out of it.

    Returns:
        list[tuple[tuple, int]]: (rune / element particle / boss material / 尤尼, amount)
    """
    if state.star is None or state.star.rank <= 0:
        return []
    kit = CharacterKit.find_or_none(state.name)
    if kit is None:
        return []
    ranks = TalentRank.of(kit.id)
    if not ranks:
        return []
    by_rank = {r.rank: r for r in ranks}
    totals = {}

    def add(ref, count=1):
        if len(ref) == 3:
            if not ref[2] or ref[2] <= 0:
                return
            key = item_key(ref)
            amount = item_amount(ref) * count
        else:
            key = ref
            amount = count
        if amount > 0:
            totals[key] = totals.get(key, 0) + amount

    for rank_step in ranks:
        if rank_step.rank < state.star.rank:
            continue
        if rank_step.rank > state.star.rank and rank_step.level > target_level:
            break
        for index, rune in enumerate(rank_step.rune_keywords):
            if rank_step.rank == state.star.rank and index < len(state.star.slotted) and state.star.slotted[index]:
                continue
            add(('common_item', rune.item), 1)
            if rune.uni > 0:
                add(UNI, rune.uni)
            for mat in rune.cost:
                add(mat)
        next_step = by_rank.get(rank_step.rank + 1)
        if next_step is None or not rank_step.cost or next_step.level > target_level:
            break
        for mat in rank_step.cost:
            add(mat)
        if one_rank:
            break
    return list(totals.items())


def bill_kibo(state, player_level):
    """
    Returns:
        list[tuple[tuple, int]]: The experience of the kibo to its cap and any 尤尼 it asks
    """
    if not state.kibo:
        return []
    line = GrowLine.kibo()
    exp = line.exp_to(state.kibo, 0, level_cap(player_level, line))
    if exp <= 0:
        return []
    out = [(FRUIT, exp)]
    uni = int(exp * line.gold_per_exp)
    if uni > 0:
        out.append((UNI, uni))
    return out


def character_bill(state, targets, player_level):
    """
    Args:
        state (CharacterState):
        targets (Targets):
        player_level (int): 星识等级

    Returns:
        dict[str, list[tuple[tuple, int]]]: part -> (item, amount)
    """
    cap = level_cap(player_level)
    level = targets.level or cap
    hero_line = GrowLine.hero()
    bill = {'level': bill_level(state, level)}
    if targets.soul:
        bill['soul'] = bill_soul(state, player_level)
    if targets.gear:
        bill['gear'] = bill_gear(state)
    if targets.star:
        bill['star'] = bill_star(state, level)
    if targets.kibo:
        bill['kibo'] = bill_kibo(state, player_level)
    if targets.next_cap and not targets.level:
        # From the cap to the next one, the levels below the cap are the part 'level'
        upper = next_level_cap(player_level)
        start = max(state.level, cap)
        exp = hero_line.exp_to(start, state.exp if start == state.level else 0, upper)
        if exp > 0:
            uni = int(exp * hero_line.gold_per_exp)
            bill['next'] = [(EXP, exp), (UNI, uni)] if uni > 0 else [(EXP, exp)]
    return {part: items for part, items in bill.items() if items}


def bill_rest(bill, *done):
    """
    Returns:
        list[tuple[tuple, int]]: What is left of a bill after the parts of it that come first
    """
    left = dict(bill)
    for part in done:
        for item, amount in part:
            left[item] = left.get(item, 0) - amount
    return [(item, amount) for item, amount in left.items() if amount > 0]


def character_steps(state, targets, player_level):
    """
    character_bill() in the STEPS of the guides. Gear the plan of the character replaces (tasks/planner/gear.py) is not
    raised to its end, so the sum is at most that of the bill.

    Returns:
        dict[str, tuple[str, list[tuple[tuple, int]]]]: step of STEPS or 'next' -> (part, what it adds to the steps
            before it)
    """
    bill = character_bill(state, targets, player_level)
    steps = {'level': ('level', bill.get('level')), 'kibo': ('kibo', bill.get('kibo')),
             'next': ('next', bill.get('next'))}
    if 'soul' in bill:
        first = bill_soul(state, player_level, SOUL_FIRST) if state.soul.level < SOUL_FIRST else []
        steps['soul_first'] = 'soul', first
        steps['soul'] = 'soul', bill_rest(bill['soul'], first)
    if 'star' in bill:
        rank = bill_star(state, targets.level or level_cap(player_level), one_rank=True)
        steps['star_rank'] = 'star', rank
        steps['star'] = 'star', bill_rest(bill['star'], rank)
    if 'gear' in bill:
        first, carry, rest = gear_goals(state.gear, gear_plan(state.name, targets.squad, player_level),
                                        is_carry(state.name, targets.squad))
        first, carry = bill_gear(state, first), bill_gear(state, dict(first, **carry))
        steps['gear_first'] = 'gear', first
        steps['gear_carry'] = 'gear', bill_rest(carry, first)
        steps['gear'] = 'gear', bill_rest(bill_gear(state, rest), carry)
    return {step: (part, items) for step, (part, items) in steps.items() if items}


"""
The plan
"""

# Weight of a need behind the one before it: the farming closes the first needs first, a stage that closes a later
# need fully is still worth less than one that closes the first one
WEIGHT_DECAY = 0.5
# The experience of the next cap waits behind everything else
WEIGHT_NEXT = 0.05


def order_needs(bills, mode):
    """
    Put the needs of the characters in the order they are served and weight them.

    Args:
        bills (list[tuple[str, dict[str, list]]]): (character, its bill) in the order of the characters
        mode (str): 'auto': part first, then the characters (the team levels before anyone's gear), 'custom': the
            character first, the order the user set

    Returns:
        list[Need]:
    """
    groups = []
    for rank, (owner, bill) in enumerate(bills):
        for part, items in bill.items():
            order = (PARTS.index(part), rank) if mode == 'auto' else (rank, PARTS.index(part))
            if part == 'next':
                order = (len(PARTS), rank)
            groups.append((order, owner, part, items))
    return weigh(groups)


def order_steps(steps, mode, carries=()):
    """
    order_needs() for the steps of the guides.

    Args:
        steps (list[tuple[str, dict[str, tuple[str, list]]]]): (character, its character_steps()) in the order of the
            characters
        mode (str): 'auto': step first, then the characters, 'custom': the character first
        carries (iterable[str]): Damage dealers, their gear before that of the others in the auto plan

    Returns:
        list[Need]:
    """
    groups = []
    for rank, (owner, own) in enumerate(steps):
        for step, (part, items) in own.items():
            if step == 'next':
                order = (2, 0, 0, rank)
            elif mode == 'auto':
                order = (0, STEPS.index(step), int(part == 'gear' and owner not in carries), rank)
            else:
                order = (int(step in STEPS_LAST), rank, STEPS.index(step), 0)
            groups.append((order, owner, part, items))
    return weigh(groups)


def weigh(groups):
    """
    Args:
        groups (list[tuple[tuple, str, str, list]]): (order, character, part, its items)

    Returns:
        list[Need]: In their order, each group worth less than the one before it
    """
    groups = sorted(groups, key=lambda g: g[0])
    needs = []
    weight = 1.0
    for _, owner, part, items in groups:
        for item, amount in items:
            if amount > 0:
                needs.append(Need(item=item, amount=int(amount), owner=owner, part=part,
                                  weight=WEIGHT_NEXT * weight if part == 'next' else weight))
        weight *= WEIGHT_DECAY
    return needs


def _rune_box_index():
    index: Dict[tuple, List[Tuple[RuneBox, int]]] = {}
    for box in RuneBox.instances.values():
        if box.use_type != 3:
            continue
        for t, ident, qty in box.contents:
            if qty and qty > 0:
                index.setdefault((t, ident), []).append((box, qty))
    return index


def _consume_item(left, item, amount, box_index, stack=()):
    """
    Consume up to `amount` of `item` from `left`: direct stock first, then selectable RuneBox (`use_type == 3`),
    then upward RuneRecipe crafting from lower-tier runes.
    """
    direct = min(left.get(item, 0), amount)
    if direct:
        left[item] = left.get(item, 0) - direct
    used = direct
    if used >= amount or item[0] != 'common_item':
        return used

    for box, yield_qty in box_index.get(item, ()):
        box_key = ('common_item', box.id)
        have_boxes = left.get(box_key, 0)
        if have_boxes <= 0:
            continue
        need_boxes = (amount - used + yield_qty - 1) // yield_qty
        take_boxes = min(have_boxes, need_boxes)
        if take_boxes > 0:
            left[box_key] = have_boxes - take_boxes
            gained = take_boxes * yield_qty
            if used + gained > amount:
                left[item] = left.get(item, 0) + (used + gained - amount)
                used = amount
            else:
                used += gained
        if used >= amount:
            return used

    ident = item[1]
    recipe = RuneRecipe.find_or_none(ident)
    if recipe is not None and recipe.materials and ident not in stack:
        while used < amount:
            trial = dict(left)
            ok = True
            for t, mat_id, mat_qty in recipe.materials:
                if not mat_qty:
                    continue
                if _consume_item(trial, (t, mat_id), mat_qty, box_index, stack + (ident,)) < mat_qty:
                    ok = False
                    break
            if not ok:
                break
            left.clear()
            left.update(trial)
            used += 1
    return used


def allocate(needs, stock):
    """
    Give the bag (including selectable RuneBox and upward RuneRecipe crafting) to the needs in their order: what is
    left of each need is `short`.

    Args:
        needs (list[Need]):
        stock (dict[tuple, int]): Item -> amount owned (above the reserves)

    Returns:
        list[Need]: The same needs
    """
    left = dict(stock)
    box_index = _rune_box_index()
    for need in needs:
        used = _consume_item(left, need.item, need.amount, box_index)
        need.short = need.amount - used
    return needs


@dataclass
class PlanRow:
    """One item of the plan, for the dashboard"""
    item: tuple
    have: int
    need: int
    # Days of farming until it is there, -1 if no stage gives it
    eta: float = -1

    @property
    def short(self):
        return max(self.need - self.have, 0)


@dataclass
class Plan:
    """What the Planner read and decided, saved for Dungeon and Grow"""
    # Unix time of the read
    time: int = 0
    player_level: int = 0
    mode: str = 'auto'
    characters: List[CharacterState] = field(default_factory=list)
    # The targets of the characters, in their order
    targets: List[Targets] = field(default_factory=list)
    needs: List[Need] = field(default_factory=list)
    stock: Dict[tuple, int] = field(default_factory=dict)
    # The bag was not read to its end: `stock` is the one of the last full read, but for the 尤尼 and the particles
    partial: bool = False

    def rows(self):
        """
        Returns:
            dict[tuple, PlanRow]: Item -> have / need of the whole plan
        """
        rows = {}
        for need in self.needs:
            row = rows.get(need.item)
            if row is None:
                row = rows[need.item] = PlanRow(item=need.item, have=self.stock.get(need.item, 0), need=0)
            row.need += need.amount
        return rows

    def shortfall(self):
        """
        Returns:
            dict[tuple, int]: Item -> amount still to get
        """
        out = {}
        for need in self.needs:
            if need.short > 0:
                out[need.item] = out.get(need.item, 0) + need.short
        return out

    def to_json(self):
        return {
            'time': self.time,
            'player_level': self.player_level,
            'mode': self.mode,
            'characters': [asdict(c) for c in self.characters],
            'targets': [asdict(t) for t in self.targets],
            'needs': [dict(asdict(n), item=key_text(n.item)) for n in self.needs],
            'stock': {key_text(item): amount for item, amount in self.stock.items()},
            'partial': self.partial,
        }

    @classmethod
    def from_json(cls, data):
        """
        Args:
            data (dict): As to_json() wrote it, {} for none

        Returns:
            Plan:
        """
        characters = []
        for c in data.get('characters', []):
            soul = c.get('soul')
            star = c.get('star')
            gear = c.get('gear') or ()
            characters.append(CharacterState(**dict(
                c,
                soul=SoulState(**soul) if soul else None,
                star=StarState(rank=star['rank'], slotted=tuple(star.get('slotted', ()))) if star else None,
                gear=tuple(GearState(**g) for g in gear),
            )))
        targets = [Targets(**dict(t, squad=tuple(t.get('squad', ())))) for t in data.get('targets', [])]
        needs = [Need(**dict(n, item=key_item(n['item']))) for n in data.get('needs', [])]
        stock = {key_item(k): v for k, v in data.get('stock', {}).items()}
        return cls(time=data.get('time', 0), player_level=data.get('player_level', 0), mode=data.get('mode', 'auto'),
                   characters=characters, targets=targets, needs=needs, stock=stock,
                   partial=data.get('partial', False))

    def target_level(self, index):
        """
        Returns:
            int: The level the character of this index is raised to
        """
        targets = self.targets[index] if index < len(self.targets) else Targets()
        return targets.level or level_cap(self.player_level)

    def take(self, item, amount):
        """
        Count drops against the needs in their order, e.g. the claims of a stage since the read.

        Args:
            item (tuple): Plan item
            amount (int):
        """
        for need in self.needs:
            if amount <= 0:
                break
            if need.item == item and need.short > 0:
                used = min(need.short, amount)
                need.short -= used
                amount -= used
        self.stock[item] = self.stock.get(item, 0) + amount


def plan_needs(states, targets, player_level, mode, stock, order='all'):
    """
    Args:
        states (list[CharacterState]): Planned characters in the order they are served
        targets (list[Targets]): Their targets
        player_level (int): 星识等级
        mode (str): 'auto' or 'custom', see order_needs()
        stock (dict[tuple, int]): Items owned above the reserves
        order (str): Grow.GearOrder, 'guide' for the STEPS of the guides, 'all' for one part to its end after the other

    Returns:
        list[Need]: Ordered, weighted and allocated
    """
    if order == 'guide':
        steps = [(state.name, character_steps(state, target, player_level)) for state, target in zip(states, targets)]
        carries = [state.name for state, target in zip(states, targets) if is_carry(state.name, target.squad)]
        return allocate(order_steps(steps, mode, carries), stock)
    bills = [(state.name, character_bill(state, target, player_level)) for state, target in zip(states, targets)]
    return allocate(order_needs(bills, mode), stock)


def auto_order(states):
    """
    The order of the auto plan: the weakest first, the lowest level, then the lowest HP, then the roster.

    Args:
        states (list[CharacterState]):

    Returns:
        list[CharacterState]:
    """
    return sorted(states, key=lambda s: (s.level, s.hp or 0, s.row))


def level_text(state, targets, player_level):
    """'末音 Lv54->60' for the log"""
    target = targets.level or level_cap(player_level)
    return f'{state.name} Lv{state.level}->{target}'


def stock_text(stock: Dict[Tuple, int]):
    return {item_text(item): amount for item, amount in stock.items()}


def plan_file(config):
    """config/<config>.planner.json"""
    return ConfigFile(config, 'planner')


def plan_load(config):
    """
    Returns:
        Plan | None: The plan the Planner saved last, None if there is none
    """
    file = plan_file(config)
    if config.is_template_config or not file.exists():
        return None
    data = file.load()
    return Plan.from_json(data) if data else None


def plan_save(config, plan):
    if config.is_template_config:
        return
    plan_file(config).save(plan.to_json())
