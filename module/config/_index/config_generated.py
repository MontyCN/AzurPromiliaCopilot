import typing as t

from alasio.config.base import AlasioConfigBase

from .mod_entry import MOD_ENTRY

if t.TYPE_CHECKING:
    from ..alas import alas_model as alas
    from ..combat import combat_model as combat
    from ..dashboard import dashboard_model as dashboard
    from ..explore import explore_model as explore
    from ..grow import grow_model as grow
    from ..home import home_model as home
    from ..kibo import kibo_model as kibo
    from ..reward import reward_model as reward
    from ..shop import shop_model as shop
    from ..story import story_model as story
    from ..tool import tool_model as tool


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m module.config.gen ```

class ConfigGenerated(AlasioConfigBase):
    """
    A generated config struct to fool IDE's type-predict and auto-complete
    """
    entry = MOD_ENTRY

    """
    ========== nav: alas ==========
    """
    # ----- Alas -----
    Game: "alas.Game"
    CloudGame: "alas.CloudGame"
    ErrorHandling: "alas.ErrorHandling"
    TaskTurns: "alas.TaskTurns"

    # ----- Notify -----
    Notify: "alas.Notify"

    # ----- DailyReport -----
    # Scheduler: "alasio.SchedulerEnable"
    DailyReport: "alas.DailyReport"

    # ----- DataUpdate -----
    # Scheduler: "alasio.SchedulerEnableU04"

    """
    ========== nav: reward ==========
    """
    # ----- DailyQuest -----
    # Scheduler: "alasio.SchedulerEnableU04"

    # ----- BattlePass -----
    # Scheduler: "alasio.SchedulerEnableU04"
    BattlePass: "reward.BattlePass"

    # ----- Freebies -----
    # Scheduler: "alasio.SchedulerEnableU04"
    Freebies: "reward.Freebies"

    # ----- Redeem -----
    # Scheduler: "alasio.SchedulerU04"
    Redeem: "reward.Redeem"

    # ----- EventSim -----
    # Scheduler: "alasio.SchedulerU04"
    EventSim: "reward.EventSim"

    """
    ========== nav: combat ==========
    """
    # ----- Dungeon -----
    # Scheduler: "alasio.SchedulerEnableU04"
    Dungeon: "combat.Dungeon"
    DungeonRunsToday: "combat.DungeonRunsToday"
    DungeonLossesToday: "combat.DungeonLossesToday"
    DungeonWeekWeapon: "combat.DungeonWeekWeapon"
    DungeonWeekMaterial: "combat.DungeonWeekMaterial"
    MainQuestWeek: "combat.MainQuestWeek"
    DungeonWeeklyLosses: "combat.DungeonWeeklyLosses"
    StaminaPotion: "combat.StaminaPotion"
    PotionUsedToday: "combat.PotionUsedToday"

    # ----- MainQuestClear -----
    # Scheduler: "alasio.SchedulerEnableU04"
    MainQuestClear: "combat.MainQuestClear"

    # ----- Training -----
    # Scheduler: "alasio.SchedulerEnableU04"
    Training: "combat.Training"

    # ----- WorldTrial -----
    # Scheduler: "alasio.SchedulerU04"
    WorldTrial: "combat.WorldTrial"

    # ----- Weekly -----
    # Scheduler: "combat.SchedulerWeekly"
    Weekly: "combat.Weekly"

    # ----- Crisis -----
    # Scheduler: "alasio.SchedulerEnableU04"
    Crisis: "combat.Crisis"
    CrisisRunsToday: "combat.CrisisRunsToday"

    # ----- Abyss -----
    # Scheduler: "alasio.SchedulerU04"
    Abyss: "combat.Abyss"
    AbyssStars: "combat.AbyssStars"
    AbyssRetriesToday: "combat.AbyssRetriesToday"
    AbyssLossesToday: "combat.AbyssLossesToday"

    # ----- WorldFight -----
    # Scheduler: "alasio.SchedulerU04"
    WorldFight: "combat.WorldFight"
    WorldFightToday: "combat.WorldFightToday"

    # ----- ParticleFarm -----
    # Scheduler: "alasio.SchedulerU04"
    ParticleFarm: "combat.ParticleFarm"
    ParticleFarmToday: "combat.ParticleFarmToday"

    """
    ========== nav: home ==========
    """
    # ----- Home -----
    # Scheduler: "alasio.SchedulerEnableU04"
    Home: "home.Home"
    HomeCollect: "home.HomeCollect"
    HomeFarm: "home.HomeFarm"
    HomeFruitTree: "home.HomeFruitTree"
    HomeBuild: "home.HomeBuild"
    HomeFeed: "home.HomeFeed"
    HomeLabour: "home.HomeLabour"
    HomeRanch: "home.HomeRanch"
    HomeTech: "home.HomeTech"
    HomeTotem: "home.HomeTotem"
    HomeForge: "home.HomeForge"
    HomeOrder: "home.HomeOrder"
    HomeLoop: "home.HomeLoop"

    # ----- HomeCook -----
    # Scheduler: "alasio.SchedulerEnableU04"
    HomeCook: "home.HomeCook"

    # ----- HomeHatch -----
    # Scheduler: "alasio.SchedulerEnableU04"
    HomeHatch: "home.HomeHatch"

    # ----- HomeMill -----
    # Scheduler: "alasio.SchedulerEnableU04"
    HomeMill: "home.HomeMill"

    # ----- HomeProduce -----
    # Scheduler: "alasio.SchedulerEnableU04"
    HomeProduce: "home.HomeProduce"

    """
    ========== nav: explore ==========
    """
    # ----- WorldExplore -----
    # Scheduler: "alasio.SchedulerU04"
    WorldExplore: "explore.WorldExplore"
    MountFeed: "explore.MountFeed"
    ExploreCurrentScan: "explore.ExploreCurrentScan"
    ExploreRegion100001: "explore.ExploreRegion100001"
    ExploreRegion100002: "explore.ExploreRegion100002"
    ExploreRegion100003: "explore.ExploreRegion100003"
    ExploreRegion100004: "explore.ExploreRegion100004"
    ExploreRegion100005: "explore.ExploreRegion100005"
    ExploreRegion101001: "explore.ExploreRegion101001"
    ExploreRegion101002: "explore.ExploreRegion101002"
    ExploreRegion101003: "explore.ExploreRegion101003"
    ExploreRegion101004: "explore.ExploreRegion101004"
    ExploreRegion200000: "explore.ExploreRegion200000"

    # ----- Oculus -----
    # Scheduler: "alasio.SchedulerEnableU04"
    Oculus: "explore.Oculus"

    # ----- ExploreReset -----
    ExploreReset: "explore.ExploreReset"

    # ----- Chest -----
    # Scheduler: "alasio.SchedulerU04"
    Chest: "explore.Chest"
    # MountFeed: "explore.MountFeed"
    # ExploreCurrentScan: "explore.ExploreCurrentScan"

    # ----- Gather -----
    # Scheduler: "alasio.SchedulerU04"
    Gather: "explore.Gather"
    # MountFeed: "explore.MountFeed"

    # ----- Explore -----
    # Scheduler: "alasio.SchedulerU04"
    Explore: "explore.Explore"
    # MountFeed: "explore.MountFeed"

    """
    ========== nav: kibo ==========
    """
    # ----- SpecialKibo -----
    SpecialKibo: "kibo.SpecialKibo"

    # ----- KiboCatch -----
    # Scheduler: "alasio.SchedulerEnableU04"
    KiboCatch: "kibo.KiboCatch"

    # ----- KiboCollect -----
    # Scheduler: "alasio.SchedulerU04"
    KiboCollect: "kibo.KiboCollect"

    # ----- KiboRare -----
    # Scheduler: "alasio.SchedulerEnableU04"
    KiboRare: "kibo.KiboRare"

    # ----- KiboDuel -----
    # Scheduler: "alasio.SchedulerEnableU04"
    KiboDuel: "kibo.KiboDuel"

    # ----- KiboBox -----
    # Scheduler: "alasio.SchedulerU04"
    KiboBox: "kibo.KiboBox"

    # ----- KiboCodex -----
    # Scheduler: "kibo.SchedulerCodex"

    # ----- KiboSkill -----
    # Scheduler: "alasio.SchedulerU04"
    KiboSkill: "kibo.KiboSkill"

    """
    ========== nav: grow ==========
    """
    # ----- Grow -----
    # Scheduler: "alasio.SchedulerU04"
    Grow: "grow.Grow"

    # ----- Planner -----
    # Scheduler: "alasio.SchedulerEnableU04"
    Planner: "grow.Planner"
    PlannerCharacter1: "grow.PlannerCharacter1"
    PlannerCharacter2: "grow.PlannerCharacter2"
    PlannerCharacter3: "grow.PlannerCharacter3"
    PlannerCharacter4: "grow.PlannerCharacter4"
    PlanOverall: "grow.PlanOverall"
    PlanExp: "grow.PlanExp"
    PlanUni: "grow.PlanUni"
    PlanFruit: "grow.PlanFruit"
    PlanCharacter1: "grow.PlanCharacter1"
    PlanCharacter2: "grow.PlanCharacter2"
    PlanCharacter3: "grow.PlanCharacter3"
    PlanCharacter4: "grow.PlanCharacter4"

    # ----- BagBox -----
    # Scheduler: "alasio.SchedulerEnableU04"
    BagBox: "grow.BagBox"

    # ----- KiboGrow -----
    # Scheduler: "alasio.SchedulerU04"
    KiboGrow: "grow.KiboGrow"

    # ----- KiboPlanner -----
    # Scheduler: "alasio.SchedulerEnableU04"
    KiboPlanner: "grow.KiboPlanner"
    KiboPlannerSlot1: "grow.KiboPlannerSlot1"
    KiboPlannerSlot2: "grow.KiboPlannerSlot2"
    KiboPlannerSlot3: "grow.KiboPlannerSlot3"
    KiboPlannerSlot4: "grow.KiboPlannerSlot4"
    KiboPlannerSlot5: "grow.KiboPlannerSlot5"

    # ----- Affinity -----
    # Scheduler: "alasio.SchedulerEnableU04"
    Affinity: "grow.Affinity"
    AffinitySpent: "grow.AffinitySpent"

    """
    ========== nav: shop ==========
    """
    # ----- Shop -----
    # Scheduler: "alasio.SchedulerEnableU04"
    ShopCrisis: "shop.ShopCrisis"
    ShopDusk: "shop.ShopDusk"
    ShopStarTrack: "shop.ShopStarTrack"
    ShopShiny: "shop.ShopShiny"
    ShopEvent: "shop.ShopEvent"
    ShopTickets: "shop.ShopTickets"
    ShopShinySpent: "shop.ShopShinySpent"

    # ----- SpecialExchange -----
    # Scheduler: "shop.SchedulerSpecialExchange"
    SpecialExchange: "shop.SpecialExchange"

    # ----- WorldShop -----
    # Scheduler: "alasio.SchedulerU04"
    WorldShop: "shop.WorldShop"
    WorldShopSpent: "shop.WorldShopSpent"

    """
    ========== nav: story ==========
    """
    # ----- StoryQuest -----
    # Scheduler: "alasio.SchedulerU04"
    StoryQuest: "story.StoryQuest"

    # ----- SideQuest -----
    # Scheduler: "alasio.SchedulerU04"
    SideQuest: "story.SideQuest"

    """
    ========== nav: tool ==========
    """
    # ----- PresetApply -----
    PresetApply: "tool.PresetApply"

    # ----- GameSettings -----
    GameSettings: "tool.GameSettings"

    # ----- TeamSet -----
    TeamSet: "tool.TeamSet"

    # ----- Stroll -----
    # Scheduler: "alasio.Scheduler"
    Stroll: "tool.Stroll"

    """
    ========== nav: dashboard ==========
    """
    # ----- Dashboard -----
    Stamina: "dashboard.Stamina"
    DailyActivity: "dashboard.DailyActivity"
    WeeklyActivity: "dashboard.WeeklyActivity"
    WeeklyRemnant: "dashboard.WeeklyRemnant"
    BattlePassLevel: "dashboard.BattlePassLevel"
    CrisisKey: "dashboard.CrisisKey"
    CrisisKeySurprise: "dashboard.CrisisKeySurprise"
    Crystal: "dashboard.Crystal"
    Uni: "dashboard.Uni"
    Potion: "dashboard.Potion"
    PotionExpiring: "dashboard.PotionExpiring"
    HomeCoin: "dashboard.HomeCoin"
    HomeSatiety: "dashboard.HomeSatiety"
    HomeWheat: "dashboard.HomeWheat"
    HomeEgg: "dashboard.HomeEgg"
    HomeHatching: "dashboard.HomeHatching"
    HomeLevel: "dashboard.HomeLevel"
    HomePlots: "dashboard.HomePlots"
    HomeWorkers: "dashboard.HomeWorkers"
    HomeSeedSpend: "dashboard.HomeSeedSpend"
    HomeForgedWeek: "dashboard.HomeForgedWeek"
    HomeOrderWeek: "dashboard.HomeOrderWeek"
    KiboCaughtToday: "dashboard.KiboCaughtToday"
    KiboCaughtWeek: "dashboard.KiboCaughtWeek"
    KiboFarmRate: "dashboard.KiboFarmRate"
    KiboShinySeen: "dashboard.KiboShinySeen"
    KiboShinyCaught: "dashboard.KiboShinyCaught"
    KiboCollected: "dashboard.KiboCollected"
    KiboDuelToday: "dashboard.KiboDuelToday"
    KiboDuelWeek: "dashboard.KiboDuelWeek"
    KiboCodex: "dashboard.KiboCodex"
    KiboBoxFill: "dashboard.KiboBoxFill"
    KiboBoxValuable: "dashboard.KiboBoxValuable"
    KiboShell: "dashboard.KiboShell"
    KiboEggWeek: "dashboard.KiboEggWeek"
    GrowTeamLevel: "dashboard.GrowTeamLevel"
    GrowCrystalExp: "dashboard.GrowCrystalExp"
    StrollValley: "dashboard.StrollValley"
    StrollCity: "dashboard.StrollCity"
    StrollVillage: "dashboard.StrollVillage"
    StrollSpecialKibo: "dashboard.StrollSpecialKibo"
    ExploreOverall: "dashboard.ExploreOverall"
    ExploreChest: "dashboard.ExploreChest"
    ExploreFacility: "dashboard.ExploreFacility"
    ExploreBoss: "dashboard.ExploreBoss"
    ExploreAstraxiom: "dashboard.ExploreAstraxiom"
    ExploreWumi: "dashboard.ExploreWumi"
    ExploreScenic: "dashboard.ExploreScenic"
    ExplorePuzzle: "dashboard.ExplorePuzzle"
    ExploreChallenge: "dashboard.ExploreChallenge"
    KiboPlanOverall: "dashboard.KiboPlanOverall"
    KiboPlanGoal1: "dashboard.KiboPlanGoal1"
    KiboPlanGoal2: "dashboard.KiboPlanGoal2"
    KiboPlanGoal3: "dashboard.KiboPlanGoal3"
    KiboPlanCards: "dashboard.KiboPlanCards"
    KiboPlanAction: "dashboard.KiboPlanAction"
    ParticleOverall: "dashboard.ParticleOverall"
