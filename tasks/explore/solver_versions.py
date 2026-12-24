"""
Versions of the challenge solvers, and what else can turn a lost challenge into a won one.

A spot whose solver failed SOLVER_TRIES times waits (tasks/map/route/record.py RouteRecord) until the version of its
kind changes: the same solver on the same spot fails a fourth time too. Raise the number of a kind with every change
that can win a spot it lost before; shared code (approach, start row, squad) raises every kind it serves.
"""

# Challenge type -> version, 1 for the types not listed
# 12-22: the start row is found from wherever the game offers it (14, 16, 23, 24, 26), one herder for all Dulu (26)
# 12-24: a seed left behind is flown to again, any seed can be taken first (2). The flight as measured (2)
SOLVER_VERSION = {2: 3, 14: 2, 16: 2, 23: 2, 24: 2, 26: 2}
# Types with a fight: a higher 星识等级 is worth another try
FIGHT_TYPES = (3, 12, 13, 23, 28, 29)


def solver_version(ptype):
    """
    Args:
        ptype (int): Challenge type, the spawner of a minigame target

    Returns:
        int:
    """
    return SOLVER_VERSION.get(int(ptype), 1)
