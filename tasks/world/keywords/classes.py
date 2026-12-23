from dataclasses import dataclass
from typing import Optional, Tuple

from module.ocr.keyword import Keyword


@dataclass(repr=False, eq=False)
class WorldBoss(Keyword):
    """
    A boss or elite of the open world (world_filter_mark type 11 强敌挑战 / 96 幻域兽挑战), e.g. 铁鬃霸主.
    cn is the marker title on the big map. Positions are world metres (x, z).
    """

    # 'boss' (首领), 'elite' (头目) or 'phantom' (幻域兽)
    kind: str
    # MapPlane id
    plane_id: int
    # MapRegion / MapZone ids of the boss object
    region_id: int
    zone_id: int
    # (x, z) metres of the boss object (spawner 99013)
    position: tuple
    # (x, z) metres of the teleport landing point next to the boss (bossPosId), () for elites
    landing: tuple
    # world_enemy_group id and its enemies (enemy ids)
    enemy_group: int
    enemies: Tuple[int, ...]
    # Enemy of the marker (param)
    enemy: int
    # KiboSpecies id of the enemy (enemy.petId), 0 if it cannot be caught
    pet: int
    # Element ids of the enemy (element_type)
    element: Tuple[int, ...]
    # Story condition for the boss object to exist, '' if none, e.g. '2007#106013' (CompleteTask)
    appear: str
    # Condition for the marker to show, '' if none
    unlock: str
    # boss_first_chest_drop id of the first-kill chest, 0 if none, and its reward display ((table, id, amount), ...)
    first_chest: int
    first_chest_reward: Tuple[tuple, ...]
    # Respawn rule of the boss spawner (spawnerReborn), e.g. '6|60'
    reborn: str
    # Game path of the map icon and its template in this repo ('' if not exported)
    icon: str
    icon_file: str
    # ((world difficulty, enemy level), ...): the enemy's level at each 世界难度 (world_difficulty_obj_level)
    levels: Tuple[tuple, ...] = ()
    # Catching parameter of the enemy table (enemy.catchHp: 3000 for the elites, 1500-2500 for the bosses), like
    # KiboSpecies.catch_hp: 1/10000 of the whole HP. Not the fight HP: the client builds that from attribute templates,
    # no table holds it
    catch_hp: int = 0
    # Shares of the whole HP its bars hold, the last bar last (enemy.hpIndex), () for a boss with one bar
    hp_bars: Tuple[int, ...] = ()
    # world_enemy_group.groupType (0/1) and battleRadius (metres)
    group_type: int = 0
    battle_radius: int = 0

    def level(self, difficulty):
        """
        Returns:
            int: The enemy's level at a world difficulty, 0 if the data has none
        """
        return dict(self.levels).get(difficulty, 0)

    @property
    def plane(self):
        from tasks.map.keywords import MapPlane
        return MapPlane.instances.get(self.plane_id)

    @property
    def region(self):
        from tasks.map.keywords import MapRegion
        return MapRegion.instances.get(self.region_id)

    @property
    def pet_keyword(self) -> Optional[Keyword]:
        from tasks.kibo.keywords import KiboSpecies
        return KiboSpecies.instances.get(self.pet)
