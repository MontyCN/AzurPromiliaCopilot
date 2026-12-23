"""Side branch only: how many of 20 modelled rounds are won. Always fails, the CI prints the figures of failures."""
import copy

import pytest

from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.dulu_plan import Driver
from tasks.map.route.walk import load_walk
from tests.explore.dulu_game import Errors, Game


def test_nothing():
    pass


@pytest.mark.parametrize('look', ['now'])
@pytest.mark.parametrize('block', [(20, 45), (45, 70)])
@pytest.mark.parametrize('pl', [20111, 20004])
def test_dulu_herd_rate(monkeypatch, pl, look, block):
    errors = Errors(**(dict(period=.3, again=.65, slow=.04) if look == 'fast' else {}))
    spec, drive, out = minigame_spec(pl), None, []
    mesh = load_walk(spec.plane).mesh
    for seed in range(*block):
        game = Game(spec, seed, monkeypatch, errors, mesh, driver=drive and Driver(copy.copy(drive)))
        if drive is None:
            drive = copy.copy(game.driver.drive)
            ground = copy.copy(drive.ground)
        game.driver.drive.ground = game.driver.ground = copy.copy(ground)
        won = game.play()
        out.append(f'{game.total - len(game.birds)}{"" if won else "x"}@{game.now:.0f}')
    pytest.fail(f'RATE {pl} {look} won {sum("x" not in o for o in out)}/{len(out)} ' + ' '.join(out), pytrace=False)
