"""
The camera drag: how far one turns the view is learnt, the closed loops on a view that turns like the game does.
"""
import json
import math
import random
import statistics
from types import SimpleNamespace

import pytest

from module.config import config_file
from module.main import Scheduler
from tasks.combat import marker_walk
from tasks.kibo import special_catch
from tasks.kibo.marker import SpecialMarker
from tasks.map.control import camera_drag
from tasks.map.control.camera_drag import TURN_PER_PX, CameraDrag
from tasks.map.control.joystick import CAMERA_DRAG_MAX, Joystick
from tasks.map.resource.resource import angle_diff
from tests.map.camera_view import View, Walker, known

# Pixels dragged and degrees the view turned, two alike cones before and after each. 20002, 20004, 20111, 20112, 20113
# on 12-22, a cloud stream
DRAGS = [
    (-208, -71.8), (-216, -79.3), (-204, -72.1), (116, 42.2), (172, 58.9), (-36, -11.9), (-112, -46.5), (176,
    65.5), (256, 86.1), (-404, -127.2), (104, 32.3), (-44, -15.5), (212, 74.4), (-488, 18.2), (208, 69.5), (-224,
    -76.3), (-224, -88.5), (-112, -36.8), (-196, -70.7), (-216, -65.3), (192, 70.9), (-144, -58.6), (-172, -60.1),
    (-184, -70.0), (-112, -38.8), (172, 61.9), (228, 78.0), (196, 70.0), (180, 62.5), (268, 99.5), (208, 75.5),
    (204, 70.3), (212, 69.7), (-144, -26.3), (-180, -61.4), (-128, -44.7), (-204, -74.9), (-152, -36.9), (-116,
    -40.3),
]


def measure(drag, px, turned, before=100., now=1000.):
    """One clean turn"""
    drag.cone(before, now)
    drag.dragged(px, now + .5)
    drag.cone(before + turned / 2, now + 1.)
    done = [drag.cone((before + turned) % 360, now + after) for after in (2., 2.3)]
    return next((turned for turned in done if turned is not None), None)


def test_measured_drags_give_the_default():
    drag = CameraDrag()
    assert drag.per_px == pytest.approx(TURN_PER_PX)
    seen = []
    for i, (px, turned) in enumerate(DRAGS):
        measure(drag, px, turned, now=1000. + 20 * i)
        seen.append(drag.per_px)
    assert len(drag.turns) == drag.KEEP
    # At every moment within a tenth of the value of all of them
    assert all(abs(value / TURN_PER_PX - 1) < .1 for value in seen), seen
    # The two that turned otherwise (a target locked on, a wall) and the short ones say nothing
    used = [turned / px for px, turned in DRAGS if 100 <= abs(px) <= 360 and .15 <= turned / px <= .625]
    assert statistics.median(used) == pytest.approx(TURN_PER_PX, rel=.03)


@pytest.mark.parametrize('speed', [.18, .25, .5, .6])
def test_another_camera_speed_is_learnt(speed):
    drag = CameraDrag()
    for i in range(3):
        measure(drag, 200, 200 * speed, now=1000. + 20 * i)
    assert drag.per_px == pytest.approx(speed, rel=.02)
    # One turn past a misread cone changes nothing
    measure(drag, 200, 200 * .6 if speed < .4 else 40., now=2000.)
    assert drag.per_px == pytest.approx(speed, rel=.02)


def test_no_lesson_from_a_view_moved_by_something_else():
    drag = CameraDrag()
    # She walked in between
    drag.cone(100., 1000.)
    drag.dragged(200, 1000.5)
    drag.moved()
    assert drag.cone(150., 1002.) is None and drag.cone(150., 1002.3) is None
    # No cone, or an old one, before the drag
    drag.dragged(200, 1010.)
    assert drag.cone(150., 1012.) is None and drag.cone(150., 1012.3) is None
    drag.dragged(200, 1020.)
    assert drag.cone(150., 1022.) is None and drag.cone(150., 1022.3) is None
    # Held by a target locked on, a view that never stands, a long drag
    assert measure(drag, 200, 0., now=1030.) == 0
    assert measure(drag, 400, 140., now=1040.) == 140
    drag.cone(100., 1050.)
    drag.dragged(200, 1050.5)
    for k in range(5):
        assert drag.cone(100. + 20 * k, 1052. + k * .3) is None
    assert drag.turns == []


def test_two_drags_at_once_count_as_one_and_the_half_circle_is_no_other_way_round():
    drag = CameraDrag()
    drag.cone(10., 1000.)
    drag.dragged(100, 1000.5)
    drag.dragged(100, 1001.)
    drag.cone(80., 1002.5)
    assert drag.cone(80., 1002.8) == 70 and drag.turns == [(200, 70.)]
    assert measure(drag, 540, 189., now=1010.) == pytest.approx(189.)
    assert measure(drag, -540, -189., now=1020.) == pytest.approx(-189.)


def test_kept_with_the_config_and_told_once(tmp_path, monkeypatch):
    monkeypatch.setattr(config_file.env, 'PROJECT_ROOT', tmp_path)
    told = []
    monkeypatch.setattr(camera_drag.logger, 'info', lambda text: told.append(text) if 'per degree' in text else None)
    config = SimpleNamespace(config_name='someone')
    drag = CameraDrag(config, 'cloud')
    for i in range(9):
        measure(drag, 200, 100., now=1000. + 20 * i)
    # Written at the end of the task, not for every turn
    path = tmp_path / 'config' / 'someone.camera_drag.json'
    assert not path.exists()
    drag.save()
    assert told == ['Camera drag: 2.00 px per degree here, not 2.86']
    data = json.loads(path.read_text())
    assert data['cloud'] == [[200, 100.]] * 9
    again = CameraDrag(config, 'cloud')
    assert again.per_px == .5
    # The other way of control has its own turns, they do not wipe each other
    touch = CameraDrag(config, 'touch')
    assert touch.per_px == pytest.approx(TURN_PER_PX)
    measure(touch, 200, 60.)
    touch.save()
    assert set(json.loads(path.read_text())) == {
        'version', 'cloud', 'touch'}
    assert CameraDrag('__template__').file is None and CameraDrag().file is None


@pytest.mark.parametrize('per_task', [1, 2, 3])
def test_a_few_turns_per_task_add_up(tmp_path, monkeypatch, per_task):
    monkeypatch.setattr(config_file.env, 'PROJECT_ROOT', tmp_path)
    config = SimpleNamespace(config_name='someone')
    for seed in range(20):
        noise = random.Random(seed)
        old = CameraDrag(config, 'touch')
        old.turns, old.unsaved = [(200, noise.gauss(70., 4.)) for _ in range(9)], True
        old.save()
        # The camera speed was changed: a new object, as a task or a start of the program makes one
        for task in range(6):
            drag = CameraDrag(config, 'touch')
            for i in range(per_task):
                measure(drag, 200, 100. + noise.gauss(0, 3.), now=1000. + 20 * i)
            drag.save()
        assert CameraDrag(config, 'touch').per_px == pytest.approx(.5, rel=.1), seed


def test_a_file_of_the_first_format_is_not_read(tmp_path, monkeypatch):
    monkeypatch.setattr(config_file.env, 'PROJECT_ROOT', tmp_path)
    path = tmp_path / 'config' / 'someone.camera_drag.json'
    path.parent.mkdir()
    path.write_text(json.dumps({'version': 1, 'touch': [.5] * 9}))
    drag = CameraDrag('someone', 'touch')
    assert drag.turns == [] and drag.per_px == pytest.approx(TURN_PER_PX)
    measure(drag, 200, 70.)
    drag.save()
    assert json.loads(path.read_text()) == {'version': 2, 'touch': [[200, 70.]]}


def test_one_drag_for_every_joystick_of_a_config(tmp_path, monkeypatch):
    monkeypatch.setattr(config_file.env, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(CameraDrag, '_shared', {})
    device = SimpleNamespace(config=SimpleNamespace(config_name='someone'), is_cloud_web=False)
    drag = Joystick(device).camera_drag
    assert Joystick(device).camera_drag is drag
    device.is_cloud_web = True
    assert Joystick(device).camera_drag is not drag
    device.config = SimpleNamespace(config_name='__template__')
    assert Joystick(device).camera_drag is not Joystick(device).camera_drag
    # The end of a task keeps the turns of all
    measure(drag, 200, 70.)
    Scheduler._camera_turns_save(None)
    assert json.loads((tmp_path / 'config' / 'someone.camera_drag.json').read_text())['touch'] == [[200, 70.]]
    assert not drag.unsaved


def test_turns_that_are_not_clean_are_dropped():
    # The rest of an earlier turn: a cone while it runs is no start for the next drag
    drag = CameraDrag()
    drag.dragged(200, 1000.)
    drag.moved()
    drag.cone(50., 1000.8)
    drag.dragged(100, 1000.9)
    assert drag.cone(105., 1002.3) is None and drag.cone(105., 1002.6) is None
    # Two drags far apart with no cone between them
    drag.cone(105., 1010.)
    drag.dragged(150, 1010.5)
    drag.dragged(150, 1110.)
    assert drag.cone(210., 1112.) is None and drag.cone(210., 1112.3) is None
    # A step without the joystick, or a hit, between the two cones
    drag.cone(210., 1120., (10., 10.))
    drag.dragged(200, 1120.5)
    assert drag.cone(290., 1122., (10.6, 10.)) is None and drag.cone(290., 1122.3, (10.6, 10.)) is None
    assert drag.turns == []
    # The place read a little otherwise is no step
    drag.cone(290., 1130., (10., 10.))
    drag.dragged(200, 1130.5)
    drag.cone(0., 1132., (10.2, 10.))
    assert drag.cone(0., 1132.3, (10.1, 10.1)) == 70 and len(drag.turns) == 1


def test_a_long_turn_takes_several_drags(monkeypatch):
    view = View(monkeypatch)
    view.joystick.camera_turn(180)
    assert len(view.drags) == 2 and all(abs(px) <= CAMERA_DRAG_MAX for px in view.drags)
    view.now += 3
    assert view.view() == pytest.approx(180, abs=25)
    assert view.joystick.camera == 180


def runs(monkeypatch, threshold, trials=5, per_px=.35, learnt=True, count=40, **kwargs):
    """
    Returns:
        list[tuple]: (there, drags beyond the ones the length needs, seconds, degrees off at rest) of some camera_set
    """
    out = []
    for seed in range(count):
        view = View(monkeypatch, seed=seed, per_px=per_px, **kwargs)
        walker = Walker(view)
        if learnt:
            view.joystick.camera_drag = known(per_px)
        target = view.random.uniform(20, 175) * view.random.choice((1, -1)) % 360
        start = view.now
        there = walker.camera_set(target, threshold=threshold, trials=trials)
        seconds = view.now - start
        need = math.ceil(abs(angle_diff(target, 0.)) / per_px / CAMERA_DRAG_MAX)
        view.now += 3
        out.append((there, len(view.drags) - need, seconds, abs(angle_diff(target, view.view()))))
    return out


@pytest.mark.parametrize('look', [.15, .3, .6])
@pytest.mark.parametrize('learnt,per_px', [(.35, .5), (.5, .35)])
def test_a_wrong_learnt_speed_is_learnt_again(monkeypatch, look, learnt, per_px):
    # The player changed the camera speed or the emulator, and she walks on after every turn
    for seed in range(20):
        view = View(monkeypatch, seed=seed, per_px=per_px, look=look)
        walker = Walker(view)
        view.joystick.camera_drag = known(learnt)
        for _ in range(10):
            target = (view.view() + view.random.uniform(20, 175) * view.random.choice((1, -1))) % 360
            if walker.camera_set(target):
                # There is a view at rest, not one on its way through
                now, view.now = view.view(), view.now + 3
                assert abs(angle_diff(view.view(), now)) < 6
                assert abs(angle_diff(view.view(), target)) <= 15 + 3 * view.noise
            view.joystick.steer(0., run=True)
            view.now += 2
            view.bearing += view.random.uniform(-30, 30)
            view.joystick.release()
        assert view.joystick.camera_drag.per_px == pytest.approx(per_px, rel=.1), seed


def test_camera_set_waits_for_a_turn_of_the_caller(monkeypatch):
    for seed in range(20):
        view = View(monkeypatch, seed=seed)
        walker = Walker(view)
        view.joystick.camera_turn(90)
        # 45 degrees are on the way of that turn
        assert walker.camera_set(45.)
        view.now += 3
        assert abs(angle_diff(view.view(), 45.)) <= 15 + 3 * view.noise


@pytest.mark.parametrize('look', [.15, .3, .6])
def test_camera_set_needs_one_turn(monkeypatch, look):
    done = runs(monkeypatch, 15, look=look)
    assert all(there and off <= 15 for there, _, _, off in done)
    assert statistics.mean(more for _, more, _, _ in done) < .1
    # Before 12-23, .7 of the difference at 4 px per degree and a look at once: 2.0 s for .15 and .3 s a look, 3.0 s for
    # .6 s, 3 to 5 drags, and the view 70 and 13 degrees off at rest
    assert statistics.mean(seconds for _, _, seconds, _ in done) < {.15: 2.1, .3: 2.4, .6: 3.1}[look]


def test_camera_set_to_a_narrow_threshold(monkeypatch):
    done = runs(monkeypatch, 4)
    assert all(there and off <= 9 for there, _, _, off in done)
    assert max(more for _, more, _, _ in done) <= 4
    assert statistics.mean(more for _, more, _, _ in done) < .7


@pytest.mark.parametrize('per_px', [.2, .5])
def test_camera_set_with_another_camera_speed(monkeypatch, per_px):
    # The first turns of a config: unknown speed, still there, and measured on the way
    first = runs(monkeypatch, 15, per_px=per_px, learnt=False)
    assert sum(there for there, _, _, _ in first) >= 38
    view = View(monkeypatch, per_px=per_px)
    walker = Walker(view)
    for k in range(8):
        walker.camera_set(k * 80 % 360)
    assert view.joystick.camera_drag.per_px == pytest.approx(per_px, rel=.12)
    assert statistics.mean(more for _, more, _, _ in runs(monkeypatch, 15, per_px=per_px)) < .1


def test_camera_set_of_a_view_that_does_not_turn(monkeypatch):
    view = View(monkeypatch, held=True, bearing=20.)
    walker = Walker(view)
    walker.map_camera = 300.
    assert not walker.camera_set(120.)
    # The walk after it goes by the view as it stands
    assert abs(angle_diff(walker.map_camera, 20.)) < 8
    # A target locked on held the view through five drags of 53 degrees (JP phone 12-20 19:24)
    assert len(view.drags) == 2
    assert view.joystick.camera_drag.turns == []


def test_camera_set_without_trials_does_not_wait(monkeypatch):
    view = View(monkeypatch)
    assert not Walker(view).camera_set(60., trials=0)
    assert view.looks == 1 and len(view.drags) == 1


def test_a_landing_and_a_walk_teach_nothing(monkeypatch):
    view = View(monkeypatch)
    walker = Walker(view)
    walker.nav_fly_land_time = view.now
    walker.camera_set(70.)
    view.now += 5
    walker.map_screenshot()
    walker.update(None)
    view.joystick.camera_turn(60)
    view.joystick.steer(0., run=True)
    view.joystick.release()
    for _ in range(8):
        walker.map_screenshot()
        walker.update(None)
    # The drag while the stick is held, no steer after it
    view.now += 5
    view.joystick.steer(0., run=True)
    walker.map_screenshot()
    walker.update(None)
    view.joystick.camera_turn(60)
    for _ in range(8):
        walker.map_screenshot()
        walker.update(None)
    assert view.joystick.camera_drag.turns == []


@pytest.mark.parametrize('bearing', [-160., -70., 30., 110.])
def test_marker_walk_turns_once_to_a_near_marker(monkeypatch, bearing):
    turns = []
    for seed in range(20):
        view = View(monkeypatch, seed=seed)
        view.joystick.camera_drag = known()

        def held(bearing, seconds, run=False, view=view):
            view.held_at = angle_diff(bearing + view.view(), target)

        view.joystick.hold = held
        view.held_at = None
        target = bearing % 360
        # The marker as it stood a latency ago
        monkeypatch.setattr(marker_walk, 'dungeon_marker', lambda image, view=view: SimpleNamespace(
            distance=3, bearing=angle_diff(target, view.view(view.now - .3))))
        monkeypatch.setattr(marker_walk, 'marker_bearing', lambda marker: marker.bearing)
        walk = marker_walk.MarkerWalk()
        walk.joystick, walk.device = view.joystick, view
        walk.appear = lambda button: False
        for _ in range(40):
            view.screenshot()
            walk.marker_walk_step()
            if view.held_at is not None:
                break
        # Read while the view turned it dragged on and on: 4 to 9 drags, and half of the steps went past it
        assert view.held_at is not None and abs(view.held_at) <= marker_walk.NEAR_AIM + 3
        turns.append(len(view.drags))
    assert statistics.mean(turns) <= 1.3 + (abs(bearing) > 126)


def test_special_kibo_is_faced_without_swinging(monkeypatch):
    for seed in range(20):
        view = View(monkeypatch, seed=seed)
        view.joystick.camera_drag = known()
        target = view.random.uniform(-175, 175)

        def marker(view=view, target=target):
            """Its side of the ellipse off screen, a point when it is within the view"""
            off = angle_diff(target, view.view(view.now - .3))
            x = 640 + 420 * math.sin(math.radians(off))
            y = 360 - 250 * math.cos(math.radians(off))
            side = '' if abs(off) < 30 else 'right' if off > 0 else 'left'
            return SpecialMarker((x, y), 20, side) if side else SpecialMarker((640 + 12 * off, 300), 20)

        face = SimpleNamespace(special_marker=marker, joystick=view.joystick, special_place=None, device=view,
                               minimap=SimpleNamespace(update=lambda image, view=view: SimpleNamespace(
                                   camera=view.view())))
        monkeypatch.setattr(special_catch, 'special_where', lambda metres, bearing, high: bearing)
        face.map_camera = None
        for name in ('special_look_aside', 'special_camera'):
            setattr(face, name, getattr(special_catch.SpecialKiboCatch, name).__get__(face))
        special_catch.SpecialKiboCatch.special_face(face)
        assert face.special_place is not None
        # Always on towards it
        assert all(px * target > 0 for px in view.drags), (target, view.drags)
