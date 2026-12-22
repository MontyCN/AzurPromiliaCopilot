import typing as t

import alasio.config.alasio.group_export as a
import msgspec as m
import typing_extensions as e


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m module.config.gen ```

LITERAL_ShopCrisis_Filter = t.Literal[
    'gacha', 'stamina', 'permanent', 'runes', 'gear', 'kibo', 'materials', 'exp', 'cards', 'eggs', 'evolution', 'gifts',
    'buildings', 'books', 'currency', 'home', 'training',
]


class ShopCrisis(a.GroupBase):
    Enable: bool = True
    Filter: t.Tuple[LITERAL_ShopCrisis_Filter, ...] = (
        'gacha', 'runes', 'gear', 'kibo', 'materials', 'exp', 'cards', 'eggs',
    )


class ShopDusk(a.GroupBase):
    Enable: bool = True
    Filter: t.Tuple[LITERAL_ShopCrisis_Filter, ...] = (
        'gacha', 'runes', 'gear', 'kibo', 'materials', 'exp', 'cards', 'eggs',
    )


class ShopStarTrack(a.GroupBase):
    Enable: bool = True
    Filter: t.Tuple[LITERAL_ShopCrisis_Filter, ...] = (
        'gacha', 'runes', 'gear', 'kibo', 'materials', 'exp', 'cards', 'eggs',
    )


class ShopShiny(a.GroupBase):
    Enable: bool = True
    Filter: t.Tuple[LITERAL_ShopCrisis_Filter, ...] = (
        'gacha', 'stamina', 'permanent', 'runes', 'gear', 'kibo', 'materials', 'exp', 'eggs', 'cards',
    )
    WeeklySpend: e.Annotated[int, m.Meta(ge=0, le=9999999)] = 50000
    CoinReserve: e.Annotated[int, m.Meta(ge=0, le=9999999)] = 20000


LITERAL_ShopEvent_First = t.Literal[
    '纯粹忆痕', '琉璃卷云', '翠华响', '云啸风吟', '星云同声', '心之回响', '织造图谱', '源金果', '今日风平浪静', '青华幼狐', '青华幼狐的回响', '永耀之星辰·煌', '传奇星赐启辉礼盒',
    '特级星赐启辉礼盒', '高级星赐启辉礼盒', '高级首领星赐秘礼', '中级首领星赐秘礼', '波力果', '命灯笼', '鳞壳果', '尖尖果', '刺球果', '灵晶果', '无瑕的星结卡', '鎏光的星结卡',
    '幻彩的灵粹', '萦光的灵粹', '完美的源脉果', '饱满的源脉果', '纯粹的星脉结晶', '纯澈的星脉结晶', '涌动的灵粹', '凝聚的灵粹', '普通的灵粹', '成熟的源脉果', '青涩的源脉果', '甘甜星语果',
    '清甜星语果', '散月之华', '彼岸之影', '暗华缭乱', '勇者的锐意', '勇者的篇章', '曦光回响礼盒', '尤尼*2500',
]


class ShopEvent(a.GroupBase):
    Enable: bool = True
    First: t.Tuple[LITERAL_ShopEvent_First, ...] = ()
    Filter: t.Tuple[LITERAL_ShopCrisis_Filter, ...] = (
        'gacha', 'runes', 'gear', 'currency', 'kibo', 'materials', 'exp', 'cards',
    )


LITERAL_ShopTickets_ServerUpdate = t.Literal['weekday1-04:00']


class ShopTickets(a.DashboardAmount):
    ServerUpdate: LITERAL_ShopTickets_ServerUpdate = 'weekday1-04:00'


class ShopShinySpent(a.DashboardAmount):
    ServerUpdate: LITERAL_ShopTickets_ServerUpdate = 'weekday1-04:00'


class SchedulerSpecialExchange(a.SchedulerEnable):
    ServerUpdate: LITERAL_ShopTickets_ServerUpdate = 'weekday1-04:00'


class SpecialExchange(a.GroupBase):
    Filter: t.Tuple[LITERAL_ShopCrisis_Filter, ...] = (
        'gacha', 'runes', 'gear', 'kibo', 'materials', 'exp', 'cards', 'eggs',
    )
    ShellReserve: e.Annotated[int, m.Meta(ge=0, le=99999)] = 0


class WorldShop(a.GroupBase):
    Filter: t.Tuple[LITERAL_ShopCrisis_Filter, ...] = ('gacha', 'runes', 'kibo', 'materials', 'home', 'exp', 'cards')
    UniReserve: e.Annotated[int, m.Meta(ge=0, le=99999999)] = 0


LITERAL_WorldShopSpent_ServerUpdate = t.Literal['04:00']


class WorldShopSpent(a.DashboardAmount):
    ServerUpdate: LITERAL_WorldShopSpent_ServerUpdate = '04:00'
