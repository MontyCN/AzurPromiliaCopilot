"""
Recommended level of what the config runs: the stages of the daily commissions, the weekly remnant and the crisis.
"""
from alasio.logger import logger

from module.ocr.keyword import KeywordNotFound
from tasks.crisis.keywords import CrisisStage
from tasks.dungeon.keywords import DailyDungeon
from tasks.weekly.keywords import WeeklyBoss

ROMAN = {'I': 1, 'II': 2, 'III': 3, 'IV': 4, 'V': 5, 'VI': 6}


def unlock_player_level(unlock):
    """
    Args:
        unlock (str): Unlock condition of a stage, e.g. '2004#25|13112#10102#1'

    Returns:
        int: 星识等级 it needs (condition 2004), 0 if none
    """
    for part in str(unlock or '').split('|'):
        kind, _, value = part.partition('#')
        if kind == '2004':
            try:
                return int(value.split('#')[0])
            except ValueError:
                return 0
    return 0


def stage_of(stages, difficulty, player_level):
    """
    Args:
        stages: DailyStage or WeeklyStage of a family, lowest difficulty first
        difficulty (str): 'highest' or I .. VI
        player_level (int): 星识等级, 0 if unknown

    Returns:
        The stage the config runs: the asked difficulty, or the highest one 星识等级 allows
    """
    stages = sorted(stages, key=lambda s: s.difficulty)
    if not stages:
        return None
    if difficulty in ROMAN:
        for stage in stages:
            if stage.difficulty == ROMAN[difficulty]:
                return stage
        return stages[0]
    allowed = [s for s in stages if unlock_player_level(s.unlock) <= player_level] if player_level else stages[:1]
    return allowed[-1] if allowed else stages[0]


def content_level(config, player_level):
    """
    Args:
        config:
        player_level (int): 星识等级, 0 if unknown

    Returns:
        int: Highest recommended level of the enabled stages, 0 if none
    """
    levels = {}

    def add(name, stage):
        if stage is not None:
            levels[name] = stage.recommended_level

    def find(cls, name):
        try:
            return cls.find(name)
        except KeywordNotFound:
            return None

    if config.cross_get('Dungeon', 'Scheduler', 'Enable', False):
        stage = config.cross_get('Dungeon', 'Dungeon', 'Stage', '')
        # auto farms the stages of 基础材料 (the growth plan's experience, 尤尼, 灵粹), they share their levels
        dungeon = find(DailyDungeon, 'DailyDungeon_102' if stage == 'auto' else stage)
        if dungeon is not None:
            difficulty = config.cross_get('Dungeon', 'Dungeon', 'Difficulty', 'highest')
            add(dungeon.cn, stage_of(dungeon.stages, difficulty, player_level))
        for key in ('WeeklyWeapon', 'WeeklyMaterial'):
            weekly = find(DailyDungeon, config.cross_get('Dungeon', 'Dungeon', key, 'none'))
            if weekly is not None:
                # The weekly runs take the highest difficulty unlocked
                add(weekly.cn, stage_of(weekly.stages, 'highest', player_level))
    if config.cross_get('Weekly', 'Scheduler', 'Enable', False):
        boss = config.cross_get('Weekly', 'Weekly', 'Boss', '')
        # the bosses share their levels
        boss = find(WeeklyBoss, 'WeeklyBoss_1' if boss == 'auto' else boss)
        if boss is not None:
            difficulty = config.cross_get('Weekly', 'Weekly', 'Difficulty', 'highest')
            add(boss.cn, stage_of(boss.stages, difficulty, player_level))
    if config.cross_get('Crisis', 'Scheduler', 'Enable', False):
        crisis = config.cross_get('Crisis', 'Crisis', 'Stage', '')
        if crisis == 'auto':
            # the highest tier 星识等级 opens
            opened = [s for s in CrisisStage.all() if unlock_player_level(s.unlock) <= max(player_level, 1)]
            crisis = max(opened, key=lambda s: s.difficulty)
        else:
            crisis = find(CrisisStage, crisis)
        if crisis is not None:
            levels[crisis.cn] = crisis.recommended_level
    logger.attr('ContentLevel', levels)
    return max(levels.values()) if levels else 0
