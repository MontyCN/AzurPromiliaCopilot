import typing as t

import alasio.config.alasio.group_export as a
import msgspec as m
import typing_extensions as e


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m module.config.gen ```

LITERAL_Game_Platform = t.Literal['android', 'cloud_web']
LITERAL_Game_PackageName = t.Literal[
    'auto', 'com.manjuu.promilia', 'com.manjuu.promilia.bilibili', 'cn_bilibili_cloud', 'com.Yostar.AzurpromiliaJP',
    'custom',
]


class Game(a.GroupBase):
    Platform: LITERAL_Game_Platform = 'android'
    PackageName: LITERAL_Game_PackageName = 'auto'
    CustomPackage: str = ''


LITERAL_CloudGame_Provider = t.Literal['official', 'bilibili', 'custom']
LITERAL_CloudGame_Quality = t.Literal['raw', 'uhd', 'hd', 'sd']
LITERAL_CloudGame_Fps = t.Literal['30', '60']


class CloudGame(a.GroupBase):
    Provider: LITERAL_CloudGame_Provider = 'official'
    CustomUrl: str = ''
    BrowserPath: str = 'auto'
    Headless: bool = True
    Quality: LITERAL_CloudGame_Quality = 'raw'
    Fps: LITERAL_CloudGame_Fps = '30'
    IdleExit: bool = True


class TaskTurns(a.GroupBase):
    ExploreShare: e.Annotated[int, m.Meta(ge=1, le=4)] = 2


LITERAL_ErrorHandling_OtherDevice = t.Literal['wait', 'stop']
LITERAL_ErrorHandling_FirstVisitGuide = t.Literal['stop', 'skip']


class ErrorHandling(a.GroupBase):
    OtherDevice: LITERAL_ErrorHandling_OtherDevice = 'wait'
    OtherDeviceMinutes: e.Annotated[int, m.Meta(ge=5, le=720)] = 30
    FirstVisitGuide: LITERAL_ErrorHandling_FirstVisitGuide = 'stop'


LITERAL_Notify_Channel = t.Literal[
    'onepush', 'bark', 'serverchan', 'pushplus', 'wechatwork', 'dingtalk', 'lark', 'telegram', 'discord', 'ntfy',
]
LITERAL_Notify_Language = t.Literal['zh-CN', 'en-US']


class Notify(a.GroupBase):
    Channel: LITERAL_Notify_Channel = 'onepush'
    Key: str = ''
    Target: str = ''
    Language: LITERAL_Notify_Language = 'zh-CN'
    Stop: bool = True
    Pause: bool = True
    NeedYou: bool = True
    SpecialKibo: bool = True
    Report: bool = True


class DailyReport(a.GroupBase):
    Hour: e.Annotated[int, m.Meta(ge=0, le=23)] = 22
