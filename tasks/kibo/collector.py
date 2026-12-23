"""
KiboCollect: the star-link collection as a job of its own. It ends: every species caught once (星结奇波 of 探索度), then
up to Goal times (星识经验), and nothing is left to schedule but a look now and then for new species and newly opened
regions, which needs no device. Repeated farming is KiboCatch (tasks/kibo/kibo.py).

What a species has is known from KiboCatchRecord: read once from its codex page, kept by every catch afterwards. A
species the codex does not show was never star-linked.
"""
from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import Timer
from alasio.logger import logger

from module.config.config_file import ConfigFile
from module.turns import TurnLimit, time_up, turn_delay
from tasks.codex.detail import KiboCodexDetailUI
from tasks.codex.record import CodexRecord
from tasks.home.cards import needs_card_crafting
from tasks.kibo.collect import collect_blockers, collect_stops
from tasks.kibo.hunt import HUNT_PLANES
from tasks.kibo.keywords import KiboSpecies
from tasks.kibo.kibo import KiboCatch
from tasks.kibo.stock import CardStockRecord
from tasks.map.route.extra import regional_explore_kibos

VALLEY, VILLAGE, CITY = 100000, 200000, 101000
# KiboCollect.Area
AREAS = {'all': HUNT_PLANES, 'valley': (VALLEY,), 'village': (VILLAGE,), 'city': (CITY,)}
# Minutes until the next run when every stop was looked at, the kibo need that long to come back
NEXT_RUN = 180
# Why a species is not to be had now, for the log
BLOCKERS = {
    'boss': '只有世界首领 / world boss only',
    'evolution': '野外没有，只能进化或孵化 / not in the wild, evolve or hatch',
    'rare': '珍迹奇波，按「特殊奇波」的设置处理 / 珍迹 kibo, see the settings of Special Kibo',
    'locked': '地区未解锁 / region not open yet',
    'area': '不在所选地图 / not on the chosen map',
    'uncatchable': '不能星结 / can not be star-linked',
}


def collect_species(scope):
    """
    Args:
        scope (str): 'explore' (the species the panel 星结奇波 counts) or 'all' (every catchable one)

    Returns:
        set[int]: KiboSpecies ids
    """
    explore = set(regional_explore_kibos())
    if scope == 'explore':
        return explore
    return explore | {s.id for s in KiboSpecies.instances.values() if s.catchable}


def collect_settings_changed(config):
    """
    What there is to collect depends on the settings. A task with nothing left rests until Monday, the player who
    chooses another map meanwhile should not wait for that. Asked by the scheduler before each task.

    Args:
        config (Config):

    Returns:
        bool: Once, if KiboCollect.SETTINGS are others than at its last run
    """
    if not config.cross_get('KiboCollect', 'Scheduler', 'Enable', default=False):
        return False
    file = ConfigFile(config, 'kibo_collect_settings')
    # It never ran: due anyway
    if not file.exists():
        return False
    now = {key: config.cross_get('KiboCollect', 'KiboCollect', key) for key in KiboCollect.SETTINGS}
    before = file.load()
    if all(before.get(key) == value for key, value in now.items()):
        return False
    file.save(now)
    return True


def collect_planes(order, counts, area='all'):
    """
    Args:
        order (str): 'lowest', 'valley' or 'city'
        counts (callable): KiboSpecies id -> star-link catches or None
        area (str): Key of AREAS

    Returns:
        tuple[int]: Maps in the order they are collected
    """
    if order == 'valley':
        first = [VALLEY, CITY]
    elif order == 'city':
        first = [CITY, VALLEY]
    else:
        def share(plane):
            species = regional_explore_kibos(plane=plane)
            return sum(1 for s in species if counts(s)) / max(len(species), 1)
        first = sorted((VALLEY, CITY), key=share)
    planes = tuple(first) + tuple(p for p in HUNT_PLANES if p not in first)
    return tuple(p for p in planes if p in AREAS[area])


class KiboCollect(KiboCatch, KiboCodexDetailUI):
    # Those that say what there is to collect
    SETTINGS = ('Scope', 'Goal', 'Area')

    def collect_counts_read(self, species):
        """
        Read the codex pages of the species whose catches were never read.

        Pages:
            in: any
            out: any
        """
        codex = CodexRecord.for_config(self.config)
        if not codex.known:
            self.codex_read()
            codex = CodexRecord.for_config(self.config)
        record = self.kibo_catch_record()
        unread = {s for s in species if record.count(s) is None and codex.has(s)}
        if unread:
            limit = Timer(self.config.KiboCollect.TimeLimit * 60).start()
            self.codex_stars_read(unread, limit=limit)
            self._catch_record = None

    def collect_report(self, species, goal):
        """
        Progress on the dashboard, and what is left and why in the log.

        Returns:
            dict[int, str]: Species with catches left that no stop serves -> key of BLOCKERS
        """
        first, more = self.kibo_collect_wanted(species, goal)
        locked = self.collect_locked()
        stops = collect_stops(first | more, locked=locked)
        blocked = collect_blockers(first | more, stops)
        planes = AREAS[self.config.KiboCollect.Area]
        here = {s for stop in stops if stop.plane in planes for s in stop.wants}
        blocked |= {s: 'area' for s in first | more if s not in blocked and s not in here}
        self.config.KiboCollected.set(len(species) - len(first), len(species))
        logger.attr('KiboCollected', f'{len(species) - len(first)} / {len(species)}')
        for reason, text in BLOCKERS.items():
            names = [KiboSpecies.instances[s].cn for s in sorted(first) if blocked.get(s) == reason]
            if names:
                logger.info(f'[KiboCollect] {text}: {" ".join(names)}')
        names = [KiboSpecies.instances[s].cn for s in sorted(first - set(blocked))]
        if names:
            logger.info(f'[KiboCollect] 还没碰到 / not met yet: {" ".join(names)}')
        return blocked

    @alasio_task('KiboCollect')
    def run(self):
        """
        Pages:
            in: Any
            out: page_main
        """
        config = self.config.KiboCollect
        if not getattr(self.config, 'is_template_config', False):
            ConfigFile(self.config, 'kibo_collect_settings').save({key: getattr(config, key) for key in self.SETTINGS})
        species = collect_species(config.Scope)
        self.collect_counts_read(species)
        first, more = self.kibo_collect_wanted(species, config.Goal)
        blocked = self.collect_report(species, config.Goal)
        if not (first | more) - set(blocked):
            logger.info('Kibo collect: nothing left that can be caught now')
            # New species and newly opened regions: looked up in the records, without the game
            self.config.task_delay(server_update='weekday1-04:00' if 'locked' not in blocked.values() else True)
            return

        self.map_level_restore()
        self.ui_goto_main()
        self.kibo_caught = 0
        self.kibo_follower_was_out = None
        self.kibo_collect_deadline = TurnLimit(self.config, config.TimeLimit * 60).start()
        self.kibo_collect(
            (first | more) - set(blocked), goal=config.Goal, card=config.Card, reserve=config.CardReserve,
            planes=collect_planes(config.MapOrder, self.kibo_catch_record().count, config.Area))
        self.collect_report(species, config.Goal)
        self.ui_goto_main()
        self.collect_schedule()

    def collect_schedule(self):
        if self.kibo_caught:
            self.config.task_call('DailyQuest', force_call=False)
            self.config.task_call('BattlePass', force_call=False)
        if self.config.cross_get('HomeProduce', 'HomeProduce', 'CraftCards', default=True):
            if self.kibo_no_card or (
                self.kibo_caught and not self.kibo_card_unreadable
                and needs_card_crafting(self.config, stock_record=CardStockRecord.for_config(self.config))
            ):
                self.config.task_call('HomeProduce', force_call=False)
        if self.kibo_box_full:
            self.config.task_call('KiboBox')
        if self.kibo_no_card or self.kibo_box_full:
            self.config.task_delay(server_update=True)
        elif time_up(self.kibo_collect_deadline):
            # Stops are left: the next slice in its turn
            turn_delay(self.config, more=True)
        else:
            self.config.task_delay(minute=NEXT_RUN, server_update=True)
