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


class ShopEvent(a.GroupBase):
    Enable: bool = True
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
