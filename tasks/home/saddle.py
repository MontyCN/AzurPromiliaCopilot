"""
Homestead mount saddle crafting planner (工作台 / 工作室, tab 冒险 '1009').

Automatically crafts missing mount saddles after Priority 1 (orders, weekly forging,
building construction) reservations, prioritizing flying mounts (owned kibos first),
then amphibious/water mounts, then ground mounts. Owned and locked recipes are cached
per config in `config/<config name>.saddles.json`.
"""
import time

from module.config.config_file import ConfigFile
from tasks.home.keywords import HomeSaddleRecipe

WORKBENCH_ID = 1000
WORKSHOP_ID = 2023
SADDLE_BUILDING_IDS = (WORKBENCH_ID, WORKSHOP_ID)
SADDLE_TAB = '1009'
# Re-check locked recipes after this many seconds (or sooner if HomeLevel increases)
SADDLE_LOCKED_TTL = 12 * 3600
# A saddle that lacked materials is looked at again when the stock known has what it lacked, or after this long
SADDLE_SHORT_TTL = 8 * 3600


def is_flying_saddle(recipe):
    """True if the mount supports true flight (`moveType` includes '2' or '6')."""
    parts = set(str(recipe.move_type or '').split('|'))
    return bool(parts & {'2', '6'})


def is_water_saddle(recipe):
    """True if the mount supports water travel (`moveType` includes '3')."""
    parts = set(str(recipe.move_type or '').split('|'))
    return '3' in parts


def saddle_priority_key(recipe, owned_kibos=()):
    """
    Universal crafting priority:
    1. True flying mounts (`moveType` 2 / 1|2 / 2|3 / 6) before non-flying mounts
    2. Kibos the player already owns in `KiboCodex` before unowned species
    3. Water / amphibious mounts before ground-only mounts
    4. Lower required player level / lower recipe id first
    """
    fly_rank = 0 if is_flying_saddle(recipe) else 1
    owned_rank = 0 if (recipe.kibo and recipe.kibo in owned_kibos) else 1
    water_rank = 0 if is_water_saddle(recipe) else 1
    return (fly_rank, owned_rank, water_rank, recipe.player_level or 0, recipe.id)


def load_owned_kibos(config):
    """Load collected kibo species IDs from `config/<config name>.codex.json` (empty set if absent)."""
    if config is None or getattr(config, 'is_template_config', False):
        return set()
    try:
        data = ConfigFile(config, 'codex').load()
        return {int(k) for k in (data.get('collected') or [])}
    except Exception:
        return set()


class SaddleRecord:
    """
    Persistent per-config cache of owned/crafted mount saddles and temporarily locked recipes.
    """

    def __init__(self, file, readonly=False):
        self.file = file
        self.readonly = readonly
        data = file.load() if (not readonly and file.exists()) else {}
        self.owned = set()
        for sid in (data.get('owned') or []):
            try:
                self.owned.add(int(sid))
            except (TypeError, ValueError):
                continue
        self.locked = {}
        for k, entry in (data.get('locked') or {}).items():
            try:
                rid = int(k)
                if isinstance(entry, dict):
                    self.locked[rid] = {
                        'home_level': int(entry.get('home_level', 0) or 0),
                        'time': int(entry.get('time', 0) or 0),
                    }
                else:
                    self.locked[rid] = {'home_level': int(entry or 0), 'time': 0}
            except (TypeError, ValueError):
                continue
        # Recipe id -> time of the look, [[table, id, needed]] of what it lacked, [] if that is not known by its id
        self.short = {}
        for k, entry in (data.get('short') or {}).items():
            try:
                self.short[int(k)] = (int(entry[0]), [(str(t), int(i), int(n)) for t, i, n in entry[1]])
            except (TypeError, ValueError, IndexError):
                continue
        self.time = int(data.get('time', 0) or 0)

    @classmethod
    def for_config(cls, config, folder=None):
        readonly = folder is None and bool(getattr(config, 'is_template_config', False))
        return cls(ConfigFile(config, 'saddles', folder=folder), readonly=readonly)

    def is_owned(self, saddle_id):
        return int(saddle_id) in self.owned

    def mark_owned(self, saddle_id, now=None):
        self.owned.add(int(saddle_id))
        self.time = int(time.time() if now is None else now)

    def mark_locked(self, recipe_id, home_level=0, now=None):
        ts = int(time.time() if now is None else now)
        self.locked[int(recipe_id)] = {'home_level': int(home_level or 0), 'time': ts}
        self.time = ts

    def clear_locked(self, recipe_id):
        self.locked.pop(int(recipe_id), None)

    def locked_recipes(self, home_level=0, now=None):
        """Return currently active locked recipe IDs (cleared on HomeLevel increase or TTL expiry)."""
        ts = int(time.time() if now is None else now)
        out = set()
        for rid, entry in self.locked.items():
            lv = entry.get('home_level', 0)
            at = entry.get('time', 0)
            if home_level > 0 and lv > 0 and home_level > lv:
                continue
            if at > 0 and ts - at >= SADDLE_LOCKED_TTL:
                continue
            out.add(rid)
        return out

    def mark_short(self, recipe_id, lacks, now=None):
        """
        Args:
            recipe_id (int):
            lacks (list[tuple[tuple[str, int] | None, int]]): (item, needed) of what the stock did not allow
            now (float):
        """
        known = [(*key, need) for key, need in lacks if key is not None]
        self.short[int(recipe_id)] = (int(time.time() if now is None else now),
                                      known if len(known) == len(lacks) else [])

    def waiting(self, free, now=None):
        """
        Args:
            free (callable): (table, id) -> amount in stock over what is reserved, None if it is not known
            now (float):

        Returns:
            set[int]: Recipes that lacked materials at the last look and still do, as far as the stock is known
        """
        now = int(time.time() if now is None else now)
        out = set()
        for recipe_id, (at, lacks) in self.short.items():
            if now - at >= SADDLE_SHORT_TTL:
                continue
            amounts = [(free((table, ident)), need) for table, ident, need in lacks]
            if amounts and all(amount is not None and amount >= need for amount, need in amounts):
                continue
            out.add(recipe_id)
        return out

    def save(self):
        if self.readonly:
            return
        self.file.save({
            'time': self.time,
            'owned': sorted(self.owned),
            'short': {str(k): [at, [list(lack) for lack in lacks]] for k, (at, lacks) in sorted(self.short.items())},
            'locked': {str(k): v for k, v in sorted(self.locked.items())},
        })


def saddle_candidates_for_building(building, record, owned_kibos=(), home_level=0, waiting=()):
    """
    Return unowned, unlocked `HomeSaddleRecipe` objects craftable at `building`, in priority order, without the ones
    `waiting` for materials (SaddleRecord.waiting()).
    """
    group = getattr(building, 'production_group', 0)
    if not group:
        return []
    locked = record.locked_recipes(home_level=home_level)
    out = [
        r for r in HomeSaddleRecipe.instances.values()
        if group in r.group and not record.is_owned(r.saddle) and r.id not in locked
        and r.id not in waiting
    ]
    out.sort(key=lambda r: saddle_priority_key(r, owned_kibos))
    return out


def saddle_buildings_needed(record, owned_kibos=(), home_level=0, unavailable_buildings=(),
                            workshop_present=False, waiting=()):
    """
    Decide which placed saddle building(s) (`工作台` 1000 and/or `工作室` 2023) still have pending
    saddles to craft. Only targets `工作室` when it is known placed so lower-level homesteads never
    waste a full 建筑管理 scan looking for an unbuilt Lv30 workshop.
    """
    from tasks.home.keywords import HomeBuilding

    out = []
    workshop = HomeBuilding.instances.get(WORKSHOP_ID)
    workbench = HomeBuilding.instances.get(WORKBENCH_ID)
    if workshop_present and workshop is not None and WORKSHOP_ID not in unavailable_buildings:
        if saddle_candidates_for_building(workshop, record, owned_kibos, home_level=home_level,
                                          waiting=waiting):
            out.append(workshop)
            return out
    if workbench is not None and WORKBENCH_ID not in unavailable_buildings:
        if saddle_candidates_for_building(workbench, record, owned_kibos, home_level=home_level,
                                          waiting=waiting):
            out.append(workbench)
    return out
