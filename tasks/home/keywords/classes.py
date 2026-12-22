from dataclasses import dataclass
from typing import ClassVar, NamedTuple, Tuple

from module.ocr.keyword import Keyword


class Material(NamedTuple):
    """One ingredient; `items` are the accepted item ids (several qualities of one crop)"""
    amount: int
    items: Tuple[int, ...]
    # If its quality makes the quality of the dish (calculateNeedMaterial), else needed as well
    # (uncalculateNeedMaterial, e.g. the 新鲜的禽肉 of 禽肉卷饼)
    quality: bool = True


@dataclass(repr=False, eq=False)
class HomeBuilding(Keyword):
    """A building group of 家园 (home_building_group), e.g. 工作台, 烹饪锅"""
    instances: ClassVar = {}

    type: int
    # home_building row ids of each level, level 1 first
    levels: Tuple[int, ...]
    # Recipe tab ids the building produces
    tabs: Tuple[str, ...]
    # Production (home_building_production of its first level that has one): production group of the recipes,
    # queue rows, the kibo job (HomeLaborJob), the work types (KiboLabour ids) and body sizes of the kibo it takes
    production_group: int = 0
    queues: int = 0
    job: int = 0
    labor_types: Tuple[int, ...] = ()
    pet_sizes: Tuple[int, ...] = ()
    # ((home level, buildings more), ...) from home_building_num, see HomeLevel.caps
    limits: Tuple[tuple, ...] = ()
    # How the production panel lists the recipes (productListype): 2 a list with the name in each cell, else a grid
    # with the name under each picture
    list_type: int = 0
    # ((work type, kibo), ...) the building takes: a production building one kibo of its first work type (any of
    # labor_types will do), a gathering building (林果园, the mines, 元素祭坛, 投食点) one of its type, the 耕作小屋 one
    # per farm job (播种 and 收获: 耕作, 灌溉: 浇水)
    labor_places: Tuple[tuple, ...] = ()
    # Footprint on the homestead grid of its first level (home_object.homeItemSize): (x, y) cells of a metre
    size: tuple = ()
    # Pixel-art sprite of the building on 建筑管理 (home_building.buildingPixelIcon) and exported template
    pixel_icon: str = ''
    pixel_icon_file: str = ''


@dataclass(repr=False, eq=False)
class HomeProduct(Keyword):
    """A production recipe (game table products), named after its output item"""
    instances: ClassVar = {}

    # (table, id, amount) of the output
    output: tuple
    # ((table, id, amount), ...) fixed materials
    materials: Tuple[tuple, ...]
    time: int
    tab: str
    type: int
    # Production groups of the buildings that make it (home_building_production.groupId), e.g. (4, 17)
    group: Tuple[int, ...] = ()
    # One material of each slot: (((table, id, amount), ...), ...), e.g. 木炭 from 软木 or 硬木
    choices: Tuple[tuple, ...] = ()
    # Most made by one production run
    limit: int = 0
    # Satiety spent per unit crafted (products.satietyCost)
    satiety: int = 0
    # unlockCondition of the table: '11012#<HomeTechnology type>#<level>', '2004#<星识等级>', '12045#<task>#<step>'
    unlock: str = ''
    # HomeTechnology id of an unlock '11012#<type>#<level>', 星识等级 of an unlock '2004#<level>', else 0
    technology: int = 0
    player_level: int = 0
    # True if quick crafting (bypassing queue timer) is enabled (isQuickProduct)
    is_quick_product: bool = False


@dataclass(repr=False, eq=False)
class HomeCooking(Keyword):
    """A cooking recipe (products_multi_quality), e.g. 小份波波饼"""
    instances: ClassVar = {}

    materials: Tuple[Material, ...]
    # ((quality, product id, output item id), ...)
    variants: Tuple[tuple, ...]
    # Base cooking time in seconds of quality 1
    time: int


@dataclass(repr=False, eq=False)
class HomeSeed(Keyword):
    """A seed of 家园 (home_seeds), named after the seed item, e.g. 普通金麦种子"""
    instances: ClassVar = {}

    crop: str
    crop_id: int
    star: int
    seed_item: int
    # (item id, amount) harvested per seed
    harvest: tuple
    # Seconds from planting to the first harvest, every growth stage
    grow_seconds: int
    need_water: int
    # Fruit trees: seconds from one harvest to the next (they go back to the pre-harvest stage); 0 for a plant
    # harvested once
    regrow_seconds: int = 0
    # home_crop_type: 1 粮食, 2 蔬菜, 3 果树, 4 药植, 5 纺织
    crop_type: int = 0
    # Odds in ‱ of the three exclusive seed outcomes of a harvest (corpUpgrade): (next-star seed, the same seed,
    # no seed); () if the plant gives no seed back
    seed_odds: Tuple[int, ...] = ()
    # HomeSeed id of the next star, 0 at the top star
    next_star: int = 0
    # (width, height) on the field, (2, 2) for most crops, (4, 4) for the big trees
    size: tuple = (0, 0)
    # home_fieldtype ids it grows on, e.g. (1, 3) 旱田 and 良田
    field_types: Tuple[int, ...] = ()


@dataclass(repr=False, eq=False)
class HomeFood(Keyword):
    """A food item (game table food), named after the item"""
    instances: ClassVar = {}

    food_type: int
    # Satiety it puts into the homestead's satiety bag the kibo work on (food.satietyScore)
    pet_satiety: int


@dataclass(repr=False, eq=False)
class HomeOrder(Keyword):
    """An order of 订单看板 (home_exchange_order). Names repeat across factions, use find_all()"""
    instances: ClassVar = {}

    level: int
    faction: int
    # ((table, id, amount), ...)
    needs: Tuple[tuple, ...]
    reward: Tuple[tuple, ...]
    # First and last 星识等级 it comes to the board at
    player_levels: Tuple[int, ...] = ()


@dataclass(repr=False, eq=False)
class HomeLevel(Keyword):
    """A level of 家园 (home_level), HomeLevel_1 ... HomeLevel_100"""
    instances: ClassVar = {}

    level: int
    # Home exp to the next level
    exp: int
    # Kibo that work at home, sent out (派遣), on the ranch
    worker_max: int
    dispatch_worker_max: int
    pasture_worker_max: int
    # Satiety the 奇波餐桌 holds
    table_food_max: int
    # ((HomeBuilding id, buildings allowed), ...) at this level, of the groups whose limit grows with the level,
    # e.g. the fields 2016 旱田 and 2033 良田; cap() has every group
    caps: Tuple[tuple, ...]
    # ((table, id, amount), ...) for reaching it
    reward: Tuple[tuple, ...] = ()
    # Fields allowed at this level: the caps of the field groups (home_fieldtype: 旱田 and 良田)
    plots: int = 0

    def cap(self, group):
        """
        Args:
            group: HomeBuilding or its id

        Returns:
            int: Buildings of the group allowed at this level
        """
        ident = int(getattr(group, 'id', group))
        caps = dict(self.caps)
        if ident in caps:
            return caps[ident]
        building = HomeBuilding.instances.get(ident)
        return sum(add for level, add in building.limits if level <= self.level) if building else 0


@dataclass(repr=False, eq=False)
class HomeLaborType(Keyword):
    """A work type of the kibo (home_labor_type), e.g. 伐木, 耕作; the same ids as KiboLabour"""
    instances: ClassVar = {}

    # Effects of its score (HomeLaborEfficiency fields), e.g. ('GatherTimeReduct',)
    effects: Tuple[str, ...]
    parameter: int


@dataclass(repr=False, eq=False)
class HomeLaborEfficiency(Keyword):
    """What a labour score does (home_labor_efficiency), HomeLaborEfficiency_<score>, values in ‱"""
    instances: ClassVar = {}

    score: int
    time_reduct: int
    seed_recycle: int
    seed_harvest: int
    water_time_reduct: int
    accessory_time_reduct: int
    gather_time_reduct: int
    egg_time_reduct: int
    pasture_time_reduct: int


@dataclass(repr=False, eq=False)
class HomeLaborJob(Keyword):
    """A job a kibo does (home_labor_capacity), e.g. 播种, 林果园, 熔炉"""
    instances: ClassVar = {}

    labor_type: int
    # (seconds, satiety): the kibo spends `satiety` every `seconds` of the job, () if it spends none
    satiety: tuple


@dataclass(repr=False, eq=False)
class HomeTalent(Keyword):
    """A home talent of the kibo at one level (home_talent); KiboSpecies.talents name the groups"""
    instances: ClassVar = {}

    group: int
    level: int
    labor_type: int
    job: int
    buffs: Tuple[int, ...]
    # buffParams of the table, e.g. '300' (‱) or '1000#1'
    buff_params: str


@dataclass(repr=False, eq=False)
class HomeSellPrice(Keyword):
    """What the 交易站 pays for an item (home_exchange_item), named after the item"""
    instances: ClassVar = {}

    # (table, id)
    item: tuple
    # 闪亮的硬币 (Currency 103)
    price: int


@dataclass(repr=False, eq=False)
class HomeShopGoods(Keyword):
    """A good of the 栗栗花商店 shops (goods), e.g. 金麦种子*10 of 栗栗花商店-种子商店 (shop 200001)"""
    instances: ClassVar = {}

    shop: int
    # (table, id, amount) one purchase gives, (table, id, amount) it costs
    item: tuple
    cost: tuple
    # Purchases until the next refresh
    limit: int
    # (refreshType, refreshTypeParam) of the table, e.g. (4, '040000') daily at 04:00, (1, '') never
    refresh: tuple
    # 星识等级 needed, 0 if none
    player_level: int
    order: int


@dataclass(repr=False, eq=False)
class HomeTechnology(Keyword):
    """A level of a home technology (home_technology), e.g. 精炼工艺 1"""
    instances: ClassVar = {}

    level: int
    type: int
    point: int
    player_level: int
    home_level: int
    new_products: Tuple[int, ...]
    buffs: Tuple[int, ...]
    buff_params: str


@dataclass(repr=False, eq=False)
class HomeForging(Keyword):
    """A recipe of the 锻造铺 (accessory_product), an accessory of a dungeon difficulty"""
    instances: ClassVar = {}

    # ((table, id, amount), ...)
    materials: Tuple[tuple, ...]
    # One material of each slot: (((table, id, amount), ...), ...)
    choices: Tuple[tuple, ...]
    # The unit of HomeProduct.time
    time: int
    limit: int
    satiety: int
    # unlockCondition of the table, e.g. '13112#30104#1'
    condition: str
    dungeon: int
    difficulty: int
    drop: int


@dataclass(repr=False, eq=False)
class HomeBuildingRecipe(Keyword):
    """
    A 工作台 recipe that makes a building (products rows with a home_building output), named after it: tab '301'
    生产 the buildings and fields (旱田), tab '303' the decorations (篝火柱)
    """
    instances: ClassVar = {}

    # HomeBuilding (building group) id, and the home_building row (level) it makes, one of HomeBuilding.levels
    building: int
    level: int
    tab: str
    # ((table, id, amount), ...)
    materials: Tuple[tuple, ...]
    # One material of each slot: (((table, id, amount), ...), ...)
    choices: Tuple[tuple, ...]
    # The unit of HomeProduct.time
    time: int
    limit: int
    satiety: int
    # unlockCondition of the table: '11012#<HomeTechnology type>#<level>' a technology level, '2004#<星识等级>',
    # '12045#<task>#<step>' a story step, '61001#<faction>#<level>' a reputation level
    unlock: str
    # HomeTechnology id of an unlock '11012#<type>#<level>', 星识等级 of an unlock '2004#<level>', else 0
    technology: int = 0
    player_level: int = 0
    # Production groups of the buildings that make it: 1 the 工作台, 20 the 工作室 (熔炼铺 / 制革铺 are made only there)
    group: Tuple[int, ...] = ()


@dataclass(repr=False, eq=False)
class HomeSaddleRecipe(Keyword):
    """
    A 工作台 / 工作室 recipe that makes a mount saddle (products rows with a mount_saddle output, tab '1009' 冒险).
    """
    instances: ClassVar = {}

    # mount_saddle id and mount / KiboSpecies id (from mount.json unlock == saddle)
    saddle: int
    kibo: int
    # mount.json moveType (e.g. '2', '1|2', '2|3', '6', '5', '1|3', '1')
    move_type: str
    # Production groups of buildings that make it: (1, 20) for 工作台+工作室, (20,) for 工作室 only
    group: Tuple[int, ...]
    tab: str
    # ((table, id, amount), ...)
    materials: Tuple[tuple, ...]
    time: int
    limit: int
    satiety: int
    unlock: str = ''
    technology: int = 0
    player_level: int = 0


@dataclass(repr=False, eq=False)
class HomeRanchDrop(Keyword):
    """What a kibo makes on the ranch (home_drop rows of pet_home_talent.farmProducts)"""
    instances: ClassVar = {}

    item: int
    min: int
    max: int
    # ‱
    rate: int
    # dropTime of the table
    drop_time: int
    # KiboSpecies ids that make it
    species: Tuple[int, ...]


@dataclass(repr=False, eq=False)
class HomeBlock(Keyword):
    """
    An area of the homestead (home_block), e.g. 1号建筑区: build areas (block_type 0) where fields and buildings go,
    the ranch (2), the strolling areas (99). Corners are world (x, z) metres of plane 701001, one grid cell a metre.
    """
    instances: ClassVar = {}

    group: int
    level: int
    sequence: int
    block_type: int
    # (x, z) corners, () where the table has none (the ranch)
    start: tuple = ()
    end: tuple = ()
    # (x, y) cells
    size: tuple = ()
    # Raw unlock condition, e.g. '11009|2': 11009 HomeLevel = 家园扩建等级 (the expansion level) 2
    unlock: str = ''
