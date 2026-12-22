import math

from module.config.config_file import ConfigFile
from tasks.kibo.keywords import KiboSpecies
from tasks.map.route.planner import RoutePlan, plan_route
from tasks.map.route.record import RouteRecord
from tasks.map.route.target import select_targets
from tasks.particle.keywords import ELEMENT_PARTICLE, ParticleCamp
from tasks.particle.plan import (
    PARTICLE_CURRENCY, PARTICLE_OPTIONS, ParticleGain, camp_elements, camp_value, particle_targets,
    particle_targets_of, particle_weights, particles_reached, sort_legs, target_camp,
)


class TestData:
    def test_element_particle(self):
        # The game's ELEMENT_CURRENCY_SINGLE order 地 水 火 风 冰 雷 木 光 暗 against element_type 1 火 2 风 3 地 ...
        assert ELEMENT_PARTICLE == {1: 702, 2: 703, 3: 700, 4: 706, 5: 704, 6: 701, 7: 705, 8: 707, 9: 708}
        assert sorted(PARTICLE_CURRENCY.values()) == list(range(700, 709))

    def test_camps_drop_their_elements(self):
        # A camp drops the particles of its kibo's elements and nothing else
        assert len(ParticleCamp.instances) > 250
        for camp in ParticleCamp.instances.values():
            drops = {c for c, _ in camp.particles}
            elements = {ELEMENT_PARTICLE[e] for e in camp_elements(camp)}
            # 巨刺凶鸟 (105) is no kibo of the tables, its element is only in WorldBoss
            assert drops and (drops <= elements or camp.id == 105), camp

    def test_yields(self):
        # 星云伊欧, 暗+雷, one member: 8 rolls at the first level step (10 from Lv.81), each roll one of the two,
        # dark 0-1
        camp = ParticleCamp.find(3230)
        assert KiboSpecies.find(camp.species[0]).element == (9, 7)
        assert camp.yield_of(0) == {705: 4.0, 708: 2.0}
        assert camp.yield_of(99) == {705: 5.0, 708: 2.5}

    def test_camps_on_the_maps(self):
        # Every placed enemy_fixed camp of particle kibo is a ParticleCamp
        for plane in (100000, 101000):
            targets = select_targets(plane, categories=['enemy_fixed'])
            camps = [t for t in targets if target_camp(t) is not None]
            assert len(camps) > 400
            assert all(t.reborn in ('6|600', '5|1|4', '1|1', '') for t in camps)


class TestDecision:
    def test_targets(self):
        caps = {702: 7000}
        goals = particle_targets_of(caps, 0)
        assert goals[702] == 7000 and goals[700] == 6000
        goals = particle_targets_of(caps, 3000)
        assert goals[702] == 3000 and goals[708] == 3000
        # A target above the cap is the cap
        assert particle_targets_of({}, 9000)[700] == 6000

    def test_weights_auto(self):
        amounts = {c: 6000 for c in range(700, 709)}
        amounts[702] = 1500
        amounts[703] = 4500
        weights = particle_weights(amounts, {}, 0, PARTICLE_OPTIONS)
        assert weights[702] == 0.75
        assert weights[703] == 0.25
        assert weights[700] == 0.
        # Unknown amounts: every chosen one counts fully
        assert particle_weights({}, {}, 0, ('fire', 'wind')) == {702: 1., 703: 1.}

    def test_weights_custom_and_target(self):
        amounts = {c: 1000 for c in range(700, 709)}
        weights = particle_weights(amounts, {}, 2000, ('ice', 'dark'))
        assert weights == {704: 0.5, 708: 0.5}

    def test_reached(self):
        amounts = {c: 6000 for c in range(700, 709)}
        assert particles_reached(amounts, {}, 0, PARTICLE_OPTIONS)
        amounts[701] = 5999
        assert not particles_reached(amounts, {}, 0, PARTICLE_OPTIONS)
        assert particles_reached(amounts, {}, 0, ('fire',))
        # 元素星楔 raised the cap: 6000 is not full any more
        assert not particles_reached(amounts, {702: 7000}, 0, ('fire',))
        assert not particles_reached({}, {}, 0, ('fire',))

    def test_camp_choice(self):
        weights = {702: 1.}
        targets = particle_targets(100000, weights)
        assert targets
        for t in targets:
            assert 702 in dict(target_camp(t).particles)
        # The most valuable first
        values = [camp_value(target_camp(t), weights) for t in targets]
        assert values == sorted(values, reverse=True)
        # Nothing wanted, nothing planned
        assert particle_targets(100000, {702: 0.}) == []

    def test_protected(self):
        weights = {c: 1. for c in range(700, 709)}
        targets = particle_targets(100000, weights)
        point = targets[0].position
        kept = particle_targets(100000, weights, protected=[point])
        assert targets[0] not in kept
        assert all(math.dist(t.position, point) > 50. for t in kept)

    def test_legs_by_rate(self, tmp_path):
        weights = {705: 1., 708: 1.}
        record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
        targets = record.filter(particle_targets(100000, weights))
        from tasks.map.keywords import Teleport
        teleports = [t for t in Teleport.instances.values() if not t.is_gate and t.landing]
        plan = plan_route(targets, teleports, plane=100000, walk=False, roads=False)
        assert isinstance(plan, RoutePlan) and len(plan.legs) > 1
        sort_legs(plan, weights)
        from tasks.particle.plan import leg_seconds, leg_value
        rates = [leg_value(leg, weights) / leg_seconds(leg) for leg in plan.legs]
        assert rates == sorted(rates, reverse=True)

    def test_gain(self):
        gain = ParticleGain()
        assert gain.estimate({}) == {}
        gain.add(ParticleCamp.find(3230))
        gain.add(ParticleCamp.find(3230))
        estimate = gain.estimate({c: 100 for c in range(700, 709)})
        assert estimate[705] == 108 and estimate[708] == 104 and estimate[700] == 100
        assert gain.cleared == 2 and gain.total == 12
