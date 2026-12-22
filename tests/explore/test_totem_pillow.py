"""The PL20100 preview is separate from build, start, teardown and payment confirmations."""
import math
import random
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from module.ocr.ocr import BoxedResult
from tasks.explore.minigames import runner, totem_pillow as pillow
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.totem_phase import RIGHT_LEAD
from tasks.explore.minigames.totem_pillow import PillowTrack


@pytest.fixture
def pillow_ui(monkeypatch):
    spec = minigame_spec(20100)
    ui = Mock()
    ui._has_nav_context.return_value = ui.is_in_main.return_value = ui.is_hp_bar.return_value = True
    for fn in (ui._mg_is_challenge_hud, ui.appear, ui.is_mounted, ui.is_flying, ui.is_field_combat, ui.is_combo,
               ui.is_auto_fighting, ui.is_field_locked_on, ui.nav_gate_at):
        fn.return_value = False
    ui.joystick.is_down = False
    ui.hp_ratio.return_value = 1.
    ui.field_special_kibo.return_value = None
    ui.field_kibo_plates.return_value = []
    ui.fix = SimpleNamespace(plane=spec.plane, position=(-98.51, 622.22), camera=133.9, rotation=145.,
                             similarity=.98, inlier=.55, local=True)
    ui.minimap.update.return_value = ui.fix
    ui.row = BoxedResult((789, 351, 862, 377), '堆叠抱枕', .997)
    ui.now = 0.
    ui.second = lambda: None
    ui.frames = 2
    ui.delta = 64

    def frames(skip_first, **kw):
        assert not skip_first
        for i in range(ui.frames):
            ui.index = i
            ui.now += .5
            ui.device.image = np.zeros((720, 1280, 3), np.uint8)
            ui.device.image[120:240, 260:360] = ui.index * ui.delta
            if ui.index == 1:
                ui.second()
            ui.device.click.assert_not_called()
            yield None

    ui.loop.side_effect = frames
    monkeypatch.setattr(pillow, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(runner.OCR_MG_INTERACT, 'detect_and_ocr', Mock(return_value=[ui.row]))
    return ui, spec


@pytest.mark.parametrize('bad', [
    None, 'title', 'gold', 'silver', 'start', 'other_board', 'jp', 'popup', 'paused', 'same', 'one', 'compressed',
    'reward', 'unstable', 'duplicate', 'misplaced', 'partial', 'complete', 'missing_start', 'still_active',
])
def test_pillow_preview_requires_its_own_title_conditions_and_start(pillow_ui, monkeypatch, bad):
    from tasks.explore.minigames import totem
    from tasks.map.world.world import DONE, FAILED

    ui, spec = pillow_ui
    ui.is_in_main.return_value = False
    ui.frames = 1 if bad == 'one' else 2
    if bad == 'same':
        ui.delta = 0
    if bad == 'compressed':
        ui.delta = 16
    shown = {pillow.MG_PILLOW_TITLE, pillow.MG_PILLOW_GOLD, pillow.MG_DRAWER_GOLD, pillow.MG_DRAWER_SILVER,
             pillow.MG_DRAWER_START}
    shown.discard({'title': pillow.MG_PILLOW_TITLE, 'gold': pillow.MG_PILLOW_GOLD,
                   'silver': pillow.MG_DRAWER_SILVER, 'start': pillow.MG_DRAWER_START}.get(bad))
    for reason, overlay in (('popup', pillow.POPUP_CONFIRM), ('paused', pillow.MG_TOTEM_PAUSED),
                            ('reward', pillow.GET_REWARD)):
        if bad == reason:
            shown.add(overlay)
    ui.appear.side_effect = lambda button: button in shown
    checks = {'complete': (308, 340, 372), 'partial': (372,), 'duplicate': (308, 308), 'misplaced': (320,)}

    def checked(*args, **kw):
        labels = (308,) if ui.index == 1 and bad == 'unstable' else checks.get(bad, ())
        return [SimpleNamespace(area=(835, y, 851, y+16)) for y in labels]

    ui.match_multi.side_effect = checked
    if bad in ('other_board', 'jp'):
        if bad == 'jp':
            monkeypatch.setattr(pillow, 'game_lang', lambda: 'jp')
        assert pillow.inspect_pillow(ui, minigame_spec(10220) if bad == 'other_board' else spec) is None
        ui.loop.assert_not_called()
        return
    ui._t16_start.return_value = True
    ui.appear_then_click.return_value = bad != 'missing_start'
    ui._mg_exit_unresolved = False
    ui.device.key_back.side_effect = lambda: setattr(ui.is_in_main, 'return_value', True)

    def play(*args):
        ui.is_in_main.return_value = bad != 'still_active'
        return FAILED

    solver = Mock(side_effect=play)
    monkeypatch.setattr(totem, 'play_totem', solver)
    assert runner.WorldMinigames.solve_t16_zuzanka_stack(ui, spec) == (DONE if bad == 'complete' else FAILED)
    assert solver.call_count == int(bad in (None, 'still_active'))
    assert ui.appear_then_click.call_count == int(bad in (None, 'missing_start', 'still_active'))
    if bad in ('partial', 'complete'):
        ui.device.key_back.assert_called_once()
    if bad == 'still_active':
        assert ui._mg_exit_unresolved
    ui.device.click.assert_not_called()


def flight(seconds, phase=1., level=108.):
    angle = phase - 1.6 * seconds
    return 640 + 166 * math.cos(angle), level - 53 * math.sin(2 * angle)


def pillow_frame(point, colour=(150, 40, 55)):
    """The scene, the carried pillow with its two eyes and the one on the stump."""
    image = np.full((720, 1280, 3), (90, 140, 190), np.uint8)
    for x, y in (point, (640, 455)):
        x, y = round(x), round(y)
        cv2.ellipse(image, (x, y), (66, 46), 0, 0, 360, (225, 220, 210), -1)
        for dx in (-19, 19):
            cv2.ellipse(image, (x + dx, y), (9, 8), 0, 0, 360, colour, -1)
    return image


@pytest.mark.parametrize('colour, tolerance', [((150, 40, 55), 1.5), ((70, 110, 60), 16.)])
def test_the_carried_pillow_is_found_by_its_eyes_or_its_motion(colour, tolerance):
    track = PillowTrack()
    found = []
    for i in range(12):
        point = flight(i * .45)
        seen = track.find(pillow_frame(point, colour))
        if seen is not None:
            found.append(math.dist(seen, point))
    assert len(found) >= 7 and max(found) <= tolerance


@pytest.mark.parametrize('step', [.12, .6, .9])
def test_the_release_is_planned_from_heads_far_apart(step):
    # 12-22 18:28: .6 s between two screenshots, their age spread by .1 s
    late = random.Random(3)
    track, planned = PillowTrack(), []
    for i in range(80):
        now = i * step
        delay = track.observe(flight(now - late.uniform(0, .15), level=130.), now, step)
        if delay is not None:
            planned.append(now + delay + RIGHT_LEAD)
    assert len(planned) >= 5
    for crossing in planned:
        x, _ = flight(crossing)
        assert abs(x - 640) < 40 and flight(crossing - .4)[0] > 640
    track.reset()
    assert track.observe(flight(0.), 0., step) is None


def test_the_flight_of_a_stone_totem_is_no_pillow():
    assert PillowTrack.for_board(minigame_spec(10223)) is None


@pytest.mark.parametrize('visible', [True, False])
def test_every_pillow_is_thrown_even_if_none_is_ever_seen(monkeypatch, visible):
    """12-22 18:28: no pillow was found, nothing was thrown and the round was stopped by the watchdog."""
    from tasks.explore.minigames import totem

    ui, clock, thrown = Mock(), SimpleNamespace(now=0.), []
    ui.appear.return_value = ui.is_in_main.return_value = ui.handle_guide_card.return_value = False

    def frames(timeout, **kw):
        while clock.now < timeout:
            clock.now += .5
            ui.device.image = pillow_frame(flight(clock.now)) if visible else np.zeros((720, 1280, 3), np.uint8)
            yield

    ui.loop.side_effect = frames
    ui.device.touch_send.side_effect = lambda **kw: thrown.append(clock.now)
    for module in (pillow, totem):
        monkeypatch.setattr(module, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(totem, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(totem, 'running', lambda _: True)
    monkeypatch.setattr(totem, 'stack_count', lambda *a: len(thrown))
    monkeypatch.setattr(totem.OCR_STACK_STACKED, 'ocr_single_line', lambda *a: f'{len(thrown):05d}')
    monkeypatch.setattr(totem, '_finish_stack', lambda *a: 'finished')
    assert totem.play_totem(ui, minigame_spec(20100)) == 'finished'
    assert len(thrown) == 14
