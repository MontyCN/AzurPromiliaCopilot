"""
Alasio Tool task for applying 30-second onboarding presets from the GUI or CLI.

Runs completely offline (no ADB / CloudWeb device connection) and strictly delegates
all mutations to `module.config.presets.apply_preset`, guaranteeing that device
credentials, notification secrets, and currency / gacha spending settings are never
modified.
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

from alasio.base.scheduler.task_entry import alasio_task
from alasio.logger import logger

from module.base.base import ModuleBase
from module.config.config import Config
from module.config.presets import GROW_HINT, KEEP_SPECIES, PRESETS, apply_preset, preset_farms
from module.config.texts import option_name, setting_name, task_name

def _format_change(key: str, entry: Dict[str, Any]) -> str:
    """
    One changed setting as the GUI names it, the key behind it for a report:
    星结奇波 · 运行模式：图鉴补漏 -> 定点刷种（KiboCatch.KiboCatch.Mode）
    """
    task, group, arg = key.split('.')
    title = task_name(task)
    if (group, arg) != ('Scheduler', 'Enable'):
        title = f'{title} · {setting_name(group, arg)}'
    old, new = (option_name(group, arg, entry[k]) for k in ('old', 'new'))
    return f'{title}：{old} -> {new}（{key}）'


def _log_farm(config: Any, species: str) -> None:
    """What the night farm goes for and what it needs, the player may have to act on both"""
    from tasks.kibo.stock import CardStockRecord

    if species == KEEP_SPECIES:
        species = config.cross_get('KiboCatch', 'KiboCatch', 'FarmSpecies')
    logger.hr('刷种目标 / Farm', level=2)
    logger.info(f'刷种目标：{option_name("KiboCatch", "FarmSpecies", species)}。'
                '要刷别的奇波，在本卡片「刷种目标奇波」或「奇波系统 → 星结奇波」里改。')
    stock = CardStockRecord.for_config(config)
    reserve = config.cross_get('KiboCatch', 'KiboCatch', 'CardReserve')
    logger.info(f'每抓一只要用星结卡，每种保留 {reserve} 张不用。')
    if stock.known:
        logger.info(f'上次记录的星结卡：共 {sum(stock.counts.values())} 张。不够刷一晚时先在家园做卡。')
    else:
        logger.info('还没有星结卡数量记录，请自己看一眼背包，不够刷一晚时先在家园做卡。')


def apply_and_log_preset(config: Any, profile: str, dry_run: bool = False,
                         species: str = KEEP_SPECIES) -> Dict[str, Dict[str, Any]]:
    """
    Apply (or preview) a curated onboarding preset and emit a structured Chinese summary
    to the Alasio logger.

    Args:
        config (Config): Target APC config instance
        profile (str): Preset key ('casual', 'full_auto', 'shiny_hunter')
        dry_run (bool): When True, compute and log the diff without modifying `config`
        species (str): Target of a preset that farms, 'keep' for the one set on the KiboCatch card

    Returns:
        dict[str, dict[str, Any]]: Exact diff returned by `apply_preset`
    """
    spec = PRESETS.get(profile)
    if spec is None:
        # Delegate to apply_preset to raise the canonical ValueError
        return apply_preset(config, profile, dry_run=dry_run)

    logger.hr('一键方案配置 / Onboarding Preset', level=1)
    logger.attr('推荐方案 (Profile)', f'{spec.name} ({spec.key})')
    logger.attr('执行模式 (Mode)', '仅预览 (DryRun，不写入配置)' if dry_run else '立即应用 (写入配置)')
    logger.info(f'方案说明：{spec.description}')

    diff = apply_preset(config, profile, dry_run=dry_run, species=species)

    enabled: List[Tuple[str, Dict[str, Any]]] = []
    disabled: List[Tuple[str, Dict[str, Any]]] = []
    other: List[Tuple[str, Dict[str, Any]]] = []
    for key, entry in diff.items():
        if key.endswith('.Scheduler.Enable') and entry['new'] is True:
            enabled.append((key, entry))
        elif key.endswith('.Scheduler.Enable') and entry['new'] is False:
            disabled.append((key, entry))
        else:
            other.append((key, entry))

    logger.hr('变更摘要 / Summary', level=2)
    logger.attr('变更项数', len(diff))

    if not diff:
        logger.info(f'当前配置已完全符合「{spec.name}」方案，无需修改任何选项（共 0 项变更）。')
    else:
        verb = '将变更' if dry_run else '已变更'
        if enabled:
            logger.info(f'【{verb} · 开启任务】共 {len(enabled)} 项：')
            for key, entry in enabled:
                logger.info(f'  + {_format_change(key, entry)}')
        if disabled:
            logger.info(f'【{verb} · 关闭任务】共 {len(disabled)} 项：')
            for key, entry in disabled:
                logger.info(f'  - {_format_change(key, entry)}')
        if other:
            logger.info(f'【{verb} · 安全与参数选项】共 {len(other)} 项：')
            for key, entry in other:
                logger.info(f'  * {_format_change(key, entry)}')

    if preset_farms(profile):
        _log_farm(config, species)

    logger.hr('可选开启 / Opt-in', level=2)
    logger.info(GROW_HINT)

    logger.hr('安全边界 / Safety', level=2)
    logger.info('未改动设备连接、云游戏账号凭证、推送通知、兑换码或任何消耗货币/抽卡/自选礼盒相关设置。')
    if dry_run:
        logger.info(f'预览完成：共检测到 {len(diff)} 项待变更设置；关闭「仅预览」后再次运行即可正式生效。')
    else:
        logger.info(f'方案「{spec.name}」已正式生效（共更新 {len(diff)} 项设置）。')

    return diff


class PresetApply(ModuleBase):
    """
    GUI Tool card for 30-second onboarding presets.

    Reads `PresetApply.Profile` and `PresetApply.DryRun`, applies the selected preset
    safely via `module.config.presets.apply_preset`, and logs every changed (or previewed)
    setting to the tool card log without touching any game device.
    """

    def __init__(self, config, device=None, task=''):
        # Presets only modify config; never instantiate a live ADB / CloudWeb device.
        if isinstance(config, str):
            config = Config(config, task=task)
        elif task:
            config.task = task
        self.config = config
        self.device = device
        self.interval_timer = {}

    @alasio_task('PresetApply')
    def run(self):
        profile = self.config.PresetApply.Profile
        dry_run = bool(getattr(self.config.PresetApply, 'DryRun', False))
        return apply_and_log_preset(self.config, profile, dry_run=dry_run, species=self.config.PresetApply.FarmSpecies)
