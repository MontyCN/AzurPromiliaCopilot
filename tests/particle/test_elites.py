"""Elites (头目) in ParticleFarm, and the target from the growth plan"""
from types import SimpleNamespace

import pytest

from alasio.base.timer import Timer

from module.config.config_file import ConfigFile
from tasks.combat.world_fight import elite_boss, elite_options
from tasks.kibo.farm import BOSS_DAILY_LIMIT, BossDailyRecord
from tasks.map.route.record import RouteRecord
from tasks.map.world.world import DONE, SKIP, RouteRun
from tasks.particle import farm
from tasks.particle.keywords import ParticleCamp
from tasks.particle.plan import ParticleGain, elite_targets, is_elite
from tests.particle.test_farm import full, stub  # noqa: F401
from tests.sim import FakeClock

RAY, SIGNY = 1001018, 1011005
WATER = {701: 1.}


@pytest.fixture
def main(stub, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(BossDailyRecord, 'for_config', classmethod(
        lambda cls, config, folder=None, now=None: cls(ConfigFile('elites', 'boss_daily', folder=str(tmp_path)))))
    stub.particle_amounts, stub.particle_caps = full(0), {}
    stub.particle_weights = WATER
    stub.config.ParticleFarm.Elites = True
    stub.config.ParticleFarm.ElementMode = 'custom'
    stub.config.ParticleFarm.Elements = ('water',)
    stub.particle_record = RouteRecord(ConfigFile('elites', 'route', folder=str(tmp_path)))
    stub.particle_gain = ParticleGain()
    return stub


def kills(boss_id, count):
    record = BossDailyRecord.for_config(None)
    record.add(boss_id, count)
    record.save()


def test_off_until_the_player_asks_for_it(stub):  # noqa: F811
    assert stub.config.ParticleFarm.Elites is False
    assert stub.particle_elites() == []


def test_every_elite_drops_particles():
    for elite in elite_options():
        camp = ParticleCamp.instances[elite.enemy_group]
        # 30 at the lowest step, twice that at the highest; light and dark drop half
        share = 30 / len(camp.species and elite.element)
        assert {v[0] for _, v in camp.particles} <= {share, share / 2}, elite
        assert all(v[-1] == 2 * v[0] for _, v in camp.particles)


def test_elites_with_kills_left(main):
    assert [elite_boss(t).id for t in elite_targets(100000, main.particle_elites(), WATER)] == [RAY]
    # 蓝羽西格尼 drops only 水, 猎燃狂鲨 half 火
    assert [elite_boss(t).id for t in elite_targets(101000, main.particle_elites(), WATER)] == [SIGNY, 1011008]
    kills(RAY, BOSS_DAILY_LIMIT)
    assert RAY not in {e.id for e in main.particle_elites()}
    spot = next(t for t in elite_targets(101000, main.particle_elites(), WATER)).position
    assert SIGNY not in [elite_boss(t).id for t in elite_targets(101000, main.particle_elites(), WATER, [spot])]
    main.config.ParticleFarm.Elites = False
    assert main.particle_elites() == []


def test_the_elite_of_the_kibo_farm_is_left_to_it(main, monkeypatch):
    ray = next(e for e in elite_options() if e.id == RAY)
    values = {'Enable': True, 'Mode': 'farm', 'FarmSpecies': f'KiboSpecies_{ray.pet}', 'FarmFamily': True}
    monkeypatch.setattr(type(main.config), 'cross_get', lambda self, task, group, arg, default=None: values[arg])
    assert RAY not in {e.id for e in main.particle_elites()}
    values['Mode'] = 'codex'
    assert RAY in {e.id for e in main.particle_elites()}


def test_a_kill_counts_for_the_day(main):
    target = elite_targets(100000, main.particle_elites(), WATER)[0]
    asked = []

    def field_fight(provoke=False, boss=None, shiny_action=None):
        asked.append((boss.id, shiny_action))
        return 'win'

    main.field_fight = field_fight
    main.special_after_fight = lambda: None
    assert main.particle_stop(SimpleNamespace(target=target)) == DONE
    assert asked == [(RAY, 'abort')]
    assert BossDailyRecord.for_config(None).count(RAY) == 1
    assert main.particle_gain.particles == {701: 30.}


@pytest.mark.parametrize('sight', [None, 'marker'])
def test_a_look_for_a_special_kibo_after_each_elite(main, sight):
    # The fight hid its marker, the next leg would lead away from it
    calls = []
    results = ['win', 'none']
    main.field_fight = lambda provoke=False, boss=None, shiny_action=None: calls.append('fight') or results.pop(0)
    main.special_after_fight = lambda: calls.append('look') or sight
    main.handle_special_marker = lambda: calls.append('react') or False
    react = ['react'] if sight else []
    elite = SimpleNamespace(target=elite_targets(100000, main.particle_elites(), WATER)[0])
    assert main.particle_stop(elite) == DONE
    assert calls == ['fight', 'look'] + react
    # Nobody there: no fight hid anything
    assert main.particle_stop(elite) == SKIP
    assert calls == ['fight', 'look'] + react + ['fight']


@pytest.mark.parametrize('camps', [True, False])
def test_sweep_goes_from_elite_to_elite(main, monkeypatch, camps):
    clock = FakeClock(1_800_000_000.)
    monkeypatch.setattr(farm, 'time', SimpleNamespace(time=lambda: clock.now))
    if not camps:
        monkeypatch.setattr(main, 'particle_plan', lambda plane: None)
    visits, waits = [], []

    def wait(seconds, deadline):
        waits.append(len(visits))
        clock.tick(seconds)

    monkeypatch.setattr(main, 'particle_wait', wait)

    def route_run(plan, handler, record=None, deadline=None, enough=None):
        run, target = RouteRun(), plan.legs[0].targets[0]
        clock.tick(50.)
        run.done = 1
        if is_elite(target):
            boss = elite_boss(target)
            visits.append((boss.id, clock.now))
            kills(boss.id, 1)
        else:
            visits.append((0, clock.now))
        return run

    monkeypatch.setattr(main, 'route_run', route_run)
    assert main.particle_sweep(Timer(100000)) == 'camps'
    for boss_id in (RAY, SIGNY, 1011008):
        times = [t for b, t in visits if b == boss_id]
        assert len(times) == BOSS_DAILY_LIMIT
        assert min(b - a for a, b in zip(times, times[1:])) >= farm.ELITE_RESPAWN
    # Never the same elite twice in a row while there is anything else, a wait only once the camps are used up
    order = [b for b, _ in visits]
    last = max((i for i, b in enumerate(order) if not b), default=0)
    assert all(a != b for a, b in zip(order[:last], order[1:last]) if a)
    assert order[0] in (RAY, SIGNY)
    assert all(0 not in order[index:] for index in waits)
    if not camps:
        assert len(waits) <= 2 and len(order) == 3 * BOSS_DAILY_LIMIT


@pytest.mark.parametrize(('need', 'delay', 'swept'), [
    ({}, {'server_update'}, None),
    ({701: 200}, {'target'}, {701}),
    (None, {'target'}, set(range(700, 709))),
])
def test_what_the_growth_plan_needs(main, monkeypatch, need, delay, swept):
    main.config.ParticleFarm.ElementMode = 'plan'
    monkeypatch.setattr(farm, 'particle_need', lambda config, amounts=None: need)
    main.reads = [(full(1000), {}), (full(1000), {})]
    seen = []
    main.particle_sweep = lambda deadline: seen.append({c for c, w in main.particle_weights.items() if w}) or 'time'
    main.run()
    assert seen == ([swept] if swept else [])
    assert set(main.delays[-1]) == delay
    if need:
        assert main.particle_target == {701: 1200}
        main.particle_gain.particles = {701: 199.}
        assert not main.particle_enough()
        main.particle_gain.particles = {701: 200.}
        assert main.particle_enough()
