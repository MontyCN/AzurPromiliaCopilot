from dataclasses import dataclass
from typing import Tuple

from module.ocr.keyword import Keyword


@dataclass(repr=False, eq=False)
class DuelArea(Keyword):
    """A region level of the kibo duels (kibo_duel_area_level), named 新芽山谷·Ⅱ"""

    # 1 新芽山谷, 2 弗利斯城邦
    area: int
    level: int
    # Region duel exp from this level to the next, 0 at the top
    exp: int
    # 秘虹晶 of the level reward
    crystals: int
    # ((type, id, amount), ...) of the level reward
    reward: Tuple[tuple, ...]
    # Side quest (强者对决) that opens the next level once the duelists of this one are beaten, 0 if none
    quest: int
    quest_cn: str
    quest_jp: str


@dataclass(repr=False, eq=False)
class DuelQuestStage(Keyword):
    """A kibo duel of a side quest (kibo_duel rows 3001 and on), cn/jp is the name of the one to beat"""

    recommend_level: int


@dataclass(repr=False, eq=False)
class DuelStage(Keyword):
    """
    A kibo duel against a duelist of the world (kibo_duel row), cn/jp is the duelist's name.
    A duelist has a stage per tier (燎焰: 1001 简单难度 at tier I, 1079 普通难度 at tier VIII).
    """

    # 'region' (地区挑战, 1001-1100) or 'commission' (挑战委托 chapters, 2001-2090)
    kind: str
    # 1 新芽山谷, 2 弗利斯城邦
    area: int
    # Region level the duelist offers this stage at (0 for the commissions)
    tier: int
    recommend_level: int
    difficulty: str
    difficulty_jp: str
    # The duelist in the world: world_spawner id, map plane and (x, z); plane 0 if not placed in a known map
    spawner: int
    plane: int
    position: Tuple[float, float]
    # Where he is to be talked to in that plane, `position` first (a layer of the map may put him elsewhere)
    positions: Tuple[Tuple[float, float], ...]
    # '' he stands at one of `positions`, 'walk' he goes from one to the other and stands at each for 20 s and more
    # (莱拉伊), 'run' he runs along them without a stop (阿拿)
    gait: str
    # Height (y) of each of `positions`: 赫露娅 stands on a bridge 161.8 m up, the ground under it is no way to her
    heights: Tuple[float, ...]
    # A trial lineup (试用对决阵容) comes with the stage, own kibo fill its empty slots
    trial: bool
    # First win loot
    kibo_exp: int
    region_exp: int
    # Region level from which auto battle is allowed, 0 if never
    auto_tier: int
    # Kibo species of the opponent's deck
    enemies: Tuple[int, ...]

    @property
    def height(self):
        return self.heights[0]
