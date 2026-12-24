"""
Joystick commands on a fake device that records what MaaTouch would receive.
"""
import importlib
import re

import pytest

from tasks.map.control.joystick import (
    CONTACT_CAMERA,
    CONTACT_JOYSTICK,
    JOYSTICK_CENTER,
    RADIUS_RUN,
    RADIUS_WALK,
    Joystick,
    angle_to_point,
)


class FakeDevice:
    def __init__(self):
        self.sent = []
        self.stuck_cleared = 0

    def maatouch_send(self, builder):
        self.sent.append(''.join(builder.commands))
        builder.clear()

    def stuck_record_clear(self):
        self.stuck_cleared += 1


def commands(text):
    """
    Returns:
        list[tuple]: (action, contact, x, y) of d / m, (action, contact) of u
    """
    out = []
    for line in text.splitlines():
        parts = line.split()
        if parts[0] in ('d', 'm'):
            out.append((parts[0], int(parts[1]), int(parts[2]), int(parts[3])))
        elif parts[0] == 'u':
            out.append(('u', int(parts[1])))
    return out


def test_angle_to_point():
    x, y = JOYSTICK_CENTER
    assert angle_to_point(0, 40) == (x, y - 40)
    assert angle_to_point(90, 40) == (x + 40, y)
    assert angle_to_point(180, 85) == (x, y + 85)
    assert angle_to_point(270, 85) == (x - 85, y)


def test_steer_down_move_release():
    device = FakeDevice()
    joystick = Joystick(device)
    joystick.camera = 30.
    # North with the camera looking at 30: push 330 on screen, to the upper left
    joystick.steer(0., run=True)
    first = commands(device.sent[-1])
    assert first[0] == ('d', CONTACT_JOYSTICK, *JOYSTICK_CENTER)
    assert all(c[1] == CONTACT_JOYSTICK for c in first)
    assert first[-1][2:] == angle_to_point(330, RADIUS_RUN)
    assert joystick.is_down
    # The same push again sends nothing, a new bearing only moves the finger
    count = len(device.sent)
    joystick.steer(0., run=True)
    assert len(device.sent) == count
    joystick.steer(120., run=False)
    moves = commands(device.sent[-1])
    assert all(c[0] == 'm' for c in moves)
    assert moves[-1][2:] == angle_to_point(90, RADIUS_WALK)
    # Around the rim, not through the centre: every point stays away from the centre
    for _, _, x, y in moves:
        assert (x - JOYSTICK_CENTER[0]) ** 2 + (y - JOYSTICK_CENTER[1]) ** 2 >= 30 ** 2
    joystick.release()
    assert commands(device.sent[-1]) == [('u', CONTACT_JOYSTICK)]
    assert not joystick.is_down
    # Released twice is a no-op
    count = len(device.sent)
    joystick.release()
    assert len(device.sent) == count
    assert device.stuck_cleared >= 3


def test_a_mount_is_never_pushed_to_the_run_radius():
    # Held there for 3 s it goes on by itself after the finger is up (12-24, 12 of 12), at the walk radius never
    device, state = FakeDevice(), {'mounted': False}
    joystick = Joystick(device, mounted=lambda: state['mounted'])
    joystick.steer(0., run=True)
    assert commands(device.sent[-1])[-1][2:] == angle_to_point(0, RADIUS_RUN)
    # Mounted on the way: the next look pulls the finger back
    state['mounted'] = True
    joystick.steer(0., run=True)
    assert commands(device.sent[-1])[-1][2:] == angle_to_point(0, RADIUS_WALK)
    joystick.release()
    joystick.steer(90., run=True)
    assert commands(device.sent[-1])[-1][2:] == angle_to_point(90, RADIUS_WALK)
    # What ends a ride that goes on by itself is a new push out, off the top
    joystick.rest()
    touch = commands(device.sent[-1])
    assert touch[-2][2:] == angle_to_point(90, RADIUS_RUN) and touch[-1][0] == 'u' and not joystick.is_down


def test_context_releases():
    device = FakeDevice()
    try:
        with Joystick(device) as joystick:
            joystick.steer(45.)
            raise ValueError
    except ValueError:
        pass
    assert commands(device.sent[-1]) == [('u', CONTACT_JOYSTICK)]


def test_jump_and_dash_buttons():
    # The client's icons: tex_icon_skill_jump at (1075, 402), tex_icon_skill_dash at (1030, 662)
    from tasks.map.control.joystick import DASH_BUTTON, JUMP_BUTTON
    device = FakeDevice()
    joystick = Joystick(device)
    joystick.jump()
    joystick.dash()
    taps = [tuple(commands(sent)[0][2:]) for sent in device.sent[-2:]]
    assert JUMP_BUTTON == (1075, 402) and DASH_BUTTON == (1030, 662)
    assert taps == [JUMP_BUTTON, DASH_BUTTON]


def test_jump_and_camera_use_another_contact():
    device = FakeDevice()
    joystick = Joystick(device)
    joystick.steer(0., run=True)
    joystick.jump()
    tap = commands(device.sent[-1])
    assert [c[0] for c in tap] == ['d', 'u'] and all(c[1] == CONTACT_CAMERA for c in tap)
    joystick.camera_turn(30)
    drag = commands(device.sent[-1])
    assert drag[0][0] == 'd' and drag[-1] == ('u', CONTACT_CAMERA)
    # Clockwise is a drag to the right
    assert drag[-2][2] > drag[0][2]
    assert joystick.camera == 30
    # The joystick finger was never lifted by the taps
    assert joystick.is_down
    assert not any(re.search(rf'^u {CONTACT_JOYSTICK}$', s, re.M) for s in device.sent)


@pytest.mark.parametrize('path', ['tasks.chest.chest.Chest', 'tasks.map.control.control.MapControl',
                                  'tasks.explore.collectibles.WorldCollectibles'])
def test_the_stick_of_a_task_knows_the_mount(path):
    # Chest and WorldExplore have the stick of CombatState: the first lap with the limit flew without it (12-24)
    module, name = path.rsplit('.', 1)
    task = getattr(importlib.import_module(module), name)
    ui = task.__new__(task)
    ui.device = FakeDevice()
    assert not ui.joystick.mounted()
    ui.nav_flying = True
    assert ui.joystick.mounted()
    ui.nav_flying, ui.nav_riding = False, True
    assert ui.joystick.mounted()
