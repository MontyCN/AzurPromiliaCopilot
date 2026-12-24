"""
T02 pilot: every course flown in a simulator with the flight that was measured in the game (race_sim).

The pilot sees what the device shows: a noisy place and cone, the seed counter, the speed, and the blue marker with its
range cut to whole metres, on the edge of the view when the seed is out of it.
"""
import math
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from alasio.base.timer import Timer

from tasks.explore.minigames import race, race_motion, race_pilot
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.race_motion import Motion, best_inputs, wrap
from tasks.explore.minigames.race_pilot import Altitude, Marker, Pilot, vertical_gap
from tests.explore.race_sim import Mount

ALL_COURSES = [10053, 12081, 10048, 10077, 10039, 10041, 10107, 10117, 12061, 20017, 20018, 20039, 20040,
               20041, 20117, 20042, 20116, 20118, 20134]


@pytest.fixture
def fly(clock, monkeypatch):
    def run(pl, **kwargs):
        mount = Mount(clock, pl, trunk=pl == 10041, **{'seed': pl, **kwargs})
        won, seconds = mount.fly(monkeypatch)
        assert won == (mount.count == len(mount.course.seeds) and seconds < mount.course.limit)
        return mount, won, seconds
    return run


@pytest.mark.parametrize('pl', ALL_COURSES)
def test_every_course_is_flown_for_three_stars(fly, pl):
    # In this simulator the pilot of 12-24 morning won 63 of 76 rounds, 34 of them for three stars, and took the times
    # it took in the game (10041 56 s, 10053 46 s)
    mount, won, seconds = fly(pl)
    # 20018: 38 s without a mistake, 40 for three stars
    assert won and seconds <= mount.course.gold + 4. * (pl == 20018)


@pytest.mark.parametrize('pl', ALL_COURSES)
def test_a_seed_left_behind_is_flown_to_again(fly, pl):
    # 10041 12-24 15:45:46: 14/16 with seed 14 still there, the pilot stood at seed 15, taken long ago, to the end.
    # 20118 12-15 12:16 and 12-22 18:19 the same with seeds 1 and 2
    assert fly(pl, skip=(pl % 3 + 1, pl % 5 + 4))[1]


VARIANTS = {
    'slow_looks': dict(look=.5, think=.35, slow=.15), 'quick_looks': dict(look=.2, think=.1),
    'late': dict(delay=.4), 'early': dict(delay=.2), 'agile': dict(ease=1.3), 'lazy': dict(ease=.75),
    'slow_mount': dict(pace=.75), 'narrow': dict(pickup=2.5), 'noisy': dict(noise=.7, misread=.08),
    'blind': dict(blind=.15), 'no_rings': dict(rings=0.), 'camera_low': dict(pitch=5.), 'camera_high': dict(pitch=11.),
    'starts_higher': dict(lift=9., floor=30.), 'starts_lower': dict(lift=-9., floor=30.),
    'cone_off': dict(cone=25.), 'cone_flips': dict(flip=(10, 11, 40)), 'held_stick': dict(held=True),
}


@pytest.mark.parametrize('variant', VARIANTS)
@pytest.mark.parametrize('pl', [10041, 10117, 20118, 20134])
def test_another_host_mount_or_camera_is_flown_as_well(fly, pl, variant):
    assert fly(pl, **VARIANTS[variant])[1]


# Recorded 12-24 17:20: (seconds, x, z) of the pictures, the inputs (seconds, angle off the view), the view, the speed
TRACKS = {
    'aside': (((.4, 0., 0.), (.7, -.7, .1), (1., -2.9, .7), (1.3, -5.5, 1.4), (1.6, -7.7, 2.1), (1.9, -10.4, 2.8),
               (2.2, -12.7, 3.5), (2.5, -15.4, 4.2), (2.77, -16.8, 5.6), (3.08, -17.5, 8.2), (3.37, -17.5, 10.6),
               (3.67, -16.9, 13.2), (3.98, -16.7, 15.9), (4.28, -16., 18.1), (4.59, -15.3, 20.8), (4.88, -14.6, 23.),
               (5.18, -14., 25.7), (5.49, -13.3, 27.1), (5.8, -13.3, 27.1), (6.4, -13.3, 27.1)),
              ((.21, 0.), (2.31, 90.), (5.01, None)), 289.3, 8.45),
    'back': (((.44, 0., 0.), (.72, 0., .6), (1.06, .6, 2.8), (1.35, 1.1, 5.6), (1.65, 1.4, 8.4), (1.96, 2., 11.1),
              (2.25, 2.7, 13.9), (2.55, 2.8, 16.7), (2.85, 2.1, 18.7), (3.12, .7, 18.8), (3.42, -1.4, 16.8),
              (3.76, -2.8, 14.1), (4.06, -3.5, 11.8), (4.33, -4.2, 9.1), (4.68, -4.8, 6.2), (4.96, -5.1, 3.5),
              (5.26, -5.6, 1.4), (5.56, -5.6, 1.4), (6.47, -5.6, 1.4)),
             ((.24, 0.), (2.36, 180.), (4.81, None)), 13.5, 9.26),
}


@pytest.mark.parametrize('name', TRACKS)
def test_the_model_flies_the_recorded_track(name):
    places, inputs, view, speed = TRACKS[name]
    motion = Motion()
    motion.pace, motion.time, motion.place = speed, 0., (0., 0.)
    motion.view = motion.yaw = view - 3.
    for time, angle in inputs:
        motion.send(time, stick=angle)
    for time, x, z in places:
        there = motion.ahead(0., time)
        assert math.dist(there[:2], (x, z)) < 2.2, time
    # She stands within .3 s of the delay, and never came near a turning circle
    assert there[5] == 0.


def test_a_turn_of_the_view_turns_her_too():
    motion = Motion()
    motion.time, motion.place, motion.speed = 0., (0., 0.), 8.
    motion.send(-1., stick=0.)
    motion.turn_view(0., 87.)
    assert motion.view_at(.4) == pytest.approx(70., abs=1.) and motion.view_at(.7) == pytest.approx(85., abs=1.)
    assert motion.ahead(0., 2.)[3] == pytest.approx(85., abs=3.)


def test_the_climb_after_the_button_is_reckoned_with():
    # 10041, 20116 and 10053: 6 to 14 m further up after it was let go
    motion = Motion()
    motion.time, motion.place, motion.speed, motion.pitch = 0., (0., 0.), 13.3, 68.
    motion.pace, motion.ringed = 8.85, 0.
    motion.send(-1., stick=0., button=1)
    motion.send(0., button=0)
    assert 7. < motion.rest(0., 0.) < 10.
    motion = Motion()
    motion.time, motion.place = 0., (0., 0.)
    for target in (1.5, -2., 3.):
        button, seconds = motion.press(0., 0., target)
        assert motion.rest(0., 0., button, seconds) == pytest.approx(target, abs=.4)


def test_a_fix_corrects_place_speed_and_direction():
    motion = Motion()
    motion.fix((0., 0.), 0., 0.)
    motion.send(0., stick=0.)
    for tick in range(1, 5):
        motion.fix((0., 0.), .3 * tick, 0.)
    # Against something: no speed, whatever the stick says
    assert motion.speed < 7. and math.hypot(*motion.place) < .7
    assert motion.fix(None, 1.5, 0.) == 0. and motion.place[1] > .5
    # Out of place for seconds
    motion.fix((50., 50.), 5., 0.)
    assert motion.place == (50., 50.)


def test_the_speed_of_the_mount_is_read_twice():
    motion = Motion()
    motion.time = 0.
    motion.clock(9.26, 1.)
    assert motion.pace == race_motion.CRUISE
    motion.clock(9.26, 1.5)
    assert motion.pace == motion.cruise == 9.26
    # On the way down from it, standing, and a misread
    for speed in (6.1, 3.2, 0., 0., 92.6):
        motion.clock(speed, 2.)
    assert motion.pace == 9.26
    motion.time = motion.ringed = 3.
    assert motion.cruise == pytest.approx(13.89)
    for now in (4.2, 4.7):
        motion.clock(13.28, now)
    assert motion.pace == pytest.approx(8.853, abs=.01)


def test_the_speed_is_read_once_for_every_picture_of_it(monkeypatch):
    image = np.zeros((720, 1280, 3), np.uint8)
    read = MagicMock(return_value=926)
    monkeypatch.setattr(race_pilot.OCR_SPEED, 'ocr_single_line', read)
    monkeypatch.setattr(race_pilot, '_SPEEDS', {})
    assert [race_pilot.read_speed(image) for _ in range(3)] == [9.26] * 3 and read.call_count == 1
    # The ground moving on behind the white digits is no other picture
    image[514:540, 538:600] = 200
    race_pilot.read_speed(image)
    assert read.call_count == 1
    image[520:530, 550:560] = 255
    race_pilot.read_speed(image)
    assert read.call_count == 2


def test_a_wait_is_not_put_off_again_and_again():
    # 10041 in the simulator: she stood 4 s, every look found the start .3 s later as good
    push, _, _ = best_inputs((-50.1, -414.3, 109.3, 346.9, -62.9, 0.), 12.1,
                             [(-55.2, -393.3, 102.9, 1.7), (-60.7, -380.1, 101.7, 2.4), (-57., -368.7, 101.8, 2.4)],
                             [((-66., -366.9), (-44., -366.9), 110.)])
    assert push is not None and abs(wrap(push - 346.)) < 60.


def leg(monkeypatch, fly, number, **kwargs):
    """The seconds from the count before a seed to its own"""
    counts, booked = {}, Pilot._count

    def count(self, score, now):
        taken = booked(self, score, now)
        if taken:
            counts[self.count] = now
        return taken

    with monkeypatch.context() as patch:
        patch.setattr(Pilot, '_count', count)
        won = fly(10041, **kwargs)[1]
    return won, counts[number] - counts[number - 1]


def test_the_trunk_of_10041_is_flown_over(fly, monkeypatch):
    # Rounds before 12-24: 16 to 49 s from seed 6 to seed 7, 6.4 s with the first planned way over it
    rounds = [leg(monkeypatch, fly, 7, seed=seed) for seed in range(6)]
    assert all(won for won, _ in rounds)
    assert sorted(seconds for _, seconds in rounds)[4] < 9.


def test_a_canopy_over_the_place_to_climb_is_got_round(fly):
    for seed in range(1, 4):
        assert fly(10041, seed=seed, roof=(-55.5, -370.3, 6., 105.))[1]


def test_only_the_leg_over_the_trunk_has_something_across():
    course = race.Course.from_spec(minigame_spec(10041))
    trunk, = course.obstacles
    legs = [i for i, (a, b) in enumerate(zip(course.seeds, course.seeds[1:]), 2) if trunk.between(a, b)]
    assert legs == [7]
    seed, after = course.seeds[5], course.seeds[6]
    assert trunk.place(seed) == (-55.5, -370.3) and math.dist(trunk.place(seed), seed[:2]) < 3.
    assert trunk.side(trunk.place(after)) == trunk.side(after)
    # Round its end nothing is across
    assert not trunk.between((-70., -372.), (-70., -360.))


@pytest.mark.parametrize('pl,seed,above,wide', [
    # A canopy, and something tall the walk grid does not know (10117 12-20 12:24-27: stuck 150 s)
    (20039, 2, 4., 3.), (12081, 3, 3., 3.), (10117, 3, 10., 4.), (10107, 5, 10., 4.), (20116, 4, 10., 4.),
])
def test_something_on_the_way_is_got_over(fly, pl, seed, above, wide):
    course = race.Course.from_spec(minigame_spec(pl))
    a, b = course.seeds[seed - 1], course.seeds[seed]
    assert fly(pl, wall=((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, wide, max(a[2], b[2]) + above))[1]


def pilot_of(pl, index=0, **kwargs):
    course = race.Course.from_spec(minigame_spec(pl))
    return Pilot(SimpleNamespace(is_flying=lambda: True), course, Timer(course.limit).start(), None, index=index,
                 **kwargs)


# Recorded in 10041 12-24 15:45:47-46:22: (seconds, place, marker), the view at 258 degrees
BESIDE_15 = [(46.5, (-141.7, -267.6), (229, 401, 10)), (46.8, (-142.5, -267.7), (235, 419, 11)),
             (47.1, (-142.6, -267.7), (235, 418, 11))]


def test_the_marker_of_a_seed_passed_by_sends_the_pilot_back(clock):
    pilot = pilot_of(10041, 14)
    pilot.altitude.anchor(102.2)
    for t, here, marker in BESIDE_15:
        assert pilot.index == 14
        pilot.previous = t, here
        assert pilot._other_seed([Marker(*marker)], here, 258., t)
    assert pilot.index == 13 and pilot.count == 14 and pilot.left == [13, 15]


@pytest.mark.parametrize('index,here,camera,marker', [
    # Other places of that round and of 10041 14:21, 12061 and 10107 on 12-19, with the seed flown to shown
    (7, (-55.4, -357.4), 346., (574, 231, 21)), (12, (-111.8, -287.3), 309., (851, 243, 12)),
    (6, (-51.3, -371.4), 208., (1039, 433, 16)), (6, (-58.2, -355.5), 97., (641, 600, 20)),
    (6, (-53.9, -372.7), 10., (555, 595, 23)), (6, (-52.0, -374.9), 86., (237, 423, 19)),
])
def test_the_marker_of_the_seed_flown_to_is_its_own(clock, index, here, camera, marker):
    pilot = pilot_of(10041, index)
    for t in (.3, .6, .9, 1.2, 1.5):
        assert not pilot._other_seed([Marker(*marker)], here, camera, t)
    assert pilot.index == index


def test_the_route_goes_through_the_rings(clock):
    pilot = pilot_of(10041, 2)
    # Seed 3 has a ring round it, seed 5 none
    near = {i + 1: near for i, near in zip(pilot.left, [p[3] for p in pilot._route((-45.6, -445.), (0., 0., 0.))])}
    assert near == {3: pilot.THROUGH, 4: pilot.THROUGH, 5: pilot.REACH}
    # 12081: three of them on the 79 m to seed 7, those behind her are done with
    pilot = pilot_of(12081, 6)
    a, b = (seed[:2] for seed in pilot.seeds[5:7])
    assert [p[3] for p in pilot._route(a, (0., 0., 0.))] == [pilot.THROUGH] * 3
    late = [x + .9 * (y - x) for x, y in zip(a, b)]
    assert pilot._route(late, (0., 0., 0.))[0][:3] == pilot.seeds[6]


def test_a_seed_just_flown_through_is_not_turned_back_to(clock):
    pilot = pilot_of(10041, 1)
    seed, after = pilot.seeds[1:3]
    before = seed[0], seed[1] - 2.
    assert pilot._route(before, (seed[0], seed[1] + 3., seed[2]))[0][:3] == after
    pilot.altitude.height = seed[2]
    pilot._pass((*before, seed[2]), (seed[0], seed[1] + 1.), 1.)
    assert pilot._route((seed[0], seed[1] + 3.), (seed[0], seed[1] + 6., seed[2]))[0][:3] == after
    # No count for a while: she did not get it. The second time it is looked for higher
    pilot._pass((seed[0], seed[1] + 3., seed[2]), (seed[0], seed[1] + 9.), 1.9)
    assert pilot._route((seed[0], seed[1] + 9.), (seed[0], seed[1] + 9., seed[2]))[0][:3] == seed
    pilot.misses = 2
    assert pilot._route((seed[0], seed[1] + 9.), (seed[0], seed[1] + 9., seed[2]))[0][2] == seed[2] + 2.5


def test_the_height_of_a_wrong_pickup_is_taken_back():
    altitude = Altitude(100.)
    altitude.move(8., 1.)
    # Taken for the seed at 130 m, it was one at 109
    altitude.anchor(130.)
    assert altitude.height == 127.5
    altitude.move(-3., 1.)
    altitude.correct(109.)
    assert altitude.height == 105.


def test_range_bounds_the_vertical_gap():
    # PL10107: 30 m range at 24.7 m planar on the starting line, the second seed 16 m higher
    low, high = vertical_gap(30, 24.7)
    assert low <= 16.1 <= high and high - low < 4.5
    # Planar further than the range: no reading
    assert vertical_gap(5, 9.) is None


def test_marker_on_the_bottom_edge_puts_the_seed_under_the_rider():
    # PL10107, 01:38:44: 9 m on the bottom edge 1.6 m from the seed, estimated level with it
    altitude = Altitude(157.3)
    altitude.measure((-114.9, 649.4, 157.3), 1.6, Marker(631, 600, 9), 1.6, 0.)
    assert altitude.height >= 157.3 + 7.


@pytest.mark.parametrize('planar,rise,row', [
    # Readings just after a pickup, the rider at the last seed's height (2026-12-15)
    (27.7, -16.5, 553), (34.2, -16.5, 513), (16., -5.9, 452), (12.7, -6., 471), (20.3, 3.4, 191),
    (11.8, -.3, 277), (24.9, 0., 299),
])
def test_marker_row_gives_the_side_and_size_of_the_gap(planar, rise, row):
    measured = race_pilot.marker_rise(Marker(640, row, None), planar)
    assert abs(measured - rise) <= 1.5 + .1 * planar


def test_range_corrects_an_underestimated_climb():
    altitude = Altitude(141.3)
    altitude.move(4., 1.)
    # Truly 8 m up, 8 m under a seed 16 m above the start at 10 m planar
    altitude.measure((0., 10., 157.3), 10., Marker(640, 160, 13), 10., 1.)
    assert altitude.height > 147.


def test_altitude_holds_through_a_jump_until_three_readings_agree():
    # PL20134 23:24:44-25:26: readings put the rider 197 <-> 245 m around orb 3 at 224.6 m, frame to frame
    seed = (0., 0., 224.6)
    altitude = Altitude(245.)
    # A 25 m range 4 m out with the marker on the top edge: 24.7 m under the orb, a 45 m jump
    top = Marker(640, 132, 25)
    assert altitude.measure(seed, 4., top, 4., 0.) == 0. and altitude.height == 245.
    # Three looks at .12 s see the same wrong picture
    assert altitude.measure(seed, 4., top, 4., .12) == 0. and altitude.measure(seed, 4., top, 4., .24) == 0.
    assert altitude.height == 245.
    # An agreeing reading a second after the first is taken
    altitude.measure(seed, 4., top, 4., 1.)
    assert altitude.height < 205.
    # Small corrections pass at once
    altitude.measure(seed, 4., Marker(640, 132, 22), 4., 1.1)
    assert altitude.height == pytest.approx(224.6 - (22 ** 2 - 16) ** .5, abs=1.5)


def test_a_side_seen_twice_corrects_the_height_although_it_still_moves():
    # 20118, 12-22 18:20:37-39: the seed 20 m, then 30 m under the rider, believed 8 m under it. Both were refused
    seed = (0., 0., 240.7)
    altitude = Altitude(232.7)
    assert altitude.measure(seed, 6.4, Marker(425, 566, 20), 6.4, 0.) == 0.
    altitude.move(8., .8)
    altitude.measure(seed, 6.1, Marker(544, 594, 30), 6.1, .8)
    assert altitude.height == pytest.approx(240.7 + 29.4, abs=1.)


@pytest.mark.parametrize('failure', ['combat', 'popup', 'no_hud'])
def test_pilot_interrupt_releases_every_input_and_claims_nothing(clock, monkeypatch, failure):
    mount = Mount(clock, 10107)
    if failure == 'combat':
        mount.ui.is_field_combat = lambda: mount.frame > 3
    if failure == 'popup':
        mount.ui.appear = lambda button, **kw: button is race.POPUP_CONFIRM and mount.frame > 3
    if failure == 'no_hud':
        mount.ui._mg_is_challenge_hud = lambda: mount.frame < 3
    won, seconds = mount.fly(monkeypatch)
    assert not won and mount.count == 0 and seconds < 10.
    assert mount.command is None and mount.lift == 0


@pytest.mark.parametrize('failure', ['lost', 'global', 'landed'])
def test_pilot_stays_in_the_round_until_the_clock_ends(clock, monkeypatch, failure):
    # A round that runs its clock out can count on the exploration panel: never leave it early
    mount = Mount(clock, 20118)
    ui = mount.ui
    ui.fly_takeoff = MagicMock(return_value=False)
    place = SimpleNamespace(position=None if failure == 'lost' else (1, 2), camera=3, local=False, similarity=.9,
                            inlier=.8)
    if failure == 'landed':
        ui.is_flying = lambda: mount.frame < 3
        # On the ground the stick moves nothing
        monkeypatch.setattr(Mount, 'steer', lambda self, angle, **kwargs: setattr(self, 'point', angle))
    else:
        ui.minimap.update = lambda *a, **k: place
    won, seconds = mount.fly(monkeypatch)
    assert not won and seconds >= mount.course.limit
    assert mount.command is None and mount.lift == 0
    assert ui.fly_takeoff.called == (failure == 'landed')


def test_pilot_flies_on_through_one_frame_off_the_world_hud(clock, monkeypatch):
    # PL10117 04:59:34: one frame off the world HUD 7 s in ended the pilot; the race ran on unflown
    mount = Mount(clock, 12061)
    mount.ui.is_in_main = lambda: mount.frame != 6
    assert mount.fly(monkeypatch)[0]


def test_pilot_climbs_over_an_obstacle_before_the_grid_way_round(clock):
    # PL10117 12-20 12:24-27: 150 s against a tree or rock the walk grid does not have. Press again and
    # step aside (about 5 s), then straight up 15 m over the higher of rider and seed; the grid's way
    # round comes last.
    from tasks.map.route.walk import load_walk

    mount = Mount(clock, 10053)
    mount.ui.nav_walk = load_walk
    mount.ui.minimap.plane = 100000
    pilot = Pilot(mount.ui, mount.course, Timer(50.).start(), mount, index=2)
    seed = mount.course.seeds[2]
    here = (219.15, -441.86)
    pilot._escape(here, seed, 0., 10.)
    assert pilot.escape is None and not pilot.detour
    pilot._escape(here, seed, 0., 13.)
    assert pilot.escape[1:3] == (0, 70.)
    pilot._escape(here, seed, 0., 16.)
    assert pilot.escape[1] == 1 and pilot.escape[4] == pytest.approx(max(pilot.altitude.height, seed[2]) + 15.)
    assert not pilot.detour
    # The way round after the vertical and side steps
    for t in range(4):
        pilot._escape(here, seed, 0., 20. + 3 * t)
    assert pilot.detour and all(point[2] == seed[2] for point in pilot.detour)


def test_pilot_counter_rejects_a_far_jump_and_takes_a_steady_lower_count(clock):
    # PL20040 10:10:24: 1/15 read as 10/15 twice, 168 m from seed 10
    pilot = pilot_of(20040)
    seeds = pilot.seeds
    pilot.previous = (0., seeds[0][:2])
    assert pilot._count(1, 0.) and pilot.index == 1
    assert not pilot._count(10, 1.) and not pilot._count(10, 2.)
    assert pilot.index == 1
    # By the seed it would have just taken, a jump read twice is booked
    pilot.previous = (0., seeds[3][:2])
    assert not pilot._count(4, 3.) and not pilot._count(4, 3.12) and pilot.index == 1
    assert pilot._count(4, 3.7) and pilot.index == 4
    # A booked misread is corrected by lower readings over a second, never down to zero
    assert not any(pilot._count(2, 5. + .12 * i) for i in range(5)) and pilot.index == 4
    assert not pilot._count(2, 6.3) and pilot.index == 2
    assert not any(pilot._count(0, 7. + i) for i in range(5)) and pilot.index == 2


def test_a_camera_reading_far_off_needs_a_second():
    camera = race_pilot.CameraFilter()
    camera.update(10., 0.)
    assert [camera.update(90., 1. + .12 * i) for i in range(6)] == [10.] * 6
    assert camera.update(90., 2.3) == 90.


def test_a_roof_over_the_rider_is_left_the_way_it_came(clock):
    # 20017, 12-22 18:37:03: under the arch, the climb held, the seed 29 m off for a minute
    pilot = pilot_of(20017, height=150.)
    for i in range(12):
        pilot._ceiling((346.7, 684.5 + 2. * (11 - i)), None, i * .5)
    pilot.vertical = 1
    for i in range(6):
        pilot._ceiling((346.7, 684.5), Marker(645, 132, 29 - i), 10. + i)
    assert not pilot.detour
    for i in range(6):
        pilot._ceiling((346.7, 684.5), Marker(645, 132, 24), 16. + i)
    assert pilot.detour == [(346.7, 696.5, 150.)]
