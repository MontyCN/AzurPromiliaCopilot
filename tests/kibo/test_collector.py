from types import SimpleNamespace

from alasio.base.timer import getnow

from tasks.kibo import collector
from tasks.kibo.collector import CITY, KiboCollect, VALLEY, collect_planes, collect_species
from tasks.map.route.extra import regional_explore_kibos


class TestPlan:
    def test_scope(self):
        explore = collect_species('explore')
        assert len(explore) == 154 and explore < collect_species('all')

    def test_map_order(self):
        valley, city = regional_explore_kibos(plane=VALLEY), regional_explore_kibos(plane=CITY)
        half = {s: 1 for s in city[:40]} | {s: 1 for s in valley[:10]}
        assert collect_planes('lowest', half.get)[:2] == (VALLEY, CITY)
        half = {s: 1 for s in valley}
        assert collect_planes('lowest', half.get)[:2] == (CITY, VALLEY)
        assert collect_planes('valley', half.get)[:2] == (VALLEY, CITY)
        assert collect_planes('city', half.get)[:2] == (CITY, VALLEY)


class _Task(KiboCollect):
    def __init__(self, blocked=None, wanted=(set(), set())):
        self.delays, self.calls = [], []
        self.config = SimpleNamespace(
            KiboCollect=SimpleNamespace(Scope='explore', Goal=5, MapOrder='lowest', Card='cheapest', CardReserve=20,
                                        TimeLimit=30),
            task_delay=lambda **kw: self.delays.append(kw),
            task_call=lambda task, force_call=True: self.calls.append(task),
            cross_get=lambda *args, default=None: True,
        )
        self.blocked, self.wanted = blocked or {}, wanted
        self.runs = []

    def collect_counts_read(self, species):
        pass

    def kibo_collect_wanted(self, species, goal):
        return self.wanted

    def collect_report(self, species, goal):
        return self.blocked

    def map_level_restore(self):
        pass

    def ui_goto_main(self):
        pass

    def kibo_catch_record(self):
        return SimpleNamespace(count=lambda s: None)

    def kibo_collect(self, species, **kwargs):
        self.runs.append((species, kwargs))


class TestSchedule:
    def test_done_stays_home(self):
        task = _Task()
        task.run()
        assert task.runs == [] and task.delays == [{'server_update': 'weekday1-04:00'}]

    def test_only_blocked_left(self):
        task = _Task(blocked={1: 'boss', 2: 'locked'}, wanted=({1, 2}, set()))
        task.run()
        # A region may open any day
        assert task.runs == [] and task.delays == [{'server_update': True}]

    def test_run(self):
        task = _Task(blocked={1: 'boss'}, wanted=({1, 3}, {4}))
        task.run()
        (species, kwargs), = task.runs
        assert species == {3, 4} and kwargs['goal'] == 5 and kwargs['reserve'] == 20
        assert task.delays == [{'minute': collector.NEXT_RUN, 'server_update': True}] and task.calls == []

    def test_time_up(self, monkeypatch):
        # Stops are left: due again, the others have their turn first
        task = _Task(wanted=({3}, set()))
        task.kibo_collect = lambda species, **kwargs: setattr(task.kibo_collect_deadline, 'limit', 0)
        task.run()
        (delay,), = [d.items() for d in task.delays]
        assert delay[0] == 'target' and (delay[1] - getnow()).total_seconds() <= 0

    def test_no_card(self):
        task = _Task()
        task.kibo_no_card = True
        task.collect_schedule()
        assert task.calls == ['HomeProduce'] and task.delays == [{'server_update': True}]

    def test_box_full(self):
        task = _Task()
        task.kibo_box_full = True
        task.collect_schedule()
        assert task.calls == ['KiboBox'] and task.delays == [{'server_update': True}]
