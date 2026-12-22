"""The start row of a challenge is pressed from wherever the game offers it, and only that row."""
import math
from types import SimpleNamespace

import numpy as np
import pytest

from module.ocr.ocr import BoxedResult
from tasks.explore.minigames import prompt, runner
from tasks.explore.minigames.data import minigame_spec

BASE = (0., 0., 100.)


def row(text, x=789, y=351, score=.97):
    return BoxedResult((x, y, x + 18 * len(text), y + 26), text, score)


class World:
    """A flat field: the row shows where `offered` says so."""

    def __init__(self, here=(0., 2.), offered=lambda p: True, rows=None):
        self.plane = 100000
        self.minimap = SimpleNamespace(position=here, plane=self.plane, update=self.fix)
        self.local = True
        self.gate = None
        self.device = SimpleNamespace(image=np.zeros((720, 1280, 3), np.uint8), click=self.click)
        self.offered = offered
        self.rows = rows or [row('开启')]
        self.clicks = []
        self.moves = []
        self.fights = 0
        self.attackers = 0
        self.special = None
        self.popup = self.away = False

    def fix(self, image, rotation):
        return SimpleNamespace(position=self.minimap.position, plane=self.minimap.plane, local=self.local)

    def nav_gate_at(self, plane, point):
        return None

    def nav_flight_clear_of_gates(self, plane, a, b):
        return self.gate is None or (a[1] > self.gate) == (b[1] > self.gate)

    def click(self, button):
        self.clicks.append(button)

    def loop(self, skip_first=True, timeout=None):
        yield from range(4)

    def is_in_main(self):
        return not self.away

    def appear(self, button):
        return self.popup

    def field_special_kibo(self):
        return self.special

    def is_field_combat(self):
        return self.attackers > 0

    def _never(self):
        return False

    is_flying = is_mounted = is_auto_fighting = is_combo = _has_nav_context = _never

    def field_fight(self, provoke, shiny_action, timeout):
        assert provoke is False and shiny_action == 'abort'
        self.fights += 1
        self.attackers -= 1
        return 'win'

    def _mg_move_to(self, plane, pos, **kw):
        self.moves.append(pos[:2])
        self.minimap.position = pos[:2]
        return True

    def _mg_face_nearby(self, pos):
        pass


@pytest.fixture
def world(monkeypatch):
    ui = World()
    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr',
                        lambda image: ui.rows if ui.offered(ui.minimap.position) else [])
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda image: [])
    return ui


SPEC = minigame_spec(10202)


def test_10202_a_kibo_name_and_a_distance_beside_the_row_do_not_matter(world):
    world.rows = [row('火岩灵', y=250), row('开启'), row('703m', x=940, y=480)]
    assert prompt.open_prompt(world, SPEC, BASE, ('开启',))
    assert world.clicks and not world.moves


@pytest.mark.parametrize('rows', [
    [row('推倒抱枕')], [row('开启宝箱')], [row('开启', score=.5)], [row('开启', x=640)],
    [row('开启'), row('开启', y=390)],
])
def test_only_the_exact_row_in_the_action_slot(world, rows):
    world.rows = rows
    assert not prompt.open_prompt(world, SPEC, BASE, ('开启',))
    assert not world.clicks


@pytest.mark.parametrize('stop', ['special', 'popup', 'away', 'refuse'])
def test_what_ends_the_search_at_once(world, stop):
    if stop == 'special':
        world.special = ('异色', 1., 1., 0.)
    elif stop == 'refuse':
        world.rows = [row('拆除')]
    else:
        setattr(world, stop, True)
    assert not prompt.open_prompt(world, SPEC, BASE, ('开启',), refuse=('拆除',))
    assert not world.clicks and not world.moves


def test_20268_what_attacks_at_the_board_is_left_not_fought(world):
    world.attackers = 1
    world.offered = lambda p: False
    assert not prompt.open_prompt(world, SPEC, BASE, ('开启',))
    assert not world.fights and not world.clicks and not world.moves


def test_12039_goes_round_the_stones_in_front_of_guagua(world):
    spec = minigame_spec(12039)
    npc = spec.object_world_pos(spec.objects_by_tag('npc')[0])
    stones = [spec.object_world_pos(o) for o in spec.objects_by_spawner(6040750, 6021850, 6040801, 6040810, 6040808)]
    here = (423.22, 211.51)
    world.minimap.position = here
    world.offered = lambda p: math.dist(p, npc[:2]) < 1.6 and p[1] < npc[1]
    world.rows = [row('对话')]
    assert prompt.open_prompt(world, spec, npc, ('对话',), obstacles=stones)
    legs = zip([here, *world.moves], world.moves)
    for a, b in legs:
        for i in range(1, 11):
            p = (a[0] + (b[0] - a[0]) * i / 10, a[1] + (b[1] - a[1]) * i / 10)
            if math.dist(p, here) >= .5:
                assert min(math.dist(p, s[:2]) for s in stones) >= prompt.OBSTACLE_GAP - .15


@pytest.mark.parametrize('bad', ['global', 'other_plane', 'far'])
def test_a_row_counts_only_with_a_confirmed_position_at_the_object(world, bad):
    if bad == 'global':
        world.local = False
    elif bad == 'other_plane':
        world.minimap.plane = 101000
    else:
        world.minimap.position = (0., 13.)
    assert not prompt.open_prompt(world, SPEC, BASE, ('开启',))
    assert not world.clicks


def test_12040_the_way_round_never_crosses_a_fence(world):
    world.gate = 0.
    world.offered = lambda p: p[1] < -.5
    assert not prompt.open_prompt(world, SPEC, BASE, ('开启',))
    assert world.moves and all(z > 0. for _, z in world.moves)
    assert not world.clicks


def test_a_search_without_any_offer_ends(world):
    world.offered = lambda p: False
    assert not prompt.open_prompt(world, SPEC, BASE, ('开启',))
    assert len(world.moves) < 60


@pytest.mark.parametrize('pl', [20100, 10220, 10222])
def test_t16_presses_the_build_row_and_never_a_teardown(world, pl):
    spec = minigame_spec(pl)
    base = spec.object_world_pos(spec.objects_by_tag('base')[0])
    world.minimap.plane = spec.plane
    world.minimap.position = (base[0] - 1.2, base[1] + .5)
    world.rows = [row('堆叠抱枕' if pl == 20100 else '搭建祖赞卡之梯')]
    assert runner.WorldMinigames._t16_start(world, spec, base)
    assert len(world.clicks) == 1
    world.clicks.clear()
    world.rows = [row('推倒抱枕' if pl == 20100 else '拆除')]
    assert not runner.WorldMinigames._t16_start(world, spec, base)
    assert not world.clicks
