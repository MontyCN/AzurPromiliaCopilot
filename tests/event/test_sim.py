"""
The training sims without a screen: the rules from the tables, the policy, which run comes next.
"""
from types import SimpleNamespace

import pytest

from dev_tools.event_sim_bench import bench
from tasks.event.keywords import GameEvent
from tasks.event.sim.data import SimData
from tasks.event.sim.page import parse_gain
from tasks.event.sim.policy import RunState, SimPolicy
from tasks.event.sim.reward import SimQuest
from tasks.event.sim.sim import SIM_MORE_RUNS, EventSim
from tasks.event.sim.start import SimHelper


@pytest.fixture(params=SimData.all_ids())
def sim(request):
    return SimData.load(request.param)


class TestData:
    def test_shape(self, sim):
        assert GameEvent.find(sim.id) is not None
        assert sum(sim.days) == 12 and sim.actions == 3
        assert len(sim.ends) == 5 and len(sim.attrs) == 4
        # The first ending asks for nothing, the last one for four others
        ends = sorted(sim.ends)
        assert sim.goal(ends[0]) is None and sim.ends[ends[-1]]['needs']['endings'] == 4
        assert all(sim.goal(end)[1] == 800 for end in ends[1:])

    def test_references(self, sim):
        for event in sim.events.values():
            for picks in event['choices'].values():
                assert all(i in sim.options for i in picks)

    def test_hunt_marks(self):
        sim = SimData.load(60002)
        closed = [i for i in sim.options if sim.condition(i)]
        assert closed
        for ident in closed:
            _, _, counter, low, high = sim.condition(ident)
            assert sim.is_open(ident, ((counter, low),)) and sim.is_open(ident, ((counter, high),))
            assert not sim.is_open(ident, ((counter, high + 1),))


class TestPolicy:
    def test_training_of_the_ending(self, sim):
        policy = SimPolicy(sim)
        end = sorted(sim.ends)[1]
        attr, _ = sim.goal(end)
        other = next(a for a in sim.attrs if a != attr)
        state = RunState(sim, attrs=dict.fromkeys(sim.attrs, 100), end=end)
        assert policy.train_worth(state, {attr: 20}, 0) > policy.train_worth(state, {other: 20}, 0)
        # A training that fails is worth less
        assert policy.train_worth(state, {attr: 20}, 0) > policy.train_worth(state, {attr: 20}, 0.5)

    def test_rest_when_tired(self, sim):
        policy = SimPolicy(sim)
        end = sorted(sim.ends)[1]
        attr, _ = sim.goal(end)
        fresh = RunState(sim, attrs=dict.fromkeys(sim.attrs, 100), end=end, stamina=100, money=10000)
        tired = RunState(sim, attrs=dict.fromkeys(sim.attrs, 100), end=end, stamina=5, money=10000)
        gains = {attr: 30}
        assert policy.rest_worth(fresh) < policy.train_worth(fresh, gains, 0)
        assert policy.rest_worth(tired) > policy.train_worth(tired, gains, policy.fail_odds(0))

    def test_status_of_outings(self):
        # JP 2026-12-23: with 明察秋毫, +10 % from outings, an option of 75 points gave 82
        sim = SimData.load(60001)
        policy = SimPolicy(sim)
        state = RunState(sim, day=8, attrs={101: 768, 102: 437, 103: 408, 104: 848}, end=104)
        plain = policy.option_worth(state, 203402), policy.option_worth(state, 100102)
        state.status = {10035: None}
        assert policy.option_worth(state, 203402) == pytest.approx(plain[0] * 1.1)
        # Points of attributes only
        assert policy.option_worth(state, 100102) == pytest.approx(plain[1])

    def test_runs_reach_their_ending(self, sim):
        # Whole runs from the tables, all endings but the last
        for end in sorted(sim.ends)[1:4]:
            result = bench(sim, str(end), end, 3)
            assert result['reached'] == 1, end
            assert result['score'] > 12000


def test_gain():
    assert parse_gain('+25') == 25 and parse_gain('') == 0


def test_helper():
    attr = {'cn': '居合', 'jp': '居合'}
    row = SimHelper('修行時のステータス獲得量+8%。修行のたびに追加で「居合」ステータスが上昇')
    assert row.raises(attr) and not row.raises({'cn': '返技', 'jp': '返技'}) and not row.raises(None)


class TestNext:
    def play(self, goal, done, missions=(), runs=0, ident=60001):
        main = object.__new__(EventSim)
        main.config = SimpleNamespace(EventSim=SimpleNamespace(Goal=goal))
        main.sim = SimData.load(ident)
        return main.sim_next_end(set(done), list(missions), runs)

    def test_rewards(self):
        assert self.play('rewards', []) == 101
        assert self.play('rewards', [101, 103]) == 102
        # The last ending asks for four others
        assert self.play('rewards', [101, 102, 103, 104]) == 105
        done = [101, 102, 103, 104, 105]
        assert self.play('rewards', done) is None
        left = [SimQuest('修行を100回行う', 90, 100)]
        assert self.play('rewards', done, left) == 102
        assert self.play('rewards', done, left, runs=SIM_MORE_RUNS) is None

    def test_endings(self):
        assert self.play('endings', [101, 102, 103, 104, 105], [SimQuest('', 90, 100)]) is None

    def test_one_ending(self):
        assert self.play('ending_3', [101]) == 103
        assert self.play('ending_3', [101, 103]) is None
        # What it needs comes first
        assert self.play('ending_3', []) == 101
        assert self.play('ending_5', [101, 102], ident=60001) == 103
