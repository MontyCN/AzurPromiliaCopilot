"""
What to farm for 元素微粒: which particles, which camps, in which order.

A kibo of the field drops particles when it is defeated: the fight groups of the maps whose kibo drop them are the
ParticleCamps (tasks/particle/keywords, generated from the game's drop tables). A camp drops the particles of the
elements of its kibo, a few per kill (4-10 by its level step, light and dark half as often), and is back 600 s after
its fight (spawnerReborn 6|600). Every particle camp may roll a special kibo (world_enemy_group.groupType 0): the
census of the big map and the plate guard of the field fight keep those out (tasks/particle/farm.py).

The decision, from the amounts the game shows and the user's choice:
- Targets: each particle up to the user's target, or up to its cap when the target is 0 (6000, +1000 for every
  元素星楔 of the homestead: read from the game, never assumed).
- Weights: a particle counts by the share of its target still missing, so the lowest ones lead; particles at their
  target count nothing. `auto` weighs all nine, a custom choice only the chosen ones.
- Camps: the value of a camp is the particles of its clear times their weights; camps worth nothing are left out,
  so are camps next to a special kibo of the census.
- Elites (头目): a kill gives 30 particles at the lowest level step and 60 at the highest (light and dark half), about
  six camps; the 04:00 spawn and 5 respawns, 60 s after a kill. Every elite is a leg of its own and comes up again
  while it has kills left, the other legs fill the time in between.
- Order: the route planner groups the camps into legs from the landings; legs go by value per second (walk at 6 m/s,
  a teleport, a fight per camp), the best first, until the time budget runs out or the targets are reached.

    weights = particle_weights(amounts, caps, target=0, chosen=PARTICLE_OPTIONS)
    targets = particle_targets(plane, weights, protected=points)
"""
import math
from dataclasses import dataclass, field

from tasks.map.route.target import select_targets
from tasks.particle.keywords import ELEMENT_PARTICLE, ParticleCamp

# Config option -> 元素微粒 currency id, the order of the game (game.ELEMENT_CURRENCY_SINGLE)
PARTICLE_CURRENCY = {
    'earth': 700, 'water': 701, 'fire': 702, 'wind': 703, 'ice': 704,
    'thunder': 705, 'wood': 706, 'light': 707, 'dark': 708,
}
PARTICLE_OPTIONS = tuple(PARTICLE_CURRENCY)
CURRENCY_PARTICLE = {v: k for k, v in PARTICLE_CURRENCY.items()}
# Hold limit of a particle without 元素星楔 (currency.holdLimit)
PARTICLE_CAP = 6000
# Maps with particle camps, in the order they are farmed: 新芽山谷, 弗利斯城邦 (夏露露村 has none)
PARTICLE_PLANES = (100000, 101000)
# Enemy level step the yields are planned with: the first one, the least a clear gives (ENEMY_LEVEL_STEP)
YIELD_STEP = 0
# Seconds of a leg: running at about 6 m/s, a teleport, a fight per camp
RUN_SPEED = 6.
TELEPORT_SECONDS = 20.
FIGHT_SECONDS = 40.
ELITE_FIGHT_SECONDS = 60.
# A camp this close to a special kibo of the census is not farmed (census.PROTECTED_M plus the camp's spread)
PROTECTED_CAMP_M = 50.


def element_particles(elements):
    """
    Args:
        elements (iterable[int]): Element ids (element_type)

    Returns:
        tuple[int, ...]: Particle currency ids of the elements
    """
    return tuple(ELEMENT_PARTICLE[e] for e in elements if e in ELEMENT_PARTICLE)


def particle_targets_of(caps, target=0):
    """
    Args:
        caps (dict[int, int]): currency id -> hold limit the game shows, missing ones are PARTICLE_CAP
        target (int | dict[int, int]): The user's target, 0 for the cap; or an amount per currency id, 0 for one not
            wanted

    Returns:
        dict[int, int]: currency id -> amount to reach
    """
    out = {}
    for currency in CURRENCY_PARTICLE:
        cap = caps.get(currency) or PARTICLE_CAP
        if isinstance(target, dict):
            out[currency] = min(target.get(currency, 0), cap)
        else:
            out[currency] = min(target, cap) if target > 0 else cap
    return out


def particle_weights(amounts, caps, target=0, chosen=PARTICLE_OPTIONS):
    """
    Args:
        amounts (dict[int, int]): currency id -> amount held, {} if unknown (then every chosen particle counts fully)
        caps (dict[int, int]): currency id -> hold limit
        target (int): The user's target, 0 for the cap
        chosen (iterable[str]): Particle options to farm

    Returns:
        dict[int, float]: currency id -> share of its target still missing (0..1), only the chosen ones
    """
    goals = particle_targets_of(caps, target)
    out = {}
    for option in chosen:
        currency = PARTICLE_CURRENCY.get(option)
        if currency is None:
            continue
        goal = goals[currency]
        have = amounts.get(currency)
        if have is None:
            out[currency] = 1.
        elif goal > 0:
            out[currency] = max(goal - have, 0) / goal
    return out


def particles_reached(amounts, caps, target=0, chosen=PARTICLE_OPTIONS):
    """
    Returns:
        bool: If every chosen particle is known and at its target
    """
    goals = particle_targets_of(caps, target)
    for option in chosen:
        currency = PARTICLE_CURRENCY.get(option)
        if currency is None:
            continue
        have = amounts.get(currency)
        if have is None or have < goals[currency]:
            return False
    return True


def camp_value(camp, weights, step=YIELD_STEP):
    """
    Returns:
        float: Weighted particles a clear of the camp gives
    """
    return sum(value * weights.get(currency, 0.) for currency, value in camp.yield_of(step).items())


def camp_elements(camp):
    """
    Returns:
        tuple[int, ...]: Element ids of the kibo of a camp, () if unknown (CombatController's enemy elements)
    """
    from tasks.kibo.keywords import KiboSpecies
    if camp is None:
        return ()
    out = []
    for species in camp.species:
        kibo = KiboSpecies.instances.get(species)
        for element in kibo.element if kibo is not None else ():
            if element not in out:
                out.append(element)
    return tuple(out)


def target_camp(target):
    """
    Returns:
        ParticleCamp | None: The camp of a route target (enemy_fixed / enemy_random row), None if it drops none
    """
    return ParticleCamp.instances.get(target.ref)


def particle_targets(plane, weights, protected=(), step=YIELD_STEP):
    """
    Camps of a plane worth farming.

    Args:
        plane (int): MapPlane id
        weights (dict[int, float]): particle_weights()
        protected (iterable[tuple]): (x, z) of special kibo of the census on the plane
        step (int): Enemy level step

    Returns:
        list[RouteTarget]: Camps with a value, the most valuable first
    """
    protected = list(protected)
    found = []
    for target in select_targets(plane, categories=('enemy_fixed', 'enemy_random')):
        camp = target_camp(target)
        if camp is None or target.appear:
            # Not a particle camp, or one that only stands after a story step
            continue
        if any(math.dist(target.position, p) <= PROTECTED_CAMP_M for p in protected):
            continue
        value = camp_value(camp, weights, step)
        if value > 0:
            found.append((value, target))
    found.sort(key=lambda v: -v[0])
    return [t for _, t in found]


def elite_targets(plane, elites, weights, protected=(), step=YIELD_STEP):
    """
    Elites of a plane worth farming.

    Args:
        plane (int): MapPlane id
        elites (list[WorldBoss]): With kills left today, on any plane
        weights, protected, step: As particle_targets()

    Returns:
        list[RouteTarget]: The most valuable first, `ref` is the enemy group as of the camps
    """
    elites = [e.id for e in elites if e.plane_id == plane]
    if not elites:
        return []
    found = [t for t in select_targets(plane, bosses=elites)
             if target_camp(t) is not None and camp_value(target_camp(t), weights, step) > 0
             and all(math.dist(t.position, p) > PROTECTED_CAMP_M for p in protected)]
    return sorted(found, key=lambda t: -camp_value(target_camp(t), weights, step))


def is_elite(target):
    """
    Returns:
        bool: If a target is an elite, not a camp
    """
    return target.kind == 'boss'


def leg_seconds(leg):
    """Seconds a leg takes: the walk, its teleport, a fight per camp"""
    fights = sum(ELITE_FIGHT_SECONDS if is_elite(t) else FIGHT_SECONDS for t in leg.targets)
    return leg.length / RUN_SPEED + TELEPORT_SECONDS + fights


def leg_value(leg, weights, step=YIELD_STEP):
    """Weighted particles of the camps of a leg"""
    return sum(camp_value(target_camp(t), weights, step) for t in leg.targets if target_camp(t) is not None)


def sort_legs(plan, weights, step=YIELD_STEP):
    """
    Order the legs of a RoutePlan by weighted particles per second, the best first (in place).

    Returns:
        RoutePlan:
    """
    plan.legs.sort(key=lambda leg: leg_value(leg, weights, step) / leg_seconds(leg), reverse=True)
    return plan


@dataclass
class ParticleGain:
    """Particles a run expects from the camps it cleared (data yields), until the game is read again"""
    cleared: int = 0
    particles: dict = field(default_factory=dict)

    def add(self, camp, step=YIELD_STEP):
        self.cleared += 1
        for currency, value in camp.yield_of(step).items():
            self.particles[currency] = self.particles.get(currency, 0.) + value

    def estimate(self, amounts):
        """
        Returns:
            dict[int, int]: amounts plus the expected gains, {} if the amounts are unknown
        """
        if not amounts:
            return {}
        return {c: int(amounts.get(c, 0) + self.particles.get(c, 0.)) for c in CURRENCY_PARTICLE}

    @property
    def total(self):
        return int(sum(self.particles.values()))
