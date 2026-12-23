"""
A stop of the scheduler ends an open-ended task at its next safe point, module/turns.py. The seven tasks run by the
scheduler with their own loops, only the work itself (a leg, a map, a fight, a step) is faked: the stop comes in the
middle of the first piece, no second one may start and the task stays due.
"""
from datetime import timedelta
from types import SimpleNamespace

import pytest
from alasio.backend.worker.bridge import BackendBridge
from alasio.base.timer import Timer, getnow
from alasio.ext import env
from alasio.ext.path import PathStr

from module.config.config import Config
from module.config.config_file import ConfigFile
from module.exception import GameStuckError
from module.main import Scheduler
from module.turns import OPEN_ENDED, SHORT_SLICE_DELAY, Turn, TurnLimit, time_up, turn_stopped
from tasks.map.route.record import RouteRecord
from tests.kibo.test_farm import StubFarmKibo
from tests.particle.test_farm import StubParticleFarm, full
from tests.sim import SimDevice
from tests.stroll.test_task import fake as stroll_fake  # noqa: F401

PLANES = [100000, 101000]


@pytest.fixture
def stopping():
    event = BackendBridge().scheduler_stopping
    event.clear()
    yield event
    event.clear()


@pytest.fixture(autouse=True)
def project(tmp_path, monkeypatch):
    # The records go to the test's folder, the maps come from the project
    (tmp_path / 'assets').symlink_to(f'{env.PROJECT_ROOT}/assets')
    monkeypatch.setattr(env, 'PROJECT_ROOT', PathStr.new(str(tmp_path)))
    record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
    monkeypatch.setattr(RouteRecord, 'for_config', classmethod(lambda cls, name: record))


@pytest.fixture
def logs(monkeypatch):
    lines = []
    monkeypatch.setattr('module.turns.logger', SimpleNamespace(info=lines.append))
    return lines


class Work:
    """Pieces of work of a task. The player asks for a stop during the first one, None: never"""

    def __init__(self, stopping, stop_at=1):
        self.stopping = stopping
        self.stop_at = stop_at
        self.pieces = 0

    def __call__(self, *args, **kwargs):
        self.pieces += 1
        if self.pieces == self.stop_at:
            self.stopping.set()
        assert self.pieces < 50, 'the task does not end'


def quiet(main):
    """No pages and no records of the account"""
    main.ui_goto_main = lambda: None
    main.world_teleports_load = lambda: {}
    main.world_teleports_save = lambda record: None
    main.bigmap_plane_set = lambda plane: True
    return main


def leg(name='leg'):
    return SimpleNamespace(teleport=SimpleNamespace(cn=name, landing=(0., 0.)), targets=[], stops=[])


def plan(plane, legs=3):
    return SimpleNamespace(plane=plane, legs=[leg() for _ in range(legs)], targets=[], stats=lambda resolve: '')


def chest(work, monkeypatch, request):
    from tasks.chest.chest import Chest
    main = quiet(Chest(Config('template', task='Chest'), device=SimDevice()))
    monkeypatch.setattr('tasks.chest.chest.sync_explore_dashboard', lambda *a, **kw: None, raising=False)
    main.config.Chest.AllOneTime = False
    main.config.Chest.WeeklyTarget = 20
    main.chest_weekly_progress = lambda: (3, 20)
    main.chest_plane = work
    return main


def gather(work, monkeypatch, request):
    from tasks.gather.gather import Gather
    main = quiet(Gather(Config('template', task='Gather'), device=SimDevice()))
    main.config.Gather.Planes = ('新芽山谷', '弗利斯城邦')
    monkeypatch.setattr('tasks.gather.gather.gather_selection', lambda targets: Selection())
    monkeypatch.setattr('tasks.gather.gather.select_targets', lambda *args, **kwargs: [])
    main.gather_plan = lambda plane, *args, **kwargs: plan(plane)
    main.route_leg = work
    return main


class Selection:
    needs = False
    eggs = False
    items = []
    categories = ['any']


def explore(work, monkeypatch, request):
    from tasks.explore import region_plan, report, reset
    from tasks.explore.collectibles import WorldCollectibles
    main = quiet(WorldCollectibles(Config('template', task='WorldExplore'), device=SimDevice()))
    monkeypatch.setattr(region_plan.ExplorePanelStore, 'for_config', lambda config: None)
    monkeypatch.setattr(region_plan, 'update_live_scanning_region', lambda *args, **kwargs: None)
    monkeypatch.setattr(reset, 'consume_pending_region_reset', lambda *args, **kwargs: [])
    monkeypatch.setattr(report, 'export_explore_report', lambda **kwargs: None)
    main._run_options = lambda: (PLANES, ('chest',), 30)
    main._minigame_mode = lambda: 'never'
    main._auto_calibrate_enabled = lambda: False
    main._region_options = lambda: ('auto', None, True)
    main.story_refresh = lambda *args: None
    main.explore_progress_summary = lambda *args: ''
    main.update_explore_dashboard = lambda *args: None
    # Nothing left as far as the task can tell: on its own it would wait for tomorrow
    main.has_remaining_targets = lambda *args, **kwargs: False
    main.collect_plane = work
    return main


def particle(work, monkeypatch, request):
    main = quiet(StubParticleFarm(reads=[(full(0), {}), (full(10), {})]))
    main.file = ConfigFile('apc', 'particle', folder=str(env.PROJECT_ROOT))
    main.field_must_leave = lambda *args, **kwargs: False
    main.particle_legs = lambda: [(SimpleNamespace(id=100000, cn='新芽山谷'), leg()) for _ in range(4)]
    main.particle_elite_left = lambda one: False
    monkeypatch.setattr('tasks.particle.farm.RoutePlan', lambda plane, legs, unreachable: SimpleNamespace(
        plane=plane, legs=legs, targets=[], stats=lambda resolve: ''))
    main.route_leg = work
    return main


def stroll(work, monkeypatch, request):
    main = request.getfixturevalue('stroll_fake')()
    walk = main.stroll_leg

    def stroll_leg(plane, one):
        work()
        return walk(plane, one)

    main.stroll_leg = stroll_leg
    return main


def kibo(mode):
    def build(work, monkeypatch, request):
        main = quiet(StubFarmKibo(env.PROJECT_ROOT))
        main.map_level_restore = lambda: None
        cfg = main.config.KiboCatch
        cfg.Mode = mode
        if mode == 'codex':
            from contextlib import nullcontext
            main.kibo_missing = lambda: 5
            main.kibo_codex_level = nullcontext
            main.kibo_plans = lambda record, need: [plan(plane) for plane in PLANES]
            main.route_leg = work
            return main
        cfg.FarmSpecies, cfg.FarmMethod, cfg.FarmCount = '森彩灵蝶', 'wild_only', 20
        monkeypatch.setattr('tasks.kibo.kibo.load_planner_catch_queue', lambda config: [
            {'species': '森彩灵蝶', 'count': 20, 'method': 'wild_only', 'family': True, 'boss_id': 0}] * 2)

        def spot(*args, **kwargs):
            work()
            return 'none'

        main.farm_wild_spot = spot
        return main
    return build


def collect(work, monkeypatch, request):
    from tasks.kibo.collect import CollectStop
    from tasks.kibo.collector import KiboCollect
    main = quiet(KiboCollect(Config('template', task='KiboCollect'), device=SimDevice()))
    main.map_level_restore = main.collect_counts_read = lambda *args: None
    main.collect_report = lambda species, goal: {}
    stops = [CollectStop(key=str(i), kind='fight', species=None, plane=100000, position=(0., 0.), wants={500001: 1.},
                         metres=9.) for i in range(4)]
    monkeypatch.setattr('tasks.kibo.collect.collect_stops', lambda *args, **kwargs: stops)
    main.kibo_collect_wanted = lambda species, goal: ({500001}, set())
    main.farm_goto_spot = lambda stop: True

    def visit(*args, **kwargs):
        work()
        return 'none'

    main.collect_visit = visit
    return main


def rare(work, monkeypatch, request):
    from tasks.kibo.rare import KiboRare
    main = quiet(KiboRare(Config('template', task='KiboRare'), device=SimDevice()))
    main.config.override(KiboRare_Search='search')
    main.rare_card = lambda plane: True
    main.rare_week_done = lambda plane: False
    main.special_report = main.rare_mark = main.rare_hud = lambda *args, **kwargs: None
    main.collect_locked = set
    main.__dict__['minimap'] = SimpleNamespace(position=None)

    def goto(*args, **kwargs):
        work()
        return True

    main.world_goto = goto
    return main


def story(work, monkeypatch, request):
    # quests_call() reads it
    request.getfixturevalue('activity_unread')
    from tasks.story import story
    from tasks.story.keywords import Quest
    from tasks.story.tracker import QuestState
    for name in ('parked_load', 'parked_save'):
        monkeypatch.setattr(story, name, lambda *args: None)
    main = quiet(story.StoryQuest(Config('template', task='StoryQuest'), device=SimDevice()))
    main.story_indoors = None
    # Every other task of the template is due
    main.story_yields = lambda: False
    quest = Quest.find(102030)
    main.story_state = lambda: QuestState(quest=quest, target=quest.target_keywords[work.pieces])
    main.story_step = work
    return main


def side(work, monkeypatch, request):
    """One side quest whose steps move on, each a new one"""
    from tasks.story import side_story
    main = side_story.SideQuest(Config('template'), device=SimpleNamespace())
    # No quest of tab 活动任务
    main.event_quest_run = lambda deadline: side_story.SideQuestRun(end='done')
    main.journal_side_list = lambda: [SimpleNamespace(id=203004, cn='', jp='')]
    main.journal_side_track = lambda quest: True
    main.track_player = lambda names: None
    main.track_end = lambda later=False: None
    main.ui_goto_main = lambda: None
    monkeypatch.setattr(side_story, 'quests_call', lambda config: None)
    monkeypatch.setattr(side_story.SideQuestSkipStore, 'load', lambda self: None)
    monkeypatch.setattr(side_story.SideQuestSkipStore, 'save', lambda self: None)
    main.story_state = lambda: SimpleNamespace(target=SimpleNamespace(id=work.pieces, cn='', name=''), text='',
                                               same=lambda other: False)
    main.story_step = work
    return main


def sim(work, monkeypatch, request):
    from tasks.event.sim.sim import EventSim
    main = quiet(EventSim(Config('template', task='EventSim'), device=SimDevice()))
    main.sim_events = lambda: [60001]
    main.sim_enter = lambda: True
    main.sim_record = dict
    # A run in progress, a day of it is a piece
    main.appear = lambda *args, **kwargs: True
    main.sim_resume = main.sim_leave = lambda: None
    main.handle_story_skip = main.handle_sim_popup = lambda: False
    main.handle_sim_guide = lambda page='': False
    main.sim_page = lambda: 'run'
    main.sim_day_ends_turn = lambda: False
    main.sim_on_run = work
    return main


TASKS = [
    ('Chest', chest), ('Gather', gather), ('WorldExplore', explore), ('ParticleFarm', particle), ('Stroll', stroll),
    ('KiboCatch', kibo('codex')), ('KiboCatch', kibo('farm')), ('KiboCatch', kibo('planner')),
    ('KiboCollect', collect), ('KiboRare', rare), ('EventSim', sim), ('SideQuest', side), ('StoryQuest', story)]


def schedule(task, main, monkeypatch):
    """
    Returns:
        tuple[Scheduler, dict]: Its NextRun of the tasks in the dict, in memory
    """
    scheduler = Scheduler('template')
    config = scheduler.__dict__['config'] = main.config
    scheduler.__dict__['device'] = SimpleNamespace(screenshot_deque=[], dialog_deque=[])
    scheduler.__dict__[task] = main.run
    config.task = task
    next_run = {task: getnow() - timedelta(seconds=1)}

    def task_delay(self, minute=None, server_update=None, target=None, task=None):
        times = [target] if target is not None else []
        if minute is not None:
            times.append(getnow() + timedelta(minutes=minute))
        if server_update is not None:
            times.append(getnow() + timedelta(hours=9))
        next_run[task or self.task] = min(times)

    cross_get = Config.cross_get
    monkeypatch.setattr(Config, 'task_delay', task_delay, raising=False)
    monkeypatch.setattr(Config, 'task_call', lambda self, *args, **kwargs: True)
    monkeypatch.setattr(Config, 'cross_get', lambda self, name, group, arg, **kwargs: next_run.get(name)
                        if arg == 'NextRun' else cross_get(self, name, group, arg, **kwargs))
    return scheduler, next_run


def test_every_open_ended_task_is_here():
    assert {name for name, _ in TASKS} == set(OPEN_ENDED)


@pytest.mark.parametrize('task, build', TASKS, ids=['Chest', 'Gather', 'WorldExplore', 'ParticleFarm', 'Stroll',
                                                    'KiboCatch-codex', 'KiboCatch-farm', 'KiboCatch-planner',
                                                    'KiboCollect', 'KiboRare', 'EventSim', 'SideQuest',
                                                    'StoryQuest'])
class TestSeven:
    def test_stop(self, task, build, stopping, logs, monkeypatch, request):
        work = Work(stopping)
        scheduler, next_run = schedule(task, build(work, monkeypatch, request), monkeypatch)
        assert scheduler._run_task(task) is True
        assert work.pieces == 1, 'the piece it was at, no other one'
        assert next_run[task] <= getnow(), 'still due'
        assert [line for line in logs if line.startswith(f'{task} ends here: a stop was requested')], logs
        assert scheduler.config.turn is None

    def test_no_stop(self, task, build, stopping, logs, monkeypatch, request):
        """The same run without a stop goes on: the fakes above do not end it"""
        class Second(Work):
            def __call__(self, *args, **kwargs):
                super().__call__(*args, **kwargs)
                if self.pieces == 2:
                    raise KeyboardInterrupt

        work = Second(stopping, stop_at=None)
        scheduler, _ = schedule(task, build(work, monkeypatch, request), monkeypatch)
        with pytest.raises(KeyboardInterrupt):
            scheduler._run_task(task)
        assert work.pieces == 2 and logs == []


class TestLimit:
    @pytest.fixture
    def config(self):
        return SimpleNamespace(turn=Turn('Chest'))

    def test_time(self, config, stopping, clock):
        limit = TurnLimit(config, 600).start()
        assert isinstance(limit, Timer) and not time_up(limit)
        clock.tick(601)
        assert time_up(limit) and not config.turn.stopped

    def test_part(self, config, stopping, clock):
        limit = TurnLimit(config, 600).start()
        clock.tick(400)
        assert limit.part(100).limit == 100
        part = limit.part(500)
        assert part.limit == pytest.approx(200) and not part.reached()
        stopping.set()
        assert part.reached()

    def test_no_time(self, config, stopping, clock):
        limit = TurnLimit(config).start()
        clock.tick(10 ** 7)
        assert not limit.reached()
        stopping.set()
        assert limit.reached()

    def test_stop_taken_back(self, config, stopping, logs):
        limit = TurnLimit(config, 600).start()
        # Nobody looked meanwhile: as if nothing was
        stopping.set()
        stopping.clear()
        assert not limit.reached() and logs == []
        # The task was told: it stays told, half of it may be over already. One line in the log
        stopping.set()
        assert limit.reached()
        stopping.clear()
        assert limit.reached() and turn_stopped(config) and len(logs) == 1

    def test_other_tasks(self, stopping):
        """A bounded task that uses the same code (Gather for the home, a farm of a species) runs to its end"""
        stopping.set()
        for config in (SimpleNamespace(turn=None), SimpleNamespace()):
            assert not TurnLimit(config, 600).start().reached() and not turn_stopped(config)


class TestScheduler:
    def run(self, task, func, monkeypatch):
        main = SimpleNamespace(config=Config('template', task=task))
        main.run = lambda: func(main.config)
        scheduler, next_run = schedule(task, main, monkeypatch)
        monkeypatch.setattr(scheduler, '_task_result', lambda *args, **kwargs: None)
        monkeypatch.setattr(scheduler, '_history_done', lambda *args, **kwargs: None)
        monkeypatch.setattr(scheduler, '_stop_on_client_check', lambda *args, **kwargs: None)
        monkeypatch.setattr(scheduler, '_save_error_log', lambda *args, **kwargs: None)
        monkeypatch.setattr(scheduler, '_rescue_game', lambda *args, **kwargs: True)
        scheduler._run_task(task)
        return (next_run[task] - getnow()).total_seconds() / 60

    def test_bounded_task(self, stopping, monkeypatch):
        def run(config):
            stopping.set()
            assert config.turn is None and not turn_stopped(config)
            config.task_delay(server_update=True)

        assert self.run('Dungeon', run, monkeypatch) > 60

    def test_done_before_the_stop_was_seen(self, stopping, monkeypatch):
        """The stop came with the last chest: the task is done, not one more run"""
        def run(config):
            stopping.set()
            config.task_delay(server_update=True)

        assert self.run('Chest', run, monkeypatch) > 60

    def test_short_wait_is_kept(self, stopping, monkeypatch):
        """WorldExplore leaves a challenge on the screen a minute"""
        def run(config):
            stopping.set()
            assert turn_stopped(config)
            config.task_delay(minute=1)

        assert 0 < self.run('WorldExplore', run, monkeypatch) < SHORT_SLICE_DELAY

    def test_failure_is_no_turn(self, stopping, monkeypatch):
        def run(config):
            stopping.set()
            assert turn_stopped(config)
            config.task_delay(server_update=True)
            raise GameStuckError('stuck')

        assert self.run('Chest', run, monkeypatch) > 60


def test_kibo_farm_wait_ends(tmp_path, stopping):
    """Up to 150 s for a respawn, nobody has to wait for them"""
    from tasks.combat.boss_catch import BossCatchOutcome
    main = StubFarmKibo(tmp_path, outcomes=[BossCatchOutcome(status='caught', throws=1, cards_spent=1)])
    main.config.turn = Turn('KiboCatch')
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        main.now[0] += seconds
        stopping.set()

    assert main.kibo_farm('森彩灵蝶', count=3, method='boss_only', now_fn=lambda: main.now[0], sleep_fn=sleep) == 1
    assert len(slept) == 1 and len(main.boss_calls) == 1


def test_particle_stop_before_the_first_camp(stopping):
    """A stop while the big map is looked at: no leg, and no reading of the amounts that did not change"""
    main = particle(Work(stopping, stop_at=None), pytest.MonkeyPatch(), None)
    main.config.turn = Turn('ParticleFarm')
    main.particle_scan_fresh = lambda plane, points: stopping.set()
    main.route_run = lambda *args, **kwargs: pytest.fail('a leg after the stop')
    main.run()
    assert len(main.reads) == 1 and main.squads == [True, False]


def test_particle_stop_before_the_squad(stopping):
    main = particle(Work(stopping, stop_at=None), pytest.MonkeyPatch(), None)
    main.config.turn = Turn('ParticleFarm')
    main.particle_sweep = lambda deadline: pytest.fail('the farm after the stop')
    read = main.particle_read
    main.particle_read = lambda: (stopping.set(), read())[1]
    main.run()
    assert True not in main.squads


@pytest.mark.parametrize('stop_at, calls', [(None, 2), (1, 0)])
def test_explore_panel_after_a_stop(stopping, monkeypatch, stop_at, calls):
    """Reading and claiming the 探索度 of a map takes minutes, not after a stop"""
    from tasks.explore import panel
    main = explore(Work(stopping, stop_at=stop_at), monkeypatch, None)
    main.config.turn = Turn('WorldExplore')
    main._run_options = lambda: ([100000], ('chest',), 30)
    main._auto_calibrate_enabled = lambda: True
    main.collectible_targets = lambda *args, **kwargs: [1]
    main.bigmap_plane_set = lambda plane: True
    done = []
    monkeypatch.setattr(panel, 'plane_needs_live_calibration', lambda *args, **kwargs: False)
    monkeypatch.setattr(panel, 'audit_plane_explore_panel', lambda wc, plane: done.append('read') or [])
    monkeypatch.setattr(panel, 'reconcile_route_record', lambda *args, **kwargs: {})
    monkeypatch.setattr(panel, 'claim_explore_rewards', lambda wc, plane: done.append('claim'))
    main.run()
    assert len(done) == calls


def test_particle_wait_ends(stopping):
    main = StubParticleFarm()
    main.config.turn = Turn('ParticleFarm')
    main.device.stuck_record_clear = lambda: None
    stopping.set()
    # Before the first leg the time does not run yet, the stop counts all the same
    main.particle_wait(3600, Timer(600))
    main.particle_legs = lambda: [(SimpleNamespace(id=100000, cn=''), leg())]
    assert main.particle_sweep(TurnLimit(main.config, 600)) == 'time'
    assert main.scans == []
