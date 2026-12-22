"""
Which duel to challenge next.

The duel map lists the duelists of a region level with a check on the beaten ones; the game opens it on the
lowest level with a duelist left (推荐训练家). Of the duelists not beaten there, the easiest stage first (lowest
recommended level), the bigger first win loot first among equal ones, and none that waits for a stronger deck
(DuelRecord.parked) or was not reached a short while ago (DuelRecord.away). A duelist the data does not place in a
map with a walk grid is left out. A level opens with the wins over every duelist of the one before: the ones left out
are what holds the region up, blocked_duelists() names them for the player.
"""
from module.ocr.keyword import normalize
from tasks.kiboduel.keywords import DuelStage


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
    return found


def tier_of(names):
    """
    The region level of a list of the duel map, from its duelists: the left column scrolls, the selected level
    sits at the top of it whichever it is.

    Args:
        names (list[str]): Duelist names as read

    Returns:
        int: The region level most of the names are duelists of, 0 if none
    """
    count = {}
    for name in names:
        target = normalize(name)
        for stage in DuelStage.instances.values():
            if stage.kind == 'region' and target and target in stage.keywords():
                count[(stage.area, stage.tier)] = count.get((stage.area, stage.tier), 0) + 1
    if not count:
        return 0
    return max(count, key=lambda k: (count[k], -k[1], -k[0]))[1]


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
