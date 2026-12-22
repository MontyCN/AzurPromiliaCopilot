import os
import sys

from alasio.config.entry.mod_entry import ModEntry
from alasio.config_dev.gen_index import IndexGenerator
from alasio.config_dev.parse.base import args_yaml_postprocess, i18n_json_postprocess
from alasio.ext.deep import deep_set
from alasio.ext.env import set_project_root
from alasio.logger import logger

LANGS = ('zh-CN', 'en-US')
ROMAN = ['', 'I', 'II', 'III', 'IV', 'V', 'VI']
# Groups of the shops with the class filter of tasks/shop/planner.py, and the names of the classes
SHOP_FILTER_GROUPS = ('ShopCrisis', 'ShopDusk', 'ShopStarTrack', 'ShopShiny', 'ShopEvent', 'SpecialExchange',
                      'WorldShop')
SHOP_FILTER_I18N = {
    'gacha': ('抽卡券（忆痕）', 'Gacha tickets'),
    'stamina': ('体力药水（原初水滴，仅闪亮奇珍）', 'Stamina potion (原初水滴, Shiny Shop only)'),
    'permanent': ('永久限购（已选类别）', 'Permanent limits (enabled classes)'),
    'runes': ('灵子与星赐', 'Runes and 星赐'),
    'gear': ('装备与装备材料', 'Equipment'),
    'kibo': ('奇波养成（潜能果实、源脉、因子、回响）', 'Kibo growth'),
    'materials': ('灵粹', 'Spirit essences'),
    'exp': ('经验（星脉结晶、星语果）', 'Experience'),
    'cards': ('星结卡', 'Star bond cards'),
    'eggs': ('奇波蛋（图鉴缺少的优先）', 'Kibo eggs (codex gaps first)'),
    'evolution': ('奇波进化道具', 'Kibo evolution items'),
    'gifts': ('好感礼物', 'Affection gifts'),
    'buildings': ('家园建筑（图腾）', 'Home buildings'),
    'books': ('书籍', 'Books'),
    'currency': ('尤尼', 'Uni'),
    'home': ('家园材料（只买家园缺的：建材、月麻、食材）', 'Homestead materials (only what the homestead lacks)'),
    'training': ('潜能训练补给（APC 不做潜能训练，自己训练才需要）', 'Potential training supplies (APC never trains)'),
}


def _daily_dungeons():
    from tasks.dungeon.keywords import DailyDungeon
    return sorted(DailyDungeon.all(), key=lambda d: (d.tab_keyword.sort, d.sort))


def _main_quest_stages():
    from tasks.dungeon.keywords import MainQuestStage
    return sorted(MainQuestStage.all(), key=lambda s: (s.chapter_keyword.sort, s.sort))


def _crisis_stages():
    from tasks.crisis.keywords import CrisisStage
    return sorted(CrisisStage.all(), key=lambda s: (s.difficulty, s.kind != 'regular', s.sort))


def event_shop_goods():
    """
    Returns:
        list[ShopGoods]: What the shops of the events sell with a limit and the plan may buy, one per name
    """
    from tasks.event.keywords import GameEvent
    from tasks.shop.keywords import Shop
    from tasks.shop.planner import goods_class
    points = {('currency', e.points) for e in GameEvent.instances.values() if e.points}
    goods = {}
    for shop in sorted((s for s in Shop.all() if s.currency in points), key=lambda s: s.id):
        for item in shop.goods:
            if item.limit > 0 and goods_class(item) != 'never':
                goods.setdefault(item.cn, item)
    return list(goods.values())


class Generator(IndexGenerator):
    """
    Option lists of the stage selects come from the game data keywords, see docs/DATA.md
    """

    @args_yaml_postprocess('combat')
    def combat_options(cls, data):
        from tasks.weekly.keywords import WeeklyBoss
        # auto: the stage the growth plan needs most (tasks/planner/farm.py)
        data = deep_set(data, keys='Dungeon.args.Stage.option', value=['auto'] + [d.name for d in _daily_dungeons()])
        data = deep_set(data, keys='Dungeon.args.FallbackStage.option',
                        value=['next', 'none'] + [d.name for d in _daily_dungeons()])
        # The tabs of the weekly tasks of the battle pass: 3 武备获取, 1 基础材料
        for key, tab in (('WeeklyWeapon', 3), ('WeeklyMaterial', 1)):
            data = deep_set(data, keys=f'Dungeon.args.{key}.option',
                            value=['none'] + [d.name for d in _daily_dungeons() if d.tab == tab])
        data = deep_set(data, keys='Dungeon.args.WeeklyMainQuest.option',
                        value=['none'] + [stage.code for stage in _main_quest_stages()])
        bosses = sorted(WeeklyBoss.all(), key=lambda b: b.sort)
        data = deep_set(data, keys='Weekly.args.Boss.option', value=['auto'] + [b.name for b in bosses])
        groups = {'CrisisAuto': ['auto']}
        for stage in _crisis_stages():
            groups.setdefault(f'CrisisTier{stage.difficulty}', []).append(stage.name)
        data = deep_set(data, keys='Crisis.args.Stage.option_dict', value=groups)
        return data

    @i18n_json_postprocess('combat')
    def combat_i18n(cls, data):
        from tasks.weekly.keywords import WeeklyBoss
        for lang in LANGS:
            data = deep_set(data, keys=['Dungeon', 'Stage', lang, 'option_i18n', 'auto'],
                            value='自动（按养成规划）' if lang == 'zh-CN' else 'Auto (by the growth plan)')
            for d in _daily_dungeons():
                label = f'{d.tab_keyword.text(lang)} - {d.text(lang)}'
                data = deep_set(data, keys=['Dungeon', 'Stage', lang, 'option_i18n', d.name], value=label)
                data = deep_set(data, keys=['Dungeon', 'FallbackStage', lang, 'option_i18n', d.name], value=label)
                key = {3: 'WeeklyWeapon', 1: 'WeeklyMaterial'}.get(d.tab)
                if key:
                    data = deep_set(data, keys=['Dungeon', key, lang, 'option_i18n', d.name], value=d.text(lang))
            data = deep_set(data, keys=['Weekly', 'Boss', lang, 'option_i18n', 'auto'],
                            value='自动（按养成规划）' if lang == 'zh-CN' else 'Auto (by the growth plan)')
            for b in WeeklyBoss.all():
                data = deep_set(data, keys=['Weekly', 'Boss', lang, 'option_i18n', b.name], value=b.text(lang))
            for stage in _main_quest_stages():
                data = deep_set(data, keys=['Dungeon', 'WeeklyMainQuest', lang, 'option_i18n', stage.code],
                                value=f'{stage.code} {stage.text(lang)} (Lv.{stage.level})')
            auto = '自动（能打赢的最高难度）' if lang == 'zh-CN' else 'Auto (the highest tier the team wins)'
            for key in ('CrisisAuto', 'auto'):
                data = deep_set(data, keys=['Crisis', 'Stage', lang, 'option_i18n', key], value=auto)
            surprise = '（惊喜）' if lang == 'zh-CN' else ' (surprise)'
            tier = '难度' if lang == 'zh-CN' else 'Tier '
            for stage in _crisis_stages():
                label = stage.text(lang).strip()
                if stage.kind != 'regular':
                    label += surprise
                data = deep_set(data, keys=['Crisis', 'Stage', lang, 'option_i18n', stage.name], value=label)
                data = deep_set(data, keys=['Crisis', 'Stage', lang, 'option_i18n', f'CrisisTier{stage.difficulty}'],
                                value=f'{tier}{ROMAN[stage.difficulty]}')
        return data

    @args_yaml_postprocess('home')
    def home_options(cls, data):
        from tasks.home.cards import CARD_TIERS, tier_recipes
        from tasks.home.cook import cook_recipes
        from tasks.home.feed import food_options
        data = deep_set(data, keys='HomeCook.args.Recipe.option', value=[r.name for r in cook_recipes()])
        # every food the game data has an icon for, see tasks/home/strip.py
        data = deep_set(data, keys='HomeFeed.args.Foods.option', value=[f.name for f in food_options()])
        for tier, key in zip(CARD_TIERS, ('BasicCard', 'BlueCard', 'BossCard')):
            data = deep_set(
                data, keys=f'HomeProduce.args.{key}.option',
                value=['auto'] + [r.name for r in tier_recipes(tier)] + ['none'],
            )
        return data

    @i18n_json_postprocess('home')
    def home_i18n(cls, data):
        from tasks.home.cards import CARD_TIERS, tier_recipes
        from tasks.home.cook import cook_recipes
        from tasks.home.feed import food_options
        for lang in ('zh-CN', 'en-US'):
            # en is empty in the current client, text() falls back to Chinese
            for recipe in cook_recipes():
                data = deep_set(data, keys=['HomeCook', 'Recipe', lang, 'option_i18n', recipe.name],
                                value=recipe.text(lang))
            for food in food_options():
                # the name carries the quality: 普通小份波波饼, 优质小份波波饼 ...
                data = deep_set(data, keys=['HomeFeed', 'Foods', lang, 'option_i18n', food.name],
                                value=f'{food.text(lang)} (+{food.pet_satiety})')
            auto_text = '自动（推荐性价比）' if lang == 'zh-CN' else 'Auto (recommended)'
            none_text = '不制作' if lang == 'zh-CN' else 'Disabled'
            for tier, key in zip(CARD_TIERS, ('BasicCard', 'BlueCard', 'BossCard')):
                data = deep_set(data, keys=['HomeProduce', key, lang, 'option_i18n', 'auto'], value=auto_text)
                for recipe in tier_recipes(tier):
                    data = deep_set(
                        data, keys=['HomeProduce', key, lang, 'option_i18n', recipe.name],
                        value=recipe.text(lang),
                    )
                data = deep_set(data, keys=['HomeProduce', key, lang, 'option_i18n', 'none'], value=none_text)
        return data

    @args_yaml_postprocess('explore')
    def explore_options(cls, data):
        from tasks.gather.gather import GATHER_PLANES, OPTION_EGG, OPTION_NEEDS, gather_options
        options = [OPTION_NEEDS, OPTION_EGG] + [k.name for k in gather_options()]
        data = deep_set(data, keys='Gather.args.Targets.option', value=options)
        return deep_set(data, keys='Gather.args.Planes.option', value=[f'MapPlane_{p}' for p in GATHER_PLANES])

    @i18n_json_postprocess('explore')
    def explore_i18n(cls, data):
        from tasks.gather.gather import CATEGORY_EN, GATHER_PLANES, OPTION_EGG, OPTION_NEEDS, gather_options
        from tasks.gather.keywords import GatherCategory
        from tasks.map.keywords import MapPlane
        special = {OPTION_NEEDS: ('订单所需', 'What the orders need'), OPTION_EGG: ('野外的奇波蛋', 'Wild kibo eggs')}
        for lang in LANGS:
            for name, texts in special.items():
                data = deep_set(data, keys=['Gather', 'Targets', lang, 'option_i18n', name],
                                value=texts[0] if lang == 'zh-CN' else texts[1])
            for keyword in gather_options():
                if isinstance(keyword, GatherCategory):
                    name = keyword.cn if lang == 'zh-CN' else CATEGORY_EN.get(keyword.id, keyword.cn)
                    label = f'{name}（全部）' if lang == 'zh-CN' else f'{name} (all)'
                else:
                    category = keyword.category_keyword
                    group = category.cn if lang == 'zh-CN' else CATEGORY_EN.get(category.id, category.cn)
                    label = f'{keyword.text(lang)} - {group}'
                data = deep_set(data, keys=['Gather', 'Targets', lang, 'option_i18n', keyword.name], value=label)
            for plane in GATHER_PLANES:
                data = deep_set(data, keys=['Gather', 'Planes', lang, 'option_i18n', f'MapPlane_{plane}'],
                                value=MapPlane.find(plane).text(lang))
        return data

    @args_yaml_postprocess('shop')
    def shop_options(cls, data):
        from tasks.shop.planner import (
            EVENT_FILTER_DEFAULT, FILTER_DEFAULT, FILTER_OPTIONS, SHINY_FILTER_DEFAULT, WORLD_FILTER_DEFAULT)
        defaults = {'ShopShiny': SHINY_FILTER_DEFAULT, 'WorldShop': WORLD_FILTER_DEFAULT,
                    'ShopEvent': EVENT_FILTER_DEFAULT}
        for group in SHOP_FILTER_GROUPS:
            default = defaults.get(group, FILTER_DEFAULT)
            data = deep_set(data, keys=f'{group}.args.Filter.option', value=list(FILTER_OPTIONS))
            data = deep_set(data, keys=f'{group}.args.Filter.value', value=default)
        data = deep_set(data, keys='ShopEvent.args.First.option', value=[g.cn for g in event_shop_goods()])
        return data

    @i18n_json_postprocess('shop')
    def shop_i18n(cls, data):
        for group in SHOP_FILTER_GROUPS:
            for name, texts in SHOP_FILTER_I18N.items():
                for lang, text in zip(LANGS, texts):
                    data = deep_set(data, keys=[group, 'Filter', lang, 'option_i18n', name], value=text)
        for goods in event_shop_goods():
            for lang in LANGS:
                data = deep_set(data, keys=['ShopEvent', 'First', lang, 'option_i18n', goods.cn],
                                value=f'{goods.text(lang)} ({goods.price})')
        return data

    @args_yaml_postprocess('grow')
    def grow_options(cls, data):
        from tasks.kibo_planner.model import KIBO_PLANNER_SLOTS, slot_dna_options, slot_species_options
        from tasks.planner.model import PLANNER_SLOTS, character_options
        for group in PLANNER_SLOTS:
            data = deep_set(data, keys=f'{group}.args.Character.option', value=character_options())
        species = slot_species_options()
        dnas = slot_dna_options()
        for group in KIBO_PLANNER_SLOTS:
            data = deep_set(data, keys=f'{group}.args.Species.option', value=species)
            data = deep_set(data, keys=f'{group}.args.TargetDna.option', value=dnas)
        return data

    @i18n_json_postprocess('grow')
    def grow_i18n(cls, data):
        from tasks.combat.keywords import CharacterKit
        from tasks.kibo.keywords import KiboSpecies
        from tasks.kibo_planner.model import (
            KIBO_PLANNER_SLOTS,
            KIBO_SLOT_I18N,
            slot_dna_i18n,
            slot_species_options,
        )
        from tasks.planner.model import PLANNER_SLOTS, SLOT_I18N, character_options
        for group in PLANNER_SLOTS:
            for name in character_options():
                for lang, text in zip(LANGS, SLOT_I18N.get(name, ('', ''))):
                    if name not in SLOT_I18N:
                        text = CharacterKit.find(name).text(lang)
                    data = deep_set(data, keys=[group, 'Character', lang, 'option_i18n', name], value=text)
        species = slot_species_options()
        dna_labels = {lang: slot_dna_i18n(lang) for lang in LANGS}
        for group in KIBO_PLANNER_SLOTS:
            for name in species:
                for lang, text in zip(LANGS, KIBO_SLOT_I18N.get(name, ('', ''))):
                    if name not in KIBO_SLOT_I18N:
                        text = KiboSpecies.find(name).text(lang)
                    data = deep_set(data, keys=[group, 'Species', lang, 'option_i18n', name], value=text)
            for lang in LANGS:
                for name, label in dna_labels[lang].items():
                    data = deep_set(data, keys=[group, 'TargetDna', lang, 'option_i18n', name], value=label)
        return data

    @args_yaml_postprocess('kibo')
    def kibo_options(cls, data):
        from tasks.kibo.farm import farm_species_options
        from tasks.kibo.target import species_options
        data = deep_set(data, keys='KiboCatch.args.Species.option',
                        value=['any'] + [s.name for s in species_options()])
        data = deep_set(data, keys='KiboCatch.args.FarmSpecies.option',
                        value=[s.name for s in farm_species_options()])
        return data

    @i18n_json_postprocess('kibo')
    def kibo_i18n(cls, data):
        from tasks.kibo.farm import farm_species_options
        from tasks.kibo.target import species_options
        for lang in LANGS:
            for species in species_options():
                data = deep_set(data, keys=['KiboCatch', 'Species', lang, 'option_i18n', species.name],
                                value=species.text(lang))
            for species in farm_species_options():
                data = deep_set(data, keys=['KiboCatch', 'FarmSpecies', lang, 'option_i18n', species.name],
                                value=species.text(lang))
        return data

    @args_yaml_postprocess('tool')
    def tool_options(cls, data):
        from tasks.kibo.farm import farm_species_options
        return deep_set(data, keys='PresetApply.args.FarmSpecies.option',
                        value=['keep'] + [s.name for s in farm_species_options()])

    @i18n_json_postprocess('tool')
    def tool_i18n(cls, data):
        from tasks.kibo.farm import farm_species_options
        for lang in LANGS:
            for species in farm_species_options():
                data = deep_set(data, keys=['PresetApply', 'FarmSpecies', lang, 'option_i18n', species.name],
                                value=species.text(lang))
        return data


def check_alasio():
    """
    The generated files depend on the patches of the Alasio build, a stale wheel
    regenerates them differently than CI does without any error
    """
    deploy = os.path.join(os.path.dirname(__file__), '../../deploy')
    if not os.path.isfile(os.path.join(deploy, 'check_alasio.py')):
        logger.warning('deploy/ is absent, the Alasio build is not checked')
        return
    sys.path.insert(0, os.path.abspath(deploy))
    from check_alasio import check_alasio as check
    problem = check()
    if problem:
        logger.critical(f'Stale alasio: {problem}')
        logger.critical('Rebuild it with python deploy/build_alasio.py and reinstall the wheel')
        raise SystemExit(1)


if __name__ == '__main__':
    check_alasio()
    set_project_root(__file__, up=3)
    entry = ModEntry.create(__file__, uppath=3)
    logger.info(f'ModEntry: {entry.data}')
    Generator(entry).generate()
    # names of the task steps for the 当前运行 card of the GUI
    from alasio.ext import env
    from alasio.git.stage.gitadd import GitAdd
    from module.base.steps import INDEX_FILE, write_step_index
    if write_step_index():
        logger.info(f'Write file {INDEX_FILE}')
        with GitAdd(env.PROJECT_ROOT) as gitadd:
            gitadd.stage_add(str(INDEX_FILE))
