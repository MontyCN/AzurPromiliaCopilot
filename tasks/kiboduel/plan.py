"""
Which duel to challenge next.

The duel map lists the duelists of a region level with a check on the beaten ones; the game opens it on the
lowest level with a duelist left (推荐训练家). Of the duelists not beaten there, the easiest stage first (lowest
recommended level), the bigger first win loot first among equal ones, and none that waits for a stronger deck
(DuelRecord.parked) or was not reached a short while ago (DuelRecord.away). A duelist the data does not place in a
map with a walk grid is left out. A level opens with the wins over every duelist of the one before: the ones left out
are what holds the region up, blocked_duelists() names them for the player. After some levels the next one also takes
a side quest (强者对决, a duel against a master), gate_quests() names it.
"""
import math
import re

from module.ocr.keyword import normalize
from tasks.kiboduel.keywords import DuelArea, DuelQuestStage, DuelStage

# Metres a second of a duelist who walks from point to point, and the seconds he stands at each at most
WALKER_SPEED = 1.
WALKER_STAND = 25
# A way this many times the distance goes round a ledge or a wall
WALKER_DETOUR = 1.25


# What the row of a duelist says before the name, CN and JP (world_interact 34), normalised
ROW_HEAD = re.compile(r'^(?:奇波对.|キ.ファイト)')


def one_off(a, b):
    """
    Returns:
        bool: If one character is another one, missing or too many between two texts that differ
    """
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), len(a))
    return a[i:] == b[i + 1:] if len(a) < len(b) else a[i + 1:] == b[i + 1:]


def near_name(text, stages):
    """
    Names of two or three characters, some of them rare: 媞菈 was read as 媞拉 58 times out of 59 on her row (CN 12-24),
    and she was left out as not found while standing in front of the character.

    Args:
        text (str): A duelist name as read
        stages (iterable[DuelStage | DuelQuestStage]): Those it may be

    Returns:
        str: The CN name of the duelist it is: exactly, the only one with one character off, or the longest name in
            it. '' if none is
    """
    text, stages = normalize(text), list(stages)
    if not text:
        return ''
    for match in (str.__eq__, one_off):
        names = {stage.cn for stage in stages if any(match(text, word) for word in stage.keywords())}
        if len(names) == 1:
            return names.pop()
    inside = [(len(word), stage.cn) for stage in stages for word in stage.keywords() if word in text]
    return max(inside)[1] if inside else ''


def is_row_of(text, stage):
    """
    Args:
        text (str): The row of a duelist as read: 奇波对决·<name>
        stage (DuelStage):

    Returns:
        bool: If it is his, of all duelists of the game, those of the quests too (テララ is not ティラ)
    """
    everyone = [*DuelStage.instances.values(), *DuelQuestStage.instances.values()]
    return near_name(ROW_HEAD.sub('', normalize(text)), everyone) == stage.cn


def stage_of(name, tier):
    """
    Args:
        name (str): Duelist name as read on the duel map
        tier (int): Region level of the list

    Returns:
        DuelStage | None: His region challenge at that level
    """
    target = normalize(name)
    if not target:
        return None
    stages = [s for s in DuelStage.instances.values() if s.kind == 'region' and s.tier == tier]
    for stage in stages:
        if target in stage.keywords():
            return stage
    # OCR may drop or misread a character of a 2-4 character name
    found = DuelStage.find_ocr(name, candidates=stages)
    if found is None:
        near = near_name(name, stages)
        found = next((stage for stage in stages if stage.cn == near), None)
    return found


def level_of(names):
    """
    The region and its level of a list of the duel map, from its duelists: the left column scrolls, the selected level
    sits at the top of it whichever it is.

    Args:
        names (list[str]): Duelist names as read

    Returns:
        tuple[int, int]: (area, region level) most of the names are duelists of, (0, 0) if none
    """
    lists = {}
    for stage in DuelStage.instances.values():
        if stage.kind == 'region':
            lists.setdefault((stage.area, stage.tier, stage.plane), []).append(stage)
    targets = [target for target in map(normalize, names) if target]
    best = {}
    for (area, tier, _), stages in lists.items():
        count = sum(any(target in s.keywords() for s in stages) for target in targets)
        if count:
            # The lists of level VIII are short ones of duelists of I and II again: the list that is whole
            score = (count, count == len(stages) == len(targets), -tier, -area)
            best[score] = area, tier
    return best[max(best)] if best else (0, 0)


def tier_of(names):
    """
    Returns:
        int: The region level most of the names are duelists of, 0 if none
    """
    return level_of(names)[1]


def gate_quests(looked):
    """
    Args:
        looked (list[tuple[int, list[tuple[str, bool]]]]): (tier, rows) of each duel map list. A region level may have
            duelists on two maps (新芽山谷 Ⅷ: four there, three in 夏露露村)

    Returns:
        list[DuelArea]: The region levels whose duelists are all beaten and whose next level waits for a side quest:
            the duel map goes on to the next level by itself once it is open
    """
    beaten = {}
    for _, rows in looked:
        beaten.setdefault(level_of([name for name, _ in rows]), []).extend(won for _, won in rows)
    out = []
    for gate in DuelArea.instances.values():
        won = beaten.get((gate.area, gate.level), [])
        total = sum(s.kind == 'region' and (s.area, s.tier) == (gate.area, gate.level)
                    for s in DuelStage.instances.values())
        if gate.quest and all(won) and len(won) >= total:
            out.append(gate)
    return out


def gate_final(gate):
    """
    Returns:
        bool: If no duelists are at the level the quest of a gate opens (Ⅹ): the duel map does not tell if it is done
    """
    return not any(s.kind == 'region' and (s.area, s.tier) == (gate.area, gate.level + 1)
                   for s in DuelStage.instances.values())


def gates_opened(looked):
    """
    Args:
        looked (list[tuple[int, list[tuple[str, bool]]]]): (tier, rows) of each duel map list

    Returns:
        list[DuelArea]: The region levels whose quest is done, their region was seen at a higher level
    """
    levels = [level_of([name for name, _ in rows]) for _, rows in looked if rows]
    return [gate for gate in DuelArea.instances.values()
            if gate.quest and any(area == gate.area and level > gate.level for area, level in levels)]


def walker_round(stage):
    """
    Args:
        stage (DuelStage): One who walks from point to point

    Returns:
        int: Seconds until he has been at each of his points once
    """
    points = stage.positions
    way = sum(math.dist(a, b) for a, b in zip(points, points[1:] + points[:1]))
    return math.ceil(way / WALKER_SPEED + len(points) * WALKER_STAND)


def walker_points(stage, walk):
    """
    Args:
        stage (DuelStage): One who walks from point to point
        walk (WalkGrid | None): Walk grid of his plane

    Returns:
        list[tuple[tuple[float, float], float]]: (position, height) of his points, the ones to wait at first: on the
            same ground as another of them, not cut off by a ledge, and with one level only
    """
    points = list(zip(stage.positions, stage.heights))
    if walk is None:
        return points

    def rank(point):
        (position, height), ways = point, []
        for other, y in points:
            if other != position:
                way = [position, *walk.plan(position, other, heights=(height, y)).points]
                length = sum(math.dist(a, b) for a, b in zip(way, way[1:]))
                ways.append(length / math.dist(position, other) if len(way) > 1 else math.inf)
        mesh = walk.mesh
        levels = {round(float(mesh.height(tri, position))) for tri in mesh.candidates(position)
                  if mesh.contains(tri, position)} if mesh is not None else ()
        return min(ways, default=1.) > WALKER_DETOUR, len(levels) > 1
    return sorted(points, key=rank)


def on_plane(names, plane):
    """
    Args:
        names (list[str]): Duelist names of a list of the duel map
        plane (int): Map plane of the area shown

    Returns:
        bool: If it is the list of that area: most of the names are duelists who stand there
    """
    area, tier = level_of(names)
    there = sum(any(s.kind == 'region' and (s.area, s.tier, s.plane) == (area, tier, plane)
                    and normalize(name) in s.keywords() for s in DuelStage.instances.values()) for name in names)
    return there * 2 > len(names)


def choose_stage(rows, tier, record, now=None, skip=()):
    """
    Args:
        rows (list[tuple[str, bool]]): (name, beaten) of the duel map list
        tier (int): Region level of the list
        record (DuelRecord):
        now (float): Unix time
        skip (Iterable[int]): Stage ids left out, e.g. a duelist not found in this run

    Returns:
        DuelStage | None:
    """
    candidates = []
    for name, beaten in rows:
        if beaten:
            continue
        stage = stage_of(name, tier)
        if (stage is None or not stage.plane or stage.id in skip or record.parked(stage, now)
                or record.away(stage, now)):
            continue
        candidates.append(stage)
    if not candidates:
        return None
    return min(candidates, key=lambda s: (s.recommend_level, -s.region_exp, -s.kibo_exp, s.id))


def blocked_duelists(rows, tier, record, now=None):
    """
    The duelists that hold a region level up when choose_stage() has none left.

    Args:
        rows (list[tuple[str, bool]]): (name, beaten) of the duel map list
        tier (int): Region level of the list
        record (DuelRecord):
        now (float): Unix time

    Returns:
        list[tuple[str, str]]: (name, reason) per duelist not beaten: 'lost', 'away', 'unknown' (no place in the
            data), '' if nothing keeps him from being challenged
    """
    blocked = []
    for name, beaten in rows:
        if beaten:
            continue
        stage = stage_of(name, tier)
        if stage is None or not stage.plane:
            reason = 'unknown'
        elif record.parked(stage, now):
            reason = 'lost'
        elif record.away(stage, now):
            reason = 'away'
        else:
            reason = ''
        blocked.append((stage.cn if stage is not None else name, reason))
    return blocked
