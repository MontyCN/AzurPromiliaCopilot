"""T21 viewfinder progression and reward evidence."""
from types import SimpleNamespace

import pytest

from tasks.explore.minigames import runner
from tasks.explore.minigames.data import minigame_spec
from tasks.map.world.world import FAILED


def _camera(monkeypatch, views):
    ui = runner.WorldMinigames.__new__(runner.WorldMinigames)
    clicks = []
    ui.device = SimpleNamespace(click=clicks.append, image=SimpleNamespace(ndim=3))
    ui.loop = lambda **kwargs: range(1)
    ui.is_in_main = lambda: False
    ui.appear = lambda asset: False
    ui._mg_settle = lambda *_a: None
    samples = iter(views)
    monkeypatch.setattr(runner.OCR_SCENIC_VIEW, 'ocr_single_line', lambda _: next(samples))
    monkeypatch.setattr(runner, 'is_scenic_camera_shutter', lambda _: True)
    return ui, clicks


def test_t21_rechecks_camera_after_swallowed_tap(monkeypatch):
    ui, clicks = _camera(monkeypatch, ['视角01', '视角01', '视角02', '视角03', '视角03'])
    assert ui._t21_select_view(3, 3)
    assert clicks == [runner.SCENIC_VIEW_NEXT] * 3


@pytest.mark.parametrize('bad_view', ['', '视角00', '视角04', '视角02/5', '当前视角01', '096170'])
def test_t21_invalid_index_never_advances(monkeypatch, bad_view):
    ui, clicks = _camera(monkeypatch, [bad_view])
    assert not ui._t21_select_view(2, 3)
    assert not clicks


def test_t21_view_must_stabilize_before_shooting(monkeypatch):
    ui, clicks = _camera(monkeypatch, ['视角02', '视角01'])
    assert not ui._t21_select_view(2, 2)
    assert not clicks


def test_t21_missing_shutter_never_advances(monkeypatch):
    ui, clicks = _camera(monkeypatch, ['视角01'])
    monkeypatch.setattr(runner, 'is_scenic_camera_shutter', lambda _: False)
    assert not ui._t21_select_view(2, 3)
    assert not clicks


def test_t21_disappearing_viewfinder_before_shot_is_not_completion(monkeypatch):
    ui, clicks = _camera(monkeypatch, ['视角02', '视角02'])
    ui._mg_move_to = lambda *a, **kw: True
    ui._mg_dismount = lambda: None
    ui._mg_trigger_prompt = lambda *a, **kw: '寻觅潜影'
    ui._mg_dismiss_intro = lambda **kw: None
    active = iter([True, False])
    ui._t21_is_viewfinder_open = lambda: next(active)
    ui._mg_safe_exit = lambda: True
    assert ui.solve_t21_scenic_challenge(minigame_spec(10147)) == FAILED
    assert not clicks


def test_t21_pl10147_short_turn_releases_before_first_post_input_frame():
    ui = runner.WorldMinigames.__new__(runner.WorldMinigames)
    spec = minigame_spec(10147)
    first = SimpleNamespace(position=(-397.46, -352.75), rotation=50, camera=239, similarity=.974, inlier=.85)
    after = SimpleNamespace(position=(-397.59, -352.89), rotation=225, camera=239, similarity=.973, inlier=.84)
    frames = iter([first, after, after])
    ui.minimap = SimpleNamespace(update=lambda _: next(frames))
    ui.is_in_main = lambda: True
    events = []
    ui.device = SimpleNamespace(
        stuck_record_add=lambda _: None, stuck_record_clear=lambda: None,
        touch_send=lambda builder: events.append(builder), image=None,
    )
    ui._mg_settle = lambda *_a: events.append('wait')
    ui._mg_face_nearby(spec.pos)
    assert len(events) == 3 and events[0] == events[-1] == 'wait'
    assert events[1].commands[-2:] == ['u 1\n', 'c\n']
    assert events[1].delay <= 150
    # Already in the beam's interaction cone: do not walk through it on retry.
    ui._mg_face_nearby(spec.pos)
    assert events[3:] == ['wait']


def test_t21_pl10147_visible_search_objective_moves_diagonally_without_shooting(monkeypatch):
    import numpy as np

    ui, clicks = _camera(monkeypatch, ['视角02', '视角02'])
    ui.device.image = np.full((720, 1280, 3), 225, dtype=np.uint8)
    ui.device.image[148:168, 625:675] = (201, 88, 85)
    ui.device.image[148:168, 675:688] = (110, 178, 201)
    pans = []
    ui.device.drag = lambda p1, p2, **kw: pans.append((p2[0] - p1[0], p2[1] - p1[1]))
    ui._mg_move_to = lambda *a, **kw: True
    ui._mg_dismount = lambda: None
    ui._mg_trigger_prompt = lambda *a, **kw: '寻觅潜影'
    ui._mg_dismiss_intro = lambda **kw: None
    ui._mg_safe_exit = lambda: True
    assert ui.solve_t21_scenic_challenge(minigame_spec(10147)) == FAILED
    assert not clicks
    assert pans[0] == (-100, 55)
    x = y = 0
    sweep = set()
    for dx, dy in pans:
        x += dx
        y += dy
        sweep.add((x, y))
    assert sweep >= {(x, y) for x in (-100, 0, 100) for y in (-55, 0, 55) if (x, y) != (0, 0)}


@pytest.mark.parametrize('hits, accepted', [([True, True], True), ([True, False], False), ([False], False)])
def test_t21_two_found_frames_before_shutter(monkeypatch, hits, accepted):
    ui, _ = _camera(monkeypatch, [])
    found = iter(hits)
    ui.appear = lambda asset: asset is runner.MG_PHOTO_FOUND and next(found)
    assert ui._t21_target_framed() is accepted


def test_t21_verified_photo_does_not_depend_on_an_unreadable_minimap():
    from tasks.map.route.planner import RouteStop
    from tasks.map.world.world import DONE

    ui = runner.WorldMinigames.__new__(runner.WorldMinigames)
    spec = minigame_spec(10147)
    target = spec.to_route_target()
    stop = RouteStop(target.position, 'minigame', target=target)
    ui.mg_rest_enabled = False
    ui.device = SimpleNamespace(image=None)
    ui.is_in_main = lambda: True
    ui.solver_for_type = lambda _: lambda s: DONE
    ui._verify_minimap_icon_cleared = lambda _: pytest.fail('direct reward should not require a separate icon')
    results = []
    ui._mg_stats_record = lambda s, r: results.append(r)
    assert ui.collect_minigame(stop) == DONE
    assert results == [DONE]


def test_t21_non_wumi_subject_needs_the_lock_ring_and_shutter_on_both_frames(monkeypatch):
    ui, _ = _camera(monkeypatch, [])
    ui.appear = lambda a: a is runner.MG_PHOTO_LOCK
    assert ui._t21_target_framed()
    shutter = iter([True, False])
    monkeypatch.setattr(runner, 'is_scenic_camera_shutter', lambda _: next(shutter))
    assert not ui._t21_target_framed()


def test_t21_pl10149_takeoff_uses_exposed_terrain_not_deep_water():
    import math

    from tasks.explore.minigames.photo import _floors, terrace_approach
    from tasks.map.route.walk import load_walk

    mesh = load_walk(100000).mesh
    spec = minigame_spec(10149)
    pos = spec.object_world_pos(spec.objects_by_spawner(30127)[0])
    pad = terrace_approach(mesh, pos)
    assert pad is not None
    assert 7.9 <= math.dist(pos[:2], pad[:2]) <= 12.1
    assert 198. <= pad[2] <= 216.
    assert all(abs(h - pad[2]) < 1.5 for h in _floors(mesh, pad[:2]))
    assert terrace_approach(mesh, minigame_spec(10148).pos) is None


def test_t21_losing_fix_midair_lands_without_horizontal_input(monkeypatch):
    from unittest.mock import MagicMock

    from tasks.explore.minigames import photo

    spec = minigame_spec(10149)
    ui = MagicMock()
    ui.nav_fly_has_stamina = False
    ui.is_field_combat.return_value = False
    ui.loop.side_effect = lambda **kwargs: range(1)
    pad = (619., -255., 214.)
    monkeypatch.setattr(photo, 'terrace_approach', lambda *args: pad)
    monkeypatch.setattr(photo, '_floors', lambda *args: [214.])
    ui.minimap.update.side_effect = [
        SimpleNamespace(position=pad[:2], similarity=.95, inlier=.8, local=True),
        SimpleNamespace(position=None),
    ]
    assert photo.approach_terrace(ui, spec, spec.pos) is False
    ui.fly_takeoff.assert_called_once()
    ui.fly_land.assert_called_once()
    ui.joystick.__enter__.assert_not_called()


def test_t21_10149_route_to_open_pad_preserves_original_record():
    import math

    from tasks.explore.minigames.photo import photo_route_target, terrace_approach
    from tasks.map.route.walk import load_walk

    spec = minigame_spec(10149)
    original = spec.to_route_target()
    stage = photo_route_target(original)
    beam = spec.object_world_pos(spec.objects_by_spawner(30127)[0])
    mesh = load_walk(spec.plane).mesh
    pad = terrace_approach(mesh, beam)
    assert math.dist(stage.position, pad[:2]) == pytest.approx(1.5)
    assert math.dist(stage.position, beam[:2]) == pytest.approx(9.5)
    assert stage.height == pytest.approx(215.02, abs=.05)
    assert stage.key == original.key and stage.ref == original.ref
    assert pad[2] == pytest.approx(214.57, abs=.1)


@pytest.mark.parametrize('bad', ['jp', 'beam', 'shifted', 'missing', 'second_layer', 'lip', 'roof', 'forbid'])
def test_10149_extra_room_requires_the_verified_takeoff_slab(monkeypatch, bad):
    from dataclasses import replace

    from tasks.explore.minigames import photo
    from tasks.map.route.walk import load_walk

    spec = minigame_spec(10149)
    beam = spec.object_world_pos(spec.objects_by_spawner(30127)[0])
    mesh = load_walk(spec.plane).mesh
    pad = photo.terrace_approach(mesh, beam)
    if bad == 'jp':
        monkeypatch.setattr(photo, 'game_lang', lambda: 'jp')
    if bad == 'beam':
        beam = spec.pos
    if bad == 'shifted':
        pad = (pad[0] + .3, *pad[1:])
    if bad == 'missing':
        pad = None
    if bad == 'second_layer':
        monkeypatch.setattr(photo, '_floors', lambda *args: [215.02, 207.8])
    if bad == 'lip':
        monkeypatch.setattr(photo, '_only_layer', lambda *args: False)
    if bad == 'roof':
        monkeypatch.setattr(photo, '_terrace_aim', lambda *args: beam)
    if bad == 'forbid':
        spec = replace(spec, forbid_fly=True)
    assert photo._terrace_runup(mesh, spec, beam, pad) == pad


def test_pl10148_southern_landing_preserves_beam_and_avoids_the_north_drop():
    from tasks.explore.minigames.cage_route import _clear_pad, _floor
    from tasks.explore.minigames.photo import photo_route_target
    from tasks.map.route.walk import load_walk

    spec = minigame_spec(10148)
    original = spec.to_route_target()
    stage = photo_route_target(original)
    assert stage.key == original.key and stage.ref == original.ref
    assert original.position == spec.object_world_pos(spec.objects_by_spawner(30127)[0])[:2]
    walk = load_walk(spec.plane)
    assert not _clear_pad(walk, original.position, original.height)
    assert stage.position == pytest.approx((-399.53, 170.76))
    assert stage.height == pytest.approx(171.42, abs=.02)
    assert _clear_pad(walk, stage.position, stage.height)
    # V overshot on its way north, missing the flower by 33m vertically.
    below = (-399.53, 176.86)
    assert _floor(walk.mesh, below) == pytest.approx(138.88, abs=.02)
    assert walk.mesh.route(below, original.position, heights=(138.88, original.height)).status != 'mesh'
    for pos in (stage.position, (-400.22, 168.45), (-400.93, 168.97), (-397.57, 166.98)):
        floor = _floor(walk.mesh, pos)
        path = walk.mesh.route(pos, original.position, heights=(floor, original.height))
        assert path.status == 'mesh' and path.points
        assert not any(hasattr(q, 'kind') for q in path.points)
        assert walk.length(pos, path.points) < 6.5


@pytest.mark.parametrize('bad', ['height', 'blocked', 'missing', 'other'])
def test_pl10148_only_adjust_a_verified_landing(monkeypatch, bad):
    from tasks.explore.minigames import cage_route, photo
    from tasks.map.route.walk import load_walk

    original = minigame_spec(10147 if bad == 'other' else 10148).to_route_target()
    if bad == 'height':
        monkeypatch.setattr(cage_route, '_floor', lambda *args: 138.9)
    elif bad == 'blocked':
        monkeypatch.setattr(cage_route, '_clear_pad', lambda *args: False)
    elif bad == 'missing':
        monkeypatch.setattr(load_walk(original.plane).mesh, 'route', lambda *a, **k: SimpleNamespace(status='no_route'))
    assert photo.photo_route_target(original) == original


@pytest.mark.parametrize('bad', ['none', 'missing', 'ambiguous', 'drift', 'ledge', 'combat'])
def test_t21_10148_approach_visible_beam_only_on_the_same_deck(monkeypatch, bad):
    from unittest.mock import MagicMock

    import numpy as np

    from tasks.explore.minigames import photo
    from tasks.map.control import joystick

    spec = minigame_spec(10148)
    ui = MagicMock()
    ui.minimap.position = (-399.56, 172.65)
    ui.appear.return_value = ui.is_mounted.return_value = ui.is_flying.return_value = False
    ui.is_field_combat.return_value = bad == 'combat'
    fix = SimpleNamespace(position=ui.minimap.position, local=True, camera=184., similarity=.95, inlier=.82)
    ui.minimap.update.return_value = fix
    frame = np.full((720, 1280, 3), 75, np.uint8)
    frame[363:469, 552:568] = (101, 173, 247)
    frame[370:395, 542:578] = (101, 173, 247)

    def frames(**kw):
        ui.device.image = frame
        yield None
        if bad == 'missing':
            ui.device.image = np.zeros_like(frame)
        if bad == 'ambiguous':
            frame[363:469, 712:728] = (101, 173, 247)
            frame[370:395, 702:738] = (101, 173, 247)
        if bad == 'drift':
            fix.camera = 120.
        yield None

    ui.loop = frames
    monkeypatch.setattr(photo, '_floors', lambda _, p: [137.6] if bad == 'ledge' and p[1] < 172.2 else [171.7])
    pulse = MagicMock()
    monkeypatch.setattr(joystick, 'walk_pulse', pulse)
    assert photo.step_to_platform_beam(ui, spec, spec.pos) is (bad == 'none')
    if bad == 'none':
        pulse.assert_called_once_with(ui.device, pytest.approx(-21.6, abs=1.), 325)
    else:
        pulse.assert_not_called()
    ui.device.click.assert_not_called()
    ui.fly_takeoff.assert_not_called()


def test_t21_10148_low_neighbouring_terrain_does_not_trigger_second_flight():
    from unittest.mock import MagicMock

    from tasks.map.route.walk import load_walk

    spec = minigame_spec(10148)
    ui = MagicMock()
    ui.nav_fly_has_stamina = False
    ui.nav_walk.return_value = load_walk(spec.plane)
    ui.minimap.position = (-399.56, 172.65)
    ui._mg_target_above_ground.return_value = 34.3
    ui.nav_has_roof_above.return_value = False
    assert not runner.WorldMinigames._mg_climb_upper_platform_if_needed(ui, spec, spec.pos)
    ui._goto_fly.assert_not_called()
    ui.nav_height_set.assert_not_called()


@pytest.mark.parametrize('bad', [
    None, 'global_only', 'single_local', 'interrupted', 'pending_far', 'missing', 'wrong_plane',
    'local_far', 'combat', 'jp',
])
def test_pl10148_wait_for_two_local_fixes_after_the_interaction_scan(monkeypatch, bad):
    from unittest.mock import MagicMock

    import numpy as np

    from tasks.explore.minigames import photo
    from tasks.map.control import joystick

    spec = minigame_spec(10148)
    ui = MagicMock()
    ui.appear.return_value = ui.is_mounted.return_value = ui.is_flying.return_value = False
    ui.minimap.position = (-399.52, 173.07)
    near, far = (-399.51, 172.40), (-399.51, 180.)
    ui.minimap.pending = {'pending_far': far, 'missing': None}.get(bad, near)
    ui.device.image = np.zeros((720, 1280, 3), np.uint8)
    ui.device.image[352:457, 737:751] = (101, 173, 247)
    ui.device.image[360:380, 724:764] = (101, 173, 247)

    def fix(pos, local, plane=spec.plane):
        return SimpleNamespace(position=pos, local=local, plane=plane, similarity=.947, inlier=.8, camera=161.)

    # 12:00:25 candidate, then the global confirmation. Neither can
    # substitute for one of the two stable, visible local observations.
    frames = [fix(None, False), fix(near, False)]
    if bad != 'global_only':
        frames.append(fix(near, True))
        if bad == 'interrupted':
            frames.append(fix(near, False))
        if bad != 'single_local':
            frames.append(fix(far if bad == 'local_far' else near, True,
                              101000 if bad == 'wrong_plane' else spec.plane))
    ui.loop.side_effect = lambda **kwargs: range(len(frames))
    ui.is_field_combat.side_effect = [False, False, bad == 'combat', False, False]
    ui.minimap.update.side_effect = frames
    monkeypatch.setattr(photo, 'game_lang', lambda: 'jp' if bad == 'jp' else 'cn')
    monkeypatch.setattr(photo, '_floors', lambda mesh, point: [171.7])
    pulse = MagicMock()
    monkeypatch.setattr(joystick, 'walk_pulse', pulse)
    assert photo.step_to_platform_beam(ui, spec, spec.pos, continuing=True) is (bad is None)
    assert pulse.call_count == int(bad is None)
    ui.camera_set.assert_not_called()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('lower', [True, False])
def test_t21_10149_rechecks_floor_after_bounded_glide(monkeypatch, lower):
    from unittest.mock import MagicMock
    from tasks.explore.minigames import photo
    from tasks.map.control import joystick

    spec = minigame_spec(10149)
    target = spec.object_world_pos(spec.objects_by_spawner(30127)[0])
    pad = (618.737, -255.566, 214.57)
    ui = MagicMock()
    ui.nav_fly_has_stamina = False
    ui.is_field_combat.return_value = False
    ui.minimap.position = pad[:2]
    ui.loop.side_effect = lambda **kw: range(1)
    ui._mg_move_to.return_value = True
    ui.minimap.update.side_effect = [
        SimpleNamespace(position=p, local=True, camera=333., similarity=.97, inlier=.72)
        for p in (pad[:2], pad[:2], target[:2])
    ]
    monkeypatch.setattr(photo, 'terrace_approach', lambda *args: pad)
    monkeypatch.setattr(photo, '_floors', lambda _, p: [pad[2]] if p == pad[:2] else [207.6 if lower else 219.])
    monkeypatch.setattr(photo, '_align_balcony', lambda *a: SimpleNamespace(position=pad[:2], rotation=None))
    pulse = MagicMock()
    monkeypatch.setattr(joystick, 'walk_pulse', pulse)
    assert photo.approach_terrace(ui, spec, target, from_stage=True) is not lower
    if lower:
        pulse.assert_called_once_with(ui.device, pytest.approx(0., abs=.1), 806)
    else:
        pulse.assert_called_once_with(ui.device, pytest.approx(-4.4, abs=.1), 800)
    ui.fly_land.assert_called_once()
    assert ui._mg_move_to.call_count == (1 if lower else 2)


def test_pl10148_shaft_partially_hidden_by_the_player():
    import numpy as np
    from tasks.explore.minigames.photo import _platform_beam

    frame = np.full((720, 1280, 3), 67, np.uint8)
    frame[361:419, 580:591] = (94, 171, 246)
    frame[364:375, 575:597] = (94, 171, 246)
    assert _platform_beam(frame) == (585, 419)
    frame[361:419, 575:597] = (94, 171, 246)
    assert _platform_beam(frame) is None


def test_pl10148_0852_hidden_core_requires_two_dark_margins_and_a_unique_strip():
    import numpy as np

    from tasks.explore.minigames.photo import _platform_beam

    image = np.full((720, 1280, 3), (40, 62, 115), np.uint8)
    # Daylight beam partly behind the character: a dimmer blue core, a
    # wider top, and a short interruption by the swinging sleeve.
    image[348:423, 601:609] = (76, 136, 214)
    image[354:365, 596:614] = (81, 132, 218)
    image[375:384, 601:609] = (40, 62, 115)
    assert _platform_beam(image) == pytest.approx((605, 423), abs=2)
    both = image.copy()
    both[:, 687:725] = both[:, 587:625]
    assert _platform_beam(both) is None
    image[348:423, 615:631] = (70, 104, 221)
    assert _platform_beam(image) is None


def test_pl10149_both_real_takeoffs_aim_inside_the_deck():
    from tasks.explore.minigames.photo import _floors, _terrace_aim
    from tasks.map.route.walk import load_walk

    spec = minigame_spec(10149)
    mesh = load_walk(spec.plane).mesh
    target = spec.object_world_pos(spec.objects_by_spawner(30127)[0])
    for start in ((618.20, -255.88), (618.84, -255.86)):
        aim = _terrace_aim(mesh, start, target, spec.pos)
        assert aim == (614.237, -248.998, 219.1)
        assert any(abs(h - target[2]) < .2 for h in _floors(mesh, aim[:2]))
    # Both actual misses were on a lower layer, including the one only
    # 0.68m from the beam. A horizontal arrival alone is insufficient.
    for miss in ((615.89, -245.35), (615.36, -248.91)):
        assert max(_floors(mesh, miss)) < target[2] - 10.


@pytest.mark.parametrize('bad', ['low_roof', 'gap', 'far'])
def test_pl10149_does_not_redirect_to_an_unsafe_anchor(monkeypatch, bad):
    from tasks.explore.minigames import photo

    spec = minigame_spec(10149)
    target = spec.object_world_pos(spec.objects_by_spawner(30127)[0])
    anchor = spec.pos if bad != 'far' else (615., -251., 219.)

    def floors(mesh, pos):
        if bad == 'low_roof' and pos[1] < -250.:
            return [218.99, 222.]
        if bad == 'gap' and pos[1] > -248.9:
            return [207.6]
        return [218.99, 224.5]

    monkeypatch.setattr(photo, '_floors', floors)
    assert photo._terrace_aim(None, (618.84, -255.86), target, anchor) == target


def test_pl10148_large_plume_may_continue_the_verified_deck_approach(monkeypatch):
    from unittest.mock import MagicMock

    import numpy as np

    from tasks.explore.minigames import photo
    from tasks.map.control import joystick

    spec = minigame_spec(10148)
    ui = MagicMock()
    ui.appear.return_value = ui.is_mounted.return_value = ui.is_flying.return_value = False
    ui.is_field_combat.return_value = False
    ui.minimap.position = (-400.06, 170.51)
    ui.minimap.update.return_value = SimpleNamespace(position=ui.minimap.position, local=True,
                                                     camera=161., similarity=.95, inlier=.8)
    ui.loop.side_effect = lambda **kw: range(2)
    ui.device.image = np.full((720, 1280, 3), 75, np.uint8)
    ui.device.image[292:464, 718:732] = (101, 173, 247)
    ui.device.image[300:317, 704:746] = (101, 173, 247)
    pulse = MagicMock()
    monkeypatch.setattr(joystick, 'walk_pulse', pulse)
    monkeypatch.setattr(photo, '_floors', lambda mesh, p: [171.4])
    assert not photo.step_to_platform_beam(ui, spec, spec.pos)
    assert photo.step_to_platform_beam(ui, spec, spec.pos, continuing=True)
    pulse.assert_called_once()
    monkeypatch.setattr(photo, '_floors', lambda mesh, p: [171.4 if p[1] > 169.6 else 139.])
    assert not photo.step_to_platform_beam(ui, spec, spec.pos, continuing=True)
    pulse.assert_called_once()


@pytest.mark.parametrize('aligned', [True, False])
def test_pl10149_align_before_auto_glide_and_check_near_landing(monkeypatch, aligned):
    from unittest.mock import MagicMock

    from tasks.explore.minigames import photo
    from tasks.map.control import joystick

    spec = minigame_spec(10149)
    target = spec.object_world_pos(spec.objects_by_spawner(30127)[0])
    pad = (618.76, -255.81, 214.57)
    ui = MagicMock()
    ui.nav_fly_has_stamina = False
    ui.is_field_combat.return_value = False
    ui.camera_set.return_value = aligned
    ui.loop.side_effect = lambda **kw: range(1)
    monkeypatch.setattr(photo, 'terrace_approach', lambda *args: pad)
    monkeypatch.setattr(photo, '_floors', lambda mesh, p: [214.57 if p[1] < -253 else 219.1])
    pulse = MagicMock()
    monkeypatch.setattr(joystick, 'walk_pulse', pulse)
    ui.minimap.update.side_effect = [SimpleNamespace(position=p, local=True, camera=326., similarity=.94, inlier=.74)
                                     for p in (pad[:2], (614.54, -248.99), spec.pos[:2])]
    ui._mg_move_to.return_value = True
    assert photo.approach_terrace(ui, spec, target) is aligned
    assert ui.camera_set.call_args.kwargs['threshold'] == 5
    assert ui.fly_takeoff.call_count == ui.fly_land.call_count == int(aligned)
    pulse.assert_not_called()


@pytest.mark.parametrize('bad', ['none', 'missing', 'single', 'drift', 'stale', 'combat', 'initial', 'overshoot'])
def test_pl10148_turn_once_after_two_occluded_frames_and_reacquire(monkeypatch, bad):
    from unittest.mock import MagicMock

    import numpy as np

    from tasks.explore.minigames import photo
    from tasks.map.control import joystick
    from tasks.map.route.walk import load_walk

    spec = minigame_spec(10148)
    ui = MagicMock()
    ui.nav_walk.return_value = load_walk(spec.plane)
    ui.appear.return_value = ui.is_mounted.return_value = ui.is_flying.return_value = False
    ui.is_field_combat.return_value = False
    # 12:00 after the first step, 10:45 from the same spot looking left.
    ui.minimap.position = (-399.51, 172.40)
    blank = np.full((720, 1280, 3), 75, np.uint8)
    visible = blank.copy()
    visible[352:457, 737:751] = (101, 173, 247)
    visible[360:380, 724:764] = (101, 173, 247)

    def frames(**kw):
        turned = ui.joystick.camera_turn.called
        position = (-399.61, 172.35) if turned else ui.minimap.position
        if turned and bad == 'drift':
            position = (-400.11, 170.97)
        camera = 160.8 if turned and bad != 'stale' else 181.6
        if turned and bad == 'overshoot':
            camera = 138.9
        ui.minimap.update.return_value = SimpleNamespace(position=position, camera=camera,
                                                         similarity=.94, inlier=.8, local=True)
        for i in range(2):
            ui.is_field_combat.return_value = turned and bad == 'combat'
            seen = turned and bad != 'missing' and not (i and bad == 'single')
            ui.device.image = visible if seen else blank
            yield None

    ui.loop = frames
    pulse = MagicMock()
    monkeypatch.setattr(joystick, 'walk_pulse', pulse)
    assert photo.step_to_platform_beam(ui, spec, spec.pos, continuing=bad != 'initial') is (bad == 'none')
    ui.camera_set.assert_not_called()
    if bad == 'initial':
        ui.joystick.camera_turn.assert_not_called()
    else:
        ui.joystick.camera_turn.assert_called_once_with(pytest.approx(-20.6))
    if bad == 'none':
        pulse.assert_called_once_with(ui.device, pytest.approx(24.7, abs=.5), 325)
    else:
        pulse.assert_not_called()


@pytest.mark.parametrize('pos,camera,stick,ms', [
    ((618.76, -246.74), 357.9, -111.4, 820),  # 10:47, 397ms only turned the mount partway
    ((616.84, -247.48), 336.1, -93.3, 569),  # 12:02, 28ms was suppressed before landing below
    ((615.36, -248.91), 328., -59.5, 80),    # 08:55, close to the beam but still off the deck
    ((614.54, -248.99), 326., 66.2, 0),       # directly over the shelf
])
def test_pl10149_project_carry_and_keep_near_turns_over_the_gap(pos, camera, stick, ms):
    from tasks.explore.minigames.photo import _terrace_aim, _terrace_glide
    from tasks.map.route.walk import load_walk

    spec = minigame_spec(10149)
    mesh = load_walk(spec.plane).mesh
    target = spec.object_world_pos(spec.objects_by_spawner(30127)[0])
    aim = _terrace_aim(mesh, pos, target, spec.pos)
    air = SimpleNamespace(position=pos, camera=camera)
    assert _terrace_glide(mesh, air, aim) == (pytest.approx(stick, abs=.1), ms)


@pytest.mark.parametrize('bad', ['none', 'lip', 'drift', 'facing', 'lower'])
def test_pl10149_face_the_shelf_on_foot_before_auto_glide(monkeypatch, bad):
    from unittest.mock import MagicMock

    from tasks.explore.minigames import photo
    from tasks.map.control import joystick
    from tasks.map.route.walk import load_walk

    spec = minigame_spec(10149)
    target = spec.object_world_pos(spec.objects_by_spawner(30127)[0])
    ui = MagicMock()
    ui.nav_walk.return_value = load_walk(spec.plane)
    ui.nav_fly_has_stamina = False
    ui.is_field_combat.return_value = ui.is_mounted.return_value = False
    ui.is_flying.side_effect = lambda: ui.fly_takeoff.called
    ui.loop.side_effect = lambda **kw: range(1)
    # Last P-batch grounded, airborne and lower floor fixes. Insert a
    # post-turn observation while replaying the old miss in the air.
    here = (618.62, -255.13) if bad != 'lip' else (618.42, -254.84)
    turned = (618.52, -254.98) if bad != 'drift' else (618.76, -255.81)
    landed = (616.73, -246.86) if bad == 'lower' else (614.54, -248.99)
    ui.minimap.update.side_effect = [
        SimpleNamespace(position=p, local=True, camera=c, rotation=r, similarity=.97, inlier=.69)
        for p, c, r in [(here, 146.6, 337.), (turned, 325., 338. if bad == 'facing' else 325.),
                        ((616.84, -247.48), 336.1, 338.), (landed, 337., 338.)]
    ]
    ui._mg_move_to.return_value = True
    pulse = MagicMock()
    monkeypatch.setattr(joystick, 'walk_pulse', pulse)
    assert photo.approach_terrace(ui, spec, target) is (bad == 'none')
    assert ui.fly_takeoff.call_count == ui.fly_land.call_count == int(bad in ('none', 'lower'))
    assert ui._mg_move_to.call_count == 1 + int(bad == 'none')
    assert [call.args[2] for call in pulse.call_args_list] == (
        [] if bad == 'lip' else [80, 569] if bad in ('none', 'lower') else [80])


@pytest.mark.parametrize('bad', ['lower', 'roof', 'lost', 'rotation', 'drift', 'popup', 'combat', 'unconfirmed', None])
def test_pl10149_filter_the_stale_cone_at_the_end_of_the_turn(monkeypatch, bad):
    from unittest.mock import MagicMock

    from tasks.explore.minigames import photo
    from tasks.map.control import joystick
    from tasks.map.route.walk import load_walk

    spec = minigame_spec(10149)
    target = spec.object_world_pos(spec.objects_by_spawner(30127)[0])
    start = (618.82, -255.92)
    ui = MagicMock()
    ui.nav_walk.return_value = load_walk(spec.plane)
    ui.nav_fly_has_stamina = False
    ui.minimap.position = start
    ui.is_mounted.return_value = False
    ui.is_flying.side_effect = lambda: ui.fly_takeoff.called
    ui.appear.return_value = bad == 'popup'
    ui.is_field_combat.return_value = bad == 'combat'
    ui.loop.side_effect = lambda **kw: range(9)
    ui._mg_move_to.return_value = True

    def fix(camera, pos=start, rot=337., local=True):
        return SimpleNamespace(position=pos, local=local, plane=spec.plane, camera=camera,
                               rotation=rot, similarity=.98, inlier=.72)

    # V logged 112°, 37°, 10° then an erroneous 118° after a single
    # 158° cone. The turn is already complete on the next two frames.
    final = {'lower': (617.59, -252.45), 'roof': (614.53, -250.29),
             'drift': (619.34, -257.22)}.get(bad, start)
    last = fix(326., final, rot=None if bad == 'rotation' else 337., local=bad != 'lost')
    tail = [last, fix(158.) if bad == 'unconfirmed' else last]
    samples = [fix(166.), fix(166.), fix(166.), fix(273.), fix(273.), fix(312.), fix(312.), fix(158.), *tail]
    if not bad:
        samples += [fix(326., (618.72, -255.76), 326.), fix(326., (614.54, -248.99)),
                    fix(326., (614.54, -248.99))]
    ui.minimap.update.side_effect = samples
    pulse = MagicMock()
    monkeypatch.setattr(joystick, 'walk_pulse', pulse)
    assert photo.approach_terrace(ui, spec, target, from_stage=True) == (bad is None)
    assert ui.fly_takeoff.call_count == ui.fly_land.call_count == int(bad is None)
    if bad:
        pulse.assert_not_called()
    else:
        assert [c.args[0] for c in ui.joystick.camera_turn.call_args_list] == pytest.approx((126., 52., 14.), abs=1.2)
        pulse.assert_called_once_with(ui.device, pytest.approx(3.5, abs=.2), 80)
        ui.camera_set.assert_not_called()
