import typing as t

import alasio.config.alasio.group_export as a
import msgspec as m
import typing_extensions as e


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m module.config.gen ```

class Stamina(a.DashboardTotal):
    Value: e.Annotated[int, m.Meta(ge=0, le=300)] = 0


LITERAL_DailyActivity_ServerUpdate = t.Literal['04:00']


class DailyActivity(a.DashboardTotal):
    Value: e.Annotated[int, m.Meta(ge=0, le=100)] = 0
    ServerUpdate: LITERAL_DailyActivity_ServerUpdate = '04:00'


LITERAL_WeeklyActivity_ServerUpdate = t.Literal['weekday1-04:00']


class WeeklyActivity(a.DashboardTotal):
    Value: e.Annotated[int, m.Meta(ge=0, le=100)] = 0
    ServerUpdate: LITERAL_WeeklyActivity_ServerUpdate = 'weekday1-04:00'


class WeeklyRemnant(a.DashboardRemain):
    Value: e.Annotated[int, m.Meta(ge=0, le=3)] = 3
    ServerUpdate: LITERAL_WeeklyActivity_ServerUpdate = 'weekday1-04:00'


class BattlePassLevel(a.DashboardAmount):
    pass


class CrisisKey(a.DashboardTotal):
    Value: e.Annotated[int, m.Meta(ge=0, le=99)] = 0


class CrisisKeySurprise(a.DashboardTotal):
    Value: e.Annotated[int, m.Meta(ge=0, le=99)] = 0


class Crystal(a.DashboardAmount):
    pass


class Uni(a.DashboardAmount):
    pass


class Potion(a.DashboardAmount):
    pass


class PotionExpiring(a.DashboardAmount):
    pass


class HomeCoin(a.DashboardAmount):
    pass


class HomeSatiety(a.DashboardDynamicTotal):
    pass


class HomeWheat(a.DashboardAmount):
    pass


class HomeEgg(a.DashboardAmount):
    pass


class HomeHatching(a.DashboardDynamicTotal):
    pass


class HomeLevel(a.DashboardAmount):
    pass


class HomePlots(a.DashboardDynamicTotal):
    pass


class HomeWorkers(a.DashboardDynamicTotal):
    pass


class HomeSeedSpend(a.DashboardAmount):
    ServerUpdate: LITERAL_DailyActivity_ServerUpdate = '04:00'


class HomeForgedWeek(a.DashboardAmount):
    ServerUpdate: LITERAL_WeeklyActivity_ServerUpdate = 'weekday1-04:00'


class HomeOrderWeek(a.DashboardAmount):
    ServerUpdate: LITERAL_WeeklyActivity_ServerUpdate = 'weekday1-04:00'


class KiboCaughtToday(a.DashboardAmount):
    ServerUpdate: LITERAL_DailyActivity_ServerUpdate = '04:00'


class KiboCaughtWeek(a.DashboardAmount):
    ServerUpdate: LITERAL_WeeklyActivity_ServerUpdate = 'weekday1-04:00'


class KiboFarmRate(a.DashboardAmount):
    pass


class KiboShinySeen(a.DashboardAmount):
    pass


class KiboShinyCaught(a.DashboardAmount):
    pass


class KiboCollected(a.DashboardDynamicTotal):
    pass


class KiboDuelToday(a.DashboardAmount):
    ServerUpdate: LITERAL_DailyActivity_ServerUpdate = '04:00'


class KiboDuelWeek(a.DashboardAmount):
    ServerUpdate: LITERAL_WeeklyActivity_ServerUpdate = 'weekday1-04:00'


class KiboCodex(a.DashboardDynamicTotal):
    pass


class KiboBoxFill(a.DashboardDynamicTotal):
    pass


class KiboBoxValuable(a.DashboardAmount):
    pass


class KiboShell(a.DashboardAmount):
    pass


class KiboEggWeek(a.DashboardAmount):
    ServerUpdate: LITERAL_WeeklyActivity_ServerUpdate = 'weekday1-04:00'


class GrowTeamLevel(a.DashboardDynamicTotal):
    pass


class GrowCrystalExp(a.DashboardAmount):
    pass


class StrollValley(a.DashboardProgress):
    pass


class StrollCity(a.DashboardProgress):
    pass


class StrollVillage(a.DashboardProgress):
    pass


class StrollSpecialKibo(a.DashboardAmount):
    pass


class ExploreOverall(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class ExploreChest(a.DashboardDynamicTotal):
    pass


class ExploreFacility(a.DashboardDynamicTotal):
    pass


class ExploreBoss(a.DashboardDynamicTotal):
    pass


class ExploreAstraxiom(a.DashboardDynamicTotal):
    pass


class ExploreWumi(a.DashboardDynamicTotal):
    pass


class ExploreScenic(a.DashboardDynamicTotal):
    pass


class ExplorePuzzle(a.DashboardDynamicTotal):
    pass


class ExploreChallenge(a.DashboardDynamicTotal):
    pass


class KiboPlanOverall(a.DashboardPlanner):
    pass


class KiboPlanGoal1(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class KiboPlanGoal2(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class KiboPlanGoal3(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class KiboPlanCards(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class KiboPlanAction(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0


class ParticleOverall(a.DashboardPlanner):
    Value: a.T_INT_GE0 = 0
    Total: a.T_INT_GE0 = 0
