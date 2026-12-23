import traceback

from module.base.button import get_button


class Page:
    """
    A page of the game and how to leave it.

    Pages form a graph: `page.link(button, destination)` says clicking `button`
    on `page` leads to `destination`. `UI.ui_goto()` walks the graph, so a task
    only names where it wants to be.
    """
    # Key: str, page name like "page_main"
    # Value: Page, page instance
    all_pages = {}

    @classmethod
    def clear_connection(cls):
        for page in cls.all_pages.values():
            page.parent = None

    @classmethod
    def init_connection(cls, destination):
        """
        Initialize an A* path finding among pages.

        Args:
            destination (Page):
        """
        cls.clear_connection()

        visited = [destination]
        visited = set(visited)
        while 1:
            new = visited.copy()
            for page in visited:
                for link in cls.iter_pages():
                    if link in visited:
                        continue
                    if page in link.links:
                        link.parent = page
                        new.add(link)
            if len(new) == len(visited):
                break
            visited = new

    @classmethod
    def iter_pages(cls):
        return cls.all_pages.values()

    @classmethod
    def iter_check_buttons(cls):
        for page in cls.all_pages.values():
            if isinstance(page.check_button, (list, tuple)):
                yield from page.check_button
            else:
                yield page.check_button

    def __init__(self, check_button):
        """
        Args:
            check_button (Asset | tuple[Asset, ...]): Asset(s) that appear on this page only
        """
        self.check_button = check_button
        self.links = {}
        (filename, line_number, function_name, text) = traceback.extract_stack()[-2]
        self.name = text[:text.find('=')].strip()
        self.parent = None
        Page.all_pages[self.name] = self

    def __eq__(self, other):
        return self.name == other.name

    def __hash__(self):
        return hash(self.name)

    def __str__(self):
        return self.name

    __repr__ = __str__

    def link(self, button, destination):
        """
        Args:
            button (Asset): Clicking it on this page goes to `destination`
            destination (Page):
        """
        self.links[destination] = button

    @property
    def check(self):
        return get_button(self.check_button)


"""
Pages of the game.

page_main is the world HUD, every other page is reached from it.
Most full screen pages share the same X at the top right (MENU_CLOSE).
"""
from assets.base.page.asset import MAIN_GOTO_MENU, MENU_BACK, MENU_CHECK, MENU_CLOSE  # noqa: E402

page_main = Page(MAIN_GOTO_MENU)
page_menu = Page(MENU_CHECK)
page_main.link(MAIN_GOTO_MENU, destination=page_menu)
page_menu.link(MENU_CLOSE, destination=page_main)

"""
Rewards (tasks/daily, tasks/battle_pass, tasks/freebies)
"""
from assets.base.page.asset import MAIN_GOTO_ACTIVITY  # noqa: E402
from assets.battle_pass.asset import BATTLE_PASS_CHECK, MENU_GOTO_BATTLE_PASS  # noqa: E402
from assets.daily.asset import ACTIVITY_CHECK, MENU_GOTO_ACTIVITY  # noqa: E402
from assets.freebies.asset import EVENT_CHECK, MAIL_CHECK, MENU_GOTO_EVENT, MENU_GOTO_MAIL  # noqa: E402

# 日常活跃 / 周常活跃, the gift icon of the world HUD or 活跃 of the main menu
page_activity = Page(ACTIVITY_CHECK)
page_main.link(MAIN_GOTO_ACTIVITY, destination=page_activity)
page_menu.link(MENU_GOTO_ACTIVITY, destination=page_activity)
page_activity.link(MENU_CLOSE, destination=page_main)
# 普罗米利亚游记, the battle pass
page_battle_pass = Page(BATTLE_PASS_CHECK)
page_menu.link(MENU_GOTO_BATTLE_PASS, destination=page_battle_pass)
page_battle_pass.link(MENU_CLOSE, destination=page_menu)
# 邮箱
page_mail = Page(MAIL_CHECK)
page_menu.link(MENU_GOTO_MAIL, destination=page_mail)
page_mail.link(MENU_CLOSE, destination=page_menu)
# 活动, the events page, the sign-in page 来自星海的礼赠 is reached from it
page_event = Page(EVENT_CHECK)
page_menu.link(MENU_GOTO_EVENT, destination=page_event)
page_event.link(MENU_CLOSE, destination=page_menu)
# 祖灵战歌, the stages of an event and 指引之路, their rewards. Its tab is chosen by the task (tasks/event/stage.py)
from assets.event.stage.asset import EVENT_ROAD_CHECK, EVENT_STAGE_CHECK  # noqa: E402

page_event_stage = Page(EVENT_STAGE_CHECK)
page_event_stage.link(MENU_CLOSE, destination=page_event)
page_event_road = Page(EVENT_ROAD_CHECK)
page_event_stage.link(EVENT_STAGE_CHECK, destination=page_event_road)
page_event_road.link(MENU_BACK, destination=page_event_stage)
# 星光商店, its shop. Not the 商城: the title is the check, both have the same icon
from assets.event.shop.asset import EVENT_SHOP_CHECK  # noqa: E402
from module.base.button import ClickButton  # noqa: E402

page_event_shop = Page(EVENT_SHOP_CHECK)
page_event_stage.link(ClickButton((340, 640, 520, 666), name='EVENT_STAGE_GOTO_SHOP'), destination=page_event_shop)
page_event_shop.link(MENU_CLOSE, destination=page_event_stage)
# 花会缘结之约 and 刃鸣！狩猎盛典！, a training sim. A run in progress is behind it (tasks/event/sim). Its X is dark
from assets.event.sim.asset import SIM_HUB_CHECK  # noqa: E402

page_event_sim = Page(SIM_HUB_CHECK)
page_event_sim.link(ClickButton((1218, 18, 1257, 57), name='SIM_HUB_CLOSE'), destination=page_event)

"""
Commissions (combat), owned by tasks/combat, tasks/dungeon, tasks/weekly, tasks/crisis.

The 委托 hub has two tabs, each one is a page: 地区委托 (daily commissions, weekly
remnant) and 星协集会 (crisis). The catalogs have a back arrow instead of the X.
"""
from assets.combat.page.asset import (  # noqa: E402
    COMMISSION_GOTO_CRISIS,
    COMMISSION_GOTO_DAILY,
    COMMISSION_GOTO_WEEKLY,
    COMMISSION_REGIONAL_ON,
    COMMISSION_STAR_ON,
)
from assets.crisis.page.asset import CRISIS_CHECK  # noqa: E402
from assets.dungeon.page.asset import COMMISSION_GOTO_MAIN, DAILY_CHECK, MAIN_QUEST_CHECK  # noqa: E402
from assets.weekly.page.asset import WEEKLY_CHECK  # noqa: E402

page_commission = Page(COMMISSION_REGIONAL_ON)
page_commission.link(MENU_CLOSE, destination=page_menu)
page_menu.link(MENU_CHECK, destination=page_commission)
page_commission_star = Page(COMMISSION_STAR_ON)
page_commission_star.link(MENU_CLOSE, destination=page_menu)
page_commission.link(COMMISSION_STAR_ON, destination=page_commission_star)
page_commission_star.link(COMMISSION_REGIONAL_ON, destination=page_commission)

page_dungeon_daily = Page(DAILY_CHECK)
page_dungeon_daily.link(MENU_BACK, destination=page_commission)
page_commission.link(COMMISSION_GOTO_DAILY, destination=page_dungeon_daily)

page_weekly_remnant = Page(WEEKLY_CHECK)
page_weekly_remnant.link(MENU_BACK, destination=page_commission)
page_commission.link(COMMISSION_GOTO_WEEKLY, destination=page_weekly_remnant)

page_crisis = Page(CRISIS_CHECK)
page_crisis.link(MENU_BACK, destination=page_commission_star)
page_commission_star.link(COMMISSION_GOTO_CRISIS, destination=page_crisis)

# 主线委托: the chapters of the main commissions, their stages open the 单人挑战 setup page
page_main_quest = Page(MAIN_QUEST_CHECK)
page_main_quest.link(MENU_BACK, destination=page_commission)
page_commission.link(COMMISSION_GOTO_MAIN, destination=page_main_quest)

# 日渡尘影 (tasks/abyss), the card next to 危机讨伐: its mode page (塑流 / 恒溯 / 汐变 圜影) closes with the X,
# the stage list of a mode, the panel of a stage and the star milestones go back with the return arrow.
# A mode is chosen on the mode page by the task, there is no link to the stage list
from assets.abyss.page.asset import (  # noqa: E402
    ABYSS_CHECK, ABYSS_REWARDS_CHECK, ABYSS_STAGES_CHECK, ABYSS_START,
)
from assets.combat.page.asset import COMMISSION_GOTO_ABYSS  # noqa: E402

page_abyss = Page(ABYSS_CHECK)
page_abyss.link(MENU_CLOSE, destination=page_commission_star)
page_commission_star.link(COMMISSION_GOTO_ABYSS, destination=page_abyss)
page_abyss_stages = Page(ABYSS_STAGES_CHECK)
page_abyss_stages.link(MENU_BACK, destination=page_abyss)
page_abyss_prepare = Page(ABYSS_START)
page_abyss_prepare.link(MENU_BACK, destination=page_abyss_stages)
page_abyss_rewards = Page(ABYSS_REWARDS_CHECK)
page_abyss_rewards.link(MENU_BACK, destination=page_abyss_stages)

# What a commission leaves on screen when a session stops after its fight (tasks/combat). Combat flows handle
# them themselves; these are the ways out when no task expects them: the chest 打开宝箱 is left with
# 不领取结算, which costs nothing, the result page BATTLE RESULTS with 返回 to the catalog of the stage
from assets.combat.finish.asset import (  # noqa: E402
    CHEST_CHECK, CHEST_DECLINE, MAIN_RESULT_BACK, RESULT_BACK,
)

page_combat_result = Page(RESULT_BACK)
page_combat_result.link(RESULT_BACK, destination=page_dungeon_daily)
page_main_quest_result = Page(MAIN_RESULT_BACK)
page_main_quest_result.link(MAIN_RESULT_BACK, destination=page_main_quest)
page_combat_chest = Page(CHEST_CHECK)
page_combat_chest.link(CHEST_DECLINE, destination=page_combat_result)

"""
入门训练 (tasks/training), the training card at the bottom left of 地区委托; its return arrow is not MENU_BACK.
"""
from assets.training.asset import TRAINING_BACK, TRAINING_CHECK  # noqa: E402
from module.base.button import ClickButton  # noqa: E402

COMMISSION_GOTO_TRAINING = ClickButton((78, 520, 160, 605), name='COMMISSION_GOTO_TRAINING')
page_training = Page(TRAINING_CHECK)
page_training.link(TRAINING_BACK, destination=page_commission)
page_commission.link(COMMISSION_GOTO_TRAINING, destination=page_training)

"""
Bag (tasks/data_update, tasks/combat/potion)
"""
from assets.data_update.asset import BAG_CHECK, MENU_GOTO_BAG  # noqa: E402

# 背包
page_bag = Page(BAG_CHECK)
page_menu.link(MENU_GOTO_BAG, destination=page_bag)
page_bag.link(MENU_CLOSE, destination=page_menu)

"""
Freebies (tasks/freebies): journey record, shop, kibo codex
"""
from assets.freebies.asset import (  # noqa: E402
    CODEX_CHECK, JOURNEY_CHECK, MENU_GOTO_CODEX, MENU_GOTO_JOURNEY, MENU_GOTO_SHOP, SHOP_CHECK)

# 星之旅录, the journey record, 旅录 of the main menu or the gold scroll of the world HUD
page_journey = Page(JOURNEY_CHECK)
page_menu.link(MENU_GOTO_JOURNEY, destination=page_journey)
page_journey.link(MENU_CLOSE, destination=page_menu)
# 商城, the shop. Opens with a curtain wipe of ~6 s
page_shop = Page(SHOP_CHECK)
page_menu.link(MENU_GOTO_SHOP, destination=page_shop)
page_shop.link(MENU_CLOSE, destination=page_menu)
# 星临图志, the kibo codex
page_codex = Page(CODEX_CHECK)
page_menu.link(MENU_GOTO_CODEX, destination=page_codex)
page_codex.link(MENU_CLOSE, destination=page_menu)
# 成就, the achievements and their point milestones (rewards audit, extras)
from assets.freebies.asset import ACHIEVEMENT_CHECK, MENU_GOTO_ACHIEVEMENT  # noqa: E402

page_achievement = Page(ACHIEVEMENT_CHECK)
page_menu.link(MENU_GOTO_ACHIEVEMENT, destination=page_achievement)
page_achievement.link(MENU_CLOSE, destination=page_menu)

"""
Homestead (tasks/home)
"""
from assets.home.cook.asset import BUILDING_CHECK, COOK_CHECK  # noqa: E402
from assets.home.farm.asset import FARM_CHECK, FARM_GOTO_SEED, SEED_CHECK  # noqa: E402
from assets.home.food.asset import FOOD_CHECK  # noqa: E402
from assets.home.hatch.asset import HATCH_CHECK  # noqa: E402
from assets.home.labour.asset import HOME_GOTO_LABOUR, LABOUR_CHECK  # noqa: E402
from assets.home.scene.asset import HOME_GOTO_RARE_SHOP, RARE_SHOP_BACK, RARE_SHOP_CHECK  # noqa: E402
from assets.home.produce.asset import FORGE_CHECK, PRODUCE_BUSY, PRODUCE_CHECK, PRODUCE_LOCKED  # noqa: E402
from assets.home.hub.asset import (  # noqa: E402
    HOME_CHECK, HOME_GOTO_BUILDING, HOME_GOTO_FARM, HOME_GOTO_FOOD, HOME_GOTO_ORDER, MENU_GOTO_HOME)
from assets.home.order.asset import ORDER_CHECK  # noqa: E402

# 家园中枢, the hub of the homestead
page_home = Page(HOME_CHECK)
page_menu.link(MENU_GOTO_HOME, destination=page_home)
page_home.link(MENU_CLOSE, destination=page_menu)
# 订单看板
page_home_order = Page(ORDER_CHECK)
page_home.link(HOME_GOTO_ORDER, destination=page_home_order)
page_home_order.link(MENU_CLOSE, destination=page_home)
# 奇波餐桌
page_home_food = Page(FOOD_CHECK)
page_home.link(HOME_GOTO_FOOD, destination=page_home_food)
page_home_food.link(MENU_CLOSE, destination=page_home)
# 耕作小屋 and its 种子仓库
page_home_farm = Page(FARM_CHECK)
page_home.link(HOME_GOTO_FARM, destination=page_home_farm)
page_home_farm.link(MENU_CLOSE, destination=page_home)
page_home_seed = Page(SEED_CHECK)
page_home_farm.link(FARM_GOTO_SEED, destination=page_home_seed)
page_home_seed.link(MENU_CLOSE, destination=page_home_farm)
# 建筑管理 and its 烹饪锅 (烹饪锅 / 料理铺 tiles are located dynamically via HomeBuildingList in tasks/home/cook.py,
# never via a fixed NO.5 slot template that misclicks another building such as 投食点 on other homesteads)
page_home_building = Page(BUILDING_CHECK)
page_home.link(HOME_GOTO_BUILDING, destination=page_home_building)
page_home_building.link(MENU_BACK, destination=page_home)
page_home_cook = Page(COOK_CHECK)
page_home_cook.link(MENU_CLOSE, destination=page_home_building)
# 孵化桩, one panel per hatchery; tasks/home/hatch.py finds the tiles in the building list
page_home_hatch = Page(HATCH_CHECK)
page_home_hatch.link(MENU_CLOSE, destination=page_home_building)
# The panel of any production building (熔炉, 工作台 ...); the cooking pot is one too and is found first.
# Locked recipes replace 开始生产 (PRODUCE_CHECK) with 前往查看 (PRODUCE_LOCKED), a 1/1 recipe being made (a saddle)
# with 制造中 (PRODUCE_BUSY).
page_home_produce = Page((PRODUCE_CHECK, PRODUCE_LOCKED, PRODUCE_BUSY))
page_home_produce.link(MENU_CLOSE, destination=page_home_building)
# 锻造铺, its own panel 装备制作
page_home_forge = Page(FORGE_CHECK)
page_home_forge.link(MENU_CLOSE, destination=page_home_building)
# 闪亮奇珍, the shop of the hub that sells for 闪亮的硬币 (the 家园扩建许可 among them)
page_home_rare_shop = Page(RARE_SHOP_CHECK)
page_home.link(HOME_GOTO_RARE_SHOP, destination=page_home_rare_shop)
page_home_rare_shop.link(RARE_SHOP_BACK, destination=page_home)
# 劳作管理, 奇波管理 of the hub: the kibo who work at home
page_home_labour = Page(LABOUR_CHECK)
page_home.link(HOME_GOTO_LABOUR, destination=page_home_labour)
page_home_labour.link(MENU_BACK, destination=page_home)
# 奇波牧场 and its 牧场管理: the kibo on the ranch (tasks/home/ranch.py)
from assets.home.ranch.asset import HOME_GOTO_RANCH, RANCH_CHECK, RANCH_GOTO_MANAGE, RANCH_MANAGE_CHECK  # noqa: E402

page_home_ranch = Page(RANCH_CHECK)
page_home.link(HOME_GOTO_RANCH, destination=page_home_ranch)
page_home_ranch.link(MENU_CLOSE, destination=page_home)
page_home_ranch_manage = Page(RANCH_MANAGE_CHECK)
page_home_ranch.link(RANCH_GOTO_MANAGE, destination=page_home_ranch_manage)
page_home_ranch_manage.link(MENU_BACK, destination=page_home_ranch)
# 家园心得 of the main menu, its three trees (tasks/home/tech.py)
from assets.home.tech.asset import MENU_GOTO_TECH, TECH_CHECK, TECH_CLOSE, TECH_GOTO_TREE_1, TECH_TREE_CHECK  # noqa: E402

page_home_tech = Page(TECH_CHECK)
page_menu.link(MENU_GOTO_TECH, destination=page_home_tech)
page_home_tech.link(TECH_CLOSE, destination=page_menu)
page_home_tech_tree = Page(TECH_TREE_CHECK)
page_home_tech.link(TECH_GOTO_TREE_1, destination=page_home_tech_tree)
page_home_tech_tree.link(MENU_BACK, destination=page_home_tech)

"""
Big map (tasks/map/bigmap): 冒险地图, opened by tapping the minimap, on the map the player is on.
The world map (世界地图) switches between 新芽山谷, 弗利斯城邦 and 夏露露村. Tapping a marker opens its
detail on the right, the detail covers the X and the 世界地图 button.
"""
from assets.map.bigmap.asset import (  # noqa: E402
    BIGMAP_DETAIL_CHECK, BIGMAP_GOTO_WORLD, BIGMAP_MARK_CHECK, WORLDMAP_BACK, WORLDMAP_CHECK)
from module.base.button import ClickButton  # noqa: E402

# The minimap at the top left of the world HUD
MAIN_GOTO_BIGMAP = ClickButton((108, 100, 142, 134), name='MAIN_GOTO_BIGMAP')
# A tap on the map closes the panel on the right. The selected marker is centred, a tap there unselects it
BIGMAP_PANEL_CLOSE = ClickButton((636, 356, 644, 364), name='BIGMAP_PANEL_CLOSE')

page_bigmap = Page(BIGMAP_GOTO_WORLD)
page_main.link(MAIN_GOTO_BIGMAP, destination=page_bigmap)
page_bigmap.link(MENU_CLOSE, destination=page_main)
# Detail of a selected marker
page_bigmap_detail = Page(BIGMAP_DETAIL_CHECK)
page_bigmap_detail.link(BIGMAP_PANEL_CLOSE, destination=page_bigmap)
# 标记点, to place a marker of one's own, opened by a tap on the empty map. Never create one
page_bigmap_mark = Page(BIGMAP_MARK_CHECK)
page_bigmap_mark.link(BIGMAP_PANEL_CLOSE, destination=page_bigmap)
page_worldmap = Page(WORLDMAP_CHECK)
page_bigmap.link(BIGMAP_GOTO_WORLD, destination=page_worldmap)
page_worldmap.link(WORLDMAP_BACK, destination=page_bigmap)

"""
Kibo (tasks/kibo): star-link mode and the showcase of a kibo just caught
"""
from assets.kibo.card.asset import CARD_BIG  # noqa: E402
from assets.kibo.catch.asset import GET_PET_CHECK, GET_PET_CLOSE, STARLINK_EXIT  # noqa: E402

# Star-link mode of the world, the world HUD hidden, left by its red X. Checked by the selected card of the
# card column, the throw button is translucent and does not match over a bright scene
page_starlink = Page(CARD_BIG)
page_starlink.link(STARLINK_EXIT, destination=page_main)
# Showcase of a kibo just caught, closed by tapping the blank area. It ends in page_main
page_get_pet = Page(GET_PET_CHECK)
page_get_pet.link(GET_PET_CLOSE, destination=page_main)

"""
Kibo duel (tasks/kiboduel, extras): the prep page and the team editor of a duelist, the result page of a duel.
A duel still running is given up by PopupHandler.handle_duel_leftover(), its result page is then left here.
"""
from assets.kiboduel.asset import DUEL_DEFEAT, DUEL_EDIT, DUEL_EDITOR_SAVE, DUEL_EXIT  # noqa: E402

# 奇波对决 after talking to a duelist: the two teams, 开始对决 and 阵容编辑, its X goes back to the world
page_duel_prep = Page(DUEL_EDIT)
page_duel_prep.link(MENU_CLOSE, destination=page_main)
# 阵容编辑, the duel team editor, its return arrow goes back to the prep page
page_duel_editor = Page(DUEL_EDITOR_SAVE)
page_duel_editor.link(MENU_BACK, destination=page_duel_prep)
# DUEL DEFEAT, after a duel given up or lost: 退出挑战 loads back into the world
page_duel_result = Page(DUEL_DEFEAT)
page_duel_result.link(DUEL_EXIT, destination=page_main)
# DUEL VICTORY, after a won duel: its 退出挑战 sits bottom right
from assets.kiboduel.asset import DUEL_VICTORY, DUEL_VICTORY_EXIT  # noqa: E402

page_duel_victory = Page(DUEL_VICTORY)
page_duel_victory.link(DUEL_VICTORY_EXIT, destination=page_main)
# 奇波对决中心, the card of the 委托 tab 星协集会: 地区挑战 shows the next duelist to beat (推荐训练家)
from assets.kiboduel.asset import DUEL_CENTER_CHECK, DUEL_GOTO_CENTER, DUEL_GOTO_MAP, DUEL_MAP_CHECK  # noqa: E402

page_duel_center = Page(DUEL_CENTER_CHECK)
page_duel_center.link(MENU_BACK, destination=page_commission_star)
page_commission_star.link(DUEL_GOTO_CENTER, destination=page_duel_center)
# The duel map: duelists of a region level, the panel of the one selected (传送). The return arrow shows only
# while no duelist is selected, tasks/kiboduel closes the panel first
page_duel_map = Page(DUEL_MAP_CHECK)
page_duel_map.link(MENU_BACK, destination=page_duel_center)
page_duel_center.link(DUEL_GOTO_MAP, destination=page_duel_map)

"""
Settings (tasks/redeem): gift codes are entered from the tab 账户 of the settings
"""
from assets.redeem.asset import MENU_GOTO_SETTINGS, SETTINGS_CHECK  # noqa: E402

# 设置, the gear of the main menu. Nothing on this page is ever changed, the six tabs share the title
page_settings = Page(SETTINGS_CHECK)
page_menu.link(MENU_GOTO_SETTINGS, destination=page_settings)
page_settings.link(MENU_CLOSE, destination=page_menu)

"""
Kibo codex (tasks/codex): 特殊兑换, the shop of the 村长 of 夏露露村, opened from his interaction row in the world.
星临图志 itself is page_codex of the freebies block.
"""
from assets.codex.shop.asset import SHOP_CHECK as CODEX_SHOP_CHECK  # noqa: E402
from assets.home.hatch.asset import HATCH_CARDS_CHECK  # noqa: E402

page_codex_shop = Page(CODEX_SHOP_CHECK)
page_codex_shop.link(MENU_CLOSE, destination=page_main)
# 选择使用的星结卡, the card chooser of an egg in the hatchery (tasks/home/hatch.py), closed by its own X
HATCH_CARDS_CLOSE = ClickButton((1138, 130, 1172, 164), name='HATCH_CARDS_CLOSE')
page_hatch_cards = Page(HATCH_CARDS_CHECK)
page_hatch_cards.link(HATCH_CARDS_CLOSE, destination=page_home_hatch)

"""
Grow (tasks/grow): 角色 and 奇波小屋 from the main menu, the level-up panels below 角色.
The 升级 panel, 编队 and 奇波喂食 close by the usual X / return arrow; 装备替换, the level-up page of a 灵子 and its
material picker are on a light background and have their own.
"""
from assets.grow.character.asset import CHARACTER_CHECK, MENU_GOTO_CHARACTER  # noqa: E402
from assets.grow.kibo.asset import KIBO_CHECK, MENU_GOTO_KIBO  # noqa: E402
from assets.grow.level.asset import LEVEL_CHECK  # noqa: E402
from assets.grow.soul.asset import (  # noqa: E402
    SOUL_CHECK, SOUL_CLOSE, SOUL_PICKER_CHECK, SOUL_REPLACE_BACK, SOUL_REPLACE_CHECK)

# 角色, the main menu or the HUD; its tabs 详情 星赐 装备 定弦 资料 share the title
page_character = Page(CHARACTER_CHECK)
page_menu.link(MENU_GOTO_CHARACTER, destination=page_character)
page_character.link(MENU_CLOSE, destination=page_menu)
# 升级 of a character, the + of its level bar
page_level = Page(LEVEL_CHECK)
page_level.link(MENU_CLOSE, destination=page_character)
# 装备替换, the 灵子 and the equipment of a character, the big circle of the tab 装备
page_soul_replace = Page(SOUL_REPLACE_CHECK)
page_soul_replace.link(SOUL_REPLACE_BACK, destination=page_character)
# The material picker over the level-up page of a 灵子, closed by a tap on the card right of it (the tooltip of a
# picked item covers the middle). Before page_soul: both match
SOUL_PICKER_CLOSE = ClickButton((820, 300, 900, 400), name='SOUL_PICKER_CLOSE')
page_soul_picker = Page(SOUL_PICKER_CHECK)
# Level-up page of a 灵子, 强化 of 装备替换
page_soul = Page(SOUL_CHECK)
page_soul_picker.link(SOUL_PICKER_CLOSE, destination=page_soul)
page_soul.link(SOUL_CLOSE, destination=page_soul_replace)
# 装备强化 (强化 / 升星 / 继承), opened from 装备替换 -> 强化, its return arrow goes back there
from assets.grow.gear.asset import (  # noqa: E402
    GEAR_ENHANCE_CHECK, STAR_CANCEL, STAR_CONFIRM_CHECK, STAR_RANK_UP_CANCEL, STAR_RANK_UP_CHECK, STAR_RESULT)

page_gear_enhance = Page(GEAR_ENHANCE_CHECK)
page_gear_enhance.link(SOUL_REPLACE_BACK, destination=page_soul_replace)
# The confirm of 一键赐予 (星赐) with the runes and the cost; a run cut off on it leaves by 取消
page_star_confirm = Page(STAR_CONFIRM_CHECK)
page_star_confirm.link(STAR_CANCEL, destination=page_character)
# The confirm of 临阶, left by its X
page_star_rank_up = Page(STAR_RANK_UP_CHECK)
page_star_rank_up.link(STAR_RANK_UP_CANCEL, destination=page_character)
# Its result, LEVEL UP of the rune or of the 临阶度, closed by a tap below the panel
STAR_RESULT_CLOSE = ClickButton((560, 600, 720, 660), name='STAR_RESULT_CLOSE')
page_star_result = Page(STAR_RESULT)
page_star_result.link(STAR_RESULT_CLOSE, destination=page_character)
# 奇波小屋, the kibo box
page_kibo = Page(KIBO_CHECK)
page_menu.link(MENU_GOTO_KIBO, destination=page_kibo)
page_kibo.link(MENU_CLOSE, destination=page_menu)
# 材料返还 after a feed past the cap, closed by a tap below; under it is 奇波喂食, left by its return arrow
from assets.grow.kibo.asset import FEED_REFUND  # noqa: E402

from assets.grow.kibo.asset import FEED_CHECK, TEAM_CHECK  # noqa: E402

FEED_REFUND_CLOSE = ClickButton((560, 620, 720, 680), name='FEED_REFUND_CLOSE')
page_feed_refund = Page(FEED_REFUND)
# 奇波喂食 (and its fruits, same title), from the box or from the magnifier of 编队; its arrow goes back there
page_feed = Page(FEED_CHECK)
page_feed.link(MENU_BACK, destination=page_kibo)
page_feed_refund.link(FEED_REFUND_CLOSE, destination=page_feed)
# 编队: the team of the main menu, or the kibo of a member opened from 角色; never changed here, only left
# (and read: the profession tags of the members, tasks/battle_pass/soul.py)
from assets.battle_pass.asset import MENU_GOTO_TEAM  # noqa: E402

page_team = Page(TEAM_CHECK)
page_team.link(MENU_CLOSE, destination=page_menu)
page_menu.link(MENU_GOTO_TEAM, destination=page_team)

"""
Story (tasks/story): the quest log 任务 and the dialog 时间调整.
The quest log opens from the note icon of the world HUD or 任务 of the main menu, its X goes back where it came from.
The dialog 时间调整 is the sun next to the level of the main menu, 取消 closes it.
"""
from assets.story.quest.asset import QUEST_CHECK  # noqa: E402
from assets.story.time.asset import TIME_CANCEL, TIME_CHECK  # noqa: E402

MAIN_GOTO_QUEST = ClickButton((41, 165, 74, 194), name='MAIN_GOTO_QUEST')
MENU_GOTO_QUEST = ClickButton((733, 23, 764, 50), name='MENU_GOTO_QUEST')
MENU_GOTO_TIME = ClickButton((538, 64, 563, 89), name='MENU_GOTO_TIME')

page_quest = Page(QUEST_CHECK)
page_main.link(MAIN_GOTO_QUEST, destination=page_quest)
page_menu.link(MENU_GOTO_QUEST, destination=page_quest)
page_quest.link(MENU_CLOSE, destination=page_main)
page_time = Page(TIME_CHECK)
page_menu.link(MENU_GOTO_TIME, destination=page_time)
page_time.link(TIME_CANCEL, destination=page_menu)

"""
星律 offering (tasks/oculus): 织补星律, the panel the interaction of a 星脉节点 opens in the world;
its X goes back to the world.
"""
from assets.oculus.asset import OCULUS_CHECK, OCULUS_CLOSE  # noqa: E402

page_oculus = Page(OCULUS_CHECK)
page_oculus.link(OCULUS_CLOSE, destination=page_main)

"""
World shops (tasks/shop/world.py): the NPC shops of the world that sell for 尤尼, opened from an interaction row.
Its X shows the scene behind it, MENU_CLOSE does not match it (live 2026-12-17: colour difference 29).
"""
from assets.shop.world.asset import WORLD_SHOP_CHECK, WORLD_SHOP_CLOSE  # noqa: E402

page_world_shop = Page(WORLD_SHOP_CHECK)
page_world_shop.link(WORLD_SHOP_CLOSE, destination=page_main)
