import typing as t

import alasio.config.alasio.group_export as a
import msgspec as m
import typing_extensions as e


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m module.config.gen ```

LITERAL_WorldExplore_Categories = t.Literal[
    'astraxiom', 'wumi', 'readable', 'scenic', 'facility', 'boss', 'puzzle', 'kibo_egg', 'chest', 'minigame',
]
LITERAL_WorldExplore_BossAction = t.Literal['catch_missing', 'catch_all', 'kill_only']
LITERAL_WorldExplore_PuzzleGrid = t.Literal['auto_setup', 'use_existing', 'squad_only']
LITERAL_WorldExplore_MinigameMode = t.Literal['after_pure', 'always', 'off']
LITERAL_WorldExplore_RegionMode = t.Literal['auto', 'lowest', 'custom']
LITERAL_WorldExplore_Regions = t.Literal[
    'MapRegion_100001', 'MapRegion_100002', 'MapRegion_100003', 'MapRegion_100004', 'MapRegion_100005',
    'MapRegion_101001', 'MapRegion_101002', 'MapRegion_101003', 'MapRegion_101004', 'MapPlane_200000',
]
LITERAL_WorldExplore_Planes = t.Literal['MapPlane_100000', 'MapPlane_101000', 'MapPlane_200000']


class WorldExplore(a.GroupBase):
    Categories: t.Tuple[LITERAL_WorldExplore_Categories, ...] = (
        'astraxiom', 'wumi', 'readable', 'scenic', 'facility', 'boss', 'puzzle', 'kibo_egg', 'chest',
    )
    BossAction: LITERAL_WorldExplore_BossAction = 'catch_missing'
    BossCardReserve: e.Annotated[int, m.Meta(ge=0, le=100)] = 5
    PuzzleGrid: LITERAL_WorldExplore_PuzzleGrid = 'auto_setup'
    PuzzleGridOrder: str = '火,风,地,木,冰,水,雷,光,暗'
    IncludeChests: bool = True
    MinigameMode: LITERAL_WorldExplore_MinigameMode = 'after_pure'
    ChallengeOnly: bool = False
    CombatSquad: bool = True
    RegionMode: LITERAL_WorldExplore_RegionMode = 'auto'
    Regions: t.Tuple[LITERAL_WorldExplore_Regions, ...] = (
        'MapRegion_100001', 'MapRegion_100002', 'MapRegion_100003', 'MapRegion_100004', 'MapRegion_100005',
        'MapRegion_101001', 'MapRegion_101002', 'MapRegion_101003', 'MapRegion_101004', 'MapPlane_200000',
    )
    Planes: t.Tuple[LITERAL_WorldExplore_Planes, ...] = ('MapPlane_100000', 'MapPlane_101000', 'MapPlane_200000')
    AutoCalibrate: bool = True
    ResetRegions: t.Tuple[LITERAL_WorldExplore_Regions, ...] = ()
    AutoContinue: bool = True
    TimeLimit: e.Annotated[int, m.Meta(ge=5, le=240)] = 30


class MountFeed(a.GroupBase):
    Enable: bool = True
    SatietyThreshold: e.Annotated[int, m.Meta(ge=10, le=80)] = 30
    SkipIfOnlyRaw: bool = True


class ExploreCurrentScan(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class ExploreRegion100001(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class ExploreRegion100002(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class ExploreRegion100003(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class ExploreRegion100004(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class ExploreRegion100005(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class ExploreRegion101001(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class ExploreRegion101002(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class ExploreRegion101003(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class ExploreRegion101004(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class ExploreRegion200000(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


LITERAL_ExploreReset_Action = t.Literal['calibrate_and_reset', 'calibrate_only', 'reset_offline']
LITERAL_ExploreReset_Scope = t.Literal['mismatch_only', 'all', 'pure', 'chest', 'minigame', 'failed']


class ExploreReset(a.GroupBase):
    Action: LITERAL_ExploreReset_Action = 'calibrate_and_reset'
    Regions: t.Tuple[LITERAL_WorldExplore_Regions, ...] = ()
    Scope: LITERAL_ExploreReset_Scope = 'mismatch_only'


class Chest(a.GroupBase):
    DailyOnly: bool = False
    AllOneTime: bool = True
    WeeklyTarget: e.Annotated[int, m.Meta(ge=0, le=999)] = 10
    RegionMode: LITERAL_WorldExplore_RegionMode = 'auto'
    Regions: t.Tuple[LITERAL_WorldExplore_Regions, ...] = (
        'MapRegion_100001', 'MapRegion_100002', 'MapRegion_100003', 'MapRegion_100004', 'MapRegion_100005',
        'MapRegion_101001', 'MapRegion_101002', 'MapRegion_101003', 'MapRegion_101004', 'MapPlane_200000',
    )
    ResetRegions: t.Tuple[LITERAL_WorldExplore_Regions, ...] = ()
    Planes: t.Tuple[LITERAL_WorldExplore_Planes, ...] = ('MapPlane_100000', 'MapPlane_101000', 'MapPlane_200000')
    TimeLimit: e.Annotated[int, m.Meta(ge=5, le=240)] = 60


LITERAL_Gather_Targets = t.Literal[
    'GatherNeeds', 'GatherEgg', 'GatherCategory_1', 'GatherCategory_2', 'GatherCategory_3', 'GatherCategory_4',
    'GatherCategory_5', 'GatherItem_1001', 'GatherItem_1002', 'GatherItem_1003', 'GatherItem_1004', 'GatherItem_1005',
    'GatherItem_1006', 'GatherItem_1007', 'GatherItem_1008', 'GatherItem_1009', 'GatherItem_2001', 'GatherItem_2002',
    'GatherItem_2003', 'GatherItem_2004', 'GatherItem_2005', 'GatherItem_2006', 'GatherItem_2007', 'GatherItem_2008',
    'GatherItem_2009', 'GatherItem_3001', 'GatherItem_3002', 'GatherItem_3003', 'GatherItem_3004', 'GatherItem_4001',
    'GatherItem_4002', 'GatherItem_4003', 'GatherItem_4004', 'GatherItem_4005', 'GatherItem_4006', 'GatherItem_4007',
    'GatherItem_4008', 'GatherItem_4009', 'GatherItem_4010', 'GatherItem_4011', 'GatherItem_5001', 'GatherItem_5002',
    'GatherItem_5003', 'GatherItem_5004', 'GatherItem_5006', 'GatherItem_5007', 'GatherItem_5009', 'GatherItem_5011',
    'GatherItem_5012', 'GatherItem_5013', 'GatherItem_5014', 'GatherItem_5017', 'GatherItem_5018', 'GatherItem_5023',
    'GatherItem_5025',
]
LITERAL_Gather_Order = t.Literal['efficient', 'listed']
LITERAL_Gather_Planes = t.Literal['MapPlane_100000', 'MapPlane_101000']


class Gather(a.GroupBase):
    Targets: t.Tuple[LITERAL_Gather_Targets, ...] = ('GatherEgg', 'GatherCategory_5')
    Order: LITERAL_Gather_Order = 'efficient'
    Planes: t.Tuple[LITERAL_Gather_Planes, ...] = ('MapPlane_100000', 'MapPlane_101000')
    TimeLimit: e.Annotated[int, m.Meta(ge=5, le=240)] = 30
    EggTimeLimit: e.Annotated[int, m.Meta(ge=1, le=60)] = 10


class Explore(a.GroupBase):
    Planes: t.Tuple[LITERAL_Gather_Planes, ...] = ('MapPlane_100000', 'MapPlane_101000')
    TimeLimit: e.Annotated[int, m.Meta(ge=5, le=240)] = 30


class Oculus(a.GroupBase):
    Handled: str = ''
