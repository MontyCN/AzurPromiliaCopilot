"""Wave 7b: Dulu markers drawn over each other, and a Dulu on a ledge above the player."""
import math

import pytest

from alasio.testing.screenshot import image

from tasks.base.ui import UI
from tasks.explore.minigames import dulu


def _read(main):
    return [(m.point, m.distance, m.side) for m in dulu._markers(main.device.image, include_distant=True)]


@image('explore/herd/merged_labels.webp')
def test_label_merged_with_the_marker_below_keeps_its_own_range(main: UI):
    # 20111 11:05:51: the 9 m label ran into the 47 m one and read 947
    assert ((663, 258), 9, '') in _read(main)


@image('explore/herd/covered_label.webp')
def test_half_covered_label_still_gives_the_turn_hint(main: UI):
    # 20112 11:07:27: the 8 m label under the 24 m disc read 0 ('Bm'), the Dulu is at the left edge
    assert [m for m in _read(main) if m[2]] == [((232, 310), 8, 'left')]


@image('explore/herd/ledge_marker.webp')
def test_marker_high_on_screen_is_a_dulu_above_not_a_clamped_hint(main: UI):
    # 20113 10:59:34: the 11 m Dulu on the ledge above the gully at (561,132)
    assert ((561, 132), 11, '') in _read(main)


def _marker(x, distance):
    return dulu.ChestIndicator((x, 300), distance)


def test_marker_beyond_the_last_fix_keeps_it_when_seen():
    here, last = (21.66, 1231.62), (17.06, 1226.38)
    # 20112 11:07:37.67: only the 29 m and the 18 m marker on the herded Dulu's bearing remained
    markers = [_marker(587, 29), _marker(333, 18)]
    assert dulu._track(markers, here, 261.8, last, seen=True) == (last, None)
    assert dulu._track(markers, here, 261.8, last) == (None, None)


def test_nearest_dulu_is_taken_when_the_target_left_its_spawn():
    here, spawn = (84.88, 593.94), (77.53, 587.52)
    # 20003 11:03:19: the second Dulu ran 11.6 m off its spawn and stood 18 m away
    point, turn = dulu._track([_marker(289, 50), _marker(659, 18)], here, 267., spawn, seen=False)
    assert turn is None and math.dist(point, (66.9, 592.5)) < 1.5
    assert dulu._track([_marker(289, 50), _marker(659, 18)], here, 267., spawn) == (None, None)


def test_rear_variants_stay_round_the_animal():
    animal, rear = (-5.65, -484.2), (-13.12, -479.18)
    variants = list(dulu._rear_variants(animal, rear))
    assert len(variants) == 14 and rear not in variants
    assert all(7.5 < math.dist(animal, p) < 10.5 for p in variants)


def test_ambiguous_pair_takes_the_dulu_nearest_the_pen():
    here, last, pen = (403.14, 1109.79), (409.5, 1114.5), (412.609, 1124.34)
    # 20004 13:09:19 (wave 9): 9 m and 13 m markers both within 9 m of the last fix
    markers = [dulu.ChestIndicator((834, 226), 9), dulu.ChestIndicator((400, 239), 13)]
    point, _ = dulu._track(markers, here, 61.4, last, seen=True, pen=pen)
    assert math.dist(point, (409.0, 1121.4)) < 1.
    assert dulu._track(markers, here, 61.4, last) == (None, None)


def test_gold_ring_under_the_lock_button_is_no_lock(monkeypatch):
    # 20002 14:48:00-04 (wave 11): the start ring lit the lock button with no enemy in view
    from types import SimpleNamespace

    ui = SimpleNamespace(device=SimpleNamespace(image=None), is_field_locked_on=lambda: True)
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda _: [])
    assert not dulu.herd_locked(ui)
    monkeypatch.setattr('tasks.combat.enemy.enemy_bars', lambda _: [(1, 2)])
    assert dulu.herd_locked(ui)


def test_two_dulu_side_by_side_keep_the_one_nearest_the_last_fix():
    here, last, pen = (413.21, 1108.14), (413.55, 1111.29), (412.609, 1124.34)
    # 20004 09:00:02-08: two 8 m Dulu 2 m apart, 8.5 / 9.6 m from the pen
    markers = [dulu.ChestIndicator((635, 315), 8), dulu.ChestIndicator((728, 321), 8)]
    point, _ = dulu._track(markers, here, 14.6, last, seen=True, pen=pen)
    assert math.dist(point, (414.57, 1116.02)) < .5


def _pen(pl):
    from tasks.explore.minigames.data import minigame_spec

    spec = minigame_spec(pl)
    return spec.object_world_pos(spec.objects_by_tag('trigger')[0])


@pytest.mark.parametrize('pl, last, good, flipped', [
    # 12-19 09:24:12 12054: camera 20 then a 186 misread with the player still, the 4-5 m marker in front
    (12054, (-3.0425, -510.0535), ((-4.7, -515.11), 20., (650, 271), 5), ((-4.47, -513.6), 186., (734, 289), 4)),
    # 12-19 09:29:51 20115: camera 211 then a 28 misread, the 5-6 m marker in front
    (20115, (725.146, -86.968), ((726.74, -82.74), 211., (576, 335), 5), ((726.51, -84.06), 28., (558, 327), 6)),
])
def test_a_flipped_cone_never_moves_the_driven_dulu_behind_the_player(monkeypatch, pl, last, good, flipped):
    from types import SimpleNamespace


    pen = _pen(pl)
    here, camera, centre, distance = good
    point, _ = dulu._track([dulu.ChestIndicator(centre, distance)], here, camera, last, seen=True, pen=pen)
    assert point and math.dist(point, last) < 1.5
    # _observe: one good frame, then the misread for the rest of the read; the backwards frames never count
    frames = [good] + [flipped] * 8
    shown = iter(frames)
    current = {}

    def update(*a, **kw):
        current['frame'] = here_, camera_, centre_, distance_ = next(shown)
        return SimpleNamespace(position=here_, plane=101000, local=True, similarity=.95, inlier=.8, camera=camera_)

    ui = SimpleNamespace(minimap=SimpleNamespace(update=update), device=SimpleNamespace(image=None),
                         is_in_main=lambda: True, appear=lambda *a, **kw: False, map_camera=None,
                         loop=lambda **kw: iter(range(len(frames))))
    monkeypatch.setattr(dulu, 'escort_hud', lambda _: True)
    monkeypatch.setattr(dulu, '_markers', lambda *a, **kw: iter([dulu.ChestIndicator(current['frame'][2],
                                                                                     current['frame'][3])]))
    dulu._turned(ui)
    point, turn = dulu._observe(ui, last, seen=True, pen=pen)
    assert point is None or math.dist(point, last) < 1.5
    assert dulu._cone_flip(ui, flipped[1])


def test_the_cone_guard_forgets_after_our_own_turn_or_a_pause(monkeypatch):
    from types import SimpleNamespace

    ui = SimpleNamespace()
    clock = [100.]
    monkeypatch.setattr(dulu.time, 'monotonic', lambda: clock[0])
    dulu._turned(ui)
    assert not dulu._cone_flip(ui, 20.) and dulu._cone_flip(ui, 186.)
    dulu._turned(ui)
    assert not dulu._cone_flip(ui, 186.)
    clock[0] += 2.
    assert not dulu._cone_flip(ui, 20.)
    # A turn under 120 degrees in a frame is a turn
    assert not dulu._cone_flip(ui, 120.)


def test_a_dulu_running_back_past_the_player_is_kept():
    # 12-19 13:55:15-17 20002: camera steady at 173, the Dulu ran back past the player from 3 to 7 m
    here, last, pen = (403.97, 419.93), (399.681, 414.488), _pen(20002)
    point, _ = dulu._track([dulu.ChestIndicator((533, 314), 7)], here, 173., last, seen=True, pen=pen)
    assert point and math.dist(point, (407.33, 413.79)) < .5


def test_a_far_dulu_takes_over_only_after_three_frames_without_the_driven_one():
    # 12-19 07:48:30 20004: one frame without the 4th Dulu (by the pen) and the 5th's lone 29 m marker
    # took over the drive
    here, last, pen = (399.87, 1118.93), (406.048, 1120.352), _pen(20004)
    far = [dulu.ChestIndicator((700, 240), 29)]
    assert dulu._track(far, here, 122., last, seen=True, pen=pen, lost=0) == (None, None)
    assert dulu._track(far, here, 122., last, seen=True, pen=pen, lost=2) == (None, None)
    point, _ = dulu._track(far, here, 122., last, seen=True, pen=pen, lost=3)
    assert point and math.dist(point, here) > 20
    # A new Dulu (none driven yet) is taken at once, as before
    assert dulu._track(far, here, 122., last, seen=False, pen=pen, lost=0)[0] == point


def test_a_dulu_that_bolted_towards_the_pen_is_kept():
    # 12-19 12:21:42 20004: after a circle step the first Dulu stood 10.4 m from its last fix, 3.7 m
    # nearer the pen; the 9 m limit dropped it and the round was lost
    here, last, pen = (401.52, 1138.94), (405.567, 1139.273), _pen(20004)
    point, _ = dulu._track([dulu.ChestIndicator((969, 312), 9)], here, 142., last, seen=True, pen=pen)
    assert point and math.dist(point, (401.04, 1129.95)) < .5


def test_a_dulu_that_sidestepped_the_push_is_kept():
    # 12-19 12:27:35 20112: pushed west, the Dulu stood 5.5 m north of its last fix
    here, last, pen = (27.49, 1234.17), (23.397, 1234.102), _pen(20112)
    point, _ = dulu._track([dulu.ChestIndicator((833, 248), 6)], here, 303., last, seen=True, pen=pen)
    assert point and math.dist(point, (24.71, 1239.49)) < .5


def test_a_cone_misread_right_after_our_turn_takes_the_commanded_heading(monkeypatch):
    # 12-19 15:06:29-33 20112: turned towards 328, the cone read 3-5, the marker fitted about 331. Through 4 the
    # Dulu stood 10.7 m off its last fix and was dropped
    from types import SimpleNamespace

    here, last, pen = (27.45, 1234.14), (23.556, 1234.605), _pen(20112)
    marker = dulu.ChestIndicator((790, 247), 9)
    assert dulu._track([marker], here, 4., last, seen=True, pen=pen)[0] is None
    clock = [100.]
    monkeypatch.setattr(dulu.time, 'monotonic', lambda: clock[0])

    def update(*a, **kw):
        clock[0] += .4
        return SimpleNamespace(position=here, plane=101000, local=True, similarity=.95, inlier=.8, camera=4.)

    ui = SimpleNamespace(minimap=SimpleNamespace(update=update), device=SimpleNamespace(image=None),
                         is_in_main=lambda: True, appear=lambda *a, **kw: False, map_camera=None,
                         loop=lambda **kw: iter(range(3)))
    monkeypatch.setattr(dulu, 'escort_hud', lambda _: True)
    monkeypatch.setattr(dulu, '_markers', lambda *a, **kw: iter([marker]))
    dulu._turned(ui, 328.)
    point, _ = dulu._observe(ui, last, seen=True, pen=pen)
    assert point and math.dist(point, (25.3, 1242.9)) < 1.


def test_the_commanded_heading_gives_way_to_an_agreeing_read_or_after_the_window(monkeypatch):
    from types import SimpleNamespace

    ui = SimpleNamespace()
    clock = [100.]
    monkeypatch.setattr(dulu.time, 'monotonic', lambda: clock[0])
    dulu._turned(ui, 328.)
    assert dulu._after_turn(ui, 4.) == 328.
    assert dulu._after_turn(ui, 335.) == 335.
    # Agreed once: later reads are the reader's again
    assert dulu._after_turn(ui, 4.) == 4.
    dulu._turned(ui, 328.)
    clock[0] += 2.
    assert dulu._after_turn(ui, 4.) == 4.


def test_20004_ways_into_the_railed_pen_and_the_near_pen_aim():
    # Rails (3.4 m) on the NW, SW and NE, the board N and the wagon SE (navmesh): ways in east and west. The
    # player stood inside the ring from both on the recorded rounds; the reverted 48a6ed14 aimed at the wagon.
    from tasks.explore.minigames.data import minigame_spec
    from tasks.map.resource.resource import angle_diff, bearing
    from tasks.map.route.walk import load_walk

    spec, pen = minigame_spec(20004), _pen(20004)
    gaps = dulu.pen_gaps(spec, pen, load_walk(101000))
    assert len(gaps) == 2
    east, west = sorted(gaps)
    assert abs(angle_diff(east[0], 94)) < 6 and abs(angle_diff(west[0], 274)) < 6
    # 12-19 17:30:07-29: in the east way in the push goes at the centre
    assert dulu._gap_aim((417.53, 1124.29), pen, gaps) is None
    # Drifted into the north-east rail: slide it back round towards the east way in, not over the rail
    aim = dulu._gap_aim((416.14, 1128.2), pen, gaps)
    assert aim and 4.4 <= math.dist(aim, pen[:2]) <= 5.6 and abs(angle_diff(bearing(pen[:2], aim), 94)) < 40
    # By the wagon: towards the east way in as well
    aim = dulu._gap_aim((415.47, 1121.03), pen, gaps)
    assert aim and abs(angle_diff(bearing(pen[:2], aim), 94)) < abs(angle_diff(bearing(pen[:2], (415.47, 1121.03)), 94))
    # Far away or inside the ring: as before
    assert dulu._gap_aim((399.78, 1132.6), pen, gaps) is None
    assert dulu._gap_aim((412.9, 1124.0), pen, gaps) is None
    # Pens without rails have no ways in to steer for
    for pl in (20113, 12054, 20003):
        other = minigame_spec(pl)
        assert dulu.pen_gaps(other, _pen(pl), load_walk(other.plane)) == []


def test_marker_step_out_keeps_clear_of_the_herd_field():
    # 12-19 09:35:52-36:19 12040: the step out went 18 m north through 17 fence posts and the walk back stuck
    from types import SimpleNamespace

    from tasks.explore.minigames import marker
    from tasks.explore.minigames.data import minigame_spec
    from tasks.map.route.walk import load_walk

    spec = minigame_spec(12040)
    ui = SimpleNamespace(nav_walk=load_walk)
    out = marker._step_out(ui, spec, (-10.2, 485.2), 0.)
    assert math.dist(out[:2], spec.pos[:2]) == pytest.approx(18., abs=.01)
    posts = [spec.object_world_pos(o)[:2] for o in spec.objects_by_spawner(6040750, 6021850)]
    assert out[1] < 495.  # not into the field to the north
    assert min(math.dist(out[:2], p) for p in posts) > 2.


def test_marker_tick_before_never_walks_for_the_exact_pose_entries():
    # 12-19 21:46:47-47:03 12040: back from the step out 0.6 m off the arrival, the Guagua approach refused
    from types import SimpleNamespace

    from tasks.explore.minigames import marker
    from tasks.explore.minigames.data import minigame_spec

    spec = minigame_spec(12040)
    moves = []
    ui = SimpleNamespace(minimap=SimpleNamespace(position=spec.pos[:2]), _mg_move_to=lambda *a, **kw: moves.append(a))
    assert marker.log_marker_tick(ui, spec, 'before', back=True, walk=False) is None
    assert not moves
