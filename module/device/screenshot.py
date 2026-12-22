import struct
import time

import cv2
import numpy as np

from alasio.base.image.color import rgb565_to_rgb888
from alasio.base.timer import Timer
from alasio.logger import logger

from module.device.connection import Connection
from module.exception import NeedPlayerError

# The resolution every asset of APC is made on
SCREEN_SIZE = (1280, 720)


class ScreenshotFormatError(Exception):
    pass


def decode_screencap_raw(data):
    """
    Decode the output of `screencap`, a small header followed by raw pixels

    Args:
        data (bytes):

    Returns:
        np.ndarray: RGB image

    Raises:
        ScreenshotFormatError:
    """
    if len(data) < 16:
        raise ScreenshotFormatError(f'screencap returned {len(data)} bytes')
    width, height, fmt = struct.unpack_from('<III', data)
    if not 0 < width <= 8192 or not 0 < height <= 8192:
        raise ScreenshotFormatError(f'screencap returned invalid size {width}x{height}')
    # Android 9+ has a 4 bytes colorspace after the format
    if fmt in (1, 2):
        # RGBA_8888, RGBX_8888
        size = width * height * 4
        header = len(data) - size
        if header not in (12, 16):
            raise ScreenshotFormatError(f'screencap returned {len(data)} bytes for {width}x{height} RGBA')
        image = np.frombuffer(data, dtype=np.uint8, offset=header).reshape(height, width, 4)
        return cv2.cvtColor(image, cv2.COLOR_RGBA2RGB)
    if fmt == 3:
        # RGB_888
        size = width * height * 3
        header = len(data) - size
        if header not in (12, 16):
            raise ScreenshotFormatError(f'screencap returned {len(data)} bytes for {width}x{height} RGB')
        image = np.frombuffer(data, dtype=np.uint8, offset=header).reshape(height, width, 3)
        return image.copy()
    if fmt == 4:
        # RGB_565
        size = width * height * 2
        header = len(data) - size
        if header not in (12, 16):
            raise ScreenshotFormatError(f'screencap returned {len(data)} bytes for {width}x{height} RGB565')
        image = np.frombuffer(data, dtype=np.uint16, offset=header).reshape(height, width)
        return rgb565_to_rgb888(image)
    raise ScreenshotFormatError(f'screencap returned unknown pixel format {fmt}')


def decode_png(data):
    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ScreenshotFormatError('screencap -p returned a broken png')
    cv2.cvtColor(image, cv2.COLOR_BGR2RGB, dst=image)
    return image


class Screenshot(Connection):
    _screen_size_checked = False
    _screen_black_checked = False
    _screenshot_interval = Timer(0.1)
    _last_save_time = {}

    def screenshot_adb(self):
        data = self.adb_exec_out('screencap', timeout=10)
        try:
            return decode_screencap_raw(data)
        except ScreenshotFormatError as e:
            logger.warning(f'{e}, fallback to png')
            self.screenshot_method = self.screenshot_adb_png
            return self.screenshot_adb_png()

    def screenshot_adb_png(self):
        data = self.adb_exec_out('screencap -p', timeout=10)
        return decode_png(data)

    @property
    def screenshot_method(self):
        try:
            return self.__dict__['screenshot_method']
        except KeyError:
            pass
        method = self.config.Emulator_ScreenshotMethod
        if method not in ('auto', 'ADB'):
            logger.warning(f'ScreenshotMethod "{method}" is not available yet, use ADB')
        func = self.screenshot_adb
        self.__dict__['screenshot_method'] = func
        return func

    @screenshot_method.setter
    def screenshot_method(self, value):
        self.__dict__['screenshot_method'] = value

    def screenshot(self):
        """
        Returns:
            np.ndarray: RGB image in 1280x720
        """
        self._screenshot_interval.wait()
        self._screenshot_interval.reset()

        for _ in range(2):
            image = self.screenshot_method()
            image = self._handle_orientated_image(image)
            if self.check_screen_size(image) and self.check_screen_black(image):
                break

        self.image = image
        self._image_time = time.time()
        self._on_new_screenshot()
        self.screenshot_deque_append(image)
        # Send the live preview if the frontend is watching
        self.backend_send_preview()
        return self.image

    def _handle_orientated_image(self, image):
        """
        Args:
            image (np.ndarray):

        Returns:
            np.ndarray:
        """
        height, width = image.shape[:2]
        if width >= height:
            return image
        # A portrait image, the display is rotated but screencap returned the natural orientation
        orientation = self.get_orientation()
        if orientation == 1:
            return cv2.rotate(image, cv2.ROTATE_90_COUNTERCLOCKWISE)
        if orientation == 3:
            return cv2.rotate(image, cv2.ROTATE_90_CLOCKWISE)
        return image

    def screenshot_interval_set(self, interval=None):
        """
        Args:
            interval (int, float, str):
                Minimum interval between 2 screenshots in seconds.
                Or None for Optimization_ScreenshotInterval, 'combat' for Optimization_CombatScreenshotInterval
        """
        if interval is None:
            origin = self.config.Optimization_ScreenshotInterval
            interval = limit_in(origin, 0.1, 0.3)
            if interval != origin:
                logger.warning(f'Optimization.ScreenshotInterval {origin} is revised to {interval}')
                self.config.Optimization_ScreenshotInterval = interval
        elif interval == 'combat':
            origin = self.config.Optimization_CombatScreenshotInterval
            interval = limit_in(origin, 0.3, 1.0)
            if interval != origin:
                logger.warning(f'Optimization.CombatScreenshotInterval {origin} is revised to {interval}')
                self.config.Optimization_CombatScreenshotInterval = interval
        elif isinstance(interval, (int, float)):
            # No limitation for manual set in code
            pass
        else:
            logger.warning(f'Unknown screenshot interval: {interval}')
            raise ValueError(f'Unknown screenshot interval: {interval}')

        if interval != self._screenshot_interval.limit:
            logger.info(f'Screenshot interval set to {interval}s')
            self._screenshot_interval.limit = interval

    def check_screen_size(self, image):
        """
        Screen size must be 1280x720.
        Take a screenshot before call.
        """
        if self._screen_size_checked:
            return True

        height, width = image.shape[:2]
        logger.attr('Screen_size', f'{width}x{height}')
        if (width, height) == SCREEN_SIZE:
            self._screen_size_checked = True
            return True
        if (height, width) == SCREEN_SIZE:
            if getattr(self, 'is_bilibili_cloud', False):
                # Bilibili App Game Center detail page renders in portrait (720x1280) until `云试玩`
                # launches the landscape (1280x720) cloud stream; keep `_screen_size_checked = False`
                # without blocking 1s per frame so Login can tap `云试玩` immediately.
                self.get_orientation()
                return True
            # Orientation may be just changing, retry
            time.sleep(1)
            self.get_orientation()
            return False
        raise NeedPlayerError(
            'resolution', f'Resolution not supported: {width}x{height}, please set emulator resolution to 1280x720')

    def check_screen_black(self, image):
        if self._screen_black_checked:
            return True
        # Check screen color
        # May get a pure black screenshot on some emulators.
        color = cv2.mean(image)[:3]
        if sum(color) < 1:
            # The game shows pure black during loading, do not treat it as an error twice
            logger.warning('Received a pure black screenshot')
            self._screen_black_checked = True
            return False
        self._screen_black_checked = True
        return True


def limit_in(value, lower, upper):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return upper
    return min(max(value, lower), upper)
