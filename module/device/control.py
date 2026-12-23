import os
import time

import numpy as np

from alasio.base.op.rng import random_rectangle_point
from alasio.base.timer import Timer
from alasio.ext.cache import cached_property
from alasio.logger import logger

from module.base.button import get_button
from module.device.connection import ADB_RETRY_ERRORS, Connection
from module.exception import NeedPlayerError

MAATOUCH_LOCAL = 'bin/MaaTouch/maatouch'
MAATOUCH_REMOTE = '/data/local/tmp/maatouch'
# Android key codes
KEYCODE_BACK = 4
KEYCODE_ENTER = 66
KEYCODE_DEL = 67
KEYCODE_MOVE_END = 123


def ensure_int(*args):
    return tuple(int(round(float(v))) for v in args)


def point2str(x, y, length=4):
    return '(%s, %s)' % (str(int(x)).rjust(length), str(int(y)).rjust(length))


def random_theta():
    theta = np.random.uniform(0, 2 * np.pi)
    return np.array([np.sin(theta), np.cos(theta)])


def random_rho(dis=10):
    return np.random.normal(0, dis / 3)


# ms on the way of a slow drag, 280 more at its end
DRAG_SLOW = 640


def drag_wait(points, slow=False):
    """
    Args:
        points (list): Way points of a drag
        slow (bool): For a game that draws too few frames to see a normal drag, see Control.drag()

    Returns:
        int: ms between two of them
    """
    return max(DRAG_SLOW // len(points), 20) if slow else 10


def insert_swipe(p0, p3, speed=15, min_distance=10):
    """
    Insert way point from start to end, the way points follow a bezier curve like a human finger.

    Args:
        p0: Start point.
        p3: End point.
        speed: Average move speed, pixels per 10ms.
        min_distance:

    Returns:
        list[list[int]]: List of points.
    """
    p0 = np.array(p0)
    p3 = np.array(p3)

    # Random control points in Bézier curve
    distance = np.linalg.norm(p3 - p0)
    p1 = 2 / 3 * p0 + 1 / 3 * p3 + random_theta() * random_rho(distance * 0.1)
    p2 = 1 / 3 * p0 + 2 / 3 * p3 + random_theta() * random_rho(distance * 0.1)

    # Random `t` on Bézier curve, sparse in the middle, dense at start and end
    segments = max(int(distance / speed) + 1, 5)
    lower = -(segments // 2)
    upper = segments // 2
    ts = np.arange(lower, upper + 1) * 3 / max(upper, 1)
    ts = (np.tanh(ts) + 1) / 2
    ts = np.unique(ts)

    points = []
    prev = (-100, -100)
    for t in ts:
        point = p0 * (1 - t) ** 3 + 3 * p1 * t * (1 - t) ** 2 + 3 * p2 * t ** 2 * (1 - t) + p3 * t ** 3
        point = point.astype(int).tolist()
        if np.linalg.norm(np.subtract(point, prev)) < min_distance:
            continue
        points.append(point)
        prev = point

    # Delete nearing points
    if len(points[1:]):
        distance = np.linalg.norm(np.subtract(points[1:], points[0]), axis=1)
        mask = np.append(True, distance > min_distance)
        points = np.array(points)[mask].tolist()
        if len(points) <= 1:
            points = [p0.astype(int).tolist(), p3.astype(int).tolist()]
    else:
        points = [p0.astype(int).tolist(), p3.astype(int).tolist()]

    return points


def random_rectangle_vector(vector, box, padding=10):
    """
    Place a drag of `vector` at a random place of `box`, both ends inside it
    (SRC module/base/utils/utils.py:72 random_rectangle_vector_opted, without its white and black lists).
    A vector longer than the box is cut to the box. A box too narrow for the padding, like the gap between two cards, is
    met in its middle.

    Args:
        vector (tuple): (x, y) from the start to the end
        box (tuple): (x1, y1, x2, y2)
        padding (int): Pixels kept from the edges of the box

    Returns:
        tuple[tuple[int, int], tuple[int, int]]: Start and end point
    """
    vector = np.array(vector, dtype=float)
    x1, y1, x2, y2 = box
    low = np.array([x1 + padding, y1 + padding], dtype=float)
    high = np.array([x2 - padding, y2 - padding], dtype=float)
    low, high = np.where(high < low, (low + high) / 2, low), np.where(high < low, (low + high) / 2, high)
    # Starts from which the end is still inside the box
    start_low = np.maximum(low, low - vector)
    start_high = np.minimum(high, high - vector)
    start = np.empty(2)
    for axis in range(2):
        if start_low[axis] <= start_high[axis]:
            start[axis] = np.random.uniform(start_low[axis], start_high[axis])
        else:
            # Longer than the box: from its middle, the ends are cut to the box below
            start[axis] = (low[axis] + high[axis] - vector[axis]) / 2
    end = np.clip(start + vector, low, high)
    start = np.clip(start, low, high)
    return ensure_int(*start), ensure_int(*end)


class TouchBuilder:
    """
    Build a batch of MaaTouch commands, the protocol is the same as minitouch.
    Commands are buffered and written by send(), `wait()` is the time the device
    sleeps between two commits.
    """

    def __init__(self, device, contact=0):
        self.device = device
        self.contact = contact
        self.commands = []
        self.delay = 0

    def clear(self):
        self.commands = []
        self.delay = 0

    def commit(self):
        self.commands.append('c\n')
        return self

    def wait(self, ms=10):
        ms = int(ms)
        self.commands.append(f'w {ms}\n')
        self.delay += ms
        return self

    def down(self, x, y, contact=None, pressure=100):
        contact = self.contact if contact is None else contact
        x, y = ensure_int(x, y)
        self.commands.append(f'd {contact} {x} {y} {pressure}\n')
        return self

    def move(self, x, y, contact=None, pressure=100):
        contact = self.contact if contact is None else contact
        x, y = ensure_int(x, y)
        self.commands.append(f'm {contact} {x} {y} {pressure}\n')
        return self

    def up(self, contact=None):
        contact = self.contact if contact is None else contact
        self.commands.append(f'u {contact}\n')
        return self

    def send(self):
        if hasattr(self.device, 'touch_send'):
            return self.device.touch_send(builder=self)
        return self.device.maatouch_send(builder=self)


class Control(Connection):
    _maatouch_stream = None

    """
    MaaTouch
    https://github.com/MaaAssistantArknights/MaaTouch
    A tiny java program that injects touch events, with multi touch and held contacts.
    """

    def maatouch_install(self):
        from alasio.ext import env
        file = os.path.join(str(env.PROJECT_ROOT), MAATOUCH_LOCAL)
        with open(file, 'rb') as f:
            data = f.read()
        self.adb_push(data, MAATOUCH_REMOTE)

    def maatouch_init(self):
        logger.hr('MaaTouch init')
        self.maatouch_release()
        output = self.adb_shell(f'ls {MAATOUCH_REMOTE}')
        if 'No such file' in output or MAATOUCH_REMOTE not in output:
            self.maatouch_install()

        # CLASSPATH=/data/local/tmp/maatouch app_process / com.shxyke.MaaTouch.App
        stream = self.adb_shell_stream(
            f'CLASSPATH={MAATOUCH_REMOTE} app_process / com.shxyke.MaaTouch.App')
        # ^ <max-contacts> <max-x> <max-y> <max-pressure>
        # $ <pid>
        header = b''
        end = time.time() + 10
        while time.time() < end:
            header += stream.take_data()
            if b'$' in header and header.endswith(b'\n'):
                break
            if stream.state == 'closed':
                break
            time.sleep(0.05)
        text = header.decode('utf-8', errors='replace').strip()
        if '$' not in text:
            stream.close()
            logger.error(f'MaaTouch failed to start: {text!r}')
            raise ConnectionError('MaaTouch failed to start')
        for line in text.splitlines():
            if line.startswith('^'):
                logger.info(f'MaaTouch: {line}')
        self._maatouch_stream = stream
        logger.info('MaaTouch ready')

    def maatouch_release(self):
        stream = self._maatouch_stream
        self._maatouch_stream = None
        if stream is not None:
            try:
                stream.close()
            except Exception as e:
                logger.warning(f'Failed to close MaaTouch stream: {e}')

    @cached_property
    def touch(self) -> TouchBuilder:
        return TouchBuilder(self)

    def touch_send(self, builder: TouchBuilder):
        return self.maatouch_send(builder=builder)

    def swipe_timed(self, p1, p2, duration):
        """Timed linear swipe (ADB `input swipe`, overridden on CloudWebDevice)."""
        self.swipe_adb(p1, p2, duration)

    def maatouch_send(self, builder: TouchBuilder):
        content = ''.join(builder.commands).encode()
        delay = builder.delay
        builder.clear()
        for trial in range(3):
            try:
                if self._maatouch_stream is None or self._maatouch_stream.state != 'opened':
                    self.maatouch_init()
                self.adb.sendto_stream(self._maatouch_stream, content)
                break
            except ADB_RETRY_ERRORS + (OSError,) as e:
                logger.warning(f'MaaTouch send failed: {type(e).__name__}: {e}')
                self._maatouch_stream = None
                self.adb_reconnect()
        else:
            raise NeedPlayerError('no_touch', 'MaaTouch is not available on this device')
        # MaaTouch executes the waits on the device, sleep the same time here
        time.sleep(delay / 1000 + 0.01)

    """
    Control methods
    """

    @property
    def control_method(self):
        method = self.config.Emulator_ControlMethod
        if method == 'ADB':
            return 'ADB'
        return 'MaaTouch'

    def click_adb(self, x, y):
        self.adb_shell(f'input tap {x} {y}')

    def click_maatouch(self, x, y):
        builder = self.touch
        builder.down(x, y).commit()
        builder.wait(50)
        builder.up().commit()
        builder.send()

    def long_click_adb(self, x, y, duration):
        ms = int(duration * 1000)
        self.adb_shell(f'input swipe {x} {y} {x} {y} {ms}')

    def long_click_maatouch(self, x, y, duration):
        builder = self.touch
        builder.down(x, y).commit().wait(int(duration * 1000))
        builder.up().commit()
        builder.send()

    def swipe_adb(self, p1, p2, duration):
        ms = int(duration * 1000)
        self.adb_shell(f'input swipe {p1[0]} {p1[1]} {p2[0]} {p2[1]} {ms}')

    def swipe_maatouch(self, p1, p2, duration=None):
        points = insert_swipe(p0=p1, p3=p2)
        builder = self.touch
        builder.down(*points[0]).commit().wait(10)
        for point in points[1:]:
            builder.move(*point).commit().wait(10)
        builder.up().commit()
        builder.send()

    def drag_maatouch(self, p1, p2, point_random=(-10, -10, 10, 10), slow=False):
        """
        Swipe then hold at the end before releasing, a list does not fling after a drag
        """
        p1 = np.array(p1) - random_rectangle_point(point_random)
        p2 = np.array(p2) - random_rectangle_point(point_random)
        points = insert_swipe(p0=p1, p3=p2, speed=20)
        wait = drag_wait(points, slow=slow)
        builder = self.touch
        builder.down(*points[0]).commit().wait(wait)
        for point in points[1:]:
            builder.move(*point).commit().wait(wait)
        builder.move(*p2).commit().wait(140)
        builder.move(*p2).commit().wait(140)
        builder.up().commit()
        builder.send()

    """
    Public
    """

    def handle_control_check(self, button):
        # Will be overridden in Device
        pass

    def click(self, button, control_check=True):
        """
        Method to click a button.

        Args:
            button: An object with `.button` area (x1, y1, x2, y2) and a name, e.g. ClickButton, MatchResult
            control_check (bool):
        """
        button = get_button(button)
        if control_check:
            self.handle_control_check(button)
        x, y = random_rectangle_point(button.button)
        x, y = ensure_int(x, y)
        logger.info('Click %s @ %s' % (point2str(x, y), button))
        if self.control_method == 'ADB':
            self.click_adb(x, y)
        else:
            self.click_maatouch(x, y)

    def multi_click(self, button, n, interval=(0.1, 0.2)):
        """
        Click a button n times in a row, e.g. the + of a counter (SRC module/device/control.py:49).
        The series counts as one click in the click record.

        Args:
            button:
            n (int):
            interval (int, float, tuple): Seconds between two clicks
        """
        button = get_button(button)
        self.handle_control_check(button)
        click_timer = Timer(0.1)
        for _ in range(n):
            remain = ensure_time(interval) - click_timer.current_time()
            if remain > 0:
                time.sleep(remain)
            click_timer.reset()
            self.click(button, control_check=False)

    def input_text(self, text, name='INPUT_TEXT', clear=True):
        """
        Type into the input box of Android that the game opened over itself, replacing what it holds,
        then ENTER gives the text to the game and closes the box
        (ALAS module/device/method/adb_input.py:31 input_text_adb, with key events instead of an editor dump).
        `input` types into what has the focus, whichever keyboard the device has.

        Args:
            text (str): Digits and ASCII letters, a quantity or a code
            name (str): Name in the click record
            clear (bool): Delete what the box holds first. False for a number field of the game: its box opens
                with the number selected, the digits typed replace it; deleted, the field puts back its least (1)
                and the digits go after it ("1" + "43" clamped to 100, live 2026-12-04 at the cooking pot)
        """
        self.handle_control_check(name)
        logger.info(f'Input text: {text}')
        if clear:
            # The box holds what the field had, maybe selected: from its end, delete it all
            self.adb_shell(['input', 'keyevent', str(KEYCODE_MOVE_END)] + [str(KEYCODE_DEL)] * 40)
        self.adb_shell(['input', 'text', text])
        self.adb_shell(['input', 'keyevent', str(KEYCODE_ENTER)])

    def key_back(self, name='KEY_BACK'):
        """
        The BACK key of Android: closes the input box of Android (and its keyboard) when it is up, the game does not
        get it then.

        Args:
            name (str): Name in the click record
        """
        self.handle_control_check(name)
        logger.info('Key BACK')
        self.adb_shell(['input', 'keyevent', str(KEYCODE_BACK)])

    def is_ime_shown(self):
        """
        Returns:
            bool: If the input box of Android (and its keyboard) is up over the game
        """
        output = self.adb_shell(['dumpsys', 'input_method'])
        return 'mInputShown=true' in output

    def long_click(self, button, duration=(1, 1.2)):
        """
        Method to long click a button.

        Args:
            button:
            duration (int, float, tuple):
        """
        button = get_button(button)
        self.handle_control_check(button)
        x, y = random_rectangle_point(button.button)
        x, y = ensure_int(x, y)
        duration = ensure_time(duration)
        logger.info('Click %s @ %s %ss' % (point2str(x, y), button, duration))
        if self.control_method == 'ADB':
            self.long_click_adb(x, y, duration)
        else:
            self.long_click_maatouch(x, y, duration)

    def swipe(self, p1, p2, duration=(0.1, 0.2), name='SWIPE', distance_check=True):
        self.handle_control_check(name)
        p1, p2 = ensure_int(*p1), ensure_int(*p2)
        duration = ensure_time(duration)
        logger.info('Swipe %s -> %s, %s' % (point2str(*p1), point2str(*p2), duration))
        if distance_check:
            if np.linalg.norm(np.subtract(p1, p2)) < 10:
                # Should swipe a certain distance, otherwise the game will treat it as a click.
                logger.info('Swipe distance < 10px, dropped')
                return
        if self.control_method == 'ADB':
            self.swipe_adb(p1, p2, duration)
        else:
            self.swipe_maatouch(p1, p2, duration)

    def swipe_vector(self, vector, box=(123, 159, 1175, 628), random_range=(0, 0, 0, 0), padding=15,
                     duration=(0.1, 0.2), name='SWIPE', distance_check=True):
        """Method to swipe.

        Args:
            vector (tuple): (x, y).
            box (tuple): Swipe in box (upper_left_x, upper_left_y, bottom_right_x, bottom_right_y).
            random_range (tuple): (x_min, y_min, x_max, y_max).
            padding (int):
            duration (int, float, tuple):
            name (str): Swipe name
            distance_check:
        """
        vector = np.array(vector)
        vector += random_rectangle_point(random_range)
        box = np.array(box) + np.append(np.abs(vector) + padding, -np.abs(vector) - padding) / 2
        box = box.astype(int)
        # A vector longer than the box, start from the center of the box
        if box[2] <= box[0]:
            box[0] = box[2] = (box[0] + box[2]) // 2
        if box[3] <= box[1]:
            box[1] = box[3] = (box[1] + box[3]) // 2
        center = np.array(random_rectangle_point(box))
        start_point = center - vector / 2
        end_point = start_point + vector
        self.swipe(start_point, end_point, duration=duration, name=name, distance_check=distance_check)

    def drag(self, p1, p2, point_random=(-10, -10, 10, 10), name='DRAG', slow=False):
        """
        Args:
            p1 (tuple[int, int]):
            p2 (tuple[int, int]):
            point_random (tuple[int, int, int, int]):
            name (str):
            slow (bool): 0.9 s instead of 0.4 s. On a busy host the game misses a third of the normal ones (JP,
                2026-12-23: 7 of 20 did nothing, of the slow ones 0 of 9)
        """
        self.handle_control_check(name)
        p1, p2 = ensure_int(*p1), ensure_int(*p2)
        logger.info('Drag %s -> %s' % (point2str(*p1), point2str(*p2)))
        if self.control_method == 'ADB':
            logger.warning('ControlMethod ADB does not support drag, use swipe instead')
            self.swipe_adb(p1, p2, duration=1.5 if slow else 0.8)
        else:
            self.drag_maatouch(p1, p2, point_random=point_random, slow=slow)


def ensure_time(second, n=3, precision=3):
    """Ensure to be time.

    Args:
        second (int, float, tuple): time, such as 10, (10, 30), '10, 30'
        n (int): The amount of numbers in simulation. Default to 3.
        precision (int): Decimals.

    Returns:
        float:
    """
    from alasio.base.op.rng import random_normal_distribution_int
    if isinstance(second, tuple):
        multiply = 10 ** precision
        result = random_normal_distribution_int(second[0] * multiply, second[1] * multiply, n) / multiply
        return round(result, precision)
    elif isinstance(second, str):
        if ',' in second:
            lower, upper = second.replace(' ', '').split(',')
            lower, upper = int(lower), int(upper)
            return ensure_time((lower, upper), n=n, precision=precision)
        if '-' in second:
            lower, upper = second.replace(' ', '').split('-')
            lower, upper = int(lower), int(upper)
            return ensure_time((lower, upper), n=n, precision=precision)
        else:
            return int(second)
    else:
        return second
