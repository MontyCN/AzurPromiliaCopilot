import typing as t

import alasio.config.alasio.group_export as a
import msgspec as m
import typing_extensions as e


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m module.config.gen ```

class Home(a.GroupBase):
    RunInterval: e.Annotated[int, m.Meta(ge=1, le=24)] = 4
    CoinGuide: bool = False
    SellBoosted: bool = False
    SellSurplus: bool = False


class HomeCollect(a.GroupBase):
    Enable: bool = True


LITERAL_HomeFarm_Filler = t.Literal['economy', 'slow', 'fast', 'none']


class HomeFarm(a.GroupBase):
    Enable: bool = True
    Filler: LITERAL_HomeFarm_Filler = 'economy'
    SeedReserve: e.Annotated[int, m.Meta(ge=0, le=9999)] = 10
    BuySeeds: bool = True
    CoinReserve: e.Annotated[int, m.Meta(ge=0, le=9999999)] = 20000
    DailySpend: e.Annotated[int, m.Meta(ge=0, le=100000)] = 2000
    BuyDailyPacks: bool = False
    SeedShopDay: str = ''


LITERAL_HomeFruitTree_ClearCrop = t.Literal['never', 'ripe', 'growing']


class HomeFruitTree(a.GroupBase):
    Enable: bool = True
    ClearCrop: LITERAL_HomeFruitTree_ClearCrop = 'ripe'


class HomeBuild(a.GroupBase):
    Enable: bool = False
    Expanded: int = 0
    ExpandTried: str = ''


LITERAL_HomeCook_Recipe = t.Literal[
    'HomeCooking_1001', 'HomeCooking_1002', 'HomeCooking_1003', 'HomeCooking_1004', 'HomeCooking_1005',
    'HomeCooking_1006', 'HomeCooking_1007', 'HomeCooking_1008', 'HomeCooking_1009', 'HomeCooking_1010',
    'HomeCooking_1011', 'HomeCooking_1012', 'HomeCooking_1013', 'HomeCooking_1014', 'HomeCooking_1015',
    'HomeCooking_1016', 'HomeCooking_1017', 'HomeCooking_1018', 'HomeCooking_1019', 'HomeCooking_1020',
    'HomeCooking_1021', 'HomeCooking_1022', 'HomeCooking_1023', 'HomeCooking_1024', 'HomeCooking_1025',
    'HomeCooking_1026', 'HomeCooking_1027', 'HomeCooking_1034', 'HomeCooking_1035', 'HomeCooking_1037',
    'HomeCooking_1038', 'HomeCooking_1039', 'HomeCooking_1041', 'HomeCooking_1043', 'HomeCooking_1044',
    'HomeCooking_1045', 'HomeCooking_1046', 'HomeCooking_1048', 'HomeCooking_1049', 'HomeCooking_1051',
    'HomeCooking_1054', 'HomeCooking_1055', 'HomeCooking_1062', 'HomeCooking_1063',
]


class HomeCook(a.GroupBase):
    Recipe: LITERAL_HomeCook_Recipe = 'HomeCooking_1051'
    TargetStock: e.Annotated[int, m.Meta(ge=1, le=999)] = 20
    MaterialReserve: e.Annotated[int, m.Meta(ge=0, le=9999)] = 0


LITERAL_HomeFeed_Foods = t.Literal[
    'HomeFood_306000', 'HomeFood_306001', 'HomeFood_306002', 'HomeFood_306003', 'HomeFood_306004', 'HomeFood_306006',
    'HomeFood_306012', 'HomeFood_307000', 'HomeFood_307001', 'HomeFood_307002', 'HomeFood_307003', 'HomeFood_307004',
    'HomeFood_307005', 'HomeFood_307006', 'HomeFood_307007', 'HomeFood_307008', 'HomeFood_307009', 'HomeFood_307010',
    'HomeFood_307011', 'HomeFood_307012', 'HomeFood_307013', 'HomeFood_307014', 'HomeFood_307015', 'HomeFood_307016',
    'HomeFood_307017', 'HomeFood_602001', 'HomeFood_602002', 'HomeFood_602003', 'HomeFood_9000101', 'HomeFood_9000102',
    'HomeFood_9000103', 'HomeFood_9000104', 'HomeFood_9000105', 'HomeFood_9000201', 'HomeFood_9000202',
    'HomeFood_9000203', 'HomeFood_9000204', 'HomeFood_9000205', 'HomeFood_9000301', 'HomeFood_9000302',
    'HomeFood_9000303', 'HomeFood_9000304', 'HomeFood_9000305', 'HomeFood_9000401', 'HomeFood_9000402',
    'HomeFood_9000403', 'HomeFood_9000404', 'HomeFood_9000405', 'HomeFood_9000601', 'HomeFood_9000602',
    'HomeFood_9000603', 'HomeFood_9000604', 'HomeFood_9000605', 'HomeFood_9000701', 'HomeFood_9000702',
    'HomeFood_9000703', 'HomeFood_9000704', 'HomeFood_9000705', 'HomeFood_9001001', 'HomeFood_9001002',
    'HomeFood_9001003', 'HomeFood_9001004', 'HomeFood_9001005', 'HomeFood_9001101', 'HomeFood_9001102',
    'HomeFood_9001103', 'HomeFood_9001104', 'HomeFood_9001105', 'HomeFood_9001201', 'HomeFood_9001202',
    'HomeFood_9001203', 'HomeFood_9001204', 'HomeFood_9001205', 'HomeFood_9001401', 'HomeFood_9001402',
    'HomeFood_9001403', 'HomeFood_9001404', 'HomeFood_9001405', 'HomeFood_9001501', 'HomeFood_9001502',
    'HomeFood_9001503', 'HomeFood_9001504', 'HomeFood_9001505', 'HomeFood_9001601', 'HomeFood_9001602',
    'HomeFood_9001603', 'HomeFood_9001604', 'HomeFood_9001605', 'HomeFood_9001701', 'HomeFood_9001702',
    'HomeFood_9001703', 'HomeFood_9001704', 'HomeFood_9001705', 'HomeFood_9001801', 'HomeFood_9001802',
    'HomeFood_9001803', 'HomeFood_9001804', 'HomeFood_9001805', 'HomeFood_9002101', 'HomeFood_9002102',
    'HomeFood_9002103', 'HomeFood_9002104', 'HomeFood_9002105', 'HomeFood_9002401', 'HomeFood_9002402',
    'HomeFood_9002403', 'HomeFood_9002404', 'HomeFood_9002405', 'HomeFood_9002501', 'HomeFood_9002502',
    'HomeFood_9002503', 'HomeFood_9002504', 'HomeFood_9002505', 'HomeFood_9002601', 'HomeFood_9002602',
    'HomeFood_9002603', 'HomeFood_9002604', 'HomeFood_9002605', 'HomeFood_9002701', 'HomeFood_9002702',
    'HomeFood_9002703', 'HomeFood_9002704', 'HomeFood_9002705', 'HomeFood_9002901', 'HomeFood_9002902',
    'HomeFood_9002903', 'HomeFood_9002904', 'HomeFood_9002905', 'HomeFood_9003001', 'HomeFood_9003002',
    'HomeFood_9003003', 'HomeFood_9003004', 'HomeFood_9003005', 'HomeFood_9003101', 'HomeFood_9003102',
    'HomeFood_9003103', 'HomeFood_9003104', 'HomeFood_9003105', 'HomeFood_9003201', 'HomeFood_9003202',
    'HomeFood_9003203', 'HomeFood_9003204', 'HomeFood_9003205', 'HomeFood_9003301', 'HomeFood_9003302',
    'HomeFood_9003303', 'HomeFood_9003304', 'HomeFood_9003305', 'HomeFood_9003401', 'HomeFood_9003402',
    'HomeFood_9003403', 'HomeFood_9003404', 'HomeFood_9003405', 'HomeFood_9003501', 'HomeFood_9003502',
    'HomeFood_9003503', 'HomeFood_9003504', 'HomeFood_9003505', 'HomeFood_9003601', 'HomeFood_9003602',
    'HomeFood_9003603', 'HomeFood_9003604', 'HomeFood_9003605', 'HomeFood_9003901', 'HomeFood_9003902',
    'HomeFood_9003903', 'HomeFood_9003904', 'HomeFood_9003905', 'HomeFood_9004001', 'HomeFood_9004101',
    'HomeFood_9004102', 'HomeFood_9004103', 'HomeFood_9004104', 'HomeFood_9004105', 'HomeFood_9004201',
    'HomeFood_9004202', 'HomeFood_9004203', 'HomeFood_9004204', 'HomeFood_9004205', 'HomeFood_9004301',
    'HomeFood_9004302', 'HomeFood_9004303', 'HomeFood_9004304', 'HomeFood_9004305', 'HomeFood_9004501',
    'HomeFood_9004601', 'HomeFood_9004602', 'HomeFood_9004603', 'HomeFood_9004604', 'HomeFood_9004605',
    'HomeFood_9004801', 'HomeFood_9004901', 'HomeFood_9004902', 'HomeFood_9004903', 'HomeFood_9004904',
    'HomeFood_9004905', 'HomeFood_9005101', 'HomeFood_9005102', 'HomeFood_9005103', 'HomeFood_9005104',
    'HomeFood_9005105', 'HomeFood_9005301', 'HomeFood_9005302', 'HomeFood_9005303', 'HomeFood_9005304',
    'HomeFood_9005305', 'HomeFood_9005501', 'HomeFood_9005502', 'HomeFood_9005503', 'HomeFood_9005504',
    'HomeFood_9005505', 'HomeFood_9005601', 'HomeFood_9005701', 'HomeFood_9005702', 'HomeFood_9005703',
    'HomeFood_9005704', 'HomeFood_9005705', 'HomeFood_9005801', 'HomeFood_9005802', 'HomeFood_9005803',
    'HomeFood_9005804', 'HomeFood_9005805', 'HomeFood_9006001', 'HomeFood_9006002', 'HomeFood_9006003',
    'HomeFood_9006004', 'HomeFood_9006005', 'HomeFood_9006201', 'HomeFood_9006301', 'HomeFood_9006302',
    'HomeFood_9006303', 'HomeFood_9006304', 'HomeFood_9006305', 'HomeFood_9006401', 'HomeFood_9006402',
    'HomeFood_9006403', 'HomeFood_9006404', 'HomeFood_9006405', 'HomeFood_9006701', 'HomeFood_9006702',
    'HomeFood_9006703', 'HomeFood_9006704', 'HomeFood_9006705', 'HomeFood_9007401', 'HomeFood_9007402',
    'HomeFood_9007403', 'HomeFood_9007404', 'HomeFood_9007405', 'HomeFood_9007501', 'HomeFood_9007502',
    'HomeFood_9007503', 'HomeFood_9007504', 'HomeFood_9007505',
]


class HomeFeed(a.GroupBase):
    Enable: bool = True
    TargetSatiety: e.Annotated[int, m.Meta(ge=0, le=99999)] = 1000
    Foods: t.Tuple[LITERAL_HomeFeed_Foods, ...] = (
        'HomeFood_9002901', 'HomeFood_9002902', 'HomeFood_9002903', 'HomeFood_9002904', 'HomeFood_9002905',
    )


class HomeHatch(a.GroupBase):
    Incubate: bool = True
    CardReserve: e.Annotated[int, m.Meta(ge=0, le=9999)] = 20


class HomeLabour(a.GroupBase):
    Enable: bool = True
    Balance: bool = False
    Swap: bool = False
    Equipped: str = ''
    UpgradeDay: str = ''


LITERAL_HomeRanch_Replace = t.Literal['auto', 'empty_only', 'mine_only', 'any']


class HomeRanch(a.GroupBase):
    Enable: bool = True
    Replace: LITERAL_HomeRanch_Replace = 'auto'
    KeepCurrent: bool = False
    Protected: str = ''


class HomeTech(a.GroupBase):
    Enable: bool = True
    Day: str = ''


class HomeTotem(a.GroupBase):
    Buy: bool = True
    Upgrade: bool = False
    CoinReserve: e.Annotated[int, m.Meta(ge=0, le=99999999)] = 300000
    MaxCost: e.Annotated[int, m.Meta(ge=0, le=99999999)] = 200000
    Day: str = ''


class HomeForge(a.GroupBase):
    Enable: bool = True
    WeeklyTarget: e.Annotated[int, m.Meta(ge=0, le=20)] = 5


class HomeMill(a.GroupBase):
    TargetStock: e.Annotated[int, m.Meta(ge=0, le=9999)] = 100
    CropReserve: e.Annotated[int, m.Meta(ge=0, le=99999)] = 100
    Filler: bool = True


LITERAL_HomeProduce_Orders = t.Literal['high', 'middle', 'normal']
LITERAL_HomeProduce_BasicCard = t.Literal[
    'auto', 'HomeProduct_501001', 'HomeProduct_501002', 'HomeProduct_501003', 'none',
]
LITERAL_HomeProduce_BlueCard = t.Literal['auto', 'HomeProduct_501004', 'HomeProduct_501005', 'none']
LITERAL_HomeProduce_BossCard = t.Literal[
    'auto', 'HomeProduct_501006', 'HomeProduct_501007', 'HomeProduct_501008', 'HomeProduct_501009', 'none',
]


class HomeProduce(a.GroupBase):
    Orders: t.Tuple[LITERAL_HomeProduce_Orders, ...] = ('high', 'middle', 'normal')
    MaterialReserve: e.Annotated[int, m.Meta(ge=0, le=99999)] = 100
    CraftSaddles: bool = True
    CraftCards: bool = True
    BasicCard: LITERAL_HomeProduce_BasicCard = 'auto'
    BasicCardTarget: e.Annotated[int, m.Meta(ge=0, le=999)] = 30
    BlueCard: LITERAL_HomeProduce_BlueCard = 'auto'
    BlueCardTarget: e.Annotated[int, m.Meta(ge=0, le=999)] = 20
    BossCard: LITERAL_HomeProduce_BossCard = 'auto'
    BossCardTarget: e.Annotated[int, m.Meta(ge=0, le=999)] = 10


class HomeOrder(a.GroupBase):
    Enable: bool = True
    MaxSubmit: e.Annotated[int, m.Meta(ge=0, le=15)] = 15
    Refresh: bool = True


LITERAL_HomeLoop_Mode = t.Literal['off', 'dry_run']


class HomeLoop(a.GroupBase):
    Mode: LITERAL_HomeLoop_Mode = 'off'
