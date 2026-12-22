"""The difficulties a team lost (tasks/combat/tiers.py)"""
from types import SimpleNamespace

import pytest

from tasks.combat import tiers
from tasks.combat.tiers import UNPAID_DAY, UNPAID_RUN, TierMemory


@pytest.fixture
def world(monkeypatch, tmp_path):
    state = SimpleNamespace(day='2026-12-22', strength=(500, 'plan a'))
    monkeypatch.setattr(tiers, 'server_day', lambda now=None: state.day)
    monkeypatch.setattr(tiers, 'team_strength', lambda config: state.strength)
    config = SimpleNamespace(config_name='test', is_template_config=False)
    state.open = lambda: TierMemory(config, folder=str(tmp_path))
    return state


class TestMemory:
    def test_lost(self, world):
        assert world.open().cap('crisis') is None
        world.open().lost('crisis', 6)
        # Another start of APC knows it, only for this fight
        memory = world.open()
        assert memory.cap('crisis') == 5
        assert memory.cap('weekly:1') is None
        # Lower and lower until none is left
        memory.lost('crisis', 1)
        assert memory.cap('crisis') == 0

    def test_until_stronger(self, world):
        world.open().lost('crisis', 6)
        world.day = '2026-12-23'
        assert world.open().cap('crisis') == 5
        # One the player chose is tried again every day
        assert world.open().cap('crisis', today=True) is None
        world.strength = (509, 'plan a')
        assert world.open().cap('crisis') == 5
        world.strength = (510, 'plan a')
        assert world.open().cap('crisis') is None
        # Another team is not compared
        world.strength = (400, 'plan b')
        assert world.open().cap('crisis') is None

    def test_retry(self, world):
        world.open().lost('crisis', 6)
        world.day = '2027-01-04'
        assert world.open().cap('crisis') == 5
        world.day = '2027-01-05'
        assert world.open().cap('crisis') is None

    def test_stronger_on_the_same_day(self, world):
        # The rest of the day stays lower
        world.open().lost('crisis', 6)
        world.strength = (900, 'plan a')
        assert world.open().cap('crisis') == 5

    def test_stalled(self, world):
        memory = world.open()
        memory.lost('crisis', 6, 'stalled')
        assert memory.cap('crisis') == 5
        world.day = '2026-12-23'
        assert memory.cap('crisis') is None

    def test_stall_after_loss(self, world):
        memory = world.open()
        memory.lost('crisis', 6)
        memory.lost('crisis', 6, 'stalled')
        world.day = '2026-12-23'
        assert memory.cap('crisis') == 5

    def test_losses(self, world):
        memory = world.open()
        memory.lost('dungeon:101', 4)
        assert memory.cap('dungeon:101', losses=2) is None
        memory.lost('dungeon:101', 4)
        assert memory.cap('dungeon:101', losses=2) == 3

    def test_stall_on_a_later_day_keeps_the_loss(self, world):
        world.open().lost('crisis', 6)
        world.day = '2026-12-23'
        world.open().lost('crisis', 5, 'stalled')
        assert world.open().cap('crisis') == 4
        world.day = '2026-12-24'
        assert world.open().cap('crisis') == 5

    def test_won(self, world):
        memory = world.open()
        memory.lost('crisis', 6)
        memory.won('crisis', 5)
        assert memory.cap('crisis') == 5
        memory.won('crisis', 6)
        assert world.open().cap('crisis') is None

    def test_won_before(self, world):
        # One loss may be bad luck where the team won, two in a row are not, on two days either
        memory = world.open()
        memory.won('crisis', 6)
        memory.lost('crisis', 6)
        assert memory.cap('crisis') is None
        world.day = '2026-12-23'
        memory.lost('crisis', 6)
        assert world.open().cap('crisis') == 5
        # A win between them starts the count again
        memory.won('crisis', 6)
        memory.lost('crisis', 6)
        assert memory.cap('crisis') is None

    def test_opened_again_counts_anew(self, world):
        memory = world.open()
        memory.mark('crisis', 6)
        memory.lost('crisis', 6)
        memory.lost('crisis', 6)
        world.day, world.strength = '2026-12-23', (600, 'plan a')
        assert memory.cap('crisis') is None
        memory.lost('crisis', 6)
        assert memory.cap('crisis') is None

    @pytest.mark.parametrize('losses', [1, 2, 3, 10])
    @pytest.mark.parametrize('won', [0, 4])
    def test_always_ends(self, world, losses, won):
        """A team that wins nothing goes down tier by tier, never up again (losses=2 went 5 5 4 5 5 4 ... for ever)"""
        memory = world.open()
        memory.mark('dungeon:101', won)
        fought = []
        while (cap := memory.cap('dungeon:101', losses=losses)) != 0:
            fought.append(5 if cap is None else cap)
            memory.lost('dungeon:101', fought[-1])
            assert len(fought) <= 50
        assert fought == sorted(fought, reverse=True)
        assert fought.count(5) == losses
        assert fought.count(4) == max(losses, 2 if won else 1)


def fight(result='won', claimed=0, defeated=False):
    return SimpleNamespace(combat_result=result, combat_claimed=claimed, combat_defeated=defeated)


class TestResult:
    def test_lost_after_wins(self, world):
        # combat() won ten times and lost the eleventh
        memory = world.open()
        memory.result('dungeon:101', 5, fight('lost', claimed=10, defeated=True))
        assert memory.cap('dungeon:101') is None
        memory.result('dungeon:101', 5, fight('lost', defeated=True))
        assert memory.cap('dungeon:101') == 4

    def test_won_by_hand_without_the_chest(self, world):
        """combat_defeated with combat_result 'won': the same fight went on for ever"""
        memory = world.open()
        memory.result('dungeon:101', 2, fight('won', defeated=True))
        memory.result('dungeon:101', 2, fight('won', defeated=True))
        assert memory.cap('dungeon:101') == 1
        # The team can win it: tomorrow it is tried again
        world.day = '2026-12-23'
        assert memory.cap('dungeon:101') is None

    def test_limits(self, world):
        memory = world.open()
        for _ in range(UNPAID_RUN):
            assert memory.fights_left('dungeon')
            memory.result('dungeon:101', 1, fight())
        assert not memory.fights_left('dungeon')
        assert memory.fights_left('weekly')
        # Another run of the task goes on, until the limit of the day
        for _ in range(UNPAID_DAY - UNPAID_RUN):
            memory = world.open()
            assert memory.fights_left('dungeon')
            memory.result('dungeon:102', 1, fight())
        assert not world.open().fights_left('dungeon')
        world.day = '2026-12-23'
        assert world.open().fights_left('dungeon')

    def test_nothing_fought(self, world):
        # combat() without the stamina for a run is no fight, however often it is tried
        for _ in range(UNPAID_DAY + 1):
            world.open().result('dungeon:101', 1, fight(None))
        assert world.open().fights_left('dungeon')
        assert world.open().cap('dungeon:101') is None

    def test_the_next_day_goes_on(self, world):
        """A chosen VI, three losses a tier: the limit ended every day at III, a team that wins II never got there"""

        def play():
            memory = world.open()
            fought = []
            while memory.fights_left('dungeon'):
                cap = memory.cap('dungeon:101', losses=3, today=True)
                fought.append(6 if cap is None else cap)
                won = fought[-1] <= 2
                memory.result('dungeon:101', fought[-1], fight('won', 1) if won else fight('lost', defeated=True))
                if won:
                    break
            return fought

        assert play() == [6, 6, 6, 5, 5, 5, 4, 4, 4, 3]
        world.day = '2026-12-23'
        assert play() == [3, 3, 3, 2]
        world.day = '2026-12-24'
        assert play() == [3, 3, 3, 2]
        # A stronger team starts at the chosen one again
        world.day, world.strength = '2026-12-25', (600, 'plan a')
        assert play()[0] == 6
