"""A challenge sweep fights with the combat squad: one switch in before the first fight, one back at the end."""
from types import SimpleNamespace

import pytest
from alasio.base.exception import GameStuckError, GameTooManyClickError

from module.config.config_file import ConfigFile
from tasks.explore import region_plan
from tasks.explore.minigames import scarecrow
from tasks.explore.minigames.data import minigame_spec, minigame_specs
from tasks.explore.minigames.runner import MINIGAME_FIGHT_TYPES, WorldMinigames, minigame_has_fight
from tasks.explore.minigames.stats import MinigameStats
from tasks.map.route.record import RouteRecord
from tasks.map.world.world import SKIP
from tasks.tool import team as team_module
from tasks.tool.team_kibo import TAUNT_KIBO


def test_fights_are_the_camps_chests_scarecrows_rescues_strongholds_and_guarded_boards():
    for spec in minigame_specs():
        if spec.type in (3, 12, 23, 28, 29):
            assert minigame_has_fight(spec)
        elif spec.type not in MINIGAME_FIGHT_TYPES and spec.type != 14:
            assert not minigame_has_fight(spec)
    # Altars with a 击败守卫怪物 child (12064: Lv.46 厄卒) go in with the combat squad
    assert minigame_has_fight(minigame_spec(12062)) and minigame_has_fight(minigame_spec(10194))
    assert not minigame_has_fight(minigame_spec(10219))
    # PL20389: the Lv.62 elite of group 6202 stands by the board; PL10166 has nobody
    assert minigame_has_fight(minigame_spec(20389))
    assert not minigame_has_fight(minigame_spec(10166))
    assert not minigame_has_fight(None)


class FakeTeam:
    def __init__(self):
        self.calls = []
        self.prefer = []
        self.error = {}
        # The squad to go back to, combat_pending()
        self.pending = 0

    def team_combat(self, enable, prefer=()):
        self.calls.append(enable)
        self.prefer.append(tuple(prefer))
        if enable in self.error:
            raise self.error[enable]
        self.pending = 1 if enable else 0
        return True


@pytest.fixture
def runner(tmp_path, monkeypatch):
    mg = WorldMinigames.__new__(WorldMinigames)
    mg.settings = {('WorldExplore', 'CombatSquad'): True}
    mg.config = SimpleNamespace(
        config_name='test', WorldExplore=SimpleNamespace(ChallengeOnly=False, MinigameMode='always'),
        cross_get=lambda task, group, arg, default: mg.settings[task, arg])
    mg._mg_stats = MinigameStats(ConfigFile('test', 'minigame_stats', folder=str(tmp_path)))
    mg._region_options = lambda: (None, None, False)
    mg.nav_gates_closed = lambda _: []
    mg.nav_mount_profile_load = lambda: None
    mg.nav_fly_has_stamina = True
    mg.bigmap_plane_set = lambda pid: True
    mg.world_teleports = lambda _: []
    mg.nav_fly_plane_allowed = lambda plane: False
    mg.nav_walk = lambda _: None
    mg._collect_aerial_pass = False
    mg.chest_detour = False
    mg._mg_is_challenge_hud = lambda: False
    mg.appear = lambda *_a, **_kw: False
    mg._mg_team_ready = lambda: True
    mg.recovered = []
    mg.device = SimpleNamespace(screenshot=lambda: None, click_record_clear=lambda: mg.recovered.append('clear'))
    mg.ui_goto_main = lambda: mg.recovered.append('main')
    team = FakeTeam()
    mg._mg_team_set = lambda: team
    mg.team = team
    mg.legs = []
    mg.route_run = lambda plan, handler, **kw: mg.legs.append(list(team.calls))
    monkeypatch.setattr(region_plan, 'build_region_plan', lambda *_a, **_kw: [])
    monkeypatch.setattr(region_plan, 'group_targets_by_decisions', lambda *_: [])
    monkeypatch.setattr(region_plan, 'log_region_plan', lambda *_a, **_kw: None)
    monkeypatch.setattr(team_module, 'combat_pending', lambda _name: team.pending)
    monkeypatch.setattr(scarecrow, 'PLAYED', True)
    mg.rec = RouteRecord(ConfigFile('test', 'route', folder=str(tmp_path)))
    return mg


def test_a_sweep_with_fights_switches_in_before_the_route_and_back_after(runner):
    runner.sweep_minigame_types([23], record=runner.rec)
    # Switched before the first route of the sweep, one switch for both maps
    assert runner.legs and runner.legs[0] == [True]
    assert runner.team.calls == [True, False]
    # The scarecrow defences want a kibo that taunts the birds off the post
    assert runner.team.prefer[0] == TAUNT_KIBO


def test_fights_without_a_scarecrow_keep_the_mark_scored_kibo(runner):
    runner.sweep_minigame_types([3], record=runner.rec)
    assert runner.team.calls[:1] == [True] and runner.team.prefer[0] == ()


def test_a_sweep_without_fights_leaves_the_squad(runner):
    runner.sweep_minigame_types([11], record=runner.rec)
    assert runner.legs and runner.team.calls == []
    # A board without guards is no fight
    runner.rec.filter = lambda targets: [t for t in targets if t.ref == 10166]
    runner.sweep_minigame_types([13], planes=[100000], record=runner.rec)
    assert runner.team.calls == []


def test_one_switch_in_and_one_back_for_the_whole_easy_to_hard_pass(runner):
    sweep = WorldMinigames.sweep_minigame_types.__get__(runner)
    seen = []
    runner.sweep_minigame_types = lambda types, **kw: seen.extend(types) or sweep(types, **kw)
    runner.sweep_easy_to_hard(planes=[101000], record=runner.rec)
    assert {3, 12, 23, 28, 29} <= set(seen)
    assert runner.team.calls == [True, False]
    # A wave script holding the scope around its own sweeps gets the same
    runner.team.calls.clear()
    with runner.mg_team_scope():
        runner.sweep_minigame_types([3], record=runner.rec)
        runner.sweep_minigame_types([29], record=runner.rec)
        assert runner.team.calls == [True]
    assert runner.team.calls == [True, False]


def test_the_option_off_keeps_the_active_squad(runner):
    runner.settings['WorldExplore', 'CombatSquad'] = False
    runner.sweep_minigame_types([23, 29], record=runner.rec)
    assert runner.team.calls == []
    # Turned off after a run that was cut short: the player's squad comes back
    runner.team.pending = 2
    runner.sweep_minigame_types([23, 29], record=runner.rec)
    assert runner.team.calls == [False]


def test_no_switch_back_while_a_challenge_is_still_on(runner):
    runner._mg_is_challenge_hud = lambda: True
    runner.sweep_minigame_types([23], record=runner.rec)
    assert runner.team.calls == [True]
    # The next sweep without fights goes back to the squad left in the team file
    runner._mg_is_challenge_hud = lambda: False
    runner.sweep_minigame_types([11], record=runner.rec)
    assert runner.team.calls == [True, False]


def test_an_error_leaves_the_switch_back_to_the_next_sweep(runner):
    def route_run(*_a, **_kw):
        raise RuntimeError('game stuck')

    runner.route_run = route_run
    with pytest.raises(RuntimeError):
        runner.sweep_minigame_types([23], record=runner.rec)
    assert runner.team.calls == [True]
    assert runner._mg_team_depth == 0


@pytest.mark.parametrize('error', [GameTooManyClickError, GameStuckError])
def test_a_refused_switch_in_is_logged_and_the_sweep_goes_on(runner, error):
    # Live 12-16 02:03: 编队 refused inside the T28 rescue left on by a restart, GameTooManyClickError ended 20399
    runner.team.error[True] = error('MENU_GOTO_TEAM')
    runner.sweep_minigame_types([23], record=runner.rec)
    assert runner.legs, 'the route runs with the active squad'
    assert runner.recovered[:2] == ['clear', 'main']
    # Tried once in the sweep, there is no way back to go
    assert runner.team.calls == [True]


def test_no_switch_while_a_challenge_runs_or_a_fight_goes_on(runner):
    runner._mg_team_ready = lambda: False
    runner.sweep_minigame_types([23, 29], record=runner.rec)
    assert runner.legs and runner.team.calls == []


def test_the_squad_goes_back_only_out_of_a_fight(runner):
    ready = iter([True, False, True])
    runner._mg_team_ready = lambda: next(ready)
    runner.sweep_minigame_types([3], record=runner.rec)
    # Still in a fight at the end of the sweep
    assert runner.team.calls == [True]
    runner.sweep_minigame_types([11], record=runner.rec)
    assert runner.team.calls == [True, False]


def test_a_refused_switch_back_is_left_to_the_next_sweep(runner):
    runner.team.error[False] = GameTooManyClickError('MENU_GOTO_TEAM')
    runner.sweep_minigame_types([23], record=runner.rec)
    assert runner.team.calls == [True, False]
    assert runner.recovered == ['clear', 'main']


class ReadyScreen:
    """WorldMinigames._mg_team_ready over a scripted list of screens: 'hud', 'fight', 'clear', 'challenge'."""

    def __init__(self, screens):
        self.mg = WorldMinigames.__new__(WorldMinigames)
        self.screens = list(screens)
        self.now = None
        self.retreats = 0
        mg = self.mg
        mg.ui_ensure = lambda page: None
        mg.ui_additional = lambda: False
        mg.device = SimpleNamespace(image=None)
        mg.loop = self.loop
        mg._mg_is_challenge_hud = lambda: self.now == 'challenge'
        mg.is_in_main = lambda: self.now != 'menu'
        mg.is_auto_fighting = lambda: self.now == 'fight'
        mg.is_combo = lambda: False
        mg.field_retreat = self.retreat

    def loop(self, skip_first=False, timeout=None):
        for screen in self.screens:
            self.now = screen
            yield

    def retreat(self):
        self.retreats += 1


@pytest.mark.usefixtures('slow_looks')
def test_ready_runs_out_of_the_fight_first(monkeypatch):
    import tasks.combat.enemy as enemy

    monkeypatch.setattr(enemy, 'enemy_bars', lambda image: [])
    screen = ReadyScreen(['fight', 'fight', 'clear', 'clear'])
    assert screen.mg._mg_team_ready()
    assert screen.retreats == 2
    # Still fighting when the time is up, or a challenge running: no switch
    assert not ReadyScreen(['fight'] * 5).mg._mg_team_ready()
    challenge = ReadyScreen(['clear', 'challenge', 'clear', 'clear'])
    assert not challenge.mg._mg_team_ready() and challenge.retreats == 0


class TestSpecialKibo:
    """Before a challenge that strikes the task looks for a special kibo, there, not from the map."""

    @staticmethod
    def play(runner, pid, monkeypatch, *, strict=True, clear=True, sight=None, caught=False):
        """
        Returns:
            tuple: The result, the groups the solver found proven in field_must_leave(), None if never entered
        """
        runner.config.SpecialKibo = SimpleNamespace(Unproven='strict' if strict else 'usual')
        runner.mg_rest_enabled = False
        runner.chest_count = 0
        runner.is_in_main = lambda: False
        runner._mg_safe_exit = lambda: None
        looks, played = [], []
        monkeypatch.setattr(runner, 'field_special_kibo', lambda: sight, raising=False)
        monkeypatch.setattr(runner, 'field_special_marker', lambda: caught, raising=False)
        monkeypatch.setattr(runner, 'field_clear', lambda: looks.append(pid) or clear, raising=False)

        def solver(spec):
            looks.clear()
            left = runner.field_must_leave()
            played.append((left, bool(looks)))
            return SKIP

        runner.solver_for_type = lambda _type: solver
        target = minigame_spec(pid).to_route_target()
        runner._last_mg_scan_sig = target.plane, target.region
        assert runner.collect_minigame(SimpleNamespace(target=target, position=target.position)) == SKIP
        assert runner._mg_groups == ()
        return played

    @pytest.mark.parametrize('pid', [20267, 20127, 20398])
    def test_strict_looks_first_and_leaves_when_not_clear(self, runner, monkeypatch, pid):
        assert self.play(runner, pid, monkeypatch, clear=False) == []

    def test_after_the_look_proven_guards_need_no_second_one(self, runner, monkeypatch):
        # No mount comes out during a round: the purification's own groups are proven by the game data
        assert self.play(runner, 20127, monkeypatch) == [(False, False)]
        # The moles have no enemies of their own
        assert self.play(runner, 20267, monkeypatch) == [(False, True)]

    def test_a_challenge_without_strikes_is_played_without_a_look(self, runner, monkeypatch):
        assert self.play(runner, 10166, monkeypatch, clear=False, sight=('marker', 0., 0., 0.)) == [(True, True)]

    @pytest.mark.parametrize('sight, caught, entered', [
        (('marker', 0., 0., 0.), False, False), (('marker', 0., 0., 0.), True, True),
        (('rare', 0., 0., 0.), True, False)])
    def test_a_marker_is_reacted_to_first_whatever_the_setting(self, runner, monkeypatch, sight, caught, entered):
        assert bool(self.play(runner, 20267, monkeypatch, strict=False, sight=sight, caught=caught)) is entered


def test_a_scarecrow_never_won_is_left_out_for_that_reason_only(runner, monkeypatch):
    monkeypatch.setattr(scarecrow, 'PLAYED', False)
    plans = []
    monkeypatch.setattr(region_plan, 'build_region_plan',
                        lambda pid, targets, **kw: plans.extend(minigame_spec(t.ref).type for t in targets) or [])
    runner.sweep_minigame_types([3, 23, 24], record=runner.rec)
    assert set(plans) == {3, 24} and not runner.rec.entries
