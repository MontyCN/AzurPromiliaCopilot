import math
import time
from types import SimpleNamespace

import pytest

from module.config.config_file import ConfigFile
from tasks.kibo.catch_record import KiboCatchRecord
from tasks.kibo.collect import (
    EMPTY_RETRY, MISSED_RETRY, MISSED_VISITS, CollectStop, collect_blockers, collect_stops, collect_value)
from tasks.kibo.farm import REFILL_SECONDS, WALK_RETRY, FarmState
from tasks.kibo.keywords import KiboSpecies
from tasks.kibo.kibo import KiboCatch

FRIS = 101000
# 丰饶谷地: 小岩蹄 / 重岩蹄 share camps; 环影猴 is a world boss only
SMALL, HEAVY, BOSS_ONLY = 500467, 500468, 500131


def stop(key, wants, position=(0., 0.), metres=60., plane=FRIS, occupancy=0.3):
    return CollectStop(key=key, kind='fight', species=KiboSpecies.instances[next(iter(wants))], plane=plane,
                       position=position, metres=metres, detail=key, wants=wants, occupancy=occupancy)


class TestStops:
    def test_shared_camps(self):
        stops = collect_stops({SMALL, HEAVY}, planes=(FRIS,))
        assert stops and all(s.plane == FRIS and set(s.wants) & {SMALL, HEAVY} for s in stops)
        assert any({SMALL, HEAVY} <= set(s.wants) for s in stops)
        assert len({s.key for s in stops}) == len(stops)

    def test_boss_only(self):
        stops = collect_stops({SMALL, BOSS_ONLY}, planes=(FRIS,))
        assert collect_blockers({SMALL, BOSS_ONLY}, stops) == {BOSS_ONLY: 'boss'}


class TestValue:
    def test_more_species_first(self):
        one, two = stop('a', {SMALL: 1.}), stop('b', {SMALL: 1., HEAVY: 1.})
        first = {SMALL, HEAVY}
        assert collect_value(two, first, set(), 0.3, 30) > collect_value(one, first, set(), 0.3, 30)

    def test_never_caught_before_more(self):
        near, far = stop('a', {SMALL: 1.}), stop('b', {HEAVY: 1.})
        assert collect_value(far, {HEAVY}, {SMALL}, 0.3, 60) > collect_value(near, {HEAVY}, {SMALL}, 0.3, 20)
        assert collect_value(near, {HEAVY}, set(), 0.3) == 0

    def test_travel(self):
        s = stop('a', {SMALL: 1.}, position=(12., 0.))
        assert s.way(FRIS, (0., 0.)) == pytest.approx((2.6, 2.6))
        assert s.way(100000, (0., 0.)) == pytest.approx((40., 10.))


def test_rare_kibo_is_no_stop():
    # 珍迹 is up to SpecialKibo.Rare, a plain throw at its spot is not
    from tasks.kibo.collect import collect_blockers, collect_stops
    from tasks.kibo.special import RARE_SPECIES
    assert collect_stops(RARE_SPECIES) == []
    assert collect_blockers(RARE_SPECIES, []) == {s: 'rare' for s in RARE_SPECIES}


class _Run(KiboCatch):
    """Walks and catches from a table: stop key -> kibo standing there"""
    def __init__(self, tmp_path, there):
        self.config = SimpleNamespace(is_template_config=True, config_name='t')
        self.minimap = SimpleNamespace(plane=FRIS, position=(0., 0.))
        self.unreachable = ()
        self._catch_record = KiboCatchRecord(ConfigFile('t', 'kibo_catch', folder=str(tmp_path)))
        self.there = there
        self.cards = 0
        self.visited = []

    def kibo_collect_state(self):
        return FarmState()

    def farm_goto_spot(self, spot):
        self.visited.append(spot.key)
        self.walk_given_up = 'no nearer' if spot.key in self.unreachable else ''
        return not self.walk_given_up

    def kibo_caught_add(self, spot):
        pass

    def farm_wild_spot(self, spot, goal=None, **kwargs):
        here = self.there.get(spot.key, [])
        for ident in list(here):
            if (self._catch_record.count(ident) or 0) < goal:
                here.remove(ident)
                self.cards += 1
                self._catch_record.caught(ident)
                self.caught_kibo = KiboSpecies.instances[ident]
                return 'caught'
        return 'none'


class TestRun:
    @pytest.fixture
    def stops(self, monkeypatch):
        import tasks.kibo.collect as collect
        stops = [stop('near', {SMALL: 1.}, (10., 0.)), stop('far', {HEAVY: 1., SMALL: 1.}, (300., 0.))]
        monkeypatch.setattr(collect, 'collect_stops', lambda species, locked=(), planes=(): list(stops))
        return stops

    def test_each_once(self, tmp_path, stops):
        run = _Run(tmp_path, {'near': [SMALL], 'far': [HEAVY, SMALL]})
        assert run.kibo_collect({SMALL, HEAVY}, goal=1) == 2
        # 小岩蹄 had its catch at the first stop, no second card on it
        assert run.visited == ['near', 'far'] and run.cards == 2
        # What attacks on the way and is not proven ordinary is not fought
        assert run.field_strict()

    def test_more_on_the_way(self, tmp_path, stops):
        run = _Run(tmp_path, {'near': [SMALL], 'far': [HEAVY, SMALL]})
        assert run.kibo_collect({SMALL, HEAVY}, goal=5) == 2
        assert run.cards == 3 and run._catch_record.count(SMALL) == 2

    def test_map_after_map(self, tmp_path, monkeypatch):
        import tasks.kibo.collect as collect
        stops = [stop('near', {SMALL: 1.}, (10., 0.)), stop('valley', {HEAVY: 1.}, plane=100000)]
        monkeypatch.setattr(collect, 'collect_stops', lambda species, locked=(), planes=(): list(stops))
        run = _Run(tmp_path, {'near': [SMALL], 'valley': [HEAVY]})
        assert run.kibo_collect({SMALL, HEAVY}, goal=1, planes=(100000, FRIS)) == 2
        assert run.visited == ['valley', 'near']

    def test_far_stop_by_its_worth(self, tmp_path, monkeypatch):
        """A long walk has no rule against it: some species have far stops only"""
        import tasks.kibo.collect as collect
        stops = [stop('far', {SMALL: 3., HEAVY: 3.}, (400., 0.), metres=400.), stop('near', {SMALL: .1}, (20., 0.))]
        monkeypatch.setattr(collect, 'collect_stops', lambda species, locked=(), planes=(): list(stops))
        for share, order in ((.1, ['far', 'near']), (1., ['near', 'far'])):
            stops[1].wants = {SMALL: share}
            run = _Run(tmp_path, {'near': [], 'far': []})
            run.kibo_collect({SMALL, HEAVY}, planes=(FRIS,))
            assert run.visited == order

    def test_visit_before_the_refill_teaches_nothing(self):
        state, camp = FarmState(now=0.), stop('a', {SMALL: 1.})
        state.learn(camp, True, refill=REFILL_SECONDS, now=20000.)
        state.learn(camp, False, refill=REFILL_SECONDS, now=20000. + 2700)
        assert state.learned == {'a': [1, 1]}
        state.learn(camp, False, refill=REFILL_SECONDS, now=20000. + 2700 + REFILL_SECONDS)
        assert state.learned == {'a': [2, 1]}

    def test_often_visited_is_learnt_too(self):
        """The three hours run from the last visit that counted, not from the last one"""
        state, camp = FarmState(now=0.), stop('a', {SMALL: 1.})
        for k in range(14):
            state.learn(camp, False, refill=REFILL_SECONDS, now=20000. + k * 2700)
        assert state.learned == {'a': [4, 0]}

    def test_unreachable_for_the_day(self, tmp_path, stops):
        run = _Run(tmp_path, {'near': [SMALL], 'far': [HEAVY]})
        run.unreachable, state = ('near',), FarmState()
        run.kibo_collect_state = lambda: state
        run.kibo_collect({SMALL, HEAVY}, goal=1)
        # Once may be the host, again later. Twice is a bad way
        assert not state.unreachable and state.ready['near'] < time.time() + WALK_RETRY + 1
        state.ready.clear()
        run.kibo_collect({SMALL, HEAVY}, goal=1)
        assert state.unreachable == {'near'} and run.visited.count('near') == 2
        state.ready.clear()
        run.kibo_collect({SMALL, HEAVY}, goal=1)
        assert run.visited.count('near') == 2

    def test_near_only_teaches_nothing(self, tmp_path, stops):
        """Looked from 15 m, nothing seen: no word about the camp, but a second walk like that ends it for the day"""
        run, state = _Run(tmp_path, {}), FarmState()
        run.kibo_collect_state = lambda: state
        run.farm_near_only = True
        stops.pop()
        run.kibo_collect({SMALL})
        assert state.learned == {} and state.given_up == {'near': 1}
        run.farm_near_only = False
        state.ready.clear()
        run.kibo_collect({SMALL}, limit=1)
        assert state.learned == {'near': [1, 0]}

    def test_route_length(self, tmp_path, monkeypatch):
        """The straight line says near, the way is round a mountain. Planned once for the stops that come out first"""
        import tasks.kibo.collect as collect
        landing = SimpleNamespace(id=7, landing=(1000., 0.))
        stops = [stop(name, {SMALL: 1.}, (1000. + 20 * k, 50.), metres=60. + 6 * k)
                 for k, name in enumerate('abcdefgh')]
        for s in stops:
            s.landings = (landing,)
        planned = []

        def metres(plane, a, b):
            planned.append(b)
            return 900. if b == stops[0].position else 71.

        monkeypatch.setattr(collect, 'route_metres', metres)
        run, state = _Run(tmp_path, {}), FarmState()
        value = (stops, (FRIS,), state, {SMALL}, set(), 100000, None)
        assert run.collect_pick(*value).key == 'b' and len(planned) == 2
        # Known the next time
        assert run.collect_pick(*value).key == 'b' and len(planned) == 2
        assert state.ways == {'a@7': 900., 'b@7': 71.}

    def test_no_way_on_foot(self, tmp_path, monkeypatch):
        """No route from the landing: only for a mount that flies (101000 (-162, 238), 12-23)"""
        import tasks.kibo.collect as collect
        there = stop('a', {SMALL: 1.}, (30., 0.))
        there.teleport = SimpleNamespace(id=7, landing=(1000., 0.))
        there.landings = (there.teleport,)
        monkeypatch.setattr(collect, 'route_metres', lambda *args: math.inf)
        run, state = _Run(tmp_path, {}), FarmState()
        value = ([there], (FRIS,), state, {SMALL}, set(), FRIS, (0., 0.))
        assert run.collect_pick(*value) is None and state.ways == {'a@7': -1.}
        run.nav_fly_has_stamina = False
        assert run.collect_pick(*value) is there

    def test_plan_in_the_log(self, tmp_path, stops, monkeypatch):
        lines = []
        monkeypatch.setattr('tasks.kibo.farm.logger.info', lines.append)
        run = _Run(tmp_path, {})
        run.collect_plan(stops, (FRIS,), FarmState(), {SMALL, HEAVY}, set())
        assert run.visited == [] and [line.split(',')[0] for line in lines] == [
            'Plan 1: 弗利斯城邦 near (10', 'Plan 2: 弗利斯城邦 far (300']
        assert 'way 2 s with 2 s of walk, chance 30%' in lines[0]

    def test_nothing_left(self, tmp_path, stops):
        run = _Run(tmp_path, {})
        for s in (SMALL, HEAVY):
            run._catch_record.set(s, 5)
        assert run.kibo_collect({SMALL, HEAVY}) == 0
        assert run.visited == []

    def test_missed_again_and_again(self, tmp_path, stops):
        """A kibo no card catches: a few visits a day, not one every five minutes until the cards are gone"""
        run = _Run(tmp_path, {})
        state, waits = FarmState(), []
        run.kibo_collect_state = lambda: state
        run.collect_visit = lambda stop, **kwargs: 'missed'
        stops.pop()
        for _ in range(MISSED_VISITS + 2):
            before = time.time()
            run.kibo_collect({SMALL})
            waits.append(round(state.ready.pop('near', before) - before))
        assert run.visited == ['near'] * MISSED_VISITS
        assert waits == [MISSED_RETRY, EMPTY_RETRY, EMPTY_RETRY, 0, 0]
