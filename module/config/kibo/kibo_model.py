import typing as t

import alasio.config.alasio.group_export as a
import msgspec as m
import typing_extensions as e


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m module.config.gen ```

LITERAL_KiboCatch_Mode = t.Literal['codex', 'farm', 'planner']
LITERAL_KiboCatch_Species = t.Literal[
    'any', 'KiboSpecies_500001', 'KiboSpecies_500003', 'KiboSpecies_500004', 'KiboSpecies_500006', 'KiboSpecies_500020',
    'KiboSpecies_500021', 'KiboSpecies_500022', 'KiboSpecies_500023', 'KiboSpecies_500024', 'KiboSpecies_500025',
    'KiboSpecies_500037', 'KiboSpecies_500038', 'KiboSpecies_500039', 'KiboSpecies_500040', 'KiboSpecies_500041',
    'KiboSpecies_500043', 'KiboSpecies_500044', 'KiboSpecies_500045', 'KiboSpecies_500046', 'KiboSpecies_500047',
    'KiboSpecies_500048', 'KiboSpecies_500057', 'KiboSpecies_500058', 'KiboSpecies_500064', 'KiboSpecies_500065',
    'KiboSpecies_500066', 'KiboSpecies_500067', 'KiboSpecies_500068', 'KiboSpecies_500069', 'KiboSpecies_500070',
    'KiboSpecies_500082', 'KiboSpecies_500083', 'KiboSpecies_500084', 'KiboSpecies_500085', 'KiboSpecies_500092',
    'KiboSpecies_500093', 'KiboSpecies_500095', 'KiboSpecies_500096', 'KiboSpecies_500097', 'KiboSpecies_500098',
    'KiboSpecies_500110', 'KiboSpecies_500115', 'KiboSpecies_500120', 'KiboSpecies_500123', 'KiboSpecies_500124',
    'KiboSpecies_500127', 'KiboSpecies_500129', 'KiboSpecies_500130', 'KiboSpecies_500132', 'KiboSpecies_500133',
    'KiboSpecies_500134', 'KiboSpecies_500138', 'KiboSpecies_500148', 'KiboSpecies_500149', 'KiboSpecies_500156',
    'KiboSpecies_500157', 'KiboSpecies_500158', 'KiboSpecies_500165', 'KiboSpecies_500166', 'KiboSpecies_500180',
    'KiboSpecies_500181', 'KiboSpecies_500182', 'KiboSpecies_500186', 'KiboSpecies_500187', 'KiboSpecies_500206',
    'KiboSpecies_500207', 'KiboSpecies_500208', 'KiboSpecies_500209', 'KiboSpecies_500213', 'KiboSpecies_500215',
    'KiboSpecies_500216', 'KiboSpecies_500220', 'KiboSpecies_500244', 'KiboSpecies_500248', 'KiboSpecies_500255',
    'KiboSpecies_500256', 'KiboSpecies_500258', 'KiboSpecies_500261', 'KiboSpecies_500293', 'KiboSpecies_500304',
    'KiboSpecies_500313', 'KiboSpecies_500354', 'KiboSpecies_500355', 'KiboSpecies_500357', 'KiboSpecies_500365',
    'KiboSpecies_500366', 'KiboSpecies_500367', 'KiboSpecies_500368', 'KiboSpecies_500369', 'KiboSpecies_500370',
    'KiboSpecies_500371', 'KiboSpecies_500399', 'KiboSpecies_500468', 'KiboSpecies_500469', 'KiboSpecies_500470',
    'KiboSpecies_500516', 'KiboSpecies_500517', 'KiboSpecies_500562', 'KiboSpecies_500574', 'KiboSpecies_500599',
    'KiboSpecies_500600',
]
LITERAL_KiboCatch_Card = t.Literal['cheapest', 'white', 'green', 'blue', 'purple', 'gold']
LITERAL_KiboCatch_FarmSpecies = t.Literal[
    'KiboSpecies_500537', 'KiboSpecies_500364', 'KiboSpecies_500042', 'KiboSpecies_500185', 'KiboSpecies_500360',
    'KiboSpecies_500212', 'KiboSpecies_500933', 'KiboSpecies_500187', 'KiboSpecies_500256', 'KiboSpecies_500231',
    'KiboSpecies_500814', 'KiboSpecies_500295', 'KiboSpecies_500082', 'KiboSpecies_500209', 'KiboSpecies_500131',
    'KiboSpecies_500370', 'KiboSpecies_500816', 'KiboSpecies_500053', 'KiboSpecies_500140', 'KiboSpecies_500715',
    'KiboSpecies_500068', 'KiboSpecies_500601', 'KiboSpecies_500024', 'KiboSpecies_500367', 'KiboSpecies_500820',
    'KiboSpecies_500213', 'KiboSpecies_500220', 'KiboSpecies_500313', 'KiboSpecies_500069', 'KiboSpecies_500070',
    'KiboSpecies_500304', 'KiboSpecies_500305', 'KiboSpecies_500306', 'KiboSpecies_500110', 'KiboSpecies_500258',
    'KiboSpecies_500244', 'KiboSpecies_500261', 'KiboSpecies_500399', 'KiboSpecies_500214', 'KiboSpecies_500215',
    'KiboSpecies_500216', 'KiboSpecies_500211', 'KiboSpecies_500097', 'KiboSpecies_500098', 'KiboSpecies_500932',
    'KiboSpecies_500186', 'KiboSpecies_500419', 'KiboSpecies_500420', 'KiboSpecies_500421', 'KiboSpecies_500254',
    'KiboSpecies_500255', 'KiboSpecies_500025', 'KiboSpecies_500057', 'KiboSpecies_500812', 'KiboSpecies_500813',
    'KiboSpecies_500516', 'KiboSpecies_500517', 'KiboSpecies_500518', 'KiboSpecies_500293', 'KiboSpecies_500294',
    'KiboSpecies_500040', 'KiboSpecies_500041', 'KiboSpecies_500576', 'KiboSpecies_500043', 'KiboSpecies_500044',
    'KiboSpecies_500045', 'KiboSpecies_500573', 'KiboSpecies_500574', 'KiboSpecies_500575', 'KiboSpecies_500064',
    'KiboSpecies_500065', 'KiboSpecies_500353', 'KiboSpecies_500207', 'KiboSpecies_500208', 'KiboSpecies_500129',
    'KiboSpecies_500130', 'KiboSpecies_500368', 'KiboSpecies_500369', 'KiboSpecies_500467', 'KiboSpecies_500468',
    'KiboSpecies_500357', 'KiboSpecies_500358', 'KiboSpecies_500037', 'KiboSpecies_500038', 'KiboSpecies_500039',
    'KiboSpecies_500020', 'KiboSpecies_500021', 'KiboSpecies_500022', 'KiboSpecies_500469', 'KiboSpecies_500470',
    'KiboSpecies_500058', 'KiboSpecies_500605', 'KiboSpecies_500606', 'KiboSpecies_500247', 'KiboSpecies_500248',
    'KiboSpecies_500249', 'KiboSpecies_500135', 'KiboSpecies_500137', 'KiboSpecies_500083', 'KiboSpecies_500084',
    'KiboSpecies_500085', 'KiboSpecies_500051', 'KiboSpecies_500052', 'KiboSpecies_500138', 'KiboSpecies_500139',
    'KiboSpecies_500713', 'KiboSpecies_500714', 'KiboSpecies_500066', 'KiboSpecies_500067', 'KiboSpecies_500117',
    'KiboSpecies_500118', 'KiboSpecies_500354', 'KiboSpecies_500355', 'KiboSpecies_500179', 'KiboSpecies_500180',
    'KiboSpecies_500181', 'KiboSpecies_500557', 'KiboSpecies_500558', 'KiboSpecies_500599', 'KiboSpecies_500600',
    'KiboSpecies_500023', 'KiboSpecies_500817', 'KiboSpecies_500818', 'KiboSpecies_500896', 'KiboSpecies_500897',
    'KiboSpecies_500093', 'KiboSpecies_500156', 'KiboSpecies_500157', 'KiboSpecies_500158', 'KiboSpecies_500001',
    'KiboSpecies_500092', 'KiboSpecies_500133', 'KiboSpecies_500134', 'KiboSpecies_500206', 'KiboSpecies_500365',
    'KiboSpecies_500366', 'KiboSpecies_500095', 'KiboSpecies_500096', 'KiboSpecies_500819', 'KiboSpecies_500371',
    'KiboSpecies_500120', 'KiboSpecies_500035', 'KiboSpecies_500123', 'KiboSpecies_500124', 'KiboSpecies_500046',
    'KiboSpecies_500047', 'KiboSpecies_500048', 'KiboSpecies_500164', 'KiboSpecies_500165', 'KiboSpecies_500166',
    'KiboSpecies_500132', 'KiboSpecies_500005', 'KiboSpecies_500006', 'KiboSpecies_500007', 'KiboSpecies_500126',
    'KiboSpecies_500127', 'KiboSpecies_500147', 'KiboSpecies_500148', 'KiboSpecies_500149', 'KiboSpecies_500114',
    'KiboSpecies_500115', 'KiboSpecies_500002', 'KiboSpecies_500003', 'KiboSpecies_500004', 'KiboSpecies_500173',
    'KiboSpecies_500174', 'KiboSpecies_500175',
]
LITERAL_KiboCatch_FarmAction = t.Literal['catch', 'hunt']
LITERAL_KiboCatch_FarmMethod = t.Literal['auto', 'boss_only', 'wild_only']
LITERAL_KiboCatch_ShinyBossAction = t.Literal['abort', 'starlink_only']


class KiboCatch(a.GroupBase):
    Mode: LITERAL_KiboCatch_Mode = 'codex'
    DailyTarget: e.Annotated[int, m.Meta(ge=0, le=30)] = 1
    WeeklyTarget: e.Annotated[int, m.Meta(ge=0, le=100)] = 20
    TimeLimit: e.Annotated[int, m.Meta(ge=5, le=120)] = 20
    CodexHunt: bool = False
    Species: LITERAL_KiboCatch_Species = 'any'
    Card: LITERAL_KiboCatch_Card = 'cheapest'
    CardReserve: e.Annotated[int, m.Meta(ge=0, le=9999)] = 5
    FarmSpecies: LITERAL_KiboCatch_FarmSpecies = 'KiboSpecies_500185'
    FarmFamily: bool = True
    FarmAction: LITERAL_KiboCatch_FarmAction = 'catch'
    FarmRotation: bool = True
    FarmMethod: LITERAL_KiboCatch_FarmMethod = 'auto'
    FarmCount: e.Annotated[int, m.Meta(ge=1, le=999)] = 30
    BossCardReserve: e.Annotated[int, m.Meta(ge=0, le=999)] = 5
    ShinyBossAction: LITERAL_KiboCatch_ShinyBossAction = 'abort'


LITERAL_KiboCollect_Scope = t.Literal['all', 'explore']
LITERAL_KiboCollect_Area = t.Literal['all', 'valley', 'village', 'city']
LITERAL_KiboCollect_MapOrder = t.Literal['lowest', 'valley', 'city']


class KiboCollect(a.GroupBase):
    Scope: LITERAL_KiboCollect_Scope = 'all'
    Goal: e.Annotated[int, m.Meta(ge=1, le=5)] = 5
    Area: LITERAL_KiboCollect_Area = 'all'
    MapOrder: LITERAL_KiboCollect_MapOrder = 'lowest'
    Card: LITERAL_KiboCatch_Card = 'cheapest'
    CardReserve: e.Annotated[int, m.Meta(ge=0, le=9999)] = 20
    TimeLimit: e.Annotated[int, m.Meta(ge=5, le=120)] = 30


LITERAL_KiboRare_Search = t.Literal['notify', 'search']


class KiboRare(a.GroupBase):
    Search: LITERAL_KiboRare_Search = 'notify'
    TimeLimit: e.Annotated[int, m.Meta(ge=5, le=120)] = 25


LITERAL_KiboBox_ReleaseMode = t.Literal['off', 'preview', 'nearly_full', 'always']
LITERAL_KiboBox_ReleaseGrade = t.Literal['D', 'C', 'B', 'A']


class KiboBox(a.GroupBase):
    BoxPages: e.Annotated[int, m.Meta(ge=1, le=20)] = 3
    AutoLockPrecious: bool = True
    ReleaseMode: LITERAL_KiboBox_ReleaseMode = 'off'
    ReleaseThreshold: e.Annotated[int, m.Meta(ge=50, le=100)] = 90
    ReleaseGrade: LITERAL_KiboBox_ReleaseGrade = 'B'
    KeepPurpleGenes: bool = True
    ReservePerSpecies: e.Annotated[int, m.Meta(ge=1, le=10)] = 3
    ReleaseKeepSpecies: str = ''
    ReleasePerRun: e.Annotated[int, m.Meta(ge=1, le=30)] = 10
    ReleasePreviewed: str = ''
    AutoRelease: bool = False


LITERAL_KiboDuel_Area = t.Literal['map', 'floris', 'sprout']


class KiboDuel(a.GroupBase):
    Challenge: bool = True
    Area: LITERAL_KiboDuel_Area = 'map'
    DailyTarget: e.Annotated[int, m.Meta(ge=0, le=5)] = 1
    WeeklyTarget: e.Annotated[int, m.Meta(ge=0, le=21)] = 3


LITERAL_KiboSkill_Preset = t.Literal[5, 6, 7, 8, 9, 10]


class KiboSkill(a.GroupBase):
    Preset: LITERAL_KiboSkill_Preset = 10
    TimeLimit: e.Annotated[int, m.Meta(ge=5, le=120)] = 20


LITERAL_SchedulerCodex_ServerUpdate = t.Literal['weekday1-04:00']


class SchedulerCodex(a.SchedulerEnable):
    ServerUpdate: LITERAL_SchedulerCodex_ServerUpdate = 'weekday1-04:00'


LITERAL_SpecialKibo_OffColor = t.Literal['catch', 'notify', 'wait']
LITERAL_SpecialKibo_Rare = t.Literal['notify', 'wait', 'weaken']
LITERAL_SpecialKibo_Card = t.Literal['best', 'purple', 'blue']
LITERAL_SpecialKibo_Unproven = t.Literal['usual', 'strict']


class SpecialKibo(a.GroupBase):
    OffColor: LITERAL_SpecialKibo_OffColor = 'catch'
    Flash: LITERAL_SpecialKibo_OffColor = 'catch'
    StarColor: LITERAL_SpecialKibo_OffColor = 'catch'
    Rare: LITERAL_SpecialKibo_Rare = 'notify'
    RareRate: e.Annotated[int, m.Meta(ge=10, le=100)] = 60
    Card: LITERAL_SpecialKibo_Card = 'best'
    CardReserve: e.Annotated[int, m.Meta(ge=0, le=999)] = 5
    CatchCards: e.Annotated[int, m.Meta(ge=1, le=200)] = 15
    CatchMinutes: e.Annotated[int, m.Meta(ge=3, le=60)] = 15
    Unproven: LITERAL_SpecialKibo_Unproven = 'usual'
