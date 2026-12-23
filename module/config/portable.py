"""Versioned APC preference snapshots. No profile, account or device I/O."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from alasio.logger import logger

from module.config.redirect import KIBO_PLANNER_SLOT_GROUPS, REDIRECT_GROUPS, REDIRECT_SWITCH

_FORMAT = 'apc-config'
_VERSION = 1
_ROOT = Path(__file__).resolve().parent

# Only reviewed preference groups are portable. A task may also own invisible
# counters and records, and even a visible card can contain dashboard values.
# New fields in the groups below still need a supported, bounded control type.
_GROUPS = {
    'Dungeon', 'StaminaPotion', 'Weekly', 'Crisis', 'Abyss', 'WorldFight',
    'WorldExplore', 'MountFeed', 'Chest', 'Gather', 'Explore', 'Stroll',
    'Grow', 'Planner', *(f'PlannerCharacter{i}' for i in range(1, 5)),
    'KiboPlanner', *KIBO_PLANNER_SLOT_GROUPS, 'KiboCatch', 'KiboCollect', 'KiboRare', 'KiboDuel',
    'Home', 'HomeCollect', 'HomeFarm', 'HomeBuild', 'HomeFeed', 'HomeLabour',
    'HomeForge', 'HomeOrder', 'HomeCook', 'HomeHatch', 'HomeProduce',
    'Freebies', 'ShopCrisis', 'ShopDusk', 'ShopStarTrack', 'ShopShiny', 'ShopEvent',
    'SpecialExchange', 'StoryQuest', 'SideQuest',
    'MainQuestClear', 'WorldTrial', 'ParticleFarm', 'BagBox', 'KiboGrow', 'KiboSkill', 'Affinity',
    'HomeFruitTree', 'HomeRanch', 'HomeTech', 'HomeTotem', 'HomeMill', 'WorldShop',
    'DailyReport', 'EventSim',
}
# What a scheduled task shows and an export leaves out, each with its reason. tests/config/test_portable.py fails for
# a new card or field that is neither portable, nor listed here, nor a record (a group with a Time)
_LOCAL_GROUPS = {
    # Would let a file switch on the release of kibo; its scheduler switch stays local too
    'KiboBox',
    # The gift codes typed and what the account got for them
    'Redeem',
    # Its one choice opens a box the account gets once a season: nobody's file picks for the player
    'BattlePass',
}
_LOCAL_ARGS = {
    # Acts on the records of this profile, once
    ('WorldExplore', 'ResetRegions'), ('Chest', 'ResetRegions'),
    # No file decides that a 异色 boss is touched
    ('KiboCatch', 'ShinyBossAction'), ('WorldFight', 'ShinyBossAction'),
    # What happens to a special kibo, and the cards it may cost, is each player's own choice
    *(('SpecialKibo', arg) for arg in ('OffColor', 'Flash', 'StarColor', 'Rare', 'RareRate', 'Card', 'CardReserve',
                                       'Unproven')),
    # Keeps the kibo that are on the ranch of this account now, once
    ('HomeRanch', 'KeepCurrent'),
    # Opens an event before the story it comes after: the player's own choice on each account
    ('EventSim', 'EarlyUnlock'),
    # A plan that will spend and sell by itself: only the player switches it on, on this PC
    ('HomeLoop', 'Mode'),
    # Where the main story of this account stands, and a switch for one try of its step
    ('StoryQuest', 'Status'), ('StoryQuest', 'TryAgain'),
    # Where the messages of this player go; the switches of the events travel
    ('Notify', 'Channel'), ('Notify', 'Key'), ('Notify', 'Target'),
}
# Cards the exports of v0.4.11 and older left out while the switch of their task was in the file. Such a file must
# not switch the task on: the player set limits there (coin reserves, ...) and would get the defaults without a word
_LATE_CARDS = {
    'MainQuestClear': ('MainQuestClear',), 'WorldTrial': ('WorldTrial',), 'ParticleFarm': ('ParticleFarm',),
    'BagBox': ('BagBox',), 'KiboGrow': ('KiboGrow',), 'KiboSkill': ('KiboSkill',), 'Affinity': ('Affinity',),
    'HomeMill': ('HomeMill',), 'WorldShop': ('WorldShop',),
    'Home': ('HomeFruitTree', 'HomeRanch', 'HomeTech', 'HomeTotem'),
}
_CONTROLS = {'checkbox', 'select', 'secondary-select', 'filter-order', 'input-int'}
_GRID = ('WorldExplore', 'WorldExplore', 'PuzzleGridOrder')
_TOOLS = {'GameSettings', 'TeamSet', 'PresetApply', 'Notify'}
_TEAM_NAMES = {'Squad1', 'Squad2', 'Squad3', 'Exclude'}
_RANCH = ('Home', 'HomeRanch', 'Protected')
# Free text that names things of the game only, checked name by name. One unknown name keeps the whole card local:
# half a squad or half a list of protected kibo does something else than the player asked for
_NAME_FIELDS = {('TeamSet', 'TeamSet', arg) for arg in _TEAM_NAMES} | {_RANCH}


@lru_cache(maxsize=1)
def _declarations() -> dict:
    """Read the generated form declarations, following each field's storage key."""
    declarations = {}
    index = json.loads((_ROOT / '_index/config.index.json').read_text(encoding='utf-8'))
    for domain in index.values():
        cards = json.loads((_ROOT / domain['file']).read_text(encoding='utf-8'))
        for card in cards.values():
            for name, fields in card.items():
                if name == '_info':
                    continue
                for field in fields.values():
                    if not isinstance(field, dict) or 'task' not in field:
                        continue
                    key = field['task'], field['group'], field['arg']
                    declarations[key] = field
    return declarations


def _scheduled() -> set:
    return {
        task for (task, group, arg), field in _declarations().items()
        if (group, arg, field['dt']) == ('Scheduler', 'Enable', 'enable')
    }


@lru_cache(maxsize=1)
def _schema() -> dict:
    """The declarations of the portable fields."""
    declarations = _declarations()
    # Stroll is both a tool and a scheduled task. Other one-off tools, device
    # settings, cloud sessions, launch paths and static schedulers stay local.
    scheduled = _scheduled()
    # Enabling the box organizer can implicitly enable a release policy already
    # present in the destination, even when AutoRelease itself isn't imported.
    scheduled.discard('KiboBox')
    portable = {}
    for key, field in declarations.items():
        task, group, arg = key
        if task == group and task in _TOOLS:
            if (group, arg) in _LOCAL_ARGS:
                continue
            if field['dt'] in _CONTROLS or (task == 'TeamSet' and arg in _TEAM_NAMES):
                portable[key] = field
            continue
        if task not in scheduled:
            continue
        if (group, arg) == ('Scheduler', 'Enable') or key in (_GRID, _RANCH):
            portable[key] = field
        elif group in _GROUPS and field['dt'] in _CONTROLS and (group, arg) not in _LOCAL_ARGS:
            portable[key] = field
    return portable


def _team_names(arg, value):
    """Use exact catalog aliases only. OCR's unknown-name avatar fallback would leak private text."""
    if not value.strip():
        return ''
    from tasks.combat.keywords import CharacterKit
    from tasks.tool.team_plan import SQUAD_SIZE

    aliases = {
        alias: kit.cn
        for kit in CharacterKit.all()
        for alias in (kit.cn, kit.jp, kit.en, kit.name) if alias
    }
    # Same separators as tasks.tool.team.parse_names. Store only canonical names
    # since TeamSet matches the entered name against a roster keyed by kit.cn.
    names = [aliases.get(part.strip()) for part in re.split('[,，、]', value) if part.strip()]
    if (not names or not all(names) or len(set(names)) != len(names)
            or (arg != 'Exclude' and len(names) > SQUAD_SIZE)):
        raise ValueError('Invalid team preference')
    return ','.join(names)


def _ranch_names(value):
    """The same entries as tasks.home.ranch.ranch_protected() reads, by the CN name of the species."""
    from tasks.home.ranch import PROTECT_COUNT, PROTECT_SPLIT
    from tasks.kibo.keywords import KiboSpecies

    names = []
    for part in filter(None, (part.strip() for part in PROTECT_SPLIT.split(value))):
        match = PROTECT_COUNT.match(part)
        name, count = (match.group(1).strip(), int(match.group(2))) if match else (part, None)
        species = KiboSpecies.find_or_none(name)
        if species is None:
            raise ValueError('Invalid ranch preference')
        names.append(species.cn if count is None else f'{species.cn} x{count}')
    return '\n'.join(names)


def _upgrade(key, value):
    """Handle pre-select values from the same migrations as config.redirect."""
    if key == ('WorldExplore', 'WorldExplore', 'MinigameMode') and (value is False or value == 'False'):
        return 'off'
    if not isinstance(value, str):
        return value
    if key == ('KiboCatch', 'KiboCatch', 'FarmSpecies') and not value.startswith('KiboSpecies_'):
        from tasks.kibo.farm import resolve_species

        if 0 < len(value) <= 64:
            species = resolve_species(value)
            if species is not None:
                return species.name
    if key[0] == 'KiboPlanner' and key[1] in KIBO_PLANNER_SLOT_GROUPS and key[2] == 'TargetDna':
        from tasks.kibo_planner.catalog import resolve_dna_filter

        # A legacy free-text filter may have multiple terms. Never lose an
        # unrecognized term by silently turning the whole filter into [].
        terms = re.findall(r'[^>|,，、\s]+', value)
        if (value.strip() and not terms) or len(terms) > len(_schema()[key]['option']):
            raise ValueError
        names = []
        for term in terms:
            if len(term) > 64:
                raise ValueError
            _, ids = resolve_dna_filter(term)
            if not ids:
                raise ValueError
            names.extend(f'KiboDna_{ident}' for ident in ids)
        return names
    return value


def _checked(key, field, value):
    try:
        value = _upgrade(key, value)
    except ValueError:
        raise ValueError('Invalid legacy preference') from None
    kind = field['dt']
    if kind in ('enable', 'checkbox'):
        if type(value) is bool:
            return value
    elif kind == 'input-int':
        if type(value) is int and field['ge'] <= value <= field['le']:
            return value
    elif kind in ('select', 'secondary-select'):
        if kind == 'secondary-select':
            options = (item for choices in field['option_dict'].values() for item in choices)
        else:
            options = field['option']
        # In particular True must not select the integer option 1.
        if type(value) is type(field['value']) and value in options:
            return value
    elif kind == 'filter-order' and isinstance(value, list):
        options = field['option']
        if len(value) <= len(options) and all(isinstance(item, str) and item in options for item in value):
            if len(set(value)) == len(value):
                return list(value)
    elif key == _GRID and isinstance(value, str):
        elements = re.findall(r'[^,，\s]+', value)
        if not value.strip():
            return field['value']
        # A manually populated grid can have fewer than nine slots.
        if elements and len(set(elements)) == len(elements) and set(elements).issubset(field['value'].split(',')):
            return ','.join(elements)
    elif key[0] == 'TeamSet' and key[2] in _TEAM_NAMES and isinstance(value, str):
        return _team_names(key[2], value)
    elif key == _RANCH and isinstance(value, str):
        return _ranch_names(value)
    # Only include a trusted, generated key. Values can contain private text.
    raise ValueError(f'Invalid preference {".".join(key)}')


def _key(task, group, arg):
    new_task = REDIRECT_GROUPS.get((task, group))
    if new_task is not None:
        return new_task, 'Scheduler' if arg == REDIRECT_SWITCH else group, arg
    return task, group, arg


def export_document(rows: dict[tuple[str, str], dict]) -> dict:
    """Snapshot all portable values, including defaults absent in a sparse DB."""
    settings = {}
    local = set()
    legacy = {
        _key(task, group, arg): value
        for (task, group), args in rows.items() if (task, group) in REDIRECT_GROUPS
        for arg, value in args.items()
    }
    for key, field in _schema().items():
        task, group, arg = key
        if (task, group) in local:
            continue
        values = rows.get((task, group), {})
        value = values.get(arg, legacy.get(key, field['value']))
        if field['dt'] == 'filter-order' and isinstance(value, tuple):
            value = list(value)
        try:
            value = _checked(key, field, value)
        except ValueError:
            if key == _GRID:
                # Typed by hand and no order of the nine elements: this one stays here, the others go
                continue
            if key not in _NAME_FIELDS:
                raise
            # Keep the whole card local. A partial custom lineup can cause
            # TeamSet to fall back to a different automatically planned squad.
            local.add((task, group))
            settings.get(task, {}).pop(group, None)
            if not settings.get(task, True):
                del settings[task]
            continue
        settings.setdefault(task, {}).setdefault(group, {})[arg] = value
    return {'format': _FORMAT, 'version': _VERSION, 'settings': settings}


def _renamed(settings):
    """
    The same change as config.redirect for a file of v0.4.13 or older: Crisis.Runs became DailyRuns, which counts with
    KeyUse 'fixed' only. A file has the defaults too, so 1, the default of Runs, is no choice of the player.
    """
    args = settings.get('Crisis', {}).get('Crisis') if isinstance(settings, dict) \
        and isinstance(settings.get('Crisis', {}), dict) else None
    if not isinstance(args, dict) or 'Runs' not in args or {'DailyRuns', 'KeyUse'} & set(args):
        return settings
    args = dict(args)
    runs = args.pop('Runs')
    if runs != 1:
        args.update(DailyRuns=runs, KeyUse='fixed')
    return {**settings, 'Crisis': {**settings['Crisis'], 'Crisis': args}}


def _entries(mapping):
    if not isinstance(mapping, dict) or not all(isinstance(name, str) and name for name in mapping):
        raise ValueError('Invalid preference structure')
    return mapping.items()


def import_document(document: dict) -> tuple[dict[tuple[str, str], dict], int]:
    """Return a sparse merge and the number of obsolete or local-only fields."""
    if (not isinstance(document, dict) or set(document) != {'format', 'version', 'settings'}
            or document['format'] != _FORMAT or type(document['version']) is not int
            or document['version'] != _VERSION):
        raise ValueError('Invalid APC configuration document')

    schema = _schema()
    rows = {}
    skipped = 0
    for task, groups in _entries(_renamed(document['settings'])):
        for group, args in _entries(groups):
            for arg, value in _entries(args):
                key = _key(task, group, arg)
                field = schema.get(key)
                if field is None:
                    skipped += 1
                    continue
                target = rows.setdefault(key[:2], {})
                if arg in target:
                    raise ValueError('Duplicate preference after migration')
                target[arg] = _checked(key, field, value)
    for task, cards in _LATE_CARDS.items():
        if rows.get((task, 'Scheduler'), {}).get('Enable') is not True:
            continue
        missing = [group for group in cards if (task, group) not in rows]
        if missing:
            logger.warning(f'Import: {task} keeps its present switch, the file has no settings for {missing}')
            del rows[task, 'Scheduler']
            skipped += 1
    return rows, skipped
