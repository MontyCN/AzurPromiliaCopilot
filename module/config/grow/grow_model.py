import typing as t

import alasio.config.alasio.group_export as a
import msgspec as m
import typing_extensions as e


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m module.config.gen ```

LITERAL_Grow_GearEquip = t.Literal['empty', 'one_key', 'keep']
LITERAL_Grow_GearOrder = t.Literal['guide', 'all']


class Grow(a.GroupBase):
    DailyQuest: bool = True
    TeamLevel: bool = True
    TeamKibo: bool = True
    QueueKibo: bool = True
    TeamGear: bool = False
    GearEquip: LITERAL_Grow_GearEquip = 'empty'
    GearOrder: LITERAL_Grow_GearOrder = 'guide'
    TeamSoul: bool = False
    TeamStar: bool = False
    TeamRankUp: bool = False
    RankUpBoss: bool = False
    TargetLevel: e.Annotated[int, m.Meta(ge=0, le=100)] = 0
    CrystalReserve: e.Annotated[int, m.Meta(ge=0, le=9999)] = 2
    FruitReserve: e.Annotated[int, m.Meta(ge=0, le=9999)] = 2
    UniReserve: e.Annotated[int, m.Meta(ge=0, le=99999999)] = 100000
    DungeonInterval: e.Annotated[int, m.Meta(ge=0, le=24)] = 3


LITERAL_BagBox_Select = t.Literal['plan', 'never']


class BagBox(a.GroupBase):
    Random: bool = True
    Select: LITERAL_BagBox_Select = 'never'
    NextTeam: bool = True
    RuneCraft: bool = True


LITERAL_Planner_Mode = t.Literal['auto', 'custom']


class Planner(a.GroupBase):
    Mode: LITERAL_Planner_Mode = 'auto'
    NextCap: bool = True
    LaterSquad: bool = False


LITERAL_PlannerCharacter1_Character = t.Literal[
    'none', 'team1', 'team2', 'team3', 'avatar', 'CharacterKit_101003', 'CharacterKit_101007', 'CharacterKit_101008',
    'CharacterKit_101010', 'CharacterKit_101014', 'CharacterKit_102001', 'CharacterKit_103002', 'CharacterKit_104001',
    'CharacterKit_107001', 'CharacterKit_107002', 'CharacterKit_107003', 'CharacterKit_108001', 'CharacterKit_108002',
    'CharacterKit_108003', 'CharacterKit_108005', 'CharacterKit_109001', 'CharacterKit_109002', 'CharacterKit_111001',
    'CharacterKit_112001', 'CharacterKit_112002', 'CharacterKit_199003', 'CharacterKit_199008',
]


class PlannerCharacter1(a.GroupBase):
    Character: LITERAL_PlannerCharacter1_Character = 'team1'
    Level: e.Annotated[int, m.Meta(ge=0, le=100)] = 0
    Soul: bool = True
    Gear: bool = True
    Star: bool = True
    Kibo: bool = True


class PlannerCharacter2(a.GroupBase):
    Character: LITERAL_PlannerCharacter1_Character = 'team2'
    Level: e.Annotated[int, m.Meta(ge=0, le=100)] = 0
    Soul: bool = True
    Gear: bool = True
    Star: bool = True
    Kibo: bool = True


class PlannerCharacter3(a.GroupBase):
    Character: LITERAL_PlannerCharacter1_Character = 'team3'
    Level: e.Annotated[int, m.Meta(ge=0, le=100)] = 0
    Soul: bool = True
    Gear: bool = True
    Star: bool = True
    Kibo: bool = True


class PlannerCharacter4(a.GroupBase):
    Character: LITERAL_PlannerCharacter1_Character = 'none'
    Level: e.Annotated[int, m.Meta(ge=0, le=100)] = 0
    Soul: bool = True
    Gear: bool = True
    Star: bool = True
    Kibo: bool = True


class PlanOverall(a.DashboardPlanner):
    pass


class PlanExp(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class PlanUni(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class PlanFruit(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class PlanCharacter1(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class PlanCharacter2(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class PlanCharacter3(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class PlanCharacter4(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class KiboGrow(a.GroupBase):
    Evolve: bool = False
    Vein: bool = True
    FactorFruit: bool = True
    Mutation: bool = True
    UniReserve: e.Annotated[int, m.Meta(ge=0, le=99999999)] = 200000
    MutationBudget: e.Annotated[int, m.Meta(ge=0, le=100)] = 10


class KiboPlanner(a.GroupBase):
    Mode: LITERAL_Planner_Mode = 'auto'
    MaxCodexGoals: e.Annotated[int, m.Meta(ge=0, le=20)] = 5
    MaxLabourGoals: e.Annotated[int, m.Meta(ge=0, le=10)] = 4
    DefaultTrainAttempts: e.Annotated[int, m.Meta(ge=0, le=100)] = 0
    DefaultPotentialLevel: e.Annotated[int, m.Meta(ge=1, le=9)] = 5


LITERAL_KiboPlannerSlot1_Species = t.Literal[
    '_none', 'KiboSpecies_500220', 'KiboSpecies_500313', 'KiboSpecies_500537', 'KiboSpecies_500364',
    'KiboSpecies_500042', 'KiboSpecies_500185', 'KiboSpecies_500360', 'KiboSpecies_500069', 'KiboSpecies_500070',
    'KiboSpecies_500079', 'KiboSpecies_500080', 'KiboSpecies_500081', 'KiboSpecies_500609', 'KiboSpecies_500610',
    'KiboSpecies_500611', 'KiboSpecies_500054', 'KiboSpecies_500055', 'KiboSpecies_500056', 'KiboSpecies_500304',
    'KiboSpecies_500305', 'KiboSpecies_500306', 'KiboSpecies_500026', 'KiboSpecies_500110', 'KiboSpecies_500111',
    'KiboSpecies_500764', 'KiboSpecies_500765', 'KiboSpecies_500766', 'KiboSpecies_500544', 'KiboSpecies_500258',
    'KiboSpecies_500259', 'KiboSpecies_500260', 'KiboSpecies_500244', 'KiboSpecies_500245', 'KiboSpecies_500246',
    'KiboSpecies_500261', 'KiboSpecies_500262', 'KiboSpecies_500263', 'KiboSpecies_500399', 'KiboSpecies_500214',
    'KiboSpecies_500215', 'KiboSpecies_500216', 'KiboSpecies_500211', 'KiboSpecies_500212', 'KiboSpecies_500097',
    'KiboSpecies_500098', 'KiboSpecies_500932', 'KiboSpecies_500933', 'KiboSpecies_500186', 'KiboSpecies_500187',
    'KiboSpecies_500419', 'KiboSpecies_500420', 'KiboSpecies_500421', 'KiboSpecies_500254', 'KiboSpecies_500255',
    'KiboSpecies_500256', 'KiboSpecies_500025', 'KiboSpecies_500057', 'KiboSpecies_500231', 'KiboSpecies_500812',
    'KiboSpecies_500813', 'KiboSpecies_500814', 'KiboSpecies_500516', 'KiboSpecies_500517', 'KiboSpecies_500518',
    'KiboSpecies_500293', 'KiboSpecies_500294', 'KiboSpecies_500295', 'KiboSpecies_500319', 'KiboSpecies_500320',
    'KiboSpecies_500321', 'KiboSpecies_500040', 'KiboSpecies_500041', 'KiboSpecies_500082', 'KiboSpecies_500576',
    'KiboSpecies_500078', 'KiboSpecies_500167', 'KiboSpecies_500168', 'KiboSpecies_500043', 'KiboSpecies_500044',
    'KiboSpecies_500045', 'KiboSpecies_500573', 'KiboSpecies_500574', 'KiboSpecies_500575', 'KiboSpecies_500752',
    'KiboSpecies_500490', 'KiboSpecies_500064', 'KiboSpecies_500065', 'KiboSpecies_500353', 'KiboSpecies_500207',
    'KiboSpecies_500208', 'KiboSpecies_500209', 'KiboSpecies_500129', 'KiboSpecies_500130', 'KiboSpecies_500131',
    'KiboSpecies_500368', 'KiboSpecies_500369', 'KiboSpecies_500370', 'KiboSpecies_500467', 'KiboSpecies_500468',
    'KiboSpecies_500357', 'KiboSpecies_500358', 'KiboSpecies_500037', 'KiboSpecies_500038', 'KiboSpecies_500039',
    'KiboSpecies_500020', 'KiboSpecies_500021', 'KiboSpecies_500022', 'KiboSpecies_500469', 'KiboSpecies_500470',
    'KiboSpecies_500058', 'KiboSpecies_500605', 'KiboSpecies_500606', 'KiboSpecies_500815', 'KiboSpecies_500816',
    'KiboSpecies_500247', 'KiboSpecies_500248', 'KiboSpecies_500249', 'KiboSpecies_500135', 'KiboSpecies_500137',
    'KiboSpecies_500083', 'KiboSpecies_500084', 'KiboSpecies_500085', 'KiboSpecies_500051', 'KiboSpecies_500052',
    'KiboSpecies_500053', 'KiboSpecies_500138', 'KiboSpecies_500139', 'KiboSpecies_500140', 'KiboSpecies_500713',
    'KiboSpecies_500714', 'KiboSpecies_500715', 'KiboSpecies_500066', 'KiboSpecies_500067', 'KiboSpecies_500068',
    'KiboSpecies_500117', 'KiboSpecies_500118', 'KiboSpecies_500354', 'KiboSpecies_500355', 'KiboSpecies_500179',
    'KiboSpecies_500180', 'KiboSpecies_500181', 'KiboSpecies_500557', 'KiboSpecies_500558', 'KiboSpecies_500599',
    'KiboSpecies_500600', 'KiboSpecies_500601', 'KiboSpecies_500751', 'KiboSpecies_500753', 'KiboSpecies_500750',
    'KiboSpecies_500023', 'KiboSpecies_500024', 'KiboSpecies_500817', 'KiboSpecies_500818', 'KiboSpecies_500896',
    'KiboSpecies_500897', 'KiboSpecies_500093', 'KiboSpecies_500156', 'KiboSpecies_500157', 'KiboSpecies_500158',
    'KiboSpecies_500001', 'KiboSpecies_500092', 'KiboSpecies_500133', 'KiboSpecies_500134', 'KiboSpecies_500206',
    'KiboSpecies_500365', 'KiboSpecies_500366', 'KiboSpecies_500367', 'KiboSpecies_500095', 'KiboSpecies_500096',
    'KiboSpecies_500819', 'KiboSpecies_500820', 'KiboSpecies_500371', 'KiboSpecies_500602', 'KiboSpecies_500747',
    'KiboSpecies_500297', 'KiboSpecies_500298', 'KiboSpecies_500120', 'KiboSpecies_500035', 'KiboSpecies_500123',
    'KiboSpecies_500124', 'KiboSpecies_500125', 'KiboSpecies_500046', 'KiboSpecies_500047', 'KiboSpecies_500048',
    'KiboSpecies_500164', 'KiboSpecies_500165', 'KiboSpecies_500166', 'KiboSpecies_500748', 'KiboSpecies_500132',
    'KiboSpecies_500213', 'KiboSpecies_500005', 'KiboSpecies_500006', 'KiboSpecies_500007', 'KiboSpecies_500126',
    'KiboSpecies_500127', 'KiboSpecies_500128', 'KiboSpecies_500147', 'KiboSpecies_500148', 'KiboSpecies_500149',
    'KiboSpecies_500114', 'KiboSpecies_500115', 'KiboSpecies_500116', 'KiboSpecies_500002', 'KiboSpecies_500003',
    'KiboSpecies_500004', 'KiboSpecies_500173', 'KiboSpecies_500174', 'KiboSpecies_500175',
]
LITERAL_KiboPlannerSlot1_GoalKind = t.Literal['codex', 'combat_build', 'labour_build', 'factor_farm']
LITERAL_KiboPlannerSlot1_TargetDna = t.Literal[
    'KiboDna_533801', 'KiboDna_533802', 'KiboDna_533803', 'KiboDna_533804', 'KiboDna_533805', 'KiboDna_533806',
    'KiboDna_533807', 'KiboDna_533808', 'KiboDna_533809', 'KiboDna_533810', 'KiboDna_533811', 'KiboDna_533812',
    'KiboDna_533813', 'KiboDna_533814', 'KiboDna_533815', 'KiboDna_533816', 'KiboDna_533817', 'KiboDna_533818',
    'KiboDna_533819', 'KiboDna_533820', 'KiboDna_533821', 'KiboDna_533823', 'KiboDna_533824', 'KiboDna_533825',
    'KiboDna_532040', 'KiboDna_532043', 'KiboDna_532046', 'KiboDna_532049', 'KiboDna_532052', 'KiboDna_532055',
    'KiboDna_532058', 'KiboDna_532061', 'KiboDna_532064', 'KiboDna_532067', 'KiboDna_532070', 'KiboDna_532073',
    'KiboDna_532076', 'KiboDna_532079', 'KiboDna_532082', 'KiboDna_532085', 'KiboDna_532088', 'KiboDna_532091',
    'KiboDna_532094', 'KiboDna_532097', 'KiboDna_532100', 'KiboDna_532103', 'KiboDna_533003', 'KiboDna_533006',
    'KiboDna_533009', 'KiboDna_533012', 'KiboDna_533015', 'KiboDna_533018', 'KiboDna_533021', 'KiboDna_533024',
    'KiboDna_533027', 'KiboDna_533030', 'KiboDna_533033', 'KiboDna_533036', 'KiboDna_533039', 'KiboDna_533042',
    'KiboDna_533045', 'KiboDna_533048', 'KiboDna_533051', 'KiboDna_533054', 'KiboDna_533057', 'KiboDna_533060',
    'KiboDna_533063', 'KiboDna_533066', 'KiboDna_533069', 'KiboDna_533072', 'KiboDna_533075', 'KiboDna_533078',
    'KiboDna_533081', 'KiboDna_533084', 'KiboDna_533087', 'KiboDna_533090', 'KiboDna_533093', 'KiboDna_533096',
    'KiboDna_533099', 'KiboDna_533102', 'KiboDna_536001', 'KiboDna_536002', 'KiboDna_536003', 'KiboDna_536004',
    'KiboDna_536005', 'KiboDna_536006', 'KiboDna_536007', 'KiboDna_536008', 'KiboDna_536009', 'KiboDna_536010',
    'KiboDna_536011', 'KiboDna_536012', 'KiboDna_536013', 'KiboDna_536014', 'KiboDna_536015', 'KiboDna_536016',
    'KiboDna_536017', 'KiboDna_536018', 'KiboDna_536019', 'KiboDna_536020', 'KiboDna_536021', 'KiboDna_536022',
    'KiboDna_536023', 'KiboDna_536024', 'KiboDna_536025', 'KiboDna_536026', 'KiboDna_536027', 'KiboDna_536028',
    'KiboDna_536029', 'KiboDna_536031', 'KiboDna_532039', 'KiboDna_532042', 'KiboDna_532045', 'KiboDna_532048',
    'KiboDna_532051', 'KiboDna_532054', 'KiboDna_532057', 'KiboDna_532060', 'KiboDna_532063', 'KiboDna_532066',
    'KiboDna_532069', 'KiboDna_532072', 'KiboDna_532075', 'KiboDna_532078', 'KiboDna_532081', 'KiboDna_532084',
    'KiboDna_532087', 'KiboDna_532090', 'KiboDna_532093', 'KiboDna_532096', 'KiboDna_532099', 'KiboDna_532102',
    'KiboDna_533002', 'KiboDna_533005', 'KiboDna_533008', 'KiboDna_533011', 'KiboDna_533014', 'KiboDna_533017',
    'KiboDna_533020', 'KiboDna_533023', 'KiboDna_533026', 'KiboDna_533029', 'KiboDna_533032', 'KiboDna_533035',
    'KiboDna_533038', 'KiboDna_533041', 'KiboDna_533044', 'KiboDna_533047', 'KiboDna_533050', 'KiboDna_533053',
    'KiboDna_533056', 'KiboDna_533059', 'KiboDna_533062', 'KiboDna_533065', 'KiboDna_533068', 'KiboDna_533071',
    'KiboDna_533074', 'KiboDna_533077', 'KiboDna_533080', 'KiboDna_533083', 'KiboDna_533086', 'KiboDna_533089',
    'KiboDna_533092', 'KiboDna_533095', 'KiboDna_533098', 'KiboDna_533101', 'KiboDna_532038', 'KiboDna_532041',
    'KiboDna_532044', 'KiboDna_532047', 'KiboDna_532050', 'KiboDna_532053', 'KiboDna_532056', 'KiboDna_532059',
    'KiboDna_532062', 'KiboDna_532065', 'KiboDna_532068', 'KiboDna_532071', 'KiboDna_532074', 'KiboDna_532077',
    'KiboDna_532080', 'KiboDna_532083', 'KiboDna_532086', 'KiboDna_532089', 'KiboDna_532092', 'KiboDna_532095',
    'KiboDna_532098', 'KiboDna_532101', 'KiboDna_533001', 'KiboDna_533004', 'KiboDna_533007', 'KiboDna_533010',
    'KiboDna_533013', 'KiboDna_533016', 'KiboDna_533019', 'KiboDna_533022', 'KiboDna_533025', 'KiboDna_533028',
    'KiboDna_533031', 'KiboDna_533034', 'KiboDna_533037', 'KiboDna_533040', 'KiboDna_533043', 'KiboDna_533046',
    'KiboDna_533049', 'KiboDna_533052', 'KiboDna_533055', 'KiboDna_533058', 'KiboDna_533061', 'KiboDna_533064',
    'KiboDna_533067', 'KiboDna_533070', 'KiboDna_533073', 'KiboDna_533076', 'KiboDna_533079', 'KiboDna_533082',
    'KiboDna_533085', 'KiboDna_533088', 'KiboDna_533091', 'KiboDna_533094', 'KiboDna_533097', 'KiboDna_533100',
    'KiboDna_531053', 'KiboDna_531054', 'KiboDna_531067', 'KiboDna_531123', 'KiboDna_531159', 'KiboDna_531160',
    'KiboDna_531019', 'KiboDna_531035', 'KiboDna_531068', 'KiboDna_531069', 'KiboDna_531096', 'KiboDna_531124',
]
LITERAL_KiboPlannerSlot1_RouteSource = t.Literal['auto', 'boss_only', 'wild_only', 'egg_only', 'all']


class KiboPlannerSlot1(a.GroupBase):
    Species: LITERAL_KiboPlannerSlot1_Species = '_none'
    GoalKind: LITERAL_KiboPlannerSlot1_GoalKind = 'combat_build'
    TargetCount: e.Annotated[int, m.Meta(ge=1, le=999)] = 1
    TargetLevel: e.Annotated[int, m.Meta(ge=0, le=100)] = 0
    TargetStarSoul: e.Annotated[int, m.Meta(ge=0, le=21)] = 21
    TrainAttempts: e.Annotated[int, m.Meta(ge=0, le=100)] = 0
    TargetPotential: e.Annotated[int, m.Meta(ge=0, le=9)] = 5
    TargetDna: t.Tuple[LITERAL_KiboPlannerSlot1_TargetDna, ...] = ()
    RouteSource: LITERAL_KiboPlannerSlot1_RouteSource = 'auto'


class KiboPlannerSlot2(a.GroupBase):
    Species: LITERAL_KiboPlannerSlot1_Species = '_none'
    GoalKind: LITERAL_KiboPlannerSlot1_GoalKind = 'combat_build'
    TargetCount: e.Annotated[int, m.Meta(ge=1, le=999)] = 1
    TargetLevel: e.Annotated[int, m.Meta(ge=0, le=100)] = 0
    TargetStarSoul: e.Annotated[int, m.Meta(ge=0, le=21)] = 21
    TrainAttempts: e.Annotated[int, m.Meta(ge=0, le=100)] = 0
    TargetPotential: e.Annotated[int, m.Meta(ge=0, le=9)] = 5
    TargetDna: t.Tuple[LITERAL_KiboPlannerSlot1_TargetDna, ...] = ()
    RouteSource: LITERAL_KiboPlannerSlot1_RouteSource = 'auto'


class KiboPlannerSlot3(a.GroupBase):
    Species: LITERAL_KiboPlannerSlot1_Species = '_none'
    GoalKind: LITERAL_KiboPlannerSlot1_GoalKind = 'combat_build'
    TargetCount: e.Annotated[int, m.Meta(ge=1, le=999)] = 1
    TargetLevel: e.Annotated[int, m.Meta(ge=0, le=100)] = 0
    TargetStarSoul: e.Annotated[int, m.Meta(ge=0, le=21)] = 21
    TrainAttempts: e.Annotated[int, m.Meta(ge=0, le=100)] = 0
    TargetPotential: e.Annotated[int, m.Meta(ge=0, le=9)] = 5
    TargetDna: t.Tuple[LITERAL_KiboPlannerSlot1_TargetDna, ...] = ()
    RouteSource: LITERAL_KiboPlannerSlot1_RouteSource = 'auto'


class KiboPlannerSlot4(a.GroupBase):
    Species: LITERAL_KiboPlannerSlot1_Species = '_none'
    GoalKind: LITERAL_KiboPlannerSlot1_GoalKind = 'combat_build'
    TargetCount: e.Annotated[int, m.Meta(ge=1, le=999)] = 1
    TargetLevel: e.Annotated[int, m.Meta(ge=0, le=100)] = 0
    TargetStarSoul: e.Annotated[int, m.Meta(ge=0, le=21)] = 21
    TrainAttempts: e.Annotated[int, m.Meta(ge=0, le=100)] = 0
    TargetPotential: e.Annotated[int, m.Meta(ge=0, le=9)] = 5
    TargetDna: t.Tuple[LITERAL_KiboPlannerSlot1_TargetDna, ...] = ()
    RouteSource: LITERAL_KiboPlannerSlot1_RouteSource = 'auto'


class KiboPlannerSlot5(a.GroupBase):
    Species: LITERAL_KiboPlannerSlot1_Species = '_none'
    GoalKind: LITERAL_KiboPlannerSlot1_GoalKind = 'combat_build'
    TargetCount: e.Annotated[int, m.Meta(ge=1, le=999)] = 1
    TargetLevel: e.Annotated[int, m.Meta(ge=0, le=100)] = 0
    TargetStarSoul: e.Annotated[int, m.Meta(ge=0, le=21)] = 21
    TrainAttempts: e.Annotated[int, m.Meta(ge=0, le=100)] = 0
    TargetPotential: e.Annotated[int, m.Meta(ge=0, le=9)] = 5
    TargetDna: t.Tuple[LITERAL_KiboPlannerSlot1_TargetDna, ...] = ()
    RouteSource: LITERAL_KiboPlannerSlot1_RouteSource = 'auto'


class Affinity(a.GroupBase):
    Buy: bool = True
    WeeklySpend: e.Annotated[int, m.Meta(ge=0, le=9999999)] = 80000
    CoinReserve: e.Annotated[int, m.Meta(ge=0, le=99999999)] = 100000


LITERAL_AffinitySpent_ServerUpdate = t.Literal['weekday1-04:00']


class AffinitySpent(a.DashboardAmount):
    ServerUpdate: LITERAL_AffinitySpent_ServerUpdate = 'weekday1-04:00'
