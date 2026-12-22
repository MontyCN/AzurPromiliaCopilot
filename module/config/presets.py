"""
30-second onboarding presets for AzurPromiliaCopilot (APC).

Applies curated, player-facing task schedules and safety options while strictly
forbidding mutations to device credentials, notification secrets, or currency /
gacha spending settings.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

from alasio.logger import logger

_MISSING = object()

# Every task that is on in a fresh config is in the casual preset too, so no preset turns a default off.
# Chest runs here in its daily mode only (the respawning field chests: the weekly 开启10个野外随机宝箱)
CASUAL_TASKS: Tuple[str, ...] = (
    'DataUpdate',
    'Freebies',
    'DailyQuest',
    'BattlePass',
    'Shop',
    'Home',
    'HomeCook',
    'HomeMill',
    'HomeHatch',
    'HomeProduce',
    'Dungeon',
    'Weekly',
    'Crisis',
    'Planner',
    'KiboPlanner',
    'BagBox',
    'Affinity',
    'KiboCodex',
    'KiboDuel',
    'KiboCatch',
    'KiboRare',
    'Chest',
    'MainQuestClear',
    'Oculus',
    'Training',
)

FULL_AUTO_EXTRA_TASKS: Tuple[str, ...] = (
    'Explore',
    'WorldExplore',
    'Gather',
)

SHINY_HUNTER_EXTRA_TASKS: Tuple[str, ...] = (
    'Stroll',
)
# Switched on by no preset. The first two switch it off as before, the shiny hunt leaves it as the player set it
FIELD_BOSS_TASKS: Tuple[str, ...] = (
    'WorldFight',
)

FULL_AUTO_TASKS: Tuple[str, ...] = CASUAL_TASKS + FULL_AUTO_EXTRA_TASKS
SHINY_HUNTER_TASKS: Tuple[str, ...] = FULL_AUTO_TASKS + SHINY_HUNTER_EXTRA_TASKS

# Tasks that presets must NEVER touch: device connection, cloud login, notifications,
# static restart schedulers, redemption codes, or currency-spending exchanges
FORBIDDEN_TASKS = frozenset({
    'Device',
    'Alas',
    'Dashboard',
    'RestartDevice',
    'RestartGame',
    'DeviceCheck',
    'CloudLogin',
    'PresetApply',
    'Notify',
    'DailyReport',
    'FeedbackPack',
    'ExploreReset',
    'SpecialExchange',
    'Redeem',
})

# Groups that presets must NEVER mutate (credentials, serials, OnePush, shop spenders)
FORBIDDEN_GROUPS = frozenset({
    'Emulator',
    'EmulatorInfo',
    'Error',
    'Optimization',
    'Game',
    'CloudGame',
    'ShopCrisis',
    'ShopDusk',
    'ShopStarTrack',
    'ShopShiny',
    'ShopEvent',
    'SpecialExchange',
    'Redeem',
    'PresetApply',
    'Notify',
    'DailyReport',
    'ExploreReset',
})

# Case-insensitive arg name fragments that are strictly off-limits for presets
FORBIDDEN_ARG_FRAGMENTS: Tuple[str, ...] = (
    'serial',
    'onepush',
    'secret',
    'token',
    'password',
    'passwd',
    'cookie',
    'credential',
    'auth',
    'cdk',
    'apikey',
    'api_key',
    'gacha',
    'soulchoice',
    'weeklyspend',
    'coinreserve',
    'dailyspend',
    'buyseeds',
    'shellreserve',
    'packagename',
    'browserpath',
    'customurl',
)


@dataclass(frozen=True)
class PresetSpec:
    """Validated onboarding preset definition."""
    key: str
    name: str
    description: str
    enable_tasks: Tuple[str, ...]
    disable_tasks: Tuple[str, ...]
    options: Tuple[Tuple[str, str, str, Any], ...] = ()


# Not in any preset: Grow spends experience materials and 尤尼, the owner's rule keeps it opt-in. The default tasks
# offer 140 daily activity points and 100 is the cap, its three level-ups (20 each) only matter when some fail
GROW_HINT = ('养成默认关闭：不开它，默认任务通常也能拿满每日 100 点活跃。'
             '开启后每天各升一次角色 / 灵子 / 奇波等级（各 20 点），会消耗经验材料与尤尼，'
             '需要时在「养成与规划 → 养成」开启。')

# The catch card of the presets without the farm: the codex gaps and the weekly 星结20只, in short runs
CODEX_CATCH = (
    ('KiboCatch', 'KiboCatch', 'Mode', 'codex'),
    ('KiboCatch', 'KiboCatch', 'TimeLimit', 20),
)
# The farm of a night: an hour at a time, so the other tasks still get the device, until the cards above the
# reserve are used up or 200 kibo are caught. FarmAction stays 'catch': every kibo met is caught by 星结卡, shinies
# included; 'hunt' attacks what it reads as plain and is not proven live
FARM_CATCH = (
    ('KiboCatch', 'KiboCatch', 'Mode', 'farm'),
    ('KiboCatch', 'KiboCatch', 'FarmAction', 'catch'),
    ('KiboCatch', 'KiboCatch', 'TimeLimit', 60),
    ('KiboCatch', 'KiboCatch', 'FarmCount', 200),
)
# Value of the species choice that leaves KiboCatch.FarmSpecies as it is
KEEP_SPECIES = 'keep'

PRESETS: Dict[str, PresetSpec] = {
    'casual': PresetSpec(
        key='casual',
        name='佛系清日常',
        description='自动清理每日与每周基础日常：领福利、清日常与游记、逛商店、家园收菜做饭孵蛋与生产订单材料、清体力委托、周本、危机讨伐、奇波对决、每天星结几只野生奇波（凑满游记周常星结20只），'
                    '每天开一轮刷新的野外宝箱（周常开启10个野外随机宝箱），轻松省心。' + GROW_HINT,
        enable_tasks=CASUAL_TASKS,
        disable_tasks=FULL_AUTO_EXTRA_TASKS + SHINY_HUNTER_EXTRA_TASKS + FIELD_BOSS_TASKS,
        options=(
            ('Chest', 'Chest', 'DailyOnly', True),
            *CODEX_CATCH,
        ),
    ),
    'full_auto': PresetSpec(
        key='full_auto',
        name='全自动长草',
        description='在佛系清日常的基础上开启大世界探索、激活传送点、全部野外宝箱与自动采集，'
                    '适合长时间托管持续囤积资源。' + GROW_HINT,
        enable_tasks=FULL_AUTO_TASKS,
        disable_tasks=SHINY_HUNTER_EXTRA_TASKS + FIELD_BOSS_TASKS,
        options=(
            ('Chest', 'Chest', 'DailyOnly', False),
            *CODEX_CATCH,
        ),
    ),
    'shiny_hunter': PresetSpec(
        key='shiny_hunter',
        name='通宵刷闪与刷奇波',
        description='在全自动长草的基础上，把星结奇波切到定点刷种：整晚反复去目标奇波的刷新点，'
                    '遇到的全部用星结卡收服，异色也在内，绝不攻击异色；每次 60 分钟，每天最多 200 只。'
                    '需要足够的星结卡，用到只剩保留数量就停，家园做出新卡再继续。'
                    '刷种时认不准是不是特殊奇波的野外奇波和营地只用卡、不攻击，被打就跑开；'
                    '路线上的首领要先打残才能抓，打不打由「奇波系统 → 特殊奇波」决定。'
                    '同时开启全图逛街，野外头目保持你自己的设置。' + GROW_HINT,
        enable_tasks=SHINY_HUNTER_TASKS,
        disable_tasks=(),
        options=(
            ('Chest', 'Chest', 'DailyOnly', False),
            *FARM_CATCH,
            ('KiboCatch', 'KiboCatch', 'ShinyBossAction', 'abort'),
        ),
    ),
}


def validate_preset_change(task: str, group: str, arg: str, value: Any) -> None:
    """
    Ensure a single preset mutation never touches sensitive or spending-related fields.

    Raises:
        ValueError: If the target key violates safety rules
    """
    if task in FORBIDDEN_TASKS:
        raise ValueError(f'Preset may not modify forbidden task: {task}.{group}.{arg}')
    if group in FORBIDDEN_GROUPS:
        raise ValueError(f'Preset may not modify forbidden group: {task}.{group}.{arg}')
    lower_arg = arg.lower()
    for fragment in FORBIDDEN_ARG_FRAGMENTS:
        if fragment in lower_arg:
            raise ValueError(f'Preset may not modify sensitive arg: {task}.{group}.{arg}')
    if group == 'Scheduler' and arg == 'Enable' and not isinstance(value, bool):
        raise ValueError(f'Scheduler.Enable must be bool, got {value!r} for {task}')


def preset_farms(preset_name: str) -> bool:
    """
    Returns:
        bool: True if the preset switches the farm mode of KiboCatch on, the only one with a use for a species
    """
    return ('KiboCatch', 'KiboCatch', 'Mode', 'farm') in PRESETS[preset_name].options


def preset_changes(preset_name: str, species: str = KEEP_SPECIES) -> Dict[Tuple[str, str, str], Any]:
    """
    Expand a preset into an ordered mapping of (task, group, arg) -> target value,
    running safety validation on every entry.

    Args:
        preset_name (str): Key in PRESETS
        species (str): Value of KiboCatch.FarmSpecies for a preset that farms, KEEP_SPECIES for the one set there
    """
    spec = PRESETS.get(preset_name)
    if spec is None:
        raise ValueError(f'Unknown preset {preset_name!r}, expected one of {sorted(PRESETS)}')

    changes: Dict[Tuple[str, str, str], Any] = {}
    for task in spec.enable_tasks:
        validate_preset_change(task, 'Scheduler', 'Enable', True)
        changes[(task, 'Scheduler', 'Enable')] = True
    for task in spec.disable_tasks:
        validate_preset_change(task, 'Scheduler', 'Enable', False)
        changes[(task, 'Scheduler', 'Enable')] = False
    for task, group, arg, value in spec.options:
        validate_preset_change(task, group, arg, value)
        changes[(task, group, arg)] = value
    if species != KEEP_SPECIES and preset_farms(preset_name):
        validate_preset_change('KiboCatch', 'KiboCatch', 'FarmSpecies', species)
        changes[('KiboCatch', 'KiboCatch', 'FarmSpecies')] = species
    return changes


def list_presets() -> List[Dict[str, Any]]:
    """Return player-facing Chinese metadata for all onboarding presets."""
    return [
        {
            'key': spec.key,
            'name': spec.name,
            'description': spec.description,
            'enable_tasks': list(spec.enable_tasks),
            'disable_tasks': list(spec.disable_tasks),
        }
        for spec in PRESETS.values()
    ]


def apply_preset(config, preset_name: str, dry_run: bool = False,
                 species: str = KEEP_SPECIES) -> Dict[str, Dict[str, Any]]:
    """
    Apply an onboarding preset to `config` and return the exact diff of changed keys.

    Args:
        config (Config): Target APC config instance
        preset_name (str): Key in PRESETS ('casual', 'full_auto', 'shiny_hunter')
        dry_run (bool): When True, compute and return the diff without modifying `config`
        species (str): Target of a preset that farms, see preset_changes()

    Returns:
        dict[str, dict[str, Any]]: Mapping of 'Task.Group.Arg' -> {'old': old_value, 'new': new_value}
            containing only keys whose value actually changes
    """
    changes = preset_changes(preset_name, species)

    # Validate every target task/group exists in task index when available
    mod = getattr(config, 'mod', None)
    task_index = mod.task_index_data() if mod is not None and hasattr(mod, 'task_index_data') else None

    pending: List[Tuple[str, str, str, Any, Any]] = []
    for (task, group, arg), target in changes.items():
        if task_index is not None:
            task_ref = task_index.get(task)
            if task_ref is None or group not in task_ref.group:
                raise ValueError(f'Preset key not in task index: {task}.{group}.{arg}')
        old = config.cross_get(task, group, arg, default=_MISSING)
        if old is _MISSING:
            raise ValueError(f'Preset key not found in config: {task}.{group}.{arg}')
        if old != target:
            pending.append((task, group, arg, old, target))

    diff: Dict[str, Dict[str, Any]] = {
        f'{task}.{group}.{arg}': {'old': old, 'new': target}
        for task, group, arg, old, target in pending
    }

    if dry_run or not pending:
        return diff

    spec = PRESETS[preset_name]
    logger.info(f'Applying preset "{spec.key}" ({spec.name}): {len(pending)} keys changed')
    batch_set = getattr(config, 'batch_set', None)
    if callable(batch_set):
        with batch_set():
            for task, group, arg, _old, target in pending:
                config.cross_set(task, group, arg, target)
    else:
        for task, group, arg, _old, target in pending:
            config.cross_set(task, group, arg, target)
    return diff
