import time
from types import SimpleNamespace

import pytest

from module.config.config_file import ConfigFile
from tasks.kibo.catch_record import KiboCatchRecord
from tasks.kibo.collect import (
    EMPTY_RETRY, MISSED_RETRY, MISSED_VISITS, CollectStop, collect_blockers, collect_stops, collect_travel,
    collect_value)
from tasks.kibo.farm import FarmState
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
        assert collect_travel(s, FRIS, (0., 0.)) == pytest.approx(2.6)
        assert collect_travel(s, 100000, (0., 0.)) == pytest.approx(35.)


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
        self._catch_record = KiboCatchRecord(ConfigFile('t', 'kibo_catch', folder=str(tmp_path)))
        self.there = there
        self.cards = 0
        self.visited = []

    def kibo_collect_state(self):
        return FarmState()

    def farm_goto_spot(self, spot):
        self.visited.append(spot.key)
        return True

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
