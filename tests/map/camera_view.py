"""
A view that turns by drags the way the game's does, for closed loops on the real Joystick and camera_set.
"""
import random
from types import SimpleNamespace

from tasks.map.control import camera_drag, control, joystick
from tasks.map.control.camera_drag import CameraDrag
from tasks.map.control.joystick import CONTACT_CAMERA, Joystick


class View:
    """The clock, the device and the cone in one: a frame takes `look` seconds, commands take their waits"""

    def __init__(self, monkeypatch, bearing=0., per_px=.35, seed=0, look=.3, noise=2., config=None, held=False):
        self.now, self.bearing, self.per_px, self.held = 1000., bearing, per_px, held
        self.look, self.noise, self.random = look, noise, random.Random(seed)
        self.turns, self.drags, self.looks = [], [], 0
        self.config, self.image = config, None
        clock = SimpleNamespace(time=lambda: self.now)
        monkeypatch.setattr(control, 'time', clock)
        monkeypatch.setattr(camera_drag, 'time', clock)
        monkeypatch.setattr(joystick, 'time', clock)
        monkeypatch.setattr(control, 'Timer', self.timer)
        self.joystick = Joystick(self)

    def timer(self, limit):
        end = self.now + limit
        timer = SimpleNamespace(reached=lambda: self.now >= end)
        timer.start = lambda: timer
        return timer

    def maatouch_send(self, builder):
        down = last = 0
        for line in ''.join(builder.commands).splitlines():
            part = line.split()
            if part[0] == 'w':
                self.now += int(part[1]) / 1000
            elif part[0] == 'd' and int(part[1]) == CONTACT_CAMERA:
                down = last = int(part[2])
            elif part[0] == 'm' and int(part[1]) == CONTACT_CAMERA:
                last = int(part[2])
            elif part[0] == 'u' and last != down:
                self.drags.append(last - down)
                start = self.now + self.random.uniform(-.1, .3)
                if not self.held:
                    self.turns.append((start, start + .9, (last - down) * self.per_px * self.random.gauss(1., .05)))
                down = last = 0
        builder.clear()

    def screenshot(self):
        self.now += self.look

    def stuck_record_clear(self):
        pass

    def view(self, now=None):
        now = self.now if now is None else now
        return (self.bearing + sum(turn * min(max((now - start) / (end - start), 0.), 1.)
                                   for start, end, turn in self.turns)) % 360

    def cone(self):
        """A frame and the cone in it"""
        self.now += self.look
        self.looks += 1
        return round((self.view() + self.random.gauss(0., self.noise)) % 360, 1)


class Walker:
    """What camera_set needs of MapControl"""
    camera_set = control.MapControl.camera_set
    _camera_settle = control.MapControl._camera_settle
    _camera_seen = control.MapControl._camera_seen
    LAND_VIEW_SECONDS = control.MapControl.LAND_VIEW_SECONDS
    nav_fly_land_time = 0.
    map_camera = None

    def __init__(self, view):
        self.device, self.joystick = view, view.joystick
        self.place = (0., 0.)
        self.minimap = SimpleNamespace(update=self.update)

    def map_screenshot(self):
        self.camera = self.device.cone()
        return self.device.now

    def update(self, image, now=None):
        self._camera_seen(self.camera, self.device.now, self.place)
        return SimpleNamespace(camera=self.camera)


def known(per_px=.35):
    """A CameraDrag that has its turns"""
    drag = CameraDrag()
    drag.turns = [(200, 200 * per_px)] * drag.KEEP
    return drag


