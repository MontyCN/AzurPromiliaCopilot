"""Where to run next so that the Dulu ends in the pen, from how it flees.

Measured on 1370 steps of our rounds (12-13 to 12-21): whatever we do, the Dulu stands 8-9 m from the player afterwards.
It runs straight away from the player once he is nearer than about 7.5 m and stops at about 8.5 m. The pen takes it
within 2 m of its centre: of the steps whose predicted line passed within 1.5 m of the centre 95% delivered (36 of 38),
from 2 m on 28%, from 3.5 m on 1%.

So a step is chosen by what it does to the Dulu, not by where "behind the Dulu" is: every straight run of one step is
played through, its cost is the time it takes plus the time still needed from where both stand afterwards. A run round
the Dulu inside its 7.5 m pushes it along; the old 6.5 m circle near the pen did that on every step (20113, 12-21
18:53:30-54:04: twelve circles, the Dulu orbited the pen at 4-7 m until the clock ended).
"""
import math

import numpy as np

FLEE_AT = 7.5
FLEE_TO = 8.5
FLEE_SPEED = 5.5
PEN_RADIUS = 1.3
RUN_SPEED = 4.25
# Seconds a step costs besides running: coast, counter and two reads of the marker
STEP_SECONDS = 1.9
# Radius a detour round the Dulu keeps, its chords stay outside FLEE_AT
ROUND = 9.
LENGTHS = (2., 3., 4., 5., 6., 7.5, 9.)
TURNS = 48


def flight(here, ends, animal, pen):
    """
    Play straight runs through.

    Args:
        here: (x, z) of the player
        ends: (n, 2) where each run stops
        animal: (x, z) of the Dulu
        pen: (x, z) of the pen's centre

    Returns:
        tuple: (n, 2) positions of the Dulu afterwards, (n,) its nearest distance to the pen's centre on the way
    """
    ends = np.asarray(ends, float).reshape(-1, 2)
    start = np.asarray(here[:2], float)
    way = ends - start
    length = np.maximum(np.hypot(way[:, 0], way[:, 1]), 1e-6)
    unit = way / length[:, None]
    dulu = np.repeat(np.asarray(animal[:2], float)[None], len(ends), 0)
    pen = np.asarray(pen[:2], float)
    near = np.hypot(*(dulu - pen).T)
    fleeing = np.zeros(len(ends), bool)
    dt = .08
    for i in range(1, int((length.max() / RUN_SPEED + 1.8) / dt) + 1):
        at = start + unit * np.minimum(i * dt * RUN_SPEED, length)[:, None]
        away = dulu - at
        r = np.maximum(np.hypot(away[:, 0], away[:, 1]), 1e-6)
        fleeing = (r < FLEE_AT) | (fleeing & (r < FLEE_TO))
        dulu = dulu + away / r[:, None] * (FLEE_SPEED * dt * fleeing)[:, None]
        near = np.minimum(near, np.hypot(*(dulu - pen).T))
    return dulu, near


def seconds_left(here, dulu, pen):
    """
    Time a position still needs, without obstacles: the way round to behind the Dulu, then the push.

    Args:
        here: (n, 2) players
        dulu: (n, 2) Dulus
        pen: (x, z)
    """
    to_pen = np.asarray(pen[:2], float) - dulu
    gap = np.hypot(to_pen[:, 0], to_pen[:, 1])
    push = dulu - here
    off = np.abs(np.arctan2(push[:, 0] * to_pen[:, 1] - push[:, 1] * to_pen[:, 0], (push * to_pen).sum(1)))
    # What the push may be off and still pass within the pen
    free = np.arcsin(np.minimum(1., PEN_RADIUS / np.maximum(gap, PEN_RADIUS)))
    turn = np.maximum(0., off - free)
    distance = np.hypot(push[:, 0], push[:, 1])
    round_way = turn * ROUND + np.maximum(0., np.abs(distance - ROUND) - 1.5) * np.minimum(1., turn)
    push_way = np.maximum(0., gap + np.minimum(distance, 30.) - FLEE_TO)
    return ((round_way + push_way) / RUN_SPEED + STEP_SECONDS * (np.ceil(turn / .8) + np.ceil(gap / 6.)))


def plan_step(here, animal, pen, allowed=None, *, risk=(0., -.12, .12)):
    """
    The straight run that costs the least time.

    Args:
        here: (x, z) of the player
        animal: (x, z) of the Dulu
        pen: (x, z) of the pen's centre
        allowed: Function (player's end, Dulu before, Dulu after) -> bool, None if nothing stands in the way
        risk: Bearing errors of the Dulu in radians every run is played with, its cost is the mean

    Returns:
        tuple: (end (x, z), where the Dulu is expected (x, z), its expected nearest distance to the pen), or None
    """
    angles = np.arange(TURNS) * 2 * math.pi / TURNS
    straight = math.atan2(animal[0] - here[0], animal[1] - here[1])
    ends = np.array([(here[0] + d * math.sin(straight + a), here[1] + d * math.cos(straight + a))
                     for d in LENGTHS for a in angles])
    run = np.repeat(LENGTHS, TURNS)
    cost = np.zeros(len(ends))
    expected = nearest = None
    for error in risk:
        dx, dz = animal[0] - here[0], animal[1] - here[1]
        c, s = math.cos(error), math.sin(error)
        dulu, near = flight(here, ends, (here[0] + dx * c + dz * s, here[1] - dx * s + dz * c), pen)
        if expected is None:
            expected, nearest = dulu, near
        cost += (run / RUN_SPEED + STEP_SECONDS
                 + np.where(near <= PEN_RADIUS, 0., seconds_left(ends, dulu, pen))) / len(risk)
    for i in np.argsort(cost, kind='stable'):
        end, after = tuple(map(float, ends[i])), tuple(map(float, expected[i]))
        if allowed is None or allowed(end, animal, after):
            return end, after, float(nearest[i])
    return None
