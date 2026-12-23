from alasio.base.scheduler.scheduler import AlasioScheduler


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m module.config.gen ```

class TaskEntryGenerated(AlasioScheduler):
    """
    Task entry functions, generated from @alasio_task() markers
    """

    def GotoMain(self):
        from tasks.login.login import Login
        Login(config=self.config, device=self.device).goto_main()

    def RestartDevice(self):
        from tasks.login.login import Login
        Login(config=self.config, device=self.device).restart_device()

    def RestartGame(self):
        from tasks.login.login import Login
        Login(config=self.config, device=self.device).restart_game()

    def StopDevice(self):
        from tasks.login.login import Login
        Login(config=self.config, device=self.device).stop_device()

    def StopGame(self):
        from tasks.login.login import Login
        Login(config=self.config, device=self.device).stop_game()

    """
    ========== normal tasks ==========
    """

    def Abyss(self):
        from tasks.abyss.abyss import Abyss
        Abyss(config=self.config, device=self.device).run()

    def Affinity(self):
        from tasks.affinity.affinity import Affinity
        Affinity(config=self.config, device=self.device).run()

    def BagBox(self):
        from tasks.bag.bag import BagBox
        BagBox(config=self.config, device=self.device).run()

    def BattlePass(self):
        from tasks.battle_pass.battle_pass import BattlePass
        BattlePass(config=self.config, device=self.device).run()

    def Chest(self):
        from tasks.chest.chest import Chest
        Chest(config=self.config, device=self.device).run()

    def CloudLogin(self):
        from tasks.tool.cloud_login import CloudLogin
        CloudLogin(config=self.config, device=self.device).run()

    def Crisis(self):
        from tasks.crisis.crisis import Crisis
        Crisis(config=self.config, device=self.device).run()

    def DailyQuest(self):
        from tasks.daily.daily_quest import DailyQuest
        DailyQuest(config=self.config, device=self.device).run()

    def DailyReport(self):
        from tasks.tool.daily_report import DailyReport
        DailyReport(config=self.config, device=self.device).run()

    def DataUpdate(self):
        from tasks.data_update.data_update import DataUpdate
        DataUpdate(config=self.config, device=self.device).run()

    def DeviceCheck(self):
        from tasks.tool.device_check import DeviceCheck
        DeviceCheck(config=self.config, device=self.device).run()

    def Dungeon(self):
        from tasks.dungeon.dungeon import Dungeon
        Dungeon(config=self.config, device=self.device).run()

    def EventSim(self):
        from tasks.event.sim.sim import EventSim
        EventSim(config=self.config, device=self.device).run()

    def Explore(self):
        from tasks.explore.explore import Explore
        Explore(config=self.config, device=self.device).run()

    def ExploreReset(self):
        from tasks.explore.reset import ExploreReset
        ExploreReset(config=self.config, device=self.device).run()

    def FeedbackPack(self):
        from tasks.tool.feedback import FeedbackPack
        FeedbackPack(config=self.config, device=self.device).run()

    def Freebies(self):
        from tasks.freebies.freebies import Freebies
        Freebies(config=self.config, device=self.device).run()

    def GameSettings(self):
        from tasks.tool.game_settings import GameSettings
        GameSettings(config=self.config, device=self.device).run()

    def Gather(self):
        from tasks.gather.gather import Gather
        Gather(config=self.config, device=self.device).run()

    def Grow(self):
        from tasks.grow.grow import Grow
        Grow(config=self.config, device=self.device).run()

    def Home(self):
        from tasks.home.home import Home
        Home(config=self.config, device=self.device).run()

    def HomeCook(self):
        from tasks.home.home import HomeCookTask
        HomeCookTask(config=self.config, device=self.device).run()

    def HomeHatch(self):
        from tasks.home.home import HomeHatchTask
        HomeHatchTask(config=self.config, device=self.device).run()

    def HomeMill(self):
        from tasks.home.home import HomeMillTask
        HomeMillTask(config=self.config, device=self.device).run()

    def HomeProduce(self):
        from tasks.home.home import HomeProduceTask
        HomeProduceTask(config=self.config, device=self.device).run()

    def KiboBox(self):
        from tasks.kibo.box import KiboBox
        KiboBox(config=self.config, device=self.device).run()

    def KiboCatch(self):
        from tasks.kibo.kibo import KiboCatch
        KiboCatch(config=self.config, device=self.device).run()

    def KiboCodex(self):
        from tasks.codex.codex import KiboCodex
        KiboCodex(config=self.config, device=self.device).run()

    def KiboCollect(self):
        from tasks.kibo.collector import KiboCollect
        KiboCollect(config=self.config, device=self.device).run()

    def KiboDuel(self):
        from tasks.kiboduel.kiboduel import KiboDuel
        KiboDuel(config=self.config, device=self.device).run()

    def KiboGrow(self):
        from tasks.kibo_grow.grow import KiboGrow
        KiboGrow(config=self.config, device=self.device).run()

    def KiboPlanner(self):
        from tasks.kibo_planner.kibo_planner import KiboPlanner
        KiboPlanner(config=self.config, device=self.device).run()

    def KiboRare(self):
        from tasks.kibo.rare import KiboRare
        KiboRare(config=self.config, device=self.device).run()

    def KiboSkill(self):
        from tasks.kibo_skill.skill import KiboSkill
        KiboSkill(config=self.config, device=self.device).run()

    def MainQuestClear(self):
        from tasks.dungeon.main_quest_clear import MainQuestClear
        MainQuestClear(config=self.config, device=self.device).run()

    def Notify(self):
        from tasks.tool.notify import Notify
        Notify(config=self.config, device=self.device).run()

    def Oculus(self):
        from tasks.oculus.oculus import Oculus
        Oculus(config=self.config, device=self.device).run()

    def ParticleFarm(self):
        from tasks.particle.farm import ParticleFarm
        ParticleFarm(config=self.config, device=self.device).run()

    def Planner(self):
        from tasks.planner.planner import Planner
        Planner(config=self.config, device=self.device).run()

    def PresetApply(self):
        from tasks.tool.preset import PresetApply
        PresetApply(config=self.config, device=self.device).run()

    def Redeem(self):
        from tasks.redeem.redeem import Redeem
        Redeem(config=self.config, device=self.device).run()

    def Shop(self):
        from tasks.shop.shop import Shop
        Shop(config=self.config, device=self.device).run()

    def SideQuest(self):
        from tasks.story.side_story import SideQuest
        SideQuest(config=self.config, device=self.device).run()

    def SpecialExchange(self):
        from tasks.shop.special import SpecialExchange
        SpecialExchange(config=self.config, device=self.device).run()

    def StoryQuest(self):
        from tasks.story.story import StoryQuest
        StoryQuest(config=self.config, device=self.device).run()

    def Stroll(self):
        from tasks.stroll.stroll import Stroll
        Stroll(config=self.config, device=self.device).run()

    def TeamSet(self):
        from tasks.tool.team import TeamSet
        TeamSet(config=self.config, device=self.device).run()

    def Training(self):
        from tasks.training.training import Training
        Training(config=self.config, device=self.device).run()

    def Weekly(self):
        from tasks.weekly.weekly import Weekly
        Weekly(config=self.config, device=self.device).run()

    def WorldExplore(self):
        from tasks.explore.collectibles import WorldCollectibles
        WorldCollectibles(config=self.config, device=self.device).run()

    def WorldFight(self):
        from tasks.combat.world_fight import WorldFight
        WorldFight(config=self.config, device=self.device).run()

    def WorldShop(self):
        from tasks.shop.world import WorldShop
        WorldShop(config=self.config, device=self.device).run()

    def WorldTrial(self):
        from tasks.trial.trial import WorldTrial
        WorldTrial(config=self.config, device=self.device).run()
